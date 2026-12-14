"""Tests for the Phonemote server. They never run real actions (MANDO_DRY_RUN=1).

Run:  py -3.12 -m unittest discover -s tests -v
"""
from __future__ import annotations

import base64
import gzip
import http.client
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["MANDO_DRY_RUN"] = "1"  # never touch real power state

import server  # noqa: E402
import qr  # noqa: E402
import updates  # noqa: E402

TOKEN = "test-token-123456"


def base_config(**changes) -> dict:
    cfg = {
        "host": "127.0.0.1",
        "port": 0,
        "token": TOKEN,
        "safe_mode": False,
        "shutdown_seconds": 20,
        "requests_per_minute": 1000,
        "apps": [{"id": "notepad", "name": "Notepad", "path": "notepad.exe"}],
        "allowed_domains": [],
        "public_url": "",
    }
    cfg.update(changes)
    return cfg


class RunningServer:
    """Start the real server on a background thread, on a free port."""

    def __init__(self, config_path: Path | None = None, **changes) -> None:
        self.cfg = base_config(**changes)
        self.srv = server.create_server(self.cfg, "127.0.0.1", 0,
                                        config_path=config_path or server.CONFIG_PATH)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=5)

    # -- requests -----------------------------------------------------------
    def request(self, method: str, path: str, body: dict | None = None,
                token: str | None = TOKEN,
                headers: dict | None = None) -> tuple[int, bytes, str]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        extra = {}
        if token is not None:
            extra["X-Token"] = token
        extra.update(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            extra["Content-Type"] = "application/json"
        connection.request(method, path, body=data, headers=extra)
        response = connection.getresponse()
        content = response.read()
        mime = response.getheader("Content-Type", "")
        self.last_headers = {key.lower(): value
                             for key, value in response.getheaders()}
        connection.close()
        return response.status, content, mime

    def get_json(self, path: str, token: str | None = TOKEN) -> tuple[int, dict]:
        status, content, _ = self.request("GET", path, token=token)
        return status, json.loads(content or b"{}")

    def action(self, action: str, token: str | None = TOKEN, **params) -> tuple[int, dict]:
        body = {"action": action}
        body.update(params)
        status, content, _ = self.request("POST", "/api/action", body, token=token)
        return status, json.loads(content or b"{}")


class TestConfig(unittest.TestCase):
    def test_creates_config_with_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            cfg = server.load_config(path)
            self.assertTrue(path.is_file())
            self.assertGreaterEqual(len(cfg["token"]), 20)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["token"], cfg["token"])
            self.assertIn("apps", saved)
            self.assertFalse(saved["safe_mode"])

    def test_update_notification_defaults(self):
        cfg = server.default_config()
        self.assertTrue(cfg["notify_push"])
        self.assertEqual(cfg["notify_server"], updates.DEFAULT_NOTIFY_SERVER)
        self.assertEqual(cfg["notify_topic"], updates.DEFAULT_NOTIFY_TOPIC)

    def test_respects_existing_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"token": "abc", "port": 9000, "safe_mode": True}),
                            encoding="utf-8")
            cfg = server.load_config(path)
            self.assertEqual(cfg["token"], "abc")
            self.assertEqual(cfg["port"], 9000)
            self.assertTrue(cfg["safe_mode"])

    def test_token_from_environment(self):
        previous = os.environ.get("MANDO_TOKEN")
        os.environ["MANDO_TOKEN"] = "from-environment"
        try:
            cfg = server.load_config(Path(tempfile.gettempdir()) / "missing-mando.json")
            self.assertEqual(cfg["token"], "from-environment")
        finally:
            if previous is None:
                os.environ.pop("MANDO_TOKEN", None)
            else:
                os.environ["MANDO_TOKEN"] = previous

    def test_reads_config_with_byte_order_mark(self):
        # Notepad and PowerShell 5 save JSON with a BOM; the app must survive it.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"token": "bom-token"}).encode("utf-8"))
            cfg = server.load_config(path)
            self.assertEqual(cfg["token"], "bom-token")

    def test_machine_name_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"machine_name": "SALON-PC"}), encoding="utf-8")
            cfg = server.load_config(path)
            state = server.PowerState()
            status = server.full_status(cfg, state)
            self.assertEqual(status["machine"], "SALON-PC")


class TestHttp(unittest.TestCase):
    def setUp(self):
        self.s = RunningServer()

    def tearDown(self):
        self.s.stop()

    # -- authentication -----------------------------------------------------
    def test_health_without_token(self):
        status, data = self.s.get_json("/api/health", token=None)
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])

    def test_status_without_token_401(self):
        status, data = self.s.get_json("/api/status", token=None)
        self.assertEqual(status, 401)
        self.assertFalse(data["ok"])

    def test_token_via_query(self):
        status, data = self.s.get_json(f"/api/status?t={TOKEN}", token=None)
        self.assertEqual(status, 200)

    def test_action_without_token_401(self):
        status, data = self.s.action("media", token=None, key="play_pause")
        self.assertEqual(status, 401)

    # -- status -------------------------------------------------------------
    def test_status_fields(self):
        status, data = self.s.get_json("/api/status")
        self.assertEqual(status, 200)
        for key in ("machine", "user", "time", "uptime_s", "power", "network",
                    "windows", "monitors", "security", "actions", "apps"):
            self.assertIn(key, data)
        self.assertIn("safe_mode", data["security"])
        self.assertIn("shutdown_pending", data["security"])
        self.assertEqual(data["apps"], [{"id": "notepad", "name": "Notepad"}])

    def test_status_monitor_structure(self):
        _, data = self.s.get_json("/api/status")
        self.assertIsInstance(data["monitors"], list)
        for i, monitor in enumerate(data["monitors"], start=1):
            self.assertEqual(monitor["index"], i)
            for key in ("primary", "x", "y", "width", "height"):
                self.assertIn(key, monitor)
            self.assertGreater(monitor["width"], 0)
            self.assertGreater(monitor["height"], 0)

    def test_status_cursor_structure(self):
        _, data = self.s.get_json("/api/status")
        self.assertIsInstance(data["cursor"], dict)
        for key in ("x", "y"):
            self.assertIn(key, data["cursor"])
            self.assertIsInstance(data["cursor"][key], int)

    def test_dry_run_cursor_tracks_moves(self):
        _, data = self.s.get_json("/api/status")
        if not data["monitors"]:
            self.skipTest("no monitors")
        status, _ = self.s.action("move_mouse_at", monitor=1, nx=0.5, ny=0.5)
        self.assertEqual(status, 200)
        _, data = self.s.get_json("/api/status")
        monitor = data["monitors"][0]
        center_x = monitor["x"] + (monitor["width"] - 1) / 2
        center_y = monitor["y"] + (monitor["height"] - 1) / 2
        self.assertAlmostEqual(data["cursor"]["x"], center_x, delta=2)
        self.assertAlmostEqual(data["cursor"]["y"], center_y, delta=2)
        before = dict(data["cursor"])
        status, _ = self.s.action("move_mouse", dx=100, dy=50)
        self.assertEqual(status, 200)
        _, data = self.s.get_json("/api/status")
        self.assertEqual(data["cursor"]["x"], before["x"] + 100)
        self.assertEqual(data["cursor"]["y"], before["y"] + 50)


    # -- basic actions ------------------------------------------------------
    def test_media(self):
        status, data = self.s.action("media", key="play_pause")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])

    def test_media_invalid_key(self):
        status, data = self.s.action("media", key="selfdestruct")
        self.assertEqual(status, 400)
        self.assertFalse(data["ok"])

    def test_unknown_action(self):
        status, data = self.s.action("hack")
        self.assertEqual(status, 400)

    def test_invalid_json(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.s.port, timeout=10)
        connection.request("POST", "/api/action", body=b"{this is not json",
                           headers={"X-Token": TOKEN, "Content-Type": "application/json"})
        response = connection.getresponse()
        data = json.loads(response.read() or b"{}")
        connection.close()
        self.assertEqual(response.status, 400)
        self.assertFalse(data["ok"])

    def test_type_text_limit(self):
        status, _ = self.s.action("type_text", text="x" * 501)
        self.assertEqual(status, 400)

    # -- power --------------------------------------------------------------
    def test_shutdown_requires_confirm(self):
        status, data = self.s.action("shutdown", confirm=False)
        self.assertEqual(status, 400)
        self.assertIn("confirm", data["error"])

    def test_shutdown_and_cancel(self):
        status, data = self.s.action("shutdown", confirm=True, seconds=60)
        self.assertEqual(status, 200)
        _, info = self.s.get_json("/api/status")
        self.assertTrue(info["security"]["shutdown_pending"])
        self.assertGreater(info["security"]["seconds_left"], 0)

        status, data = self.s.action("cancel_shutdown")
        self.assertEqual(status, 200)
        _, info = self.s.get_json("/api/status")
        self.assertFalse(info["security"]["shutdown_pending"])

    def test_cancel_without_pending(self):
        status, data = self.s.action("cancel_shutdown")
        self.assertEqual(status, 400)

    def test_safe_mode_blocks(self):
        self.s.srv.cfg["safe_mode"] = True
        try:
            status, data = self.s.action("shutdown", confirm=True)
            self.assertEqual(status, 403)
            self.assertIn("safe mode", data["error"])
            _, info = self.s.get_json("/api/status")
            self.assertTrue(info["security"]["safe_mode"])
            self.assertNotIn("shutdown", info["actions"])
        finally:
            self.s.srv.cfg["safe_mode"] = False

    # -- url / apps ---------------------------------------------------------
    def test_url_invalid_scheme(self):
        for bad in ("file:///C:/Windows/notepad.exe", "javascript:alert(1)", "ftp://x.com"):
            status, data = self.s.action("open_url", url=bad)
            self.assertEqual(status, 400, bad)

    def test_url_empty(self):
        status, _ = self.s.action("open_url", url="")
        self.assertEqual(status, 400)

    def test_unknown_app(self):
        status, _ = self.s.action("open_app", app="does-not-exist")
        self.assertEqual(status, 400)

    def test_valid_app(self):
        status, data = self.s.action("open_app", app="notepad")
        self.assertEqual(status, 200)
        self.assertIn("dry-run", data["message"])

    def test_allowed_domains(self):
        self.s.srv.cfg["allowed_domains"] = ["*.youtube.com", "github.com"]
        status, _ = self.s.action("open_url", url="https://evil.example/x")
        self.assertEqual(status, 400)
        status, _ = self.s.action("open_url", url="https://www.youtube.com/watch?v=1")
        self.assertEqual(status, 200)
        status, _ = self.s.action("open_url", url="https://github.com/")
        self.assertEqual(status, 200)

    # -- screenshot and static files ---------------------------------------
    def test_screenshot_get(self):
        status, content, mime = self.s.request("GET", f"/api/screenshot?t={TOKEN}")
        self.assertEqual(status, 200)
        self.assertEqual(mime, "image/png")
        self.assertTrue(content.startswith(b"\x89PNG"))

    def test_screenshot_width_clamped(self):
        for width in ("800", "10", "99999", "abc"):
            status, content, mime = self.s.request(
                "GET", f"/api/screenshot?t={TOKEN}&width={width}")
            self.assertEqual(status, 200, width)
            self.assertEqual(mime, "image/png")
            self.assertTrue(content.startswith(b"\x89PNG"))

    def test_screenshot_action(self):
        status, data = self.s.action("screenshot")
        self.assertEqual(status, 200)
        self.assertTrue(data["png_base64"])

    # -- pointer v1.1 -------------------------------------------------------
    def test_move_mouse(self):
        status, data = self.s.action("move_mouse", dx=10, dy=-5)
        self.assertEqual(status, 200)
        self.assertIn("dry-run", data["message"])

    def test_scroll(self):
        status, data = self.s.action("scroll", dy=3)
        self.assertEqual(status, 200)
        self.assertIn("scroll 3", data["message"])
        status, data = self.s.action("scroll", dy=-2)
        self.assertEqual(status, 200)
        self.assertIn("scroll -2", data["message"])

    def test_scroll_zero(self):
        status, _ = self.s.action("scroll", dy=0)
        self.assertEqual(status, 400)

    def test_scroll_clamped(self):
        status, data = self.s.action("scroll", dy=99999)
        self.assertEqual(status, 200)
        self.assertIn("scroll 2000", data["message"])

    # -- continuous scrolling v1.10 ----------------------------------------
    def test_smooth_scroll(self):
        status, data = self.s.action("scroll_start", dy=-120, speed=6)
        self.assertEqual(status, 200)
        self.assertEqual(data["direction"], "down")
        self.assertEqual(data["speed"], 6)
        time.sleep(0.30)
        status, data = self.s.action("scroll_stop")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(data["frames"], 8, data)
        self.assertGreater(data["units"], 0)
        self.assertGreater(data["duration_ms"], 200)

    def test_smooth_scroll_direction_and_restart(self):
        status, data = self.s.action("scroll_start", dy=120, speed=3)
        self.assertEqual(status, 200)
        self.assertEqual(data["direction"], "up")
        # Starting again cancels the previous loop instead of stacking two.
        status, _ = self.s.action("scroll_start", dy=-120, speed=3)
        self.assertEqual(status, 200)
        status, data = self.s.action("scroll_stop")
        self.assertEqual(status, 200)

    def test_smooth_scroll_validation(self):
        status, _ = self.s.action("scroll_start", dy=0)
        self.assertEqual(status, 400)
        status, data = self.s.action("scroll_start", dy=120, speed=99)
        self.assertEqual(status, 200)
        self.assertEqual(data["speed"], 10)  # clamped, never rejected
        self.s.action("scroll_stop")
        status, data = self.s.action("scroll_stop")  # stopping an idle loop is fine
        self.assertEqual(status, 200)
        self.assertEqual(data["frames"], 0)

    def test_mouse_down_and_up(self):
        for action in ("mouse_down", "mouse_up"):
            status, data = self.s.action(action, button="left")
            self.assertEqual(status, 200, action)
            self.assertIn("dry-run", data["message"])
        status, _ = self.s.action("mouse_down", button="side")
        self.assertEqual(status, 400)
        status, _ = self.s.action("click", button="side")
        self.assertEqual(status, 400)

    def test_middle_button(self):
        for action, message in (
            ("click", "click middle"),
            ("mouse_down_at", "mouse_down_at middle"),
            ("mouse_up_at", "mouse_up_at middle"),
        ):
            kwargs = {"button": "middle"}
            if action.endswith("_at"):
                kwargs.update(monitor=1, nx=0.5, ny=0.5)
            status, data = self.s.action(action, **kwargs)
            self.assertEqual(status, 200, action)
            self.assertIn(message, data["message"])
        status, _ = self.s.action("click", button="side")
        self.assertEqual(status, 400)

    def test_double_click(self):
        status, data = self.s.action("double_click", button="left")
        self.assertEqual(status, 200)
        self.assertIn("double click left", data["message"])
        status, data = self.s.action("double_click")
        self.assertEqual(status, 200)
        self.assertIn("double click left", data["message"])
        _, info = self.s.get_json("/api/status")
        self.assertIn("double_click", info["actions"])

    def test_double_click_invalid_button(self):
        status, _ = self.s.action("double_click", button="side")
        self.assertEqual(status, 400)

    def test_screenshot_specific_monitor(self):
        available = len(server.monitor_regions())
        connection = http.client.HTTPConnection("127.0.0.1", self.s.port, timeout=10)
        connection.request("GET", f"/api/screenshot?t={TOKEN}&monitor=1")
        response = connection.getresponse()
        content = response.read()
        header = response.getheader("X-Monitors", "")
        connection.close()
        if available == 0:
            self.assertEqual(response.status, 400)
        else:
            self.assertEqual(response.status, 200)
            self.assertTrue(content.startswith(b"\x89PNG"))
            self.assertEqual(header, str(available))

    def test_screenshot_invalid_monitor(self):
        for bad in ("999", "abc", "-1"):
            status, data = self.s.get_json(f"/api/screenshot?monitor={bad}")
            self.assertEqual(status, 400, bad)
            self.assertFalse(data["ok"])

    def test_unknown_api_route(self):
        status, _ = self.s.get_json("/api/whatever")
        self.assertEqual(status, 404)

    def test_traversal_rejected(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.s.port, timeout=10)
        connection.request("GET", "/../server.py")
        response = connection.getresponse()
        response.read()
        connection.close()
        self.assertEqual(response.status, 404)

    def test_rate_limit(self):
        self.s.srv.cfg["requests_per_minute"] = 3
        codes = []
        for _ in range(6):
            status, _ = self.s.get_json("/api/health")
            codes.append(status)
        self.assertIn(429, codes)
        self.assertIn(200, codes)

    def test_pointer_limit_separate(self):
        """Pointer actions do not consume the general quota (the touch pad sends many)."""
        self.s.srv.cfg["requests_per_minute"] = 2
        for _ in range(5):
            status, _ = self.s.action("move_mouse", dx=1, dy=1)
            self.assertEqual(status, 200)
        codes = [self.s.get_json("/api/health")[0] for _ in range(4)]
        self.assertEqual(codes[:2], [200, 200])
        self.assertEqual(codes[2:], [429, 429])


class TestValidation(unittest.TestCase):
    """No server: targeted validation checks."""

    def test_url_allowed(self):
        self.assertTrue(server._url_allowed("https://example.com/a", []))
        self.assertFalse(server._url_allowed("file:///C:/x", []))
        self.assertFalse(server._url_allowed("https://example.com", ["*.google.com"]))
        self.assertTrue(server._url_allowed("https://a.google.com", ["*.google.com"]))
        self.assertTrue(server._url_allowed("https://google.com", ["*.google.com"]))

    def test_int_clamped(self):
        self.assertEqual(server._int_clamped("50", 1, 300, 20), 50)
        self.assertEqual(server._int_clamped("9999", 1, 300, 20), 300)
        self.assertEqual(server._int_clamped("garbage", 1, 300, 20), 20)
        self.assertEqual(server._int_clamped(None, 1, 300, 20), 20)


class TestQr(unittest.TestCase):
    """Built-in QR generator (qr.py), no external dependencies."""

    @staticmethod
    def matrix_from_svg(svg: str, scale: int = 8, border: int = 4) -> list[list[bool]]:
        import re

        if not svg.startswith('<?xml version="1.0"'):
            raise AssertionError("the SVG does not start with the XML declaration")
        side = int(re.search(r'width="(\d+)"', svg).group(1))
        n = side // scale - 2 * border
        grid = [[False] * n for _ in range(n)]
        for found in re.finditer(r"M(\d+) (\d+)h(\d+)v(\d+)h-(\d+)z", svg):
            x, y, width = (int(found.group(i)) for i in (1, 2, 3))
            row = y // scale - border
            first = x // scale - border
            for column in range(first, first + width // scale):
                grid[row][column] = True
        return grid

    def test_total_codewords_match(self):
        for version in range(1, 11):
            for level in "LMQH":
                blocks = qr.BLOCKS[version][level]
                total = sum(number * data for number, data in blocks[1]) + (
                    sum(number for number, _ in blocks[1]) * blocks[0])
                self.assertEqual(total, qr.TOTAL_CODEWORDS[version],
                                 f"version {version} level {level}")

    def test_known_capacities(self):
        self.assertEqual(qr.byte_capacity("M", 1), 14)
        self.assertEqual(qr.byte_capacity("L", 1), 17)
        self.assertEqual(qr.byte_capacity("M", 4), 62)
        self.assertEqual(qr.byte_capacity("M"), 213)

    def test_format_bits(self):
        # Level M (00) and mask 0 per the spec: 101010000010010
        expected = [int(b) for b in "101010000010010"]
        self.assertEqual(qr._format_info("M", 0), expected)
        self.assertEqual(qr._format_info("L", 0), [int(b) for b in "111011111000100"])

    def test_matrix_sizes(self):
        self.assertEqual(len(qr.matrix("hello")), 21)
        self.assertEqual(len(qr.matrix(b"x" * 61, "M")), 33)
        self.assertEqual(len(qr.matrix(b"x" * 200, "M")), 57)
        with self.assertRaises(qr.QRError):
            qr.matrix(b"x" * 500, "H")

    def test_ascii_and_svg_match(self):
        text = "http://192.168.1.100:8765/?t=abc123"
        m = qr.matrix(text)
        n = len(m)
        drawing = qr.ascii(text, border=1)
        lines = drawing.splitlines()
        self.assertEqual(len(lines), n + 2)
        self.assertTrue(all(len(line) == (n + 2) * 2 for line in lines))
        self.assertEqual(self.matrix_from_svg(qr.svg(text, scale=8, border=4)), m)

    def test_non_ascii_text(self):
        # 6 characters, 18 UTF-8 bytes: version 2.
        self.assertEqual(len(qr.matrix("日本語テスト")), 25)


class TestQrHttp(unittest.TestCase):
    PUBLIC_URL = "http://192.168.1.50:8765/?t=ABC"

    def setUp(self):
        self.s = RunningServer(public_url=self.PUBLIC_URL)

    def tearDown(self):
        self.s.stop()

    def test_qr_requires_token(self):
        status, data = self.s.get_json("/api/qr", token=None)
        self.assertEqual(status, 401)

    def test_qr_svg_correct(self):
        status, content, mime = self.s.request("GET", "/api/qr")
        self.assertEqual(status, 200)
        self.assertTrue(mime.startswith("image/svg+xml"))
        svg = content.decode("utf-8")
        self.assertIn("<svg", svg)
        self.assertEqual(TestQr.matrix_from_svg(svg), qr.matrix(self.PUBLIC_URL))

    def test_qr_token_via_query(self):
        status, content, _ = self.s.request("GET", f"/api/qr?t={TOKEN}", token=None)
        self.assertEqual(status, 200)
        self.assertIn(b"<svg", content)

    def test_access_url_uses_local_ip(self):
        cfg = base_config()
        cfg["public_url"] = ""
        url = server.access_url(cfg, 1234)
        self.assertTrue(url.startswith("http://"))
        self.assertTrue(url.endswith(f":1234/?t={TOKEN}"))


class TestStream(unittest.TestCase):
    """/api/stream endpoint and v1.3 actions (screen mirror)."""

    def setUp(self):
        self.s = RunningServer()

    def tearDown(self):
        self.s.stop()

    def test_stream_requires_token(self):
        status, data = self.s.get_json("/api/stream", token=None)
        self.assertEqual(status, 401)

    def test_stream_returns_image(self):
        status, content, mime = self.s.request("GET", f"/api/stream?t={TOKEN}")
        self.assertEqual(status, 200)
        self.assertIn(mime, ("image/jpeg", "image/png"))
        self.assertGreater(len(content), 0)

    def test_stream_headers(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.s.port, timeout=10)
        connection.request("GET", f"/api/stream?t={TOKEN}")
        response = connection.getresponse()
        response.read()
        connection.close()
        self.assertEqual(response.status, 200)
        self.assertIn("x", response.getheader("X-Frame", ""))
        self.assertTrue(response.getheader("X-Monitors", "").isdigit())
        self.assertTrue(response.getheader("X-Capture-Time", "").isdigit())

    def test_stream_invalid_format(self):
        status, _ = self.s.get_json("/api/stream?format=bmp")
        self.assertEqual(status, 400)

    def test_stream_width_and_quality_clamped(self):
        for query in ("width=10", "width=99999", "quality=1", "quality=999", "width=abc"):
            status, content, mime = self.s.request("GET", f"/api/stream?t={TOKEN}&{query}")
            self.assertEqual(status, 200, query)
            self.assertIn(mime, ("image/jpeg", "image/png"))

    def test_stream_invalid_monitor(self):
        status, _ = self.s.get_json("/api/stream?monitor=99")
        self.assertEqual(status, 400)

    def test_stream_png_format(self):
        status, content, mime = self.s.request("GET", f"/api/stream?t={TOKEN}&format=png")
        self.assertEqual(status, 200)
        self.assertEqual(mime, "image/png")
        self.assertTrue(content.startswith(b"\x89PNG"))

    def test_v1_3_actions_announced(self):
        _, data = self.s.get_json("/api/status")
        for action in ("move_mouse_at", "click_at", "mouse_down_at",
                       "mouse_up_at", "key"):
            self.assertIn(action, data["actions"])
        self.assertEqual(data["version"], server.VERSION)

    def test_key_valid_and_unknown(self):
        status, data = self.s.action("key", key="enter")
        self.assertEqual(status, 200)
        self.assertIn("dry-run", data["message"])
        status, _ = self.s.action("key", key="control")
        self.assertEqual(status, 400)

    def test_alt_tab_action(self):
        """v1.24: the phone can switch windows with Alt+Tab."""
        self.assertIn("alt_tab", server.AVAILABLE_ACTIONS)
        status, data = self.s.action("alt_tab")
        self.assertEqual(status, 200)
        self.assertIn("dry-run", data["message"])

    def test_win_tab_action(self):
        """v1.25: the phone can open Windows Task View with Win+Tab."""
        self.assertIn("win_tab", server.AVAILABLE_ACTIONS)
        status, data = self.s.action("win_tab")
        self.assertEqual(status, 200)
        self.assertIn("dry-run", data["message"])

    def test_absolute_actions(self):
        available = len(server.monitor_regions())
        if available == 0:
            self.skipTest("no monitors")
        for action in ("move_mouse_at", "click_at", "mouse_down_at", "mouse_up_at"):
            status, data = self.s.action(action, monitor=1, nx=0.5, ny=0.5)
            self.assertEqual(status, 200, action)
            self.assertIn("dry-run", data["message"])

    def test_absolute_action_validation(self):
        available = len(server.monitor_regions())
        if available == 0:
            self.skipTest("no monitors")
        status, _ = self.s.action("click_at", monitor=99, nx=0.5, ny=0.5)
        self.assertEqual(status, 400)
        status, _ = self.s.action("click_at", monitor=1, nx=1.5, ny=0.5)
        self.assertEqual(status, 400)
        status, _ = self.s.action("click_at", monitor=1, nx=0.5, ny=0.5, button="side")
        self.assertEqual(status, 400)
        status, _ = self.s.action("click_at", monitor=1)
        self.assertEqual(status, 400)

    def test_stream_own_limit(self):
        s = RunningServer(stream_requests_per_minute=3)
        try:
            for _ in range(3):
                status, _, _ = s.request("GET", "/api/stream")
                self.assertEqual(status, 200)
            status, _, _ = s.request("GET", "/api/stream")
            self.assertEqual(status, 429)
            status, _ = s.get_json("/api/status")
            self.assertEqual(status, 200)
        finally:
            s.stop()

    def test_png_channels_correct(self):
        # Regression: the built-in PNG must swap R/B (BGRA -> RGBA).
        import zlib

        data = bytes([10, 20, 30, 0]) * 4  # BGRA pixel: B=10, G=20, R=30
        png = server._png_from_bgra(data, 2, 2)
        self.assertTrue(png.startswith(b"\x89PNG"))
        start = png.index(b"IDAT")
        length = int.from_bytes(png[start - 4:start], "big")
        raw = zlib.decompress(png[start + 4:start + 4 + length])
        self.assertEqual(raw[1:9], bytes([30, 20, 10, 255] * 2))


class TestStreamProducer(unittest.TestCase):
    """v1.18: background producer, ETag and 304 answers."""

    FIXED = (b"fake-frame", "image/jpeg", 640, 360, 4)

    def test_etag_and_304_when_the_screen_does_not_change(self):
        with mock.patch.object(server, "stream_frame", return_value=self.FIXED):
            s = RunningServer(stream_producer=True)
            try:
                status, content, _ = s.request("GET", "/api/stream")
                self.assertEqual(status, 200)
                self.assertEqual(content, b"fake-frame")
                etag = s.last_headers.get("etag", "")
                self.assertTrue(etag)
                status, content, _ = s.request(
                    "GET", "/api/stream", headers={"If-None-Match": etag})
                self.assertEqual(status, 304)
                self.assertEqual(content, b"")
            finally:
                s.stop()

    def test_stream_works_without_the_producer(self):
        with mock.patch.object(server, "stream_frame", return_value=self.FIXED):
            s = RunningServer(stream_producer=False)
            try:
                status, content, mime = s.request("GET", "/api/stream")
                self.assertEqual(status, 200)
                self.assertEqual(content, b"fake-frame")
                self.assertEqual(mime, "image/jpeg")
            finally:
                s.stop()

    def test_producer_is_stopped_with_the_server(self):
        with mock.patch.object(server, "stream_frame", return_value=self.FIXED):
            s = RunningServer(stream_producer=True)
            s.request("GET", "/api/stream")
            producer = list(s.srv.producers._items.values())[0]
            try:
                s.stop()
                deadline = time.monotonic() + 3
                while producer.is_alive() and time.monotonic() < deadline:
                    time.sleep(0.02)
            finally:
                self.assertFalse(producer.is_alive())


class TestStreamImage(unittest.TestCase):
    """Frame-encoder checks without starting a server."""

    def test_stream_frame_can_see_screen(self):
        # Dry-run mode only simulates actions; reading the screen stays real
        # (so the mirror can be verified without clicking on the machine).
        if not server.monitor_regions():
            self.skipTest("no monitors")
        body, mime, width, height, ms = server.stream_frame(1, 1280, 70, "auto")
        self.assertIn(mime, ("image/jpeg", "image/png"))
        self.assertTrue(body.startswith(b"\xff\xd8") or body.startswith(b"\x89PNG"))
        self.assertGreater(width, 1)
        self.assertGreater(height, 1)
        self.assertLessEqual(width, 1280)
        self.assertGreaterEqual(ms, 0)

    def test_jpeg_format_without_pillow_fails(self):
        previous = os.environ.pop("MANDO_DRY_RUN", None)
        try:
            if server._PIL_IMAGE is not None:
                # With Pillow available, the real JPEG frame must work.
                if not server.monitor_regions():
                    self.skipTest("no monitors")
                body, mime, width, height, _ = server.stream_frame(1, 640, 60, "jpeg")
                self.assertEqual(mime, "image/jpeg")
                self.assertTrue(body.startswith(b"\xff\xd8"))
                self.assertGreater(width, 0)
            else:
                with self.assertRaises(server.ActionError):
                    server.stream_frame(1, 640, 60, "jpeg")
        finally:
            if previous is not None:
                os.environ["MANDO_DRY_RUN"] = previous


class TestAwayMode(unittest.TestCase):
    """v1.27: away mode decides whether non-LAN clients are served."""

    def test_lan_addresses(self):
        self.assertTrue(server.is_lan_address("127.0.0.1"))
        self.assertTrue(server.is_lan_address("::1"))
        self.assertTrue(server.is_lan_address("192.168.1.34"))
        self.assertTrue(server.is_lan_address("10.0.0.5"))
        self.assertTrue(server.is_lan_address("172.20.3.4"))
        self.assertTrue(server.is_lan_address("::ffff:192.168.0.2"))

    def test_remote_addresses(self):
        self.assertFalse(server.is_lan_address("8.8.8.8"))
        self.assertFalse(server.is_lan_address("100.64.1.2"))  # Tailscale
        self.assertFalse(server.is_lan_address("not-an-ip"))

    def test_away_info_uses_config_url(self):
        cfg = {"token": "abc", "away_mode": True,
               "away_url": "https://example.trycloudflare.com"}
        info = server.away_info(cfg, 8765)
        self.assertTrue(info["enabled"])
        self.assertEqual(info["source"], "config")
        self.assertEqual(info["url"],
                         "https://example.trycloudflare.com?t=abc")

    def test_away_info_keeps_a_token_already_in_the_url(self):
        cfg = {"token": "abc", "away_mode": True,
               "away_url": "https://example.test/?t=abc&x=1"}
        info = server.away_info(cfg, 8765)
        self.assertEqual(info["url"], "https://example.test/?t=abc&x=1")

    def test_away_info_without_link(self):
        with mock.patch.object(server, "tailscale_info", return_value=None):
            info = server.away_info({"token": "abc", "away_url": ""}, 8765)
        self.assertEqual(info["url"], "")
        self.assertEqual(info["source"], "none")
        self.assertFalse(info["enabled"])

    def test_away_info_from_tailscale(self):
        fake = {"ip": "100.101.102.103", "dns_name": "pc.tailnet.ts.net",
                "online": True}
        with mock.patch.object(server, "tailscale_info", return_value=fake):
            info = server.away_info({"token": "abc", "away_url": ""}, 8765)
        self.assertEqual(info["source"], "tailscale")
        self.assertEqual(info["url"], "http://100.101.102.103:8765/?t=abc")
        self.assertEqual(info["tailscale"], fake)

    def test_set_away_persists_and_shows_in_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"token": TOKEN, "away_mode": False}),
                            encoding="utf-8")
            running = RunningServer(config_path=path)
            try:
                _status, data = running.get_json("/api/status")
                self.assertFalse(data["away"]["enabled"])
                state = running.srv.set_away(True, "https://away.example")
                self.assertTrue(state["enabled"])
                self.assertEqual(state["source"], "config")
                saved = json.loads(path.read_text(encoding="utf-8"))
                self.assertTrue(saved["away_mode"])
                self.assertEqual(saved["away_url"], "https://away.example")
                running.srv.invalidate_status()
                _status, data = running.get_json("/api/status")
                self.assertTrue(data["away"]["enabled"])
                self.assertEqual(data["away"]["url"],
                                 "https://away.example?t=" + TOKEN)
            finally:
                running.stop()

    def test_away_mode_off_refuses_remote_clients(self):
        running = RunningServer(away_mode=False)
        try:
            with mock.patch.object(server, "is_lan_address",
                                   return_value=False):
                status, data = running.get_json("/api/status")
                self.assertEqual(status, 403)
                self.assertIn("away mode is off", data["error"])
                self.assertEqual(data["code"], 403)
                health, _content, _mime = running.request(
                    "GET", "/api/health", token=None)
                self.assertEqual(health, 200)
        finally:
            running.stop()

    def test_away_mode_on_serves_remote_clients(self):
        running = RunningServer(away_mode=True,
                                away_url="https://away.example")
        try:
            with mock.patch.object(server, "is_lan_address",
                                   return_value=False):
                status, data = running.get_json("/api/status")
            self.assertEqual(status, 200)
            self.assertTrue(data["away"]["enabled"])
            self.assertEqual(data["away"]["source"], "config")
        finally:
            running.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)


class FakeRelease:
    """Minimal stand-in for the JSON payload of the GitHub Releases API."""

    def __init__(self, tag: str = "v1.13.0", url: str = "https://example.test/release") -> None:
        self.payload = {
            "tag_name": tag,
            "html_url": url,
            "published_at": "2026-12-13T20:00:00Z",
            "prerelease": False,
        }
        self.requests: list = []


def fake_fetcher(release: FakeRelease | Exception):
    def fetch(repo: str) -> dict:
        if isinstance(release, Exception):
            raise release
        release.requests.append(repo)
        return {
            "tag": release.payload["tag_name"],
            "url": release.payload["html_url"],
            "published_at": release.payload["published_at"],
            "prerelease": release.payload["prerelease"],
        }

    return fetch


class TestUpdateChecker(unittest.TestCase):
    def test_compare_versions(self):
        cases = [
            ("1.12", "1.12", 0),
            ("1.12", "1.13", -1),
            ("1.13", "1.12", 1),
            ("v1.12.0", "1.12", 0),
            ("1.99", "1.100", -1),
            ("2.0", "1.99", 1),
            ("1.12", "1.12.1", -1),
        ]
        for left, right, expected in cases:
            with self.subTest(left=left, right=right):
                self.assertEqual(updates.compare_versions(left, right), expected)

    def test_version_tuple(self):
        self.assertEqual(updates.version_tuple("v1.12.3"), (1, 12, 3))
        self.assertEqual(updates.version_tuple(" 1.12 "), (1, 12))
        self.assertIsNone(updates.version_tuple("latest"))
        self.assertIsNone(updates.version_tuple(None))
        with self.assertRaises(ValueError):
            updates.compare_versions("one", "1.0")

    def test_reports_newer_release(self):
        release = FakeRelease("v1.13.0")
        checker = updates.UpdateChecker("1.12", fetcher=fake_fetcher(release))
        result = checker.check()
        self.assertTrue(result["available"])
        self.assertEqual(result["latest"], "1.13.0")
        self.assertEqual(result["url"], "https://example.test/release")
        self.assertIsNone(result["error"])
        self.assertIsNotNone(result["checked_at"])
        self.assertTrue(checker.available)

    def test_up_to_date_and_older_releases(self):
        for tag in ("v1.12.0", "v1.11.9"):
            with self.subTest(tag=tag):
                checker = updates.UpdateChecker("1.12", fetcher=fake_fetcher(FakeRelease(tag)))
                result = checker.check()
                self.assertFalse(result["available"])
                self.assertIsNone(result["error"])

    def test_network_failure_is_safe(self):
        release = OSError("offline")
        checker = updates.UpdateChecker("1.12", fetcher=fake_fetcher(release),
                                        feed_fetcher=fake_fetcher(release))
        result = checker.check()
        self.assertFalse(result["available"])
        self.assertEqual(result["error"], "OSError")
        self.assertEqual(result["current"], "1.12")
        self.assertEqual(result["latest"], None)

    def test_result_is_cached_and_force_refreshes(self):
        release = FakeRelease("v1.13.0")
        checker = updates.UpdateChecker("1.12", fetcher=fake_fetcher(release))
        checker.check()
        checker.check()
        self.assertEqual(len(release.requests), 1)
        checker.check(force=True)
        self.assertEqual(len(release.requests), 2)

    def test_disabled_checker_never_calls_network(self):
        def boom(repo: str) -> dict:
            raise AssertionError("network must not be used")

        checker = updates.UpdateChecker("1.12", enabled=False, fetcher=boom)
        result = checker.check(force=True)
        self.assertFalse(result["enabled"])
        self.assertFalse(result["available"])

    def test_fetch_latest_release_parses_response(self):
        import json as _json

        class FakeResponse:
            def __init__(self, payload: bytes) -> None:
                self.payload = payload
                self.status = 200

            def read(self) -> bytes:
                return self.payload

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        seen: dict = {}

        def fake_urlopen(request, timeout=None):
            seen["url"] = request.full_url
            seen["accept"] = request.get_header("Accept")
            seen["ua"] = request.get_header("User-agent")
            return FakeResponse(_json.dumps({
                "tag_name": "v9.0.0",
                "html_url": "https://example.test/releases/v9.0.0",
                "published_at": "2026-12-13T20:00:00Z",
                "prerelease": True,
            }).encode("utf-8"))

        original = updates.urllib.request.urlopen
        updates.urllib.request.urlopen = fake_urlopen
        try:
            release = updates.fetch_latest_release("someone/repo")
        finally:
            updates.urllib.request.urlopen = original

        self.assertEqual(release["tag"], "v9.0.0")
        self.assertEqual(release["url"], "https://example.test/releases/v9.0.0")
        self.assertTrue(release["prerelease"])
        self.assertIn("/repos/someone/repo/releases/latest", seen["url"])
        self.assertEqual(seen["ua"], "Phonemote-update-check")


    def test_env_variable_overrides_api_url(self):
        import json as _json

        class FakeResponse:
            def read(self) -> bytes:
                return _json.dumps({"tag_name": "v9.0.0"}).encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        seen: dict = {}

        def fake_urlopen(request, timeout=None):
            seen["url"] = request.full_url
            return FakeResponse()

        original = updates.urllib.request.urlopen
        previous = os.environ.get("MANDO_UPDATE_URL")
        updates.urllib.request.urlopen = fake_urlopen
        os.environ["MANDO_UPDATE_URL"] = "http://127.0.0.1:9/latest"
        try:
            updates.fetch_latest_release("any/repo")
        finally:
            updates.urllib.request.urlopen = original
            if previous is None:
                os.environ.pop("MANDO_UPDATE_URL", None)
            else:
                os.environ["MANDO_UPDATE_URL"] = previous
        self.assertEqual(seen["url"], "http://127.0.0.1:9/latest")


class TestUpdateApi(unittest.TestCase):
    def setUp(self) -> None:
        self.release = FakeRelease("v1.99.0")
        self.server = RunningServer(check_updates=True)
        self.server.srv.updates = updates.UpdateChecker(
            self.server.srv.updates.current, fetcher=fake_fetcher(self.release))

    def tearDown(self) -> None:
        self.server.stop()

    def test_update_endpoint_requires_token(self):
        status, content, _ = self.server.request("GET", "/api/update", token=None)
        self.assertEqual(status, 401)

    def test_update_endpoint_reports_release(self):
        status, data = self.server.get_json("/api/update")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertTrue(data["available"])
        self.assertEqual(data["latest"], "1.99.0")
        self.assertEqual(data["current"], server.VERSION)
        self.assertEqual(data["url"], "https://example.test/release")

    def test_update_endpoint_force_refreshes(self):
        self.server.get_json("/api/update")
        self.server.get_json("/api/update?force=1")
        self.assertEqual(len(self.release.requests), 2)

    def test_status_includes_update_available(self):
        self.server.get_json("/api/update")
        status, data = self.server.get_json("/api/status")
        self.assertEqual(status, 200)
        self.assertTrue(data["update_available"])
        self.assertEqual(data["version"], server.VERSION)

    def test_push_event_refreshes_from_feed(self):
        self.server.srv.updates = updates.UpdateChecker(
            server.VERSION,
            fetcher=fake_fetcher(OSError("api down")),
            feed_fetcher=fake_fetcher(FakeRelease("v1.99.0")),
        )
        self.server.srv._on_push_message("v1.99.0")
        deadline = time.time() + 2
        while time.time() < deadline and not self.server.srv.updates.available:
            time.sleep(0.02)
        self.assertTrue(self.server.srv.updates.available)
        self.assertEqual(self.server.srv.updates.snapshot()["source"], "feed")


FEED_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Release notes from Phonemote</title>
  <entry>
    <title>v1.14.0</title>
    <link rel="alternate" type="text/html" href="https://github.com/MateoNova/Phonemote/releases/tag/v1.14.0"/>
    <updated>2026-12-13T23:00:00Z</updated>
  </entry>
  <entry>
    <title>v1.13.0</title>
    <link rel="alternate" type="text/html" href="https://github.com/MateoNova/Phonemote/releases/tag/v1.13.0"/>
    <updated>2026-12-12T23:00:00Z</updated>
  </entry>
</feed>"""


class TestUpdateFeed(unittest.TestCase):
    def test_parse_feed_reads_newest_versioned_entry(self):
        release = updates.parse_feed(FEED_XML)
        self.assertEqual(release["tag"], "v1.14.0")
        self.assertEqual(
            release["url"],
            "https://github.com/MateoNova/Phonemote/releases/tag/v1.14.0")
        self.assertEqual(release["published_at"], "2026-12-13T23:00:00Z")

    def test_parse_feed_rejects_feed_without_versions(self):
        with self.assertRaises(ValueError):
            updates.parse_feed(
                '<feed xmlns="http://www.w3.org/2005/Atom">'
                '<entry><title>draft release</title></entry></feed>')

    def test_parse_feed_accepts_release_names_without_bare_tag(self):
        text = (
            '<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
            '<title>Phonemote v1.14.0</title>'
            '<link rel="alternate" href="https://example.test/v1.14.0"/>'
            '<updated>2026-12-13T23:00:00Z</updated></entry></feed>')
        release = updates.parse_feed(text)
        self.assertEqual(release["tag"], "v1.14.0")
        self.assertEqual(release["url"], "https://example.test/v1.14.0")

    def test_feed_url_points_at_the_repository(self):
        url = updates.feed_url("someone/repo")
        self.assertEqual(url, "https://github.com/someone/repo/releases.atom")

    def test_detail_snapshot_includes_source(self):
        checker = updates.UpdateChecker("1.12", fetcher=fake_fetcher(FakeRelease("v1.13.0")))
        result = checker.check()
        self.assertEqual(result["source"], "api")

    def test_falls_back_to_feed_when_api_fails(self):
        checker = updates.UpdateChecker(
            "1.12",
            fetcher=fake_fetcher(OSError("rate limited")),
            feed_fetcher=fake_fetcher(FakeRelease("v1.16.0")),
        )
        result = checker.check()
        self.assertTrue(result["available"])
        self.assertEqual(result["latest"], "1.16.0")
        self.assertEqual(result["source"], "feed")
        self.assertIsNone(result["error"])

    def test_both_channels_down_reports_error(self):
        checker = updates.UpdateChecker(
            "1.12",
            fetcher=fake_fetcher(OSError("api down")),
            feed_fetcher=fake_fetcher(OSError("feed down")),
        )
        result = checker.check()
        self.assertFalse(result["available"])
        self.assertEqual(result["error"], "OSError")

    def test_refresh_from_feed_updates_snapshot(self):
        checker = updates.UpdateChecker(
            "1.12",
            fetcher=fake_fetcher(OSError("api down")),
            feed_fetcher=fake_fetcher(FakeRelease("v1.15.0")),
        )
        result = checker.refresh_from_feed()
        self.assertTrue(result["available"])
        self.assertEqual(result["latest"], "1.15.0")
        self.assertEqual(result["source"], "feed")
        self.assertIsNotNone(result["checked_at"])


class TestPushWatcher(unittest.TestCase):
    def test_url_builds_sse_endpoint(self):
        watcher = updates.PushWatcher(lambda m: None, server="https://ntfy.test/",
                                      topic="/phonemote/releases/")
        self.assertEqual(watcher.url, "https://ntfy.test/phonemote/releases/sse")

    def test_handle_line_dispatches_only_message_events(self):
        got: list[str] = []
        watcher = updates.PushWatcher(got.append)
        watcher._handle_line(b'data: {"event":"open","id":"1"}\n')
        watcher._handle_line(b'data: {"event":"keepalive","id":"2"}\n')
        watcher._handle_line(b'data: not json\n')
        watcher._handle_line(b"event: message\n")
        watcher._handle_line(b'data: {"event":"message","id":"3","message":" v1.14 "}\n')
        self.assertEqual(got, ["v1.14"])

    def test_listen_consumes_stream_until_closed(self):
        class FakeStream:
            status = 200

            def __init__(self) -> None:
                self.lines = [
                    b'data: {"event":"open","id":"1"}\n',
                    b'data: {"event":"message","id":"2","message":"v1.14"}\n',
                ]

            def readline(self) -> bytes:
                return self.lines.pop(0) if self.lines else b""

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        got: list[str] = []
        watcher = updates.PushWatcher(got.append, opener=lambda request, timeout=None: FakeStream())
        with self.assertRaises(ConnectionError):
            watcher._listen()
        self.assertEqual(got, ["v1.14"])

    def test_disabled_watcher_does_not_start_a_thread(self):
        watcher = updates.PushWatcher(lambda m: None, enabled=False)
        watcher.start()
        self.assertIsNone(watcher._thread)


class TestGuiShow(unittest.TestCase):
    """POST /api/gui/show is how a second launch raises the existing window."""

    def setUp(self):
        self.s = RunningServer()

    def tearDown(self):
        self.s.stop()

    def test_loopback_helper(self):
        for ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            self.assertTrue(server.is_loopback(ip))
        for ip in ("192.168.1.5", "::ffff:192.168.1.5", "10.0.0.1", "?"):
            self.assertFalse(server.is_loopback(ip))

    def test_show_without_window_returns_409(self):
        status, content, _ = self.s.request("POST", "/api/gui/show",
                                            body={}, token=None)
        self.assertEqual(status, 409)
        self.assertFalse(json.loads(content)["ok"])

    def test_show_needs_no_token_and_calls_hook(self):
        calls: list[bool] = []
        self.s.srv.gui_show_request = lambda: calls.append(True)
        try:
            status, content, _ = self.s.request("POST", "/api/gui/show",
                                                body={}, token=None)
        finally:
            self.s.srv.gui_show_request = None
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(content)["ok"])
        self.assertEqual(calls, [True])

    def test_show_is_post_only(self):
        status, _, _ = self.s.request("GET", "/api/gui/show")
        self.assertEqual(status, 404)


class TestFocusInfo(unittest.TestCase):
    """The focus payload is sanitised in Python, whatever the helper says."""

    def test_empty_for_junk(self):
        empty = server.focus.clean_focus_info(None)
        self.assertFalse(empty["editable"])
        self.assertEqual(empty["text"], "")
        self.assertEqual(empty["caret"], 0)

    def test_password_never_carries_text(self):
        info = server.focus.clean_focus_info({
            "editable": True, "password": True,
            "control": "ControlType.Edit", "text": "secret", "caret": 6,
        })
        self.assertTrue(info["password"])
        self.assertEqual(info["text"], "")
        self.assertEqual(info["caret"], 0)

    def test_truncates_text_and_caret(self):
        info = server.focus.clean_focus_info({
            "editable": True, "text": "x" * 9000, "caret": 9000,
            "truncated": True,
        })
        self.assertEqual(len(info["text"]), server.focus.MAX_TEXT)
        self.assertEqual(info["caret"], server.focus.MAX_TEXT)
        self.assertTrue(info["truncated"])

    def test_keeps_text_field_content(self):
        info = server.focus.clean_focus_info({
            "editable": True, "control": "ControlType.Document",
            "text": "hola\r\n", "caret": 3,
        })
        self.assertTrue(info["editable"])
        self.assertEqual(info["text"], "hola\r\n")
        self.assertEqual(info["caret"], 3)

    def test_placeholder_is_never_text(self):
        info = server.focus.clean_focus_info({
            "editable": True, "text": "", "caret": 0,
            "placeholder": "Search", "can_set_value": True,
        })
        self.assertEqual(info["text"], "")
        self.assertEqual(info["placeholder"], "Search")
        self.assertTrue(info["can_set_value"])

    def test_placeholder_dropped_when_field_has_text(self):
        info = server.focus.clean_focus_info({
            "editable": True, "text": "Hola", "placeholder": "Search",
        })
        self.assertEqual(info["text"], "Hola")
        self.assertEqual(info["placeholder"], "")

    def test_can_set_value_false_is_kept(self):
        info = server.focus.clean_focus_info({
            "editable": True, "text": "x", "can_set_value": False,
        })
        self.assertFalse(info["can_set_value"])

    def test_password_cannot_set_value(self):
        info = server.focus.clean_focus_info({
            "editable": True, "password": True, "text": "",
            "placeholder": "Password", "can_set_value": True,
        })
        self.assertFalse(info["can_set_value"])
        self.assertEqual(info["placeholder"], "")

    def test_dry_focus_env(self):
        os.environ["MANDO_DRY_FOCUS"] = '{"editable": true, "text": "hi"}'
        try:
            info = server.focus.dry_focus_info()
        finally:
            os.environ.pop("MANDO_DRY_FOCUS", None)
        self.assertIsNotNone(info)
        self.assertEqual(info["text"], "hi")
        self.assertIsNone(server.focus.dry_focus_info())


class TestFocusApi(unittest.TestCase):
    """Left clicks answer with the focused field; /api/focus answers on demand."""

    def setUp(self):
        os.environ["MANDO_DRY_FOCUS"] = json.dumps({
            "editable": True, "control": "ControlType.Edit",
            "text": "Hola que tal", "caret": 3,
        })
        self.s = RunningServer()

    def tearDown(self):
        self.s.stop()
        os.environ.pop("MANDO_DRY_FOCUS", None)

    def test_left_click_carries_keyboard(self):
        status, data = self.s.action("click", button="left")
        self.assertEqual(status, 200)
        self.assertEqual(data["keyboard"]["text"], "Hola que tal")
        self.assertEqual(data["keyboard"]["caret"], 3)
        self.assertTrue(data["keyboard"]["editable"])

    def test_click_at_carries_keyboard(self):
        status, data = self.s.action("click_at", monitor=1, nx=0.1, ny=0.1)
        self.assertEqual(status, 200)
        self.assertIn("keyboard", data)

    def test_right_click_carries_no_keyboard(self):
        status, data = self.s.action("click", button="right")
        self.assertEqual(status, 200)
        self.assertNotIn("keyboard", data)

    def test_right_click_at_carries_no_keyboard(self):
        status, data = self.s.action("click_at", monitor=1, nx=0.1, ny=0.1,
                                     button="right")
        self.assertEqual(status, 200)
        self.assertNotIn("keyboard", data)

    def test_focus_route_returns_keyboard(self):
        status, data = self.s.get_json("/api/focus")
        self.assertEqual(status, 200)
        self.assertEqual(data["keyboard"]["text"], "Hola que tal")

    def test_focus_route_needs_token(self):
        status, data = self.s.get_json("/api/focus", token=None)
        self.assertEqual(status, 401)

    def test_disabled_setting_drops_keyboard(self):
        self.s.stop()
        self.s = RunningServer(auto_keyboard=False)
        status, data = self.s.action("click", button="left")
        self.assertEqual(status, 200)
        self.assertNotIn("keyboard", data)
        status, data = self.s.get_json("/api/focus")
        self.assertEqual(status, 200)
        self.assertFalse(data["keyboard"]["editable"])


if __name__ == "__main__":
    unittest.main()


class TestStaticCache(unittest.TestCase):
    """v1.19: gzip + Cache-Control + ETag/304 for the UI files."""

    @classmethod
    def setUpClass(cls):
        cls.running = RunningServer()

    @classmethod
    def tearDownClass(cls):
        cls.running.stop()

    def test_gzip_and_cache_headers(self):
        status, body, mime = self.running.request(
            "GET", "/app.js", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(status, 200)
        self.assertEqual(mime, "text/javascript; charset=utf-8")
        self.assertEqual(self.running.last_headers.get("content-encoding"), "gzip")
        self.assertTrue(body.startswith(b"\x1f\x8b"))
        self.assertIn("max-age=300", self.running.last_headers.get("cache-control", ""))
        self.assertIn("Accept-Encoding", self.running.last_headers.get("vary", ""))
        etag = self.running.last_headers.get("etag")
        self.assertTrue(etag)

        # Same ETag -> 304, no body at all.
        status, body, _ = self.running.request(
            "GET", "/app.js", headers={"Accept-Encoding": "gzip",
                                       "If-None-Match": etag})
        self.assertEqual(status, 304)
        self.assertEqual(body, b"")

        # Without gzip the file is served plain.
        status, body, _ = self.running.request("GET", "/app.js")
        self.assertEqual(status, 200)
        self.assertNotIn("content-encoding", self.running.last_headers)
        self.assertIn(b"Phonemote", body)


class TestStatusCache(unittest.TestCase):
    """v1.19: /api/status is recomputed at most every 2 s."""

    def test_cached_and_forced(self):
        running = RunningServer()
        try:
            with mock.patch.object(server, "full_status",
                                   wraps=server.full_status) as patched:
                status, _ = running.get_json("/api/status")
                self.assertEqual(status, 200)
                self.assertEqual(patched.call_count, 1)
                running.get_json("/api/status")
                self.assertEqual(patched.call_count, 1)
                running.get_json("/api/status?fresh=1")
                self.assertEqual(patched.call_count, 2)
                # Any action invalidates the cache.
                running.action("move_mouse", dx=1, dy=0)
                running.get_json("/api/status")
                self.assertEqual(patched.call_count, 3)
        finally:
            running.stop()


class TestMirrorWebSocket(unittest.TestCase):
    """v1.19: one WebSocket, binary frames instead of one HTTP GET per frame."""

    def _open(self, running, key: str, path: str = "/api/mirror/ws?monitor=1"):
        sock = socket.create_connection(("127.0.0.1", running.port), timeout=5)
        sock.sendall((
            "GET %s HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n"
            % (path, key)).encode("ascii"))
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
        head, rest = data.split(b"\r\n\r\n", 1)
        return sock, head, rest

    def test_frame_is_pushed(self):
        fake = b"\xff\xd8\x00fake-jpeg\xff\xd9"
        with mock.patch.object(server, "stream_frame",
                               return_value=(fake, "image/jpeg", 640, 360, 4)):
            running = RunningServer()
            try:
                key = base64.b64encode(b"0123456789abcdef").decode("ascii")
                sock, head, rest = self._open(running, key, "/api/mirror/ws?t=%s&monitor=1" % TOKEN)
                try:
                    self.assertIn(b"101", head.split(b"\r\n")[0])
                    self.assertIn(server.ws_accept_key(key).encode("ascii"), head)
                    while len(rest) < 2:
                        rest += sock.recv(4096)
                    self.assertEqual(rest[0] & 0x0F, 2)  # binary
                    length = rest[1] & 0x7F
                    while len(rest) < 2 + length:
                        rest += sock.recv(4096)
                    self.assertEqual(rest[2:2 + length], fake)
                finally:
                    sock.sendall(b"\x88\x80\x00\x00\x00\x00")
                    sock.close()
            finally:
                running.stop()

    def test_requires_token_and_upgrade(self):
        running = RunningServer()
        try:
            status, content, _ = running.request(
                "GET", "/api/mirror/ws?t=wrong", token=None,
                headers={"Upgrade": "websocket",
                         "Sec-WebSocket-Key": "MDEyMzQ1Njc4OWFiY2RlZg=="})
            self.assertEqual(status, 401)
            sock = socket.create_connection(("127.0.0.1", running.port), timeout=5)
            sock.sendall(("GET /api/mirror/ws?t=%s HTTP/1.1\r\nHost: x\r\n\r\n"
                          % TOKEN).encode())
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
            sock.close()
            self.assertIn(b" 400 ", data.split(b"\r\n")[0])
        finally:
            running.stop()


class TestSetEditApi(unittest.TestCase):
    """v1.21: the whole field can be written at once, caret included."""

    def setUp(self):
        self.s = RunningServer()

    def tearDown(self):
        self.s.stop()

    def test_dry_run_accepts_set_edit(self):
        status, data = self.s.action("set_edit", text="Hola, que tal?", caret=14)
        self.assertEqual(status, 200)
        self.assertIn("dry-run", data["message"])

    def test_missing_text(self):
        status, _ = self.s.action("set_edit")
        self.assertEqual(status, 400)

    def test_wrong_text_type(self):
        status, _ = self.s.action("set_edit", text=5)
        self.assertEqual(status, 400)

    def test_invalid_caret(self):
        status, _ = self.s.action("set_edit", text="hola", caret="middle")
        self.assertEqual(status, 400)

    def test_caret_out_of_range(self):
        status, _ = self.s.action("set_edit", text="hola", caret=5000)
        self.assertEqual(status, 400)

    def test_too_long(self):
        status, _ = self.s.action("set_edit", text="x" * 4001)
        self.assertEqual(status, 400)

    def test_listed_in_actions(self):
        status, data = self.s.get_json("/api/status")
        self.assertEqual(status, 200)
        self.assertIn("set_edit", data["actions"])

    def test_combo_key_dry_run(self):
        status, data = self.s.action("key", key="ctrl_a")
        self.assertEqual(status, 200)
        self.assertIn("dry-run", data["message"])


class TestSetEditDispatch(unittest.TestCase):
    """execute_action turns a helper refusal into a 409 for the phone."""

    def setUp(self):
        self.previous = os.environ.pop("MANDO_DRY_RUN", None)

    def tearDown(self):
        if self.previous is not None:
            os.environ["MANDO_DRY_RUN"] = self.previous

    def test_writes_through_the_helper(self):
        calls = []

        class Stub:
            def set_edit(self, text, caret=None):
                calls.append((text, caret))
                return {"ok": True}

        result = server.execute_action("set_edit", {"text": "Hola", "caret": 2},
                                       {}, server.PowerState(), None, Stub())
        self.assertEqual(result["message"], "field updated")
        self.assertEqual(calls, [("Hola", 2)])

    def test_refusal_is_an_action_error(self):
        class Stub:
            def set_edit(self, text, caret=None):
                return {"ok": False, "error": "not_focused"}

        with self.assertRaises(server.ActionError) as raised:
            server.execute_action("set_edit", {"text": "x"}, {},
                                  server.PowerState(), None, Stub())
        self.assertEqual(raised.exception.code, 409)

    def test_no_helper_is_not_writable(self):
        with self.assertRaises(server.ActionError) as raised:
            server.execute_action("set_edit", {"text": "x"}, {},
                                  server.PowerState(), None, None)
        self.assertEqual(raised.exception.code, 409)


class TestTray(unittest.TestCase):
    """The notification-area icon starts and stops cleanly when allowed."""

    def test_start_and_stop(self):
        icon = Path(__file__).resolve().parent.parent / "assets" / "icon.ico"
        if not icon.is_file():
            self.skipTest("no icon")
        import tray

        tray_icon = tray.TrayIcon("Phonemote test", str(icon))
        started = tray_icon.start()
        if not started:
            self.skipTest("no notification area in this session")
        try:
            tray_icon.set_tooltip("Phonemote - waiting for a phone")
        finally:
            tray_icon.stop()


class TestSecurityHeaders(unittest.TestCase):
    """v1.26: every HTTP response carries the hardening headers."""

    def setUp(self):
        self.running = RunningServer()

    def tearDown(self):
        self.running.stop()

    def test_api_and_static_responses_have_headers(self):
        status, _content, _mime = self.running.request("GET", "/api/health")
        self.assertEqual(status, 200)
        headers = self.running.last_headers
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        self.assertEqual(headers["x-frame-options"], "DENY")
        self.assertEqual(headers["referrer-policy"], "no-referrer")
        self.assertIn("camera=()", headers["permissions-policy"])
        self.assertEqual(headers["cross-origin-resource-policy"], "same-origin")
        csp = headers["content-security-policy"]
        self.assertIn("default-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertNotIn("'unsafe-inline'", csp)

        self.running.request("GET", "/", token=None)
        self.assertEqual(self.running.last_headers["x-frame-options"], "DENY")

    def test_not_modified_answers_keep_headers(self):
        self.running.request("GET", "/", token=None)
        etag = self.running.last_headers.get("etag")
        self.assertTrue(etag)
        status, content, _mime = self.running.request(
            "GET", "/", token=None, headers={"If-None-Match": etag})
        self.assertEqual(status, 304)
        self.assertEqual(content, b"")
        self.assertEqual(self.running.last_headers["x-frame-options"], "DENY")
        self.assertIn("frame-ancestors 'none'",
                      self.running.last_headers["content-security-policy"])


class TestWebSocketOrigin(unittest.TestCase):
    """v1.26: a page from another site cannot hold a mirror WebSocket open."""

    def setUp(self):
        self.running = RunningServer()
        self.stream = mock.patch.object(
            server, "stream_frame",
            return_value=(b"\xff\xd8fake\xff\xd9", "image/jpeg", 640, 360, 4))
        self.stream.start()

    def tearDown(self):
        self.stream.stop()
        self.running.stop()

    def _handshake(self, host: str, origin: str | None) -> bytes:
        sock = socket.create_connection(("127.0.0.1", self.running.port), timeout=5)
        lines = [
            f"GET /api/mirror/ws?t={TOKEN} HTTP/1.1",
            f"Host: {host}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            "Sec-WebSocket-Key: MDEyMzQ1Njc4OWFiY2RlZg==",
            "Sec-WebSocket-Version: 13",
        ]
        if origin is not None:
            lines.append("Origin: " + origin)
        sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
        sock.close()
        return data.split(b"\r\n", 1)[0]

    def test_cross_origin_is_refused(self):
        host = "127.0.0.1:%d" % self.running.port
        self.assertIn(b" 403 ", self._handshake(host, "http://attacker.example"))
        self.assertIn(b" 403 ", self._handshake(host, "file:///tmp/page.html"))

    def test_same_origin_is_accepted(self):
        host = "127.0.0.1:%d" % self.running.port
        self.assertIn(b" 101 ", self._handshake(host, "http://" + host))

    def test_server_clients_without_origin_are_accepted(self):
        host = "127.0.0.1:%d" % self.running.port
        self.assertIn(b" 101 ", self._handshake(host, None))


class TestBadTokenThrottle(unittest.TestCase):
    """v1.26: ten wrong tokens per minute and the address is throttled."""

    def test_ten_wrong_tokens_then_429(self):
        self.assertEqual(server.AUTH_FAILURES_PER_MINUTE, 10)
        running = RunningServer()
        try:
            for _ in range(server.AUTH_FAILURES_PER_MINUTE):
                status, _content, _mime = running.request(
                    "GET", "/api/status", token="wrong")
                self.assertEqual(status, 401)
            status, content, _mime = running.request(
                "GET", "/api/status", token="wrong")
            self.assertEqual(status, 429)
            self.assertIn(b"too many wrong tokens", content)
            # A correct token still works and clears the counter.
            status, _data = running.get_json("/api/status")
            self.assertEqual(status, 200)
            status, _content, _mime = running.request(
                "GET", "/api/status", token="wrong")
            self.assertEqual(status, 401)
        finally:
            running.stop()


class TestRotateToken(unittest.TestCase):
    """v1.26: --rotate-token invalidates the old link."""

    def test_rotate_replaces_token_and_keeps_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"token": "old-token", "port": 9999,
                                        "apps": [], "safe_mode": True}),
                            encoding="utf-8")
            token = server.rotate_token(path)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotEqual(token, "old-token")
            self.assertEqual(saved["token"], token)
            self.assertGreaterEqual(len(token), 32)  # token_urlsafe(24)
            self.assertEqual(saved["port"], 9999)
            self.assertIs(saved["safe_mode"], True)

    def test_rotate_creates_a_missing_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "config.json"
            token = server.rotate_token(path)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["token"], token)

    def test_main_rotate_token_flag_writes_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"token": "old-token", "port": 8765}),
                            encoding="utf-8")
            with mock.patch("sys.stdout", new_callable=__import__("io").StringIO):
                self.assertEqual(server.main(["--rotate-token", "--config", str(path)]), 0)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotEqual(saved["token"], "old-token")
