//! 指纹信号分配（persona）：目录查表分配、信号键、effective 状态。
//! 与现版 persona.py 的 allocate / key_of / effective_status / catalog_supported
//! 逐行对齐；量测（measure_tap，无头启动内核）属下一阶段，本阶段未实现。

use crate::paths;
use crate::util::{now_ts, py_int_or0};
use serde_json::{json, Map, Value};
use std::sync::OnceLock;

pub const CHECK_DEADLINE: i64 = 10; // checking 硬上限（秒）

fn load_catalog(file: &str) -> Option<Value> {
    let p = paths::resource_dir().join(file);
    let text = std::fs::read_to_string(p).ok()?;
    let data: Value = serde_json::from_str(&text).ok()?;
    if !data.is_object() || data.get("buckets").map(|b| b.is_array()).unwrap_or(false) == false {
        return None;
    }
    if data
        .get("buckets")
        .and_then(|b| b.as_array())
        .map(|a| a.is_empty())
        .unwrap_or(true)
    {
        return None;
    }
    Some(data)
}

/// 双目录：已装 150 内核用 150 目录（mem 归一 8），装 148 用旧目录。
/// 两份各缓存一份、每次按已装版本选，运行中升级内核后新建环境即切目录。
fn catalog() -> Option<&'static Value> {
    static CAT148: OnceLock<Option<Value>> = OnceLock::new();
    static CAT150: OnceLock<Option<Value>> = OnceLock::new();
    if crate::kernel::installed_is_150() {
        CAT150
            .get_or_init(|| load_catalog("persona_catalog_150.json"))
            .as_ref()
            .or_else(|| CAT148.get_or_init(|| load_catalog("persona_catalog.json")).as_ref())
    } else {
        CAT148
            .get_or_init(|| load_catalog("persona_catalog.json"))
            .as_ref()
    }
}

/// 目录只覆盖默认映射：windows 平台 + 系统版本留空。
pub fn catalog_supported(tap: &Map<String, Value>) -> bool {
    tap.get("platform").and_then(|v| v.as_str()) == Some("windows")
        && tap
            .get("platform_version")
            .map(|v| crate::util::str_or(v, "").trim().is_empty())
            .unwrap_or(true)
}

/// 指纹信号唯一键：显卡|内存|音频|核数。没量到显卡的记录不参与占用。
pub fn key_of(persona: &Value) -> Option<String> {
    let p = persona.as_object()?;
    if p.get("status").and_then(|v| v.as_str()) != Some("ready") {
        return None;
    }
    let gpu = p.get("gpu").map(|v| crate::util::str_or(v, "")).unwrap_or_default();
    if gpu.is_empty() {
        return None;
    }
    Some(format!(
        "{}|{}|{}|{}",
        gpu,
        py_int_or0(p.get("mem").unwrap_or(&Value::Null)),
        p.get("audio").map(|v| crate::util::str_or(v, "")).unwrap_or_default(),
        py_int_or0(p.get("cores").unwrap_or(&Value::Null))
    ))
}

/// checking 超过硬上限即视为 ready（放行）。
pub fn effective_status(tap: &Map<String, Value>) -> String {
    let p = match tap.get("persona").and_then(|v| v.as_object()) {
        Some(p) => p,
        None => return "ready".to_string(),
    };
    if p.get("status").and_then(|v| v.as_str()) != Some("checking") {
        return "ready".to_string();
    }
    let since = py_int_or0(p.get("since").unwrap_or(&Value::Null));
    if since != 0 && now_ts() - since > CHECK_DEADLINE {
        return "ready".to_string();
    }
    "checking".to_string()
}

// 量测时读四项信号的脚本（与现版 persona.py 的 COLLECT_JS 逐字一致，
// 亦与出厂扫描同算法同口径——规格第 238 条红线，不得改动）
pub const COLLECT_JS: &str = r#"(async () => {
  const H = (s) => { let h1=0xdeadbeef, h2=0x41c6ce57; const str=String(s); for(let i=0;i<str.length;i++){const ch=str.charCodeAt(i); h1=Math.imul(h1^ch,2654435761); h2=Math.imul(h2^ch,1597334677);} h1=Math.imul(h1^(h1>>>16),2246822507)^Math.imul(h2^(h2>>>13),3266489909); h2=Math.imul(h2^(h2>>>16),2246822507)^Math.imul(h1^(h1>>>13),3266489909); return (h2>>>0).toString(16).padStart(8,'0')+(h1>>>0).toString(16).padStart(8,'0'); };
  let renderer = '';
  try {
    const gl = document.createElement('canvas').getContext('webgl');
    const ext = gl.getExtension('WEBGL_debug_renderer_info');
    renderer = ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER);
  } catch(e) { renderer = ''; }
  let audioHash = '';
  try {
    const oc = new OfflineAudioContext(1, 5000, 44100);
    const osc = oc.createOscillator(); osc.type='triangle'; osc.frequency.value=10000;
    const comp = oc.createDynamicsCompressor();
    osc.connect(comp); comp.connect(oc.destination); osc.start(0);
    const buf = await oc.startRendering();
    const d = buf.getChannelData(0); let s=0; for(let i=0;i<d.length;i++) s+=Math.abs(d[i]);
    audioHash = H(s.toPrecision(15));
  } catch(e) { audioHash = ''; }
  return { gpu: renderer, mem: navigator.deviceMemory || 0,
           cores: navigator.hardwareConcurrency || 0, audio: audioHash };
})()"#;

/// 无头启动一次内核（临时档案，不碰环境自身数据），读回四项指纹信号。
/// 与现版 measure_tap 对齐：内核定位用内置清单（现版默认参数即如此）。
pub fn measure_tap(tap: &Map<String, Value>, base_url: &str) -> Result<Value, String> {
    use std::process::{Command, Stdio};
    let exe = crate::kernel::chrome_exe_builtin()
        .ok_or_else(|| "内核未安装，无法量测指纹信号".to_string())?;
    let port = crate::cdp::pick_port(0);
    let tmp = std::env::temp_dir().join(format!(
        "ct-persona-{}-{}",
        std::process::id(),
        crate::util::now_ts()
    ));
    let _ = std::fs::create_dir_all(&tmp);
    let seed = py_int_or0(tap.get("seed").unwrap_or(&Value::Null));
    let platform = crate::util::str_or(tap.get("platform").unwrap_or(&Value::Null), "");
    let mut args: Vec<String> = vec![
        exe.to_string_lossy().to_string(),
        "--headless=new".into(),
        format!("--user-data-dir={}", tmp.to_string_lossy()),
        format!("--fingerprint={}", seed),
        format!("--fingerprint-platform={}", platform),
        "--no-first-run".into(),
        "--no-default-browser-check".into(),
        format!("--remote-debugging-port={}", port),
        "--remote-allow-origins=*".into(),
    ];
    let lang = crate::util::str_or(tap.get("language").unwrap_or(&Value::Null), "");
    if !lang.is_empty() {
        args.push(format!("--lang={}", lang));
    }
    args.extend(crate::store::brand_version_args(tap));
    if tap.get("gpu_accel").and_then(|v| v.as_str()) != Some("on") {
        args.push("--disable-gpu".into());
        args.push("--enable-unsafe-swiftshader".into());
    }
    if let Some(arg) = crate::store::platform_version_arg(tap) {
        args.push(arg);
    }
    let cores = py_int_or0(tap.get("cpu_cores").unwrap_or(&Value::Null));
    if cores > 0 {
        args.push(format!("--fingerprint-hardware-concurrency={}", cores));
    }
    let extra = crate::util::str_or(tap.get("extra_flags").unwrap_or(&Value::Null), "");
    if !extra.trim().is_empty() {
        args.extend(crate::util::shlex_split(extra.trim(), true));
    }
    args.push(base_url.to_string());
    let mut cmd = Command::new(&args[0]);
    cmd.args(&args[1..])
        .envs(crate::store::locale_env(tap))
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    crate::procutil::configure_spawn(&mut cmd, false);
    let mut proc = cmd.spawn().map_err(|e| e.to_string())?;
    let result = (|| -> Result<Value, String> {
        if !crate::cdp::wait_ready(port, 32) {
            return Err("量测浏览器未就绪".to_string());
        }
        let mut client = crate::cdp::Cdp::new(port);
        let r = (|| -> Result<Value, String> {
            client.connect()?;
            client.call("Runtime.enable", None)?;
            std::thread::sleep(std::time::Duration::from_millis(900));
            client.call(
                "Runtime.evaluate",
                Some(json!({
                    "expression": COLLECT_JS, "returnByValue": true, "awaitPromise": true,
                })),
            )
        })();
        client.close();
        let r = r?;
        let val = r
            .get("result")
            .and_then(|x| x.get("value"))
            .cloned()
            .unwrap_or(Value::Null);
        let gpu = crate::util::str_or(val.get("gpu").unwrap_or(&Value::Null), "");
        if val.is_null() || gpu.is_empty() {
            return Err("量测未读到显卡信号".to_string());
        }
        Ok(json!({
            "gpu": gpu,
            "mem": crate::util::py_int(val.get("mem").unwrap_or(&Value::Null)).unwrap_or(0),
            "audio": crate::util::str_or(val.get("audio").unwrap_or(&Value::Null), ""),
            "cores": crate::util::py_int(val.get("cores").unwrap_or(&Value::Null)).unwrap_or(0),
        }))
    })();
    crate::procutil::terminate_child(&mut proc);
    if !crate::procutil::wait_timeout(&mut proc, std::time::Duration::from_secs(5)) {
        let _ = proc.kill();
    }
    let _ = std::fs::remove_dir_all(&tmp);
    result
}

fn persona_rec(bucket: &Map<String, Value>, cores: i64, now: i64) -> Value {
    json!({
        "gpu": bucket.get("gpu").cloned().unwrap_or(Value::Null),
        "mem": bucket.get("mem").cloned().unwrap_or(Value::Null),
        "audio": bucket.get("audio").cloned().unwrap_or(Value::Null),
        "cores": cores,
        "source": "catalog",
        "status": "ready",
        "since": now,
    })
}

/// 从目录里发一个没被占用的组合。规则与现版 allocate 完全一致：
/// 已占用种子绝不复发；第一遍发天然组合；第二遍同桶换核数；
/// pinned_cores > 0 时按用户核数找没人占的桶。耗尽/无目录返回 None。
pub fn allocate(taps: &[Value], pinned_cores: i64) -> Option<Value> {
    allocate_from(catalog()?, taps, pinned_cores)
}

fn allocate_from(cat: &Value, taps: &[Value], pinned_cores: i64) -> Option<Value> {
    let buckets = cat.get("buckets")?.as_array()?;
    let mut used_keys: std::collections::HashSet<String> = Default::default();
    let mut used_seeds: std::collections::HashSet<i64> = Default::default();
    for t in taps {
        if let Some(o) = t.as_object() {
            if let Some(k) = key_of(o.get("persona").unwrap_or(&Value::Null)) {
                // 150 内核 deviceMemory 恒 8：老环境登记的 mem（16/32）归一为 8
                // 一并占用，防新分配的实际信号与老环境撞车。
                if let Some(p) = o.get("persona").and_then(|v| v.as_object()) {
                    used_keys.insert(format!(
                        "{}|8|{}|{}",
                        crate::util::str_or(p.get("gpu").unwrap_or(&Value::Null), ""),
                        crate::util::str_or(p.get("audio").unwrap_or(&Value::Null), ""),
                        py_int_or0(p.get("cores").unwrap_or(&Value::Null))
                    ));
                }
                used_keys.insert(k);
            }
            let s = py_int_or0(o.get("seed").unwrap_or(&Value::Null));
            if s != 0 {
                used_seeds.insert(s);
            }
        }
    }
    let now = now_ts();

    if pinned_cores > 0 {
        for bucket in buckets {
            let b = bucket.as_object()?;
            let k = format!(
                "{}|{}|{}|{}",
                crate::util::str_or(b.get("gpu").unwrap_or(&Value::Null), ""),
                py_int_or0(b.get("mem").unwrap_or(&Value::Null)),
                crate::util::str_or(b.get("audio").unwrap_or(&Value::Null), ""),
                pinned_cores
            );
            if used_keys.contains(&k) {
                continue;
            }
            let free = b
                .get("seeds")
                .and_then(|s| s.as_array())
                .and_then(|arr| {
                    arr.iter().find(|r| {
                        !used_seeds.contains(&py_int_or0(r.get("seed").unwrap_or(&Value::Null)))
                    })
                });
            if let Some(rec) = free {
                return Some(json!({
                    "seed": rec.get("seed").cloned().unwrap_or(Value::Null),
                    "cores_override": pinned_cores,
                    "persona": persona_rec(b, pinned_cores, now),
                }));
            }
        }
        return None;
    }

    // 第一遍：种子的天然组合没被占用，直接发
    for bucket in buckets {
        let b = bucket.as_object()?;
        let seeds = b.get("seeds").and_then(|s| s.as_array()).cloned().unwrap_or_default();
        for rec in &seeds {
            let seed = py_int_or0(rec.get("seed").unwrap_or(&Value::Null));
            if used_seeds.contains(&seed) {
                continue;
            }
            let cores = py_int_or0(rec.get("cores").unwrap_or(&Value::Null));
            let k = format!(
                "{}|{}|{}|{}",
                crate::util::str_or(b.get("gpu").unwrap_or(&Value::Null), ""),
                py_int_or0(b.get("mem").unwrap_or(&Value::Null)),
                crate::util::str_or(b.get("audio").unwrap_or(&Value::Null), ""),
                cores
            );
            if !used_keys.contains(&k) {
                return Some(json!({
                    "seed": seed,
                    "cores_override": 0,
                    "persona": persona_rec(b, cores, now),
                }));
            }
        }
    }
    // 第二遍：桶还在，只是天然核数被占满——换一个没人用的核数
    let pool: Vec<i64> = cat
        .get("cores_pool")
        .and_then(|p| p.as_array())
        .map(|a| a.iter().map(|v| py_int_or0(v)).collect())
        .unwrap_or_default();
    for bucket in buckets {
        let b = bucket.as_object()?;
        let prefix = format!(
            "{}|{}|{}|",
            crate::util::str_or(b.get("gpu").unwrap_or(&Value::Null), ""),
            py_int_or0(b.get("mem").unwrap_or(&Value::Null)),
            crate::util::str_or(b.get("audio").unwrap_or(&Value::Null), "")
        );
        let taken: std::collections::HashSet<String> = used_keys
            .iter()
            .filter_map(|k| k.strip_prefix(&prefix).map(|s| s.to_string()))
            .collect();
        let free_seed = b
            .get("seeds")
            .and_then(|s| s.as_array())
            .and_then(|arr| {
                arr.iter().find(|r| {
                    !used_seeds.contains(&py_int_or0(r.get("seed").unwrap_or(&Value::Null)))
                })
            });
        if free_seed.is_none() {
            continue;
        }
        for c in &pool {
            if !taken.contains(&c.to_string()) {
                return Some(json!({
                    "seed": free_seed.unwrap().get("seed").cloned().unwrap_or(Value::Null),
                    "cores_override": c,
                    "persona": persona_rec(b, *c, now),
                }));
            }
        }
    }
    None
}

// ------------------------------------------------------------ Mac 槽位分配
// macOS 模拟环境的 GPU 池每架构只有 2 张卡（内核 025 补丁按编译架构
// 分池，选取公式 seed % 2），没有 Windows 那种目录可查。纯客户端槽位
// 分配：槽位 = (GPU 档, 核数档)，核数取现实值、用 cpu_cores 覆盖参数
// 传 --fingerprint-hardware-concurrency（launcher/量测两路都已支持）；
// 种子取满足 seed % 2 = GPU 档的随机数。槽位轮完后靠音频（量测值
// 约 7 种）区分：量测后查重，撞了换同档种子重测（server::measure_one）。
// 容量口径：Intel 6 槽 × 7 音频 ≈ 42，ARM 4 槽 × 7 ≈ 28——Mac GPU
// 池只有 2 张卡的物理上限，少于 Windows 目录的 87。

/// Mac GPU 池：由内核编译架构决定（025 补丁），与客户端编译架构一致
/// （同包分发；Rosetta 下 x64 客户端跑 x64 内核，仍是 Intel 池）。
/// 非 Mac 宿主建 macos 模拟环境同理：Windows/Linux 包均为 x86_64，
/// 内核里 platform=macos 走的也是 Intel 池。
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum MacPool {
    Intel,
    Arm,
}

pub fn mac_pool_for_arch(arch: &str) -> MacPool {
    match arch {
        "aarch64" | "arm64" => MacPool::Arm,
        _ => MacPool::Intel,
    }
}

pub fn host_mac_pool() -> MacPool {
    mac_pool_for_arch(std::env::consts::ARCH)
}

/// 池内 GPU 档的 renderer 特征串，下标即 seed % 2（011/025 补丁表序：
/// Intel [0]=RX 6600 XT [1]=Iris Plus；ARM [0]=M4 [1]=M2）。
fn mac_gpu_markers(pool: MacPool) -> [&'static str; 2] {
    match pool {
        MacPool::Intel => ["RX 6600 XT", "Iris(TM) Plus"],
        MacPool::Arm => ["Apple M4", "Apple M2"],
    }
}

/// 槽位表 (GPU 档, 核数)，按现实常见度排序（同占用时先发靠前的）：
/// Iris Plus 机型多为 4–8 核、RX 6600 XT 多配 8–16 核桌面 CPU；
/// M2 为 8/10 核、M4 为 10/12 核。
pub fn mac_slots(pool: MacPool) -> &'static [(i64, i64)] {
    match pool {
        MacPool::Intel => &[(1, 6), (1, 8), (0, 8), (1, 4), (0, 12), (0, 16)],
        MacPool::Arm => &[(1, 8), (0, 10), (1, 10), (0, 12)],
    }
}

/// 音频量测值种数（150 目录扫描口径），容量 = 槽位数 × 此值。
pub const MAC_AUDIO_KINDS: usize = 7;

pub fn mac_capacity(pool: MacPool) -> usize {
    mac_slots(pool).len() * MAC_AUDIO_KINDS
}

/// 存量 macos 环境占用的槽位计数（与 mac_slots 同序）。
/// 已量测的按 persona 的 gpu/cores 归槽；未量测的（checking）按
/// seed % 2 定 GPU 档、cpu_cores 覆盖定核数（槽位分配新建的正是
/// 这种形态，连建未量测也能 spread）；两者都缺时核数按内核天然
/// 公式 ((seed % 13) + 4) * 2 推。persona gpu 非空但不属本池
/// （跨架构导入等）不占本池槽位。核数不在槽位表内的存量环境
/// （手填/旧随机种子）不占槽——它与任何槽位组合的核数都不同，
/// 不会与新分配撞 key，量测查重另有兜底。
fn mac_slot_occupancy(taps: &[Value], pool: MacPool) -> Vec<usize> {
    let slots = mac_slots(pool);
    let markers = mac_gpu_markers(pool);
    let mut counts = vec![0usize; slots.len()];
    for t in taps {
        let o = match t.as_object() {
            Some(o) => o,
            None => continue,
        };
        if o.get("platform").and_then(|v| v.as_str()) != Some("macos") {
            continue;
        }
        let seed = py_int_or0(o.get("seed").unwrap_or(&Value::Null));
        let persona = o.get("persona").and_then(|v| v.as_object());
        let gpu_str = persona
            .map(|p| crate::util::str_or(p.get("gpu").unwrap_or(&Value::Null), ""))
            .unwrap_or_default();
        let gpu_idx: i64 = if gpu_str.is_empty() {
            if seed <= 0 {
                continue;
            }
            seed % 2
        } else if gpu_str.contains(markers[0]) {
            0
        } else if gpu_str.contains(markers[1]) {
            1
        } else {
            continue; // 非本池 GPU，不占槽
        };
        let persona_cores = persona
            .map(|p| py_int_or0(p.get("cores").unwrap_or(&Value::Null)))
            .unwrap_or(0);
        let pinned = py_int_or0(o.get("cpu_cores").unwrap_or(&Value::Null));
        let cores = if persona_cores > 0 {
            persona_cores
        } else if pinned > 0 {
            pinned
        } else if seed > 0 {
            ((seed % 13) + 4) * 2
        } else {
            continue;
        };
        if let Some(i) = slots.iter().position(|s| *s == (gpu_idx, cores)) {
            counts[i] += 1;
        }
    }
    counts
}

fn used_seeds(taps: &[Value]) -> std::collections::HashSet<i64> {
    taps.iter()
        .filter_map(|t| t.as_object())
        .map(|o| py_int_or0(o.get("seed").unwrap_or(&Value::Null)))
        .filter(|s| *s != 0)
        .collect()
}

/// 从种子源抽一个满足 seed % 2 = gpu_idx、未被占用的种子。
/// 种子源给原始值，这里修正奇偶并钳回 8 位区间。
fn draw_seed(
    gpu_idx: i64,
    used: &std::collections::HashSet<i64>,
    source: &mut dyn FnMut() -> i64,
) -> i64 {
    for _ in 0..1000 {
        let mut seed = source();
        if seed < 10_000_000 || seed >= 100_000_000 {
            seed = 10_000_000 + seed.rem_euclid(90_000_000);
        }
        if seed % 2 != gpu_idx {
            seed += 1;
            if seed >= 100_000_000 {
                seed -= 2;
            }
        }
        if !used.contains(&seed) {
            return seed;
        }
    }
    // 极端兜底：顺序扫描（8 位空间远大于环境数，实际走不到）
    let mut seed = 10_000_000 + gpu_idx;
    while used.contains(&seed) {
        seed += 2;
    }
    seed
}

/// 给新建 macos 模拟环境分配槽位：选占用最少的槽位（容量内即未占用
/// 槽位；超容量后选占用最少，靠音频区分+量测查重，仍可能撞车——
/// 体检会警告，与 Windows 目录耗尽同口径）。返回 (seed, cpu_cores)。
pub fn allocate_mac(taps: &[Value], pool: MacPool) -> (i64, i64) {
    allocate_mac_from(taps, pool, &mut || {
        rand::Rng::gen_range(&mut rand::thread_rng(), 10_000_000..100_000_000)
    })
}

fn allocate_mac_from(
    taps: &[Value],
    pool: MacPool,
    source: &mut dyn FnMut() -> i64,
) -> (i64, i64) {
    let slots = mac_slots(pool);
    let counts = mac_slot_occupancy(taps, pool);
    let best = (0..slots.len())
        .min_by_key(|&i| counts[i])
        .expect("mac slots non-empty");
    let (gpu_idx, cores) = slots[best];
    let seed = draw_seed(gpu_idx, &used_seeds(taps), source);
    (seed, cores)
}

/// 量测撞车后换种子：同 GPU 档（seed % 2 不变）、未被占用，
/// 核数覆盖不变——只重抽音频那一维。
pub fn mac_reseed(taps: &[Value], gpu_idx: i64) -> i64 {
    draw_seed(gpu_idx, &used_seeds(taps), &mut || {
        rand::Rng::gen_range(&mut rand::thread_rng(), 10_000_000..100_000_000)
    })
}

/// 量测信号与存量环境是否撞 key。Mac 口径比 gpu|audio|cores，
/// 不比 mem：150 内核 deviceMemory 恒 8，老记录登记的 16/32
/// 实际信号已归一为 8，按 mem 比会漏判真撞车。
pub fn mac_sig_collides(taps: &[Value], exclude_id: &str, sig: &Value) -> bool {
    let gpu = crate::util::str_or(sig.get("gpu").unwrap_or(&Value::Null), "");
    if gpu.is_empty() {
        return false;
    }
    let audio = crate::util::str_or(sig.get("audio").unwrap_or(&Value::Null), "");
    let cores = py_int_or0(sig.get("cores").unwrap_or(&Value::Null));
    taps.iter().filter_map(|t| t.as_object()).any(|o| {
        if o.get("id").and_then(|v| v.as_str()) == Some(exclude_id) {
            return false;
        }
        let p = match o.get("persona").and_then(|v| v.as_object()) {
            Some(p) => p,
            None => return false,
        };
        p.get("status").and_then(|v| v.as_str()) == Some("ready")
            && crate::util::str_or(p.get("gpu").unwrap_or(&Value::Null), "") == gpu
            && crate::util::str_or(p.get("audio").unwrap_or(&Value::Null), "") == audio
            && py_int_or0(p.get("cores").unwrap_or(&Value::Null)) == cores
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn load(file: &str) -> Value {
        let p = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../resources")
            .join(file);
        serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap()
    }

    #[test]
    fn catalog150_natural_87_and_allocate_30_no_collision() {
        let cat = load("persona_catalog_150.json");
        assert_eq!(cat["kernel"], "150.0.7871.186");
        let buckets = cat["buckets"].as_array().unwrap();
        assert_eq!(buckets.len(), 87);
        assert!(buckets.iter().all(|b| b["mem"] == 8));
        // 连建 30 个：key 与 seed 两两不撞
        let mut taps: Vec<Value> = Vec::new();
        let mut keys = std::collections::HashSet::new();
        let mut seeds = std::collections::HashSet::new();
        for _ in 0..30 {
            let a = allocate_from(&cat, &taps, 0).expect("allocate");
            let seed = a["seed"].as_i64().unwrap();
            assert!(seeds.insert(seed), "seed collision {seed}");
            let k = key_of(&a["persona"]).unwrap();
            assert!(keys.insert(k.clone()), "key collision {k}");
            taps.push(json!({"seed": seed, "persona": a["persona"]}));
        }
    }

    #[test]
    fn old_env_mem_normalized_blocks_collision() {
        let cat = load("persona_catalog_150.json");
        // 老环境登记 mem=32、同 gpu/audio/cores 与 150 目录首桶天然组合一致时，
        // 该组合不得再发给新环境。
        let b = &cat["buckets"][0];
        let seed0 = b["seeds"][0]["seed"].as_i64().unwrap();
        let cores0 = b["seeds"][0]["cores"].as_i64().unwrap();
        let taps = vec![json!({
            "seed": 42424242,
            "persona": {"gpu": b["gpu"], "mem": 32, "audio": b["audio"],
                        "cores": cores0, "status": "ready"}
        })];
        let a = allocate_from(&cat, &taps, 0).expect("allocate");
        assert_ne!(a["seed"].as_i64().unwrap(), seed0);
    }

    fn mac_renderer(pool: MacPool, gpu_idx: i64) -> &'static str {
        match (pool, gpu_idx) {
            (MacPool::Intel, 0) => {
                "ANGLE (AMD, ANGLE Metal Renderer: AMD Radeon RX 6600 XT, Unspecified Version)"
            }
            (MacPool::Intel, _) => {
                "ANGLE (Intel, ANGLE Metal Renderer: Intel(R) Iris(TM) Plus Graphics, Unspecified Version)"
            }
            (MacPool::Arm, 0) => {
                "ANGLE (Apple, ANGLE Metal Renderer: Apple M4, Unspecified Version)"
            }
            (MacPool::Arm, _) => {
                "ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)"
            }
        }
    }

    /// 模拟量测：gpu 由 seed % 2 定、cores 为覆盖值、音频按种子抽
    /// 7 种之一（与真实量测同口径的确定性替身）。
    fn mac_sim_sig(pool: MacPool, seed: i64, cores: i64) -> Value {
        json!({
            "gpu": mac_renderer(pool, seed % 2),
            "mem": 8,
            "audio": format!("audio{}", ((seed - seed % 2) / 2) % 7),
            "cores": cores,
        })
    }

    #[test]
    fn mac_pool_arch_mapping_and_capacity() {
        assert_eq!(mac_pool_for_arch("aarch64"), MacPool::Arm);
        assert_eq!(mac_pool_for_arch("arm64"), MacPool::Arm);
        assert_eq!(mac_pool_for_arch("x86_64"), MacPool::Intel);
        assert_eq!(mac_capacity(MacPool::Intel), 42);
        assert_eq!(mac_capacity(MacPool::Arm), 28);
    }

    #[test]
    fn mac_allocate_capacity_no_collision_both_pools() {
        for pool in [MacPool::Intel, MacPool::Arm] {
            let cap = mac_capacity(pool);
            let mut taps: Vec<Value> = Vec::new();
            let mut keys = std::collections::HashSet::new();
            let mut seeds = std::collections::HashSet::new();
            // 确定性种子源：步进 2，音频随之轮转 7 种
            let mut counter = 20_000_000i64;
            let mut source = move || {
                counter += 2;
                counter
            };
            for n in 0..cap {
                let id = format!("tap-{:02}", n + 1);
                let (mut seed, cores) = allocate_mac_from(&taps, pool, &mut source);
                assert!(seeds.insert(seed), "{pool:?} seed collision {seed}");
                // 量测查重：撞了换同档种子重测（模拟 server 循环）
                let mut sig = mac_sim_sig(pool, seed, cores);
                let mut tries = 0;
                while mac_sig_collides(&taps, &id, &sig) {
                    tries += 1;
                    assert!(tries <= 16, "{pool:?} reseed not converging at {n}");
                    seed = draw_seed(seed % 2, &used_seeds(&taps), &mut source);
                    assert!(seeds.insert(seed), "{pool:?} reseed collision {seed}");
                    sig = mac_sim_sig(pool, seed, cores);
                }
                let k = format!(
                    "{}|{}|{}",
                    sig["gpu"].as_str().unwrap(),
                    sig["audio"].as_str().unwrap(),
                    cores
                );
                assert!(keys.insert(k.clone()), "{pool:?} key collision {k} at {n}");
                taps.push(json!({
                    "id": id, "platform": "macos", "seed": seed, "cpu_cores": cores,
                    "persona": {
                        "gpu": sig["gpu"], "mem": 8, "audio": sig["audio"],
                        "cores": cores, "source": "mac-slot", "status": "ready",
                    }
                }));
            }
            // 容量恰好填满：每槽占用 = 音频种数
            let counts = mac_slot_occupancy(&taps, pool);
            assert!(
                counts.iter().all(|c| *c == MAC_AUDIO_KINDS),
                "{pool:?} occupancy {counts:?}"
            );
            // 超容量：选占用最少槽位（全满时取表首），不 panic、种子不复用
            let (seed, cores) = allocate_mac_from(&taps, pool, &mut source);
            assert_eq!((seed % 2, cores), mac_slots(pool)[0]);
            assert!(!seeds.contains(&seed));
        }
    }

    #[test]
    fn mac_allocate_spreads_unmeasured_and_ignores_foreign() {
        // 连建未量测（checking）：靠 seed 奇偶 + cpu_cores 归槽，槽位不重
        let mut taps: Vec<Value> = Vec::new();
        let mut got = std::collections::HashSet::new();
        for _ in 0..mac_slots(MacPool::Intel).len() {
            let (seed, cores) = allocate_mac(&taps, MacPool::Intel);
            assert!(got.insert((seed % 2, cores)), "slot reused while free");
            taps.push(json!({
                "platform": "macos", "seed": seed, "cpu_cores": cores,
                "persona": {"status": "checking", "source": "mac-slot"}
            }));
        }
        // 存量手填/旧随机核数不在槽位表内，不占槽；跨池 GPU 不占槽；
        // 非 macos 环境不占槽
        let foreign = vec![
            json!({"platform": "macos", "seed": 11111111, "cpu_cores": 0,
                   "persona": {"gpu": mac_renderer(MacPool::Intel, 1), "mem": 32,
                               "audio": "x", "cores": 32, "status": "ready"}}),
            json!({"platform": "macos", "seed": 22222222, "cpu_cores": 8,
                   "persona": {"gpu": mac_renderer(MacPool::Arm, 0), "mem": 8,
                               "audio": "y", "cores": 10, "status": "ready"}}),
            json!({"platform": "windows", "seed": 33333333, "cpu_cores": 6,
                   "persona": {"status": "checking", "source": "auto"}}),
        ];
        assert_eq!(
            mac_slot_occupancy(&foreign, MacPool::Intel),
            vec![0; mac_slots(MacPool::Intel).len()]
        );
        let (seed, cores) = allocate_mac(&foreign, MacPool::Intel);
        assert_eq!((seed % 2, cores), mac_slots(MacPool::Intel)[0]);
    }

    #[test]
    fn mac_sig_collides_ignores_mem_and_self() {
        let taps = vec![json!({
            "id": "tap-01", "platform": "macos", "seed": 12345678, "cpu_cores": 6,
            "persona": {"gpu": mac_renderer(MacPool::Intel, 1), "mem": 32,
                        "audio": "abc", "cores": 6, "status": "ready"}
        })];
        // 老记录 mem=32 与新量测 mem=8 同 gpu/audio/cores 仍算撞
        let sig = json!({"gpu": mac_renderer(MacPool::Intel, 1), "mem": 8,
                         "audio": "abc", "cores": 6});
        assert!(mac_sig_collides(&taps, "tap-02", &sig));
        assert!(!mac_sig_collides(&taps, "tap-01", &sig));
        let other = json!({"gpu": mac_renderer(MacPool::Intel, 1), "mem": 8,
                           "audio": "def", "cores": 6});
        assert!(!mac_sig_collides(&taps, "tap-02", &other));
    }
}
