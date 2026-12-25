//! sing-box 安装管理：不随包，首次使用时在界面里装。
//! 流程与现版 singbox.py 对齐：查官方最新版 → 多源下载 → 验大小与
//! SHA256 → 解压到数据目录 bin/；也支持手动导入 zip。
//! 状态机字段 phase/downloaded/total/source/error/version/speed/note。

use crate::dlutil;
use crate::paths;
use crate::updates;
use crate::util::str_or;
use serde_json::{json, Map, Value};
use std::sync::{Arc, Mutex};

pub fn exe_name() -> &'static str {
    if cfg!(target_os = "windows") {
        "sing-box.exe"
    } else {
        "sing-box"
    }
}

pub fn target_path() -> std::path::PathBuf {
    paths::app_home().join("bin").join(exe_name())
}

/// 跑 `sing-box version` 解析版本号，失败返回空串（正则
/// version\s+v?(\d+\.\d+\.\d+) 在 stdout+stderr 上匹配）。
pub fn detect_version(exe: &std::path::Path) -> String {
    let out = crate::procutil::run_capture(
        &exe.to_string_lossy(),
        &["version"],
        std::time::Duration::from_secs(10),
    );
    match out {
        Ok((_rc, stdout, stderr)) => {
            let text = format!("{}{}", stdout, stderr);
            let start = text.find("version").map(|i| i + "version".len()).unwrap_or(0);
            let rest = &text[start..];
            let bytes = rest.as_bytes();
            let mut i = 0;
            while i < bytes.len() {
                if bytes[i].is_ascii_digit() {
                    let s = i;
                    let mut dots = 0;
                    let mut j = i;
                    while j < bytes.len() && (bytes[j].is_ascii_digit() || bytes[j] == b'.') {
                        if bytes[j] == b'.' {
                            dots += 1;
                        }
                        j += 1;
                    }
                    if dots == 2 {
                        return rest[s..j].trim_end_matches('.').to_string();
                    }
                    i = j;
                } else {
                    i += 1;
                }
            }
            String::new()
        }
        Err(_) => String::new(),
    }
}

/// 校验并把压缩包（zip 或 tar.gz）里的 sing-box 主程序装到数据目录 bin/，
/// 返回版本号。size/sha256 为 0/空时跳过对应校验（手动导入路径）。
pub fn install_zip(
    zip_path: &std::path::Path,
    version_hint: &str,
    size: i64,
    sha256: &str,
) -> Result<String, String> {
    if size != 0 {
        let actual = std::fs::metadata(zip_path).map(|m| m.len() as i64).unwrap_or(-1);
        if actual != size {
            return Err("下载大小与官方不一致，已放弃安装".to_string());
        }
    }
    if !sha256.is_empty() && crate::util::sha256_of(zip_path) != sha256 {
        return Err("SHA256 校验不通过，已放弃安装".to_string());
    }
    let data = updates::extract_singbox_member(zip_path)?;
    if data.len() < 1_000_000 {
        return Err("压缩包里的主程序体积异常，已放弃安装".to_string());
    }
    let target = target_path();
    if let Some(parent) = target.parent() {
        std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let tmp = target.with_file_name(format!("{}.tmp", exe_name()));
    std::fs::write(&tmp, &data).map_err(|e| e.to_string())?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o755));
    }
    if let Err(e) = std::fs::rename(&tmp, &target) {
        let _ = std::fs::remove_file(&tmp);
        return Err(format!(
            "sing-box 正在被运行中的环境占用，请先停止所有环境再安装（{}）",
            e
        ));
    }
    let version = {
        let v = detect_version(&target);
        if v.is_empty() {
            version_hint.to_string()
        } else {
            v
        }
    };
    updates::write_singbox_version(&version);
    Ok(version)
}

pub struct SingboxManager {
    state: Arc<Mutex<Map<String, Value>>>,
    thread_alive: std::sync::atomic::AtomicBool,
}

impl SingboxManager {
    pub fn new() -> Self {
        let mut m = Map::new();
        m.insert("phase".into(), json!("idle"));
        m.insert("downloaded".into(), json!(0));
        m.insert("total".into(), json!(0));
        m.insert("source".into(), json!(""));
        m.insert("error".into(), json!(""));
        m.insert("version".into(), json!(""));
        m.insert("speed".into(), json!(0));
        m.insert("note".into(), json!(""));
        SingboxManager {
            state: Arc::new(Mutex::new(m)),
            thread_alive: std::sync::atomic::AtomicBool::new(false),
        }
    }

    pub fn status(&self) -> Value {
        let mut out = self.state.lock().unwrap().clone();
        let installed = paths::singbox_bin().is_some();
        out.insert("installed".into(), json!(installed));
        out.insert(
            "version".into(),
            json!(if installed {
                crate::kernel::current_singbox_version()
            } else {
                String::new()
            }),
        );
        out.insert(
            "busy".into(),
            json!(self.thread_alive.load(std::sync::atomic::Ordering::SeqCst)),
        );
        Value::Object(out)
    }

    fn set(&self, patch: &[(&str, Value)]) {
        let mut st = self.state.lock().unwrap();
        for (k, v) in patch {
            st.insert(k.to_string(), v.clone());
        }
    }

    pub fn start_download(self: &Arc<Self>) -> bool {
        use std::sync::atomic::Ordering;
        if self.thread_alive.load(Ordering::SeqCst) {
            return false;
        }
        self.thread_alive.store(true, Ordering::SeqCst);
        {
            let mut st = self.state.lock().unwrap();
            st.clear();
            st.insert("phase".into(), json!("checking"));
            st.insert("downloaded".into(), json!(0));
            st.insert("total".into(), json!(0));
            st.insert("source".into(), json!(""));
            st.insert("error".into(), json!(""));
            st.insert("version".into(), json!(""));
            st.insert("speed".into(), json!(0));
            st.insert("note".into(), json!(""));
        }
        let me = self.clone();
        std::thread::spawn(move || {
            me.run_download();
            me.thread_alive.store(false, Ordering::SeqCst);
        });
        true
    }

    fn run_download(&self) {
        let result = (|| -> Result<String, String> {
            let info = updates::latest_singbox().ok_or_else(|| {
                "查不到官方最新版（可能网络不通或官方未提供哈希），可改用导入 zip".to_string()
            })?;
            let version = str_or(info.get("version").unwrap_or(&Value::Null), "");
            let size = crate::util::py_int(info.get("size").unwrap_or(&Value::Null)).unwrap_or(0);
            self.set(&[
                ("phase", json!("downloading")),
                ("version", json!(version)),
                ("total", json!(size)),
            ]);
            let dl_dir = paths::kernels_dir().join("downloads");
            std::fs::create_dir_all(&dl_dir).map_err(|e| e.to_string())?;
            let file = str_or(info.get("file").unwrap_or(&Value::Null), "");
            let zip_path = dl_dir.join(&file);
            let url0 = str_or(info.get("url").unwrap_or(&Value::Null), "");
            let mut urls: Vec<(String, String)> = vec![("GitHub 直连".to_string(), url0.clone())];
            for (i, m) in updates::MIRRORS.iter().enumerate() {
                urls.push((format!("公共镜像 {}", i + 1), format!("{}{}", m, url0)));
            }
            let part = dl_dir.join(format!("{}.part", file));
            let mut last_err = String::new();
            let n = urls.len();
            let mut ok = false;
            for (i, (name, url)) in urls.iter().enumerate() {
                self.set(&[("source", json!(name)), ("speed", json!(0))]);
                let st = self.state.clone();
                let mut cb = |r: u64, t: u64, sp: u64| {
                    let mut g = st.lock().unwrap();
                    g.insert("downloaded".into(), json!(r));
                    if t > 0 {
                        g.insert("total".into(), json!(t));
                    }
                    g.insert("speed".into(), json!(sp));
                };
                match dlutil::download(
                    url,
                    &part,
                    size as u64,
                    &mut cb,
                    i < n - 1,
                    &format!("CilantroTab/{}", updates::VERSION),
                ) {
                    Ok(_) => {
                        std::fs::rename(&part, &zip_path).map_err(|e| e.to_string())?;
                        ok = true;
                        break;
                    }
                    Err(e) => {
                        if e.is_too_slow() {
                            self.set(&[(
                                "note",
                                json!("上一个源速度过慢，已自动切换下载源"),
                            )]);
                        }
                        last_err = e.message();
                    }
                }
            }
            if !ok {
                return Err(format!("所有下载源都失败：{}", last_err));
            }
            self.set(&[("phase", json!("verifying"))]);
            let sha = str_or(info.get("sha256").unwrap_or(&Value::Null), "");
            let r = install_zip(&zip_path, &version, size, &sha);
            if let Err(e) = &r {
                // 哈希/大小不符的坏包整文件作废，连带清 .part 位图防毒化续传。
                if e.contains("SHA256") || e.contains("大小") {
                    let _ = std::fs::remove_file(&zip_path);
                    dlutil::remove_part_and_meta(&part);
                }
            }
            r
        })();
        match result {
            Ok(v) => self.set(&[
                ("phase", json!("done")),
                ("version", json!(v)),
                ("error", json!("")),
            ]),
            Err(e) => self.set(&[("phase", json!("error")), ("error", json!(e))]),
        }
    }

    /// 手动导入：data 是上传的压缩包字节。返回 {version}。
    pub fn import_zip(&self, data: &[u8]) -> Result<Value, String> {
        let dl_dir = paths::kernels_dir().join("downloads");
        std::fs::create_dir_all(&dl_dir).map_err(|e| e.to_string())?;
        let zip_path = dl_dir.join("sing-box-import.zip");
        std::fs::write(&zip_path, data).map_err(|e| e.to_string())?;
        let r = install_zip(&zip_path, "", 0, "");
        let _ = std::fs::remove_file(&zip_path);
        let version = r?;
        Ok(json!({ "version": version }))
    }
}
