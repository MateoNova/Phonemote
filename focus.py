"""Read the focused control through Windows UI Automation (no dependencies).

The packaged app needs to know two things after a left click: is the focus now
in a text field, and what text does that field already contain (so the phone
keyboard can show exactly what is on the PC instead of a shadow of the typed
keys).  UIA is a COM API; instead of pulling a dependency, Phonemote starts a
long-lived Windows PowerShell helper (``focus_helper.ps1``) that answers one
JSON line per request.  Keeping the process alive matters: a fresh PowerShell
plus the first UIA call takes ~1 s, later queries take ~10 ms.

If anything fails (no PowerShell, UIA blocked, timeout, crashed helper) the
feature simply reports nothing and the rest of Phonemote keeps working.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
from pathlib import Path

#: Text fields are truncated to this many characters before going to the phone.
MAX_TEXT = 4000

#: Hide the helper's console window in windowed builds.
_CREATE_NO_WINDOW = 0x08000000

_EMPTY = {
    "editable": False,
    "password": False,
    "control": "",
    "text": "",
    "caret": 0,
    "truncated": False,
    "placeholder": "",
    "can_set_value": False,
}


def powershell_path() -> str | None:
    """Return the Windows PowerShell executable, if this system has one."""
    found = shutil.which("powershell")
    if found:
        return found
    fallback = Path(os.environ.get("SystemRoot", r"C:\Windows")) / (
        r"System32\WindowsPowerShell\v1.0\powershell.exe"
    )
    return str(fallback) if fallback.is_file() else None


def clean_focus_info(raw: object) -> dict:
    """Turn a helper reply into the well-known focus dictionary.

    Unknown or malformed values fall back to "no focused text field"; a
    password field never carries text, whatever the helper said.
    """
    info = dict(_EMPTY)
    if not isinstance(raw, dict):
        return info
    control = raw.get("control")
    if isinstance(control, str):
        info["control"] = control[:64]
    info["password"] = bool(raw.get("password", False))
    editable = bool(raw.get("editable", False))
    info["can_set_value"] = editable and bool(raw.get("can_set_value", editable))
    if info["password"]:
        # Never transmit the content of a password field.
        info["editable"] = editable
        info["can_set_value"] = False
        return info
    info["editable"] = editable
    if not editable:
        return info
    text = raw.get("text")
    if isinstance(text, str):
        info["text"] = text[:MAX_TEXT]
    caret = raw.get("caret")
    if isinstance(caret, int) and caret >= 0:
        info["caret"] = min(caret, MAX_TEXT)
    info["truncated"] = bool(raw.get("truncated", False))
    placeholder = raw.get("placeholder")
    if isinstance(placeholder, str) and placeholder and not info["text"]:
        # Hint text shown by an empty field: never mixed with the real value.
        info["placeholder"] = placeholder[:200]
    return info


class FocusHelper:
    """Long-lived ``powershell -STA`` process that answers UIA queries."""

    def __init__(self, script: Path, timeout: float = 4.0) -> None:
        """Store the helper settings; the process starts on the first query.

        Args:
            script: Path to the ``focus_helper.ps1`` PowerShell script.
            timeout: Seconds to wait for a reply to each request.
        """
        self.script = Path(script)
        self.timeout = timeout
        self._proc: subprocess.Popen | None = None
        self._queue: queue.Queue[str] = queue.Queue()
        self._lock = threading.Lock()
        self._alive = False

    # -- lifecycle ---------------------------------------------------------
    @property
    def available(self) -> bool:
        """Whether the helper script and PowerShell are present on this PC."""
        return self.script.is_file() and powershell_path() is not None

    def _start(self) -> bool:
        """Launch the helper and wait for its ``ready`` handshake.

        Returns ``True`` when the helper is running and reported ready.
        """
        if self._proc is not None and self._proc.poll() is None:
            return True
        shell = powershell_path()
        if shell is None or not self.script.is_file():
            return False
        try:
            creationflags = _CREATE_NO_WINDOW if sys.platform == "win32" else 0
            self._proc = subprocess.Popen(
                [shell, "-NoProfile", "-NonInteractive", "-STA",
                 "-ExecutionPolicy", "Bypass", "-File", str(self.script)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
            )
        except OSError:
            self._proc = None
            return False
        self._queue = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()
        try:
            ready = self._queue.get(timeout=max(self.timeout, 5.0))
        except queue.Empty:
            self.stop()
            return False
        self._alive = ready.strip() == '{"ready":true}'
        return self._alive

    def _pump(self) -> None:
        """Move the helper's stdout lines into the reply queue."""
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        for line in proc.stdout:
            self._queue.put(line)
        self._queue.put("")  # EOF marker

    def stop(self) -> None:
        """Ask the helper to quit, then kill it if it lingers."""
        proc, self._proc = self._proc, None
        self._alive = False
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None:
                proc.stdin.write('{"cmd":"quit"}\n')
                proc.stdin.flush()
                proc.wait(timeout=1.0)
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            if proc.poll() is None:
                proc.kill()
        except OSError:
            pass

    # -- queries -----------------------------------------------------------
    def _command(self, payload: dict) -> dict | None:
        """Send one request to the helper and return its JSON reply."""
        with self._lock:
            if not self._start():
                return None
            proc = self._proc
            if proc is None or proc.stdin is None:
                return None
            try:
                proc.stdin.write(json.dumps(payload) + "\n")
                proc.stdin.flush()
                reply = self._queue.get(timeout=self.timeout)
            except (OSError, queue.Empty, ValueError):
                self.stop()
                return None
            if not reply:
                self.stop()
                return None
            try:
                raw = json.loads(reply)
            except json.JSONDecodeError:
                return None
            return raw if isinstance(raw, dict) else None

    def query(self) -> dict | None:
        """Ask the helper about the focused control.

        Returns the cleaned focus dictionary, or ``None`` when UIA could not
        answer (no helper, timeout, crash).
        """
        raw = self._command({"cmd": "focused"})
        if raw is None or "error" in raw:
            return None
        return clean_focus_info(raw)

    def set_edit(self, text: str, caret: int | None = None) -> dict:
        """Replace the focused field's content and put the caret.

        Returns the helper's reply (``{"ok": True}`` or an ``error``); an empty
        dictionary means the helper was not reachable.
        """
        payload: dict = {"cmd": "set_edit", "text": text}
        if caret is not None:
            payload["caret"] = int(caret)
        raw = self._command(payload)
        if raw is None:
            return {}
        return raw


def dry_focus_info() -> dict | None:
    """Test hook: ``MANDO_DRY_FOCUS='{"editable": true, "text": "hi"}'``."""
    raw = os.environ.get("MANDO_DRY_FOCUS")
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return clean_focus_info(parsed)
