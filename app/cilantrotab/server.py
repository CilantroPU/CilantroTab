"""本地控制台 HTTP 服务：只绑 127.0.0.1，无账号体系（本机单用户）。

API：
  GET    /api/health
  GET    /api/kernel/status            POST /api/kernel/download
  POST   /api/kernel/import            （multipart 文件上传，手动导入内核 zip）
  GET    /api/taps                     POST /api/taps
  GET    /api/taps/<id>                PUT /api/taps/<id>     DELETE /api/taps/<id>
  POST   /api/taps/<id>/start|stop
  POST   /api/taps/export              {ids, mode} → 打包 .cttap；GET /api/exports/<文件名> 下载
  POST   /api/taps/import              （multipart 上传 .cttap，兼容旧 .ctenv，逐个生成新环境）
  POST   /api/proxy/check              {link, port?} → 解析 + sing-box check
列表接口只回脱敏代理摘要；单环境详情才带原始链接（供编辑表单回填，仅本机）。
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, urlsplit

from . import paths, singbox, store, sysinfo, transfer, updates
from .kernel import KernelManager
from .launcher import Launcher, LaunchError
from .proxy import (COUNTRY_LOCALE, ProxyError, ProxyManager, geo_via_proxy,
                    parse_proxy_link, test_connection)


def _follow_patch(tap: dict):
    """跟随代理解析：开了跟随且填了代理时，真实拨测一次出口地理信息，
    返回 (要写回的字段, 跟随结果说明)。没开跟随返回 ({}, None)。"""
    if not (tap.get("lang_follow") or tap.get("tz_follow")):
        return {}, None
    if not str(tap.get("proxy_link") or "").strip():
        return {}, {"failed": True, "error": "未填代理"}
    geo = geo_via_proxy(str(tap.get("proxy_link") or ""))
    if not geo.get("success"):
        return {}, {"failed": True, "error": str(geo.get("error") or "解析失败")[:60]}
    patch = {}
    if tap.get("tz_follow") and geo.get("timezone"):
        patch["timezone"] = geo["timezone"]
    if tap.get("lang_follow"):
        loc = COUNTRY_LOCALE.get(str(geo.get("country") or ""))
        if loc:
            patch["language"] = loc
    info = {"applied": patch, "ip": geo.get("ip") or "",
            "country": geo.get("country") or ""}
    return patch, info


class App:
    def __init__(self) -> None:
        paths.ensure_dirs()
        self.kernel = KernelManager()
        self.proxy = ProxyManager()
        self.launcher = Launcher(self.proxy, self.kernel)
        # 官方更新检测（只提示不强制）：后台线程查 GitHub，失败静默
        self.update_candidates: dict = {"chromium": None, "singbox": None, "app": None}
        self.singbox_updater = updates.SingboxUpdater()
        self.singbox_mgr = singbox.SingboxManager()
        self._check_thread: threading.Thread | None = None
        self.ui_lang = "zh"  # 界面语言（前端切换时同步，自检页跟随）
        self.ui_theme = None  # 界面主题（前端每次 applyTheme 时同步；边框层进程来读，None=页面还没报到）
        self.start_update_check()

    # ------------------------------------------------------------ 更新检测
    def start_update_check(self) -> None:
        if self._check_thread and self._check_thread.is_alive():
            return

        def work():
            try:
                info = updates.latest_chromium()
                cur = self.kernel.manifest["version"]
                if info and updates.is_newer(info["version"], cur):
                    self.update_candidates["chromium"] = info
            except Exception:  # noqa: BLE001 - 检测失败静默
                pass
            try:
                info = updates.latest_app()
                if info and updates.is_newer(info["version"], updates.__version__):
                    self.update_candidates["app"] = info
            except Exception:  # noqa: BLE001
                pass
            try:
                info = updates.latest_singbox()
                cur = updates.current_singbox_version()
                if info and updates.is_newer(info["version"], cur):
                    self.update_candidates["singbox"] = info
            except Exception:  # noqa: BLE001
                pass

        self._check_thread = threading.Thread(target=work, daemon=True)
        self._check_thread.start()

    def updates_view(self) -> dict:
        ch, sb = self.update_candidates["chromium"], self.update_candidates["singbox"]
        ap = self.update_candidates["app"]
        ch_cur = self.kernel.manifest["version"]
        ch_installed = bool(self.kernel.status().get("installed"))
        sb_cur = updates.current_singbox_version()
        return {
            "chromium": {
                "current": ch_cur,
                "latest": ch["version"] if ch else None,
                "installed": ch_installed,
                "known_bad": bool(ch) and updates.chromium_known_bad(ch["version"]),
                # 没装内核时不提示「更新」（安装流程自会装好内置版）
                "available": bool(ch) and ch_installed
                             and updates.is_newer(ch["version"], ch_cur),
            },
            "singbox": {
                "current": sb_cur,
                "latest": sb["version"] if sb else None,
                "size": int(sb["size"]) if sb else None,
                "available": bool(sb) and bool(sb_cur) and updates.is_newer(sb["version"], sb_cur),
                "state": self.singbox_updater.state,
            },
            "app": {
                "current": updates.__version__,
                "latest": ap["version"] if ap else None,
                "available": bool(ap),
                "url": ap["url"] if ap else "",
            },
        }

    # ------------------------------------------------------------ taps
    def tap_view(self, tap: dict, *, full: bool = False) -> dict:
        v = dict(tap)
        v["proxy_masked"] = store.mask_proxy(str(tap.get("proxy_link") or ""))
        if not full:
            v.pop("proxy_link", None)
        v.update(self.launcher.runtime(tap["id"]))
        return v

    def list_taps(self) -> list[dict]:
        return [self.tap_view(e) for e in store.list_taps()]

    # ------------------------------------------------------------ kernel import
    def import_kernel_from_temp(self, tmp_path: Path) -> dict:
        exe = self.kernel.import_zip(tmp_path)
        return {"installed": True, "exe": str(exe)}


def _read_multipart_file(handler: BaseHTTPRequestHandler) -> Path:
    """把 multipart 上传的文件字段流式落盘到临时文件，返回路径（调用方负责删除）。"""
    ctype = handler.headers.get("Content-Type", "")
    m = re.search(r"boundary=([^;]+)", ctype)
    if not m:
        raise ValueError("缺少 multipart boundary")
    boundary = m.group(1).strip().strip('"').encode()
    length = int(handler.headers.get("Content-Length") or 0)
    fd, tmp_name = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    tmp = Path(tmp_name)
    remaining = length
    started = False
    buf = b""
    with open(tmp, "wb") as out:
        while remaining > 0:
            chunk = handler.rfile.read(min(1 << 20, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            buf += chunk
            if not started:
                head_end = buf.find(b"\r\n\r\n")
                if head_end == -1:
                    continue
                buf = buf[head_end + 4:]
                started = True
            # 保留足够尾巴以便截掉结尾 boundary
            tail = b"\r\n--" + boundary
            if len(buf) > len(tail) + 8:
                cut = len(buf) - (len(tail) + 8)
                out.write(buf[:cut])
                buf = buf[cut:]
        if buf:
            tail = b"\r\n--" + boundary
            idx = buf.find(tail)
            out.write(buf[:idx] if idx != -1 else buf)
    if not started:
        tmp.unlink(missing_ok=True)
        raise ValueError("上传内容为空")
    return tmp


def make_handler(app: App):
    web_dir = paths.resource_dir() / "web"

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # 请求行（含框架自发的 501）落盘备查
            try:
                lp = paths.logs_dir() / "requests.log"
                if lp.exists() and lp.stat().st_size > 512 * 1024:
                    lp.write_text("", encoding="utf-8")
                with open(lp, "a", encoding="utf-8") as f:
                    f.write((fmt % args) + "\n")
            except Exception:  # noqa: BLE001 - 日志失败不影响服务
                pass

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_OPTIONS(self):
            self.send_response(200)
            self.send_header("Allow", "GET, POST, PUT, DELETE, HEAD, OPTIONS")
            self.send_header("Content-Length", "0")
            self.end_headers()

        # ---------- helpers
        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _ok(self, obj=None) -> None:
            self._json(200, {"ok": True, "data": obj})

        def _err(self, code: int, msg: str) -> None:
            self._json(code, {"ok": False, "error": msg})

        def _cache_body(self) -> None:
            """先把请求体整段读走缓存。任何分支若不读 body，残留字节会污染
            keep-alive 连接上的下一个请求（曾导致 POST start 后紧跟的 GET
            被拼成 '{}GET' 而报 501）。multipart 上传由其读取器自行消费，跳过。"""
            if "multipart/" in (self.headers.get("Content-Type") or ""):
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            self._cached_body = self.rfile.read(n) if 0 < n <= 64 * 1024 * 1024 else b""

        def _body_json(self) -> dict:
            raw = getattr(self, "_cached_body", None)
            if raw is None:
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b"{}"
            return json.loads(raw.decode("utf-8") or "{}")

        # ---------- routing
        def do_GET(self):
            path = urlsplit(self.path).path
            try:
                if path == "/api/health":
                    return self._ok({"app": "CilantroTab"})
                if path == "/api/ui-theme":
                    return self._ok({"theme": app.ui_theme})
                if path == "/api/kernel/status":
                    st = app.kernel.status()
                    st["singbox_version"] = updates.current_singbox_version()
                    return self._ok(st)
                if path == "/api/updates":
                    return self._ok(app.updates_view())
                if path == "/api/singbox/status":
                    return self._ok(app.singbox_mgr.status())
                if path == "/api/system":
                    info = sysinfo.system_info()
                    info["running"] = sum(1 for e in store.list_taps()
                                           if app.launcher.is_running(e["id"]))
                    return self._ok(info)
                m = re.match(r"^/ip/([\w-]+)$", path)
                if m:
                    tap = store.get_tap(m.group(1))
                    if tap is None:
                        return self._err(404, "环境不存在")
                    return self._ip_page(tap)
                m = re.match(r"^/api/exports/([^/]+)$", path)
                if m:
                    fname = Path(m.group(1)).name  # 只取文件名，防路径穿越
                    fp = transfer.exports_dir() / fname
                    if not fp.is_file():
                        return self._err(404, "导出文件不存在")
                    body = fp.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Disposition",
                                     f"attachment; filename*=UTF-8''{quote(fname)}")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if path == "/api/taps":
                    return self._ok(app.list_taps())
                m = re.match(r"^/api/taps/([\w-]+)$", path)
                if m:
                    tap = store.get_tap(m.group(1))
                    if tap is None:
                        return self._err(404, "环境不存在")
                    return self._ok(app.tap_view(tap, full=True))
                return self._static(path)
            except Exception as e:  # noqa: BLE001
                return self._err(500, str(e))

        def do_POST(self):
            self._cache_body()
            path = urlsplit(self.path).path
            try:
                if path == "/api/ui-lang":
                    lang = str(self._body_json().get("lang") or "zh")
                    app.ui_lang = lang if lang in ("zh", "en") else "zh"
                    return self._ok({"lang": app.ui_lang})
                if path == "/api/ui-theme":
                    t = str(self._body_json().get("theme") or "")
                    if t in ("light", "dark"):
                        app.ui_theme = t
                    return self._ok({"theme": app.ui_theme})
                if path == "/api/kernel/download":
                    started = app.kernel.start_download()
                    return self._ok({"started": started, **app.kernel.status()})
                if path == "/api/updates/check":
                    app.start_update_check()
                    return self._ok(app.updates_view())
                if path == "/api/updates/app/open":
                    ap = app.update_candidates["app"]
                    if not ap or not ap.get("url"):
                        return self._err(400, "当前没有可用的软件更新")
                    import webbrowser
                    webbrowser.open(ap["url"])
                    return self._ok({"opened": True})
                if path == "/api/kernel/update":
                    info = app.update_candidates["chromium"]
                    if not info:
                        return self._err(400, "当前没有可用的内核更新")
                    manifest = updates.candidate_chromium_manifest(info)
                    started = app.kernel.start_download(manifest)
                    return self._ok({"started": started, **app.kernel.status()})
                if path == "/api/singbox/download":
                    if not app.singbox_mgr.start_download():
                        return self._err(409, "sing-box 正在下载中")
                    return self._ok({"started": True})
                if path == "/api/singbox/import":
                    tmp = _read_multipart_file(self)
                    try:
                        data = tmp.read_bytes()
                    finally:
                        tmp.unlink(missing_ok=True)
                    return self._ok(app.singbox_mgr.import_zip(data))
                if path == "/api/singbox/update":
                    info = app.update_candidates["singbox"]
                    if not info:
                        return self._err(400, "当前没有可用的 sing-box 更新")
                    started = app.singbox_updater.start(info)
                    return self._ok({"started": started, **app.updates_view()})
                if path == "/api/kernel/import":
                    tmp = _read_multipart_file(self)
                    try:
                        return self._ok(app.import_kernel_from_temp(tmp))
                    finally:
                        tmp.unlink(missing_ok=True)
                if path == "/api/taps/export":
                    body = self._body_json()
                    out_path = str(body.get("path") or "").strip()
                    pkg = transfer.export_package(
                        [str(x) for x in body.get("ids") or []],
                        str(body.get("mode") or "config"),
                        app.launcher.is_running,
                        Path(out_path) if out_path else None)
                    return self._ok({"filename": pkg.name, "path": str(pkg)})
                if path == "/api/taps/delete":
                    body = self._body_json()
                    deleted = []
                    for tap_id in [str(x) for x in body.get("ids") or []]:
                        if store.get_tap(tap_id) is None:
                            continue
                        app.launcher.stop(tap_id)  # 运行中的先停再删
                        store.delete_tap(tap_id)
                        deleted.append(tap_id)
                    return self._ok({"deleted": deleted})
                if path == "/api/taps/import":
                    tmp = _read_multipart_file(self)
                    try:
                        created = transfer.import_package(tmp)
                    finally:
                        tmp.unlink(missing_ok=True)
                    return self._ok({"created": created})
                if path == "/api/taps":
                    tap = store.create_tap(self._body_json())
                    patch, finfo = _follow_patch(tap)
                    if patch:
                        tap = store.update_tap(tap["id"], patch)
                    view = app.tap_view(tap)
                    if finfo is not None:
                        view = view | {"follow": finfo}
                    return self._ok(view)
                if path == "/api/proxy/check":
                    body = self._body_json()
                    outbound = parse_proxy_link(str(body.get("link") or ""))
                    port = int(body.get("port") or store.PORT_BASE)
                    app.proxy.check_config(outbound, port)
                    return self._ok({"type": outbound.get("type"), "server": outbound.get("server"),
                                     "server_port": outbound.get("server_port")})
                if path == "/api/proxy/test":
                    body = self._body_json()
                    try:
                        outbound = parse_proxy_link(str(body.get("link") or ""))
                    except ValueError as e:
                        return self._ok({"success": False, "stage": "parse", "error": str(e)[:60]})
                    result = test_connection(outbound)
                    result["type"] = outbound.get("type")
                    return self._ok(result)
                m = re.match(r"^/api/taps/([\w-]+)/(start|stop)$", path)
                if m:
                    tap_id, action = m.group(1), m.group(2)
                    if store.get_tap(tap_id) is None:
                        return self._err(404, "环境不存在")
                    rt = app.launcher.start(tap_id) if action == "start" else app.launcher.stop(tap_id)
                    tap = store.get_tap(tap_id)
                    return self._ok(app.tap_view(tap) | rt)
                return self._err(404, "接口不存在")
            except (ValueError, KeyError) as e:
                return self._err(400, str(e))
            except (ProxyError, LaunchError) as e:
                return self._err(409, str(e))
            except Exception as e:  # noqa: BLE001
                return self._err(500, str(e))

        def do_PUT(self):
            self._cache_body()
            path = urlsplit(self.path).path
            try:
                m = re.match(r"^/api/taps/([\w-]+)$", path)
                if not m:
                    return self._err(404, "接口不存在")
                tap = store.update_tap(m.group(1), self._body_json())
                patch, finfo = _follow_patch(tap)
                if patch:
                    tap = store.update_tap(tap["id"], patch)
                view = app.tap_view(tap)
                if finfo is not None:
                    view = view | {"follow": finfo}
                return self._ok(view)
            except KeyError:
                return self._err(404, "环境不存在")
            except ValueError as e:
                return self._err(400, str(e))

        def do_DELETE(self):
            self._cache_body()
            path = urlsplit(self.path).path
            try:
                m = re.match(r"^/api/taps/([\w-]+)$", path)
                if not m:
                    return self._err(404, "接口不存在")
                tap_id = m.group(1)
                app.launcher.stop(tap_id)
                store.delete_tap(tap_id)
                return self._ok({"deleted": tap_id})
            except Exception as e:  # noqa: BLE001
                return self._err(500, str(e))

        # ---------- static
        def _ip_page(self, tap: dict):
            """环境起始页（指纹自检）：标题 = 环境名，页面内嵌该环境的期望指纹值。"""
            import html as html_mod
            tpl_path = web_dir / "ip.html"
            if not tpl_path.is_file():
                return self._err(404, "自检页模板缺失")
            tpl = tpl_path.read_text(encoding="utf-8")
            expect = {"name": tap.get("name", ""), "language": tap.get("language", ""),
                      "timezone": tap.get("timezone", ""), "platform": tap.get("platform", ""),
                      "brand": tap.get("brand", "")}
            page = tpl.replace("__TAP_NAME__", html_mod.escape(str(tap.get("name", ""))))
            page = page.replace("__TAP_JSON__", json.dumps(expect, ensure_ascii=False))
            page = page.replace("__UI_LANG__", app.ui_lang)
            self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")

        def _static(self, path: str):
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            if rel.startswith("static/"):
                rel = rel[len("static/"):]
            target = (web_dir / rel).resolve()
            if web_dir.resolve() not in target.parents and target != web_dir.resolve():
                return self._err(403, "禁止访问")
            if not target.is_file():
                return self._err(404, "文件不存在")
            ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            self._send(200, target.read_bytes(), ctype)

    return Handler


def serve(port: int = 60606) -> tuple[ThreadingHTTPServer, App]:
    app = App()
    app.launcher.ui_base = f"http://127.0.0.1:{port}"
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    httpd.daemon_threads = True
    return httpd, app
