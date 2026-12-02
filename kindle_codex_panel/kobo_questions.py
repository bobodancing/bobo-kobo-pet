"""Observe local Codex questions and classify their form without forwarding the text."""

from dataclasses import dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
from threading import Lock
from time import monotonic, time
from typing import Optional

from .agents import PendingQuestion, question_has_choices
from .model import project_from_cwd


QUESTION_TOOLS = ("request_user_input", "request_user_input_async")
REPLY_TAG = "send_user_message_question_reply"
TAIL_BYTES = 2 * 1024 * 1024
RECENT_SECONDS = 24 * 60 * 60
RELEVANT = (
    b'"turn_context"', b'"task_complete"', b'"task_started"', b'"turn_aborted"',
    b'"request_user_input"', b'"request_user_input_async"', b'"function_call_output"',
    b'"verified_answer"', REPLY_TAG.encode("ascii"),
)


def _object(text):
    try:
        return json.loads(text)
    except (ValueError, TypeError, RecursionError):
        return None


def _reply_calls(content):
    prefix, suffix = "<%s>" % REPLY_TAG, "</%s>" % REPLY_TAG
    for item in content if isinstance(content, list) else ():
        text = item.get("text") if isinstance(item, dict) else None
        if not isinstance(text, str):
            continue
        text = text.strip()
        if not (text.startswith(prefix) and text.endswith(suffix)):
            continue
        replies = _object(text[len(prefix):-len(suffix)])
        for reply in replies if isinstance(replies, list) else ():
            ref = _object(reply.get("questionItemId")) if isinstance(reply, dict) else None
            if isinstance(ref, list) and len(ref) == 3 and isinstance(ref[1], str):
                yield ref[1]


@dataclass
class _Rollout:
    project: str = "codex"
    offset: int = 0
    inode: int = 0
    # call_id -> (asked_at, project, is_async, reason)
    pending: dict = field(default_factory=dict)

    def accept(self, record):
        if not isinstance(record, dict) or not isinstance(record.get("payload"), dict):
            return
        payload = record["payload"]
        kind, event = record.get("type"), payload.get("type")
        if kind in ("session_meta", "turn_context"):
            if payload.get("cwd"):
                self.project = project_from_cwd(payload["cwd"])
        elif kind == "event_msg" and event in ("task_started", "turn_aborted"):
            # Pending prompts belong to the turn that asked them. A new turn
            # supersedes any earlier prompt that the desktop never answered.
            self.pending.clear()
        elif kind == "event_msg" and event == "task_complete":
            # An async question can still be visible after its own turn finishes.
            self.pending = {key: value for key, value in self.pending.items()
                            if value[2]}
        elif kind == "response_item" and event == "message" and payload.get("role") == "user":
            for call_id in _reply_calls(payload.get("content")):
                self.pending.pop(call_id, None)
        elif kind in ("response_item", "retained_context"):
            call_id = payload.get("call_id")
            if not isinstance(call_id, str):
                return
            if event == "function_call" and payload.get("name") in QUESTION_TOOLS:
                try:
                    asked_at = datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00")).timestamp()
                except (KeyError, AttributeError, ValueError, OverflowError, OSError):
                    return
                arguments = payload.get("arguments")
                if isinstance(arguments, str) and len(arguments) <= 16384:
                    arguments = _object(arguments)
                reason = "choices" if question_has_choices(arguments) else ""
                self.pending[call_id] = (asked_at, self.project,
                                         payload["name"] == "request_user_input_async", reason)
            elif call_id in self.pending and event in ("function_call_output", "verified_answer"):
                if event == "function_call_output" and self.pending[call_id][2]:
                    ack = _object(payload.get("output"))
                    if isinstance(ack, dict) and ack.get("accepted") is True:
                        return
                del self.pending[call_id]

    def read(self, path, stat):
        if self.inode != stat.st_ino or not 0 < self.offset <= stat.st_size:
            self.inode = stat.st_ino
            self.offset = 0
            self.project = "codex"
            self.pending.clear()
        if self.offset == stat.st_size:
            return
        with path.open("rb") as file:
            if self.offset == 0:
                header = file.readline(TAIL_BYTES)
                if not header.endswith(b"\n"):
                    return
                self.accept(_object(header))
                self.offset = file.tell()
                # A newly discovered file may contain a long chat history.
                tail_start = stat.st_size - TAIL_BYTES
                if tail_start > self.offset:
                    file.seek(tail_start)
                    file.readline(TAIL_BYTES)
                    self.offset = file.tell()
            else:
                file.seek(self.offset)
            for line in file:
                if not line.endswith(b"\n"):
                    break  # Let the writer finish this record before consuming it.
                self.offset += len(line)
                if any(marker in line for marker in RELEVANT):
                    self.accept(_object(line))


class KoboQuestions:
    def __init__(self, directory: Optional[Path] = None):
        self.directory = directory if directory is not None else (
            Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"
        )
        self._rollouts = {}
        self._lock = Lock()
        self._next_scan = 0.0
        self._latest = None

    def waiting_project(self) -> Optional[str]:
        question = self.pending_question()
        return question.project if question else None

    def pending_question(self) -> Optional[PendingQuestion]:
        with self._lock:
            now = monotonic()
            if now < self._next_scan:
                return self._latest
            self._next_scan = now + 2
            cutoff = time() - RECENT_SECONDS
            recent = {}
            for path in self.directory.glob("*/*/*/rollout-*.jsonl"):
                try:
                    if path.is_symlink():
                        continue
                    stat = path.stat()
                    if stat.st_mtime < cutoff:
                        continue
                    rollout = self._rollouts.get(path) or _Rollout()
                    rollout.read(path, stat)
                except OSError:
                    if path in self._rollouts:
                        recent[path] = self._rollouts[path]
                    continue
                recent[path] = rollout
            self._rollouts = recent
            latest = max((question for rollout in recent.values()
                          for question in rollout.pending.values() if question[0] >= cutoff),
                         default=None)
            self._latest = PendingQuestion(latest[0], "codex", latest[1], latest[3]) if latest else None
            return self._latest
