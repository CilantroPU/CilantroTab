"""环境（工作区）配置的存储：taps.json 原子读写、端口分配、代理脱敏摘要。"""
from __future__ import annotations

import json
import re
import secrets
import socket
import threading
import time
import urllib.parse
from pathlib import Path

from . import paths

_LOCK = threading.RLock()
PORT_BASE = 18081
PORT_MAX = 18299

PLATFORMS = ("windows", "macos", "linux")
BRANDS = ("Chrome", "Edge", "Opera", "Vivaldi")
DPRS = (1.0, 1.25, 1.5)

_TAP_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def host_platform() -> str:
    """新建环境的默认指纹平台 = 宿主系统（ persona 与宿主一致最自洽）。"""
    import sys
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"

DEFAULTS = {
    "name": "",
    "tags": [],
    "group": "",
    "note": "",
    "favorite": False,
    "last_opened": 0,
    "seed": 0,
    "platform": "windows",
    "platform_version": "",
    "brand": "Chrome",
    "language": "en-US",
    "timezone": "America/New_York",
    "dpr": 1.0,
    "window": "maximized",
    "proxy_link": "",
    "extra_flags": "",
    # 高级设置：硬件噪音（True=噪音生效）、WebGPU 禁用、CPU 核数（0=跟随种子）、
    # 硬件加速与 Do Not Track（default/on/off）
    "noise_webgl": True,
    "noise_canvas": True,
    "noise_audio": True,
    "noise_clientrects": True,
    "noise_font": True,
    "disable_webgpu": False,
    "cpu_cores": 0,
    "gpu_accel": "default",
    "dnt": "default",
    "webrtc_policy": "default",
    "lang_follow": False,
    "tz_follow": False,
}


def _load_raw() -> list[dict]:
    f = paths.store_file()
    if not f.is_file():
        legacy = paths.legacy_store_file()
        if legacy.is_file():
            f = legacy  # 旧 envs.json 一次性迁移：读旧文件，下次保存自动落 taps.json
        else:
            return []
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save_raw(taps: list[dict]) -> None:
    paths.ensure_dirs()
    f = paths.store_file()
    tmp = f.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(taps, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(f)


def _port_free(port: int) -> bool:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def allocate_port(used: set[int]) -> int:
    for port in range(PORT_BASE, PORT_MAX + 1):
        if port not in used and _port_free(port):
            return port
    raise RuntimeError("本地代理端口已用尽")


def mask_proxy(link: str) -> str:
    """把代理链接脱敏成 scheme://***@host:port，列表里只显示这个。"""
    link = (link or "").strip()
    if not link:
        return ""
    if link.startswith("vmess://"):
        return "vmess://***"
    try:
        u = urllib.parse.urlsplit(link)
        host = u.hostname or ""
        port = f":{u.port}" if u.port else ""
        return f"{u.scheme}://***@{host}{port}" if host else f"{u.scheme}://***"
    except ValueError:
        return "***"


def validate_tap(data: dict) -> dict:
    """校验并补全环境配置，返回规范化后的 dict。"""
    tap = dict(DEFAULTS)
    tap.update({k: v for k, v in data.items() if k in DEFAULTS or k in ("id", "proxy_port", "created_at")})
    if "platform" not in data:
        tap["platform"] = host_platform()
    tap["name"] = str(tap.get("name") or "").strip()
    if not tap["name"]:
        raise ValueError("环境名称不能为空")
    tags = tap.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in re.split(r"[,，]", tags) if t.strip()]
    tap["tags"] = [str(t)[:24] for t in tags][:8]
    tap["group"] = str(tap.get("group") or "").strip()[:24]
    tap["note"] = str(tap.get("note") or "").strip()[:200]
    tap["favorite"] = bool(tap.get("favorite") or False)
    try:
        tap["last_opened"] = int(tap.get("last_opened") or 0)
    except (TypeError, ValueError):
        tap["last_opened"] = 0
    try:
        tap["seed"] = int(tap.get("seed") or 0)
    except (TypeError, ValueError):
        raise ValueError("指纹种子必须是整数")
    if tap["seed"] <= 0:
        tap["seed"] = secrets.randbelow(90_000_000) + 10_000_000
    if tap["platform"] not in PLATFORMS:
        raise ValueError("模拟系统只能是 windows / macos / linux")
    if tap["brand"] not in BRANDS:
        tap["brand"] = "Chrome"
    tap["language"] = str(tap.get("language") or "en-US").strip()
    tap["timezone"] = str(tap.get("timezone") or "UTC").strip()
    try:
        tap["dpr"] = float(tap.get("dpr") or 1.0)
    except (TypeError, ValueError):
        tap["dpr"] = 1.0
    if tap["dpr"] not in DPRS:
        tap["dpr"] = 1.0
    tap["window"] = str(tap.get("window") or "maximized").strip() or "maximized"
    tap["proxy_link"] = str(tap.get("proxy_link") or "").strip()
    tap["extra_flags"] = str(tap.get("extra_flags") or "").strip()
    for k in ("noise_webgl", "noise_canvas", "noise_audio",
              "noise_clientrects", "noise_font", "disable_webgpu"):
        tap[k] = bool(tap.get(k, DEFAULTS[k]))
    try:
        tap["cpu_cores"] = int(tap.get("cpu_cores") or 0)
    except (TypeError, ValueError):
        tap["cpu_cores"] = 0
    if not 0 <= tap["cpu_cores"] <= 128:
        tap["cpu_cores"] = 0
    for k in ("gpu_accel", "dnt"):
        tap[k] = tap.get(k) if tap.get(k) in ("default", "on", "off") else "default"
    if tap["gpu_accel"] == "off":
        tap["gpu_accel"] = "default"  # 与 default 同效（软件渲染），归一化
    tap["webrtc_policy"] = tap.get("webrtc_policy") \
        if tap.get("webrtc_policy") in ("default", "public", "noudp") else "default"
    for k in ("lang_follow", "tz_follow"):
        tap[k] = bool(tap.get(k, DEFAULTS[k]))
    return tap


def list_taps() -> list[dict]:
    with _LOCK:
        return _load_raw()


def get_tap(tap_id: str) -> dict | None:
    with _LOCK:
        for e in _load_raw():
            if e.get("id") == tap_id:
                return e
    return None


def create_tap(data: dict) -> dict:
    with _LOCK:
        taps = _load_raw()
        tap = validate_tap(data)
        n = len(taps) + 1
        tap_id = f"tap-{n:02d}"
        existing = {e.get("id") for e in taps}
        while tap_id in existing:
            n += 1
            tap_id = f"tap-{n:02d}"
        if not _TAP_ID_RE.match(tap_id):
            raise ValueError("环境 ID 不合法")
        tap["id"] = tap_id
        tap["proxy_port"] = allocate_port({int(e.get("proxy_port") or 0) for e in taps})
        tap["created_at"] = int(time.time())
        taps.append(tap)
        _save_raw(taps)
        (paths.taps_dir() / tap_id / "profile").mkdir(parents=True, exist_ok=True)
        return tap


def update_tap(tap_id: str, data: dict) -> dict:
    with _LOCK:
        taps = _load_raw()
        for i, e in enumerate(taps):
            if e.get("id") == tap_id:
                merged = dict(e)
                merged.update(data)
                merged["id"] = tap_id
                merged["proxy_port"] = e.get("proxy_port")
                merged["created_at"] = e.get("created_at")
                taps[i] = validate_tap(merged)
                _save_raw(taps)
                return taps[i]
    raise KeyError(tap_id)


def delete_tap(tap_id: str) -> None:
    with _LOCK:
        taps = [e for e in _load_raw() if e.get("id") != tap_id]
        _save_raw(taps)


def profile_dir(tap_id: str) -> Path:
    d = paths.taps_dir() / tap_id / "profile"
    d.mkdir(parents=True, exist_ok=True)
    return d
