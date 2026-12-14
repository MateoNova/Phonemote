# Security

Phonemote is a remote control for a whole computer: whoever holds the token can
move the mouse, type, open pages, see the screen and — unless `safe_mode` is on
— power the PC off. This document is the threat model behind the design, the
protections that ship in the app, and the risks that remain so you can decide
how much exposure you want.

## What is protected

| Asset | Why it matters |
| --- | --- |
| The **access token** | It *is* the password for the PC. Anyone with the phone link can control the machine. |
| The **connection** | Frames, keystrokes and clipboard-free text cross the network; on a shared network they can be observed. |
| The **browser page** | It runs with the app's permissions, so injected script would inherit full control. |
| The **update channel** | A hijacked release could ship a malicious build. |
| **Local text fields** | The mirror keyboard reads them to sync the phone, and must never leak passwords. |

Phonemote runs with the privileges of the logged-in Windows user and needs no
administrator rights. A local process that can read `config.json` already has
more power than Phonemote, so the design does not try to defend against it.

## Threats and what the app does about them

### Network attacker (home Wi-Fi, café Wi-Fi, tunnel address)

* **Token guessing / brute force.** The token is `secrets.token_urlsafe(24)`:
  32 characters, 192 bits of entropy, compared with `hmac.compare_digest`.
  Guess-in-the-dark is not feasible, so the realistic risk is a token that
  leaked (screenshot, chat, URL pasted somewhere) — rotate it with
  `phonemote.exe --rotate-token` and restart the app.
* **Login spam / scanning.** After 10 wrong tokens from one address within a
  minute the server answers `429 too many wrong tokens, wait a minute` until
  the window passes; a valid request clears the counter. Requests are limited
  per minute too (`requests_per_minute`, `stream_requests_per_minute`).
* **Eavesdropping / tampering.** The built-in server speaks plain HTTP, so on
  an untrusted network the token and keystrokes can be observed by anyone who
  can sniff traffic. Use it only on a trusted network, and for access from
  outside the home use a tunnel that adds TLS (`tailscale serve`,
  `cloudflared`) — then even the token never travels in clear text.
* **Bypassing the token.** Every `/api/*` path except `/api/health` requires
  the token; `/api/gui/show` (bring the window back) accepts loopback only.
  Static files are public by design (the login screen comes from them) and
  contain no secrets.

### Malicious web page in the victim's browser (CSRF, clickjacking, DNS rebinding)

* **Clickjacking.** Every response sends `X-Frame-Options: DENY` and
  `Content-Security-Policy: frame-ancestors 'none'`, so the UI cannot be
  embedded in an attacker's page and clicked through.
* **Script injection.** Every response sends a strict CSP with
  `default-src 'self'`, no `unsafe-inline` and no `unsafe-eval`, so an injected
  string cannot become executable code; the UI never builds HTML from data.
* **Cross-site WebSocket hijacking.** WebSockets send `Origin`; the mirror
  socket refuses an `Origin` whose host does not match the `Host` header with
  `403` (scripted clients such as `ws_bench.py` may omit `Origin`).
* **Fake requests from other sites (CSRF).** A page cannot read the app's
  responses because it is a different origin, and the token lives in that
  origin's `localStorage`, so a cross-site `POST` would be answered `401`.
* **DNS rebinding.** An attacker domain can resolve to the LAN address, making
  the browser believe the app is same-origin; the token is still required, and
  repeated failures hit the `429` throttle. Treat the token as mandatory and
  avoid opening unknown links while a remote session is active.

### Data read by the mirror keyboard

* The keyboard sync uses Windows UI Automation to read the focused text field so
  the phone can start from the same text. `focus_helper.ps1` never returns the
  text of a field flagged as a password (`IsPassword`); the server only sends
  the field's text, never clipboard content, and passwords are typed as
  keystrokes without ever being read back. Other apps' sensitive values (credit
  card forms, for example) are not flagged by Windows as passwords — when in
  doubt, type them with the keyboard closed or send them as keystrokes.
* `mando.log` records the action name, the client IP and an OK/ERROR status with
  a short detail; it never records the text that was typed (`type_text` stores
  only the length). The log rotates at 1 MB.

### Update channel

* The app checks the GitHub releases API (HTTPS) for a newer version; the ntfy
  topic is only a fast hint and the GitHub feed is authoritative. The release
  notes link is checked against the repository, so the banner cannot be used to
  send users to an arbitrary page.
* Binaries are not code-signed, so Windows SmartScreen may warn the first time.
  Compare the SHA-256 published with each release and prefer the official
  repository. See `docs/UPDATING.md`.
* Automatic updates are not implemented: a new version never installs itself,
  so a compromised GitHub account cannot silently replace the running app.

### Local / supply chain

* Nothing is fetched at startup except the update check; the UI has no third
  party scripts, fonts or analytics.
* Python dependencies: only the standard library in the exe (Pillow is used from
  source when installed, for faster JPEG). The installer and the exe are built
  by GitHub Actions from the tagged commit; the workflow only uses
  `pyinstaller` and `actions/*` pinned by the release process.
* The installer runs per-user (no admin), installs under
  `%LOCALAPPDATA%\Programs\Phonemote` and keeps `config.json` across updates.

### Away mode

* **Default OFF.** `away_mode` (config, default `false`) is an explicit opt-in gate: while it is
  off, every client whose address is not loopback or a private LAN address is refused with
  `403` before the token is checked. Only `GET /api/health` stays reachable. A forwarded port or
  a tunnel left running by mistake therefore exposes an endpoint that answers `403`.
* **Not extra authentication.** Turning it on does not add a password or encrypt anything: it only
  stops refusing clients from outside the LAN. The token remains the only secret, the tunnel still
  provides the transport encryption, and `safe_mode` matters even more away from home because the
  token grants full PC control.
* **Prefer a tunnel, not a forwarded port.** Tailscale (WireGuard) or `cloudflared`/`tailscale
  serve` (TLS) keep the token out of clear text on the way. A raw port on the router is HTTP: anyone
  on the path can read the token.
* **The away link is shown and printed as a QR code** in the window: it contains the token, so it is
  a shoulder-surfing target. Do not leave the window open in public, screenshot the away link or send
  it through chat; rotate the token (`--rotate-token`) if it may have leaked.
* **`away_url` / `MANDO_AWAY_URL`.** Set the link explicitly when your tunnel is not Tailscale
  (Cloudflare quick tunnel, ngrok, your own domain). The env var overrides the config for one run, so
  a temporary URL does not have to be written to disk.
* **Blast radius.** Away mode only decides *who is served*; once served, the app is the same remote
  control of the whole machine. Turn it off when you are back, keep the app updated (the feed/ntfy
  check keeps it current) and review the token hygiene above.

## Hardening checklist

1. Treat the phone link as a password: don't screenshot it, don't share it.
2. If a link may have leaked, run `phonemote.exe --rotate-token` and restart.
3. Keep the app updated; the window and the phone show a banner when a new
   version is out — check the release page and the SHA-256.
4. Turn on `safe_mode` (`"safe_mode": true`) if you never need shutdown or sleep
   from the phone.
5. Away from home, reach the PC through a TLS tunnel (Tailscale, Cloudflare
   Tunnel), never by opening a port on the router — and turn **away mode** on
   only while you need it.
6. Use a separate Wi-Fi network / guest network where possible.
7. Restrict where `open_url` may go with `allowed_domains`.
8. Quit Phonemote from the tray when you don't need it.

## Reporting a vulnerability

Please do not open a public issue for a security problem. Use the repository's
**Security → Report a vulnerability** page (GitHub Security Advisories) or the
private contact listed in `SECURITY.md`. We aim to answer within a few days,
and we will credit reporters unless they prefer otherwise. Only the latest
release line is supported.

## Known residual risks

* Plain HTTP on the LAN is readable by a network attacker (see above).
* The token appears in the URL, so it can end up in browser history and in
  screenshots; rotate if that is a concern.
* Unsigned binaries mean SmartScreen can warn on first run and an attacker who
  can replace the download can serve a look-alike; verify hashes.
* Windows codesigning/submission is not in place (no certificate).
* A program already running as the same Windows user can read the token file;
  Phonemote cannot defend against that.
* Screenshots and the mirrored desktop show whatever is on screen — avoid
  mirroring private windows on a shared screen.
