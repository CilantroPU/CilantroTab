//! 与 Python 语义对齐的小工具：真值判断、int/float/str 转换、原子写文件。
//! 现版校验逻辑大量使用 `x or 默认值`、`int(x)`、`str(x)` 这类 Python 惯用法，
//! 这里逐一给出等价实现，保证校验结果与现版一致。

use serde_json::{Map, Value};
use std::path::Path;

/// Python 真值：None/False/0/0.0/空串/空列表/空字典为假，其余为真。
pub fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().map(|f| f != 0.0).unwrap_or(false),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

/// Python `int(v)`：失败返回 None。支持整数、浮点（截断）、整数串、布尔。
pub fn py_int(v: &Value) -> Option<i64> {
    match v {
        Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                Some(i)
            } else if let Some(u) = n.as_u64() {
                i64::try_from(u).ok()
            } else {
                n.as_f64().map(|f| f as i64)
            }
        }
        Value::String(s) => s.trim().parse::<i64>().ok(),
        Value::Bool(b) => Some(if *b { 1 } else { 0 }),
        _ => None,
    }
}

/// Python `int(v or 0)`，转换失败回 0。
pub fn py_int_or0(v: &Value) -> i64 {
    if truthy(v) {
        py_int(v).unwrap_or(0)
    } else {
        0
    }
}

/// Python `float(v)`：失败返回 None。
pub fn py_float(v: &Value) -> Option<f64> {
    match v {
        Value::Number(n) => n.as_f64(),
        Value::String(s) => s.trim().parse::<f64>().ok(),
        Value::Bool(b) => Some(if *b { 1.0 } else { 0.0 }),
        _ => None,
    }
}

fn fmt_f64_py(f: f64) -> String {
    if f.is_finite() && f == f.trunc() && f.abs() < 1e16 {
        format!("{:.1}", f)
    } else {
        format!("{}", f)
    }
}

/// Python `str(v)`（仅覆盖配置字段里现实出现的类型）。
pub fn py_str(v: &Value) -> String {
    match v {
        Value::String(s) => s.clone(),
        Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                i.to_string()
            } else if let Some(u) = n.as_u64() {
                u.to_string()
            } else {
                fmt_f64_py(n.as_f64().unwrap_or(0.0))
            }
        }
        Value::Bool(b) => if *b { "True" } else { "False" }.to_string(),
        Value::Null => "None".to_string(),
        other => serde_json::to_string(other).unwrap_or_default(),
    }
}

/// Python `str(v or default)`：v 为假值时取 default，再转字符串。
pub fn str_or(v: &Value, default: &str) -> String {
    if truthy(v) {
        py_str(v)
    } else {
        default.to_string()
    }
}

/// 按 Unicode 码点截断（Python 的 s[:n]）。
pub fn trunc(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// 本地时间字符串 "YYYY-MM-DD HH:MM:SS"（对齐 Python time.strftime 默认格式）。
/// unix 走 libc localtime_r 取本地时区；其他平台回落 UTC（仅影响日志时间戳）。
pub fn now_str() -> String {
    let secs = now_ts();
    #[cfg(unix)]
    unsafe {
        let mut tm: libc::tm = std::mem::zeroed();
        let t = secs as libc::time_t;
        if !libc::localtime_r(&t, &mut tm).is_null() {
            return format!(
                "{:04}-{:02}-{:02} {:02}:{:02}:{:02}",
                tm.tm_year + 1900,
                tm.tm_mon + 1,
                tm.tm_mday,
                tm.tm_hour,
                tm.tm_min,
                tm.tm_sec
            );
        }
    }
    let days = secs.div_euclid(86400);
    let rem = secs.rem_euclid(86400);
    let (y, m, d) = civil_from_days(days);
    format!(
        "{:04}-{:02}-{:02} {:02}:{:02}:{:02}",
        y,
        m,
        d,
        rem / 3600,
        (rem % 3600) / 60,
        rem % 60
    )
}

/// 自 Unix 纪元天数换算公历年月日（Howard Hinnant 算法）。
fn civil_from_days(z: i64) -> (i64, u32, u32) {
    let z = z + 719468;
    let era = z.div_euclid(146097);
    let doe = z.rem_euclid(146097);
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let m = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    (if m <= 2 { y + 1 } else { y }, m, d)
}

/// 当前 Unix 时间戳（秒）。
pub fn now_ts() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
}

/// 原子写 JSON：先写 .tmp 再 rename（与现版「写.tmp 再 replace」一致）。
pub fn atomic_write_json(path: &Path, v: &Value, pretty: bool) -> std::io::Result<()> {
    let text = if pretty {
        serde_json::to_string_pretty(v).unwrap_or_default()
    } else {
        serde_json::to_string(v).unwrap_or_default()
    };
    atomic_write_text(path, &text)
}

pub fn atomic_write_text(path: &Path, text: &str) -> std::io::Result<()> {
    let mut tmp_os = path.as_os_str().to_owned();
    tmp_os.push(".tmp");
    let tmp = std::path::PathBuf::from(tmp_os);
    std::fs::write(&tmp, text)?;
    std::fs::rename(&tmp, path)
}

/// 读 JSON 文件，失败/不存在返回 None。
pub fn read_json(path: &Path) -> Option<Value> {
    let text = std::fs::read_to_string(path).ok()?;
    serde_json::from_str(&text).ok()
}

/// 取对象字段，缺失返回 Null 引用语义（用 owned Value 简化调用）。
pub fn get<'a>(obj: &'a Map<String, Value>, key: &str) -> &'a Value {
    static NULL: Value = Value::Null;
    obj.get(key).unwrap_or(&NULL)
}

pub fn obj_mut(v: &mut Value) -> &mut Map<String, Value> {
    if !v.is_object() {
        *v = Value::Object(Map::new());
    }
    v.as_object_mut().unwrap()
}

pub fn hex_encode(bytes: &[u8]) -> String {
    let mut s = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        s.push_str(&format!("{:02x}", b));
    }
    s
}

/// 文件 SHA256（十六进制小写），读不到返回空串。
pub fn sha256_of(path: &Path) -> String {
    use sha2::Digest;
    let mut f = match std::fs::File::open(path) {
        Ok(f) => f,
        Err(_) => return String::new(),
    };
    let mut h = sha2::Sha256::new();
    let mut buf = [0u8; 1 << 20];
    loop {
        use std::io::Read;
        match f.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => h.update(&buf[..n]),
            Err(_) => return String::new(),
        }
    }
    hex_encode(&h.finalize())
}

/// Python shlex.split 的近似实现。
/// posix=true：单/双引号、反斜杠转义（双引号内只转义 " \ $ ` 与换行）；
/// posix=false（Windows 风格）：引号保留在结果里、反斜杠不转义，
/// 与 Python posix=False 的主要可见行为一致。
pub fn shlex_split(s: &str, posix: bool) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    let mut cur = String::new();
    let mut has_cur = false;
    let mut chars = s.chars().peekable();
    let mut quote: Option<char> = None;
    while let Some(c) = chars.next() {
        match quote {
            Some(q) => {
                if c == q {
                    quote = None;
                    if !posix {
                        cur.push(c);
                    }
                } else if posix && c == '\\' && q == '"' {
                    match chars.peek() {
                        Some(&n) if n == '"' || n == '\\' || n == '$' || n == '`' || n == '\n' => {
                            cur.push(chars.next().unwrap());
                        }
                        _ => cur.push(c),
                    }
                } else {
                    cur.push(c);
                }
            }
            None => {
                if c == ' ' || c == '\t' || c == '\n' || c == '\r' {
                    if has_cur {
                        out.push(std::mem::take(&mut cur));
                        has_cur = false;
                    }
                } else if c == '\'' || c == '"' {
                    quote = Some(c);
                    has_cur = true;
                    if !posix {
                        cur.push(c);
                    }
                } else if posix && c == '\\' {
                    if let Some(n) = chars.next() {
                        if n != '\n' {
                            cur.push(n);
                        }
                    }
                    has_cur = true;
                } else if posix && c == '#' && !has_cur {
                    // 注释：吃到行尾（shlex 默认 punctuation 关闭时 # 仅在词首算注释——
                    // Python shlex.split 默认 commenters=''，不处理注释；这里不处理）
                    cur.push(c);
                    has_cur = true;
                } else {
                    cur.push(c);
                    has_cur = true;
                }
            }
        }
    }
    if has_cur {
        out.push(cur);
    }
    out
}

/// Python html.escape(s)（quote=True）：& < > " ' 全转义。
pub fn html_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for c in s.chars() {
        match c {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            '\'' => out.push_str("&#x27;"),
            _ => out.push(c),
        }
    }
    out
}

/// Python urllib.parse.quote(s)（safe='/'）：非保留字符按 UTF-8 字节 %XX。
pub fn url_quote(s: &str) -> String {
    let mut out = String::new();
    for b in s.bytes() {
        let c = b as char;
        if c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | '-' | '~' | '/') {
            out.push(c);
        } else {
            out.push_str(&format!("%{:02X}", b));
        }
    }
    out
}
