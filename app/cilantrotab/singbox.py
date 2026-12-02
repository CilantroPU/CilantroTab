"""sing-box 安装管理：不随包，首次使用时在界面里装。

流程与浏览器内核一致：查官方最新版 → 多源下载 → 验大小与 SHA256 → 解压到
数据目录 bin/（paths.singbox_bin 的最高优先级位置）。也支持手动导入 zip。
装好后把版本号写入标记文件，updates.current_singbox_version 读取它。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import urllib.request
import zipfile
from pathlib import Path

from . import __version__, dlutil, paths, updates

_MIRRORS = ["https://gh-proxy.com/", "https://ghfast.top/"]


def exe_name() -> str:
    import os
    return "sing-box.exe" if os.name == "nt" else "sing-box"


def target_path() -> Path:
    return paths.app_home() / "bin" / exe_name()


def detect_version(exe: Path) -> str:
    """跑 `sing-box version` 解析版本号，失败返回空串。"""
    try:
        r = subprocess.run([str(exe), "version"], capture_output=True, text=True,
                           timeout=10, creationflags=paths.no_window_flags())
        m = re.search(r"version\s+v?(\d+\.\d+\.\d+)", (r.stdout or "") + (r.stderr or ""))
        return m.group(1) if m else ""
    except Exception:  # noqa: BLE001
        return ""


def install_zip(zip_path: Path, version_hint: str = "",
                size: int = 0, sha256: str = "") -> str:
    """校验并把压缩包（zip 或 tar.gz）里的 sing-box 主程序装到数据目录 bin/。"""
    if size and zip_path.stat().st_size != size:
        raise IOError("下载大小与官方不一致，已放弃安装")
    if sha256 and updates._sha256_of(zip_path) != sha256:
        raise IOError("SHA256 校验不通过，已放弃安装")
    data = updates.extract_singbox_member(zip_path)
    if len(data) < 1_000_000:
        raise IOError("压缩包里的主程序体积异常，已放弃安装")
    target = target_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(data)
    try:
        tmp.chmod(0o755)
    except OSError:
        pass
    try:
        tmp.replace(target)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise IOError("sing-box 正在被运行中的环境占用，请先停止所有环境再安装")
    version = detect_version(target) or version_hint
    updates.write_singbox_version(version)
    return version


class SingboxManager:
    """下载/导入 sing-box 的状态机，接口与 KernelManager 对齐供前端轮询。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._state: dict = {"phase": "idle", "downloaded": 0, "total": 0,
                             "source": "", "error": "", "version": "",
                             "speed": 0, "note": ""}

    def status(self) -> dict:
        installed = paths.singbox_bin() is not None
        return {**self._state,
                "installed": installed,
                "version": updates.current_singbox_version() if installed else "",
                "busy": bool(self._thread and self._thread.is_alive())}

    # ---------- 下载官方最新版
    def start_download(self) -> bool:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False
            self._state = {"phase": "checking", "downloaded": 0, "total": 0,
                           "source": "", "error": "", "version": "",
                           "speed": 0, "note": ""}
            self._thread = threading.Thread(target=self._run_download, daemon=True)
            self._thread.start()
            return True

    def _run_download(self) -> None:
        try:
            info = updates.latest_singbox()
            if info is None:
                raise IOError("查不到官方最新版（可能网络不通或官方未提供哈希），可改用导入 zip")
            self._state.update({"phase": "downloading", "version": info["version"],
                                "total": int(info["size"] or 0)})
            dl_dir = paths.kernels_dir() / "downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            zip_path = dl_dir / info["file"]
            urls = [("GitHub 直连", info["url"])] + [
                (f"公共镜像 {i + 1}", m + info["url"]) for i, m in enumerate(_MIRRORS)]
            part = zip_path.with_name(zip_path.name + ".part")
            last_err: Exception | None = None
            for i, (name, url) in enumerate(urls):
                self._state["source"] = name
                self._state["speed"] = 0
                try:
                    dlutil.download(
                        url, part, int(info["size"] or 0),
                        on_progress=lambda r, t, sp: self._state.update(
                            downloaded=r, total=t or self._state["total"], speed=sp),
                        check_speed=i < len(urls) - 1,
                        ua=f"CilantroTab/{__version__}")
                    part.replace(zip_path)
                    break
                except dlutil.TooSlowError as e:
                    last_err = e
                    self._state["note"] = "上一个源速度过慢，已自动切换下载源"
                except Exception as e:  # noqa: BLE001 - 换下一个源
                    last_err = e
            else:
                raise IOError(f"所有下载源都失败：{last_err}")
            self._state["phase"] = "verifying"
            version = install_zip(zip_path, version_hint=info["version"],
                                  size=int(info["size"] or 0), sha256=info["sha256"])
            self._state.update({"phase": "done", "version": version, "error": ""})
        except Exception as e:  # noqa: BLE001
            self._state.update({"phase": "error", "error": str(e)})

    # ---------- 手动导入
    def import_zip(self, data: bytes) -> dict:
        dl_dir = paths.kernels_dir() / "downloads"
        dl_dir.mkdir(parents=True, exist_ok=True)
        zip_path = dl_dir / "sing-box-import.zip"
        zip_path.write_bytes(data)
        try:
            version = install_zip(zip_path)
        finally:
            zip_path.unlink(missing_ok=True)
        return {"version": version}
