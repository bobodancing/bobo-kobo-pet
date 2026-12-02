"""Regressions for Windows console storage, service ownership and integration."""

from http.client import HTTPConnection
from io import BytesIO
import json
import os
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import hook_config
from kindle_codex_panel.boboview import Watchlist, WatchlistConflict, WatchlistFile
from kindle_codex_panel.boboview_sources import Item, Providers, QuoteError
from kindle_codex_panel.hook import post_event
from kindle_codex_panel.kobo_fullscreen import NOTE_ROWS, NOTE_TOP, REPLY_BOTTOM, desk_note_lines
from kindle_codex_panel.model import HOOK_EVENTS
from kindle_codex_panel.server import build_server
from kindle_codex_panel.windows_integrations import last_pairing, pairing_url, write_pairing
from kindle_codex_panel.windows_service import Service, probe
from kindle_codex_panel.windows_settings import Credentials, DeskNote, LanguagePreference, NetworkSettings, NOTE_LIMIT


class Fixtures:
    def validate(self, market, symbol):
        return Item(market, symbol, symbol, {"TW": "TWD", "US": "USD", "KRAKEN": "USD"}[market])

    def __init__(self):
        self.items = ()

    def start(self, items):
        self.configure(items)

    def configure(self, items):
        self.items = items

    def modes(self):
        return {}

    def updates(self, _items, _now):
        return ()

    def stop(self):
        pass


class ConsoleTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)

    @unittest.skipUnless(os.name == "nt", "requires Windows DPAPI")
    def test_credentials_and_network_are_persistent(self):
        env = {"FUGLE_API_KEY": "fixture-env", "FUGLE_DELAYED": "1",
               "APCA_API_KEY_ID": "test-env-key", "APCA_API_SECRET_KEY": "test-env-secret"}
        store = Credentials(self.directory, env=env)
        self.assertIn("Windows 環境變數", store.status()["TW"])
        self.assertTrue(store.status()["delayed"])
        store.update("TW", ["fixture-protected-key", False])
        store.update("US", ["fixture-id", "fixture-secret"])
        encrypted = store.path.read_bytes()
        for value in (b"fixture-protected-key", b"fixture-id", b"fixture-secret"):
            self.assertNotIn(value, encrypted)
        reopened = Credentials(self.directory, env=env)
        provider, revision = reopened.providers()
        self.assertEqual(provider.key, "fixture-protected-key")
        self.assertEqual(provider.alpaca_headers["APCA-API-SECRET-KEY"], "fixture-secret")
        self.assertNotIn("fixture-secret", str(reopened.status()))
        reopened.update("TW", ["", False])
        reopened.update("US", ["", ""])
        provider, changed = store.providers()
        self.assertNotEqual(revision, changed)
        self.assertEqual(provider.key, "")
        self.assertEqual(provider.alpaca_headers, {})
        self.assertEqual(store.status()["TW"], "已清除")
        settings = NetworkSettings("lan", "192.168.1.53/24", 8791)
        settings.save(self.directory)
        self.assertEqual(NetworkSettings.load(self.directory), settings)

    def test_watchlist_conflict_and_service_observes_desktop_save(self):
        path = self.directory / "watchlist.json"
        manifest = WatchlistFile(path)
        service = Watchlist(path, Fixtures())
        self.addCleanup(service.stop)
        service.start()
        rows = [{"market": market, "symbol": symbol} for market, symbol in (
            ("TW", "2330"), ("US", "AAPL"), ("COINBASE", "BTC-USD"),
            ("US", "SPY"), ("KRAKEN", "ETH/USD"), ("TW", "6488"))]
        stale = service.settings()["revision"]
        saved = manifest.save(rows, Fixtures(), stale)
        self.assertEqual([item.symbol for item in saved], ["2330", "AAPL", "BTC/USD", "SPY", "ETH/USD", "6488"])
        with self.assertRaises(WatchlistConflict):
            service.save(rows[::-1], stale)
        deadline = monotonic() + 4
        while monotonic() < deadline and service.settings()["revision"] == stale:
            sleep(0.05)
        expected = manifest.revision(saved)
        self.assertEqual(service.settings()["revision"], expected)
        self.assertEqual(service.providers.items, saved)
        service.save(rows[::-1], expected)
        self.assertEqual(manifest.load(), tuple(reversed(saved)))

    def test_real_hook_repair_preserves_unmanaged_handlers(self):
        path = self.directory / "hooks.json"
        hook_config.save_hooks(path, hook_config.make_config(8787))
        document = json.loads(path.read_bytes())
        custom = {"hooks": [{"type": "command", "command": "user-hook", "timeout": 7}]}
        document["hooks"]["Stop"][0]["hooks"].extend(custom["hooks"])
        document["hooks"]["SessionStart"].append({"matcher": "custom", **custom})
        path.write_text(json.dumps(document), encoding="utf-8")
        self.assertEqual(hook_config.inspect_hooks(path, 8790), (0, {8787}))
        hook_config.save_hooks(path, hook_config.make_config(8790), repair=True)
        self.assertEqual(hook_config.inspect_hooks(path, 8790), (len(HOOK_EVENTS), {8790}))
        replaced = json.loads(path.read_bytes())
        self.assertIn(custom, replaced["hooks"]["Stop"])
        self.assertIn({"matcher": "custom", **custom}, replaced["hooks"]["SessionStart"])
        self.assertFalse(hook_config.save_hooks(path, hook_config.make_config(8790), repair=True)[1])

    def test_usb_copy_in_sandbox_checks_device_confirmation(self):
        drive = self.directory / "virtual-kobo"
        version = drive / ".kobo" / "version"
        version.parent.mkdir(parents=True)
        identity = b"N873-TEST,0,4.38.23852,000384"
        version.write_bytes(identity)
        menu = drive / ".adds" / "nm"
        menu.mkdir(parents=True)
        (menu / "doc").touch()
        state = {"kind": "panel", "mode": "lan", "address": "192.168.1.85",
                 "port": 8790, "preview_path": "/panel/2100/kobo/"}
        url = pairing_url(state)
        with self.assertRaises(ValueError):
            write_pairing(self.directory, (drive, b"different-serial", "4.38.23852"), url)
        self.assertFalse((menu / "kobo-desk-pet").exists())
        write_pairing(self.directory, (drive, identity, "4.38.23852"), url)
        self.assertEqual(last_pairing(self.directory), {"address": "192.168.1.85", "port": 8790})
        app = drive / ".adds" / "kobo-desk-pet"
        pairing = (app / "host.conf").read_bytes()
        write_pairing(self.directory, (drive, identity, "4.38.23852"), None)
        self.assertEqual((app / "host.conf").read_bytes(), pairing)
        self.assertTrue((app / "fullscreen" / "boboview-demo.pbm.kdp").is_file())
        self.assertTrue((app / "fullscreen" / "boboview-walk.pbm.kdp").is_file())
        self.assertTrue((app / "fullscreen" / "room-bobo-ready.pbm.kdp").is_file())
        self.assertFalse((app / "fullscreen" / "room-ready.pbm.kdp").exists())
        self.assertFalse(list((app / "fullscreen").glob("rice-mouse-*")))
        self.assertFalse((app / "web" / "pets" / "rice-mouse").exists())
        catalog = json.loads((app / "web" / "catalog.json.kdp").read_bytes())
        self.assertEqual([(pet["id"], pet["name"]) for pet in catalog], [("striped-mouse", "波波")])
        shared_web = Path(__file__).resolve().parents[2] / "kindle_codex_panel" / "kobo"
        browser_files = {"index.html", "pet.css", "pet.js"}
        browser_files.update(frame for poses in catalog[0]["poses"].values() for frame in poses)
        for name in browser_files:
            self.assertEqual((app / "web" / (name + ".kdp")).read_bytes(), (shared_web / name).read_bytes())

    def test_source_probe_reports_rate_auth_tls_and_fallback(self):
        responses = {
            "TWSE": [{"Code": "2330", "Name": "台積電", "ClosingPrice": "1000", "Date": "1151201"}],
            "TPEx": [{"SecuritiesCompanyCode": "6488", "CompanyName": "環球晶", "Close": "570", "Date": "2026/12/01"}],
        }

        def official(url):
            return responses["TWSE" if "twse.com" in url else "TPEx"]

        missing = Providers(official=official)
        self.assertIn("未設定", missing.test_source("US"))
        self.assertIn("TWSE · 2330 收盤價 · 2026/12/01", missing.test_source("TW"))
        for code, text in ((401, "認證失敗"), (403, "權限不足"), (429, "額度限制"),
                           (None, "憑證驗證失敗")):
            def get(*_args):
                raise QuoteError(text, code)
            sources = Providers("test", alpaca_key="key", alpaca_secret="secret", get=get, official=official)
            self.assertIn(text, sources.test_source("US"))
            self.assertIn(text, sources.test_source("TW"))
            self.assertIn("TPEx · 6488 收盤價 · 2026/12/01", sources.test_source("TW"))

    def test_kobo_activity_ignores_loopback_and_observes_304(self):
        try:
            address = next(ip for ip in socket.gethostbyname_ex(socket.gethostname())[2] if not ip.startswith("127."))
        except StopIteration:
            self.skipTest("no non-loopback address available")
        server = build_server("0.0.0.0", 0, "2100", watchlist=Watchlist(self.directory / "watchlist.json", Fixtures()),
                              windows_status={"mode": "lan", "address": address})
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_port

        def get(path, host="127.0.0.1", headers=None):
            connection = HTTPConnection(host, port, timeout=5)
            try:
                connection.request("GET", path, headers=headers or {})
                reply = connection.getresponse()
                return reply.status, reply.getheader("ETag"), reply.read()
            finally:
                connection.close()

        metadata = "/internal/windows-status"
        image = "/panel/2100/kobo/boboview.pbm"
        status, tag, _ = get(image)
        self.assertEqual(status, 200)
        self.assertIsNone(json.loads(get(metadata)[2])["last_kobo_image"])
        self.assertEqual(get(metadata, headers={"Origin": "http://example.invalid"})[0], 404)
        self.assertEqual(get(metadata, address, {"Host": f"127.0.0.1:{port}"})[0], 404)
        self.assertEqual(get(image, address, {"If-None-Match": tag})[0], 304)
        self.assertTrue(json.loads(get(metadata)[2])["last_kobo_image"])

    @unittest.skipUnless(os.name == "nt", "requires the Windows service launcher")
    def test_native_process_start_stop_ownership_and_hooks(self):
        with socket.socket() as other:
            other.bind(("127.0.0.1", 0))
            other.listen()
            port = other.getsockname()[1]
            self.assertEqual(probe(port)["kind"], "occupied")
        settings = NetworkSettings("local", "", port)
        env = {**os.environ, "LOCALAPPDATA": str(self.directory), "CODEX_HOME": str(self.directory)}
        owner = Service(self.directory / "boboCoding", executable=sys.executable, extra_env=env)
        self.addCleanup(owner.stop)
        before = owner.start(settings, None)
        self.assertTrue(before["owned"])
        self.assertTrue(before["market_ready"])
        outsider = Service(owner.directory)
        self.assertFalse(outsider.status(port).get("owned"))
        with self.assertRaises(ValueError):
            outsider.start(settings, None)
        with patch.object(hook_config, "sleep"):
            heard = []
            hook_config.test_animation(port, heard.append)
        self.assertEqual(len(heard), 2)
        self.assertNotEqual(before["pid"], owner.restart(settings, None)["pid"])
        owner.stop()
        self.assertEqual(probe(port)["kind"], "stopped")
        self.assertFalse(post_event({"hook_event_name": "Stop"}, f"http://127.0.0.1:{port}/internal/events", 0.2))

    @unittest.skipUnless(os.name == "nt", "requires the Windows service launcher")
    def test_native_service_displays_the_saved_note_only_while_idle(self):
        with socket.socket() as free_port:
            free_port.bind(("127.0.0.1", 0))
            port = free_port.getsockname()[1]
        settings = NetworkSettings("local", "", port)
        env = {**os.environ, "LOCALAPPDATA": str(self.directory), "CODEX_HOME": str(self.directory)}
        owner = Service(self.directory / "boboCoding", executable=sys.executable, extra_env=env)
        self.addCleanup(owner.stop)
        service = owner.start(settings, None)
        prefix = service["preview_path"]
        note = DeskNote(owner.directory)

        def request(path, tag=""):
            connection = HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                headers = {"If-None-Match": tag} if tag else {}
                connection.request("GET", prefix + path, headers=headers)
                response = connection.getresponse()
                return response.status, dict(response.getheaders()), response.read()
            finally:
                connection.close()

        def event(name, **fields):
            self.assertTrue(post_event({"hook_event_name": name, "session_id": "note-fixture", **fields},
                                       f"http://127.0.0.1:{port}/internal/events", 2))

        native = "frame.pbm?pet=striped-mouse&inline=2"
        _, baseline_headers, baseline = request(native)
        rice_native = "frame.pbm?pet=rice-mouse&inline=2"
        self.assertEqual(request(rice_native)[2], baseline)
        self.assertEqual(request("frame.pbm?inline=2")[2], baseline)
        public_pets = json.loads(request("catalog.json")[2])
        self.assertEqual([(pet["id"], pet["name"]) for pet in public_pets], [("striped-mouse", "波波")])
        self.assertEqual(request("pets/rice-mouse/idle.png")[0], 404)
        self.assertEqual(request("pets/striped-mouse/idle.png")[0], 200)
        compact = request("frame.pbm?pet=striped-mouse&inline=1")
        ordinary = request("status.json")
        self.assertEqual(note.read(), "")

        text = "x" * (NOTE_LIMIT - 3) + "\n第二"
        self.assertEqual(len(text), NOTE_LIMIT)
        self.assertEqual(note.save(text.replace("\n", "\r\n")), text)
        self.assertEqual(DeskNote(owner.directory).read(), text)
        with self.assertRaisesRegex(ValueError, "最多 60 字"):
            note.save(text + "字")
        with self.assertRaisesRegex(ValueError, f"最多顯示 {NOTE_ROWS} 行"):
            note.save("\n".join(["換"] * (NOTE_ROWS + 1)))
        self.assertEqual(note.read(), text)
        eight_rows = "\n".join(["換"] * NOTE_ROWS)
        self.assertEqual(note.save(eight_rows), eight_rows)
        self.assertEqual(len(desk_note_lines(eight_rows)), NOTE_ROWS)
        self.assertEqual(note.save(text), text)
        status, note_headers, with_note = request(native, baseline_headers["ETag"])
        self.assertEqual(status, 200)
        self.assertEqual(note_headers["X-Kobo-Pet-State"], "idle")
        self.assertNotIn("X-Kobo-Pet-Completion", note_headers)
        self.assertNotIn("X-Kobo-Reply-Page", note_headers)
        self.assertNotEqual(note_headers["ETag"], baseline_headers["ETag"])
        self.assertEqual(request(native, note_headers["ETag"])[0], 304)
        self.assertEqual(request(rice_native)[2], with_note)
        self.assertEqual(request("frame.pbm?pet=striped-mouse&inline=1", compact[1]["ETag"])[0], 304)
        self.assertEqual(request("status.json")[2], ordinary[2])
        self.assertNotIn("desk_note", json.loads(request("status.json?inline=2")[2]))
        preference = LanguagePreference(owner.directory)
        preference.save("en")
        self.assertEqual(request("language.txt")[2], b"en\n")
        self.assertEqual(request(native, note_headers["ETag"])[0], 304)
        self.assertNotEqual(request(native + "&lang=en")[2], with_note)
        self.assertEqual(probe(port)["pid"], service["pid"])
        preference.save("zh-TW")
        self.assertEqual(request("language.txt")[2], b"zh-TW\n")
        old_frame = Image.open(BytesIO(baseline)).convert("L")
        note_frame = Image.open(BytesIO(with_note)).convert("L")
        self.assertIsNone(ImageChops.difference(
            old_frame.crop((0, 0, 632, 480)), note_frame.crop((0, 0, 632, 480))).getbbox())
        self.assertIsNotNone(ImageChops.invert(note_frame.crop((55, NOTE_TOP, 566, REPLY_BOTTOM))).getbbox())

        note.save("")
        self.assertEqual(request(native, note_headers["ETag"])[2], baseline)
        self.assertEqual(request(native, baseline_headers["ETag"])[0], 304)
        note.save(text)

        for name, state in (("UserPromptSubmit", "working"), ("PermissionRequest", "waiting_approval"),
                            ("Stop", "done")):
            with self.subTest(state=state):
                fields = {"last_assistant_message": "這是一段較長的完成結果，可繼續閱讀內容。" * 25} if state == "done" else {}
                event(name, **fields)
                _, active_headers, active_frame = request(native)
                self.assertEqual(active_headers["X-Kobo-Pet-State"], state)
                if state == "done":
                    self.assertIn("X-Kobo-Reply-Page", active_headers)
                note.save("任務期間更新\n回到待機再顯示 " + state)
                self.assertEqual(request(native, active_headers["ETag"])[0], 304)
                self.assertEqual(request(native)[2], active_frame)

        event("SessionEnd")
        _, after_headers, after_note = request(native)
        self.assertEqual(after_headers["X-Kobo-Pet-State"], "idle")
        self.assertNotEqual(after_note, with_note)
        self.assertNotEqual(after_note, baseline)
        prefix = owner.restart(settings, None)["preview_path"]
        self.assertEqual(request(native)[2], after_note)


if __name__ == "__main__":
    unittest.main()
