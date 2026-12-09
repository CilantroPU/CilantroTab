//! 内核清单与状态（读取侧）：生效清单解析、chrome exe 定位、状态机初值、
//! 当前 sing-box 版本判定。与现版 kernel.py 的 load_manifest /
//! platform_entry / all_sources / chrome_exe / KernelManager.status 及
//! updates.current_singbox_version 对齐；下载管线属下一阶段。

use crate::paths;
use crate::util::{py_int_or0, read_json, str_or, truthy};
use serde_json::{json, Map, Value};

pub const BUNDLED_SINGBOX_VERSION: &str = "1.14.4";

pub fn load_builtin_manifest() -> Value {
    read_json(&paths::resource_dir().join("kernel.json")).unwrap_or(json!({}))
}

/// 当前平台的内核条目：清单带 platforms 时取分平台条目（补 version），
/// 否则顶层即条目。
pub fn platform_entry(manifest: &Value) -> Value {
    let key = paths::platform_key();
    if let Some(entry) = manifest
        .get("platforms")
        .and_then(|p| p.get(key))
        .filter(|e| e.is_object() && truthy(e.get("file").unwrap_or(&Value::Null)))
    {
        let mut merged = entry.as_object().unwrap().clone();
        if !merged.contains_key("version") {
            if let Some(v) = manifest.get("version") {
                merged.insert("version".into(), v.clone());
            }
        }
        return Value::Object(merged);
    }
    manifest.clone()
}

/// 当前生效清单：数据目录有合法 kernel-remote.json 用它，否则内置清单。
pub fn active_manifest() -> Value {
    let f = paths::app_home().join("kernel-remote.json");
    if f.is_file() {
        if let Some(m @ Value::Object(_)) = read_json(&f) {
            let has_platforms = truthy(m.get("platforms").unwrap_or(&Value::Null));
            let flat_ok = ["file", "size", "sha256"]
                .iter()
                .all(|k| truthy(m.get(k).unwrap_or(&Value::Null)));
            if truthy(m.get("version").unwrap_or(&Value::Null))
                && truthy(m.get("sources").unwrap_or(&Value::Null))
                && (has_platforms || flat_ok)
            {
                return m;
            }
        }
    }
    load_builtin_manifest()
}

/// 全部下载源：清单 sources + 数据目录 mirrors.json 追加的自定义源。
pub fn all_sources(manifest: &Value) -> Vec<Value> {
    let mut sources: Vec<Value> = manifest
        .get("sources")
        .and_then(|s| s.as_array())
        .cloned()
        .unwrap_or_default();
    if let Some(Value::Array(extra)) = read_json(&paths::mirrors_file()) {
        for item in &extra {
            if let Some(o) = item.as_object() {
                if truthy(o.get("url").unwrap_or(&Value::Null)) {
                    let name = {
                        let n = str_or(o.get("name").unwrap_or(&Value::Null), "");
                        if n.is_empty() {
                            "自定义镜像".to_string()
                        } else {
                            n
                        }
                    };
                    sources.push(json!({
                        "name": name,
                        "url": o.get("url").cloned().unwrap_or(Value::Null),
                    }));
                }
            }
        }
    }
    sources
}

fn find_exe_recursive(dir: &std::path::Path, exe_name: &str) -> Option<std::path::PathBuf> {
    let mut stack = vec![dir.to_path_buf()];
    while let Some(d) = stack.pop() {
        let rd = match std::fs::read_dir(&d) {
            Ok(r) => r,
            Err(_) => continue,
        };
        for entry in rd.flatten() {
            let p = entry.path();
            if p.is_dir() {
                stack.push(p);
            } else if entry.file_name().to_string_lossy() == exe_name {
                return Some(p);
            }
        }
    }
    None
}

/// 定位已安装内核 exe：先读 kernels/<版本>/.installed 标记，失效再递归找。
pub fn chrome_exe(manifest: &Value) -> Option<std::path::PathBuf> {
    let version = manifest.get("version").and_then(|v| v.as_str()).unwrap_or("");
    let d = paths::kernels_dir().join(version);
    let marker = d.join(".installed");
    if marker.is_file() {
        if let Ok(text) = std::fs::read_to_string(&marker) {
            let exe = std::path::PathBuf::from(text.trim());
            if exe.is_file() {
                return Some(exe);
            }
        }
    }
    if d.is_dir() {
        let entry = platform_entry(manifest);
        let exe_name = entry
            .get("exe_name")
            .and_then(|v| v.as_str())
            .unwrap_or("chrome.exe");
        return find_exe_recursive(&d, exe_name);
    }
    None
}

/// 用内置清单定位 exe（量测/体检/抓 Cookie 用——现版这些路径调用
/// kernel.chrome_exe() 时默认参数即内置清单，与启动器用生效清单不同，照录）。
pub fn chrome_exe_builtin() -> Option<std::path::PathBuf> {
    let m = load_builtin_manifest();
    chrome_exe(&m)
}

// ------------------------------------------------------------ 下载/安装管理
use std::sync::{Arc, Mutex, RwLock};

pub struct KernelMgr {
    pub builtin: Value,
    pub manifest: RwLock<Value>,
    state: Arc<Mutex<Map<String, Value>>>,
    thread_alive: std::sync::atomic::AtomicBool,
}

static MGR: std::sync::OnceLock<Arc<KernelMgr>> = std::sync::OnceLock::new();

pub fn manager() -> Arc<KernelMgr> {
    MGR.get_or_init(|| {
        let builtin = load_builtin_manifest();
        let manifest = active_manifest();
        let total = py_int_or0(
            platform_entry(&manifest)
                .get("size")
                .unwrap_or(&Value::Null),
        );
        let mut st = Map::new();
        st.insert("status".into(), json!("idle"));
        st.insert("source".into(), json!(""));
        st.insert("received".into(), json!(0));
        st.insert("total".into(), json!(total));
        st.insert("error".into(), json!(""));
        st.insert("speed".into(), json!(0));
        st.insert("note".into(), json!(""));
        Arc::new(KernelMgr {
            builtin,
            manifest: RwLock::new(manifest),
            state: Arc::new(Mutex::new(st)),
            thread_alive: std::sync::atomic::AtomicBool::new(false),
        })
    })
    .clone()
}

impl KernelMgr {
    pub fn active(&self) -> Value {
        self.manifest.read().unwrap().clone()
    }

    fn set_state(&self, patch: &[(&str, Value)]) {
        let mut st = self.state.lock().unwrap();
        for (k, v) in patch {
            st.insert(k.to_string(), v.clone());
        }
    }

    /// 状态视图（不含 singbox_version——由 server 层补，与现版分工一致）。
    pub fn status(&self) -> Value {
        let manifest = self.active();
        let entry = platform_entry(&manifest);
        let size = py_int_or0(entry.get("size").unwrap_or(&Value::Null));
        let exe = chrome_exe(&manifest);
        let source_names: Vec<Value> = all_sources(&manifest)
            .iter()
            .map(|s| json!(s.get("name").map(|v| str_or(v, "")).unwrap_or_default()))
            .collect();
        let mut out = self.state.lock().unwrap().clone();
        out.insert("installed".into(), json!(exe.is_some()));
        out.insert(
            "exe".into(),
            json!(exe
                .map(|p| p.to_string_lossy().to_string())
                .unwrap_or_default()),
        );
        out.insert(
            "version".into(),
            manifest.get("version").cloned().unwrap_or(Value::Null),
        );
        out.insert("size".into(), json!(size));
        out.insert("sources".into(), Value::Array(source_names));
        out.insert(
            "singbox".into(),
            json!(paths::singbox_bin()
                .map(|p| p.to_string_lossy().to_string())
                .unwrap_or_default()),
        );
        Value::Object(out)
    }

    /// 启动下载线程；已有线程在跑返回 false。
    pub fn start_download(self: &Arc<Self>, manifest: Option<Value>) -> bool {
        use std::sync::atomic::Ordering;
        if self.thread_alive.load(Ordering::SeqCst) {
            return false;
        }
        self.thread_alive.store(true, Ordering::SeqCst);
        let me = self.clone();
        let m = manifest.unwrap_or_else(|| self.active());
        std::thread::spawn(move || {
            me.download_all(&m);
            me.thread_alive.store(false, Ordering::SeqCst);
        });
        true
    }

    fn download_all(&self, m: &Value) {
        let entry = platform_entry(m);
        let total = py_int_or0(entry.get("size").unwrap_or(&Value::Null));
        let file = str_or(entry.get("file").unwrap_or(&Value::Null), "");
        let dl_dir = paths::kernels_dir().join("downloads");
        let _ = std::fs::create_dir_all(&dl_dir);
        let part = dl_dir.join(format!("{}.part", file));
        let mut last_err = String::new();
        let sources = all_sources(m);
        self.set_state(&[("note", json!(""))]);
        let n = sources.len();
        for (i, src) in sources.iter().enumerate() {
            let name = str_or(src.get("name").unwrap_or(&Value::Null), "");
            let url = str_or(src.get("url").unwrap_or(&Value::Null), "")
                .replace("{file}", &file);
            self.set_state(&[
                ("status", json!("downloading")),
                ("source", json!(name)),
                ("error", json!("")),
                ("speed", json!(0)),
            ]);
            let st = self.state.clone();
            let mut cb = |r: u64, _t: u64, sp: u64| {
                let mut g = st.lock().unwrap();
                g.insert("received".into(), json!(r));
                g.insert("speed".into(), json!(sp));
            };
            match crate::dlutil::download(
                &url,
                &part,
                total as u64,
                &mut cb,
                i < n - 1,
                "CilantroTab",
            ) {
                Ok(_) => {}
                Err(e) => {
                    if e.is_too_slow() {
                        last_err = format!("{}：{}", name, e.message());
                        self.set_state(&[(
                            "note",
                            json!("上一个源速度过慢，已自动切换下载源"),
                        )]);
                    } else {
                        last_err = format!("{}：{}", name, e.message());
                    }
                    continue;
                }
            }
            self.set_state(&[("status", json!("verifying"))]);
            let want_sha = str_or(entry.get("sha256").unwrap_or(&Value::Null), "");
            if crate::util::sha256_of(&part) != want_sha {
                let _ = std::fs::remove_file(&part);
                last_err = format!("{}：SHA256 校验不通过，已丢弃该文件", name);
                continue;
            }
            let final_path = dl_dir.join(&file);
            if std::fs::rename(&part, &final_path).is_err() {
                last_err = format!("{}：下载文件落盘失败", name);
                continue;
            }
            match install_pkg(&final_path, m, self) {
                Ok(_) => {}
                Err(e) => {
                    last_err = format!("{}：{}", name, e);
                    continue;
                }
            }
            // 下载成功才切换生效清单；官方更新来的清单持久化
            *self.manifest.write().unwrap() = m.clone();
            let builtin_entry = platform_entry(&self.builtin);
            if entry.get("sha256") != builtin_entry.get("sha256") {
                let text = serde_json::to_string(m).unwrap_or_default();
                let _ = std::fs::write(paths::app_home().join("kernel-remote.json"), text);
            }
            self.set_state(&[("status", json!("done")), ("received", json!(total))]);
            return;
        }
        self.set_state(&[
            ("status", json!("error")),
            (
                "error",
                json!(if last_err.is_empty() {
                    "所有下载源都失败".to_string()
                } else {
                    last_err
                }),
            ),
        ]);
    }

    /// 手动导入（先验大小、再验 SHA256），返回安装后的 exe 路径。
    pub fn import_zip(&self, pkg_path: &std::path::Path) -> Result<std::path::PathBuf, String> {
        let m = self.active();
        let entry = platform_entry(&m);
        let size = py_int_or0(entry.get("size").unwrap_or(&Value::Null));
        let actual = std::fs::metadata(pkg_path).map(|x| x.len() as i64).unwrap_or(-1);
        if actual != size {
            return Err("文件大小与内置清单不一致，可能选错了包".to_string());
        }
        self.set_state(&[("status", json!("verifying"))]);
        let want_sha = str_or(entry.get("sha256").unwrap_or(&Value::Null), "");
        if crate::util::sha256_of(pkg_path) != want_sha {
            return Err("SHA256 校验不通过，文件可能已损坏或被篡改".to_string());
        }
        let exe = install_pkg(pkg_path, &m, self)?;
        self.set_state(&[("status", json!("done")), ("received", json!(size))]);
        Ok(exe)
    }
}

fn version_dir(m: &Value) -> std::path::PathBuf {
    paths::kernels_dir().join(str_or(m.get("version").unwrap_or(&Value::Null), ""))
}

/// 把解开到 tmp 的内核目录转正，并写 .installed 标记。
fn finish_install(
    tmp: &std::path::Path,
    m: &Value,
    exe_name: &str,
) -> Result<std::path::PathBuf, String> {
    let dest = version_dir(m);
    let found = find_exe_recursive(tmp, exe_name);
    let exe = match found {
        Some(e) => e,
        None => {
            let _ = std::fs::remove_dir_all(tmp);
            return Err(format!("安装包里找不到 {}，可能下错了包", exe_name));
        }
    };
    let rel = exe.strip_prefix(tmp).unwrap().to_path_buf();
    let _ = std::fs::remove_dir_all(&dest);
    std::fs::rename(tmp, &dest).map_err(|e| e.to_string())?;
    let real_exe = dest.join(&rel);
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&real_exe, std::fs::Permissions::from_mode(0o755));
    }
    let _ = std::fs::write(dest.join(".installed"), real_exe.to_string_lossy().as_bytes());
    Ok(real_exe)
}

fn install_zip_pkg(
    pkg: &std::path::Path,
    m: &Value,
    mgr: &KernelMgr,
) -> Result<std::path::PathBuf, String> {
    mgr.set_state(&[("status", json!("extracting"))]);
    let tmp = paths::kernels_dir().join(format!(
        "{}.tmp",
        str_or(m.get("version").unwrap_or(&Value::Null), "")
    ));
    let _ = std::fs::remove_dir_all(&tmp);
    std::fs::create_dir_all(&tmp).map_err(|e| e.to_string())?;
    let f = std::fs::File::open(pkg).map_err(|e| e.to_string())?;
    let mut z = zip::ZipArchive::new(f).map_err(|e| e.to_string())?;
    for i in 0..z.len() {
        let mut entry = z.by_index(i).map_err(|e| e.to_string())?;
        let rel = match entry.enclosed_name() {
            Some(p) => p.to_path_buf(),
            None => continue,
        };
        let target = tmp.join(&rel);
        if entry.is_dir() {
            std::fs::create_dir_all(&target).map_err(|e| e.to_string())?;
        } else {
            if let Some(parent) = target.parent() {
                std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
            }
            let mut out = std::fs::File::create(&target).map_err(|e| e.to_string())?;
            std::io::copy(&mut entry, &mut out).map_err(|e| e.to_string())?;
            #[cfg(unix)]
            {
                if let Some(mode) = entry.unix_mode() {
                    use std::os::unix::fs::PermissionsExt;
                    let _ = std::fs::set_permissions(
                        &target,
                        std::fs::Permissions::from_mode(mode),
                    );
                }
            }
        }
    }
    let entry = platform_entry(m);
    let exe_name = str_or(entry.get("exe_name").unwrap_or(&Value::Null), "chrome.exe");
    finish_install(&tmp, m, &exe_name)
}

fn install_tar_pkg(
    pkg: &std::path::Path,
    m: &Value,
    mgr: &KernelMgr,
) -> Result<std::path::PathBuf, String> {
    mgr.set_state(&[("status", json!("extracting"))]);
    let tmp = paths::kernels_dir().join(format!(
        "{}.tmp",
        str_or(m.get("version").unwrap_or(&Value::Null), "")
    ));
    let _ = std::fs::remove_dir_all(&tmp);
    std::fs::create_dir_all(&tmp).map_err(|e| e.to_string())?;
    let f = std::fs::File::open(pkg).map_err(|e| e.to_string())?;
    let name = pkg
        .file_name()
        .map(|n| n.to_string_lossy().to_lowercase())
        .unwrap_or_default();
    if name.ends_with(".tar.xz") || name.ends_with(".txz") {
        let dec = xz2::read::XzDecoder::new(f);
        let mut ar = tar::Archive::new(dec);
        ar.unpack(&tmp).map_err(|e| e.to_string())?;
    } else if name.ends_with(".tar.gz") || name.ends_with(".tgz") {
        let dec = flate2::read::GzDecoder::new(f);
        let mut ar = tar::Archive::new(dec);
        ar.unpack(&tmp).map_err(|e| e.to_string())?;
    } else {
        let mut ar = tar::Archive::new(f);
        ar.unpack(&tmp).map_err(|e| e.to_string())?;
    }
    let entry = platform_entry(m);
    let exe_name = str_or(entry.get("exe_name").unwrap_or(&Value::Null), "chrome");
    finish_install(&tmp, m, &exe_name)
}

#[cfg(target_os = "macos")]
fn install_dmg_pkg(
    pkg: &std::path::Path,
    m: &Value,
    mgr: &KernelMgr,
) -> Result<std::path::PathBuf, String> {
    mgr.set_state(&[("status", json!("extracting"))]);
    let ver = str_or(m.get("version").unwrap_or(&Value::Null), "");
    let tmp = paths::kernels_dir().join(format!("{}.tmp", ver));
    let mnt = paths::kernels_dir().join(format!("{}.mnt", ver));
    let _ = std::fs::remove_dir_all(&tmp);
    let _ = std::fs::remove_dir_all(&mnt);
    std::fs::create_dir_all(&tmp).map_err(|e| e.to_string())?;
    std::fs::create_dir_all(&mnt).map_err(|e| e.to_string())?;
    let attach = std::process::Command::new("hdiutil")
        .args([
            "attach", "-nobrowse", "-readonly", "-mountpoint",
            &mnt.to_string_lossy(), &pkg.to_string_lossy(),
        ])
        .output()
        .map_err(|e| e.to_string())?;
    if !attach.status.success() {
        let _ = std::fs::remove_dir_all(&tmp);
        let _ = std::fs::remove_dir_all(&mnt);
        return Err("挂载 dmg 失败".to_string());
    }
    let mut app_found: Option<std::path::PathBuf> = None;
    let mut stack = vec![mnt.clone()];
    while let Some(d) = stack.pop() {
        if let Ok(rd) = std::fs::read_dir(&d) {
            for e in rd.flatten() {
                let p = e.path();
                if p.is_dir() {
                    if p.extension().map(|x| x == "app").unwrap_or(false) {
                        app_found = Some(p.clone());
                    }
                    stack.push(p);
                }
            }
        }
    }
    let app = match app_found {
        Some(a) => a,
        None => {
            let _ = std::process::Command::new("hdiutil")
                .args(["detach", &mnt.to_string_lossy(), "-force"])
                .output();
            let _ = std::fs::remove_dir_all(&tmp);
            let _ = std::fs::remove_dir_all(&mnt);
            return Err("dmg 里找不到 .app，可能下错了包".to_string());
        }
    };
    let app_name = app.file_name().unwrap().to_os_string();
    let copy_res = copy_dir_recursive(&app, &tmp.join(&app_name));
    let _ = std::process::Command::new("hdiutil")
        .args(["detach", &mnt.to_string_lossy(), "-force"])
        .output();
    let _ = std::fs::remove_dir_all(&mnt);
    copy_res?;
    let entry = platform_entry(m);
    let exe_name = str_or(entry.get("exe_name").unwrap_or(&Value::Null), "Chromium");
    let exe = finish_install(&tmp, m, &exe_name)?;
    // 去掉隔离属性（失败不致命）
    let mut app_dir = exe.clone();
    let mut cur = exe.parent().map(|p| p.to_path_buf());
    while let Some(p) = cur {
        if p.extension().map(|x| x == "app").unwrap_or(false) {
            app_dir = p;
            break;
        }
        cur = p.parent().map(|x| x.to_path_buf());
    }
    let _ = std::process::Command::new("xattr")
        .args(["-dr", "com.apple.quarantine", &app_dir.to_string_lossy()])
        .output();
    Ok(exe)
}

#[cfg(target_os = "macos")]
fn copy_dir_recursive(src: &std::path::Path, dst: &std::path::Path) -> Result<(), String> {
    std::fs::create_dir_all(dst).map_err(|e| e.to_string())?;
    for e in std::fs::read_dir(src).map_err(|e| e.to_string())?.flatten() {
        let p = e.path();
        let target = dst.join(e.file_name());
        let ft = e.file_type().map_err(|e| e.to_string())?;
        if ft.is_symlink() {
            #[cfg(unix)]
            {
                let link = std::fs::read_link(&p).map_err(|e| e.to_string())?;
                let _ = std::fs::remove_file(&target);
                std::os::unix::fs::symlink(&link, &target).map_err(|e| e.to_string())?;
            }
        } else if ft.is_dir() {
            copy_dir_recursive(&p, &target)?;
        } else {
            std::fs::copy(&p, &target).map_err(|e| e.to_string())?;
        }
    }
    Ok(())
}

#[cfg(not(target_os = "macos"))]
fn install_dmg_pkg(
    _pkg: &std::path::Path,
    _m: &Value,
    _mgr: &KernelMgr,
) -> Result<std::path::PathBuf, String> {
    Err("dmg 内核包只能在 macOS 上安装".to_string())
}

fn install_pkg(
    pkg: &std::path::Path,
    m: &Value,
    mgr: &KernelMgr,
) -> Result<std::path::PathBuf, String> {
    let entry = platform_entry(m);
    let kind = str_or(entry.get("kind").unwrap_or(&Value::Null), "").to_lowercase();
    let name = pkg
        .file_name()
        .map(|n| n.to_string_lossy().to_lowercase())
        .unwrap_or_default();
    if kind == "dmg" || name.ends_with(".dmg") {
        return install_dmg_pkg(pkg, m, mgr);
    }
    if ["tar.xz", "tar.gz", "tar"].contains(&kind.as_str())
        || name.ends_with(".tar.xz")
        || name.ends_with(".tar.gz")
        || name.ends_with(".tgz")
        || name.ends_with(".txz")
    {
        return install_tar_pkg(pkg, m, mgr);
    }
    install_zip_pkg(pkg, m, mgr)
}

/// 当前生效的 sing-box 版本；没装返回空串（与 updates.current_singbox_version 一致）。
pub fn current_singbox_version() -> String {
    let exe_name = if cfg!(target_os = "windows") {
        "sing-box.exe"
    } else {
        "sing-box"
    };
    let override_bin = paths::app_home().join("bin").join(exe_name);
    if override_bin.is_file() {
        for fname in ["singbox-version.json", "singbox-update.json"] {
            if let Some(Value::Object(m)) = read_json(&paths::app_home().join(fname)) {
                let v = str_or(m.get("version").unwrap_or(&Value::Null), "");
                if !v.is_empty() {
                    return v;
                }
            }
        }
        return String::new();
    }
    if paths::singbox_bin().is_some() {
        return BUNDLED_SINGBOX_VERSION.to_string();
    }
    String::new()
}

/// GET /api/kernel/status 的 data：下载状态机初值 + 安装状态 + singbox_version。
pub fn status() -> Value {
    let manifest = active_manifest();
    let entry = platform_entry(&manifest);
    let size = py_int_or0(entry.get("size").unwrap_or(&Value::Null));
    let exe = chrome_exe(&manifest);
    let source_names: Vec<Value> = all_sources(&manifest)
        .iter()
        .map(|s| {
            json!(s
                .get("name")
                .map(|v| str_or(v, ""))
                .unwrap_or_default())
        })
        .collect();
    json!({
        "status": "idle",
        "source": "",
        "received": 0,
        "total": size,
        "error": "",
        "speed": 0,
        "note": "",
        "installed": exe.is_some(),
        "exe": exe.map(|p| p.to_string_lossy().to_string()).unwrap_or_default(),
        "version": manifest.get("version").cloned().unwrap_or(Value::Null),
        "size": size,
        "sources": source_names,
        "singbox": paths::singbox_bin().map(|p| p.to_string_lossy().to_string()).unwrap_or_default(),
        "singbox_version": current_singbox_version(),
    })
}
