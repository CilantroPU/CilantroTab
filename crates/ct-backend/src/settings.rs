//! API 凭证（api_settings.json）与分组/标签注册表（labels.json）。
//! 与现版 server.py 的 load_api_settings / ensure_api_settings /
//! load_labels / add_label_group / add_label_tag 对齐。

use crate::paths;
use crate::util::{atomic_write_json, py_str, read_json, str_or, trunc, truthy};
use rand::RngCore;
use serde_json::{json, Value};

pub struct ApiSettings {
    pub api_enabled: bool,
    pub token: String,
    pub internal: String,
}

fn api_settings_file() -> std::path::PathBuf {
    paths::app_home().join("api_settings.json")
}

pub fn load_api_settings() -> ApiSettings {
    if let Some(Value::Object(m)) = read_json(&api_settings_file()) {
        // 旧版 {enabled, token} 自动迁移：api_enabled 缺失时回落 enabled
        let enabled_v = match m.get("api_enabled") {
            Some(v) => v.clone(),
            None => m.get("enabled").cloned().unwrap_or(Value::Null),
        };
        return ApiSettings {
            api_enabled: truthy(&enabled_v),
            token: str_or(m.get("token").unwrap_or(&Value::Null), ""),
            internal: str_or(m.get("internal").unwrap_or(&Value::Null), ""),
        };
    }
    ApiSettings {
        api_enabled: false,
        token: String::new(),
        internal: String::new(),
    }
}

pub fn save_api_settings(s: &ApiSettings) {
    paths::ensure_dirs();
    let v = json!({
        "api_enabled": s.api_enabled,
        "token": s.token,
        "internal": s.internal,
    });
    let _ = atomic_write_json(&api_settings_file(), &v, false);
}

pub fn new_api_token() -> String {
    let mut bytes = [0u8; 16];
    rand::thread_rng().fill_bytes(&mut bytes);
    crate::util::hex_encode(&bytes)
}

/// 启动时调用：外部令牌与内部凭证缺失则生成并落盘。
pub fn ensure_api_settings() -> ApiSettings {
    let mut s = load_api_settings();
    let mut changed = false;
    if s.token.is_empty() {
        s.token = new_api_token();
        changed = true;
    }
    if s.internal.is_empty() {
        s.internal = new_api_token();
        changed = true;
    }
    if changed {
        save_api_settings(&s);
    }
    s
}

// ------------------------------------------------------------ 分组/标签注册表
pub const TAG_COLORS: [&str; 6] = ["purple", "green", "cyan", "orange", "gray", "red"];

fn labels_file() -> std::path::PathBuf {
    paths::app_home().join("labels.json")
}

pub fn load_labels() -> Value {
    let mut groups: Vec<Value> = Vec::new();
    let mut tags: Vec<Value> = Vec::new();
    if let Some(Value::Object(m)) = read_json(&labels_file()) {
        let mut seen_g: Vec<String> = Vec::new();
        if let Some(Value::Array(arr)) = m.get("groups") {
            for g in arr {
                let name = trunc(py_str_or_empty(g).trim(), 32);
                if !name.is_empty() && !seen_g.contains(&name) {
                    seen_g.push(name.clone());
                    groups.push(json!(name));
                }
            }
        }
        let mut seen_t: Vec<String> = Vec::new();
        if let Some(Value::Array(arr)) = m.get("tags") {
            for item in arr {
                let (name, color) = match item.as_object() {
                    Some(o) => (
                        trunc(
                            str_or(o.get("name").unwrap_or(&Value::Null), "").trim(),
                            24,
                        ),
                        str_or(o.get("color").unwrap_or(&Value::Null), "purple"),
                    ),
                    None => (trunc(py_str_or_empty(item).trim(), 24), "purple".to_string()),
                };
                let color = if TAG_COLORS.contains(&color.as_str()) {
                    color
                } else {
                    "purple".to_string()
                };
                if !name.is_empty() && !seen_t.contains(&name) {
                    seen_t.push(name.clone());
                    tags.push(json!({ "name": name, "color": color }));
                }
            }
        }
    }
    json!({ "groups": groups, "tags": tags })
}

/// Python `str(g or "")`。
fn py_str_or_empty(v: &Value) -> String {
    if truthy(v) {
        py_str(v)
    } else {
        String::new()
    }
}

fn save_labels(data: &Value) {
    paths::ensure_dirs();
    let _ = atomic_write_json(&labels_file(), data, true);
}

pub fn add_label_group(name: &str) -> Value {
    let mut data = load_labels();
    let name = trunc(name.trim(), 32);
    if !name.is_empty() {
        let groups = data
            .as_object_mut()
            .unwrap()
            .get_mut("groups")
            .unwrap()
            .as_array_mut()
            .unwrap();
        if !groups.iter().any(|g| g.as_str() == Some(&name)) {
            groups.push(json!(name));
            save_labels(&data);
        }
    }
    data
}

pub fn add_label_tag(name: &str, color: &str) -> Value {
    let mut data = load_labels();
    let name = trunc(name.trim(), 24);
    let color = if TAG_COLORS.contains(&color) {
        color
    } else {
        "purple"
    };
    if !name.is_empty() {
        let mut found = false;
        {
            let tags = data
                .as_object_mut()
                .unwrap()
                .get_mut("tags")
                .unwrap()
                .as_array_mut()
                .unwrap();
            for t in tags.iter_mut() {
                if t.get("name").and_then(|v| v.as_str()) == Some(&name) {
                    t.as_object_mut()
                        .unwrap()
                        .insert("color".into(), json!(color));
                    found = true;
                    break;
                }
            }
            if !found {
                tags.push(json!({ "name": name, "color": color }));
            }
        }
        save_labels(&data);
    }
    data
}
