"""Small desktop window for Phonemote.

The window shows the phone link, the QR code and a few buttons, and it is
completely optional: closing it only hides the window, the server keeps
running so the phone stays connected. Launch the app again (Start menu) to
bring the window back.

Only the Python standard library is used (tkinter); Pillow is not needed.
"""

from __future__ import annotations

import json
import os
import queue
import socket
import threading
import urllib.error
import urllib.request
import webbrowser

import qr as _qr

BG = "#0d1117"
PANEL = "#161b22"
FG = "#e6edf3"
DIM = "#9198a1"
ACCENT = "#4493f8"
OK = "#3fb950"
WARN = "#e3b341"
BORDER = "#30363d"
FONT = "Segoe UI"

WINDOW_WIDTH = 452
QR_SIZE = 210
AWAY_QR_SIZE = 150


def _local_url(cfg: dict, port: int) -> str:
    """Build the local phone URL, embedding the auth token as a query arg."""
    token = str(cfg.get("token") or "")
    return f"http://127.0.0.1:{port}/?t={token}"


def _draw_qr(canvas, text: str) -> None:
    """Draw a QR code on a tkinter Canvas (quiet zone included)."""
    modules = _qr.matrix(text, "M")
    quiet = 4
    size = len(modules) + quiet * 2
    cell = max(1, QR_SIZE // size)
    side = cell * size
    offset = (QR_SIZE - side) // 2
    canvas.delete("all")
    canvas.configure(width=QR_SIZE, height=QR_SIZE, bg="white",
                     highlightthickness=0)
    for row_index, row in enumerate(modules):
        for column_index, dark in enumerate(row):
            if not dark:
                continue
            x1 = offset + (column_index + quiet) * cell
            y1 = offset + (row_index + quiet) * cell
            canvas.create_rectangle(x1, y1, x1 + cell, y1 + cell,
                                    fill="black", outline="")


class _Window:
    """The tkinter desktop window: phone link, QR codes, update banner, tray."""

    def __init__(self, root, server, cfg: dict, port: int, version: str,
                 background: bool = False) -> None:
        """Build the window and schedule the background refresh timers.

        Args:
            root: The tkinter root window.
            server: The running HTTP server (source of config and state).
            cfg: The ``config.json`` settings dictionary.
            port: The HTTP server's listen port.
            version: The app version string shown in the title bar.
            background: When true, start hidden (only the tray icon shows).
        """
        self.root = root
        self.server = server
        self.cfg = cfg
        self.port = port
        self.version = version
        from server import access_url  # local import to avoid a cycle at import time
        self.url = access_url(cfg, port)
        self._update_state: dict = {}
        self._offered_latest: str | None = None
        self._checking = False
        self._check_done = True
        self._banner_shown = False
        self._toast = None
        self._build()
        self._tray = None
        self._start_tray()
        self.root.after(1500, self._poll_updates)
        self.root.after(4000, self._refresh_tray_tooltip)
        self.root.after(6000, self._poll_away)
        if background:
            root.withdraw()
        else:
            root.deiconify()

    # -- layout -------------------------------------------------------------
    def _build(self) -> None:
        """Construct and lay out every widget in the window."""
        root = self.root
        root.title(f"Phonemote v{self.version}")
        root.configure(bg=BG)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.hide)
        self._set_icon(root)

        outer = self._frame(root, padx=22, pady=18)
        outer.pack(fill="both", expand=True)

        header = self._frame(outer)
        header.pack(fill="x")
        dot = _tk_canvas(header, width=12, height=12, bg=BG)
        dot.create_oval(2, 2, 10, 10, fill=OK, outline="")
        dot.pack(side="left", padx=(0, 8))
        self._label(header, "Phonemote is running", size=13, bold=True).pack(side="left")
        self._label(header, f"v{self.version}", size=9, color=DIM).pack(side="right")

        machine = self.cfg.get("machine_name") or socket.gethostname()
        try:
            monitors = len(_monitor_modules())
        except Exception:  # noqa: BLE001 - cosmetic only
            monitors = 1
        subtitle = f"{machine}  ·  {monitors} monitor{'s' if monitors != 1 else ''}"
        self._label(outer, subtitle, size=9, color=DIM).pack(anchor="w", pady=(4, 12))

        # Update banner: hidden until a newer release is known.
        self.update_bar = self._frame(outer)
        self.update_link = _tk_label(
            self.update_bar, text="", fg=WARN, bg=BG, cursor="hand2",
            font=(FONT, 9, "bold"), anchor="w")
        self.update_link.pack(side="left")
        self.update_link.bind("<Button-1>", lambda _e: self.open_release())
        self.update_bar.pack_forget()

        self.phone_heading = self._label(outer, "PHONE LINK", size=8, bold=True,
                                         color=DIM)
        self.phone_heading.pack(anchor="w")
        card = _tk_frame(outer, bg=PANEL, highlightbackground=BORDER,
                         highlightthickness=1)
        card.pack(fill="x", pady=(4, 8))
        inner = self._frame(card, padx=10, pady=8)
        inner.pack(fill="x")
        self.entry = _tk_entry(inner)
        self.entry.configure(font=(FONT, 9), bg=PANEL, fg=FG,
                             readonlybackground=PANEL, insertbackground=FG,
                             selectbackground=ACCENT, selectforeground="#0d1117",
                             relief="flat", bd=0, highlightthickness=0)
        self.entry.insert(0, self.url)
        self.entry.configure(state="readonly")
        self.entry.pack(fill="x")
        self.entry.bind("<Control-c>", lambda _e: None)
        self.entry.bind("<Button-1>", lambda _e: self._select_url())

        buttons = self._frame(outer)
        buttons.pack(fill="x", pady=(0, 10))
        self._button(buttons, "Copy link", self.copy_link, accent=True).pack(
            side="left", padx=(0, 8))
        self._button(buttons, "Open in browser", self.open_browser).pack(side="left")
        self.feedback = self._label(buttons, "", size=9, color=OK)
        self.feedback.pack(side="right")

        qr_frame = _tk_frame(outer, bg="white", highlightthickness=0)
        qr_frame.pack(pady=(4, 6))
        self.qr = _tk_canvas(qr_frame, width=QR_SIZE, height=QR_SIZE,
                             bg="white", highlightthickness=0)
        self.qr.pack()
        try:
            _draw_qr(self.qr, self.url)
        except Exception:  # noqa: BLE001 - never block startup on the drawing
            self._label(qr_frame, "QR code unavailable", size=9, color=DIM).pack(pady=8)

        self._label(outer, "Scan this code with your phone, or copy the link.",
                    size=9, color=DIM).pack()
        self._label(outer, "Both must be on the same Wi-Fi network, or turn on Away mode.",
                    size=9, color=DIM).pack()

        # -- away mode: reach the PC from another network over a tunnel ------
        self._away_state: dict = {}
        self.away_heading = self._label(outer, "AWAY MODE", size=8, bold=True,
                                        color=DIM)
        self.away_heading.pack(anchor="w", pady=(12, 0))
        away_card = _tk_frame(outer, bg=PANEL, highlightbackground=BORDER,
                              highlightthickness=1)
        away_card.pack(fill="x", pady=(4, 4))
        away_inner = self._frame(away_card, padx=10, pady=9)
        away_inner.pack(fill="x")
        self.away_status = self._label(away_inner, "", size=9, color=DIM)
        self.away_status.pack(anchor="w")
        self.away_hint = self._label(away_inner, "", size=8, color=DIM)
        self.away_hint.pack(anchor="w", pady=(2, 6))
        self.away_entry = _tk_entry(away_inner)
        self.away_entry.configure(font=(FONT, 9), bg=PANEL, fg=FG,
                                  readonlybackground=PANEL, insertbackground=FG,
                                  selectbackground=ACCENT,
                                  selectforeground="#0d1117", relief="flat",
                                  bd=0, highlightthickness=0)
        self.away_entry.configure(state="readonly")
        self.away_entry.pack(fill="x")
        away_buttons = self._frame(away_inner)
        away_buttons.pack(fill="x", pady=(8, 0))
        self.away_toggle = self._button(away_buttons, "Turn away mode on",
                                        self.toggle_away, accent=True)
        self.away_toggle.pack(side="left")
        self.away_copy = self._link(away_buttons, "Copy away link", self.copy_away)
        self.away_copy.pack(side="left", padx=(12, 0))
        self.away_qr_frame = _tk_frame(away_inner, bg="white",
                                       highlightthickness=0)
        self.away_qr = _tk_canvas(self.away_qr_frame, width=AWAY_QR_SIZE,
                                  height=AWAY_QR_SIZE, bg="white",
                                  highlightthickness=0)
        self.away_qr.pack()
        self.away_qr_frame.pack(anchor="w", pady=(8, 0))

        separator = _tk_frame(outer, height=1, bg=BORDER)
        separator.pack(fill="x", pady=(14, 10))

        self._label(outer,
                    "Closing this window keeps Phonemote running in the background.",
                    size=9, color=DIM).pack(anchor="w")
        self._label(outer,
                    "Open the window again from the Start menu.",
                    size=9, color=DIM).pack(anchor="w", pady=(0, 12))

        checks = self._frame(outer)
        checks.pack(fill="x", pady=(6, 0))
        self._link(checks, "Check for updates", self.manual_check).pack(side="left")
        self.update_status = self._label(checks, "", size=8, color=DIM)
        self.update_status.pack(side="right")

        links = self._frame(outer)
        links.pack(fill="x", pady=(10, 0))
        entries = [("Settings", self.open_settings),
                   ("Web UI", self.open_browser),
                   ("Help", self.open_help),
                   ("GitHub", self.open_github)]
        for index, (label, command) in enumerate(entries):
            if index:
                self._label(links, "·", size=8, color=BORDER).pack(side="left", padx=5)
            self._link(links, label, command).pack(side="left")

        extra = self._extra_links()
        if extra:
            profiles = self._frame(outer)
            profiles.pack(fill="x", pady=(6, 0))
            for index, (label, command) in enumerate(extra):
                if index:
                    self._label(profiles, "·", size=8, color=BORDER).pack(side="left", padx=5)
                self._link(profiles, label, command).pack(side="left")

        footer = self._frame(outer)
        footer.pack(fill="x", pady=(10, 0))
        self._button(footer, "Hide window", self.hide).pack(side="left")
        self._button(footer, "Quit Phonemote", self.quit, danger=True).pack(side="right")

        self._render_away()
        self._center()

    def _center(self) -> None:
        """Place the window horizontally centered, in the top third vertically."""
        self.root.update_idletasks()
        width = max(self.root.winfo_width(), self.root.winfo_reqwidth(), WINDOW_WIDTH)
        height = max(self.root.winfo_height(), self.root.winfo_reqheight())
        x = (self.root.winfo_screenwidth() - width) // 2
        y = (self.root.winfo_screenheight() - height) // 3
        self.root.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")

    def _fit_window(self) -> None:
        """Grow or shrink the window when the update banner appears/disappears."""
        self.root.update_idletasks()
        width = max(self.root.winfo_width(), self.root.winfo_reqwidth())
        height = max(self.root.winfo_height(), self.root.winfo_reqheight())
        x = self.root.winfo_x()
        y = self.root.winfo_y()
        self.root.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")

    def _set_icon(self, root) -> None:
        """Use the app icon in the title bar and the task bar."""
        try:
            tk = _tk_imports()
            from server import BUNDLE_DIR
            icon_path = BUNDLE_DIR / "assets" / "icon-256.png"
            if not icon_path.is_file():
                icon_path = BUNDLE_DIR / "assets" / "icon-64.png"
            if not icon_path.is_file():
                return
            self._icon = tk.PhotoImage(master=root, file=str(icon_path))
            root.iconphoto(True, self._icon)
        except (OSError, ImportError):
            return

    def _icon_path(self):
        """The .ico for the notification-area icon (falls back to the PNG)."""
        from server import BUNDLE_DIR
        ico = BUNDLE_DIR / "assets" / "icon.ico"
        if ico.is_file():
            return ico
        return BUNDLE_DIR / "assets" / "icon-64.png"

    # -- widget helpers -----------------------------------------------------
    def _frame(self, parent, padx: int = 0, pady: int = 0):
        """Build a dark-background frame with optional inner padding."""
        frame = _tk_frame(parent, bg=BG, padx=padx, pady=pady)
        return frame

    def _label(self, parent, text: str, size: int = 10, bold: bool = False,
               color: str = FG):
        """Build a left-anchored label using the app's font and colors."""
        weight = "bold" if bold else "normal"
        return _tk_label(parent, text=text, fg=color, bg=BG,
                         font=(FONT, size, weight), anchor="w")

    def _button(self, parent, text: str, command, accent: bool = False,
                danger: bool = False):
        """Build a flat button; ``accent`` and ``danger`` choose the colors."""
        if accent:
            background, foreground = ACCENT, "#0d1117"
        elif danger:
            background, foreground = PANEL, "#f85149"
        else:
            background, foreground = PANEL, FG
        button = _tk_button(parent, text=text, command=command, bg=background,
                            fg=foreground, activebackground="#21262d",
                            activeforeground=FG, relief="flat", bd=0,
                            padx=12, pady=6, font=(FONT, 9), cursor="hand2")
        return button

    def _link(self, parent, text: str, command):
        """Build a clickable accent-colored label that runs ``command``."""
        label = _tk_label(parent, text=text, fg=ACCENT, bg=BG,
                          font=(FONT, 9), anchor="w", cursor="hand2")
        label.bind("<Button-1>", lambda _e: command())
        return label

    # -- updates ------------------------------------------------------------
    def manual_check(self) -> None:
        """Ask the update checker for a newer release right now.

        Runs the check in a background thread so the window stays responsive,
        then polls ``_await_check`` on the tkinter main thread.
        """
        if self._checking:
            return
        self._checking = True
        self._check_done = False
        self.update_status.configure(text="Checking...", fg=DIM)

        def worker() -> None:
            """Run the check off the UI thread and signal completion."""
            try:
                self.server.updates.check(force=True)
            except Exception:  # noqa: BLE001 - best effort only
                pass
            self._check_done = True

        threading.Thread(target=worker, daemon=True).start()
        self.root.after(200, self._await_check)

    def _await_check(self) -> None:
        """Poll from the main thread: tkinter is not thread safe."""
        if not self._check_done:
            self.root.after(200, self._await_check)
            return
        self._after_check()

    def _after_check(self) -> None:
        """Render the check result and show the up-to-date or available state."""
        self._checking = False
        info = self.server.updates.snapshot()
        self._render_update(info)
        if not info.get("available"):
            newest = str(info.get("latest") or self.version)
            self.update_status.configure(text=f"You're up to date (v{newest})",
                                         fg=OK)
            self.root.after(5000, self._clear_status)

    def _clear_status(self) -> None:
        """Blank the "You're up to date" text once it is no longer needed."""
        if not self._checking:
            self.update_status.configure(text="", fg=DIM)

    def _poll_updates(self) -> None:
        """Refresh the banner from the checker (updated by push or feed)."""
        try:
            info = self.server.updates.snapshot()
        except Exception:  # noqa: BLE001 - never break the window
            info = {}
        if info:
            self._render_update(info)
        self.root.after(2000, self._poll_updates)

    def _render_update(self, info: dict) -> None:
        """Show or hide the update banner and toast from a checker snapshot."""
        self._update_state = info
        latest = str(info.get("latest") or "")
        available = bool(info.get("available")) and bool(latest)
        if not available:
            if self._banner_shown:
                self.update_bar.pack_forget()
                self._banner_shown = False
                self._fit_window()
            return
        self.update_link.configure(
            text=f"Phonemote v{latest} is available - click to update")
        if not self._banner_shown:
            self.update_bar.pack(fill="x", pady=(0, 10),
                                 before=self.phone_heading)
            self._banner_shown = True
            self._fit_window()
        if latest != self._offered_latest:
            self._offered_latest = latest
            self._show_toast(latest)

    def open_release(self) -> None:
        """Open the release page for the latest known version in the browser."""
        url = str(self._update_state.get("url") or "")
        if not url:
            from updates import DEFAULT_REPO  # local import: no cycle at import time
            repo = str(self.cfg.get("update_repo") or DEFAULT_REPO)
            url = f"https://github.com/{repo}/releases/latest"
        self.close_toast()
        webbrowser.open(url)

    def _show_toast(self, latest: str) -> None:
        """A small window in the corner, so the alert is noticed on the desktop."""
        tk = _tk_imports()
        self.close_toast()
        try:
            toast = tk.Toplevel(self.root)
        except Exception:  # noqa: BLE001 - window already gone
            return
        toast.overrideredirect(True)
        try:
            toast.attributes("-topmost", True)
        except Exception:  # noqa: BLE001
            pass
        toast.configure(bg=BG)
        width, height = 372, 124
        x = max(0, toast.winfo_screenwidth() - width - 24)
        y = max(0, toast.winfo_screenheight() - height - 70)
        toast.geometry(f"{width}x{height}+{x}+{y}")
        frame = _tk_frame(toast, bg=PANEL, highlightbackground=ACCENT,
                          highlightthickness=1)
        frame.pack(fill="both", expand=True)
        inside = self._frame(frame, padx=14, pady=10)
        inside.pack(fill="both", expand=True)
        self._label(inside, "Phonemote update available", size=10,
                    bold=True).pack(anchor="w")
        self._label(inside, f"Version {latest} is ready to install.",
                    size=9, color=DIM).pack(anchor="w", pady=(2, 8))
        self._link(inside, "Open the download page", self.open_release).pack(anchor="w")

        def bind_click(widget) -> None:
            """Make every widget in the toast open the release page on click."""
            widget.bind("<Button-1>", lambda _e: self.open_release())
            for child in widget.winfo_children():
                bind_click(child)

        bind_click(toast)
        self._toast = toast
        toast.after(25000, self.close_toast)
        try:
            self.root.bell()
        except Exception:  # noqa: BLE001
            pass

    def close_toast(self) -> None:
        """Destroy the update toast if one is currently shown."""
        toast, self._toast = self._toast, None
        if toast is not None:
            try:
                toast.destroy()
            except Exception:  # noqa: BLE001 - already destroyed
                pass

    # -- actions ------------------------------------------------------------
    def _select_url(self) -> None:
        """Select the whole phone link so clicking it makes it easy to copy."""
        try:
            self.entry.selection_range(0, "end")
        except Exception:  # noqa: BLE001
            pass

    def copy_link(self) -> None:
        """Copy the phone link to the clipboard and show brief feedback."""
        self.root.clipboard_clear()
        self.root.clipboard_append(self.url)
        self.feedback.configure(text="Copied")
        self.root.after(1800, lambda: self.feedback.configure(text=""))

    def open_browser(self) -> None:
        """Open the phone page in the default browser."""
        webbrowser.open(self.url)

    def open_settings(self) -> None:
        """Open the phone page directly on its Settings tab."""
        webbrowser.open(self.url + "&tab=settings")

    def open_help(self) -> None:
        """Open the troubleshooting section of the project page."""
        webbrowser.open(self._repo_url() + "#troubleshooting")

    def open_github(self) -> None:
        """Open the project's GitHub page in the default browser."""
        webbrowser.open(self._repo_url())

    def _repo_url(self) -> str:
        """Return the GitHub repository URL from config or the default repo."""
        from updates import DEFAULT_REPO  # local import: no cycle at import time
        repo = str(self.cfg.get("update_repo") or DEFAULT_REPO)
        return f"https://github.com/{repo}"

    def _extra_links(self) -> list[tuple[str, object]]:
        """Profile links configured in config.json ("links": [{label, url}]).

        The app is also a place to point people at the author's other pages
        (portfolio, LinkedIn, Fiverr, a coffee page...), so they are config
        driven instead of hard-coded: whatever the user lists appears in the
        window footer next to Settings and GitHub.
        """
        entries: list[tuple[str, object]] = []
        raw = self.cfg.get("links") or []
        if not isinstance(raw, list):
            return entries
        for item in raw:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or "").strip()
            url = str(item.get("url") or "").strip()
            if not label or not url.startswith(("http://", "https://")):
                continue
            entries.append((label, lambda _url=url: webbrowser.open(_url)))
        return entries

    # -- away mode ----------------------------------------------------------
    def _render_away(self, state: dict | None = None) -> None:
        """Show the current away-mode state, its link and its QR code."""
        state = state or self.server.away_state()
        self._away_state = state
        enabled = bool(state.get("enabled"))
        url = str(state.get("url") or "")
        tailscale = state.get("tailscale") or {}
        if enabled:
            self.away_status.configure(
                text="Away mode is ON - this link works from any network",
                fg=OK)
        else:
            self.away_status.configure(
                text="Away mode is off - this link only works on the local network",
                fg=DIM)
        self.away_entry.configure(state="normal")
        self.away_entry.delete(0, "end")
        self.away_entry.insert(0, url or "No away link yet - install Tailscale, "
                                        "or set away_url in config.json")
        self.away_entry.configure(state="readonly")
        source = state.get("source")
        if source == "tailscale" and tailscale:
            hint = f"Tailscale detected: {tailscale.get('ip')}"
            if tailscale.get("dns_name"):
                hint += f" ({tailscale['dns_name']})"
            if not tailscale.get("online", True):
                hint += " - tailscale is offline"
        elif source == "config":
            hint = "Link taken from away_url in config.json."
        else:
            hint = ("Install Tailscale on this PC and on the phone - it needs "
                    "no router ports - or expose the app over HTTPS.")
        self.away_hint.configure(text=hint, fg=DIM)
        self.away_toggle.configure(
            text="Turn away mode off" if enabled else "Turn away mode on")
        if url:
            try:
                _draw_qr(self.away_qr, url)
                self.away_qr_frame.pack(anchor="w", pady=(8, 0))
            except Exception:  # noqa: BLE001 - never block the window
                self.away_qr_frame.pack_forget()
        else:
            self.away_qr_frame.pack_forget()
        self._fit_window()

    def toggle_away(self) -> None:
        """Turn away mode on/off; the change is saved in config.json."""
        try:
            current = bool(self.server.away_state().get("enabled"))
            self.server.set_away(not current)
        except Exception as exc:  # noqa: BLE001 - show the problem, keep running
            self.away_hint.configure(text=f"Could not save away mode: {exc}",
                                     fg=WARN)
            return
        self._render_away(self.server.away_state(force=True))

    def copy_away(self) -> None:
        """Copy the away-mode link to the clipboard, or explain there is none."""
        url = str(self.server.away_state().get("url") or "")
        if not url:
            self.away_hint.configure(text="There is no away link yet.", fg=WARN)
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(url)
        self.away_hint.configure(text="Away link copied", fg=OK)
        self.root.after(1800, lambda: self._render_away())

    def _poll_away(self) -> None:
        """Pick up Tailscale coming online or a config change made elsewhere."""
        try:
            state = self.server.away_state()
            if state != getattr(self, "_away_state", None):
                self._render_away(state)
        except Exception:  # noqa: BLE001
            pass
        self.root.after(6000, self._poll_away)

    def _start_tray(self) -> None:
        """Put the icon in the notification area so the hidden app is reachable."""
        if (getattr(self.server, "tray_disabled", False)
                or not bool(self.cfg.get("tray_icon", True))):
            return
        try:
            import tray
            icon = self._icon_path()
            if os.environ.get("MANDO_DEBUG_TRAY"):
                print(f"tray: icon={icon} exists={icon.is_file()}", flush=True)
            self._tray = tray.TrayIcon(
                "Phonemote",
                str(icon),
                on_open=lambda: self.root.after(0, self.show),
                on_browser=lambda: webbrowser.open(self.url),
                on_quit=lambda: self.root.after(0, self.quit),
            )
            ok = self._tray.start()
            if os.environ.get("MANDO_DEBUG_TRAY"):
                print(f"tray: start -> {ok}", flush=True)
            if not ok:
                self._tray = None
        except Exception:  # noqa: BLE001 - the tray is a convenience, not a must
            self._tray = None
            if os.environ.get("MANDO_DEBUG_TRAY"):
                import traceback
                traceback.print_exc()

    def _refresh_tray_tooltip(self) -> None:
        """Update the tray tooltip with the number of connected phones."""
        tray = getattr(self, "_tray", None)
        if tray is not None:
            try:
                status = self.server.status_snapshot()
                phones = int(status.get("phone", {}).get("connections") or 0)
                if phones == 1:
                    text = "Phonemote - 1 phone connected"
                elif phones > 1:
                    text = f"Phonemote - {phones} phones connected"
                else:
                    text = "Phonemote - waiting for a phone"
                tray.set_tooltip(text)
            except Exception:  # noqa: BLE001
                pass
        self.root.after(5000, self._refresh_tray_tooltip)

    def hide(self) -> None:
        """Withdraw the window but keep the server running."""
        self.root.withdraw()

    def show(self) -> None:
        """Bring the window back to the front and give it focus."""
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.focus_force()
        except Exception:  # noqa: BLE001
            pass

    def quit(self) -> None:
        """Stop the tray, push watcher and server, then close the window."""
        root = self.root
        root.withdraw()
        server = self.server
        tray = getattr(self, "_tray", None)
        if tray is not None:
            try:
                tray.stop()
            except Exception:  # noqa: BLE001
                pass
            self._tray = None

        def stop() -> None:
            """Shut the server and push watcher down off the UI thread."""
            try:
                server.push.stop()
            except Exception:  # noqa: BLE001
                pass
            try:
                server.shutdown()
            except Exception:  # noqa: BLE001
                pass
            try:
                server.server_close()
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=stop, daemon=True).start()
        root.after(80, root.destroy)


def _monitor_modules():
    """Return the monitor layout, used only for the window subtitle."""
    from server import monitor_regions  # local import: only used for a label
    return monitor_regions()


def _tk_imports():
    """Import tkinter lazily so the module loads on headless systems."""
    import tkinter as tk
    return tk


def run(server, cfg: dict, port: int, version: str, background: bool = False) -> int:
    """Show the desktop window until the user quits it."""
    tk = _tk_imports()
    root = tk.Tk()
    requests: queue.Queue[bool] = queue.Queue()

    def request_show() -> None:
        """Signal (from another thread) that the window should be shown."""
        requests.put(True)

    # The HTTP handler (another thread) calls this; the queue keeps tkinter on
    # the main thread, where it must live.
    server.gui_show_request = request_show

    window = _Window(root, server, cfg, port, version, background=background)

    def poll() -> None:
        """Drain show-requests from the queue on the tkinter main thread."""
        try:
            while True:
                requests.get_nowait()
                window.show()
        except queue.Empty:
            pass
        root.after(150, poll)

    root.after(150, poll)
    try:
        root.mainloop()
    finally:
        server.gui_show_request = None
    return 0


def request_show(port: int, timeout: float = 2.0) -> str:
    """Ask a running Phonemote to show its window.

    Returns "shown" when the window was raised, "console" when the running
    instance has no window (started with --console) and "none" when nothing
    answers.
    """
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health",
                                    timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8") or "{}")
    except (OSError, ValueError):
        return "none"
    if not data.get("ok"):
        return "none"
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/gui/show",
        data=b"{}", method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            response.read()
        return "shown"
    except urllib.error.HTTPError as exc:
        return "console" if exc.code == 409 else "none"
    except OSError:
        return "none"


# tkinter is imported lazily so this module stays importable on systems without
# a display; the tiny wrappers below keep the widget construction readable.
def _tk_frame(parent, **kwargs):
    """Build a tkinter ``Frame`` via the lazy import."""
    return _tk_imports().Frame(parent, **kwargs)


def _tk_label(parent, **kwargs):
    """Build a tkinter ``Label`` via the lazy import."""
    return _tk_imports().Label(parent, **kwargs)


def _tk_button(parent, **kwargs):
    """Build a tkinter ``Button`` via the lazy import."""
    return _tk_imports().Button(parent, **kwargs)


def _tk_canvas(parent, **kwargs):
    """Build a tkinter ``Canvas`` via the lazy import."""
    return _tk_imports().Canvas(parent, **kwargs)


def _tk_entry(parent, **kwargs):
    """Build a tkinter ``Entry`` via the lazy import."""
    return _tk_imports().Entry(parent, **kwargs)
