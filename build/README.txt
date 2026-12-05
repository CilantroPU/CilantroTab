v1.1.1
- Profile health check (side channel: never blocks a start, no
  dialogs): each profile keeps a health record with four items -
  exit (probe result stored as the last known exit; only a country
  change raises a warning, an IP change alone is normal), align
  (timezone/language compared against the exit), webrtc (measured
  leak check: a throwaway profile with the same proxy and WebRTC
  policy collects ICE candidates; a public IP other than the exit
  is a leak), collision (profiles whose fingerprint signal set is
  identical are flagged on both sides, manual/imported profiles
  included).
- The profile list shows a health dot (green/amber/red) and the
  editor gains a health panel with per-item results, the last
  known exit and a re-check button; a WebRTC leak offers a
  one-click fix (switch the policy to disable non-proxied UDP).
- Starts refresh the exit/alignment items in the background and
  re-measure WebRTC when the last measurement is over 24h old.
- API: GET /api/taps/<id>/health and POST
  /api/taps/<id>/health/check; the health record is local runtime
  state and is not part of .cttap exports.
- The profile card shows the health verdict directly: when a check
  raises a warning or a problem, the card gains a one-line summary
  (the most severe item, colour-coded, truncated with the full text
  on hover); clicking it opens the health panel.
- Health details are localized end to end: the backend returns a
  structured code + arguments per item and the UI composes the text
  in the current language (the API keeps a Chinese detail string).
- The bottom-right corner shows the current version ("Version:
  vX.Y.Z"); when an update is available an "Update available" link
  appears next to it and opens the GitHub release page (this
  replaces the sidebar app-update box; kernel and sing-box update
  notices are unchanged). The theme/language buttons move up to
  make room.
- The follow-proxy controls for language and timezone are now
  sliding switches (on by default for new profiles), and the
  language/timezone dropdowns open by clicking the input itself -
  the separate arrow buttons are gone.
- Editor layout: language and timezone now sit side by side
  directly above the proxy link field (they derive from it).
  Language, timezone and the proxy link are grouped in a plain
  bordered box (same style as the hardware-noise box, no title).
- Sidebar text is larger: main navigation entries are 16.5px
  semibold, the groups heading 15px bold; group names under it
  stay regular weight at 15.5px.
- Editor field order: name / tags / group on the first row, the
  note as a tall full-width box (two rows high), then seed /
  platform / platform version, then brand / window / DPR - all
  three-across rows share one column template so the boxes line
  up. The seed's random button is gone (an empty seed still
  auto-generates). Group is a single-pick dropdown with
  search and a clear button; tags are a multi-pick dropdown with
  coloured chips. Both dropdowns end with a create button: new
  groups and tags are stored in a small registry (labels.json in
  the app home, also exposed at GET/POST /api/labels), and tags
  carry one of six colours that is also used for the chips in the
  profile list.

v1.1.0
- Fingerprint signal allocation: a profile created with an automatic
  seed now receives a seed from a factory-measured catalog (1,439
  seeds measured on the pinned 148 kernel: GPU model, device
  memory, audio, CPU cores), so no two auto-created profiles share
  the same fingerprint signal set. Assignment is a table lookup -
  creation stays instant and the profile is final the moment it
  is created (no check to wait for).
- Profiles outside the catalog (manual seed, imported profiles,
  non-Windows platforms, or after editing seed/platform fields)
  are measured once in the background with a throwaway profile
  and recorded. While measuring, the Start button is disabled:
  "Creating..." for new profiles, "Loading..." for existing
  profiles being registered after the upgrade. Starts are refused
  (HTTP 409) during the check, and a hard 10-second cap releases
  the profile anyway - it can never stay locked.
- Existing profiles are never modified by the upgrade: only a
  fingerprint-signal record is added; seeds, settings and browser
  data stay untouched.
- Pre-open proxy check (console): starting a profile now tests its
  saved proxy first. Reachable = opens as before; unreachable = a
  dialog shows the protocol, server and the concrete failure and
  asks whether to open anyway (an open profile has no network).
  Batch open tests each selected profile and summarizes all
  failures in a single dialog ("Open all anyway" / "Open only the
  working ones"). Direct (no-proxy) profiles are never tested.
- Agent/API starts are never blocked: for external (token) callers
  the server tests the proxy before starting and returns the
  result in the start response's "probe" field; the caller decides.
- Save flow rework:
  * Editing without changing anything: Save just closes the
    editor - no dialog, no request.
  * Editing with changes: one confirmation ("You have made
    changes to this profile. Save them?"); when a proxy is set,
    the pre-save connection test still runs and its one-line
    result is appended to the same dialog.
  * Creating: no confirmation. A failed proxy test still asks
    (that counts as an error); a missing profile name blocks the
    save with a notice and focuses the name field (also when an
    edit clears the name).
- /api/proxy/test responses now include server and server_port.
- API docs and the agent skill document the persona_status field
  and the 409 behaviour.

v1.0.4
- AI agent access, end to end:
  * The local API is now behind a real master switch (sidebar
    "Local API (Agent access)", off by default). Off = external
    calls are rejected (403 with guidance); on = every call must
    carry the API token (401 with guidance otherwise). The
    console itself uses a separate internal credential and is
    unaffected; the full token can only be revealed to the
    console (copy button).
  * API documentation ships in Chinese and English, inside the
    client (apidocs) and in the repo (docs/API.md, API.en.md);
    an agent SKILL.md is included for agent skill directories.
  * CDP: each profile can opt in to a CDP debug port (localhost
    only). The port is fixed per profile - assigned on the first
    CDP-enabled start and reused afterwards (replaced and
    remembered if taken); the ws path still changes per start.
    The address is visible in the UI: a CDP:<port> chip in the
    list (click to copy the ws address), a live line in the
    editor, and a CDP row on the profile self-check card.
- Profile numbers: every profile gets a permanent number (#N)
  at creation - never reused after deletion - shown in the list,
  matched exactly by search (type 3 or #3), listed in the quit
  dialog, and accepted everywhere the API takes an <id>.
- Proxy protocol & exit check: saving or starting a profile
  probes its proxy once per proxy (protocol type, encrypted or
  plaintext, exit IP/region/timezone) and caches the record;
  plaintext proxies (HTTP / bare SOCKS) get a yellow tag. Exit
  records are reused by follow-proxy and travel inside .cttap
  exports. Profiles sharing one proxy link, the same measured
  exit IP, or no proxy at all get a shared-exit warning (list
  and API warnings field; advisory only, never blocking).
  Existing libraries get a one-time background backfill.
- Editor & settings polish:
  * "Advanced settings" renamed to "More settings" and relaid
    out: labels above full-width segmented bars; pure on/off
    items (Disable WebGPU - moved out of the noise group - Do
    Not Track, CDP debug) are sliding switches in one row; the
    noise group's five items spread evenly over the box height.
  * Language/timezone pickers are now custom dropdowns that
    follow the app theme (no more white panel in dark mode),
    open with the full list, filter as you type, and still
    accept free-typed custom values.
  * Editor card widened (760px) with shrinkable columns, and
    clicking a field's label area no longer activates the
    control below it.
  * Segmented controls: the selected segment is now a solid
    bright green, clearly visible in both themes.
- Window & startup:
  * Maximize now fits the monitor's work area instead of
    covering the Windows taskbar.
  * Startup splash text is now "loading resources".
  * Quitting always asks first: with profiles running, the
    dialog lists them by number and name; with none running it
    asks "Are you sure you want to quit?".
  * No more leftover CilantroTab.exe after quit: the main
    process reaps the frame-layer child on exit, and the frame
    layer also exits on its own once its parent is gone.
- Sidebar: widened to 284px so the English API buttons fit on
  one row; the watermark now sits right above the API block's
  divider line (and hides while an update card is shown).
- Fixed: the API status line not switching language with the
  rest of the UI.
- Release assets are now named with version and platform
  tags, e.g. CilantroTab-v1.0.4-windows-amd64-portable.zip
  and CilantroTab-v1.0.4-linux-amd64.tar.gz.

v1.0.3
- Language and timezone fields now carry full lists: 115 locales
  and the complete IANA timezone set (496 zones), both as
  type-to-filter comboboxes; any custom code can still be typed.
- One search box only: the sidebar search is removed; the toolbar
  search covers name, group, tags and note (its placeholder now
  says so).

v1.0.2
- First public release. Versioning restarts here: the 0.x line
  was internal test iteration. From now on, when no version is
  specified, bump the last segment by one, carrying at 10
  (1.0.9 -> 1.1.0, 1.9.9 -> 2.0.0).
- Update cards in the sidebar get a dismiss (x) button: closing
  one hides it for that version only; a newer version shows again.
- Language reporting fix: the kernel ships no locale pack for
  some regions (e.g. en-SG), so --lang silently fell back to
  another English variant. The launcher now writes the language
  preference chain into the profile before start, so the browser
  reports exactly the configured language. The language field is
  now a typeable combobox: pick a preset or type any code (pl-PL).

v0.16.24
- Local service port changed from 19300 to 60606 (internal
  backend for the app window, check pages and the frame layer).
- Repository docs prepared for open source: English README as
  the default, Chinese version in README.zh-CN.md, MIT LICENSE.

v0.16.23
- The --web browser-console entry point is removed. The product
  serves desktop clients (Windows / Linux); the local service on
  127.0.0.1:19300 remains as an internal backend for the app
  window, the per-environment check page and the frame layer,
  but is no longer a user-facing console. If the app window
  cannot start, the fallback is the Tk desktop UI (--gui).
- Web UI scripts no longer use post-2019 JavaScript syntax
  (optional chaining ?. and nullish ?? in app.js / i18n.js,
  String.replaceAll): on older browser cores the whole script
  failed to parse and the console rendered as an empty shell.
  All replaced with equivalent widely supported forms.
- All local-service responses now carry Cache-Control: no-store
  so a UI update can never be masked by a stale cached script.
- index.html references the app icon as favicon (silences the
  /favicon.ico 404 in browser devtools).

v0.16.22
- Advanced settings rebuilt: hardware-noise checkboxes now live in
  their own bordered box on the left (stacked vertically); the
  right column holds segmented controls instead of dropdowns -
  CPU cores [Real (from seed) | Custom] with the core-count select
  appearing beside it in Custom mode, Hardware acceleration
  [Software | Hardware] (the old Default/Off were the same thing;
  existing values are normalized), Do Not Track [Off | On], and a
  new WebRTC policy [Default | Default interface only |
  No non-proxied UDP] wired to Chromium's
  --force-webrtc-ip-handling-policy switch.
- Language and timezone each get a "Follow proxy" pill toggle.
  When on, the dropdown is disabled and saving resolves the exit
  IP's geography through a real connection test: timezone is set
  from the exit, language from the exit country (fixed mapping
  table). Resolution failures never block saving; a toast reports
  what was applied.

v0.16.21
- Light-theme sidebar watermark recolored: was a faint gray
  (rgba(30,41,59,.055), nearly invisible); now a pale cilantro
  green rgba(118,163,136,.25) - a subtle green line-art watermark
  (leaf + fingerprint) that stays in the background. Dark theme
  watermark unchanged.

v0.16.20
- Theme switching is click-instant now: the frame helper keeps BOTH
  frame bitmaps (dark and light) rendered and cached in memory for
  the current window size, so a theme click only swaps which cached
  bitmap is presented - no re-rendering on switch. The helper also
  polls the server's theme endpoint every tick (30ms) instead of
  every 250ms. Click to frame-color change is now one tick plus one
  present call. The cache costs one extra window-sized bitmap
  (~4.5MB RAM); it is rebuilt only when the window size changes.

v0.16.19
- Splash icon REALLY fixed this time: v0.16.18's high-res image load
  referenced a name that was never imported in that function, so the
  load silently failed and the old 32px fallback ran. The import is
  in place now; the fallback picture box also no longer paints its
  light-gray background.
- Frame color sync moved off screen-pixel sampling (scrapped: a
  WebView2 window reads back as its white redirection surface through
  the GDI screen DC, so a dark UI sampled as white). The page now
  reports its theme to the local server on every applyTheme, and the
  frame helper reads it from the server - one source of truth. The
  frame stays hidden until the page has reported, never guesses.
- Drag ghosting: while the main window is moving or resizing, the
  frame layer hides itself (a separate layered window can never
  follow a drag pixel-perfectly); it reappears at the final position
  120ms after the window settles.

v0.16.18
- Frame layer color sync redone: the frame helper no longer reads a
  theme file (it guessed dark at first launch and lagged one step on
  every switch, so dark UI got a white frame and light UI a black
  one). It now samples the actual pixel at the main window's titlebar
  and paints the frame band in exactly that color; theme switches are
  followed instantly, and the frame stays hidden until a real color
  has been sampled instead of painting a guessed one.
- Drag ghosting fixed: the helper follows the window through the
  system location-change event instead of chasing it by polling, and
  a pure move now only repositions the frame layer without
  re-rendering its bitmap (the per-frame bitmap rebuild was the
  ghosting source). The bitmap is rebuilt only on resize or on a
  frame-color change.
- Default theme: one-time migration - a stored theme preference
  without the new version marker (e.g. the light preference carried
  by the EBWebView seed) is reset to dark once; manual switches after
  that are kept as usual.
- Splash icon is crisp now: the ring icon was the 32px exe icon
  scaled up. The splash now draws a bundled 512px image rebuilt from
  the original high-resolution logo, with high-quality scaling. The
  exe icon was also rebuilt from the same master with a full size
  set (16-256px) for sharper taskbar/titlebar icons.

CilantroTab 使用说明（v0.4）
================================

运行
----
解压 CilantroTab-portable.zip 到任意文件夹（建议放空间大的盘），
双击 CilantroTab.exe 打开的是独立软件窗口（深色界面），不是浏览器网页。
窗口由系统 WebView2 承载（随 Edge 附带，一般无需另装）；
万一组件不可用，会自动回退到备用界面，不会打不开。

第一次使用
----------
1. 内核未安装时，主界面顶部会出现横幅，点「下载内核」（约 185 MB，
   需要能连外网的网络；内置 GitHub 直连 + 公共镜像多源自动切换，
   下载完自动校验 SHA256 并解压）。也可以手动下载内核 zip 后导入。
2. 点右上角紫色「创建环境」：填名称，可设分组、标签、备注，
   选模拟系统/品牌/语言/时区，代理链接粘贴后可点「校验」验证格式。
   种子留空会自动随机生成。
3. 列表里点绿色的「启动」打开该环境的浏览器窗口；点星标可收藏；
   左侧栏可按 全部环境 / 收藏夹 / 已打开 / 分组 筛选。
4. 关闭 CilantroTab 窗口时，如有环境在运行会先询问，确认后全部关闭。

数据存放
--------
绿色版数据都在 exe 同目录的 data 文件夹（环境配置、浏览器资料、
内核、日志），整个文件夹拷走即完成迁移。
安装版数据在 %LOCALAPPDATA%\CilantroTab。

其他打开方式
------------
- CilantroTab.exe --gui   备用桌面界面（原生控件版）

更新（只提示，不强制）
--------------------
软件打开后会在后台静默检查 GitHub 官方新版（只查官方，不走第三方清单）：
- 指纹内核（fingerprint-chromium）有新版时，左侧栏出现紫色提示，点「更新」
  才会下载；下载验的是 GitHub 官方给出的 SHA256，旧版内核保留、随时可用。
- sing-box 有新版时同样提示，更新后装到数据目录并优先于随包版本，
  新启动的环境生效；若提示被占用，先停掉所有环境再更新。
- 检查失败（断网等）完全静默，不弹窗。软件本身的更新提示后续版本再加。

【v0.6 变化】
- 默认白天模式（夜间可在右下角按钮切回）；主题按钮颜色改柔和
- 左下角「本机配置/建议上限」提示条已删除
- sing-box 不再随包：首次使用在顶部「安装 sing-box 内核」框里一键下载官方最新版
  （验 SHA256 后安装），或导入官方 zip；左下角会显示未安装/已安装版本号
- 注意：本版构建脚本有更新（build.bat），打包时请用新版

【v0.7 变化】
- 程序更名为 CilantroTab：窗口、界面、exe（CilantroTab.exe）、数据目录全套改名
  注意：数据目录也改名了，本版第一次打开是全新的（环境、内核、sing-box 都要重新来），
  旧版数据还留在原处（%LOCALAPPDATA%\CilantroTab 或旧绿色版 data 文件夹），确认不用了可手动删除
- 自绘标题栏：左上角描边字 logo，右上角最小化/最大化/关闭，整条可拖动，跟随白天/夜间主题
- 进程收尾补强：主程序被强杀/崩溃时，浏览器与 sing-box 子进程会被系统一并杀掉，不留孤儿；
  单独关掉某个环境的浏览器窗口后，它的 sing-box 会自动回收
- 两个安装框的按钮统一改成「下载」

【v0.8 变化】
- 安装框介绍精简：点「下载」先弹自绘说明窗（版本/大小/下载源/校验方式），确定才开始下
- 下载测速：进度显示实时速度；起步 5 秒后若最近 5 秒平均低于 100 KB/s，自动断点续传换下一个源
- 全程序确认弹窗统一为自绘样式（下载确认、保存环境、删除环境）

【v0.9 变化】
- 新图标（香菜叶）+ 界面主色改香菜绿
- 代理协议新增 AnyTLS、Snell（v4/v5/v6）；编辑框占位符同步更新
- 浏览器内核弹窗文案精简为三行；sing-box 版本与大小实时取官方最新版
- 删除侧栏重复标题与工具栏的「导入内核 zip」（导入只在未装内核时的安装框里）
- 自绘标题栏改为窗口加载后由主程序触发显示，不再依赖页面事件时机
- WebView2 缓存改到数据目录独占子目录；启动过程写 logs\startup.log 便于定位卡死
- 浏览器启动加 --disable-crashpad（修 Aw, Snap! Crashpad 报错）与 --restore-last-session（重开环境恢复上次标签页）
- 软件自更新检测预留：填入自有 GitHub 仓库地址后，左侧边栏会提示新版并给下载页入口
- 内部包名与日志名统一为 cilantrotab

v0.15 新增
----------
- 编辑环境新增「高级设置」折叠区：硬件噪音复选框（WebGL / Canvas / AudioContext /
  ClientRects / 字体，勾选 = 噪音生效；取消 Canvas 时有环境关联风险提醒）、
  禁用 WebGPU、CPU 核数（真实跟随种子 / 自定义）、硬件加速（默认 / 开 / 关）、
  Do Not Track（默认 / 开 / 关）。RAM 自定义、设备名、MAC、端口扫描保护因内核
  没有对应参数，未做（不放假开关）。SpeechVoices 内核同样不支持，未做。
- 环境导入导出：勾选环境后点「导出」，可选只导配置或整包（带档案与登录状态），
  生成自有 .ctenv 格式（别家指纹浏览器打不开）；「导入环境」只认 .ctenv，
  导入后生成新环境，跨机器时登录 Cookie 会在首次启动时自动注入。
  导出的文件含代理密码与登录状态，请当凭证保管。
- 构建：发布包只出 Windows x64 与 Linux amd64（新增 build/build-linux.sh）；
  Apple 芯片 Mac / Linux ARM64 用户可在 GitHub Actions 里手动选 macos / linux-arm 构建。

v0.15.1 启动优化
----------------
- 打包改为文件夹版（onedir）：exe 与依赖同目录直接读取，启动不再每次解压到
  临时目录，冷启动明显加快。绿色包解开是一个文件夹，运行里面的 CilantroTab.exe；
  安装版行为不变。
- 残留 WebView2 进程清理改走程序内直读（毫秒级），不再先拉 PowerShell 跑 WMI
  （原先每次启动要等 1~4 秒）；快速法失败自动回退原方法，清理精度不变。
- 窗口改为页面加载完成后才显示（另有 6 秒兜底），消除开头的空框等待。

v0.15.2 更新提示修正
--------------------
- 高级设置入口改为通栏醒目按钮条（>>> 高级设置 <<<），位于自定义启动参数正下方。
- 内核未安装时不再误报「有新版」；更新卡只在装好内核后出现。
- 新增「已知问题版本」名单：官方 150.0.7871.186 的 Canvas 指纹有崩溃缺陷
  （打开 X、browserscan 等页面会崩），检测到它时更新卡改为黄色警告样式，
  写明缺陷与「不建议更新」，按钮变为「仍要更新」并需二次确认。
  官方日后发布修复版（不在名单内）时，自动恢复普通更新提示。

- v0.15.3：高级设置入口按反馈改为纯文本可点击（无按钮边框/底色），文字用标注同款蓝色 #00aaef。

v0.15.4 窗口圆角（透明路线）
------------------------------
- 原生窗口改为透明，页面最外层自画 14px 圆角，Win10 下四角不再是直角；
  最大化时自动去圆角贴满屏幕，还原后恢复。
- 若个别机器出现白闪/拖动残影等透明模式毛病，反馈后可切换为系统裁剪路线。

v0.16.0 整批更新
----------------
- 白天模式换成冷灰白配色：整体 #F5F7F9、侧栏 #EEF2F6、卡片纯白、极淡边框、
  轻阴影，搜索框聚焦为绿色光环；夜间模式不变。
- 表格背景水印删除；侧栏水印换成应用图标的描线图（香菜叶+指纹，带脉络）。
- 窗口圆角改为同心大框：外角 24px、内框 14px、边带均匀 10px。
- 更新提示卡排版修正：文字整行显示，按钮在文字下方单独一行。
- 工具栏新增「删除」按钮：可批量删除勾选的环境（运行中的先停再删，删前确认）。
- 导出环境时弹系统保存框，可自选保存位置和文件名；新导出格式为 .cttap，
  旧 .ctenv 包仍可导入。
- 首开偶发卡死自愈：新增独立看守进程，界面 15 秒未就绪会自动结束卡死进程
  并重新拉起一次（只重试一次，不会循环）。
- 内部整理：代码里的 env 命名统一改为 tap（界面上的「环境」字样不变）；
  旧数据文件 envs.json 首次启动时自动迁移。

v0.16.1 看门狗修复
------------------
- v0.16.0 的看门狗杀进程时用了「连进程树一起杀」，而看守本身就是主进程的
  子进程，结果把自己也杀了、重拉那一步永远执行不到（表现为：日志里有
  看门狗触发记录，但窗口再也不出来）。改为只结束主进程本体，并等它真正
  退出后再重拉；残留的 WebView2 子进程由新实例启动时自动清理。

v0.16.2 构建方式调整（便携版目录结构）
--------------------------------------
- 便携版文件夹固定三件并列：CilantroTab.exe、_internal、data。
  data 里是全部用户数据：环境、内核、sing-box，以及 WebView2 的
  EBWebView 存储（程序界面资源与初始化状态都在里面）。
- 重新构建时只刷新 exe 与 _internal，data 原样保留，不再整夹删除重建；
  data 不存在时才新建空的。
- 打出的 CilantroTab-portable.zip 整包包含 data：解压到任何地方即是
  完整状态，不用重下内核、不用重拷数据，WebView2 也不再从零初始化
  （新目录首启偶发卡死正是卡在这一步的初始化上）。
- 注意：这个 zip 含个人环境与代理信息，只适合自己备份/迁移；
  对外分发（如 GitHub）请用不带个人 data 的程序包。

v0.16.3 构建时自动带入母本 data
--------------------------------
- EBWebView 是程序首次打开时由 WebView2 生成的，构建本身变不出来；
  在全新目录里构建时 data 只能是空的。为此构建加了「母本带入」：
  若便携版 data 里还没有 EBWebView，构建会去程序所在盘根目录的
  CilantroTabData 文件夹找母本 data（里面要有已生成的 EBWebView），
  找到就整份拷进便携版 data，打出的 zip 自然也带着。
- 用法：把一份能正常打开的 data（含环境、内核、EBWebView）拷到
  如 D:\CilantroTabData 放着，之后在同盘任意目录构建都会自动带入；
  便携版里已有 data 时以现有为准，不覆盖。母本不存在则维持空 data。

v0.16.4 圆角改系统裁剪 + EBWebView 种子机制
--------------------------------------------
- 四个角改用 Win32 SetWindowRgn 直接把窗口本体裁成 24px 圆角（按 DPI
  换算），不再走页面透明渲染——透明路线在部分机器上不生效、角是尖的；
  系统裁剪后窗口外形物理上没有尖角。最大化时自动还原直角，拖动改
  大小实时跟随。页面内的同心圆角（外 24 / 内框 14）保持不变。
- EBWebView 种子：程序启动时若 data 里没有 EBWebView，会先把随包的
  ebwebview-seed.zip（已初始化的 EBWebView）铺进去再启动，新用户首启
  不再从零初始化。正式种子替换占位文件后生效。

v0.16.5 真 EBWebView 种子 + 白天文字改蓝
------------------------------------------
- ebwebview-seed.zip 换成真实种子（用户机器上已初始化好的 EBWebView，
  263 个文件）：新用户/新 data 第一次打开，程序先把种子铺进 data 再
  启动，不再从零初始化 EBWebView，首启卡死消除。已有 EBWebView 时
  不覆盖。
- 白天主题所有黑色文字（主文字/次要文字/表头/标题栏）统一改成高级
  设置的蓝色 #00aaef；绿色按钮、橙色警告、红色删除等功能色不变；
  夜间主题不动。

v0.16.6 指定文字着色（取代 v0.16.5 的全量改蓝）
--------------------------------------------
- 白天：全部环境/收藏夹/已打开/分组/安装浏览器内核/安装 sing-box
  内核这六处文字为浅蓝 #35b6f6；其他文字恢复默认。
- 黑暗：同样六处为橙色 #e0a63f（与左下角「未安装」提示同色）；
  其他文字默认。

v0.16.7 构建时就把 EBWebView 铺进 data
------------------------------------------
- build.bat 组装便携包时，若 data 里还没有 EBWebView，直接把种子解开
  铺进 data\webview——构建输出（文件夹和 zip）里 data 不再是空的，
  没打开过就带着 EBWebView。程序首启铺种子作为第二层保留（安装版/
  其他构建方式时兜底）。

v0.16.8 圆角改透明分层（去描边、去锯齿）
------------------------------------------
- 撤掉 SetWindowRgn 区域裁剪：它的边缘是二值阶梯（锯齿），且 DWM 会
  沿窗口原方形边框描一圈线（四角的白色小方框）。
- 回到透明窗口并修好根因：框架底色改画在 body::before 上（圆角、
  浏览器抗锯齿渲染），body 本体透明——旧做法 body 直接涂色会被提升
  为整幅画布背景，把四角糊成不透明方形，透明根本没生效。
- 程序侧确保窗口带 WS_EX_LAYERED 逐像素合成；最大化时 ::before
  同步变直角。

v0.16.9 左侧搜索框兼搜环境
------------------------------------------
- 左侧栏搜索框提示改为「搜索分组、环境、标签、备注」：输入时除过滤
  左侧分组列表外，主表同步按名称/分组/标签/备注过滤环境（工具栏
  搜索框行为不变，两处可叠加）。

v0.16.10 修死角白色（透明合成链）
------------------------------------------
- 现象：透明窗口下四个角是白色小方块——WebView2 用 DirectComposition
  出图，普通窗口的重定向底板被窗体刷成白色，页面透明的角落透出的
  就是这层白底。
- 修法：窗口加 WS_EX_NOREDIRECTIONBITMAP（摘掉重定向底板，透明像素
  直达 DWM），清掉冲突的 WS_EX_LAYERED，窗体 BackColor 设透明兜底；
  原生窗体一出现就抢在首次显示前设上（轮询线程），显示后再补一次
  并 FRAMECHANGED 强制刷新。

v0.16.11 看门狗超时 15 秒改 8 秒
------------------------------------------
- 实测：种子在位的新构建首启仍会卡一次 WebView2 初始化（换新路径后
  它还要再做一次首次初始化，种子挡不住这一步），第二次打开秒开。
- 看门狗判定超时由 15 秒缩到 8 秒：卡死时总等待约 18 秒降到约 10 秒
  （8 秒判定 + 重拉约 2 秒出窗口）。正常启动 2 秒左右，不受影响。

v0.16.12 死角白色再修 + 看门狗三处改进
------------------------------------------
- 死角白色：放大实测截图确认四角是纯白三角——页面曲线外、窗口矩形内，
  是 WebView2 控件自身的默认白色底板（窗体底色上一版已设透明，控件这层
  没动）。本版把窗体内所有子控件的 BackColor 一并设为透明，让透明链
  走完：页面 → 控件 → 窗体 → 桌面。
- 看门狗超时 8 秒回调到 10 秒：8 秒太急，可能把「慢初始化」误杀，
  且打断到一半的状态会让重拉的进程也跟着卡（22:28 实测）。
- 看门狗改为最多重拉 2 次：重拉的进程若也卡死，它的看守会再救一次，
  不再出现「进程在任务管理器里、界面永远不出来」。
- 杀进程的 taskkill 补 CREATE_NO_WINDOW，不再闪 CMD 黑窗。

v0.16.13 单实例：重复双击改为激活已有窗口
------------------------------------------
- 以前双击 exe 能开出多个程序。现在改为单实例：第一个实例用命名
  互斥体（Windows）/ 文件锁（其他平台）占位；再双击时，第二进程不
  再启动，而是找到已打开的 CilantroTab 窗口（同 exe、标题匹配，
  最小化先还原）提到前台，然后自己退出。
- 第一实例还在启动、窗口没建好时，第二进程会轮询等几秒再激活。
- 看门狗重拉不受影响：父进程被杀后互斥体随之释放，重拉实例照常
  占位；看守进程本身不参与单实例。

v0.16.14 看门狗改为等满 20 秒 + 重拉前清 WebView2 残留
------------------------------------------
- 实测（22:45 那轮）：10 秒超时把首启连杀三次都没救回来。日志同时
  证明健康但慢的初始化能到 6 秒——10 秒离误杀太近，且半途打断的
  初始化状态会让下一次也卡。超时改为 20 秒：慢初始化给它走完，
  真死锁 20 秒后照样杀了重拉。
- 看门狗杀完主进程、重拉之前，先按家目录路径清一遍残留的
  msedgewebview2 子进程（它们占着 EBWebView 档案会让新实例的
  初始化继续无响应），不再只靠新实例自己启动时清理。

v0.16.15 新增载入界面（学 AdsPower 的 Starting 窗）
------------------------------------------
- 双击后先弹一个独立进程的载入窗：居中 460x320 深色窗，exe 图标 +
  CilantroTab + 「正在启动 · Starting」+ 跑马灯进度条；主窗口
  loaded 后自动关，主进程被看门狗杀掉时它跟着退、重拉再出新的。
- 必须独立进程：主进程卡在 WebView2 初始化时同进程线程会一起饿死，
  载入窗在别的进程里才能一直转，不再对着桌面干等十几秒没反应。
- 载入窗 90 秒自关兜底；它出任何问题都不影响主程序启动。

v0.16.16 载入窗改圆形环绕环 + 默认主题改深色
------------------------------------------
- 按定稿预览图重做载入窗：跑马灯进度条删除，改为自绘圆形载入环
  （暗绿轨道 + 亮绿圆头弧段，30ms 一帧绕环旋转），图标居中放进
  环里，CilantroTab 与「正在启动 · Starting」移到环的下方。
- 主界面默认主题由浅色改深色：没存过偏好的首开即深色（与载入窗
  统一）；已存偏好的用户不受影响。

v0.16.17 四角改影子系统式边框层（逐像素 alpha 窗框 + 阴影）
------------------------------------------
- 前三轮在 WebView2 宿主里堵白色底板都没堵住，改架构：内容窗口回到
  不透明 + Win32 区域裁圆角（内缩 1px），并关掉 DWM 非客户区渲染
  （方形描边出自它）；新增独立边框层进程（--frame），把圆角窗框和
  阴影画成一张逐像素 alpha 位图（外圈透明、边框带不透明、内圈挖空）
  用 UpdateLayeredWindow 盖在内容窗口上——露出的角是逐像素画的，
  和影子系统安装器同一种做法，带抗锯齿和柔和阴影。
- 边框层跟着主窗口走：移动/缩放同步，最小化/最大化隐藏，主窗口
  消失 10 秒自退；点击穿透、不抢焦点；框色跟随界面主题（页面经
  theme_changed 桥写 logs/theme.txt）。边框层挂了不影响主程序。
- 载入窗标题改 CilantroTabSplash，窗口查找改取最大窗口，避免
  边框层/单实例激活误认载入窗。
