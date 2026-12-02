"""Regression coverage for pending Desktop questions and later turns."""

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from kindle_codex_panel.kobo_questions import KoboQuestions
from kindle_codex_panel.kobo_ui import kobo_status
from kindle_codex_panel.model import StateStore


class KoboQuestionTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.path = self.directory / "2026" / "12" / "02" / "rollout-test.jsonl"
        self.path.parent.mkdir(parents=True)
        self.clock = 3
        self.watcher = KoboQuestions(self.directory)
        self.write("session_meta", cwd="example-project")

    def write(self, kind, event=None, **payload):
        record = {"type": kind, "timestamp": datetime.now(timezone.utc).isoformat(),
                  "payload": {"type": event, **payload}}
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(record) + "\n")

    def waiting(self, watcher=None):
        self.clock += 3
        with patch("kindle_codex_panel.kobo_questions.monotonic", return_value=self.clock):
            return (watcher or self.watcher).waiting_project()

    def ask(self, call_id, *, asynchronous=True):
        name = "request_user_input_async" if asynchronous else "request_user_input"
        self.write("response_item", "function_call", call_id=call_id, name=name)

    def test_new_turn_clears_abandoned_question_in_live_and_replayed_logs(self):
        self.write("event_msg", "task_started")
        self.ask("old")
        self.write("response_item", "function_call_output", call_id="old", output='{"accepted":true}')
        self.write("event_msg", "task_complete")
        self.assertEqual(self.waiting(), "example-project")

        self.write("event_msg", "task_started")
        self.write("event_msg", "task_complete")
        self.assertIsNone(self.waiting())
        self.assertIsNone(self.waiting(KoboQuestions(self.directory)))

        self.write("event_msg", "task_started")
        self.ask("new")
        self.assertEqual(self.waiting(), "example-project")
        self.write("response_item", "verified_answer", call_id="new")
        self.assertIsNone(self.waiting())

    def test_synchronous_question_ends_with_its_turn(self):
        self.write("event_msg", "task_started")
        self.ask("sync", asynchronous=False)
        self.assertEqual(self.waiting(), "example-project")
        self.write("event_msg", "task_complete")
        self.assertIsNone(self.waiting())

    def test_choice_reason_is_localized_without_publishing_question_text(self):
        self.write("event_msg", "task_started")
        self.write("response_item", "function_call", call_id="choice", name="request_user_input",
                   arguments=json.dumps({"questions": [{"question": "Private question", "options": [
                       {"label": "Private answer one"}, {"label": "Private answer two"},
                   ]}]}))
        self.assertEqual(self.waiting(), "example-project")
        question = self.watcher.pending_question()
        self.assertEqual(question.reason, "choices")
        store = StateStore()
        for language, expected in (("zh-TW", "等你從選項中做選擇。"),
                                   ("en", "Choose from the available options.")):
            with self.subTest(language=language):
                body = json.loads(kobo_status(store.snapshot(), lambda task: store.snapshot(focus_task=task),
                                              question, language=language))
                self.assertEqual(body["message"].splitlines()[0], expected)
                self.assertNotIn("Private", str(body))


if __name__ == "__main__":
    unittest.main()
