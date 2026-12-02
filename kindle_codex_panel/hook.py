"""Normalize local assistant Hooks before forwarding allowlisted status data."""

import json
import os
import sys
from typing import Any, Dict, Mapping
from urllib import error, request

from . import antigravity
from .agents import AGENT_NAMES, QUESTION_TOOL_NAMES, question_has_choices
from .model import HOOK_EVENTS, completion_excerpt, completion_reply, sanitize_text


FORWARDED_FIELDS = (
    "hook_event_name",
    "session_id",
    "turn_id",
    "cwd",
    "source",
    "model",
    "permission_mode",
    "tool_name",
    "agent_id",
    "agent_type",
)


GEMINI_EVENTS = {
    "SessionStart": "SessionStart", "BeforeAgent": "UserPromptSubmit",
    "BeforeTool": "PreToolUse", "AfterTool": "PostToolUse", "AfterAgent": "Stop",
    "Notification": "PermissionRequest", "SessionEnd": "SessionEnd",
}
CLAUDE_EVENTS = {
    **{name: name for name in HOOK_EVENTS},
    "PostToolUseFailure": "PostToolUse",
    "StopFailure": "TurnFailed",
}


def _agent(payload, configured):
    if configured in AGENT_NAMES:
        return configured
    return "antigravity" if "hookEventName" in payload else "codex"


def _completion(event, message):
    excerpt, reply = completion_excerpt(message), completion_reply(message)
    if excerpt:
        event["completion_message"] = excerpt
    if reply:
        event["completion_reply"] = reply


def _antigravity_event(payload):
    name = payload.get("hookEventName")
    tool = payload.get("toolCall")
    tool_name = tool.get("name") if isinstance(tool, Mapping) else None
    events = {
        "SessionStart": "SessionStart", "PreToolUse": "PreToolUse",
        "PostToolUse": "PostToolUse", "PostInvocation": "PostToolUse",
        "PreInvocation": "UserPromptSubmit" if payload.get("invocationNum") in (0, None) else "PostToolUse",
        "Stop": "Stop", "SessionEnd": "SessionEnd",
    }
    event_name = events.get(name) if isinstance(name, str) else None
    if not event_name:
        return {}
    if name == "PreToolUse" and tool_name == "ask_question":
        event_name = "PermissionRequest"
    if name == "Stop":
        if payload.get("fullyIdle") is False:
            event_name = "PostToolUse"
        elif payload.get("terminationReason") == "USER_CANCELED":
            event_name = "SessionStart"
        elif payload.get("terminationReason") in ("ERROR", "MAX_TOKEN_BUDGET_EXCEEDED",
                                                   "MAX_INVOCATIONS", "MAX_FORCED_INVOCATIONS"):
            event_name = "TurnFailed"
    event = {"hook_event_name": event_name, "agent_source": "antigravity"}
    for key, value in (("session_id", payload.get("conversationId")), ("cwd", antigravity.workspace(payload)),
                       ("model", payload.get("modelName")), ("tool_name", tool_name)):
        if isinstance(value, str) and value:
            event[key] = value
    if event_name == "PermissionRequest" and question_has_choices(tool.get("args")):
        event["question_has_choices"] = True
    if event_name == "Stop":
        message = payload.get("lastAssistantMessage") or payload.get("last_assistant_message")
        turn = ""
        if not isinstance(message, str) or not message.strip():
            message, turn = antigravity.completion(payload.get("transcriptPath"))
        execution = payload.get("executionNum")
        if turn or type(execution) is int:
            event["turn_id"] = turn or f"exec-{execution}"
        _completion(event, message)
    if name in ("PreToolUse", "PostToolUse") and tool_name == "update_steps":
        args = tool.get("args")
        steps = args.get("steps") if isinstance(args, Mapping) else None
        states = {"in_progress": "active", "active": "active", "done": "done",
                  "skipped": "done", "failed": "failed"}
        if isinstance(steps, list):
            event["steps"] = [
                {"label": sanitize_text(row.get("title") or row.get("label"), 64),
                 "state": states.get(str(row.get("status") or row.get("state")), "pending")}
                for row in steps[:5] if isinstance(row, Mapping)
            ]
    return event


def filter_hook_payload(payload: Mapping[str, Any], *, agent=None) -> Dict[str, Any]:
    agent = _agent(payload, agent)
    if agent == "antigravity":
        return _antigravity_event(payload)
    name = payload.get("hook_event_name")
    if not isinstance(name, str):
        return {}
    event = {
        key: payload[key]
        for key in FORWARDED_FIELDS
        if key in payload and isinstance(payload[key], str)
    }
    if agent == "gemini-cli":
        name = GEMINI_EVENTS.get(name) if name != "Notification" or (
            payload.get("notification_type") == "ToolPermission") else None
    elif agent == "claude-code":
        name = CLAUDE_EVENTS.get(name)
    if not name:
        return {}
    if name == "PreToolUse" and (agent, event.get("tool_name")) in {
        ("claude-code", "AskUserQuestion"), ("gemini-cli", "ask_user"),
    }:
        name = "PermissionRequest"
    event["hook_event_name"] = name
    event["agent_source"] = agent
    if (name == "PermissionRequest" and event.get("tool_name") in QUESTION_TOOL_NAMES
            and question_has_choices(payload.get("tool_input"))):
        event["question_has_choices"] = True
    if name == "Stop":
        field = "prompt_response" if agent == "gemini-cli" else "last_assistant_message"
        _completion(event, payload.get(field))
    return event


def post_event(payload: Mapping[str, Any], endpoint: str, timeout: float, *, agent=None) -> bool:
    event = filter_hook_payload(payload, agent=agent)
    if not event:
        return False
    body = json.dumps(event, separators=(",", ":")).encode(
        "utf-8"
    )
    req = request.Request(
        endpoint,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        opener = request.build_opener(request.ProxyHandler({}))
        with opener.open(req, timeout=timeout) as response:
            return response.status == 202
    except (error.URLError, OSError, ValueError):
        return False


def main() -> int:
    payload = {}
    configured = os.environ.get("KCP_AGENT_SOURCE")
    try:
        loaded = json.load(sys.stdin)
        if isinstance(loaded, dict):
            payload = loaded
            port = int(os.environ.get("KCP_EVENTS_PORT", "8787"))
            if not 1 <= port <= 65535:
                raise ValueError("invalid events port")
            endpoint = "http://127.0.0.1:%d/internal/events" % port
            timeout = float(os.environ.get("KCP_HOOK_TIMEOUT", "0.25"))
            post_event(payload, endpoint, max(0.05, min(timeout, 1.0)), agent=configured)
    except (json.JSONDecodeError, OSError, TypeError, ValueError):
        pass

    agent = _agent(payload, configured)
    if agent == "antigravity":
        # Antigravity's "allow" delegates to the normal permission policy.
        sys.stdout.write('{"decision":"allow"}\n' if payload.get("hookEventName") in ("PreToolUse", "Stop") else "{}\n")
    elif agent == "gemini-cli":
        sys.stdout.write("{}\n")
    elif agent == "codex" and payload.get("hook_event_name") in ("Stop", "SubagentStop"):
        sys.stdout.write('{"continue":true}\n')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
