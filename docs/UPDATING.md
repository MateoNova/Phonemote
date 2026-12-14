# Updating Phonemote

Phonemote learns about new releases in seconds through a push notification from a public
[ntfy](https://ntfy.sh) topic, with the public GitHub release feed as a fallback. This page explains
the whole chain (config → release workflow → broker → your PC → banner), how to update each build, and
what to do when something goes wrong.

## How updates work

### The chain, end to end

1. **Configuration** (`config.json`): `check_updates: true` (the default) turns updates on,
   `notify_push: true` (the default) keeps one long-lived subscription to the notification broker,
   `notify_server` is the broker (`https://ntfy.sh` by default), `notify_topic` is the topic
   (`phonemote-releases` by default) and `update_repo` is the GitHub repository whose releases are
   followed (`MateoNova/Phonemote` by default).
2. **Publishing**: the release workflow (`.github/workflows/release.yml`) runs on every `v*` tag,
   publishes the GitHub release, and then posts one short message to the topic: the version tag, for
   example `v1.17`. Two repository variables control that step: `NOTIFY_TOPIC` (topic name, default
   `phonemote-releases`) and `NOTIFY_PUSH` (set it to `false` to skip the publish step entirely).
3. **Subscription**: every running install keeps exactly one long-lived HTTPS subscription open to
   `https://ntfy.sh/phonemote-releases/sse`. A console run (from source or started with `--console`)
   prints `Update alerts: subscribed to ...` when it starts. If the connection drops, the app
   reconnects forever with a backoff capped at 5 minutes; it does not poll.
4. **On a message**: the tag in the push is only a hint. The server re-reads the public release feed
   `https://github.com/MateoNova/Phonemote/releases.atom` (feeds have no API rate limit), confirms the
   tag, updates `update_available` and the web app shows the banner within seconds.
5. **Fallback**: if the broker cannot be reached (blocked network, broker down), the feed is read at
   most every **15 minutes**, so the banner still appears without the push.
6. **Manual check**: **Check for updates** in Settings asks the GitHub REST API (with the usual cache
   and fallback to the feed). Opening Settings refreshes the card the same way.

### What is sent, and what is not

Only two kinds of traffic leave the PC:

- The subscription to the notification broker (a plain HTTPS request that reveals your IP to the
  broker, exactly like opening its web page).
- The unauthenticated GitHub API/feed requests (GitHub sees the request from your IP, like any web
  page visit).

No token, machine name, user name, app list or usage data is ever sent. The snapshot (latest version,
release URL, date) lives in memory and disappears when the server stops; nothing is written to disk.

## What you see

- **Banner**: a slim **Update available: vX.Y** strip under the header on every tab, with a
  **Download** link and a × button. Dismissing it stores that version in `localStorage`
  (`mando_update_dismissed`); the same version will not appear again, but a newer one will.
- **Settings > Updates**: `Phonemote v1.17 on YOUR-PC`, a **Check for updates** button with a
  **Checking…** state, and the result:
  - `You're up to date (v1.17).`
  - `Update available: v1.17.0` with **Download** and "Download and replace your copy to update."
  - `Could not check for updates right now.` (the button becomes **Try again**)
  - `Update checks are turned off on the PC.` when `check_updates` is false
  - `Last checked 21:04` when the server has checked at least once.
- **Console**: a console run (from source or started with `--console`) prints, at startup,
  `Update available: vX.Y (you have v1.17) -> <release url>` when a newer release is known, and the
  subscription line mentioned above. The desktop window shows its own alert (see below).
- **Desktop window**: when a newer release is known, an amber banner **Phonemote vX.Y.Z is available -
  click to update** appears at the top of the window, and a **Check for updates** link at the bottom
  checks manually and shows `You're up to date (vX.Y.Z)`. A release detected while the app runs also
  pops a one-time toast in the bottom-right corner of the screen; it closes by itself after 25 seconds. Clicking the banner or the toast opens
  the release page in the browser; updating is still a manual download from there.

A 401, a 404 (older server) or being offline makes the app stay quiet and never breaks the page.

## Updating

### From source

1. Download the new version (the release source zip) or run `git pull`.
2. Stop the server (`Ctrl+C` in its console, or the scheduled task if you use autostart).
3. Start it again: `py -3.12 server.py` or `start.bat`.
4. Check `http://127.0.0.1:8765/api/health`: the `version` field shows the new number.

Your `config.json`, token and `mando.log` are not part of any update and stay as they are.

### Portable build (`phonemote.exe`)

1. Download `phonemote.exe` from the release page (the **Download** link goes there).
2. Quit Phonemote with **Quit Phonemote** in its window (closing the window only hides it).
3. Replace the old `phonemote.exe` with the new one; keep your `config.json` next to it.
4. Start it again. The window title shows the new `Phonemote vX.Y` (a `--console` run prints it).

If autostart points to the exe, the scheduled task keeps working as long as the file keeps the same
path. If you move it, re-run `install-task.ps1` from the new folder.

### Installer (`PhonemoteSetup-x.y.z.exe`)

1. Download the setup from the release page.
2. Quit Phonemote with **Quit Phonemote** in its window (closing the window only hides it).
3. Run the setup and follow the wizard: it installs over the previous version and keeps your
   configuration and token.
4. Open Phonemote from the Start menu.

Releases are unsigned, so Windows SmartScreen may show **Windows protected your PC** the first time:
choose **More info > Run anyway**. That is expected until the project has a code-signing certificate.

### Scheduled task / autostart

`install-task.ps1` registers `start.bat` for your user. Updates do not need to be re-installed with
the task unless the install path changed: the task runs whatever is at that path, so replacing the
files is enough. After a large version jump, run the task once manually to confirm it starts.

## Recent versions

A short in-repo summary of what changed. The GitHub release notes carry the full detail for every
version.

- **1.28**: mirror performance: the phone paints on a `<canvas>` with `createImageBitmap` (JPEG decode
  off the main thread), the HTTP fallback no longer waits a fixed 120 ms between frames (it asks for the
  next one as soon as the previous is painted), and the adaptive controller now also lowers the frame
  width (down to 640 px) and the requested fps (down to 15) before settling, climbing back when the
  link recovers. The WebSocket skips frames while the socket is busy instead of queuing them, so mobile
  data or Tailscale keep a flat latency instead of drifting behind. `/api/stream` and
  `/api/mirror/ws` accept a `fps` ceiling (1..60) and `/api/stream` adds `X-Frame-Bytes`. The desktop
  window footer now has **Settings**, **Web UI**, **Help** and **GitHub** links, extra profile links
  come from the new `links` list in `config.json`, and the web UI accepts `&tab=` (`power`, `screen`,
  `mirror`, `apps`, `settings`) to open a tab directly. Same exe and installer: just update.
- **1.27**: **away mode**: a new card in the desktop window with an on/off switch, the away link, a
  **Copy away link** button and its own QR code. While `away_mode` is off (the default), clients from
  outside the local network are refused with `403` before the token check — only `GET /api/health`
  stays open — so a forgotten tunnel exposes nothing; the LAN link does not change. When it is on, the
  away link comes from `away_url` or, with Tailscale installed, from the tailnet IP
  (`http://100.x.y.z:8765/?t=TOKEN`, WireGuard-encrypted, no router ports); `/api/status` reports the
  state in the new `away` field and `MANDO_AWAY_MODE`/`MANDO_AWAY_URL` override it for one run. Same
  exe and installer: after updating, open the window and turn away mode on when you leave.
- **1.26**: security hardening: every response now carries a strict CSP (no inline script or
  style), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
  `Permissions-Policy` and `Cross-Origin-Resource-Policy: same-origin`; the Mirror WebSocket refuses
  a cross-origin `Origin` with `403`; after 10 wrong tokens from one address within a minute the
  server answers `429` until the window passes; and `phonemote.exe --rotate-token` writes a fresh
  token to `config.json` (restart to apply; the new link shows in a message box). The threat model
  ships as [`SECURITY.md`](../SECURITY.md) and [`docs/SECURITY.md`](SECURITY.md). No API changes.
- **1.25**: **Win+Tab** from the phone: a chip next to Alt+Tab on the Remote tab and a second floating
  button in the bottom-left corner of the Mirror (also in fullscreen) open the Windows Task View, with
  all open windows and virtual desktops. Alt+Tab keeps switching straight to the previous window. The
  API gains the `win_tab` action.
- **1.24**: Alt+Tab from the phone: an **Alt+Tab** chip on the Remote tab next to Precision and a
  floating button in the bottom-left corner of the Mirror (also in fullscreen) switch to the previous
  window. Mirror **Image size → Auto (this phone)** is the new default: frames use the phone's own
  screen size (typically 960–1280 px) instead of a fixed 1920, so the frame rate stays high, and a
  rotation or resize updates the width by itself; higher fixed sizes look sharper but use more Wi-Fi.
  Frames are encoded straight from the BGRX buffer and `BitBlt` is used when no scaling is needed.
  The API gains the `alt_tab` action.
- **1.23**: Mirror fullscreen is now full-bleed: the toolbar, tap hint and help block are hidden, the
  image fills the phone screen with black bars where the aspect ratio does not match, and two round
  buttons float in the top-right corner (exit fullscreen and **?** help). The help popup lists the
  gestures and closes with Close, the backdrop or Escape; browsers without the Fullscreen API
  (iOS Safari) get the same layout through a pseudo-fullscreen fallback. No API changes.
- **1.22**: the installer now installs a normal program folder (the portable `phonemote.exe` is
  still a single file). The one-file build unpacked Python and Tk into `%TEMP%\_MEI…` on every
  launch, and on some machines security software removed or locked files there, which made the app
  fail with **Failed to load Python DLL**: reinstalling did not help because the problem was the
  temporary folder, not the installation. The folder build starts faster, never unpacks to `%TEMP%`,
  and cannot be hit by that failure. If your antivirus quarantined an old setup as a false positive
  (`Trojan:Win32/Bearfoos.A!ml` was reported for 1.13/1.15 setups), allow it or add an exclusion
  before installing. No API changes.
- **1.21**: the phone keyboard shows the field's existing text and, when the field is empty, a
  grey hint instead of inventing a value; `set_edit` replaces the whole field value and puts the
  caret where you type (so "Hola que tal" → "Hola, que tal?" no longer leaves stray characters),
  with `Ctrl+A` + retyping as the fallback and "Edit value" reported in `/api/focus` through
  `can_set_value` and `placeholder`. Closing the desktop window now leaves the app in the system
  tray, with Open Phonemote / Open in browser / Quit from the icon menu (`--no-tray` or
  `"tray_icon": false` turns it off). New actions/fields only; existing clients keep working.
- **1.20**: the installer no longer restarts the app by itself after replacing the files
  (`RestartApplications=no`): the window you get is always a fresh process, so an upgrade cannot
  leave a half-started instance behind. No API changes.
- **1.19**: the Mirror tab streams over one WebSocket (`/api/mirror/ws`) and falls back to the HTTP
  `/api/stream` loop on its own when WebSockets are unavailable, so it is smoother and a still screen
  costs nothing; `/api/status` is cached for 2 s (`?fresh=1` forces a snapshot) and the UI stops
  polling while the tab is hidden; the UI files are gzip-compressed with `ETag`/`304` and cached for
  5 minutes; the frame quality adapts to the connection by itself. Capture is still GDI; DXGI Desktop
  Duplication is a possible future optimisation.
- **1.18**: mirror frames are grabbed by a background producer (smoother, still screens free,
  `ETag`/`304` on `/api/stream`); the desktop window announces new releases with a banner and a
  desktop notification, plus a Check for updates link.

## If the banner says an update exists but Download fails

- **No Internet or GitHub blocked**: check the browser can open
  `https://github.com/MateoNova/Phonemote/releases`; company networks and some countries block GitHub.
  Try another network or download the source zip from the same page on a phone and transfer it.
- **GitHub API rate limit**: only the manual check uses the REST API, which allows 60 requests per
  hour per IP. A shared or tunneled IP can hit it; the app then shows `Could not check for updates
  right now.` while the push and the feed fallback keep working. Open the release page manually if you
  need the download.
- **Link opens but the file 404s**: the release may be a draft or have been deleted. Go to the
  Releases page, check the tags, and prefer the newest non-draft release; the source zip is always
  available there.
- **Download starts but Windows blocks it**: SmartScreen on an unsigned build. Use **More info > Run
  anyway** only if the file comes from `github.com/MateoNova/Phonemote/releases`.
- **The banner shows a version you already have**: reload the page; the app compares the running
  version with the latest release and hides stale banners.

## Disable updates, change the broker or follow a fork

- **Disable only the push subscription**: set `"notify_push": false`. The app no longer subscribes to
  the broker; the feed fallback (every 15 minutes) and the manual button keep working.
- **Disable updates completely**: set `"check_updates": false` and restart. No subscription, no feed
  reads, `/api/update` returns `enabled: false`, and Settings shows
  `Update checks are turned off on the PC.`
- **Self-host ntfy**: run [ntfy](https://docs.ntfy.sh/) yourself and set `"notify_server"` to its base
  URL (for example `https://ntfy.example.com`) and `"notify_topic"` to your topic. The broker must
  serve the JSON stream at `<server>/<topic>/sse` and publish messages as
  `{"event": "message", "message": "vX.Y"}`. If you publish your own releases, set the same topic in
  the `NOTIFY_TOPIC` repository variable.
- **Follow a fork**: set `"update_repo": "your-name/your-repo"`. The repository must be public and
  publish GitHub Releases with numeric tags like `v1.17.0`.
- **Offline mirror or tests**: `MANDO_UPDATE_URL` overrides the REST API URL and
  `MANDO_UPDATE_FEED_URL` overrides the release feed URL for that run. The feed must return Atom XML
  with versioned entry titles. These are meant for testing, not for normal use.

## What happens without a connection

- **Offline / GitHub blocked**: the push cannot connect, the feed read fails and the app keeps the
  last known snapshot (or none). Nothing breaks and no data is lost; the banner appears once a check
  succeeds again. The manual button shows `Could not check for updates right now.`
- **Broker blocked but GitHub reachable**: the push subscription keeps failing (retrying with
  backoff), and the feed fallback covers you within 15 minutes.
- **PC asleep or server stopped**: no subscription is open and no feed is read; the app catches up
  at the next start.

## Forcing a check

- **From the phone**: open **Settings > Updates** and tap **Check for updates**. That calls
  `GET /api/update?t=TOKEN&force=1`, which skips the one-hour cache and asks the GitHub REST API.
- **From a terminal**: `curl "http://127.0.0.1:8765/api/update?t=TOKEN&force=1"` (replace `TOKEN`
  with the value from `config.json`).
- **Without waiting for a release**: the push is only a hint; the authoritative data comes from the
  GitHub release feed/API, so a manual check always reflects the latest published release.

## Security notes

- Only use builds from `github.com/MateoNova/Phonemote/releases`. The update check follows the
  repository in `update_repo`; if you changed it, make sure you trust that repository.
- The check does not download or run anything automatically: it only reports and links. You decide
  when to download and replace the files.
- The token never leaves the PC for updates: the app fetches `/api/update` from your own server, and
  the GitHub requests are unauthenticated.
- The ntfy topic is public: anyone who knows its name can subscribe or publish to it. Messages carry
  only a version tag, so do not put secrets there. A forged message cannot fake an update: the app
  re-reads the official GitHub feed before showing anything.
- Keep `config.json` out of repositories and chats; it contains the token that controls the PC.
