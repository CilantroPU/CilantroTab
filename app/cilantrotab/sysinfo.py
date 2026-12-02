"""系统检测：CPU 核数、内存、磁盘，给出「建议同时打开环境数」。

建议算法（保守）：每个指纹 Chromium 环境按约 600 MB 内存估；
可用预算 = 总内存 − 系统预留（≤4 GB 的机器留 2 GB，其余留 3 GB）；
再封顶为逻辑核数 × 2，最少 1 个。只建议、不硬拦。
"""
from __future__ import annotations

import os
import platform
import shutil

from . import paths

_PER_TAP_GB = 0.6


def _ram_bytes() -> tuple[int, int]:
    """返回 (总内存, 可用内存) 字节数；拿不到时返回 (0, 0)。"""
    if os.name == "nt":
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        st = MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return int(st.ullTotalPhys), int(st.ullAvailPhys)
        return 0, 0
    try:
        page = os.sysconf("SC_PAGE_SIZE")
        total = page * os.sysconf("SC_PHYS_PAGES")
        free = page * os.sysconf("SC_AVPHYS_PAGES")
        return int(total), int(free)
    except (ValueError, OSError, AttributeError):
        return 0, 0


def system_info() -> dict:
    cores = os.cpu_count() or 1
    total, free = _ram_bytes()
    total_gb = total / (1 << 30)
    free_gb = free / (1 << 30)
    reserve = 2.0 if total_gb <= 4 else 3.0
    by_ram = int((total_gb - reserve) // _PER_TAP_GB) if total_gb else cores
    recommended = max(1, min(by_ram, cores * 2))
    try:
        disk_free_gb = shutil.disk_usage(paths.app_home()).free / (1 << 30)
    except OSError:
        disk_free_gb = 0.0
    return {
        "cores": cores,
        "ram_total_gb": round(total_gb, 1),
        "ram_free_gb": round(free_gb, 1),
        "disk_free_gb": round(disk_free_gb, 1),
        "recommended": recommended,
        "os": f"{platform.system()} {platform.release()}",
    }
