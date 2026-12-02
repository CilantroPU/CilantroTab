"""官方更新检测：只查 GitHub 官方 Releases（fingerprint-chromium / sing-box）。

原则（用户定）：拉官方、不拉自建镜像清单；只提示、永不自动更新；
下载文件的真伪由 GitHub 资产自带的 digest（SHA256）决定，镜像只负责送达。
检测在后台线程跑，失败静默（断网/限流都不打扰用户）。
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
import urllib.request
import zipfile
from pathlib import Path

from . import __version__, dlutil, paths

API = "https://api.github.com"
CHROMIUM_REPO = "adryfish/fingerprint-chromium"
SINGBOX_REPO = "SagerNet/sing-box"
APP_REPO = "CilantroPU/CilantroTab"  # CilantroTab 自己的仓库；留空 = 不检测软件更新
BUNDLED_SINGBOX_VERSION = "1.14.4"  # 与 build/build.bat 钉死的随包版本一致
_MIRRORS = ("https://gh-proxy.com/", "https://ghfast.top/")


def _get_json(url: str, timeout: float = 5.0) -> dict:
    req = urllib.request.Request(url, headers={
        "User-Agent": f"CilantroTab/{__version__}",
        "Accept": "application/vnd.github+json",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def ver_tuple(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", str(v or "")))


def is_newer(latest: str, current: str) -> bool:
    a, b = ver_tuple(latest), ver_tuple(current)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


# 已知问题内核版本：升到这些版本会踩已确认的缺陷。界面对名单内的版本改用
# 警告卡 + 二次确认（缺陷文案在前端 i18n 的 kernelBadDesc 等键）。
KNOWN_BAD_CHROMIUM = {
    "150.0.7871.186",  # Canvas 指纹读回崩溃（上游 issue #112）：X、browserscan 等页面崩溃
}


def chromium_known_bad(version: str) -> bool:
    return str(version or "") in KNOWN_BAD_CHROMIUM


def _asset_info(release: dict, pred) -> dict | None:
    for asset in release.get("assets") or []:
        name = str(asset.get("name") or "")
        if not pred(name):
            continue
        digest = str(asset.get("digest") or "")
        if not digest.startswith("sha256:"):
            return None  # 官方没给哈希就不提供更新（无法验真伪）
        return {
            "version": str(release.get("tag_name") or "").lstrip("v"),
            "file": name,
            "size": int(asset.get("size") or 0),
            "sha256": digest.split(":", 1)[1].lower(),
            "url": str(asset.get("browser_download_url") or ""),
        }
    return None


def host_os() -> str:
    """当前运行平台：windows / macos / linux。"""
    import sys
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def host_arch() -> str:
    """sing-box 资产用的架构名：amd64 / arm64。"""
    import platform
    m = platform.machine().lower()
    return "arm64" if m in ("arm64", "aarch64") else "amd64"


def latest_chromium() -> dict | None:
    """fingerprint-chromium 最新正式版中当前平台的资产信息。"""
    rel = _get_json(f"{API}/repos/{CHROMIUM_REPO}/releases/latest")
    os_key = host_os()
    if os_key == "windows":
        pred = lambda n: n.startswith("ungoogled-chromium_") and n.endswith("_windows_x64.zip")  # noqa: E731
    elif os_key == "macos":
        pred = lambda n: n.startswith("ungoogled-chromium_") and n.endswith("_macos.dmg")  # noqa: E731
    else:
        pred = lambda n: n.startswith("ungoogled-chromium-") and n.endswith("_linux.tar.xz")  # noqa: E731
    return _asset_info(rel, pred)


def latest_singbox() -> dict | None:
    """sing-box 最新正式版中当前平台/架构的资产信息。"""
    rel = _get_json(f"{API}/repos/{SINGBOX_REPO}/releases/latest")
    os_key, arch = host_os(), host_arch()
    if os_key == "windows":
        suffix = "-windows-amd64.zip"
    elif os_key == "macos":
        suffix = f"-darwin-{arch}.tar.gz"
    else:
        suffix = f"-linux-{arch}.tar.gz"
    return _asset_info(rel, lambda n: n.startswith("sing-box-") and n.endswith(suffix))


def latest_app() -> dict | None:
    """CilantroTab 最新正式版（查自己仓库的 Releases；未配置仓库时返回 None）。"""
    if not APP_REPO:
        return None
    rel = _get_json(f"{API}/repos/{APP_REPO}/releases/latest")
    tag = str(rel.get("tag_name") or "").lstrip("v")
    if not tag:
        return None
    return {"version": tag, "url": str(rel.get("html_url") or "")}


def candidate_chromium_manifest(info: dict) -> dict:
    """把官方资产信息组装成 kernel.py 能用的清单（直连 + 公共镜像源）。"""
    url = info["url"]
    fname = str(info["file"]).lower()
    if fname.endswith(".dmg"):
        exe_name, kind = "Chromium", "dmg"
    elif fname.endswith((".tar.xz", ".tar.gz")):
        exe_name, kind = "chrome", "tar.xz"
    else:
        exe_name, kind = "chrome.exe", "zip"
    return {
        "name": "fingerprint-chromium",
        "version": info["version"],
        "file": info["file"],
        "size": info["size"],
        "sha256": info["sha256"],
        "exe_name": exe_name,
        "kind": kind,
        "sources": [{"name": "GitHub 直连", "url": url}] + [
            {"name": f"公共镜像 {i + 1}", "url": m + url} for i, m in enumerate(_MIRRORS)],
    }


def extract_singbox_member(archive_path: Path) -> bytes:
    """从官方 sing-box 压缩包（zip 或 tar.gz）里取出主程序的字节（按文件头识别格式）。"""
    import tarfile
    with open(archive_path, "rb") as fp:
        magic = fp.read(2)
    if magic == b"\x1f\x8b":  # gzip → tar.gz
        with tarfile.open(archive_path, "r:*") as t:
            member = next((mm for mm in t.getmembers() if mm.isfile() and (
                mm.name.endswith("/sing-box") or mm.name == "sing-box"
                or mm.name.endswith("/sing-box.exe") or mm.name == "sing-box.exe")), None)
            if member is None:
                raise IOError("压缩包里找不到 sing-box 主程序")
            f = t.extractfile(member)
            if f is None:
                raise IOError("压缩包里的 sing-box 主程序读不出来")
            return f.read()
    with zipfile.ZipFile(archive_path) as z:
        member = next((n for n in z.namelist()
                       if n.endswith("/sing-box.exe") or n == "sing-box.exe"
                       or n.endswith("/sing-box") or n == "sing-box"), None)
        if member is None:
            raise IOError("压缩包里找不到 sing-box 主程序")
        return z.read(member)


# ------------------------------------------------------------ sing-box 本地更新
def _singbox_state_file() -> Path:
    """旧版更新标记（仅作兼容读取）。"""
    return paths.app_home() / "singbox-update.json"


def _singbox_version_file() -> Path:
    return paths.app_home() / "singbox-version.json"


def write_singbox_version(version: str) -> None:
    """记录数据目录 bin/ 里 sing-box 的版本（安装与更新共用）。"""
    try:
        _singbox_version_file().write_text(
            json.dumps({"version": version}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def current_singbox_version() -> str:
    """当前生效的 sing-box 版本；没装返回空串。

    数据目录 bin/ 里的以版本标记为准；只有旧版随包/其他位置的按随包版本；
    哪里都找不到即未安装。
    """
    override = paths.app_home() / "bin" / ("sing-box.exe" if _is_win() else "sing-box")
    if override.is_file():
        for f in (_singbox_version_file(), _singbox_state_file()):
            if f.is_file():
                try:
                    v = str(json.loads(f.read_text(encoding="utf-8")).get("version") or "")
                    if v:
                        return v
                except (OSError, ValueError):
                    pass
        return ""
    if paths.singbox_bin() is not None:
        return BUNDLED_SINGBOX_VERSION
    return ""


def _is_win() -> bool:
    import os
    return os.name == "nt"


def _sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class SingboxUpdater:
    """把官方 sing-box zip 下载、验哈希、解压到数据目录 bin/（优先级高于随包版本）。

    注意：若数据目录里的 sing-box.exe 正在被运行中的环境占用（Windows 文件锁），
    替换会失败并给出中文提示，先停掉所有环境再更新即可。
    """

    def __init__(self) -> None:
        self.state: dict = {"status": "idle", "error": "", "version": ""}
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def start(self, info: dict) -> bool:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False
            self._thread = threading.Thread(target=self._run, args=(info,), daemon=True)
            self._thread.start()
            return True

    def _run(self, info: dict) -> None:
        try:
            self.state = {"status": "downloading", "error": "", "version": info["version"]}
            dl_dir = paths.kernels_dir() / "downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            zip_path = dl_dir / info["file"]
            urls = [info["url"]] + [m + info["url"] for m in _MIRRORS]
            part = zip_path.with_name(zip_path.name + ".part")
            last_err: Exception | None = None
            for i, url in enumerate(urls):
                try:
                    dlutil.download(url, part, int(info["size"] or 0),
                                    check_speed=i < len(urls) - 1,
                                    ua=f"CilantroTab/{__version__}")
                    part.replace(zip_path)
                    break
                except Exception as e:  # noqa: BLE001 - 换下一个源
                    last_err = e
            else:
                raise IOError(f"所有下载源都失败：{last_err}")
            if zip_path.stat().st_size != info["size"]:
                raise IOError("下载大小与官方不一致，已放弃")
            self.state["status"] = "verifying"
            if _sha256_of(zip_path) != info["sha256"]:
                raise IOError("SHA256 校验不通过，已放弃")
            exe_name = "sing-box.exe" if _is_win() else "sing-box"
            data = extract_singbox_member(zip_path)
            bin_dir = paths.app_home() / "bin"
            bin_dir.mkdir(parents=True, exist_ok=True)
            target = bin_dir / exe_name
            tmp = bin_dir / (exe_name + ".tmp")
            tmp.write_bytes(data)
            try:
                tmp.replace(target)
            except OSError:
                tmp.unlink(missing_ok=True)
                raise IOError("sing-box 正在被运行中的环境占用，请先停止所有环境再更新")
            write_singbox_version(info["version"])
            self.state = {"status": "done", "error": "", "version": info["version"]}
        except Exception as e:  # noqa: BLE001
            self.state = {"status": "error", "error": str(e), "version": info.get("version", "")}
