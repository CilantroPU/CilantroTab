# CilantroTab Local API Documentation

Local service address: `http://127.0.0.1:60606` (bound to loopback only, not reachable from the network).
All endpoints return JSON: `{"ok": true, "data": ...}` or `{"ok": false, "error": "..."}`.

## Authentication (API switch + token)

The local API has a master switch: "Enable API" in the "Local API (Agent access)" block of the client sidebar, **off by default**.
While it is off, every external `/api/*` call is rejected with 403 (this documentation page itself stays readable at all times);
ask the user to turn the switch on and give you the token shown in the sidebar. Once on, every
`/api/*` request must carry the header `X-CT-Token: <token>` (or the URL parameter `?token=<token>`),
except `/api/health` and `/api/ui-theme`. A missing or wrong token returns 401 — ask the user for the token instead of retrying.

| Endpoint | Description |
|---|---|
| **GET** /api/api-token | Token status: `{enabled, token_hint}` (last 4 characters only) |
| **POST** /api/api-token | Body `{action: "enable" \| "disable" \| "regen"}`; enable/regen returns the full token once |

> Lost-token recovery: quit CilantroTab, delete `api_settings.json` from the data directory, and start again — a fresh token is generated and the switch returns to off.

## Profile management

Wherever an `<id>` appears, the profile's **number** works too
(e.g. `/api/taps/3` or `/api/taps/%233`). Numbers are assigned at creation,
never change, and are never reused after deletion, so addressing by number can never hit the wrong profile.

| Endpoint | Description |
|---|---|
| **GET** /api/taps | Profile list (proxy links masked) |
| **POST** /api/taps | Create a profile; body is the profile fields (below) |
| **GET** /api/taps/\<id\> | One profile in detail (includes the raw proxy link, local only) |
| **PUT** /api/taps/\<id\> | Update a profile |
| **DELETE** /api/taps/\<id\> | Delete a profile (stopped first) |
| **POST** /api/taps/delete | Batch delete: `{ids: [...]}` (ids or numbers) |
| **POST** /api/taps/\<id\>/start | Start a profile; returns runtime state (includes the cdp address when CDP is on). While `persona_status` in the profile detail is `checking`, start returns 409 (the fingerprint signal set is not final yet — retry shortly); external calls also get a `probe` field (the pre-start proxy test result) |
| **GET** /api/taps/\<id\>/health | Read the health record (exit drift / timezone-language alignment / measured WebRTC leak / signal collision; each item has status, a Chinese detail and structured code/args, with an overall summary and a representative top item) |
| **POST** /api/taps/\<id\>/health/check | Run a health check and return the updated record; a side-channel check that never changes settings or blocks a start |
| **POST** /api/taps/\<id\>/stop | Stop a profile |
| **POST** /api/taps/export | Export a .cttap package: `{ids: [...], mode: "config" \| "full"}`, then download via GET /api/exports/\<filename\> |
| **POST** /api/taps/import | Multipart upload of a .cttap file to import |
| **POST** /api/proxy/check | `{link}` — parse and validate a proxy link without dialing |
| **POST** /api/proxy/test | `{link}` — dial once for real; returns exit IP/country/timezone and refreshes the exit cache |

Common profile fields: `name, group, tags, note, seed, platform, language, timezone, proxy_link, lang_follow, tz_follow, webrtc_policy (default|public|noudp), cdp_enabled (bool, whether to open a CDP debug port)`. Every profile view also carries `num` (its number) and `id` (its internal id).

## Extra fields on a profile view

| Field | Description |
|---|---|
| `exit` | The exit record for this profile's proxy (null when none): `{ok, ip, country, region, timezone, protocol, encrypted, checked_at, source, error}`. `encrypted=false` means a plaintext proxy (HTTP / bare SOCKS) whose content is visible to the node operator. `source` is `local` (measured on this machine) or `import` (carried in by an export package, not re-measured here). |
| `warnings` | Shared-exit warnings — advisory only, never blocking: `same_link` another profile uses the same proxy link; `same_exit` different links but the same measured exit IP; `direct_shared` several profiles use no proxy and share this machine's IP. Each carries `with` (the other profiles' names). Agents should check this field after batch-creating profiles. |
| `cdp` | Present while the profile is running and `cdp_enabled` is true: `{port, http, ws}`. ws is the browser-level WebSocket debugger URL; it can be null for a moment right after start — wait, or GET `{http}/json/version` and read `webSocketDebuggerUrl`. |
| `follow` | Present after a save with follow-proxy on: `{applied: {timezone?, language?}, ip, country, cached}` or `{failed: true, error}`. |

## Taking over pages via CDP (Playwright example)

```python
from playwright.sync_api import sync_playwright

# 1) Start the profile first: POST /api/taps/<id>/start (it needs cdp_enabled=true)
# 2) Take the browser ws address from data.cdp.ws in the response and connect
with sync_playwright() as p:
    browser = p.chromium.connect_over_cdp("ws://127.0.0.1:<port>/devtools/browser/<id>")
    page = browser.contexts[0].pages[0]
    page.goto("https://example.com")
```

The port is fixed per profile: a free port is assigned on the first CDP-enabled start and reused on every later start (if another program has taken it, a new one is picked and remembered). The path part of the ws address still changes per start, so always read the current cdp.ws from the start response or the detail endpoint before connecting.

Note: the CDP port binds 127.0.0.1 only and has no password — any local program can connect. Enable it only on profiles that need automation, and keep it off elsewhere. On a CAPTCHA or second-factor challenge, stop and hand control back to a human; do not try to bypass it.

## Other endpoints

| Endpoint | Description |
|---|---|
| **GET** /api/health | Health check (token-exempt) |
| **GET** /api/kernel/status · /api/singbox/status · /api/system · /api/updates | Kernel / sing-box / system / update status |
| **POST** /api/kernel/download · /api/kernel/import · /api/kernel/update | Kernel download / import / update |
| **POST** /api/singbox/download · /api/singbox/import · /api/singbox/update | sing-box download / import / update |
