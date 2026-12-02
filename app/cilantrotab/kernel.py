"""指纹 Chromium 内核管理：多源降级下载（断点续传）→ SHA256 校验 → 解压 → 定位 chrome.exe。

安全要点：客户端内置钉死的 SHA256（kernel.json，随程序分发），镜像只负责可达性，
包的真伪由哈希决定；校验不过直接丢弃并换下一个源。mirrors.json（数据目录）可追加自有镜像。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from . import dlutil, paths

_CHUNK = 1 << 18


def load_manifest() -> dict:
    p = paths.resource_dir() / "kernel.json"
    return json.loads(p.read_text(encoding="utf-8"))


def platform_key() -> str:
    """当前运行平台：windows / macos / linux。"""
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def platform_entry(manifest: dict) -> dict:
    """取当前平台的内核条目（file/sha256/size/exe_name/kind）。

    新版清单带 platforms 分平台条目；旧版/远程清单是扁平结构（顶层即条目），
    原样返回。顶层字段（Windows 条目）同时保留作兼容。
    """
    plats = manifest.get("platforms") or {}
    entry = plats.get(platform_key())
    if isinstance(entry, dict) and entry.get("file"):
        merged = dict(entry)
        merged.setdefault("version", manifest.get("version"))
        return merged
    return manifest


def all_sources(manifest: dict) -> list[dict]:
    sources = list(manifest.get("sources") or [])
    mf = paths.mirrors_file()
    if mf.is_file():
        try:
            extra = json.loads(mf.read_text(encoding="utf-8"))
            for item in extra if isinstance(extra, list) else []:
                if isinstance(item, dict) and item.get("url"):
                    sources.append({"name": str(item.get("name") or "自定义镜像"),
                                    "url": str(item["url"])})
        except (OSError, ValueError):
            pass
    return sources


def _version_dir(manifest: dict) -> Path:
    return paths.kernels_dir() / manifest["version"]


def chrome_exe(manifest: dict | None = None) -> Path | None:
    manifest = manifest or load_manifest()
    d = _version_dir(manifest)
    marker = d / ".installed"
    if marker.is_file():
        try:
            exe = Path(marker.read_text(encoding="utf-8").strip())
            if exe.is_file():
                return exe
        except OSError:
            pass
    if d.is_dir():
        exe_name = platform_entry(manifest).get("exe_name", "chrome.exe")
        for hit in d.rglob(exe_name):
            return hit
    return None


def _sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class KernelManager:
    def __init__(self) -> None:
        self.builtin = load_manifest()
        self.manifest = self._load_active()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.state: dict = {"status": "idle", "source": "", "received": 0,
                            "total": int(platform_entry(self.manifest).get("size") or 0),
                            "error": "", "speed": 0, "note": ""}

    def _load_active(self) -> dict:
        """当前生效清单：数据目录里有官方更新过的远程清单就用它，否则用内置钉死版。"""
        f = paths.app_home() / "kernel-remote.json"
        if f.is_file():
            try:
                m = json.loads(f.read_text(encoding="utf-8"))
                if m.get("version") and m.get("sources") and (
                        m.get("platforms")
                        or all(m.get(k) for k in ("file", "size", "sha256"))):
                    return m
            except (OSError, ValueError):
                pass
        return self.builtin

    # ------------------------------------------------------------ 状态
    def status(self) -> dict:
        exe = chrome_exe(self.manifest)
        st = dict(self.state)
        st.update({
            "installed": exe is not None,
            "exe": str(exe) if exe else "",
            "version": self.manifest["version"],
            "size": int(platform_entry(self.manifest).get("size") or 0),
            "sources": [s["name"] for s in all_sources(self.manifest)],
            "singbox": str(paths.singbox_bin() or ""),
        })
        return st

    # ------------------------------------------------------------ 下载
    def start_download(self, manifest: dict | None = None) -> bool:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False
            self._thread = threading.Thread(
                target=self._download_all, args=(manifest or self.manifest,), daemon=True)
            self._thread.start()
            return True

    def _set(self, **kw) -> None:
        self.state.update(kw)

    def _download_from(self, url: str, part: Path, total: int,
                       check_speed: bool = True) -> None:
        dlutil.download(
            url, part, total,
            on_progress=lambda r, t, sp: self._set(received=r, speed=sp),
            check_speed=check_speed)

    def _download_all(self, m: dict) -> None:
        entry = platform_entry(m)
        total = int(entry["size"])
        dl_dir = paths.kernels_dir() / "downloads"
        dl_dir.mkdir(parents=True, exist_ok=True)
        part = dl_dir / (entry["file"] + ".part")
        last_err = ""
        sources = all_sources(m)
        self._set(note="")
        for i, src in enumerate(sources):
            url = src["url"].replace("{file}", entry["file"])
            try:
                self._set(status="downloading", source=src["name"], error="", speed=0)
                self._download_from(url, part, total,
                                    check_speed=i < len(sources) - 1)
                self._set(status="verifying")
                if _sha256_of(part) != entry["sha256"]:
                    part.unlink(missing_ok=True)
                    raise IOError("SHA256 校验不通过，已丢弃该文件")
                final = dl_dir / entry["file"]
                part.replace(final)
                self._install_pkg(final, m)
                # 下载成功才切换生效清单；官方更新来的清单持久化，重启后继续用新版
                self.manifest = m
                if entry.get("sha256") != platform_entry(self.builtin).get("sha256"):
                    try:
                        (paths.app_home() / "kernel-remote.json").write_text(
                            json.dumps(m, ensure_ascii=False), encoding="utf-8")
                    except OSError:
                        pass
                self._set(status="done", received=total)
                return
            except dlutil.TooSlowError as e:
                last_err = f"{src['name']}：{e}"
                self._set(note="上一个源速度过慢，已自动切换下载源")
                continue
            except (OSError, IOError, urllib.error.URLError,
                    zipfile.BadZipFile, tarfile.TarError) as e:
                last_err = f"{src['name']}：{e}"
                continue
        self._set(status="error", error=last_err or "所有下载源都失败")

    # ------------------------------------------------------------ 安装/导入
    def _finish_install(self, tmp: Path, m: dict, exe_name: str) -> Path:
        """把解开到 tmp 的内核目录转正，并写 .installed 标记。"""
        dest = _version_dir(m)
        exe = None
        for hit in tmp.rglob(exe_name):
            exe = hit
            break
        if exe is None:
            shutil.rmtree(tmp, ignore_errors=True)
            raise IOError(f"安装包里找不到 {exe_name}，可能下错了包")
        shutil.rmtree(dest, ignore_errors=True)
        tmp.replace(dest)
        real_exe = dest / exe.relative_to(tmp)
        try:
            real_exe.chmod(0o755)
        except OSError:
            pass
        (dest / ".installed").write_text(str(real_exe), encoding="utf-8")
        return real_exe

    def _install_zip(self, zip_path: Path, m: dict | None = None) -> Path:
        m = m or self.manifest
        self._set(status="extracting")
        tmp = paths.kernels_dir() / (m["version"] + ".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(tmp)
        return self._finish_install(
            tmp, m, platform_entry(m).get("exe_name", "chrome.exe"))

    def _install_tar(self, tar_path: Path, m: dict | None = None) -> Path:
        m = m or self.manifest
        self._set(status="extracting")
        tmp = paths.kernels_dir() / (m["version"] + ".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True, exist_ok=True)
        with tarfile.open(tar_path, "r:*") as t:
            t.extractall(tmp, filter="data")
        return self._finish_install(
            tmp, m, platform_entry(m).get("exe_name", "chrome"))

    def _install_dmg(self, dmg_path: Path, m: dict | None = None) -> Path:
        """macOS：挂载 dmg → 把 .app 拷进内核目录 → 卸载。"""
        m = m or self.manifest
        if sys.platform != "darwin":
            raise IOError("dmg 内核包只能在 macOS 上安装")
        self._set(status="extracting")
        tmp = paths.kernels_dir() / (m["version"] + ".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True, exist_ok=True)
        mnt = paths.kernels_dir() / (m["version"] + ".mnt")
        shutil.rmtree(mnt, ignore_errors=True)
        mnt.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.run(["hdiutil", "attach", "-nobrowse", "-readonly",
                            "-mountpoint", str(mnt), str(dmg_path)],
                           check=True, capture_output=True, timeout=120)
            try:
                app = None
                for hit in sorted(mnt.rglob("*.app")):
                    app = hit
                    break
                if app is None:
                    raise IOError("dmg 里找不到 .app，可能下错了包")
                shutil.copytree(app, tmp / app.name, symlinks=True)
            finally:
                subprocess.run(["hdiutil", "detach", str(mnt), "-force"],
                               capture_output=True, timeout=60)
        except subprocess.CalledProcessError as e:
            shutil.rmtree(tmp, ignore_errors=True)
            raise IOError(f"挂载 dmg 失败：{e}") from e
        finally:
            shutil.rmtree(mnt, ignore_errors=True)
        exe = self._finish_install(
            tmp, m, platform_entry(m).get("exe_name", "Chromium"))
        # 去掉隔离属性，避免 Gatekeeper 拦截未签名内核；失败不致命
        app_dir = exe
        for parent in exe.parents:
            if parent.suffix == ".app":
                app_dir = parent
                break
        try:
            subprocess.run(["xattr", "-dr", "com.apple.quarantine", str(app_dir)],
                           capture_output=True, timeout=30)
        except Exception:  # noqa: BLE001
            pass
        return exe

    def _install_pkg(self, pkg_path: Path, m: dict | None = None) -> Path:
        m = m or self.manifest
        kind = str(platform_entry(m).get("kind") or "").lower()
        name = pkg_path.name.lower()
        if kind == "dmg" or name.endswith(".dmg"):
            return self._install_dmg(pkg_path, m)
        if kind in ("tar.xz", "tar.gz", "tar") or name.endswith((".tar.xz", ".tar.gz", ".tgz", ".txz")):
            return self._install_tar(pkg_path, m)
        return self._install_zip(pkg_path, m)

    def import_zip(self, pkg_path: Path) -> Path:
        """手动导入（zip/dmg/tar.xz 按当前平台清单）：先验大小与 SHA256，再安装。"""
        m = self.manifest
        entry = platform_entry(m)
        if pkg_path.stat().st_size != int(entry["size"]):
            raise IOError("文件大小与内置清单不一致，可能选错了包")
        self._set(status="verifying")
        if _sha256_of(pkg_path) != entry["sha256"]:
            raise IOError("SHA256 校验不通过，文件可能已损坏或被篡改")
        exe = self._install_pkg(pkg_path)
        self._set(status="done", received=int(entry["size"]))
        return exe
