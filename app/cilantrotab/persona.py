"""指纹信号分配与量测：保证自动创建的环境指纹信号组合不重叠。

原理（检查前置成分配）：内核的指纹信号（显卡/内存/音频/核数）由种子决定，
出厂前已把大批种子的真实指纹信号逐个量好做成目录（persona_catalog.json，
绑定当前钉死的 148 内核）。新建环境若走自动种子，就直接从目录里发一个
没人占用的组合——纯查表，毫秒级，不启动浏览器、不抽重。

目录覆盖不到的情况（手填种子、导入环境、改了系统版本/平台、老版本环境）
走「量一次、记录一次」：用临时档案无头启动一次内核读回真实指纹信号，记录在案，
分配器给它让路；量测期间环境处于 checking 状态（启动按钮灰置），
硬上限 CHECK_DEADLINE 秒，超时自动放行、量测在后台继续。
"""

import json
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import paths

CHECK_DEADLINE = 10  # checking 状态的硬上限（秒）：超时放行

_CATALOG_NAME = "persona_catalog.json"
_catalog_cache: dict | None = None
_catalog_lock = threading.Lock()

# 量测时读四项信号的脚本（与出厂扫描用同一套算法，结果可比对）
COLLECT_JS = r"""(async () => {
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
})()"""


def load_catalog() -> dict | None:
    """读出厂指纹信号目录（资源文件），不存在/损坏返回 None（功能自动降级）。"""
    global _catalog_cache
    with _catalog_lock:
        if _catalog_cache is not None:
            return _catalog_cache or None
        try:
            p = paths.resource_dir() / _CATALOG_NAME
            data = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not data.get("buckets"):
                data = {}
        except Exception:  # noqa: BLE001
            data = {}
        _catalog_cache = data
        return data or None


def catalog_supported(tap: dict) -> bool:
    """目录只覆盖默认映射：windows 平台 + 系统版本留空。"""
    return (tap.get("platform") == "windows"
            and not str(tap.get("platform_version") or "").strip())


def key_of(persona: dict | None) -> str | None:
    """指纹信号唯一键：显卡|内存|音频|核数。没量到显卡的记录不参与占用。"""
    if not persona or persona.get("status") != "ready":
        return None
    gpu = str(persona.get("gpu") or "")
    if not gpu:
        return None
    return "|".join([gpu, str(persona.get("mem") or 0),
                     str(persona.get("audio") or ""),
                     str(persona.get("cores") or 0)])


def effective_status(tap: dict) -> str:
    """checking 超过硬上限即视为 ready（放行），量测结果随后补记。"""
    p = tap.get("persona") or {}
    if p.get("status") != "checking":
        return "ready"
    try:
        since = int(p.get("since") or 0)
    except (TypeError, ValueError):
        since = 0
    if since and time.time() - since > CHECK_DEADLINE:
        return "ready"
    return "checking"


def allocate(taps: list[dict], pinned_cores: int = 0) -> dict | None:
    """从目录里发一个没被占用的组合。taps 是现有全部环境。

    pinned_cores > 0 表示用户已手动指定核数：唯一键以该核数为准，
    只需挑一个该核数下没人占的桶发种子（种子的天然核数被参数覆盖，
    不作数）。返回 {seed, cores_override, persona}；目录缺失/库存
    耗尽返回 None（调用方退回随机种子 + 量测记录的老路）。已占用的
    种子绝不复发（同种子 = 全部信号相同，不止四项）。
    """
    cat = load_catalog()
    if not cat:
        return None
    used_keys: set[str] = set()
    used_seeds: set[int] = set()
    for t in taps:
        k = key_of(t.get("persona"))
        if k:
            used_keys.add(k)
        try:
            s = int(t.get("seed") or 0)
        except (TypeError, ValueError):
            s = 0
        if s:
            used_seeds.add(s)
    now = int(time.time())

    def persona_rec(bucket: dict, cores: int, source: str = "catalog") -> dict:
        return {"gpu": bucket["gpu"], "mem": bucket["mem"],
                "audio": bucket["audio"], "cores": cores,
                "source": source, "status": "ready", "since": now}

    # 用户指定了核数：按该核数找没人占的桶，种子随便发一个没用过的
    if pinned_cores > 0:
        for bucket in cat["buckets"]:
            k = "|".join([bucket["gpu"], str(bucket["mem"]),
                          str(bucket["audio"]), str(pinned_cores)])
            if k in used_keys:
                continue
            free_seed = next((r for r in bucket["seeds"]
                              if r["seed"] not in used_seeds), None)
            if free_seed is not None:
                return {"seed": free_seed["seed"], "cores_override": pinned_cores,
                        "persona": persona_rec(bucket, pinned_cores)}
        return None
    # 第一遍：种子的天然组合没被占用，直接发
    for bucket in cat["buckets"]:
        for rec in bucket["seeds"]:
            if rec["seed"] in used_seeds:
                continue
            k = "|".join([bucket["gpu"], str(bucket["mem"]),
                          str(bucket["audio"]), str(rec["cores"])])
            if k not in used_keys:
                return {"seed": rec["seed"], "cores_override": 0,
                        "persona": persona_rec(bucket, rec["cores"])}
    # 第二遍：桶还在，只是天然核数被占满——换一个没人用的核数（官方参数）
    pool = cat.get("cores_pool") or []
    for bucket in cat["buckets"]:
        prefix = "|".join([bucket["gpu"], str(bucket["mem"]), str(bucket["audio"])]) + "|"
        taken = {k[len(prefix):] for k in used_keys if k.startswith(prefix)}
        free_seed = next((r for r in bucket["seeds"] if r["seed"] not in used_seeds), None)
        if free_seed is None:
            continue
        for c in pool:
            if str(c) not in taken:
                return {"seed": free_seed["seed"], "cores_override": int(c),
                        "persona": persona_rec(bucket, int(c))}
    return None


def measure_tap(tap: dict, base_url: str) -> dict:
    """无头启动一次内核（临时档案，不碰环境自身数据），读回四项指纹信号。

    base_url 是本机控制台地址：deviceMemory 等信号只在真实页面上才有值，
    about:blank 读到的是 0，所以要落在一个真实 http 页面上量。
    失败抛异常，调用方负责兜底记录。
    """
    from . import cdp, kernel

    exe = kernel.chrome_exe()
    if exe is None:
        raise RuntimeError("内核未安装，无法量测指纹信号")
    port = cdp.pick_port(0)
    tmp = Path(tempfile.mkdtemp(prefix="ct-persona-"))
    args = [str(exe), "--headless=new", f"--user-data-dir={tmp}",
            f"--fingerprint={tap['seed']}",
            f"--fingerprint-platform={tap['platform']}",
            "--no-first-run", "--no-default-browser-check",
            f"--remote-debugging-port={port}", "--remote-allow-origins=*"]
    if tap.get("gpu_accel") != "on":
        args += ["--disable-gpu", "--enable-unsafe-swiftshader"]
    if tap.get("platform_version"):
        args.append(f"--fingerprint-platform-version={tap['platform_version']}")
    try:
        cores = int(tap.get("cpu_cores") or 0)
    except (TypeError, ValueError):
        cores = 0
    if cores > 0:
        args.append(f"--fingerprint-hardware-concurrency={cores}")
    extra = str(tap.get("extra_flags") or "").strip()
    if extra:
        import shlex
        args += shlex.split(extra)
    args.append(base_url)
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        if not cdp.wait_ready(port, tries=32):
            raise RuntimeError("量测浏览器未就绪")
        client = cdp.Cdp(port)
        try:
            client.connect()
            client.call("Runtime.enable")
            time.sleep(0.9)  # 等页面加载完再读（deviceMemory 挂载在页面上）
            r = client.call("Runtime.evaluate",
                            {"expression": COLLECT_JS, "returnByValue": True,
                             "awaitPromise": True})
            val = (r.get("result") or {}).get("value")
        finally:
            client.close()
        if not val or not val.get("gpu"):
            raise RuntimeError("量测未读到显卡信号")
        return {"gpu": str(val.get("gpu") or ""), "mem": int(val.get("mem") or 0),
                "audio": str(val.get("audio") or ""),
                "cores": int(val.get("cores") or 0)}
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
        shutil.rmtree(tmp, ignore_errors=True)
