"use strict";
/* 界面双语词条：zh / en。静态文案走 data-i18n 属性，动态文案走 t(key, vars)。
   语言存 localStorage（cilantrotab-lang），并同步给本地服务（自检页跟随）。 */
const I18N = {
  zh: {
    docTitle: "CilantroTab · 多环境指纹浏览器",
    tbMin: "最小化", tbMax: "最大化", tbRestore: "还原", tbClose: "关闭",
    searchGroups: "搜索分组、环境、标签、备注", navAll: "全部环境", navFav: "收藏夹", navOpen: "已打开",
    groups: "分组", refresh: "刷新",
    kernelChecking: "内核：检查中…", sbChecking: "sing-box：检查中…",
    kernelInstalled: "内核：已安装 {v}", kernelMissing: "内核：未安装",
    sbReady: "sing-box {v}：就绪", sbMissing: "sing-box：未安装",
    installKernel: "安装浏览器内核", installSingbox: "安装 sing-box 内核",
    download: "下载", importZip: "导入 zip",
    searchTaps: "搜索名称或备注…", createTap: "＋ 创建环境", openSel: "打开", openingN: "打开中 {a}/{b}", openDone: "已打开 {n} 个环境", openAllRunning: "所选环境都已在运行", openFailed: "{n} 个打开失败",
    colTap: "环境", colGroup: "分组", colProxy: "代理IP", colTags: "标签", colNote: "备注",
    emptyHint: "还没有环境，点右上角「创建环境」开始。",
    total: "总计：{n}", runningN: "{n} 个运行中", overLimit: "{n} 个运行中 · 已超建议上限 {m} 个",
    neverOpened: "未打开", openedAt: "打开过 · {date}",
    fav: "收藏", noTags: "无标签", start: "启动", stop: "停止", runningDot: "运行中 · ",
    noGroup: "无分组", noProxy: "无代理", noNote: "无备注", edit: "编辑", del: "删除",
    dlFrom: "正在从「{src}」下载：{a} / {b}（{pct}%）",
    dlVerifying: "下载完成，正在校验 SHA256…", dlExtracting: "校验通过，正在解压安装…",
    dlFailed: "下载失败：{e}", installFailed: "安装失败：{e}",
    kernelDone: "内核安装完成",
    kernelDlTitle: "下载浏览器内核",
    kernelDlBody: "Chromium {v}，约 {size}，所有环境共用。\n下载源：GitHub → gh-proxy → ghfast。\n低速自动切换下载源；校验 SHA256 通过才会安装。",
    sbDlTitle: "下载 sing-box 内核",
    sbDlBody: "sing-box {v}{size}，所有环境的代理共用。\n下载源：GitHub → gh-proxy → ghfast。\n低速自动切换下载源；校验 SHA256 通过才会安装。",
    sbLatestFallback: "官方最新版",
    importingKernel: "正在校验并安装导入的内核包…", kernelImported: "内核导入成功",
    importingSb: "正在校验并安装导入的 sing-box 包…", sbImported: "sing-box 导入成功",
    importFailed: "导入失败：{e}",
    sbCheckingLatest: "正在查询官方最新版…", sbVerifying: "下载完成，正在校验并安装…",
    sbInstalled: "已安装 sing-box {v}", sbDone: "sing-box {v} 安装完成",
    noteSwitched: "上一个源速度过慢，已自动切换下载源",
    kernelUpdateAvail: "指纹内核有新版", sbUpdateAvail: "sing-box 有新版", appUpdateAvail: "CilantroTab 有新版",
    updDismissTip: "关闭，本版本不再提示",
    officialVer: "当前 {v} · 官方版", update: "更新", downloadPage: "下载页",
    kernelUpdateStarted: "开始下载新版内核，进度看主界面顶部横幅",
    sbUpdateFailed: "sing-box 更新失败", sbUpdating: "sing-box {v} 更新中…",
    sbUpdatedToast: "sing-box 已更新到 {v}，新启动的环境生效",
    modalNew: "新建环境", modalCreate: "创建环境", modalEdit: "编辑环境 · {id}",
    fName: "名称", fGroup: "分组", fTags: "标签（逗号分隔）", fNote: "备注",
    fSeed: "指纹种子", fPlatform: "模拟系统", fPlatformVer: "系统版本", fBrand: "浏览器品牌",
    fLanguage: "语言", fTimezone: "时区", fDpr: "DPR 缩放", fWindow: "窗口",
    fProxy: "代理链接（留空 = 直连）", fExtra: "自定义启动参数（可空）",
    advTitle: "高级设置", noiseTitle: "硬件噪音（勾选 = 噪音生效）", noiseFont: "字体",
    webgpuOff: "禁用 WebGPU", fCpu: "CPU 核数", cpuAuto: "真实（跟随种子）", cpuCustom: "自定义",
    fGpuAccel: "硬件加速", fDnt: "Do Not Track", optDefault: "默认", optOn: "开启", optOff: "关闭",
    gpuSw: "软件渲染", gpuHw: "硬件加速", swOff: "关", swOn: "开",
    fWebrtc: "WebRTC 策略", wrtcPublic: "仅默认接口", wrtcNoudp: "禁用非代理UDP",
    followProxy: "跟随代理",
    followApplied: "跟随代理已生效：{parts}", followTzPart: "时区 {v}", followLangPart: "语言 {v}",
    followFailed: "跟随代理解析失败（{e}），已按原值保存",
    canvasWarn: "注意：关掉 Canvas 噪音后，各环境共用本机真实 Canvas，可能被互相识别关联。",
    exportBtn: "导出", importTapBtn: "导入环境", exportTitle: "导出环境",
    exportBody: "只导配置：体积小，导入后指纹一致，但不带登录状态。整包：连同档案和登录状态一起打包（运行中的环境需先停止）。导出的文件含代理密码与登录状态，请当凭证保管。",
    exportConfig: "只导配置", exportFull: "整包导出", exporting: "正在打包…",
    exportDone: "已导出：{name}", importingTap: "正在导入…", importTapDone: "已导入 {n} 个环境",
    deleteSel: "删除", deleteSelTitle: "批量删除环境",
    deleteSelBody: "确定要删除选中的 {n} 个环境吗？\n{names}\n运行中的环境会先停止。删除后无法恢复。",
    deletedN: "已删除 {n} 个环境",
    kernelBadAvail: "指纹内核新版有已知问题", updateAnyway: "仍要更新",
    kernelBadDesc: "该版本 Canvas 指纹有缺陷，打开 X、browserscan 等页面会崩溃。当前版本为稳定版，不建议更新。",
    kernelBadConfirmTitle: "确定要更新吗？",
    kernelBadConfirmBody: "新版 {v} 存在已知缺陷：打开 X、browserscan 等读取 Canvas 的页面会崩溃。建议等官方修复版发布后再更新。",
    importFailedTap: "导入失败：{e}",
    phName: "如：店铺A-美国", phGroup: "如：店铺（可空）", phTags: "如：美国, 店铺",
    phNote: "账号、用途等（可空）", phSeed: "留空自动生成", random: "随机",
    phPlatformVer: "如：10（可空）", phWindow: "maximized 或 1280x800", phExtra: "额外的 Chromium 启动参数",
    test: "测试", cancel: "取消", save: "保存", ok: "确定",
    themeTitle: "切换白天/夜间模式", langTitle: "切换语言 / Switch language",
    delTapTitle: "删除环境",
    delTapBody: "删除环境「{name}」？\n配置会删除，浏览器数据目录保留在 taps/{id} 下，可手动清理。",
    savedToast: "已保存（代理变更在下次启动时生效；运行中改代理请先停止再启动）",
    createdToast: "环境已创建",
    proxyEmpty: "未填代理（直连），无需测试。",
    proxyTesting: "正在测试连接…（真拨一次，约几秒）",
    proxyOk: "连接成功！IP:{ip} | 位置：{country} / {region}",
    proxyFail: "连接失败：{e}", unknownErr: "未知错误",
    savingTest: "保存前测试连接中…", saveTapTitle: "保存环境",
    saveTapOkBody: "{line}\n连接通畅，是否保存？",
    saveTapFailBody: "当前连接不可用：{e}\n是否仍然保存？",
    reqFailed: "请求失败 {status}", fLangCustom: "自定义…", tzCustom: "自定义…", tzGAsia: "亚洲", tzGEurope: "欧洲", tzGAmericas: "美洲", tzGOceania: "大洋洲", tzGOther: "其他",
  },
  en: {
    docTitle: "CilantroTab · Multi-Profile Fingerprint Browser",
    tbMin: "Minimize", tbMax: "Maximize", tbRestore: "Restore", tbClose: "Close",
    searchGroups: "Search groups, profiles, tags, notes", navAll: "All Profiles", navFav: "Favorites", navOpen: "Open",
    groups: "Groups", refresh: "Refresh",
    kernelChecking: "Kernel: checking…", sbChecking: "sing-box: checking…",
    kernelInstalled: "Kernel: installed {v}", kernelMissing: "Kernel: not installed",
    sbReady: "sing-box {v}: ready", sbMissing: "sing-box: not installed",
    installKernel: "Install Browser Kernel", installSingbox: "Install sing-box Kernel",
    download: "Download", importZip: "Import zip",
    searchTaps: "Search name or note…", createTap: "＋ New Profile", openSel: "Open", openingN: "Opening {a}/{b}", openDone: "Opened {n} environments", openAllRunning: "Selected environments are already running", openFailed: "{n} failed to open",
    colTap: "Profile", colGroup: "Group", colProxy: "Proxy IP", colTags: "Tags", colNote: "Note",
    emptyHint: "No profiles yet. Click “New Profile” in the top right to start.",
    total: "Total: {n}", runningN: "{n} running", overLimit: "{n} running · over the recommended limit of {m}",
    neverOpened: "Never opened", openedAt: "Opened · {date}",
    fav: "Favorite", noTags: "No tags", start: "Start", stop: "Stop", runningDot: "Running · ",
    noGroup: "No group", noProxy: "No proxy", noNote: "No note", edit: "Edit", del: "Delete",
    dlFrom: "Downloading from “{src}”: {a} / {b} ({pct}%)",
    dlVerifying: "Download complete, verifying SHA256…", dlExtracting: "Verified, extracting and installing…",
    dlFailed: "Download failed: {e}", installFailed: "Install failed: {e}",
    kernelDone: "Kernel installed",
    kernelDlTitle: "Download Browser Kernel",
    kernelDlBody: "Chromium {v}, about {size}, shared by all profiles.\nSources: GitHub → gh-proxy → ghfast.\nSlow sources are switched automatically; SHA256 must pass before install.",
    sbDlTitle: "Download sing-box Kernel",
    sbDlBody: "sing-box {v}{size}, shared by all profiles' proxies.\nSources: GitHub → gh-proxy → ghfast.\nSlow sources are switched automatically; SHA256 must pass before install.",
    sbLatestFallback: "latest official",
    importingKernel: "Verifying and installing the imported kernel package…", kernelImported: "Kernel imported",
    importingSb: "Verifying and installing the imported sing-box package…", sbImported: "sing-box imported",
    importFailed: "Import failed: {e}",
    sbCheckingLatest: "Checking the latest official release…", sbVerifying: "Download complete, verifying and installing…",
    sbInstalled: "sing-box {v} installed", sbDone: "sing-box {v} installed",
    noteSwitched: "Previous source too slow, switched automatically",
    kernelUpdateAvail: "New kernel version", sbUpdateAvail: "New sing-box version", appUpdateAvail: "New CilantroTab version",
    updDismissTip: "Dismiss (until a newer version)",
    officialVer: "Current {v} · official", update: "Update", downloadPage: "Download",
    kernelUpdateStarted: "Downloading the new kernel; watch the banner at the top",
    sbUpdateFailed: "sing-box update failed", sbUpdating: "Updating sing-box {v}…",
    sbUpdatedToast: "sing-box updated to {v}; applies to newly started profiles",
    modalNew: "New Profile", modalCreate: "New Profile", modalEdit: "Edit Profile · {id}",
    fName: "Name", fGroup: "Group", fTags: "Tags (comma separated)", fNote: "Note",
    fSeed: "Fingerprint seed", fPlatform: "Platform", fPlatformVer: "Platform version", fBrand: "Browser brand",
    fLanguage: "Language", fTimezone: "Timezone", fDpr: "DPR", fWindow: "Window",
    fProxy: "Proxy link (empty = direct)", fExtra: "Extra launch flags (optional)",
    advTitle: "Advanced settings", noiseTitle: "Hardware noise (checked = noise on)", noiseFont: "Fonts",
    webgpuOff: "Disable WebGPU", fCpu: "CPU cores", cpuAuto: "Real (from seed)", cpuCustom: "Custom",
    fGpuAccel: "Hardware acceleration", fDnt: "Do Not Track", optDefault: "Default", optOn: "On", optOff: "Off",
    gpuSw: "Software", gpuHw: "Hardware", swOff: "Off", swOn: "On",
    fWebrtc: "WebRTC policy", wrtcPublic: "Default interface only", wrtcNoudp: "No non-proxied UDP",
    followProxy: "Follow proxy",
    followApplied: "Followed proxy: {parts}", followTzPart: "timezone {v}", followLangPart: "language {v}",
    followFailed: "Follow-proxy lookup failed ({e}); saved with previous values",
    canvasWarn: "Note: with Canvas noise off, all profiles share this machine's real Canvas and may be linked.",
    exportBtn: "Export", importTapBtn: "Import", exportTitle: "Export profiles",
    exportBody: "Config only: small file, same fingerprint after import, but no login state. Full package: includes the profile data and login state (stop running profiles first). The file contains proxy passwords and login state — treat it like a credential.",
    exportConfig: "Config only", exportFull: "Full package", exporting: "Packing…",
    exportDone: "Exported: {name}", importingTap: "Importing…", importTapDone: "Imported {n} profile(s)",
    deleteSel: "Delete", deleteSelTitle: "Delete selected profiles",
    deleteSelBody: "Delete the {n} selected profile(s)?\n{names}\nRunning profiles will be stopped first. This cannot be undone.",
    deletedN: "Deleted {n} profile(s)",
    kernelBadAvail: "New kernel version has a known issue", updateAnyway: "Update anyway",
    kernelBadDesc: "This version has a Canvas fingerprint defect: pages like X and browserscan will crash. Your current version is the stable one; updating is not recommended.",
    kernelBadConfirmTitle: "Update anyway?",
    kernelBadConfirmBody: "Version {v} has a known defect: pages that read Canvas, such as X and browserscan, will crash. It's best to wait for a fixed release.",
    importFailedTap: "Import failed: {e}",
    phName: "e.g. ShopA-US", phGroup: "e.g. Shops (optional)", phTags: "e.g. US, Shop",
    phNote: "Account, purpose… (optional)", phSeed: "Empty = auto-generate", random: "Random",
    phPlatformVer: "e.g. 10 (optional)", phWindow: "maximized or 1280x800", phExtra: "Extra Chromium launch flags",
    test: "Test", cancel: "Cancel", save: "Save", ok: "OK",
    themeTitle: "Toggle light/dark mode", langTitle: "切换语言 / Switch language",
    delTapTitle: "Delete Profile",
    delTapBody: "Delete profile “{name}”?\nThe config will be deleted; browser data stays under taps/{id} for manual cleanup.",
    savedToast: "Saved (proxy changes apply on next start; stop a running profile before changing its proxy)",
    createdToast: "Profile created",
    proxyEmpty: "No proxy set (direct connection), no test needed.",
    proxyTesting: "Testing connection… (a real dial, a few seconds)",
    proxyOk: "Connected! IP: {ip} | Location: {country} / {region}",
    proxyFail: "Connection failed: {e}", unknownErr: "Unknown error",
    savingTest: "Testing connection before saving…", saveTapTitle: "Save Profile",
    saveTapOkBody: "{line}\nConnection works. Save?",
    saveTapFailBody: "Connection unavailable: {e}\nSave anyway?",
    reqFailed: "Request failed {status}", fLangCustom: "Custom…", tzCustom: "Custom…", tzGAsia: "Asia", tzGEurope: "Europe", tzGAmericas: "Americas", tzGOceania: "Oceania", tzGOther: "Other",
  },
};

let _lang = localStorage.getItem("cilantrotab-lang") || "zh";
if (!I18N[_lang]) _lang = "zh";

function getLang() { return _lang; }

function t(key, vars) {
  let s = (I18N[_lang] && I18N[_lang][key]) || I18N.zh[key] || key;
  if (vars) for (const k of Object.keys(vars)) s = s.split("{" + k + "}").join(String(vars[k] == null ? "" : vars[k]));
  return s;
}

/* 后端返回的固定提示（如换源说明）按当前语言映射 */
function tBackend(s) {
  if (_lang === "zh" || !s) return s;
  if (s === I18N.zh.noteSwitched) return I18N.en.noteSwitched;
  return s;
}

function applyI18n() {
  document.documentElement.lang = _lang === "zh" ? "zh-CN" : "en";
  document.title = t("docTitle");
  document.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = t(el.dataset.i18n); });
  document.querySelectorAll("[data-i18n-ph]").forEach((el) => { el.placeholder = t(el.dataset.i18nPh); });
  document.querySelectorAll("[data-i18n-title]").forEach((el) => { el.title = t(el.dataset.i18nTitle); });
  document.querySelectorAll("optgroup[data-i18n-label]").forEach((el) => { el.label = t(el.dataset.i18nLabel); });
  const lb = document.querySelector("#langToggle");
  if (lb) { lb.textContent = _lang === "zh" ? "EN" : "中"; lb.title = t("langTitle"); }
}

function setLang(lang, rerender) {
  _lang = I18N[lang] ? lang : "zh";
  localStorage.setItem("cilantrotab-lang", _lang);
  applyI18n();
  fetch("/api/ui-lang", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ lang: _lang }),
  }).catch(() => {});
  if (typeof rerender === "function") rerender();
}
