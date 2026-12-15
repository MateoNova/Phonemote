"""System tray icon for Phonemote (standard library only, no dependencies).

When the window is closed the app keeps running so the phone stays connected;
this module puts a small icon in the Windows notification area so the app can
be found again: left click opens the window, right click shows a menu with
"Open Phonemote", "Open in browser" and "Quit".

Implementation notes
--------------------
Windows exposes the notification area through ``Shell_NotifyIconW``.  That API
needs a window to receive the icon's messages, so a tiny hidden window with its
own class and window procedure is created on a dedicated thread (with its own
message loop).  All callbacks are invoked from that thread; the caller decides
what "open" and "quit" mean.

The module degrades silently: if anything fails, :meth:`TrayIcon.start` returns
False and Phonemote keeps working without a tray icon.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import sys
import threading

WM_APP = 0x8000
WM_TRAY_CALLBACK = WM_APP + 1
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_COMMAND = 0x0111
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_QUIT = 0x0012

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100
TPM_NONOTIFY = 0x0080

ID_OPEN = 1001
ID_BROWSER = 1002
ID_QUIT = 1003

CS_HREDRAW = 0x0002
CS_VREDRAW = 0x0001
CW_USEDEFAULT = -2147483648

WNDPROC = ctypes.WINFUNCTYPE(
    wintypes.LPARAM,
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
)

user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
kernel32 = ctypes.windll.kernel32


class NOTIFYICONDATAW(ctypes.Structure):
    """ctypes layout for the Win32 ``NOTIFYICONDATAW`` structure."""
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
    ]


class WNDCLASSW(ctypes.Structure):
    """ctypes layout for the Win32 ``WNDCLASSW`` structure."""
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


user32.DefWindowProcW.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
]
user32.DefWindowProcW.restype = wintypes.LPARAM
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wintypes.ATOM
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.PostMessageW.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
]
user32.PostMessageW.restype = wintypes.BOOL
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyWindow.restype = wintypes.BOOL
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.LoadImageW.argtypes = [
    wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
    ctypes.c_int, ctypes.c_int, wintypes.UINT,
]
user32.LoadImageW.restype = wintypes.HANDLE
user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.LoadIconW.restype = wintypes.HICON
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.CreatePopupMenu.argtypes = []
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.AppendMenuW.argtypes = [
    wintypes.HMENU, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR
]
user32.AppendMenuW.restype = wintypes.BOOL
user32.DestroyMenu.argtypes = [wintypes.HMENU]
user32.DestroyMenu.restype = wintypes.BOOL
user32.TrackPopupMenu.argtypes = [
    wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, wintypes.HWND, wintypes.LPVOID,
]
user32.TrackPopupMenu.restype = ctypes.c_int
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT
]
user32.GetMessageW.restype = ctypes.c_int
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.TranslateMessage.restype = wintypes.BOOL
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.restype = wintypes.LPARAM
shell32.Shell_NotifyIconW.argtypes = [
    wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)
]
shell32.Shell_NotifyIconW.restype = wintypes.BOOL
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE


class TrayIcon:
    """A notification-area icon with an open/quit menu."""

    def __init__(
        self,
        tooltip: str = "Phonemote",
        icon_path: str | None = None,
        on_open=None,
        on_browser=None,
        on_quit=None,
    ) -> None:
        """Store the icon's settings; the icon itself appears on ``start``.

        Args:
            tooltip: Text shown when hovering the icon (truncated to 127 chars).
            icon_path: Path to a ``.ico`` or PNG file; ``None`` uses the
                default application icon.
            on_open: Called on a left click or the "Open Phonemote" menu item.
            on_browser: Called for the "Open in browser" menu item.
            on_quit: Called for the "Quit" menu item.
        """
        self.tooltip = tooltip[:127]
        self.icon_path = icon_path
        self.on_open = on_open
        self.on_browser = on_browser
        self.on_quit = on_quit
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._hwnd = None
        self._hicon = None
        self._wndproc = None
        self._ok = False
        self._lock = threading.Lock()

    # -- public API --------------------------------------------------------
    def start(self, timeout: float = 3.0) -> bool:
        """Create the icon on a background thread and wait for it to be ready.

        Returns ``True`` when the icon is in the notification area, ``False``
        on non-Windows platforms or when the icon could not be added.
        """
        if sys.platform != "win32":
            return False
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self._ok
            self._thread = threading.Thread(
                target=self._run, name="phonemote-tray", daemon=True
            )
            self._thread.start()
        self._ready.wait(timeout)
        return self._ok

    def stop(self) -> None:
        """Remove the icon and end the message loop."""
        self._stop.set()
        hwnd = self._hwnd
        if hwnd:
            try:
                user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def set_tooltip(self, text: str) -> None:
        """Change the icon's hover text (truncated to 127 characters)."""
        self.tooltip = text[:127]
        hwnd = self._hwnd
        if not hwnd or not self._ok:
            return
        try:
            data = self._notify_data()
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(data))
        except Exception:
            pass

    # -- internals ---------------------------------------------------------
    def _notify_data(self) -> NOTIFYICONDATAW:
        """Build a ``NOTIFYICONDATAW`` for the current icon state."""
        data = NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        data.hWnd = self._hwnd
        data.uID = 1
        data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        data.uCallbackMessage = WM_TRAY_CALLBACK
        data.hIcon = self._hicon
        data.szTip = self.tooltip
        return data

    def _load_icon(self):
        """Load the icon handle, falling back to the application icon."""
        if self.icon_path:
            hicon = user32.LoadImageW(
                None, self.icon_path, IMAGE_ICON, 0, 0,
                LR_LOADFROMFILE | LR_DEFAULTSIZE,
            )
            if hicon:
                return hicon
        # Fall back to the application icon (works for a frozen exe too).
        hicon = user32.LoadIconW(None, ctypes.c_void_p(32512))  # IDI_APPLICATION
        return hicon

    def _run(self) -> None:
        """Thread body: add the icon, then pump messages until stopped."""
        try:
            self._create_window()
            self._hicon = self._load_icon()
            shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._notify_data()))
            self._ok = True
        except Exception:
            self._ok = False
        finally:
            self._ready.set()
        if not self._ok:
            return
        try:
            msg = wintypes.MSG()
            while not self._stop.is_set():
                result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if result in (0, -1):
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            self._remove()

    def _create_window(self) -> None:
        """Register a hidden window class and create its message-only window."""
        hinstance = kernel32.GetModuleHandleW(None)
        self._wndproc = WNDPROC(self._on_message)
        wc = WNDCLASSW()
        wc.style = CS_HREDRAW | CS_VREDRAW
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinstance
        wc.lpszClassName = "PhonemoteTrayWindow"
        atom = user32.RegisterClassW(ctypes.byref(wc))
        if not atom and user32.GetLastError() != 1410:  # 1410 = class exists
            raise ctypes.WinError()
        hwnd = user32.CreateWindowExW(
            0, "PhonemoteTrayWindow", "PhonemoteTray", 0, 0, 0, 0, 0,
            None, None, hinstance, None,
        )
        if not hwnd:
            raise ctypes.WinError()
        self._hwnd = hwnd

    def _on_message(self, hwnd, message, wparam, lparam):
        """Window procedure: route tray clicks and menu commands to callbacks."""
        try:
            if message == WM_TRAY_CALLBACK:
                event = lparam & 0xFFFF
                if event == WM_LBUTTONUP:
                    self._call(self.on_open)
                    return 0
                if event == WM_RBUTTONUP:
                    self._show_menu()
                    return 0
            elif message == WM_COMMAND:
                chosen = wparam & 0xFFFF
                if chosen == ID_OPEN:
                    self._call(self.on_open)
                elif chosen == ID_BROWSER:
                    self._call(self.on_browser)
                elif chosen == ID_QUIT:
                    self._call(self.on_quit)
                return 0
            elif message == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            elif message == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def _call(self, callback) -> None:
        """Run a callback on a fresh thread so it never blocks the message loop."""
        if callback is None:
            return
        threading.Thread(target=callback, daemon=True).start()

    def _show_menu(self) -> None:
        """Show the right-click context menu and dispatch the chosen item."""
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        try:
            user32.AppendMenuW(menu, MF_STRING, ID_OPEN, "Open Phonemote")
            user32.AppendMenuW(menu, MF_STRING, ID_BROWSER, "Open in browser")
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, MF_STRING, ID_QUIT, "Quit")
            point = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(point))
            # Required so the menu closes when clicking elsewhere.
            user32.SetForegroundWindow(self._hwnd)
            chosen = user32.TrackPopupMenu(
                menu,
                TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
                point.x, point.y, 0, self._hwnd, None,
            )
            if chosen == ID_OPEN:
                self._call(self.on_open)
            elif chosen == ID_BROWSER:
                self._call(self.on_browser)
            elif chosen == ID_QUIT:
                self._call(self.on_quit)
        finally:
            user32.DestroyMenu(menu)

    def _remove(self) -> None:
        """Delete the icon from the notification area and mark it stopped."""
        try:
            if self._hwnd:
                shell32.Shell_NotifyIconW(
                    NIM_DELETE, ctypes.byref(self._notify_data())
                )
        except Exception:
            pass
        self._ok = False
