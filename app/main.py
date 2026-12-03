#!/usr/bin/env python3
"""CilantroTab 入口。

默认模式：独立软件窗口（WebView2 承载本地界面，不打开浏览器）；
窗口组件不可用时回退到 Tk 桌面界面。
  python main.py            独立窗口（默认）
  python main.py --gui      Tk 桌面界面
打包后即 CilantroTab.exe，行为相同。本地服务（127.0.0.1:60606）仅供
窗口界面、环境自检页与边框层内部调用，不再提供浏览器控制台入口。
"""
from __future__ import annotations

import argparse
import atexit
import json
import os
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


# ------------------------------------------------------------ 进程外看守
# WebView2 初始化偶发卡死会把整个进程（含所有线程）一起冻住，进程内的
# 看门狗线程救不了自己，所以看守必须独立进程：只用标准库，不碰 WebView2。

def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            if not ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            ctypes.windll.kernel32.CloseHandle(h)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _watchdog_process(pid_s: str, home: str, relaunch_json: str) -> int:
    """看守进程本体：父进程 20 秒内没写就绪标记且仍存活 → 判定卡死，
    只结束父进程本体（不树杀，看守自己就在树里），清掉残留的 WebView2
    子进程后，把重拉计数 CILANTROTAB_RELAUNCHED 加一并重拉（上限 2 次）。
    超时给到 20 秒：实测健康但慢的首次初始化能到 6 秒以上，10 秒就杀
    会把进行中的初始化打断、让重拉也跟着卡（2026-12-02 三连卡实测）。"""
    try:
        pid = int(pid_s)
    except ValueError:
        return 2
    home_p = Path(home)
    ready = home_p / "logs" / f"ready-{pid}.flag"
    deadline = time.time() + 20
    while time.time() < deadline:
        if ready.exists() or not _pid_alive(pid):
            return 0
        time.sleep(0.4)
    if ready.exists() or not _pid_alive(pid):
        return 0
    try:
        (home_p / "logs").mkdir(parents=True, exist_ok=True)
        with open(home_p / "logs" / "startup.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ")
                    + f"watchdog: pid {pid} not ready in 20s, kill + relaunch\n")
    except Exception:  # noqa: BLE001
        pass
    # 只杀主进程本体，绝不用 /T 或 killpg 连进程树/组一起杀：看守自己就是
    # 主进程的子进程，树杀会把看守一起杀掉、重拉永远执行不到（v0.16.0 实测教训）。
    # 主进程死后残留的 WebView2 子进程，由新实例启动时的 _kill_stale_webview 清理。
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            import signal

            os.kill(pid, signal.SIGKILL)
    except Exception:  # noqa: BLE001
        pass
    for _ in range(15):  # 等主进程真正退出（端口/文件锁释放）再重拉，最多 3 秒
        if not _pid_alive(pid):
            break
        time.sleep(0.2)
    # 主进程被强杀后，它的 WebView2 子进程可能还残留并占着 EBWebView
    # 档案，让重拉实例的初始化继续卡。重拉前按家目录路径清一遍残留。
    try:
        _kill_stale_webview(home_p / "webview")
    except Exception:  # noqa: BLE001
        pass
    try:
        cmd = json.loads(relaunch_json)
        child_env = dict(os.environ)
        try:
            n = int(os.environ.get("CILANTROTAB_RELAUNCHED") or 0)
        except ValueError:
            n = 0
        child_env["CILANTROTAB_RELAUNCHED"] = str(n + 1)
        kw = {"env": child_env, "stdout": subprocess.DEVNULL,
              "stderr": subprocess.DEVNULL}
        if sys.platform == "win32":
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        subprocess.Popen(cmd, **kw)
    except Exception:  # noqa: BLE001
        pass
    return 0


def _relaunch_cmd() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable] + sys.argv[1:]
    return [sys.executable, str(Path(__file__).resolve())] + sys.argv[1:]


def _spawn_external_watchdog() -> None:
    """拉起进程外看守。重拉计数达上限（2 次）时不再套看守，防无限循环；
    看守起不来不影响启动。"""
    try:
        if int(os.environ.get("CILANTROTAB_RELAUNCHED") or 0) >= 2:
            return
    except ValueError:
        pass
    try:
        from cilantrotab import paths

        home = paths.app_home()
        (home / "logs").mkdir(parents=True, exist_ok=True)
        (home / "logs" / f"ready-{os.getpid()}.flag").unlink(missing_ok=True)
        base = _relaunch_cmd()
        wd_cmd = base + ["--watchdog", str(os.getpid()), str(home), json.dumps(base)]
        kw = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if sys.platform == "win32":
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        subprocess.Popen(wd_cmd, **kw)
        _slog("app-window: external watchdog spawned")
    except Exception:  # noqa: BLE001
        pass


def _work_area(win) -> tuple[int, int, int, int] | None:
    """窗口所在显示器的工作区 (x, y, w, h)：屏幕去掉任务栏的部分。
    系统最大化对无边框窗口会给整屏矩形、盖住任务栏，所以最大化要
    自己贴工作区。取不到返回 None，调用方退回系统最大化。"""
    if sys.platform != "win32" or win is None:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        native = getattr(win, "native", None)
        hwnd = 0
        if native is not None:
            handle = native.Handle
            hwnd = int(handle.ToInt64()) if hasattr(handle, "ToInt64") else int(handle)

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

        if hwnd:
            hmon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
            if hmon:
                mi = MONITORINFO()
                mi.cbSize = ctypes.sizeof(MONITORINFO)
                if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                    r = mi.rcWork
                    return (r.left, r.top, r.right - r.left, r.bottom - r.top)
        rect = wintypes.RECT()
        if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
            return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
    except Exception:  # noqa: BLE001
        pass
    return None


class _WindowApi:
    """自绘标题栏的窗口控制接口（页面 JS 通过 window.pywebview.api 调用）。"""

    def __init__(self) -> None:
        self.win = None
        self.maximized = False
        self.allow_close = False
        self.on_max_change = None
        self._restore_rect = None

    def theme_changed(self, theme: str) -> None:
        """页面切换主题时写个标记文件，边框层进程据此重绘窗框颜色。"""
        try:
            if theme in ("light", "dark"):
                from cilantrotab import paths

                (paths.logs_dir() / "theme.txt").write_text(theme, encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    def minimize(self) -> None:
        if self.win:
            self.win.minimize()

    def toggle_maximize(self) -> dict:
        """最大化 = 手动贴当前显示器的工作区（不盖任务栏）；还原 = 回
        最大化前的矩形。手动尺寸不会触发系统的 maximized 事件，状态
        同步（方角、边框层标记）在这里一并做。失败退回系统最大化。"""
        if not self.win:
            return {"maximized": self.maximized}
        done = False
        try:
            if self.maximized:
                r = self._restore_rect
                if r:
                    self.win.resize(r[2], r[3])
                    self.win.move(r[0], r[1])
                    self.maximized = False
                    done = True
            else:
                wa = _work_area(self.win)
                if wa:
                    try:
                        self._restore_rect = (int(self.win.x), int(self.win.y),
                                              int(self.win.width), int(self.win.height))
                    except Exception:  # noqa: BLE001
                        self._restore_rect = None
                    self.win.resize(wa[2], wa[3])
                    self.win.move(wa[0], wa[1])
                    self.maximized = True
                    done = True
        except Exception:  # noqa: BLE001
            done = False
        if not done:
            try:
                if self.maximized:
                    self.win.restore()
                    self.maximized = False
                else:
                    self.win.maximize()
                    self.maximized = True
            except Exception:  # noqa: BLE001
                pass
        self._sync_max()
        return {"maximized": self.maximized}

    def _sync_max(self) -> None:
        """把最大化状态同步给页面（方角）和边框层进程（标记文件）。"""
        try:
            from cilantrotab import paths

            (paths.logs_dir() / "maximized.txt").write_text(
                "1" if self.maximized else "0", encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
        cb = self.on_max_change
        if cb:
            try:
                cb(self.maximized)
            except Exception:  # noqa: BLE001
                pass

    def close(self) -> None:
        if self.win:
            self.win.destroy()

    def quit_app(self) -> None:
        """页面确认退出后调用：放行 closing 事件并销毁窗口，后续的
        停环境/关服务由 _run_app_window 的 finally 统一收尾。"""
        self.allow_close = True
        if self.win:
            self.win.destroy()

    def open_local_page(self, url: str) -> bool:
        """在系统默认浏览器里打开本机服务页面（如接口文档）。
        只允许 127.0.0.1 / localhost 地址，防页面脚本拿它跳任意网址。"""
        try:
            u = str(url or "")
            if not (u.startswith("http://127.0.0.1:")
                    or u.startswith("http://localhost:")):
                return False
            import webbrowser

            return bool(webbrowser.open(u))
        except Exception:  # noqa: BLE001 - 打开失败由页面走 window.open 兜底
            return False

    def pick_save_path(self, default_name: str = "export.cttap") -> str:
        """导出环境包时让用户自选保存位置（系统保存框）；取消或失败返回空串。"""
        try:
            import webview

            if self.win is None:
                return ""
            result = self.win.create_file_dialog(
                webview.SAVE_DIALOG,
                save_filename=str(default_name or "export.cttap"),
                file_types=("CilantroTab 环境包 (*.cttap)",))
            if not result:
                return ""
            path = result if isinstance(result, str) else str(result[0])
            if path and not path.lower().endswith(".cttap"):
                path += ".cttap"
            return path
        except Exception:  # noqa: BLE001 - 对话框不可用时按取消处理
            return ""


def _slog(msg: str) -> None:
    """启动日志（带时间戳）：窗口卡死时看最后一步停在哪。"""
    try:
        from cilantrotab import paths
        paths.ensure_dirs()
        line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n"
        with open(paths.logs_dir() / "startup.log", "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:  # noqa: BLE001 - 日志失败不影响启动
        pass


def _webview_cmdlines_fast() -> list[tuple[int, str]] | None:
    """ctypes 直读全部 msedgewebview2.exe 进程的命令行（毫秒级，无子进程）。

    成功返回 [(pid, 命令行)]；任何一步失败返回 None，调用方回退慢速法。
    """
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_void_p),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260)]

    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        return None
    pids: list[int] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() == "msedgewebview2.exe":
                pids.append(int(entry.th32ProcessID))
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)
    out: list[tuple[int, str]] = []
    for pid in pids:
        # PROCESS_QUERY_INFORMATION | PROCESS_VM_READ：读命令行信息类（60）所需
        h = kernel32.OpenProcess(0x0410, False, pid)
        if not h:
            continue
        try:
            size = wintypes.ULONG(8192)
            buf = ctypes.create_string_buffer(size.value)
            ret_len = wintypes.ULONG(0)
            status = ntdll.NtQueryInformationProcess(h, 60, buf, size, ctypes.byref(ret_len))
            if status == 0xC0000004 and ret_len.value > size.value:  # 长度不足，扩容重试一次
                size = wintypes.ULONG(ret_len.value + 512)
                buf = ctypes.create_string_buffer(size.value)
                status = ntdll.NtQueryInformationProcess(h, 60, buf, size, ctypes.byref(ret_len))
            if status != 0:
                continue
            # 返回是 UNICODE_STRING：Length(0) + Buffer 指针(偏移 8)，串数据在同一缓冲内
            length = ctypes.cast(buf, ctypes.POINTER(wintypes.USHORT)).contents.value
            ptr = ctypes.cast(ctypes.addressof(buf) + 8,
                              ctypes.POINTER(ctypes.c_void_p)).contents.value
            if ptr and length:
                out.append((pid, ctypes.string_at(ptr, length).decode("utf-16-le", "replace")))
        finally:
            kernel32.CloseHandle(h)
    return out


def _kill_stale_webview(profile_dir) -> None:
    """结束上次被强杀残留的、本应用专属的 WebView2 子进程。

    按命令行里的缓存目录路径精确匹配，只杀本应用的，不碰系统 Edge。
    残留进程会占住缓存目录，让下一次启动的 WebView2 初始化长时间无响应。
    先走 ctypes 快速法（毫秒级）；失败再回退 PowerShell+WMI 慢速法（秒级）。
    """
    if sys.platform != "win32":
        return
    needle = str(profile_dir).lower()
    try:
        import subprocess

        from cilantrotab import paths as _paths

        items = None
        try:
            items = _webview_cmdlines_fast()
        except Exception:  # noqa: BLE001 - 快速法任何异常都回退
            items = None
        if items is None:
            items = _webview_cmdlines_ps()
        killed = 0
        for pid, cmdline in items:
            if needle in cmdline.lower():
                subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                               capture_output=True, timeout=5,
                               creationflags=_paths.no_window_flags())
                killed += 1
        if killed:
            _slog(f"app-window: killed {killed} stale webview2 process(es)")
    except Exception:  # noqa: BLE001 - 清理失败不影响启动
        pass


def _webview_cmdlines_ps() -> list[tuple[int, str]]:
    """慢速法：PowerShell + WMI 取命令行（快速法失败时的回退）。"""
    try:
        import json as _json
        import subprocess

        from cilantrotab import paths as _paths

        cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
               "Get-CimInstance Win32_Process -Filter \"Name='msedgewebview2.exe'\" "
               "| Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=8,
                           creationflags=_paths.no_window_flags())
        items = _json.loads(r.stdout or "[]")
        if isinstance(items, dict):
            items = [items]
        return [(int(it["ProcessId"]), str(it.get("CommandLine") or "")) for it in items]
    except Exception:  # noqa: BLE001
        return []


def _apply_content_frame(win, maximized: bool) -> bool:
    """内容窗口回到不透明 + Win32 区域裁圆角（内缩 1px），并关掉 DWM 的
    非客户区渲染（方形描边/自带阴影都出自它）。真正抗锯齿的圆角框和
    阴影由独立的边框层进程（--frame）以逐像素 alpha 位图盖在上面——
    内容窗口的区域锯齿和四角白色全被边框带盖住。失败静默。"""
    if sys.platform != "win32" or win is None:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        native = getattr(win, "native", None)
        if native is None:
            return False
        handle = native.Handle
        hwnd = int(handle.ToInt64()) if hasattr(handle, "ToInt64") else int(handle)
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        try:  # 关 DWM 非客户区渲染：不再描方形边、不给自带阴影
            import ctypes as _ct

            policy = _ct.c_int(1)  # DWMNCRP_DISABLED
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 2, _ct.byref(policy), _ct.sizeof(policy))  # DWMWA_NCRENDERINGPOLICY=2
        except Exception:  # noqa: BLE001
            pass
        if maximized:
            user32.SetWindowRgn(hwnd, None, True)
            return True
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w <= 0 or h <= 0:
            return False
        dpi = 96
        try:
            dpi = user32.GetDpiForWindow(hwnd) or 96
        except Exception:  # noqa: BLE001
            pass
        r = max(8, round(24 * dpi / 96))
        # 内缩 1px：内容永远够不到边框层的透明区，边界藏在边框带之下
        rgn = gdi32.CreateRoundRectRgn(1, 1, w - 1, h - 1, 2 * r - 2, 2 * r - 2)
        if not rgn:
            return False
        user32.SetWindowRgn(hwnd, rgn, True)
        return True
    except Exception:  # noqa: BLE001
        return False


def _find_main_window() -> int:
    """找主窗口 HWND：同 exe 进程、标题恰为 CilantroTab 的可见窗口。
    找不到返回 0。避开浏览器里标题含 CilantroTab 的网页窗口。"""
    if sys.platform != "win32":
        return 0
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        my_pid = os.getpid()
        try:
            my_image = str(Path(sys.executable).resolve()).lower()
        except Exception:  # noqa: BLE001
            my_image = ""
        found: list[tuple[int, int]] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _enum(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                buf = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(hwnd, buf, 256)
                if buf.value != "CilantroTab":
                    return True
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if not pid.value or pid.value == my_pid:
                    return True
                h = kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
                if h:
                    try:
                        ibuf = ctypes.create_unicode_buffer(1024)
                        size = wintypes.DWORD(1024)
                        if kernel32.QueryFullProcessImageNameW(
                                h, 0, ibuf, ctypes.byref(size)):
                            if my_image and ibuf.value.lower() != my_image:
                                return True
                    finally:
                        kernel32.CloseHandle(h)
                rect = wintypes.RECT()
                area = 0
                if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    area = (rect.right - rect.left) * (rect.bottom - rect.top)
                found.append((int(hwnd), area))
                return True
            except Exception:  # noqa: BLE001
                return True

        user32.EnumWindows(_enum, 0)
        if not found:
            return 0
        found.sort(key=lambda t: -t[1])  # 主窗口最大；避开载入窗等小窗
        return found[0][0]
    except Exception:  # noqa: BLE001
        return 0


_FRAME_HANDLE = None  # 边框层互斥体句柄（边框层进程内保持）


def _frame_process(home_s: str, port_s: str = "60606", parent_s: str = "0") -> int:
    """边框层进程本体（独立进程）：影子系统式的做法——把圆角窗框和
    阴影画成一张逐像素 alpha 位图，用 UpdateLayeredWindow 盖在内容
    窗口上。位图外圈透明（桌面透出）、边框带不透明（盖住内容窗口的
    方角/白边）、内圈挖空（露出网页内容）。跟着主窗口走：移动/缩放
    同步、最小化/最大化时隐藏、主窗口消失 10 秒后自退。全程失败静默，
    边框层挂了不影响主程序（退化成普通圆角裁剪外观）。"""
    if sys.platform != "win32":
        return 0
    global _FRAME_HANDLE
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        mutex = kernel32.CreateMutexW(None, False, "Local\\CilantroTab.FrameHelper")
        if not mutex:
            return 0
        if ctypes.get_last_error() == 183:  # 已有边框层在岗
            kernel32.CloseHandle(mutex)
            return 0
        _FRAME_HANDLE = mutex

        import clr  # pythonnet

        clr.AddReference("System.Windows.Forms")
        clr.AddReference("System.Drawing")
        from System import Drawing
        from System.Windows.Forms import (Application, Form, FormBorderStyle,
                                          FormStartPosition, Timer)

        M = 20  # 阴影留白

        def _rounded_path(x, y, w, h, r):
            path = Drawing.Drawing2D.GraphicsPath()
            d = 2 * r
            path.AddArc(x, y, d, d, 180, 90)
            path.AddArc(x + w - d, y, d, d, 270, 90)
            path.AddArc(x + w - d, y + h - d, d, d, 0, 90)
            path.AddArc(x, y + h - d, d, d, 90, 90)
            path.CloseFigure()
            return path

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        user32.GetDC.restype = ctypes.c_void_p
        gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
        gdi32.SelectObject.restype = ctypes.c_void_p
        user32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                             ctypes.c_void_p]
        user32.SetWindowLongPtrW.restype = ctypes.c_void_p

        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        class SIZE(ctypes.Structure):
            _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]

        class BLENDFUNCTION(ctypes.Structure):
            _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                        ("SourceConstantAlpha", ctypes.c_ubyte),
                        ("AlphaFormat", ctypes.c_ubyte)]

        form = Form()
        form.FormBorderStyle = getattr(FormBorderStyle, "None")
        form.StartPosition = FormStartPosition.Manual
        form.ShowInTaskbar = False
        form.Text = "CilantroTabFrame"
        form.Size = Drawing.Size(10, 10)
        hwnd_self = int(form.Handle.ToInt64())
        # 分层 + 点击穿透 + 不激活 + 工具窗（不进 Alt-Tab）
        GWL_EXSTYLE = -20
        ex = user32.GetWindowLongW(hwnd_self, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd_self, GWL_EXSTYLE,
                              ex | 0x00080000 | 0x00000020 | 0x08000000 | 0x00000080)

        state = {"main": 0, "rect": None, "theme": None, "shown": False,
                 "last_seen": time.time(),
                 "hook": None, "hook_cb": None, "hook_main": 0,
                 "hook_rect": None, "rendered": None, "last_change": 0.0,
                 "cache": {"dark": None, "light": None}, "cache_size": None,
                 "parent": int(parent_s) if str(parent_s).isdigit() else 0,
                 "parent_at": 0.0, "maxflag": False, "max_at": 0.0}

        # 框色跟主题走本地服务这条线：页面每次 applyTheme 都把主题报给
        # 服务，边框层从服务读——同一个数据源，不猜、不采样、不落后。
        # （采样屏幕像素已证伪：WebView2 窗口在 GDI 屏幕面上读到的就是
        # 那块白色重定向底板，深色界面采出白色、框就画成了白色。）
        import urllib.request
        _opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        _theme_url = f"http://127.0.0.1:{port_s}/api/ui-theme"
        _fetch = {"at": 0.0, "theme": None}

        def _fetch_theme():
            now = time.time()
            if now - _fetch["at"] < 0.03:
                return _fetch["theme"]
            _fetch["at"] = now
            try:
                with _opener.open(_theme_url, timeout=0.4) as r:
                    data = json.loads(r.read().decode("utf-8"))
                t = (data.get("data") or {}).get("theme")
                if t in ("light", "dark"):
                    _fetch["theme"] = t
            except Exception:  # noqa: BLE001
                pass
            return _fetch["theme"]

        # 位置变化事件钩子：拖动时系统直接通知，不靠轮询追赶
        _WinEventProc = ctypes.WINFUNCTYPE(
            None, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
            ctypes.c_long, ctypes.c_long, ctypes.c_uint32, ctypes.c_uint32)
        user32.SetWinEventHook.restype = ctypes.c_void_p

        def _on_location(hhook, event, hwnd, id_obj, id_child, thread, t_ms):
            try:
                if hwnd and int(hwnd) == state["main"] and id_obj == 0:
                    r = wintypes.RECT()
                    if user32.GetWindowRect(hwnd, ctypes.byref(r)):
                        state["hook_rect"] = (r.left, r.top, r.right, r.bottom)
            except Exception:  # noqa: BLE001
                pass

        def _ensure_hook(main):
            if state["hook"] and state["hook_main"] == main:
                return
            try:
                if state["hook"]:
                    user32.UnhookWinEvent(state["hook"])
                    state["hook"] = None
                cb = _WinEventProc(_on_location)
                hook = user32.SetWinEventHook(
                    0x800B, 0x800B, None, cb, 0, 0, 0)  # LOCATIONCHANGE, OUTOFCONTEXT
                if hook:
                    state["hook"] = hook
                    state["hook_cb"] = cb  # 防回调被 GC
                    state["hook_main"] = main
            except Exception:  # noqa: BLE001
                state["hook"] = None

        def _render_bitmap(w, h, theme):
            """按指定主题把框（圆角框带+阴影）画成一张 HBITMAP。"""
            if theme == "light":
                frame_col = Drawing.Color.FromArgb(255, 245, 247, 249)
                edge_col = Drawing.Color.FromArgb(255, 228, 232, 238)
            else:
                frame_col = Drawing.Color.FromArgb(255, 11, 16, 10)
                edge_col = Drawing.Color.FromArgb(56, 121, 189, 69)
            bmp = Drawing.Bitmap(w + 2 * M, h + 2 * M,
                                 Drawing.Imaging.PixelFormat.Format32bppArgb)
            g = Drawing.Graphics.FromImage(bmp)
            try:
                g.SmoothingMode = Drawing.Drawing2D.SmoothingMode.AntiAlias
                g.Clear(Drawing.Color.Transparent)
                # 阴影：多层渐扩的半透明黑圆角矩形叠出柔边
                for i in range(10, 0, -1):
                    grow = i * 1.3
                    alpha = 9
                    brush = Drawing.SolidBrush(
                        Drawing.Color.FromArgb(alpha, 0, 0, 0))
                    g.FillPath(brush, _rounded_path(M - grow, M - grow + 6,
                                                    w + 2 * grow, h + 2 * grow, 24))
                brush = Drawing.SolidBrush(Drawing.Color.FromArgb(52, 0, 0, 0))
                g.FillPath(brush, _rounded_path(M, M + 6, w, h, 24))
                # 边框带：外圆角填充 → 内圆角挖空
                brush = Drawing.SolidBrush(frame_col)
                g.FillPath(brush, _rounded_path(M, M, w, h, 24))
                pen = Drawing.Pen(edge_col, 1)
                g.DrawPath(pen, _rounded_path(M, M, w - 1, h - 1, 24))
                g.CompositingMode = Drawing.Drawing2D.CompositingMode.SourceCopy
                clear = Drawing.SolidBrush(Drawing.Color.Transparent)
                g.FillPath(clear, _rounded_path(M + 10, M + 10, w - 20, h - 20, 14))
                g.CompositingMode = Drawing.Drawing2D.CompositingMode.SourceOver
            finally:
                g.Dispose()
            hbitmap = int(bmp.GetHbitmap(
                Drawing.Color.FromArgb(0, 0, 0, 0)).ToInt64())
            bmp.Dispose()
            return hbitmap

        def _present(rect, hbitmap) -> None:
            """把一张已画好的框图贴到分层窗上（毫秒级，不重画）。"""
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            screen_dc = user32.GetDC(None)
            mem_dc = gdi32.CreateCompatibleDC(screen_dc)
            old = gdi32.SelectObject(mem_dc, hbitmap)
            try:
                pos = POINT(rect.left - M, rect.top - M)
                size = SIZE(w + 2 * M, h + 2 * M)
                src = POINT(0, 0)
                blend = BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER + AC_SRC_ALPHA
                user32.UpdateLayeredWindow(hwnd_self, screen_dc,
                                           ctypes.byref(pos), ctypes.byref(size),
                                           mem_dc, ctypes.byref(src), 0,
                                           ctypes.byref(blend), 2)  # ULW_ALPHA
            finally:
                gdi32.SelectObject(mem_dc, old)
                gdi32.DeleteDC(mem_dc)
                user32.ReleaseDC(None, screen_dc)
            if not state["shown"]:
                user32.ShowWindow(hwnd_self, 4)  # SW_SHOWNOACTIVATE
                state["shown"] = True

        def _drop_cache() -> None:
            for t in ("dark", "light"):
                hb = state["cache"].get(t)
                if hb:
                    gdi32.DeleteObject(hb)
                    state["cache"][t] = None
            state["cache_size"] = None

        def _hide() -> None:
            if state["shown"]:
                user32.ShowWindow(hwnd_self, 0)  # SW_HIDE
                state["shown"] = False

        timer = Timer()
        timer.Interval = 30

        def _tick(sender, e):
            try:
                # 父进程（主程序）不在了就自退，不留残留进程
                if state["parent"]:
                    now0 = time.time()
                    if now0 - state["parent_at"] > 1.0:
                        state["parent_at"] = now0
                        if not _pid_alive(state["parent"]):
                            timer.Stop()
                            form.Close()
                            return
                # 最大化标记（主程序手动贴工作区时系统 IsZoomed 不成立，
                # 靠标记文件同步：最大化时边框层同样要藏起来）
                now1 = time.time()
                if now1 - state["max_at"] > 0.25:
                    state["max_at"] = now1
                    try:
                        state["maxflag"] = (Path(home_s) / "logs" / "maximized.txt") \
                            .read_text(encoding="utf-8").strip() == "1"
                    except OSError:
                        state["maxflag"] = False
                main = state["main"]
                if main and not user32.IsWindow(main):
                    main = 0
                    state["main"] = 0
                if not main:
                    main = _find_main_window()
                    if main:
                        state["main"] = main
                        # 设为附属窗：恒在主窗之上、随主窗一起最小化
                        user32.SetWindowLongPtrW(hwnd_self, -8,
                                                 ctypes.c_void_p(main))
                if not main:
                    _hide()
                    if time.time() - state["last_seen"] > 10:
                        timer.Stop()
                        form.Close()
                    return
                state["last_seen"] = time.time()
                _ensure_hook(main)
                if user32.IsIconic(main) or user32.IsZoomed(main) \
                        or state["maxflag"] or not user32.IsWindowVisible(main):
                    _hide()
                    state["rect"] = None
                    state["rendered"] = None
                    return
                cur = state["hook_rect"]
                state["hook_rect"] = None
                if cur is None:
                    rect = wintypes.RECT()
                    if not user32.GetWindowRect(main, ctypes.byref(rect)):
                        return
                    cur = (rect.left, rect.top, rect.right, rect.bottom)
                theme = _fetch_theme()
                if theme is None:
                    # 页面还没把主题报到服务：宁可不显示，也不猜色
                    _hide()
                    state["rect"] = None
                    return
                state["theme"] = theme
                if cur != state["rect"]:
                    # 窗口还在动：边框层先藏起来。独立分层窗跟拖动天然
                    # 慢半拍，硬跟就是拖影；停稳 120ms 再按最终位置出框
                    state["rect"] = cur
                    state["last_change"] = time.time()
                    _hide()
                    return
                size = (cur[2] - cur[0], cur[3] - cur[1])
                if state["cache_size"] != size:
                    _drop_cache()
                    state["cache_size"] = size
                if state["rendered"] != (cur, theme) and \
                        time.time() - state["last_change"] >= 0.12:
                    # 两张框图都在缓存里备齐：主题切换只是换贴缓存图，
                    # 不再现画——点击到框变色只剩一节拍 + 一次呈现
                    for t in ("dark", "light"):
                        if not state["cache"][t]:
                            state["cache"][t] = _render_bitmap(size[0], size[1], t)
                    rect = wintypes.RECT(cur[0], cur[1], cur[2], cur[3])
                    user32.SetWindowPos(hwnd_self, 0, cur[0] - M, cur[1] - M,
                                        cur[2] - cur[0] + 2 * M,
                                        cur[3] - cur[1] + 2 * M,
                                        0x0010)  # SWP_NOACTIVATE
                    _present(rect, state["cache"][theme])
                    state["rendered"] = (cur, theme)
            except Exception:  # noqa: BLE001
                pass

        timer.Tick += _tick
        timer.Start()
        Application.Run(form)
    except Exception:  # noqa: BLE001 - 边框层出任何问题都不影响主程序
        pass
    return 0


def _spawn_frame(port: int = 60606):
    """拉起边框层进程（仅 Windows）；已有边框层在岗时新进程自退。
    返回 Popen 句柄供主程序退出时收尾；失败返回 None。"""
    if sys.platform != "win32":
        return None
    try:
        from cilantrotab import paths

        cmd = _relaunch_cmd() + ["--frame", str(paths.app_home()), str(port),
                                 str(os.getpid())]
        return subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    except Exception:  # noqa: BLE001
        return None

_SINGLE_HANDLE = None  # 单实例句柄（互斥体/文件锁），保持存活到进程结束


def _acquire_single_instance() -> bool:
    """单实例守卫：第一个实例返回 True；已有实例在跑返回 False。
    Windows 用命名互斥体，其他平台用 app_home 下的 flock 文件锁。
    出任何错都放行（返回 True）——宁可多开，也不能把启动挡死。"""
    global _SINGLE_HANDLE
    if sys.platform == "win32":
        try:
            import ctypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            handle = kernel32.CreateMutexW(None, False,
                                           "Local\\CilantroTab.SingleInstance")
            if not handle:
                return True
            if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
                kernel32.CloseHandle(handle)
                return False
            _SINGLE_HANDLE = handle
            return True
        except Exception:  # noqa: BLE001
            return True
    try:
        import fcntl

        from cilantrotab import paths

        home = paths.app_home()
        home.mkdir(parents=True, exist_ok=True)
        fd = os.open(home / "single-instance.lock", os.O_CREAT | os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        _SINGLE_HANDLE = fd
        return True
    except Exception:  # noqa: BLE001
        return True


def _activate_existing_window() -> None:
    """第二实例用：把已打开的 CilantroTab 窗口提到前台，然后自己退出。
    第一实例可能还在启动、窗口没建好，轮询等几秒。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        hwnd = 0
        for _ in range(20):
            hwnd = _find_main_window()
            if hwnd:
                break
            time.sleep(0.25)
        if not hwnd:
            return
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    except Exception:  # noqa: BLE001
        pass


def _splash_process(parent_pid_s: str, home_s: str) -> int:
    """载入窗进程本体（独立进程）：主进程初始化 WebView2 期间显示品牌
    载入窗（图标 + 名称 + 跑马灯进度条）。必须独立进程——主进程若卡在
    WebView2 初始化里，同进程的线程会一起饿死，载入窗得自己活着。
    父进程退出、就绪标记出现（主窗口 loaded）或 90 秒超时就自动关。"""
    if sys.platform != "win32":
        return 0
    try:
        parent_pid = int(parent_pid_s)
    except ValueError:
        return 2
    ready = Path(home_s) / "logs" / f"ready-{parent_pid}.flag"
    try:
        import clr  # pythonnet（pywebview 的依赖，打包里现成）

        clr.AddReference("System.Windows.Forms")
        clr.AddReference("System.Drawing")
        from System import Drawing
        from System.Windows.Forms import (Application, Form, FormBorderStyle,
                                          FormStartPosition, Label, PictureBox,
                                          PictureBoxSizeMode, Timer)

        Application.EnableVisualStyles()
        form = Form()
        form.FormBorderStyle = getattr(FormBorderStyle, "None")  # None 是 Python 关键字，只能 getattr 取
        form.StartPosition = FormStartPosition.CenterScreen
        form.Size = Drawing.Size(460, 320)
        form.BackColor = Drawing.Color.FromArgb(12, 18, 13)
        form.ShowInTaskbar = False
        form.TopMost = True
        form.Text = "CilantroTabSplash"
        form.DoubleBuffered = True

        spin = {"angle": -60}  # 亮绿弧段的起始角（0=3 点钟方向，顺时针）

        icon_img = None
        try:  # 圆环里的图标用随包的高清图（用户原图重制，512px），
            # 不再从 exe 里抠小图标放大——那只有 32px，必然糊
            from cilantrotab import paths as _spaths
            ip = _spaths.resource_dir() / "splash-icon.png"
            if ip.exists():
                icon_img = Drawing.Image.FromFile(str(ip))
        except Exception:  # noqa: BLE001
            icon_img = None

        def _on_paint(sender, e):
            try:
                g = e.Graphics
                pen = Drawing.Pen(Drawing.Color.FromArgb(46, 84, 54), 1)
                g.DrawRectangle(pen, 0, 0, form.Width - 1, form.Height - 1)
                # 圆形载入环：暗绿轨道 + 亮绿弧段（圆头），环心 (230,126)、半径 88
                g.SmoothingMode = Drawing.Drawing2D.SmoothingMode.AntiAlias
                track = Drawing.Pen(Drawing.Color.FromArgb(35, 64, 43), 7)
                g.DrawEllipse(track, 142, 38, 176, 176)
                arc_pen = Drawing.Pen(Drawing.Color.FromArgb(47, 214, 124), 7)
                arc_pen.StartCap = Drawing.Drawing2D.LineCap.Round
                arc_pen.EndCap = Drawing.Drawing2D.LineCap.Round
                g.DrawArc(arc_pen, 142, 38, 176, 176, spin["angle"], 115)
                if icon_img is not None:
                    g.InterpolationMode = \
                        Drawing.Drawing2D.InterpolationMode.HighQualityBicubic
                    g.PixelOffsetMode = \
                        Drawing.Drawing2D.PixelOffsetMode.HighQuality
                    g.DrawImage(icon_img, Drawing.Rectangle(182, 78, 96, 96))
            except Exception:  # noqa: BLE001
                pass

        form.Paint += _on_paint

        if icon_img is None:  # 高清图缺失时才退回 exe 小图标
            try:
                icon = Drawing.Icon.ExtractAssociatedIcon(Application.ExecutablePath)
                pic = PictureBox()
                pic.BackColor = form.BackColor
                pic.SizeMode = PictureBoxSizeMode.StretchImage
                pic.Image = icon.ToBitmap()
                pic.Size = Drawing.Size(96, 96)
                pic.Location = Drawing.Point((460 - 96) // 2, 126 - 48)
                form.Controls.Add(pic)
            except Exception:  # noqa: BLE001
                pass

        title = Label()
        title.Text = "CilantroTab"
        title.Font = Drawing.Font("Segoe UI", 20, Drawing.FontStyle.Bold)
        title.ForeColor = Drawing.Color.FromArgb(232, 245, 233)
        title.AutoSize = False
        title.Size = Drawing.Size(460, 40)
        title.Location = Drawing.Point(0, 224)
        title.TextAlign = Drawing.ContentAlignment.MiddleCenter
        form.Controls.Add(title)

        status = Label()
        status.Text = "加载资源中....."
        status.Font = Drawing.Font("Segoe UI", 10)
        status.ForeColor = Drawing.Color.FromArgb(157, 184, 164)
        status.AutoSize = False
        status.Size = Drawing.Size(460, 24)
        status.Location = Drawing.Point(0, 264)
        status.TextAlign = Drawing.ContentAlignment.MiddleCenter
        form.Controls.Add(status)

        started = time.time()
        timer = Timer()
        timer.Interval = 200

        def _tick(sender, e):
            if (ready.exists() or not _pid_alive(parent_pid)
                    or time.time() - started > 90):
                timer.Stop()
                form.Close()

        timer.Tick += _tick
        timer.Start()

        spin_timer = Timer()
        spin_timer.Interval = 30

        def _spin(sender, e):
            spin["angle"] = (spin["angle"] + 7) % 360
            form.Invalidate(Drawing.Rectangle(134, 30, 192, 192))

        spin_timer.Tick += _spin
        spin_timer.Start()
        Application.Run(form)
    except Exception:  # noqa: BLE001 - 载入窗出任何问题都不能影响主程序
        pass
    return 0


def _spawn_splash():
    """拉起独立载入窗进程（仅 Windows）；失败返回 None，不影响启动。"""
    if sys.platform != "win32":
        return None
    try:
        from cilantrotab import paths

        cmd = _relaunch_cmd() + ["--splash", str(os.getpid()),
                                 str(paths.app_home())]
        return subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
    except Exception:  # noqa: BLE001
        return None


def _seed_ebwebview(wv_dir: Path) -> None:
    """首启铺种子：data 里还没有 EBWebView 时，把随程序打包的已初始化
    EBWebView 种子（ebwebview-seed.zip，根目录即 EBWebView/）解开铺进去，
    让 WebView2 不再从零初始化（新目录首启卡死正是卡在这一步）。
    种子缺失或里面没有 EBWebView 时静默跳过，不影响启动。"""
    try:
        if (wv_dir / "EBWebView").exists():
            return
        from cilantrotab import paths

        seed = paths.resource_dir() / "ebwebview-seed.zip"
        if not seed.is_file():
            return
        import zipfile

        with zipfile.ZipFile(seed) as z:
            names = z.namelist()
            if not any(n.startswith("EBWebView/") for n in names):
                return  # 占位种子（还没有真档案）→ 不动
            for n in names:
                parts = Path(n).parts
                if Path(n).is_absolute() or any(p == ".." for p in parts):
                    continue
                target = wv_dir / n
                if n.endswith("/"):
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(n) as src, open(target, "wb") as dst:
                        dst.write(src.read())
        _slog("app-window: EBWebView seed applied")
    except Exception:  # noqa: BLE001 - 铺种子失败不挡启动
        pass


def _run_app_window(port: int) -> int:
    """独立软件窗口：本地服务照常起，界面装进 WebView2 无边框窗口（自绘标题栏）。"""
    import webview  # pywebview；缺失时 ImportError，由 main 回退

    from cilantrotab import paths, server

    _slog("app-window: serve begin")
    httpd, app = server.serve(port)
    _slog("app-window: serve ok")
    _spawn_external_watchdog()
    splash = _spawn_splash()
    try:  # 最大化标记复位，防上次运行的残留让边框层误判
        (paths.logs_dir() / "maximized.txt").write_text("0", encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    frame = _spawn_frame(port)
    atexit.register(app.launcher.stop_all)
    url = f"http://127.0.0.1:{port}/"
    try:
        _api_s = server.load_api_settings()
        if _api_s.get("internal"):
            # 控制台内部凭证经 URL fragment 交给页面（fragment 不发往服务端），
            # 页面据此给自己的 API 请求带凭证头；它与给 Agent 的外部令牌是两把
            url += "#t=" + _api_s["internal"]
    except Exception:  # noqa: BLE001 - 读令牌失败不挡启动
        pass
    t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
    t.start()
    try:
        api = _WindowApi()
        try:
            win = webview.create_window("CilantroTab", url, width=1280, height=820,
                                        min_size=(980, 600), frameless=True, js_api=api,
                                        easy_drag=False, text_select=True, hidden=True)
        except TypeError:  # 老版本 pywebview 不支持 hidden 参数
            win = webview.create_window("CilantroTab", url, width=1280, height=820,
                                        min_size=(980, 600), frameless=True, js_api=api,
                                        easy_drag=False, text_select=True)
        api.win = win

        _slog("app-window: window created")

        def _set_max_class(flag: bool) -> None:
            # 最大化时页面去掉圆角（贴满屏幕）；在线程里 evaluate_js，
            # 不在事件回调里同步调用，避免堵 UI 线程（v0.11.3 教训）
            def work() -> None:
                try:
                    win.evaluate_js(
                        f"document.body.classList.toggle('maximized', {str(flag).lower()})")
                except Exception:  # noqa: BLE001
                    pass
            threading.Thread(target=work, daemon=True).start()

        def _on_maximized() -> None:
            api.maximized = True
            api._sync_max()

        def _on_restored() -> None:
            api.maximized = False
            api._sync_max()

        def _on_resized(*_args) -> None:
            if not api.maximized:
                _apply_content_frame(win, False)

        try:
            win.events.maximized += _on_maximized
            win.events.restored += _on_restored
            win.events.resized += _on_resized
        except Exception:  # noqa: BLE001 - 事件名随 pywebview 版本差异，失败不影响使用
            pass
        # 手动最大化不走系统事件，状态同步走这个回调（方角 + 区域裁剪）
        api.on_max_change = lambda m: (_set_max_class(m), _apply_content_frame(win, m))

        def _on_closing(*_args):
            # 原生关闭（Alt+F4 等）先拦下，让页面走自己的退出确认弹窗；
            # 页面确认后调 quit_app 放行（allow_close）。evaluate_js 不能
            # 在事件回调里同步调（v0.11.3 教训），丢到线程里。
            if api.allow_close:
                return True

            def work() -> None:
                try:
                    win.evaluate_js("window.ctRequestClose && window.ctRequestClose()")
                except Exception:  # noqa: BLE001
                    pass
            threading.Thread(target=work, daemon=True).start()
            return False
        try:
            win.events.closing += _on_closing
        except Exception:  # noqa: BLE001
            pass

        shown = {"done": False}

        def _show_once() -> None:
            if shown["done"]:
                return
            shown["done"] = True
            try:
                win.show()
            except Exception:  # noqa: BLE001
                pass
            _apply_content_frame(win, api.maximized)

        def _on_loaded() -> None:
            # 只记日志+显示窗口：在 loaded 事件里同步 evaluate_js 会堵死 WebView2
            # 的 UI 线程（页面已渲染却假死）。标题栏改由页面 JS 轮询桥接就绪后自行显示。
            _slog("app-window: loaded")
            try:  # 给进程外看守的就绪信号
                (paths.logs_dir() / f"ready-{os.getpid()}.flag").write_text(
                    "ok", encoding="utf-8")
            except Exception:  # noqa: BLE001
                pass
            _show_once()
            if splash is not None:  # 主窗口出来了，载入窗立刻退场
                try:
                    splash.terminate()
                except Exception:  # noqa: BLE001
                    pass
        try:
            win.events.loaded += _on_loaded
        except Exception:  # noqa: BLE001
            pass

        def _watchdog() -> None:
            # loaded 万一迟迟不来（偶发初始化卡顿），6 秒后也要把窗口亮出来
            time.sleep(6)
            if not shown["done"]:
                _slog("app-window: watchdog show")
                _show_once()
        threading.Thread(target=_watchdog, daemon=True).start()
        wv_dir = paths.app_home() / "webview"
        wv_dir.mkdir(parents=True, exist_ok=True)
        _seed_ebwebview(wv_dir)
        _kill_stale_webview(wv_dir)
        _slog("app-window: webview.start begin")
        webview.start(private_mode=False, storage_path=str(wv_dir))  # 阻塞到窗口关闭
        _slog("app-window: webview.start returned")
    finally:
        if splash is not None:
            try:
                splash.terminate()
            except Exception:  # noqa: BLE001
                pass
        if frame is not None:
            try:
                frame.terminate()
            except Exception:  # noqa: BLE001
                pass
        app.launcher.stop_all()
        httpd.shutdown()
    return 0


def _fatal(e: BaseException) -> None:
    """打包成 --windowed 后没有控制台，致命错误写日志并弹窗提示。"""
    text = "".join(traceback.format_exception(e))
    try:
        from cilantrotab import paths
        paths.ensure_dirs()
        (paths.logs_dir() / "cilantrotab-error.log").write_text(text, encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    print(text, file=sys.stderr)
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                None, f"CilantroTab 启动失败，详情见数据目录 logs\\cilantrotab-error.log\n\n{e}",
                "CilantroTab", 0x10)
        except Exception:  # noqa: BLE001
            pass


def main() -> int:
    if len(sys.argv) > 4 and sys.argv[1] == "--watchdog":
        return _watchdog_process(sys.argv[2], sys.argv[3], sys.argv[4])
    if len(sys.argv) > 3 and sys.argv[1] == "--splash":
        return _splash_process(sys.argv[2], sys.argv[3])
    if len(sys.argv) > 2 and sys.argv[1] == "--frame":
        return _frame_process(sys.argv[2],
                              sys.argv[3] if len(sys.argv) > 3 else "60606",
                              sys.argv[4] if len(sys.argv) > 4 else "0")
    ap = argparse.ArgumentParser(description="CilantroTab 本地多环境指纹浏览器")
    ap.add_argument("--gui", action="store_true", help="Tk 桌面界面")
    ap.add_argument("--port", type=int, default=60606)
    args = ap.parse_args()

    if not args.gui:
        if not _acquire_single_instance():
            _activate_existing_window()
            return 0
        try:
            return _run_app_window(args.port)
        except Exception:  # noqa: BLE001 - pywebview 缺失/WebView2 不可用 → 回退
            pass
    try:
        import tkinter  # noqa: F401
        from cilantrotab.gui import run_gui
        return run_gui()
    except ImportError:
        pass
    _slog("fatal: no usable UI (app window failed and tkinter unavailable)")
    return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:  # noqa: BLE001
        _fatal(e)
        raise SystemExit(1)
