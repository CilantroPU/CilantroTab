//! Windows 窗口外观分流：按系统版本走两条路。
//!
//! - Windows 11（build ≥ 22000）：完全原生——不裁剪、不动阴影，
//!   圆角与阴影都由 DWM 提供，本模块的 apply 一律不动作。
//! - Windows 10：DWM 没有原生圆角，且它的阴影与裁剪窗口不合拍
//!   （会贴着裁剪形状画出一圈粗灰边），故建窗时就关掉系统阴影
//!   （main.rs 的 builder 先关、Win11 由 init 恢复），只靠
//!   SetWindowRgn 圆角裁剪定形。例外：最大化期间临时打开阴影、
//!   还原后关回（sync_shadow，第三层实验，见文末一段）。
//!
//! 裁剪办法（Win10 分支）：把方形窗口裁成与页面一致的 24 CSS px
//! 圆角，并把区域相对窗口边界内缩 1 物理像素——最外圈 1px 正是
//! Windows 给无边框窗口画的深色边框线（左/右/下三边），内缩后它
//! 落在窗口区域之外，线和方角一起消失。此裁法在现版 v1.1.1 的
//! 内容窗上长期验证过；本壳不恢复边框层进程。
//!
//! 最大化时撤除区域（全矩形），与页面 body.maximized 的方角状态
//! 保持一致；同步时机沿用壳里既有的两处最大化同步点
//! （WindowControl::toggle_maximize 与 WindowEvent::Resized），
//! 尺寸/最大化变化走 Resized、缩放变化走 ScaleFactorChanged，
//! 每次都现取窗口尺寸与 scale_factor 重算，不另存一套状态。
//!
//! 最大化客户区另有一处校正（与外观分流无关，Win10/Win11 都装）：
//! tao 0.38 的 WM_NCCALCSIZE 处理里，最大化时把客户区设为工作区
//! 的修正挂在 GetWindowPlacement().showCmd 的状态查询上
//! （tao util::is_maximized），而尺寸计算消息在窗口尺寸/位置
//! 变更过程中送达，该判定命中与否与时序有关；没命中且阴影
//! 关闭时 tao 对客户区原样不改，最大化就可能留下一条约一个
//! 边框厚度的缝（真机实测左/上露下层窗口，右/下溢出屏幕外
//! 不可见）。本模块在 init 里给主窗口挂子类（SetWindowSubclass），
//! 只拦最大化（以 IsZoomed 样式位判定，尺寸计算期间可靠）时的
//! WM_NCCALCSIZE：客户区直接写成窗口所在显示器的工作区
//! （任务栏自动隐藏的边让 1px，与 tao 原处理逐值一致），并
//! 吞掉消息不再让 tao 二次计算；其余消息一律透传原过程，
//! 还原路径不做任何处理。
//!
//! 版本判定拆成纯函数 is_windows_11(build) 以便单测；build 号由
//! RtlGetVersion 提供（经 GetModuleHandleW/GetProcAddress 动态
//! 解析，只依赖 kernel32 导入，与仓库手写 FFI 风格一致）。
//! 几何计算同为纯函数；只有真正调 Win32 的部分是 Windows 专属，
//! 其他平台 apply/init 为空操作。
//!
//! 最大化缝的第二层（真机诊断实锤，本版修复）：6ee5fa8 的客户区
//! 校正后，顶层客户区已精确铺满工作区，但页面内容层（wry 的
//! WRY_WEBVIEW 子窗口）整体向右下偏了恰好一个边框厚度（8px，
//! 真机截图逐像素量测）。机制：子窗口的落点由 tauri-runtime-wry
//! 在 tao 的 Resized 事件里按 tao 的内部几何记账重摆
//! （WebviewWrapper::resize_in → wry set_bounds_inner 的
//! SetWindowPos），而 tao 无边框阴影模式的记账带着 shadow
//! insets（util::calculate_insets_for_dpi：SM_CXSIZEFRAME +
//! SM_CXPADDEDBORDER = 4+4 = 8px @96dpi）；最大化时我们的拦截
//! 已把真实客户区改对，tao 的记账却没同步清零，子窗口便按旧
//! 记账落在 (+8,+8)。修法：最大化落定（SIZE_MAXIMIZED）与还原
//! 落定（最大化后的首个 SIZE_RESTORED）后，各帖一条私有消息到
//! UI 线程（排在 wry/tauri 自身重摆之后），把 WRY_WEBVIEW 子
//! 窗口校正到 (0,0,客户区宽,客户区高)；只在落点或尺寸不符时
//! 才动手，无变化不抢、不与常规 resize 打架，每次落定只做一次。
//!
//! 最大化缝的第三层（本版实验）：上一版的落定校正在真机日志里
//! 记的是 already exact（子窗口落定后精确位于 (0,0) 铺满客户区、
//! 校正 no-op），顶层客户区也精确，但用户亲眼确认缝仍在；结合
//! 截图逐像素量测（页面地标整体 +8+8、左上 L 形带透出后方
//! 窗口），位移只可能发生在 DWM 合成顶层窗口表面的锚点层。
//! 另一条线索：缝首次出现在关阴影的 d3256b9；阴影开着的版本
//! 用户只抱怨正常态灰框、从没提最大化缝。故本版只动一个变量：
//! Win10 窗口进入最大化时打开 DWM 阴影、还原后关回，正常态
//! 保持关（灰框不回归），挂钩在壳里既有的两处最大化状态同步点。
//!
//! 机制须先纠正一个流行误解（tao 0.38.0 源码实查）：tao 的
//! Windows 阴影不经 DwmExtendFrameIntoClientArea——全仓无此
//! 调用（唯一的 DWM 调用是 dark_mode 的 DwmSetWindowAttribute）。
//! tao 的窗口样式恒带 WS_CAPTION|WS_THICKFRAME，阴影是 DWM 给
//! 有框窗口的标准投影；set_shadow 只翻 MARKER_UNDECORATED_SHADOW
//! 标志位，经 WindowState::apply_diff 重发一遍样式（样式位本身
//! 不变）并 SetWindowPos(SWP_FRAMECHANGED) 逼 DWM 重算窗口框，
//! 标志位本身只影响非最大化时 WM_NCCALCSIZE 的客户区内缩
//! （calculate_insets_for_dpi），最大化分支并不看它，我们的子类
//! 拦截也不看它。所以本实验真正改变的是「最大化落定时 tao 的
//! 阴影记账 + 一轮 FRAMECHANGED」——若 DWM 的表面锚点正是按
//! 这套有框记账推导的，缝应当随之消失；若真机仍在，说明锚点
//! 与阴影记账无关，此路排除。set_shadow 在 tao 侧经
//! execute_in_thread 异步落到 UI 线程，且 tao 在 WM_SIZE 里已
//! 先行同步自己的 MAXIMIZED 标志位，apply_diff 不会把已还原的
//! 窗口弹回最大化（已对源码核实触发条件）。
//!
//! 诊断日志保留（本版）：子类安装结果、WM_NCCALCSIZE/WM_SIZE/
//! WM_WINDOWPOSCHANGED 的关键量、落定快照与校正结果逐行写入
//! 数据目录 logs/window-diag.log（与 startup.log 同处）；校正后
//! 另记一轮 settle 快照，子窗口校正后的屏幕矩形可直接对读；
//! 阴影同步另记 SHADOW 行，便于与 SETTLE/SNAP 对读。
//! 本轮另在 START 与每轮 SNAP 加记 DWM 扩展边框
//! （DWMWA_EXTENDED_FRAME_BOUNDS，dwmapi 动态解析）及它对同一
//! 时刻 GetWindowRect 的四边差 efbVsWin：上一轮两轮启动的全部
//! Win32 读数逐值相同、缝却只在第二轮出现，差别只可能在 DWM
//! 合成锚点，这一读数专为量它而加；仍是只读查询，失败只记
//! 失败形态，绝不影响窗口行为。
//!
//! 最大化缝的第四层（本版结构性修法，定案）：证据链最终坐实——
//! 坏状态下露出的就是最大化窗口矩形比工作区多出的那圈边框环
//! （环宽 = SM_CXSIZEFRAME + SM_CXPADDEDBORDER，随缩放变：
//! 100% 时 8px、125% 时 9px，与真机肉眼所见缝宽逐值对上），
//! 环内带 DWM 画的原生标题栏渲染（自家图标与原生三按钮）。
//! 触发点（DWM 呈现锚点为何在部分启动里错位）所有 Win32/DWM
//! 读数都量不到，故不再追触发点，直接拆结构：子类处理
//! WM_GETMINMAXINFO 时先透传 tao 的原处理，再把 ptMaxPosition /
//! ptMaxSize 覆写为窗口所在显示器的工作区——最大化窗口矩形与
//! 工作区完全重合，环不存在，DWM 按哪个原点呈现都无环可露。
//! 每次覆写记 GETMINMAXINFO 行，供回日志核对修法是否生效。
//!
//! 最大化缝的第五层（本版换入口）：第四层的 GETMINMAXINFO 覆写
//! 在真机日志里证明执行了、值也对（maxPos=(0,0)、maxSize=
//! 1920x1040），但最大化那一刻 NCCALCSIZE 收到的提议矩形送
//! 进来时已经带环——tao 自己算好矩形直接摆位，不经系统的
//! MINMAXINFO 放置路径，那个口子白等。故本版把改写挪到
//! WM_WINDOWPOSCHANGING：一切摆位（系统、tao、双击标题栏、
//! Win+↑、拖拽吸附）生效前必经此处，提议矩形就在 lParam 的
//! WINDOWPOS 里，可当场改写。判定卡死：仅当提议是真实的
//! 位置+尺寸摆位（SWP_NOSIZE 与 SWP_NOMOVE 都未设）、且提议
//! 矩形恰好等于其所在显示器工作区向外均匀扩一圈环宽（四边
//! 环宽相等且在 1..=32）时，才把 WINDOWPOS 改写成工作区
//! 本身；其余提议（还原、拖动、手动缩放、最小化）一律原样
//! 放行。GETMINMAXINFO 覆写无害且语义正确，保留不动；每次
//! 改写记 WINDOWPOSCHANGING rewrite 行，供回日志核对。
//!
//! 最大化缝的第六层（本版定案，结构性修法）：前五层都在「有框」
//! 的前提下修补呈现，本层直接拆前提——Win10 分支在 init 里摘掉
//! 主窗口的 WS_CAPTION|WS_THICKFRAME 样式（SetWindowLongW +
//! SWP_FRAMECHANGED），窗口变真无边框：最大化矩形即工作区本身、
//! 表面里根本没有边框环，DWM 无论按哪个原点呈现都无环可露，
//! 与触发点无关。Win11 分支不动（原生圆角/阴影，其呈现路径未
//! 见此病）。连带处理有三：其一，tao 的 set_shadow 会经 apply_diff
//! 重发一遍窗口样式、把摘掉的样式原样送回，故 Win10 的阴影同步
//! 实验（第三层）就此停用，sync_shadow 改为只记日志；子类另在
//! WINDOWPOSCHANGED 时做样式自检，边框样式若被任何路径送回就
//! 当场再摘并记 BORDERLESS re-strip。其二，摘掉 WS_THICKFRAME
//! 后系统的缩放边消失，改由命中测试补：主窗口子类处理
//! WM_NCHITTEST（非最大化时按系统框厚在四边四角返回 HT* 缩放
//! 码）；WebView 子窗口覆盖整个客户区、会先行截获命中，故给
//! WRY_WEBVIEW 子窗口也挂子类，它在缩放边区域内返回
//! HTTRANSPARENT，把命中透传给父窗口。其三，拖拽到屏幕边缘的
//! 吸附（Aero Snap）依赖有框样式、真无边框下可能失效——已知
//! 代价；页面自有标题栏按钮与拖动区不受影响。
//! 日志只观察不干预；写日志失败或 panic 一律静默吞掉。
// 非 Windows 主机上几何函数只被单测使用，非 test 编译会报 dead_code，豁免之
#![cfg_attr(not(target_os = "windows"), allow(dead_code))]

/// Windows 11 的最低 build 号（21H2 = 22000）。
pub const WIN11_MIN_BUILD: u32 = 22000;

/// build 号 → 是否按 Windows 11 处理（原生圆角 + 原生阴影）。
pub fn is_windows_11(build: u32) -> bool {
    build >= WIN11_MIN_BUILD
}

/// 页面圆角基准（CSS px），与页面 body::before 的 border-radius: 24px 对齐。
pub const BASE_RADIUS_CSS_PX: f64 = 24.0;
/// 区域内缩（物理像素）：削掉最外圈 1px 的系统边框线。
pub const EDGE_INSET_PX: i32 = 1;
/// 半径下限（物理像素），对齐现版裁法 max(8, ...)。
pub const MIN_RADIUS_PX: i32 = 8;

/// 窗口区域形状（纯几何结果，与 Win32 句柄解耦）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RegionShape {
    /// 不设区域（系统全矩形）：最大化或尺寸退化时。
    Full,
    /// 圆角矩形：参数与 CreateRoundRectRgn 一一对应。
    Rounded {
        left: i32,
        top: i32,
        right: i32,
        bottom: i32,
        ellipse_w: i32,
        ellipse_h: i32,
    },
}

/// 圆角半径（物理像素）：r = max(8, round(24 * dpi / 96))，
/// Tauri 的 scale_factor 即 dpi / 96，代入后为 round(24 * scale)。
pub fn corner_radius_px(scale_factor: f64) -> i32 {
    let scale = if scale_factor > 0.0 {
        scale_factor
    } else {
        1.0
    };
    let r = (BASE_RADIUS_CSS_PX * scale).round() as i32;
    r.max(MIN_RADIUS_PX)
}

/// 由窗口物理尺寸、缩放与最大化状态算出区域形状。
pub fn region_shape(width: i32, height: i32, scale_factor: f64, maximized: bool) -> RegionShape {
    if maximized {
        return RegionShape::Full;
    }
    let inner_w = width - 2 * EDGE_INSET_PX;
    let inner_h = height - 2 * EDGE_INSET_PX;
    if inner_w <= 0 || inner_h <= 0 {
        // 尺寸退化（如最小化途中的零尺寸）：不裁，恢复时 Resized 会重算
        return RegionShape::Full;
    }
    // 椭圆直径 = 2r，再减两侧内缩量；且不得超过区域本身的宽高
    let d = 2 * corner_radius_px(scale_factor) - 2 * EDGE_INSET_PX;
    RegionShape::Rounded {
        left: EDGE_INSET_PX,
        top: EDGE_INSET_PX,
        right: width - EDGE_INSET_PX,
        bottom: height - EDGE_INSET_PX,
        ellipse_w: d.min(inner_w),
        ellipse_h: d.min(inner_h),
    }
}

/// 屏幕坐标矩形（与 Win32 RECT 一一对应），供最大化客户区纯函数计算。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ScreenRect {
    pub left: i32,
    pub top: i32,
    pub right: i32,
    pub bottom: i32,
}

/// 任务栏自动隐藏的边（ABM_GETAUTOHIDEBAR 的逐边查询结果）。
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct AutohideEdges {
    pub left: bool,
    pub top: bool,
    pub right: bool,
    pub bottom: bool,
}

/// 最大化时的客户区（屏幕坐标）：等于窗口所在显示器的工作区；
/// 某边任务栏自动隐藏时，该边让出 1px——自动隐藏的任务栏靠屏幕
/// 边缘那行像素作滑出热区，客户区盖满会让它弹不出来。此处理与
/// tao WM_NCCALCSIZE 最大化分支的原逻辑逐值一致，子类只是把
/// 它的触发从状态查询改成确定性的样式位判定。
pub fn maximized_client_rect(work: ScreenRect, autohide: AutohideEdges) -> ScreenRect {
    let mut r = work;
    if autohide.left {
        r.left += 1;
    }
    if autohide.top {
        r.top += 1;
    }
    if autohide.right {
        r.right -= 1;
    }
    if autohide.bottom {
        r.bottom -= 1;
    }
    r
}

/// 最大化放置（纯计算）：给定窗口所在显示器的工作区，返回
/// WM_GETMINMAXINFO 要覆写的 (ptMaxPosition, ptMaxSize)——最大化
/// 窗口的位置与尺寸与工作区完全重合，窗口矩形不再比工作区多出
/// 一圈边框环。ptMaxPosition 与 rcWork 同为虚拟屏幕坐标（原点
/// 为主屏左上角），位置直接取工作区左上即可。
pub fn maximized_placement(work: ScreenRect) -> ((i32, i32), (i32, i32)) {
    (
        (work.left, work.top),
        (work.right - work.left, work.bottom - work.top),
    )
}

/// 最大化带环提议的判定与改写（纯计算，第五层修法）：提议矩形
/// 恰好等于工作区向外均匀扩一圈环宽——四边环宽
/// （左 = work.left - p.left，余边同理）全部相等且在 1..=32——
/// 才判定为「最大化带环提议」，返回改写目标（即工作区本身）
/// 与环宽；其余情形（环宽为 0、四边不等、超出上限）一律返回
/// None，调用方原样放行。环宽上限 32 只为把判定卡死在真实
/// 边框量级（实测 8@100%、9@125%），避免误伤形状偶然接近
/// 的普通摆位。
pub fn ring_rewrite(proposed: ScreenRect, work: ScreenRect) -> Option<(ScreenRect, i32)> {
    let ring_l = work.left - proposed.left;
    let ring_t = work.top - proposed.top;
    let ring_r = proposed.right - work.right;
    let ring_b = proposed.bottom - work.bottom;
    if ring_l > 0 && ring_l <= 32 && ring_l == ring_t && ring_l == ring_r && ring_l == ring_b {
        Some((work, ring_l))
    } else {
        None
    }
}

/// WebView 子窗口是否需要落定校正：落点不在客户区原点、或尺寸
/// 与客户区不一致时才需要。纯函数，供单测与校正路径共用。
pub fn child_needs_correction(
    rel_x: i32,
    rel_y: i32,
    child_w: i32,
    child_h: i32,
    client_w: i32,
    client_h: i32,
) -> bool {
    rel_x != 0 || rel_y != 0 || child_w != client_w || child_h != client_h
}

/// 真无边框窗口的缩放边命中（纯函数）：屏幕点 (x, y) 落在窗口
/// 矩形 win 的四边/四角 border 厚环带内时返回对应的 Win32 HT*
/// 码（LEFT=10、RIGHT=11、TOP=12、TOPLEFT=13、TOPRIGHT=14、
/// BOTTOM=15、BOTTOMLEFT=16、BOTTOMRIGHT=17），否则 None。
/// 角优先于边；点须在窗口矩形之内（矩形外不归本窗口命中）。
pub fn resize_hit(win: ScreenRect, x: i32, y: i32, border: i32) -> Option<i32> {
    if border <= 0 || x < win.left || x >= win.right || y < win.top || y >= win.bottom {
        return None;
    }
    let on_left = x < win.left + border;
    let on_right = x >= win.right - border;
    let on_top = y < win.top + border;
    let on_bottom = y >= win.bottom - border;
    match (on_left, on_right, on_top, on_bottom) {
        (true, _, true, _) => Some(13),  // HTTOPLEFT
        (_, true, true, _) => Some(14),  // HTTOPRIGHT
        (true, _, _, true) => Some(16),  // HTBOTTOMLEFT
        (_, true, _, true) => Some(17),  // HTBOTTOMRIGHT
        (true, _, _, _) => Some(10),     // HTLEFT
        (_, true, _, _) => Some(11),     // HTRIGHT
        (_, _, true, _) => Some(12),     // HTTOP
        (_, _, _, true) => Some(15),     // HTBOTTOM
        _ => None,
    }
}

/// 本机系统 build 号（进程内只查一次）。查不到按 0 处理，
/// is_windows_11(0) = false，即回落到 Win10 的裁剪路径。
#[cfg(target_os = "windows")]
fn os_build() -> u32 {
    static BUILD: std::sync::OnceLock<u32> = std::sync::OnceLock::new();
    *BUILD.get_or_init(imp::rtl_build_number)
}

/// 本机是否走 Windows 11 原生外观（不裁剪、留系统阴影）。
#[cfg(target_os = "windows")]
fn native_frame() -> bool {
    is_windows_11(os_build())
}

/// 建窗后的一次性外观初始化（setup 里建窗后立刻调用，既有调用点）。
/// 建窗时 builder 已把阴影关掉（见 main.rs）：Win11 在这里恢复为
/// 系统原生阴影且永不裁剪；Win10 阴影保持关闭，只裁一次圆角，
/// 之后靠 Resized/ScaleFactorChanged 跟随。
#[cfg(target_os = "windows")]
pub fn init(win: &tauri::WebviewWindow) {
    // 诊断版：把取证日志的绝对路径留一行到 startup.log，便于定位
    // window-diag.log 的实际落点（数据目录随 portable/安装形态变）。
    ct_backend::paths::slog(&format!(
        "window-diag: {}",
        ct_backend::paths::logs_dir()
            .join("window-diag.log")
            .display()
    ));
    // 最大化客户区校正与系统版本无关（Win10/Win11 都走 tao 的
    // WM_NCCALCSIZE），先于外观分流给主窗口挂上子类。
    if let Ok(hwnd) = win.hwnd() {
        imp::install_maximize_fix(hwnd.0);
    }
    if native_frame() {
        let _ = win.set_shadow(true);
        return;
    }
    // 第六层（仅 Win10 分支）：摘掉边框样式改真无边框，并给
    // WebView 子窗口挂命中透传子类（缩放边靠它透传给主窗口）。
    if let Ok(hwnd) = win.hwnd() {
        imp::make_truly_borderless(hwnd.0);
        imp::ensure_webview_hittest(hwnd.0);
    }
    apply(win);
}

#[cfg(not(target_os = "windows"))]
pub fn init(_win: &tauri::WebviewWindow) {}

/// 按窗口当前状态应用区域（尺寸/缩放/最大化全部现取）。
/// Win11 分支直接返回：原生圆角，从不设区域。
#[cfg(target_os = "windows")]
pub fn apply(win: &tauri::WebviewWindow) {
    if native_frame() {
        return;
    }
    apply_with_max(win, win.is_maximized().unwrap_or(false));
}

/// 按给定最大化状态应用区域。toggle_maximize 里状态刚由本壳设定，
/// 现取 is_maximized 可能尚未跟上，故由调用方传入已知的新状态；
/// 随后的 Resized 还会以实测状态再应用一次，两次结果一致。
/// Win11 分支同样不动作。
#[cfg(target_os = "windows")]
pub fn apply_with_max(win: &tauri::WebviewWindow, maximized: bool) {
    if native_frame() {
        return;
    }
    let Ok(size) = win.outer_size() else { return };
    let scale = win.scale_factor().unwrap_or(1.0);
    let shape = region_shape(size.width as i32, size.height as i32, scale, maximized);
    let Ok(hwnd) = win.hwnd() else { return };
    imp::set_region(hwnd.0, shape);
}

#[cfg(not(target_os = "windows"))]
pub fn apply(_win: &tauri::WebviewWindow) {}

#[cfg(not(target_os = "windows"))]
pub fn apply_with_max(_win: &tauri::WebviewWindow, _maximized: bool) {}

/// 最大化状态变化时同步 DWM 阴影（第三层实验，仅 Win10 分支）：
/// 进入最大化打开阴影、还原关回；正常态恒关（避免裁剪形状上
/// 的粗灰边回归）。Win11 阴影常开（init 已开），本函数不动作；
/// 调用点是壳里既有的两处最大化状态同步（toggle_maximize 与
/// Resized 的状态变化分支），覆盖按钮/双击标题栏/Win+↑/拖拽
/// 吸附全部路径，且都在状态落定后执行。
#[cfg(target_os = "windows")]
pub fn sync_shadow(win: &tauri::WebviewWindow, maximized: bool) {
    if native_frame() {
        return;
    }
    // 第六层后 Win10 已是真无边框：tao 的 set_shadow 会经 apply_diff
    // 重发一遍窗口样式，把摘掉的边框样式原样送回，绝不能再调；
    // 真无边框窗口也没有 DWM 框影可同步。第三层实验就此停用，
    // 本函数只记一行取证，窗口参数仅为与既有调用点签名一致。
    let _ = win;
    imp::diag_borderless_shadow_skip(maximized);
}

#[cfg(not(target_os = "windows"))]
pub fn sync_shadow(_win: &tauri::WebviewWindow, _maximized: bool) {}

#[cfg(target_os = "windows")]
mod imp {
    use super::RegionShape;
    use std::ffi::c_void;

    // 手写 FFI（与 ct-backend procutil.rs 的 Job Object 声明同一风格，
    // 句柄一律 *mut c_void，不为两个函数引入 windows-sys）。
    extern "system" {
        fn CreateRoundRectRgn(
            x1: i32,
            y1: i32,
            x2: i32,
            y2: i32,
            w: i32,
            h: i32,
        ) -> *mut c_void;
        fn SetWindowRgn(hwnd: *mut c_void, hrgn: *mut c_void, redraw: i32) -> i32;
        fn GetModuleHandleW(name: *const u16) -> *mut c_void;
        fn GetProcAddress(module: *mut c_void, name: *const i8) -> *mut c_void;
        fn LoadLibraryW(name: *const u16) -> *mut c_void;
        fn IsZoomed(hwnd: *mut c_void) -> i32;
        fn MonitorFromWindow(hwnd: *mut c_void, flags: u32) -> *mut c_void;
        fn MonitorFromRect(rect: *const RectRaw, flags: u32) -> *mut c_void;
        fn GetMonitorInfoW(monitor: *mut c_void, info: *mut MonitorInfo) -> i32;
        fn SHAppBarMessage(msg: u32, data: *mut AppBarData) -> usize;
        // —— 以下仅供诊断日志取证（全部是只读查询，不改窗口状态）——
        fn GetWindowLongW(hwnd: *mut c_void, index: i32) -> isize;
        fn GetSystemMetrics(index: i32) -> i32;
        fn GetWindowPlacement(hwnd: *mut c_void, placement: *mut WindowPlacement) -> i32;
        fn GetWindowRect(hwnd: *mut c_void, rect: *mut RectRaw) -> i32;
        fn GetClientRect(hwnd: *mut c_void, rect: *mut RectRaw) -> i32;
        fn ClientToScreen(hwnd: *mut c_void, point: *mut PointRaw) -> i32;
        fn GetWindow(hwnd: *mut c_void, cmd: u32) -> *mut c_void;
        fn GetClassNameW(hwnd: *mut c_void, buf: *mut u16, max: i32) -> i32;
        fn GetWindowRgn(hwnd: *mut c_void, hrgn: *mut c_void) -> i32;
        fn CreateRectRgn(x1: i32, y1: i32, x2: i32, y2: i32) -> *mut c_void;
        fn GetRgnBox(hrgn: *mut c_void, rect: *mut RectRaw) -> i32;
        fn DeleteObject(obj: *mut c_void) -> i32;
        fn GetLocalTime(time: *mut SystemTime);
        fn GetCurrentThreadId() -> u32;
        // —— 落定校正：帖私有消息到 UI 线程 + 摆子窗口 ——
        fn PostMessageW(hwnd: *mut c_void, msg: u32, wparam: usize, lparam: isize) -> i32;
        fn SetWindowPos(
            hwnd: *mut c_void,
            insert_after: *mut c_void,
            x: i32,
            y: i32,
            cx: i32,
            cy: i32,
            flags: u32,
        ) -> i32;
        // —— 第六层真无边框：摘样式 + 最小化判定 ——
        fn SetWindowLongW(hwnd: *mut c_void, index: i32, new_long: isize) -> isize;
        fn IsIconic(hwnd: *mut c_void) -> i32;
    }

    #[repr(C)]
    #[derive(Clone, Copy)]
    struct PointRaw {
        x: i32,
        y: i32,
    }

    #[repr(C)]
    struct WindowPlacement {
        length: u32,
        flags: u32,
        show_cmd: u32,
        pt_min: PointRaw,
        pt_max: PointRaw,
        rc_normal: RectRaw,
    }

    /// WM_WINDOWPOSCHANGING / WM_WINDOWPOSCHANGED 的 lParam
    /// 指向此结构（两者同构；CHANGING 阶段可原地改写）。
    #[repr(C)]
    struct WindowPos {
        hwnd: *mut c_void,
        insert_after: *mut c_void,
        x: i32,
        y: i32,
        cx: i32,
        cy: i32,
        flags: u32,
    }

    #[repr(C)]
    struct SystemTime {
        year: u16,
        month: u16,
        day_of_week: u16,
        day: u16,
        hour: u16,
        minute: u16,
        second: u16,
        millis: u16,
    }

    #[repr(C)]
    #[derive(Clone, Copy)]
    struct RectRaw {
        left: i32,
        top: i32,
        right: i32,
        bottom: i32,
    }

    #[repr(C)]
    struct MonitorInfo {
        size: u32,
        monitor: RectRaw,
        work: RectRaw,
        flags: u32,
    }

    #[repr(C)]
    struct AppBarData {
        size: u32,
        hwnd: *mut c_void,
        callback_msg: u32,
        edge: u32,
        rect: RectRaw,
        lparam: isize,
    }

    /// WM_NCCALCSIZE 在 wParam 为真时的参数：只需读写 rgrc[0]，
    /// lppos（WINDOWPOS 指针）原样不动，用不透明指针占位即可。
    #[repr(C)]
    struct NcCalcSizeParams {
        rgrc: [RectRaw; 3],
        lppos: *mut c_void,
    }

    /// WM_GETMINMAXINFO 的 lParam：只覆写 pt_max_size 与
    /// pt_max_position 两项，pt_min_track_size / pt_max_track_size
    /// 原样保留 tao/系统给的值。
    #[repr(C)]
    struct MinMaxInfo {
        pt_reserved: PointRaw,
        pt_max_size: PointRaw,
        pt_max_position: PointRaw,
        pt_min_track_size: PointRaw,
        pt_max_track_size: PointRaw,
    }

    const WM_GETMINMAXINFO: u32 = 0x0024;
    const WM_NCCALCSIZE: u32 = 0x0083;
    const WM_NCDESTROY: u32 = 0x0082;
    const WM_NCHITTEST: u32 = 0x0084;
    /// 第六层要摘掉的边框样式位（标题栏 + 粗框）。
    const WS_CAPTION: isize = 0x00C0_0000;
    const WS_THICKFRAME: isize = 0x0004_0000;
    const SWP_FRAMECHANGED: u32 = 0x0020;
    /// 子窗口命中透传给父窗口的返回值。
    const HTTRANSPARENT: isize = -1;
    /// 落定校正的私有消息（WM_APP + 0x54）：SIZE_MAXIMIZED / 还原
    /// 落定时帖给主窗口自己，消息排在 wry/tauri 自身重摆之后处理。
    const WM_CT_SETTLE: u32 = 0x8000 + 0x54;
    const SWP_NOZORDER: u32 = 0x0004;
    const SWP_NOACTIVATE: u32 = 0x0010;
    const SWP_NOSIZE: u32 = 0x0001;
    const SWP_NOMOVE: u32 = 0x0002;
    // —— 以下仅供诊断日志取证 ——
    const WM_SIZE: u32 = 0x0005;
    const WM_WINDOWPOSCHANGING: u32 = 0x0046;
    const WM_WINDOWPOSCHANGED: u32 = 0x0047;
    const WM_EXITSIZEMOVE: u32 = 0x0232;
    const SIZE_RESTORED: usize = 0;
    const SIZE_MINIMIZED: usize = 1;
    const SIZE_MAXIMIZED: usize = 2;
    /// DwmGetWindowAttribute 的查询项：DWM 眼里的窗口可见边框。
    const DWMWA_EXTENDED_FRAME_BOUNDS: u32 = 9;
    const GWL_STYLE: i32 = -16;
    const GWL_EXSTYLE: i32 = -20;
    const SM_CXSIZEFRAME: i32 = 32;
    const SM_CYSIZEFRAME: i32 = 33;
    const SM_CXPADDEDBORDER: i32 = 92;
    const SM_CYPADDEDBORDER: i32 = 93;
    const GW_CHILD: u32 = 5;
    const GW_HWNDNEXT: u32 = 2;
    const MONITOR_DEFAULTTONEAREST: u32 = 2;
    const ABM_GETAUTOHIDEBAR: u32 = 0x7;
    const ABE_LEFT: u32 = 0;
    const ABE_TOP: u32 = 1;
    const ABE_RIGHT: u32 = 2;
    const ABE_BOTTOM: u32 = 3;
    /// 子类标识（任意不与他人冲突的值即可，取 "CTMX" 的 ASCII 拼凑）。
    const SUBCLASS_ID: usize = 0x4354_4D58;
    /// WebView 子窗口命中透传子类的标识（"CTCW"）。
    const CHILD_SUBCLASS_ID: usize = 0x4354_4357;

    type SubclassProc =
        unsafe extern "system" fn(*mut c_void, u32, usize, isize, usize, usize) -> isize;
    type SetWindowSubclassFn =
        unsafe extern "system" fn(*mut c_void, SubclassProc, usize, usize) -> i32;
    type DefSubclassProcFn =
        unsafe extern "system" fn(*mut c_void, u32, usize, isize) -> isize;
    type RemoveWindowSubclassFn =
        unsafe extern "system" fn(*mut c_void, SubclassProc, usize) -> i32;

    struct Comctl32 {
        set: SetWindowSubclassFn,
        def: DefSubclassProcFn,
        remove: RemoveWindowSubclassFn,
    }

    /// comctl32 解析失败的阶段码（仅供诊断日志定位失败步，不参与
    /// 任何逻辑）：0=未失败，1=模块句柄拿不到，2/3/4=三个函数缺失。
    static RESOLVE_STAGE: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0);

    fn resolve_stage_name(stage: u32) -> &'static str {
        match stage {
            1 => "comctl32.dll module handle",
            2 => "SetWindowSubclass missing",
            3 => "DefSubclassProc missing",
            4 => "RemoveWindowSubclass missing",
            _ => "unknown",
        }
    }

    /// 动态解析 comctl32 的窗口子类三件套（与 RtlGetVersion 同法，
    /// 只经 kernel32 的 GetModuleHandleW/GetProcAddress/LoadLibraryW，
    /// 不给链接期添 comctl32 依赖）。进程内只解析一次；任一步失败
    /// 返回 None，调用方静默放弃校正（窗口其余行为不受影响）。
    fn comctl32() -> Option<&'static Comctl32> {
        static CELL: std::sync::OnceLock<Option<Comctl32>> = std::sync::OnceLock::new();
        CELL.get_or_init(|| unsafe {
            let dll: Vec<u16> = "comctl32.dll\0".encode_utf16().collect();
            let mut module = GetModuleHandleW(dll.as_ptr());
            if module.is_null() {
                module = LoadLibraryW(dll.as_ptr());
            }
            if module.is_null() {
                RESOLVE_STAGE.store(1, std::sync::atomic::Ordering::Relaxed);
                return None;
            }
            let resolve = |name: &[u8]| GetProcAddress(module, name.as_ptr() as *const i8);
            let set = resolve(b"SetWindowSubclass\0");
            let def = resolve(b"DefSubclassProc\0");
            let remove = resolve(b"RemoveWindowSubclass\0");
            if set.is_null() {
                RESOLVE_STAGE.store(2, std::sync::atomic::Ordering::Relaxed);
                return None;
            }
            if def.is_null() {
                RESOLVE_STAGE.store(3, std::sync::atomic::Ordering::Relaxed);
                return None;
            }
            if remove.is_null() {
                RESOLVE_STAGE.store(4, std::sync::atomic::Ordering::Relaxed);
                return None;
            }
            Some(Comctl32 {
                set: std::mem::transmute(set),
                def: std::mem::transmute(def),
                remove: std::mem::transmute(remove),
            })
        })
        .as_ref()
    }

    fn has_autohide_edge(edge: u32) -> bool {
        let mut data = AppBarData {
            size: std::mem::size_of::<AppBarData>() as u32,
            hwnd: std::ptr::null_mut(),
            callback_msg: 0,
            edge,
            rect: RectRaw {
                left: 0,
                top: 0,
                right: 0,
                bottom: 0,
            },
            lparam: 0,
        };
        unsafe { SHAppBarMessage(ABM_GETAUTOHIDEBAR, &mut data) != 0 }
    }

    /// 当前窗口所在显示器上的最大化客户区（屏幕坐标）；取不到返回 None。
    fn current_maximized_client_rect(hwnd: *mut c_void) -> Option<RectRaw> {
        unsafe {
            let monitor = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
            if monitor.is_null() {
                return None;
            }
            let mut info = MonitorInfo {
                size: std::mem::size_of::<MonitorInfo>() as u32,
                monitor: RectRaw {
                    left: 0,
                    top: 0,
                    right: 0,
                    bottom: 0,
                },
                work: RectRaw {
                    left: 0,
                    top: 0,
                    right: 0,
                    bottom: 0,
                },
                flags: 0,
            };
            if GetMonitorInfoW(monitor, &mut info) == 0 {
                return None;
            }
            let work = super::ScreenRect {
                left: info.work.left,
                top: info.work.top,
                right: info.work.right,
                bottom: info.work.bottom,
            };
            let edges = super::AutohideEdges {
                left: has_autohide_edge(ABE_LEFT),
                top: has_autohide_edge(ABE_TOP),
                right: has_autohide_edge(ABE_RIGHT),
                bottom: has_autohide_edge(ABE_BOTTOM),
            };
            let r = super::maximized_client_rect(work, edges);
            Some(RectRaw {
                left: r.left,
                top: r.top,
                right: r.right,
                bottom: r.bottom,
            })
        }
    }

    /// WM_GETMINMAXINFO 的覆写本体（第四层结构性修法）：把
    /// MINMAXINFO 的 ptMaxPosition/ptMaxSize 钉成窗口所在显示器
    /// 的工作区，最大化窗口矩形与工作区完全重合、边框环不存在。
    /// 显示器信息取不到时不覆写、原样放行（fail-silent）；每次
    /// 覆写记一行 GETMINMAXINFO 供回日志核对。调用方须先走完
    /// DefSubclassProc，本函数只改这两项，其余字段不动。
    fn pin_maximized_placement(hwnd: *mut c_void, lparam: isize) {
        let Some((mon, work)) = monitor_rects(hwnd) else {
            return;
        };
        let (pos, size) = super::maximized_placement(super::ScreenRect {
            left: work.left,
            top: work.top,
            right: work.right,
            bottom: work.bottom,
        });
        let mmi = unsafe { &mut *(lparam as *mut MinMaxInfo) };
        mmi.pt_max_position = PointRaw {
            x: pos.0,
            y: pos.1,
        };
        mmi.pt_max_size = PointRaw {
            x: size.0,
            y: size.1,
        };
        diagf(format_args!(
            "GETMINMAXINFO maxPos=({},{}) maxSize={}x{} work={} monitor={}",
            pos.0,
            pos.1,
            size.0,
            size.1,
            rs(work),
            rs(mon)
        ));
    }

    /// WM_WINDOWPOSCHANGING 的改写本体（第五层修法）：提议是
    /// 真实的位置+尺寸摆位（SWP_NOSIZE/SWP_NOMOVE 都未设）且
    /// 恰好是「工作区外扩一圈均匀环宽」时（判定见纯函数
    /// ring_rewrite），把 WINDOWPOS 原地改写成提议矩形所在
    /// 显示器的工作区，flags 与 hwndInsertAfter 不动；改写后
    /// 调用方照常透传，摆位即按工作区生效。其余提议与显示器
    /// 信息取不到时一律不碰（fail-silent）；每次改写记一行
    /// WINDOWPOSCHANGING rewrite 供回日志核对，未命中不记。
    fn rewrite_maximized_ring(lparam: isize) {
        let wp = unsafe { &mut *(lparam as *mut WindowPos) };
        if wp.flags & (SWP_NOSIZE | SWP_NOMOVE) != 0 {
            return;
        }
        let proposed = RectRaw {
            left: wp.x,
            top: wp.y,
            right: wp.x + wp.cx,
            bottom: wp.y + wp.cy,
        };
        let monitor = unsafe { MonitorFromRect(&proposed, MONITOR_DEFAULTTONEAREST) };
        if monitor.is_null() {
            return;
        }
        let mut info = MonitorInfo {
            size: std::mem::size_of::<MonitorInfo>() as u32,
            monitor: zero_rect(),
            work: zero_rect(),
            flags: 0,
        };
        if unsafe { GetMonitorInfoW(monitor, &mut info) } == 0 {
            return;
        }
        let p = super::ScreenRect {
            left: proposed.left,
            top: proposed.top,
            right: proposed.right,
            bottom: proposed.bottom,
        };
        let w = super::ScreenRect {
            left: info.work.left,
            top: info.work.top,
            right: info.work.right,
            bottom: info.work.bottom,
        };
        let Some((fixed, ring)) = super::ring_rewrite(p, w) else {
            return;
        };
        let (ox, oy, ocx, ocy) = (wp.x, wp.y, wp.cx, wp.cy);
        wp.x = fixed.left;
        wp.y = fixed.top;
        wp.cx = fixed.right - fixed.left;
        wp.cy = fixed.bottom - fixed.top;
        diagf(format_args!(
            "WINDOWPOSCHANGING rewrite ({},{}) {}x{} -> ({},{}) {}x{} ring={} work={}",
            ox,
            oy,
            ocx,
            ocy,
            wp.x,
            wp.y,
            wp.cx,
            wp.cy,
            ring,
            rs(info.work)
        ));
    }

    // ---------------------------------------------------------------
    // 诊断取证日志（诊断版专用）：逐行写入数据目录
    // logs/window-diag.log（与 startup.log 同处），行首带本地时间
    // （毫秒）与线程 id，逐行 flush。只观察不干预：全部入口吞掉
    // 失败与 panic，取证代码只做只读查询与文件追加，绝不向窗口
    // 发送消息、绝不改任何消息参数与返回值。
    // ---------------------------------------------------------------

    fn diag_timestamp() -> String {
        let mut t = SystemTime {
            year: 0,
            month: 0,
            day_of_week: 0,
            day: 0,
            hour: 0,
            minute: 0,
            second: 0,
            millis: 0,
        };
        unsafe { GetLocalTime(&mut t) };
        format!(
            "{:04}-{:02}-{:02} {:02}:{:02}:{:02}.{:03}",
            t.year, t.month, t.day, t.hour, t.minute, t.second, t.millis
        )
    }

    fn diagf(args: std::fmt::Arguments) {
        use std::io::Write;
        static FILE: std::sync::Mutex<Option<std::fs::File>> = std::sync::Mutex::new(None);
        let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let mut guard = match FILE.lock() {
                Ok(g) => g,
                Err(_) => return,
            };
            if guard.is_none() {
                let dir = ct_backend::paths::logs_dir();
                let _ = std::fs::create_dir_all(&dir);
                if let Ok(f) = std::fs::OpenOptions::new()
                    .create(true)
                    .append(true)
                    .open(dir.join("window-diag.log"))
                {
                    *guard = Some(f);
                }
            }
            if let Some(f) = guard.as_mut() {
                let line = format!(
                    "{} [tid={}] {}\n",
                    diag_timestamp(),
                    unsafe { GetCurrentThreadId() },
                    args
                );
                let _ = f.write_all(line.as_bytes());
                let _ = f.flush();
            }
        }));
    }

    /// 矩形格式化为 (l,t)-(r,b) WxH，日志里统一用这个形状读数。
    fn rs(r: RectRaw) -> String {
        format!(
            "({},{})-({},{}) {}x{}",
            r.left,
            r.top,
            r.right,
            r.bottom,
            r.right - r.left,
            r.bottom - r.top
        )
    }

    fn zero_rect() -> RectRaw {
        RectRaw {
            left: 0,
            top: 0,
            right: 0,
            bottom: 0,
        }
    }

    fn window_rect(hwnd: *mut c_void) -> RectRaw {
        let mut r = zero_rect();
        unsafe { GetWindowRect(hwnd, &mut r) };
        r
    }

    /// 客户区尺寸（GetClientRect 的 right/bottom 即宽高）。
    fn client_size(hwnd: *mut c_void) -> (i32, i32) {
        let mut r = zero_rect();
        unsafe { GetClientRect(hwnd, &mut r) };
        (r.right, r.bottom)
    }

    /// 客户区左上角的屏幕坐标（ClientToScreen(0,0)）。
    fn client_origin(hwnd: *mut c_void) -> PointRaw {
        let mut p = PointRaw { x: 0, y: 0 };
        unsafe { ClientToScreen(hwnd, &mut p) };
        p
    }

    /// GetWindowPlacement 的 showCmd（1=正常 2=最小化 3=最大化）；
    /// 查询失败返回 u32::MAX，日志里据此区分「没查到」与真实值。
    fn show_cmd(hwnd: *mut c_void) -> u32 {
        let mut wp = WindowPlacement {
            length: std::mem::size_of::<WindowPlacement>() as u32,
            flags: 0,
            show_cmd: 0,
            pt_min: PointRaw { x: 0, y: 0 },
            pt_max: PointRaw { x: 0, y: 0 },
            rc_normal: zero_rect(),
        };
        unsafe {
            if GetWindowPlacement(hwnd, &mut wp) != 0 {
                wp.show_cmd
            } else {
                u32::MAX
            }
        }
    }

    /// 窗口所在显示器的 (rcMonitor, rcWork)；取不到返回 None。
    fn monitor_rects(hwnd: *mut c_void) -> Option<(RectRaw, RectRaw)> {
        unsafe {
            let monitor = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
            if monitor.is_null() {
                return None;
            }
            let mut info = MonitorInfo {
                size: std::mem::size_of::<MonitorInfo>() as u32,
                monitor: zero_rect(),
                work: zero_rect(),
                flags: 0,
            };
            if GetMonitorInfoW(monitor, &mut info) == 0 {
                return None;
            }
            Some((info.monitor, info.work))
        }
    }

    /// 当前裁剪区域状态：GetWindowRgn 的返回类型 + 区域外接矩形。
    /// 无区域时返回 NONE/ERROR(0)——与「设了空区域」据外接矩形区分。
    fn region_state(hwnd: *mut c_void) -> String {
        unsafe {
            let tmp = CreateRectRgn(0, 0, 0, 0);
            if tmp.is_null() {
                return "region=query-failed".to_string();
            }
            let t = GetWindowRgn(hwnd, tmp);
            let name = match t {
                1 => "NULLREGION",
                2 => "SIMPLEREGION",
                3 => "COMPLEXREGION",
                _ => "NONE/ERROR",
            };
            let mut bx = zero_rect();
            let bt = GetRgnBox(tmp, &mut bx);
            DeleteObject(tmp);
            format!("region={}({}) box={} boxtype={}", name, t, rs(bx), bt)
        }
    }

    /// 窗口 DPI（GetDpiForWindow 动态解析，user32 自 Win10 1607 起
    /// 提供）；解析或调用失败返回 0，日志据此标注不可用。
    fn window_dpi(hwnd: *mut c_void) -> u32 {
        type GetDpiForWindowFn = unsafe extern "system" fn(*mut c_void) -> u32;
        unsafe {
            let user32: Vec<u16> = "user32.dll\0".encode_utf16().collect();
            let module = GetModuleHandleW(user32.as_ptr());
            if module.is_null() {
                return 0;
            }
            let proc = GetProcAddress(module, b"GetDpiForWindow\0".as_ptr() as *const i8);
            if proc.is_null() {
                return 0;
            }
            let f: GetDpiForWindowFn = std::mem::transmute(proc);
            f(hwnd)
        }
    }

    type DwmGetWindowAttributeFn =
        unsafe extern "system" fn(*mut c_void, u32, *mut c_void, u32) -> i32;

    /// dwmapi 的 DwmGetWindowAttribute 动态解析（与 comctl32 同法：
    /// 只经 kernel32 的 GetModuleHandleW/LoadLibraryW/GetProcAddress，
    /// 不给链接期添 dwmapi 依赖）。进程内只解析一次；任一步失败
    /// 返回 None，调用方按「查不到」记日志，不影响任何窗口行为。
    fn dwmapi() -> Option<DwmGetWindowAttributeFn> {
        static CELL: std::sync::OnceLock<Option<DwmGetWindowAttributeFn>> =
            std::sync::OnceLock::new();
        *CELL.get_or_init(|| unsafe {
            let dll: Vec<u16> = "dwmapi.dll\0".encode_utf16().collect();
            let mut module = GetModuleHandleW(dll.as_ptr());
            if module.is_null() {
                module = LoadLibraryW(dll.as_ptr());
            }
            if module.is_null() {
                return None;
            }
            let proc = GetProcAddress(module, b"DwmGetWindowAttribute\0".as_ptr() as *const i8);
            if proc.is_null() {
                return None;
            }
            Some(std::mem::transmute(proc))
        })
    }

    /// START/SNAP 行共用的 DWM 扩展边框后缀：`efb=(l,t)-(r,b) WxH
    /// efbVsWin L=.. T=.. R=.. B=..`，差值 = efb 各边减同一时刻
    /// GetWindowRect 的对应边——DWM 合成锚点相对 Win32 矩形的
    /// 偏移直接读这个差。纯只读查询；解析或调用失败只把失败
    /// 形态写进后缀，绝不 panic、绝不影响日志行其余部分。
    fn efb_suffix(hwnd: *mut c_void, win: RectRaw) -> String {
        let Some(get_attr) = dwmapi() else {
            return "efb=resolve-failed".to_string();
        };
        let mut e = zero_rect();
        let hr = unsafe {
            get_attr(
                hwnd,
                DWMWA_EXTENDED_FRAME_BOUNDS,
                &mut e as *mut RectRaw as *mut c_void,
                std::mem::size_of::<RectRaw>() as u32,
            )
        };
        if hr != 0 {
            return format!("efb=query-failed(hr=0x{:08x})", hr as u32);
        }
        format!(
            "efb={} efbVsWin L={} T={} R={} B={}",
            rs(e),
            e.left - win.left,
            e.top - win.top,
            e.right - win.right,
            e.bottom - win.bottom
        )
    }

    /// 启动取证（install_maximize_fix 末尾调用）：系统分支、窗口
    /// style/exstyle、边框度量、窗口 DPI/缩放比、裁剪区域状态。
    fn diag_startup(hwnd: *mut c_void) {
        let style = unsafe { GetWindowLongW(hwnd, GWL_STYLE) };
        let exstyle = unsafe { GetWindowLongW(hwnd, GWL_EXSTYLE) };
        let dpi = window_dpi(hwnd);
        diagf(format_args!(
            "START build={} native11={} style=0x{:x} exstyle=0x{:x}",
            super::os_build(),
            super::native_frame(),
            style,
            exstyle
        ));
        diagf(format_args!(
            "START metrics CXSIZEFRAME={} CYSIZEFRAME={} CXPADDEDBORDER={} CYPADDEDBORDER={} dpi={} scale={:.2} {} {}",
            unsafe { GetSystemMetrics(SM_CXSIZEFRAME) },
            unsafe { GetSystemMetrics(SM_CYSIZEFRAME) },
            unsafe { GetSystemMetrics(SM_CXPADDEDBORDER) },
            unsafe { GetSystemMetrics(SM_CYPADDEDBORDER) },
            dpi,
            if dpi > 0 { dpi as f64 / 96.0 } else { 0.0 },
            region_state(hwnd),
            efb_suffix(hwnd, window_rect(hwnd))
        ));
    }

    /// 落定快照：一组读数同屏对比，直接回答三个问题——窗口矩形
    /// 对不对、客户区原点偏没偏（insetL/T 即客户区相对窗口左/上
    /// 的内缩量，留缝时应约等于一个边框厚度）、客户区与工作区的
    /// 差。随后 dump 子窗口链，区分「客户区本身偏了」与「客户区
    /// 没偏、WebView 子窗口没铺满」。
    fn snapshot(hwnd: *mut c_void, tag: &str) {
        let wr = window_rect(hwnd);
        let (cw, ch) = client_size(hwnd);
        let org = client_origin(hwnd);
        let client_screen = RectRaw {
            left: org.x,
            top: org.y,
            right: org.x + cw,
            bottom: org.y + ch,
        };
        let (mon, work) = monitor_rects(hwnd).unwrap_or((zero_rect(), zero_rect()));
        diagf(format_args!(
            "SNAP[{}] win={} client={}x{} clientOrg=({},{}) clientScreen={} insetL={} insetT={} insetR={} insetB={}",
            tag,
            rs(wr),
            cw,
            ch,
            org.x,
            org.y,
            rs(client_screen),
            org.x - wr.left,
            org.y - wr.top,
            wr.right - client_screen.right,
            wr.bottom - client_screen.bottom
        ));
        diagf(format_args!(
            "SNAP[{}] monitor={} work={} clientVsWork L={} T={} R={} B={} zoomed={} showCmd={} {} {}",
            tag,
            rs(mon),
            rs(work),
            org.x - work.left,
            org.y - work.top,
            work.right - client_screen.right,
            work.bottom - client_screen.bottom,
            unsafe { IsZoomed(hwnd) },
            show_cmd(hwnd),
            region_state(hwnd),
            efb_suffix(hwnd, wr)
        ));
        let mut count = 0usize;
        dump_children(hwnd, 1, &mut count);
    }

    /// 递归遍历子窗口（GW_CHILD/GW_HWNDNEXT 链）：逐个记类名、
    /// 屏幕矩形与客户区原点；深度与总数设上限，避免异常树刷屏。
    fn dump_children(parent: *mut c_void, depth: usize, count: &mut usize) {
        if depth > 5 {
            return;
        }
        unsafe {
            let mut child = GetWindow(parent, GW_CHILD);
            while !child.is_null() {
                if *count >= 40 {
                    return;
                }
                *count += 1;
                let r = window_rect(child);
                let o = client_origin(child);
                let (cw, ch) = client_size(child);
                let mut buf = [0u16; 128];
                let n = GetClassNameW(child, buf.as_mut_ptr(), 128);
                let cls = if n > 0 {
                    String::from_utf16_lossy(&buf[..n as usize]).to_string()
                } else {
                    String::new()
                };
                diagf(format_args!(
                    "SNAP child d{} hwnd={:p} class=\"{}\" rect={} client={}x{} clientOrg=({},{})",
                    depth, child, cls, rs(r), cw, ch, o.x, o.y
                ));
                dump_children(child, depth + 1, count);
                child = GetWindow(child, GW_HWNDNEXT);
            }
        }
    }

    /// 还原快照的触发记忆：只有紧跟在最大化之后的 SIZE_RESTORED
    /// 才记一轮快照（普通拖拽缩放的 SIZE_RESTORED 不记，避免刷屏）。
    static WAS_MAXIMIZED: std::sync::atomic::AtomicBool =
        std::sync::atomic::AtomicBool::new(false);

    /// 落定校正待办标记：一次落定只帖一条消息、只校正一次；
    /// 落定消息处理前又来新的落定事件时合并为同一次校正。
    static SETTLE_PENDING: std::sync::atomic::AtomicBool =
        std::sync::atomic::AtomicBool::new(false);

    /// 安排一次落定校正：帖私有消息到主窗口（UI 线程），等 wry/
    /// tauri 在 Resized 事件里的自身重摆先跑完，本消息排在其后。
    fn schedule_settle(hwnd: *mut c_void) {
        if SETTLE_PENDING.swap(true, std::sync::atomic::Ordering::SeqCst) {
            return; // 已有一条在排队，合并
        }
        let ok = unsafe { PostMessageW(hwnd, WM_CT_SETTLE, 0, 0) };
        if ok == 0 {
            SETTLE_PENDING.store(false, std::sync::atomic::Ordering::SeqCst);
            diagf(format_args!("SETTLE schedule FAILED: PostMessageW -> 0"));
        }
    }

    /// 找主窗口的直接子窗口 WRY_WEBVIEW（wry 给 WebView2 宿主子
    /// 窗口起的固定类名）；找不到返回 None。
    fn find_webview_child(hwnd: *mut c_void) -> Option<*mut c_void> {
        unsafe {
            let mut child = GetWindow(hwnd, GW_CHILD);
            while !child.is_null() {
                let mut buf = [0u16; 64];
                let n = GetClassNameW(child, buf.as_mut_ptr(), 64);
                if n > 0 && String::from_utf16_lossy(&buf[..n as usize]) == "WRY_WEBVIEW" {
                    return Some(child);
                }
                child = GetWindow(child, GW_HWNDNEXT);
            }
        }
        None
    }

    /// 落定校正本体：把 WRY_WEBVIEW 子窗口摆到 (0,0,客户区宽,
    /// 客户区高)。子窗口位置以父窗口客户区为坐标系，用其屏幕
    /// 矩形减父客户区屏幕原点得到相对落点；落点与尺寸都对时
    /// 不动手（不与 wry 的常规 resize 抢）。校正后记一轮 settle
    /// 快照，子窗口的屏幕矩形可与校正前对读。
    fn correct_webview_child(hwnd: *mut c_void) {
        let (cw, ch) = client_size(hwnd);
        if cw <= 0 || ch <= 0 {
            diagf(format_args!(
                "SETTLE skipped: client size {}x{} not usable",
                cw, ch
            ));
            return;
        }
        let Some(child) = find_webview_child(hwnd) else {
            diagf(format_args!("SETTLE skipped: WRY_WEBVIEW child not found"));
            return;
        };
        let r = window_rect(child);
        let org = client_origin(hwnd);
        let rel_x = r.left - org.x;
        let rel_y = r.top - org.y;
        let child_w = r.right - r.left;
        let child_h = r.bottom - r.top;
        if super::child_needs_correction(rel_x, rel_y, child_w, child_h, cw, ch) {
            let rc = unsafe {
                SetWindowPos(
                    child,
                    std::ptr::null_mut(),
                    0,
                    0,
                    cw,
                    ch,
                    SWP_NOZORDER | SWP_NOACTIVATE,
                )
            };
            diagf(format_args!(
                "SETTLE corrected WRY_WEBVIEW: was rect={} rel=({},{}) -> set (0,0) {}x{} SetWindowPos={}",
                rs(r),
                rel_x,
                rel_y,
                cw,
                ch,
                rc
            ));
        } else {
            diagf(format_args!(
                "SETTLE WRY_WEBVIEW already exact at (0,0) {}x{}, no-op",
                cw, ch
            ));
        }
        snapshot(hwnd, "settle");
    }

    /// 主窗口子类过程：拦最大化时的 WM_NCCALCSIZE；WM_GETMINMAXINFO
    /// 先透传 tao 的原处理、再覆写最大化位置/尺寸为工作区（第四层
    /// 结构性修法，其入口被 tao 的直接摆位绕过，保留无害）；
    /// WM_WINDOWPOSCHANGING 命中「最大化带环提议」时先原地改写
    /// WINDOWPOS 为工作区、再透传（第五层修法，实际生效入口）；
    /// 其余消息（含非最大化的 WM_NCCALCSIZE 与全部还原路径）
    /// 一律透传给下一环（即 tao 的窗口过程）。
    /// 各分支旁加只读日志（NCCALCSIZE/SIZE/WINDOWPOSCHANGED
    /// 逐条、最大化与还原落定各记一轮快照），拦截条件、写值、返回
    /// 值与透传顺序与无日志时逐行等价；另在最大化/还原落定时各
    /// 帖一条 WM_CT_SETTLE 安排 WebView 子窗口的落定校正。
    unsafe extern "system" fn subclass_proc(
        hwnd: *mut c_void,
        msg: u32,
        wparam: usize,
        lparam: isize,
        id: usize,
        _ref_data: usize,
    ) -> isize {
        let Some(api) = comctl32() else {
            // 解析不到 comctl32 时本过程根本不会被装上；走到这里
            // 只可能是解析状态异常，返回 0 避免继续派发到野指针。
            return 0;
        };
        if msg == WM_CT_SETTLE {
            // 落定校正：本消息只由 schedule_settle 帖给自己，处理
            // 完直接返回，不透传给 tao（它不认识这条私有消息）。
            if SETTLE_PENDING.swap(false, std::sync::atomic::Ordering::SeqCst) {
                correct_webview_child(hwnd);
            }
            return 0;
        }
        if msg == WM_GETMINMAXINFO {
            // 第四层结构性修法：先让 tao 走完它自己的处理，再把
            // 最大化位置/尺寸钉成工作区（见 pin_maximized_placement），
            // 返回值仍是 tao 原处理的返回值。
            let result = (api.def)(hwnd, msg, wparam, lparam);
            pin_maximized_placement(hwnd, lparam);
            return result;
        }
        if msg == WM_NCDESTROY {
            diagf(format_args!("NCDESTROY: removing subclass, passthrough"));
            // 销毁前把自己摘掉，再透传让 tao 完成它的收尾。
            (api.remove)(hwnd, subclass_proc, id);
            return (api.def)(hwnd, msg, wparam, lparam);
        }
        if msg == WM_NCCALCSIZE {
            // 取证：先只读此刻的提议矩形与状态（写值/返回值与无日志
            // 时完全一致，日志在拦截决定之后、按原路径返回之前记）。
            let proposed = if wparam == 0 {
                *(lparam as *const RectRaw)
            } else {
                (*(lparam as *const NcCalcSizeParams)).rgrc[0]
            };
            if IsZoomed(hwnd) != 0 {
                if let Some(rect) = current_maximized_client_rect(hwnd) {
                    // 两种参数形态都写 rgrc[0] 等价位置，与 tao 的
                    // 「两种形式一致处理」对齐；写完直接返回 0，
                    // 不再让 tao 按它自己的状态查询二次计算。
                    if wparam == 0 {
                        *(lparam as *mut RectRaw) = rect;
                    } else {
                        (*(lparam as *mut NcCalcSizeParams)).rgrc[0] = rect;
                    }
                    diagf(format_args!(
                        "NCCALCSIZE wParam={} zoomed=1 showCmd={} proposed={} win={} -> INTERCEPT wrote {} return 0",
                        wparam,
                        show_cmd(hwnd),
                        rs(proposed),
                        rs(window_rect(hwnd)),
                        rs(rect)
                    ));
                    return 0;
                }
                diagf(format_args!(
                    "NCCALCSIZE wParam={} zoomed=1 showCmd={} proposed={} -> passthrough (work-area lookup failed)",
                    wparam,
                    show_cmd(hwnd),
                    rs(proposed)
                ));
            } else {
                diagf(format_args!(
                    "NCCALCSIZE wParam={} zoomed=0 showCmd={} proposed={} -> passthrough",
                    wparam,
                    show_cmd(hwnd),
                    rs(proposed)
                ));
            }
        } else if msg == WM_SIZE {
            // WebView 子窗口若在 init 之后才出现，在此补挂命中
            // 透传子类（幂等，已挂时只是一次句柄比对）。
            ensure_webview_hittest(hwnd);
            let kind = match wparam {
                SIZE_MAXIMIZED => "SIZE_MAXIMIZED",
                SIZE_RESTORED => "SIZE_RESTORED",
                SIZE_MINIMIZED => "SIZE_MINIMIZED",
                3 => "SIZE_MAXSHOW",
                4 => "SIZE_MAXHIDE",
                _ => "SIZE_?",
            };
            let cw = (lparam as u32 & 0xffff) as i32;
            let ch = ((lparam as u32 >> 16) & 0xffff) as i32;
            diagf(format_args!(
                "SIZE {} client={}x{} zoomed={} showCmd={}",
                kind,
                cw,
                ch,
                IsZoomed(hwnd),
                show_cmd(hwnd)
            ));
            if wparam == SIZE_MAXIMIZED {
                WAS_MAXIMIZED.store(true, std::sync::atomic::Ordering::Relaxed);
                snapshot(hwnd, "size-maximized");
                schedule_settle(hwnd);
            } else if wparam == SIZE_RESTORED
                && WAS_MAXIMIZED.swap(false, std::sync::atomic::Ordering::Relaxed)
            {
                snapshot(hwnd, "size-restored-after-max");
                schedule_settle(hwnd);
            }
        } else if msg == WM_WINDOWPOSCHANGING {
            // 第五层修法：最大化带环提议在此改写成工作区（判定
            // 与改写见 rewrite_maximized_ring），随后照常透传，
            // 透传的即是改写后的 WINDOWPOS。
            rewrite_maximized_ring(lparam);
        } else if msg == WM_WINDOWPOSCHANGED {
            // 第六层样式自检：摆位落定时查一次，边框样式被送回
            // 就当场再摘（日志在 strip 本体内）。
            restrip_if_needed(hwnd);
            let wp = &*(lparam as *const WindowPos);
            diagf(format_args!(
                "WINDOWPOSCHANGED pos=({},{}) size={}x{} flags=0x{:x} win={}",
                wp.x,
                wp.y,
                wp.cx,
                wp.cy,
                wp.flags,
                rs(window_rect(hwnd))
            ));
        } else if msg == WM_NCHITTEST {
            // 第六层缩放边：真无边框没有系统框，命中落在窗口边缘
            // 环带内时直接返回 HT* 缩放码，系统据此起缩放拖动
            // 循环并给缩放光标。WebView 子窗口覆盖区内的命中由
            // 子窗口子类透传（HTTRANSPARENT）后同样落到这里；
            // 未命中环带则透传 tao 原处理（拖动区等行为不变）。
            if BORDERLESS_WANTED.load(std::sync::atomic::Ordering::Relaxed)
                && IsZoomed(hwnd) == 0
                && IsIconic(hwnd) == 0
            {
                let (x, y) = lparam_point(lparam);
                let r = window_rect(hwnd);
                let win = super::ScreenRect {
                    left: r.left,
                    top: r.top,
                    right: r.right,
                    bottom: r.bottom,
                };
                if let Some(ht) = super::resize_hit(win, x, y, frame_border_px()) {
                    return ht as isize;
                }
            }
        } else if msg == WM_EXITSIZEMOVE {
            diagf(format_args!("EXITSIZEMOVE zoomed={}", IsZoomed(hwnd)));
            snapshot(hwnd, "exitsizemove");
        }
        (api.def)(hwnd, msg, wparam, lparam)
    }

    /// 第六层开关：主窗口已切换为真无边框（仅 Win10 分支置位）。
    static BORDERLESS_WANTED: std::sync::atomic::AtomicBool =
        std::sync::atomic::AtomicBool::new(false);

    /// 第六层入口（init 的 Win10 分支调用）：摘掉主窗口的边框
    /// 样式，窗口变真无边框（见模块文档第六层）。
    pub fn make_truly_borderless(hwnd: *mut c_void) {
        BORDERLESS_WANTED.store(true, std::sync::atomic::Ordering::SeqCst);
        strip_frame_styles(hwnd, "init");
    }

    /// 摘样式本体：清 WS_CAPTION|WS_THICKFRAME，再以
    /// SWP_FRAMECHANGED 让新样式立即生效。样式已无边框时不调
    /// 系统、只记一行日志（样式自检复用本函数，平时无开销）。
    fn strip_frame_styles(hwnd: *mut c_void, why: &str) {
        unsafe {
            let old = GetWindowLongW(hwnd, GWL_STYLE);
            let new = old & !WS_CAPTION & !WS_THICKFRAME;
            if new == old {
                diagf(format_args!(
                    "BORDERLESS {}: style 0x{:x} already frameless",
                    why, old
                ));
                return;
            }
            SetWindowLongW(hwnd, GWL_STYLE, new);
            let rc = SetWindowPos(
                hwnd,
                std::ptr::null_mut(),
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
            );
            diagf(format_args!(
                "BORDERLESS {}: style 0x{:x} -> 0x{:x} SetWindowPos={}",
                why, old, new, rc
            ));
        }
    }

    /// 样式自检：tao 若经任何路径（如 apply_diff 重发样式）把
    /// 边框样式送回，当场再摘。挂在 WINDOWPOSCHANGED 上，
    /// 每次摆位落定查一次，只读一个样式字，平时无开销。
    fn restrip_if_needed(hwnd: *mut c_void) {
        if !BORDERLESS_WANTED.load(std::sync::atomic::Ordering::Relaxed) {
            return;
        }
        let style = unsafe { GetWindowLongW(hwnd, GWL_STYLE) };
        if style & (WS_CAPTION | WS_THICKFRAME) != 0 {
            strip_frame_styles(hwnd, "re-strip");
        }
    }

    /// 系统框厚（缩放边命中环带的厚度）：与 tao/系统的边框
    /// 计量同源（SM_CXSIZEFRAME + SM_CXPADDEDBORDER，随 DPI 变）。
    fn frame_border_px() -> i32 {
        let b = unsafe { GetSystemMetrics(SM_CXSIZEFRAME) + GetSystemMetrics(SM_CXPADDEDBORDER) };
        if b < 4 {
            8
        } else {
            b
        }
    }

    /// 从 WM_NCHITTEST 的 lParam 解出屏幕坐标点（两轴各 16 位
    /// 有符号，负坐标多屏下合法，必须符号扩展）。
    fn lparam_point(lparam: isize) -> (i32, i32) {
        let v = lparam as u32;
        (
            ((v & 0xffff) as u16 as i16) as i32,
            (((v >> 16) & 0xffff) as u16 as i16) as i32,
        )
    }

    /// 已挂上命中透传子类的 WebView 子窗口句柄（0 = 未挂）。
    static WEBVIEW_SUBCLASSED: std::sync::atomic::AtomicUsize =
        std::sync::atomic::AtomicUsize::new(0);

    /// 给 WRY_WEBVIEW 子窗口挂命中透传子类（幂等：init 调用，
    /// 子窗口晚到时由 WM_SIZE 路径补挂）。子窗口覆盖整个客户
    /// 区，缩放边的命中先落到它身上，不透传则父窗口永远收不到。
    pub fn ensure_webview_hittest(parent: *mut c_void) {
        let Some(child) = find_webview_child(parent) else {
            return;
        };
        if WEBVIEW_SUBCLASSED.load(std::sync::atomic::Ordering::Relaxed) == child as usize {
            return;
        }
        let Some(api) = comctl32() else { return };
        let ok = unsafe {
            (api.set)(
                child,
                webview_subclass_proc,
                CHILD_SUBCLASS_ID,
                parent as usize,
            )
        };
        if ok != 0 {
            WEBVIEW_SUBCLASSED.store(child as usize, std::sync::atomic::Ordering::Relaxed);
            diagf(format_args!("INSTALL webview hittest subclass -> ok"));
        } else {
            diagf(format_args!("INSTALL webview hittest subclass FAILED"));
        }
    }

    /// WebView 子窗口子类过程：只拦 WM_NCHITTEST——真无边框且
    /// 主窗口未最大化时，命中点落在主窗口缩放边环带内就返回
    /// HTTRANSPARENT，让命中透传给主窗口子类去给 HT* 缩放码；
    /// 其余一律透传 wry 原过程（页面点击/拖动区不受影响）。
    unsafe extern "system" fn webview_subclass_proc(
        hwnd: *mut c_void,
        msg: u32,
        wparam: usize,
        lparam: isize,
        id: usize,
        ref_data: usize,
    ) -> isize {
        let Some(api) = comctl32() else {
            return 0;
        };
        if msg == WM_NCDESTROY {
            (api.remove)(hwnd, webview_subclass_proc, id);
            WEBVIEW_SUBCLASSED.store(0, std::sync::atomic::Ordering::Relaxed);
            return (api.def)(hwnd, msg, wparam, lparam);
        }
        if msg == WM_NCHITTEST
            && BORDERLESS_WANTED.load(std::sync::atomic::Ordering::Relaxed)
        {
            let parent = ref_data as *mut c_void;
            if !parent.is_null() && IsZoomed(parent) == 0 && IsIconic(parent) == 0 {
                let (x, y) = lparam_point(lparam);
                let r = window_rect(parent);
                let win = super::ScreenRect {
                    left: r.left,
                    top: r.top,
                    right: r.right,
                    bottom: r.bottom,
                };
                if super::resize_hit(win, x, y, frame_border_px()).is_some() {
                    return HTTRANSPARENT;
                }
            }
        }
        (api.def)(hwnd, msg, wparam, lparam)
    }

    /// 给主窗口挂上最大化客户区校正子类（init 里建窗后调用一次）。
    /// 解析或安装失败时静默跳过：窗口退回 tao 的原处理，不影响使用。
    /// 诊断版：安装结果（成功/失败及失败步）与启动取证一并记日志，
    /// 安装动作本身与无日志时一致（SetWindowSubclass 的返回值此前
    /// 被忽略，这里只是读出来记下，不改变任何后续行为）。
    pub fn install_maximize_fix(hwnd: *mut c_void) {
        if hwnd.is_null() {
            diagf(format_args!("INSTALL skipped: hwnd is null"));
            return;
        }
        match comctl32() {
            Some(api) => {
                let ok = unsafe { (api.set)(hwnd, subclass_proc, SUBCLASS_ID, 0) };
                diagf(format_args!(
                    "INSTALL SetWindowSubclass -> {} ({})",
                    ok,
                    if ok != 0 { "ok" } else { "FAILED" }
                ));
            }
            None => {
                let stage = RESOLVE_STAGE.load(std::sync::atomic::Ordering::Relaxed);
                diagf(format_args!(
                    "INSTALL FAILED: comctl32 resolve failed at stage {} ({})",
                    stage,
                    resolve_stage_name(stage)
                ));
            }
        }
        diag_startup(hwnd);
    }

    /// 阴影同步停用取证（第六层）：Win10 真无边框后 sync_shadow
    /// 不再调用 tao 的 set_shadow（防样式被重发），每次最大化
    /// 状态变化记一行跳过，与 BORDERLESS 行对读。
    pub fn diag_borderless_shadow_skip(maximized: bool) {
        diagf(format_args!(
            "SHADOW sync skipped (truly borderless) maximized={}",
            maximized
        ));
    }

    /// 取系统 build 号：动态解析 ntdll 的 RtlGetVersion（不直接导入，
    /// 免去链接期对 ntdll 的依赖——本函数只经 kernel32 的
    /// GetModuleHandleW/GetProcAddress 拿到函数指针）。
    /// 任一步失败返回 0，调用方按 Win10 路径回落。
    pub fn rtl_build_number() -> u32 {
        #[repr(C)]
        struct OsVersionInfoW {
            size: u32,
            major: u32,
            minor: u32,
            build: u32,
            platform_id: u32,
            csd_version: [u16; 128],
        }
        type RtlGetVersionFn = unsafe extern "system" fn(*mut OsVersionInfoW) -> i32;
        unsafe {
            let ntdll: Vec<u16> = "ntdll.dll\0".encode_utf16().collect();
            let module = GetModuleHandleW(ntdll.as_ptr());
            if module.is_null() {
                return 0;
            }
            let proc = GetProcAddress(module, b"RtlGetVersion\0".as_ptr() as *const i8);
            if proc.is_null() {
                return 0;
            }
            let get_version: RtlGetVersionFn = std::mem::transmute(proc);
            let mut info = OsVersionInfoW {
                size: std::mem::size_of::<OsVersionInfoW>() as u32,
                major: 0,
                minor: 0,
                build: 0,
                platform_id: 0,
                csd_version: [0; 128],
            };
            if get_version(&mut info) == 0 {
                info.build
            } else {
                0
            }
        }
    }

    /// 设置窗口区域。区域句柄一旦交给 SetWindowRgn，所有权即归系统，
    /// 后续不得再使用或释放它——因此每次调用都新建一个区域。
    /// 诊断版：返回值只读出来记日志；区域种类的首次设置与
    /// Full↔Rounded 切换各记一行（含设置后的区域状态），拖拽缩放
    /// 中同种类的连续重设不记，避免刷屏。行为与无日志时一致。
    pub fn set_region(hwnd: *mut c_void, shape: RegionShape) {
        if hwnd.is_null() {
            return;
        }
        unsafe {
            let result = match shape {
                RegionShape::Full => SetWindowRgn(hwnd, std::ptr::null_mut(), 1),
                RegionShape::Rounded {
                    left,
                    top,
                    right,
                    bottom,
                    ellipse_w,
                    ellipse_h,
                } => {
                    let rgn = CreateRoundRectRgn(left, top, right, bottom, ellipse_w, ellipse_h);
                    if rgn.is_null() {
                        diagf(format_args!(
                            "SETREGION {:?} -> CreateRoundRectRgn FAILED, skipped",
                            shape
                        ));
                        return;
                    }
                    SetWindowRgn(hwnd, rgn, 1)
                }
            };
            let is_full = matches!(shape, RegionShape::Full);
            static LAST_FULL: std::sync::Mutex<Option<bool>> = std::sync::Mutex::new(None);
            let changed = match LAST_FULL.lock() {
                Ok(mut g) => {
                    let c = g.map_or(true, |prev| prev != is_full);
                    *g = Some(is_full);
                    c
                }
                Err(_) => false,
            };
            if changed {
                diagf(format_args!(
                    "SETREGION {:?} -> SetWindowRgn={} {}",
                    shape,
                    result,
                    region_state(hwnd)
                ));
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn windows_11_build_threshold() {
        assert!(!is_windows_11(0)); // 判定失败回落值 → Win10 路径
        assert!(!is_windows_11(10240)); // Win10 1507
        assert!(!is_windows_11(19045)); // Win10 22H2
        assert!(!is_windows_11(21999));
        assert!(is_windows_11(22000)); // Win11 21H2
        assert!(is_windows_11(22631)); // Win11 23H2
        assert!(is_windows_11(26100)); // Win11 24H2
    }

    #[test]
    fn resize_hit_edges_corners_and_miss() {
        let win = ScreenRect {
            left: 100,
            top: 50,
            right: 1100,
            bottom: 650,
        };
        // 四边（环带厚 8）
        assert_eq!(resize_hit(win, 100, 350, 8), Some(10)); // 左
        assert_eq!(resize_hit(win, 1099, 350, 8), Some(11)); // 右
        assert_eq!(resize_hit(win, 600, 50, 8), Some(12)); // 上
        assert_eq!(resize_hit(win, 600, 649, 8), Some(15)); // 下
        // 四角优先于边
        assert_eq!(resize_hit(win, 101, 51, 8), Some(13));
        assert_eq!(resize_hit(win, 1098, 51, 8), Some(14));
        assert_eq!(resize_hit(win, 101, 648, 8), Some(16));
        assert_eq!(resize_hit(win, 1098, 648, 8), Some(17));
        // 环带内侧边界：距边恰好 8 已不在带内
        assert_eq!(resize_hit(win, 108, 350, 8), None);
        // 中央与窗外都不命中
        assert_eq!(resize_hit(win, 600, 350, 8), None);
        assert_eq!(resize_hit(win, 99, 350, 8), None);
        assert_eq!(resize_hit(win, 1100, 350, 8), None);
        // 非法环带厚
        assert_eq!(resize_hit(win, 100, 350, 0), None);
    }

    #[test]
    fn radius_scales_with_dpi() {
        assert_eq!(corner_radius_px(1.0), 24);
        assert_eq!(corner_radius_px(1.5), 36);
        assert_eq!(corner_radius_px(2.0), 48);
        assert_eq!(corner_radius_px(1.25), 30);
    }

    #[test]
    fn radius_has_floor_and_bad_scale_fallback() {
        // 24 * 0.25 = 6，低于下限 8
        assert_eq!(corner_radius_px(0.25), 8);
        // 非法 scale 按 1.0 处理
        assert_eq!(corner_radius_px(0.0), 24);
        assert_eq!(corner_radius_px(-1.0), 24);
    }

    #[test]
    fn shape_insets_one_px_and_matches_skill_formula() {
        // 现版裁法：CreateRoundRectRgn(1, 1, w-1, h-1, 2r-2, 2r-2)
        assert_eq!(
            region_shape(1280, 820, 1.0, false),
            RegionShape::Rounded {
                left: 1,
                top: 1,
                right: 1279,
                bottom: 819,
                ellipse_w: 46,
                ellipse_h: 46,
            }
        );
        assert_eq!(
            region_shape(1920, 1040, 1.5, false),
            RegionShape::Rounded {
                left: 1,
                top: 1,
                right: 1919,
                bottom: 1039,
                ellipse_w: 70,
                ellipse_h: 70,
            }
        );
    }

    #[test]
    fn maximized_is_full_rect() {
        assert_eq!(region_shape(1920, 1080, 1.0, true), RegionShape::Full);
        assert_eq!(region_shape(1280, 820, 2.0, true), RegionShape::Full);
    }

    #[test]
    fn degenerate_size_is_full_rect() {
        assert_eq!(region_shape(0, 0, 1.0, false), RegionShape::Full);
        assert_eq!(region_shape(2, 600, 1.0, false), RegionShape::Full);
        assert_eq!(region_shape(980, 1, 1.0, false), RegionShape::Full);
    }

    #[test]
    fn ellipse_clamped_to_region() {
        // 小窗口 + 高缩放：直径 2*48-2=94 超过区域宽 38/高 38，要夹住
        assert_eq!(
            region_shape(40, 40, 2.0, false),
            RegionShape::Rounded {
                left: 1,
                top: 1,
                right: 39,
                bottom: 39,
                ellipse_w: 38,
                ellipse_h: 38,
            }
        );
    }

    fn rect(l: i32, t: i32, r: i32, b: i32) -> ScreenRect {
        ScreenRect {
            left: l,
            top: t,
            right: r,
            bottom: b,
        }
    }

    #[test]
    fn maximized_rect_is_work_area_verbatim() {
        // 任务栏在下（工作区 = 屏幕去掉底部 40px）、无自动隐藏：原样
        let work = rect(0, 0, 1920, 1040);
        assert_eq!(
            maximized_client_rect(work, AutohideEdges::default()),
            work
        );
        // 工作区等于整个屏幕（任务栏隐藏/无任务栏）：原样
        let full = rect(0, 0, 1920, 1080);
        assert_eq!(
            maximized_client_rect(full, AutohideEdges::default()),
            full
        );
    }

    #[test]
    fn maximized_rect_autohide_edges_yield_one_px() {
        // 只有自动隐藏的那一边让 1px，其余边不动
        let work = rect(0, 0, 1920, 1040);
        assert_eq!(
            maximized_client_rect(
                work,
                AutohideEdges {
                    bottom: true,
                    ..Default::default()
                }
            ),
            rect(0, 0, 1920, 1039)
        );
        // 任务栏在左：工作区从 x=48 起，自动隐藏时左缘再让 1px
        let work_left = rect(48, 0, 1920, 1080);
        assert_eq!(
            maximized_client_rect(work_left, AutohideEdges::default()),
            work_left
        );
        assert_eq!(
            maximized_client_rect(
                work_left,
                AutohideEdges {
                    left: true,
                    ..Default::default()
                }
            ),
            rect(49, 0, 1920, 1080)
        );
        // 任务栏在上 / 在右同理
        assert_eq!(
            maximized_client_rect(
                rect(0, 30, 1920, 1080),
                AutohideEdges {
                    top: true,
                    ..Default::default()
                }
            ),
            rect(0, 31, 1920, 1080)
        );
        assert_eq!(
            maximized_client_rect(
                rect(0, 0, 1872, 1080),
                AutohideEdges {
                    right: true,
                    ..Default::default()
                }
            ),
            rect(0, 0, 1871, 1080)
        );
    }

    #[test]
    fn maximized_placement_equals_work_area() {
        // 主屏、任务栏在下：位置 (0,0)，尺寸 = 工作区 1920x1040
        let ((x, y), (w, h)) = maximized_placement(rect(0, 0, 1920, 1040));
        assert_eq!((x, y), (0, 0));
        assert_eq!((w, h), (1920, 1040));
        // 任务栏在左：工作区从 x=48 起，位置与尺寸随之偏移
        let ((x, y), (w, h)) = maximized_placement(rect(48, 0, 1920, 1080));
        assert_eq!((x, y), (48, 0));
        assert_eq!((w, h), (1872, 1080));
        // 副屏在主屏左侧：虚拟坐标为负，位置原样带负值、尺寸为正
        let ((x, y), (w, h)) = maximized_placement(rect(-1920, 0, 0, 1040));
        assert_eq!((x, y), (-1920, 0));
        assert_eq!((w, h), (1920, 1040));
    }

    #[test]
    fn ring_rewrite_100_percent() {
        // 真机实测（100%）：工作区 1920x1040，提议 (-8,-8) 1936x1056
        let work = rect(0, 0, 1920, 1040);
        assert_eq!(
            ring_rewrite(rect(-8, -8, 1928, 1048), work),
            Some((work, 8))
        );
    }

    #[test]
    fn ring_rewrite_125_percent() {
        // 真机实测（125%）：工作区高 1030（任务栏 50 物理 px），环 9
        let work = rect(0, 0, 1920, 1030);
        assert_eq!(
            ring_rewrite(rect(-9, -9, 1929, 1039), work),
            Some((work, 9))
        );
    }

    #[test]
    fn ring_rewrite_unequal_sides_no_rewrite() {
        let work = rect(0, 0, 1920, 1040);
        // 底边不带环（rb=0），其余三边 8：不是均匀环，不改
        assert_eq!(ring_rewrite(rect(-8, -8, 1928, 1040), work), None);
        // 左 8 右 7：差 1px 也不改，判定卡死在全等
        assert_eq!(ring_rewrite(rect(-8, -8, 1927, 1048), work), None);
        // 环宽 40 超出上限 32：不改
        assert_eq!(ring_rewrite(rect(-40, -40, 1960, 1080), work), None);
    }

    #[test]
    fn ring_rewrite_plain_rects_no_rewrite() {
        let work = rect(0, 0, 1920, 1040);
        // 提议恰好等于工作区：环宽 0，不是带环提议
        assert_eq!(ring_rewrite(work, work), None);
        // 普通窗口矩形（真机日志里的还原落点）：四边差参差，不改
        assert_eq!(ring_rewrite(rect(383, 148, 1663, 968), work), None);
        // 提议完全在工作区内（手动缩放途中）：不改
        assert_eq!(ring_rewrite(rect(100, 100, 900, 700), work), None);
    }

    #[test]
    fn ring_rewrite_negative_coords_monitor() {
        // 副屏在主屏左侧：工作区 (-1920,0)-(0,1040)，提议带环 8
        let work = rect(-1920, 0, 0, 1040);
        assert_eq!(
            ring_rewrite(rect(-1928, -8, 8, 1048), work),
            Some((work, 8))
        );
        // 副屏在上方（负 y）同理
        let work_top = rect(0, -1040, 1920, 0);
        assert_eq!(
            ring_rewrite(rect(-8, -1048, 1928, 8), work_top),
            Some((work_top, 8))
        );
    }

    #[test]
    fn settle_correction_only_when_child_off() {
        // 落点与尺寸都对：不动手
        assert!(!child_needs_correction(0, 0, 1920, 1040, 1920, 1040));
        assert!(!child_needs_correction(0, 0, 1280, 820, 1280, 820));
        // 真机实锤的 (+8,+8) 偏移（尺寸还对）：要校正
        assert!(child_needs_correction(8, 8, 1920, 1040, 1920, 1040));
        // 只偏一边也要校正
        assert!(child_needs_correction(8, 0, 1920, 1040, 1920, 1040));
        assert!(child_needs_correction(0, 8, 1920, 1040, 1920, 1040));
        // 落点对但尺寸停在旧值（快照里子窗口慢一拍的形态）：要校正
        assert!(child_needs_correction(0, 0, 1280, 820, 1920, 1040));
        assert!(child_needs_correction(0, 0, 1920, 1040, 1280, 820));
    }

    #[test]
    fn maximized_rect_negative_monitor_coords() {
        // 副屏在主屏左侧：工作区坐标为负，校正不得漂移
        let work = rect(-1920, 0, 0, 1040);
        assert_eq!(
            maximized_client_rect(work, AutohideEdges::default()),
            work
        );
        assert_eq!(
            maximized_client_rect(
                work,
                AutohideEdges {
                    bottom: true,
                    ..Default::default()
                }
            ),
            rect(-1920, 0, 0, 1039)
        );
        // 副屏在上方同理（负 y）
        let work_top = rect(0, -1080, 1920, -40);
        assert_eq!(
            maximized_client_rect(work_top, AutohideEdges::default()),
            work_top
        );
    }
}
