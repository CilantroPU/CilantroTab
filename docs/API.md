# CilantroTab 本地 API 文档

本地服务地址：`http://127.0.0.1:60606`（只绑本机回环地址，外网不可达）。
所有接口返回 JSON：`{"ok": true, "data": ...}` 或 `{"ok": false, "error": "说明"}`。

## 鉴权（启用开关 + API 令牌）

本地 API 有一个总开关：客户端侧栏「本地 API（Agent 接入）」里的「启用 API」，**默认关闭**。
关闭时，外部程序的 `/api/*` 调用一律被拒（返回 403，本文档页本身不受影响、随时可读）；
请先让用户打开开关，并把侧栏里显示的令牌给你。开启后，除 `/api/health` 与
`/api/ui-theme` 外，所有 `/api/*` 请求必须带请求头
`X-CT-Token: <令牌>`（或 URL 参数 `?token=<令牌>`），
没带或带错返回 401——这时向用户索取令牌即可，不要反复重试。

| 接口 | 说明 |
|---|---|
| **GET** /api/api-token | 查询令牌状态：`{enabled, token_hint}`（只回末 4 位提示） |
| **POST** /api/api-token | 请求体 `{action: "enable" \| "disable" \| "regen"}`；enable/regen 返回完整令牌一次 |

> 令牌遗失的恢复办法：退出 CilantroTab，删除数据目录里的 `api_settings.json` 再启动，会重新生成令牌且开关回到关闭状态。

## 环境管理

接口里的 `<id>` 都可以用环境的**编号**代替（如 `/api/taps/3` 或 `/api/taps/%233`）。
编号在创建时分配、终身不变、删除后不复用，拿编号寻址不会指错环境。

| 接口 | 说明 |
|---|---|
| **GET** /api/taps | 环境列表（代理链接脱敏） |
| **POST** /api/taps | 新建环境，请求体为环境字段（见下） |
| **GET** /api/taps/\<id\> | 单个环境详情（含原始代理链接，仅本机） |
| **PUT** /api/taps/\<id\> | 修改环境 |
| **DELETE** /api/taps/\<id\> | 删除环境（先停后删） |
| **POST** /api/taps/delete | 批量删除：`{ids: [...]}` |
| **POST** /api/taps/\<id\>/start | 启动环境，返回运行状态（开了 CDP 时含 cdp 地址）。环境详情里的 `persona_status` 为 `checking` 时返回 409（指纹信号尚未定案，稍候再启动）；外部调用时响应还带 `probe` 字段（启动前代理拨测结果） |
| **GET** /api/taps/\<id\>/health | 读环境体检记录（exit 出口漂移 / align 时区语言对齐 / webrtc 泄漏实测 / collision 信号撞车，每项带 status、中文 detail 与结构化 code/args，顶层 summary 汇总、top 为代表项） |
| **POST** /api/taps/\<id\>/health/check | 触发一次体检并返回更新后的记录；旁路检查，不改设置、不拦启动 |
| **POST** /api/taps/\<id\>/stop | 停止环境 |
| **POST** /api/taps/export | 导出 .cttap：`{ids: [...], mode: "config" \| "full"}`，再 GET /api/exports/\<文件名\> 下载 |
| **POST** /api/taps/import | multipart 上传 .cttap 文件导入 |
| **POST** /api/proxy/check | `{link}` 只解析+校验代理链接，不拨测 |
| **POST** /api/proxy/test | `{link}` 真实拨测一次，返回出口 IP/国家/时区，并刷新出口缓存 |

环境常用字段：`name, group, tags, note, seed, platform, language, timezone, proxy_link, lang_follow, tz_follow, webrtc_policy (default|public|noudp), cdp_enabled (bool，是否开放 CDP 调试端口)`。环境视图还带 `num`（编号）与 `id`（内部 id）。

## 环境视图的附加字段

| 字段 | 说明 |
|---|---|
| `exit` | 该环境代理的出口记录（没有记录时为 null）：`{ok, ip, country, region, timezone, protocol, encrypted, checked_at, source, error}`。`encrypted=false` 表示明文代理（HTTP / 裸 SOCKS），内容对节点运营方可见。`source` 为 `local`（本机实测）或 `import`（随导出包带入，未在本机复测）。 |
| `warnings` | 同出口提醒数组，只提醒不拦截：`same_link` 与其他环境共用同一条代理链接；`same_exit` 不同链接但实测出口 IP 相同；`direct_shared` 多个环境都没走代理、共用本机 IP。每条带 `with`（涉及的环境名）。Agent 批量建环境后应检查此字段。 |
| `cdp` | 环境运行中且 `cdp_enabled` 为 true 时出现：`{port, http, ws}`。ws 是浏览器级 WebSocket 调试地址，启动后短暂为 null，稍等或自行 GET `{http}/json/version` 取 `webSocketDebuggerUrl`。 |
| `follow` | 保存且开了跟随代理时出现：`{applied: {timezone?, language?}, ip, country, cached}` 或 `{failed: true, error}`。 |

## 用 CDP 接管页面（Playwright 示例）

```python
from playwright.sync_api import sync_playwright

# 1) 先调 POST /api/taps/<id>/start 启动环境（该环境需 cdp_enabled=true）
# 2) 从返回的 data.cdp.ws 拿浏览器 ws 地址，连上去接管
with sync_playwright() as p:
    browser = p.chromium.connect_over_cdp("ws://127.0.0.1:<port>/devtools/browser/<id>")
    page = browser.contexts[0].pages[0]
    page.goto("https://example.com")
```

端口按环境固定：首次开启 CDP 启动时随机分配一个，之后每次启动都复用同一端口（万一被别的程序占了，会自动换一个新端口并记住）；ws 地址里的路径部分每次启动仍会变，接入前先从启动响应或详情接口取最新 cdp.ws。

注意：CDP 端口只绑 127.0.0.1 且无密码，本机任何程序都能连——只在需要自动化时给具体环境打开，用完的环境保持关闭。遇到验证码或二次验证时应停下来交还人工，不要绕过。

## 其他接口

| 接口 | 说明 |
|---|---|
| **GET** /api/health | 健康检查（豁免令牌） |
| **GET** /api/kernel/status · /api/singbox/status · /api/system · /api/updates | 内核 / sing-box / 系统 / 更新状态 |
| **POST** /api/kernel/download · /api/kernel/import · /api/kernel/update | 内核下载 / 导入 / 更新 |
| **POST** /api/singbox/download · /api/singbox/import · /api/singbox/update | sing-box 下载 / 导入 / 更新 |
