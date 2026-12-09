//! 极简 CDP（Chrome DevTools Protocol）客户端：WebSocket 用 tungstenite，
//! /json/* 探测用裸 TcpStream。行为与现版 cdp.py 对齐：
//! wait_ready 轮询 /json/list（0.25 秒间隔）、call 按 id 等响应、
//! Storage.getCookies / setCookies 的字段映射、Browser.close 优雅退出。

use serde_json::{json, Map, Value};
use std::io::{Read, Write};
use std::net::TcpStream;
use std::time::Duration;

pub fn free_port() -> u16 {
    std::net::TcpListener::bind(("127.0.0.1", 0))
        .and_then(|l| l.local_addr())
        .map(|a| a.port())
        .unwrap_or(0)
}

pub fn port_free(port: u16) -> bool {
    std::net::TcpListener::bind(("127.0.0.1", port)).is_ok()
}

/// 优先用 want（环境的固定端口）；为 0 或已被占用时随机分配一个空闲口。
pub fn pick_port(want: i64) -> u16 {
    if want > 0 && want <= 65535 && port_free(want as u16) {
        return want as u16;
    }
    free_port()
}

/// 对 127.0.0.1 发一个 HTTP GET，返回 (状态码, 响应体)。
/// 按 Content-Length / chunked 读满响应体：调试口的 HTTP 服务不一定
/// 主动断开连接，不能等 read_to_end 的 EOF（会误判未就绪）。
pub fn http_get_local(port: u16, path: &str, timeout: Duration) -> Option<(u16, Vec<u8>)> {
    let addr = std::net::SocketAddr::from(([127, 0, 0, 1], port));
    let mut stream = TcpStream::connect_timeout(&addr, timeout).ok()?;
    let _ = stream.set_read_timeout(Some(timeout));
    let _ = stream.set_write_timeout(Some(timeout));
    let req = format!(
        "GET {} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nConnection: close\r\n\r\n",
        path, port
    );
    stream.write_all(req.as_bytes()).ok()?;
    let mut raw = Vec::new();
    let mut buf = [0u8; 8192];
    let mut split: Option<usize> = None;
    let mut content_len: Option<usize> = None;
    let mut chunked = false;
    loop {
        if let Some(sp) = split {
            let have = raw.len() - (sp + 4);
            if chunked {
                if raw[sp + 4..].windows(5).any(|w| w == b"0\r\n\r\n") {
                    break;
                }
            } else if let Some(cl) = content_len {
                if have >= cl {
                    break;
                }
            }
        }
        match stream.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => {
                raw.extend_from_slice(&buf[..n]);
                if split.is_none() {
                    if let Some(sp) = raw.windows(4).position(|w| w == b"\r\n\r\n") {
                        split = Some(sp);
                        let head = String::from_utf8_lossy(&raw[..sp]).to_lowercase();
                        chunked = head.contains("transfer-encoding: chunked");
                        for line in head.lines() {
                            if let Some(v) = line.strip_prefix("content-length:") {
                                content_len = v.trim().parse().ok();
                            }
                        }
                    }
                }
            }
            Err(_) => {
                if split.is_some() {
                    break; // 已有响应头：超时也按已收到的数据处理
                }
                return None;
            }
        }
    }
    let sp = split?;
    let head = String::from_utf8_lossy(&raw[..sp]).to_string();
    let status: u16 = head
        .split_whitespace()
        .nth(1)
        .and_then(|s| s.parse().ok())
        .unwrap_or(0);
    let body = raw[sp + 4..].to_vec();
    if chunked {
        return Some((status, decode_chunked(&body)));
    }
    Some((status, body))
}

pub fn decode_chunked_pub(data: &[u8]) -> Vec<u8> {
    decode_chunked(data)
}

fn decode_chunked(data: &[u8]) -> Vec<u8> {
    let mut out = Vec::new();
    let mut rest = data;
    loop {
        let nl = match rest.windows(2).position(|w| w == b"\r\n") {
            Some(p) => p,
            None => break,
        };
        let size_str = String::from_utf8_lossy(&rest[..nl]).to_string();
        let size = usize::from_str_radix(size_str.trim().split(';').next().unwrap_or("0"), 16)
            .unwrap_or(0);
        if size == 0 {
            break;
        }
        let start = nl + 2;
        if rest.len() < start + size {
            out.extend_from_slice(&rest[start..]);
            break;
        }
        out.extend_from_slice(&rest[start..start + size]);
        let next = start + size;
        rest = if rest.len() >= next + 2 {
            &rest[next + 2..]
        } else {
            &rest[rest.len()..]
        };
    }
    out
}

pub fn http_get_json_local(port: u16, path: &str, timeout: Duration) -> Option<Value> {
    let (status, body) = http_get_local(port, path, timeout)?;
    if status != 200 {
        return None;
    }
    serde_json::from_slice(&body).ok()
}

/// 轮询 /json/list 直到 200（0.25 秒间隔），与现版 wait_ready 对齐。
pub fn wait_ready(port: u16, tries: u32) -> bool {
    for _ in 0..tries {
        if let Some((status, _)) = http_get_local(port, "/json/list", Duration::from_secs(2)) {
            if status == 200 {
                return true;
            }
        }
        std::thread::sleep(Duration::from_millis(250));
    }
    false
}

type Ws = tungstenite::WebSocket<TcpStream>;

fn ws_connect(ws_url: &str, timeout: Duration) -> Result<Ws, String> {
    // ws_url 形如 ws://127.0.0.1:PORT/devtools/page/XXX
    let rest = ws_url.strip_prefix("ws://").unwrap_or(ws_url);
    let hostport = rest.split('/').next().unwrap_or(rest);
    let mut hp = hostport.split(':');
    let host = hp.next().unwrap_or("127.0.0.1");
    let port: u16 = hp.next().and_then(|p| p.parse().ok()).unwrap_or(0);
    let addr: std::net::SocketAddr = format!("{}:{}", host, port)
        .parse()
        .map_err(|_| "地址无效".to_string())?;
    let stream = TcpStream::connect_timeout(&addr, timeout).map_err(|e| e.to_string())?;
    let _ = stream.set_read_timeout(Some(timeout));
    let _ = stream.set_write_timeout(Some(timeout));
    let (ws, _resp) = tungstenite::client::client(ws_url, stream)
        .map_err(|e| format!("WebSocket 握手失败：{}", e))?;
    Ok(ws)
}

pub struct Cdp {
    pub port: u16,
    timeout: Duration,
    ws: Option<Ws>,
    seq: u64,
}

impl Cdp {
    pub fn new(port: u16) -> Self {
        Cdp {
            port,
            timeout: Duration::from_secs(10),
            ws: None,
            seq: 0,
        }
    }

    fn page_ws_url(&self) -> Result<String, String> {
        let targets = http_get_json_local(self.port, "/json/list", self.timeout)
            .ok_or_else(|| "找不到页面调试目标".to_string())?;
        if let Some(arr) = targets.as_array() {
            for t in arr {
                if t.get("type").and_then(|v| v.as_str()) == Some("page") {
                    if let Some(u) = t.get("webSocketDebuggerUrl").and_then(|v| v.as_str()) {
                        if !u.is_empty() {
                            return Ok(u.to_string());
                        }
                    }
                }
            }
        }
        Err("找不到页面调试目标".to_string())
    }

    pub fn connect(&mut self) -> Result<(), String> {
        let url = self.page_ws_url()?;
        self.ws = Some(ws_connect(&url, self.timeout)?);
        Ok(())
    }

    /// 发送一条 CDP 命令并等对应 id 的响应；返回 result 对象。
    pub fn call(&mut self, method: &str, params: Option<Value>) -> Result<Value, String> {
        if self.ws.is_none() {
            self.connect()?;
        }
        self.seq += 1;
        let mid = self.seq;
        let payload = json!({
            "id": mid, "method": method,
            "params": params.unwrap_or_else(|| Value::Object(Map::new())),
        });
        let ws = self.ws.as_mut().unwrap();
        ws.send(tungstenite::Message::Text(payload.to_string().into()))
            .map_err(|e| e.to_string())?;
        loop {
            let msg = ws.read().map_err(|e| e.to_string())?;
            let text = match msg {
                tungstenite::Message::Text(t) => t.to_string(),
                tungstenite::Message::Binary(b) => String::from_utf8_lossy(&b).to_string(),
                tungstenite::Message::Close(_) => return Err("对方关闭了连接".to_string()),
                _ => continue,
            };
            let v: Value = match serde_json::from_str(&text) {
                Ok(v) => v,
                Err(_) => continue,
            };
            if v.get("id").and_then(|i| i.as_u64()) != Some(mid) {
                continue; // 事件通知，跳过
            }
            if let Some(e) = v.get("error") {
                return Err(format!("{} 失败：{}", method, e));
            }
            return Ok(v.get("result").cloned().unwrap_or(json!({})));
        }
    }

    pub fn close(&mut self) {
        if let Some(mut ws) = self.ws.take() {
            let _ = ws.close(None);
        }
    }
}

/// 请浏览器优雅退出（Browser.close 会把 Cookie 等存储刷盘）。
pub fn close_browser(port: u16) -> bool {
    let ver = match http_get_json_local(port, "/json/version", Duration::from_secs(3)) {
        Some(v) => v,
        None => return false,
    };
    let url = match ver.get("webSocketDebuggerUrl").and_then(|v| v.as_str()) {
        Some(u) if !u.is_empty() => u.to_string(),
        _ => return false,
    };
    let mut ws = match ws_connect(&url, Duration::from_secs(3)) {
        Ok(w) => w,
        Err(_) => return false,
    };
    let ok = ws
        .send(tungstenite::Message::Text(
            json!({"id": 1, "method": "Browser.close"}).to_string().into(),
        ))
        .is_ok();
    let _ = ws.read(); // 等一下响应（失败无所谓）
    let _ = ws.close(None);
    ok
}

/// 抓取整个浏览器（全部域名）的 Cookie，字段集合与现版一致。
pub fn get_cookies(port: u16) -> Result<Vec<Value>, String> {
    let mut cdp = Cdp::new(port);
    let result = cdp.call("Storage.getCookies", None);
    cdp.close();
    let result = result?;
    let mut out = Vec::new();
    if let Some(arr) = result.get("cookies").and_then(|v| v.as_array()) {
        for c in arr {
            let g = |k: &str| c.get(k).cloned().unwrap_or(Value::Null);
            let p0 = crate::util::str_or(&g("path"), "");
            let path_v = if p0.is_empty() { "/".to_string() } else { p0 };
            let s0 = crate::util::str_or(&g("sameSite"), "");
            let same_v = if s0.is_empty() {
                "unspecified".to_string()
            } else {
                s0
            };
            out.push(json!({
                "name": crate::util::str_or(&g("name"), ""),
                "value": crate::util::str_or(&g("value"), ""),
                "domain": crate::util::str_or(&g("domain"), ""),
                "path": path_v,
                "httpOnly": crate::util::truthy(&g("httpOnly")),
                "secure": crate::util::truthy(&g("secure")),
                "session": crate::util::truthy(&g("session")),
                "expires": c.get("expires").cloned().unwrap_or(json!(-1)),
                "sameSite": same_v,
            }));
        }
    }
    Ok(out)
}

/// 把 Cookie 注入浏览器，返回成功写入的条数。
pub fn set_cookies(port: u16, cookies: &[Value]) -> Result<usize, String> {
    let mut params_list: Vec<Value> = Vec::new();
    for c in cookies {
        let g = |k: &str| c.get(k).cloned().unwrap_or(Value::Null);
        let name = crate::util::str_or(&g("name"), "");
        if name.is_empty() {
            continue;
        }
        let p0 = crate::util::str_or(&g("path"), "");
        let path_v = if p0.is_empty() { "/".to_string() } else { p0 };
        let mut item = json!({
            "name": name,
            "value": crate::util::str_or(&g("value"), ""),
            "domain": crate::util::str_or(&g("domain"), ""),
            "path": path_v,
            "secure": crate::util::truthy(&g("secure")),
            "httpOnly": crate::util::truthy(&g("httpOnly")),
        });
        if let Some(exp) = c.get("expires").and_then(|v| v.as_f64()) {
            if exp > 0.0 {
                item.as_object_mut()
                    .unwrap()
                    .insert("expires".into(), json!(exp));
            }
        }
        let same = crate::util::str_or(&g("sameSite"), "");
        if ["Strict", "Lax", "None"].contains(&same.as_str()) {
            item.as_object_mut()
                .unwrap()
                .insert("sameSite".into(), json!(same));
        }
        params_list.push(item);
    }
    if params_list.is_empty() {
        return Ok(0);
    }
    let n = params_list.len();
    let mut cdp = Cdp::new(port);
    let r = cdp.call("Storage.setCookies", Some(json!({ "cookies": params_list })));
    cdp.close();
    r?;
    Ok(n)
}
