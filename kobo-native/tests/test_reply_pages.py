"""Test privacy, layout, and the paired fullscreen reply bitmap protocol."""

from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from io import BytesIO
import json
from pathlib import Path
import re
import sys
from threading import Thread
import unittest

from PIL import Image, ImageChops, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from kindle_codex_panel.hook import filter_hook_payload, post_event
from kindle_codex_panel.kobo_fullscreen import (
    COMPACT_DIALOG_BOTTOM, DIALOG_BOTTOM, REPLY_BOTTOM, REPLY_FONT, REPLY_LINE_HEIGHT,
    REPLY_RAIL_BOTTOM, _font, frame_pbm, reply_layout,
)
from kindle_codex_panel.model import StateStore, completion_excerpt, completion_reply
from kindle_codex_panel.server import build_server


TEXT = (
    "已確認 Windows 服務可在本機啟動。下一步會在 Kobo 上確認觸控。"
    "第一輪保留原本的配對設定，並把安裝檔及測試紀錄整理到同一個資料夾。"
    "\n\n"
    "Database and API checks passed. 請保持桌寵畫面開啟，向上滑動可以翻到下一屏。"
    "The original label stays fixed while reading. 最後看一遍完成訊息是否清楚。"
    "\n\n"
    "接下來請核對字級與電子紙殘影，並回報哪個步驟需要調整。"
) * 2


def payload(text, title="Codex 已結束這輪任務"):
    return json.dumps({"title": title, "status": "done", "project": "測試專案",
                       "updated": "12/01 21:24", "reply_full": text}, ensure_ascii=False).encode()


class ReplyTests(unittest.TestCase):
    def test_hook_cleans_text_and_preserves_paragraphs(self):
        text = (
            "# 檢查完成\r\n\r\n"
            "請看 [報告](https://example.invalid/r?secret=fixture-value)。"
            "Bearer fixtureBearer123456 "
            'API_KEY="fixture phrase" '
            '請見 "C:\\Users\\Fixture\\Case Files\\foo.log" 與 /home/Fixture/log。\r\n'
            "```text\nSENTINEL_FENCE\n```\n"
            "-----BEGIN PRIVATE KEY-----\nSENTINEL_KEY\n-----END PRIVATE KEY-----\n"
            "第二段結論。\n\n" + TEXT
        )
        event = filter_hook_payload({"hook_event_name": "Stop", "session_id": "fixture", "last_assistant_message": text})
        short, long = event["completion_message"], event["completion_reply"]
        self.assertNotIn("last_assistant_message", event)
        self.assertEqual(short, completion_excerpt(text))
        self.assertEqual(long, completion_reply(text))
        self.assertLessEqual(len(short), 80)
        self.assertLessEqual(len(long), 600)
        self.assertIn("\n\n", long)
        self.assertIn("報告", long)
        self.assertIn("[path]", long)
        self.assertIn("[redacted]", long)
        self.assertNotIn("completion_reply", filter_hook_payload({"hook_event_name": "SubagentStop",
                                                                  "last_assistant_message": text}))
        for marker in ("https:", "Fixture", "Case Files", "fixtureBearer", "fixture phrase", "SENTINEL", "```"):
            self.assertNotIn(marker, short)
            self.assertNotIn(marker, long)

    def test_exact_fit_and_multilingual_lines(self):
        short = payload("一屏可以顯示全文。")
        self.assertEqual(reply_layout(short)[1], (("一屏可以顯示全文。",),))
        rows = "一行文字 mixed text"
        exact = payload("\n".join([rows] * 7))
        self.assertEqual(len(reply_layout(exact)[1]), 1)
        self.assertEqual(len(reply_layout(exact)[1][0]), 7)
        self.assertEqual(len(reply_layout(payload("\n".join([rows] * 8)))[1]), 2)
        self.assertEqual(len(reply_layout(payload("\n".join([rows] * 4)), compact=True)[1]), 1)
        self.assertEqual(len(reply_layout(payload("\n".join([rows] * 5)), compact=True)[1]), 2)
        for text, min_pages in (("繁體中文內容確認沒有被切掉。" * 28, 3), (TEXT, 3)):
            data = payload(text, "雙行標題應保持固定位置" * 3)
            top, pages = reply_layout(data)
            self.assertEqual(top, 614)
            self.assertGreaterEqual(len(pages), min_pages)
            body = "".join(line for page in pages for line in page)
            self.assertEqual(re.sub(r"\s+", "", text), re.sub(r"\s+", "", body))
            draw = ImageDraw.Draw(Image.new("1", (1, 1)))
            for page in pages:
                for row, line in enumerate(page):
                    box = draw.textbbox((55, top + row * REPLY_LINE_HEIGHT), line,
                                        font=_font(REPLY_FONT), anchor="lt")
                    self.assertLessEqual(box[2], 550)
                    self.assertLessEqual(box[3], REPLY_BOTTOM - 18)

    def test_only_body_rail_and_page_number_pixels_change(self):
        data = payload(TEXT)
        top, pages = reply_layout(data)
        opening = Image.open(BytesIO(frame_pbm(data, "striped-mouse", 1))).convert("L")
        last = Image.open(BytesIO(frame_pbm(data, "striped-mouse", len(pages)))).convert("L")
        left, y, right, bottom = ImageChops.difference(opening, last).getbbox()
        self.assertTrue(48 <= left < right <= 584 and top <= y < bottom <= REPLY_BOTTOM)
        rail = (572, top, 580, REPLY_RAIL_BOTTOM)
        number = (505, REPLY_RAIL_BOTTOM + 1, 584, REPLY_BOTTOM)
        self.assertIsNotNone(ImageChops.difference(opening.crop(rail), last.crop(rail)).getbbox())
        self.assertIsNotNone(ImageChops.difference(opening.crop(number), last.crop(number)).getbbox())
        short = payload("短文也完整顯示。")
        tall = Image.open(BytesIO(frame_pbm(short, "striped-mouse", 1))).convert("L")
        compact = Image.open(BytesIO(frame_pbm(short, "striped-mouse", 1, compact=True))).convert("L")
        self.assertEqual(tall.crop((572, 575, 580, REPLY_BOTTOM)).getextrema(), (255, 255))
        above_reply = (0, 0, 632, 575)
        self.assertIsNone(ImageChops.difference(tall.crop(above_reply), compact.crop(above_reply)).getbbox())
        self.assertEqual(tall.getpixel((34, DIALOG_BOTTOM)), 0)
        self.assertEqual(compact.getpixel((34, DIALOG_BOTTOM)), 255)
        self.assertIsNotNone(ImageChops.difference(
            tall.crop((34, DIALOG_BOTTOM + 20, 592, 840)),
            compact.crop((34, DIALOG_BOTTOM + 20, 592, 840))).getbbox())

    def test_long_text_uses_existing_completion_retention(self):
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        store = StateStore(completion_retention_seconds=20)
        event = filter_hook_payload({"hook_event_name": "Stop", "session_id": "fixture", "turn_id": "a",
                                     "last_assistant_message": TEXT})
        store.apply_event(event, now=start)
        completed = store.snapshot(now=start + timedelta(seconds=10))
        self.assertTrue(completed.sessions[0].completion_reply)
        self.assertNotIn("completion_reply", completed.sessions[0].as_dict())
        self.assertFalse(store.snapshot(now=start + timedelta(seconds=21)).sessions)

    def test_http_backward_compatibility_and_stale_page_requests(self):
        store = StateStore()
        note = ["記得先喝水。\n再開始下一輪。"]
        server = build_server("127.0.0.1", 0, "1234", store, desk_note=lambda: note[0])
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        endpoint = "/panel/1234/kobo/"
        native = "frame.pbm?pet=striped-mouse&inline=2"
        compact = "frame.pbm?pet=striped-mouse&inline=1"

        def request(path, etag=None, data=None):
            conn = HTTPConnection("127.0.0.1", port, timeout=4)
            try:
                headers = {"If-None-Match": etag} if etag else {}
                if data:
                    headers["Content-Type"] = "application/json"
                conn.request("POST" if data else "GET", path, body=json.dumps(data) if data else None, headers=headers)
                res = conn.getresponse()
                return res.status, dict(res.getheaders()), res.read()
            finally:
                conn.close()

        legacy = {"hook_event_name": "Stop", "session_id": "fixture", "turn_id": "one",
                  "completion_message": "舊版八十字摘要。"}
        self.assertEqual(request("/internal/events", data=legacy)[0], 202)
        status, header, bitmap = request(endpoint + native)
        self.assertEqual(status, 200)
        self.assertNotIn("X-Kobo-Reply-Page", header)
        self.assertNotIn("X-Kobo-Desk-Note", header)
        _, short_headers, _ = request(endpoint + native + "&note=0")
        self.assertEqual(short_headers["X-Kobo-Desk-Note"], "available")
        short_id = short_headers["X-Kobo-Pet-Completion"]
        self.assertEqual(request(f"{endpoint}{native}&note=1&reply={short_id}")[1]["X-Kobo-Desk-Note"],
                         "visible")
        self.assertNotEqual(bitmap, request(endpoint + compact)[2])
        self.assertEqual(request(endpoint + compact)[2], request(endpoint + "frame.pbm?pet=striped-mouse")[2])
        event = {"hook_event_name": "Stop", "session_id": "fixture", "turn_id": "two",
                 "last_assistant_message": TEXT}
        self.assertTrue(post_event(event, f"http://127.0.0.1:{port}/internal/events", 2))
        public = json.loads(request(endpoint + "status.json?inline=1")[2])
        self.assertIn("reply_preview", public)
        self.assertNotIn("reply_full", public)
        _, first, first_bitmap = request(endpoint + native)
        old_id = first["X-Kobo-Pet-Completion"]
        self.assertRegex(first["X-Kobo-Reply-Page"], r"^1/[2-9];575$")
        _, old_headers, old_bitmap = request(endpoint + compact, first["ETag"])
        self.assertNotEqual(first["ETag"], old_headers["ETag"])
        self.assertGreater(int(old_headers["X-Kobo-Reply-Page"].split("/")[1].split(";")[0]),
                           int(first["X-Kobo-Reply-Page"].split("/")[1].split(";")[0]))
        old_frame = Image.open(BytesIO(old_bitmap)).convert("L")
        self.assertEqual(old_frame.getpixel((34, COMPACT_DIALOG_BOTTOM)), 0)
        second = f"{endpoint}{native}&reply={old_id}&page=2"
        _, second_headers, second_bitmap = request(second)
        self.assertNotEqual(first_bitmap, second_bitmap)
        self.assertEqual(request(second, second_headers["ETag"])[0], 304)
        self.assertEqual(request(second + "999")[1]["X-Kobo-Reply-Page"], first["X-Kobo-Reply-Page"])
        _, completion_headers, completion_bitmap = request(second + "&note=0")
        self.assertEqual(completion_headers["X-Kobo-Desk-Note"], "available")
        _, note_headers, note_bitmap = request(second + "&note=1", completion_headers["ETag"])
        self.assertEqual(note_headers["X-Kobo-Desk-Note"], "visible")
        self.assertEqual(note_headers["X-Kobo-Pet-State"], "done")
        self.assertEqual(note_headers["X-Kobo-Reply-Page"], second_headers["X-Kobo-Reply-Page"])
        self.assertEqual(request(second + "&note=1", note_headers["ETag"])[0], 304)
        self.assertEqual(request(second + "&note=0", note_headers["ETag"])[2], completion_bitmap)
        opened = Image.open(BytesIO(note_bitmap)).convert("L")
        closed = Image.open(BytesIO(completion_bitmap)).convert("L")
        difference = ImageChops.difference(opened, closed)
        self.assertIsNone(difference.crop((0, 0, 632, 480)).getbbox())
        self.assertIsNotNone(difference.crop((535, 480, 576, 517)).getbbox())
        self.assertIsNotNone(difference.crop((48, 532, 584, REPLY_BOTTOM)).getbbox())
        note[0] = "已編輯的便條。"
        updated, updated_headers, updated_bitmap = request(second + "&note=1", note_headers["ETag"])
        self.assertEqual(updated, 200)
        self.assertEqual(updated_headers["X-Kobo-Desk-Note"], "visible")
        self.assertNotEqual(updated_bitmap, note_bitmap)
        note[0] = ""
        _, cleared, cleared_bitmap = request(second + "&note=1")
        self.assertNotIn("X-Kobo-Desk-Note", cleared)
        self.assertEqual(cleared_bitmap, second_bitmap)
        note[0] = "留給下一輪的便條。"
        request("/internal/events", data={"hook_event_name": "PermissionRequest", "session_id": "fixture"})
        _, waiting, _ = request(second + "&note=1")
        self.assertEqual(waiting["X-Kobo-Pet-State"], "waiting_approval")
        self.assertNotIn("X-Kobo-Reply-Page", waiting)
        self.assertNotIn("X-Kobo-Desk-Note", waiting)
        self.assertTrue(post_event({**event, "turn_id": "three"}, f"http://127.0.0.1:{port}/internal/events", 2))
        _, reset, reset_bitmap = request(second + "&note=1")
        self.assertNotEqual(reset["X-Kobo-Pet-Completion"], old_id)
        self.assertTrue(reset["X-Kobo-Reply-Page"].startswith("1/"))
        self.assertEqual(reset["X-Kobo-Desk-Note"], "available")
        self.assertEqual(reset_bitmap, request(endpoint + native + "&note=0")[2])


if __name__ == "__main__":
    unittest.main()
