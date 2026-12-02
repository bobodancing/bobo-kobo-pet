"""Thread-safe, privacy-minimized multi-session panel state reduction."""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import PurePath
import re
import socket
import threading
from typing import Any, Callable, Dict, FrozenSet, List, Mapping, Optional, Tuple

from .agents import AGENT_NAMES, approval_reason


DISPLAY_STATUSES = frozenset(
    {"offline", "idle", "working", "waiting_approval", "done", "failed"}
)
HOOK_EVENTS = frozenset(
    {
        "SessionStart",
        "UserPromptSubmit",
        "PreToolUse",
        "PermissionRequest",
        "PostToolUse",
        "SubagentStart",
        "SubagentStop",
        "Stop",
        "SessionEnd",
    }
)
INTERNAL_EVENTS = frozenset({"PanelUpdate", "TurnFailed"})
STATUS_PRIORITY = {
    "waiting_approval": 60,
    "failed": 50,
    "offline": 45,
    "done": 40,
    "working": 30,
    "idle": 10,
}

_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", re.IGNORECASE),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bAKIA[A-Z0-9]{12,}\b"),
    re.compile(
        r"\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|password|secret|token)"
        r"\s*[:=]\s*[^\s,;]+",
        re.IGNORECASE,
    ),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{8,}=*", re.IGNORECASE),
)
_PATH_PATTERN = re.compile(r"(?:/Users|/home|/private|/var|/tmp)/[^\s,;]+")
_WHITESPACE = re.compile(r"\s+")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def sanitize_text(value: Any, limit: int) -> str:
    """Return bounded single-line display text with common secrets removed."""
    if not isinstance(value, str):
        return ""
    text = _WHITESPACE.sub(" ", value).strip()
    text = _PATH_PATTERN.sub("[path]", text)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[redacted]", text)
    return text[:limit].strip()


def _completion_plain(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = value[:16384].replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)",
        "[redacted]", text, flags=re.IGNORECASE | re.DOTALL,
    )
    lines, fence = [], ""
    for line in text.split("\n"):
        line = re.sub(r"^[ \t]*(?:>[ \t]*)+", "", line)
        marker = re.match(r"^[ \t]*(`{3,}|~{3,})(.*)$", line)
        if fence:
            if (marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence)
                    and not marker[2].strip()):
                fence = ""
        elif marker:
            fence = marker[1]
        else:
            lines.append(line)
    text = "\n".join(lines)
    text = re.sub(r"!?\[([^\]\n]+)\]\((?:[^()\n]|\([^()\n]*\))*\)", r"\1", text)
    text = re.sub(r"(?m)^[ \t]*(?:#{1,6}[ \t]+|[-*+][ \t]+|\d+[.)][ \t]+|>[ \t]*)", "", text)
    text = re.sub(r"<https?://[^>\n]+>|https?://[^\s\])>]+", "", text, flags=re.IGNORECASE)
    text = re.sub(
        r"""(?i)([\"'`])(?:[a-z]:[/\\]|\\\\|/(?:Users|home|private|var|tmp)/)[^\n]*?\1""",
        "[path]", text,
    )
    text = re.sub(r"(?i)(?:[a-z]:[/\\]|\\\\)[^\s`\"'<>\])，。；、]+", "[path]", text)
    text = re.sub(
        r"""(?i)\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|password|secret|token)["']?\s*[:=]\s*(?:"[^"]*"|'[^']*')""",
        "[redacted]", text,
    )
    text = re.sub(r"\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{12,}\b", "[redacted]", text)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    text = _PATH_PATTERN.sub("[path]", text)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[redacted]", text)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(
        sanitize_text(line, len(line)) for line in text.split("\n")
    )).strip()


def completion_excerpt(value: Any) -> str:
    """Keep the original single-line, 80-character completion excerpt."""
    text = _WHITESPACE.sub(" ", _completion_plain(value))
    return text if len(text) <= 80 else text[:79].rstrip() + "…"


def completion_reply(value: Any) -> str:
    """Keep bounded plain text with paragraph breaks for the native dialog."""
    text = _completion_plain(value)
    return text if len(text) <= 600 else text[:599].rstrip() + "…"


def project_from_cwd(value: Any) -> str:
    if not isinstance(value, str) or not value:
        return "codex"
    name = PurePath(value).name
    return sanitize_text(name, 48) or "codex"


def source_name(value: Optional[str] = None) -> str:
    candidate = value or socket.gethostname().split(".", 1)[0]
    return sanitize_text(candidate, 48) or "mac"


def _task_id(session_key: str) -> str:
    return hashlib.sha256(session_key.encode("utf-8", "replace")).hexdigest()[:4].upper()


@dataclass(frozen=True)
class Step:
    label: str
    state: str


@dataclass(frozen=True)
class RateLimitWindow:
    remaining_percent: int
    resets_at: Optional[int] = None
    window_minutes: Optional[int] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "remaining_percent": self.remaining_percent,
            "resets_at": self.resets_at,
            "window_minutes": self.window_minutes,
        }


@dataclass(frozen=True)
class AccountSnapshot:
    email: str = ""
    plan_type: str = "unknown"
    primary: Optional[RateLimitWindow] = None
    secondary: Optional[RateLimitWindow] = None
    freshness: str = "unavailable"
    updated_at: Optional[datetime] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "email": self.email,
            "plan_type": self.plan_type,
            "primary": self.primary.as_dict() if self.primary else None,
            "secondary": self.secondary.as_dict() if self.secondary else None,
            "freshness": self.freshness,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

    def content_key(self) -> Tuple[Any, ...]:
        return (
            self.email,
            self.plan_type,
            self.primary,
            self.secondary,
            self.freshness,
            self.updated_at,
        )


@dataclass(frozen=True)
class SessionSnapshot:
    task: str
    project: str
    status: str
    freshness: str
    title: str
    updated_at: datetime
    name: str = ""
    turn_started_at: Optional[datetime] = None
    turn_ended_at: Optional[datetime] = None
    plan_completed: int = 0
    plan_total: int = 0
    model: str = ""
    permission_mode: str = ""
    tool_name: str = ""
    subagent_count: int = 0
    subagent_started: int = 0
    subagent_stopped: int = 0
    subagent_types: Tuple[str, ...] = ()
    source: str = "mac"
    completion_message: str = ""
    completion_reply: str = ""
    agent_source: str = "codex"
    wait_reason: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "task": self.task,
            "project": self.project,
            "status": self.status,
            "freshness": self.freshness,
            "title": self.title,
            "name": self.name,
            "updated_at": self.updated_at.isoformat(),
            "turn_started_at": (
                self.turn_started_at.isoformat() if self.turn_started_at else None
            ),
            "turn_ended_at": (
                self.turn_ended_at.isoformat() if self.turn_ended_at else None
            ),
            "plan_completed": self.plan_completed,
            "plan_total": self.plan_total,
            "model": self.model,
            "permission_mode": self.permission_mode,
            "tool_name": self.tool_name,
            "subagent_count": self.subagent_count,
            "subagent_started": self.subagent_started,
            "subagent_stopped": self.subagent_stopped,
            "subagent_types": list(self.subagent_types),
            "source": self.source,
            "agent_source": self.agent_source,
        }


@dataclass(frozen=True)
class SourceSnapshot:
    source: str
    freshness: str
    updated_at: datetime
    account: Optional[AccountSnapshot] = None
    task_count: int = 0

    def as_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "freshness": self.freshness,
            "updated_at": self.updated_at.isoformat(),
            "account": self.account.as_dict() if self.account else None,
            "task_count": self.task_count,
        }


def aggregate_pet_state(
    sessions: Tuple[SessionSnapshot, ...],
    sources: Tuple[SourceSnapshot, ...] = (),
) -> Tuple[str, str]:
    """Return the ALL-scope pet state and the newest stable completion token.

    Failed tasks remain visible in task cards but deliberately do not control
    the pet. Offline is an aggregate state: it applies only when every
    non-failed task is offline, or when every configured source is offline and
    there are no other relevant tasks.
    """
    relevant = tuple(item for item in sessions if item.status != "failed")
    if relevant and all(item.status == "offline" for item in relevant):
        status = "offline"
    elif not relevant and sources and all(
        item.freshness == "offline" for item in sources
    ):
        status = "offline"
    elif any(item.status == "waiting_approval" for item in relevant):
        status = "waiting_approval"
    elif any(item.status == "working" for item in relevant):
        status = "working"
    elif any(item.status == "done" for item in relevant):
        status = "done"
    else:
        status = "idle"

    completed = [item for item in relevant if item.status == "done"]
    if not completed:
        return status, ""
    latest = max(
        completed,
        key=lambda item: (
            item.turn_ended_at or item.updated_at,
            item.source,
            item.task,
        ),
    )
    completed_at = latest.turn_ended_at or latest.updated_at
    event_key = "%s\0%s\0%s" % (
        latest.source,
        latest.task,
        completed_at.isoformat(),
    )
    return status, hashlib.sha256(event_key.encode("utf-8")).hexdigest()[:12].upper()


@dataclass(frozen=True)
class Snapshot:
    revision: int
    status: str
    freshness: str
    project: str
    title: str
    steps: Tuple[Step, ...]
    tests: str
    updated_at: datetime
    expires_at: datetime
    sessions: Tuple[SessionSnapshot, ...] = ()
    overflow: int = 0
    source: str = "mac"
    account: Optional[AccountSnapshot] = None
    focus_task: str = ""
    sources: Tuple[SourceSnapshot, ...] = ()
    selected_source: str = "all"
    pet_status: str = "idle"
    pet_event: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "revision": self.revision,
            "status": self.status,
            "freshness": self.freshness,
            "source": self.source,
            "focus_task": self.focus_task,
            "selected_source": self.selected_source,
            "pet_status": self.pet_status,
            "pet_event": self.pet_event,
            "project": self.project,
            "title": self.title,
            "sessions": [session.as_dict() for session in self.sessions],
            "overflow": self.overflow,
            "account": self.account.as_dict() if self.account else None,
            "sources": [source.as_dict() for source in self.sources],
            "steps": [
                {"label": step.label, "state": step.state} for step in self.steps
            ],
            "tests": self.tests,
            "updated_at": self.updated_at.isoformat(),
            "expires_at": self.expires_at.isoformat(),
        }


@dataclass
class _SessionState:
    key: str
    project: str
    status: str
    title: str
    updated_at: datetime
    expires_at: datetime
    remove_at: datetime
    freshness: str = "fresh"
    steps: Tuple[Step, ...] = field(default_factory=tuple)
    tests: str = "not_run"
    name: str = ""
    turn_started_at: Optional[datetime] = None
    turn_ended_at: Optional[datetime] = None
    model: str = ""
    permission_mode: str = ""
    tool_name: str = ""
    active_subagents: Tuple[Tuple[str, str], ...] = field(default_factory=tuple)
    subagent_started: int = 0
    subagent_stopped: int = 0
    subagent_types: Tuple[str, ...] = field(default_factory=tuple)
    completed_turn_id: str = ""
    completion_message: str = ""
    completion_reply: str = ""
    agent_source: str = "codex"
    wait_reason: str = ""


class InvalidEvent(ValueError):
    pass


class StateStore:
    """Reduce lifecycle events into a bounded multi-session dashboard.

    Raw session identifiers are used only as in-memory keys. The read model
    exposes a four-character one-way task label and never returns the raw key.
    Duplicate heartbeats extend freshness without forcing an e-ink refresh.
    """

    def __init__(
        self,
        ttl_seconds: int = 120,
        completion_retention_seconds: int = 600,
        max_sessions: int = 20,
        now: Callable[[], datetime] = _utc_now,
        project: str = "kindle-codex-panel",
        source: Optional[str] = None,
    ) -> None:
        if ttl_seconds < 1:
            raise ValueError("ttl_seconds must be positive")
        if completion_retention_seconds < 1:
            raise ValueError("completion retention must be positive")
        if max_sessions < 1:
            raise ValueError("max_sessions must be positive")
        self._ttl = timedelta(seconds=ttl_seconds)
        self._retention = timedelta(seconds=completion_retention_seconds)
        self._max_sessions = max_sessions
        self._now = now
        self._lock = threading.RLock()
        created = self._ensure_aware(now())
        self._revision = 1
        self._default_project = sanitize_text(project, 48) or "codex"
        self._source = source_name(source)
        self._updated_at = created
        self._sessions: Dict[str, _SessionState] = {}
        self._session_names: Dict[str, str] = {}
        # None means no successful App Server index has arrived yet. After the
        # first refresh, only Desktop top-level thread keys are panel-visible;
        # Hook-only helper and approval sessions remain internal.
        self._app_thread_keys: Optional[FrozenSet[str]] = None
        self._account: Optional[AccountSnapshot] = None

    @staticmethod
    def _ensure_aware(value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("clock must return a timezone-aware datetime")
        return value

    def apply_event(
        self, event: Mapping[str, Any], now: Optional[datetime] = None
    ) -> Snapshot:
        if not isinstance(event, Mapping):
            raise InvalidEvent("event must be a JSON object")
        event_name = event.get("hook_event_name")
        if event_name not in HOOK_EVENTS | INTERNAL_EVENTS:
            raise InvalidEvent("unsupported hook_event_name")
        at = self._ensure_aware(now or self._now())

        with self._lock:
            expired = self._expire_sessions(at)
            old_key = self._content_key(at)
            previous = dict(self._sessions)
            try:
                self._reduce(str(event_name), event, at)
            except InvalidEvent:
                self._sessions = previous
                if expired:
                    self._revision += 1
                    self._updated_at = at
                raise
            if self._content_key(at) != old_key:
                self._revision += 1
                self._updated_at = at
            return self._snapshot_unlocked(at)

    def update_account(
        self, account: Optional[AccountSnapshot], now: Optional[datetime] = None
    ) -> Snapshot:
        at = self._ensure_aware(now or self._now())
        if account is not None and not isinstance(account, AccountSnapshot):
            raise TypeError("account must be AccountSnapshot or None")
        if account is not None:
            account_updated_at = account.updated_at or at
            self._ensure_aware(account_updated_at)
            account = replace(account, updated_at=account_updated_at)
        with self._lock:
            before = self._account.content_key() if self._account else None
            after = account.content_key() if account else None
            self._account = account
            if before != after:
                self._revision += 1
                self._updated_at = at
            return self._snapshot_unlocked(at)

    def mark_account_stale(self, now: Optional[datetime] = None) -> Snapshot:
        """Keep the last safe quota values while making read failure explicit."""
        at = self._ensure_aware(now or self._now())
        with self._lock:
            if self._account is not None and self._account.freshness == "fresh":
                self._account = replace(self._account, freshness="stale")
                self._revision += 1
                self._updated_at = at
            return self._snapshot_unlocked(at)

    def update_session_names(
        self, names: Mapping[str, str], now: Optional[datetime] = None
    ) -> Snapshot:
        """Merge safe App Server thread names without exposing session keys."""
        if not isinstance(names, Mapping):
            raise TypeError("names must be a mapping")
        at = self._ensure_aware(now or self._now())
        present_keys = {
            key[:256]
            for key, value in names.items()
            if isinstance(key, str) and key and isinstance(value, str)
        }
        safe_names = {
            key[:256]: safe
            for key, value in names.items()
            if isinstance(key, str)
            and key
            and (safe := sanitize_text(value, 80))
        }
        with self._lock:
            old_key = self._content_key(at)
            # Keep the pre-session lookup cache bounded to the current App
            # Server page. Existing session objects retain their last safe
            # name when an older thread falls out of that page.
            self._session_names = safe_names
            self._app_thread_keys = frozenset(present_keys)
            for key, session in self._sessions.items():
                if key in safe_names:
                    session.name = safe_names[key]
                elif key in present_keys:
                    session.name = ""
            if self._content_key(at) != old_key:
                self._revision += 1
                self._updated_at = at
            return self._snapshot_unlocked(at)

    def snapshot(
        self, now: Optional[datetime] = None, focus_task: Optional[str] = None
    ) -> Snapshot:
        at = self._ensure_aware(now or self._now())
        with self._lock:
            if self._expire_sessions(at):
                self._revision += 1
                self._updated_at = at
            return self._snapshot_unlocked(at, focus_task=focus_task)

    def _content_key(self, now: datetime) -> Tuple[Any, ...]:
        snapshot = self._snapshot_unlocked(now)
        return (
            snapshot.status,
            snapshot.freshness,
            snapshot.project,
            snapshot.title,
            snapshot.steps,
            snapshot.tests,
            snapshot.sessions,
            snapshot.overflow,
            snapshot.account.content_key() if snapshot.account else None,
        )

    def _session_key(self, event: Mapping[str, Any], event_name: str, agent: str) -> str:
        raw = event.get("session_id")
        key = raw[:256].replace("\x00", "") if isinstance(raw, str) else ""
        if event_name == "PanelUpdate":
            return key or "__panel__"
        if agent == "codex":
            return key or "__default__"
        return agent + "\x00" + (key or "__default__")

    def _reduce(self, event_name: str, event: Mapping[str, Any], at: datetime) -> None:
        agent = event.get("agent_source", "codex")
        if not isinstance(agent, str) or agent not in AGENT_NAMES:
            raise InvalidEvent("invalid agent_source")
        key = self._session_key(event, event_name, agent)
        existing = self._sessions.get(key)
        project = project_from_cwd(event.get("cwd"))
        if project == "codex" and existing:
            project = existing.project
        if project == "codex" and event_name == "PanelUpdate":
            project = self._default_project
        elif project == "codex" and not existing and agent != "codex":
            project = AGENT_NAMES[agent]

        if event_name == "SessionEnd":
            self._sessions.pop(key, None)
            return

        if event_name == "SessionStart" and event.get("source") == "compact" and existing:
            model = self._metadata_value(event, "model", 48, existing.model)
            permission_mode = self._metadata_value(
                event, "permission_mode", 32, existing.permission_mode
            )
            if (model, permission_mode) != (existing.model, existing.permission_mode):
                existing.model = model
                existing.permission_mode = permission_mode
                existing.updated_at = at
            existing.expires_at = at + self._ttl
            existing.remove_at = at + self._retention
            existing.freshness = "fresh"
            return

        if event_name == "PanelUpdate":
            self._reduce_panel_update(key, project, event, at)
            return

        completed_turn_id = (
            sanitize_text(event.get("turn_id"), 256) if event_name == "Stop" else ""
        )
        completion_message = (
            completion_excerpt(event.get("completion_message")) if event_name == "Stop" else ""
        )
        full_reply = completion_reply(event.get("completion_reply")) if event_name == "Stop" else ""
        if (
            completed_turn_id
            and existing
            and existing.status == "done"
            and existing.completed_turn_id == completed_turn_id
        ):
            # User and project hooks can both report the same completed turn.
            if completion_message and not existing.completion_message:
                existing.completion_message = completion_message
            if full_reply and not existing.completion_reply:
                existing.completion_reply = full_reply
            return

        model = self._metadata_value(event, "model", 48, existing.model if existing else "")
        permission_mode = self._metadata_value(
            event,
            "permission_mode",
            32,
            existing.permission_mode if existing else "",
        )
        tool_name = existing.tool_name if existing else ""
        active_subagents = existing.active_subagents if existing else ()
        subagent_started = existing.subagent_started if existing else 0
        subagent_stopped = existing.subagent_stopped if existing else 0
        subagent_types = existing.subagent_types if existing else ()
        new_turn = event_name in {"SessionStart", "UserPromptSubmit"} or bool(
            existing
            and existing.turn_ended_at is not None
            and event_name
            in {
                "PreToolUse",
                "PermissionRequest",
                "PostToolUse",
                "SubagentStart",
                "SubagentStop",
            }
        )
        if new_turn:
            tool_name = ""
            active_subagents = ()
            subagent_started = 0
            subagent_stopped = 0
            subagent_types = ()
        if event_name in {"SessionStart", "UserPromptSubmit"}:
            pass
        elif event_name == "PermissionRequest":
            tool_name = self._metadata_value(event, "tool_name", 48, "")
        elif event_name in {"PreToolUse", "PostToolUse"}:
            tool_name = self._metadata_value(event, "tool_name", 48, tool_name)
        elif event_name == "SubagentStart":
            active_subagents, added, agent_type = self._start_subagent(
                event, active_subagents
            )
            if added:
                subagent_started = min(999, subagent_started + 1)
            if agent_type:
                subagent_types = self._add_subagent_type(
                    subagent_types, agent_type
                )
        elif event_name == "SubagentStop":
            active_subagents, removed = self._stop_subagent(
                event, active_subagents
            )
            if removed:
                subagent_stopped = min(999, subagent_stopped + 1)
        elif event_name in {"Stop", "TurnFailed"}:
            active_subagents = ()

        if event_name in {"SubagentStart", "SubagentStop"}:
            self._reduce_subagent_event(
                key,
                project,
                existing,
                at,
                model,
                permission_mode,
                tool_name,
                active_subagents,
                subagent_started,
                subagent_stopped,
                subagent_types,
                agent,
            )
            return

        status_title = {
            "SessionStart": ("idle", "Ready"),
            "UserPromptSubmit": ("working", "Codex is working"),
            "PreToolUse": ("working", "Codex is working"),
            "PermissionRequest": ("waiting_approval", "Approval required"),
            "PostToolUse": ("working", "Codex is working"),
            "Stop": ("done", "Turn complete"),
            "TurnFailed": ("failed", "Turn failed"),
        }
        status, title = status_title[event_name]
        wait_reason = (approval_reason(tool_name, event.get("question_has_choices") is True)
                       if event_name == "PermissionRequest" else "")
        retention = self._retention if status in {"done", "failed"} else self._ttl
        steps = self._sanitize_steps(event["steps"]) if "steps" in event else (
            existing.steps if existing and not (agent == "antigravity" and new_turn) else ()
        )
        turn_started_at = existing.turn_started_at if existing else None
        turn_ended_at = existing.turn_ended_at if existing else None
        if event_name == "UserPromptSubmit":
            turn_started_at = at
            turn_ended_at = None
        elif event_name in {"PreToolUse", "PermissionRequest", "PostToolUse"}:
            if turn_started_at is None or turn_ended_at is not None:
                turn_started_at = at
            turn_ended_at = None
        elif event_name in {"Stop", "TurnFailed"}:
            turn_started_at = turn_started_at or at
            turn_ended_at = at
        elif event_name == "SessionStart":
            turn_started_at = None
            turn_ended_at = None
        visible_changed = existing is None or (
            existing.project,
            existing.status,
            existing.title,
            existing.freshness,
            existing.model,
            existing.permission_mode,
            existing.tool_name,
            existing.wait_reason,
            existing.active_subagents,
            existing.subagent_started,
            existing.subagent_stopped,
            existing.subagent_types,
            existing.steps,
        ) != (
            project,
            status,
            title,
            "fresh",
            model,
            permission_mode,
            tool_name,
            wait_reason,
            active_subagents,
            subagent_started,
            subagent_stopped,
            subagent_types,
            steps,
        )
        self._sessions[key] = _SessionState(
            key=key,
            project=project,
            status=status,
            title=title,
            updated_at=at if visible_changed else existing.updated_at,
            expires_at=at + (self._ttl if status in {"working", "waiting_approval"} else retention),
            remove_at=at + retention,
            freshness="fresh",
            steps=steps,
            tests=existing.tests if existing else "not_run",
            name=(existing.name if existing else self._session_names.get(key, "")),
            turn_started_at=turn_started_at,
            turn_ended_at=turn_ended_at,
            model=model,
            permission_mode=permission_mode,
            tool_name=tool_name,
            active_subagents=active_subagents,
            subagent_started=subagent_started,
            subagent_stopped=subagent_stopped,
            subagent_types=subagent_types,
            completed_turn_id=completed_turn_id,
            completion_message=completion_message,
            completion_reply=full_reply,
            agent_source=agent,
            wait_reason=wait_reason,
        )

    @staticmethod
    def _metadata_value(
        event: Mapping[str, Any], field_name: str, limit: int, fallback: str
    ) -> str:
        if field_name not in event:
            return fallback
        return sanitize_text(event.get(field_name), limit) or fallback

    @staticmethod
    def _start_subagent(
        event: Mapping[str, Any], active: Tuple[Tuple[str, str], ...]
    ) -> Tuple[Tuple[Tuple[str, str], ...], bool, str]:
        agent_id = sanitize_text(event.get("agent_id"), 256)
        if not agent_id:
            return active, False, ""
        agent_type = sanitize_text(event.get("agent_type"), 32) or "unknown"
        values = dict(active)
        is_new = agent_id not in values
        if is_new and len(values) >= 16:
            return active, False, ""
        values[agent_id] = agent_type
        return tuple(sorted(values.items())), is_new, agent_type

    @staticmethod
    def _stop_subagent(
        event: Mapping[str, Any], active: Tuple[Tuple[str, str], ...]
    ) -> Tuple[Tuple[Tuple[str, str], ...], bool]:
        agent_id = sanitize_text(event.get("agent_id"), 256)
        if not agent_id:
            return active, False
        values = dict(active)
        removed = values.pop(agent_id, None) is not None
        return tuple(sorted(values.items())), removed

    @staticmethod
    def _add_subagent_type(
        existing: Tuple[str, ...], agent_type: str
    ) -> Tuple[str, ...]:
        if not agent_type:
            return existing
        return tuple(sorted(set(existing) | {agent_type}))[:8]

    def _reduce_subagent_event(
        self,
        key: str,
        project: str,
        existing: Optional[_SessionState],
        at: datetime,
        model: str,
        permission_mode: str,
        tool_name: str,
        active_subagents: Tuple[Tuple[str, str], ...],
        subagent_started: int,
        subagent_stopped: int,
        subagent_types: Tuple[str, ...],
        agent: str,
    ) -> None:
        status = existing.status if existing else "working"
        title = existing.title if existing else "Codex is working"
        if status in {"idle", "done", "offline"}:
            status = "working"
            title = "Codex is working"
        turn_started_at = existing.turn_started_at if existing else at
        if turn_started_at is None or (existing and existing.turn_ended_at is not None):
            turn_started_at = at
        visible_changed = existing is None or (
            existing.project,
            existing.status,
            existing.title,
            existing.freshness,
            existing.model,
            existing.permission_mode,
            existing.tool_name,
            existing.active_subagents,
            existing.subagent_started,
            existing.subagent_stopped,
            existing.subagent_types,
        ) != (
            project,
            status,
            title,
            "fresh",
            model,
            permission_mode,
            tool_name,
            active_subagents,
            subagent_started,
            subagent_stopped,
            subagent_types,
        )
        self._sessions[key] = _SessionState(
            key=key,
            project=project,
            status=status,
            title=title,
            updated_at=at if visible_changed else existing.updated_at,
            expires_at=at + self._ttl,
            remove_at=at + self._ttl,
            freshness="fresh",
            steps=existing.steps if existing else (),
            tests=existing.tests if existing else "not_run",
            name=existing.name if existing else self._session_names.get(key, ""),
            turn_started_at=turn_started_at,
            turn_ended_at=None,
            model=model,
            permission_mode=permission_mode,
            tool_name=tool_name,
            active_subagents=active_subagents,
            subagent_started=subagent_started,
            subagent_stopped=subagent_stopped,
            subagent_types=subagent_types,
            agent_source=agent,
            wait_reason=existing.wait_reason if existing and status == "waiting_approval" else "",
        )

    def _reduce_panel_update(
        self, key: str, project: str, event: Mapping[str, Any], at: datetime
    ) -> None:
        existing = self._sessions.get(key)
        status = event.get("status", existing.status if existing else "idle")
        if status not in DISPLAY_STATUSES:
            raise InvalidEvent("invalid status")
        if "project" in event:
            project = sanitize_text(event.get("project"), 48) or "codex"
        title = (
            sanitize_text(event.get("title"), 80)
            if "title" in event
            else (existing.title if existing else "Codex status")
        ) or "Codex status"
        tests = (
            sanitize_text(event.get("tests"), 80)
            if "tests" in event
            else (existing.tests if existing else "not_run")
        ) or "not_run"
        steps = (
            self._sanitize_steps(event.get("steps"))
            if "steps" in event
            else (existing.steps if existing else ())
        )
        retention = self._retention if status in {"done", "failed", "offline"} else self._ttl
        freshness = "stale" if status == "offline" else "fresh"
        content_changed = existing is None or (
            existing.project,
            existing.status,
            existing.title,
            existing.freshness,
            existing.steps,
            existing.tests,
        ) != (project, status, title, freshness, steps, tests)
        self._sessions[key] = _SessionState(
            key=key,
            project=project,
            status=status,
            title=title,
            updated_at=at if content_changed else existing.updated_at,
            expires_at=at + (self._ttl if status in {"working", "waiting_approval"} else retention),
            remove_at=at + retention,
            freshness=freshness,
            steps=steps,
            tests=tests,
            name=(existing.name if existing else self._session_names.get(key, "")),
            turn_started_at=(
                existing.turn_started_at
                if existing and existing.turn_started_at
                else (at if status in {"working", "waiting_approval"} else None)
            ),
            turn_ended_at=(
                None
                if status in {"working", "waiting_approval"}
                else (
                    existing.turn_ended_at
                    if existing and existing.turn_ended_at
                    else (
                        at
                        if existing and existing.turn_started_at
                        and status in {"done", "failed", "offline"}
                        else None
                    )
                )
            ),
            model=existing.model if existing else "",
            permission_mode=existing.permission_mode if existing else "",
            tool_name=existing.tool_name if existing else "",
            active_subagents=existing.active_subagents if existing else (),
            subagent_started=existing.subagent_started if existing else 0,
            subagent_stopped=existing.subagent_stopped if existing else 0,
            subagent_types=existing.subagent_types if existing else (),
            agent_source="",
        )

    @staticmethod
    def _sanitize_steps(value: Any) -> Tuple[Step, ...]:
        if not isinstance(value, list):
            raise InvalidEvent("steps must be an array")
        steps: List[Step] = []
        for item in value[:5]:
            if not isinstance(item, Mapping):
                raise InvalidEvent("each step must be an object")
            label = sanitize_text(item.get("label"), 64)
            state = item.get("state", "pending")
            if state not in {"pending", "active", "done", "failed"}:
                raise InvalidEvent("invalid step state")
            if label:
                steps.append(Step(label=label, state=state))
        return tuple(steps)

    def _expire_sessions(self, at: datetime) -> bool:
        changed = False
        for key, session in list(self._sessions.items()):
            if session.status in {"working", "waiting_approval"} and at >= session.expires_at:
                if session.freshness == "fresh":
                    # A quiet command can run longer than the Hook TTL without
                    # emitting another lifecycle event. The Mac source is still
                    # online, so preserve the last known task state and mark only
                    # its freshness stale. For Hook-derived cards, federated
                    # source loss is the path that turns retained cards offline.
                    session.freshness = "stale"
                    session.updated_at = at
                    session.expires_at = at + self._retention
                    session.remove_at = session.expires_at
                    changed = changed or self._session_is_visible(key)
                else:
                    del self._sessions[key]
                    changed = changed or self._session_is_visible(key)
            elif session.status not in {"working", "waiting_approval"} and at >= session.remove_at:
                del self._sessions[key]
                changed = changed or self._session_is_visible(key)
        return changed

    def _session_is_visible(self, key: str) -> bool:
        return (
            self._app_thread_keys is None
            or "\x00" in key
            or key in self._app_thread_keys
            or key in {"__default__", "__panel__"}
        )

    def _ordered_sessions(self) -> List[_SessionState]:
        values = [
            session
            for key, session in self._sessions.items()
            if self._session_is_visible(key)
        ]
        return sorted(
            values,
            key=lambda item: (STATUS_PRIORITY[item.status], item.updated_at, item.key),
            reverse=True,
        )

    def _snapshot_unlocked(
        self, now: datetime, focus_task: Optional[str] = None
    ) -> Snapshot:
        ordered = self._ordered_sessions()
        visible = ordered[: self._max_sessions]
        sessions = tuple(
            SessionSnapshot(
                task=_task_id(item.key),
                project=item.project,
                status=item.status,
                freshness=item.freshness,
                title=item.title,
                updated_at=item.updated_at,
                name=item.name or "%s SESSION #%s" % (
                    AGENT_NAMES.get(item.agent_source, "Codex").upper(), _task_id(item.key)),
                turn_started_at=item.turn_started_at,
                turn_ended_at=item.turn_ended_at,
                plan_completed=sum(step.state == "done" for step in item.steps),
                plan_total=len(item.steps),
                model=item.model,
                permission_mode=item.permission_mode,
                tool_name=item.tool_name,
                subagent_count=len(item.active_subagents),
                subagent_started=item.subagent_started,
                subagent_stopped=item.subagent_stopped,
                subagent_types=item.subagent_types,
                source=self._source,
                completion_message=item.completion_message,
                completion_reply=item.completion_reply,
                agent_source=item.agent_source,
                wait_reason=item.wait_reason,
            )
            for item in visible
        )
        requested_focus = (focus_task or "").upper()
        focused = next(
            (
                item
                for item in visible
                if requested_focus and _task_id(item.key) == requested_focus
            ),
            None,
        )
        top = focused or (visible[0] if visible else None)
        expires_at = top.expires_at if top else now + self._ttl
        pet_status, pet_event = aggregate_pet_state(sessions)
        return Snapshot(
            revision=self._revision,
            status=top.status if top else "idle",
            freshness=top.freshness if top else "fresh",
            project=top.project if top else self._default_project,
            title=top.title if top else "Ready",
            steps=top.steps if top else (),
            tests=top.tests if top else "not_run",
            updated_at=self._updated_at,
            expires_at=expires_at,
            sessions=sessions,
            overflow=max(0, len(ordered) - self._max_sessions),
            source=self._source,
            account=self._account,
            focus_task=_task_id(focused.key) if focused else "",
            sources=(
                SourceSnapshot(
                    source=self._source,
                    freshness="fresh",
                    updated_at=self._updated_at,
                    account=self._account,
                    task_count=len(sessions),
                ),
            ),
            selected_source=self._source,
            pet_status=pet_status,
            pet_event=pet_event,
        )
