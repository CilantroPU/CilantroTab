"""环境导入导出：自有 .cttap 格式（zip 容器 + 清单），只兼容 CilantroTab 自己。
旧版 .ctenv 包仍可导入（格式标记双认），新导出一律 .cttap。

两种档位：
- config：只导配置（种子/平台/代理等），导入后指纹一致但不带登录态；
- full：配置 + 档案目录（剔缓存）+ 一份 CDP 抓取的 cookies.json。
  跨机器时档案里的 Cookie 可能因系统加密解不开，导入后首次启动会把
  cookies.json 通过 CDP 注入（pending-cookies.json 标记），双保险。

包里含代理密码与登录态，等同凭证文件，界面上有提醒。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

from . import __version__, cdp, kernel as kernel_mod, paths, proxycache, store

FORMAT = "cilantrotab-cttap"
LEGACY_FORMATS = {"cilantrotab-ctenv"}  # 旧格式标记，导入时认
FORMAT_VERSION = 1
PENDING_COOKIES = "pending-cookies.json"
CAPTURE_EXTRA_ARGS: list[str] = []  # 测试台注入用（如 --no-sandbox），产品运行时为空

_EXCLUDE_DIRS = {"Cache", "Code Cache", "GPUCache", "DawnCache",
                 "GrShaderCache", "ShaderCache", "BrowserMetrics"}
_EXCLUDE_FILES = {"SingletonLock", "SingletonCookie", "SingletonSocket", "lockfile"}
_CONFIG_DROP = {"id", "proxy_port", "last_opened", "created_at", "cdp_port", "persona", "health"}


class TransferError(RuntimeError):
    pass


def exports_dir() -> Path:
    d = paths.app_home() / "exports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _export_config(tap: dict) -> dict:
    return {k: v for k, v in tap.items() if k not in _CONFIG_DROP}


def _capture_cookies(tap: dict) -> list[dict]:
    """无头拉起该环境的浏览器一次，用 CDP 抓全部 Cookie 后关掉。"""
    exe = kernel_mod.chrome_exe()
    if exe is None:
        raise TransferError("内核未安装，无法抓取 Cookie")
    profile = store.profile_dir(tap["id"])
    port = cdp.free_port()
    args = [str(exe), f"--user-data-dir={profile}", "--headless=new",
            f"--remote-debugging-port={port}", "--remote-allow-origins=*",
            "--no-first-run", "--no-default-browser-check", "--disable-gpu",
            *CAPTURE_EXTRA_ARGS]
    kw: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if os.name == "nt":
        kw["creationflags"] = paths.no_window_flags()
    else:
        kw["start_new_session"] = True
    proc = subprocess.Popen(args, **kw)
    try:
        if not cdp.wait_ready(port):
            raise TransferError(f"环境「{tap.get('name')}」的浏览器启动超时，Cookie 未抓取")
        return cdp.get_cookies(port)
    finally:
        cdp.close_browser(port)  # 优雅退出，避免档案留下未正常关闭的痕迹
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass
        if os.name != "nt":
            import signal
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                proc.terminate()
        else:
            proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()


def _safe_filename(name: str) -> str:
    s = re.sub(r"[\\/:*?\"<>|\s]+", "-", str(name or "").strip()).strip("-")
    return s[:40] or "tap"


def export_package(tap_ids: list[str], mode: str, is_running,
                   out_path: Path | None = None) -> Path:
    """把选中的环境打包成 .cttap，返回包路径。is_running 为 Launcher.is_running。"""
    if mode not in ("config", "full"):
        raise TransferError("导出档位不对")
    taps = []
    for tap_id in tap_ids:
        tap = store.get_tap(tap_id)
        if tap is None:
            raise TransferError(f"环境不存在：{tap_id}")
        if mode == "full" and is_running(tap_id):
            raise TransferError(f"环境「{tap.get('name')}」正在运行，整包导出前请先停止它")
        taps.append(tap)
    if not taps:
        raise TransferError("没有选中任何环境")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    if len(taps) == 1:
        fname = f"{_safe_filename(taps[0].get('name'))}.cttap"
    else:
        fname = f"cilantrotab-taps-{stamp}.cttap"
    if out_path is not None:
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
    else:
        out = exports_dir() / fname
    manifest = {
        "format": FORMAT, "version": FORMAT_VERSION, "app": __version__,
        "exported_at": int(time.time()), "mode": mode, "taps": [],
    }
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for i, tap in enumerate(taps):
            key = f"e{i + 1}"
            entry = {"key": key, "config": _export_config(tap), "has_profile": False}
            # 出口记录随包走：换机导入后恢复进缓存，同出口检测不用重测
            link = str(tap.get("proxy_link") or "").strip()
            if link:
                rec = proxycache.get(link)
                if rec is not None:
                    entry["exit"] = {k: rec.get(k) for k in
                                     ("ok", "ip", "country", "region", "timezone",
                                      "protocol", "encrypted", "checked_at", "error")}
            if mode == "full":
                profile = store.profile_dir(tap["id"])
                if profile.is_dir():
                    cookies = _capture_cookies(tap)
                    z.writestr(f"profiles/{key}.cookies.json",
                               json.dumps(cookies, ensure_ascii=False))
                    for fp in sorted(profile.rglob("*")):
                        rel = fp.relative_to(profile)
                        if any(part in _EXCLUDE_DIRS for part in rel.parts):
                            continue
                        if fp.is_file() and fp.name not in _EXCLUDE_FILES \
                                and fp.name != PENDING_COOKIES:
                            z.write(fp, f"profiles/{key}/{rel.as_posix()}")
                    entry["has_profile"] = True
            manifest["taps"].append(entry)
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
    return out


def import_package(pkg_path: Path) -> list[dict]:
    """导入 .cttap（兼容旧 .ctenv）：逐个生成新环境（新 ID/新端口），返回 [{id, name}]。"""
    try:
        z = zipfile.ZipFile(pkg_path)
    except zipfile.BadZipFile as e:
        raise TransferError("文件不是有效的 .cttap 环境包") from e
    with z:
        try:
            manifest = json.loads(z.read("manifest.json").decode("utf-8"))
        except KeyError as e:
            raise TransferError("包里缺少清单，不是 CilantroTab 的环境包") from e
        if manifest.get("format") != FORMAT and manifest.get("format") not in LEGACY_FORMATS:
            raise TransferError("格式不认识：这不是 CilantroTab 的环境包")
        if int(manifest.get("version") or 0) > FORMAT_VERSION:
            raise TransferError("这个包的格式版本比当前软件新，请先升级 CilantroTab")
        created = []
        names = set(z.namelist())
        for entry in manifest.get("taps") or []:
            config = dict(entry.get("config") or {})
            tap = store.create_tap(config)
            new_id = tap["id"]
            rec = entry.get("exit")
            link = str(config.get("proxy_link") or "").strip()
            if isinstance(rec, dict) and link:
                proxycache.put_import(link, rec)
            if entry.get("has_profile"):
                key = entry.get("key") or ""
                prefix = f"profiles/{key}/"
                dest = store.profile_dir(new_id)
                dest.mkdir(parents=True, exist_ok=True)
                for name in names:
                    if not name.startswith(prefix) or name.endswith("/"):
                        continue
                    rel = name[len(prefix):]
                    parts = Path(rel).parts
                    if any(p in ("..", "") for p in parts) or Path(rel).is_absolute():
                        continue
                    target = dest / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(name) as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                ck_name = f"profiles/{key}.cookies.json"
                if ck_name in names:
                    try:
                        cookies = json.loads(z.read(ck_name).decode("utf-8"))
                    except ValueError:
                        cookies = []
                    if cookies:
                        (dest / PENDING_COOKIES).write_text(
                            json.dumps(cookies, ensure_ascii=False), encoding="utf-8")
            created.append({"id": new_id, "name": tap.get("name", "")})
    return created
