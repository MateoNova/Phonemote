"""Small desktop window for Phonemote.

The window shows the phone link, the QR code and a few buttons, and it is
completely optional: closing it only hides the window, the server keeps
running so the phone stays connected. Launch the app again (Start menu) to
bring the window back.

Only the Python standard library is used (tkinter); Pillow is not needed.
"""

from __future__ import annotations

import json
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
BORDER = "#30363d"
FONT = "Segoe UI"

WINDOW_WIDTH = 452
QR_SIZE = 210


def _local_url(cfg: dict, port: int) -> str:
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
    def __init__(self, root, server, cfg: dict, port: int, version: str,
                 background: bool = False) -> None:
        self.root = root
        self.server = server
        self.cfg = cfg
        self.port = port
        self.version = version
        from server import access_url  # local import to avoid a cycle at import time
        self.url = access_url(cfg, port)
        self._build()
        if background:
            root.withdraw()
        else:
            root.deiconify()

    # -- layout -------------------------------------------------------------
    def _build(self) -> None:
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

        self._label(outer, "PHONE LINK", size=8, bold=True, color=DIM).pack(anchor="w")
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
        self._label(outer, "Both must be on the same Wi-Fi network.",
                    size=9, color=DIM).pack()

        separator = _tk_frame(outer, height=1, bg=BORDER)
        separator.pack(fill="x", pady=(14, 10))

        self._label(outer,
                    "Closing this window keeps Phonemote running in the background.",
                    size=9, color=DIM).pack(anchor="w")
        self._label(outer,
                    "Open the window again from the Start menu.",
                    size=9, color=DIM).pack(anchor="w", pady=(0, 12))

        footer = self._frame(outer)
        footer.pack(fill="x")
        self._button(footer, "Hide window", self.hide).pack(side="left")
        self._button(footer, "Quit Phonemote", self.quit, danger=True).pack(side="right")

        self._center()

    def _center(self) -> None:
        self.root.update_idletasks()
        width = max(self.root.winfo_width(), WINDOW_WIDTH)
        height = self.root.winfo_height()
        x = (self.root.winfo_screenwidth() - width) // 2
        y = (self.root.winfo_screenheight() - height) // 3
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

    # -- widget helpers -----------------------------------------------------
    def _frame(self, parent, padx: int = 0, pady: int = 0):
        frame = _tk_frame(parent, bg=BG, padx=padx, pady=pady)
        return frame

    def _label(self, parent, text: str, size: int = 10, bold: bool = False,
               color: str = FG):
        weight = "bold" if bold else "normal"
        return _tk_label(parent, text=text, fg=color, bg=BG,
                         font=(FONT, size, weight), anchor="w")

    def _button(self, parent, text: str, command, accent: bool = False,
                danger: bool = False):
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

    # -- actions ------------------------------------------------------------
    def _select_url(self) -> None:
        try:
            self.entry.selection_range(0, "end")
        except Exception:  # noqa: BLE001
            pass

    def copy_link(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(self.url)
        self.feedback.configure(text="Copied")
        self.root.after(1800, lambda: self.feedback.configure(text=""))

    def open_browser(self) -> None:
        webbrowser.open(self.url)

    def hide(self) -> None:
        self.root.withdraw()

    def show(self) -> None:
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.focus_force()
        except Exception:  # noqa: BLE001
            pass

    def quit(self) -> None:
        root = self.root
        root.withdraw()
        server = self.server

        def stop() -> None:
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
    from server import monitor_regions  # local import: only used for a label
    return monitor_regions()


def _tk_imports():
    import tkinter as tk
    return tk


def run(server, cfg: dict, port: int, version: str, background: bool = False) -> int:
    """Show the desktop window until the user quits it."""
    tk = _tk_imports()
    root = tk.Tk()
    requests: queue.Queue[bool] = queue.Queue()

    def request_show() -> None:
        requests.put(True)

    # The HTTP handler (another thread) calls this; the queue keeps tkinter on
    # the main thread, where it must live.
    server.gui_show_request = request_show

    window = _Window(root, server, cfg, port, version, background=background)

    def poll() -> None:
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
    return _tk_imports().Frame(parent, **kwargs)


def _tk_label(parent, **kwargs):
    return _tk_imports().Label(parent, **kwargs)


def _tk_button(parent, **kwargs):
    return _tk_imports().Button(parent, **kwargs)


def _tk_canvas(parent, **kwargs):
    return _tk_imports().Canvas(parent, **kwargs)


def _tk_entry(parent, **kwargs):
    return _tk_imports().Entry(parent, **kwargs)
