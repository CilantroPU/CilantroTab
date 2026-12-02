"""Windows Job Object：把子进程（Chromium、sing-box）绑进一个作业对象，
并设置 KILL_ON_JOB_CLOSE——主进程一旦退出（包括被强杀、崩溃），系统会把
作业内的所有进程一并杀掉，不留孤儿。非 Windows 平台为空操作。
"""
from __future__ import annotations

import os
import subprocess
import threading

_JOB_HANDLE = None
_LOCK = threading.Lock()
_TRIED = False

_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000


def _ensure_job():
    """惰性创建全局作业对象（只创建一次，句柄随主进程存活）。"""
    global _JOB_HANDLE, _TRIED
    if os.name != "nt":
        return None
    with _LOCK:
        if _TRIED:
            return _JOB_HANDLE
        _TRIED = True
        try:
            import ctypes
            from ctypes import wintypes

            class IO_COUNTERS(ctypes.Structure):
                _fields_ = [(n, ctypes.c_ulonglong) for n in (
                    "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                    "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

            class BASIC_LIMIT(ctypes.Structure):
                _fields_ = [
                    ("PerProcessUserTimeLimit", ctypes.c_longlong),
                    ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD),
                ]

            class EXTENDED_LIMIT(ctypes.Structure):
                _fields_ = [
                    ("BasicLimitInformation", BASIC_LIMIT),
                    ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t),
                ]

            kernel32 = ctypes.windll.kernel32
            job = kernel32.CreateJobObjectW(None, None)
            if not job:
                return None
            info = EXTENDED_LIMIT()
            info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            # JobObjectExtendedLimitInformation = 9
            if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info),
                                                    ctypes.sizeof(info)):
                return None
            _JOB_HANDLE = job
        except Exception:  # noqa: BLE001 - 绑定失败不影响正常启动
            _JOB_HANDLE = None
        return _JOB_HANDLE


def assign(proc: subprocess.Popen) -> bool:
    """把一个刚启动的子进程加入作业对象；失败/非 Windows 返回 False（不抛错）。"""
    job = _ensure_job()
    if job is None:
        return False
    try:
        import ctypes
        handle = getattr(proc, "_handle", None)
        if handle is None:
            return False
        return bool(ctypes.windll.kernel32.AssignProcessToJobObject(job, handle))
    except Exception:  # noqa: BLE001
        return False
