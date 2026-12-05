#!/usr/bin/env python3
"""CilantroTab 核心逻辑自测：代理解析、sing-box 配置、存储、启动参数、内核清单。

运行：python3 tests/test_core.py（不需要 pytest，纯断言脚本）
"""
import base64
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ["CILANTROTAB_HOME"] = tempfile.mkdtemp(prefix="cilantrotab-test-")

from cilantrotab import kernel as kernel_mod  # noqa: E402
from cilantrotab import store  # noqa: E402
from cilantrotab.launcher import build_args  # noqa: E402
from cilantrotab.proxy import build_singbox_config, parse_proxy_link  # noqa: E402


def b64(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


def test_ss():
    link = f"ss://{b64('aes-256-gcm:pass123')}@1.2.3.4:8388#node"
    out = parse_proxy_link(link)
    assert out["type"] == "shadowsocks" and out["server"] == "1.2.3.4"
    assert out["server_port"] == 8388 and out["method"] == "aes-256-gcm" and out["password"] == "pass123"
    # ss2022 明文 userinfo
    out2 = parse_proxy_link("ss://2022-blake3-aes-256-gcm:AAAAAAAAAAAAAAAAAAAAAA==@5.6.7.8:8389#x")
    assert out2["method"].startswith("2022-") and out2["server"] == "5.6.7.8"


def test_anytls():
    out = parse_proxy_link("anytls://mypassword@at.example.com:8443?sni=at.example.com#AT")
    assert out["type"] == "anytls" and out["password"] == "mypassword" and out["server_port"] == 8443
    assert out["tls"]["server_name"] == "at.example.com"
    # snell 已按用户要求移除：分享链接与 Surge 行都应明确报不支持
    for gone in ("snell://a-very-long-psk-123456@sn.example.com:8388?version=6#S6",
                 "x = snell, sn.example.com, 18252, psk=0123456789abcdef0123456789abcdef, version=6"):
        try:
            parse_proxy_link(gone)
            raise AssertionError(f"snell should be removed: {gone}")
        except ValueError:
            pass


def test_vless_reality():
    link = ("vless://11111111-2222-3333-4444-555555555555@proxy.example.com:443"
            "?security=reality&sni=www.example.com&fp=chrome&pbk=PUBKEY&sid=ab&type=tcp&flow=xtls-rprx-vision#r")
    out = parse_proxy_link(link)
    assert out["type"] == "vless" and out["flow"] == "xtls-rprx-vision"
    assert out["tls"]["reality"]["public_key"] == "PUBKEY"
    assert out["tls"]["utls"]["fingerprint"] == "chrome"


def test_vmess():
    cfg = {"v": "2", "ps": "n", "add": "vm.example.com", "port": "443",
           "id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "aid": "0", "scy": "auto",
           "net": "ws", "host": "cdn.example.com", "path": "/ws", "tls": "tls", "sni": "vm.example.com"}
    out = parse_proxy_link("vmess://" + b64(json.dumps(cfg)))
    assert out["type"] == "vmess" and out["transport"]["type"] == "ws"
    assert out["tls"]["server_name"] == "vm.example.com"


def test_others():
    t = parse_proxy_link("trojan://pw@tj.example.com:443?sni=tj.example.com&type=ws&path=/ws#t")
    assert t["type"] == "trojan" and t["transport"]["type"] == "ws"
    h = parse_proxy_link("hy2://pw@hy.example.com:8443?sni=hy.example.com&obfs=salamander&obfs-password=obpw#h")
    assert h["type"] == "hysteria2" and h["obfs"]["password"] == "obpw"
    tu = parse_proxy_link("tuic://11111111-2222-3333-4444-555555555555:pw@tu.example.com:8444?congestion_control=bbr&alpn=h3#t")
    assert tu["type"] == "tuic" and tu["uuid"].startswith("1111")
    s = parse_proxy_link("socks5://user:pass@198.51.100.10:1080")
    assert s["type"] == "socks" and s["username"] == "user" and s["version"] == "5"
    hp = parse_proxy_link("http://user:pass@198.51.100.10:8080")
    assert hp["type"] == "http"


def test_config():
    out = parse_proxy_link("socks5://127.0.0.1:1080")
    cfg = build_singbox_config(out, 18081)
    assert cfg["inbounds"][0]["listen_port"] == 18081
    assert cfg["route"]["final"] == "proxy"
    assert cfg["dns"]["servers"][0]["detour"] == "proxy"
    assert cfg["outbounds"][0]["tag"] == "proxy"


def test_store():
    e1 = store.create_tap({"name": "甲", "proxy_link": "socks5://u:p@1.1.1.1:1080"})
    e2 = store.create_tap({"name": "乙", "tags": "美国, 店铺"})
    assert e1["id"] != e2["id"] and e1["proxy_port"] != e2["proxy_port"]
    assert e1["seed"] > 0
    assert e2["tags"] == ["美国", "店铺"]
    assert store.mask_proxy(e1["proxy_link"]) == "socks5://***@1.1.1.1:1080"
    upd = store.update_tap(e1["id"], {"name": "甲改"})
    assert upd["name"] == "甲改" and upd["proxy_port"] == e1["proxy_port"]
    store.delete_tap(e2["id"])
    assert store.get_tap(e2["id"]) is None


def test_args():
    tap = {"id": "tap-01", "seed": 12345678, "platform": "windows", "platform_version": "10",
           "brand": "Chrome", "language": "en-US", "timezone": "America/New_York",
           "dpr": 1.25, "window": "1280x800", "extra_flags": ""}
    args = build_args(tap, "chrome.exe", 18081)
    joined = " ".join(args)
    assert "--fingerprint=12345678" in joined
    assert "--fingerprint-platform=windows" in joined
    assert "--proxy-server=socks5://127.0.0.1:18081" in joined
    assert "--force-device-scale-factor=1.25" in joined
    assert "--window-size=1280,800" in joined
    args2 = build_args({**tap, "window": "maximized", "dpr": 1.0}, "chrome.exe", None)
    assert "--start-maximized" in args2 and not any(a.startswith("--proxy-server") for a in args2)


def test_manifest():
    m = kernel_mod.load_manifest()
    assert m["version"] == "148.0.7778.215"
    assert len(m["sha256"]) == 64 and m["size"] == 189767686
    srcs = kernel_mod.all_sources(m)
    assert srcs and all("{file}" in s["url"] for s in srcs)


def test_platform_entries():
    m = kernel_mod.load_manifest()
    plats = m["platforms"]
    assert plats["windows"]["kind"] == "zip" and plats["windows"]["exe_name"] == "chrome.exe"
    assert plats["macos"]["kind"] == "dmg" and plats["macos"]["file"].endswith(".dmg")
    assert plats["linux"]["kind"] == "tar.xz" and plats["linux"]["exe_name"] == "chrome"
    for key in ("windows", "macos", "linux"):
        orig = kernel_mod.platform_key
        kernel_mod.platform_key = lambda k=key: k
        try:
            e = kernel_mod.platform_entry(m)
            assert e["file"] == plats[key]["file"] and e["sha256"] == plats[key]["sha256"]
        finally:
            kernel_mod.platform_key = orig
    # 扁平旧清单原样返回（远程更新清单兼容）
    flat = {"version": "1.0", "file": "x.zip", "sha256": "0" * 64, "size": 1}
    assert kernel_mod.platform_entry(flat) is flat


def test_tar_install():
    import io
    import tarfile
    from pathlib import Path
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz") as t:
        data = b"#!/bin/sh\necho fake chrome\n"
        info = tarfile.TarInfo("ungoogled-chromium-fake/chrome")
        info.size = len(data)
        info.mode = 0o755
        t.addfile(info, io.BytesIO(data))
    pkg = Path(os.environ["CILANTROTAB_HOME"]) / "fake-kernel.tar.xz"
    pkg.write_bytes(buf.getvalue())
    km = kernel_mod.KernelManager()
    exe = km._install_tar(pkg)
    assert exe.is_file() and exe.name == "chrome"
    assert kernel_mod.chrome_exe() == exe


def test_singbox_extract():
    import io
    import tarfile
    import zipfile
    from pathlib import Path
    from cilantrotab import updates
    home = Path(os.environ["CILANTROTAB_HOME"])
    payload = b"FAKE-SINGBOX-BINARY" * 10
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        info = tarfile.TarInfo("sing-box-1.14.7-linux-amd64/sing-box")
        info.size = len(payload)
        t.addfile(info, io.BytesIO(payload))
    gz = home / "sb.tar.gz"
    gz.write_bytes(buf.getvalue())
    assert updates.extract_singbox_member(gz) == payload
    zp = home / "sb.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("sing-box-1.14.7-windows-amd64/sing-box.exe", payload)
    assert updates.extract_singbox_member(zp) == payload



def test_advanced_settings_args():
    base = {"id": "tap-t", "name": "t", "seed": 42, "platform": "windows", "language": "en-US",
            "timezone": "UTC", "window": "1280x800", "dpr": 1.0, "brand": "Chrome",
            "platform_version": "", "proxy_link": "", "extra_flags": ""}
    tap = store.validate_tap(dict(base))
    args = build_args(tap, "/bin/chrome", None)
    assert not any(a.startswith("--disable-spoofing") for a in args), "全勾选不应出现 disable-spoofing"
    assert "--disable-gpu" in args, "硬件加速默认应为软件渲染"
    assert not any("hardware-concurrency" in a for a in args), "CPU 跟随种子不应指定核数"
    tap2 = store.validate_tap(dict(base, noise_canvas=False, noise_audio=False,
                                   cpu_cores=12, disable_webgpu=True, gpu_accel="on"))
    args2 = build_args(tap2, "/bin/chrome", None)
    assert "--disable-spoofing=canvas,audio" in args2, args2
    assert "--fingerprint-hardware-concurrency=12" in args2
    assert "--disable-features=WebGPU" in args2 and "--disable-unsafe-webgpu" in args2
    assert "--disable-gpu" not in args2, "硬件加速开启不应带 disable-gpu"
    tap3 = store.validate_tap(dict(base, noise_webgl=False, noise_clientrects=False,
                                   noise_font=False))
    args3 = build_args(tap3, "/bin/chrome", None)
    assert "--disable-spoofing=gpu,clientrects,font" in args3, args3
    bad = store.validate_tap(dict(base, cpu_cores=9999, gpu_accel="x", dnt="y"))
    assert bad["cpu_cores"] == 0 and bad["gpu_accel"] == "default" and bad["dnt"] == "default"


def test_transfer_config_roundtrip():
    from cilantrotab import transfer
    tap = store.create_tap({"name": "迁移测试", "seed": 42424242, "platform": "windows",
                            "noise_canvas": False, "cpu_cores": 6})
    pkg = transfer.export_package([tap["id"]], "config", lambda _id: False)
    assert pkg.suffix == ".cttap" and pkg.is_file()
    created = transfer.import_package(pkg)
    assert len(created) == 1 and created[0]["id"] != tap["id"]
    clone = store.get_tap(created[0]["id"])
    assert clone["seed"] == 42424242 and clone["noise_canvas"] is False
    assert clone["cpu_cores"] == 6 and clone["proxy_port"] != tap["proxy_port"]




def test_transfer_legacy_ctenv_import():
    # 旧 .ctenv 包（格式标记 cilantrotab-ctenv）必须仍可导入
    import json
    import zipfile
    from cilantrotab import transfer
    tap = store.create_tap({"name": "旧包测试", "seed": 777})
    pkg = transfer.export_package([tap["id"]], "config", lambda _id: False)
    legacy = pkg.with_suffix(".ctenv")
    with zipfile.ZipFile(pkg) as zin:
        items = {n: zin.read(n) for n in zin.namelist()}
    man = json.loads(items["manifest.json"].decode("utf-8"))
    man["format"] = "cilantrotab-ctenv"
    items["manifest.json"] = json.dumps(man, ensure_ascii=False).encode("utf-8")
    with zipfile.ZipFile(legacy, "w", zipfile.ZIP_DEFLATED) as zout:
        for n, data in items.items():
            zout.writestr(n, data)
    created = transfer.import_package(legacy)
    assert len(created) == 1
    assert store.get_tap(created[0]["id"])["seed"] == 777

def test_updates_gating():
    import os
    import tempfile
    from cilantrotab import server as server_mod
    from cilantrotab import updates
    assert updates.chromium_known_bad("150.0.7871.186")
    assert not updates.chromium_known_bad("148.0.7778.215")
    assert not updates.chromium_known_bad("")
    # 换一个全新家目录（未装内核）：有候选新版也不提示更新，但已知问题要标出
    os.environ["CILANTROTAB_HOME"] = tempfile.mkdtemp(prefix="cilantrotab-fresh-")
    app = server_mod.App()
    app.update_candidates["chromium"] = {"version": "150.0.7871.186"}
    view = app.updates_view()["chromium"]
    assert view["installed"] is False and view["available"] is False, view
    assert view["known_bad"] is True, view

def test_labels():
    import os
    import tempfile
    os.environ["CILANTROTAB_HOME"] = tempfile.mkdtemp(prefix="cilantrotab-labels-")
    from cilantrotab import server as server_mod
    assert server_mod.load_labels() == {"groups": [], "tags": []}
    d = server_mod.add_label_group("店铺")
    assert d["groups"] == ["店铺"]
    d = server_mod.add_label_group("店铺")  # 重复添加不重复存
    assert d["groups"] == ["店铺"]
    d = server_mod.add_label_group("  ")
    assert d["groups"] == ["店铺"]
    d = server_mod.add_label_tag("muse", "purple")
    assert d["tags"] == [{"name": "muse", "color": "purple"}]
    d = server_mod.add_label_tag("muse", "red")  # 同名改色
    assert d["tags"] == [{"name": "muse", "color": "red"}]
    d = server_mod.add_label_tag("vip", "bogus")  # 非法颜色回紫
    assert d["tags"][1] == {"name": "vip", "color": "purple"}
    # 重新读盘一致
    d2 = server_mod.load_labels()
    assert d2["groups"] == ["店铺"] and len(d2["tags"]) == 2


def test_webrtc_and_follow_fields():
    from cilantrotab import launcher, store
    base = {"id": "tap-w", "name": "w", "seed": 42, "proxy_link": ""}
    t = store.validate_tap(dict(base, webrtc_policy="noudp"))
    args = launcher.build_args(t, "/bin/chrome", None)
    assert any("disable_non_proxied_udp" in a for a in args), args
    t = store.validate_tap(dict(base, webrtc_policy="public"))
    args = launcher.build_args(t, "/bin/chrome", None)
    assert any("default_public_interface_only" in a for a in args), args
    t = store.validate_tap(dict(base, webrtc_policy="bogus"))
    assert t["webrtc_policy"] == "default"
    args = launcher.build_args(t, "/bin/chrome", None)
    assert not any("webrtc-ip-handling" in a for a in args)
    # 跟随开关：布尔归一化
    t = store.validate_tap(dict(base, lang_follow=1, tz_follow=""))
    assert t["lang_follow"] is True and t["tz_follow"] is False
    # gpu_accel 的 off 与 default 同效，归一化为 default
    t = store.validate_tap(dict(base, gpu_accel="off"))
    assert t["gpu_accel"] == "default"
    print("test_webrtc_and_follow_fields PASS")


def test_v110_api_cdp_exit():
    import time as _time
    from cilantrotab import proxycache, store, transfer
    from cilantrotab.proxy import link_info
    from cilantrotab.server import compute_warnings
    # 协议识别与加密标识（只解析不拨测）
    assert link_info("vless://u@h.example.com:443?security=reality#x")["encrypted"] is True
    assert link_info("anytls://p@h.example.com:443#x")["protocol"] == "anytls"
    assert link_info("socks5://u:p@h.example.com:1080")["encrypted"] is False
    assert link_info("http://u:p@h.example.com:8080")["encrypted"] is False
    assert link_info("https://u:p@h.example.com:8443")["encrypted"] is True
    # cdp_enabled 字段归一化
    t = store.validate_tap({"id": "tap-c", "name": "c", "seed": 7, "cdp_enabled": 1})
    assert t["cdp_enabled"] is True
    t = store.validate_tap({"id": "tap-c", "name": "c", "seed": 7})
    assert t["cdp_enabled"] is False
    # 出口缓存：写/读/新鲜度/导入不覆盖更新的本机记录
    link = "vless://u@cache.example.com:443#x"
    proxycache.put(link, {"ok": True, "ip": "9.9.9.9", "country": "US",
                          "timezone": "America/New_York", "protocol": "vless",
                          "encrypted": True, "checked_at": int(_time.time()),
                          "source": "local"})
    rec = proxycache.get(link)
    assert rec and rec["ip"] == "9.9.9.9" and proxycache.is_fresh(rec)
    older = dict(rec, checked_at=int(_time.time()) - 100000, source="import")
    assert proxycache.put_import(link, older)["source"] == "local"
    # 同出口警告：同链接、同 IP 不同链接、直连共用
    taps = [{"id": "a", "name": "A", "proxy_link": "L1"},
            {"id": "b", "name": "B", "proxy_link": "L1"},
            {"id": "c", "name": "C", "proxy_link": "L2"},
            {"id": "d", "name": "D", "proxy_link": ""},
            {"id": "e", "name": "E", "proxy_link": ""}]
    recs = {"L1": {"ok": True, "ip": "1.1.1.1"}, "L2": {"ok": True, "ip": "1.1.1.1"}}
    w = compute_warnings(taps, recs)
    assert w["a"][0]["type"] == "same_link" and w["a"][1]["type"] == "same_exit"
    assert w["c"][0]["type"] == "same_exit" and w["c"][0]["with"] == ["A", "B"]
    assert w["d"][0]["type"] == "direct_shared"
    # 导出带出口记录、导入恢复缓存
    tap = store.create_tap({"name": "exit-port", "proxy_link": link})
    out = transfer.export_package([tap["id"]], "config", lambda _id: False)
    import zipfile as _zf
    with _zf.ZipFile(out) as z:
        man = json.loads(z.read("manifest.json").decode("utf-8"))
    assert man["taps"][0]["exit"]["ip"] == "9.9.9.9", man["taps"][0]
    created = transfer.import_package(out)
    rec2 = proxycache.get(link)
    assert created and rec2 and rec2["ip"] == "9.9.9.9"
    print("test_v110_api_cdp_exit PASS")


def test_v111_numbers():
    """v1.1.1 环境编号：创建递增、删除不复用、全删后继续、按号可查、
    更新不改号、存量无号按创建时间补号。"""
    from cilantrotab import server as srv
    a = store.create_tap({"name": "num-a"})
    b = store.create_tap({"name": "num-b"})
    c = store.create_tap({"name": "num-c"})
    assert b["num"] == a["num"] + 1 and c["num"] == b["num"] + 1
    store.delete_tap(b["id"])
    d = store.create_tap({"name": "num-d"})
    assert d["num"] == c["num"] + 1, "删号后复用了"
    assert store.get_tap_by_num(a["num"])["id"] == a["id"]
    assert srv.resolve_tap_ref(str(a["num"])) == a["id"]
    assert srv.resolve_tap_ref("#" + str(a["num"])) == a["id"]
    assert srv.resolve_tap_ref(a["id"]) == a["id"]
    assert srv.resolve_tap_ref("999999") is None
    upd = store.update_tap(a["id"], {"name": "num-a2", "num": 777})
    assert upd["num"] == a["num"], "更新改了编号"
    for t in (a, c, d):
        store.delete_tap(t["id"])
    e = store.create_tap({"name": "num-e"})
    assert e["num"] == d["num"] + 1, "全删后计数器回退了"
    # 存量补号：手工写一份无 num 的 taps.json，清掉计数器
    import json as _json
    raw = [{"id": "tap-91", "name": "old-1", "created_at": 100, "proxy_port": 18091},
           {"id": "tap-92", "name": "old-2", "created_at": 50, "proxy_port": 18092}]
    from cilantrotab import paths as _paths
    _paths.store_file().write_text(_json.dumps(raw), encoding="utf-8")
    _paths.app_home().joinpath("tap-seq.json").unlink(missing_ok=True)
    taps = store.list_taps()
    by_id = {t["id"]: t for t in taps}
    assert by_id["tap-92"]["num"] == 1 and by_id["tap-91"]["num"] == 2, by_id
    f = store.create_tap({"name": "num-f"})
    assert f["num"] == 3
    print("test_v111_numbers PASS")


def test_v112_cdp_fixed_port():
    # validate_tap 对 cdp_port 的规范化
    t1 = store.validate_tap({"name": "a", "cdp_port": "12345"})
    assert t1["cdp_port"] == 12345
    t2 = store.validate_tap({"name": "a", "cdp_port": 99999})
    assert t2["cdp_port"] == 0
    t3 = store.validate_tap({"name": "a", "cdp_port": -5})
    assert t3["cdp_port"] == 0
    t4 = store.validate_tap({"name": "a"})
    assert t4["cdp_port"] == 0
    # pick_port：0 -> 随机空闲口；空闲的指定口 -> 原样；被占用的指定口 -> 换新口
    from cilantrotab import cdp as cdp_mod
    p0 = cdp_mod.pick_port(0)
    assert p0 > 0 and cdp_mod.port_free(p0)
    p1 = cdp_mod.free_port()
    assert cdp_mod.pick_port(p1) == p1
    import socket as _s
    hold = _s.socket(); hold.bind(("127.0.0.1", 0))
    busy = int(hold.getsockname()[1])
    p2 = cdp_mod.pick_port(busy)
    assert p2 != busy and p2 > 0
    hold.close()
    # 导出配置不带 cdp_port（导入到新机器重新分配）
    from cilantrotab import transfer
    cfg = transfer._export_config({"id": "x", "name": "n", "cdp_port": 23456, "seed": "1"})
    assert "cdp_port" not in cfg


def test_v112_api_settings():
    # 新模型：api_enabled 总开关 + 外部令牌 + 内部凭证；旧文件自动迁移
    import json as _json
    from cilantrotab import server as srv
    f = srv._api_settings_file()
    f.write_text(_json.dumps({"enabled": True, "token": "ext-old-1234"}), encoding="utf-8")
    s = srv.load_api_settings()
    assert s["api_enabled"] is True and s["token"] == "ext-old-1234" and s["internal"] == ""
    s2 = srv.ensure_api_settings()
    assert s2["token"] == "ext-old-1234" and len(s2["internal"]) >= 16
    s3 = srv.load_api_settings()
    assert s3["internal"] == s2["internal"] and s3["api_enabled"] is True
    # 全新文件：默认关，令牌与内部凭证都生成且互不相同
    f.write_text("{}", encoding="utf-8")
    s4 = srv.ensure_api_settings()
    assert s4["api_enabled"] is False and s4["token"] and s4["internal"] and s4["token"] != s4["internal"]


def test_v113_persona_allocation():
    # 指纹信号分配：目录内自动分配不重叠、手填种子走 checking、改种子重新 checking
    import time as _time
    from cilantrotab import persona as _persona
    fake = {
        "kernel": "test", "platform": "windows", "cores_pool": [8, 16, 24],
        "buckets": [
            {"gpu": "GPU-ONE", "mem": 8, "audio": "aud-a",
             "seeds": [{"seed": 11111111, "cores": 8},
                       {"seed": 22222222, "cores": 8},
                       {"seed": 33333333, "cores": 16}]},
            {"gpu": "GPU-TWO", "mem": 16, "audio": "aud-b",
             "seeds": [{"seed": 44444444, "cores": 8}]},
        ],
    }
    _persona._catalog_cache = fake
    try:
        keys = set()
        for i in range(3):
            tap = store.create_tap({"name": f"persona-{i}", "platform": "windows"})
            p = tap["persona"]
            assert p["status"] == "ready" and p["source"] == "catalog", p
            k = _persona.key_of(p)
            assert k and k not in keys, k
            keys.add(k)
        # 手动指定核数：键以指定核数为准，仍不许撞
        tap = store.create_tap({"name": "persona-pin", "platform": "windows",
                                "cpu_cores": 24})
        assert tap["persona"]["cores"] == 24
        assert _persona.key_of(tap["persona"]) not in keys
        keys.add(_persona.key_of(tap["persona"]))
        # 已发出的种子绝不复发
        used_seeds = {t.get("seed") for t in store.list_taps()}
        alloc = _persona.allocate(store.list_taps())
        assert alloc is None or alloc["seed"] not in used_seeds
        # 手填种子：checking 待量测，来源 manual
        tap = store.create_tap({"name": "persona-manual", "platform": "windows",
                                "seed": 55555555})
        assert tap["persona"]["status"] == "checking"
        assert tap["persona"]["source"] == "manual"
        # 只改备注不触发重新量测；改种子触发
        tap2 = store.update_tap(tap["id"], {"note": "x"})
        assert tap2["persona"]["status"] == "checking"
        store.set_persona(tap["id"], {"gpu": "G", "mem": 8, "audio": "a",
                                       "cores": 8, "source": "measured",
                                       "status": "ready", "since": int(_time.time())})
        tap3 = store.update_tap(tap["id"], {"note": "y"})
        assert tap3["persona"]["status"] == "ready"
        tap4 = store.update_tap(tap["id"], {"seed": 66666666})
        assert tap4["persona"]["status"] == "checking"
        # 硬上限：checking 超过 10 秒视为放行
        old = {"persona": {"status": "checking", "since": int(_time.time()) - 20}}
        assert _persona.effective_status(old) == "ready"
        now = {"persona": {"status": "checking", "since": int(_time.time())}}
        assert _persona.effective_status(now) == "checking"
        # 库存耗尽：allocate 返回 None
        tiny = {"cores_pool": [8], "buckets": [
            {"gpu": "ONLY", "mem": 8, "audio": "a",
             "seeds": [{"seed": 99999999, "cores": 8}]}]}
        _persona._catalog_cache = tiny
        used = [{"seed": 99999999, "persona": {"gpu": "ONLY", "mem": 8,
                  "audio": "a", "cores": 8, "status": "ready"}}]
        assert _persona.allocate(used) is None
    finally:
        _persona._catalog_cache = {}  # 关掉目录，别影响后面的用例


def test_health():
    from cilantrotab import health as H

    now = 1_700_000_000
    # 记录形状收敛：坏数据回落空记录，好数据保留
    assert H.normalize_record(None)["checked_at"] == 0
    assert H.normalize_record({"items": {"exit": {"status": "nope"}}})["items"]["exit"]["status"] == "unknown"
    rec = H.empty_record()
    # 首次拨测成功：出口 ok，快照落盘
    H.apply_probe(rec, {"ok": True, "ip": "1.2.3.4", "country": "US",
                        "region": "CA", "timezone": "America/Los_Angeles"}, now)
    assert rec["items"]["exit"]["status"] == "ok" and rec["exit"]["ip"] == "1.2.3.4"
    # 仅 IP 变化（同国家）：仍 ok，快照更新
    H.apply_probe(rec, {"ok": True, "ip": "1.2.3.9", "country": "US",
                        "region": "CA", "timezone": "America/Los_Angeles"}, now + 10)
    assert rec["items"]["exit"]["status"] == "ok" and rec["exit"]["ip"] == "1.2.3.9"
    # 国家变化：warn
    H.apply_probe(rec, {"ok": True, "ip": "5.6.7.8", "country": "JP",
                        "region": "", "timezone": "Asia/Tokyo"}, now + 20)
    assert rec["items"]["exit"]["status"] == "warn" and rec["exit"]["country"] == "JP"
    # 拨测失败：bad，且不覆盖上次已知出口
    H.apply_probe(rec, {"ok": False, "error": "连接超时"}, now + 30)
    assert rec["items"]["exit"]["status"] == "bad" and rec["exit"]["ip"] == "5.6.7.8"
    # 本地组件问题：unknown
    H.apply_probe(rec, None, now + 40)
    assert rec["items"]["exit"]["status"] == "unknown"

    # 对齐：无快照 unknown；时区不符 warn；语言不符 warn；全对齐 ok
    tap = {"timezone": "Asia/Tokyo", "language": "ja-JP"}
    snap = {"ip": "5.6.7.8", "country": "JP", "region": "", "timezone": "Asia/Tokyo", "at": now}
    assert H.compute_align(tap, None, now)["status"] == "unknown"
    assert H.compute_align(tap, snap, now)["status"] == "ok"
    assert H.compute_align({**tap, "timezone": "UTC"}, snap, now)["status"] == "warn"
    assert H.compute_align({**tap, "language": "en-US"}, snap, now)["status"] == "warn"
    # 国家不在语言表里：只查时区，不误报
    snap2 = {**snap, "country": "IS", "timezone": "Atlantic/Reykjavik"}
    assert H.compute_align({**tap, "timezone": "Atlantic/Reykjavik"}, snap2, now)["status"] == "ok"

    # 撞车：同信号组合键的两环境互撞，未定案的不算
    p = {"gpu": "G", "mem": 8, "audio": "a", "cores": 8, "status": "ready"}
    taps = [{"id": "a", "name": "甲", "num": 1, "persona": dict(p)},
            {"id": "b", "name": "乙", "num": 2, "persona": dict(p)},
            {"id": "c", "name": "丙", "num": 3, "persona": {**p, "gpu": "H"}},
            {"id": "d", "name": "丁", "num": 4, "persona": {**p, "status": "checking"}}]
    cmap = H.collision_map(taps)
    assert set(cmap) == {"a", "b"} and "#2 乙" in cmap["a"][0]
    # 视图汇总：撞车让 summary 变 warn
    v = H.view({"id": "a", "persona": dict(p), "health": None}, cmap=cmap)
    assert v["summary"] == "warn" and v["items"]["collision"]["status"] == "warn"
    v2 = H.view({"id": "c", "persona": {**p, "gpu": "H"}, "health": None}, cmap=cmap)
    assert v2["items"]["collision"]["status"] == "ok"

    # WebRTC 候选解析与判定
    cands = ["candidate:1 1 udp 100 192.168.1.5 5000 typ host",
             "candidate:2 1 udp 100 9.9.9.9 6000 typ srflx raddr 192.168.1.5 rport 5000",
             "candidate:3 1 udp 100 abc123.local 7000 typ host"]
    parsed = H.parse_candidates(cands)
    assert parsed["srflx"] == ["9.9.9.9"] and parsed["host_ip"] == ["192.168.1.5"]
    # srflx 与出口一致 ok；不一致 bad（泄漏）；无 srflx 有裸局域网 warn；全无 unknown
    assert H.judge_webrtc(parsed, "9.9.9.9", True)[0] == "ok"
    assert H.judge_webrtc(parsed, "1.1.1.1", True)[0] == "bad"
    assert H.judge_webrtc({"srflx": [], "host_ip": ["10.0.0.2"]}, "", True)[0] == "warn"
    assert H.judge_webrtc({"srflx": [], "host_ip": []}, "", True)[0] == "unknown"
    # 有代理但无出口记录可比对：unknown，不误判
    assert H.judge_webrtc(parsed, "", True)[0] == "unknown"

    # 结构化文案 code/args：双语拼装靠它，detail 中文整句保留
    st, dt, code, args = H.judge_webrtc(parsed, "1.1.1.1", True)
    assert code == "webrtc_leak" and args["ips"] == ["9.9.9.9"] and args["exit"] == "1.1.1.1"
    assert H.judge_webrtc(parsed, "9.9.9.9", True)[2] == "webrtc_ok_exit"
    assert H.judge_webrtc(parsed, "", False)[2] == "webrtc_ok_direct"
    rec2 = H.empty_record()
    H.apply_probe(rec2, {"ok": True, "ip": "5.6.7.8", "country": "JP",
                         "region": "", "timezone": "Asia/Tokyo"}, now)
    assert rec2["items"]["exit"]["code"] == "exit_ok"
    H.apply_probe(rec2, {"ok": True, "ip": "5.6.7.9", "country": "KR",
                         "region": "", "timezone": "Asia/Seoul"}, now)
    assert rec2["items"]["exit"]["code"] == "exit_country_changed"
    assert rec2["items"]["exit"]["args"]["old"] == "JP"
    al = H.compute_align({"timezone": "UTC", "language": "en-US"},
                         rec2["exit"], now)
    assert al["code"] == "align_mismatch"
    assert {p["code"] for p in al["args"]["problems"]} == {"tz_mismatch", "lang_mismatch"}
    # 视图 top：warn/bad 时给出代表项（优先级 webrtc > exit > align > collision）
    vt = H.view({"id": "a", "persona": dict(p), "health": rec2}, cmap=cmap)
    assert vt["top"] and vt["top"]["key"] == "exit" and vt["top"]["status"] == "warn"
    vok = H.view({"id": "c", "persona": {**p, "gpu": "H"}, "health": None}, cmap=cmap)
    assert vok["top"] is None
    # normalize 保留 code/args，坏 args 回落空 dict
    nr = H.normalize_record({"items": {"exit": {"status": "ok", "detail": "x",
                                                 "code": "exit_ok", "args": {"ip": "1.1.1.1"}}}})
    assert nr["items"]["exit"]["code"] == "exit_ok" and nr["items"]["exit"]["args"]["ip"] == "1.1.1.1"
    nr2 = H.normalize_record({"items": {"exit": {"status": "ok", "args": "bad"}}})
    assert nr2["items"]["exit"]["args"] == {}

    # 汇总优先级
    assert H.summarize(["ok", "warn", "bad"]) == "bad"
    assert H.summarize(["ok", "warn"]) == "warn"
    assert H.summarize(["unknown", "ok"]) == "ok"
    assert H.summarize(["unknown"]) == "unknown"

    # store 归一化：health 坏值丢弃，好值保留标准形状
    t1 = store.create_tap({"name": "体检甲"})
    assert t1["health"] is None
    upd = store.update_tap(t1["id"], {"health": rec})
    assert upd["health"]["exit"]["country"] == "JP"
    store.delete_tap(t1["id"])


if __name__ == "__main__":
    test_webrtc_and_follow_fields()
    for name, fn in sorted({k: v for k, v in globals().items() if k.startswith("test_")}.items()):
        fn()
        print(f"  ok {name}")
    print("ALL PASS")


