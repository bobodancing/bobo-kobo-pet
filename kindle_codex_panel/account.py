"""Read the current Codex account and rate limits through the local App Server."""

from __future__ import annotations

import json
import os
import selectors
import signal
import subprocess
import threading
import time
from typing import Any, Dict, Iterable, Mapping, Optional

from .model import AccountSnapshot, RateLimitWindow, StateStore, sanitize_text


class AccountReadError(RuntimeError):
    pass


def _send(process: subprocess.Popen, message: Mapping[str, Any]) -> None:
    if process.stdin is None:
        raise AccountReadError("app-server stdin is unavailable")
    process.stdin.write(json.dumps(message, separators=(",", ":")) + "\n")
    process.stdin.flush()


def _read_response(
    process: subprocess.Popen, request_id: int, deadline: float
) -> Dict[str, Any]:
    if process.stdout is None:
        raise AccountReadError("app-server stdout is unavailable")
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ)
    try:
        while time.monotonic() < deadline:
            ready = selector.select(max(0.0, deadline - time.monotonic()))
            if not ready:
                break
            line = process.stdout.readline()
            if not line:
                break
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(message, dict) and message.get("id") == request_id:
                if "error" in message:
                    raise AccountReadError("app-server request failed")
                result = message.get("result")
                if not isinstance(result, dict):
                    raise AccountReadError("app-server returned an invalid result")
                return result
    finally:
        selector.close()
    raise AccountReadError("app-server response timed out")


def _window(value: Any) -> Optional[RateLimitWindow]:
    if not isinstance(value, Mapping):
        return None
    used = value.get("usedPercent")
    if not isinstance(used, int) or isinstance(used, bool):
        return None
    reset = value.get("resetsAt")
    duration = value.get("windowDurationMins")
    return RateLimitWindow(
        remaining_percent=max(0, min(100, 100 - used)),
        resets_at=reset if isinstance(reset, int) and not isinstance(reset, bool) else None,
        window_minutes=(
            duration
            if isinstance(duration, int) and not isinstance(duration, bool)
            else None
        ),
    )


def parse_account_results(
    account_result: Mapping[str, Any], limits_result: Mapping[str, Any]
) -> AccountSnapshot:
    account = account_result.get("account")
    if not isinstance(account, Mapping) or account.get("type") != "chatgpt":
        return AccountSnapshot(freshness="unavailable")
    email = sanitize_text(account.get("email"), 96)
    plan = sanitize_text(account.get("planType"), 40) or "unknown"
    limits = limits_result.get("rateLimits")
    if not isinstance(limits, Mapping):
        limits = {}
    return AccountSnapshot(
        email=email,
        plan_type=plan,
        primary=_window(limits.get("primary")),
        secondary=_window(limits.get("secondary")),
        freshness="fresh",
    )


def _thread_display_name(item: Mapping[str, Any]) -> str:
    name = sanitize_text(item.get("name"), 80)
    if name:
        return name
    preview = item.get("preview")
    if not isinstance(preview, str):
        return ""
    # App Server may expose either a generated task summary or the opening
    # request here. Never retain the raw value: keep only its first line,
    # remove common Markdown/list prefixes, redact secrets and paths, and
    # publish a short in-memory display label.
    first_line = preview.splitlines()[0] if preview.splitlines() else ""
    summary = sanitize_text(first_line, 80).lstrip("#>*- ").strip()
    return summary[:40].strip()


def parse_thread_names(result: Mapping[str, Any]) -> Dict[str, str]:
    """Return safe top-level identifiers and bounded display labels.

    App Server may return child threads alongside their parent. A child whose
    ``sessionId`` points at another listed thread belongs to that parent and
    must not become an independent panel task.
    """
    data = result.get("data")
    if not isinstance(data, list):
        return {}
    thread_ids = {
        item.get("id")
        for item in data[:100]
        if isinstance(item, Mapping)
        and isinstance(item.get("id"), str)
        and item.get("id")
    }
    session_counts: Dict[str, int] = {}
    for item in data[:100]:
        if not isinstance(item, Mapping):
            continue
        session_id = item.get("sessionId")
        if isinstance(session_id, str) and session_id:
            session_counts[session_id] = session_counts.get(session_id, 0) + 1
    names: Dict[str, str] = {}
    for item in data[:100]:
        if not isinstance(item, Mapping):
            continue
        name = _thread_display_name(item)
        thread_id = item.get("id")
        session_id = item.get("sessionId")
        if (
            isinstance(thread_id, str)
            and thread_id
            and isinstance(session_id, str)
            and session_id
            and session_id != thread_id
            and session_id in thread_ids
        ):
            continue
        if isinstance(thread_id, str) and thread_id:
            names[thread_id[:256]] = name
        if (
            isinstance(session_id, str)
            and session_id
            and (
                session_id == thread_id
                or session_counts.get(session_id, 0) == 1
            )
        ):
            names[session_id[:256]] = name
    return names


def _terminate_process(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGTERM)
        process.wait(timeout=1.0)
    except (OSError, ProcessLookupError, subprocess.TimeoutExpired):
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass
        try:
            process.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass


def fetch_account_snapshot(codex_bin: str, timeout: float = 12.0) -> AccountSnapshot:
    """Run one bounded stdio App Server session and return display-safe fields."""
    if not os.path.isabs(codex_bin):
        raise AccountReadError("codex binary path must be absolute")
    deadline = time.monotonic() + max(2.0, min(timeout, 30.0))
    try:
        process = subprocess.Popen(
            [codex_bin, "app-server", "--stdio"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
            start_new_session=True,
        )
    except OSError as error:
        raise AccountReadError("could not start Codex App Server") from error

    try:
        _send(
            process,
            {
                "id": 1,
                "method": "initialize",
                "params": {
                    "clientInfo": {
                        "name": "kindle-codex-panel",
                        "title": "Kindle Codex Panel",
                        "version": "0.6.3",
                    },
                    "capabilities": {"optOutNotificationMethods": []},
                },
            },
        )
        _read_response(process, 1, deadline)
        _send(process, {"method": "initialized"})
        _send(
            process,
            {
                "id": 2,
                "method": "account/read",
                "params": {"refreshToken": False},
            },
        )
        account = _read_response(process, 2, deadline)
        _send(
            process,
            {"id": 3, "method": "account/rateLimits/read", "params": None},
        )
        limits = _read_response(process, 3, deadline)
        return parse_account_results(account, limits)
    except (BrokenPipeError, OSError) as error:
        raise AccountReadError("Codex App Server connection failed") from error
    finally:
        if process.stdin is not None:
            try:
                process.stdin.close()
            except OSError:
                pass
        _terminate_process(process)


def fetch_thread_names(codex_bin: str, timeout: float = 12.0) -> Dict[str, str]:
    """Read official names with a bounded fallback only when names are absent."""
    if not os.path.isabs(codex_bin):
        raise AccountReadError("codex binary path must be absolute")
    deadline = time.monotonic() + max(2.0, min(timeout, 30.0))
    try:
        process = subprocess.Popen(
            [codex_bin, "app-server", "--stdio"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
            start_new_session=True,
        )
    except OSError as error:
        raise AccountReadError("could not start Codex App Server") from error

    try:
        _send(
            process,
            {
                "id": 1,
                "method": "initialize",
                "params": {
                    "clientInfo": {
                        "name": "kindle-codex-panel",
                        "title": "Kindle Codex Panel",
                        "version": "0.6.3",
                    },
                    "capabilities": {"optOutNotificationMethods": []},
                },
            },
        )
        _read_response(process, 1, deadline)
        _send(process, {"method": "initialized"})
        _send(
            process,
            {
                "id": 2,
                "method": "thread/list",
                "params": {
                    "cursor": None,
                    "limit": 100,
                    "sortKey": "updated_at",
                    "sortDirection": "desc",
                    "archived": False,
                    "useStateDbOnly": True,
                },
            },
        )
        return parse_thread_names(_read_response(process, 2, deadline))
    except (BrokenPipeError, OSError) as error:
        raise AccountReadError("Codex App Server connection failed") from error
    finally:
        if process.stdin is not None:
            try:
                process.stdin.close()
            except OSError:
                pass
        _terminate_process(process)


class AccountPoller:
    """Refresh account data independently of HTTP and Hook request paths."""

    def __init__(
        self,
        store: StateStore,
        codex_bin: str,
        interval_seconds: int = 300,
    ) -> None:
        self._store = store
        self._codex_bin = codex_bin
        self._interval = max(60, interval_seconds)
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name="kcp-account-poller",
            daemon=True,
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2.0)

    def _refresh_once(self) -> None:
        try:
            self._store.update_account(fetch_account_snapshot(self._codex_bin))
        except AccountReadError:
            # Preserve the last privacy-safe values, but never continue to label
            # them fresh when the authoritative source could not be refreshed.
            self._store.mark_account_stale()

    def _run(self) -> None:
        while not self._stop.is_set():
            self._refresh_once()
            self._stop.wait(self._interval)


class ThreadNamePoller:
    """Refresh display names independently from Hooks and account polling."""

    def __init__(
        self,
        store: StateStore,
        codex_bin: str,
        interval_seconds: int = 15,
    ) -> None:
        self._store = store
        self._codex_bin = codex_bin
        self._interval = max(5, interval_seconds)
        self._stop = threading.Event()
        self._refresh = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name="kcp-thread-name-poller",
            daemon=True,
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._refresh.set()
        self._thread.join(timeout=2.0)

    def request_refresh(self) -> None:
        """Wake the poller after a Hook event that may create or rename a task."""
        self._refresh.set()

    def _refresh_once(self) -> None:
        try:
            self._store.update_session_names(
                fetch_thread_names(self._codex_bin)
            )
        except AccountReadError:
            # Last safe names remain visible. Name lookup never blocks Hooks.
            pass

    def _run(self) -> None:
        while not self._stop.is_set():
            self._refresh_once()
            self._refresh.wait(self._interval)
            self._refresh.clear()
