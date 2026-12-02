"""Read the local Antigravity transcript for completion text and unanswered questions."""

from datetime import datetime
import json
import os
from pathlib import Path
from threading import Lock
from time import monotonic, time

from .agents import PendingQuestion, question_has_choices
from .model import project_from_cwd


TAIL_BYTES = 512 * 1024
WAITING = {"WAITING", "PENDING", "WAITING_FOR_USER", "PENDING_APPROVAL"}


def brain_roots():
    configured = os.environ.get("ANTIGRAVITY_BRAIN_DIR")
    if configured:
        return (Path(configured).expanduser(),)
    home = Path(os.environ.get("GEMINI_HOME") or Path.home() / ".gemini").expanduser()
    return tuple(home / app / "brain" for app in ("antigravity", "antigravity-ide", "antigravity-cli"))


def _records(path):
    with path.open("rb") as handle:
        size = handle.seek(0, 2)
        if size > TAIL_BYTES:
            handle.seek(size - TAIL_BYTES - 1)
            handle.readline(TAIL_BYTES)
        else:
            handle.seek(0)
        for raw in handle.read(TAIL_BYTES).splitlines(keepends=True):
            if not raw.endswith(b"\n"):
                break
            try:
                row = json.loads(raw)
            except (ValueError, RecursionError):
                continue
            if isinstance(row, dict):
                yield row


def workspace(payload):
    value = payload.get("cwd")
    if isinstance(value, str) and value.strip():
        return value
    paths = payload.get("workspacePaths")
    if isinstance(paths, list):
        return next((p for p in paths if isinstance(p, str) and p.strip()), "")
    return ""


def completion(path):
    if not isinstance(path, str) or not path.strip():
        return "", ""
    try:
        base = Path(path).expanduser().resolve()
        if (base.name not in {"transcript.jsonl", "transcript_full.jsonl"} or
                not any(root.resolve() in base.parents for root in brain_roots())):
            return "", ""
        full = base.with_name("transcript_full.jsonl")
        target = full if full.is_file() and not full.is_symlink() else base
        reply, turn = "", ""
        for row in _records(target):
            kind, step = row.get("type"), row.get("step_index")
            if kind == "USER_INPUT" and row.get("source") == "USER_EXPLICIT":
                reply, turn = "", ""
            elif kind == "PLANNER_RESPONSE" and row.get("source") == "MODEL":
                value = row.get("content")
                if isinstance(value, str) and value.strip():
                    reply = value
                    turn = f"step-{step}" if type(step) is int else ""
        return reply, turn
    except (OSError, RuntimeError, ValueError):
        return "", ""


def _question(path):
    project = "Antigravity"
    pending, clear_at = None, None
    for row in _records(path):
        location = workspace(row)
        if location:
            project = project_from_cwd(location)
        kind, status = row.get("type"), row.get("status")
        raw_step = row.get("step_index")
        step = raw_step if type(raw_step) is int else None
        status = status if isinstance(status, str) else ""
        if kind in ("USER_INPUT", "PLANNER_RESPONSE") or (
                clear_at is not None and step is not None and step >= clear_at and status not in WAITING):
            pending, clear_at = None, None
        if kind == "USER_INPUT":
            continue
        calls = row.get("tool_calls")
        ask = next((i for i, call in enumerate(calls)
                    if isinstance(call, dict) and call.get("name") == "ask_question"), None
                   ) if kind == "PLANNER_RESPONSE" and isinstance(calls, list) else None
        if ask is None and status not in {"WAITING_FOR_USER", "PENDING_APPROVAL"}:
            continue
        raw = row.get("created_at") or row.get("timestamp")
        try:
            asked = datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
        except (AttributeError, OSError, ValueError, OverflowError):
            continue
        reason = ""
        if ask is not None and question_has_choices(calls[ask].get("args")):
            reason = "choices"
        elif pending is not None and status == "WAITING_FOR_USER":
            reason = pending.reason
        pending = PendingQuestion(asked, "antigravity", project, reason)
        clear_at = step + 1 + (ask or 0) if step is not None else None
    return pending


class AntigravityQuestions:
    def __init__(self, roots=None):
        self.roots = brain_roots() if roots is None else tuple(roots)
        self.cache = {}
        self.next_scan = 0.0
        self.latest = None
        self.lock = Lock()

    def pending_question(self):
        with self.lock:
            now = monotonic()
            if now < self.next_scan:
                return self.latest
            self.next_scan = now + 2
            cutoff = time() - 24 * 60 * 60
            recent = {}
            for root in self.roots:
                for pattern in ("*/.system_generated/logs/transcript.jsonl", "*/transcript.jsonl"):
                    for path in root.glob(pattern):
                        try:
                            stat = path.stat()
                            if stat.st_mtime < cutoff or path.is_symlink():
                                continue
                            signature = (stat.st_mtime_ns, stat.st_size)
                            old = self.cache.get(path)
                            recent[path] = old if old and old[0] == signature else (signature, _question(path))
                        except OSError:
                            continue
            self.cache = recent
            self.latest = max((question for _, question in recent.values()
                               if question is not None and question.asked_at >= cutoff), default=None)
            return self.latest
