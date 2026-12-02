# <img src="assets/icon.png" width="42" alt="CilantroTab logo"> CilantroTab

[English](README.md) | 简体中文

本地多环境指纹浏览器客户端。每个环境独立的浏览器数据目录、指纹参数与代理出口，管理界面是桌面窗口（WebView2 承载本地页面），不依赖任何服务器。

## 特性

- **指纹隔离**：基于 fingerprint-chromium 148（SHA256 钉死校验），每个环境按种子派生独立指纹——Canvas、音频、WebGL 人设互不相同，同环境多次打开保持稳定
- **代理**：sing-box 驱动，每个环境独立出口；支持 ss / vless / vmess / trojan / hy2 / tuic / anytls / socks5 / http(s)
- **跟随代理**：语言、时区可一键跟随代理出口——保存时真实连接代理解析出口地理并自动对齐，避免「IP 在洛杉矶、时区在纽约」这类不一致
- **指纹防护设置**：硬件噪音开关（WebGL / Canvas / AudioContext / ClientRects / 字体）、CPU 核数、硬件加速、Do Not Track、WebRTC 策略（可禁用非代理 UDP，防真实 IP 泄露）
- **环境管理**：批量打开 / 删除、分组、标签、收藏；环境可导出为 `.cttap` 包（配置或含登录态的完整迁移）在另一台机器导入
- **更新**：内核与 sing-box 只查官方 GitHub Releases，只提示、不强更；150 版内核有已知的 Canvas 崩溃缺陷，应用内会明确警告并钉死在 148

## 实测效果

环境使用 AnyTLS 洛杉矶节点，开启「跟随代理」后时区与语言自动对齐出口（America/Los_Angeles / en-US）：

环境自检页——出口、语言、时区三项一致：

![环境自检页](docs/images/selfcheck-la.png)

BrowserScan 检测——指纹真实度 100%，未识别为代理、未判定为机器人：

![BrowserScan 检测结果](docs/images/browserscan-la-100.png)

> 注：不同地理库对同一出口 IP 的定位可能不一致，跟随结果以应用查询的地理库为准；如与常用检测站结论不同，可关闭跟随手动指定时区。

## 构建

**Windows**（需要 Python 3.11+，build.bat 会自动检测/引导安装）：

```
build\build.bat
```

成品：`build\release\CilantroTab-portable.zip`（绿色版）、`build\release\CilantroTab-Setup.exe`（安装版，需 Inno Setup 6）。

**Linux**：

```
bash build/build-linux.sh
```

成品：`build/release/CilantroTab-linux-portable.tar.gz`。运行依赖 WebKitGTK（Debian/Ubuntu 系装 `libwebkit2gtk-4.1-0`），缺库时退回 Tk 桌面界面。

**GitHub Actions**：macOS 与 Linux ARM 可在 Actions 页手动触发自助构建（见 `.github/workflows/build.yml`）。

> 云端构建的安装包未做代码签名，Windows 首次运行可能出现 SmartScreen 提示，选「更多信息 → 仍要运行」即可。

## 项目结构

| 目录 | 用途 |
|---|---|
| `app/` | 应用源码：入口、核心包（环境存储、代理链接解析 + sing-box 调度、内核下载、进程管理、本地服务）与网页界面 |
| `assets/` | 应用图标（icon.ico / icon.png） |
| `build/` | Windows / Linux / macOS 构建脚本、安装脚本与版本说明 |
| `docs/` | 文档素材（图片） |
| `scripts/` | 维护脚本（仓库浏览量曲线图生成器） |
| `tests/` | 核心逻辑自测：`python tests/test_core.py` |
| `.github/` | GitHub Actions 云端构建工作流 |

## 致谢

本项目引用了以下两个优秀开源项目：

- [fingerprint-chromium](https://github.com/adryfish/fingerprint-chromium)——每个环境运行的指纹浏览器内核
- [sing-box](https://github.com/SagerNet/sing-box)——每个环境独立出口背后的代理核心

没有它们打下的坚实基础，就没有 CilantroTab 的今天——在此向两个项目的作者与维护者们致以诚挚的谢意！

---

<a href="https://github.com/CilantroPU/CilantroTab/graphs/traffic">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/views-chart-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/views-chart.svg">
    <img alt="仓库浏览量曲线图" src="docs/views-chart.svg">
  </picture>
</a>

[MIT](LICENSE)

