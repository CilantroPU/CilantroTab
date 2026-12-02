"""路径解析：数据目录、资源目录、sing-box 二进制位置。

数据目录规则：
- 设置了环境变量 CILANTROTAB_HOME 时用它（测试/高级用法）；
- 打包（PyInstaller frozen）后：exe 同目录有 portable.txt → <exe目录>/data（绿色版）；
  否则用 %LOCALAPPDATA%/CilantroTab；
- 源码运行：用项目根目录下的 data/，方便调试。
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from . import APP_NAME


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_dir() -> Path:
    """随程序分发的只读资源（web/、kernel.json）所在目录。"""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS")) / "cilantrotab"
    return Path(__file__).resolve().parent


def _portable_dir() -> Path | None:
    """绿色版判定：exe 同目录（macOS 再查 .app 包外一层）有 portable.txt 时用它。"""
    exe_dir = Path(sys.executable).resolve().parent
    if (exe_dir / "portable.txt").exists():
        return exe_dir / "data"
    # macOS .app 结构：<目录>/CilantroTab.app/Contents/MacOS/<exe>
    if (exe_dir.name == "MacOS" and exe_dir.parent.name == "Contents"
            and exe_dir.parent.parent.suffix == ".app"):
        bundle_parent = exe_dir.parent.parent.parent
        if (bundle_parent / "portable.txt").exists():
            return bundle_parent / "data"
    return None


def app_home() -> Path:
    tap = os.environ.get("CILANTROTAB_HOME", "").strip()
    if tap:
        return Path(tap).expanduser()
    if is_frozen():
        portable = _portable_dir()
        if portable is not None:
            return portable
        if sys.platform == "darwin":
            return Path.home() / "Library" / "Application Support" / APP_NAME
        if os.name != "nt":
            xdg = os.environ.get("XDG_DATA_HOME", "").strip()
            base = Path(xdg) if xdg else Path.home() / ".local" / "share"
            return base / APP_NAME
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / APP_NAME
    return Path(__file__).resolve().parents[2] / "data"


def kernels_dir() -> Path:
    return app_home() / "kernels"


def taps_dir() -> Path:
    return app_home() / "taps"


def run_dir() -> Path:
    return app_home() / "run"


def logs_dir() -> Path:
    return app_home() / "logs"


def store_file() -> Path:
    return app_home() / "taps.json"


def legacy_store_file() -> Path:
    """旧版环境列表文件名（改名 tap 之前），仅用于一次性迁移读取。"""
    return app_home() / "envs.json"


def mirrors_file() -> Path:
    """用户自定义镜像源（JSON 数组），存在则追加到内核下载源列表。"""
    return app_home() / "mirrors.json"


def ensure_dirs() -> None:
    for d in (app_home(), kernels_dir(), taps_dir(), run_dir(), logs_dir()):
        d.mkdir(parents=True, exist_ok=True)


def singbox_bin() -> Path | None:
    """按顺序查找 sing-box 可执行文件。"""
    tap = os.environ.get("CILANTROTAB_SINGBOX", "").strip()
    candidates: list[Path] = []
    if tap:
        candidates.append(Path(tap))
    names = ["sing-box.exe", "sing-box"] if os.name == "nt" else ["sing-box", "sing-box.exe"]
    for name in names:
        candidates.append(app_home() / "bin" / name)
        candidates.append(resource_dir() / "bin" / name)
        if is_frozen():
            candidates.append(Path(sys.executable).resolve().parent / "bin" / name)
    for c in candidates:
        if c.is_file():
            return c
    for name in names:
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def no_window_flags() -> int:
    """Windows 下拉起子进程时不给它配控制台黑框（CREATE_NO_WINDOW），其他平台为 0。"""
    if os.name == "nt":
        import subprocess
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return 0
