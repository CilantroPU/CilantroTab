"use strict";
/* ---------------- API 令牌（主程序经 URL fragment 注入） ---------------- */
window.CT_TOKEN = "";
try {
  const _tm = /#t=([0-9a-f]+)/.exec(location.hash || "");
  if (_tm) {
    window.CT_TOKEN = _tm[1];
    history.replaceState(null, "", location.pathname + location.search);
  }
} catch (e) {}
const _rawFetch = window.fetch.bind(window);
window.fetch = function (url, opts) {
  opts = opts || {};
  if (window.CT_TOKEN && typeof url === "string" && url.indexOf("/api/") === 0) {
    const h = new Headers(opts.headers || {});
    if (!h.has("X-CT-Token")) h.set("X-CT-Token", window.CT_TOKEN);
    opts = Object.assign({}, opts, { headers: h });
  }
  return _rawFetch(url, opts);
};
const $ = (s) => document.querySelector(s);
let taps = [];
const selected = new Set();   // 批量打开：勾选的环境 id
let batchOpening = false;
let kernelTimer = null;
let kernelInfo = { version: "", size: 0, sources: [] };
let sysRec = 0;   // 系统建议同时打开上限（0 = 还不知道）

/* ---------------- 主题（右下角圆形按钮，太阳/月亮） ---------------- */
const SUN_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="4.2" fill="currentColor" stroke="none"/><path d="M12 2.5v2.4M12 19.1v2.4M2.5 12h2.4M19.1 12h2.4M4.9 4.9l1.7 1.7M17.4 17.4l1.7 1.7M19.1 4.9l-1.7 1.7M6.6 17.4l-1.7 1.7"/></svg>`;
const MOON_SVG = `<svg viewBox="0 0 24 24" fill="currentColor"><path d="M20.6 14.2A8.8 8.8 0 0 1 9.8 3.4a.6.6 0 0 0-.8-.8 10.4 10.4 0 1 0 12.4 12.4.6.6 0 0 0-.8-.8z"/></svg>`;
function applyTheme(t) {
  document.documentElement.dataset.theme = t;
  // 夜间显示太阳（点→白天），白天显示月亮（点→夜间）
  $("#themeToggle").innerHTML = t === "light" ? MOON_SVG : SUN_SVG;
  // 把主题报给本地服务：边框层进程从服务读，两边永远一致
  fetch("/api/ui-theme", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ theme: t }) }).catch(() => {});
}
/* 默认深色一次性迁移：种子配置里存着抓种子时的浅色偏好，会盖掉默认
   深色。没迁移标记的存量偏好按深色重置一次，之后手动切换照常保存。 */
try {
  if (!localStorage.getItem("cilantrotab-theme-v2")) {
    localStorage.setItem("cilantrotab-theme", "dark");
    localStorage.setItem("cilantrotab-theme-v2", "1");
  }
} catch (e) {}
applyTheme(localStorage.getItem("cilantrotab-theme") || "dark");
$("#themeToggle").addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  localStorage.setItem("cilantrotab-theme", next);
  applyTheme(next);
});
/* ---------------- 语言（右下角圆形按钮，主题按钮上方） ---------------- */
applyI18n();
fetch("/api/ui-lang", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ lang: getLang() }) }).catch(() => {});
$("#langToggle").addEventListener("click", () => {
  setLang(getLang() === "zh" ? "en" : "zh", () => {
    refreshKernel(); refreshSingbox(); renderTaps(); refreshUpdates(); refreshApiToken();
  });
});

let filter = { type: "all", group: "" };   // type: all | fav | open | group

function toast(msg, ms = 3200) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.add("hidden"), ms);
}

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const data = await res.json().catch(() => ({}));
  if (!data.ok) throw new Error(data.error || t("reqFailed", { status: res.status }));
  return data.data;
}

const fmtMB = (n) => (n / 1048576).toFixed(0) + " MB";
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const WIN_ICON = `<svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor"><path d="M3 5.5 10.5 4.4v7.1H3zM12.2 4.1 21 2.9v8.6h-8.8zM3 13h7.5v7.1L3 19zM12.2 13H21v8.6l-8.8-1.2z"/></svg>`;
const EDIT_ICON = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M17 3a2.8 2.8 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/></svg>`;
const DEL_ICON = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6"/></svg>`;

/* ---------------- 通用 ---------------- */
function fmtSpeed(bps) {
  if (!bps) return "";
  if (bps >= 1048576) return (bps / 1048576).toFixed(1) + " MB/s";
  return Math.max(1, Math.round(bps / 1024)) + " KB/s";
}

/* 自绘确认弹窗（与主界面同风格）：showConfirm({title, body, okText, cancelText}) -> Promise<boolean> */
let _cfResolve = null;
function showConfirm({ title, body, okText, cancelText, danger, hideCancel }) {
  $("#cfTitle").textContent = title;
  $("#cfBody").textContent = body;
  const okBtn = $("#cfOk");
  okBtn.textContent = okText || t("ok");
  okBtn.classList.toggle("danger", !!danger);
  okBtn.classList.toggle("primary", !danger);
  const cfCancel = $("#cfCancel");
  cfCancel.textContent = cancelText || t("cancel");
  cfCancel.style.display = hideCancel ? "none" : "";
  $("#confirmModal").classList.remove("hidden");
  return new Promise((resolve) => { _cfResolve = resolve; });
}
function _cfDone(v) {
  $("#confirmModal").classList.add("hidden");
  if (_cfResolve) { _cfResolve(v); _cfResolve = null; }
}
$("#cfOk").addEventListener("click", () => _cfDone(true));
$("#cfCancel").addEventListener("click", () => _cfDone(false));
$("#confirmModal").addEventListener("click", (e) => { if (e.target.id === "confirmModal") _cfDone(false); });
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && _cfResolve) _cfDone(false);
});

/* ---------------- 内核 ---------------- */
async function refreshKernel() {
  const st = await api("/api/kernel/status");
  const pill = $("#kernelPill");
  pill.textContent = st.installed ? t("kernelInstalled", { v: st.version }) : t("kernelMissing");
  pill.className = "pill " + (st.installed ? "ok" : "warn");
  const sb = $("#singboxPill");
  sb.textContent = st.singbox ? t("sbReady", { v: st.singbox_version || "" }).replace("  ", " ") : t("sbMissing");
  sb.className = "pill " + (st.singbox ? "ok" : "warn");
  const busy = ["downloading", "verifying", "extracting"].includes(st.status);
  kernelInfo = { version: st.version, size: st.size, sources: st.sources };
  $("#kernelBox").classList.toggle("hidden", st.installed && !busy);
  $("#btnDownload").disabled = busy;
  if (!st.installed || busy) {
    const wrap = $("#dlWrap"), bar = $("#dlBar"), txt = $("#dlText"), err = $("#kernelErr");
    if (st.status === "downloading" || st.status === "verifying" || st.status === "extracting") {
      wrap.classList.remove("hidden");
      const pct = st.total ? Math.min(100, (st.received / st.total) * 100) : 0;
      bar.style.width = pct.toFixed(1) + "%";
      const spd = st.speed ? ` · ${fmtSpeed(st.speed)}` : "";
      const note = st.note ? `（${tBackend(st.note)}）` : "";
      txt.textContent = st.status === "downloading"
        ? t("dlFrom", { src: st.source, a: fmtMB(st.received), b: fmtMB(st.total), pct: pct.toFixed(0) }) + spd + note
        : (st.status === "verifying" ? t("dlVerifying") : t("dlExtracting"));
      if (!kernelTimer) kernelTimer = setInterval(refreshKernel, 800);
    } else {
      wrap.classList.add("hidden");
      if (kernelTimer) { clearInterval(kernelTimer); kernelTimer = null; }
      if (st.status === "error") { err.textContent = t("dlFailed", { e: st.error }); err.classList.remove("hidden"); }
      else err.classList.add("hidden");
      if (st.status === "done") { toast(t("kernelDone")); refreshKernel(); }
    }
  }
}

$("#btnDownload").addEventListener("click", async () => {
  const ok = await showConfirm({
    title: t("kernelDlTitle"),
    body: t("kernelDlBody", { v: kernelInfo.version, size: fmtMB(kernelInfo.size) }),
  });
  if (!ok) return;
  try {
    await api("/api/kernel/download", { method: "POST", body: "{}" });
    if (!kernelTimer) kernelTimer = setInterval(refreshKernel, 800);
    refreshKernel();
  } catch (e) { toast(e.message); }
});

async function importKernelFile(file) {
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  toast(t("importingKernel"), 6000);
  try {
    const res = await fetch("/api/kernel/import", { method: "POST", body: fd });
    const data = await res.json();
    if (!data.ok) throw new Error(data.error);
    toast(t("kernelImported"));
    refreshKernel();
  } catch (e) { toast(t("importFailed", { e: e.message }), 5000); }
}
$("#importFile").addEventListener("change", (ev) => { importKernelFile(ev.target.files[0]); ev.target.value = ""; });

/* ---------------- sing-box 安装 ---------------- */
let sbTimer = null;
async function refreshSingbox() {
  let st;
  try { st = await api("/api/singbox/status"); } catch (e) { return; }
  $("#sbBox").classList.toggle("hidden", st.installed && !st.busy);
  const wrap = $("#sbDlWrap"), bar = $("#sbBar"), txt = $("#sbDlText"), err = $("#sbErr");
  const busyPhases = ["checking", "downloading", "verifying"];
  if (busyPhases.includes(st.phase) || st.phase === "done") {
    wrap.classList.remove("hidden");
    const pct = st.total ? Math.min(100, (st.downloaded / st.total) * 100) : 0;
    bar.style.width = (st.phase === "done" ? 100 : pct.toFixed(1)) + "%";
    const spd = st.speed ? ` · ${fmtSpeed(st.speed)}` : "";
    const note = st.note ? `（${tBackend(st.note)}）` : "";
    txt.textContent =
      st.phase === "checking" ? t("sbCheckingLatest") :
      st.phase === "downloading" ? t("dlFrom", { src: st.source, a: fmtMB(st.downloaded), b: fmtMB(st.total), pct: pct.toFixed(0) }) + spd + note :
      st.phase === "verifying" ? t("sbVerifying") :
      t("sbInstalled", { v: st.version });
  } else {
    wrap.classList.add("hidden");
  }
  if (st.phase === "error") { err.textContent = t("installFailed", { e: st.error }); err.classList.remove("hidden"); }
  else err.classList.add("hidden");
  $("#btnSbDownload").disabled = !!st.busy;
  if (st.busy) { if (!sbTimer) sbTimer = setInterval(refreshSingbox, 800); }
  else if (sbTimer) { clearInterval(sbTimer); sbTimer = null; if (st.phase === "done") { toast(t("sbDone", { v: st.version })); refreshKernel(); } }
}

$("#btnSbDownload").addEventListener("click", async () => {
  const ok = await showConfirm({
    title: t("sbDlTitle"),
    body: t("sbDlBody", { v: sbLatest || t("sbLatestFallback"), size: sbLatestSize ? (getLang() === "zh" ? `，约 ${fmtMB(sbLatestSize)}` : `, about ${fmtMB(sbLatestSize)}`) : "" }),
  });
  if (!ok) return;
  try {
    await api("/api/singbox/download", { method: "POST", body: "{}" });
    if (!sbTimer) sbTimer = setInterval(refreshSingbox, 800);
    refreshSingbox();
  } catch (e) { toast(e.message); }
});

$("#sbImportFile").addEventListener("change", async (ev) => {
  const file = ev.target.files[0];
  ev.target.value = "";
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  toast(t("importingSb"), 6000);
  try {
    const res = await fetch("/api/singbox/import", { method: "POST", body: fd });
    const data = await res.json();
    if (!data.ok) throw new Error(data.error);
    toast(t("sbImported") + (data.data.version ? (getLang() === "zh" ? `（${data.data.version}）` : ` (${data.data.version})`) : ""));
    refreshSingbox();
    refreshKernel();
  } catch (e) { toast(t("importFailed", { e: e.message }), 5000); }
});

/* ---------------- 自绘标题栏（仅软件窗口内） ---------------- */
const MAX_SVG = `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><rect x="5" y="5" width="14" height="14" rx="1.5"/></svg>`;
const RESTORE_SVG = `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><rect x="8.5" y="8.5" width="11" height="11" rx="1.5"/><path d="M15.5 8.5v-2a2 2 0 0 0-2-2h-7a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h2"/></svg>`;
/* 标题栏显示不依赖 pywebviewready 的时机：主程序在窗口 loaded 后直接调用
   __ctShowTitlebar 显示；按钮点击时才现取桥接（桥接晚到也能用）。 */
let _tbWired = false;
function setupTitlebar() {
  $("#titlebar").classList.remove("hidden");
  if (_tbWired) return;
  _tbWired = true;
  const api = () => (window.pywebview && window.pywebview.api) || null;
  const maxBtn = $("#tbMax");
  const sync = (m) => { maxBtn.innerHTML = m ? RESTORE_SVG : MAX_SVG; maxBtn.title = m ? t("tbRestore") : t("tbMax"); };
  sync(false);
  $("#tbMin").addEventListener("click", () => { const a = api(); if (a) a.minimize(); });
  $("#tbClose").addEventListener("click", () => { ctRequestClose(); });
  const toggle = async () => { const a = api(); if (!a) return; const r = await a.toggle_maximize(); if (r) sync(!!r.maximized); };
  maxBtn.addEventListener("click", toggle);
  $("#titlebar").addEventListener("dblclick", (e) => { if (!e.target.closest(".tb-btn")) toggle(); });
}
window.__ctShowTitlebar = setupTitlebar;
window.addEventListener("pywebviewready", setupTitlebar);
/* 桥接注入时机不稳定：再加轮询兜底，就绪即显示标题栏（setupTitlebar 幂等） */
const _tbPoll = setInterval(() => {
  if (window.pywebview && window.pywebview.api) {
    setupTitlebar();
    applyTheme(document.documentElement.dataset.theme || "dark");  // 桥就绪后补推主题给边框层
    clearInterval(_tbPoll);
  }
}, 250);
setTimeout(() => clearInterval(_tbPoll), 12000);

/* ---------------- 侧栏与筛选 ---------------- */
function groupsOf() {
  const gs = [...new Set(taps.map(e => (e.group || "").trim()).filter(Boolean))];
  return gs.sort();
}

function renderGroups() {
  const box = $("#groupList");
  box.innerHTML = "";
  for (const g of groupsOf()) {
    const a = document.createElement("a");
    a.className = "nav-item" + (filter.type === "group" && filter.group === g ? " active" : "");
    a.innerHTML = `<span class="ic">#</span>${esc(g)}<span class="cnt">${taps.filter(e => e.group === g).length}</span>`;
    a.addEventListener("click", () => { filter = { type: "group", group: g }; syncNav(); renderTaps(); });
    box.appendChild(a);
  }
  const dl = $("#groupOptions");
  dl.innerHTML = groupsOf().map(g => `<option value="${esc(g)}">`).join("");
}

function syncNav() {
  document.querySelectorAll(".nav-item[data-filter]").forEach(a => {
    a.classList.toggle("active", filter.type === a.dataset.filter);
  });
  renderGroups();
}

document.querySelectorAll(".nav-item[data-filter]").forEach(a => {
  a.addEventListener("click", () => { filter = { type: a.dataset.filter, group: "" }; syncNav(); renderTaps(); });
});
$("#btnRefresh").addEventListener("click", async () => {
  refreshTaps(); refreshKernel();
  try { await api("/api/updates/check", { method: "POST", body: "{}" }); } catch (e) { /* 静默 */ }
  setTimeout(refreshUpdates, 2500);
});

/* ---------------- 官方更新（只提示） ---------------- */
let sbDoneVersion = "";
let sbLatest = "";
let sbLatestSize = 0;
function updDismissMap() { try { return JSON.parse(localStorage.getItem("ct-upd-dismiss") || "{}") || {}; } catch (e) { return {}; } }
function updX(kind, version) {
  const x = document.createElement("button");
  x.className = "upd-x";
  x.textContent = "×";
  x.title = t("updDismissTip");
  x.addEventListener("click", () => {
    const m = updDismissMap(); m[kind] = version;
    try { localStorage.setItem("ct-upd-dismiss", JSON.stringify(m)); } catch (e) { /* 忽略 */ }
    refreshUpdates();
  });
  return x;
}
async function refreshUpdates() {
  let u;
  try { u = await api("/api/updates"); } catch (e) { return; }
  const box = $("#updateBox");
  box.innerHTML = "";
  if (u.chromium.available && updDismissMap().chromium !== u.chromium.latest) {
    const d = document.createElement("div");
    const bad = !!u.chromium.known_bad;
    d.className = "update-item" + (bad ? " warn" : "");
    d.innerHTML = bad
      ? `<span class="grow">${esc(t("kernelBadAvail"))} <b>${esc(u.chromium.latest)}</b><br><span class="muted">${esc(t("kernelBadDesc"))}</span></span>`
      : `<span class="grow">${esc(t("kernelUpdateAvail"))} <b>${esc(u.chromium.latest)}</b><br><span class="muted">${esc(t("officialVer", { v: u.chromium.current }))}</span></span>`;
    const b = document.createElement("button");
    b.textContent = bad ? t("updateAnyway") : t("update");
    b.addEventListener("click", async () => {
      if (bad) {
        const ok = await showConfirm({
          title: t("kernelBadConfirmTitle"),
          body: t("kernelBadConfirmBody", { v: u.chromium.latest }),
        });
        if (!ok) return;
      }
      b.disabled = true;
      try {
        await api("/api/kernel/update", { method: "POST", body: "{}" });
        toast(t("kernelUpdateStarted"));
        if (!kernelTimer) kernelTimer = setInterval(refreshKernel, 800);
        refreshKernel();
      } catch (e) { toast(e.message, 4500); b.disabled = false; }
    });
    d.appendChild(b);
    d.appendChild(updX("chromium", u.chromium.latest));
    box.appendChild(d);
  }
  sbLatest = u.singbox.latest || "";
  sbLatestSize = u.singbox.size || 0;
  const sbState = u.singbox.state || { status: "idle" };
  if ((u.singbox.available && updDismissMap().singbox !== sbLatest) || sbState.status === "error") {
    const d = document.createElement("div");
    d.className = "update-item" + (sbState.status === "error" ? " err" : "");
    if (sbState.status === "error") {
      d.innerHTML = `<span class="grow">${esc(t("sbUpdateFailed"))}<br><span class="muted">${esc(sbState.error || "")}</span></span>`;
    } else if (sbState.status === "downloading" || sbState.status === "verifying") {
      d.innerHTML = `<span class="grow">${esc(t("sbUpdating", { v: u.singbox.latest }))}</span>`;
    } else {
      d.innerHTML = `<span class="grow">${esc(t("sbUpdateAvail"))} <b>${esc(u.singbox.latest)}</b><br><span class="muted">${esc(t("officialVer", { v: u.singbox.current }))}</span></span>`;
      const b = document.createElement("button");
      b.textContent = t("update");
      b.addEventListener("click", async () => {
        b.disabled = true;
        try { await api("/api/singbox/update", { method: "POST", body: "{}" }); refreshUpdates(); }
        catch (e) { toast(e.message, 4500); b.disabled = false; }
      });
      d.appendChild(b);
      d.appendChild(updX("singbox", sbLatest));
    }
    box.appendChild(d);
  }
  if (u.app && u.app.available && updDismissMap().app !== u.app.latest) {
    const d = document.createElement("div");
    d.className = "update-item";
    d.innerHTML = `<span class="grow">${esc(t("appUpdateAvail"))} <b>${esc(u.app.latest)}</b><br><span class="muted">${esc(t("officialVer", { v: u.app.current }))}</span></span>`;
    const b = document.createElement("button");
    b.textContent = t("downloadPage");
    b.addEventListener("click", async () => {
      try { await api("/api/updates/app/open", { method: "POST", body: "{}" }); }
      catch (e) { toast(e.message, 4500); }
    });
    d.appendChild(b);
    d.appendChild(updX("app", u.app.latest));
    box.appendChild(d);
  }
  if (sbState.status === "done" && sbDoneVersion !== sbState.version) {
    sbDoneVersion = sbState.version;
    toast(t("sbUpdatedToast", { v: sbState.version }));
  }
}

/* ---------------- 环境列表 ---------------- */
function fmtOpened(ts) {
  if (!ts) return t("neverOpened");
  const d = new Date(ts * 1000);
  const p = (n) => String(n).padStart(2, "0");
  const date = getLang() === "zh"
    ? `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日 ${p(d.getHours())}:${p(d.getMinutes())}`
    : `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  return t("openedAt", { date });
}

function shownTaps() {
  const q = $("#search").value.trim().toLowerCase();
  const numQ = /^#?\d+$/.test(q) ? parseInt(q.replace("#", ""), 10) : null;
  const hit = (e, s) => (numQ !== null && e.num === numQ) ||
    e.name.toLowerCase().includes(s) ||
    (e.group || "").toLowerCase().includes(s) ||
    (e.note || "").toLowerCase().includes(s) ||
    (e.tags || []).some(t => t.toLowerCase().includes(s));
  return taps.filter(e => {
    if (filter.type === "fav" && !e.favorite) return false;
    if (filter.type === "open" && !e.running) return false;
    if (filter.type === "group" && e.group !== filter.group) return false;
    if (q && !hit(e, q)) return false;
    return true;
  });
}

function updateOpenBtn(shown) {
  const btn = $("#btnOpenSel");
  btn.disabled = batchOpening || selected.size === 0;
  if (!batchOpening) btn.textContent = t("openSel") + (selected.size ? ` (${selected.size})` : "");
  const eb = $("#btnExport");
  eb.disabled = selected.size === 0;
  eb.textContent = t("exportBtn") + (selected.size ? ` (${selected.size})` : "");
  const db = $("#btnDeleteSel");
  db.disabled = selected.size === 0;
  db.textContent = t("deleteSel") + (selected.size ? ` (${selected.size})` : "");
  const ca = $("#checkAll");
  const list = shown || shownTaps();
  const n = list.filter(e => selected.has(e.id)).length;
  ca.checked = list.length > 0 && n === list.length;
  ca.indeterminate = n > 0 && n < list.length;
}

function exitChips(e) {
  let s = "";
  const x = e.exit;
  if (x) {
    if (x.ok) {
      const proto = (x.protocol || "").toUpperCase();
      s += `<span class="xchip ${x.encrypted ? "ok" : "warn"}" title="${esc(t("exitTip", { ip: x.ip || "", country: x.country || "", tz: x.timezone || "" }))}">${esc(proto)}${x.encrypted ? "" : " · " + t("plainTag")} · ${esc(x.ip || "")}</span>`;
    } else {
      s += `<span class="xchip bad" title="${esc(x.error || "")}">${t("probeFailed")}</span>`;
    }
  }
  if (e.warnings && e.warnings.length) {
    const names = e.warnings.map(w => (w.with || []).join(", ")).join("; ");
    s += `<span class="xchip warn" title="${esc(names)}">${t("sameExitTag")}</span>`;
  }
  if (e.running && e.cdp && e.cdp.port) {
    s += `<span class="xchip cdp" data-act="cdp" data-id="${e.id}" title="${esc(t("cdpChipTip"))}">CDP:${e.cdp.port}</span>`;
  }
  return s;
}

function renderTaps() {
  const list = $("#tapList");
  list.innerHTML = "";
  const shown = shownTaps();
  $("#emptyHint").classList.toggle("hidden", taps.length > 0);
  $(".table").classList.toggle("is-empty", taps.length === 0);
  $("#totalText").textContent = t("total", { n: shown.length });
  const running = taps.filter(e => e.running).length;
  const rt = $("#runText");
  if (running && sysRec && running > sysRec) {
    rt.textContent = t("overLimit", { n: running, m: sysRec });
    rt.className = "over";
  } else {
    rt.textContent = running ? t("runningN", { n: running }) : "";
    rt.className = "muted";
  }
  for (const id of [...selected]) if (!taps.some(e => e.id === id)) selected.delete(id);
  updateOpenBtn(shown);
  for (const e of shown) {
    const row = document.createElement("div");
    row.className = "tap";
    const tags = (e.tags || []).length
      ? e.tags.map(t => `<span class="chip">${esc(t)}</span>`).join("") : `<span class="cell plain">${t("noTags")}</span>`;
    row.innerHTML = `
      <span class="c-check"><input type="checkbox" class="tap-check" data-id="${e.id}" ${selected.has(e.id) ? "checked" : ""}></span>
      <div class="who">
        <span class="star ${e.favorite ? "on" : ""}" data-act="fav" data-id="${e.id}" title="${t("fav")}">${e.favorite ? "★" : "☆"}</span>
        <div>
          <div class="name"><span class="numtag">#${e.num || ""}</span>${esc(e.name)}</div>
          <div class="sub"><span class="dot ${e.running ? "on" : ""}"></span>${e.running ? t("runningDot") : ""}${fmtOpened(e.last_opened)} · ${esc(e.platform)}/${esc(e.language)}</div>
        </div>
      </div>
      <span>${e.running
        ? `<button class="btn-start stop" data-act="stop" data-id="${e.id}">${WIN_ICON}${t("stop")}</button>`
        : e.persona_status === "checking"
          ? `<button class="btn-start checking" disabled>${t(e.persona && e.persona.source === "legacy" ? "loadingEnv" : "creating")}</button>`
          : `<button class="btn-start" data-act="start" data-id="${e.id}">${WIN_ICON}${t("start")}</button>`}</span>
      <span class="cell ${e.group ? "" : "plain"}">${e.group ? esc(e.group) : t("noGroup")}</span>
      <span class="cell pcell ${e.proxy_masked ? "" : "plain"}"><span class="pmask">${e.proxy_masked ? esc(e.proxy_masked) : t("noProxy")}</span>${exitChips(e) ? `<span class="pchips">${exitChips(e)}</span>` : ""}</span>
      <span>${tags}</span>
      <span class="cell ${e.note ? "" : "plain"}">${e.note ? esc(e.note) : t("noNote")}</span>
      <span class="ops">
        <button data-act="edit" data-id="${e.id}" title="${t("edit")}">${EDIT_ICON}</button>
        <button data-act="del" data-id="${e.id}" class="danger" title="${t("del")}">${DEL_ICON}</button>
      </span>`;
    list.appendChild(row);
  }
  renderGroups();
}

async function refreshTaps() {
  taps = await api("/api/taps");
  renderTaps();
}

$("#search").addEventListener("input", renderTaps);

$("#tapList").addEventListener("change", (ev) => {
  const cb = ev.target.closest(".tap-check");
  if (!cb) return;
  if (cb.checked) selected.add(cb.dataset.id); else selected.delete(cb.dataset.id);
  updateOpenBtn();
});

$("#checkAll").addEventListener("change", () => {
  const shown = shownTaps();
  if ($("#checkAll").checked) shown.forEach(e => selected.add(e.id));
  else shown.forEach(e => selected.delete(e.id));
  renderTaps();
});

$("#btnOpenSel").addEventListener("click", async () => {
  if (batchOpening) return;
  const allSel = taps.filter(e => selected.has(e.id) && !e.running);
  const ids = allSel.filter(e => e.persona_status !== "checking").map(e => e.id);
  if (!ids.length) { toast(allSel.length ? t(allSel.some(e => e.persona && e.persona.source === "legacy") ? "loadingEnv" : "creating") : t("openAllRunning")); return; }
  batchOpening = true; updateOpenBtn();
  const btn = $("#btnOpenSel");
  /* 先逐个拨测：不通的汇总成一个弹框，用户选全部打开或只开正常的 */
  const good = [], bad = [];
  let pn = 0;
  for (const id of ids) {
    pn++;
    btn.textContent = t("probingN", { a: pn, b: ids.length });
    let tap = null;
    try { tap = await api(`/api/taps/${id}`); } catch (e) { /* 取不到详情按无代理处理 */ }
    const link = tap ? (tap.proxy_link || "").trim() : "";
    if (!link) { good.push(id); continue; }
    let r;
    try { r = await runProxyTest(link); }
    catch (e) { r = { success: false, error: e.message }; }
    if (r.success) good.push(id);
    else bad.push({ id: id, name: tap.name || id, err: r.error || t("unknownErr") });
  }
  let toStart = good;
  if (bad.length) {
    const lines = bad.slice(0, 6).map(x => "「" + x.name + "」" + x.err).join("\n")
      + (bad.length > 6 ? "\n…" : "");
    const all = await showConfirm({
      title: t("batchProbeTitle"),
      body: t("batchProbeBody", { n: bad.length, lines: lines }),
      okText: t("openAnywayAll"),
      cancelText: good.length ? t("openGoodOnly") : t("cancel"),
    });
    toStart = all ? ids : good;
  }
  let done = 0, failed = 0;
  for (const id of toStart) {
    done++;
    btn.textContent = t("openingN", { a: done, b: toStart.length });
    try { await api(`/api/taps/${id}/start`, { method: "POST", body: "{}" }); }
    catch { failed++; }
    if (done < toStart.length) await new Promise(r => setTimeout(r, 600));
  }
  batchOpening = false;
  selected.clear();
  await refreshTaps();
  const parts = [t("openDone", { n: toStart.length - failed })];
  if (failed) parts.push(t("openFailed", { n: failed }));
  toast(parts.join(getLang() === "zh" ? "，" : ", "));
});

/* ---------------- 批量删除 ---------------- */
$("#btnDeleteSel").addEventListener("click", async () => {
  if (!selected.size) return;
  const names = taps.filter(e => selected.has(e.id)).map(e => e.name);
  const ok = await showConfirm({
    title: t("deleteSelTitle"),
    body: t("deleteSelBody", {
      n: names.length,
      names: names.slice(0, 6).join("、") + (names.length > 6 ? "…" : ""),
    }),
  });
  if (!ok) return;
  try {
    const r = await api("/api/taps/delete", {
      method: "POST",
      body: JSON.stringify({ ids: [...selected] }),
    });
    selected.clear();
    toast(t("deletedN", { n: (r.deleted || []).length }));
    refreshTaps();
  } catch (e) { toast(e.message, 4500); }
});

/* ---------------- 导入 / 导出（.cttap，兼容旧 .ctenv） ---------------- */
$("#btnExport").addEventListener("click", () => {
  if (selected.size) $("#exportModal").classList.remove("hidden");
});
$("#btnExportCancel").addEventListener("click", () => $("#exportModal").classList.add("hidden"));
$("#exportModal").addEventListener("click", (ev) => { if (ev.target === $("#exportModal")) $("#exportModal").classList.add("hidden"); });

async function doExport(mode) {
  $("#exportModal").classList.add("hidden");
  // 软件窗口里先弹系统保存框自选路径；浏览器模式沿用下载到默认位置
  let savePath = "";
  const bridge = window.pywebview && window.pywebview.api;
  if (bridge && typeof bridge.pick_save_path === "function") {
    const chosen = taps.filter(e => selected.has(e.id));
    let defName;
    if (chosen.length === 1) {
      defName = chosen[0].name.replace(/[\\/:*?"<>|\s]+/g, "-") + ".cttap";
    } else {
      const d = new Date();
      const p = (n) => String(n).padStart(2, "0");
      defName = `cilantrotab-taps-${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}.cttap`;
    }
    try { savePath = await bridge.pick_save_path(defName); } catch (e) { savePath = ""; }
    if (!savePath) return; // 用户取消保存框：不导出
  }
  toast(t("exporting"), 6000);
  try {
    const r = await api("/api/taps/export", {
      method: "POST",
      body: JSON.stringify({ ids: [...selected], mode, path: savePath || undefined }),
    });
    if (!savePath) {
      const a = document.createElement("a");
      a.href = "/api/exports/" + encodeURIComponent(r.filename);
      a.download = r.filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
    }
    toast(t("exportDone", { name: r.filename }), 5000);
  } catch (e) { toast(e.message, 5000); }
}
$("#btnExportConfig").addEventListener("click", () => doExport("config"));
$("#btnExportFull").addEventListener("click", () => doExport("full"));

$("#tapImportFile").addEventListener("change", async (ev) => {
  const file = ev.target.files[0];
  ev.target.value = "";
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  toast(t("importingTap"), 6000);
  try {
    const res = await fetch("/api/taps/import", { method: "POST", body: fd });
    const data = await res.json();
    if (!data.ok) throw new Error(data.error);
    toast(t("importTapDone", { n: data.data.created.length }));
    await refreshTaps();
  } catch (e) { toast(t("importFailedTap", { e: e.message }), 5000); }
});

$("#tapList").addEventListener("click", async (ev) => {
  const el = ev.target.closest("[data-act]");
  if (!el) return;
  const id = el.dataset.id, act = el.dataset.act;
  try {
    if (act === "stop") {
      el.disabled = true;
      await api(`/api/taps/${id}/stop`, { method: "POST", body: "{}" });
      await refreshTaps();
    } else if (act === "start") {
      el.disabled = true;
      el.innerHTML = t("probing");
      const tap = await api(`/api/taps/${id}`);
      if (await probeGate(tap)) {
        await api(`/api/taps/${id}/start`, { method: "POST", body: "{}" });
      }
      await refreshTaps();
    } else if (act === "cdp") {
      const e = taps.find(x => x.id === id);
      const addr = e && e.cdp ? (e.cdp.ws || e.cdp.http || "") : "";
      if (addr) {
        try { await navigator.clipboard.writeText(addr); toast(t("cdpCopied")); }
        catch (err) { toast(addr, 6000); }
      }
    } else if (act === "fav") {
      const e = taps.find(x => x.id === id);
      if (e) { await api(`/api/taps/${id}`, { method: "PUT", body: JSON.stringify({ favorite: !e.favorite }) }); await refreshTaps(); }
    } else if (act === "edit") {
      openEditor(await api(`/api/taps/${id}`));
    } else if (act === "del") {
      const e = taps.find(x => x.id === id);
      if (await showConfirm({ title: t("delTapTitle"), body: t("delTapBody", { name: e ? e.name : id, id }), okText: t("del") })) {
        await api(`/api/taps/${id}`, { method: "DELETE" });
        await refreshTaps();
      }
    }
  } catch (e) { toast(e.message, 4500); }
});

/* ---------------- 自绘下拉（语言 / 时区） ----------------
   替代原生 datalist：面板跟随软件主题、单行「代码 · 名称」、打开时先
   清空输入显示全量、打字过滤、键盘可达；没选中关掉时恢复原值。
   选项数据仍取自页面里的 datalist（只作数据源，不再绑定给输入框）。 */
const _dd = { input: null, all: [], items: [], sel: 0, orig: "" };
function _ddOptions(listId) {
  const dl = document.getElementById(listId);
  const out = [];
  if (!dl) return out;
  const opts = dl.querySelectorAll("option");
  for (let i = 0; i < opts.length; i++) {
    const v = opts[i].value || "";
    let name = (opts[i].textContent || "").trim();
    const tail = " (" + v + ")";
    if (name.slice(name.length - tail.length) === tail) name = name.slice(0, name.length - tail.length).trim();
    if (v) out.push({ v: v, name: name });
  }
  return out;
}
function _ddClose(restore) {
  $("#ddPanel").classList.add("hidden");
  if (_dd.input && restore) _dd.input.value = _dd.orig;
  _dd.input = null;
}
function _ddRender() {
  const p = $("#ddPanel");
  const f = (_dd.input ? _dd.input.value : "").trim().toLowerCase();
  _dd.items = _dd.all.filter(o => !f || o.v.toLowerCase().indexOf(f) >= 0 || o.name.toLowerCase().indexOf(f) >= 0);
  if (_dd.sel >= _dd.items.length) _dd.sel = Math.max(0, _dd.items.length - 1);
  if (!_dd.items.length) { p.innerHTML = '<div class="dd-empty">—</div>'; return; }
  p.innerHTML = _dd.items.map((o, i) =>
    `<div class="dd-item${i === _dd.sel ? " sel" : ""}" data-i="${i}"><span class="dd-code">${esc(o.v)}</span>${o.name ? `<span class="dd-name">${esc(o.name)}</span>` : ""}</div>`).join("");
  const sel = p.querySelector(".dd-item.sel");
  if (sel) sel.scrollIntoView({ block: "nearest" });
}
function _ddPlace() {
  const p = $("#ddPanel");
  const anchor = _dd.input.closest(".inline") || _dd.input;
  const r = anchor.getBoundingClientRect();
  p.style.left = r.left + "px";
  p.style.top = (r.bottom + 4) + "px";
  p.style.width = Math.max(250, r.width) + "px";
}
function _ddOpen(input, listId) {
  if (_dd.input === input && !$("#ddPanel").classList.contains("hidden")) { _ddClose(true); return; }
  _dd.all = _ddOptions(listId);
  _dd.input = input;
  _dd.orig = input.value;
  _dd.sel = 0;
  input.value = "";
  $("#ddPanel").classList.remove("hidden");
  _ddPlace();
  _ddRender();
}
function _ddPick(i) {
  const o = _dd.items[i];
  if (!o || !_dd.input) return;
  _dd.input.value = o.v;
  _ddClose(false);
}
function attachCombo(inputId, btnId, listId) {
  const input = document.getElementById(inputId);
  const btn = document.getElementById(btnId);
  if (!input) return;
  input.addEventListener("click", () => { if (!input.disabled) _ddOpen(input, listId); });
  if (btn) btn.addEventListener("click", (e) => { e.preventDefault(); if (!input.disabled) { _ddOpen(input, listId); input.focus(); } });
  input.addEventListener("input", () => { if (_dd.input === input) _ddRender(); });
  input.addEventListener("keydown", (e) => {
    if (_dd.input !== input) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      _dd.sel = Math.min(_dd.items.length - 1, Math.max(0, _dd.sel + (e.key === "ArrowDown" ? 1 : -1)));
      _ddRender();
    } else if (e.key === "Enter") {
      if (_dd.items.length) { e.preventDefault(); _ddPick(_dd.sel); }
    } else if (e.key === "Escape") {
      _ddClose(true);
    }
  });
}
$("#ddPanel").addEventListener("mousedown", (e) => {
  const it = e.target.closest(".dd-item");
  if (it) { e.preventDefault(); _ddPick(parseInt(it.dataset.i, 10)); }
});
document.addEventListener("mousedown", (e) => {
  if (!_dd.input) return;
  if (e.target === _dd.input || e.target.closest("#ddPanel") || e.target.closest(".dd-btn")) return;
  _ddClose(true);
});
attachCombo("f_language", "dd_lang", "lang_options");
attachCombo("f_timezone", "dd_tz", "tz_options");
const _editorCard = $("#tapForm") ? $("#tapForm").closest(".modal-card") : null;
if (_editorCard) _editorCard.addEventListener("scroll", () => { if (_dd.input) _ddClose(true); });

/* ---------------- 编辑器 ---------------- */
let _editSnapshot = null;   // 编辑模式打开时的字段快照（JSON 串），保存时比对有没有改动
function openEditor(tap) {
  $("#modalTitle").textContent = tap ? t("modalEdit", { id: tap.id }) : t("modalCreate");
  $("#f_id").value = tap ? tap.id : "";
  $("#f_name").value = tap ? tap.name : "";
  $("#f_group").value = tap ? (tap.group || "") : "";
  $("#f_tags").value = tap ? (tap.tags || []).join(", ") : "";
  $("#f_note").value = tap ? (tap.note || "") : "";
  $("#f_seed").value = tap ? tap.seed : "";
  $("#f_platform").value = tap ? tap.platform : "windows";
  $("#f_platform_version").value = tap ? (tap.platform_version || "") : "";
  $("#f_brand").value = tap ? tap.brand : "Chrome";
  $("#f_language").value = tap ? (tap.language || "en-US") : "en-US";
  $("#f_timezone").value = tap ? (tap.timezone || "America/New_York") : "America/New_York";
  $("#f_dpr").value = tap ? String(tap.dpr) : "1";
  $("#f_window").value = tap ? tap.window : "maximized";
  $("#f_proxy").value = tap ? (tap.proxy_link || "") : "";
  $("#f_extra").value = tap ? (tap.extra_flags || "") : "";
  $("#f_noise_webgl").checked = tap ? tap.noise_webgl !== false : true;
  $("#f_noise_canvas").checked = tap ? tap.noise_canvas !== false : true;
  $("#f_noise_audio").checked = tap ? tap.noise_audio !== false : true;
  $("#f_noise_clientrects").checked = tap ? tap.noise_clientrects !== false : true;
  $("#f_noise_font").checked = tap ? tap.noise_font !== false : true;
  $("#f_disable_webgpu").checked = tap ? !!tap.disable_webgpu : false;
  const cores = tap ? (tap.cpu_cores || 0) : 0;
  segSet("seg_cpu", cores > 0 ? "custom" : "auto");
  $("#f_cpu_cores").value = cores > 0 ? String(cores) : "8";
  $("#f_cpu_cores").classList.toggle("hidden", cores <= 0);
  segSet("seg_gpu", tap && tap.gpu_accel === "on" ? "on" : "default");
  $("#f_dnt_sw").checked = !!(tap && tap.dnt === "on");
  segSet("seg_webrtc", tap ? (tap.webrtc_policy || "default") : "default");
  $("#f_cdp_sw").checked = !!(tap && tap.cdp_enabled);
  const cdpInfo = $("#f_cdp_info");
  if (tap && tap.running && tap.cdp && (tap.cdp.ws || tap.cdp.http)) {
    cdpInfo.textContent = t("cdpAddr", { ws: tap.cdp.ws || tap.cdp.http });
    cdpInfo.classList.remove("hidden");
  } else {
    cdpInfo.classList.add("hidden");
  }
  setFollow("lang", !!(tap && tap.lang_follow));
  setFollow("tz", !!(tap && tap.tz_follow));
  $("#canvasWarn").classList.toggle("hidden", $("#f_noise_canvas").checked);
  $("#proxyCheckMsg").textContent = "";
  const xi = $("#exitInfo");
  if (tap && tap.exit) {
    const x = tap.exit;
    xi.textContent = x.ok
      ? t("exitLine", { proto: (x.protocol || "").toUpperCase(), enc: x.encrypted ? t("encTag") : t("plainTag"), ip: x.ip || "", country: x.country || "", tz: x.timezone || "" })
      : t("exitFailLine", { e: x.error || "" });
  } else xi.textContent = "";
  _editSnapshot = tap ? JSON.stringify(collectPayload()) : null;
  $("#modal").classList.remove("hidden");
}

$("#btnNew").addEventListener("click", () => openEditor(null));
$("#btnCancel").addEventListener("click", () => $("#modal").classList.add("hidden"));
$("#modal").addEventListener("click", (ev) => { if (ev.target === $("#modal")) $("#modal").classList.add("hidden"); });
$("#btnSeed").addEventListener("click", () => {
  $("#f_seed").value = Math.floor(10000000 + Math.random() * 89999999);
});
function segSet(id, v) {
  const el = document.getElementById(id);
  if (!el) return;
  el.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.v === String(v)));
}
function segVal(id) {
  const el = document.getElementById(id);
  const b = el ? el.querySelector("button.on") : null;
  return b ? b.dataset.v : "";
}
document.querySelectorAll(".seg").forEach((seg) => {
  seg.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    segSet(seg.id, b.dataset.v);
    if (seg.id === "seg_cpu") $("#f_cpu_cores").classList.toggle("hidden", b.dataset.v !== "custom");
  });
});
function setFollow(which, on) {
  const btn = document.getElementById(which === "lang" ? "f_lang_follow" : "f_tz_follow");
  const sel = document.getElementById(which === "lang" ? "f_language" : "f_timezone");
  if (btn) btn.classList.toggle("on", !!on);
  if (sel) sel.disabled = !!on;
}
function followOn(which) {
  const btn = document.getElementById(which === "lang" ? "f_lang_follow" : "f_tz_follow");
  return !!(btn && btn.classList.contains("on"));
}
[["f_lang_follow", "lang"], ["f_tz_follow", "tz"]].forEach(([id, which]) => {
  const btn = document.getElementById(id);
  if (!btn) return;
  btn.addEventListener("click", (e) => {
    e.preventDefault();
    setFollow(which, !followOn(which));
  });
});
$("#f_noise_canvas").addEventListener("change", () => {
  $("#canvasWarn").classList.toggle("hidden", $("#f_noise_canvas").checked);
});
$("#advToggle").addEventListener("click", () => {
  $("#advBody").classList.toggle("hidden");
});

/* ---------------- 代理真实拨测 ---------------- */
/* 打开前拨测门：无代理直接放行；拨测通过放行；不通弹框问用户，
   确定才打开。返回 true = 打开，false = 放弃。 */
async function probeGate(tap) {
  const link = (tap.proxy_link || "").trim();
  if (!link) return true;
  let r;
  try { r = await runProxyTest(link); }
  catch (e) { r = { success: false, error: e.message }; }
  if (r.success) return true;
  return showConfirm({
    title: t("probeTitle"),
    body: t("probeBody", {
      name: tap.name || tap.id,
      proto: (r.type || "").toUpperCase(),
      server: r.server ? (r.server + (r.server_port ? ":" + r.server_port : "")) : "",
      err: r.error || t("unknownErr"),
    }),
    okText: t("ok"),
  });
}

async function runProxyTest(link) {
  return api("/api/proxy/test", { method: "POST", body: JSON.stringify({ link }) });
}
const testLine = (r) => r.success
  ? t("proxyOk", { ip: r.ip, country: r.country, region: r.region })
  : t("proxyFail", { e: r.error || t("unknownErr") });

$("#btnCheckProxy").addEventListener("click", async () => {
  const link = $("#f_proxy").value.trim();
  const msg = $("#proxyCheckMsg");
  if (!link) { msg.textContent = t("proxyEmpty"); msg.style.color = ""; msg.title = ""; return; }
  const btn = $("#btnCheckProxy");
  btn.disabled = true;
  msg.textContent = t("proxyTesting");
  msg.style.color = "var(--muted)";
  try {
    const r = await runProxyTest(link);
    msg.textContent = testLine(r);
    msg.title = r.success ? "" : (r.error || "");
    msg.style.color = r.success ? "#35c374" : "#ff9d97";
  } catch (e) {
    msg.textContent = t("proxyFail", { e: e.message });
    msg.style.color = "#ff9d97";
  } finally {
    btn.disabled = false;
  }
});

function collectPayload() {
  return {
    name: $("#f_name").value.trim(),
    group: $("#f_group").value.trim(),
    tags: $("#f_tags").value,
    note: $("#f_note").value.trim(),
    seed: $("#f_seed").value ? Number($("#f_seed").value) : 0,
    platform: $("#f_platform").value,
    platform_version: $("#f_platform_version").value.trim(),
    brand: $("#f_brand").value,
    language: $("#f_language").value.trim() || "en-US",
    timezone: $("#f_timezone").value.trim() || "America/New_York",
    dpr: Number($("#f_dpr").value),
    window: $("#f_window").value.trim() || "maximized",
    proxy_link: $("#f_proxy").value.trim(),
    extra_flags: $("#f_extra").value.trim(),
    noise_webgl: $("#f_noise_webgl").checked,
    noise_canvas: $("#f_noise_canvas").checked,
    noise_audio: $("#f_noise_audio").checked,
    noise_clientrects: $("#f_noise_clientrects").checked,
    noise_font: $("#f_noise_font").checked,
    disable_webgpu: $("#f_disable_webgpu").checked,
    cpu_cores: segVal("seg_cpu") === "custom" ? Number($("#f_cpu_cores").value) : 0,
    gpu_accel: segVal("seg_gpu"),
    dnt: $("#f_dnt_sw").checked ? "on" : "off",
    webrtc_policy: segVal("seg_webrtc"),
    cdp_enabled: $("#f_cdp_sw").checked,
    lang_follow: followOn("lang"),
    tz_follow: followOn("tz"),
  };
}

$("#tapForm").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const id = $("#f_id").value;
  const payload = collectPayload();
  // 名称必填：新建、编辑都拦，单按钮提示后定位到名称框
  if (!payload.name) {
    await showConfirm({ title: t("nameReqTitle"), body: t("nameReqBody"), okText: t("ok"), hideCancel: true });
    $("#f_name").focus();
    return;
  }
  const isEdit = !!id;
  // 编辑但一个字段都没改：不弹框、不发请求，直接关窗
  if (isEdit && JSON.stringify(payload) === _editSnapshot) {
    $("#modal").classList.add("hidden");
    return;
  }
  // 填了代理：保存前先真拨测一次
  if (payload.proxy_link) {
    const msg = $("#proxyCheckMsg");
    const submitBtn = $("#tapForm button[type=submit]");
    submitBtn.disabled = true;
    msg.textContent = t("savingTest");
    msg.style.color = "var(--muted)";
    let r;
    try {
      r = await runProxyTest(payload.proxy_link);
    } catch (e) {
      r = { success: false, error: e.message };
    }
    submitBtn.disabled = false;
    msg.textContent = testLine(r);
    msg.style.color = r.success ? "#35c374" : "#ff9d97";
    if (isEdit) {
      // 编辑：与「有更改」确认合并成一个弹框，附带检测结果一行
      const go = await showConfirm({
        title: t("saveTapTitle"),
        body: t("saveChangedBody") + "\n" + (r.success
          ? t("probeLineOk", { line: testLine(r) })
          : t("probeLineFail", { e: r.error || t("unknownErr") })),
        okText: t("save"),
      });
      if (!go) return;
    } else if (!r.success) {
      // 新建：测通不打扰；不通属于错误情况，弹框确认是否仍然保存
      const go = await showConfirm({
        title: t("saveTapTitle"),
        body: t("saveTapFailBody", { e: r.error || t("unknownErr") }),
        okText: t("save"),
      });
      if (!go) return;
    }
  } else if (isEdit) {
    const go = await showConfirm({
      title: t("saveTapTitle"),
      body: t("saveChangedBody"),
      okText: t("save"),
    });
    if (!go) return;
  }
  try {
    const saved = id
      ? await api(`/api/taps/${id}`, { method: "PUT", body: JSON.stringify(payload) })
      : await api("/api/taps", { method: "POST", body: JSON.stringify(payload) });
    $("#modal").classList.add("hidden");
    toast(id ? t("savedToast") : t("createdToast"));
    if (saved && saved.warnings && saved.warnings.length) {
      const w = saved.warnings[0];
      const key = w.type === "same_link" ? "warnSameLink" : (w.type === "direct_shared" ? "warnDirect" : "warnSameExit");
      setTimeout(() => toast(t(key, { names: (w.with || []).join(", ") }), 5000), 700);
    }
    if (saved && saved.follow) {
      const f = saved.follow;
      if (f.failed) {
        setTimeout(() => toast(t("followFailed", { e: f.error || "" })), 350);
      } else if (f.applied && Object.keys(f.applied).length) {
        const parts = [];
        if (f.applied.timezone) parts.push(t("followTzPart", { v: f.applied.timezone }));
        if (f.applied.language) parts.push(t("followLangPart", { v: f.applied.language }));
        if (parts.length) setTimeout(() => toast(t("followApplied", { parts: parts.join("、") })), 350);
      }
    }
    await refreshTaps();
  } catch (e) { toast(e.message, 4500); }
});

/* ---------------- 系统检测 ---------------- */
async function refreshSystem() {
  try {
    const s = await api("/api/system");
    sysRec = s.recommended || 0;
    renderTaps();
  } catch (e) { /* 静默 */ }
}

/* ---------------- 本地 API 令牌（Agent 接入） ---------------- */
let apiTokenFull = "";
async function refreshApiToken() {
  try {
    const s = await api("/api/api-token");
    $("#apiTokenRow").textContent = s.enabled ? t("apiOn", { hint: s.token_hint || "" }) : t("apiOff");
    $("#apiSwitch").checked = !!s.enabled;
    $("#btnApiRegen").disabled = !s.enabled;
    $("#btnApiCopy").disabled = !s.enabled;
  } catch (e) { /* 旧版服务无此接口时静默 */ }
}
async function apiTokenAction(action) {
  try {
    const s = await api("/api/api-token", { method: "POST", body: JSON.stringify({ action }) });
    if (s.token) { apiTokenFull = s.token; }
    if (action !== "disable") toast(t("apiTokenShown"), 5000);
    refreshApiToken();
  } catch (e) { toast(e.message, 4500); refreshApiToken(); }
}
$("#apiSwitch").addEventListener("change", () => {
  apiTokenAction($("#apiSwitch").checked ? "enable" : "disable");
});
$("#btnApiRegen").addEventListener("click", () => apiTokenAction("regen"));
$("#btnApiCopy").addEventListener("click", async () => {
  let tok = apiTokenFull;
  if (!tok) {
    try {
      const s = await api("/api/api-token", { method: "POST", body: JSON.stringify({ action: "reveal" }) });
      tok = s.token || ""; apiTokenFull = tok;
    } catch (e) { /* 取不到则走无令牌提示 */ }
  }
  if (!tok) { toast(t("apiNoToken")); return; }
  try { await navigator.clipboard.writeText(tok); toast(t("apiCopied")); }
  catch (e) { toast(tok, 6000); }
});
$("#apiDocsLink").addEventListener("click", async () => {
  const url = location.origin + (getLang() === "en" ? "/apidocs.en.html" : "/apidocs.html");
  const bridge = window.pywebview && window.pywebview.api;
  if (bridge && bridge.open_local_page) {
    const ok = await bridge.open_local_page(url);
    if (ok) return;
  }
  window.open(url, "_blank");
});

/* ---------------- 关闭确认（点关闭永远先弹窗） ---------------- */
let _closing = false;
async function ctRequestClose() {
  if (_closing) return;
  _closing = true;
  try {
    let running = [];
    try {
      const all = await api("/api/taps");
      running = all.filter(e => e.running);
    } catch (e) { running = taps.filter(e => e.running); }
    let ok;
    if (running.length) {
      const list = running.map(e => "· #" + (e.num || "?") + " " + e.name).join("\n");
      ok = await showConfirm({ title: t("quitTitle"), body: t("quitRunBody", { n: running.length, list: list }), okText: t("quitOk"), danger: true });
    } else {
      ok = await showConfirm({ title: t("quitTitle"), body: t("quitNoneBody"), okText: t("quitOk"), danger: true });
    }
    if (!ok) return;
    const a = (window.pywebview && window.pywebview.api) || null;
    if (a && a.quit_app) { a.quit_app(); return; }
    if (a && a.close) { a.close(); return; }
    window.close();
  } finally { _closing = false; }
}
window.ctRequestClose = ctRequestClose;

/* ---------------- 启动 ---------------- */
refreshKernel();
refreshApiToken();
refreshSingbox();
refreshTaps();
refreshUpdates();
refreshSystem();
setInterval(refreshTaps, 5000);
setInterval(refreshUpdates, 30000);
setInterval(refreshSystem, 30000);
