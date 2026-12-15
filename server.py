#!/usr/bin/env python3
"""Phonemote: Windows PC remote-control server, designed to be used from a phone.

Run:    py -3.12 server.py
Open:   http://PC_IP:8765/?t=TOKEN   (the token lives in config.json)

Standard library only. Contract in CONTRACT.md.
"""
from __future__ import annotations

import argparse
import base64
import collections
import ctypes
import gzip
import hashlib
import hmac
import io
import ipaddress
import json
import os
import secrets
import select
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import zlib
from ctypes import wintypes
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import focus
import qr
import updates

# Pillow is OPTIONAL: when installed, the screen stream uses JPEG (much faster
# and lighter). Otherwise the stream uses the built-in PNG encoder and is slower.
try:
    from PIL import Image as _PIL_IMAGE
except ImportError:  # without Pillow everything still works, just slower
    _PIL_IMAGE = None

VERSION = "1.28"
IS_WINDOWS = os.name == "nt"

# When frozen with PyInstaller, data files live in the temporary bundle folder
# (sys._MEIPASS) while config.json and mando.log stay next to the .exe so they
# survive updates. Running from source, both point at the project folder.
FROZEN = bool(getattr(sys, "frozen", False))
ROOT = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", ROOT))
STATIC_DIR = BUNDLE_DIR / "static"
LOG_PATH = ROOT / "mando.log"
CONFIG_PATH = Path(os.environ.get("MANDO_CONFIG") or (ROOT / "config.json"))

# Process creation flag so no console windows pop up when launching
# shutdown.exe, netsh.exe, powershell.exe... from a console-less server.
NO_WINDOW = 0x08000000 if IS_WINDOWS else 0

STATIC_EXTENSIONS = {".html", ".js", ".css", ".svg", ".png", ".ico", ".webmanifest", ".json"}
STATIC_COMPRESSIBLE = {".html", ".js", ".css", ".svg", ".json", ".webmanifest"}

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".ico": "image/x-icon",
    ".webmanifest": "application/manifest+json",
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".woff2": "font/woff2",
}

#: Sent on every HTTP response (see docs/SECURITY.md). The UI uses only
#: same-origin files, blob: images for previews and same-origin WebSockets, so
#: the strict policy needs no inline scripts or styles.
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data: blob:; media-src 'self'; font-src 'self'; "
        "connect-src 'self' ws: wss:; worker-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; "
        "object-src 'none'"
    ),
}

#: How many wrong tokens one address may send per minute before the server
#: answers 429 (the token is 192-bit, so this only stops log spam and scans).
AUTH_FAILURES_PER_MINUTE = 10

MEDIA_KEYS = {
    "play_pause": 0xB3,
    "next": 0xB0,
    "previous": 0xB1,
    "volume_up": 0xAF,
    "volume_down": 0xAE,
    "mute": 0xAD,
}

MOUSE_BUTTONS = {
    "left": (0x0002, 0x0004),    # MOUSEEVENTF_LEFTDOWN / LEFTUP
    "right": (0x0008, 0x0010),   # MOUSEEVENTF_RIGHTDOWN / RIGHTUP
    "middle": (0x0020, 0x0040),  # MOUSEEVENTF_MIDDLEDOWN / MIDDLEUP
}

# Special keys of the mirror keyboard: name -> virtual-key code (VK).
SPECIAL_KEYS = {
    "enter": 0x0D, "tab": 0x09, "escape": 0x1B, "backspace": 0x08,
    "delete": 0x2E, "left": 0x25, "up": 0x26, "right": 0x27,
    "down": 0x28, "home": 0x24, "end": 0x23, "page_up": 0x21,
    "page_down": 0x22,
}
for _n in range(1, 13):
    SPECIAL_KEYS[f"f{_n}"] = 0x70 + _n - 1

# Key combinations: name -> (virtual-key code, modifier).
COMBOS = {
    "ctrl_a": (0x41, "ctrl"),
}

AVAILABLE_ACTIONS = [
    "shutdown", "restart", "sleep", "cancel_shutdown", "lock",
    "sign_out", "media", "open_url", "open_app", "screenshot",
    "move_mouse", "scroll", "scroll_start", "scroll_stop",
    "click", "double_click", "mouse_down", "mouse_up",
    "move_mouse_at", "click_at", "mouse_down_at", "mouse_up_at",
    "key", "alt_tab", "win_tab", "type_text", "set_edit",
]

# Pointer actions: the touch pad and the mirror send many per second, so they
# get their own (much higher) limit and never block normal use.
POINTER_ACTIONS = frozenset({
    "move_mouse", "scroll", "scroll_start", "scroll_stop",
    "click", "double_click", "mouse_down", "mouse_up",
    "move_mouse_at", "click_at", "mouse_down_at", "mouse_up_at",
})

# Left clicks can land in a text field: for these the reply also carries what
# the focused control contains, so the phone keyboard can mirror it.
LEFT_CLICK_ACTIONS = frozenset({"click", "click_at", "double_click"})


def wants_keyboard(action: str, data: dict) -> bool:
    """True when this action is a left click (the only thing that focuses text)."""
    if action not in LEFT_CLICK_ACTIONS:
        return False
    button = str(data.get("button") or "left").strip().lower()
    return button == "left"

DEFAULT_APPS = [
    ("chrome", "Chrome", [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]),
    ("edge", "Edge", [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]),
    ("firefox", "Firefox", [r"C:\Program Files\Mozilla Firefox\firefox.exe"]),
    ("spotify", "Spotify", [os.path.expandvars(r"%APPDATA%\Spotify\Spotify.exe")]),
    ("vscode", "VS Code", [os.path.expandvars(r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe")]),
    ("explorer", "File Explorer", ["explorer.exe"]),
    ("notepad", "Notepad", ["notepad.exe"]),
    ("calculator", "Calculator", ["calc.exe"]),
]


# ---------------------------------------------------------------------------
# Miscellaneous helpers
# ---------------------------------------------------------------------------

def now_iso() -> str:
    """Return the current local time as an ISO 8601 string (second precision)."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def is_dry_run() -> bool:
    """True when MANDO_DRY_RUN is set (actions are simulated, not executed)."""
    return os.environ.get("MANDO_DRY_RUN", "").strip() in ("1", "true", "yes")


# Virtual cursor used in dry-run so /api/status still reports a position and the
# phone can draw its cursor map without touching a real desktop.
_DRY_CURSOR = {"x": 0, "y": 0}

# Smooth scrolling: a single long-press on the phone's rocker starts a 60 Hz
# wheel loop on this side, so the movement is continuous and pixel-level instead
# of a jump per phone frame. One notch is 120 wheel units; the speed setting
# scales the units per second.
SCROLL_UNITS_PER_SECOND_PER_SPEED = 360   # speed 5 -> 1800 units/s (~15 notches/s)
SCROLL_MAX_SECONDS = 15.0
_SMOOTH = {"stop": None, "frames": 0, "units": 0, "started": 0.0}
_SMOOTH_LOCK = threading.Lock()


def stop_smooth_scroll() -> dict:
    """Stop the wheel loop (safe when nothing runs) and report what it did."""
    with _SMOOTH_LOCK:
        stop = _SMOOTH["stop"]
        if stop is not None:
            stop.set()
            # Clear the handle so a frame already in flight does not count
            # towards a later (idle) stop, and an idle stop reports zero.
            _SMOOTH["stop"] = None
        duration = 0
        if _SMOOTH["started"]:
            duration = int((time.monotonic() - _SMOOTH["started"]) * 1000)
        result = {"frames": _SMOOTH["frames"], "units": _SMOOTH["units"],
                  "duration_ms": duration}
        _SMOOTH["frames"] = 0
        _SMOOTH["units"] = 0
        _SMOOTH["started"] = 0.0
        return result


def start_smooth_scroll(direction: int, speed: int) -> dict:
    """Start a continuous wheel scroll (direction -1 down, +1 up) and return at once."""
    stop_smooth_scroll()
    stop = threading.Event()
    dry = is_dry_run()
    units_per_second = max(1, min(10, speed)) * SCROLL_UNITS_PER_SECOND_PER_SPEED
    started = time.monotonic()
    with _SMOOTH_LOCK:
        _SMOOTH.update({"stop": stop, "frames": 0, "units": 0, "started": started})

    def loop() -> None:
        """Emit wheel events at the requested rate until stopped or timed out."""
        carry = 0.0
        previous = time.monotonic()
        try:
            while not stop.wait(0.008):
                now = time.monotonic()
                elapsed = min(now - previous, 0.05)  # clamp after a busy hiccup
                previous = now
                carry += units_per_second * elapsed
                units = int(carry)
                if units > 0:
                    carry -= units
                    if not dry:
                        try:
                            _wheel_units(direction * units)
                        except OSError:
                            break
                    with _SMOOTH_LOCK:
                        if _SMOOTH["stop"] is stop:
                            _SMOOTH["frames"] += 1
                            _SMOOTH["units"] += abs(units)
                if now - started > SCROLL_MAX_SECONDS:
                    break
        finally:
            stop.set()

    threading.Thread(target=loop, name="smooth-scroll", daemon=True).start()
    return {"message": "smooth scroll started", "speed": speed,
            "direction": "up" if direction > 0 else "down"}



def local_ip() -> str:
    """IP of the interface we would use to reach the internet (sends no packets)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.4)
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"


def is_loopback(ip: str) -> bool:
    """True when a client address belongs to this machine."""
    return ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1")


def is_lan_address(ip: str) -> bool:
    """True for loopback and same-network addresses (RFC1918 / ULA / link-local).

    Anything else (a public address, or a Tailscale 100.64/10 address) is an
    away-mode client: it is only served when away mode is switched on.
    """
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for candidate in (address, getattr(address, "ipv4_mapped", None)):
        if candidate is None:
            continue
        if candidate.is_loopback:
            return True
        if candidate.is_private or candidate.is_link_local:
            return True
    return False


TAILSCALE_EXE = Path(r"C:\Program Files\Tailscale\tailscale.exe")

_TAILSCALE_CACHE: dict = {"t": 0.0, "value": None, "checked": False}


def tailscale_info(force: bool = False) -> dict | None:
    """Ask the Tailscale CLI for this PC's tailnet address, when installed.

    Tailscale gives the phone an encrypted WireGuard route to the PC without
    opening any router port: the away link uses the tailnet IP (100.64/10).
    """
    if (_TAILSCALE_CACHE["checked"] and not force
            and time.monotonic() - _TAILSCALE_CACHE["t"] < 30):
        return _TAILSCALE_CACHE["value"]
    value = None
    executable = str(TAILSCALE_EXE) if TAILSCALE_EXE.is_file() else (shutil.which("tailscale") or "")
    if executable:
        try:
            result = run_command([executable, "status", "--json"], timeout=4)
        except (OSError, subprocess.SubprocessError):
            result = None
        if result is not None and result.returncode == 0 and result.stdout.strip():
            try:
                payload = json.loads(result.stdout)
            except json.JSONDecodeError:
                payload = None
            self_info = payload.get("Self") if isinstance(payload, dict) else None
            if isinstance(self_info, dict):
                ips = [str(ip) for ip in (self_info.get("TailscaleIPs") or [])
                       if ":" not in str(ip)]
                if ips:
                    value = {
                        "ip": ips[0],
                        "dns_name": str(self_info.get("DNSName") or "").rstrip("."),
                        "online": bool(self_info.get("Online", True)),
                    }
    _TAILSCALE_CACHE.update(t=time.monotonic(), value=value, checked=True)
    return value


def away_info(cfg: dict, port: int) -> dict:
    """Describe the away-mode link: configured URL first, then Tailscale."""
    enabled = bool(cfg.get("away_mode"))
    token = str(cfg.get("token") or "")
    configured = str(cfg.get("away_url") or "").strip()
    if configured:
        url = configured
        if "t=" not in url:
            url += ("&" if "?" in url else "?") + "t=" + token
        return {"enabled": enabled, "url": url, "source": "config", "tailscale": None}
    info = tailscale_info()
    if info and info.get("ip"):
        return {"enabled": enabled,
                "url": f"http://{info['ip']}:{port}/?t={token}",
                "source": "tailscale",
                "tailscale": info}
    return {"enabled": enabled, "url": "", "source": "none", "tailscale": None}


def write_config(cfg: dict, path: Path = CONFIG_PATH) -> None:
    """Persist the configuration (used when away mode is toggled)."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8")
    except OSError as exc:
        print(f"[warn] could not write {path}: {exc}")


def access_url(cfg: dict, port: int) -> str:
    """Link the phone should open: public_url when configured, otherwise the local IP."""
    public = str(cfg.get("public_url") or "").strip()
    if public:
        return public
    return f"http://{local_ip()}:{port}/?t={cfg.get('token', '')}"


def run_command(args: list[str], timeout: float = 30.0) -> subprocess.CompletedProcess:
    """Run without a shell, without a window, with a timeout."""
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
        creationflags=NO_WINDOW,
        encoding="utf-8",
        errors="replace",
    )


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def default_apps() -> list[dict]:
    """Detect which of the built-in apps are installed on this machine.

    Iterates DEFAULT_APPS and keeps the first existing path per app, so the UI
    only offers apps actually available here.

    Returns:
        A list of dicts with ``id``, ``name`` and ``path`` keys.
    """
    apps = []
    for ident, name, paths in DEFAULT_APPS:
        for path in paths:
            if os.path.isabs(path):
                if os.path.isfile(path):
                    apps.append({"id": ident, "name": name, "path": path})
                    break
            elif shutil.which(path):
                apps.append({"id": ident, "name": name, "path": path})
                break
    return apps


def default_config() -> dict:
    """Return the config defaults, including a fresh random access token.

    Returns:
        The default configuration as a dict.
    """
    return {
        "host": "0.0.0.0",
        "port": 8765,
        "token": secrets.token_urlsafe(24),
        "safe_mode": False,
        "shutdown_seconds": 20,
        "requests_per_minute": 600,
        "apps": default_apps(),
        "allowed_domains": [],
        "machine_name": "",
        "public_url": "",
        "away_mode": False,
        "away_url": "",
        "stream_width": 1280,
        "stream_quality": 70,
        "stream_fps": 30,
        "stream_producer": True,
        "stream_requests_per_minute": 3600,
        "check_updates": True,
        "update_repo": updates.DEFAULT_REPO,
        "notify_push": True,
        "notify_server": updates.DEFAULT_NOTIFY_SERVER,
        "notify_topic": updates.DEFAULT_NOTIFY_TOPIC,
        "auto_keyboard": True,
        "tray_icon": True,
        "links": [],
    }


def load_config(path: Path = CONFIG_PATH) -> dict:
    """Load config.json; create it with a fresh token when it does not exist."""
    cfg = default_config()
    if path.is_file():
        try:
            saved = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(saved, dict):
                cfg.update(saved)
        except (OSError, json.JSONDecodeError) as exc:
            print(f"[warn] could not read {path}: {exc}; using defaults")
    else:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"[info] created {path} with a new token")
        except OSError as exc:
            print(f"[warn] could not create {path}: {exc}")

    # Environment variables override the file (handy for tests).
    if os.environ.get("MANDO_TOKEN"):
        cfg["token"] = os.environ["MANDO_TOKEN"]
    if os.environ.get("MANDO_PORT"):
        cfg["port"] = int(os.environ["MANDO_PORT"])
    if os.environ.get("MANDO_HOST"):
        cfg["host"] = os.environ["MANDO_HOST"]
    if os.environ.get("MANDO_PUBLIC_URL"):
        cfg["public_url"] = os.environ["MANDO_PUBLIC_URL"]
    if os.environ.get("MANDO_AWAY_MODE"):
        cfg["away_mode"] = os.environ["MANDO_AWAY_MODE"].strip().lower() in (
            "1", "true", "yes", "on")
    if os.environ.get("MANDO_AWAY_URL"):
        cfg["away_url"] = os.environ["MANDO_AWAY_URL"]

    cfg.setdefault("apps", [])
    cfg.setdefault("allowed_domains", [])
    cfg.setdefault("public_url", "")
    cfg.setdefault("away_mode", False)
    cfg.setdefault("away_url", "")
    cfg.setdefault("shutdown_seconds", 20)
    cfg.setdefault("requests_per_minute", 600)
    cfg.setdefault("stream_width", 1280)
    cfg.setdefault("stream_quality", 70)
    cfg.setdefault("stream_fps", 30)
    cfg.setdefault("stream_producer", True)
    cfg.setdefault("stream_requests_per_minute", 3600)
    cfg.setdefault("check_updates", True)
    cfg.setdefault("update_repo", updates.DEFAULT_REPO)
    cfg.setdefault("notify_push", True)
    cfg.setdefault("notify_server", updates.DEFAULT_NOTIFY_SERVER)
    cfg.setdefault("notify_topic", updates.DEFAULT_NOTIFY_TOPIC)
    cfg["safe_mode"] = bool(cfg.get("safe_mode", False))
    cfg["away_mode"] = bool(cfg.get("away_mode", False))
    return cfg


def rotate_token(path: Path = CONFIG_PATH) -> str:
    """Write a fresh random token into config.json and return it.

    Used by ``phonemote.exe --rotate-token``: the old link stops working as
    soon as the server is restarted with the new config.
    """
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}
    except (OSError, json.JSONDecodeError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    token = secrets.token_urlsafe(24)
    raw["token"] = token
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return token


def _notify_user(text: str) -> None:
    """Tell the user something even when the app was built without a console."""
    if FROZEN and IS_WINDOWS:
        try:
            ctypes.windll.user32.MessageBoxW(None, text, "Phonemote", 0x40)
            return
        except (AttributeError, OSError):
            pass
    print(text)


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------

class AuditLog:
    """Action log in mando.log, with simple rotation at 1 MB."""

    def __init__(self, path: Path = LOG_PATH) -> None:
        """Create the audit log writing to ``path``.

        Args:
            path: The log file path (default LOG_PATH).
        """
        self.path = path
        self._lock = threading.Lock()

    def record(self, ip: str, action: str, ok: bool, detail: str = "") -> None:
        """Append one tab-separated line to the log, rotating at 1 MB.

        Args:
            ip: The client address that triggered the action.
            action: The action name (or route) being logged.
            ok: True for success, False for a failure.
            detail: Extra message, newlines removed and truncated to 300 chars.
        """
        line = "{}\t{}\t{}\t{}\t{}\n".format(
            now_iso(), ip, action, "OK" if ok else "ERROR", detail.replace("\n", " ")[:300]
        )
        try:
            with self._lock:
                if self.path.is_file() and self.path.stat().st_size > 1_000_000:
                    backup = self.path.with_suffix(".log.1")
                    try:
                        if backup.exists():
                            backup.unlink()
                        self.path.rename(backup)
                    except OSError:
                        self.path.write_text("", encoding="utf-8")
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(line)
        except OSError:
            pass


AUDIT = AuditLog()


# ---------------------------------------------------------------------------
# System status (no external dependencies)
# ---------------------------------------------------------------------------

class SYSTEM_POWER_STATUS(ctypes.Structure):
    """Win32 SYSTEM_POWER_STATUS: AC line, battery flag and charge level."""

    _fields_ = [
        ("ACLineStatus", ctypes.c_byte),
        ("BatteryFlag", ctypes.c_byte),
        ("BatteryLifePercent", ctypes.c_byte),
        ("SystemStatusFlag", ctypes.c_byte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


def power_info() -> dict:
    """Report AC/battery status via Win32 GetSystemPowerStatus.

    Returns:
        A dict with ``ac_connected``, ``battery_pct`` and ``charging``; each is
        None when unknown or when not running on Windows.
    """
    if not IS_WINDOWS:
        return {"ac_connected": None, "battery_pct": None, "charging": None}
    try:
        status = SYSTEM_POWER_STATUS()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            raise OSError("GetSystemPowerStatus")
        ac = {0: False, 1: True}.get(status.ACLineStatus)
        pct = None if status.BatteryLifePercent == 255 else int(status.BatteryLifePercent)
        flag = int(status.BatteryFlag) & 0xFF
        if flag == 128:  # no battery
            pct = None
        charging = bool(flag & 8) if flag != 128 else None
        return {"ac_connected": ac, "battery_pct": pct, "charging": charging}
    except OSError:
        return {"ac_connected": None, "battery_pct": None, "charging": None}


def uptime_seconds() -> int | None:
    """Return the Windows uptime in seconds, or None when unavailable."""
    if not IS_WINDOWS:
        return None
    try:
        ctypes.windll.kernel32.GetTickCount64.restype = ctypes.c_ulonglong
        return int(ctypes.windll.kernel32.GetTickCount64() // 1000)
    except (AttributeError, OSError):
        return None


_SSID_CACHE: dict = {"t": 0.0, "value": None}
_ONLINE_CACHE: dict = {"t": 0.0, "value": True}


def wifi_ssid() -> str | None:
    """Current SSID, cached for 30 s (netsh takes ~200 ms)."""
    if _SSID_CACHE["value"] is not None and time.time() - _SSID_CACHE["t"] < 30:
        return _SSID_CACHE["value"]
    value = None
    if IS_WINDOWS:
        try:
            output = run_command(["netsh", "wlan", "show", "interfaces"], timeout=5).stdout or ""
            for line in output.splitlines():
                clean = line.strip()
                if clean.lower().startswith("ssid") and "bssid" not in clean.lower():
                    value = clean.split(":", 1)[1].strip() or None
                    break
        except (OSError, subprocess.SubprocessError):
            value = None
    _SSID_CACHE.update(t=time.time(), value=value)
    return value


def has_internet() -> bool:
    """True when a TCP connection to 1.1.1.1:53 succeeds, cached for 15 s."""
    if time.time() - _ONLINE_CACHE["t"] < 15:
        return _ONLINE_CACHE["value"]
    alive = False
    try:
        with socket.create_connection(("1.1.1.1", 53), timeout=1.0):
            alive = True
    except OSError:
        alive = False
    _ONLINE_CACHE.update(t=time.time(), value=alive)
    return alive


def _enumerate_windows() -> list[str]:
    """List the titles of visible top-level windows (up to 12, noise filtered)."""
    if not IS_WINDOWS:
        return []
    user32 = ctypes.windll.user32
    titles: list[str] = []

    CALLBACK = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    # System or background windows that add nothing for the user.
    NOISE = {
        "Program Manager", "Windows Input Experience", "Default IME",
        "MSCTFIME UI", "NVIDIA GeForce Overlay", "TaskBarHero", "OmApSvcBroker",
        "System Configuration",
    }

    def cb(hwnd, _lparam):
        """EnumWindows callback: collect the title of each visible top window."""
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if title and title not in NOISE and title not in titles and len(titles) < 12:
                titles.append(title[:90])
        except OSError:
            pass
        return True

    try:
        user32.EnumWindows(CALLBACK(cb), 0)
    except OSError:
        return []
    return titles


def full_status(cfg: dict, power_state: "PowerState",
                update_checker: "updates.UpdateChecker | None" = None) -> dict:
    """Assemble the /api/status payload from every subsystem.

    Args:
        cfg: The loaded config dict.
        power_state: The PowerState tracking a pending shutdown/restart.
        update_checker: The update checker, or None when updates are disabled.

    Returns:
        The full status dict sent to the phone.
    """
    data = {
        "ok": True,
        "version": VERSION,
        "machine": cfg.get("machine_name") or socket.gethostname(),
        "user": os.environ.get("USERNAME") or (os.getlogin() if hasattr(os, "getlogin") else ""),
        "time": now_iso(),
        "uptime_s": uptime_seconds(),
        "power": power_info(),
        "network": {"ip": local_ip(), "ssid": wifi_ssid(), "online": has_internet()},
        "windows": _enumerate_windows(),
        "monitors": monitor_regions(),
        "cursor": read_cursor(),
        "security": {
            "safe_mode": bool(cfg.get("safe_mode")),
            "shutdown_pending": power_state.pending is not None,
            "seconds_left": power_state.seconds_left(),
        },
        "actions": list(AVAILABLE_ACTIONS),
        "apps": [{"id": a.get("id"), "name": a.get("name")} for a in cfg.get("apps", [])],
        "update_available": bool(update_checker.available) if update_checker else False,
    }
    if cfg.get("safe_mode"):
        data["actions"] = [
            a for a in AVAILABLE_ACTIONS
            if a not in ("shutdown", "restart", "sleep", "sign_out", "lock")
        ]
    return data


class PowerState:
    """Remembers whether a shutdown/restart is scheduled and when it expires."""

    def __init__(self) -> None:
        """Create the state with no pending shutdown/restart."""
        self._lock = threading.Lock()
        self.pending: str | None = None
        self._deadline: float = 0.0

    def schedule(self, kind: str, seconds: int) -> None:
        """Record a pending ``kind`` that expires after ``seconds``.

        Args:
            kind: The action name ("shutdown" or "restart").
            seconds: Countdown length before the action fires.
        """
        with self._lock:
            self.pending = kind
            self._deadline = time.time() + seconds

    def cancel(self) -> bool:
        """Clear any pending action; returns True when one was scheduled."""
        with self._lock:
            existed = self.pending is not None
            self.pending = None
            self._deadline = 0.0
            return existed

    def seconds_left(self) -> int | None:
        """Seconds until the pending action fires, or None when nothing is pending."""
        with self._lock:
            if self.pending is None:
                return None
            return max(0, int(round(self._deadline - time.time())))

    def clear_if_expired(self) -> None:
        """Drop the pending action once its deadline passed by more than 5 s."""
        with self._lock:
            if self.pending is not None and time.time() > self._deadline + 5:
                self.pending = None


# ---------------------------------------------------------------------------
# Keyboard and mouse input (ctypes, no admin)
# ---------------------------------------------------------------------------

if IS_WINDOWS:
    ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

    class KEYBDINPUT(ctypes.Structure):
        """Win32 KEYBDINPUT: one synthesized keyboard event for SendInput."""

        _fields_ = [
            ("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class MOUSEINPUT(ctypes.Structure):
        """Win32 MOUSEINPUT: one synthesized mouse event for SendInput."""

        _fields_ = [
            ("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        """Win32 HARDWAREINPUT: a non-keyboard/mouse input message."""

        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _INPUT_UNION(ctypes.Union):
        """Overlay of the three input payloads inside a Win32 INPUT record."""

        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        """Win32 INPUT: a single event passed to SendInput (keyboard/mouse/hardware)."""

        _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
    _user32.SendInput.restype = wintypes.UINT

    def _press_vk(vk: int) -> None:
        """Tap a virtual-key code once (key-down then key-up)."""
        down = INPUT(type=1, union=_INPUT_UNION(ki=KEYBDINPUT(vk, 0, 0, 0, 0)))
        up = INPUT(type=1, union=_INPUT_UNION(ki=KEYBDINPUT(vk, 0, 0x0002, 0, 0)))
        _user32.SendInput(1, ctypes.byref(down), ctypes.sizeof(INPUT))
        _user32.SendInput(1, ctypes.byref(up), ctypes.sizeof(INPUT))

    def _press_combo(vk: int, modifier: str) -> None:
        """Hold a modifier, tap the key and release the modifier."""
        mod_vk = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10}.get(modifier, 0x11)
        down = INPUT(type=1, union=_INPUT_UNION(ki=KEYBDINPUT(mod_vk, 0, 0, 0, 0)))
        up = INPUT(type=1, union=_INPUT_UNION(ki=KEYBDINPUT(mod_vk, 0, 0x0002, 0, 0)))
        _user32.SendInput(1, ctypes.byref(down), ctypes.sizeof(INPUT))
        _press_vk(vk)
        _user32.SendInput(1, ctypes.byref(up), ctypes.sizeof(INPUT))

    def _alt_tab() -> None:
        """Switch to the previous window: hold Alt, tap Tab and release Alt."""
        hold = INPUT(type=1, union=_INPUT_UNION(ki=KEYBDINPUT(0x12, 0, 0, 0, 0)))
        release = INPUT(type=1, union=_INPUT_UNION(ki=KEYBDINPUT(0x12, 0, 0x0002, 0, 0)))
        _user32.SendInput(1, ctypes.byref(hold), ctypes.sizeof(INPUT))
        _press_vk(0x09)
        _user32.SendInput(1, ctypes.byref(release), ctypes.sizeof(INPUT))

    def _win_tab() -> None:
        """Open Windows Task View: hold the Windows key, tap Tab, release it."""
        hold = INPUT(type=1, union=_INPUT_UNION(ki=KEYBDINPUT(0x5B, 0, 0, 0, 0)))
        release = INPUT(type=1, union=_INPUT_UNION(ki=KEYBDINPUT(0x5B, 0, 0x0002, 0, 0)))
        _user32.SendInput(1, ctypes.byref(hold), ctypes.sizeof(INPUT))
        _press_vk(0x09)
        _user32.SendInput(1, ctypes.byref(release), ctypes.sizeof(INPUT))

    def _mouse_event(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> None:
        """Inject one low-level mouse event (move, button, wheel)."""
        _user32.mouse_event(flags, dx, dy, data, 0)

    def _wheel(notches: int) -> None:
        """Vertical wheel without mouse_event: MOUSEEVENTF_WHEEL with signed data."""
        movement = INPUT(type=0, union=_INPUT_UNION(
            mi=MOUSEINPUT(0, 0, (notches * 120) & 0xFFFFFFFF, 0x0800, 0, 0)))
        _user32.SendInput(1, ctypes.byref(movement), ctypes.sizeof(INPUT))

    def _wheel_units(units: int) -> None:
        """Wheel with raw delta units: 120 = one notch, smaller values give the
        apps that support it (Chromium/Edge) a continuous, pixel-level scroll."""
        movement = INPUT(type=0, union=_INPUT_UNION(
            mi=MOUSEINPUT(0, 0, (units & 0xFFFFFFFF), 0x0800, 0, 0)))
        _user32.SendInput(1, ctypes.byref(movement), ctypes.sizeof(INPUT))

    def _move_cursor_abs(x: int, y: int) -> None:
        """Move the cursor to absolute screen coordinates."""
        if not _user32.SetCursorPos(int(x), int(y)):
            raise OSError("could not move the cursor")

    def _move_cursor_relative(dx: int, dy: int) -> None:
        """Move the cursor by a delta from its current position."""
        point = wintypes.POINT()
        if not _user32.GetCursorPos(ctypes.byref(point)):
            raise OSError("could not read the cursor position")
        _move_cursor_abs(point.x + dx, point.y + dy)

    def read_cursor() -> dict:
        """Cursor position in virtual-screen pixels (dry-run tracks it in memory)."""
        if is_dry_run():
            return {"x": int(_DRY_CURSOR["x"]), "y": int(_DRY_CURSOR["y"])}
        point = wintypes.POINT()
        if not _user32.GetCursorPos(ctypes.byref(point)):
            raise OSError("could not read the cursor position")
        return {"x": int(point.x), "y": int(point.y)}

    def _type_text(text: str) -> None:
        """Type text using SendInput unicode key events (BMP characters only)."""
        for character in text:
            code = ord(character)
            if code > 0xFFFF:
                continue  # emoji outside the BMP: SendInput unicode does not cover them
            down = INPUT(type=1, union=_INPUT_UNION(ki=KEYBDINPUT(0, code, 0x0004, 0, 0)))
            up = INPUT(type=1, union=_INPUT_UNION(ki=KEYBDINPUT(0, code, 0x0004 | 0x0002, 0, 0)))
            _user32.SendInput(1, ctypes.byref(down), ctypes.sizeof(INPUT))
            _user32.SendInput(1, ctypes.byref(up), ctypes.sizeof(INPUT))
else:  # pragma: no cover - the project is Windows-only
    def _press_vk(vk: int) -> None:
        """Stub for non-Windows platforms."""
        raise OSError("Windows only")

    def _press_combo(vk: int, modifier: str) -> None:
        """Stub for non-Windows platforms."""
        raise OSError("Windows only")

    def _alt_tab() -> None:
        """Stub for non-Windows platforms."""
        raise OSError("Windows only")

    def _win_tab() -> None:
        """Stub for non-Windows platforms."""
        raise OSError("Windows only")

    def _mouse_event(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> None:
        """Stub for non-Windows platforms."""
        raise OSError("Windows only")

    def _wheel(notches: int) -> None:
        """Stub for non-Windows platforms."""
        raise OSError("Windows only")

    def _wheel_units(units: int) -> None:
        """Stub for non-Windows platforms."""
        raise OSError("Windows only")

    def _move_cursor_abs(x: int, y: int) -> None:
        """Stub for non-Windows platforms."""
        raise OSError("Windows only")

    def _move_cursor_relative(dx: int, dy: int) -> None:
        """Stub for non-Windows platforms."""
        raise OSError("Windows only")

    def read_cursor() -> dict:
        """Return the dry-run cursor position (no real desktop on other OSes)."""
        return {"x": int(_DRY_CURSOR["x"]), "y": int(_DRY_CURSOR["y"])}

    def _type_text(text: str) -> None:
        """Stub for non-Windows platforms."""
        raise OSError("Windows only")


# ---------------------------------------------------------------------------
# Monitors (for per-monitor capture)
# ---------------------------------------------------------------------------

class RECT(ctypes.Structure):
    """Win32 RECT: a rectangle's left/top/right/bottom coordinates."""

    _fields_ = [
        ("left", wintypes.LONG), ("top", wintypes.LONG),
        ("right", wintypes.LONG), ("bottom", wintypes.LONG),
    ]


class MONITORINFO(ctypes.Structure):
    """Win32 MONITORINFO: a monitor's bounds plus its work area and flags."""

    _fields_ = [
        ("cbSize", wintypes.DWORD), ("rcMonitor", RECT),
        ("rcWork", RECT), ("dwFlags", wintypes.DWORD),
    ]


_MONITORINFOF_PRIMARY = 0x00000001
_MONITOR_CACHE: dict = {"t": 0.0, "list": []}
_DPI_READY = False


def _set_dpi_aware() -> None:
    """Declare the process DPI-aware so we capture real pixels, not scaled ones."""
    global _DPI_READY
    if not IS_WINDOWS or _DPI_READY:
        return
    _DPI_READY = True
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_AWARE
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


def monitor_regions() -> list[dict]:
    """Monitors ordered by position, with index 1..n. Cached for 5 s."""
    if not IS_WINDOWS:
        return []
    now = time.time()
    if _MONITOR_CACHE["list"] and now - _MONITOR_CACHE["t"] < 5.0:
        return list(_MONITOR_CACHE["list"])

    _set_dpi_aware()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    CALLBACK = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(RECT), wintypes.LPARAM)

    seen: list[dict] = []

    def cb(hmon, _hdc, _lprc, _lparam):
        """EnumDisplayMonitors callback: record each monitor's rectangle."""
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            seen.append({
                "x": int(r.left), "y": int(r.top),
                "width": int(r.right - r.left), "height": int(r.bottom - r.top),
                "primary": bool(info.dwFlags & _MONITORINFOF_PRIMARY),
            })
        return True

    try:
        user32.EnumDisplayMonitors(None, None, CALLBACK(cb), 0)
    except (AttributeError, OSError):
        return []

    seen.sort(key=lambda m: (m["x"], m["y"]))
    output = [
        {"index": i + 1, "primary": m["primary"],
         "x": m["x"], "y": m["y"], "width": m["width"], "height": m["height"]}
        for i, m in enumerate(seen)
    ]
    _MONITOR_CACHE.update(t=now, list=output)
    return list(output)


def _monitor_region(monitor: int) -> tuple[int, int, int, int]:
    """Return (x, y, width, height) of one monitor by 1-based index.

    Args:
        monitor: The 1-based monitor index.

    Returns:
        A (x, y, width, height) tuple in virtual-screen pixels.

    Raises:
        ActionError: When the monitor index does not exist.
    """
    monitors = monitor_regions()
    if not (1 <= monitor <= len(monitors)):
        raise ActionError(f"monitor does not exist (there are {len(monitors)})")
    m = monitors[monitor - 1]
    return m["x"], m["y"], m["width"], m["height"]


def _clamp_dry_cursor() -> None:
    """Keep the dry-run cursor inside the union of the monitors."""
    monitors = monitor_regions()
    if not monitors:
        return
    left = min(m["x"] for m in monitors)
    top = min(m["y"] for m in monitors)
    right = max(m["x"] + m["width"] for m in monitors)
    bottom = max(m["y"] + m["height"] for m in monitors)
    _DRY_CURSOR["x"] = min(max(_DRY_CURSOR["x"], left), right - 1)
    _DRY_CURSOR["y"] = min(max(_DRY_CURSOR["y"], top), bottom - 1)


# ---------------------------------------------------------------------------
# Screen capture: native GDI (fast) with a PowerShell fallback
# ---------------------------------------------------------------------------

class BITMAPINFOHEADER(ctypes.Structure):
    """Win32 BITMAPINFOHEADER: the header of a DIB (size, dimensions, format)."""

    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    """Win32 BITMAPINFO: a BITMAPINFOHEADER plus a small color table."""

    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    """Build one PNG chunk (length + type + data + CRC32)."""
    import struct

    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))


def _png_from_bgra(data: bytes, width: int, height: int) -> bytes:
    """Turn a BGRA buffer (stride = width*4) into an RGBA PNG with no dependencies."""
    import struct

    # GDI DIBs are BGRA but PNG expects RGBA, so R and B must be swapped.
    pixels = bytearray(data)
    pixels[0::4] = data[2::4]
    pixels[2::4] = data[0::4]
    # The alpha channel of a DIB is usually 0: force it opaque before packing.
    pixels[3::4] = b"\xff" * (width * height)

    raw = bytearray()
    stride = width * 4
    for row in range(height):
        raw.append(0)  # "None" filter
        raw += pixels[row * stride:(row + 1) * stride]
    header = _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    return (b"\x89PNG\r\n\x1a\n" + header
            + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 1))
            + _png_chunk(b"IEND", b""))


def _capture_bgra(width_max: int = 1600, monitor: int | None = None,
                  blit_mode: int = 4) -> tuple[int, int, bytes]:
    """Capture the screen (or one monitor) scaled to width_max and return raw BGRA.

    ``blit_mode`` is the StretchBlt mode: HALFTONE (4) smooths the downscale but
    costs twice as much as COLORONCOLOR (3); the live stream uses the fast one.
    """
    if not IS_WINDOWS:
        raise OSError("Windows only")
    _set_dpi_aware()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    user32.GetDC.restype = ctypes.c_void_p
    user32.GetDC.argtypes = [ctypes.c_void_p]
    user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
    gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    gdi32.CreateDIBSection.restype = ctypes.c_void_p
    gdi32.CreateDIBSection.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(BITMAPINFO), wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, wintypes.DWORD,
    ]
    gdi32.SelectObject.restype = ctypes.c_void_p
    gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    gdi32.SetStretchBltMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
    gdi32.BitBlt.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_void_p, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
    ]
    gdi32.StretchBlt.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
    ]
    gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
    gdi32.DeleteDC.argtypes = [ctypes.c_void_p]

    vx = user32.GetSystemMetrics(76)   # SM_XVIRTUALSCREEN
    vy = user32.GetSystemMetrics(77)   # SM_YVIRTUALSCREEN
    vw = user32.GetSystemMetrics(78)   # SM_CXVIRTUALSCREEN
    vh = user32.GetSystemMetrics(79)   # SM_CYVIRTUALSCREEN
    if monitor is not None:
        vx, vy, vw, vh = _monitor_region(monitor)
    if vw <= 0 or vh <= 0:
        raise OSError("could not measure the screen")

    scale = min(1.0, width_max / float(vw), width_max / float(vh))
    width = max(1, int(vw * scale))
    height = max(1, int(vh * scale))

    screen_dc = user32.GetDC(None)
    if not screen_dc:
        raise OSError("GetDC failed")
    mem_dc = gdi32.CreateCompatibleDC(screen_dc)
    bitmap = None
    try:
        if not mem_dc:
            raise OSError("CreateCompatibleDC failed")
        info = BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        info.bmiHeader.biWidth = width
        info.bmiHeader.biHeight = -height  # negative = top-to-bottom rows
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        info.bmiHeader.biCompression = 0  # BI_RGB
        bits = ctypes.c_void_p()
        bitmap = gdi32.CreateDIBSection(
            screen_dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
        if not bitmap or not bits:
            raise OSError("CreateDIBSection failed")
        previous = gdi32.SelectObject(mem_dc, bitmap)
        if width == vw and height == vh:
            # Same size as the source: BitBlt avoids the stretch filter entirely.
            ok = gdi32.BitBlt(mem_dc, 0, 0, width, height, screen_dc,
                              vx, vy, 0x00CC0020)  # SRCCOPY
        else:
            gdi32.SetStretchBltMode(mem_dc, blit_mode)
            ok = gdi32.StretchBlt(mem_dc, 0, 0, width, height, screen_dc,
                                  vx, vy, vw, vh, 0x00CC0020)  # SRCCOPY
        gdi32.SelectObject(mem_dc, previous)
        if not ok:
            raise OSError("screen blit failed")
        return width, height, ctypes.string_at(bits, width * height * 4)
    finally:
        if bitmap:
            gdi32.DeleteObject(bitmap)
        if mem_dc:
            gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(None, screen_dc)


def _gdi_screenshot(width_max: int = 1600, monitor: int | None = None) -> bytes:
    """Capture the screen (or a single monitor) and return it as PNG."""
    width, height, data = _capture_bgra(width_max, monitor)
    return _png_from_bgra(data, width, height)


def stream_frame(monitor: int | None = None, width: int = 1280, quality: int = 70,
                 fmt: str = "auto") -> tuple[bytes, str, int, int, int]:
    """One frame of the screen stream.

    Returns (body, mime, width, height, milliseconds_to_capture_and_encode).
    JPEG when Pillow is available (auto/jpeg format); built-in PNG otherwise.
    """
    start = time.perf_counter()
    # Reading the screen is not an action: dry-run mode can still see the real
    # screen. Only actions (mouse, keyboard, power) are simulated. That makes the
    # mirror verifiable without touching the machine.
    if not IS_WINDOWS:
        raise OSError("capture is only available on Windows")
    real_width, real_height, data = _capture_bgra(width, monitor, blit_mode=3)

    use_jpg = fmt == "jpeg" or (fmt == "auto" and _PIL_IMAGE is not None)
    if use_jpg:
        if _PIL_IMAGE is None:
            raise ActionError("jpeg format is not available (Pillow is missing)", 400)
        try:
            try:
                # The capture buffer is little-endian BGRX: building the RGB image
                # straight from it skips the RGBA->RGB copy (3-4 ms per 1080p frame).
                image = _PIL_IMAGE.frombuffer(
                    "RGB", (real_width, real_height), data, "raw", "BGRX", 0, 1)
            except (ValueError, OSError):  # very old Pillow without the BGRX unpacker
                image = _PIL_IMAGE.frombuffer(
                    "RGBA", (real_width, real_height), data, "raw", "BGRA", 0, 1).convert("RGB")
            output = io.BytesIO()
            image.save(output, "JPEG", quality=quality, optimize=False)
            body = output.getvalue()
            mime = "image/jpeg"
        except (OSError, ValueError, MemoryError) as exc:
            raise OSError(f"could not encode the frame: {exc}") from exc
    else:
        body = _png_from_bgra(data, real_width, real_height)
        mime = "image/png"
    ms = int((time.perf_counter() - start) * 1000)
    return body, mime, real_width, real_height, ms


class FrameProducer(threading.Thread):
    """Grabs the screen in the background so a request never waits for a grab.

    Reading a 1080p desktop costs 25-40 ms on Windows, and the mirror asks for
    one frame at a time, so that cost sat on the critical path of every frame
    (about 12-20 fps whatever the phone can render). With a producer the screen
    is captured continuously and each request just receives the newest frame.
    """

    def __init__(self, server: "PhonemoteServer", monitor, width: int,
                 quality: int, fmt: str) -> None:
        """Capture frames in the background at the configured frame rate.

        Args:
            server: The owning PhonemoteServer (for config).
            monitor: The monitor index to capture, or None for the whole desktop.
            width: Maximum frame width in pixels.
            quality: JPEG quality (ignored for PNG).
            fmt: Output format: "auto", "jpeg" or "png".
        """
        super().__init__(daemon=True, name=f"stream-{monitor}-{width}x{quality}")
        self.server = server
        self.monitor = monitor
        self.width = width
        self.quality = quality
        self.fmt = fmt
        try:
            fps = int(server.cfg.get("stream_fps", 30) or 0)
        except (TypeError, ValueError):
            fps = 30
        self.interval = (1.0 / fps) if fps > 0 else 0.0
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._halt = threading.Event()
        self._frame = None  # (body, mime, width, height, ms, etag)
        self._error = ""
        self._used = time.monotonic()

    def touch(self) -> None:
        """Mark the producer as recently used so it does not go idle."""
        self._used = time.monotonic()

    def stop(self) -> None:
        """Signal the capture loop to halt and wake any waiter."""
        self._halt.set()
        with self._cond:
            self._cond.notify_all()

    def run(self) -> None:
        """Grab frames in a loop until stopped or idle, publishing each one."""
        while not self._halt.is_set():
            # Nobody asked for frames for a while: free the CPU.
            if time.monotonic() - self._used > FrameProducers.IDLE_SECONDS:
                break
            start = time.perf_counter()
            try:
                body, mime, width, height, ms = stream_frame(
                    self.monitor, self.width, self.quality, self.fmt)
                etag = hashlib.blake2b(body, digest_size=8).hexdigest()
                with self._cond:
                    self._frame = (body, mime, width, height, ms, etag)
                    self._error = ""
                    self._cond.notify_all()
            except OSError as exc:
                with self._cond:
                    self._error = str(exc)
                    self._cond.notify_all()
                if self._halt.wait(0.5):
                    break
                continue
            elapsed = time.perf_counter() - start
            if self.interval and elapsed < self.interval:
                # time.sleep, not Event.wait: on Windows Event waits are
                # quantized to ~15.6 ms, so a 6 ms pause would become 16 ms and
                # the mirror would sit at ~22 fps instead of the 30 it asks for.
                time.sleep(min(self.interval - elapsed, self.interval))

    def wait_frame(self, timeout: float = 3.0) -> tuple[bytes, str, int, int, int, str]:
        """The newest frame; the first one may take a whole capture."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while self._frame is None:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self._cond.wait(left)
            frame = self._frame
            error = self._error
        if frame is None:
            raise OSError(error or "the screen could not be captured")
        return frame

    def wait_new_frame(self, after_etag: str,
                       timeout: float = 3.0) -> tuple[bytes, str, int, int, int, str]:
        """The next frame whose etag differs from `after_etag` (event driven).

        The WS loop waits here instead of polling: the producer publishes from
        its own thread, so this wakes up the moment a new frame exists. Polling
        with a fixed sleep added up to a full interval of jitter.
        """
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                frame = self._frame
                if frame is not None and frame[5] != after_etag:
                    break
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self._cond.wait(left)
            frame = self._frame
            error = self._error
        if frame is None:
            raise OSError(error or "the screen could not be captured")
        return frame


class FrameProducers:
    """The background producers feeding /api/stream, one per settings combo."""

    IDLE_SECONDS = 5.0

    def __init__(self) -> None:
        """Create the registry with no active producers."""
        self._lock = threading.Lock()
        self._items: dict[tuple, FrameProducer] = {}

    def frame(self, server: "PhonemoteServer", monitor, width: int,
              quality: int, fmt: str) -> FrameProducer:
        """Return the (possibly reused) producer for a settings combo, touched.

        Args:
            server: The owning PhonemoteServer.
            monitor: The monitor index or None for the whole desktop.
            width: Maximum frame width in pixels.
            quality: JPEG quality (ignored for PNG).
            fmt: Output format: "auto", "jpeg" or "png".

        Returns:
            A running FrameProducer for these exact settings.
        """
        key = (monitor, width, quality, fmt)
        with self._lock:
            for old_key, old in list(self._items.items()):
                if not old.is_alive():
                    del self._items[old_key]
            producer = self._items.get(key)
            if producer is None:
                producer = FrameProducer(server, monitor, width, quality, fmt)
                self._items[key] = producer
                producer.start()
            producer.touch()
            return producer

    def stop(self) -> None:
        """Stop every producer and clear the registry."""
        with self._lock:
            items = list(self._items.values())
            self._items.clear()
        for producer in items:
            producer.stop()


# -- WebSocket framing (server side) ----------------------------------------
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def ws_accept_key(client_key: str) -> str:
    """Compute the Sec-WebSocket-Accept value for a client handshake key."""
    digest = hashlib.sha1((client_key + _WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def ws_frame(payload: bytes, opcode: int = 0x2) -> bytes:
    """A single unmasked server-to-client frame (binary by default)."""
    header = bytearray([0x80 | opcode])
    size = len(payload)
    if size < 126:
        header.append(size)
    elif size < 65536:
        header.append(126)
        header += size.to_bytes(2, "big")
    else:
        header.append(127)
        header += size.to_bytes(8, "big")
    return bytes(header) + payload


_CAPTURE_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$b = [System.Windows.Forms.SystemInformation]::VirtualScreen
$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size)
$g.Dispose()
$scale = [Math]::Min(1.0, [Math]::Min(1600.0 / $b.Width, 1600.0 / $b.Height))
if ($scale -lt 1.0) {
    $w = [int]($b.Width * $scale)
    $h = [int]($b.Height * $scale)
    $small = New-Object System.Drawing.Bitmap $w, $h
    $gs = [System.Drawing.Graphics]::FromImage($small)
    $gs.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $gs.DrawImage($bmp, 0, 0, $w, $h)
    $gs.Dispose()
    $bmp.Dispose()
    $bmp = $small
}
$ms = New-Object System.IO.MemoryStream
$bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
$bmp.Dispose()
[Console]::Out.Write([Convert]::ToBase64String($ms.ToArray()))
"""


def _powershell_screenshot() -> bytes:
    """Capture the screen through PowerShell (fallback when GDI capture fails)."""
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-Command", _CAPTURE_SCRIPT],
        capture_output=True,
        timeout=25,
        creationflags=NO_WINDOW,
    )
    if result.returncode != 0 or not result.stdout.strip():
        detail = (result.stderr or b"").decode("utf-8", "replace")[:200]
        raise OSError(f"could not capture the screen: {detail or 'no output'}")
    try:
        return base64.b64decode(result.stdout.strip())
    except (ValueError, TypeError) as exc:
        raise OSError(f"invalid capture: {exc}") from exc


def screenshot_png(monitor: int | None = None, width: int = 1600) -> bytes:
    """Return a PNG of the screen (max width px). Raises OSError on failure."""
    if not IS_WINDOWS:
        raise OSError("capture is only available on Windows")
    try:
        return _gdi_screenshot(width, monitor)
    except ActionError:
        raise
    except (OSError, ctypes.ArgumentError, ValueError):
        if monitor is not None:
            raise OSError("could not capture that monitor")
        return _powershell_screenshot()



# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------

class ActionError(Exception):
    """An action failed with a user-facing message and an HTTP status code."""

    def __init__(self, message: str, code: int = 400) -> None:
        """Create the error.

        Args:
            message: The user-facing error message.
            code: The HTTP status code to return (default 400).
        """
        super().__init__(message)
        self.message = message
        self.code = code


def _int_clamped(value, minimum: int, maximum: int, default: int) -> int:
    """Coerce a value to an int clamped to [minimum, maximum], else default."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, n))


def _url_allowed(url: str, domains: list[str]) -> bool:
    """True when the URL is http/https and matches the allowed-domain allowlist.

    Args:
        url: The URL to open.
        domains: Allowed host patterns (exact or ``*.example.com``); an empty
            list allows any http/https URL.

    Returns:
        True when the URL may be opened.
    """
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    if not domains:
        return True
    host = parts.hostname.lower()
    for pattern in domains:
        pattern = str(pattern).strip().lower()
        if not pattern:
            continue
        if pattern.startswith("*."):
            base = pattern[2:]
            if host == base or host.endswith("." + base):
                return True
        elif host == pattern:
            return True
    return False


def _absolute_position(data: dict) -> tuple[int, int]:
    """Turn (monitor, nx, ny 0..1) into absolute pixels on that monitor."""
    try:
        monitor = int(data.get("monitor", 1))
    except (TypeError, ValueError):
        raise ActionError("invalid monitor")
    mx, my, mw, mh = _monitor_region(monitor)  # 400 if the index does not exist
    try:
        nx = float(data.get("nx"))
        ny = float(data.get("ny"))
    except (TypeError, ValueError):
        raise ActionError("invalid coordinates (nx, ny)")
    if not (0.0 <= nx <= 1.0 and 0.0 <= ny <= 1.0):
        raise ActionError("coordinates out of range (0..1)")
    x = mx + min(mw - 1, max(0, int(round(nx * (mw - 1)))))
    y = my + min(mh - 1, max(0, int(round(ny * (mh - 1)))))
    return x, y


def media_action(key: str) -> str:
    """Send a media key (play/pause, next, volume, ...) or raise ActionError.

    Args:
        key: A key from MEDIA_KEYS.

    Returns:
        A human-readable message.

    Raises:
        ActionError: When the key is unknown.
    """
    vk = MEDIA_KEYS.get(key)
    if vk is None:
        raise ActionError(f"unknown media key: {key}")
    if is_dry_run():
        return f"[dry-run] key {key}"
    _press_vk(vk)
    return f"key {key} sent"


def open_url_action(url: str, domains: list[str]) -> str:
    """Open a URL in the default browser after checking the allowlist.

    Args:
        url: The URL to open.
        domains: Allowed host patterns; see _url_allowed.

    Returns:
        A human-readable message.

    Raises:
        ActionError: When the URL is missing or not allowed.
    """
    if not isinstance(url, str) or not url.strip():
        raise ActionError("missing url")
    url = url.strip()
    if not _url_allowed(url, domains):
        raise ActionError("url not allowed (http/https and authorized domains only)")
    if is_dry_run():
        return f"[dry-run] open {url[:120]}"
    os.startfile(url)  # noqa: S606 - opens the default browser
    return f"opening {url[:120]}"


def open_app_action(ident: str, apps: list[dict]) -> str:
    """Launch a configured app by id (detached, no console window).

    Args:
        ident: The app id from the config.
        apps: The configured apps list.

    Returns:
        A human-readable message.

    Raises:
        ActionError: When the app is unknown or its executable is missing.
    """
    app = next((a for a in apps if a.get("id") == ident), None)
    if app is None:
        raise ActionError(f"unknown app: {ident} (check 'apps' in config.json)")
    path = str(app.get("path") or "")
    if not path:
        raise ActionError("the app has no path")
    if os.path.isabs(path):
        if not os.path.isfile(path):
            raise ActionError(f"executable not found for {app.get('name')}")
        command = [path]
    else:
        if not shutil.which(path):
            raise ActionError(f"cannot find the executable {path}")
        command = [path]
    arguments = app.get("arguments") or []
    if not isinstance(arguments, list):
        arguments = []
    if is_dry_run():
        return f"[dry-run] open {app.get('name')}"
    subprocess.Popen(
        command + [str(a) for a in arguments],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=0x00000008 if IS_WINDOWS else 0,  # DETACHED_PROCESS
    )
    return f"opening {app.get('name')}"


def power_action(action: str, cfg: dict, power_state: PowerState, data: dict) -> str:
    """Run a power action (shutdown/restart/sleep/lock/sign out).

    Enforces safe mode and the confirm flag, schedules a timed shutdown/restart
    and falls back to hibernate when suspend is unavailable.

    Args:
        action: The power action name.
        cfg: The loaded config dict.
        power_state: The PowerState tracking a pending shutdown/restart.
        data: The action request body.

    Returns:
        A human-readable message.

    Raises:
        ActionError: When safe mode blocks the action, confirm is missing, or
            the action is unknown.
    """
    if cfg.get("safe_mode"):
        raise ActionError("safe mode is active: power action blocked", 403)
    confirmed = data.get("confirm") is True
    if action in ("shutdown", "restart", "sleep", "sign_out") and not confirmed:
        raise ActionError("missing confirm:true for this action", 400)
    seconds = _int_clamped(data.get("seconds"), 1, 300, int(cfg.get("shutdown_seconds", 20)))

    if is_dry_run():
        if action in ("shutdown", "restart"):
            power_state.schedule(action, seconds)
        return f"[dry-run] {action}"

    if action == "shutdown":
        run_command(["shutdown", "/s", "/t", str(seconds), "/c", "Remote shutdown (Phonemote)"])
        power_state.schedule("shutdown", seconds)
        return f"shutting down in {seconds} s"
    if action == "restart":
        run_command(["shutdown", "/r", "/t", str(seconds), "/c", "Remote restart (Phonemote)"])
        power_state.schedule("restart", seconds)
        return f"restarting in {seconds} s"
    if action == "sleep":
        result = run_command(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], timeout=10)
        if result.returncode != 0:
            # Non-interactive sessions (scheduled task, service) cannot suspend
            # through SetSuspendState: hibernate instead (documented fallback).
            run_command(["shutdown", "/h"])
        return "sleeping"
    if action == "sign_out":
        run_command(["shutdown", "/l"])
        return "signing out"
    if action == "lock":
        run_command(["rundll32.exe", "user32.dll,LockWorkStation"], timeout=10)
        return "locked"
    raise ActionError(f"unknown power action: {action}")


def execute_action(action: str, data: dict, cfg: dict, power_state: PowerState,
                   screenshot, focus_helper=None) -> dict:
    """Dispatch an action and return {'message': str} or raise ActionError."""
    if not isinstance(data, dict):
        raise ActionError("invalid body")
    if action in ("shutdown", "restart", "sleep", "sign_out"):
        return {"message": power_action(action, cfg, power_state, data)}
    if action == "lock":
        return {"message": power_action(action, cfg, power_state, data)}
    if action == "cancel_shutdown":
        if is_dry_run():
            existed = power_state.cancel()
            if not existed:
                raise ActionError("no shutdown is pending")
            return {"message": "[dry-run] shutdown cancelled"}
        if not power_state.cancel():
            raise ActionError("no shutdown is pending")
        result = run_command(["shutdown", "/a"])
        if result.returncode not in (0, 1116):
            raise ActionError("Windows could not cancel the shutdown")
        return {"message": "shutdown cancelled"}
    if action == "media":
        return {"message": media_action(str(data.get("key", "")))}
    if action == "open_url":
        return {"message": open_url_action(data.get("url"), cfg.get("allowed_domains") or [])}
    if action == "open_app":
        return {"message": open_app_action(str(data.get("app", "")), cfg.get("apps") or [])}
    if action == "screenshot":
        monitor = None
        if data.get("monitor") not in (None, "", 0, "all"):
            try:
                monitor = int(data.get("monitor"))
            except (TypeError, ValueError):
                raise ActionError("invalid monitor")
            _monitor_region(monitor)  # raises 400 when the index does not exist
        width = _int_clamped(data.get("width"), 320, 1600, 1600)
        png = screenshot(monitor, width)
        return {"message": "screenshot sent", "png_base64": base64.b64encode(png).decode("ascii")}
    if action == "move_mouse":
        dx = _int_clamped(data.get("dx"), -3000, 3000, 0)
        dy = _int_clamped(data.get("dy"), -3000, 3000, 0)
        if is_dry_run():
            _DRY_CURSOR["x"] += dx
            _DRY_CURSOR["y"] += dy
            _clamp_dry_cursor()
            return {"message": f"[dry-run] mouse {dx},{dy}"}
        _move_cursor_relative(dx, dy)
        return {"message": f"mouse moved {dx},{dy}"}
    if action == "scroll_start":
        dy = _int_clamped(data.get("dy"), -2000, 2000, 0)
        if dy == 0:
            raise ActionError("dy cannot be 0")
        speed = _int_clamped(data.get("speed"), 1, 10, 5)
        return start_smooth_scroll(1 if dy > 0 else -1, speed)
    if action == "scroll_stop":
        info = stop_smooth_scroll()
        return {"message": "smooth scroll stopped", **info}
    if action == "scroll":
        dy = _int_clamped(data.get("dy"), -2000, 2000, 0)
        if dy == 0:
            raise ActionError("dy cannot be 0")
        if is_dry_run():
            return {"message": f"[dry-run] scroll {dy}"}
        _wheel(dy)
        return {"message": f"scroll {dy}"}
    if action in ("mouse_down", "mouse_up"):
        button = str(data.get("button", "left"))
        if button not in MOUSE_BUTTONS:
            raise ActionError("invalid button")
        down, up = MOUSE_BUTTONS[button]
        if is_dry_run():
            return {"message": f"[dry-run] mouse {action} {button}"}
        _mouse_event(down if action == "mouse_down" else up)
        return {"message": f"mouse {action} {button}"}
    if action == "click":
        button = str(data.get("button", "left"))
        if button not in MOUSE_BUTTONS:
            raise ActionError("invalid button")
        down, up = MOUSE_BUTTONS[button]
        if is_dry_run():
            return {"message": f"[dry-run] click {button}"}
        _mouse_event(down)
        _mouse_event(up)
        return {"message": f"click {button}"}
    if action == "double_click":
        button = str(data.get("button", "left"))
        if button not in MOUSE_BUTTONS:
            raise ActionError("invalid button")
        down, up = MOUSE_BUTTONS[button]
        if is_dry_run():
            return {"message": f"[dry-run] double click {button}"}
        for _ in range(2):
            _mouse_event(down)
            _mouse_event(up)
            time.sleep(0.05)  # well below the Windows double-click threshold
        return {"message": f"double click {button}"}
    if action in ("move_mouse_at", "click_at", "mouse_down_at", "mouse_up_at"):
        x, y = _absolute_position(data)
        button = str(data.get("button", "left"))
        if button not in MOUSE_BUTTONS:
            raise ActionError("invalid button")
        if is_dry_run():
            _DRY_CURSOR["x"], _DRY_CURSOR["y"] = x, y
            return {"message": f"[dry-run] {action} {button} at {x},{y}"}
        _move_cursor_abs(x, y)
        if action != "move_mouse_at":
            down, up = MOUSE_BUTTONS[button]
            if action == "click_at":
                _mouse_event(down)
                _mouse_event(up)
            elif action == "mouse_down_at":
                _mouse_event(down)
            else:
                _mouse_event(up)
        return {"message": f"{action} {button} at {x},{y}"}
    if action == "key":
        name = str(data.get("key", "")).strip().lower()
        if name in COMBOS:
            combo_vk, modifier = COMBOS[name]
            if is_dry_run():
                return {"message": f"[dry-run] key {name}"}
            _press_combo(combo_vk, modifier)
            return {"message": f"key {name}"}
        vk = SPECIAL_KEYS.get(name)
        if vk is None:
            raise ActionError(f"unknown key: {name or '(empty)'}")
        if is_dry_run():
            return {"message": f"[dry-run] key {name}"}
        _press_vk(vk)
        return {"message": f"key {name}"}
    if action == "alt_tab":
        if is_dry_run():
            return {"message": "[dry-run] alt+tab"}
        _alt_tab()
        return {"message": "alt+tab"}
    if action == "win_tab":
        if is_dry_run():
            return {"message": "[dry-run] win+tab"}
        _win_tab()
        return {"message": "win+tab"}
    if action == "set_edit":
        text = data.get("text")
        if not isinstance(text, str):
            raise ActionError("missing text")
        if len(text) > 4000:
            raise ActionError("text too long (max 4000)")
        caret = data.get("caret")
        if caret is not None:
            if isinstance(caret, bool) or not isinstance(caret, int):
                raise ActionError("invalid caret")
            if caret < 0 or caret > 4000:
                raise ActionError("invalid caret")
        if is_dry_run():
            return {"message": f"[dry-run] set_edit {len(text)} characters"}
        if focus_helper is None:
            raise ActionError("not_writable", 409)
        try:
            result = focus_helper.set_edit(text, caret)
        except Exception as exc:  # noqa: BLE001 - the phone falls back to keys
            raise ActionError("not_writable", 409) from exc
        if not result.get("ok"):
            raise ActionError(str(result.get("error") or "not_writable"), 409)
        return {"message": "field updated"}
    if action == "type_text":
        text = data.get("text")
        if not isinstance(text, str) or not text:
            raise ActionError("missing text")
        if len(text) > 500:
            raise ActionError("text too long (max 500)")
        if is_dry_run():
            return {"message": f"[dry-run] type {len(text)} characters"}
        _type_text(text)
        return {"message": "text typed"}
    raise ActionError(f"unknown action: {action}")


# ---------------------------------------------------------------------------
# HTTP server
# ---------------------------------------------------------------------------

class PhonemoteServer(ThreadingHTTPServer):
    """The HTTP server: owns config, power state, updates, limits and streams."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, cfg: dict,
                 config_path: Path = CONFIG_PATH) -> None:
        """Bind the server and set up state, update checks and frame producers.

        Args:
            address: The (host, port) tuple to bind.
            handler: The request handler class (PhonemoteHandler).
            cfg: The loaded config dict.
            config_path: Where to persist config changes (away mode, token).
        """
        super().__init__(address, handler)
        self.cfg = cfg
        self.config_path = config_path
        self.power = PowerState()
        self.updates = updates.UpdateChecker(
            VERSION,
            repo=str(cfg.get("update_repo") or updates.DEFAULT_REPO),
            enabled=bool(cfg.get("check_updates", True)),
            feed_fetcher=updates.fetch_latest_feed,
        )
        self.push = updates.PushWatcher(
            on_message=self._on_push_message,
            on_fallback=self.refresh_updates,
            server=str(cfg.get("notify_server") or updates.DEFAULT_NOTIFY_SERVER),
            topic=str(cfg.get("notify_topic") or updates.DEFAULT_NOTIFY_TOPIC),
            enabled=(bool(cfg.get("check_updates", True))
                     and bool(cfg.get("notify_push", True))),
        )
        self._limits: dict[tuple[str, str], collections.deque] = {}
        self._limits_lock = threading.Lock()
        self._auth_failures: dict[str, collections.deque] = {}
        self._screenshot_cache: dict[object, dict] = {}
        self._screenshot_lock = threading.Lock()
        self._status_cache: dict | None = None
        self._status_time = 0.0
        self._status_lock = threading.Lock()
        self._away_cache: dict = {}
        self._away_time = 0.0
        self._away_lock = threading.Lock()
        self.producers = FrameProducers()
        self.tray_disabled = False
        self.focus_enabled = bool(cfg.get("auto_keyboard", True))
        self.focus = (focus.FocusHelper(BUNDLE_DIR / "focus_helper.ps1")
                      if self.focus_enabled and not is_dry_run() else None)
        if self.focus is not None:
            # Warm the helper up: the very first UIA query of a fresh process
            # takes ~700 ms, warm queries take ~10 ms.
            threading.Thread(target=self._warm_focus, daemon=True).start()

    def _warm_focus(self) -> None:
        """Pre-warm the UIA focus helper in a background thread (best effort)."""
        try:
            if self.focus is not None:
                self.focus.query()
        except Exception:  # noqa: BLE001 - UIA is best effort only
            pass

    # -- focused text field -------------------------------------------------
    def keyboard_info(self) -> dict | None:
        """What the focused control contains, or None when UIA cannot answer."""
        if not self.focus_enabled:
            return None
        if is_dry_run():
            return focus.dry_focus_info()
        if self.focus is None:
            return None
        try:
            return self.focus.query()
        except Exception:  # noqa: BLE001 - never break the click because of UIA
            return None

    def server_close(self) -> None:
        """Stop the producers and focus helper, then close the socket."""
        helper, self.focus = self.focus, None
        self.producers.stop()
        super().server_close()
        if helper is not None:
            try:
                helper.stop()
            except Exception:  # noqa: BLE001
                pass

    # -- update notifications ---------------------------------------------
    def refresh_updates(self) -> None:
        """Re-read the release feed (cheap: no REST API, no rate limit)."""
        try:
            self.updates.refresh_from_feed()
        except Exception:  # noqa: BLE001 - best effort only
            pass

    def _on_push_message(self, message: str) -> None:
        """Handle a push hint by re-reading the release feed in the background."""
        # The broker message is only a hint; the feed confirms the version.
        threading.Thread(target=self.refresh_updates, daemon=True).start()

    # -- rate limit ---------------------------------------------------------
    def allow_request(self, ip: str, pointer: bool = False, stream: bool = False) -> bool:
        """General limit (config), plus a higher separate one for pointer and stream."""
        if stream:
            cap = max(1, int(self.cfg.get("stream_requests_per_minute", 3600)))
            key = (ip, "f")
        elif pointer:
            cap = 6000
            key = (ip, "p")
        else:
            cap = max(1, int(self.cfg.get("requests_per_minute", 600)))
            key = (ip, "g")
        now = time.time()
        with self._limits_lock:
            queue = self._limits.setdefault(key, collections.deque())
            while queue and now - queue[0] > 60:
                queue.popleft()
            if len(queue) >= cap:
                return False
            queue.append(now)
            return True

    # -- wrong-token throttling ---------------------------------------------
    def note_bad_token(self, ip: str) -> bool:
        """Record one wrong token; return False once the address is throttled."""
        now = time.time()
        with self._limits_lock:
            queue = self._auth_failures.setdefault(ip, collections.deque())
            while queue and now - queue[0] > 60:
                queue.popleft()
            if len(queue) >= AUTH_FAILURES_PER_MINUTE:
                return False
            queue.append(now)
            return True

    def clear_bad_tokens(self, ip: str) -> None:
        """Forget the wrong-token count for an address after a success."""
        with self._limits_lock:
            self._auth_failures.pop(ip, None)

    # -- screenshot cached for 1 s (per monitor and size) -------------------
    def screenshot(self, monitor: int | None = None, width: int = 1600) -> bytes:
        """Return a PNG of the screen, cached for 1 s per monitor and size.

        Args:
            monitor: The monitor index, or None for the whole desktop.
            width: Maximum PNG width in pixels.

        Returns:
            The PNG bytes.
        """
        key: object = (monitor if monitor is not None else "all", width)
        with self._screenshot_lock:
            entry = self._screenshot_cache.get(key)
            if entry and time.time() - entry["t"] < 1.0 and entry["png"]:
                return entry["png"]
            png = screenshot_png(monitor, width)
            self._screenshot_cache[key] = {"t": time.time(), "png": png}
            return png

    # -- /api/status cached for 2 s -----------------------------------------
    STATUS_TTL = 2.0

    # -- away mode ----------------------------------------------------------
    def away_state(self, force: bool = False) -> dict:
        """Current away-mode configuration and the link the phone should use."""
        with self._away_lock:
            if (not force and self._away_cache
                    and time.monotonic() - self._away_time < 5):
                return self._away_cache
        state = away_info(self.cfg, self.server_address[1])
        with self._away_lock:
            self._away_cache = state
            self._away_time = time.monotonic()
        return state

    def set_away(self, enabled: bool, url: str | None = None) -> dict:
        """Turn away mode on/off and persist it in config.json."""
        self.cfg["away_mode"] = bool(enabled)
        if url is not None:
            self.cfg["away_url"] = str(url).strip()
        write_config(self.cfg, self.config_path)
        self.invalidate_status()
        return self.away_state(force=True)

    def status_snapshot(self, force: bool = False) -> dict:
        """The full status, recomputed at most once every two seconds.

        Enumerating the windows costs ~8 ms and the phone polls every 5 s, so
        a short cache is invisible while keeping the desktop queries off the
        critical path. `/api/status?fresh=1` bypasses it.
        """
        with self._status_lock:
            if (not force and self._status_cache is not None
                    and time.monotonic() - self._status_time < self.STATUS_TTL):
                return self._status_cache
        self.power.clear_if_expired()
        value = full_status(self.cfg, self.power, self.updates)
        value["away"] = self.away_state()
        with self._status_lock:
            self._status_cache = value
            self._status_time = time.monotonic()
        return value

    def invalidate_status(self) -> None:
        """Mark the cached status stale after anything that changes the PC."""
        with self._status_lock:
            self._status_cache = None


class PhonemoteHandler(BaseHTTPRequestHandler):
    """Routes HTTP requests to the API, the mirror WebSocket and static files."""

    server_version = "Phonemote/" + VERSION
    protocol_version = "HTTP/1.1"

    # -- helpers ------------------------------------------------------------
    def log_message(self, format: str, *args) -> None:  # keep the console quiet
        """Suppress the default per-request stderr logging."""
        pass

    def _respond(self, status: int, body: bytes, mime: str,
                 extras: dict | None = None, cache: str = "no-store") -> None:
        """Send a full response with security headers and (optionally) a body.

        Args:
            status: The HTTP status code.
            body: The response body bytes.
            mime: The Content-Type value.
            extras: Extra headers to include.
            cache: The Cache-Control value.
        """
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)
        for key, value in (extras or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    def _if_none_match(self, etag: str) -> bool:
        """True when the request's If-None-Match matches ``etag`` (or is "*")."""
        header = (self.headers.get("If-None-Match") or "").strip()
        return header in ('"%s"' % etag, etag, "*")

    def _json(self, status: int, data: dict) -> None:
        """Send a JSON response built from a dict."""
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._respond(status, body, "application/json; charset=utf-8")

    def _error(self, code: int, message: str) -> None:
        """Send a JSON error envelope ({"ok": false, ...})."""
        self._json(code, {"ok": False, "code": code, "error": message})

    def _client_ip(self) -> str:
        """Return the client's IP address, or "?" when unknown."""
        return self.client_address[0] if self.client_address else "?"

    def _is_local(self) -> bool:
        """True when the client is on loopback."""
        return is_loopback(self._client_ip())

    def _away_blocked(self, path: str) -> bool:
        """Refuse clients from outside the LAN while away mode is off."""
        if path == "/api/health":
            return False
        if is_lan_address(self._client_ip()):
            return False
        if self.server.cfg.get("away_mode"):
            return False
        if path.startswith("/api/"):
            self._error(403, "away mode is off: this link only works on the "
                             "local network")
        else:
            self._error(403, "away mode is off: open Phonemote on the PC, or "
                             "turn on Away mode there")
        return True

    def _query(self) -> dict:
        """Parse the query string into a dict (last value wins per key)."""
        parts = urllib.parse.urlsplit(self.path)
        return {k: v[-1] for k, v in urllib.parse.parse_qs(parts.query).items()}

    def _path(self) -> str:
        """Return the path component of the request URL."""
        return urllib.parse.urlsplit(self.path).path

    def _token_valid(self) -> bool:
        """True when the request's token matches the configured one (constant time)."""
        expected = str(self.server.cfg.get("token") or "")
        received = self.headers.get("X-Token") or self._query().get("t") or ""
        if not expected:
            return False
        return hmac.compare_digest(received.encode("utf-8"), expected.encode("utf-8"))

    def _authorized(self, path: str) -> bool:
        """Check auth for a route: health and static pass, /api needs a token.

        Args:
            path: The request path.

        Returns:
            False (after sending an error) when the request is rejected; True
            when it may proceed.
        """
        if path == "/api/health":
            return True
        if not path.startswith("/api/"):
            return True
        if self._token_valid():
            self.server.clear_bad_tokens(self._client_ip())
            return True
        if not self.server.note_bad_token(self._client_ip()):
            self._error(429, "too many wrong tokens, wait a minute")
            return False
        self._error(401, "invalid token")
        return False

    # -- GET ----------------------------------------------------------------
    def _requested_monitor(self) -> int | None:
        """Parse the monitor query parameter into a 1-based index, or None.

        Returns:
            The monitor index, or None for the whole desktop.

        Raises:
            ActionError: When the value is invalid or the monitor does not exist.
        """
        raw = (self._query().get("monitor") or "").strip().lower()
        if raw in ("", "all", "0"):
            return None
        try:
            number = int(raw)
        except ValueError:
            raise ActionError("invalid monitor")
        available = len(monitor_regions())
        if not (1 <= number <= available):
            raise ActionError(f"monitor does not exist (there are {available})")
        return number

    def do_GET(self) -> None:
        """Dispatch GET requests to the API routes, the mirror WS and static files."""
        path = self._path()
        if self._away_blocked(path):
            return
        if not self._authorized(path):
            return
        if path.startswith("/api/") and path != "/api/stream" and not self.server.allow_request(self._client_ip()):
            self._error(429, "too many requests, wait a moment")
            return

        try:
            if path == "/api/health":
                self._json(200, {"ok": True, "version": VERSION})
            elif path == "/api/status":
                force = (self._query().get("fresh") or "").strip().lower()
                self._json(200, self.server.status_snapshot(
                    force=force in ("1", "true", "yes")))
            elif path == "/api/update":
                force = (self._query().get("force") or "").strip().lower()
                self._json(200, {"ok": True,
                                 **self.server.updates.check(force=force in ("1", "true", "yes"))})
            elif path == "/api/focus":
                info = self.server.keyboard_info()
                self._json(200, {"ok": True,
                                 "keyboard": info or dict(focus._EMPTY)})
            elif path == "/api/screenshot":
                monitor = self._requested_monitor()
                width = _int_clamped(self._query().get("width"), 320, 1600, 1600)
                png = self.server.screenshot(monitor, width)
                self._respond(200, png, "image/png",
                              {"X-Monitors": str(len(monitor_regions()))})
            elif path == "/api/mirror/ws":
                self._handle_mirror_ws()
                return
            elif path == "/api/stream":
                if not self.server.allow_request(self._client_ip(), stream=True):
                    self._error(429, "too many frames, wait a moment")
                    return
                raw = (self._query().get("monitor") or "").strip().lower()
                if raw in ("", "all", "0"):
                    monitor = 1 if monitor_regions() else None
                else:
                    monitor = self._requested_monitor()
                width = _int_clamped(self._query().get("width"), 320, 1920,
                                     int(self.server.cfg.get("stream_width", 1280)))
                quality = _int_clamped(self._query().get("quality"), 30, 95,
                                       int(self.server.cfg.get("stream_quality", 70)))
                fmt = (self._query().get("format") or "auto").strip().lower()
                if fmt not in ("auto", "jpeg", "png"):
                    raise ActionError("invalid format (auto, jpeg or png)")
                producer = None
                if bool(self.server.cfg.get("stream_producer", True)):
                    producer = self.server.producers.frame(
                        self.server, monitor, width, quality, fmt)
                try:
                    if producer is not None:
                        body, mime, f_width, f_height, ms, etag = producer.wait_frame(3.0)
                    else:
                        body, mime, f_width, f_height, ms = stream_frame(
                            monitor, width, quality, fmt)
                        etag = hashlib.blake2b(body, digest_size=8).hexdigest()
                except OSError:
                    raise ActionError("could not capture the screen", 500)
                headers = {
                    "X-Monitors": str(len(monitor_regions())),
                    "X-Frame": f"{f_width}x{f_height}",
                    "X-Capture-Time": str(ms),
                    "X-Frame-Bytes": str(len(body)),
                    "ETag": '"%s"' % etag,
                }
                if self._if_none_match(etag):
                    # The screen did not change: no image, no decoding, no paint.
                    self.send_response(304)
                    for key, value in headers.items():
                        self.send_header(key, value)
                    self.send_header("Content-Length", "0")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    return
                self._respond(200, body, mime, headers)
            elif path == "/api/qr":
                url = (self._query().get("url") or "").strip()
                if not url:
                    url = access_url(self.server.cfg, self.server.server_address[1])
                elif not url.lower().startswith(("http://", "https://")):
                    raise ActionError("url must start with http:// or https://")
                try:
                    drawing = qr.svg(url, "M", scale=8, border=4)
                except qr.QRError:
                    drawing = qr.svg(url, "L", scale=8, border=4)
                self._respond(200, drawing.encode("utf-8"),
                              "image/svg+xml; charset=utf-8")
            elif path.startswith("/api/"):
                self._error(404, "unknown api route")
            else:
                self._serve_static(path)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except ActionError as exc:
            self._error(exc.code, exc.message)
        except Exception as exc:  # noqa: BLE001 - never break the server
            AUDIT.record(self._client_ip(), "GET " + path, False, repr(exc))
            self._error(500, "internal server error")

    # -- WebSocket mirror ---------------------------------------------------
    def _handle_mirror_ws(self) -> None:
        """Stream the newest frame over one WebSocket instead of one HTTP GET.

        The HTTP endpoint costs a connection round trip and headers per frame;
        a WebSocket removes that overhead and lets the server push a frame as
        soon as the producer has a new one (30 fps ceiling from stream_fps).
        Only changed frames are sent. `/api/stream` stays as the fallback.
        """
        if "websocket" not in (self.headers.get("Upgrade") or "").lower():
            self._error(400, "expected a WebSocket upgrade")
            return
        client_key = (self.headers.get("Sec-WebSocket-Key") or "").strip()
        if not client_key:
            self._error(400, "missing Sec-WebSocket-Key")
            return
        # Browsers always send Origin on WebSockets, so a page from another site
        # cannot keep a mirror open even if it somehow learned the token.
        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            parsed = urllib.parse.urlsplit(origin)
            host = (self.headers.get("Host") or "").strip().lower()
            if (parsed.scheme not in ("http", "https")
                    or not parsed.netloc
                    or parsed.netloc.lower() != host):
                self._error(403, "cross-origin websocket refused")
                return
        if not self.server.allow_request(self._client_ip(), stream=True):
            self._error(429, "too many frames, wait a moment")
            return
        try:
            raw = (self._query().get("monitor") or "").strip().lower()
            if raw in ("", "all", "0"):
                monitor = 1 if monitor_regions() else None
            else:
                monitor = self._requested_monitor()
        except ActionError as exc:
            self._error(exc.code, exc.message)
            return
        width = _int_clamped(self._query().get("width"), 320, 1920,
                             int(self.server.cfg.get("stream_width", 1280)))
        quality = _int_clamped(self._query().get("quality"), 30, 95,
                               int(self.server.cfg.get("stream_quality", 70)))
        fmt = (self._query().get("format") or "auto").strip().lower()
        if fmt not in ("auto", "jpeg", "png"):
            self._error(400, "invalid format (auto, jpeg or png)")
            return

        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", ws_accept_key(client_key))
        self.end_headers()
        self.close_connection = True

        producer = self.server.producers.frame(self.server, monitor, width,
                                               quality, fmt)
        try:
            wanted_fps = int(self._query().get("fps") or
                             self.server.cfg.get("stream_fps", 30) or 30)
        except (TypeError, ValueError):
            wanted_fps = 30
        min_interval = 1.0 / max(1, min(60, wanted_fps))
        closed = threading.Event()
        write_lock = threading.Lock()

        def read_controls() -> None:
            """Consume client frames (close/ping) so the socket never blocks."""
            try:
                while not closed.is_set():
                    header = self.rfile.read(2)
                    if len(header) < 2:
                        break
                    opcode = header[0] & 0x0F
                    masked = bool(header[1] & 0x80)
                    length = header[1] & 0x7F
                    if length == 126:
                        length = int.from_bytes(self.rfile.read(2), "big")
                    elif length == 127:
                        length = int.from_bytes(self.rfile.read(8), "big")
                    mask = self.rfile.read(4) if masked else b"\x00" * 4
                    payload = bytearray(self.rfile.read(length)) if length else bytearray()
                    for index in range(len(payload)):
                        payload[index] ^= mask[index % 4]
                    if opcode == 0x8:  # close
                        break
                    if opcode == 0x9:  # ping
                        with write_lock:
                            self.wfile.write(ws_frame(bytes(payload), 0xA))
                            self.wfile.flush()
            except (OSError, ValueError):
                pass
            finally:
                closed.set()

        threading.Thread(target=read_controls, daemon=True).start()
        last_etag = ""
        last_sent = 0.0
        skipped = 0
        try:
            while not closed.is_set():
                # Keep the producer awake: it stops after 5 s without touches,
                # and a silent producer would freeze the stream (no new frames).
                producer.touch()
                # Pace from the last frame we actually sent: wait out the rest
                # of the interval and then take the newest frame. Sleeping
                # before fetching (rather than dropping frames after the fact)
                # keeps a stable cadence at the fps the phone asked for.
                if last_sent:
                    wait = last_sent + min_interval - time.monotonic()
                    if wait > 0:
                        time.sleep(wait)
                try:
                    body, _mime, _w, _h, _ms, etag = producer.wait_new_frame(
                        last_etag, 3.0)
                except OSError:
                    break
                if etag == last_etag:
                    time.sleep(0.002)
                    continue
                now = time.monotonic()
                if now - last_sent < min_interval:
                    # The frame arrived a little early: hold it back (instead of
                    # dropping it and fetching again, which skipped one frame and
                    # cost a whole extra interval) and send it on time.
                    time.sleep(min_interval - (now - last_sent))
                # A slow phone (mobile data, Tailscale, a congested Wi-Fi) must
                # not accumulate frames: TCP would queue them and the video
                # would drift seconds behind. If the socket cannot take this
                # frame right now, drop it and send the newest one later.
                try:
                    _r, writable, _x = select.select([], [self.connection], [], 0.05)
                except (OSError, ValueError):
                    break
                if not writable:
                    skipped += 1
                    time.sleep(0.002)
                    continue
                try:
                    with write_lock:
                        self.wfile.write(ws_frame(body))
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError,
                        ConnectionAbortedError, OSError):
                    break
                last_etag = etag
                last_sent = time.monotonic()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            if skipped:
                AUDIT.record(self._client_ip(), "mirror_ws", True,
                             f"dropped {skipped} frames to a slow client")
            closed.set()

    # -- desktop window -----------------------------------------------------
    def _handle_gui_show(self) -> None:
        """Raise the desktop window of a running instance (localhost only).

        A second launch of the app calls this so the Start menu brings back a
        window that was closed; it needs no token because it cannot do anything
        but show a window, and only this machine may call it.
        """
        if not self._is_local():
            self._error(403, "only this PC can open the window")
            return
        request_show = getattr(self.server, "gui_show_request", None)
        if request_show is None:
            self._error(409, "this instance has no window (started in console mode)")
            return
        request_show()
        self._json(200, {"ok": True})

    # -- POST ---------------------------------------------------------------
    def do_POST(self) -> None:
        """Handle /api/gui/show and /api/action POST requests."""
        path = self._path()
        if self._away_blocked(path):
            return
        if path == "/api/gui/show":
            self._handle_gui_show()
            return
        if not self._authorized(path):
            return
        if path != "/api/action":
            self._error(404, "unknown api route")
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 64 * 1024:
                raise ValueError("invalid body")
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
        except (ValueError, UnicodeDecodeError) as exc:
            self._error(400, f"invalid json: {exc}")
            return

        action = str(data.get("action", "")).strip()
        ip = self._client_ip()
        try:
            if not self.server.allow_request(ip, pointer=action in POINTER_ACTIONS):
                self._error(429, "too many requests, wait a moment")
                return
            if action not in AVAILABLE_ACTIONS:
                raise ActionError(f"unknown action: {action or '(empty)'}")
            result = execute_action(action, data, self.server.cfg,
                                    self.server.power, self.server.screenshot,
                                    self.server.focus)
            self.server.invalidate_status()
            AUDIT.record(ip, action, True, result.get("message", ""))
            if (self.server.focus_enabled
                    and wants_keyboard(action, data)):
                info = self.server.keyboard_info()
                if info is not None:
                    result["keyboard"] = info
            self._json(200, {"ok": True, **result})
        except ActionError as exc:
            AUDIT.record(ip, action or "?", False, exc.message)
            self._error(exc.code, exc.message)
        except subprocess.TimeoutExpired:
            AUDIT.record(ip, action, False, "timeout")
            self._error(500, "the action took too long")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as exc:  # noqa: BLE001
            AUDIT.record(ip, action, False, repr(exc))
            self._error(500, f"could not execute: {type(exc).__name__}")

    # -- static files -------------------------------------------------------
    def _serve_static(self, path: str) -> None:
        """Serve a static file from STATIC_DIR, with ETag, gzip and safe paths."""
        relative = urllib.parse.unquote(path.lstrip("/")) or "index.html"
        if "\x00" in relative:
            self._error(404, "not found")
            return
        target = (STATIC_DIR / relative).resolve()
        try:
            target.relative_to(STATIC_DIR.resolve())
        except ValueError:
            self._error(404, "not found")
            return
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file() or target.suffix.lower() not in STATIC_EXTENSIONS:
            self._error(404, "not found")
            return
        try:
            content = target.read_bytes()
        except OSError:
            self._error(404, "not found")
            return
        mime = MIME_TYPES.get(target.suffix.lower(), "application/octet-stream")
        etag = hashlib.blake2b(content + VERSION.encode("utf-8"),
                               digest_size=8).hexdigest()
        extras = {
            "Service-Worker-Allowed": "/",
            "ETag": '"%s"' % etag,
            "Vary": "Accept-Encoding",
        }
        if self._if_none_match(etag):
            self.send_response(304)
            for key, value in extras.items():
                self.send_header(key, value)
            for key, value in SECURITY_HEADERS.items():
                self.send_header(key, value)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "public, max-age=300")
            self.end_headers()
            return
        # The phone has to download the UI after every update; gzip makes the
        # ~200 KB of HTML/CSS/JS a third of that, and the 5 min cache keeps the
        # files from being re-fetched on every visit.
        if ("gzip" in (self.headers.get("Accept-Encoding") or "")
                and len(content) > 1024
                and target.suffix.lower() in STATIC_COMPRESSIBLE):
            content = gzip.compress(content, 6)
            extras["Content-Encoding"] = "gzip"
        self._respond(200, content, mime, extras,
                      cache="public, max-age=300")

    def do_HEAD(self) -> None:
        """Answer HEAD by running do_GET (bodies are suppressed in _respond)."""
        self.do_GET()


# ---------------------------------------------------------------------------
# Startup
# ---------------------------------------------------------------------------

def create_server(cfg: dict, host: str | None = None, port: int | None = None,
                  config_path: Path = CONFIG_PATH) -> PhonemoteServer:
    """Build and return the PhonemoteServer bound to the configured address.

    Args:
        cfg: The loaded config dict.
        host: Optional host override.
        port: Optional port override.
        config_path: Where config changes are persisted.

    Returns:
        A new PhonemoteServer.
    """
    return PhonemoteServer(
        (host or str(cfg.get("host", "0.0.0.0")), int(port or cfg.get("port", 8765))),
        PhonemoteHandler,
        cfg,
        config_path=config_path,
    )


def _import_gui():
    """Import the desktop-window module, returning None when unavailable."""
    try:
        import gui  # noqa: PLC0415 - imported only when the window is used
        return gui
    except ImportError as exc:  # pragma: no cover - environment dependent
        print(f"[warn] the desktop window is not available ({exc}); using the console")
        return None


def _start_alerts(server: PhonemoteServer, quiet: bool = False) -> None:
    """Start the update warnings (best effort, never fatal)."""
    if not server.cfg.get("check_updates", True):
        return

    def announce_update() -> None:
        """Check for an update and print it when one is available."""
        server.updates.check()
        info = server.updates.snapshot()
        if info["available"] and info["latest"]:
            print(f"  Update available: v{info['latest']} "
                  f"(you have v{VERSION}) -> {info['url'] or 'see the Releases page'}")
            print()

    threading.Thread(target=announce_update, daemon=True).start()
    if server.push.enabled:
        server.push.start()
        if not quiet:
            print(f"  Update alerts: subscribed to {server.push.url}")
            print("  (the release workflow publishes there; if the broker is "
                  "unreachable, the GitHub feed is read every 15 min)")
            print()


def _setup_frozen_stdio() -> None:
    """Give the windowed .exe usable stdout/stderr.

    The packaged app is built without a console, so sys.stdout and sys.stderr
    are None and every print() would fail. Attach to the parent console when
    launching from a terminal (so --console keeps working) and otherwise append
    to phonemote.log next to the executable.
    """
    if not FROZEN or sys.stdout is not None:
        return
    if IS_WINDOWS:
        try:
            if ctypes.windll.kernel32.AttachConsole(-1):
                console = open("CONOUT$", "w", encoding="utf-8", errors="replace")
                sys.stdout = sys.stderr = console
                return
        except (AttributeError, OSError):
            pass
    try:
        fallback = open(ROOT / "phonemote.log", "a", encoding="utf-8")
    except OSError:
        fallback = open(os.devnull, "w", encoding="utf-8")
    sys.stdout = sys.stderr = fallback


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and run the server (or rotate the token and exit).

    Returns:
        The process exit code: 0 on success, 1 when the port cannot be bound.
    """
    _setup_frozen_stdio()
    parser = argparse.ArgumentParser(description="Phonemote: PC remote control")
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true",
                        help="do not run real actions (testing)")
    parser.add_argument("--gui", action="store_true",
                        help="open the desktop window (default in the Windows app)")
    parser.add_argument("--console", action="store_true",
                        help="use the console interface instead of the window")
    parser.add_argument("--background", action="store_true",
                        help="start with the window hidden (used at sign-in)")
    parser.add_argument("--no-tray", action="store_true",
                        help="do not put the icon in the notification area")
    parser.add_argument("--hide-console", action="store_true",
                        help=argparse.SUPPRESS)  # used by the Windows installer at logon
    parser.add_argument("--rotate-token", action="store_true",
                        help="generate a new access token in config.json and exit")
    args = parser.parse_args(argv)

    if args.dry_run:
        os.environ["MANDO_DRY_RUN"] = "1"

    if args.rotate_token:
        token = rotate_token(args.config)
        cfg = load_config(args.config)
        port = int(args.port or cfg.get("port", 8765))
        _notify_user(
            "A new Phonemote access token was generated.\n\n"
            f"Open on this PC:\nhttp://127.0.0.1:{port}/?t={token}\n\n"
            f"From the phone:\n{access_url(cfg, port)}\n\n"
            "Restart Phonemote to use the new link."
        )
        return 0

    cfg = load_config(args.config)
    # The Windows app opens the window; the source folder keeps the console
    # (developers and start.bat); --gui / --console force either one.
    gui_mode = bool(args.gui or args.background or (FROZEN and not args.console))

    if (args.hide_console or gui_mode) and IS_WINDOWS:
        try:
            ctypes.windll.user32.ShowWindow(
                ctypes.windll.kernel32.GetConsoleWindow(), 0)
        except (AttributeError, OSError):
            pass

    if not STATIC_DIR.is_dir():
        print(f"[warn] folder {STATIC_DIR} does not exist; the UI will not be available")

    gui = _import_gui() if gui_mode else None
    if gui is None:
        gui_mode = False

    if gui is not None:
        # Windows allows a second bind on the same port (SO_REUSEADDR), so ask
        # an already running instance first: launching the app again should
        # only bring its window back.
        state = gui.request_show(int(args.port or cfg.get("port", 8765)))
        if state == "shown":
            return 0
        if state == "console":
            print("Phonemote is already running in a console window.")
            print("Close that window before opening the desktop window.")
            return 0

    try:
        server = create_server(cfg, args.host, args.port, args.config)
    except OSError as exc:
        if gui is not None:
            # A second launch of the app should just bring back the window.
            desired_port = int(args.port or cfg.get("port", 8765))
            state = gui.request_show(desired_port)
            if state == "shown":
                return 0
            if state == "console":
                print("Phonemote is already running in a console window.")
                print("Close that window before opening the desktop window.")
                return 0
        print(f"[error] could not listen on {args.host or cfg.get('host')}:"
              f"{args.port or cfg.get('port')} -> {exc}")
        print("        the port may be in use; change 'port' in config.json")
        return 1

    port = server.server_address[1]
    server.tray_disabled = bool(args.no_tray)

    if gui_mode and gui is not None:
        # The server runs in the background; the window owns the main thread.
        threading.Thread(target=server.serve_forever, daemon=True).start()
        _start_alerts(server, quiet=True)
        try:
            return gui.run(server, cfg, port, VERSION, background=args.background)
        finally:
            server.push.stop()
            try:
                server.shutdown()
            except Exception:  # noqa: BLE001 - already stopped
                pass
            server.server_close()

    token = cfg.get("token")
    phone_url = access_url(cfg, port)
    print()
    print("  Phonemote v" + VERSION + " - PC remote control")
    print("  " + "-" * 52)
    print(f"  On this PC:   http://127.0.0.1:{port}/?t={token}")
    print(f"  From phone:   {phone_url}")
    print()
    away = away_info(cfg, port)
    if away.get("url"):
        state = "enabled" if away["enabled"] else "away mode OFF"
        print(f"  From away:    {away['url']}  ({state})")
    print("  Scan this QR code with your phone (or copy the link above):")
    try:
        print(qr.ascii(phone_url, "M", border=1))
    except UnicodeEncodeError:
        print("  (this console cannot draw the QR properly; open the link in a browser)")
    print()
    if cfg.get("safe_mode"):
        print("  Safe mode ACTIVE: shutdown/restart/sleep blocked.")
    if is_dry_run():
        print("  DRY-RUN: real actions are not executed.")
    print("  CTRL+C to stop.")
    print()

    _start_alerts(server)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nGoodbye.")
    finally:
        server.push.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
