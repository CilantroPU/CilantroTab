# <img src="assets/icon.png" width="42" alt="CilantroTab logo"> CilantroTab

English | [简体中文](README.zh-CN.md)

A local multi-environment fingerprint browser client with **native support for modern encrypted proxy protocols such as VLESS, AnyTLS and Hysteria2** — paste a share link, and each environment gets its own proxy exit, no separate proxy client in between. Each environment gets its own browser profile directory and fingerprint parameters. The management UI is a desktop window (WebView2 hosting a local page) — no server required.

## Features

- **Native encrypted protocols** — powered by sing-box: VLESS (incl. REALITY), AnyTLS, Hysteria2, TUIC, VMess, Trojan, Shadowsocks and more, pasted straight from share links, one independent exit per environment. Unlike most fingerprint browsers, which only accept HTTP / SOCKS5 and force you to convert nodes into local ports in a separate proxy client first
- **Fingerprint isolation** — built on fingerprint-chromium 148 (SHA256-pinned). Each environment derives an independent fingerprint from its seed — Canvas, audio and WebGL personas all differ between environments, and stay stable across launches of the same environment. Once upstream fixes the newer release's defects, a kernel update will be pushed
- **Follow proxy** — language and timezone can follow the proxy exit with one toggle: on save, the app dials through the proxy, resolves the exit's geography and aligns both automatically — no more "IP in Los Angeles, timezone in New York"
- **Fingerprint controls** — hardware-noise toggles (WebGL / Canvas / AudioContext / ClientRects / fonts), CPU core count, hardware acceleration, Do Not Track, and a WebRTC policy that can disable non-proxied UDP to prevent real-IP leaks
- **Environment management** — batch open/delete, groups, tags, favorites; environments export to `.cttap` packages (config-only or full migration with login state) and import on another machine
- **Updates** — kernel and sing-box check official GitHub Releases only, notify-only, never forced. The 150 kernel has a known Canvas crash defect; the app warns about it explicitly and stays pinned to 148

## Supported protocols

| Protocol | Share link | Notes |
|---|---|---|
| VLESS | `vless://` | REALITY and xtls-rprx-vision supported |
| AnyTLS | `anytls://` | |
| Hysteria2 | `hysteria2://` / `hy2://` | |
| TUIC | `tuic://` | |
| VMess | `vmess://` | |
| Trojan | `trojan://` | |
| Shadowsocks | `ss://` | |
| SOCKS5 / SOCKS4 | `socks5://` / `socks4://` | |
| HTTP / HTTPS | `http://` / `https://` | |

Paste any share link into an environment and it just works — each environment runs through its own sing-box exit with automatically assigned local ports, no manual port mapping.

## Privacy & your nodes

- **Your proxy links live only on your own machine**: stored in the local data directory, never sent to any server — this project has no server and no account system
- **Zero telemetry**: nothing is collected or reported. The app's only outbound requests are update checks and downloads from official GitHub Releases (SHA256-verified), and — when Follow proxy is on — a geo lookup made through your own proxy
- **Open source, verifiable**: all code is public; audit it or build it yourself instead of taking the author's word for it
- **One caution**: exported `.cttap` packages contain your proxy links (full packages also contain login state) — treat them like passwords and don't share them publicly

## Field test

An environment on an AnyTLS Los Angeles node, with "follow proxy" enabled — timezone and language auto-aligned to the exit (America/Los_Angeles / en-US):

The built-in check page — exit, language and timezone all consistent:

![Environment check page](docs/images/selfcheck-la-en.png)

BrowserScan — fingerprint authenticity 100%, not detected as a proxy, not flagged as a bot:

![BrowserScan result](docs/images/browserscan-la-100-en.png)

> Note: geolocation databases disagree on some exit IPs. Follow-proxy uses the database the app queries; if a checker site you use locates the exit differently, turn follow off for that field and set the timezone manually.

## Build

**Windows** (Python 3.11+ required; build.bat detects and guides installation):

```
build\build.bat
```

Output: `build\release\CilantroTab-portable.zip` (portable) and `build\release\CilantroTab-Setup.exe` (installer, requires Inno Setup 6).

**Linux**:

```
bash build/build-linux.sh
```

Output: `build/release/CilantroTab-linux-portable.tar.gz`. Requires WebKitGTK at runtime (Debian/Ubuntu: `libwebkit2gtk-4.1-0`); without it the app falls back to the Tk desktop UI.

**GitHub Actions**: macOS and Linux ARM builds can be triggered manually from the Actions tab (see `.github/workflows/build.yml`).

> Cloud-built binaries are unsigned; Windows SmartScreen may warn on first run — choose "More info → Run anyway".

## Project structure

| Directory | Purpose |
|---|---|
| `app/` | Application source: entry point, the core package (environment store, proxy parsing + sing-box scheduling, kernel download, process launcher, local service) and the web UI |
| `assets/` | App icons (icon.ico / icon.png) |
| `build/` | Build scripts for Windows / Linux / macOS, the installer script and release notes |
| `docs/` | Documentation assets (images) |
| `scripts/` | Maintenance scripts (the repository-views chart generator) |
| `tests/` | Core logic self-tests: `python tests/test_core.py` |
| `.github/` | GitHub Actions workflows for cloud builds |

## Acknowledgements

CilantroTab builds on these two excellent open-source projects:

- [fingerprint-chromium](https://github.com/adryfish/fingerprint-chromium) — the fingerprint-resistant Chromium kernel every environment runs
- [sing-box](https://github.com/SagerNet/sing-box) — the proxy core behind the per-environment exits

Sincere thanks to their authors and maintainers!

---

<a href="https://github.com/CilantroPU/CilantroTab/graphs/traffic">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/views-chart-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/views-chart.svg">
    <img alt="Repository views chart" src="docs/views-chart.svg">
  </picture>
</a>

![Visitor count](https://komarev.com/ghpvc/?username=CilantroPU&style=flat-square)

[MIT](LICENSE)

