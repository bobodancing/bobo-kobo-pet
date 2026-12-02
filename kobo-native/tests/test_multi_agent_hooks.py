"""Cover per-tool Hook configuration and a shared Windows/Kobo event stream."""

from datetime import datetime, timezone
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import hook_config
from kindle_codex_panel.agents import AGENT_NAMES
from kindle_codex_panel.antigravity import AntigravityQuestions
from kindle_codex_panel.hook import filter_hook_payload, post_event
from kindle_codex_panel.kobo_ui import kobo_status
from kindle_codex_panel.model import StateStore
from kindle_codex_panel.server import build_server


class MultiAgentTests(unittest.TestCase):
    def test_independent_install_repair_and_preservation(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.dict(os.environ, {
                "CODEX_HOME": str(root / "codex"), "CLAUDE_CONFIG_DIR": str(root / "claude"),
                "ANTIGRAVITY_CONFIG_DIR": str(root / "agy"), "GEMINI_CLI_HOME": str(root / "gemini"),
            }):
                files = [hook_config.global_hooks_path(agent) for agent in AGENT_NAMES]
            self.assertEqual(len(set(files)), 4)
            for agent, file in zip(AGENT_NAMES, files):
                with self.subTest(agent=agent):
                    extra = {"type": "command", "command": "other-tool"}
                    if agent == "antigravity":
                        document = {"other-group": {"enabled": False},
                                    hook_config.ANTIGRAVITY_ENTRY: {"SessionStart": [extra]}}
                        if sys.platform == "win32":
                            former = hook_config._handler(
                                8787, "codex", root=ROOT.parent / "antigratity-kobo-desk-pet")
                            document[hook_config.ANTIGRAVITY_ENTRY]["SessionStart"].append(former)
                    else:
                        document = {"preserve": True, "hooks": {"SessionStart": [{"hooks": [extra]}]}}
                    file.parent.mkdir(parents=True)
                    file.write_text(json.dumps(document), encoding="utf-8")
                    first = hook_config.make_config(8787, agent)
                    self.assertTrue(hook_config.save_hooks(file, first, agent=agent)[1])
                    replacement = hook_config.make_config(8799, agent)
                    self.assertTrue(hook_config.save_hooks(file, replacement, repair=True, agent=agent)[1])
                    self.assertFalse(hook_config.save_hooks(file, replacement, repair=True, agent=agent)[1])
                    self.assertEqual(hook_config.inspect_hooks(file, 8799, agent),
                                     (len(hook_config.HOOKS_BY_AGENT[agent]), {8799}))
                    saved = json.loads(file.read_bytes())
                    if agent == "antigravity":
                        self.assertIn(extra, saved[hook_config.ANTIGRAVITY_ENTRY]["SessionStart"])
                        self.assertEqual(saved["other-group"], document["other-group"])
                    else:
                        self.assertIn({"hooks": [extra]}, saved["hooks"]["SessionStart"])
                        self.assertIs(saved["preserve"], True)

    def test_parallel_tools_keep_separate_sessions_and_label_kobo_frames(self):
        store = StateStore()
        server = build_server("127.0.0.1", 0, "4321", store)
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        endpoint = f"http://127.0.0.1:{server.server_port}/internal/events"

        def event(agent, name, **fields):
            if agent == "antigravity":
                payload = {"hookEventName": name, "conversationId": "same", "cwd": "agy-project"}
            else:
                payload = {"hook_event_name": name, "session_id": "same", "cwd": agent + "-project"}
            self.assertTrue(post_event({**payload, **fields}, endpoint, 3, agent=agent))

        def view(agent, state):
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=4)
            try:
                connection.request("GET", "/panel/4321/kobo/status.json")
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                data = json.loads(response.read())
                self.assertEqual(data["agent_source"], agent)
                self.assertEqual(data["status"], state)
                self.assertTrue(data["title"].startswith(AGENT_NAMES[agent]))
                connection.request("GET", "/panel/4321/kobo/frame.pbm?inline=2")
                response = connection.getresponse()
                self.assertEqual(response.getheader("X-Kobo-Pet-State"), state)
                self.assertTrue(response.read().startswith(b"P4\n632 840\n"))
                return data
            finally:
                connection.close()

        event("codex", "UserPromptSubmit", agent_source="claude-code")
        view("codex", "working")
        event("antigravity", "PreInvocation", invocationNum=0)
        view("antigravity", "working")
        event("antigravity", "PostToolUse", toolCall={"name": "update_steps", "args": {"steps": [
            {"title": "測試步驟", "status": "in_progress"},
        ]}})
        self.assertEqual(view("antigravity", "working")["steps"], [{"label": "測試步驟", "state": "active"}])
        event("claude-code", "PreToolUse", tool_name="AskUserQuestion", tool_input={"questions": [
            {"question": "Private question", "options": [{"label": "Private A"}, {"label": "Private B"}]},
        ]})
        question_view = view("claude-code", "waiting_approval")
        self.assertEqual(question_view["message"], "等你從選項中做選擇。")
        self.assertNotIn("Private", str(question_view))
        event("antigravity", "Stop", fullyIdle=True, lastAssistantMessage="Antigravity 已完成測試。")
        view("claude-code", "waiting_approval")
        event("claude-code", "PostToolUse", tool_name="AskUserQuestion")
        view("claude-code", "working")
        event("gemini-cli", "AfterAgent", prompt_response="Gemini 已完成。 https://example.invalid/private")
        self.assertEqual(view("gemini-cli", "done")["reply_preview"], "Gemini 已完成。")
        items = store.snapshot().sessions
        self.assertEqual({task.agent_source for task in items}, set(AGENT_NAMES))
        self.assertEqual(len({task.task for task in items}), 4)
        event("codex", "SessionEnd")
        self.assertNotIn("codex", {task.agent_source for task in store.snapshot().sessions})
        view("gemini-cli", "done")

    def test_antigravity_transcript_is_bounded_to_local_brain_and_clears_question(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "conversation" / "transcript.jsonl"
            path.parent.mkdir()
            now = datetime.now(timezone.utc).isoformat()

            def append(**values):
                with path.open("a", encoding="utf-8") as file:
                    file.write(json.dumps(values) + "\n")

            append(type="PLANNER_RESPONSE", created_at=now, step_index=5, cwd="test-project",
                   tool_calls=[{"name": "ask_question", "args": {
                       "question": "private question", "options": ["private one", "private two"],
                   }}])
            append(type="TOOL_CALL", status="WAITING_FOR_USER", created_at=now, step_index=6)
            watcher = AntigravityQuestions([root])
            question = watcher.pending_question()
            self.assertEqual((question.agent_source, question.project), ("antigravity", "test-project"))
            self.assertEqual(question.reason, "choices")
            self.assertNotIn("private question", repr(question))
            append(type="USER_INPUT", source="USER_EXPLICIT", step_index=6)
            append(type="PLANNER_RESPONSE", source="MODEL", step_index=7, content="完成。")
            watcher.next_scan = 0
            self.assertIsNone(watcher.pending_question())
            stop = {"hookEventName": "Stop", "fullyIdle": True, "transcriptPath": str(path)}
            with patch.dict(os.environ, {"ANTIGRAVITY_BRAIN_DIR": str(root)}):
                result = filter_hook_payload(stop)
            self.assertEqual(result["completion_reply"], "完成。")
            self.assertEqual(result["turn_id"], "step-7")
            with patch.dict(os.environ, {"ANTIGRAVITY_BRAIN_DIR": str(root / "unrelated")}):
                self.assertNotIn("completion_reply", filter_hook_payload(stop))
            self.assertEqual(filter_hook_payload({**stop, "fullyIdle": False})["hook_event_name"], "PostToolUse")
            self.assertEqual(filter_hook_payload({**stop, "terminationReason": "ERROR"})["hook_event_name"], "TurnFailed")

    def test_wait_reason_comes_from_the_current_request(self):
        store = StateStore()

        def view():
            return json.loads(kobo_status(store.snapshot(), lambda task: store.snapshot(focus_task=task),
                                          language="en"))

        for tool, message in (("exec_command", "Waiting for approval to run a command."),
                              ("apply_patch", "Waiting for approval to change files."),
                              (None, "")):
            event = {"hook_event_name": "PermissionRequest", "session_id": "current",
                     "cwd": "work-project", "tool_input": {"command": "Private command"}}
            if tool:
                event["tool_name"] = tool
            filtered = filter_hook_payload(event, agent="codex")
            self.assertNotIn("tool_input", filtered)
            store.apply_event(filtered)
            data = view()
            self.assertEqual(data["status"], "waiting_approval")
            self.assertEqual(data["message"], message)
        store.apply_event({"hook_event_name": "PostToolUse", "session_id": "current", "cwd": "work-project"})
        self.assertEqual(view()["message"], "")

    def test_hook_stdout_does_not_inject_content_or_approve_permissions(self):
        fixtures = (
            ("codex", {"hook_event_name": "Stop"}, '{"continue":true}\n'),
            ("antigravity", {"hookEventName": "PreToolUse"}, '{"decision":"allow"}\n'),
            ("claude-code", {"hook_event_name": "PermissionRequest"}, ""),
            ("gemini-cli", {"hook_event_name": "Notification", "notification_type": "ToolPermission"}, "{}\n"),
        )
        for agent, payload, expected in fixtures:
            with self.subTest(agent=agent):
                result = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "hook.py")],
                                        input=json.dumps(payload), text=True, encoding="utf-8",
                                        capture_output=True, check=True, timeout=5,
                                        env={**os.environ, "KCP_AGENT_SOURCE": agent, "KCP_EVENTS_PORT": "0"})
                self.assertEqual(result.stdout, expected)


if __name__ == "__main__":
    unittest.main()
