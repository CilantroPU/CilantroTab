"""Chromium 进程管理：按环境配置拼 fingerprint-chromium 启动参数，启停单个环境。

指纹参数（fingerprint-chromium 官方参数集）：
--fingerprint=种子 --fingerprint-platform=windows|macos|linux
--fingerprint-platform-version= --fingerprint-brand= --lang= --timezone=
窗口/DPR 用 --window-size / --start-maximized 与 --force-device-scale-factor。
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import threading
import time
from pathlib import Path

from . import cdp, kernel as kernel_mod
from . import paths, store, winjob
from .proxy import ProxyManager, parse_proxy_link
from .transfer import PENDING_COOKIES


class LaunchError(RuntimeError):
    pass


def build_args(tap: dict, exe: str, proxy_port: int | None) -> list[str]:
    args = [
        exe,
        f"--user-data-dir={store.profile_dir(tap['id'])}",
        f"--fingerprint={tap['seed']}",
        f"--fingerprint-platform={tap['platform']}",
        f"--lang={tap['language']}",
        f"--timezone={tap['timezone']}",
        "--no-first-run",
        "--no-default-browser-check",
        "--hide-crash-restore-bubble",
        "--disable-session-crashed-bubble",
        "--disable-crashpad",
        "--disable-crash-reporter",
        "--restore-last-session",
    ]
    # 硬件加速：on=真显卡渲染；default/off=软件渲染（现状，带 SwiftShader 兜底 WebGL）
    if tap.get("gpu_accel") != "on":
        args += ["--disable-gpu", "--enable-unsafe-swiftshader"]
    # WebRTC 策略：限制 WebRTC 的网络候选，防真实/局域网 IP 泄露
    _wrtc = tap.get("webrtc_policy") or "default"
    if _wrtc == "public":
        args.append("--force-webrtc-ip-handling-policy=default_public_interface_only")
    elif _wrtc == "noudp":
        args.append("--force-webrtc-ip-handling-policy=disable_non_proxied_udp")
    # 硬件噪音：未勾选的项进 --disable-spoofing 名单（内核参数 font/audio/canvas/clientrects/gpu）
    spoof_off = []
    if not tap.get("noise_webgl", True):
        spoof_off.append("gpu")
    if not tap.get("noise_canvas", True):
        spoof_off.append("canvas")
    if not tap.get("noise_audio", True):
        spoof_off.append("audio")
    if not tap.get("noise_clientrects", True):
        spoof_off.append("clientrects")
    if not tap.get("noise_font", True):
        spoof_off.append("font")
    if spoof_off:
        args.append("--disable-spoofing=" + ",".join(spoof_off))
    # CPU 核数：0=跟随种子随机，>0 精确指定（148 内核实测有效）
    try:
        cores = int(tap.get("cpu_cores") or 0)
    except (TypeError, ValueError):
        cores = 0
    if cores > 0:
        args.append(f"--fingerprint-hardware-concurrency={cores}")
    if tap.get("disable_webgpu"):
        # 关掉 WebGPU 服务与不安全（软件）WebGPU 路径；navigator.gpu 对象本身
        # Chromium 没有开关可摘，商业版是改源码做到的
        args += ["--disable-features=WebGPU", "--disable-unsafe-webgpu"]
    if tap.get("platform_version"):
        args.append(f"--fingerprint-platform-version={tap['platform_version']}")
    if tap.get("brand"):
        args.append(f"--fingerprint-brand={tap['brand']}")
    dpr = float(tap.get("dpr") or 1.0)
    if dpr != 1.0:
        args.append(f"--force-device-scale-factor={dpr}")
    window = str(tap.get("window") or "maximized")
    if window == "maximized":
        args.append("--start-maximized")
    elif "x" in window:
        args.append(f"--window-size={window.replace('x', ',')}")
    if proxy_port:
        args.append(f"--proxy-server=socks5://127.0.0.1:{proxy_port}")
        # 本地地址（控制台/自检页）永远直连，不绕代理
        sep = ";" if os.name == "nt" else ","
        args.append(f"--proxy-bypass-list=127.0.0.1{sep}localhost")
    extra = str(tap.get("extra_flags") or "").strip()
    if extra:
        args.extend(shlex.split(extra, posix=os.name != "nt"))
    return args


def _accept_chain(lang: str) -> str:
    """语言偏好链：本体 + 母语回退（非英语时）+ en-US + en，去重保序。"""
    parts: list[str] = []
    base = lang.split("-")[0]
    for cand in (lang, base if base not in ("en", lang) else "", "en-US", "en"):
        if cand and cand not in parts:
            parts.append(cand)
    return ",".join(parts)


def _apply_launch_prefs(tap_id: str, tap: dict) -> None:
    """启动前把两项偏好写进档案 Preferences（与已有配置合并，写坏不挡启动）：

    - Do Not Track 三态 -> enable_do_not_track（default 时不动这一项）；
    - 语言 -> intl.accept_languages 链。内核语言包不全（例如没有 en-SG 的
      pak，--lang 会被回退成别的英语变体），而 navigator.language 以此
      偏好为准——写了它，冷门地区语言也能报得对。
    """
    try:
        import json
        prefs_path = store.profile_dir(tap_id) / "Default" / "Preferences"
        prefs: dict = {}
        if prefs_path.is_file():
            try:
                prefs = json.loads(prefs_path.read_text(encoding="utf-8"))
                if not isinstance(prefs, dict):
                    prefs = {}
            except (OSError, ValueError):
                prefs = {}
        changed = False
        mode = tap.get("dnt") or "default"
        if mode in ("on", "off") and prefs.get("enable_do_not_track") is not (mode == "on"):
            prefs["enable_do_not_track"] = (mode == "on")
            changed = True
        lang = str(tap.get("language") or "").strip()
        if lang:
            chain = _accept_chain(lang)
            intl = prefs.get("intl")
            if not isinstance(intl, dict):
                intl = {}
            # 两个键都要写：已有档案里内核会留 selected_languages（按 UI 语言
            # 解析出的回退值），只写 accept_languages 会被它盖过去（实测）。
            if intl.get("accept_languages") != chain or intl.get("selected_languages") != chain:
                intl["accept_languages"] = chain
                intl["selected_languages"] = chain
                prefs["intl"] = intl
                changed = True
        if not changed:
            return
        prefs_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = prefs_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
        tmp.replace(prefs_path)
    except Exception:  # noqa: BLE001 - 写配置失败不影响启动
        pass


class Launcher:
    def __init__(self, proxy_mgr: ProxyManager, kernel_mgr: kernel_mod.KernelManager) -> None:
        self.proxy = proxy_mgr
        self.kernel = kernel_mgr
        self.ui_base = ""  # 控制台地址（如 http://127.0.0.1:60606），由 server.serve 注入，用于起始页
        self._procs: dict[str, subprocess.Popen] = {}
        self._started: dict[str, float] = {}
        self._cdp: dict[str, dict] = {}  # tap_id -> {"port": int, "ws": str|None}
        self._lock = threading.RLock()

    def _reap_locked(self, tap_id: str) -> None:
        """浏览器进程已自行退出时，顺手回收它的 sing-box（调用方须持锁）。"""
        p = self._procs.get(tap_id)
        if p is not None and p.poll() is not None:
            self._procs.pop(tap_id, None)
            self._started.pop(tap_id, None)
            self._cdp.pop(tap_id, None)
            self.proxy.stop(tap_id)

    def is_running(self, tap_id: str) -> bool:
        with self._lock:
            self._reap_locked(tap_id)
            p = self._procs.get(tap_id)
            return p is not None and p.poll() is None

    def runtime(self, tap_id: str) -> dict:
        running = self.is_running(tap_id)
        cdp_info = None
        if running and tap_id in self._cdp:
            c = self._cdp[tap_id]
            cdp_info = {"port": c["port"],
                        "http": f"http://127.0.0.1:{c['port']}",
                        "ws": c.get("ws")}
        return {
            "running": running,
            "pid": (self._procs[tap_id].pid if running else None),
            "started_at": (int(self._started[tap_id]) if running and tap_id in self._started else None),
            "proxy_running": self.proxy.is_running(tap_id),
            "cdp": cdp_info,
        }

    def start(self, tap_id: str) -> dict:
        with self._lock:
            if self.is_running(tap_id):
                return self.runtime(tap_id)
            tap = store.get_tap(tap_id)
            if tap is None:
                raise LaunchError("环境不存在")
            exe = kernel_mod.chrome_exe(self.kernel.manifest)
            if exe is None:
                raise LaunchError("内核未安装，请先下载或导入内核")
            proxy_port = None
            link = str(tap.get("proxy_link") or "").strip()
            if link:
                outbound = parse_proxy_link(link)
                port = int(tap["proxy_port"])
                self.proxy.apply(tap_id, outbound, port)
                proxy_port = port
            args = build_args(tap, str(exe), proxy_port)
            # 起始页只在首次打开（或档案不存在）时作为参数传入；
            # 之后靠 --restore-last-session 恢复上次标签，再传就会每次多开一张自检页
            first_open = not tap.get("last_opened") or not store.profile_dir(tap_id).exists()
            if self.ui_base and first_open:
                args.append(f"{self.ui_base}/ip/{tap_id}")  # 起始页：指纹自检页
            _apply_launch_prefs(tap_id, tap)
            # 调试口两种用途：导入环境注入 Cookie（临时）、环境开了 CDP 接入
            # （常驻本次运行，供自动化框架/Agent 经 ws 地址接管页面）
            pending = store.profile_dir(tap_id) / PENDING_COOKIES
            inject_port: int | None = None
            if pending.is_file():
                inject_port = cdp.free_port()
            cdp_port: int | None = None
            if tap.get("cdp_enabled"):
                # 固定端口：用该环境记住的端口，被占用时才换新的（启动后回写记住）
                cdp_port = inject_port or cdp.pick_port(int(tap.get("cdp_port") or 0))
            debug_port = cdp_port or inject_port
            if debug_port is not None:
                args += [f"--remote-debugging-port={debug_port}",
                         "--remote-allow-origins=*"]
            log = open(paths.logs_dir() / f"chrome-{tap_id}.log", "ab")
            popen_kw: dict = {}
            if os.name == "nt":
                popen_kw["creationflags"] = paths.no_window_flags()
            else:
                # POSIX：独立进程组，停止时整组回收（浏览器会拉起多个子进程）
                popen_kw["start_new_session"] = True
            proc = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT,
                                    **popen_kw)
            winjob.assign(proc)
            self._procs[tap_id] = proc
            self._started[tap_id] = time.time()
            try:
                store.update_tap(tap_id, {"last_opened": int(time.time())})
                if cdp_port is not None and int(tap.get("cdp_port") or 0) != cdp_port:
                    store.update_tap(tap_id, {"cdp_port": cdp_port})
            except Exception:  # noqa: BLE001 - 记录打开时间失败不影响启动
                pass
            if cdp_port is not None:
                self._cdp[tap_id] = {"port": cdp_port, "ws": None}
                threading.Thread(target=self._fetch_ws,
                                 args=(tap_id, cdp_port), daemon=True).start()
            if inject_port is not None:
                threading.Thread(target=self._inject_cookies,
                                 args=(inject_port, pending), daemon=True).start()
            return self.runtime(tap_id)

    def _fetch_ws(self, tap_id: str, port: int) -> None:
        """浏览器起来后取一次浏览器级 ws 地址，存进 _cdp 供 start/详情接口返回。"""
        import urllib.request
        try:
            if not cdp.wait_ready(port, tries=60):
                return
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/json/version", timeout=5) as r:
                data = json.loads(r.read().decode("utf-8"))
            ws = str(data.get("webSocketDebuggerUrl") or "")
            with self._lock:
                if tap_id in self._cdp and self._cdp[tap_id]["port"] == port:
                    self._cdp[tap_id]["ws"] = ws or None
        except Exception:  # noqa: BLE001 - 取不到 ws 不影响浏览器运行
            pass

    @staticmethod
    def _inject_cookies(port: int, pending: Path) -> None:
        """把 pending-cookies.json 里的 Cookie 经 CDP 注入刚启动的浏览器。

        成功后删掉标记文件；失败保留，下次启动再试。
        """
        try:
            if not cdp.wait_ready(port, tries=60):
                return
            cookies = json.loads(pending.read_text(encoding="utf-8"))
            if cookies:
                cdp.set_cookies(port, cookies)
            pending.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass

    def stop(self, tap_id: str) -> dict:
        with self._lock:
            p = self._procs.pop(tap_id, None)
            self._started.pop(tap_id, None)
            self._cdp.pop(tap_id, None)
            if p and p.poll() is None:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"],
                                   capture_output=True, timeout=15,
                                   creationflags=paths.no_window_flags())
                else:
                    import signal
                    try:
                        os.killpg(p.pid, signal.SIGTERM)
                    except (ProcessLookupError, PermissionError):
                        p.terminate()
                    try:
                        p.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(p.pid, signal.SIGKILL)
                        except (ProcessLookupError, PermissionError):
                            p.kill()
            self.proxy.stop(tap_id)
            return self.runtime(tap_id)

    def stop_all(self) -> None:
        with self._lock:
            for tap_id in list(self._procs):
                self.stop(tap_id)
            self.proxy.stop_all()
