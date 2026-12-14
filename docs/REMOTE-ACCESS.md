# Remote access to Phonemote from outside your home

The server listens on port 8765 of the PC. At home the local IP is enough; outside your home you have
to "reach" that IP somehow. These are the options, ordered from best to worst for this case, with
exact steps on Windows and their risks. Updating Phonemote does not change any of this: the update
check only contacts GitHub, and the access methods below keep working after an update.

> Phonemote has no HTTPS of its own: traffic goes over HTTP with the token in the URL or in the `X-Token`
> header. That is why, outside the LAN, you should use an encrypted tunnel or a VPN. Never expose the
> port directly.

Phonemote **v1.27** adds **away mode**: unless you turn it on, every client from outside the local
network is refused with `403` before the token check (only `GET /api/health` stays open). A tunnel
alone is therefore not enough: turn away mode on when you leave home and off when you are back. See
[Away mode: the switch for outside clients](#away-mode-the-switch-for-outside-clients).

## Quick comparison

| Option | Cost | Admin rights? | Encryption | Stable URL | Risk |
|---|---|---|---|---|---|
| LAN only (home) | 0 | No | No (HTTP on your Wi-Fi) | Fixed local IP via DHCP reservation | Low |
| **Tailscale** (recommended) | 0 (personal plan) | Yes, to install the service | Yes (WireGuard) | Yes, `100.x.y.z` | Low |
| Cloudflare Tunnel (quick) | 0 | No | Yes (HTTPS) | No, changes on restart | Medium |
| Cloudflare Tunnel + domain + Access | Domain (~$10/year) | No | Yes | Yes | Low-medium |
| ngrok | 0 with limits | No | Yes (HTTPS) | No, changes on restart | Medium |
| Open a port on the router | 0 | Yes (router) | No | Yes with dynamic DNS | High |

For everyday use at home you need none of this: `http://192.168.1.100:8765/?t=TOKEN`. For outside your
home, install Tailscale on the PC and on the phone and turn away mode on; the window then shows the
away link and its QR code.

## Away mode: the switch for outside clients

The same phone page and the same token work from anywhere, but the server only serves clients outside
the local network when away mode is on (`away_mode` in `config.json`, default `false`).

- **Off (default)**: loopback and private LAN addresses work as always; any other client — a forwarded
  port, a tunnel, even a Tailscale `100.64/10` address — gets HTTP `403` **before** the token is
  checked, and only `GET /api/health` stays reachable. A forgotten tunnel exposes nothing useful.
- **On**: LAN clients keep working and the server publishes an **away link**: `away_url` from the
  config when set; otherwise `http://<tailnet-ip>:8765/?t=TOKEN` when the Tailscale CLI is installed
  (the traffic then travels inside WireGuard); otherwise there is none.
- **Where to see it**: the **AWAY MODE** card in the desktop window shows the state line, the away
  link, **Copy away link**, a QR code and a **Turn away mode on/off** button that saves the change to
  `config.json` immediately. From source, set `"away_mode": true` by hand and restart, or run with
  `MANDO_AWAY_MODE=1` (`MANDO_AWAY_URL=...` overrides the link for that run).
- **`public_url` vs `away_url`**: `public_url` is encoded in the main phone link and its QR card on the
  LAN; `away_url` is the away link. With Tailscale you normally need neither, because the tailnet IP is
  detected automatically; setting `away_url` keeps the link stable if that IP ever changes.
- **A gate, not extra authentication**: the token is still the only secret, the tunnel still provides
  the encryption, and the LAN link does not change. The away link is just another URL for the same
  server.

## The Mirror tab over a tunnel

The **Mirror** tab (live PC screen) works over the same tunnel as the rest of the app: same URL and
same token, nothing else to open. But it moves much more bandwidth than the Remote tab: each frame is
about **90 KB at 1280x720 with JPEG** (Pillow installed) and, at 20-30 fps, active use is around
2 MB/s; with a lower width it drops to hundreds of KB/s. The quality adapts to the connection on its
own. Because of that:

- On **4G or weak Wi-Fi**, lower the width and quality: the `width`/`quality` parameters of
  `/api/mirror/ws` (the HTTP fallback `/api/stream` takes the same ones; the web UI adapts them on its
  own anyway) or the default values `stream_width`/`stream_quality` in `config.json`. For example,
  `stream_width: 960` and `stream_quality: 60` save a lot.
- **Without Pillow** the Mirror tab is much worse over a tunnel: frames are PNGs of several MB. If you
  are going to use the Mirror tab outside your home, install Pillow on the PC.
- The 3600 mirror frames/minute are per IP (each WebSocket connection spends the same budget; `stream_requests_per_minute` in `config.json`). With
  Tailscale each device keeps its own IP; with Cloudflare or ngrok the server sees every request from
  the tunnel IP, so the limit is shared, just like the rest.
- The token warning still applies: the tunnel encrypts the transport, it does not replace the token.
  Do not publish the URL or the QR code.

## The Remote touchpad

The **Remote** tab works over the same tunnel unchanged. It is a laptop-style touchpad: the pad sends
small relative `move_mouse` requests, at most one batch per animation frame, so it costs a few KB/s in
normal use, far less than the Mirror tab.

- **Gestures**: drag a finger to move the cursor (default 2.0× the finger movement, up to 8.0× in
  Settings), tap to left click, press and hold and then drag to drag and drop (it sends
  `mouse_down`/`mouse_up` around the movement), drag two fingers vertically to scroll, two-finger tap
  to right-click. The labelled mouse row sends `click` with `button` set to `left`, `middle` or
  `right`; the vertical scroll bar beside them sends one `scroll` notch on a quick tap and, while you
  drag its thumb away from the middle, keeps scrolling continuously through the server-side
  `scroll_start`/`scroll_stop` loop (the further from the middle, the faster, scaled by
  **Scroll speed**).
- **🎯 Precision**: the chip under the pad slows the pointer to the **Precision speed** set in
  Settings (default 25 %) and sends the same small requests. It helps a lot over a tunnel, where every
  request carries extra round-trip time and a shaky finger is harder to correct.
- **Cursor map**: the strip under the pad is fed by the `cursor` field of `/api/status`, which the app
  already polls. It is interactive: tap or drag on it and the pointer jumps to that spot with one
  `move_mouse_at` per frame, which is the cheapest way to place the pointer over a high-latency
  tunnel (one absolute request instead of a stream of relative ones). It tells you where the pointer is
  without the Mirror tab.
- **Troubleshooting**: if the cursor overshoots, lower **Pointer speed** or turn on **Precision**; if
  a normal swipe cannot reach the far corners, raise **Pointer speed** (up to 8.0×) or tap the
  destination on the cursor map; if taps turn into drags, keep the finger still when tapping; if
  everything lags, check the tunnel path (Tailscale goes direct, Cloudflare and ngrok add a hop). For
  exact pointing, the Mirror tab is still the best option.

---

## (a) LAN only: the home network

This is the default mode and the safest one: the port never leaves your network.

1. PC and phone on the same Wi-Fi.
2. Open `http://192.168.1.100:8765/?t=TOKEN` in the phone browser.
3. If the router has client isolation (AP isolation), the phone will not see the PC: disable it on the
   router or use the guest network without isolation.

Outside your home this option does not work. The others exist for that.

---

## (b) Tailscale — recommended

A WireGuard-based mesh VPN. The PC and the phone join a private virtual network with `100.x.y.z` IPs.
No port is opened on the router, traffic is end-to-end encrypted and it is free for personal use (up to
100 devices).

### Installation

1. Create an account at <https://login.tailscale.com> (Google, Microsoft, GitHub or email).
2. **PC**: download the installer from <https://tailscale.com/download/windows> and run it. It asks for
   administrator rights to install the Windows service; that is the only elevation needed, and it is
   the installer's, not Phonemote's.
3. Sign in to the Tailscale client on the PC with the same account and leave the VPN connected.
4. **Phone**: install Tailscale from the Play Store / App Store, sign in with the same account and turn
   the VPN on.
5. Check on the PC that both devices can see each other:

   ```powershell
   tailscale status
   tailscale ip -4
   ```

   `tailscale ip -4` returns something like `100.101.102.103`: that is the PC's private IP.

### Usage

1. On the PC, sign in once: `tailscale up` (it prints the login URL if you are not signed in yet) and
   check the address with `tailscale ip -4` → `100.101.102.103`.
2. Open the Phonemote window and turn **away mode on** in the **AWAY MODE** card. With Tailscale
   installed the card builds the away link for you (`http://100.101.102.103:8765/?t=TOKEN`) and draws
   its QR code; **Copy away link** or scan the QR with the phone, which must have the Tailscale VPN on.
3. That is all: the away link works wherever the phone is, and the LAN link
   (`http://192.168.1.100:8765/?t=TOKEN`) keeps working at home. Turn away mode off when you are back.

If you prefer the config file: set `"away_mode": true` (optionally `"away_url"`) and restart. The same
for one run with `MANDO_AWAY_MODE=1` / `MANDO_AWAY_URL=...`.

### `tailscale serve` / `tailscale funnel` (optional HTTPS)

```powershell
tailscale serve --bg 8765     # HTTPS inside your tailnet only
tailscale funnel --bg 8765    # HTTPS reachable from the public Internet
```

`serve` gives `https://my-pc.tailxxxx.ts.net/?t=TOKEN`: put that URL in `away_url` and turn away mode on
if you want the window to show it. Requests forwarded by `serve` arrive from the PC itself, so they are
treated as local and the away-mode gate does not block them; being in the tailnet is the access control
there. `funnel` opens the app to the public Internet, which is the same risk as opening a port: use it
only if you really need it, with `safe_mode` on and the token treated as a password.

Without `serve`, the away link is plain HTTP over the encrypted tailnet: the WireGuard path protects
the token in transit, and no browser padlock is involved.

### Details and risks

- On Windows you have to accept the firewall prompt for the Tailscale interface ("Allow incoming
  connections" on the matching profile; the installer usually asks). If you declined it, check Windows
  Defender Firewall → Allow an app.
- The PC name on the Tailscale network is what `tailscale status` shows (for example
  `my-pc.tailxxxx.ts.net`); with MagicDNS you can also use `http://my-pc:8765/?t=TOKEN`.
- Optional: `tailscale serve --bg 8765` publishes the port with HTTPS inside the tailnet
  (`https://my-pc.tailxxxx.ts.net`). Useful if you want the browser padlock, but not required: the
  tunnel is already encrypted.
- Risk: you depend on Tailscale's coordination infrastructure (traffic goes directly device to device).
  Protect the account with two-factor authentication and review the authorized devices in the admin
  console. If the PC's key expires, sign in again.
- Remember that the Phonemote token is still behind the tunnel: do not share the URL.

> For most home setups this is the best option: nothing to change on the router, it works while the PC
> is on, and it is free. In Modern Standby (S0) the PC may keep the connection for a while, but do not
> count on reaching it while it sleeps: see [`REMOTE-POWER-ON.md`](REMOTE-POWER-ON.md).

---

## (c) Cloudflare Tunnel

Exposes the local server through Cloudflare's network without opening ports or touching the router.

### Quick tunnel mode (no account, no admin)

1. Download `cloudflared.exe`:

   ```powershell
   winget install --id Cloudflare.cloudflared
   # or download it directly:
   # https://github.com/cloudflare/cloudflared/releases/latest  -> cloudflared-windows-amd64.exe
   ```

   If you use the standalone executable, rename it to `cloudflared.exe` and keep it in a folder, for
   example `C:\Tools\cloudflared\`.

2. With the Phonemote server already running, open another console and run:

   ```powershell
   cloudflared tunnel --url http://localhost:8765
   ```

   If you downloaded it by hand:

   ```powershell
   C:\Tools\cloudflared\cloudflared.exe tunnel --url http://localhost:8765
   ```

3. The output shows a temporary URL such as:

   ```
   https://my-word-another-word.trycloudflare.com
   ```

4. Add the token and open it on your phone, wherever you are:

   ```
   https://my-word-another-word.trycloudflare.com/?t=TOKEN
   ```

   Everything that reaches that URL is forwarded to `localhost:8765` on the PC.

   If you want the QR code to point here, copy that URL (with `/?t=TOKEN`) into `public_url`; remember
   that it changes when `cloudflared` restarts.

   For away mode, put the same URL in `away_url` and turn away mode on: the temporary URL then becomes
   the away link and its QR code in the window. Because it changes on every run, re-copy it (or set
   `MANDO_AWAY_URL`) each time.

### Quick tunnel limitations and risks

- The URL **changes every time** you restart `cloudflared`, and it stops working if you close that
  console. Not good for a link saved on the phone; use the account mode for that.
- It is a service meant for testing: no availability guarantee or SLA.
- TLS terminates at Cloudflare's edge, so Cloudflare can see the traffic (including the token) in
  clear. It is not end-to-end encrypted like Tailscale.
- The URL is public: anyone who discovers it reaches Phonemote's screen. The token and `safe_mode` are
  your only defense. Set `"safe_mode": true` if you are only going to check status and media.

### Account mode, your own domain and Access (recommended if you are often away)

Requires a domain on Cloudflare and a free Cloudflare account. `cloudflared.exe` still runs without
administrator privileges.

1. Authenticate the client (opens the browser):

   ```powershell
   cloudflared tunnel login
   ```

2. Create the tunnel:

   ```powershell
   cloudflared tunnel create mando
   ```

   Note the ID it prints and the credentials path (`%USERPROFILE%\.cloudflared\<ID>.json`).

3. Create `%USERPROFILE%\.cloudflared\config.yml`:

   ```yaml
   tunnel: <TUNNEL-ID>
   credentials-file: C:\Users\<user>\.cloudflared\<TUNNEL-ID>.json

   ingress:
     - hostname: mando.yourdomain.com
       service: http://localhost:8765
     - service: http_status:404
   ```

4. Publish the DNS record:

   ```powershell
   cloudflared tunnel route dns mando mando.yourdomain.com
   ```

5. Start the tunnel:

   ```powershell
   cloudflared tunnel run mando
   ```

6. Open `https://mando.yourdomain.com/?t=TOKEN`.

7. **Access** (optional but strongly recommended): Cloudflare Zero Trust → Access → Applications → Add
   a self-hosted application with `mando.yourdomain.com`, and an access policy, for example
   "Allow → emails → your email". With Access, the browser asks for a code by email before reaching
   Phonemote, and the token remains as a second barrier.

If you want the tunnel to start on its own, create a user scheduled task (like `install-task.ps1`) that
runs `cloudflared tunnel run mando`. The Windows service mode (`cloudflared service install`) does
require administrator rights.

With a stable hostname, set `"away_url": "https://mando.yourdomain.com/?t=TOKEN"` and turn away mode
on: the window shows that away link and its QR code, and the public hostname keeps working as long as
the tunnel runs.

---

## (d) ngrok

Similar to Cloudflare quick tunnel, with a free account.

1. Create an account at <https://ngrok.com> and download `ngrok.exe` for Windows.
2. Authenticate the agent (the ngrok dashboard gives the exact command):

   ```powershell
   ngrok config add-authtoken YOUR_AUTH_TOKEN
   ```

3. With the Phonemote server running:

   ```powershell
   ngrok http 8765
   ```

4. Copy the `https://xxxx-xx-xx-xx-xx.ngrok-free.app` URL and add `/?t=TOKEN`.

   For the QR code, put that full URL in `public_url` (it changes every time ngrok starts).
   For away mode, put it in `away_url` and turn away mode on instead.

### Limitations and risks

- The free plan changes the URL on every start and shows a warning page ("You are about to visit...")
  the first time: you have to press "Visit Site" before the app loads. That warning can break API calls
  made by the UI itself; if that happens, use Tailscale or Cloudflare.
- Connection/minute and bandwidth limits on the free plan.
- Like Cloudflare quick: the URL is public and TLS terminates at ngrok (it can see the token). Treat it
  as temporary access, not permanent.
- The server sees requests as coming from `127.0.0.1`; the per-IP limit (600 general requests/min and
  6000/min for pointer actions) applies to the tunnel IP, not the phone's.

---

## (e) Opening the port on the router (not recommended)

It technically works and has no middlemen, but it is the worst option on the list.

### Why not

- **No encryption**: Phonemote speaks HTTP. Your token and screenshots would travel in clear over the
  Internet; anyone on the cafe or hotel network can read them.
- **Brute force and scans**: open ports receive automated scans within minutes. The token and the
  600 requests/minute limit help, but there is no account lockout and no HTTPS.
- **CGNAT**: many connections (mobile, some fiber carriers) sit behind the carrier's NAT; port
  forwarding does not work because you do not have your own public IP. Check:
  `(Invoke-RestMethod https://api.ipify.org)` against the WAN IP shown by the router. If they do not
  match, forget this route.
- The carrier may block inbound ports 80/443.

### If you do it anyway

1. Make a DHCP reservation for the PC (or a fixed IP) and create a NAT rule: TCP 8765 → PC IP, port
   8765.
2. Allow the port in the firewall only for the private profile; do not open it on the public profile.
3. Put **HTTPS in front**: a reverse proxy (Caddy, nginx) with a Let's Encrypt certificate, or
   Cloudflare in proxy mode. Do not do it without TLS.
4. Change the token for a long one and enable `safe_mode` if you do not need to shut down from outside.
5. Set up dynamic DNS (see below) and check access from mobile data, never from the same Wi-Fi (the
   router may do hairpin NAT and fool you).

### Dynamic DNS if you open a port

The public IP changes. With [DuckDNS](https://www.duckdns.org) (free):

1. Create an account, a subdomain (for example `mando-mypc`) and copy the token.
2. Test the update in the browser:
   `https://www.duckdns.org/update?domains=mando-mypc&token=YOUR_TOKEN&ip=`
3. Schedule the update every 5 minutes with a user task:

   ```powershell
   $url = 'https://www.duckdns.org/update?domains=mando-mypc&token=YOUR_TOKEN&ip='
   Invoke-RestMethod $url | Out-Null
   ```

   Or use the router's own DDNS (No-IP, DynDNS, the vendor's).

4. Check: `Resolve-DnsName mando-mypc.duckdns.org`.

There are alternatives in the same vein (ZeroTier, WireGuard on the router, the router's VPN). If the
router has a VPN server, that is a good option and nothing needs to be installed on the phone beyond
the VPN client.

---

## QR code and `public_url`

The QR code is the convenient way to hand the link to the phone, but the URL it encodes depends on
where you are:

- **By default** the QR code holds `http://LAN_IP:PORT/?t=TOKEN`, which only works at home.
- **With a tunnel**, set `public_url` in `config.json` to the full public URL (including the token) and
  restart the server:

  ```json
  "public_url": "https://my-pc.tailxxxx.ts.net/?t=TOKEN"
  ```

  From then on, the QR code (in the desktop window of the installed app, or in the console when you
  run from source) and the card "Connect from your phone" point at that URL. You can also set it for a
  single run with the `MANDO_PUBLIC_URL` environment variable.

The QR card only appears on the PC: the UI shows it only when opened from the PC itself (`localhost` or
`127.0.0.1`); it is not shown on the phone, because you are already in. If you cannot scan it, copy the
card link (**Copy link** button) or open it by hand. The `GET /api/qr` endpoint returns the SVG and also
requires a token, so it is not anonymous access.

The QR code contains the token: whoever scans it has access. Do not publish it or leave it on a shared
screen. The token is still required no matter what; the QR code adds no security, only convenience.

## How do I find my IP and token?

Token stored by the server (`config.json`):

```powershell
cd C:\Users\YOUR_USER\phonemote
(Get-Content .\config.json -Raw | ConvertFrom-Json).token
```

URL encoded in the QR code (`public_url`; empty = the local IP):

```powershell
(Get-Content .\config.json -Raw | ConvertFrom-Json).public_url
```

See the QR code the server generates (SVG), in the PC browser:

```
http://127.0.0.1:8765/api/qr?t=TOKEN
```

PC local IP (the one the phone uses at home):

```powershell
Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway } |
  Select-Object InterfaceAlias, @{n='IP';e={$_.IPv4Address.IPAddress}}
```

Public IP (only relevant if you open a port or use DDNS):

```powershell
(Invoke-RestMethod https://api.ipify.org)
```

Adapter MAC (for the DHCP reservation and for Wake-on-LAN):

```powershell
Get-NetAdapter | Where-Object Status -eq 'Up' | Select-Object Name, MacAddress, LinkSpeed
```

Full link ready to copy to the phone:

```powershell
$root = 'C:\Users\YOUR_USER\phonemote'
$t = (Get-Content "$root\config.json" -Raw | ConvertFrom-Json).token
$ip = (Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway }).IPv4Address.IPAddress
if ($ip -is [array]) { $ip = $ip[0] }
"http://${ip}:8765/?t=$t"
```

Check that the server responds from the PC itself:

```powershell
Invoke-RestMethod http://127.0.0.1:8765/api/health
```

With Tailscale, use the tunnel IP:

```powershell
tailscale ip -4
```

## Recommendation

- **At home**: the direct LAN link and the window QR code. Away mode stays off; nothing changes.
- **Outside your home**: Tailscale on the PC and the phone, then turn **away mode on** in the window and
  use the away link or its QR code. Free, encrypted (WireGuard), no router ports and a stable
  `100.x.y.z` address; turn away mode off when you are back.
- **If you want the browser padlock**: `tailscale serve --bg 8765` and put the HTTPS URL in
  `away_url`. `tailscale funnel` only if you really need public access.
- **If you cannot install Tailscale on the PC**: Cloudflare Tunnel in quick mode for a short while
  (`away_url` + away mode on, the URL changes each run), or better with your own domain + Access for
  continuous use; ngrok is the same idea.
- **Opening the port**: only with HTTPS in front and being aware of the risk. It is not the recommended
  route for an app that gives full control of the mouse and the screen; with away mode off, a public
  port answers `403` anyway, but do not rely on that as security.
