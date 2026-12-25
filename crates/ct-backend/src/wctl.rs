//! 窗口控制桥（第三阶段新增）：桌面壳（Tauri）把窗口操作的具体实现
//! 注册进 AppState，后端 `POST /api/internal/window` 端点据此执行。
//!
//! 设计动机：现版（pywebview）页面标题栏按钮全走 JS 桥，桥注入失败
//! 时按钮全死（用户反馈「打开卡死」的来源之一）。新版页面不改一字，
//! 壳在页面脚本运行前注入同名 `window.pywebview.api` 垫片，垫片改走
//! 这条本地 HTTP 内部通道（带内部凭证）——页面能打开，按钮就能用，
//! 通道与页面取数据的通道是同一条，不依赖任何桥注入时机。
//!
//! 无壳运行（独立 ct-backend 二进制）时不注册实现，端点返回 501。

pub trait WindowControl: Send + Sync {
    /// 最小化主窗口。
    fn minimize(&self);
    /// 隐藏主窗口到系统托盘。
    fn hide_to_tray(&self);
    /// 托盘菜单文案跟随界面语言（zh/en）。
    fn set_tray_lang(&self, lang: &str);
    /// 切换最大化/还原，返回切换后的最大化状态（页面据此同步按钮图标，
    /// 对齐现版 _WindowApi.toggle_maximize 的返回值）。
    fn toggle_maximize(&self) -> bool;
    /// 立即关闭窗口（对齐现版 api.close：页面关闭确认流程走完后的
    /// 兜底路径，正常退出走 quit）。
    fn close(&self);
    /// 页面已确认退出：放行系统关闭拦截并关闭窗口，应用随后退出
    /// （对齐现版 api.quit_app + allow_close 语义）。
    fn quit(&self);
    /// 开始一次系统级窗口拖动（标题栏按下时调用，对齐现版
    /// pywebview 的 drag-region 拖动）。
    fn start_dragging(&self);
    /// 在系统默认浏览器打开本机页面（地址白名单校验在 server 层做，
    /// 对齐规格第 223 条）；返回是否成功，失败页面会走 window.open 兜底。
    fn open_local_page(&self, url: &str) -> bool;
    /// 弹系统保存对话框，返回用户选定路径；取消/失败返回空串。
    /// 返回路径补 `.cttap` 后缀的规则在 server 层统一做（对齐现版）。
    fn pick_save_path(&self, default_name: &str) -> String;
}
