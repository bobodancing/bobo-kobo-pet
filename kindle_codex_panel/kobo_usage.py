"""Read and cache only the quota percentages the Kobo desk can display."""

from functools import partial
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from threading import Event, Lock, Thread
from time import monotonic

from .account import AccountReadError, fetch_account_snapshot


POLL_SECONDS = 90
MIN_GAP = 8
MAX_AGE = 240
TURN_EVENTS = {"SessionStart", "UserPromptSubmit", "Stop", "TurnFailed", "SessionEnd"}
WINDOWS = ("5h", "weekly")


def _model_group(model):
    words = set(re.findall(r"[a-z]+", model.lower()))
    gemini = "gemini" in words
    third_party = bool(words & {"claude", "gpt"})
    if gemini != third_party:
        return "gemini" if gemini else "claude-gpt"
    return None


def codex_windows(account):
    if account.freshness != "fresh":
        raise AccountReadError("Codex quota unavailable")
    windows = {window.window_minutes: window.remaining_percent
               for window in (account.primary, account.secondary) if window is not None}
    return {"codex": (windows.get(300), windows.get(7 * 24 * 60))}


def antigravity_windows(result):
    try:
        groups = result["command"]["data"]["groups"]
    except (KeyError, TypeError) as error:
        raise ValueError("Antigravity quota response unavailable") from error
    if not isinstance(groups, list):
        raise ValueError("Antigravity quota groups invalid")
    values = {}
    ambiguous = set()
    for group in groups:
        if not isinstance(group, dict):
            continue
        name = group.get("name") or group.get("display_name") or group.get("displayName")
        key = _model_group(name) if isinstance(name, str) else None
        buckets = group.get("buckets")
        if key is None or not isinstance(buckets, list):
            continue
        if key in values:
            ambiguous.add(key)
        periods = {}
        for bucket in buckets:
            if not isinstance(bucket, dict):
                continue
            window = bucket.get("window")
            if window not in WINDOWS or bucket.get("disabled") is True:
                continue
            fraction = bucket.get("remaining_fraction", bucket.get("remainingFraction"))
            if type(fraction) in (int, float) and 0 <= fraction <= 1:
                percent = round(fraction * 100)
                periods[window] = min(periods.get(window, percent), percent)
        values[key] = tuple(periods.get(window) for window in WINDOWS)
    return {key: windows for key, windows in values.items() if key not in ambiguous}


def _agy_result(executable, *args):
    return subprocess.run([executable, *args, "--output-format", "json"],
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=12,
                          encoding="utf-8", errors="replace",
                          creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)


def fetch_antigravity(executable):
    result = _agy_result(executable, "usage")
    # CLI releases that expose the quota panel only as a slash command.
    if result.returncode and any(text in (result.stderr + result.stdout).lower()
                                 for text in ("unknown command", "invalid command", "unexpected argument",
                                              "unrecognized command")):
        result = _agy_result(executable, "--print", "/usage")
    if result.returncode:
        raise ValueError("Antigravity quota request failed")
    return antigravity_windows(json.loads(result.stdout))


def _find_executable(name):
    executable = shutil.which(name + ".exe" if os.name == "nt" else name)
    if executable:
        return str(Path(executable).resolve())
    if os.name != "nt":
        return None
    local = os.environ.get("LOCALAPPDATA")
    if name == "agy":
        path = Path(local) / "agy" / "bin" / "agy.exe" if local else None
        return str(path) if path and path.is_file() else None
    candidates = list((Path(local) / "OpenAI" / "Codex" / "bin").glob("*/codex.exe")) if local else []
    roaming = os.environ.get("APPDATA")
    if roaming:
        npm = Path(roaming) / "npm" / "node_modules" / "@openai" / "codex"
        candidates.extend(npm.glob("node_modules/@openai/codex-win32-*/vendor/*/codex/codex.exe"))
    return str(sorted(candidates)[-1]) if candidates else None


class _UsagePoller:
    def __init__(self, fetch):
        self.fetch = fetch
        self.wake = Event()
        self.stopping = Event()
        self.lock = Lock()
        self.snapshot = None
        self.thread = Thread(target=self._run, name="kobo-usage", daemon=True)

    def _run(self):
        last = monotonic() - POLL_SECONDS
        while not self.stopping.is_set():
            self.wake.wait(max(0, last + POLL_SECONDS - monotonic()))
            if self.stopping.wait(max(0, last + MIN_GAP - monotonic())):
                break
            self.wake.clear()
            last = monotonic()
            try:
                values = self.fetch()
            except (AccountReadError, OSError, ValueError, subprocess.SubprocessError):
                continue
            with self.lock:
                self.snapshot = (monotonic(), values)

    def read(self, group):
        with self.lock:
            if self.snapshot:
                at, values = self.snapshot
                if monotonic() - at < MAX_AGE:
                    return values.get(group)
        return None


class UsageMonitor:
    def __init__(self, sources):
        self.pollers = {agent: _UsagePoller(fetch) for agent, fetch in sources.items()}

    @classmethod
    def discover(cls):
        sources = {}
        codex, agy = _find_executable("codex"), _find_executable("agy")
        if codex:
            sources["codex"] = lambda: codex_windows(fetch_account_snapshot(codex))
        if agy:
            sources["antigravity"] = partial(fetch_antigravity, agy)
        return cls(sources)

    def start(self):
        for poller in self.pollers.values():
            poller.thread.start()

    def stop(self):
        for poller in self.pollers.values():
            poller.stopping.set()
            poller.wake.set()
        for poller in self.pollers.values():
            poller.thread.join(timeout=1)

    def event(self, event):
        if event.get("hook_event_name") in TURN_EVENTS:
            poller = self.pollers.get(event.get("agent_source", "codex"))
            if poller:
                poller.wake.set()

    def read(self, agent, model):
        poller = self.pollers.get(agent)
        if poller:
            return poller.read("codex" if agent == "codex" else _model_group(model))
        return None
