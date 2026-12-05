"""本地控制台 HTTP 服务：只绑 127.0.0.1，无账号体系（本机单用户）。

API：
  GET    /api/health
  GET    /api/kernel/status            POST /api/kernel/download
  POST   /api/kernel/import            （multipart 文件上传，手动导入内核 zip）
  GET    /api/taps                     POST /api/taps
  GET    /api/taps/<id>                PUT /api/taps/<id>     DELETE /api/taps/<id>
  POST   /api/taps/<id>/start|stop
  GET    /api/taps/<id>/health         POST /api/taps/<id>/health/check → 环境体检（旁路，不拦启动）
  POST   /api/taps/export              {ids, mode} → 打包 .cttap；GET /api/exports/<文件名> 下载
  POST   /api/taps/import              （multipart 上传 .cttap，兼容旧 .ctenv，逐个生成新环境）
  POST   /api/proxy/check              {link, port?} → 解析 + sing-box check
  GET    /api/api-token                POST /api/api-token {action} → 令牌管理
环境视图带 exit（出口记录）、warnings（同代理/同出口提醒）、cdp（运行中且
环境开了 CDP 时的调试地址）。「启用 API」开关关时外部 /api/* 一律 403；
开时必须带 X-CT-Token 头（外部令牌），控制台页面用内部凭证不受开关影响。
列表接口只回脱敏代理摘要；单环境详情才带原始链接（供编辑表单回填，仅本机）。
"""
from __future__ import annotations

import hmac
import json
import mimetypes
import os
import re
import secrets as _secrets
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from . import health, paths, persona, proxycache, singbox, store, sysinfo, transfer, updates
from .kernel import KernelManager
from .launcher import Launcher, LaunchError
from .proxy import (COUNTRY_LOCALE, ProxyError, ProxyManager, geo_via_proxy,
                    link_info, parse_proxy_link, test_connection)


def probe_link(link: str, *, force: bool = False) -> dict | None:
    """取一条代理的出口记录：有新鲜缓存直接用，否则真实拨测一次并落盘。

    返回记录 dict（ok=False 表示拨测失败）；本地环境问题（如 sing-box 未
    安装，stage=start）不落盘、返回 None，避免把环境问题记成代理坏账。"""
    link = (link or "").strip()
    if not link:
        return None
    rec = proxycache.get(link)
    if rec is not None and not force and proxycache.is_fresh(rec):
        rec["_from_cache"] = True
        return rec
    try:
        info = link_info(link)
    except ValueError as e:
        rec = {"ok": False, "protocol": "", "encrypted": False,
               "error": str(e)[:60], "checked_at": int(time.time()),
               "source": "local"}
        return proxycache.put(link, rec)
    geo = geo_via_proxy(link)
    if not geo.get("success"):
        if geo.get("stage") == "start":
            return None
        rec = {"ok": False, "protocol": info["protocol"],
               "encrypted": info["encrypted"],
               "error": str(geo.get("error") or "拨测失败")[:60],
               "checked_at": int(time.time()), "source": "local"}
        return proxycache.put(link, rec)
    rec = {"ok": True, "ip": geo.get("ip") or "", "country": geo.get("country") or "",
           "region": geo.get("region") or "", "timezone": geo.get("timezone") or "",
           "protocol": info["protocol"], "encrypted": info["encrypted"],
           "checked_at": int(time.time()), "source": "local"}
    return proxycache.put(link, rec)


def compute_warnings(taps: list[dict], records: dict) -> dict:
    """同代理/同出口检测（纯比对本地数据，不联网）。

    返回 {tap_id: [warning,...]}，warning 含 type 与 with（涉及的环境名）：
    same_link 链接完全相同 | same_exit 不同链接但实测出口 IP 相同 |
    direct_shared 多个环境都没填代理、共用本机 IP。"""
    by_link: dict[str, list[dict]] = {}
    by_ip: dict[str, list[dict]] = {}
    direct: list[dict] = []
    for t in taps:
        link = str(t.get("proxy_link") or "").strip()
        if link:
            by_link.setdefault(link, []).append(t)
            rec = records.get(link)
            if rec and rec.get("ok") and rec.get("ip"):
                by_ip.setdefault(str(rec["ip"]), []).append(t)
        else:
            direct.append(t)
    out: dict[str, list[dict]] = {}
    for t in taps:
        tid = str(t.get("id"))
        link = str(t.get("proxy_link") or "").strip()
        ws: list[dict] = []
        if link:
            same = [x for x in by_link.get(link, []) if x.get("id") != tid]
            if same:
                ws.append({"type": "same_link",
                           "with": [str(x.get("name") or "") for x in same]})
            rec = records.get(link)
            if rec and rec.get("ok") and rec.get("ip"):
                others = [x for x in by_ip.get(str(rec["ip"]), [])
                          if x.get("id") != tid
                          and str(x.get("proxy_link") or "").strip() != link]
                if others:
                    ws.append({"type": "same_exit", "ip": str(rec["ip"]),
                               "with": [str(x.get("name") or "") for x in others]})
        elif len(direct) > 1:
            ws.append({"type": "direct_shared",
                       "with": [str(x.get("name") or "") for x in direct
                                if x.get("id") != tid]})
        if ws:
            out[tid] = ws
    return out


def _follow_patch(tap: dict):
    """跟随代理解析：开了跟随且填了代理时，取出口记录（有新鲜缓存免拨测，
    否则真实拨测一次），返回 (要写回的字段, 跟随结果说明)。
    没开跟随返回 ({}, None)。"""
    if not (tap.get("lang_follow") or tap.get("tz_follow")):
        return {}, None
    link = str(tap.get("proxy_link") or "").strip()
    if not link:
        return {}, {"failed": True, "error": "未填代理"}
    rec = probe_link(link)
    if rec is None:
        return {}, {"failed": True, "error": "本地代理组件未就绪"}
    if not rec.get("ok"):
        return {}, {"failed": True, "error": str(rec.get("error") or "解析失败")[:60]}
    patch = {}
    if tap.get("tz_follow") and rec.get("timezone"):
        patch["timezone"] = rec["timezone"]
    if tap.get("lang_follow"):
        loc = COUNTRY_LOCALE.get(str(rec.get("country") or ""))
        if loc:
            patch["language"] = loc
    info = {"applied": patch, "ip": rec.get("ip") or "",
            "country": rec.get("country") or "",
            "cached": bool(rec.get("_from_cache"))}
    return patch, info


# ------------------------------------------------------------ API 令牌
def _api_settings_file() -> Path:
    return paths.app_home() / "api_settings.json"


def load_api_settings() -> dict:
    """API 设置：api_enabled 是「启用 API」总开关（关 = 外部调用一律拒绝）；
    token 是给外部程序 / Agent 的令牌（开关开时调用必须带它）；
    internal 是控制台页面自己的内部凭证（不出现在界面上，页面请求靠它
    穿过闸门，与开关状态无关）。旧版 {enabled, token} 自动迁移。"""
    try:
        data = json.loads(_api_settings_file().read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {"api_enabled": bool(data.get("api_enabled", data.get("enabled"))),
                    "token": str(data.get("token") or ""),
                    "internal": str(data.get("internal") or "")}
    except (OSError, ValueError):
        pass
    return {"api_enabled": False, "token": "", "internal": ""}


def ensure_api_settings() -> dict:
    """启动时调用：外部令牌与内部凭证缺失则生成并落盘，保证随时可用。"""
    s = load_api_settings()
    changed = False
    if not s["token"]:
        s["token"] = new_api_token()
        changed = True
    if not s["internal"]:
        s["internal"] = new_api_token()
        changed = True
    if changed:
        save_api_settings(s)
    return s


def save_api_settings(s: dict) -> None:
    paths.ensure_dirs()
    f = _api_settings_file()
    tmp = f.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
    tmp.replace(f)


def new_api_token() -> str:
    return _secrets.token_hex(16)


# ------------------------------------------------------------ 分组 / 标签注册表
TAG_COLORS = ("purple", "green", "cyan", "orange", "gray", "red")


def _labels_file() -> Path:
    return paths.app_home() / "labels.json"


def load_labels() -> dict:
    """分组/标签注册表：新建但还没被任何环境使用的分组也要留住，
    标签带颜色。结构 {groups: [name], tags: [{name, color}]}；
    文件缺失/损坏回空表，不挡启动。"""
    out: dict = {"groups": [], "tags": []}
    try:
        data = json.loads(_labels_file().read_text(encoding="utf-8"))
    except Exception:
        return out
    if not isinstance(data, dict):
        return out
    seen_g = set()
    for g in data.get("groups") or []:
        name = str(g or "").strip()[:32]
        if name and name not in seen_g:
            seen_g.add(name)
            out["groups"].append(name)
    seen_t = set()
    for item in data.get("tags") or []:
        if isinstance(item, dict):
            name = str(item.get("name") or "").strip()[:24]
            color = str(item.get("color") or "purple")
        else:
            name, color = str(item or "").strip()[:24], "purple"
        if name and name not in seen_t:
            seen_t.add(name)
            out["tags"].append({"name": name,
                                "color": color if color in TAG_COLORS else "purple"})
    return out


def save_labels(data: dict) -> None:
    paths.ensure_dirs()
    f = _labels_file()
    tmp = f.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)


def add_label_group(name: str) -> dict:
    data = load_labels()
    name = str(name or "").strip()[:32]
    if name and name not in data["groups"]:
        data["groups"].append(name)
        save_labels(data)
    return data


def add_label_tag(name: str, color: str) -> dict:
    data = load_labels()
    name = str(name or "").strip()[:24]
    color = color if color in TAG_COLORS else "purple"
    if name:
        for t in data["tags"]:
            if t["name"] == name:
                t["color"] = color
                break
        else:
            data["tags"].append({"name": name, "color": color})
        save_labels(data)
    return data


class App:
    def __init__(self) -> None:
        paths.ensure_dirs()
        try:
            ensure_api_settings()
        except Exception:  # noqa: BLE001 - 令牌文件异常不挡启动
            pass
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
        self.local_base = ""  # 本机控制台地址（serve 时注入；指纹信号量测要落在一个真实页面上读信号）
        # 指纹信号量测队列：目录外的组合（手填种子/导入/老环境）逐个量一次并记录
        self._measure_lock = threading.Lock()
        self._measure_inflight: set[str] = set()
        self._measure_queue: list[str] = []
        self._measure_thread: threading.Thread | None = None
        self.start_update_check()

    # ------------------------------------------------------------ 指纹信号量测
    def ensure_measuring(self, tap: dict) -> None:
        """指纹信号处于 checking 的环境排进量测队列（单线程逐个量，不抢资源）。"""
        p = tap.get("persona") or {}
        if p.get("status") != "checking":
            return
        with self._measure_lock:
            if tap["id"] in self._measure_inflight:
                return
            self._measure_inflight.add(tap["id"])
            self._measure_queue.append(tap["id"])
            if self._measure_thread is None or not self._measure_thread.is_alive():
                self._measure_thread = threading.Thread(
                    target=self._measure_worker, daemon=True)
                self._measure_thread.start()

    def _measure_worker(self) -> None:
        while True:
            with self._measure_lock:
                if not self._measure_queue:
                    return
                tap_id = self._measure_queue.pop(0)
            try:
                tap = store.get_tap(tap_id)
                if tap and (tap.get("persona") or {}).get("status") == "checking":
                    seed0 = tap.get("seed")
                    src = (tap.get("persona") or {}).get("source") or "measured"
                    try:
                        sig = persona.measure_tap(tap, self.local_base or "http://127.0.0.1:60606/")
                    except Exception:  # noqa: BLE001 - 量不到不挡使用，记为未量测
                        sig = None
                    cur = store.get_tap(tap_id)
                    # 期间被改过种子/又进了 checking：以最新状态为准，不覆盖
                    if (cur and cur.get("seed") == seed0
                            and (cur.get("persona") or {}).get("status") == "checking"):
                        if sig:
                            store.set_persona(tap_id, {
                                **sig, "source": src, "status": "ready",
                                "since": int(time.time())})
                        else:
                            store.set_persona(tap_id, {
                                "gpu": "", "mem": 0, "audio": "", "cores": 0,
                                "source": "unmeasured", "status": "ready",
                                "since": int(time.time())})
            except Exception:  # noqa: BLE001
                pass
            finally:
                with self._measure_lock:
                    self._measure_inflight.discard(tap_id)

    def sweep_personas(self) -> None:
        """启动巡检：老环境（无指纹信号记录）与上次没量完的环境，逐个量测记录。

        只量不改：老环境的种子一个都不动，量到的组合记录在案，
        之后自动分配会避开它们。
        """
        try:
            for tap in store.list_taps():
                if tap.get("persona") is None:
                    store.set_persona(tap["id"], {
                        "status": "checking", "source": "legacy",
                        "since": int(time.time())})
                    tap = store.get_tap(tap["id"]) or tap
                self.ensure_measuring(tap)
        except Exception:  # noqa: BLE001
            pass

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
    def _warn_ctx(self) -> dict:
        """同出口检测的上下文：全部环境对全部出口记录的警告映射。"""
        return compute_warnings(store.list_taps(), proxycache.all_records())

    def tap_view(self, tap: dict, *, full: bool = False,
                 warn_ctx: dict | None = None,
                 health_ctx: dict | None = None) -> dict:
        v = dict(tap)
        link = str(tap.get("proxy_link") or "").strip()
        v["proxy_masked"] = store.mask_proxy(link)
        if not full:
            v.pop("proxy_link", None)
        v.update(self.launcher.runtime(tap["id"]))
        rec = proxycache.get(link) if link else None
        if rec is not None:
            v["exit"] = {k: rec.get(k) for k in
                         ("ok", "ip", "country", "region", "timezone", "protocol",
                          "encrypted", "checked_at", "source", "error")}
        else:
            v["exit"] = None
        ctx = warn_ctx if warn_ctx is not None else self._warn_ctx()
        v["warnings"] = ctx.get(str(tap.get("id")), [])
        v["persona_status"] = persona.effective_status(tap)
        hv = health.view(tap, cmap=health_ctx)
        v["health_summary"] = hv["summary"]
        v["health_checked_at"] = hv["checked_at"]
        v["health_top"] = hv.get("top")
        if full:
            v["health"] = hv
        return v

    def list_taps(self) -> list[dict]:
        taps = store.list_taps()
        ctx = compute_warnings(taps, proxycache.all_records())
        cmap = health.collision_map(taps)
        return [self.tap_view(e, warn_ctx=ctx, health_ctx=cmap) for e in taps]

    # ------------------------------------------------------------ 环境体检
    def run_health_check(self, tap: dict) -> dict:
        """手动体检：拨测出口 → 对齐比对 → WebRTC 实测，落盘后返回体检视图。

        全程旁路：只写体检记录，不改环境任何设置，不影响启动。
        """
        now = int(time.time())
        rec = health.normalize_record(tap.get("health"))
        link = str(tap.get("proxy_link") or "").strip()
        if link:
            probe = probe_link(link, force=True)
        else:
            probe = health.direct_probe()
        health.apply_probe(rec, probe, now)
        rec["items"]["align"] = health.compute_align(tap, rec.get("exit"), now)
        exit_ip = (rec.get("exit") or {}).get("ip") or ""
        try:
            rec["items"]["webrtc"] = health.measure_webrtc(
                tap, self.local_base, exit_ip)
        except Exception as e:  # noqa: BLE001 - 测不成记未检测，不让体检整体失败
            rec["items"]["webrtc"] = {
                "status": "unknown",
                "detail": ("WebRTC 检测未完成：" + str(e))[:70],
                "at": int(time.time()), "code": "webrtc_error",
                "args": {"error": str(e)[:50]}}
        rec["checked_at"] = int(time.time())
        store.update_tap(tap["id"], {"health": rec})
        fresh = store.get_tap(tap["id"])
        return health.view(fresh, all_taps=store.list_taps())

    def health_after_start(self, tap_id: str) -> None:
        """启动后后台补体检（不挡启动、不弹窗）：有新鲜出口记录就顺带更新
        出口/对齐两项；WebRTC 超过 24 小时没测过就后台实测一次。"""
        try:
            tap = store.get_tap(tap_id)
            if tap is None:
                return
            now = int(time.time())
            rec = health.normalize_record(tap.get("health"))
            changed = False
            link = str(tap.get("proxy_link") or "").strip()
            prec = proxycache.get(link) if link else None
            if prec and prec.get("ok"):
                health.apply_probe(rec, prec, now)
                rec["items"]["align"] = health.compute_align(
                    tap, rec.get("exit"), now)
                changed = True
            w = (rec.get("items") or {}).get("webrtc") or {}
            if now - int(w.get("at") or 0) > 24 * 3600:
                exit_ip = (rec.get("exit") or {}).get("ip") or ""
                try:
                    rec["items"]["webrtc"] = health.measure_webrtc(
                        tap, self.local_base, exit_ip)
                except Exception:  # noqa: BLE001
                    rec["items"]["webrtc"] = {
                        "status": "unknown", "detail": "WebRTC 检测未完成",
                        "at": now, "code": "webrtc_error", "args": {}}
                changed = True
            if changed:
                rec["checked_at"] = now
                store.update_tap(tap_id, {"health": rec})
        except Exception:  # noqa: BLE001 - 后台体检失败静默
            pass

    def ensure_probe(self, tap: dict) -> dict | None:
        """保存/启动时顺带验代理：该环境的代理没有新鲜出口记录时拨测一次。"""
        link = str(tap.get("proxy_link") or "").strip()
        if not link:
            return None
        return probe_link(link)

    # ------------------------------------------------------------ kernel import
    def import_kernel_from_temp(self, tmp_path: Path) -> dict:
        exe = self.kernel.import_zip(tmp_path)
        return {"installed": True, "exe": str(exe)}


def resolve_tap_ref(ref: str) -> str | None:
    """把路径里的环境引用解析成内部 id：纯数字（或 #N）按环境编号查，
    其余按 id 查。查不到返回 None。编号是固定序号，删后不复用，
    所以拿编号寻址不会指错环境。"""
    r = str(ref or "").strip()
    if re.fullmatch(r"#?\d+", r):
        tap = store.get_tap_by_num(int(r.lstrip("#")))
        return tap["id"] if tap else None
    tap = store.get_tap(r)
    return tap["id"] if tap else None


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

        def _auth_check(self, path: str):
            """API 闸门。返回 None 表示放行，否则返回 (状态码, 提示)。
            控制台页面用内部凭证（internal）调用，与「启用 API」开关无关；
            外部程序 / Agent 用界面上显示的令牌：开关关 → 一律 403 并提示
            去开开关；开关开 → 没带对令牌 401 并提示去向用户索取。
            健康检查与主题同步豁免（边框层要用、低敏感）。"""
            if not path.startswith("/api/"):
                return None
            if path in ("/api/health", "/api/ui-theme"):
                return None
            s = load_api_settings()
            given = self.headers.get("X-CT-Token") or ""
            if not given:
                from urllib.parse import parse_qs, urlsplit as _us
                given = (parse_qs(_us(self.path).query).get("token") or [""])[0]
            if s["internal"] and hmac.compare_digest(given, s["internal"]):
                self._auth_kind = "internal"
                return None
            if s["token"] and hmac.compare_digest(given, s["token"]):
                self._auth_kind = "external"
                if s["api_enabled"]:
                    return None
                return (403, "CilantroTab 本地 API 未启用：请让用户在主界面侧栏"
                             "「本地 API（Agent 接入）」打开「启用 API」开关。"
                             " The API is disabled: ask the user to turn on the"
                             " API switch in CilantroTab's sidebar (Local API).")
            self._auth_kind = ""
            if not s["api_enabled"]:
                return (403, "CilantroTab 本地 API 未启用：请让用户在主界面侧栏"
                             "「本地 API（Agent 接入）」打开「启用 API」开关，"
                             "并把令牌提供给你。 The API is disabled: ask the user"
                             " to turn on the API switch in CilantroTab's sidebar"
                             " (Local API) and give you the token.")
            return (401, "API 令牌无效或缺失：请向用户索取 CilantroTab 侧栏"
                         "「本地 API」里显示的令牌，并在请求头带上 X-CT-Token。"
                         " Invalid or missing token: ask the user for the token"
                         " shown in CilantroTab's sidebar and send it as the"
                         " X-CT-Token header.")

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
            path = unquote(urlsplit(self.path).path)
            gate = self._auth_check(path)
            if gate is not None:
                return self._err(gate[0], gate[1])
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
                if path == "/api/api-token":
                    s = load_api_settings()
                    return self._ok({"enabled": s["api_enabled"],
                                     "token_hint": ("…" + s["token"][-4:]) if s["token"] else ""})
                if path == "/api/labels":
                    return self._ok(load_labels())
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
                m = re.match(r"^/api/taps/([\w#-]+)/health$", path)
                if m:
                    rid = resolve_tap_ref(m.group(1))
                    tap = store.get_tap(rid) if rid else None
                    if tap is None:
                        return self._err(404, "环境不存在")
                    return self._ok({"health": health.view(
                        tap, all_taps=store.list_taps())})
                m = re.match(r"^/api/taps/([\w#-]+)$", path)
                if m:
                    rid = resolve_tap_ref(m.group(1))
                    tap = store.get_tap(rid) if rid else None
                    if tap is None:
                        return self._err(404, "环境不存在")
                    return self._ok(app.tap_view(tap, full=True))
                return self._static(path)
            except Exception as e:  # noqa: BLE001
                return self._err(500, str(e))

        def do_POST(self):
            self._cache_body()
            path = unquote(urlsplit(self.path).path)
            gate = self._auth_check(path)
            if gate is not None:
                return self._err(gate[0], gate[1])
            try:
                if path == "/api/labels/group":
                    name = str(self._body_json().get("name") or "").strip()
                    if not name:
                        return self._err(400, "分组名不能为空")
                    return self._ok(add_label_group(name))
                if path == "/api/labels/tag":
                    body = self._body_json()
                    name = str(body.get("name") or "").strip()
                    if not name:
                        return self._err(400, "标签名不能为空")
                    return self._ok(add_label_tag(name, str(body.get("color") or "purple")))
                if path == "/api/ui-lang":
                    lang = str(self._body_json().get("lang") or "zh")
                    app.ui_lang = lang if lang in ("zh", "en") else "zh"
                    return self._ok({"lang": app.ui_lang})
                if path == "/api/ui-theme":
                    t = str(self._body_json().get("theme") or "")
                    if t in ("light", "dark"):
                        app.ui_theme = t
                    return self._ok({"theme": app.ui_theme})
                if path == "/api/api-token":
                    action = str(self._body_json().get("action") or "")
                    s = load_api_settings()
                    if action == "enable":
                        if not s["token"]:
                            s["token"] = new_api_token()
                        s["api_enabled"] = True
                    elif action == "disable":
                        s["api_enabled"] = False
                    elif action == "regen":
                        s["token"] = new_api_token()
                    elif action == "reveal":
                        # 完整令牌只发给控制台自己（内部凭证持有者），供复制按钮用
                        if getattr(self, "_auth_kind", "") != "internal":
                            return self._err(403, "仅控制台可读取完整令牌")
                        return self._ok({"enabled": s["api_enabled"], "token": s["token"]})
                    else:
                        return self._err(400, "action 只能是 enable / disable / regen / reveal")
                    save_api_settings(s)
                    return self._ok({"enabled": s["api_enabled"], "token": s["token"]})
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
                        [resolve_tap_ref(str(x)) or str(x) for x in body.get("ids") or []],
                        str(body.get("mode") or "config"),
                        app.launcher.is_running,
                        Path(out_path) if out_path else None)
                    return self._ok({"filename": pkg.name, "path": str(pkg)})
                if path == "/api/taps/delete":
                    body = self._body_json()
                    deleted = []
                    for ref in [str(x) for x in body.get("ids") or []]:
                        tap_id = resolve_tap_ref(ref)
                        if tap_id is None:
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
                    for _t in created or []:
                        app.ensure_measuring(_t)
                    return self._ok({"created": created})
                if path == "/api/taps":
                    tap = store.create_tap(self._body_json())
                    patch, finfo = _follow_patch(tap)
                    if patch:
                        tap = store.update_tap(tap["id"], patch)
                    app.ensure_probe(tap)
                    app.ensure_measuring(tap)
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
                    link = str(body.get("link") or "")
                    try:
                        outbound = parse_proxy_link(link)
                    except ValueError as e:
                        return self._ok({"success": False, "stage": "parse", "error": str(e)[:60]})
                    result = test_connection(outbound)
                    result["type"] = outbound.get("type")
                    result["server"] = outbound.get("server") or ""
                    result["server_port"] = outbound.get("server_port") or 0
                    if result.get("success"):
                        # 手动测试的结果顺手刷新出口缓存，同代理检测跟着受益
                        try:
                            info = link_info(link)
                            proxycache.put(link, {
                                "ok": True, "ip": result.get("ip") or "",
                                "country": result.get("country") or "",
                                "region": result.get("region") or "",
                                "timezone": result.get("timezone") or "",
                                "protocol": info["protocol"],
                                "encrypted": info["encrypted"],
                                "checked_at": int(time.time()), "source": "local"})
                        except ValueError:
                            pass
                    return self._ok(result)
                m = re.match(r"^/api/taps/([\w#-]+)/health/check$", path)
                if m:
                    tap_id = resolve_tap_ref(m.group(1))
                    tap0 = store.get_tap(tap_id) if tap_id else None
                    if tap0 is None:
                        return self._err(404, "环境不存在")
                    return self._ok({"health": app.run_health_check(tap0)})
                m = re.match(r"^/api/taps/([\w#-]+)/(start|stop)$", path)
                if m:
                    tap_id, action = resolve_tap_ref(m.group(1)), m.group(2)
                    tap0 = store.get_tap(tap_id) if tap_id else None
                    if tap0 is None:
                        return self._err(404, "环境不存在")
                    # 指纹信号还在 checking 的环境不许启动（种子未定案，先开会翻车）；
                    # 超过 10 秒硬上限自动放行，effective_status 已处理
                    if action == "start" and persona.effective_status(tap0) == "checking":
                        if (tap0.get("persona") or {}).get("source") == "legacy":
                            return self._err(409, "环境载入中，请稍候")
                        return self._err(409, "环境创建中，请稍候")
                    # 外部调用（Agent）：启动前先拨测一次，结果随响应返回，
                    # 由调用方自行判断；控制台（内部凭证）不走这里，界面自己拨测
                    probe_rec = None
                    if action == "start" and getattr(self, "_auth_kind", "") == "external":
                        link0 = str(tap0.get("proxy_link") or "").strip()
                        if link0:
                            probe_rec = probe_link(link0)
                    rt = app.launcher.start(tap_id) if action == "start" else app.launcher.stop(tap_id)
                    if action == "start":
                        # 出口记录缺失/过期时后台补测，不挡启动响应
                        link = str(tap0.get("proxy_link") or "").strip()
                        if link and not proxycache.is_fresh(proxycache.get(link)):
                            threading.Thread(target=probe_link, args=(link,),
                                             daemon=True).start()
                        # 启动后后台补体检（出口/对齐顺带更新，WebRTC 过期才实测）
                        threading.Thread(target=app.health_after_start,
                                         args=(tap_id,), daemon=True).start()
                    tap = store.get_tap(tap_id)
                    resp = app.tap_view(tap) | rt
                    if probe_rec is not None:
                        resp["probe"] = {k: probe_rec.get(k) for k in
                                         ("ok", "ip", "country", "region", "timezone",
                                          "protocol", "encrypted", "checked_at", "error")}
                    return self._ok(resp)
                return self._err(404, "接口不存在")
            except (ValueError, KeyError) as e:
                return self._err(400, str(e))
            except (ProxyError, LaunchError) as e:
                return self._err(409, str(e))
            except Exception as e:  # noqa: BLE001
                return self._err(500, str(e))

        def do_PUT(self):
            self._cache_body()
            path = unquote(urlsplit(self.path).path)
            gate = self._auth_check(path)
            if gate is not None:
                return self._err(gate[0], gate[1])
            try:
                m = re.match(r"^/api/taps/([\w#-]+)$", path)
                if not m:
                    return self._err(404, "接口不存在")
                rid = resolve_tap_ref(m.group(1))
                if rid is None:
                    return self._err(404, "环境不存在")
                tap = store.update_tap(rid, self._body_json())
                patch, finfo = _follow_patch(tap)
                if patch:
                    tap = store.update_tap(tap["id"], patch)
                app.ensure_probe(tap)
                app.ensure_measuring(tap)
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
            path = unquote(urlsplit(self.path).path)
            gate = self._auth_check(path)
            if gate is not None:
                return self._err(gate[0], gate[1])
            try:
                m = re.match(r"^/api/taps/([\w#-]+)$", path)
                if not m:
                    return self._err(404, "接口不存在")
                tap_id = resolve_tap_ref(m.group(1))
                if tap_id is None:
                    return self._err(404, "环境不存在")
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
            cdp = {"enabled": bool(tap.get("cdp_enabled")), "ws": "", "http": ""}
            try:
                info = (app.launcher.runtime(tap["id"]) or {}).get("cdp") or {}
                if cdp["enabled"] and info.get("port"):
                    for _ in range(12):  # ws 地址由后台线程回填，最多等 ~1.8 秒
                        if info.get("ws"):
                            break
                        time.sleep(0.15)
                        info = (app.launcher.runtime(tap["id"]) or {}).get("cdp") or {}
                    cdp["ws"] = info.get("ws") or ""
                    cdp["http"] = info.get("http") or ""
            except Exception:  # noqa: BLE001
                pass
            page = tpl.replace("__TAP_NAME__", html_mod.escape(str(tap.get("name", ""))))
            page = page.replace("__TAP_JSON__", json.dumps(expect, ensure_ascii=False))
            page = page.replace("__CDP_JSON__", json.dumps(cdp, ensure_ascii=False))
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


def _backfill_exits() -> None:
    """存量环境一次性补测：已有环境用到的代理若从没测过出口，后台并发
    补齐记录（只补缺的，不重复拨测）。sing-box 未装时跳过。"""
    try:
        if paths.singbox_bin() is None:
            return
        links = {str(t.get("proxy_link") or "").strip()
                 for t in store.list_taps()}
        missing = [l for l in links if l and proxycache.get(l) is None]
        if not missing:
            return
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=3) as ex:
            list(ex.map(probe_link, missing))
    except Exception:  # noqa: BLE001 - 补测失败不影响服务启动
        pass


def serve(port: int = 60606) -> tuple[ThreadingHTTPServer, App]:
    app = App()
    app.launcher.ui_base = f"http://127.0.0.1:{port}"
    app.local_base = f"http://127.0.0.1:{port}/"
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    httpd.daemon_threads = True
    threading.Thread(target=_backfill_exits, daemon=True).start()
    threading.Thread(target=app.sweep_personas, daemon=True).start()
    return httpd, app
