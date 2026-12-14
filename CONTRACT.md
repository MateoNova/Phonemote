# Phonemote HTTP API — v1.28

Project: `phonemote/` (Windows). Python 3.12 standard library only — the server must
start with `py -3.12 server.py` without any `pip install`.

Optional exception: if `Pillow` is installed, the Mirror stream uses JPEG (faster
and lighter); otherwise it falls back to the built-in pure-Python PNG encoder (more
CPU, fewer frames per second). Pillow is never required to run Phonemote.

## Startup

- `server.py` reads `config.json` (if it does not exist, it creates one with a
  random token and default values).
- Listens on `0.0.0.0:8765` by default (`host`, `port` in the config).
- Optional auto-start: per-user scheduled task (`install-task.ps1`), no admin.
- Command line: `--config PATH`, `--host`, `--port`, `--dry-run`, plus the window
  switches: `--gui` (default for the packaged .exe), `--console` (classic console
  output with the ASCII QR code) and `--background` (start with the window hidden).
- The packaged app opens a small desktop window with the phone link and a QR code
  drawn at runtime. Closing the window only hides it: the server keeps running in
  the background. Launching the app again from the Start menu shows the existing
  window instead of starting a second copy: the running instance answers a local
  `POST /api/gui/show` (Windows allows a second bind on the same port, so the app
  probes `GET /api/health` before listening). The packaged build has no console
  window of its own: `--console` attaches to the terminal it is started from and
  prints the link and the ASCII QR code there; without a terminal the startup
  messages are appended to `phonemote.log` next to the executable.
- The window lives in the system tray (notification area): closing it hides it and
  the server keeps running, and the tray menu offers Open Phonemote, Open in browser
  and Quit. A new icon starts in the Windows 11 overflow area (the `^` / "Show
  hidden icons" chevron), so the icon can be pinned from there. `--no-tray`
  disables the icon and `"tray_icon": false` in the config does the same; the
  window still works without it.
- The desktop window also surfaces update alerts from the checker below: an amber
  banner ("Phonemote vX.Y.Z is available - click to update"), a one-time toast in
  the bottom-right corner when a newer release is detected while the app runs, and
  a "Check for updates" link that shows "You're up to date (vX.Y.Z)" after a manual
  check. Clicking the banner or the toast opens the release page in the browser.
- Away mode (config `away_mode`, default `false`): the window shows an "AWAY
  MODE" card with the away link and its QR code, a Copy button and a toggle that
  saves `away_mode`/`away_url` in `config.json`. While away mode is off, clients
  whose address is not loopback/RFC1918 are refused with `403` before any token
  check (LAN clients are unaffected). The away link comes from `away_url` when
  set; otherwise, when the Tailscale CLI is installed, it is
  `http://<tailnet-ip>:<port>/?t=TOKEN` (traffic then travels inside WireGuard).
  See `docs/REMOTE-ACCESS.md` for the recommended Tunnel setup.
- Auto keyboard (config `auto_keyboard`, default `true`): after a left click the
  server also reports what the focused control contains so the phone can open
  its keyboard prefilled with the text already on the PC. This uses Windows UI
  Automation through a long-lived `powershell -STA` helper (`focus_helper.ps1`);
  it starts lazily with the server and costs nothing when it is not used. Set
  `"auto_keyboard": false` to disable it completely. The helper reports the
  control type, whether it is editable, whether it is a password field and up to
  4000 characters of text with the caret offset; the text of password fields is
  never read.
- Update notifications (only when `check_updates` is true, the default):
  the server keeps ONE long-lived subscription open to a public ntfy-compatible
  broker (`notify_server`, default `https://ntfy.sh`; `notify_topic`, default
  `phonemote-releases`). The release workflow publishes a single short message
  (`v1.18`) there, so running installs see the banner within seconds instead of
  waiting for a periodic check. If the subscription cannot be established, the
  public GitHub release feed (`/releases.atom`, no API rate limit) is read at most
  every 15 minutes as a fallback. The "Check now" button still asks the GitHub
  REST API. Set `"notify_push": false` to skip the subscription and rely on the
  feed/hand check only; `update_repo` selects the GitHub repository (default
  `MateoNova/Phonemote`). Nothing else leaves the PC: the only data sent is that
  subscription and the unauthenticated GitHub requests.

## Authentication

- Token in `config.json` → `token` field. The `MANDO_TOKEN` environment variable
  overrides it.
- `public_url` (config, optional): link encoded in the QR code when the phone comes
  through a tunnel (for example `https://my-pc.tailnet.ts.net/?t=TOKEN`). Empty
  means `http://LAN_IP:PORT/?t=TOKEN`. The `MANDO_PUBLIC_URL` env var overrides it.
- `away_mode` (config, default `false`) and `away_url` (config, optional): the
  same-network / away-mode switch. `MANDO_AWAY_MODE` and `MANDO_AWAY_URL`
  override them. When `away_mode` is false, requests from outside the local
  network are answered with
  `403 {"ok": false, "error": "away mode is off: ...", "code": 403}` and are not
  served at all, with or without a token. `GET /api/health` stays reachable.
- `GET /api/*` and `POST /api/*`: token via the `X-Token` header or the `?t=TOKEN`
  query parameter, compared in constant time (`hmac.compare_digest`).
- Without a valid token: HTTP 401 with
  `{"ok": false, "error": "invalid token", "code": 401}`.
- No-auth exceptions: `GET /api/health` (returns `{"ok": true, "version": "1.28"}`)
  and the static files.
- The web UI accepts `http://host:8765/?t=TOKEN` (magic link): it stores the token in
  `localStorage` and cleans the URL.
- Simple per-IP rate limit: `requests_per_minute` (default 600) for normal requests,
  6000/min for pointer actions (`move_mouse`, `scroll`, `scroll_start`, `scroll_stop`, `click`,
  `double_click`, `mouse_down`, `mouse_up`, `move_mouse_at`, `click_at`, `mouse_down_at`, `mouse_up_at`) because
  the touchpad sends a lot of them. `/api/stream` has its own limit,
  `stream_requests_per_minute` (default 3600 = 60/s). Over the limit → 429.

## Security

The app is a remote control for the whole PC, so treat the token like a password.

- Every API path except `GET /api/health` needs `X-Token` or `?t=`; a wrong or
  missing token gets `401 {"ok": false, "error": "invalid token", "code": 401}`.
  After 10 wrong tokens from one address within a minute the server answers
  `429 {"ok": false, "error": "too many wrong tokens, wait a minute", "code": 429}`
  until the minute passes. Valid requests clear the counter.
- Every HTTP response (including `304`) carries security headers: strict
  `Content-Security-Policy` (no inline script or style), `X-Frame-Options: DENY`,
  `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
  `Permissions-Policy: camera=(), microphone=(), geolocation=()` and
  `Cross-Origin-Resource-Policy: same-origin`.
- `GET /api/mirror/ws` refuses a browser `Origin` whose host does not match the
  `Host` header with `403 {"ok": false, "error": "cross-origin websocket refused"}`.
  Server-to-server clients such as `ws_bench.py` may omit `Origin`.
- Plain HTTP on the LAN (or through a tunnel) is not encrypted: prefer a
  trusted tunnel (`tailscale serve`, `cloudflared`) for access outside the
  home network, and keep `safe_mode: true` unless you really need power
  actions. See `docs/SECURITY.md` for the full threat model.
- Away mode is an explicit opt-in: with `away_mode` false the server refuses
  every non-LAN client, so a forwarded port or a leftover tunnel exposes an
  endpoint that answers only `403` (plus the empty `GET /api/health`). Only
  turn it on behind an encrypted tunnel you control, rotate the token if the
  link ever leaked (`--rotate-token`) and keep the app updated.
- `phonemote.exe --rotate-token` (or `py server.py --rotate-token`) writes a
  new token into `config.json` and exits; restart the app to apply it.

## Static files

- `GET /` → `static/index.html`. `GET /<path>` → `static/<path>` only when the
  extension is in {.html, .js, .css, .svg, .png, .ico, .webmanifest, .json} and the
  resolved path stays inside `static/`.
- Text assets (HTML, JS, CSS, SVG, JSON) are gzipped when the browser sends
  `Accept-Encoding: gzip`; the UI is ~200 KB of text, so this cuts it to ~70 KB.
  Responses carry an `ETag` (hash of the content plus the version) and
  `Cache-Control: public, max-age=300`; repeating the request with
  `If-None-Match: <ETag>` answers `304` with no body when nothing changed.

## GET /api/status → 200 JSON

The response is cached for 2 s: enumerating the desktop windows costs ~8 ms, and
the phone polls every 5 s, so the cache is invisible to users. Add `?fresh=1` to
force a recomputation right after an action.
```json
{
  "ok": true, "version": "1.28",
  "machine": "DESKTOP-ABC", "user": "user",
  "time": "2026-12-13T14:05:00+01:00",
  "uptime_s": 123456,
  "power": {"ac_connected": true, "battery_pct": 87, "charging": false},
  "network": {"ip": "192.168.1.100", "ssid": "MyWiFi", "online": true},
  "windows": ["YouTube — Google Chrome", "Visual Studio Code"],
  "monitors": [
    {"index": 1, "primary": true, "x": 0, "y": 0, "width": 2560, "height": 1440},
    {"index": 2, "primary": false, "x": 2560, "y": 0, "width": 1920, "height": 1080}
  ],
  "cursor": {"x": 1800, "y": 640},
  "security": {"safe_mode": false, "shutdown_pending": true, "seconds_left": 12},
  "actions": ["shutdown","restart","sleep","cancel_shutdown","lock","sign_out",
              "media","open_url","open_app","screenshot","move_mouse","scroll",
              "scroll_start","scroll_stop","click","double_click","mouse_down",
              "mouse_up","move_mouse_at","click_at","mouse_down_at","mouse_up_at",
              "key","type_text"],
  "apps": [{"id": "chrome", "name": "Chrome"}],
  "update_available": false,
  "away": {"enabled": false, "url": "", "source": "none", "tailscale": null}
}
```

Unknown fields → `null` (never an exception). `machine` is the Windows computer
name unless the optional `machine_name` configuration key overrides it (the
desktop window uses the same value). `windows` holds at most 12 non-empty
unique titles. `monitors` is always a list sorted by `index` (1..n); with no monitor information (non-Windows or an enumeration error) it is `[]`. `cursor` is the mouse position in virtual-desktop pixels (the phone uses it to draw its cursor map); in dry-run mode the server keeps a virtual cursor and updates it from `move_mouse`/`move_mouse_at`/`click_at`/`mouse_down_at`/`mouse_up_at`. `shutdown_pending` reflects a pending `shutdown /a`: the server keeps its own
pending state when it launches a shutdown. `update_available` is true when the
last update check found a newer release than the running server; it is false until
that check finishes, when updates are disabled, or when GitHub is unreachable.

`away` is the away-mode state: `enabled` mirrors `away_mode` in the config,
`url` is the link the phone should use away from home (empty when Tailscale is
not installed and `away_url` is unset), `source` is `"config"`, `"tailscale"` or
`"none"`, and `tailscale` carries `{"ip", "dns_name", "online"}` when the CLI
answered.

## GET /api/update[?t=TOKEN][&force=1] → 200 JSON

```json
{
  "ok": true, "enabled": true, "current": "1.28", "latest": "1.28.0",
  "available": true, "url": "https://github.com/MateoNova/Phonemote/releases/tag/v1.28.0",
  "published_at": "2026-12-13T20:00:00Z", "checked_at": "2026-12-13T21:00:00Z",
  "source": "api", "error": null
}
```

- `force=1` asks `https://api.github.com/repos/<update_repo>/releases/latest`
  (stdlib `urllib`, no dependencies, no telemetry) and compares the release tag
  with `VERSION`; without `force` the cached snapshot is returned (results are
  cached for one hour, failures retried after five minutes). If the REST API is
  unavailable, the public releases feed is used instead (no rate limit).
  `source` is `"api"`, `"feed"` or `null` depending on where the data came from.
- Push events from the broker are only a hint: on one, the server re-reads the
  releases feed to confirm the tag before the banner appears.
- `enabled` is false when `check_updates` is false in the config. `error` is a short
  exception name (or null) and never breaks the server. `latest`/`url` are null
  when no release could be read. `MANDO_UPDATE_URL` (environment) overrides the API
  URL, which is handy for tests and offline mirrors.
- Requires the token like every other `/api/*` route.

## GET /api/focus?t=TOKEN → 200 JSON

```json
{
  "ok": true,
  "keyboard": {
    "editable": true, "password": false, "control": "ControlType.Document",
    "text": "Hola que tal\r\n", "caret": 28, "truncated": false,
    "placeholder": "", "can_set_value": true
  }
}
```

- Reads the control that currently has the keyboard focus through UI Automation.
  The phone uses it to reopen its keyboard with the text that is already on the PC
  (for example after the keyboard was dismissed).
- `editable` is false when the focus is not a text control, when UIA is
  unavailable (helper not started, no PowerShell) or when the text cannot be read
  for any reason; the rest of Phonemote keeps working in that case.
- `control` is the UIA control type (`ControlType.Edit`, `ControlType.Document`, ...).
- `placeholder` is the hint text an empty field shows (the Chromium search box says
  "Search"). It is never mixed with `text`, so the phone can show it as a faint
  hint that disappears when the user types instead of pre-filling the field with
  it. `can_set_value` is true when `set_edit` can write the whole value in one go;
  when it is false the phone falls back to keystrokes.
  `password` is true for password fields, whose `text` is always empty.
  `text` is truncated to 4000 characters (`truncated` is true when that happened).
  `caret` is the index of the caret from the start of the text, or 0.
- `MANDO_DRY_FOCUS='{"editable": true, "text": "hi"}'` (environment) makes it
  return that payload in dry-run mode, which the tests use.
- Disabled with `"auto_keyboard": false`; then `editable` is always false.

## POST /api/action

JSON body `{"action": "<name>", ...params}`. Responses:

- 200 `{"ok": true, "message": "text for the user"}`. Left clicks
  (`click`/`click_at`/`double_click` with `button` omitted or `left`) also carry
  `"keyboard": {...}` (same object as `GET /api/focus`) so the phone can open its
  keyboard with the text that is already in the field it just clicked. The field
  is only present when UIA could answer; right and middle clicks never include it.
- 400 `{"ok": false, "error": "reason", "code": 400}` (unknown action, missing
  `confirm`, URL not allowed, ...)
- 403 safe mode, 401 token, 429 rate limit, 500 internal error (never a traceback
  to the client).

| action | params | Windows effect (no intermediate shell, argument list) |
|---|---|---|
| `shutdown` | `confirm:true`, `seconds:20` (1..300) | `shutdown /s /t N /c "Remote shutdown"` |
| `restart` | `confirm:true`, `seconds:20` | `shutdown /r /t N /c "Remote restart"` |
| `sleep` | `confirm:true` | `rundll32.exe powrprof.dll,SetSuspendState 0,1,0` |
| `cancel_shutdown` | — | `shutdown /a` (400 if nothing was pending) |
| `lock` | — | `rundll32.exe user32.dll,LockWorkStation` |
| `sign_out` | `confirm:true` | `shutdown /l` |
| `media` | `key`: `play_pause`\|`next`\|`previous`\|`volume_up`\|`volume_down`\|`mute` | SendInput with VK 0xB3/0xB0/0xB1/0xAF/0xAE/0xAD (ctypes, no admin) |
| `open_url` | `url` | validate http(s) and host in `allowed_domains` (if the list is empty, allow any http/https URL). `os.startfile(url)` |
| `open_app` | `app` (id from config `apps`) | `subprocess.Popen([path, *args])` |
| `screenshot` | `monitor` (optional), `width` (optional) | `{"ok":true,"png_base64":"..."}` (max 1600 px wide, compressed PNG) |
| `move_mouse` | `dx`, `dy` (-3000..3000) | relative ctypes SetCursorPos |
| `scroll` | `dy` (-2000..2000) | vertical wheel: `dy>0` scrolls up, `dy<0` scrolls down (1 unit = 1 notch = 120) |
| `scroll_start` | `dy` (sign, non-zero), `speed` (1..10, default 5) | starts a continuous 60 Hz wheel loop on the server: `dy>0` scrolls up, `dy<0` down. Fractional wheel units give smooth, pixel-level scrolling in Chromium/Edge. Cancels any running loop; it stops after 15 s or on `scroll_stop` |
| `scroll_stop` | — | stops the loop and returns `{"frames": N, "units": N, "duration_ms": N}` (stopping an idle loop is a no-op) |

> v1.11 UI note: the Remote tab exposes this wheel API through a draggable scroll bar
> beside the buttons (no API change). Dragging sends `scroll_start` (restarting the loop when
> the speed changes), releasing sends `scroll_stop`, and a quick tap sends one `scroll` notch.
| `click` | `button`: `left`\|`right`\|`middle` | SendInput mouse (press and release) |
| `double_click` | `button`: `left`\|`right`\|`middle` (default `left`) | two SendInput press/release pairs with 50 ms between them |
| `mouse_down` | `button`: `left`\|`right`\|`middle` | SendInput mouse, button down (for dragging) |
| `mouse_up` | `button`: `left`\|`right`\|`middle` | SendInput mouse, button up |
| `move_mouse_at` | `monitor` (1..n), `nx`,`ny` (0..1) | moves the cursor to an absolute position in that monitor (tapping on the mirrored screen) |
| `click_at` | `monitor`, `nx`, `ny`, `button` (`left`\|`right`\|`middle`) | moves and clicks at that absolute position |
| `mouse_down_at` | `monitor`, `nx`, `ny`, `button` (`left`\|`right`\|`middle`) | moves and presses (drag) at that position |
| `mouse_up_at` | `monitor`, `nx`, `ny`, `button` (`left`\|`right`\|`middle`) | moves and releases at that position |
| `key` | `key`: `enter`\|`tab`\|`escape`\|`backspace`\|`delete`\|`left`\|`right`\|`up`\|`down`\|`home`\|`end`\|`page_up`\|`page_down`\|`f1`..`f12`\|`ctrl_a` | SendInput with a virtual-key code (for the Mirror keyboard); `ctrl_a` selects everything so the phone can replace the text of a field it cannot write directly |
| `alt_tab` | — | switches to the previous window (hold Alt, tap Tab, release Alt); the Remote and Mirror tabs both show a button for it |
| `win_tab` | — | opens Windows Task View (hold the Windows key, tap Tab, release it); next to the Alt+Tab button in the Remote and Mirror tabs |
| `type_text` | `text` (≤ 500 chars) | SendInput unicode per character |
| `set_edit` | `text` (≤ 4000 chars), `caret` (0..4000) | writes the whole value of the focused text control through UI Automation's ValuePattern and then puts the PC caret at `caret` (`{CTRL}+{HOME}` + `{RIGHT}` via the helper). This is what keeps the phone and the PC in sync when the user edits the middle of the text: no duplicated characters. 409 `code` when the control cannot be written that way (the phone falls back to `ctrl_a` + `type_text`) and 409 when the helper is not running |

- `safe_mode: true` in the config → `shutdown`/`restart`/`sleep`/`sign_out`/`lock`
  return 403.
- `MANDO_DRY_RUN=1` → no real action; every action returns
  `{"ok": true, "message": "[dry-run] <action>"}`. The tests use this. Reading the
  screen (`/api/stream`, `/api/screenshot`) is real even in dry-run: looking at the
  screen changes nothing, so the Mirror can be tested without touching the machine.
  Also: if the process is not interactive, `sleep` falls back to `shutdown /h`.
- Audit log in `mando.log` (simple rotation at 1 MB):
  `ISO-time <TAB> client-IP <TAB> action <TAB> OK|ERROR <TAB> detail` (or the
  equivalent spaced format; one line per action).
- Never build commands by concatenating user strings. Never `shell=True`.
- The text of password fields is never read and never sent: a password focus only
  reports `editable` + `password` so the phone opens a keyboard that types
  keystrokes. Placeholder text is never written to a field.

## GET /api/stream?t=TOKEN[&monitor=N][&width=PX][&quality=Q][&format=jpeg|png][&fps=N] → image/jpeg or image/png

A single screen frame, meant for the phone to request in a loop and see the PC
"live" in the Mirror tab. It is not a continuous stream: the client decides the
pace (a new request once the previous frame has been painted), so latency never
piles up.

- `monitor` (default 1): only that monitor, per `monitors` in `/api/status`; 400 if
  the index does not exist.
- `width` (320..1920, default `stream_width` in the config = 1280): maximum width;
  never upscales.
- `quality` (30..95, default `stream_quality` in the config = 70): JPEG only.
- `format` (default `auto`): `auto` uses JPEG when Pillow is available and the
  built-in PNG otherwise; `jpeg` forces JPEG (400 without Pillow); `png` forces PNG.
- `fps` (1..60, default `stream_fps` in the config = 30): the ceiling this
  connection needs; the client uses it to trade frame rate for bandwidth on a
  slow link (mobile data, Tailscale). The producer may run faster because
  other clients share it.
- If the machine is not Windows or the capture fails → 500 `{"ok": false, ...}`.
  Never a traceback to the client.
- Headers: `Content-Type: image/jpeg` or `image/png`, `Cache-Control: no-store`,
  `X-Monitors: n`, `X-Frame: WxH` (real frame size), `X-Capture-Time: ms` (how long
  the server took), `X-Frame-Bytes: n` (encoded JPEG/PNG size, for the client's
  adaptive controller) and `ETag` (hash of the frame).
- Since 1.18 the screen is grabbed by a background producer (`stream_producer`,
  default `true`) at up to `stream_fps` frames per second (default 30), one
  producer per (monitor, width, quality, format) combination; a request just hands
  over the newest frame instead of waiting for a grab (~25-40 ms). Producers stop
  by themselves after 5 s without requests. With `stream_producer: false` the
  request captures the frame itself (slower but simpler).
- Frames are captured with a same-size `BitBlt` when no scaling is needed and with
  the fast `StretchBlt` COLORONCOLOR mode when the phone asks for a smaller width
  (about half the cost of HALFTONE); `/api/screenshot` keeps HALFTONE for quality.
- JPEG frames are built straight from the BGRX capture buffer (no RGBA→RGB copy),
  which saves 3-4 ms per 1080p frame. Since 1.24 the phone picks the width itself
  (the Settings "Width: Auto" option matches its own screen, typically 960-1280 px)
  because a 1920 px frame has ~3x the bytes and decode work for no visible gain on
  a phone screen; picking 1920 remains possible for large tablets or zoomed use.
- Repeating `If-None-Match: <ETag>` when the screen has not changed answers
  `304` with no body (the phone keeps the frame it already shows: no decode, no
  paint, no bandwidth). It is the phone that must send the header.
- Measured on this machine (1920x1080 monitor → 1280x720 JPEG q70): capture + JPEG
  ≈ 30 ms per frame, ≈ 90 KB; with the producer the client loop costs ≈ 13 ms
  (fetch, decode, paint) and the mirror reaches ≈ 20-30 fps, limited by the capture.
  Since 1.28 the phone paints on a `<canvas>` from `createImageBitmap` (decode off
  the main thread), the HTTP fallback has no fixed poll delay and the adaptive
  controller also lowers `fps` and `width` when the link cannot keep up.
  The UI shows painted frames per second ("Idle" when nothing changes).
- This request bypasses the general rate limit; it uses
  `stream_requests_per_minute` (3600 by default).
- Since 1.19 the client may use `GET /api/mirror/ws` instead (see below): one
  WebSocket, no per-frame request headers and no 304 round trip. `/api/stream`
  remains as the fallback when WebSockets cannot be used.

## GET /api/mirror/ws?t=TOKEN[&monitor=N][&width=PX][&quality=Q][&format=jpeg|png][&fps=N] → WebSocket

A continuous Mirror stream over one WebSocket (RFC 6455, server side implemented
with the standard library).

- The client sends a normal WebSocket upgrade with `?t=TOKEN` (or `X-Token`);
  the server answers `101 Switching Protocols` with the `Sec-WebSocket-Accept`
  key. Invalid or missing token → 401 before the upgrade; a request without the
  `Upgrade: websocket` header → 400.
- `monitor`, `width`, `quality` and `format` mean the same as in `/api/stream`.
- Each message is one binary frame: the JPEG (or PNG) bytes of the screen. Only
  frames whose content changed are sent (same hash as the `ETag`), so a still
  desktop costs no bandwidth; the client keeps painting the last frame.
- The server pushes at up to `stream_fps` frames per second (default 30, or the
  `fps` query parameter for this connection) as soon as the background producer
  has a newer frame. When the socket is not writable right now (a slow phone or
  link: mobile data, Tailscale) the frame is dropped instead of queued, so the
  stream never drifts behind the screen; the client always paints the newest
  frame it received. The connection ends on close, ping/pong is answered, and
  broken connections are cleaned up automatically; the producers stop by
  themselves 5 s after the last client goes away.
- The per-connection frame budget uses `stream_requests_per_minute`.
## GET /api/screenshot?t=TOKEN[&monitor=N][&width=PX] → image/png

- Without `monitor` or with `monitor=all`: the full virtual desktop (all monitors
  together).
- `monitor=1..n`: only that monitor (per `monitors` in `/api/status`); 400 if the
  index does not exist.
- `width=320..1600` (default 1600): maximum PNG width. The phone requests 1280 to
  use less data.
- Scale: never upscales, only shrinks. Multi-monitor supported.
- Response header `X-Monitors: n`. Cached for at most 1 s so it does not overload.
- Implementation: ctypes GDI (`StretchBlt` HALFTONE) + own PNG encoder with zlib;
  PowerShell + System.Drawing fallback. Must work at 1920x1080 and multi-monitor.

## GET /api/qr?t=TOKEN → image/svg+xml

- SVG with the QR code of the phone access link: `public_url` when configured;
  otherwise `http://LAN_IP:PORT/?t=TOKEN` (IP of the interface with internet access,
  a UDP probe to 8.8.8.8 that sends no traffic; falls back to the machine IP).
- Requires a token (`X-Token` or `?t=`); 401 without one.
- Own generator in `qr.py` (pure Python, no dependencies): byte mode, error level M
  (L fallback when the link does not fit), versions 1–10, SVG with
  `width/height/viewBox` and a 4-module white border.
- At startup `server.py` prints the phone URL and the QR code in ASCII to the
  console (if the console cannot draw it, a warning is shown and the browser QR
  card is used instead). The packaged app shows the same link and QR in its desktop
  window; the console-mode installs keep the ASCII output.

## POST /api/gui/show → 200 JSON (local only)

- Brings an already running window back to the screen. Used when the user launches
  the app again from the Start menu while it is running hidden.
- No token required, but only accepted from this machine (loopback address);
  otherwise 403 `{"ok": false, "error": "local requests only", "code": 403}`.
- When the running instance was started in console mode (no window):
  409 `{"ok": false, "error": "this instance has no window (started in console mode)", "code": 409}`.
- Response: `{"ok": true}`.

## Project files

```
phonemote/
  server.py              # backend
  qr.py                  # pure-Python QR generator
  updates.py             # release feed + ntfy push notifications (stdlib)
  gui.py                 # small tkinter desktop window (link + QR); stdlib only
  tray.py                # system tray icon for the window (Win32, ctypes)
  focus.py               # reads the focused text field via UI Automation
  focus_helper.ps1       # long-lived PowerShell UI Automation helper
  config.example.json    # sample configuration (no secrets)
  static/                # phone UI (html, css, js, manifest, icons)
  assets/                # logo and app icons
  tests/test_server.py   # unit + HTTP tests
  start.bat              # console start (prints the phone link and a QR code)
  install-task.ps1       # optional auto-start at logon
  build_windows.ps1      # builds the exe and the installer locally
  installer.iss          # Inno Setup script for the installer
  README.md              # user guide
  CONTRACT.md            # this API contract
  docs/REMOTE-ACCESS.md  # access from outside the network
  docs/REMOTE-POWER-ON.md# remote power-on
  docs/UPDATING.md       # how updates reach installed copies
  docs/SIGNING.md        # optional code signing
  screenshots/           # phone screenshots used by the README
```

The UI lives in `static/` (the server serves that folder as its static root).
