"""Read the current Codex account and rate limits through the local App Server."""

from __future__ import annotations

import json
from math import isfinite
import os
from contextlib import contextmanager
from queue import Empty, Queue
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


class _Replies:
    def __init__(self, stream):
        self.queue = Queue()
        self.reader = threading.Thread(target=self._read, args=(stream,), daemon=True)
        self.reader.start()

    def _read(self, stream):
        try:
            with stream:
                for line in stream:
                    try:
                        message = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(message, dict) and type(message.get("id")) is int:
                        self.queue.put(message)
        except OSError:
            pass
        finally:
            self.queue.put(None)

    def response(self, request_id, deadline):
        while time.monotonic() < deadline:
            try:
                message = self.queue.get(timeout=max(0, deadline - time.monotonic()))
            except Empty:
                break
            if message is None:
                raise AccountReadError("app-server closed its output")
            if message.get("id") == request_id:
                result = message.get("result")
                if "error" in message or not isinstance(result, dict):
                    raise AccountReadError("app-server request failed")
                return result
        raise AccountReadError("app-server response timed out")


def _window(value: Any) -> Optional[RateLimitWindow]:
    if not isinstance(value, Mapping):
        return None
    used = value.get("usedPercent")
    if type(used) not in (int, float) or not 0 <= used <= 100 or not isfinite(used):
        return None
    reset = value.get("resetsAt")
    duration = value.get("windowDurationMins")
    return RateLimitWindow(
        remaining_percent=round(100 - used),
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
    try:
        process.wait(timeout=0.25)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        if os.name == "nt":
            process.terminate()
        else:
            os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=1)
    except (OSError, subprocess.TimeoutExpired):
        try:
            if os.name == "nt":
                process.kill()
            else:
                os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=1)
        except (OSError, subprocess.TimeoutExpired):
            pass


@contextmanager
def _app_server(codex_bin, timeout):
    if not os.path.isabs(codex_bin):
        raise AccountReadError("codex binary path must be absolute")
    deadline = time.monotonic() + max(2.0, min(timeout, 30.0))
    platform = ({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt"
                else {"start_new_session": True})
    try:
        process = subprocess.Popen(
            [codex_bin, "app-server", "--stdio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", **platform,
        )
    except OSError as error:
        raise AccountReadError("could not start Codex App Server") from error
    replies = _Replies(process.stdout)

    def request(request_id, method, params):
        _send(process, {"id": request_id, "method": method, "params": params})
        return replies.response(request_id, deadline)

    try:
        request(1, "initialize", {
            "clientInfo": {"name": "kindle-codex-panel", "title": "Kindle Codex Panel", "version": "0.6.3"},
            "capabilities": {"optOutNotificationMethods": []},
        })
        _send(process, {"method": "initialized"})
        yield request
    except OSError as error:
        raise AccountReadError("Codex App Server connection failed") from error
    finally:
        try:
            process.stdin.close()
        except OSError:
            pass
        _terminate_process(process)
        replies.reader.join(timeout=1)


def fetch_account_snapshot(codex_bin: str, timeout: float = 12.0) -> AccountSnapshot:
    """Run one bounded stdio App Server session and return display-safe fields."""
    with _app_server(codex_bin, timeout) as request:
        account = request(2, "account/read", {"refreshToken": False})
        limits = request(3, "account/rateLimits/read", None)
        return parse_account_results(account, limits)


def fetch_thread_names(codex_bin: str, timeout: float = 12.0) -> Dict[str, str]:
    """Read official names with a bounded fallback only when names are absent."""
    with _app_server(codex_bin, timeout) as request:
        return parse_thread_names(request(2, "thread/list", {
            "cursor": None, "limit": 100, "sortKey": "updated_at", "sortDirection": "desc",
            "archived": False, "useStateDbOnly": True,
        }))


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
