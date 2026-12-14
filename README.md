<p align="center">
  <img src="assets/phonemote-logo-640.png" alt="Phonemote logo" width="320">
</p>

# Phonemote — control your Windows PC from your phone

[![Windows](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D6?logo=windows&logoColor=white&style=flat-square)](#requirements)
[![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white&style=flat-square)](#requirements)
[![Standard library only](https://img.shields.io/badge/dependencies-none-4CAF50?style=flat-square)](#requirements)
[![API v1.28](https://img.shields.io/badge/API-v1.28-6A5ACD?style=flat-square)](CONTRACT.md)
[![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue?style=flat-square)](LICENSE)

A small HTTP server (Python 3.12, standard library only) that runs on your PC and serves a web
interface for your phone: shut down, restart, sleep, control media playback, open apps and URLs, move
the mouse with a laptop-style touchpad, click with emoji buttons and drag the scroll bar for smooth,
continuous scrolling (like dragging the browser scrollbar), and **see the PC screen live**
(Mirror tab) to tap exactly where you want. Nothing to install on the phone — just open the link.
The installed app also opens a small desktop window with the phone link and the QR code; closing that
window keeps Phonemote running in the background. Everything stays on your local network (or goes
through a private tunnel). This documentation covers API version **1.28**.

The contract for the server's behavior is [`CONTRACT.md`](CONTRACT.md).

## Table of contents

- [Features](#features)
- [Screenshots](#screenshots)
- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Install and update](#install-and-update)
- [The window](#the-window)
- [Using Phonemote away from home](#using-phonemote-away-from-home)
- [Using the web app](#using-the-web-app)
- [Your phone as a remote](#your-phone-as-a-remote)
- [See and control your PC from your phone](#see-and-control-your-pc-from-your-phone)
- [Settings](#settings)
- [Configuration (`config.json`)](#configuration-configjson)
- [Security](#security)
- [Automatic startup (optional)](#automatic-startup-optional)
- [Troubleshooting](#troubleshooting)
- [API reference](#api-reference)
- [Project layout](#project-layout)
- [Documentation](#documentation)
- [Support the project](#support-the-project)
- [License](#license)

## Features

| Area | What you get |
|---|---|
| **Power** | Shut down, restart, sleep, lock, sign out and cancel a pending shutdown, with a configurable countdown. `safe_mode` disables the destructive ones. |
| **Remote** | Laptop-style touchpad: drag to move the cursor, tap to left-click, press and hold to drag and drop, two fingers to scroll, two-finger tap for right-click. A 🎯 Precision chip slows the pointer, an **Alt+Tab** chip next to it switches back to the previous window, a **Win+Tab** chip opens Task View, and the cursor map under the pad is interactive: tap or drag it to jump the pointer to that exact spot. Three labelled emoji buttons: 👆 Left, 🖱️ Middle, 👆👆 Right. Drag the vertical scroll bar beside them for smooth, continuous scrolling: the further from the middle, the faster; release to stop, and a quick tap above or below the middle scrolls one step. **Scroll speed** (Slow/Standard/Fast) lives in Settings. A media and volume cluster: ⏮ Previous, ⏯ Play or pause, ⏭ Next, 🔊 Volume up, 🔉 Volume down, 🔇 Mute. Air mode and help sit in a collapsible **Air mode and help** panel, and the top bar is hidden on this tab to give the touchpad more room. |
| **Mirror** | The PC screen live on your phone: absolute tap-to-click, double tap, long-press drag, two-finger zoom and pan, **Alt+Tab** and **Win+Tab** buttons (bottom-left, also in fullscreen; previous window and Task View), a fullscreen mode that fills the phone screen (only the image, plus exit and help buttons), and a floating keyboard for typing on the PC (it opens by itself with the field text, or just a grey hint when the field is empty, when you click a text field). Frames are pushed over one WebSocket as soon as the screen changes and painted on a canvas (`createImageBitmap`, decoding off the main thread): on Wi-Fi that is about 20-30 fps at 1280x720. The adaptive controller lowers JPEG quality, then the frame width and finally the requested fps when the connection cannot keep up, and the server drops frames instead of queuing them, so a slow link gets a softer image but keeps its latency flat; **Image size → Auto** matches the phone's screen (960–1280 px frames instead of a fixed 1920), and a still screen sends no data. |
| **Apps & links** | Launch the apps defined in `config.json` and open URLs in the PC browser (optionally restricted to `allowed_domains`). |
| **Settings** | Per-device preferences, saved in this browser only: touchpad **Pointer speed** and **Precision speed**, Mirror **Image quality** and **Image size** (Auto by default), the **Keyboard** switch, **Vibration** and **Keep the screen on**, the connection summary with **Copy link** / **Forget token**, and a reset to defaults. |
| **Access** | Token authentication, a QR code in the desktop window (installed app) or in the console, and in the PC browser card, `public_url` for tunnels, per-IP rate limits and an audit log. |
| **Away mode** | A switch in the desktop window for reaching the PC from outside your home through Tailscale (WireGuard) or another tunnel: the same phone UI, the same token and an *away link* with its own QR code. While away mode is off, clients from outside the local network are refused with `403` before the token check, so a leftover tunnel exposes nothing; on the LAN nothing changes. |
| **Desktop window** | The installed app opens a small window with the phone link and the QR code, and announces new releases there: an amber banner, a one-time toast and a **Check for updates** link. Closing it keeps Phonemote running in the background with an icon in the system tray; opening the app again from the Start menu or the tray menu brings it back. |
| **Zero install** | Plain HTTP + a web page; works in phone browsers. No companion app, no cloud, no account. |

**What it doesn't do:**

- It does not power the PC on from off. With the PC off there is no server; you need a smart plug,
  Ethernet Wake-on-LAN, or to leave the PC on. See
  [`docs/REMOTE-POWER-ON.md`](docs/REMOTE-POWER-ON.md).
- It does not stream video or audio: the Mirror tab shows individual screen frames, without sound.
  One monitor at a time.
- It does not use `/api/screenshot` in the UI: that PNG route is still in the API if you call it by
  hand. The Mirror tab gets its frames from the `/api/mirror/ws` WebSocket, with the `/api/stream`
  loop as fallback.
- It does not provide HTTPS itself. To use it outside your home, use a tunnel (Tailscale, Cloudflare,
  ngrok); see [`docs/REMOTE-ACCESS.md`](docs/REMOTE-ACCESS.md). **Away mode** decides which clients are
  served; it does not encrypt or authenticate anything by itself.
- It does not need administrator rights: it runs on Python 3.12 and its standard library. Pillow is
  optional: if installed, the Mirror tab is much smoother (see [Smoothness tips](#smoothness-tips)).

## Screenshots

| Screen | Image |
|---|---|
| Desktop window with the QR code | ![Desktop window with the QR code](screenshots/gui.png) |
| Power tab | ![Power tab](screenshots/phone-power.png) |
| Remote tab (touchpad, interactive cursor map, mouse buttons and vertical scroll bar) | ![Remote tab](screenshots/phone-remote.png) |
| Apps tab | ![Apps tab](screenshots/phone-apps.png) |
| Settings tab | ![Settings tab](screenshots/phone-settings.png) |
| Settings tab: update check | ![Settings tab: update check](screenshots/phone-settings-updates.png) |
| Mirror tab | ![Mirror tab](screenshots/phone-mirror.png) |
| Mirror keyboard | ![Mirror keyboard](screenshots/phone-mirror-keyboard.png) |
| Access QR code | ![Access QR code](screenshots/phone-qr.png) |
| Remote tab on a small phone (320 px) | ![Remote tab on a small phone](screenshots/phone-remote-small.png) |

## Requirements

| Requirement | Notes |
|---|---|
| Windows 10/11 | The server uses Windows APIs for power actions, media keys, mouse, keyboard and screen capture. |
| Python 3.12 | `py -3.12 -V` must respond. If you don't have it: `winget install Python.Python.3.12` or download it from [python.org](https://www.python.org/downloads/). |
| Same Wi-Fi/LAN | The phone and the PC must be on the same network for local use. |
| Free TCP port | `8765` by default; change it in `config.json` if it is taken. |
| Optional: Pillow | `py -3.12 -m pip install pillow` — only to make the Mirror tab smooth. Everything works without it, but frames are heavy PNGs and slower. |

## Quick start

1. **Start Phonemote.**

   - **Installed app** (the portable `.exe`, or the Start menu shortcut the installer adds): start it.
     A small window opens with the phone link and the QR code (see [The window](#the-window)); closing
     that window only hides it and leaves an icon in the system tray, so Phonemote keeps running.
   - **From source**: double-click [`start.bat`](start.bat). It reads `port` and `token` from
     `config.json`, opens a console with the log and prints the **phone link** and an **ASCII QR
     code** (no browser opens). Or start it by hand:

     ```powershell
     cd C:\Users\YOUR_USER\phonemote
     py -3.12 server.py
     ```

   On first run a `config.json` is created with a random token.

2. **Scan the QR code.** The installed app draws it in the window; from source the console prints the
   **phone URL** (`http://IP:8765/?t=TOKEN`) and an **ASCII QR code**. Point your phone camera at it
   and the app opens directly. The phone must be on the same Wi-Fi as the PC.

3. **Or use the PC card.** Open `http://127.0.0.1:8765/?t=TOKEN` in the PC browser: a
   **"Connect from your phone"** card appears at the top with the same QR code and a **Copy link**
   button so you can send it by hand (messaging, notes, etc.).

4. **The classic link** still works: `http://192.168.1.100:8765/?t=TOKEN`. The UI stores the token in
   the browser and cleans the URL, so afterwards you can open `http://192.168.1.100:8765/` without a
   token in the address bar. To print the token in PowerShell:

   ```powershell
   (Get-Content .\config.json -Raw | ConvertFrom-Json).token
   ```

5. **Automatic startup.** The scheduled task (see [Automatic startup](#automatic-startup-optional))
   starts Phonemote at sign-in with no console and no window. From source it runs `start.bat` hidden;
   the installed app starts in the background, with the window hidden — open it from the Start menu
   when you need the link or the QR code. On first run from source, when `config.json` does not exist
   yet, the `.bat` has no token yet: start it by hand once and scan the console QR code.

If the PC changes IP, the link changes. Pin the IP with a DHCP reservation on the router (see
[Troubleshooting](#troubleshooting)). If you use a tunnel, the QR link is configured with
`public_url` (see [`docs/REMOTE-ACCESS.md`](docs/REMOTE-ACCESS.md)).

If you open the URL without a token (`http://192.168.1.100:8765/`), you get the "Access code" screen:
paste the token from `config.json` and go in. The header button (forget code) clears the token stored
on that browser. If you open that screen from the PC itself, it also shows the phone QR card.

The web UI is gzip-compressed and cached by the browser for 5 minutes (`Cache-Control` + `ETag`), so only the first load takes long: ~70 KB instead of ~200 KB.

### Environment variables

| Variable | Effect |
|---|---|
| `MANDO_TOKEN` | Overrides the `token` from `config.json` for that run. |
| `MANDO_PUBLIC_URL` | Overrides `public_url` from `config.json` for that run. |
| `MANDO_AWAY_MODE` | Overrides `away_mode` for that run (`1`, `true`, `yes`, `on` turn it on). |
| `MANDO_AWAY_URL` | Overrides `away_url` from `config.json` for that run. |
| `MANDO_DRY_RUN=1` | Runs no real actions: answers `[dry-run] <action>`. Handy for testing. |
| `MANDO_UPDATE_URL` | Overrides the GitHub Releases API URL used by the update check (tests and offline mirrors). |
| `MANDO_UPDATE_FEED_URL` | Overrides the public GitHub release feed URL used by the push event and the fallback check (tests and self-hosted mirrors). |

> [!NOTE]
> The `MANDO_*` names are kept for backward compatibility with earlier releases; they configure
> Phonemote all the same.

## Install and update

Phonemote is published in three forms; pick the one that fits you. All of them run the same server and
need no `pip install`.

| Way to run | What you get |
|---|---|
| **From source** | Download or clone the repository and start `py -3.12 server.py`. This is the reference build and the one documented everywhere in this file. |
| **Portable build** | `phonemote.exe` from the [Releases page](https://github.com/MateoNova/Phonemote/releases): one single file. Double-click it, the window opens with the QR code, and Python is not needed. On every launch Windows unpacks it to a temporary folder, so a security tool that cleans that folder can stop it from starting (see [Troubleshooting](#troubleshooting)). |
| **Installer** | A setup `.exe` release asset that installs Phonemote for the current user (no administrator). It installs a normal program folder (Python and the window toolkit live in that folder, not in `%TEMP%`), adds a Start menu entry, can add a desktop shortcut and start Phonemote at sign-in, and opens the window when it finishes. **Recommended if the portable build ever fails to start.** |

Every release is built automatically from a version tag, so the assets always match the source at that
tag. The source tree remains the reference: if a build looks stale, compare its version (the window
title shows `Phonemote vX.Y`; a console run prints it) with the tag.

### Update check

Phonemote notices new releases in seconds, without polling and without an account:

- When a release is tagged, the release workflow publishes a short message (the version tag) to a
  public [ntfy](https://ntfy.sh) topic.
- Every running install keeps **one** long-lived subscription open to that topic. On a message it
  re-reads the public GitHub release feed, so the banner appears within seconds.
- If the broker cannot be reached, the app reads the public releases feed at most every **15
  minutes** as a fallback (feeds have no API rate limit).
- The **Check for updates** button (and opening Settings) still asks the GitHub REST API directly;
  that path also falls back to the feed when the API is unavailable.

What you see:

- A console run (from source or started with `--console`) prints
  `Update available: vX.Y (you have v1.28) -> <release url>` when a check finds a newer release.
- The installed app's desktop window marks it too: an amber **Phonemote vX.Y.Z is available - click to
  update** banner at the top, a one-time toast in the bottom-right corner of the screen when the release
  is detected while the app runs, and a **Check for updates** link that reports
  `You're up to date (vX.Y.Z)`. Clicking the banner or the toast opens the release page.
- The web app shows a slim **Update available: vX.Y** banner under the header on every tab, with a
  **Download** link and a dismiss button. Dismissing remembers that version; a newer one appears again.
- **Settings > Updates** shows the running version and machine, a **Check for updates** button, the
  result (`You're up to date (v1.28).`, `Update available: vX.Y` or `Could not check for updates right
  now.`) and the time of the last check, plus the Download link when a newer release exists.

The only traffic that leaves the PC is the subscription to the notification broker (a plain HTTPS
request that reveals your IP to the broker, like opening its web page) and the unauthenticated GitHub
API/feed requests (GitHub sees the same). No token, machine name or usage data is ever sent, and
results live in memory only. To disable the push subscription, set `"notify_push": false`; to disable
updates completely, set `"check_updates": false`. To use your own broker, self-host
[ntfy](https://docs.ntfy.sh/) and point `"notify_server"` at it (and `"notify_topic"`, which must
match the `NOTIFY_TOPIC` repository variable the workflow publishes to). To follow a fork, set
`"update_repo": "your-name/your-repo"`.

### Updating

- **From source**: download the new version (or `git pull`), stop the server and start it again.
  `config.json`, your token and `mando.log` stay untouched.
- **Portable build**: quit Phonemote with **Quit Phonemote** in the window or **Quit** in the system
  tray menu (closing the window only hides it), download `phonemote.exe` from the release page and
  replace the old file. Your
  `config.json` is separate from the download; keep using the same one.
- **Installer**: run the new setup `.exe`; it installs over the previous version and keeps your
  configuration and token.

### Unsigned builds

The `.exe` releases are not code-signed yet, so the first time Windows may show **Windows protected
your PC** (SmartScreen): choose **More info > Run anyway**. That warning is expected until the project
has a code-signing certificate (see [docs/SIGNING.md](docs/SIGNING.md) if you want to sign your own build). Only download builds from the official Releases page
(`github.com/MateoNova/Phonemote/releases`); the full process, including what to do if a download
fails, is in [`docs/UPDATING.md`](docs/UPDATING.md).

## The window

The installed app (portable `.exe` or installer) opens a small dark window titled **Phonemote v1.28**:

- A status dot and **Phonemote is running** with the version, and ``<machine> · N monitor(s)`` below it.
- Update alerts: when a newer release is known, an amber banner reads **Phonemote vX.Y.Z is available -
  click to update** (clicking it opens the release page) and the **Check for updates** link at the bottom
  checks manually and shows `You're up to date (vX.Y.Z)`. A release detected while the app runs also
  pops a one-time toast in the bottom-right corner of the screen; clicking the toast opens the release
  page too.
- The phone link in a read-only field, with **Copy link** and **Open in browser**.
- The QR code of that link, with **Scan this code with your phone, or copy the link.** and **Both must
  be on the same Wi-Fi network.**
- An **AWAY MODE** card under the QR: the state line (**Away mode is ON - this link works from any
  network** in green, or **Away mode is off - this link only works on the local network** in grey), the
  away link in a read-only field with a **Copy away link** button, a **Turn away mode on/off** button
  that saves `away_mode` in `config.json` immediately, and a QR code of the away link (hidden when
  there is none). The link comes from `away_url` when set, or from Tailscale when it is installed.
- A row of links above the buttons: **Settings** opens the phone UI straight on its Settings tab
  (`<link>&tab=settings`, a deep link — see [Using the web app](#using-the-web-app)), **Web UI** opens
  the same address the phone uses, **Help** opens the troubleshooting section of the project page and
  **GitHub** opens the repository. When `config.json` defines profile links in `links`, a second row
  below lists them (see [Configuration](#configuration-configjson)).
- **Hide window** and **Quit Phonemote** at the bottom.

**Closing the window (X) does not stop Phonemote**: it hides the window, the server keeps running in
the background and an icon stays in the Windows system tray (notification area). To see the window
again, open **Phonemote** from the Start menu (or the desktop shortcut) or click **Open Phonemote** in
the tray menu: the running instance shows the same window instead of starting a second copy. The tray
menu also has **Open in browser** (opens the phone link) and **Quit**, which is the way to really stop
the server.

**Windows 11 hides new icons.** The first time, the tray icon lives in the overflow area: click the
`^` chevron (**Show hidden icons**) in the taskbar, right-click the Phonemote icon for the menu, and
pin it to the taskbar tray if you want it always visible.

**No tray icon.** Start the app with `--no-tray`, or set `"tray_icon": false` in `config.json`: the
window still works, but closing it leaves no icon, so reopen it from the Start menu.

At sign-in the app starts in the background, with the window hidden and the tray icon in the
notification area; open it from the Start menu (or the tray menu) when you need the link or the QR
code.

**Computer name.** The window and the phone header show the Windows computer name. Set
`"machine_name": "..."` in `config.json` to override it with something shorter (for example
`"Living room PC"`).

**Console instead of the window.** The installed app can print the classic console output instead:

```powershell
& "$env:LOCALAPPDATA\Programs\Phonemote\phonemote.exe" --console
```

`--console` prints the link and the ASCII QR code in the terminal (start it from a terminal so the
console stays open); `--background` starts with the window hidden, `--gui` forces the window and
`--no-tray` keeps the icon out of the notification area. From source the console is the default:
`py -3.12 server.py` prints the link and the QR code.

**Rotating the token.** `--rotate-token` writes a new token into `config.json` and exits: the
installed app shows the new link in a message box (from source it prints to the console). Restart
Phonemote to apply it; the old link stops working.

## Using Phonemote away from home

At home the phone talks to the PC over the same Wi-Fi, and the phone link is the local one
(`http://192.168.1.100:8765/?t=TOKEN`). **Away mode** is the switch that lets the same link work from
any network, through a tunnel. It is off by default and nothing changes on the LAN when it is on.

- **While away mode is off**, clients whose address is not loopback or a private LAN address are
  refused with `403` **before** the token is checked; only `GET /api/health` stays open. That means an
  old forwarded port or a forgotten tunnel answers nothing useful.
- **Turning it on** publishes an *away link*: a full URL with the token, shown in the **AWAY MODE**
  card of the desktop window with its own QR code and a **Copy away link** button. The **Turn away
  mode on/off** button saves the change to `config.json` immediately; from the config file set
  `"away_mode": true` instead, or use `MANDO_AWAY_MODE=1` for one run.
- **Tailscale is the recommended tunnel**: install it on the PC and on the phone, sign in with the
  same account and leave the VPN on. With Tailscale installed, the away link is built for you from the
  tailnet IP (`http://100.x.y.z:8765/?t=TOKEN`, encrypted by WireGuard, no router ports). Otherwise
  set `away_url` to your own tunnel URL (`https://.../?t=TOKEN`); if the URL has no `t=`, the token is
  appended.
- **Other options**: `tailscale serve`/`tailscale funnel` or a Cloudflare Tunnel (quick tunnel needs no
  account) also work; put the HTTPS URL in `away_url` and turn away mode on. Step-by-step for each:
  [`docs/REMOTE-ACCESS.md`](docs/REMOTE-ACCESS.md). Opening a port on the router is not recommended.
- **The token is still the password.** The tunnel encrypts the path, it does not authenticate you; a
  leaked away link gives full control. Do not screenshot it or paste it in public; if it may have
  leaked, run `--rotate-token` (see above) and restart. Keep Phonemote updated, and turn away mode off
  again when you are back: at home you only need the LAN link, which never changes.

## Using the web app

The UI is organized into five tabs:

- **Power** (default tab): shut down, restart, sleep, lock, sign out and cancel a pending shutdown.
  Machine status sits below: battery and power, network and uptime. Destructive actions ask for
  confirmation with a second tap; shutdown and restart have a 20 s countdown (configurable) and a
  panel to cancel them.
- **Remote**: a laptop-style touchpad that moves the cursor relative to your finger (drag, tap to
  click, press and hold to drag, two fingers to scroll, two-finger tap for right-click), a 🎯 Precision
  chip for fine placement, and an interactive cursor map: tap or drag it to jump the pointer to that
  spot. Below it, the TV-remote-style deck: 👆 Left, 🖱️ Middle and 👆👆 Right buttons, a vertical scroll
  bar beside them (drag to scroll continuously, the further from the middle the faster), and a media
  and volume cluster
  (⏮ Previous, ⏯ Play or pause, ⏭ Next, 🔊 Volume up, 🔉 Volume down, 🔇 Mute). The **Air mode and help**
  panel is collapsed at the bottom. Details in [Your phone as a remote](#your-phone-as-a-remote).
- **Mirror**: the PC screen live, with absolute tap and a floating keyboard. Details in
  [See and control your PC from your phone](#see-and-control-your-pc-from-your-phone).
- **Apps**: launches the apps from `config.json` and opens a URL in the PC browser.
- **Settings** (gear icon, same bottom navigation): preferences for this phone — touchpad **Pointer
  speed**, **Precision speed** and **Scroll speed**, Mirror **Image quality** and **Image size**,
  the **Keyboard** switch, **Vibration**, **Keep the screen on**, the connection summary and a reset
  to defaults. Details in [Settings](#settings).

You can open the web UI directly on a tab with the `?tab=` query parameter: `power`, `screen` (the
Remote tab), `mirror`, `apps` or `settings`. Any other value falls back to **Power**. Example:
`http://192.168.1.100:8765/?t=TOKEN&tab=settings` — the window **Settings** link uses exactly this
deep link.

The **Keyboard** button is shared by the Remote and Mirror tabs: on Remote it is the **⌨ Keyboard**
pill in the remote's bottom row; on Mirror it floats at the bottom-right. Tapping or clicking a text
field on the PC also opens it by itself with that field text, or a grey hint when the field is empty
(see [Typing from the phone](#typing-from-the-phone)). The header shows the machine
name, the user and whether there is a connection to the PC; it is hidden on the Remote tab, where that
space goes to the touchpad, and it comes back on the other tabs. A banner at the top appears while
`safe_mode` is active.

The status line refreshes every 5 s while the page is visible; `/api/status` is cached for 2 s on the
server. When the browser tab goes to the background, the polling and the Mirror stream stop until you
come back.

## Your phone as a remote

The **Remote** tab turns your phone into a laptop-style touchpad for the PC:

- **Touchpad**: drag a finger on the pad and the cursor moves relatively, in the same direction and
  proportionally to the finger. The default is 2.0×, so one pixel of finger travel moves the cursor
  two pixels; **Pointer speed** in [Settings](#settings) changes it between 0.5× and 8.0×. Raise it
  when a normal swipe cannot reach the far corners of the screen.
  - **Tap**: left click at the cursor's position.
  - **Press and hold, then drag**: holds the left button while you move, to select text, move windows
    or drag files.
  - **Two-finger vertical drag**: scrolls the active window.
  - **Two-finger tap**: right click.
- **🎯 Precision**: chip under the pad. While it is on, the pointer moves at the **Precision speed**
  from [Settings](#settings) (default 25 %) for fine placement; tap it again to go back to normal
  speed. It is a session toggle and resets when the page reloads.
- **Alt+Tab**: chip next to Precision. It switches to the previous window, the same as holding Alt and
  tapping Tab on the keyboard; useful to jump back to what you were doing without opening the Mirror
  tab.
- **Win+Tab**: chip next to Alt+Tab. It opens the Windows Task View (the same as holding the Windows
  key and tapping Tab), with all open windows and virtual desktops; pick the one you want with the
  touchpad or a tap on the Mirror.
- **Cursor map**: the thin strip under the pad draws the cursor position, fed by `/api/status`, so you
  can find the pointer without switching to the Mirror tab. It is also a shortcut: tap or drag on the
  map and the pointer jumps to that spot on the desk (one `move_mouse_at` request per frame, sent at
  the same rate as the touchpad). It ignores touches while the keyboard is open, and stays hidden
  until the server reports the cursor.
- **Mouse buttons**: 👆 **Left**, 🖱️ **Middle** and 👆👆 **Right** click at the cursor's position.
  There is no separate double-click button; the API action `double_click` still exists for scripts and
  integrations. Every button has an English tooltip and screen-reader label.
- **Scroll bar**: the vertical bar on the right of the button deck scrolls the active window like a
  real scrollbar. Drag its thumb up or down and the PC keeps scrolling while you hold; the further you
  drag from the middle, the faster it goes (a dead zone around the middle does nothing). Release to
  stop and the thumb springs back to the centre. A quick tap above the middle scrolls up one wheel
  step, below the middle scrolls down one step. **Scroll speed** in [Settings](#settings) multiplies
  the bar's speed: Slow, Standard or Fast (default Standard).
- **Media and volume**: ⏮ **Previous**, ⏯ **Play or pause**, ⏭ **Next**; 🔊 **Volume up**,
  🔉 **Volume down**, 🔇 **Mute**. They are sent as standard media keys to the PC's active window.
- **Keyboard**: the **⌨ Keyboard** pill in the bottom row of the remote opens the on-screen keyboard
  and text field. Tapping a text field on the PC with the touchpad opens it automatically, already
  showing what is in that field (see [Typing from the phone](#typing-from-the-phone)). While the
  keyboard is open the touchpad and the cursor map are paused, so nothing moves by accident.
- **Air mode and help**: collapsed at the bottom of the remote. Air mode (experimental) moves the
  cursor by tilting the phone, with a sensitivity control and a *Calibrate* button; on iOS it asks for
  sensor permission, and if the browser does not expose the sensors the block does not appear. The
  help lists the controls.
- **To see where you tap**: the Remote tab moves the cursor "blind". If you want to see the screen and
  click exactly, use the **Mirror** tab.
- The access QR code is still available: on the PC the **"Connect from your phone"** card appears; on
  the phone it is not shown, because you are already in.

Under the hood the touchpad sends `move_mouse` (and `scroll` with two fingers); a press-and-hold drag
sends `mouse_down` before the movement and `mouse_up` after it. The mouse buttons send `click` with
`button` set to `left`, `middle` or `right`. While you drag the scroll bar it sends throttled
`scroll_start` requests (at most one every 60 ms; the server restarts its 60 Hz wheel loop when the
speed changes), and it sends `scroll_stop` on release, when the thumb enters the dead zone, or when
the tab changes or the keyboard opens; a quick tap sends a single `scroll` notch. The cursor map sends
`move_mouse_at`, and the media buttons send `media`. Requests are batched per animation frame, so the
cursor does not build up lag.

## See and control your PC from your phone

The **Mirror** tab shows the PC screen live and turns the phone into an absolute mouse: you do not
move a relative cursor, you touch the exact spot. Since 1.19 the frames travel over one WebSocket
(`/api/mirror/ws`): the server pushes a binary JPEG/PNG only when the screen changes, so there is no
per-frame request or `304` round trip. On the same Wi-Fi, with Pillow installed, at 1280 px on a
1080p screen the usual result is about 20-30 frames per second (up to `stream_fps`, 30 by default),
limited by the GDI capture of the PC (about 27 ms per frame). A still screen costs no bandwidth: the
phone keeps the frame it already shows. If WebSockets cannot be used, the app falls back automatically
to the `/api/stream` loop, which since 1.28 has no fixed poll delay: it asks for the next frame as soon
as the previous one is painted. Add `?transport=http` to the URL to force it. Since 1.28 the phone
paints every frame on a `<canvas>` from `createImageBitmap` (JPEG decoding off the main thread), and
the adaptive controller runs every 3 s: below 18 painted fps it lowers the JPEG quality (floor 45),
then the frame width (×0.8, floor 640) and then the requested fps (20, floor 15); at 27 fps or more it
walks back up (quality to 80, width to the setting, fps to 30). The `fps` query parameter (1..60) is
the frame-rate ceiling of that connection, and the WebSocket drops frames when the socket is not
writable instead of queuing them, so a slow phone or tunnel stays current instead of drifting behind.
Frames are encoded straight from the BGRX buffer, and `BitBlt` captures the screen when no scaling is
needed (GDI today, ~26 ms at 1280 px); DXGI Desktop Duplication is future work, not implemented. With
**Image size → Auto** (the default) the phone asks for its own screen size, typically 960–1280 px
instead of a fixed 1920, which keeps the frame rate high; a fixed Small/Normal/Sharp width is available
in Settings.

**Mirror performance.** On Wi-Fi the Mirror tab paints about 23-28 fps, with a mean interval of
~40-47 ms between frames (784 px wide, JPEG q70, headless Chrome on this PC; a real phone with a GPU
goes the same or better). On a throttled link (4 Mbit/s down, 1 Mbit/s up, 80 ms round trip) the
adaptive controller settles around 2 fps at 640 px and q45, and the mean interval stays flat at
~0.4-0.6 s instead of growing: frames are dropped, never queued. Asking for `&fps=60` only raises the
ceiling; the real limit is the PC screen capture and the link. This is not a video mode: it is a
sequence of still frames, and every frame has to be decoded by the phone. If it still feels slow,
lower **Image quality** in Settings (`Low`), use the LAN when you can (Tailscale adds encryption
overhead; Cloudflare and ngrok add a hop) and remember that fullscreen shows a bigger image at the
same bandwidth. 60 fps is not a promise.

- **Short tap**: left click right at the tapped spot.
- **Double tap**: double click.
- **Long press and drag**: holds the button down and drags (move windows, select text or files).
- **Two fingers**: inspection zoom (from 1× to 4×); dragging with two fingers pans the zoomed view.
  Two fingers without pinching only moves the cursor, no click.
- **Fullscreen**: button in the Mirror top bar; in fullscreen only the image is visible, with **Exit
  fullscreen** and **?** buttons floating in the top-right corner.
- **Alt+Tab / Win+Tab**: round buttons in the bottom-left corner of the image, visible in fullscreen
  too; **Alt+Tab** switches to the previous window without leaving the Mirror, and **Win+Tab** opens
  Task View with all open windows.
- **Monitor chips**: when there is more than one monitor they appear at the top; the chosen one is
  remembered on the phone and, if you have not chosen yet, the primary monitor (the one with the
  taskbar) is used. With a single monitor they are hidden.
- **Floating keyboard** (**Keyboard** button, shared with the Remote tab): opens a text field that
  sends what you type to the PC character by character, plus quick-key buttons (Enter, Esc, Tab,
  Backspace, arrows and Delete). Tapping a text field on the PC opens it by itself with the text
  that is already there, or a grey hint when the field is empty (see
  [Typing from the phone](#typing-from-the-phone)). While the
  keyboard is open, Mirror taps and the touchpad are paused so no ghost clicks are generated.
- **fps indicator**: the bar shows painted frames per second and the current width; **Idle** means
  the screen has not changed and nothing is being sent. The adaptive controller watches that number
  and, when the phone or the link cannot keep up, lowers quality first, then the width and finally the
  requested fps, so the image softens instead of lagging; it climbs back when the link recovers.

**Fullscreen** fills the whole phone screen: the toolbar (monitors and fps), the tap hint and the
**How to use the mirror** details block are hidden, and so is the page chrome (header and tab bar), so
the image gets the whole display and keeps its aspect ratio with black bars where needed. Two round
buttons float in the top-right corner: **Exit fullscreen** and **?** (**How to use the mirror**),
and the **Alt+Tab** and **Win+Tab** buttons stay in the bottom-left corner. The
**?** opens a help popup with the same gestures: a tap is a left click, two quick taps a double click,
press-hold-drag moves or selects, pinch zooms up to 4× and two fingers without pinching only move the
cursor. Close the popup with **Close**, a tap on the dimmed backdrop or Escape. Exit fullscreen with
the round button; if the browser entered native fullscreen, Escape leaves it too, and switching tabs or
hiding the page also leaves it. Browsers without the Fullscreen API (iOS Safari) get the same full-bleed
layout and the same two buttons through a pseudo-fullscreen fallback.

The stream only runs while the Mirror tab is open and the page is visible: switching tabs or
minimizing the app closes the WebSocket (the fallback loop stops too), and no lag builds up because
only the newest frame is painted. With the HTTP fallback, when the screen does not change the phone
repeats its `ETag` and the server answers `304` with no body.

> [!WARNING]
> The Mirror tab and its keyboard give full control of the PC (mouse, keystrokes and text). Use it
> with a token and, outside your home, through a private tunnel; do not expose the port to the
> Internet.

### Typing from the phone

When you click a text field on the PC (a tap on the Mirror screen, a tap on the touchpad, or the
**Left** button on the Remote tab), the phone keyboard opens by itself. If the field already has text,
it opens with exactly that text and the insertion point where it is on the PC; if the field is empty
but shows a hint (a placeholder such as Chrome's "Search"), the phone shows that hint as a faint grey
placeholder: it is never treated as content, never sent back to the PC, and disappears the moment you
type. The **⌨ Keyboard** button reopens the keyboard with the same content at any time, for example
after you close it with Escape.

- **Editing replaces the value**: every change is sent as the whole field value plus the caret through
  UI Automation (`set_edit`), so editing the middle of `Hola que tal` into `Hola, que tal?` does not
  duplicate characters, and the PC caret stays where the phone has it. Backspace, Delete and Enter in
  that mode also resend the value so both sides stay equal.
- **Fallback**: if the field cannot be written directly (no `ValuePattern`, a read-only or unusual
  control, or the helper is unavailable), the phone selects all (`Ctrl+A`) and retypes the value, so
  the text still ends up matching; the toast **Exact editing is not available in this field** warns
  once.
- **Password fields**: detected and never read. The keyboard opens empty with a **Password field**
  hint and only sends keystrokes, so nothing that is on the PC is shown on the phone.
- **Switching windows**: the **Alt+Tab** and **Win+Tab** chips on the Remote tab (or the floating
  buttons on the Mirror) move the PC focus back to the previous window or open Task View with all open
  windows, so you can return to the app you were typing in without touching the PC.
- **Setting**: **Open the keyboard when I click a text field** in the **Keyboard** card of the
  Settings tab (on by default). Turned off, the keyboard only opens with the button; the button still
  shows the text that is in the PC field.
- **How it works**: Windows UI Automation through a small PowerShell helper that the server starts on
  demand (`focus_helper.ps1`). It reports the control type, whether the field is editable, whether it
  is a password field, up to 4000 characters of the text, the caret offset and the hint text
  separately from the value (password fields: no text and no hint). Nothing leaves the PC. If UI
  Automation is unavailable (no PowerShell, or blocked), the feature silently does nothing and the
  rest of Phonemote keeps working.
- **Config**: `"auto_keyboard": false` in `config.json` disables it completely.

### Smoothness tips

- **Install Pillow**: `py -3.12 -m pip install pillow`. With Pillow every frame is JPEG; without it the
  server uses its own PNG encoder, which is much slower and produces frames of several MB.
- **Decent Wi-Fi**: the Mirror tab moves about 90 KB per frame at 1280x720 with JPEG (hundreds of KB/s
  during active use); a still screen sends nothing, so an idle desktop costs no bandwidth. On 4G or
  weak Wi-Fi, lower the width.
- **Transport**: the WebSocket pushes frames at up to `stream_fps` frames per second (default 30) and
  drops a frame when the socket is busy, so latency does not grow; if WebSockets are not available, the
  HTTP fallback requests the next frame as soon as the previous one is painted (no fixed delay). Set
  `stream_producer` to `false` in `config.json` to capture on demand instead (simpler, slower).
- **Keep Image size on Auto** (the default) so each phone gets frames at its own screen size. The app
  adapts by itself every 3 s: JPEG quality down to 45, then width down to 640 px, then the requested
  fps down to 15; when the link recovers it climbs back to the settings (quality up to 80, width and
  fps to the base values). You can still change the base values in the Mirror controls of the
  **Settings** tab (see [Settings](#settings)) or in `config.json` (`stream_width`, `stream_quality`,
  `stream_fps`), and `&fps=N` (1..60) caps the frame rate of one connection.
- **Limits**: 3600 mirror frames/minute per IP (the WebSocket spends the same budget per connection),
  one monitor at a time, and the stream only runs with the tab open and the page visible. Past the
  limit the server answers 429.

## Settings

The **Settings** tab (gear icon, same bottom navigation) holds preferences for this phone only. They
are saved in this browser's `localStorage` (key `mando_settings`, with the defaults shown below), not
on the PC: they survive closing and reopening the tab or app, reloading and even restarting the server,
and they do not affect the PC or other phones. They are per browser and device, and clearing the site
data — or browsing in a private/incognito tab — loses them. Changes apply immediately, and the Mirror
changes restart the live stream.

| Group | Control | What it does |
|---|---|---|
| **Touchpad** | **Pointer speed** (0.5×-8.0×, default 2.0×) | How far the cursor moves for each pixel of finger movement. 1× follows the finger; higher values cover the whole screen with a shorter drag, up to 8× for reaching the far corners in one swipe. |
| | **Precision speed** (10-100 %, default 25 %) | Speed multiplier used while the 🎯 Precision chip on the Remote tab is on. Lower is slower and easier for fine placement. |
| | **Scroll speed** (Slow/Standard/Fast = 0.5×/1×/1.5× of the bar's own speed, default Standard) | Multiplies the scroll speed the bar requests from the server; the result is clamped to 1-10. Slow halves it and Fast makes it 1.5×, Standard leaves the bar's own speed unchanged. |
| **Mirror** | **Image quality** (Low/Medium/High = 50/70/85, default Medium) | JPEG quality of each stream frame. |
| | **Image size** (Auto (this phone)/Small/Normal/Sharp = Auto/720/1280/1920 px wide, default Auto) | Width of each frame. **Auto** matches this phone's screen (typically 960–1280 px), follows a rotation or a window resize and keeps the frame rate high. Higher fixed values look sharper but use more Wi-Fi and can lower the frame rate. Changing either Mirror value restarts the stream. |
| **Keyboard** | **Open the keyboard when I click a text field** (default on) | After a left click on a text field on the PC (Mirror tap, touchpad tap or the **Left** button), open the phone keyboard with the text already in that field; an empty field with hint text shows the hint in grey, never as content. Turned off, the keyboard only opens with the **⌨ Keyboard** button (same pre-fill). |
| **Feedback** | **Vibration** (default on) | A short buzz when you press the remote keys; turning it back on buzzes once to confirm. |
| | **Keep the screen on** (default on) | Screen Wake Lock while the Remote or Mirror tab is visible, so the phone does not sleep mid-use. Browsers that do not support it (iOS Safari) ignore it silently. |
| **Updates** | Phonemote version, **Check for updates**, result and **Download** | Shows `Phonemote v1.28 on YOUR-PC` from `/api/status`, whether a newer release exists with a Download link, and the time of the last check. Updates arrive by push (instant ntfy subscription, 15-minute feed fallback); the button forces a REST API check and opening Settings also refreshes it. The same result drives the **Update available** banner at the top of every tab, and the desktop window of the installed app shows it too (amber banner and a one-time corner toast). |
| **Connection** | Machine, version and access link | The PC name, the server version and the access link with the token masked as `?t=••••`. **Copy link** copies the full link with the token; **Forget token on this device** asks for confirmation, deletes the token from this browser and returns to the token screen. |
| **Reset** | **Reset settings to defaults** | Restores every value above, after the usual two-tap confirmation. |

While a newer release exists, a slim **Update available: vX.Y** banner appears under the header on
every tab. The × button hides it and remembers that version, so it only comes back for a newer one.

The touchpad controls answer the most common complaint: if the cursor is hard to control, lower
**Pointer speed** so it moves less for the same drag, or turn on 🎯 **Precision** for fine work and
adjust **Precision speed** until it feels right. If instead a normal swipe cannot cross the screen,
raise **Pointer speed** (up to 8.0×) or tap the destination on the cursor map.

## Configuration (`config.json`)

It is created on first run. Main fields:

| Field | Default | Purpose |
|---|---|---|
| `token` | random | API and UI authentication. |
| `host` | `0.0.0.0` | Interface to listen on (accepts connections from the network). |
| `port` | `8765` | TCP port. |
| `safe_mode` | `false` | `true` blocks shutdown/restart/sleep/sign out/lock (HTTP 403). |
| `shutdown_seconds` | `20` | Default countdown for shutdown/restart (1..300). |
| `requests_per_minute` | `600` | General `/api` requests per IP per minute. Pointer actions have their own quota (6000/min) and mirror frames another (`stream_requests_per_minute`). |
| `stream_width` | `1280` | Mirror frame width used when the client does not ask for one (320..1920). The phone normally sends its own width: **Auto** = its screen size. Optional: 1280 if missing. |
| `stream_quality` | `70` | Default Mirror JPEG quality (30..95). Optional: 70 if missing. |
| `stream_fps` | `30` | Target frames per second of the Mirror background producer. Optional: 30 if missing. |
| `stream_producer` | `true` | Capture frames in a background producer so `/api/stream` hands over the newest frame instead of waiting for a grab. `false` captures on demand (slower but simpler). Optional: true if missing. |
| `stream_requests_per_minute` | `3600` | Mirror frames per IP per minute (`/api/stream`). Optional: 3600 if missing. |
| `public_url` | empty | URL encoded in the QR code and the card link when you use a tunnel, e.g. `https://my-pc.tailnet.ts.net/?t=TOKEN`. Empty = `http://LAN_IP:PORT/?t=TOKEN`. |
| `away_mode` | `false` | Serve clients from outside the local network. While `false`, non-LAN clients get `403` before the token check (`GET /api/health` stays open); on the LAN nothing changes. Toggle it from the window or set it here. The `MANDO_AWAY_MODE` env var overrides it. |
| `away_url` | empty | Away link shown in the window and its QR code when the tunnel is not Tailscale (for example `https://xyz.trycloudflare.com/?t=TOKEN`). Empty = `http://<tailnet-ip>:PORT/?t=TOKEN` when Tailscale is installed, otherwise there is no away link. The `MANDO_AWAY_URL` env var overrides it. |
| `machine_name` | empty | Computer name shown in the phone UI and the desktop window. Empty = the Windows computer name. |
| `auto_keyboard` | `true` | After a left click on a text field, report the field text (and its hint, separately) so the phone keyboard opens with the real content. `false` disables it completely: the keyboard opens empty and only what you type is sent. Optional: `true` if missing. |
| `tray_icon` | `true` | Show an icon in the Windows system tray (notification area) with **Open Phonemote**, **Open in browser** and **Quit**. `false`, or the `--no-tray` flag, removes it; the window still works. Optional: `true` if missing. |
| `apps` | list | Apps that can be opened, with `id`, `name`, `path` and `args`. |
| `allowed_domains` | list | Domains that `open_url` may open; empty = any http/https. |
| `links` | `[]` | Extra profile links shown in the window footer next to **Settings** and **GitHub**, as a list of `{"label": "LinkedIn", "url": "https://..."}` entries. Only `http://` and `https://` URLs are kept; entries with an empty label or any other scheme are ignored. Optional: no extra links if missing. |
| `check_updates` | `true` | Check the latest GitHub release at startup and let the UI use `GET /api/update`. `false` disables the check. |
| `update_repo` | `MateoNova/Phonemote` | GitHub repository (`owner/name`) whose latest release is compared with the running version. |
| `notify_push` | `true` | Keep a long-lived ntfy subscription open so new releases show up in seconds. `false` disables push and leaves the feed fallback and the manual button. |
| `notify_server` | `https://ntfy.sh` | ntfy-compatible broker to subscribe to. Point it at your own instance to self-host. |
| `notify_topic` | `phonemote-releases` | Topic the release workflow publishes to. Must match the repository variable `NOTIFY_TOPIC` when self-hosting or forking. |

`config.example.json` is the safe template: every field, with a placeholder token and no real
secrets. Copy it to `config.json` or let the server create that file. `config.json` holds your token:
it is in `.gitignore` and must never be uploaded to a repository or sent through messaging apps.

Changing `token` invalidates the saved token on phones: open the `?t=...` link again. If you delete
`config.json`, a new token is generated.

## Security

> [!WARNING]
> The token gives full control of the PC: mouse, keyboard, screenshots and the live Mirror tab.
> Anyone with the token who can reach the port can control it. Treat the token like a master
> password; the QR code contains that token.

- **Token**: every API path except `GET /api/health` needs it; a missing or wrong token gets 401
  (compared in constant time). After 10 wrong tokens from one address within a minute the server
  answers 429 until the minute passes. If the link may have leaked, rotate it with
  `phonemote.exe --rotate-token` and restart (see [The window](#the-window)).
- **Hardened responses**: every response, including 304, carries a strict `Content-Security-Policy`
  (no inline script or style), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`,
  `Referrer-Policy: no-referrer`, `Permissions-Policy: camera=(), microphone=(), geolocation=()`
  and `Cross-Origin-Resource-Policy: same-origin`.
- **WebSocket origin**: the Mirror socket refuses a browser `Origin` that does not match the
  server's `Host` with `403`.
- **safe_mode**: set `"safe_mode": true` to keep the UI read-only plus media, with no access to
  shutdown, restart, sleep, sign out or lock.
- **Never expose port 8765 directly to the Internet.** At home use your private network; outside,
  a tunnel that adds TLS (Tailscale, Cloudflare Tunnel, ngrok). See
  [`docs/REMOTE-ACCESS.md`](docs/REMOTE-ACCESS.md) and the threat model in
  [`docs/SECURITY.md`](docs/SECURITY.md).
- **Firewall**: Windows asks the first time. Allow it only on **private** networks. If you denied the
  prompt, create the rule as administrator:
  `New-NetFirewallRule -DisplayName "Phonemote (8765)" -Direction Inbound -Protocol TCP -LocalPort 8765 -Action Allow -Profile Private`
- **Screen privacy**: the Mirror tab and `/api/screenshot` show the PC screen, so a capture can
  leave emails, passwords or messages in view. Avoid secrets on screen when using the Mirror tab
  near other people.
- **Releases**: binaries are not code-signed (SmartScreen may warn the first time); download from
  the [Releases](https://github.com/MateoNova/Phonemote/releases) page and compare the published
  SHA-256. Do not report vulnerabilities publicly: use the private advisory in
  [`SECURITY.md`](SECURITY.md).
- **Audit**: every action goes to `mando.log` (IP, action, result). It rotates at 1 MB.

## Automatic startup (optional)

A **user** scheduled task, no administrator required. It starts Phonemote at logon in the background
(no console and no window appear), 3 retries if the server crashes, and replaces a previous
installation.

```powershell
cd C:\Users\YOUR_USER\phonemote
powershell -ExecutionPolicy Bypass -File .\install-task.ps1
```

To remove it:

```powershell
powershell -ExecutionPolicy Bypass -File .\install-task.ps1 -Uninstall
```

To start it right away without signing out and back in:

```powershell
powershell -ExecutionPolicy Bypass -File .\install-task.ps1 -StartNow
```

Checks: `Get-ScheduledTask -TaskName Phonemote`; history in Event Viewer → Applications and Services
Logs → Microsoft → Windows → TaskScheduler. The server starts when the user logs on; if the PC
reboots and nobody logs in, it does not start. From source the task runs `start.bat` with `--no-pause`
in a hidden window; in the installed app the sign-in task starts Phonemote with `--background`, so the
window stays hidden. Open **Phonemote** from the Start menu whenever you need the window.

If you installed the app, closing its window keeps it running and the Start menu entry shows it again.
From source, double-click [`start.bat`](start.bat) and use the console QR code it prints; no browser
is opened.

## Troubleshooting

**Windows Firewall asks for permission and I denied it.** Allow it again in Windows Defender Firewall
→ Allow an app → Change settings → Python, or create the rule from the security section. Without the
rule the phone cannot connect even if the server says it is listening.

**Port 8765 is already in use.** Find the process using it and change the port:

```powershell
Get-NetTCPConnection -LocalPort 8765 -ErrorAction SilentlyContinue |
  Select-Object LocalAddress, LocalPort, State, OwningProcess
netstat -ano | findstr :8765
```

If another program owns it, edit `port` in `config.json` (for example `8766`) and restart the server.

**The PC IP changes.** The router assigns it by DHCP. Open the router and create a **DHCP reservation**
for the adapter's MAC:

```powershell
Get-NetAdapter | Where-Object Status -eq 'Up' | Select-Object Name, MacAddress, LinkSpeed
```

Alternative: a fixed IP outside the router's DHCP range. If the QR code no longer opens on the phone,
the link has an old IP: scan it again from the console or the PC card.

**The QR code does not render in the console.** Some terminals do not draw the ASCII QR code well. The
server warns and keeps going: open `http://127.0.0.1:8765/?t=TOKEN` in the PC browser and use the web
card, or fetch the SVG by hand with `http://127.0.0.1:8765/api/qr?t=TOKEN`.

**The QR card does not appear.** It is only shown if you open the UI from the PC itself (`localhost` or
`127.0.0.1`). If you enter through the LAN IP from another device, it does not show; use the manual
link.

**I use a tunnel and the QR code points at the local IP.** Set `public_url` in `config.json` to the
full public URL (including `?t=TOKEN`) and restart the server.

**I closed the window and the phone still works.** That is expected: closing the window (X) hides it
and Phonemote keeps running in the background with an icon in the system tray. Open **Phonemote** from
the Start menu, or **Open Phonemote** in the tray menu, to show the window again; **Quit** in that menu
stops it.

**I cannot find the tray icon.** Windows 11 hides new icons in the overflow area: click the `^`
chevron (**Show hidden icons**) on the taskbar, right-click the Phonemote icon, and pin it if you want
it always visible. If you started the app with `--no-tray` or `"tray_icon": false`, there is no icon
on purpose.

**"Failed to load Python DLL" when I open Phonemote.** This happens to the **portable** one-file build
when something deletes or locks files in the temporary folder it unpacks to
(`%TEMP%\_MEI…\python312.dll`): security software, a "cleaner", or running it right after an
uninstall. It is not a broken download. Fix it by using the **installer** `PhonemoteSetup-x.y.z.exe`
instead of the portable exe: it installs a normal program folder and never unpacks to `%TEMP%`. If it
still happens, uninstall, check that `%TEMP%\_MEI*` folders and `C:\Users\YOUR_USER\AppData\Local\Programs\Phonemote`
are gone, and allow Phonemote in your antivirus before installing again.

**The window does not come back.** If an old console instance (from source or started with
`--console`) is still running on port 8765, it has no window to show: stop that console and open
Phonemote again. Launching the app while it is running should re-open the existing window, not start
a second copy.

**I want the console back.** Start the installed app with `--console` (see [The window](#the-window)):
it prints the phone link and the ASCII QR code. From source the console is already the default.

**Did I start a second copy?** You should not: launching Phonemote again shows the existing window. If
two servers really run, they are probably on different ports; check
`Get-NetTCPConnection -LocalPort 8765` and stop the old one.

**The phone does not connect.**

1. Is it on the same Wi-Fi? Some routers isolate clients (AP isolation) and block PC↔phone traffic.
2. Try from the PC itself: `Invoke-RestMethod http://127.0.0.1:8765/api/health`.
3. Are you using the right IP? Check that it is not `127.0.0.1` or a VPN adapter.
4. Token? A 401 means a wrong token; scan the QR code again or copy the whole `?t=...` link.

**`py -3.12` is not found.** Install Python 3.12, or check `py -0p`. `start.bat` requires `py -3.12` on
purpose so the server always runs on the expected version.

**401 / 429.** 401 = invalid token (reopen the magic link). 429 = you hit the per-IP limit: 600 general
requests/minute, 6000 pointer actions or 3600 mirror frames (HTTP or WebSocket); wait a minute.

**The Mirror tab is choppy or slow to paint.** 1) Check that Pillow is installed:
`py -3.12 -c "import PIL; print(PIL.__version__)"`. Without Pillow frames are PNGs of several MB.
2) The adaptive controller lowers JPEG quality first, then the width and finally the requested fps, and
the server drops frames when the socket is busy, so a weak link gets a softer image but the latency
stays flat. 3) If it still feels slow, set **Image quality** to `Low` in Settings and prefer the LAN:
Tailscale adds encryption overhead and Cloudflare/ngrok add a hop. 4) Move closer to the router: the
Mirror tab moves more data than the Remote tab. Fullscreen shows a bigger image at the same bandwidth,
and the frame rate is not a promise of 60: the ceiling is the PC capture (~27 ms at 1280 px). If a
proxy blocks WebSockets, the app falls back to the `/api/stream` loop on its own (no fixed delay since
1.28); `?transport=http` forces it.

**The Mirror tab does not connect.** Check `Invoke-RestMethod http://127.0.0.1:8765/api/health` and
request a frame by hand: `http://127.0.0.1:8765/api/stream?t=TOKEN`. A 429 means you passed the 3600
frames/minute; a 400 means checking `monitor` or `format`. If the WebSocket is blocked, add
`?transport=http` to the URL to use the HTTP loop.

**The Remote touchpad is laggy, too fast, too slow, the cursor overshoots or cannot reach the far
corners.** It sends many small requests; check that you are not going through a slow tunnel (Tailscale
goes direct, Cloudflare/ngrok add a hop) and that the PC is not overloaded. For speed, lower or raise
**Pointer speed** (or use 🎯 **Precision**) in [Settings](#settings); if a normal swipe cannot reach
the corners, raise **Pointer speed** up to 8.0× or tap the destination on the cursor map; for precise
placement, use the Mirror tab.

**The server does not start.** Run `py -3.12 server.py` in a console to see the real error, and check
`mando.log`.

## API reference

Authentication: header `X-Token: TOKEN` or query `?t=TOKEN`. Without a valid token: `401`.
Errors: `400` bad request, `401` token, `403` safe mode, `429` rate limit, `500` internal error (never
a traceback to the client). Every error body is `{"ok": false, "error": "...", "code": <status>}`.
Every response is JSON (`{"ok": ...}`) except images: PNG screenshot, Mirror frame (JPEG or PNG) and
QR SVG. Parameter ranges, validation rules and exact response shapes are defined in
[`CONTRACT.md`](CONTRACT.md).

| Method and path | Description |
|---|---|
| `GET /api/health` | No token. `{"ok":true,"version":"1.28"}` to check the server is alive. |
| `GET /api/status` | Machine, network, windows, `monitors` (index, primary, position and size), `cursor` (current pointer position in virtual-desktop pixels; dry-run tracks it in memory), battery, `update_available` (true when the last check found a newer release), available actions and `version` (`1.28`). Cached for 2 s on the server; add `?fresh=1` to force a fresh snapshot (a successful action also invalidates it). `away` carries the away-mode state: `enabled`, the away link `url` (empty when no tailnet is detected and `away_url` is unset), `source` (`"config"`, `"tailscale"` or `"none"`) and the Tailscale details in `tailscale` when the CLI answered. The web UI polls it every 5 s while the page is visible and pauses while it is hidden. |
| `GET /api/stream` | One Mirror frame, the fallback when WebSockets cannot be used. Parameters: `monitor` (default 1; 400 if it does not exist), `width` (320..1920, default `stream_width` = 1280; never upscales), `quality` (30..95, default `stream_quality` = 70; JPEG only), `format` (`auto`\|`jpeg`\|`png`; `jpeg` returns 400 without Pillow) and `fps` (1..60, default `stream_fps` = 30: the ceiling this connection asks for). Returns `image/jpeg` or `image/png` with `Cache-Control: no-store` and the `X-Monitors`, `X-Frame` (`WxH`), `X-Capture-Time` (ms), `X-Frame-Bytes` (encoded frame size, used by the phone's adaptive controller) and `ETag` headers. A background producer (up to `stream_fps`, default 30) supplies the newest frame; sending the `ETag` back in `If-None-Match` answers `304` with no body while the screen has not changed. Its own limit: `stream_requests_per_minute` (3600/min). |
| `GET /api/mirror/ws` | WebSocket upgrade request (token in `?t=` or `X-Token`). Same `monitor`, `width`, `quality`, `format` and `fps` parameters as `/api/stream`. Pushes binary JPEG/PNG frames as soon as the screen changes, at up to `stream_fps` (default 30, or the connection's `fps`; about 20-30 fps measured at 1280x720 q70 on Wi-Fi); nothing is sent while the screen is still. When the socket is not writable the server skips that frame instead of queuing it, so a slow link keeps a flat latency. Answers ping frames and closes cleanly; the per-connection frame budget uses `stream_requests_per_minute`. 401 without a valid token, 400 without the WebSocket upgrade headers. This is what the web UI uses; `/api/stream` remains the fallback. |
| `GET /api/screenshot` | Screen as `image/png`. Parameters: `monitor` (1..n; omitted or `all` = full virtual desktop; 400 if it does not exist) and `width` (320..1600, default 1600; out-of-range values are clamped). `X-Monitors` header with the monitor count. The web UI does not use it. |
| `GET /api/qr` | Requires a token. Returns `image/svg+xml` with the access-link QR code: `public_url` if configured; otherwise `http://LAN_IP:PORT/?t=TOKEN`. Optional `url` parameter overrides the encoded link. |
| `GET /api/update` | Latest known release: `{"ok":true,"enabled":true,"current":"1.28","latest":"1.28.0","available":true,"url":"https://github.com/...","published_at":"...","checked_at":"...","source":"api","error":null}`. Requires a token. `source` is `"api"`, `"feed"` or `null` and says where the data came from. The button (`?force=1`) asks the GitHub API; without `force` the cached snapshot is returned (one hour; failures retried after five minutes) and the API falls back to the public release feed when unavailable. Push messages from the broker only trigger a cheap feed refresh. `enabled` is false when `check_updates` is off. |
| `GET /api/focus` | Requires a token. Returns `{"ok":true,"keyboard":{...}}` for the control that currently has the PC keyboard focus: `editable`, `password`, `control`, `text` (up to 4000 characters, `\r\n` line endings), `caret` (insertion offset from the start), `truncated`, `placeholder` (the hint text of an empty field, never mixed with `text`) and `can_set_value` (true when `set_edit` can write the whole value at once). Used by the phone keyboard to reopen with the text that is already on the PC; an empty field hint is shown in grey instead of pre-filling the field. `editable` is false when the focus is not a text field, when UI Automation is unavailable or when `auto_keyboard` is off; password fields report `password: true`, an empty `text` and no placeholder. |
| `POST /api/gui/show` | Brings the running window back to the screen; this is how the app re-opens itself when you launch it again. No token, but only accepted from this machine (403 from the network) and 409 when the instance runs in console mode and has no window. |
| `POST /api/action` | Body `{"action":"<name>", ...}`. Returns `{"ok":true,"message":"..."}`. Left clicks (`click`, `click_at`, `double_click` with the left button) also carry a `keyboard` object like the one from `GET /api/focus`, so the phone can open its keyboard with the text already in the field that was just clicked; right and middle clicks never include it. |

The UI files (HTML, CSS, JS, SVG, JSON, webmanifest) are gzip-compressed when the browser supports it
and sent with `Cache-Control: public, max-age=300` and an `ETag`: the first load is the slow one (~70 KB
gzipped instead of ~200 KB) and a returning phone revalidates with `304` while nothing changed.
Screenshots are cached for 1 second at most; stream frames are not cached (`no-store`). Neither
upscales the image: if you request more width than the monitor, you get the real size.

### `POST /api/action` actions

| `action` | Parameters | Effect |
|---|---|---|
| `shutdown` | `confirm:true`, `seconds` (1..300, default 20) | Shuts Windows down with a countdown. |
| `restart` | `confirm:true`, `seconds` (1..300) | Restarts Windows with a countdown. |
| `sleep` | `confirm:true` | Puts the machine to sleep. |
| `cancel_shutdown` | — | Cancels a pending shutdown/restart. |
| `lock` | — | Locks the session. |
| `sign_out` | `confirm:true` | Signs out of Windows. |
| `media` | `key`: `play_pause`, `next`, `previous`, `volume_up`, `volume_down`, `mute` | Media keys. |
| `open_url` | `url` http/https allowed by `allowed_domains` | Opens the URL in the browser. |
| `open_app` | `app`: `id` of an entry in `apps` in `config.json` | Launches the configured app. |
| `screenshot` | `monitor`, `width` | Base64 screenshot inside the JSON (`png_base64`, max 1600 px wide). |
| `move_mouse` | `dx`, `dy` (-3000..3000) | Moves the cursor relative to its position. |
| `scroll` | `dy` (-2000..2000) | Vertical wheel: `dy>0` up, `dy<0` down (1 unit = one notch). |
| `scroll_start` | `dy` (sign, non-zero), `speed` (1..10, default 5) | Starts a continuous 60 Hz wheel loop on the server: `dy>0` scrolls up, `dy<0` down; fractional wheel units give pixel-level scrolling. Cancels any running loop; it stops after 15 s or on `scroll_stop`. |
| `scroll_stop` | — | Stops the loop and returns `{"frames": N, "units": N, "duration_ms": N}` (stopping an idle loop is a no-op). |
| `click` | `button`: `left`, `right`, `middle` | Mouse click (press and release). |
| `double_click` | `button`: `left`, `right`, `middle` (default `left`) | Two clicks 50 ms apart (open files and folders). |
| `mouse_down` | `button`: `left`, `right`, `middle` | Presses the button and holds it (start of a drag). |
| `mouse_up` | `button`: `left`, `right`, `middle` | Releases the button (end of a drag). |
| `move_mouse_at` | `monitor` (1..n), `nx`, `ny` (0..1) | Moves the cursor to an absolute position on the monitor (used by the Mirror tab and the cursor map). |
| `click_at` | `monitor`, `nx`, `ny`, `button` (`left`, `right`, `middle`) | Moves and clicks at that absolute position. |
| `mouse_down_at` | `monitor`, `nx`, `ny`, `button` (`left`, `right`, `middle`) | Moves and presses at that position (start of a drag). |
| `mouse_up_at` | `monitor`, `nx`, `ny`, `button` (`left`, `right`, `middle`) | Moves and releases at that position (end of a drag). |
| `key` | `key`: `enter`, `tab`, `escape`, `backspace`, `delete`, `left`, `right`, `up`, `down`, `home`, `end`, `page_up`, `page_down`, `f1`..`f12`, `ctrl_a` | Presses a special key (Mirror keyboard); `ctrl_a` selects everything so the phone can replace the text of a field it cannot write directly. |
| `alt_tab` | — | Switches to the previous window (hold Alt, tap Tab, release Alt). The Remote tab shows an **Alt+Tab** chip next to Precision and the Mirror a floating button, also in fullscreen. |
| `win_tab` | — | Opens Windows Task View (hold the Windows key, tap Tab, release it): all open windows and virtual desktops. The Remote tab shows a **Win+Tab** chip next to Alt+Tab and the Mirror a second floating button, also in fullscreen. |
| `type_text` | `text` (max 500 characters) | Types the text. |
| `set_edit` | `text` (max 4000 characters), `caret` (0..4000) | Writes the whole value of the focused text field through UI Automation's `ValuePattern` and puts the PC caret at `caret`; this is what keeps phone and PC equal when you edit the middle of the text. Answers 409 `code` when the field cannot be written that way (the phone then falls back to `ctrl_a` + `type_text`) or when the helper is not running. |

To drag: `mouse_down`, several `move_mouse` calls and `mouse_up` with the same button; the Mirror tab
and the cursor map use the `_at` variants with `monitor`, `nx` and `ny`.

Per-IP limits: `requests_per_minute` (default 600) for general requests, 6000/min for pointer actions
(`move_mouse`, `scroll`, `scroll_start`, `scroll_stop`, `click`, `double_click`, `mouse_down`,
`mouse_up` and the `*_at` variants), which do not spend the general quota, and 3600/min for
`/api/stream` (per WebSocket connection on `/api/mirror/ws`). Past the limit the server answers 429.

Actions that shut down, restart, sleep, lock or sign out return `403` while `safe_mode` is active. With
`MANDO_DRY_RUN=1` nothing real is executed.

**Example:**

```powershell
$t = (Get-Content .\config.json -Raw | ConvertFrom-Json).token
Invoke-RestMethod "http://127.0.0.1:8765/api/status?t=$t" | Format-List
Invoke-RestMethod -Method Post "http://127.0.0.1:8765/api/action?t=$t" `
  -ContentType 'application/json' -Body '{"action":"media","key":"play_pause"}'
```

A Mirror frame (what the Mirror tab requests in a loop):

```powershell
Invoke-WebRequest "http://127.0.0.1:8765/api/stream?t=$t&width=1280&quality=70" -OutFile frame.jpg
```

A frame carries an `ETag` (a hash of the image). Repeat the request with that value in
`If-None-Match` and the answer is `304` with an empty body while the screen has not changed, which is
what makes a still screen free. `curl.exe` shows both directly:

```powershell
curl.exe -s -o frame.jpg -D - "http://127.0.0.1:8765/api/stream?t=$t&width=1280&quality=70"
curl.exe -s -o NUL -D - -H 'If-None-Match: "ETAG"' "http://127.0.0.1:8765/api/stream?t=$t"
```

An absolute click at 50% of monitor 1:

```powershell
Invoke-RestMethod -Method Post "http://127.0.0.1:8765/api/action?t=$t" `
  -ContentType 'application/json' -Body '{"action":"click_at","monitor":1,"nx":0.5,"ny":0.5,"button":"left"}'
```

The QR code as SVG, to open it in the browser:

```
http://127.0.0.1:8765/api/qr?t=TOKEN
```

## Project layout

```
phonemote/
  server.py            HTTP backend + API
  qr.py                QR generator (pure Python, no dependencies)
  updates.py           GitHub Releases update check + ntfy push notifications (stdlib urllib)
  gui.py               small desktop window with the phone link and QR code (stdlib tkinter)
  tray.py              system tray icon for the window (Win32, ctypes)
  config.example.json  template with every field (placeholder token, no real secrets)
  config.json          your settings and token (git-ignored, created on first run)
  static/              web UI (index.html, app.css, app.js, manifest, icon)
  tests/test_server.py tests
  start.bat            manual start with console (and the QR code)
  install-task.ps1     logon autostart via a user scheduled task
  build_windows.ps1    builds phonemote.exe and the installer locally
  installer.iss        Inno Setup script for the installer
  mando.log            audit log (created at startup)
  CONTRACT.md          API contract v1.28
  docs/REMOTE-ACCESS.md
  docs/REMOTE-POWER-ON.md
  docs/UPDATING.md
  docs/SIGNING.md
  assets/              logo and icon sources
  screenshots/         UI screenshots
```

## Documentation

| Document | Contents |
|---|---|
| [`CONTRACT.md`](CONTRACT.md) | Full API contract: endpoints, parameters, validation, response shapes and error codes. |
| [`docs/REMOTE-ACCESS.md`](docs/REMOTE-ACCESS.md) | Reaching the PC from outside your home: away mode, Tailscale, Cloudflare Tunnel, ngrok, firewall and security. |
| [`docs/REMOTE-POWER-ON.md`](docs/REMOTE-POWER-ON.md) | What is and isn't possible for turning the PC on remotely, and the alternatives (smart plug, Wake-on-LAN). |
| [`docs/UPDATING.md`](docs/UPDATING.md) | How the update check works, how to update each build, and what to do when a download fails. |
| [`docs/SIGNING.md`](docs/SIGNING.md) | Code-signing options and how to sign builds locally or in CI. |

## Contributing

Issues and pull requests are welcome. Keep the project dependency-free (Python standard library only;
Pillow stays optional) and run the test suite before sending a change:

```powershell
py -3.12 -m unittest discover -s tests
```

By sending a contribution you agree that it is published under the same license as the project.

## Support the project

Phonemote is free for personal use and is maintained in my spare time. If it saves you time, you can
support it with a donation — the donation links (Ko-fi / Buy Me a Coffee / GitHub Sponsors) are being
set up and will appear here. Until then, the best way to help is to **star the repository**, share it
with people who might find it useful, and report bugs or ideas in
[the issues](https://github.com/MateoNova/Phonemote/issues).

> Donations are always optional: they never buy a commercial license or any extra rights.

## More from me

- [LinkedIn](https://www.linkedin.com/in/jairmateonovadiaz/)
- [GitHub](https://github.com/MateoNova)
- Email: [jairmateonova@gmail.com](mailto:jairmateonova@gmail.com)

## License

[PolyForm Noncommercial 1.0.0](LICENSE) © 2026 MateoNova

Phonemote is **source-available, not open source**: you may use it for free for any **noncommercial**
purpose — personal use, hobby projects, study, research, and use by charities, educational
institutions, public research organizations, public safety or health organizations, environmental
protection organizations and government institutions — and you may study, modify and share it. **You
may not sell it, bundle it into a paid product, or use it for commercial purposes** without a separate
written license from me.

- Full terms: [`LICENSE`](LICENSE).
- Commercial use (inside a company, in a product, or as a paid service) requires a separate license:
  contact me.
- **No warranty, no liability:** the software is provided **"as is"**, without warranty or condition of
  any kind, and — as far as the law allows — the author is not liable for any damage arising from its
  use: data loss, hardware damage, lost work, missed reminders, and so on. Any software that can shut
  down a PC or control its mouse and keyboard carries risk: use it at your own risk and keep backups.
- **History:** earlier releases were published under the MIT license. The MIT terms keep applying to
  copies of those releases; this noncommercial license applies to the current and future versions.
- Phonemote is a personal project for your own machines. Use it only on hardware you own or are
  allowed to control, and keep the token private.
