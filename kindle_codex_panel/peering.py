"""Private, local-only federation between Kindle Codex Panel Mac nodes."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import socket
import stat
import subprocess
import tempfile
import threading
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from urllib import request

from .model import (
    AccountSnapshot,
    DISPLAY_STATUSES,
    RateLimitWindow,
    SessionSnapshot,
    Snapshot,
    SourceSnapshot,
    StateStore,
    STATUS_PRIORITY,
    Step,
    aggregate_pet_state,
    sanitize_text,
    source_name,
)


PEER_PROTOCOL = "kcp-peer-v1"
PEER_SERVICE_TYPE = "_kcp-peer._tcp"
PEER_PATH = "/internal/peer/v1/snapshot"
SOURCE_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,32}")
TASK_PATTERN = re.compile(r"[0-9A-F]{4}")
PRIVATE_NETWORKS = tuple(
    ipaddress.ip_network(value)
    for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _private_ipv4(value: str) -> Optional[str]:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    if not isinstance(address, ipaddress.IPv4Address):
        return None
    if not any(address in network for network in PRIVATE_NETWORKS):
        return None
    return str(address)


def _private_endpoint(value: str) -> Optional[str]:
    match = re.fullmatch(r"http://([^/:]+):([0-9]{1,5})", value.strip())
    if not match:
        return None
    address = _private_ipv4(match.group(1))
    port = int(match.group(2))
    if address is None or not 1 <= port <= 65535:
        return None
    return "http://%s:%d" % (address, port)


def load_peer_key(path: str) -> bytes:
    key_path = Path(path)
    if key_path.is_symlink() or not key_path.is_file():
        raise ValueError("peer key file must be a regular file")
    if stat.S_IMODE(key_path.stat().st_mode) & 0o077:
        raise ValueError("peer key file permissions must not allow group or other access")
    try:
        value = key_path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError) as error:
        raise ValueError("peer key file is unreadable") from error
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("peer key must contain exactly 64 lowercase hex characters")
    return bytes.fromhex(value)


def peer_payload(snapshot: Snapshot) -> bytes:
    """Serialize only the node's local sanitized snapshot."""
    if snapshot.source == "all" or any(
        item.source != snapshot.source for item in snapshot.sources
    ):
        raise ValueError("peer endpoint may publish only a local-origin snapshot")
    document = {
        "protocol": PEER_PROTOCOL,
        "source": snapshot.source,
        "state": snapshot.as_dict(),
    }
    return json.dumps(document, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )


def _datetime(value: Any) -> datetime:
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError("invalid peer timestamp")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise ValueError("invalid peer timestamp") from error
    if parsed.tzinfo is None:
        raise ValueError("peer timestamp must include a timezone")
    if not 2020 <= parsed.year <= 2100:
        raise ValueError("peer timestamp is outside the supported range")
    return parsed


def _window(value: Any) -> Optional[RateLimitWindow]:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ValueError("invalid peer rate limit")
    remaining = value.get("remaining_percent")
    resets_at = value.get("resets_at")
    window_minutes = value.get("window_minutes")
    if (
        not isinstance(remaining, int)
        or isinstance(remaining, bool)
        or not 0 <= remaining <= 100
    ):
        raise ValueError("invalid peer rate limit")
    if resets_at is not None and (
        not isinstance(resets_at, int)
        or isinstance(resets_at, bool)
        or not 0 <= resets_at <= 4_102_444_800
    ):
        raise ValueError("invalid peer reset time")
    if window_minutes is not None and (
        not isinstance(window_minutes, int)
        or isinstance(window_minutes, bool)
        or not 1 <= window_minutes <= 525_600
    ):
        raise ValueError("invalid peer window")
    return RateLimitWindow(remaining, resets_at, window_minutes)


def _bounded_count(value: Any, maximum: int = 999) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError("invalid peer count")
    return max(0, min(value, maximum))


def _account(value: Any) -> Optional[AccountSnapshot]:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ValueError("invalid peer account")
    freshness = value.get("freshness")
    if freshness not in {"fresh", "stale", "offline", "unavailable"}:
        raise ValueError("invalid peer account freshness")
    updated_at = value.get("updated_at")
    return AccountSnapshot(
        email=sanitize_text(value.get("email"), 160),
        plan_type=sanitize_text(value.get("plan_type"), 32) or "unknown",
        primary=_window(value.get("primary")),
        secondary=_window(value.get("secondary")),
        freshness=str(freshness),
        updated_at=_datetime(updated_at) if updated_at is not None else None,
    )


def parse_peer_payload(data: bytes) -> Snapshot:
    if len(data) > 128 * 1024:
        raise ValueError("peer snapshot is too large")
    try:
        document = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("peer snapshot is not valid JSON") from error
    if not isinstance(document, Mapping) or document.get("protocol") != PEER_PROTOCOL:
        raise ValueError("unsupported peer protocol")
    source = document.get("source")
    state = document.get("state")
    if not isinstance(source, str) or not SOURCE_PATTERN.fullmatch(source):
        raise ValueError("invalid peer source")
    if not isinstance(state, Mapping) or state.get("source") != source:
        raise ValueError("peer source mismatch")
    revision = state.get("revision")
    status = state.get("status")
    freshness = state.get("freshness")
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 0:
        raise ValueError("invalid peer revision")
    if status not in DISPLAY_STATUSES or freshness not in {"fresh", "stale"}:
        raise ValueError("invalid peer state")
    sessions_value = state.get("sessions", [])
    if not isinstance(sessions_value, list) or len(sessions_value) > 20:
        raise ValueError("invalid peer sessions")
    sessions: List[SessionSnapshot] = []
    for item in sessions_value:
        if not isinstance(item, Mapping):
            raise ValueError("invalid peer session")
        task = item.get("task")
        item_status = item.get("status")
        item_freshness = item.get("freshness")
        if not isinstance(task, str) or not TASK_PATTERN.fullmatch(task):
            raise ValueError("invalid peer task")
        if item_status not in DISPLAY_STATUSES or item_freshness not in {
            "fresh",
            "stale",
        }:
            raise ValueError("invalid peer session state")
        types = item.get("subagent_types", [])
        if not isinstance(types, list) or len(types) > 8:
            raise ValueError("invalid peer subagent types")
        sessions.append(
            SessionSnapshot(
                task=task,
                project=sanitize_text(item.get("project"), 48) or "codex",
                status=str(item_status),
                freshness=str(item_freshness),
                title=sanitize_text(item.get("title"), 80) or "Codex status",
                updated_at=_datetime(item.get("updated_at")),
                name=sanitize_text(item.get("name"), 80) or "CODEX SESSION #%s" % task,
                turn_started_at=(
                    _datetime(item.get("turn_started_at"))
                    if item.get("turn_started_at") is not None
                    else None
                ),
                turn_ended_at=(
                    _datetime(item.get("turn_ended_at"))
                    if item.get("turn_ended_at") is not None
                    else None
                ),
                plan_completed=_bounded_count(item.get("plan_completed", 0)),
                plan_total=_bounded_count(item.get("plan_total", 0)),
                model=sanitize_text(item.get("model"), 48),
                permission_mode=sanitize_text(item.get("permission_mode"), 32),
                tool_name=sanitize_text(item.get("tool_name"), 48),
                subagent_count=_bounded_count(item.get("subagent_count", 0)),
                subagent_started=_bounded_count(item.get("subagent_started", 0)),
                subagent_stopped=_bounded_count(item.get("subagent_stopped", 0)),
                subagent_types=tuple(
                    value
                    for raw in types
                    if (value := sanitize_text(raw, 32))
                ),
                source=source,
            )
        )
    steps_value = state.get("steps", [])
    if not isinstance(steps_value, list) or len(steps_value) > 5:
        raise ValueError("invalid peer steps")
    steps = tuple(
        Step(sanitize_text(item.get("label"), 64), str(item.get("state")))
        for item in steps_value
        if isinstance(item, Mapping)
        and item.get("state") in {"pending", "active", "done", "failed"}
        and sanitize_text(item.get("label"), 64)
    )
    peer_pet_status, peer_pet_event = aggregate_pet_state(tuple(sessions))
    return Snapshot(
        revision=revision,
        status=str(status),
        freshness=str(freshness),
        project=sanitize_text(state.get("project"), 48) or "codex",
        title=sanitize_text(state.get("title"), 80) or "Codex status",
        steps=steps,
        tests=sanitize_text(state.get("tests"), 80) or "not_run",
        updated_at=_datetime(state.get("updated_at")),
        expires_at=_datetime(state.get("expires_at")),
        sessions=tuple(sessions),
        overflow=_bounded_count(state.get("overflow", 0)),
        source=source,
        account=_account(state.get("account")),
        sources=(),
        selected_source=source,
        pet_status=peer_pet_status,
        pet_event=peer_pet_event,
    )


@dataclass
class _PeerRecord:
    snapshot: Snapshot
    received_at: datetime


class FederatedStore:
    """Expose one aggregate view while retaining an explicit local-only view."""

    def __init__(
        self,
        local: StateStore,
        expected_sources: Iterable[str] = (),
        peer_offline_seconds: int = 120,
        peer_retention_seconds: int = 600,
        max_sessions: int = 20,
        now=_utc_now,
    ) -> None:
        if peer_offline_seconds < 1 or peer_retention_seconds <= peer_offline_seconds:
            raise ValueError("peer retention must exceed the offline threshold")
        self.local = local
        self._local_source = local.snapshot().source
        self._expected = tuple(
            sorted(
                {
                    source
                    for raw in expected_sources
                    if (source := source_name(raw)) != self._local_source
                    and SOURCE_PATTERN.fullmatch(source)
                }
            )
        )
        self._offline = timedelta(seconds=peer_offline_seconds)
        self._retention = timedelta(seconds=peer_retention_seconds)
        self._max_sessions = max_sessions
        self._now = now
        self._created_at = now()
        self._lock = threading.RLock()
        self._peers: Dict[str, _PeerRecord] = {}
        self._revision = 1
        self._last_semantic_key: Optional[Tuple[Any, ...]] = None

    def apply_event(self, event: Mapping[str, Any], now: Optional[datetime] = None) -> Snapshot:
        self.local.apply_event(event, now=now)
        return self.snapshot(now=now)

    def update_account(self, account: Optional[AccountSnapshot], now: Optional[datetime] = None) -> Snapshot:
        self.local.update_account(account, now=now)
        return self.snapshot(now=now)

    def mark_account_stale(self, now: Optional[datetime] = None) -> Snapshot:
        self.local.mark_account_stale(now=now)
        return self.snapshot(now=now)

    def update_session_names(self, names: Mapping[str, str], now: Optional[datetime] = None) -> Snapshot:
        self.local.update_session_names(names, now=now)
        return self.snapshot(now=now)

    def local_snapshot(self, now: Optional[datetime] = None) -> Snapshot:
        return self.local.snapshot(now=now)

    def update_peer(self, snapshot: Snapshot, now: Optional[datetime] = None) -> Snapshot:
        if snapshot.source == self._local_source or not SOURCE_PATTERN.fullmatch(snapshot.source):
            return self.snapshot(now=now)
        at = now or self._now()
        if at.tzinfo is None:
            raise ValueError("clock must return a timezone-aware datetime")
        with self._lock:
            self._peers[snapshot.source] = _PeerRecord(snapshot, at)
        return self.snapshot(now=at)

    @staticmethod
    def _task_ids(sessions: Sequence[SessionSnapshot]) -> Dict[Tuple[str, str], str]:
        result: Dict[Tuple[str, str], str] = {}
        used = set()
        for key in sorted((item.source, item.task) for item in sessions):
            salt = 0
            while True:
                digest = hashlib.sha256(
                    ("%s\0%s\0%d" % (key[0], key[1], salt)).encode("utf-8")
                ).hexdigest()[:4].upper()
                if digest not in used:
                    used.add(digest)
                    result[key] = digest
                    break
                salt += 1
        return result

    @staticmethod
    def _session_key(session: SessionSnapshot) -> Tuple[Any, ...]:
        return (
            session.task,
            session.source,
            session.project,
            session.status,
            session.freshness,
            session.title,
            session.updated_at,
            session.name,
            session.turn_started_at,
            session.turn_ended_at,
            session.plan_completed,
            session.plan_total,
            session.model,
            session.permission_mode,
            session.tool_name,
            session.subagent_count,
            session.subagent_started,
            session.subagent_stopped,
            session.subagent_types,
        )

    def _origins(
        self, at: datetime
    ) -> Tuple[List[SessionSnapshot], Tuple[SourceSnapshot, ...]]:
        local = self.local.snapshot(now=at)
        sessions = [replace(item, source=self._local_source) for item in local.sessions]
        sources: Dict[str, SourceSnapshot] = {
            self._local_source: SourceSnapshot(
                self._local_source,
                "fresh",
                local.updated_at,
                local.account,
                len(local.sessions) + local.overflow,
            )
        }
        with self._lock:
            records = dict(self._peers)
        for expected in self._expected:
            if expected not in records:
                sources[expected] = SourceSnapshot(
                    expected, "offline", self._created_at, None, 0
                )
        for source, record in records.items():
            age = at - record.received_at
            if age < self._offline:
                peer_sessions = record.snapshot.sessions
                freshness = "fresh"
                updated_at = record.snapshot.updated_at
                account = record.snapshot.account
            elif age < self._retention:
                offline_at = record.received_at + self._offline
                peer_sessions = tuple(
                    replace(
                        item,
                        status="offline",
                        freshness="stale",
                        title="Peer source offline",
                        turn_ended_at=item.turn_ended_at or offline_at,
                    )
                    for item in record.snapshot.sessions
                )
                freshness = "offline"
                updated_at = offline_at
                account = (
                    replace(record.snapshot.account, freshness="offline")
                    if record.snapshot.account
                    else None
                )
            else:
                peer_sessions = ()
                freshness = "offline"
                updated_at = record.received_at + self._retention
                account = (
                    replace(record.snapshot.account, freshness="offline")
                    if record.snapshot.account
                    else None
                )
            sessions.extend(replace(item, source=source) for item in peer_sessions)
            sources[source] = SourceSnapshot(
                source,
                freshness,
                updated_at,
                account,
                (
                    len(peer_sessions) + record.snapshot.overflow
                    if peer_sessions
                    else 0
                ),
            )
        return sessions, tuple(sources[key] for key in sorted(sources))

    def snapshot(
        self,
        now: Optional[datetime] = None,
        focus_task: Optional[str] = None,
        source_filter: Optional[str] = None,
    ) -> Snapshot:
        at = now or self._now()
        if at.tzinfo is None:
            raise ValueError("clock must return a timezone-aware datetime")
        raw_sessions, sources = self._origins(at)
        pet_status, pet_event = aggregate_pet_state(tuple(raw_sessions), sources)
        task_ids = self._task_ids(raw_sessions)
        all_sessions = tuple(
            sorted(
                (
                    replace(item, task=task_ids[(item.source, item.task)])
                    for item in raw_sessions
                ),
                key=lambda item: (
                    STATUS_PRIORITY[item.status],
                    item.updated_at,
                    item.source,
                    item.task,
                ),
                reverse=True,
            )
        )
        semantic_key = (
            tuple(self._session_key(item) for item in all_sessions),
            tuple(
                (
                    item.source,
                    item.freshness,
                    item.updated_at,
                    item.account.content_key() if item.account else None,
                    item.task_count,
                )
                for item in sources
            ),
        )
        with self._lock:
            if self._last_semantic_key is None:
                self._last_semantic_key = semantic_key
            elif semantic_key != self._last_semantic_key:
                self._revision += 1
                self._last_semantic_key = semantic_key
            revision = self._revision
        source_names = {item.source for item in sources}
        selected = source_filter if source_filter in source_names else "all"
        filtered = tuple(
            item for item in all_sessions if selected == "all" or item.source == selected
        )
        visible = filtered[: self._max_sessions]
        requested_focus = (focus_task or "").upper()
        focused = next(
            (item for item in visible if requested_focus and item.task == requested_focus),
            None,
        )
        top = focused or (visible[0] if visible else None)
        local = self.local.snapshot(now=at)
        updated_at = max((item.updated_at for item in sources), default=local.updated_at)
        if top:
            project = top.project
            title = top.title
            status = top.status
            freshness = top.freshness
            expires_at = top.updated_at + self._offline
        else:
            project = local.project
            title = "Ready"
            status = "idle"
            freshness = "fresh"
            expires_at = at + self._offline
        if selected != "all":
            selected_status = next(
                (item for item in sources if item.source == selected), None
            )
            if selected_status and selected_status.freshness == "offline" and not visible:
                status = "offline"
                freshness = "stale"
                title = "Peer source offline"
        return Snapshot(
            revision=revision,
            status=status,
            freshness=freshness,
            project=project,
            title=title,
            steps=(),
            tests="not_run",
            updated_at=updated_at,
            expires_at=expires_at,
            sessions=visible,
            overflow=max(0, len(filtered) - self._max_sessions),
            source="all" if selected == "all" else selected,
            account=local.account,
            focus_task=focused.task if focused else "",
            sources=sources,
            selected_source=selected,
            pet_status=pet_status,
            pet_event=pet_event,
        )


def parse_dns_sd_zone(value: str) -> Tuple[Tuple[str, int], ...]:
    results = []
    for line in value.splitlines():
        match = re.search(
            r"\bSRV\s+\d+\s+\d+\s+(\d+)\s+([^\s;]+)\.?\s*(?:;.*)?$",
            line,
        )
        if not match:
            continue
        port = int(match.group(1))
        host = match.group(2).rstrip(".")
        if 1 <= port <= 65535 and host:
            results.append((host, port))
    return tuple(dict.fromkeys(results))


def _stop_process_group(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGTERM)
    except (OSError, ProcessLookupError):
        process.terminate()
    try:
        process.wait(timeout=1)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGKILL)
    except (OSError, ProcessLookupError):
        process.kill()
    process.wait(timeout=1)


class PeerPoller:
    def __init__(
        self,
        store: FederatedStore,
        peer_key: bytes,
        local_source: str,
        http_port: int,
        expected_sources: Iterable[str] = (),
        static_endpoints: Iterable[str] = (),
        cache_file: Optional[Path] = None,
        interval_seconds: float = 15.0,
        dns_sd_bin: str = "/usr/bin/dns-sd",
    ) -> None:
        self.store = store
        self.peer_key = peer_key
        self.local_source = local_source
        self.http_port = http_port
        self.expected_sources = tuple(expected_sources)
        self.static_endpoints = tuple(
            value for raw in static_endpoints if (value := _private_endpoint(raw))
        )
        self.cache_file = cache_file
        self.interval_seconds = max(1.0, interval_seconds)
        self.dns_sd_bin = dns_sd_bin
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._publisher: Optional[subprocess.Popen] = None
        self._opener = request.build_opener(request.ProxyHandler({}))

    def start(self) -> None:
        if Path(self.dns_sd_bin).is_file():
            try:
                self._publisher = subprocess.Popen(
                    [
                        self.dns_sd_bin,
                        "-R",
                        self.local_source,
                        PEER_SERVICE_TYPE,
                        "local.",
                        str(self.http_port),
                        "source=" + self.local_source,
                        "v=1",
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except OSError:
                self._publisher = None
        self._thread = threading.Thread(target=self._run, name="kcp-peer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
        if self._publisher is not None:
            _stop_process_group(self._publisher)

    def _cached(self) -> Tuple[str, ...]:
        if self.cache_file is None:
            return ()
        try:
            if self.cache_file.is_symlink() or not self.cache_file.is_file():
                return ()
            if stat.S_IMODE(self.cache_file.stat().st_mode) & 0o077:
                return ()
            values = self.cache_file.read_text(encoding="ascii").splitlines()
        except (OSError, UnicodeError):
            return ()
        return tuple(value for raw in values if (value := _private_endpoint(raw)))

    def _remember(self, endpoint: str) -> None:
        if self.cache_file is None or _private_endpoint(endpoint) is None:
            return
        existing = [value for value in self._cached() if value != endpoint]
        values = [endpoint] + existing[:3]
        self.cache_file.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=self.cache_file.name + ".", dir=str(self.cache_file.parent)
        )
        try:
            with os.fdopen(descriptor, "w", encoding="ascii") as output:
                output.write("".join(value + "\n" for value in values))
            os.chmod(temporary, 0o600)
            os.replace(temporary, self.cache_file)
        except Exception:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass

    def _bonjour(self) -> Tuple[str, ...]:
        if not Path(self.dns_sd_bin).is_file():
            return ()
        process = subprocess.Popen(
            [self.dns_sd_bin, "-Z", PEER_SERVICE_TYPE, "local."],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            start_new_session=True,
        )
        try:
            output, _ = process.communicate(timeout=1.5)
        except subprocess.TimeoutExpired:
            _stop_process_group(process)
            output, _ = process.communicate()
        if isinstance(output, bytes):
            output = output.decode("utf-8", "replace")
        endpoints = []
        for host, port in parse_dns_sd_zone(output):
            try:
                addresses = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
            except OSError:
                continue
            for address in addresses:
                private = _private_ipv4(address[4][0])
                if private:
                    endpoints.append("http://%s:%d" % (private, port))
        return tuple(dict.fromkeys(endpoints))

    def _fetch(self, endpoint: str) -> Optional[Snapshot]:
        target = _private_endpoint(endpoint)
        if target is None:
            return None
        message = request.Request(
            target + PEER_PATH,
            headers={
                "Authorization": "Bearer " + self.peer_key.hex(),
                "Accept": "application/json",
            },
        )
        try:
            with self._opener.open(message, timeout=2.5) as response:
                if response.status != 200:
                    return None
                snapshot = parse_peer_payload(response.read(128 * 1024 + 1))
        except (OSError, ValueError):
            return None
        if snapshot.source == self.local_source:
            return None
        return snapshot

    def _refresh_once(self) -> None:
        endpoints = tuple(
            dict.fromkeys(self._cached() + self.static_endpoints + self._bonjour())
        )
        found = set()
        for endpoint in endpoints:
            snapshot = self._fetch(endpoint)
            if snapshot is None or snapshot.source in found:
                continue
            self.store.update_peer(snapshot)
            self._remember(endpoint)
            found.add(snapshot.source)
            if self.expected_sources and set(self.expected_sources).issubset(found):
                break

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._refresh_once()
            except Exception:
                pass
            self._stop.wait(self.interval_seconds)
