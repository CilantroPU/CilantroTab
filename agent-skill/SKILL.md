---
name: cilantrotab
description: Operate CilantroTab, a local multi-environment fingerprint browser, through its local API and CDP. Use when the user asks an agent to open one of their CilantroTab environments, run a web task inside a signed-in isolated profile, create/configure environments, or check proxy exits. Each environment has its own fingerprint, cookies, storage and proxy exit.
---

# CilantroTab agent skill

CilantroTab runs on the user's machine. Its local API listens on
`http://127.0.0.1:60606` (loopback only). Full API reference: open
`http://127.0.0.1:60606/apidocs.html` in a browser, or read the summary below.

## Auth

The API has a master switch ("Enable API" in the sidebar "Local API" block),
off by default. While off, external calls are rejected with 403 — ask the
user to turn it on and give you the token shown there. Once on, send header
`X-CT-Token: <token>` on every `/api/*` call; on 401, ask the user for the
token instead of retrying.

All responses are JSON: `{"ok": true, "data": ...}` or
`{"ok": false, "error": "..."}`.

## Core workflow

1. **List environments**: `GET /api/taps` — each item has `id`, `num`
   (a stable human-facing number, shown in the UI as `#N`), `name`,
   `running`, `exit` (last measured proxy exit record or null) and
   `warnings` (shared-exit alerts, see below). Anywhere an `<id>` is
   used below, the number works too (`/api/taps/3/start`); numbers are
   never reused after deletion, so they are safe to address by — prefer
   them when a human refers to an environment by number.
2. **Start one**: `POST /api/taps/<id>/start`. The server tests the
   profile's proxy before starting and returns the outcome in the
   response's `probe` field (`ok`, `ip`, `protocol`, `error`, ...);
   a failed probe never blocks the start - check `probe.ok` and
   decide yourself. Exception: a profile whose fingerprint signals are not
   finalized yet (`persona_status: "checking"`; persona = the seed-derived
   fingerprint signal set: GPU, device memory, audio, CPU cores - typical
   right after an import or when a seed was entered manually) cannot start
   yet - the call returns 409; wait a few seconds until `persona_status`
   becomes `ready`, then retry.
   decide yourself whether to continue or stop the profile.
   To operate pages, the
   environment must have been created/edited with `cdp_enabled: true`;
   the start response (and `GET /api/taps/<id>` while running) then
   contains `cdp: {port, http, ws}`. The port is fixed per profile
   (assigned on its first CDP-enabled start and reused afterwards);
   the ws path still changes per start, so always use the latest `cdp.ws`.
3. **Drive the browser**: connect a CDP client to `cdp.ws` (browser-level
   WebSocket), e.g. Playwright `chromium.connect_over_cdp(ws)`. If `ws`
   is null right after start, wait a second or GET `{cdp.http}/json/version`
   and use its `webSocketDebuggerUrl`.
4. **Stop when done**: `POST /api/taps/<id>/stop`.

## Health check

`GET /api/taps/<id>/health` returns the profile's health record; `POST
/api/taps/<id>/health/check` runs a fresh check (a few seconds) and returns
the updated record. Items: `exit` (proxy reachability and exit-country
drift), `align` (timezone/language vs the exit country), `webrtc` (measured
WebRTC leak: a public IP other than the exit means the real address leaks),
`collision` (another profile shares the same fingerprint signal set). Each
item has `status` (`ok`/`warn`/`bad`/`unknown`) and a human-readable
`detail`; the top-level `summary` is the worst status. Before starting work
on a profile you did not just create, read its health: a `bad` webrtc item
or a `warn` align item is worth fixing (or reporting) first. The check is a
side channel - it never changes profile settings and never blocks a start.

## Creating environments

`POST /api/taps` with fields like
`{name, proxy_link, seed, platform, language, timezone, lang_follow, tz_follow, cdp_enabled}`.
`proxy_link` takes a share link (ss/vless/vmess/trojan/hy2/tuic/anytls/socks/http).
With `lang_follow`/`tz_follow` on, saving measures the proxy exit and aligns
language/timezone automatically; the response carries a `follow` result.

## Rules that keep accounts safe

- **One environment, one proxy exit.** After creating or editing, check the
  response's `warnings` field: `same_link` / `same_exit` mean this
  environment shares an exit IP with others (accounts may be linked);
  `direct_shared` means several environments use the machine's real IP.
  Report these to the user instead of silently continuing.
- `exit.encrypted == false` means a plaintext proxy (HTTP / bare SOCKS):
  traffic content is visible to the node operator. Flag it to the user.
- Work only in the environment the user named. Never move cookies or
  storage between environments.
- On CAPTCHA, 2FA or any human-verification challenge: stop, leave the
  page as-is, and hand control back to the user. Do not try to bypass it.
- Prefer the environment's own signed-in session; do not log into accounts
  from a different environment.
