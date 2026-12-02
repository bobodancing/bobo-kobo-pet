"""Serve a browser-friendly pet catalog and a narrow view of upstream state."""

from datetime import timedelta, timezone
import hashlib
from html import escape
import json
from pathlib import Path
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from .agents import AGENT_NAMES, PendingQuestion, WaitingProject
from .i18n import EN, ZH, tr, web_translations
from .model import Snapshot


ROOT = Path(__file__).with_name("kobo")
BUILTIN = "striped-mouse"
HIDDEN_PETS = {"rice-mouse"}
ASSET_TYPES = {
    "": ("index.html", "text/html; charset=utf-8"),
    "pet.css": ("pet.css", "text/css; charset=utf-8"),
    "pet.js": ("pet.js", "text/javascript; charset=utf-8"),
}
PET_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
FRAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}\.png")
POSES = ("idle", "working", "waiting_approval", "done", "failed", "offline")
REPORT_TASK = hashlib.sha256(b"__panel__").hexdigest()[:4].upper()
TAIPEI = timezone(timedelta(hours=8))
HOOK_TITLES = {
    "Codex is working": "{name} 正在處理任務",
    "Approval required": "{name} 需要你確認",
    "Turn complete": "{name} 已結束這輪任務",
    "Turn failed": "{name} 執行遇到問題",
}
WAIT_REASONS = {
    "choices": "等你從選項中做選擇。",
    "command": "等你核准執行指令。",
    "edit": "等你核准變更檔案。",
}


def _json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode("utf-8")


def _frame_path(pack: Path, name: Any) -> Optional[Path]:
    if not isinstance(name, str) or not FRAME.fullmatch(name):
        return None
    path = pack / name
    return path if path.is_file() and not path.is_symlink() else None


def _read_pack(pack: Path) -> Optional[Dict[str, Any]]:
    manifest = pack / "pet.json"
    try:
        if pack.is_symlink() or manifest.is_symlink() or manifest.stat().st_size > 16_384:
            return None
        metadata = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None
    if not isinstance(metadata, dict):
        return None
    name, poses = metadata.get("name"), metadata.get("poses")
    if not isinstance(name, str) or not name.strip() or not isinstance(poses, dict):
        return None
    frames = {}
    for pose in POSES:
        names = poses.get(pose, poses.get("idle"))
        if not isinstance(names, list) or not 1 <= len(names) <= 6:
            return None
        if any(_frame_path(pack, entry) is None for entry in names):
            return None
        frames[pose] = ["pets/%s/%s" % (pack.name, entry) for entry in names]
    return {"id": pack.name, "name": name.strip()[:24], "poses": frames}


def pet_catalog(*, include_hidden: bool = False) -> List[Dict[str, Any]]:
    packs = []
    for pack in sorted((ROOT / "pets").iterdir()):
        if not PET_ID.fullmatch(pack.name) or (not include_hidden and pack.name in HIDDEN_PETS):
            continue
        entry = _read_pack(pack)
        if entry is not None:
            packs.append(entry)
    return sorted(packs, key=lambda item: (item["id"] != BUILTIN, item["id"]))


def kobo_asset(url_path: str, language=ZH) -> Optional[Tuple[bytes, str]]:
    if url_path == "strings.js":
        return web_translations(), "text/javascript; charset=utf-8"
    if url_path == "catalog.json":
        return _json(pet_catalog()), "application/json; charset=utf-8"
    if url_path in ASSET_TYPES:
        name, content_type = ASSET_TYPES[url_path]
        body = (ROOT / name).read_bytes()
        if name == "index.html":
            body = body.replace(b'data-language=""', b'data-language="' + language.encode("ascii") + b'"')
            if language == EN:
                html = body.decode("utf-8").replace('lang="zh-Hant"', 'lang="en"')
                html = re.sub(r'(data-i18n>|data-i18n-label aria-label=")([^<"]+)',
                              lambda match: match[1] + escape(tr(language, match[2])), html)
                body = html.encode("utf-8")
        return body, content_type
    parts = url_path.split("/")
    if (len(parts) != 3 or parts[0] != "pets" or
            not PET_ID.fullmatch(parts[1]) or parts[1] in HIDDEN_PETS):
        return None
    pack = ROOT / "pets" / parts[1]
    if pack.is_symlink():
        return None
    path = _frame_path(pack, parts[2])
    try:
        return (path.read_bytes(), "image/png") if path else None
    except OSError:
        return None


def kobo_status(snapshot: Snapshot, focus: Callable[[str], Snapshot],
                waiting_project: Optional[WaitingProject] = None, *, inline_reply: bool = False,
                desk_note: Optional[Callable[[], str]] = None, note_toggle: bool = False,
                language=ZH, usage=None) -> bytes:
    fresh_wait = [task for task in snapshot.sessions
                  if task.status == "waiting_approval" and task.freshness == "fresh"]
    hook_wait = max(fresh_wait, key=lambda task: task.updated_at, default=None)
    question = waiting_project if isinstance(waiting_project, PendingQuestion) else None
    if isinstance(waiting_project, str):
        question = PendingQuestion(float("inf"), "codex", waiting_project)
    if question and (hook_wait is None or hook_wait.agent_source == question.agent_source or
                     question.asked_at >= hook_wait.updated_at.timestamp()):
        name = AGENT_NAMES[question.agent_source]
        message = tr(language, "請回到電腦上的 {name} 回覆。", name=name)
        reason = WAIT_REASONS.get(question.reason)
        if reason:
            message = tr(language, reason) + "\n" + message
        return _json({
            "language": language,
            "status": "waiting_approval",
            "stale": False,
            "project": question.project,
            "agent_source": question.agent_source,
            "title": tr(language, "{name} 有問題等你回答", name=name),
            "message": message,
            "reply_preview": "",
            "steps": [],
            "updated": "",
            "completion": "",
        })
    report = next((task for task in snapshot.sessions if task.task == REPORT_TASK), None)
    active = hook_wait or next(
        (
            task for task in snapshot.sessions
            if task.status in {"working", "waiting_approval"} and task.freshness == "fresh"
        ),
        None,
    )
    if report and (
        active is None
        or (report.status in {"working", "waiting_approval"} and report.freshness == "fresh")
        or (report.status in {"done", "failed"} and report.updated_at >= active.updated_at)
    ):
        active = report
    task = active or (snapshot.sessions[0] if snapshot.sessions else None)
    relevant = [item for item in snapshot.sessions if item.agent_source and
                item.freshness == "fresh" and item.status in {"working", "done", "failed"}]
    if hook_wait is None and task is not report and len({item.agent_source for item in relevant}) > 1:
        task = max(relevant, key=lambda item: (item.turn_ended_at or item.updated_at, item.task))
    if report and task is report and report.status in {"idle", "done", "failed", "offline"}:
        task = max(
            (
                item for item in snapshot.sessions
                if item.status == "done" and item.completion_message
                and (item.turn_ended_at or item.updated_at) > report.updated_at
            ),
            key=lambda item: item.turn_ended_at or item.updated_at,
            default=report,
        )
    detail = focus(task.task) if task else snapshot
    if task:
        # Use the second snapshot's task data in case an event landed mid-read.
        task = next((item for item in detail.sessions if item.task == detail.focus_task), None)
        if task is None and detail.sessions:
            task = detail.sessions[0]
    status = detail.status
    completion = ""
    if task and status == "done":
        closed = task.turn_ended_at or task.updated_at
        completion = "%s-%s" % (task.task, closed.isoformat())
    title = detail.title if task and status != "idle" else ""
    agent = task.agent_source if task and status != "idle" else ""
    message = detail.tests if task and detail.tests != "not_run" else ""
    if task and task.task != REPORT_TASK:
        name = AGENT_NAMES.get(agent, "Codex")
        if title == "Approval required" and (agent, task.tool_name) in {
                ("antigravity", "ask_question"), ("claude-code", "AskUserQuestion"),
                ("gemini-cli", "ask_user")}:
            title = tr(language, "{name} 有問題等你回答", name=name)
        elif title in HOOK_TITLES:
            title = tr(language, HOOK_TITLES[title], name=name)
        if status == task.status == "waiting_approval" and task.freshness == "fresh":
            reason = WAIT_REASONS.get(task.wait_reason)
            if reason:
                message = tr(language, reason)
    result = {
        "language": language,
        "status": status,
        "stale": detail.freshness != "fresh",
        "project": detail.project if task and status != "idle" else "",
        "agent_source": agent,
        "title": title,
        "message": message,
        "reply_preview": task.completion_message if task and status == "done" else "",
        "steps": [{"label": step.label, "state": step.state} for step in detail.steps],
        "updated": task.updated_at.astimezone(TAIPEI).strftime("%m/%d %H:%M")
        if task and status != "idle" else "",
        "completion": completion,
    }
    if inline_reply and task and status == "done" and task.completion_reply:
        result["reply_full"] = task.completion_reply
    if (usage is not None and status == "working" and task and task.task == detail.focus_task
            and task.status == status and task.freshness == "fresh"):
        windows = usage(task.agent_source, task.model)
        if windows and any(value is not None for value in windows):
            result["usage"] = windows
    if desk_note is not None and (status == "idle" or (completion and note_toggle)):
        try:
            note = desk_note()
        except (ImportError, OSError, ValueError):
            note = ""
        if note:
            result["desk_note"] = note
    return _json(result)
