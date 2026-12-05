"""环境体检：旁路一致性检查（不拦启动、不弹窗，结果只是记录与标记）。

查四项：
- exit      出口连通与漂移：拨测结果落成「上次已知出口」，国家变化才提醒，
            仅 IP 变化视为正常（住宅代理轮换 IP 是常态）。
- align     时区/语言与出口对齐：纯本地比对，零等待。
- webrtc    WebRTC 泄漏：用临时档案按环境配置实测一次 ICE 候选，看是否
            暴露与出口不一致的公网 IP（泄漏对用户是隐性的，只能测出来）。
- collision 指纹信号撞车：全部已定案环境按信号组合键分组，同键即撞车；
            纯本地数据比对，读取时现算，不落盘。

体检记录存在 tap["health"]，属本机运行状态，不随环境导出。
状态取值：ok | warn | bad | unknown（未检测/无法确认）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from . import persona
from .proxy import COUNTRY_LOCALE, GEO_URL, build_singbox_config, parse_proxy_link

_ITEM_KEYS = ("exit", "align", "webrtc")


def _item(status: str = "unknown", detail: str = "", at: int = 0,
          code: str = "", args: dict | None = None) -> dict:
    """体检项。detail 是中文整句（API/脚本直接可读）；code+args 是结构化
    文案（前端按界面语言拼装双语详情），两者并存。"""
    return {"status": status, "detail": detail, "at": at,
            "code": code, "args": args or {}}


def empty_record() -> dict:
    return {"checked_at": 0, "exit": None,
            "items": {k: _item() for k in _ITEM_KEYS}}


def normalize_record(rec) -> dict:
    """把任意来源的 health 字段收敛成标准形状（坏数据回落为空记录）。"""
    if not isinstance(rec, dict):
        return empty_record()
    out = empty_record()
    try:
        out["checked_at"] = int(rec.get("checked_at") or 0)
    except (TypeError, ValueError):
        out["checked_at"] = 0
    ex = rec.get("exit")
    if isinstance(ex, dict) and ex.get("ip"):
        out["exit"] = {"ip": str(ex.get("ip") or ""),
                       "country": str(ex.get("country") or ""),
                       "region": str(ex.get("region") or ""),
                       "timezone": str(ex.get("timezone") or ""),
                       "at": int(ex.get("at") or 0)}
    items = rec.get("items")
    if isinstance(items, dict):
        for k in _ITEM_KEYS:
            it = items.get(k)
            if isinstance(it, dict) and it.get("status") in (
                    "ok", "warn", "bad", "unknown"):
                a = it.get("args")
                out["items"][k] = _item(
                    str(it["status"]), str(it.get("detail") or ""),
                    int(it.get("at") or 0), str(it.get("code") or ""),
                    a if isinstance(a, dict) else {})
    return out


# ---------------------------------------------------------------- 出口
def apply_probe(rec: dict, probe: dict | None, now: int) -> dict:
    """把一次拨测结果并入体检记录：更新出口项与已知出口快照。

    probe 是 proxycache 风格记录 {ok, ip, country, region, timezone, error}；
    None 表示本地组件问题（不记坏账，出口项标未检测）。拨测失败不覆盖
    上次已知出口——快照只记成功结果。
    """
    items = rec.setdefault("items", {})
    if probe is None:
        items["exit"] = _item("unknown", "本地代理组件未就绪，未能拨测", now,
                              "exit_no_component")
        return rec
    if not probe.get("ok"):
        err = str(probe.get("error") or "未知错误")[:60]
        items["exit"] = _item("bad", "拨测失败：" + err, now,
                              "exit_probe_failed", {"error": err})
        return rec
    old = rec.get("exit") or {}
    snap = {"ip": str(probe.get("ip") or ""),
            "country": str(probe.get("country") or ""),
            "region": str(probe.get("region") or ""),
            "timezone": str(probe.get("timezone") or ""), "at": now}
    if old.get("country") and snap["country"] \
            and old["country"] != snap["country"]:
        items["exit"] = _item(
            "warn",
            f"出口国家变化：{old['country']} → {snap['country']}"
            f"（现出口 {snap['ip']}）", now,
            "exit_country_changed",
            {"old": old["country"], "new": snap["country"], "ip": snap["ip"]})
    else:
        items["exit"] = _item(
            "ok", f"出口 {snap['ip']}（{snap['country']}）", now,
            "exit_ok", {"ip": snap["ip"], "country": snap["country"]})
    rec["exit"] = snap
    rec["checked_at"] = now
    return rec


def direct_probe(timeout: float = 8.0) -> dict:
    """无代理环境的出口查询：直连查一次地理信息（不走任何代理）。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(GEO_URL, headers={"User-Agent": "CilantroTab"})
    try:
        with opener.open(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:60]}
    if data.get("status") == "success":
        return {"ok": True, "ip": str(data.get("query") or ""),
                "country": str(data.get("countryCode") or ""),
                "region": str(data.get("regionName") or ""),
                "timezone": str(data.get("timezone") or "")}
    return {"ok": False, "error": "查询失败：" + str(data.get("message") or "")[:40]}


# ---------------------------------------------------------------- 对齐
def compute_align(tap: dict, snap: dict | None, now: int) -> dict:
    """时区/语言与已知出口比对（纯本地）。snap 为空（没测过出口）标未检测。"""
    if not snap:
        return _item("unknown", "尚无出口记录，先做一次体检", now,
                     "align_no_exit")
    texts = []
    problems = []
    tz = str(tap.get("timezone") or "")
    if snap.get("timezone") and tz and tz != snap["timezone"]:
        texts.append(f"时区 {tz} 与出口时区 {snap['timezone']} 不一致")
        problems.append({"code": "tz_mismatch", "tz": tz,
                         "exit_tz": snap["timezone"]})
    exp = COUNTRY_LOCALE.get(str(snap.get("country") or ""))
    lang = str(tap.get("language") or "")
    if exp and lang and exp.split("-")[0] != lang.split("-")[0]:
        texts.append(f"语言 {lang} 与出口国家常用语言 {exp} 不符")
        problems.append({"code": "lang_mismatch", "lang": lang,
                         "expected": exp})
    if problems:
        return _item("warn", "；".join(texts), now,
                     "align_mismatch", {"problems": problems})
    return _item("ok", "时区与语言和出口对齐", now, "align_ok")


# ---------------------------------------------------------------- 撞车
def collision_map(taps: list[dict]) -> dict:
    """{tap_id: [撞车的环境名, ...]}：信号组合键相同的已定案环境互撞。"""
    by_key: dict[str, list[dict]] = {}
    for t in taps:
        k = persona.key_of(t.get("persona"))
        if k:
            by_key.setdefault(k, []).append(t)
    out: dict[str, list[str]] = {}
    for group in by_key.values():
        if len(group) < 2:
            continue
        for t in group:
            names = []
            for x in group:
                if x.get("id") == t.get("id"):
                    continue
                num = x.get("num")
                names.append((f"#{num} " if num else "") + str(x.get("name") or ""))
            out[str(t.get("id"))] = names
    return out


def summarize(statuses: list[str]) -> str:
    """汇总：有 bad 取 bad，其次 warn，其次 ok，全未检测才是 unknown。"""
    if "bad" in statuses:
        return "bad"
    if "warn" in statuses:
        return "warn"
    if "ok" in statuses:
        return "ok"
    return "unknown"


def view(tap: dict, cmap: dict | None = None,
         all_taps: list[dict] | None = None) -> dict:
    """体检视图：落盘的三项 + 现算的撞车项 + 汇总。列表与详情共用。"""
    rec = normalize_record(tap.get("health"))
    items = dict(rec["items"])
    if cmap is None:
        if all_taps is None:
            from . import store
            all_taps = store.list_taps()
        cmap = collision_map(all_taps)
    others = cmap.get(str(tap.get("id")))
    if others:
        items["collision"] = _item(
            "warn", "与 " + "、".join(others) + " 指纹信号相同",
            rec["checked_at"], "collision_same", {"names": others})
    elif persona.key_of(tap.get("persona")):
        items["collision"] = _item("ok", "指纹信号无撞车", rec["checked_at"],
                                   "collision_ok")
    else:
        items["collision"] = _item("unknown", "指纹信号未定案",
                                   rec["checked_at"], "collision_pending")
    summary = summarize([i["status"] for i in items.values()])
    top = None
    if summary in ("warn", "bad"):
        for key in ("webrtc", "exit", "align", "collision"):
            it = items.get(key) or {}
            if it.get("status") == summary:
                top = {"key": key, "status": summary,
                       "detail": it.get("detail") or "",
                       "code": it.get("code") or "",
                       "args": it.get("args") or {}}
                break
    return {"checked_at": rec["checked_at"], "exit": rec["exit"],
            "items": items, "summary": summary, "top": top}


# ---------------------------------------------------------------- WebRTC
WEBRTC_JS = r"""(async () => {
  const found = [];
  try {
    const pc = new RTCPeerConnection({iceServers: [{urls: "stun:stun.l.google.com:19302"}]});
    pc.createDataChannel("ct");
    pc.onicecandidate = (e) => { if (e.candidate && e.candidate.candidate) found.push(e.candidate.candidate); };
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    const t0 = Date.now();
    while (Date.now() - t0 < 5000) {
      if (pc.iceGatheringState === "complete") break;
      await new Promise(r => setTimeout(r, 200));
    }
    try { pc.close(); } catch (e) {}
  } catch (e) {}
  return found;
})()"""

_CAND_RE = re.compile(
    r"candidate:\S+ \d+ \w+ \d+ (\S+) (\d+) typ (\w+)")


def parse_candidates(cands: list[str]) -> dict:
    """解析 ICE 候选：{srflx: [公网IP], host_ip: [裸局域网IP]}。

    host 候选是 mDNS 名（*.local）时视为已遮蔽，不算暴露。
    """
    srflx: list[str] = []
    host_ip: list[str] = []
    for c in cands or []:
        m = _CAND_RE.search(str(c))
        if not m:
            continue
        addr, typ = m.group(1), m.group(3)
        if typ == "srflx":
            if addr not in srflx:
                srflx.append(addr)
        elif typ == "host" and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", addr):
            if addr not in host_ip:
                host_ip.append(addr)
    return {"srflx": srflx, "host_ip": host_ip}


def judge_webrtc(parsed: dict, exit_ip: str,
                 has_proxy: bool) -> tuple[str, str, str, dict]:
    """根据候选与已知出口判泄漏。返回 (status, detail, code, args)。"""
    srflx = parsed.get("srflx") or []
    host_ip = parsed.get("host_ip") or []
    if srflx:
        if has_proxy and exit_ip:
            leaked = [ip for ip in srflx if ip != exit_ip]
            if leaked:
                return "bad", "WebRTC 暴露了非出口公网 IP：" + "、".join(leaked), \
                    "webrtc_leak", {"ips": leaked, "exit": exit_ip}
            return "ok", "WebRTC 公网候选与出口一致", "webrtc_ok_exit", {}
        if has_proxy:
            return "unknown", "收集到公网候选 " + "、".join(srflx) \
                + "，但无出口记录可比对", "webrtc_no_exit", {"ips": srflx}
        return "ok", "WebRTC 公网候选为 " + "、".join(srflx), \
            "webrtc_ok_direct", {"ips": srflx}
    if host_ip:
        return "warn", "WebRTC 暴露了局域网地址：" + "、".join(host_ip), \
            "webrtc_host", {"ips": host_ip}
    return "unknown", "未收集到公网候选，无法确认（代理可能不支持 UDP）", \
        "webrtc_none", {}


def measure_webrtc(tap: dict, base_url: str, exit_ip: str = "") -> dict:
    """临时档案按环境的代理与 WebRTC 策略实测一次，返回 webrtc 体检项。

    与 persona.measure_tap 同一套路：无头内核 + 临时目录，不碰环境自身
    数据。失败抛异常，调用方兜底记 unknown。
    """
    from . import cdp, kernel, paths

    now = int(time.time())
    exe = kernel.chrome_exe()
    if exe is None:
        raise RuntimeError("内核未安装，无法检测 WebRTC")
    link = str(tap.get("proxy_link") or "").strip()
    sb_proc: subprocess.Popen | None = None
    cfg_tmp: Path | None = None
    proxy_port: int | None = None
    if link:
        sb = paths.singbox_bin()
        if sb is None:
            raise RuntimeError("找不到 sing-box 程序")
        outbound = parse_proxy_link(link)
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        proxy_port = int(sock.getsockname()[1])
        sock.close()
        cfg = build_singbox_config(outbound, proxy_port)
        cfg["inbounds"][0]["type"] = "mixed"
        paths.ensure_dirs()
        cfg_tmp = paths.run_dir() / f"_rtc-{os.getpid()}.json"
        cfg_tmp.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        r = subprocess.run([str(sb), "check", "-c", str(cfg_tmp)],
                           capture_output=True, text=True, timeout=20,
                           creationflags=paths.no_window_flags())
        if r.returncode != 0:
            cfg_tmp.unlink(missing_ok=True)
            raise RuntimeError("代理配置不合法，无法检测 WebRTC")
        log = open(paths.logs_dir() / "singbox-rtc.log", "ab")
        sb_proc = subprocess.Popen([str(sb), "run", "-c", str(cfg_tmp)],
                                   stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=paths.no_window_flags())
        from .proxy import _wait_port
        if not _wait_port(proxy_port, timeout=6.0):
            sb_proc.terminate()
            cfg_tmp.unlink(missing_ok=True)
            raise RuntimeError("本地代理启动失败，无法检测 WebRTC")
    port = cdp.pick_port(0)
    tmp = Path(tempfile.mkdtemp(prefix="ct-rtc-"))
    args = [str(exe), "--headless=new", f"--user-data-dir={tmp}",
            f"--fingerprint={tap['seed']}",
            f"--fingerprint-platform={tap['platform']}",
            "--no-first-run", "--no-default-browser-check",
            f"--remote-debugging-port={port}", "--remote-allow-origins=*"]
    if tap.get("gpu_accel") != "on":
        args += ["--disable-gpu", "--enable-unsafe-swiftshader"]
    wrtc = tap.get("webrtc_policy") or "default"
    if wrtc == "public":
        args.append("--force-webrtc-ip-handling-policy=default_public_interface_only")
    elif wrtc == "noudp":
        args.append("--force-webrtc-ip-handling-policy=disable_non_proxied_udp")
    if proxy_port:
        args.append(f"--proxy-server=socks5://127.0.0.1:{proxy_port}")
        sep = ";" if os.name == "nt" else ","
        args.append(f"--proxy-bypass-list=127.0.0.1{sep}localhost")
    extra = str(tap.get("extra_flags") or "").strip()
    if extra:
        import shlex
        args += shlex.split(extra)
    args.append(base_url)
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        if not cdp.wait_ready(port, tries=32):
            raise RuntimeError("检测浏览器未就绪")
        client = cdp.Cdp(port)
        try:
            client.connect()
            client.call("Runtime.enable")
            time.sleep(0.9)
            r = client.call("Runtime.evaluate",
                            {"expression": WEBRTC_JS, "returnByValue": True,
                             "awaitPromise": True})
            val = (r.get("result") or {}).get("value")
        finally:
            client.close()
        status, detail, code, args = judge_webrtc(
            parse_candidates(val or []), exit_ip, bool(link))
        return _item(status, detail, now, code, args)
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
        if sb_proc is not None and sb_proc.poll() is None:
            sb_proc.terminate()
            try:
                sb_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                sb_proc.kill()
        if cfg_tmp is not None:
            cfg_tmp.unlink(missing_ok=True)
