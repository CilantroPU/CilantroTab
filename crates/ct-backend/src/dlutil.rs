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

#[derive(Debug)]
pub enum DlError {
    TooSlow(String),
    Cancelled,
    Other(String),
}

impl DlError {
    pub fn message(&self) -> String {
        match self {
            DlError::TooSlow(m) => m.clone(),
            DlError::Cancelled => "已停止".to_string(),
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
        remove_part_and_meta(part);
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

// ------------------------------------------------------------ 分段多连接下载
// 固定 8MB 分块 + .part.meta 位图记录已完成块，4 连接并行 Range 拉取。
// 停止/切源后凭位图续传，不从头；旧版单连接 .part（连续前缀）自动折算。

pub const SEG_CHUNK: u64 = 8 * 1024 * 1024;
pub const SEG_WORKERS: usize = 4;

fn meta_path(part: &Path) -> std::path::PathBuf {
    let mut s = part.as_os_str().to_os_string();
    s.push(".meta");
    std::path::PathBuf::from(s)
}

/// 丢弃下载残片时连带删位图：只删 .part 留下全 1 位图的话，下次分段
/// 下载会把稀疏零文件当已下完，哈希永远不过、切源也救不回来。
/// 哈希/大小校验失败、残片超长等「整文件作废」路径都走这里。
pub fn remove_part_and_meta(part: &Path) {
    let _ = std::fs::remove_file(part);
    let _ = std::fs::remove_file(meta_path(part));
}

fn save_meta(part: &Path, total: u64, done: &[bool]) {
    let bits: String = done.iter().map(|d| if *d { '1' } else { '0' }).collect();
    let _ = std::fs::write(meta_path(part), format!("{} {} {}", total, SEG_CHUNK, bits));
}

fn load_meta(part: &Path, total: u64, nchunks: usize) -> Vec<bool> {
    let len = std::fs::metadata(part).map(|m| m.len()).unwrap_or(0);
    // 位图只在 .part 还在且长度与预分配一致时可信；.part 已被丢弃
    // （如旧版哈希失败只删 .part）时残留位图作废，否则会毒化续传。
    if len == total {
        if let Ok(text) = std::fs::read_to_string(meta_path(part)) {
            let f: Vec<&str> = text.split_whitespace().collect();
            if f.len() == 3 && f[0].parse::<u64>().ok() == Some(total)
                && f[1].parse::<u64>().ok() == Some(SEG_CHUNK) && f[2].len() == nchunks {
                return f[2].chars().map(|c| c == '1').collect();
            }
        }
    }
    // 无可信位图：旧单连接前缀折算，完整落入文件长度的块视为完成；
    // 残片超长不是合法前缀，整文件不认。
    if len > total {
        return vec![false; nchunks];
    }
    (0..nchunks).map(|i| {
        let end = ((i as u64 + 1) * SEG_CHUNK).min(total);
        end <= len
    }).collect()
}

fn write_at(file: &std::fs::File, buf: &[u8], offset: u64) -> std::io::Result<()> {
    #[cfg(unix)]
    { std::os::unix::fs::FileExt::write_all_at(file, buf, offset) }
    #[cfg(windows)]
    { std::os::windows::fs::FileExt::seek_write(file, buf, offset).map(|_| ()) }
}

/// 分段下载。cancel 置位后尽快返回 Cancelled（位图已落盘，可续传）。
pub fn download_segmented(
    url: &str,
    part: &Path,
    total: u64,
    on_progress: &mut dyn FnMut(u64, u64, u64),
    check_speed: bool,
    ua: &str,
    cancel: &std::sync::atomic::AtomicBool,
) -> Result<u64, DlError> {
    use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
    use std::sync::{Arc, Mutex};
    if total == 0 {
        return download(url, part, total, on_progress, check_speed, ua);
    }
    let nchunks = ((total + SEG_CHUNK - 1) / SEG_CHUNK) as usize;
    let done = Arc::new(Mutex::new(load_meta(part, total, nchunks)));
    let received = Arc::new(AtomicU64::new(
        done.lock().unwrap().iter().enumerate()
            .filter(|(_, d)| **d)
            .map(|(i, _)| ((i as u64 + 1) * SEG_CHUNK).min(total) - i as u64 * SEG_CHUNK)
            .sum(),
    ));
    // 预分配文件长度（稀疏），各连接按偏移写。
    {
        let f = std::fs::OpenOptions::new().create(true).write(true).open(part)
            .map_err(|e| DlError::Other(e.to_string()))?;
        if f.metadata().map(|m| m.len()).unwrap_or(0) != total {
            f.set_len(total).map_err(|e| DlError::Other(e.to_string()))?;
        }
    }
    save_meta(part, total, &done.lock().unwrap());
    let next = Arc::new(std::sync::atomic::AtomicUsize::new(0));
    let failed = Arc::new(Mutex::new(String::new()));
    let too_slow = Arc::new(AtomicBool::new(false));
    let start = Instant::now();
    let base = received.load(Ordering::SeqCst);
    on_progress(base, total, 0);

    let mut handles = Vec::new();
    for _ in 0..SEG_WORKERS.min(nchunks.max(1)) {
        let (done, received, next, failed) = (done.clone(), received.clone(), next.clone(), failed.clone());
        let url = url.to_string();
        let part = part.to_path_buf();
        let ua = ua.to_string();
        // cancel 借用跨线程：用裸指针传递，调用方保证下载期间存活（join 后才返回）。
        let cancel_ptr = cancel as *const AtomicBool as usize;
        handles.push(std::thread::spawn(move || {
            let cancel = unsafe { &*(cancel_ptr as *const AtomicBool) };
            let client = match reqwest::blocking::Client::builder()
                .timeout(std::time::Duration::from_secs(120))
                .connect_timeout(std::time::Duration::from_secs(30)).build() {
                Ok(c) => c, Err(e) => { *failed.lock().unwrap() = e.to_string(); return; }
            };
            let file = match std::fs::OpenOptions::new().write(true).open(&part) {
                Ok(f) => f, Err(e) => { *failed.lock().unwrap() = e.to_string(); return; }
            };
            loop {
                if cancel.load(Ordering::SeqCst) { return; }
                let i = next.fetch_add(1, Ordering::SeqCst);
                if i >= nchunks { return; }
                if done.lock().unwrap()[i] { continue; }
                let begin = i as u64 * SEG_CHUNK;
                let end = ((i as u64 + 1) * SEG_CHUNK).min(total) - 1;
                let mut resp = match client.get(&url).header("User-Agent", &ua)
                    .header("Range", format!("bytes={}-{}", begin, end)).send() {
                    Ok(r) => r,
                    Err(e) => { *failed.lock().unwrap() = e.to_string(); return; }
                };
                if resp.status().as_u16() != 206 {
                    *failed.lock().unwrap() = format!("HTTP 错误：{}（源不支持分段）", resp.status().as_u16());
                    return;
                }
                let mut buf = vec![0u8; CHUNK];
                let mut off = begin;
                let mut ok = true;
                loop {
                    if cancel.load(Ordering::SeqCst) { return; }
                    match resp.read(&mut buf) {
                        Ok(0) => break,
                        Ok(n) => {
                            if write_at(&file, &buf[..n], off).is_err() { ok = false; break; }
                            off += n as u64;
                            received.fetch_add(n as u64, Ordering::SeqCst);
                        }
                        Err(e) => { *failed.lock().unwrap() = e.to_string(); return; }
                    }
                }
                if ok && off == end + 1 {
                    let mut d = done.lock().unwrap();
                    d[i] = true;
                    save_meta(&part, total, &d);
                } else if ok {
                    *failed.lock().unwrap() = "分段下载不完整".to_string();
                    return;
                }
            }
        }));
    }
    // 主线程汇报进度并判速；worker 全部结束或取消/过慢时收尾。
    let mut samples: Vec<(f64, u64)> = vec![(0.0, base)];
    loop {
        std::thread::sleep(std::time::Duration::from_millis(300));
        let r = received.load(Ordering::SeqCst).min(total);
        let now = start.elapsed().as_secs_f64();
        samples.push((now, r));
        let cutoff = now - WINDOW;
        while samples.len() > 2 && samples[1].0 < cutoff { samples.remove(0); }
        let (t0, b0) = samples[0];
        let span = now - t0;
        let speed = if span > 0.2 { ((r.saturating_sub(b0)) as f64 / span) as u64 } else { 0 };
        on_progress(r, total, speed);
        if check_speed && now > GRACE && span >= WINDOW * 0.9 && speed < MIN_SPEED
            && !cancel.load(Ordering::SeqCst) {
            too_slow.store(true, Ordering::SeqCst);
            // 借 cancel 通道停 worker，但对外报 TooSlow；调用方随后清标志。
            cancel.store(true, Ordering::SeqCst);
        }
        if handles.iter().all(|h| h.is_finished()) { break; }
    }
    for h in handles { let _ = h.join(); }
    save_meta(part, total, &done.lock().unwrap());
    if too_slow.load(Ordering::SeqCst) {
        cancel.store(false, Ordering::SeqCst);
        return Err(DlError::TooSlow("速度过慢".to_string()));
    }
    if cancel.load(Ordering::SeqCst) {
        return Err(DlError::Cancelled);
    }
    let err = failed.lock().unwrap().clone();
    if !err.is_empty() { return Err(DlError::Other(err)); }
    if done.lock().unwrap().iter().all(|d| *d) {
        let _ = std::fs::remove_file(meta_path(part));
        on_progress(total, total, 0);
        return Ok(total);
    }
    Err(DlError::Other("下载不完整".to_string()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read as _, Write as _};
    fn range_server(data: Vec<u8>) -> String {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = listener.local_addr().unwrap();
        std::thread::spawn(move || {
            for stream in listener.incoming() {
                let mut s = match stream { Ok(s) => s, Err(_) => continue };
                let data = data.clone();
                std::thread::spawn(move || {
                    let mut req = [0u8; 4096];
                    let n = s.read(&mut req).unwrap_or(0);
                    let text = String::from_utf8_lossy(&req[..n]).to_string();
                    let (mut a, mut b) = (0usize, data.len() - 1);
                    for line in text.lines() {
                        if let Some(r) = line.to_lowercase().strip_prefix("range: bytes=") {
                            let mut it = r.trim().split('-');
                            a = it.next().unwrap_or("0").parse().unwrap_or(0);
                            if let Some(e) = it.next() { if !e.is_empty() { b = e.parse().unwrap_or(b); } }
                        }
                    }
                    let body = &data[a..=b.min(data.len() - 1)];
                    let head = format!("HTTP/1.1 206 Partial Content\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", body.len());
                    let _ = s.write_all(head.as_bytes());
                    let _ = s.write_all(body);
                });
            }
        });
        format!("http://{}/f.bin", addr)
    }
    #[test]
    fn segmented_download_and_resume() {
        let data: Vec<u8> = (0..(20 * 1024 * 1024 + 12345)).map(|i| (i % 251) as u8).collect();
        let url = range_server(data.clone());
        let dir = std::env::temp_dir().join(format!("ct-dl-test-{}", std::process::id()));
        let _ = std::fs::create_dir_all(&dir);
        let part = dir.join("f.bin.part");
        let cancel = std::sync::atomic::AtomicBool::new(true);
        // 预取消：应返回 Cancelled 且位图落盘
        let r = download_segmented(&url, &part, data.len() as u64, &mut |_, _, _| {}, false, "t", &cancel);
        assert!(matches!(r, Err(DlError::Cancelled)));
        cancel.store(false, std::sync::atomic::Ordering::SeqCst);
        let n = download_segmented(&url, &part, data.len() as u64, &mut |_, _, _| {}, false, "t", &cancel).unwrap();
        assert_eq!(n, data.len() as u64);
        assert_eq!(std::fs::read(&part).unwrap(), data);
        let _ = std::fs::remove_dir_all(&dir);
    }
    #[test]
    fn hash_failure_does_not_poison_resume() {
        // 坏源与好源同大小、内容不同：坏文件下完哈希必不过。
        let good: Vec<u8> = (0..(9 * 1024 * 1024 + 123)).map(|i| (i % 251) as u8).collect();
        let bad: Vec<u8> = good.iter().map(|b| b.wrapping_add(1)).collect();
        let bad_url = range_server(bad);
        let good_url = range_server(good.clone());
        let dir = std::env::temp_dir().join(format!("ct-dl-poison-{}", std::process::id()));
        let _ = std::fs::create_dir_all(&dir);
        let part = dir.join("f.bin.part");
        let cancel = std::sync::atomic::AtomicBool::new(false);
        let total = good.len() as u64;
        // 期望哈希按好文件算（写临时文件取 sha256_of）。
        let want_path = dir.join("want.bin");
        std::fs::write(&want_path, &good).unwrap();
        let want_sha = crate::util::sha256_of(&want_path);

        // 1) 坏源下载完成 → 哈希不符 → 按 kernel.rs 路径丢弃残片+位图。
        download_segmented(&bad_url, &part, total, &mut |_, _, _| {}, false, "t", &cancel).unwrap();
        assert_ne!(crate::util::sha256_of(&part), want_sha);
        remove_part_and_meta(&part);
        assert!(!part.exists());
        assert!(!meta_path(&part).exists());
        // 2) 切好源重下：必须真拉数据并通过哈希。
        download_segmented(&good_url, &part, total, &mut |_, _, _| {}, false, "t", &cancel).unwrap();
        assert_eq!(crate::util::sha256_of(&part), want_sha);
        assert_eq!(std::fs::read(&part).unwrap(), good);

        // 3) 旧毒化残留模拟：全 1 位图还在、.part 被单独删掉，
        //    重下也必须真拉数据，不能拿稀疏零文件充数。
        save_meta(&part, total, &vec![true; ((total + SEG_CHUNK - 1) / SEG_CHUNK) as usize]);
        std::fs::remove_file(&part).unwrap();
        download_segmented(&good_url, &part, total, &mut |_, _, _| {}, false, "t", &cancel).unwrap();
        assert_eq!(std::fs::read(&part).unwrap(), good);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
