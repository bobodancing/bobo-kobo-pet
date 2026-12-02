"""Quota parsing, task selection, and native frame cache regressions."""

from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from io import BytesIO
import json
from pathlib import Path
import sys
from threading import Event, Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from kindle_codex_panel.account import parse_account_results
from kindle_codex_panel.kobo_fullscreen import frame_pbm
from kindle_codex_panel.kobo_usage import UsageMonitor, antigravity_windows, codex_windows
from kindle_codex_panel.model import StateStore
from kindle_codex_panel.server import build_server


class UsageTest(unittest.TestCase):
    def test_refresh_coalesces_events_and_retains_valid_data_on_error(self):
        attempts = []
        failed = Event()

        def fetch():
            attempts.append(monotonic())
            if len(attempts) > 1:
                failed.set()
                raise OSError("fixture disconnect")
            return {"codex": (91, 99)}

        monitor = UsageMonitor({"codex": fetch})
        with patch("kindle_codex_panel.kobo_usage.MIN_GAP", 0.1):
            monitor.start()
            try:
                deadline = monotonic() + 2
                while monitor.read("codex", "") is None and monotonic() < deadline:
                    sleep(0.01)
                self.assertEqual(monitor.read("codex", ""), (91, 99))
                for _ in range(30):
                    monitor.event({"hook_event_name": "UserPromptSubmit"})
                self.assertTrue(failed.wait(2))
                self.assertEqual(len(attempts), 2)
                self.assertEqual(monitor.read("codex", ""), (91, 99))
            finally:
                monitor.stop()

    def test_sources_use_period_and_model_group(self):
        account = parse_account_results({"account": {"type": "chatgpt"}}, {"rateLimits": {
            "primary": {"windowDurationMins": 10080, "usedPercent": 1},
            "secondary": {"windowDurationMins": 300, "usedPercent": 9.1},
        }})
        self.assertEqual(codex_windows(account), {"codex": (91, 99)})
        groups = [
            {"name": "Gemini Models", "buckets": [
                {"window": "weekly", "remaining_fraction": 0.99},
                {"window": "5h", "remaining_fraction": 0},
            ]},
            {"display_name": "Claude and GPT models", "buckets": [
                {"window": "5h", "remainingFraction": 1},
                {"window": "weekly", "remaining_fraction": 0.7, "disabled": True},
            ]},
            {"name": "Unknown Models", "buckets": [{"window": "5h", "remaining_fraction": 0.5}]},
        ]
        parsed = antigravity_windows({"command": {"data": {"groups": groups}}})
        self.assertEqual(parsed, {"gemini": (0, 99), "claude-gpt": (100, None)})
        monitor = UsageMonitor({"antigravity": lambda: parsed})
        monitor.pollers["antigravity"].snapshot = (0, parsed)
        with patch("kindle_codex_panel.kobo_usage.monotonic", return_value=239):
            self.assertEqual(monitor.read("antigravity", "gemini-3-pro"), (0, 99))
            self.assertEqual(monitor.read("antigravity", "gpt-oss"), (100, None))
            self.assertEqual(monitor.read("antigravity", "Claude Sonnet"), (100, None))
            self.assertIsNone(monitor.read("antigravity", "unknown"))
            self.assertIsNone(monitor.read("codex", "gpt-5"))
        with patch("kindle_codex_panel.kobo_usage.monotonic", return_value=240):
            self.assertIsNone(monitor.read("antigravity", "gemini-3-pro"))
        monitor.event({"agent_source": "antigravity", "hook_event_name": "Stop"})
        self.assertTrue(monitor.pollers["antigravity"].wake.is_set())

    def test_bilingual_usage_pixels_keep_the_dialog_body_fixed(self):
        for language in ("zh-TW", "en"):
            with self.subTest(language=language):
                screens = []
                for values in (None, (0, 100), (100, 0), (91, None)):
                    payload = json.dumps({"status": "working", "language": language, "usage": values}).encode()
                    screens.append(Image.open(BytesIO(frame_pbm(payload, "striped-mouse"))).convert("L"))
                for screen in screens[1:]:
                    left, top, right, bottom = ImageChops.difference(screens[0], screen).getbbox()
                    self.assertTrue(160 <= left < right <= 568 and 480 <= top < bottom <= 518)
                self.assertNotEqual(screens[1].tobytes(), screens[2].tobytes())

    def test_concurrent_agents_only_render_selected_window_values(self):
        store = StateStore()
        tracker = UsageMonitor({})
        values = {"codex": (10, 20), "gemini-pro": (30, 40), "claude-sonnet": (50, None)}
        observed = []

        def read(agent, model):
            observed.append((agent, model))
            return values.get("codex" if agent == "codex" else model)

        tracker.read = read
        server = build_server("127.0.0.1", 0, "1000", store, usage=tracker)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def get(path, tag=""):
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            self.addCleanup(connection.close)
            connection.request("GET", "/panel/1000/kobo/" + path, headers={"If-None-Match": tag})
            response = connection.getresponse()
            return response.status, response.getheader("ETag"), response.read()

        now = datetime.now(timezone.utc) - timedelta(seconds=10)

        def event(name, agent, model, step):
            store.apply_event({"hook_event_name": name, "session_id": agent,
                               "agent_source": agent, "model": model}, now=now + timedelta(seconds=step))

        native = "frame.pbm?inline=2"
        event("UserPromptSubmit", "codex", "gpt-5", 0)
        _, codex, _ = get(native)
        self.assertEqual(observed[-1], ("codex", "gpt-5"))
        self.assertEqual(get(native, codex)[0], 304)
        event("UserPromptSubmit", "antigravity", "gemini-pro", 1)
        _, gemini, _ = get(native)
        self.assertEqual(observed[-1], ("antigravity", "gemini-pro"))
        values["codex"] = (80, 90)
        self.assertEqual(get(native, gemini)[0], 304)
        values["gemini-pro"] = (32, 40)
        self.assertEqual(get(native, gemini)[0], 200)
        event("PreToolUse", "antigravity", "claude-sonnet", 2)
        self.assertEqual(get(native, gemini)[0], 200)
        self.assertEqual(observed[-1], ("antigravity", "claude-sonnet"))
        before = len(observed)
        get("status.json")
        event("PermissionRequest", "antigravity", "claude-sonnet", 3)
        get(native)
        event("Stop", "antigravity", "claude-sonnet", 4)
        get(native)
        self.assertEqual(len(observed), before)


if __name__ == "__main__":
    unittest.main()
