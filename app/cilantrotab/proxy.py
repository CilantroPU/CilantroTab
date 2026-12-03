"""代理链接解析 → sing-box 出站配置；每环境一个 sing-box 进程（独立本地端口）。

切换语义（与服务端方案一致）：
- 先 `sing-box check` 校验新配置，再在同一端口上重启进程；
- 新进程起不来时自动用旧配置拉回（回滚），浏览器始终连同一个本地端口，不会掉回直连。
"""
from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import paths, winjob


# ---------------------------------------------------------------- 解析工具

def _b64decode_loose(s: str) -> bytes:
    s = s.strip().replace("-", "+").replace("_", "/")
    s += "=" * (-len(s) % 4)
    return base64.b64decode(s)


def _qs(q: str) -> dict[str, str]:
    return {k: v[0] for k, v in urllib.parse.parse_qs(q).items()}


def _bool(v: str | None) -> bool:
    return str(v or "").lower() in ("1", "true", "yes")


def _tls_block(q: dict[str, str], *, default_sni: str = "") -> dict:
    tls: dict = {"enabled": True}
    sni = q.get("sni") or q.get("servername") or q.get("peer") or default_sni
    if sni:
        tls["server_name"] = sni
    if _bool(q.get("allowInsecure") or q.get("insecure")):
        tls["insecure"] = True
    alpn = q.get("alpn")
    if alpn:
        tls["alpn"] = [a for a in alpn.split(",") if a]
    fp = q.get("fp") or q.get("fingerprint")
    if fp:
        tls["utls"] = {"enabled": True, "fingerprint": fp}
    if q.get("security") == "reality" or q.get("pbk"):
        reality: dict = {"enabled": True, "public_key": q.get("pbk", "")}
        if q.get("sid"):
            reality["short_id"] = q["sid"]
        tls["reality"] = reality
        if "utls" not in tls:
            tls["utls"] = {"enabled": True, "fingerprint": fp or "chrome"}
    return tls


def _transport(q: dict[str, str]) -> dict | None:
    t = (q.get("type") or q.get("net") or "tcp").lower()
    if t in ("tcp", "raw", ""):
        return None
    if t == "ws":
        tr: dict = {"type": "ws", "path": q.get("path") or "/"}
        host = q.get("host")
        if host:
            tr["headers"] = {"Host": host}
        return tr
    if t == "grpc":
        return {"type": "grpc", "service_name": q.get("serviceName") or q.get("service_name") or ""}
    if t in ("http", "h2"):
        tr = {"type": "http"}
        if q.get("host"):
            tr["host"] = [q["host"]]
        if q.get("path"):
            tr["path"] = q["path"]
        return tr
    if t == "httpupgrade":
        tr = {"type": "httpupgrade", "path": q.get("path") or "/"}
        if q.get("host"):
            tr["host"] = q["host"]
        return tr
    return None


# ---------------------------------------------------------------- 各协议

def _parse_ss(link: str) -> dict:
    body = link[len("ss://"):]
    name = ""
    if "#" in body:
        body, name = body.split("#", 1)
    query = ""
    if "?" in body:
        body, query = body.split("?", 1)
    q = _qs(query)
    method = password = host = ""
    port = 0
    if "@" in body:
        userinfo, hostport = body.rsplit("@", 1)
        try:
            decoded = _b64decode_loose(urllib.parse.unquote(userinfo)).decode("utf-8", "replace")
            if ":" in decoded:
                method, password = decoded.split(":", 1)
            else:
                raise ValueError
        except Exception:
            ui = urllib.parse.unquote(userinfo)
            if ":" not in ui:
                raise ValueError("ss 链接缺少方法/密码")
            method, password = ui.split(":", 1)
    else:
        decoded = _b64decode_loose(body).decode("utf-8", "replace")
        if "@" not in decoded or ":" not in decoded:
            raise ValueError("ss 链接格式无法识别")
        cred, hostport = decoded.rsplit("@", 1)
        method, password = cred.split(":", 1)
    hostport = urllib.parse.unquote(hostport)
    if ":" not in hostport:
        raise ValueError("ss 链接缺少端口")
    host, port_s = hostport.rsplit(":", 1)
    port = int(port_s)
    out: dict = {"type": "shadowsocks", "server": host.strip("[]"), "server_port": port,
                 "method": method, "password": password}
    if q.get("plugin"):
        parts = q["plugin"].split(";")
        out["plugin"] = parts[0]
        opts = {}
        for p in parts[1:]:
            if "=" in p:
                k, v = p.split("=", 1)
                opts[k] = v
        if opts:
            out["plugin_opts"] = ";".join(f"{k}={v}" for k, v in opts.items())
    return out


def _parse_vless(link: str) -> dict:
    u = urllib.parse.urlsplit(link)
    q = _qs(u.query)
    out: dict = {"type": "vless", "server": u.hostname or "", "server_port": int(u.port or 443),
                 "uuid": urllib.parse.unquote(u.username or "")}
    if q.get("flow"):
        out["flow"] = q["flow"]
    security = (q.get("security") or "none").lower()
    if security in ("tls", "reality"):
        out["tls"] = _tls_block(q, default_sni=u.hostname or "")
    tr = _transport(q)
    if tr:
        out["transport"] = tr
    return out


def _parse_vmess(link: str) -> dict:
    raw = link[len("vmess://"):].split("#")[0].split("?")[0]
    try:
        cfg = json.loads(_b64decode_loose(raw).decode("utf-8"))
    except Exception:
        raise ValueError("vmess 链接不是有效的 Base64 JSON")
    out: dict = {"type": "vmess", "server": cfg.get("add", ""), "server_port": int(cfg.get("port") or 443),
                 "uuid": cfg.get("id", ""), "alter_id": int(cfg.get("aid") or 0),
                 "security": cfg.get("scy") or "auto"}
    q = {"type": cfg.get("net") or "tcp", "path": cfg.get("path") or "/", "host": cfg.get("host") or "",
         "serviceName": cfg.get("path") or ""}
    tr = _transport(q)
    if tr:
        out["transport"] = tr
    if str(cfg.get("tls") or "").lower() in ("tls", "reality"):
        tq = {"sni": cfg.get("sni") or cfg.get("host") or cfg.get("add") or ""}
        out["tls"] = _tls_block(tq)
    return out


def _parse_trojan(link: str) -> dict:
    u = urllib.parse.urlsplit(link)
    q = _qs(u.query)
    out: dict = {"type": "trojan", "server": u.hostname or "", "server_port": int(u.port or 443),
                 "password": urllib.parse.unquote(u.username or ""),
                 "tls": _tls_block(q, default_sni=u.hostname or "")}
    tr = _transport(q)
    if tr:
        out["transport"] = tr
    return out


def _parse_hy2(link: str) -> dict:
    u = urllib.parse.urlsplit(link)
    q = _qs(u.query)
    password = urllib.parse.unquote(u.username or "") or q.get("auth", "")
    out: dict = {"type": "hysteria2", "server": u.hostname or "", "server_port": int(u.port or 443),
                 "password": password,
                 "tls": _tls_block({**q, "alpn": q.get("alpn") or "h3"}, default_sni=u.hostname or "")}
    if q.get("obfs-password"):
        out["obfs"] = {"type": q.get("obfs") or "salamander", "password": q["obfs-password"]}
    return out


def _parse_tuic(link: str) -> dict:
    u = urllib.parse.urlsplit(link)
    q = _qs(u.query)
    out: dict = {"type": "tuic", "server": u.hostname or "", "server_port": int(u.port or 443),
                 "uuid": urllib.parse.unquote(u.username or ""),
                 "password": urllib.parse.unquote(u.password or ""),
                 "congestion_control": q.get("congestion_control") or "bbr",
                 "tls": _tls_block({**q, "alpn": q.get("alpn") or "h3"}, default_sni=u.hostname or "")}
    if q.get("udp_relay_mode"):
        out["udp_relay_mode"] = q["udp_relay_mode"]
    return out


def _parse_socks_http(link: str) -> dict:
    u = urllib.parse.urlsplit(link)
    scheme = u.scheme.lower()
    if scheme in ("socks5", "socks5h", "socks4", "socks4a"):
        out: dict = {"type": "socks", "server": u.hostname or "", "server_port": int(u.port or 1080),
                     "version": "4" if scheme.startswith("socks4") else "5"}
    else:
        out = {"type": "http", "server": u.hostname or "", "server_port": int(u.port or 8080)}
        if scheme == "https":
            out["tls"] = _tls_block(_qs(u.query), default_sni=u.hostname or "")
    if u.username:
        out["username"] = urllib.parse.unquote(u.username)
    if u.password:
        out["password"] = urllib.parse.unquote(u.password)
    return out


def _parse_anytls(link: str) -> dict:
    u = urllib.parse.urlsplit(link)
    q = _qs(u.query)
    out: dict = {"type": "anytls", "server": u.hostname or "", "server_port": int(u.port or 443),
                 "password": urllib.parse.unquote(u.username or ""),
                 "tls": _tls_block(q, default_sni=u.hostname or "")}
    return out


_PARSERS = {
    "ss": _parse_ss, "vless": _parse_vless, "vmess": _parse_vmess, "trojan": _parse_trojan,
    "hy2": _parse_hy2, "hysteria2": _parse_hy2, "tuic": _parse_tuic,
    "anytls": _parse_anytls,
    "socks5": _parse_socks_http, "socks5h": _parse_socks_http, "socks4": _parse_socks_http,
    "socks4a": _parse_socks_http, "http": _parse_socks_http, "https": _parse_socks_http,
}


def parse_proxy_link(link: str) -> dict:
    """把一条分享链接解析成 sing-box 出站 dict（不含 tag）。失败抛 ValueError（中文说明）。"""
    link = (link or "").strip()
    if not link:
        raise ValueError("代理链接为空")
    scheme = link.split("://", 1)[0].lower() if "://" in link else ""
    parser = _PARSERS.get(scheme)
    if not parser:
        raise ValueError(f"不支持的代理协议：{scheme or link[:16]}")
    out = parser(link)
    if not out.get("server"):
        raise ValueError("代理链接缺少服务器地址")
    return out


# 协议加密属性：这些协议本身带加密/隧道封装；SOCKS 与 HTTP 代理是明文通道，
# 内容对节点运营方可见（HTTPS 代理有 TLS 封装，算加密）。
_ENCRYPTED_TYPES = {"shadowsocks", "vless", "vmess", "trojan", "hysteria2",
                    "tuic", "anytls"}


def link_info(link: str) -> dict:
    """只解析不拨测：返回 {protocol, encrypted, server, server_port}。

    protocol 是 sing-box 出站类型（ss 显示为 shadowsocks 等）；解析失败抛
    ValueError（与 parse_proxy_link 相同的中文说明）。"""
    out = parse_proxy_link(link)
    ptype = str(out.get("type") or "")
    encrypted = ptype in _ENCRYPTED_TYPES or (ptype == "http" and bool(out.get("tls")))
    return {"protocol": ptype, "encrypted": encrypted,
            "server": str(out.get("server") or ""),
            "server_port": int(out.get("server_port") or 0)}


def build_singbox_config(outbound: dict, listen_port: int) -> dict:
    """组装完整的 sing-box 配置：本地 socks 入站 + 该出站 + DNS 远程解析。

    注意：代理服务器自己的域名必须走直连 DNS（dns-direct）先解析出来，
    否则「连代理要先解析域名、解析又要走代理」会死锁，域名节点永远连不上。
    """
    ob = dict(outbound)
    ob["tag"] = "proxy"
    dns: dict = {
        "servers": [
            {"type": "https", "tag": "dns-remote", "server": "1.1.1.1", "detour": "proxy"},
            {"type": "udp", "tag": "dns-direct", "server": "223.5.5.5"},
        ],
        "final": "dns-remote",
    }
    return {
        "log": {"level": "warn", "timestamp": True},
        "dns": dns,
        "inbounds": [
            {"type": "socks", "tag": "in", "listen": "127.0.0.1", "listen_port": listen_port},
        ],
        "outbounds": [ob, {"type": "direct", "tag": "direct"}],
        "route": {"final": "proxy", "default_domain_resolver": "dns-direct"},
    }


# ---------------------------------------------------------------- 进程管理

class ProxyError(RuntimeError):
    pass


def _wait_port(port: int, timeout: float = 8.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.15)
    return False


class ProxyManager:
    """每环境一个 sing-box 进程；配置落在 run/<tap_id>.json，日志在 logs/。"""

    def __init__(self) -> None:
        self._procs: dict[str, subprocess.Popen] = {}
        self._lock = threading.RLock()

    def _cfg_path(self, tap_id: str) -> Path:
        return paths.run_dir() / f"{tap_id}.json"

    def _write_cfg(self, tap_id: str, cfg: dict) -> Path:
        paths.ensure_dirs()
        p = self._cfg_path(tap_id)
        p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            p.chmod(0o600)
        except OSError:
            pass
        return p

    def check_config(self, outbound: dict, listen_port: int) -> None:
        """用 sing-box check 校验配置，不通过抛 ProxyError。"""
        sb = paths.singbox_bin()
        if sb is None:
            raise ProxyError("找不到 sing-box 程序（应随安装包放在 bin/ 目录）")
        cfg = build_singbox_config(outbound, listen_port)
        tmp = paths.run_dir() / "_check.json"
        paths.ensure_dirs()
        tmp.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        r = subprocess.run([str(sb), "check", "-c", str(tmp)],
                           capture_output=True, text=True, timeout=20,
                           creationflags=paths.no_window_flags())
        if r.returncode != 0:
            msg = _strip_ansi((r.stderr or r.stdout or "")).strip().splitlines()
            raise ProxyError("sing-box 配置校验失败：" + (msg[-1] if msg else "未知错误"))

    def _start_locked(self, tap_id: str, cfg: dict, port: int) -> None:
        sb = paths.singbox_bin()
        if sb is None:
            raise ProxyError("找不到 sing-box 程序")
        cfg_path = self._write_cfg(tap_id, cfg)
        log = open(paths.logs_dir() / f"singbox-{tap_id}.log", "ab")
        proc = subprocess.Popen([str(sb), "run", "-c", str(cfg_path)],
                                stdout=log, stderr=subprocess.STDOUT,
                                creationflags=paths.no_window_flags())
        winjob.assign(proc)
        self._procs[tap_id] = proc
        if not _wait_port(port):
            rc = proc.poll()
            self.stop(tap_id)
            raise ProxyError(f"sing-box 启动失败（端口 {port} 未就绪，退出码 {rc}），详见日志 singbox-{tap_id}.log")

    def is_running(self, tap_id: str) -> bool:
        with self._lock:
            p = self._procs.get(tap_id)
            return p is not None and p.poll() is None

    def ensure_running(self, tap_id: str, outbound: dict, port: int) -> None:
        with self._lock:
            if self.is_running(tap_id):
                return
            self.check_config(outbound, port)
            self._start_locked(tap_id, build_singbox_config(outbound, port), port)

    def apply(self, tap_id: str, outbound: dict, port: int) -> None:
        """热切换：校验新配置 → 同端口重启 → 失败回滚旧配置。"""
        with self._lock:
            self.check_config(outbound, port)
            was_running = self.is_running(tap_id)
            old_cfg = None
            cfg_path = self._cfg_path(tap_id)
            if was_running and cfg_path.is_file():
                try:
                    old_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    old_cfg = None
            if was_running:
                self.stop(tap_id)
            try:
                self._start_locked(tap_id, build_singbox_config(outbound, port), port)
            except ProxyError:
                if was_running and old_cfg is not None:
                    try:
                        self._start_locked(tap_id, old_cfg, port)
                    except ProxyError:
                        pass
                    raise ProxyError("新代理启动失败，已回滚到原来的代理")
                raise

    def stop(self, tap_id: str) -> None:
        with self._lock:
            p = self._procs.pop(tap_id, None)
            if p and p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p.kill()

    def stop_all(self) -> None:
        with self._lock:
            for tap_id in list(self._procs):
                self.stop(tap_id)


# ---------------------------------------------------------------- 真实拨测

GEO_URL = "http://ip-api.com/json/?fields=status,message,query,countryCode,regionName,timezone"
_PROXY_TAP_LOCK = threading.Lock()


def _strip_ansi(s: str) -> str:
    import re
    return re.sub(r"\x1b\[[0-9;]*m", "", s)


def _short_error(e: Exception) -> str:
    """把底层异常翻译成一行短中文，方便界面直接显示。"""
    s = str(e)
    low = s.lower()
    if "timed out" in low or "timeout" in low or isinstance(e, TimeoutError):
        return "连接超时，服务器无响应"
    if "refused" in low:
        return "服务器拒绝连接"
    if "unreachable" in low:
        return "网络不可达"
    if "502" in s or "503" in s or "407" in s:
        return "代理返回错误（可能密码或协议参数不对）"
    if "handshake" in low or "eof" in low:
        return "握手失败（协议或密码参数可能不对）"
    s = s.replace("\n", " ")
    return s[:48] if s else "未知错误"


def test_connection(outbound: dict, timeout: float = 10.0) -> dict:
    """真实拨测：临时起一个 sing-box（mixed 入站），经该代理查一次出口 IP。

    返回 {success, stage, error} 或 {success: True, ip, country, region}。
    stage: config（配置不合法）| start（本地启动失败）| connect（连不通）。
    """
    sb = paths.singbox_bin()
    if sb is None:
        return {"success": False, "stage": "start", "error": "找不到 sing-box 程序"}
    paths.ensure_dirs()
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    cfg = build_singbox_config(outbound, port)
    cfg["inbounds"][0]["type"] = "mixed"  # 同时支持 HTTP/SOCKS，方便用 urllib 走它
    tmp = paths.run_dir() / f"_test-{threading.get_ident()}.json"
    tmp.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    proc: subprocess.Popen | None = None
    try:
        r = subprocess.run([str(sb), "check", "-c", str(tmp)],
                           capture_output=True, text=True, timeout=20,
                           creationflags=paths.no_window_flags())
        if r.returncode != 0:
            msg = _strip_ansi((r.stderr or r.stdout or "")).strip().splitlines()
            last = msg[-1][:60] if msg else "未知错误"
            return {"success": False, "stage": "config", "error": f"配置不合法：{last}"}
        log_path = paths.logs_dir() / "singbox-test.log"
        log_pos = log_path.stat().st_size if log_path.exists() else 0
        log = open(log_path, "ab")
        proc = subprocess.Popen([str(sb), "run", "-c", str(tmp)],
                                stdout=log, stderr=subprocess.STDOUT,
                                creationflags=paths.no_window_flags())
        winjob.assign(proc)
        if not _wait_port(port, timeout=6.0):
            return {"success": False, "stage": "start", "error": "本地代理启动失败"}
        opener = urllib.request.build_opener(urllib.request.ProxyHandler(
            {"http": f"http://127.0.0.1:{port}", "https": f"http://127.0.0.1:{port}"}))
        req = urllib.request.Request(GEO_URL, headers={"User-Agent": "CilantroTab"})
        try:
            # 临时清掉 no_proxy 环境变量，防止 urllib 把查询请求绕过测试代理直连
            with _PROXY_TAP_LOCK:
                saved = {k: os.environ.pop(k, None) for k in ("no_proxy", "NO_PROXY")}
                try:
                    with opener.open(req, timeout=timeout) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                finally:
                    for k, v in saved.items():
                        if v is not None:
                            os.environ[k] = v
        except Exception as e:  # noqa: BLE001
            err = _short_error(e)
            try:
                with open(log_path, "rb") as lf:
                    lf.seek(log_pos)
                    tail = lf.read().decode("utf-8", "replace")
                lines = [_strip_ansi(x).strip() for x in tail.splitlines() if "error" in x.lower()]
                if lines:
                    err += "（sing-box：" + lines[-1][-90:] + "）"
            except Exception:  # noqa: BLE001 - 读日志失败不影响报错
                pass
            return {"success": False, "stage": "connect", "error": err}
        if data.get("status") == "success":
            return {"success": True, "ip": str(data.get("query") or ""),
                    "country": str(data.get("countryCode") or ""),
                    "region": str(data.get("regionName") or ""),
                    "timezone": str(data.get("timezone") or "")}
        return {"success": False, "stage": "connect",
                "error": "查询失败：" + str(data.get("message") or "未知原因")[:40]}
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        tmp.unlink(missing_ok=True)


# 出口国家 -> 常用语言（跟随代理用；只映射到编辑器语言列表里有的值，
# 没有把握的国家不在表里，跟随时保持原语言不变）
COUNTRY_LOCALE = {
    "US": "en-US", "GB": "en-GB", "SG": "en-SG", "JP": "ja-JP", "KR": "ko-KR",
    "DE": "de-DE", "FR": "fr-FR", "CN": "zh-CN", "TW": "zh-TW", "HK": "zh-TW",
    "ES": "es-ES", "BR": "pt-BR", "RU": "ru-RU", "TH": "th-TH", "VN": "vi-VN",
    "ID": "id-ID", "MY": "ms-MY", "IT": "it-IT", "NL": "nl-NL", "TR": "tr-TR",
    "SA": "ar-SA", "AE": "ar-SA",
}


def geo_via_proxy(proxy_text: str) -> dict:
    """跟随代理解析：解析代理链接并真实拨测一次，返回 test_connection 的结果。"""
    text = (proxy_text or "").strip()
    if not text:
        return {"success": False, "stage": "config", "error": "未填代理"}
    try:
        outbound = parse_proxy_link(text)
    except ProxyError as exc:
        return {"success": False, "stage": "config", "error": str(exc)}
    return test_connection(outbound)
