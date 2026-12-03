"""CilantroTab 桌面界面（Tkinter）：普通指纹浏览器式的原生窗口。

布局：顶部内核状态条 → 工具栏 → 环境列表（表格）→ 底部状态栏。
所有耗时操作（启动/停止/代理校验/内核导入）走后台线程 + 队列回主线程刷 UI；
内核下载本身由 KernelManager 的线程执行，这里只轮询状态。
后端复用 server.App（store / proxy / kernel / launcher），与网页控制台同一套逻辑。
"""
from __future__ import annotations

import queue
import secrets
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import paths, store
from .proxy import parse_proxy_link
from .server import App

_REFRESH_MS = 1500


class TapEditor(tk.Toplevel):
    """新建/编辑环境对话框，字段与 store.validate_tap 对齐。"""

    def __init__(self, master: "CilantroTabGUI", tap: dict | None) -> None:
        super().__init__(master.root)
        self.gui = master
        self.tap = tap  # None = 新建
        self.title("新建环境" if tap is None else f"编辑环境 - {tap.get('name', '')}")
        self.resizable(False, False)
        self.transient(master.root)
        self.grab_set()

        src = dict(store.DEFAULTS)
        if tap:
            src.update(tap)
        self.vars: dict[str, tk.StringVar] = {}

        rows: list[tuple[str, str, list[str] | None]] = [
            ("名称 *", "name", None),
            ("标签（逗号分隔）", "tags", None),
            ("指纹种子", "seed", None),
            ("模拟系统", "platform", list(store.PLATFORMS)),
            ("系统版本", "platform_version", None),
            ("浏览器品牌", "brand", list(store.BRANDS)),
            ("语言", "language", None),
            ("时区", "timezone", None),
            ("缩放 DPR", "dpr", ["1.0", "1.25", "1.5"]),
            ("窗口（maximized 或 1280x800）", "window", None),
            ("代理链接", "proxy_link", None),
            ("额外启动参数", "extra_flags", None),
        ]
        frm = ttk.Frame(self, padding=12)
        frm.grid(sticky="nsew")
        for i, (label, key, choices) in enumerate(rows):
            ttk.Label(frm, text=label).grid(row=i, column=0, sticky="w", pady=3, padx=(0, 8))
            val = src.get(key, "")
            if key == "tags" and isinstance(val, list):
                val = ", ".join(val)
            var = tk.StringVar(value=str(val))
            self.vars[key] = var
            if choices:
                w = ttk.Combobox(frm, textvariable=var, values=choices, width=44, state="readonly")
            else:
                w = ttk.Entry(frm, textvariable=var, width=46)
            w.grid(row=i, column=1, sticky="ew", pady=3)
            if key == "seed":
                ttk.Button(frm, text="随机", width=6,
                           command=lambda: var.set(str(secrets.randbelow(90_000_000) + 10_000_000))
                           ).grid(row=i, column=2, padx=(6, 0))
            if key == "proxy_link":
                ttk.Button(frm, text="校验", width=6,
                           command=self._check_proxy).grid(row=i, column=2, padx=(6, 0))

        self.check_label = ttk.Label(frm, text="")
        self.check_label.grid(row=len(rows), column=0, columnspan=3, sticky="w", pady=(6, 0))

        btns = ttk.Frame(frm)
        btns.grid(row=len(rows) + 1, column=0, columnspan=3, sticky="e", pady=(10, 0))
        ttk.Button(btns, text="取消", command=self.destroy).pack(side="right")
        ttk.Button(btns, text="保存", command=self._save).pack(side="right", padx=(0, 8))

    # ------------------------------------------------------------
    def _check_proxy(self) -> None:
        link = self.vars["proxy_link"].get().strip()
        if not link:
            self.check_label.configure(text="先填代理链接（留空 = 直连，不用校验）")
            return
        self.check_label.configure(text="校验中 ...")
        port = int(self.tap["proxy_port"]) if self.tap and self.tap.get("proxy_port") else store.PORT_BASE

        def work():
            try:
                outbound = parse_proxy_link(link)
                self.gui.app.proxy.check_config(outbound, port)
                return f"配置合法：{outbound.get('type')}  {outbound.get('server')}:{outbound.get('server_port')}"
            except Exception as e:  # noqa: BLE001
                return f"校验失败：{e}"

        self.gui.run_bg(work, self.check_label.configure)

    def _save(self) -> None:
        data = {k: v.get() for k, v in self.vars.items()}
        try:
            data["dpr"] = float(data["dpr"])
        except ValueError:
            data["dpr"] = 1.0
        try:
            if self.tap is None:
                store.create_tap(data)
            else:
                store.update_tap(self.tap["id"], data)
        except (ValueError, KeyError) as e:
            messagebox.showerror("保存失败", str(e), parent=self)
            return
        self.gui.refresh_taps()
        self.destroy()


class CilantroTabGUI:
    def __init__(self) -> None:
        self.app = App()
        self.q: queue.Queue = queue.Queue()
        self.root = tk.Tk()
        self.root.title("CilantroTab - 指纹浏览器")
        self.root.geometry("960x580")
        self.root.minsize(820, 480)
        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.refresh_all()
        self.root.after(_REFRESH_MS, self._tick)

    # ------------------------------------------------------------ UI 搭建
    def _build(self) -> None:
        top = ttk.Frame(self.root, padding=(10, 8))
        top.pack(fill="x")
        ttk.Label(top, text="指纹内核：").pack(side="left")
        self.kernel_label = ttk.Label(top, text="检查中 ...")
        self.kernel_label.pack(side="left")
        self.btn_download = ttk.Button(top, text="下载内核", command=self._download_kernel)
        self.btn_download.pack(side="left", padx=(12, 0))
        ttk.Button(top, text="导入内核", command=self._import_kernel).pack(side="left", padx=(6, 0))
        self.progress = ttk.Progressbar(top, mode="determinate", length=220)
        self.progress.pack(side="left", padx=(12, 0))
        self.progress_label = ttk.Label(top, text="")
        self.progress_label.pack(side="left", padx=(6, 0))

        bar = ttk.Frame(self.root, padding=(10, 0))
        bar.pack(fill="x")
        ttk.Button(bar, text="新建环境", command=lambda: TapEditor(self, None)).pack(side="left")
        ttk.Button(bar, text="编辑", command=self._edit_selected).pack(side="left", padx=(6, 0))
        ttk.Button(bar, text="启动", command=lambda: self._start_stop(True)).pack(side="left", padx=(6, 0))
        ttk.Button(bar, text="停止", command=lambda: self._start_stop(False)).pack(side="left", padx=(6, 0))
        ttk.Button(bar, text="删除", command=self._delete_selected).pack(side="left", padx=(6, 0))
        ttk.Button(bar, text="刷新", command=self.refresh_all).pack(side="left", padx=(6, 0))

        cols = ("name", "status", "platform", "brand", "language", "timezone", "proxy", "port")
        heads = {"name": "名称", "status": "状态", "platform": "系统", "brand": "品牌",
                 "language": "语言", "timezone": "时区", "proxy": "代理", "port": "端口"}
        widths = {"name": 170, "status": 76, "platform": 76, "brand": 76,
                  "language": 86, "timezone": 140, "proxy": 220, "port": 56}
        wrap = ttk.Frame(self.root, padding=(10, 8))
        wrap.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(wrap, columns=cols, show="headings", selectmode="browse")
        for c in cols:
            self.tree.heading(c, text=heads[c])
            self.tree.column(c, width=widths[c], anchor="w")
        self.tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        sb.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.bind("<Double-1>", lambda _e: self._start_stop(True))

        self.status = ttk.Label(self.root, text="", anchor="w", padding=(10, 4))
        self.status.pack(fill="x", side="bottom")

    # ------------------------------------------------------------ 后台任务
    def run_bg(self, fn, on_done) -> None:
        def work():
            try:
                self.q.put((on_done, fn(), None))
            except Exception as e:  # noqa: BLE001
                self.q.put((on_done, None, e))
        threading.Thread(target=work, daemon=True).start()

    def _drain_queue(self) -> None:
        while True:
            try:
                on_done, result, err = self.q.get_nowait()
            except queue.Empty:
                return
            if err is not None:
                messagebox.showerror("操作失败", str(err), parent=self.root)
            elif on_done is not None:
                try:
                    on_done(result)
                except TypeError:
                    try:
                        on_done(text=str(result))
                    except Exception:  # noqa: BLE001 - 对话框可能已被关闭
                        pass
                except Exception:  # noqa: BLE001 - 目标控件可能已销毁
                    pass

    # ------------------------------------------------------------ 刷新
    def _tick(self) -> None:
        self._drain_queue()
        self.refresh_all()
        self.root.after(_REFRESH_MS, self._tick)

    def refresh_all(self) -> None:
        self.refresh_kernel()
        self.refresh_taps()

    def refresh_kernel(self) -> None:
        st = self.app.kernel.status()
        state = self.app.kernel.state.get("status", "idle")
        if st["installed"]:
            self.kernel_label.configure(text=f"已安装 v{st['version']}")
            self.btn_download.configure(state="disabled")
            self.progress.configure(value=0)
            self.progress_label.configure(text="")
        elif state == "downloading":
            total = max(int(st.get("total") or st["size"]), 1)
            recv = int(self.app.kernel.state.get("received") or 0)
            self.kernel_label.configure(text=f"下载中（{self.app.kernel.state.get('source', '')}）")
            self.progress.configure(maximum=total, value=recv)
            self.progress_label.configure(text=f"{recv / 1e6:.0f} / {total / 1e6:.0f} MB")
            self.btn_download.configure(state="disabled")
        elif state in ("verifying", "extracting"):
            self.kernel_label.configure(text="校验/解压中 ...")
            self.btn_download.configure(state="disabled")
        elif state == "error":
            self.kernel_label.configure(text="未安装（上次下载失败）")
            self.progress_label.configure(text=str(self.app.kernel.state.get("error", ""))[:60])
            self.btn_download.configure(state="normal")
        else:
            mb = int(st["size"]) / 1e6
            self.kernel_label.configure(text=f"未安装（约 {mb:.0f} MB，启动环境前需先装）")
            self.btn_download.configure(state="normal")

    def refresh_taps(self) -> None:
        selected = self._selected_id()
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        views = self.app.list_taps()
        for v in views:
            self.tree.insert("", "end", iid=v["id"], values=(
                v.get("name", ""), "运行中" if v.get("running") else "已停止",
                v.get("platform", ""), v.get("brand", ""), v.get("language", ""),
                v.get("timezone", ""), v.get("proxy_masked", ""), v.get("proxy_port", "")))
        if selected and self.tree.exists(selected):
            self.tree.selection_set(selected)
        running = sum(1 for v in views if v.get("running"))
        self.status.configure(
            text=f"共 {len(views)} 个环境，{running} 个运行中    数据目录：{paths.app_home()}")

    # ------------------------------------------------------------ 动作
    def _selected_id(self) -> str | None:
        sel = self.tree.selection()
        return sel[0] if sel else None

    def _edit_selected(self) -> None:
        tap_id = self._selected_id()
        if not tap_id:
            messagebox.showinfo("提示", "先在列表里选一个环境", parent=self.root)
            return
        tap = store.get_tap(tap_id)
        if tap:
            TapEditor(self, tap)

    def _start_stop(self, start: bool) -> None:
        tap_id = self._selected_id()
        if not tap_id:
            messagebox.showinfo("提示", "先在列表里选一个环境", parent=self.root)
            return
        if start and not self.app.kernel.status()["installed"]:
            messagebox.showwarning("内核未安装", "先点顶部的「下载内核」或「导入内核」", parent=self.root)
            return

        def work():
            if start:
                self.app.launcher.start(tap_id)
            else:
                self.app.launcher.stop(tap_id)
            return None

        self.run_bg(work, lambda _r: self.refresh_taps())

    def _delete_selected(self) -> None:
        tap_id = self._selected_id()
        if not tap_id:
            messagebox.showinfo("提示", "先在列表里选一个环境", parent=self.root)
            return
        tap = store.get_tap(tap_id)
        name = tap.get("name", tap_id) if tap else tap_id
        if not messagebox.askyesno("删除环境", f"确定删除「{name}」？\n（只删配置，浏览器数据保留在数据目录）",
                                   parent=self.root):
            return

        def work():
            self.app.launcher.stop(tap_id)
            store.delete_tap(tap_id)
            return None

        self.run_bg(work, lambda _r: self.refresh_taps())

    def _download_kernel(self) -> None:
        if self.app.kernel.start_download():
            self.refresh_kernel()

    def _import_kernel(self) -> None:
        p = filedialog.askopenfilename(title="选择内核 zip 包",
                                       filetypes=[("Zip 包", "*.zip"), ("所有文件", "*.*")])
        if not p:
            return
        self.kernel_label.configure(text="导入校验中 ...")

        def work():
            self.app.kernel.import_zip(Path(p))
            return None

        self.run_bg(work, lambda _r: self.refresh_kernel())

    # ------------------------------------------------------------ 退出
    def _on_close(self) -> None:
        running = [v for v in self.app.list_taps() if v.get("running")]
        if running:
            names = "、".join(f"#{v.get('num') or '?'} {v.get('name')}" for v in running)
            if not messagebox.askyesno(
                    "退出 CilantroTab",
                    f"有 {len(running)} 个环境正在运行：{names}，退出将全部关闭。确定退出？",
                    parent=self.root):
                return
        elif not messagebox.askyesno("退出 CilantroTab", "确定要退出 CilantroTab 吗？",
                                     parent=self.root):
            return
        try:
            self.app.launcher.stop_all()
        except Exception:  # noqa: BLE001
            pass
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def run_gui() -> int:
    CilantroTabGUI().run()
    return 0
