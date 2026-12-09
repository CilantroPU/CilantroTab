//! ct-backend 入口：解析 --port（默认 60606）后启动本地 HTTP 服务。

#[tokio::main]
async fn main() {
    let mut port: u16 = 60606;
    let args: Vec<String> = std::env::args().collect();
    let mut i = 1;
    while i < args.len() {
        let a = &args[i];
        if a == "--port" && i + 1 < args.len() {
            port = args[i + 1].parse().unwrap_or(60606);
            i += 2;
        } else if let Some(v) = a.strip_prefix("--port=") {
            port = v.parse().unwrap_or(60606);
            i += 1;
        } else {
            i += 1;
        }
    }
    if let Err(e) = ct_backend::run(port).await {
        eprintln!("ct-backend fatal: {}", e);
        std::process::exit(1);
    }
}
