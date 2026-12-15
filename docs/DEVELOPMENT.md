# Phonemote — Developer Guide

This document is for **developers** who want to understand, extend, or debug
Phonemote. It explains *how the code is organized* and *how it works*. For what
the app does and how to use it, read [`README.md`](../README.md). For the exact
HTTP API contract, read [`CONTRACT.md`](../CONTRACT.md).

---

## 1. What Phonemote is

Phonemote turns a phone (or any device with a browser) into a remote control for
a Windows PC — **without installing anything on the phone**. The PC runs a small
Python HTTP server (`server.py`); the phone opens a URL and gets a web app
(`static/`) that controls the PC.

Design principles that shape the whole codebase:

- **Zero runtime dependencies.** The server uses only the Python standard
  library plus `ctypes` calls into Win32. Everything — HTTP, JSON, QR codes,
  PNG/JPEG encoding, screen capture — is implemented in-house.
- **Nothing to install on the phone.** The UI is a single-page web app served
  by the PC; the phone just opens a URL with a token.
- **Security by default.** A 192-bit random token, rate limiting, same-origin
  enforcement, and strict security headers (see [`docs/SECURITY.md`](SECURITY.md)).
- **Standard-library-only packaging.** The Windows release is a PyInstaller
  onedir bundle + Inno Setup installer (see [`docs/SIGNING.md`](SIGNING.md)).

---

## 2. Repository layout

```
Phonemote/
├── server.py               # Main HTTP server + all PC control logic (~2600 lines)
├── qr.py                   # Pure-Python QR encoder (no deps)
├── gui.py                  # Tkinter desktop window (QR, away-mode, updates)
├── tray.py                 # Windows system-tray icon (ctypes)
├── updates.py              # Update checker (GitHub Releases + Atom feed push)
├── focus.py                # Focused-text-field reader/writer (UI Automation)
├── focus_helper.ps1        # PowerShell UI Automation helper invoked by focus.py
├── install-task.ps1        # Creates/removes the "start at sign-in" scheduled task
├── build_windows.ps1       # Builds the release (PyInstaller + Inno Setup, signs)
├── installer.iss           # Inno Setup installer script
├── start.bat               # Convenience launcher for running from source
├── server.py               # (see above)
├── config.example.json     # Template config (committed; no real token)
├── config.json             # Real local config (GITIGNORED — never committed)
├── CONTRACT.md             # The HTTP API contract (authoritative for endpoints)
├── README.md               # User-facing documentation
├── SECURITY.md             # Root security disclosure policy
├── LICENSE                 # GNU AGPL-3.0
├── static/                 # The phone web app (served by server.py)
│   ├── index.html          # Single-page markup (header, tab bar, 5 tab sections)
│   ├── app.js              # All client logic (tabs, touchpad, mirror, keyboard…)
│   ├── app.css             # Styles (dark theme)
│   ├── manifest.webmanifest# PWA manifest (home-screen install)
│   └── icon-*.png, apple-touch-icon.png
├── tests/
│   └── test_server.py      # unittest suite (no external deps)
├── assets/                 # Icons and logos used by the installer/branding
├── docs/
│   ├── DEVELOPMENT.md      # ← this file
│   ├── SECURITY.md          # Security model, hardening, reporting
│   ├── REMOTE-ACCESS.md     # How to reach the PC from outside the LAN
│   ├── REMOTE-POWER-ON.md   # Powering the PC on remotely (smart plug / WoL)
│   ├── UPDATING.md          # How updates are pushed and checked
│   └── SIGNING.md           # Code-signing the Windows release
├── .github/workflows/
│   └── release.yml         # CI: builds exe + installer and publishes on tag v*
└── screenshots/            # Demo screenshots (neutral placeholder data only)
```

Generated / local-only files (never committed): `config.json`, `mando.log*`,
`dist/`, `build/`, `*.spec` (`phonemote.spec`), `__pycache__/`.

---

## 3. Architecture

### 3.1 The big picture

```
┌──────────────┐   HTTP + WebSocket   ┌─────────────────────────────┐
│  Phone web   │  ──────────────────► │  server.py (ThreadingHTTPServer)│
│  app (static/)│   X-Token / ?t=      │  ┌─────────────────────────┐ │
└──────────────┘                      │  │ PhonemoteHandler        │ │
                                      │  │  auth → route → action  │ │
                                      │  └───────────┬─────────────┘ │
                                      │              ▼               │
                                      │  execute_action() → Win32   │
                                      │  (ctypes SendInput, GDI,    │
                                      │   subprocess power/cmd)     │
                                      └─────────────────────────────┘
                                      │  FrameProducer (capture loop)
                                      │  UpdateChecker / PushWatcher
                                      └── gui.py (tkinter window)
                                          tray.py (system tray)
```

### 3.2 Request lifecycle

1. `PhonemoteHandler` (a `BaseHTTPRequestHandler`) receives a request.
2. **Away check** — if the client is not on the LAN/Loopback and away mode is
   off, the request is refused (see [`docs/REMOTE-ACCESS.md`](REMOTE-ACCESS.md)).
3. **Auth** — the token from `X-Token` or `?t=` is compared in constant time
   (`hmac.compare_digest`) against the configured token. Rate limiting
   (`AUTH_FAILURES_PER_MINUTE = 10`) returns `429` to brute-force attempts.
4. **Routing** — `do_GET` / `do_POST` dispatch to `/api/*` endpoints or serve
   static files.
5. **Actions** — `/api/action` maps `{"action": ..., "data": ...}` through
   `execute_action()`, which performs the Win32 operation and returns a JSON
   result. Errors become `ActionError` → HTTP `400`.

### 3.3 The action dispatcher

`execute_action(action, data)` is the heart of the remote control. It supports
these actions (also listed in `README.md`):

| Group | Actions |
| --- | --- |
| Power | `shutdown`, `restart`, `sleep`, `cancel_shutdown`, `lock`, `sign_out` |
| Media | `media` (play/pause, next, previous, volume, mute) |
| Pointer | `move_mouse`, `scroll`, `scroll_start`, `scroll_stop`, `click`, `double_click`, `mouse_down`, `mouse_up`, and the absolute `*_at` variants |
| Keyboard | `key`, `type_text`, `set_edit`, `alt_tab`, `win_tab` |
| Apps/URLs | `open_url`, `open_app` |
| Other | `screenshot` |

Pointer actions are rate-limited separately (`POINTER_ACTIONS`) because the
touchpad and mirror send many per second. Left clicks (`LEFT_CLICK_ACTIONS`)
also return the focused field's contents so the phone keyboard can mirror it.

### 3.4 Screen capture & the mirror stream

- Capture uses **GDI** via `ctypes` (`BitBlt`), not external tools, so it works
  everywhere. `_gdi_screenshot()` returns raw BGRA; `_png_from_bgra()` writes a
  dependency-free PNG, and — when Pillow is installed — a JPEG is used instead
  (faster and smaller). Pillow is optional and only affects performance.
- A background `FrameProducer` thread (per settings combination, managed by
  `FrameProducers`) captures at `1 / stream_fps` and hands the latest frame to
  clients. The HTTP `/api/stream` endpoint uses `ETag`/`304` + `X-Frame` /
  `X-Capture-Time` headers; the `/api/mirror/ws` WebSocket pushes binary frames
  as they change (see `_handle_mirror_ws`).
- The capture floor is ~27 ms per frame (GDI cost); the client runs at 20–30 fps
  on a LAN.

### 3.5 Access control & away mode

`away_info()` decides how the phone can reach the PC: a configured `away_url`
takes priority, then a Tailscale address is auto-detected
(`tailscale_info()`). The GUI window shows the resulting QR/URL. Requests from
outside the LAN are only allowed when away mode is on. See
[`docs/REMOTE-ACCESS.md`](REMOTE-ACCESS.md).

### 3.6 Updates

`updates.py` has two mechanisms:

- `UpdateChecker` polls the GitHub Releases API (`releases/latest`), cached for
  3600 s, and exposes `/api/update`.
- `PushWatcher` subscribes to an Atom feed (`update_feed_url`) so the server can
  *push* an "update available" notice to the phone instantly.

The GUI window shows the banner/toast. See [`docs/UPDATING.md`](UPDATING.md).

---

## 4. Module deep dives

### 4.1 `server.py` — the core

The largest module. Roughly, top to bottom:

- **Config & constants** (`VERSION`, `FROZEN`/`ROOT`/`BUNDLE_DIR`,
  `STATIC_DIR`, `LOG_PATH`, `CONFIG_PATH`, `SECURITY_HEADERS`, `MEDIA_KEYS`,
  `MOUSE_BUTTONS`, `SPECIAL_KEYS`, `COMBOS`, `AVAILABLE_ACTIONS`,
  `POINTER_ACTIONS`, `LEFT_CLICK_ACTIONS`).
- **Config helpers** — `load_config`, `default_config`, `write_config`,
  `rotate_token`, `access_url`, `local_ip`, `is_loopback`, `is_lan_address`,
  `tailscale_info`, `away_info`, `run_command`, `default_apps`.
- **`AuditLog`** — append-only log of actions to `mando.log`.
- **System info** — `power_info`, `uptime_seconds`, `wifi_ssid`,
  `has_internet`, `full_status` (feeds `/api/status`), and `PowerState`
  (applies the selected power action).
- **Win32 input** (`ctypes`) — `SendInput` wrappers: `_press_vk`, `_press_combo`,
  `_alt_tab`, `_win_tab`, `_mouse_event`, `_wheel`, `_move_cursor_abs/_relative`,
  `_type_text`, `read_cursor`.
- **Screen capture** — `RECT`, `MONITORINFO`, `BITMAPINFOHEADER`, `BITMAPINFO`,
  `_set_dpi_aware`, `monitor_regions`, `_capture_bgra`, `_gdi_screenshot`,
  `_png_chunk`, `_png_from_bgra`, `stream_frame`.
- **`FrameProducer` / `FrameProducers`** — background capture threads.
- **WebSocket** — `ws_accept_key` (handshake), `ws_frame` (binary framing).
- **Actions** — `execute_action`, `power_action`, `media_action`,
  `open_url_action`, `open_app_action`, and validation helpers
  (`_int_clamped`, `_url_allowed`, `_absolute_position`).
- **`PhonemoteServer`** (`ThreadingHTTPServer` subclass) — holds shared state
  (config, focus helper, keyboard info, update checker, push watcher, rate-limit
  buckets, status cache) and the `/api/status` cache invalidation.
- **`PhonemoteHandler`** (`BaseHTTPRequestHandler` subclass) — routing, auth,
  rate limiting, static serving, and the mirror WebSocket.
- **Entry point** — `main()` (arg parsing, `--gui/--console/--background`,
  `--rotate-token`, dry-run, frozen stdio setup) and `create_server()`.

### 4.2 `qr.py` — QR encoder

A complete, dependency-free QR code encoder:

- **Galois field** helpers (`_gf_tables`, `_gf_mul`) and **Reed–Solomon**
  error correction (`_generator`, `_ec_codewords`).
- **Version/capacity selection** (`byte_capacity`, `_choose_version`),
  **codeword stream** building (`_codeword_stream`, `_final_codewords`).
- **Pattern drawing** (`_finder_pattern`, `_alignment_patterns`,
  `_format_info`, `_draw_format`, `_draw_version`, `_place_data`).
- **Mask selection** (`_apply_mask`, `_penalty`, `_build`, `_candidates`).
- **Public API** — `matrix()` (bool grid), `svg()` (SVG string), `ascii()`
  (terminal art). The server uses `matrix()` to draw the QR in the GUI and
  `svg()` for `/api/qr`.

### 4.3 `gui.py` — the desktop window

A Tkinter window (`_Window`) shown on the PC. It draws the access QR
(`_draw_qr` using `qr.matrix`), shows the away-mode URL card, polls updates, and
renders the banner/toast. Closing the window hides it to the system tray (via
`tray.py`); a second launch reopens it through the loopback `/api/gui/show`.

### 4.4 `tray.py` — system tray

A Win32 tray icon via `ctypes` (`Shell_NotifyIcon` in `NOTIFYICONDATAW`). Runs a
message loop and a context menu (open window / open browser / quit).

### 4.5 `updates.py` — update checking

`version_tuple` + `compare_versions` for semver comparison, `fetch_latest_release`
(GitHub API), `feed_url`/`parse_feed`/`fetch_latest_feed` (Atom feed), and the
two classes `UpdateChecker` and `PushWatcher`.

### 4.6 `focus.py` + `focus_helper.ps1` — reading/typing into fields

`focus.py` is a thin Python wrapper around `focus_helper.ps1` (PowerShell). It
uses Windows **UI Automation** to read the currently focused control
(`TextPattern`/`ValuePattern`), its caret position, and to write text back. It
**never** reads text from password fields (`IsPassword`). Exposes
`FocusHelper` (query/set) and a `dry_focus_info` fallback for dry-run.

### 4.7 `static/` — the phone web app

Vanilla JavaScript/CSS, no framework, no build step.

- `index.html` — header, tab bar, and the five tab `<section>`s
  (Power, Remote, Mirror, Apps, Settings).
- `app.js` — tab switching, token handling, the touchpad/scroll/media controls,
  the Mirror canvas + WebSocket stream, the floating keyboard, settings in
  `localStorage`, and the update banner.
- `app.css` — dark theme and all component styles.

The client talks to the server only through the endpoints documented in
[`CONTRACT.md`](../CONTRACT.md) and `README.md`.

### 4.8 `tests/test_server.py`

A `unittest` suite that spins up the server (in dry-run mode where possible) and
exercises endpoints, auth, rate limiting, and actions. Run it with:

```console
py -3.12 -m unittest discover -s tests
```

### 4.9 Build & packaging

- `build_windows.ps1` — runs PyInstaller (onedir) and Inno Setup
  (`installer.iss`), with optional code signing (signtool or a .NET fallback).
  See [`docs/SIGNING.md`](SIGNING.md).
- `installer.iss` — per-user Inno Setup installer; creates a Start Menu entry and
  a "start at sign-in" shortcut.
- `install-task.ps1` — alternative autostart: registers a Windows Scheduled Task
  (`-Install` / `-Uninstall` / `-StartNow`).
- `.github/workflows/release.yml` — on a `v*` tag, builds the release and
  attaches the exe + installer to the GitHub Release.

---

## 5. HTTP API overview

All API endpoints are under `/api/`. Auth is via `X-Token` or `?t=` (except
`/api/health` and the loopback `/api/gui/show`). For the full contract —
request/response bodies, status codes, and every action's payload — see
[`CONTRACT.md`](../CONTRACT.md).

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/api/health` | Liveness (no auth): `{"ok": true, "version"}` |
| GET | `/api/status` | Full PC status (power, CPU, uptime, apps…), cached 2 s |
| GET | `/api/stream` | Latest mirror frame (ETag/304) |
| GET | `/api/mirror/ws` | WebSocket mirror stream (binary frames) |
| GET | `/api/screenshot` | PNG screenshot of a monitor |
| GET | `/api/qr` | The access QR as SVG |
| GET | `/api/update` | Update availability |
| GET | `/api/focus` | Focused text field info (for the keyboard) |
| POST | `/api/gui/show` | Reopen the desktop window (loopback only) |
| POST | `/api/action` | Execute a remote-control action |

---

## 6. Configuration

The runtime config is `config.json` (see `config.example.json` for the template;
`README.md` documents every key). `server.py` resolves the path via the
`MANDO_CONFIG` environment variable, defaulting to `config.json` next to the
executable/source. The token is generated on first run and stored there.

---

## 7. Development workflow

```console
# Run from source (no build needed)
py -3.12 server.py            # serve; prints the phone URL + QR

# Run with the desktop GUI window
py -3.12 server.py --gui

# Dry-run (no real PC actions; for development/tests)
py -3.12 server.py --dry-run

# Test
py -3.12 -m unittest discover -s tests
py -3.12 -m py_compile server.py qr.py gui.py tray.py updates.py focus.py

# Build the Windows release (from a PowerShell terminal)
./build_windows.ps1
```

Useful environment variables: `MANDO_CONFIG` (config path), `MANDO_UPDATE_URL`
(override the update-check URL), `MANDO_UPDATE_FEED_URL` (override the push feed).

---

## 8. Conventions

- **Python 3.12**, standard library only. Pillow is optional (better mirror
  performance) and never required.
- **No build step** for the front end: plain HTML/CSS/JS, 2-space indentation.
- **Code and docs are in English.** Docstrings use Google style (one-line
  summary, then `Args:` / `Returns:` / `Raises:` when applicable). Comments
  explain *why*, not *what*.
- **Security-sensitive code is reviewed carefully**: token comparison must use
  `hmac.compare_digest`; never log the token or config; keep `config.json` and
  `mando.log` out of git (`.gitignore`).
- **PowerShell scripts** use comment-based help (`<# .SYNOPSIS #>`) at the top.
- **Tests** must pass before merging; add a test when adding an endpoint or
  action.
- **License** is AGPL-3.0 (see `LICENSE`).

---

## 9. Documentation map

| Document | Audience | Covers |
| --- | --- | --- |
| `README.md` | Users | Features, install, usage, config, API reference, troubleshooting |
| `CONTRACT.md` | Integrators | Authoritative HTTP API contract |
| `docs/DEVELOPMENT.md` | Developers | This file — architecture and code organization |
| `docs/SECURITY.md` | Everyone | Security model, hardening, reporting |
| `docs/REMOTE-ACCESS.md` | Users | Reaching the PC from outside the LAN |
| `docs/REMOTE-POWER-ON.md` | Users | Powering the PC on remotely |
| `docs/UPDATING.md` | Users/packagers | Update push/check mechanisms |
| `docs/SIGNING.md` | Maintainers | Code-signing the Windows release |
