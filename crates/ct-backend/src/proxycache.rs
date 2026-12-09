//! 代理出口记录缓存（proxy_exits.json）：按代理链接原文为键。
//! 与现版 proxycache.py 对齐；本阶段只实现读取侧（get / all_records /
//! is_fresh），拨测落盘随 sing-box 编排在下一阶段补。

use crate::paths;
use crate::util::{now_ts, py_int_or0, read_json};
use serde_json::{Map, Value};

pub const FRESH_SECONDS: i64 = 24 * 3600;

static PUT_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

fn load() -> Map<String, Value> {
    match read_json(&paths::app_home().join("proxy_exits.json")) {
        Some(Value::Object(m)) => m,
        _ => Map::new(),
    }
}

pub fn get(link: &str) -> Option<Value> {
    let k = link.trim();
    if k.is_empty() {
        return None;
    }
    let data = load();
    match data.get(k) {
        Some(v @ Value::Object(_)) => Some(v.clone()),
        _ => None,
    }
}

pub fn all_records() -> Map<String, Value> {
    load()
        .into_iter()
        .filter(|(_, v)| v.is_object())
        .collect()
}

pub fn is_fresh(record: &Value) -> bool {
    if !record.is_object() {
        return false;
    }
    let checked = py_int_or0(record.get("checked_at").unwrap_or(&Value::Null));
    now_ts() - checked <= FRESH_SECONDS
}

fn save(data: &Map<String, Value>) {
    crate::paths::ensure_dirs();
    let _ = crate::util::atomic_write_json(
        &crate::paths::app_home().join("proxy_exits.json"),
        &Value::Object(data.clone()),
        true,
    );
}

/// 写入/覆盖一条记录（本机实测或拨测失败都走这里），返回存入的记录。
pub fn put(link: &str, record: &Value) -> Value {
    let _g = PUT_LOCK.lock().unwrap();
    let k = link.trim();
    let mut rec = record.as_object().cloned().unwrap_or_default();
    rec.entry("checked_at".to_string())
        .or_insert_with(|| serde_json::json!(now_ts()));
    rec.entry("source".to_string())
        .or_insert_with(|| serde_json::json!("local"));
    let mut data = load();
    data.insert(k.to_string(), Value::Object(rec.clone()));
    save(&data);
    Value::Object(rec)
}

/// 导入包带回的记录：标 source=import；已有更新的本机记录时不覆盖。
pub fn put_import(link: &str, record: &Value) -> Value {
    let _g = PUT_LOCK.lock().unwrap();
    let k = link.trim();
    let mut rec = record.as_object().cloned().unwrap_or_default();
    rec.insert("source".into(), serde_json::json!("import"));
    let mut data = load();
    if let Some(cur) = data.get(k).and_then(|v| v.as_object()) {
        let cur_at = py_int_or0(cur.get("checked_at").unwrap_or(&Value::Null));
        let new_at = py_int_or0(rec.get("checked_at").unwrap_or(&Value::Null));
        if cur_at >= new_at {
            return Value::Object(cur.clone());
        }
    }
    data.insert(k.to_string(), Value::Object(rec.clone()));
    save(&data);
    Value::Object(rec)
}
