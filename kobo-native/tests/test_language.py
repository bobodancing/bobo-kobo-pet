"""Verify the Windows preference and both language-specific Kobo representations."""

import hashlib
import json
from http.client import HTTPConnection
from io import BytesIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from install_kobo import install
from kindle_codex_panel.agents import PendingQuestion
from kindle_codex_panel.boboview import Watchlist
from kindle_codex_panel.boboview_sources import Providers
from kindle_codex_panel.i18n import EN, ZH
from kindle_codex_panel.kobo_fullscreen import NOTE_TOP, REPLY_BOTTOM
from kindle_codex_panel.kobo_ui import kobo_status
from kindle_codex_panel.model import StateStore
from kindle_codex_panel.server import build_server
from kindle_codex_panel.windows_settings import DeskNote, LanguagePreference


class LanguageTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.preference = LanguagePreference(self.directory)

    def test_one_server_keeps_native_polls_pinned_across_preference_changes(self):
        note = DeskNote(self.directory)
        note.save("還是這張便條\nRemember to rest")
        pending = [None]
        store = StateStore()
        watchlist = Watchlist(self.directory / "watchlist.json", Providers())
        server = build_server("127.0.0.1", 0, "1234", store, watchlist=watchlist,
                              language_preference=self.preference.read, desk_note=note.read,
                              waiting_project=lambda: pending[0])
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def get(path, etag=None):
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=4)
            try:
                connection.request("GET", "/panel/1234/kobo/" + path,
                                   headers={"If-None-Match": etag} if etag else {})
                response = connection.getresponse()
                return response.status, response.getheader("ETag"), response.read()
            finally:
                connection.close()

        def status(path="status.json"):
            return json.loads(get(path)[2])

        self.assertEqual(self.preference.read(), ZH)
        self.assertIn(b'lang="zh-Hant"', get("")[2])
        self.assertEqual(get("language.txt")[2], b"zh-TW\n")
        native = "frame.pbm?inline=2&note=0&lang="
        _, zh_tag, zh_bits = get(native + ZH)
        self.preference.save(EN)
        self.assertEqual(get("language.txt")[2], b"en\n")
        self.assertIn(b'<h1 data-i18n>Desk pet</h1>', get("")[2])
        self.assertEqual(status()["language"], EN)
        self.assertEqual(get(native + ZH, zh_tag)[0], 304)
        _, en_tag, en_bits = get(native + EN, zh_tag)
        self.assertNotEqual(zh_tag, en_tag)
        self.assertNotEqual(zh_bits, en_bits)
        note_box = (55, NOTE_TOP, 566, REPLY_BOTTOM)
        zh_note = Image.open(BytesIO(zh_bits)).crop(note_box)
        en_note = Image.open(BytesIO(en_bits)).crop(note_box)
        self.assertEqual(zh_note.tobytes(), en_note.tobytes())
        _, zh_market, _ = get("boboview.pbm?lang=" + ZH)
        _, en_market, _ = get("boboview.pbm?lang=" + EN, zh_market)
        self.assertNotEqual(zh_market, en_market)

        pending[0] = PendingQuestion(1.0, "claude-code", "原始專案")
        self.assertEqual(status()["title"], "Claude Code has a question")
        self.assertEqual(status()["project"], "原始專案")
        self.assertEqual(status("status.json?lang=zh-TW")["title"], "Claude Code 有問題等你回答")
        pending[0] = None
        original = "這是 AI 的原始回覆。 Mixed language stays as written.\n" * 12
        store.apply_event({"hook_event_name": "Stop", "session_id": "locale-fixture",
                           "completion_message": original[:80].strip(), "completion_reply": original.strip()})
        preview = " ".join(original[:80].split())
        self.assertEqual(status()["reply_preview"], preview)
        english_status = json.loads(kobo_status(store.snapshot(), lambda task: store.snapshot(focus_task=task),
                                               inline_reply=True, language=EN))
        self.assertEqual(english_status["reply_full"], original.strip())
        result, _, page_one = get(native + EN)
        self.assertEqual(result, 200)
        # Page two is requested using the current completion identifier.
        completion = hashlib.sha256(status()["completion"].encode("ascii")).hexdigest()[:16]
        _, page_two_tag, page_two = get(native + EN + f"&reply={completion}&page=2")
        self.assertNotEqual(page_one, page_two)

        self.preference.save(ZH)
        self.assertEqual(LanguagePreference(self.directory).read(), ZH)
        self.assertIn(b'lang="zh-Hant"', get("")[2])
        self.assertEqual(status()["language"], ZH)
        self.assertEqual(status()["reply_preview"], preview)
        self.assertEqual(get(native + EN + f"&reply={completion}&page=2", page_two_tag)[0], 304)
        self.assertEqual(get("boboview.pbm?lang=" + EN, en_market)[0], 304)

    def test_usb_upgrade_preserves_pairing_and_existing_offline_language(self):
        app = self.directory / ".adds" / "kobo-desk-pet"
        app.mkdir(parents=True)
        menu = app.parent / "nm"
        menu.mkdir()
        (menu / "doc").touch()
        kobo = self.directory / ".kobo"
        kobo.mkdir()
        (kobo / "version").write_text("N873-TEST,0,4.38.23852,000384", encoding="ascii")
        pairing = b"192.168.1.10 8787 1234\n"
        (app / "host.conf").write_bytes(pairing)
        (app / "language.kdp").write_bytes(b"en\n")
        install(self.directory, "")
        self.assertEqual((app / "host.conf").read_bytes(), pairing)
        self.assertEqual((app / "language.kdp").read_bytes(), b"en\n")
        frames = app / "fullscreen"
        for name in ("striped-mouse-offline", "room-ui", "room-bobo-study", "boboview-offline"):
            self.assertNotEqual((frames / (name + ".pbm.kdp")).read_bytes(),
                                (frames / (name + "-en.pbm.kdp")).read_bytes())
        self.assertTrue((frames / "boboview-walk.pbm.kdp").is_file())
        self.assertFalse((frames / "boboview-walk-en.pbm.kdp").exists())
        self.assertIn("window.BOBO_EN", (app / "web" / "strings.js.kdp").read_text(encoding="utf-8"))
        self.assertIn('data-language=""', (app / "web" / "index.html.kdp").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
