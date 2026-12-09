//! 带测速与断点续传的下载器，与现版 dlutil.py 规则一致：
//! 起步宽限 GRACE 秒不判定；之后最近 WINDOW 秒平均速度低于 MIN_SPEED
//! 抛 TooSlow，由调用方切换下载源（.part 保留续传）。

use std::io::Read;
use std::path::Path;
use std::time::Instant;

pub const MIN_SPEED: u64 = 100 * 1024; // 100 KB/s
pub const WINDOW: f64 = 5.0;
pub const GRACE: f64 = 5.0;
const CHUNK: usize = 1 << 15; // 32KB

#[derive(Debug)]
pub struct TooSlow(pub String);

impl std::fmt::Display for TooSlow {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}", self.0)
    }
}

pub enum DlError {
    TooSlow(String),
    Other(String),
}

impl DlError {
    pub fn message(&self) -> String {
        match self {
            DlError::TooSlow(m) => m.clone(),
            DlError::Other(m) => m.clone(),
        }
    }
    pub fn is_too_slow(&self) -> bool {
        matches!(self, DlError::TooSlow(_))
    }
}

/// 下载 url 到 part（支持 Range 断点续传），返回总字节数。
/// on_progress(received, total, speed_bps) 每块回调。
pub fn download(
    url: &str,
    part: &Path,
    total_expected: u64,
    on_progress: &mut dyn FnMut(u64, u64, u64),
    check_speed: bool,
    ua: &str,
) -> Result<u64, DlError> {
    let mut received: u64 = std::fs::metadata(part).map(|m| m.len()).unwrap_or(0);
    if total_expected > 0 && received > total_expected {
        let _ = std::fs::remove_file(part);
        received = 0;
    }
    let client = reqwest::blocking::Client::builder()
        .timeout(std::time::Duration::from_secs(120))
        .connect_timeout(std::time::Duration::from_secs(30))
        .build()
        .map_err(|e| DlError::Other(e.to_string()))?;
    let mut req = client.get(url).header("User-Agent", ua);
    if received > 0 {
        req = req.header("Range", format!("bytes={}-", received));
    }
    let mut resp = req
        .send()
        .map_err(|e| DlError::Other(e.to_string()))?;
    let status = resp.status().as_u16();
    if !(200..300).contains(&status) {
        return Err(DlError::Other(format!("HTTP 错误：{}", status)));
    }
    if received > 0 && status != 206 {
        received = 0;
    }
    let content_len: u64 = resp
        .headers()
        .get(reqwest::header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|s| s.parse().ok())
        .unwrap_or(0);
    let total = if total_expected > 0 {
        total_expected
    } else {
        received + content_len
    };
    use std::io::Write;
    let mut file = if received > 0 {
        std::fs::OpenOptions::new()
            .append(true)
            .open(part)
            .map_err(|e| DlError::Other(e.to_string()))?
    } else {
        std::fs::File::create(part).map_err(|e| DlError::Other(e.to_string()))?
    };
    let start = Instant::now();
    let mut samples: Vec<(f64, u64)> = vec![(0.0, received)];
    on_progress(received, total, 0);
    let mut buf = vec![0u8; CHUNK];
    loop {
        let n = match resp.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => n,
            Err(e) => return Err(DlError::Other(e.to_string())),
        };
        file.write_all(&buf[..n])
            .map_err(|e| DlError::Other(e.to_string()))?;
        received += n as u64;
        let now = start.elapsed().as_secs_f64();
        samples.push((now, received));
        let cutoff = now - WINDOW;
        while samples.len() > 2 && samples[1].0 < cutoff {
            samples.remove(0);
        }
        let (t0, b0) = samples[0];
        let span = now - t0;
        let speed: u64 = if span > 0.2 {
            ((received - b0) as f64 / span) as u64
        } else {
            0
        };
        on_progress(received, total, speed);
        if check_speed && now > GRACE && span >= WINDOW * 0.9 && speed < MIN_SPEED {
            return Err(DlError::TooSlow(format!(
                "速度过慢（约 {} KB/s）",
                speed / 1024
            )));
        }
    }
    drop(file);
    if total_expected > 0 && received != total_expected {
        return Err(DlError::Other(format!(
            "下载不完整：{}/{} 字节",
            received, total_expected
        )));
    }
    Ok(received)
}
