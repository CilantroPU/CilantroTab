//! 代理链接解析 → sing-box 出站配置；每环境一个 sing-box 进程。
//! 与现版 proxy.py 逐项对齐：13 种协议解析、加密判定、配置组装
//! （DNS 防死锁）、热切换回滚、真实拨测的 stage 划分与错误翻译。

use crate::paths;
use crate::procutil;
use crate::util::{str_or, truthy};
use base64::Engine;
use serde_json::{json, Map, Value};
use std::collections::HashMap;
use std::io::{Read, Write};
use std::net::TcpStream;
use std::process::{Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

// ---------------------------------------------------------------- 基础工具
fn percent_decode(s: &str, plus_as_space: bool) -> String {
    let bytes = s.as_bytes();
    let mut out: Vec<u8> = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            let h = (bytes[i + 1] as char).to_digit(16);
            let l = (bytes[i + 2] as char).to_digit(16);
            if let (Some(h), Some(l)) = (h, l) {
                out.push((h * 16 + l) as u8);
                i += 3;
                continue;
            }
        }
        if bytes[i] == b'+' && plus_as_space {
            out.push(b' ');
        } else {
            out.push(bytes[i]);
        }
        i += 1;
    }
    String::from_utf8_lossy(&out).to_string()
}

fn unquote(s: &str) -> String {
    percent_decode(s, false)
}

/// Python int(s) 的错误文案对齐版整数解析。
fn py_int_strict(s: &str) -> Result<i64, String> {
    let t = s.trim();
    t.parse::<i64>()
        .map_err(|_| format!("invalid literal for int() with base 10: '{}'", s))
}

fn b64decode_loose(s: &str) -> Result<Vec<u8>, String> {
    let mut t: String = s
        .trim()
        .chars()
        .map(|c| match c {
            '-' => '+',
            '_' => '/',
            _ => c,
        })
        .filter(|c| c.is_ascii_alphanumeric() || *c == '+' || *c == '/' || *c == '=')
        .collect();
    while t.len() % 4 != 0 {
        t.push('=');
    }
    base64::engine::general_purpose::STANDARD
        .decode(t.as_bytes())
        .map_err(|e| e.to_string())
}

/// parse_qs（默认丢弃空值）后每键取第一个值。
fn qs_parse(q: &str) -> Vec<(String, String)> {
    let mut out: Vec<(String, String)> = Vec::new();
    for pair in q.split('&') {
        if pair.is_empty() {
            continue;
        }
        let (k, v) = match pair.split_once('=') {
            Some((k, v)) => (k, v),
            None => continue,
        };
        let v = percent_decode(v, true);
        if v.is_empty() {
            continue;
        }
        let k = percent_decode(k, true);
        if !out.iter().any(|(ek, _)| *ek == k) {
            out.push((k, v));
        }
    }
    out
}

fn qs_get(q: &[(String, String)], key: &str) -> Option<String> {
    q.iter().find(|(k, _)| k == key).map(|(_, v)| v.clone())
}

// ---------------------------------------------------------------- URL 拆分
/// urllib.parse.urlsplit 的子集：scheme/username/password/hostname/port/query。
/// username/password 保持原始（未解码）形态，与 Python 一致。
pub struct UrlParts {
    pub scheme: String,
    pub username: String,
    pub password: String,
    pub hostname: String,
    pub port: Option<i64>,
    pub query: String,
}

pub fn urlsplit(url: &str) -> Result<UrlParts, String> {
    let (scheme, rest) = match url.split_once("://") {
        Some((s, r)) => (s.to_lowercase(), r.to_string()),
        None => (String::new(), url.to_string()),
    };
    // netloc = 到第一个 / ? # 为止
    let netloc_end = rest
        .find(|c| c == '/' || c == '?' || c == '#')
        .unwrap_or(rest.len());
    let netloc = &rest[..netloc_end];
    let after = &rest[netloc_end..];
    let query = if after.starts_with('?') {
        let q = &after[1..];
        q.split('#').next().unwrap_or("").to_string()
    } else if after.starts_with('/') {
        match after.find('?') {
            Some(i) => {
                let q = &after[i + 1..];
                q.split('#').next().unwrap_or("").to_string()
            }
            None => String::new(),
        }
    } else {
        String::new()
    };
    // userinfo 以最后一个 @ 分隔
    let (userinfo, hostinfo) = match netloc.rfind('@') {
        Some(at) => (&netloc[..at], &netloc[at + 1..]),
        None => ("", netloc),
    };
    let (username, password) = if !userinfo.is_empty() || netloc.contains('@') {
        match userinfo.split_once(':') {
            Some((u, p)) => (u.to_string(), p.to_string()),
            None => (userinfo.to_string(), String::new()),
        }
    } else {
        (String::new(), String::new())
    };
    let (hostname, port) = parse_hostinfo(hostinfo)?;
    Ok(UrlParts {
        scheme,
        username,
        password,
        hostname,
        port,
        query,
    })
}

fn parse_hostinfo(hostinfo: &str) -> Result<(String, Option<i64>), String> {
    let (hostname, port_s): (String, Option<String>) = if let Some(rest) = hostinfo.strip_prefix('[')
    {
        match rest.find(']') {
            Some(end) => {
                let h = rest[..end].to_string();
                let tail = &rest[end + 1..];
                let p = tail.strip_prefix(':').map(|s| s.to_string());
                (h, p)
            }
            None => return Err("Invalid IPv6 URL".to_string()),
        }
    } else {
        match hostinfo.split_once(':') {
            Some((h, p)) => (h.to_string(), Some(p.to_string())),
            None => (hostinfo.to_string(), None),
        }
    };
    let port = match port_s {
        None => None,
        Some(p) if p.is_empty() => None,
        Some(p) => {
            let v = py_int_strict(&p)
                .map_err(|_| format!("Port could not be cast to integer value as '{}'", p))?;
            if !(0..=65535).contains(&v) {
                return Err("Port out of range 0-65535".to_string());
            }
            Some(v)
        }
    };
    Ok((hostname.to_lowercase(), port))
}

// ---------------------------------------------------------------- TLS/传输
fn qs_bool(q: &[(String, String)], key: &str) -> bool {
    match qs_get(q, key) {
        Some(v) => ["1", "true", "yes"].contains(&v.to_lowercase().as_str()),
        None => false,
    }
}

fn tls_block(q: &[(String, String)], default_sni: &str) -> Value {
    let mut tls = Map::new();
    tls.insert("enabled".into(), json!(true));
    let sni = qs_get(q, "sni")
        .or_else(|| qs_get(q, "servername"))
        .or_else(|| qs_get(q, "peer"))
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| default_sni.to_string());
    if !sni.is_empty() {
        tls.insert("server_name".into(), json!(sni));
    }
    if qs_bool(q, "allowInsecure") || qs_bool(q, "insecure") {
        tls.insert("insecure".into(), json!(true));
    }
    if let Some(alpn) = qs_get(q, "alpn") {
        let parts: Vec<Value> = alpn
            .split(',')
            .filter(|a| !a.is_empty())
            .map(|a| json!(a))
            .collect();
        tls.insert("alpn".into(), Value::Array(parts));
    }
    let fp = qs_get(q, "fp").or_else(|| qs_get(q, "fingerprint"));
    if let Some(fp) = &fp {
        tls.insert(
            "utls".into(),
            json!({ "enabled": true, "fingerprint": fp }),
        );
    }
    if qs_get(q, "security").as_deref() == Some("reality") || qs_get(q, "pbk").is_some() {
        let mut reality = Map::new();
        reality.insert("enabled".into(), json!(true));
        reality.insert(
            "public_key".into(),
            json!(qs_get(q, "pbk").unwrap_or_default()),
        );
        if let Some(sid) = qs_get(q, "sid") {
            reality.insert("short_id".into(), json!(sid));
        }
        tls.insert("reality".into(), Value::Object(reality));
        if !tls.contains_key("utls") {
            tls.insert(
                "utls".into(),
                json!({ "enabled": true, "fingerprint": fp.unwrap_or_else(|| "chrome".to_string()) }),
            );
        }
    }
    Value::Object(tls)
}

fn transport(q: &[(String, String)]) -> Option<Value> {
    let t = qs_get(q, "type")
        .or_else(|| qs_get(q, "net"))
        .unwrap_or_else(|| "tcp".to_string())
        .to_lowercase();
    match t.as_str() {
        "tcp" | "raw" | "" => None,
        "ws" => {
            let mut tr = Map::new();
            tr.insert("type".into(), json!("ws"));
            tr.insert(
                "path".into(),
                json!(qs_get(q, "path").filter(|s| !s.is_empty()).unwrap_or_else(|| "/".to_string())),
            );
            if let Some(host) = qs_get(q, "host") {
                tr.insert("headers".into(), json!({ "Host": host }));
            }
            Some(Value::Object(tr))
        }
        "grpc" => Some(json!({
            "type": "grpc",
            "service_name": qs_get(q, "serviceName")
                .or_else(|| qs_get(q, "service_name"))
                .unwrap_or_default(),
        })),
        "http" | "h2" => {
            let mut tr = Map::new();
            tr.insert("type".into(), json!("http"));
            if let Some(host) = qs_get(q, "host") {
                tr.insert("host".into(), json!([host]));
            }
            if let Some(path) = qs_get(q, "path") {
                tr.insert("path".into(), json!(path));
            }
            Some(Value::Object(tr))
        }
        "httpupgrade" => {
            let mut tr = Map::new();
            tr.insert("type".into(), json!("httpupgrade"));
            tr.insert(
                "path".into(),
                json!(qs_get(q, "path").filter(|s| !s.is_empty()).unwrap_or_else(|| "/".to_string())),
            );
            if let Some(host) = qs_get(q, "host") {
                tr.insert("host".into(), json!(host));
            }
            Some(Value::Object(tr))
        }
        _ => None,
    }
}

// ---------------------------------------------------------------- 各协议
fn parse_ss(link: &str) -> Result<Value, String> {
    let body = &link["ss://".len()..];
    let body = body.split('#').next().unwrap_or("");
    let (body, query) = match body.split_once('?') {
        Some((b, q)) => (b.to_string(), q.to_string()),
        None => (body.to_string(), String::new()),
    };
    let q = qs_parse(&query);
    let (method, password, host, port): (String, String, String, i64);
    if body.contains('@') {
        let at = body.rfind('@').unwrap();
        let userinfo = &body[..at];
        let hostport = &body[at + 1..];
        let decoded = b64decode_loose(&unquote(userinfo))
            .ok()
            .map(|b| String::from_utf8_lossy(&b).to_string());
        match decoded {
            Some(d) if d.contains(':') => {
                let (m, p) = d.split_once(':').unwrap();
                method = m.to_string();
                password = p.to_string();
            }
            _ => {
                let ui = unquote(userinfo);
                if !ui.contains(':') {
                    return Err("ss 链接缺少方法/密码".to_string());
                }
                let (m, p) = ui.split_once(':').unwrap();
                method = m.to_string();
                password = p.to_string();
            }
        }
        let hostport = unquote(hostport);
        if !hostport.contains(':') {
            return Err("ss 链接缺少端口".to_string());
        }
        let c = hostport.rfind(':').unwrap();
        host = hostport[..c].to_string();
        port = py_int_strict(&hostport[c + 1..])?;
    } else {
        let decoded = b64decode_loose(&body)
            .map(|b| String::from_utf8_lossy(&b).to_string())
            .unwrap_or_default();
        if !decoded.contains('@') || !decoded.contains(':') {
            return Err("ss 链接格式无法识别".to_string());
        }
        let at = decoded.rfind('@').unwrap();
        let cred = &decoded[..at];
        let hostport = &decoded[at + 1..];
        let (m, p) = cred
            .split_once(':')
            .ok_or_else(|| "not enough values to unpack".to_string())?;
        method = m.to_string();
        password = p.to_string();
        if !hostport.contains(':') {
            return Err("ss 链接缺少端口".to_string());
        }
        let c = hostport.rfind(':').unwrap();
        host = hostport[..c].to_string();
        port = py_int_strict(&hostport[c + 1..])?;
    }
    let host = host.trim_matches(|c| c == '[' || c == ']').to_string();
    let mut out = Map::new();
    out.insert("type".into(), json!("shadowsocks"));
    out.insert("server".into(), json!(host));
    out.insert("server_port".into(), json!(port));
    out.insert("method".into(), json!(method));
    out.insert("password".into(), json!(password));
    if let Some(plugin) = qs_get(&q, "plugin") {
        let parts: Vec<&str> = plugin.split(';').collect();
        out.insert("plugin".into(), json!(parts[0]));
        let mut opts: Vec<(String, String)> = Vec::new();
        for p in &parts[1..] {
            if let Some((k, v)) = p.split_once('=') {
                if let Some(e) = opts.iter_mut().find(|(ek, _)| ek == k) {
                    e.1 = v.to_string();
                } else {
                    opts.push((k.to_string(), v.to_string()));
                }
            }
        }
        if !opts.is_empty() {
            let joined = opts
                .iter()
                .map(|(k, v)| format!("{}={}", k, v))
                .collect::<Vec<_>>()
                .join(";");
            out.insert("plugin_opts".into(), json!(joined));
        }
    }
    Ok(Value::Object(out))
}

fn parse_vless(link: &str) -> Result<Value, String> {
    let u = urlsplit(link)?;
    let q = qs_parse(&u.query);
    let mut out = Map::new();
    out.insert("type".into(), json!("vless"));
    out.insert("server".into(), json!(u.hostname));
    out.insert("server_port".into(), json!(u.port.unwrap_or(443)));
    out.insert("uuid".into(), json!(unquote(&u.username)));
    if let Some(flow) = qs_get(&q, "flow") {
        out.insert("flow".into(), json!(flow));
    }
    let security = qs_get(&q, "security")
        .unwrap_or_else(|| "none".to_string())
        .to_lowercase();
    if security == "tls" || security == "reality" {
        out.insert("tls".into(), tls_block(&q, &u.hostname));
    }
    if let Some(tr) = transport(&q) {
        out.insert("transport".into(), tr);
    }
    Ok(Value::Object(out))
}

fn parse_vmess(link: &str) -> Result<Value, String> {
    let raw = link["vmess://".len()..]
        .split('#')
        .next()
        .unwrap_or("")
        .split('?')
        .next()
        .unwrap_or("")
        .to_string();
    let cfg: Value = (|| {
        let bytes = b64decode_loose(&raw).ok()?;
        let text = String::from_utf8(bytes).ok()?;
        serde_json::from_str(&text).ok()
    })()
    .ok_or_else(|| "vmess 链接不是有效的 Base64 JSON".to_string())?;
    let g = |k: &str| cfg.get(k).cloned().unwrap_or(Value::Null);
    let mut out = Map::new();
    out.insert("type".into(), json!("vmess"));
    out.insert("server".into(), json!(str_or(&g("add"), "")));
    out.insert(
        "server_port".into(),
        json!(if truthy(&g("port")) {
            crate::util::py_int(&g("port")).unwrap_or(443)
        } else {
            443
        }),
    );
    out.insert("uuid".into(), json!(str_or(&g("id"), "")));
    out.insert(
        "alter_id".into(),
        json!(crate::util::py_int(&g("aid")).unwrap_or(0)),
    );
    let security_v = {
        let s = str_or(&g("scy"), "");
        if s.is_empty() { "auto".to_string() } else { s }
    };
    out.insert("security".into(), json!(security_v));
    let mut q: Vec<(String, String)> = vec![
        (
            "type".into(),
            {
                let s = str_or(&g("net"), "");
                if s.is_empty() { "tcp".to_string() } else { s }
            },
        ),
        (
            "path".into(),
            {
                let s = str_or(&g("path"), "");
                if s.is_empty() { "/".to_string() } else { s }
            },
        ),
        ("host".into(), str_or(&g("host"), "")),
        ("serviceName".into(), str_or(&g("path"), "")),
    ];
    // qs 语义：空值丢弃
    q.retain(|(_, v)| !v.is_empty());
    if let Some(tr) = transport(&q) {
        out.insert("transport".into(), tr);
    }
    let tls_v = str_or(&g("tls"), "").to_lowercase();
    if tls_v == "tls" || tls_v == "reality" {
        let sni = {
            let s = str_or(&g("sni"), "");
            if !s.is_empty() {
                s
            } else {
                let h = str_or(&g("host"), "");
                if !h.is_empty() {
                    h
                } else {
                    str_or(&g("add"), "")
                }
            }
        };
        let tq: Vec<(String, String)> = if sni.is_empty() {
            Vec::new()
        } else {
            vec![("sni".to_string(), sni)]
        };
        out.insert("tls".into(), tls_block(&tq, ""));
    }
    Ok(Value::Object(out))
}

fn parse_trojan(link: &str) -> Result<Value, String> {
    let u = urlsplit(link)?;
    let q = qs_parse(&u.query);
    let mut out = Map::new();
    out.insert("type".into(), json!("trojan"));
    out.insert("server".into(), json!(u.hostname));
    out.insert("server_port".into(), json!(u.port.unwrap_or(443)));
    out.insert("password".into(), json!(unquote(&u.username)));
    out.insert("tls".into(), tls_block(&q, &u.hostname));
    if let Some(tr) = transport(&q) {
        out.insert("transport".into(), tr);
    }
    Ok(Value::Object(out))
}

fn parse_hy2(link: &str) -> Result<Value, String> {
    let u = urlsplit(link)?;
    let mut q = qs_parse(&u.query);
    // {**q, "alpn": q.get("alpn") or "h3"}
    let alpn = qs_get(&q, "alpn").unwrap_or_else(|| "h3".to_string());
    if let Some(e) = q.iter_mut().find(|(k, _)| k == "alpn") {
        e.1 = alpn.clone();
    } else {
        q.push(("alpn".to_string(), alpn));
    }
    let mut password = unquote(&u.username);
    if password.is_empty() {
        password = qs_get(&q, "auth").unwrap_or_default();
    }
    let mut out = Map::new();
    out.insert("type".into(), json!("hysteria2"));
    out.insert("server".into(), json!(u.hostname));
    out.insert("server_port".into(), json!(u.port.unwrap_or(443)));
    out.insert("password".into(), json!(password));
    out.insert("tls".into(), tls_block(&q, &u.hostname));
    if let Some(obfs_pw) = qs_get(&q, "obfs-password") {
        out.insert(
            "obfs".into(),
            json!({
                "type": qs_get(&q, "obfs").filter(|s| !s.is_empty()).unwrap_or_else(|| "salamander".to_string()),
                "password": obfs_pw,
            }),
        );
    }
    Ok(Value::Object(out))
}

fn parse_tuic(link: &str) -> Result<Value, String> {
    let u = urlsplit(link)?;
    let mut q = qs_parse(&u.query);
    let alpn = qs_get(&q, "alpn").unwrap_or_else(|| "h3".to_string());
    if let Some(e) = q.iter_mut().find(|(k, _)| k == "alpn") {
        e.1 = alpn.clone();
    } else {
        q.push(("alpn".to_string(), alpn));
    }
    let mut out = Map::new();
    out.insert("type".into(), json!("tuic"));
    out.insert("server".into(), json!(u.hostname));
    out.insert("server_port".into(), json!(u.port.unwrap_or(443)));
    out.insert("uuid".into(), json!(unquote(&u.username)));
    out.insert("password".into(), json!(unquote(&u.password)));
    out.insert(
        "congestion_control".into(),
        json!(qs_get(&q, "congestion_control").filter(|s| !s.is_empty()).unwrap_or_else(|| "bbr".to_string())),
    );
    out.insert("tls".into(), tls_block(&q, &u.hostname));
    if let Some(m) = qs_get(&q, "udp_relay_mode") {
        out.insert("udp_relay_mode".into(), json!(m));
    }
    Ok(Value::Object(out))
}

fn parse_socks_http(link: &str) -> Result<Value, String> {
    let u = urlsplit(link)?;
    let scheme = u.scheme.clone();
    let mut out = Map::new();
    if ["socks5", "socks5h", "socks4", "socks4a"].contains(&scheme.as_str()) {
        out.insert("type".into(), json!("socks"));
        out.insert("server".into(), json!(u.hostname));
        out.insert("server_port".into(), json!(u.port.unwrap_or(1080)));
        out.insert(
            "version".into(),
            json!(if scheme.starts_with("socks4") { "4" } else { "5" }),
        );
    } else {
        out.insert("type".into(), json!("http"));
        out.insert("server".into(), json!(u.hostname));
        out.insert("server_port".into(), json!(u.port.unwrap_or(8080)));
        if scheme == "https" {
            let q = qs_parse(&u.query);
            out.insert("tls".into(), tls_block(&q, &u.hostname));
        }
    }
    if !u.username.is_empty() {
        out.insert("username".into(), json!(unquote(&u.username)));
    }
    if !u.password.is_empty() {
        out.insert("password".into(), json!(unquote(&u.password)));
    }
    Ok(Value::Object(out))
}

fn parse_anytls(link: &str) -> Result<Value, String> {
    let u = urlsplit(link)?;
    let q = qs_parse(&u.query);
    let mut out = Map::new();
    out.insert("type".into(), json!("anytls"));
    out.insert("server".into(), json!(u.hostname));
    out.insert("server_port".into(), json!(u.port.unwrap_or(443)));
    out.insert("password".into(), json!(unquote(&u.username)));
    out.insert("tls".into(), tls_block(&q, &u.hostname));
    Ok(Value::Object(out))
}

/// 把一条分享链接解析成 sing-box 出站 dict（不含 tag）。失败 Err（中文说明）。
pub fn parse_proxy_link(link: &str) -> Result<Value, String> {
    let link = link.trim();
    if link.is_empty() {
        return Err("代理链接为空".to_string());
    }
    let scheme = if link.contains("://") {
        link.split("://").next().unwrap_or("").to_lowercase()
    } else {
        String::new()
    };
    let out = match scheme.as_str() {
        "ss" => parse_ss(link)?,
        "vless" => parse_vless(link)?,
        "vmess" => parse_vmess(link)?,
        "trojan" => parse_trojan(link)?,
        "hy2" | "hysteria2" => parse_hy2(link)?,
        "tuic" => parse_tuic(link)?,
        "anytls" => parse_anytls(link)?,
        "socks5" | "socks5h" | "socks4" | "socks4a" | "http" | "https" => {
            parse_socks_http(link)?
        }
        _ => {
            let shown = if scheme.is_empty() {
                crate::util::trunc(link, 16)
            } else {
                scheme.clone()
            };
            return Err(format!("不支持的代理协议：{}", shown));
        }
    };
    let server = out
        .get("server")
        .map(|v| str_or(v, ""))
        .unwrap_or_default();
    if server.is_empty() {
        return Err("代理链接缺少服务器地址".to_string());
    }
    Ok(out)
}

const ENCRYPTED_TYPES: [&str; 7] = [
    "shadowsocks",
    "vless",
    "vmess",
    "trojan",
    "hysteria2",
    "tuic",
    "anytls",
];

/// 只解析不拨测：{protocol, encrypted, server, server_port}。
pub fn link_info(link: &str) -> Result<Value, String> {
    let out = parse_proxy_link(link)?;
    let ptype = str_or(out.get("type").unwrap_or(&Value::Null), "");
    let encrypted = ENCRYPTED_TYPES.contains(&ptype.as_str())
        || (ptype == "http" && truthy(out.get("tls").unwrap_or(&Value::Null)));
    Ok(json!({
        "protocol": ptype,
        "encrypted": encrypted,
        "server": str_or(out.get("server").unwrap_or(&Value::Null), ""),
        "server_port": crate::util::py_int(out.get("server_port").unwrap_or(&Value::Null)).unwrap_or(0),
    }))
}

/// 组装完整的 sing-box 配置：本地 socks 入站 + 该出站 + DNS 双解析
/// （代理服务器域名走直连 DNS 先解出，防死锁）。
pub fn build_singbox_config(outbound: &Value, listen_port: i64) -> Value {
    let mut ob = outbound.as_object().cloned().unwrap_or_default();
    ob.insert("tag".into(), json!("proxy"));
    json!({
        "log": { "level": "warn", "timestamp": true },
        "dns": {
            "servers": [
                { "type": "https", "tag": "dns-remote", "server": "1.1.1.1", "detour": "proxy" },
                { "type": "udp", "tag": "dns-direct", "server": "223.5.5.5" },
            ],
            "final": "dns-remote",
        },
        "inbounds": [
            { "type": "socks", "tag": "in", "listen": "127.0.0.1", "listen_port": listen_port },
        ],
        "outbounds": [Value::Object(ob), { "type": "direct", "tag": "direct" }],
        "route": { "final": "proxy", "default_domain_resolver": "dns-direct" },
    })
}

// ---------------------------------------------------------------- 进程管理
pub struct ProxyError(pub String);

impl ProxyError {
    pub fn msg(&self) -> String {
        self.0.clone()
    }
}

pub fn wait_port(port: u16, timeout: Duration) -> bool {
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if TcpStream::connect_timeout(
            &format!("127.0.0.1:{}", port).parse().unwrap(),
            Duration::from_millis(500),
        )
        .is_ok()
        {
            return true;
        }
        std::thread::sleep(Duration::from_millis(150));
    }
    false
}

pub struct ProxyManager {
    procs: Mutex<HashMap<String, std::process::Child>>,
}

impl ProxyManager {
    pub fn new() -> Self {
        ProxyManager {
            procs: Mutex::new(HashMap::new()),
        }
    }

    fn cfg_path(&self, tap_id: &str) -> std::path::PathBuf {
        paths::run_dir().join(format!("{}.json", tap_id))
    }

    fn write_cfg(&self, tap_id: &str, cfg: &Value) -> std::path::PathBuf {
        paths::ensure_dirs();
        let p = self.cfg_path(tap_id);
        let text = serde_json::to_string_pretty(cfg).unwrap_or_default();
        let _ = std::fs::write(&p, text);
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = std::fs::set_permissions(&p, std::fs::Permissions::from_mode(0o600));
        }
        p
    }

    /// 用 sing-box check 校验配置，不通过抛 ProxyError。
    pub fn check_config(&self, outbound: &Value, listen_port: i64) -> Result<(), ProxyError> {
        let sb = paths::singbox_bin()
            .ok_or_else(|| ProxyError("找不到 sing-box 程序（应随安装包放在 bin/ 目录）".into()))?;
        let cfg = build_singbox_config(outbound, listen_port);
        paths::ensure_dirs();
        let tmp = paths::run_dir().join("_check.json");
        let _ = std::fs::write(
            &tmp,
            serde_json::to_string(&cfg).unwrap_or_default(),
        );
        let (rc, out, err_s) = procutil::run_capture(
            &sb.to_string_lossy(),
            &["check", "-c", &tmp.to_string_lossy()],
            Duration::from_secs(20),
        )
        .map_err(ProxyError)?;
        if rc != 0 {
            let text = strip_ansi(&format!("{}{}", err_s, out));
            let lines: Vec<&str> = text.trim().lines().collect();
            let last = lines.last().copied().unwrap_or("未知错误");
            return Err(ProxyError(format!("sing-box 配置校验失败：{}", last)));
        }
        Ok(())
    }

    fn start_locked(
        &self,
        tap_id: &str,
        cfg: &Value,
        port: i64,
    ) -> Result<(), ProxyError> {
        let sb = paths::singbox_bin()
            .ok_or_else(|| ProxyError("找不到 sing-box 程序".into()))?;
        let cfg_path = self.write_cfg(tap_id, cfg);
        let log = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(paths::logs_dir().join(format!("singbox-{}.log", tap_id)))
            .map_err(|e| ProxyError(e.to_string()))?;
        let log2 = log.try_clone().map_err(|e| ProxyError(e.to_string()))?;
        let mut cmd = Command::new(&sb);
        cmd.args(["run", "-c", &cfg_path.to_string_lossy()])
            .stdout(Stdio::from(log))
            .stderr(Stdio::from(log2));
        procutil::configure_spawn(&mut cmd, false);
        let proc = cmd.spawn().map_err(|e| ProxyError(e.to_string()))?;
        procutil::winjob_assign(&proc);
        let pid_rc = {
            self.procs.lock().unwrap().insert(tap_id.to_string(), proc);
            if wait_port(port as u16, Duration::from_secs(8)) {
                return Ok(());
            }
            // 未就绪：取退出码文本后停掉
            let mut procs = self.procs.lock().unwrap();
            if let Some(p) = procs.get_mut(tap_id) {
                procutil::poll_text(p)
            } else {
                "None".to_string()
            }
        };
        self.stop(tap_id);
        Err(ProxyError(format!(
            "sing-box 启动失败（端口 {} 未就绪，退出码 {}），详见日志 singbox-{}.log",
            port, pid_rc, tap_id
        )))
    }

    pub fn is_running(&self, tap_id: &str) -> bool {
        let mut procs = self.procs.lock().unwrap();
        match procs.get_mut(tap_id) {
            Some(p) => matches!(p.try_wait(), Ok(None)),
            None => false,
        }
    }

    pub fn ensure_running(
        &self,
        tap_id: &str,
        outbound: &Value,
        port: i64,
    ) -> Result<(), ProxyError> {
        if self.is_running(tap_id) {
            return Ok(());
        }
        self.check_config(outbound, port)?;
        self.start_locked(tap_id, &build_singbox_config(outbound, port), port)
    }

    /// 热切换：校验新配置 → 同端口重启 → 失败回滚旧配置。
    pub fn apply(
        &self,
        tap_id: &str,
        outbound: &Value,
        port: i64,
    ) -> Result<(), ProxyError> {
        self.check_config(outbound, port)?;
        let was_running = self.is_running(tap_id);
        let cfg_path = self.cfg_path(tap_id);
        let old_cfg: Option<Value> = if was_running && cfg_path.is_file() {
            crate::util::read_json(&cfg_path)
        } else {
            None
        };
        if was_running {
            self.stop(tap_id);
        }
        match self.start_locked(tap_id, &build_singbox_config(outbound, port), port) {
            Ok(()) => Ok(()),
            Err(e) => {
                if was_running && old_cfg.is_some() {
                    let _ = self.start_locked(tap_id, &old_cfg.unwrap(), port);
                    return Err(ProxyError("新代理启动失败，已回滚到原来的代理".into()));
                }
                Err(e)
            }
        }
    }

    pub fn stop(&self, tap_id: &str) {
        let mut proc = self.procs.lock().unwrap().remove(tap_id);
        if let Some(p) = proc.as_mut() {
            if matches!(p.try_wait(), Ok(None)) {
                procutil::terminate_child(p);
                if !procutil::wait_timeout(p, Duration::from_secs(5)) {
                    let _ = p.kill();
                }
            }
        }
    }

    pub fn stop_all(&self) {
        let ids: Vec<String> = self.procs.lock().unwrap().keys().cloned().collect();
        for id in ids {
            self.stop(&id);
        }
    }
}

// ---------------------------------------------------------------- 真实拨测
pub const GEO_URL: &str =
    "http://ip-api.com/json/?fields=status,message,query,countryCode,regionName,timezone";

pub fn strip_ansi(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut chars = s.chars().peekable();
    while let Some(c) = chars.next() {
        if c == '\x1b' {
            if chars.peek() == Some(&'[') {
                chars.next();
                for n in chars.by_ref() {
                    if n == 'm' {
                        break;
                    }
                }
                continue;
            }
        }
        out.push(c);
    }
    out
}

/// 把底层异常翻译成一行短中文（与现版 _short_error 规则一致）。
pub fn short_error(s: &str) -> String {
    let low = s.to_lowercase();
    if low.contains("timed out") || low.contains("timeout") {
        return "连接超时，服务器无响应".to_string();
    }
    if low.contains("refused") {
        return "服务器拒绝连接".to_string();
    }
    if low.contains("unreachable") {
        return "网络不可达".to_string();
    }
    if s.contains("502") || s.contains("503") || s.contains("407") {
        return "代理返回错误（可能密码或协议参数不对）".to_string();
    }
    if low.contains("handshake") || low.contains("eof") {
        return "握手失败（协议或密码参数可能不对）".to_string();
    }
    let flat = s.replace('\n', " ");
    crate::util::trunc(&flat, 48)
        .if_empty("未知错误")
        .to_string()
}

trait IfEmpty {
    fn if_empty(self, alt: &str) -> String;
}
impl IfEmpty for String {
    fn if_empty(self, alt: &str) -> String {
        if self.is_empty() {
            alt.to_string()
        } else {
            self
        }
    }
}

/// 经 HTTP 代理（或直连）发一个 GET，返回响应体。
/// proxy_port 有值时连本地代理、用绝对 URI 形式请求（mixed 入站）。
fn http_get_geo(proxy_port: Option<u16>, timeout: Duration) -> Result<Vec<u8>, String> {
    let (host, port, request) = match proxy_port {
        Some(pp) => (
            "127.0.0.1".to_string(),
            pp,
            format!(
                "GET {} HTTP/1.1\r\nHost: ip-api.com\r\nUser-Agent: CilantroTab\r\nAccept: */*\r\nConnection: close\r\n\r\n",
                GEO_URL
            ),
        ),
        None => (
            "ip-api.com".to_string(),
            80,
            "GET /json/?fields=status,message,query,countryCode,regionName,timezone HTTP/1.1\r\nHost: ip-api.com\r\nUser-Agent: CilantroTab\r\nAccept: */*\r\nConnection: close\r\n\r\n".to_string(),
        ),
    };
    let addr = format!("{}:{}", host, port);
    let sock_addr: std::net::SocketAddr = match addr.parse() {
        Ok(a) => a,
        Err(_) => {
            // 域名解析（直连 ip-api.com 时）
            use std::net::ToSocketAddrs;
            (host.as_str(), port)
                .to_socket_addrs()
                .map_err(|e| e.to_string())?
                .next()
                .ok_or_else(|| "无法解析主机".to_string())?
        }
    };
    let mut stream = TcpStream::connect_timeout(&sock_addr, timeout)
        .map_err(|e| format!("{} ({})", e, classify_io(&e)))?;
    let _ = stream.set_read_timeout(Some(timeout));
    let _ = stream.set_write_timeout(Some(timeout));
    stream
        .write_all(request.as_bytes())
        .map_err(|e| e.to_string())?;
    let mut raw = Vec::new();
    let mut buf = [0u8; 16384];
    loop {
        match stream.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => raw.extend_from_slice(&buf[..n]),
            Err(e) => {
                if raw.is_empty() {
                    return Err(format!("{} ({})", e, classify_io(&e)));
                }
                break;
            }
        }
    }
    let split = raw
        .windows(4)
        .position(|w| w == b"\r\n\r\n")
        .ok_or_else(|| "EOF：服务器未响应".to_string())?;
    let head = String::from_utf8_lossy(&raw[..split]).to_string();
    let status: u32 = head
        .split_whitespace()
        .nth(1)
        .and_then(|s| s.parse().ok())
        .unwrap_or(0);
    let body = &raw[split + 4..];
    let body = if head.to_lowercase().contains("transfer-encoding: chunked") {
        crate::cdp::decode_chunked_pub(body)
    } else {
        body.to_vec()
    };
    if status != 200 {
        return Err(format!("HTTP Error {}: Proxy CONNECT failed or error", status));
    }
    Ok(body)
}

fn classify_io(e: &std::io::Error) -> &'static str {
    use std::io::ErrorKind;
    match e.kind() {
        ErrorKind::TimedOut | ErrorKind::WouldBlock => "timed out",
        ErrorKind::ConnectionRefused => "refused",
        ErrorKind::ConnectionReset | ErrorKind::UnexpectedEof => "eof",
        _ => "",
    }
}

/// 直连查一次出口地理信息（无代理环境用），返回 proxycache 风格记录。
pub fn direct_geo(timeout: Duration) -> Result<Value, String> {
    let body = http_get_geo(None, timeout)?;
    let data: Value = serde_json::from_slice(&body).map_err(|e| e.to_string())?;
    Ok(data)
}

/// 真实拨测：临时起一个 sing-box（mixed 入站），经该代理查一次出口 IP。
/// 返回 {success, stage, error} 或 {success: true, ip, country, region, timezone}。
pub fn test_connection(outbound: &Value, timeout_secs: f64) -> Value {
    let sb = match paths::singbox_bin() {
        Some(p) => p,
        None => {
            return json!({ "success": false, "stage": "start", "error": "找不到 sing-box 程序" })
        }
    };
    paths::ensure_dirs();
    let port = crate::cdp::free_port();
    let mut cfg = build_singbox_config(outbound, port as i64);
    cfg["inbounds"][0]["type"] = json!("mixed");
    let tmp = paths::run_dir().join(format!("_test-{:?}.json", std::thread::current().id()));
    let _ = std::fs::write(&tmp, serde_json::to_string(&cfg).unwrap_or_default());
    let result = test_connection_inner(&sb, &tmp, port, timeout_secs);
    let _ = std::fs::remove_file(&tmp);
    result
}

fn test_connection_inner(
    sb: &std::path::Path,
    tmp: &std::path::Path,
    port: u16,
    timeout_secs: f64,
) -> Value {
    let (rc, out, err_s) = match procutil::run_capture(
        &sb.to_string_lossy(),
        &["check", "-c", &tmp.to_string_lossy()],
        Duration::from_secs(20),
    ) {
        Ok(v) => v,
        Err(e) => return json!({ "success": false, "stage": "config", "error": e }),
    };
    if rc != 0 {
        let text = strip_ansi(&format!("{}{}", err_s, out));
        let lines: Vec<&str> = text.trim().lines().collect();
        let last = lines.last().copied().unwrap_or("未知错误");
        let last = crate::util::trunc(last, 60);
        return json!({ "success": false, "stage": "config", "error": format!("配置不合法：{}", last) });
    }
    let log_path = paths::logs_dir().join("singbox-test.log");
    let log_pos = std::fs::metadata(&log_path).map(|m| m.len()).unwrap_or(0);
    let log_file = match std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_path)
    {
        Ok(f) => f,
        Err(e) => return json!({ "success": false, "stage": "start", "error": e.to_string() }),
    };
    let log2 = match log_file.try_clone() {
        Ok(f) => f,
        Err(e) => return json!({ "success": false, "stage": "start", "error": e.to_string() }),
    };
    let mut cmd = Command::new(sb);
    cmd.args(["run", "-c", &tmp.to_string_lossy()])
        .stdout(Stdio::from(log_file))
        .stderr(Stdio::from(log2));
    procutil::configure_spawn(&mut cmd, false);
    let mut proc = match cmd.spawn() {
        Ok(p) => p,
        Err(e) => return json!({ "success": false, "stage": "start", "error": e.to_string() }),
    };
    procutil::winjob_assign(&proc);
    let finish = |proc: &mut std::process::Child, v: Value| -> Value {
        if matches!(proc.try_wait(), Ok(None)) {
            procutil::terminate_child(proc);
            if !procutil::wait_timeout(proc, Duration::from_secs(3)) {
                let _ = proc.kill();
            }
        }
        v
    };
    if !wait_port(port, Duration::from_secs(6)) {
        return finish(
            &mut proc,
            json!({ "success": false, "stage": "start", "error": "本地代理启动失败" }),
        );
    }
    let body = match http_get_geo(Some(port), Duration::from_secs_f64(timeout_secs)) {
        Ok(b) => b,
        Err(e) => {
            let mut err = short_error(&e);
            // 附 sing-box 日志里最后一条 error 摘要
            if let Ok(content) = std::fs::read(&log_path) {
                let tail = if (log_pos as usize) < content.len() {
                    &content[log_pos as usize..]
                } else {
                    &[]
                };
                let text = String::from_utf8_lossy(tail).to_string();
                let errs: Vec<String> = text
                    .lines()
                    .filter(|l| l.to_lowercase().contains("error"))
                    .map(|l| strip_ansi(l).trim().to_string())
                    .collect();
                if let Some(last) = errs.last() {
                    let chars: Vec<char> = last.chars().collect();
                    let tail90: String = chars[chars.len().saturating_sub(90)..].iter().collect();
                    err += &format!("（sing-box：{}）", tail90);
                }
            }
            return finish(
                &mut proc,
                json!({ "success": false, "stage": "connect", "error": err }),
            );
        }
    };
    let data: Value = serde_json::from_slice(&body).unwrap_or(Value::Null);
    let v = if data.get("status").and_then(|v| v.as_str()) == Some("success") {
        json!({
            "success": true,
            "ip": str_or(data.get("query").unwrap_or(&Value::Null), ""),
            "country": str_or(data.get("countryCode").unwrap_or(&Value::Null), ""),
            "region": str_or(data.get("regionName").unwrap_or(&Value::Null), ""),
            "timezone": str_or(data.get("timezone").unwrap_or(&Value::Null), ""),
        })
    } else {
        let msg = str_or(data.get("message").unwrap_or(&Value::Null), "未知原因");
        json!({
            "success": false, "stage": "connect",
            "error": format!("查询失败：{}", crate::util::trunc(&msg, 40)),
        })
    };
    finish(&mut proc, v)
}

/// 解析代理链接并真实拨测一次（跟随代理解析用）。
pub fn geo_via_proxy(proxy_text: &str) -> Result<Value, String> {
    let text = proxy_text.trim();
    if text.is_empty() {
        return Ok(json!({ "success": false, "stage": "config", "error": "未填代理" }));
    }
    let outbound = parse_proxy_link(text)?;
    Ok(test_connection(&outbound, 10.0))
}

/// 出口国家 -> 常用语言（跟随代理/体检对齐共用同一张表）。
pub fn country_locale(cc: &str) -> Option<&'static str> {
    Some(match cc {
        "US" => "en-US",
        "GB" => "en-GB",
        "SG" => "en-SG",
        "JP" => "ja-JP",
        "KR" => "ko-KR",
        "DE" => "de-DE",
        "FR" => "fr-FR",
        "CN" => "zh-CN",
        "TW" => "zh-TW",
        "HK" => "zh-TW",
        "ES" => "es-ES",
        "BR" => "pt-BR",
        "RU" => "ru-RU",
        "TH" => "th-TH",
        "VN" => "vi-VN",
        "ID" => "id-ID",
        "MY" => "ms-MY",
        "IT" => "it-IT",
        "NL" => "nl-NL",
        "TR" => "tr-TR",
        "SA" => "ar-SA",
        "AE" => "ar-SA",
        _ => return None,
    })
}

