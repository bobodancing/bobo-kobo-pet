"""Identities shared by the local Hook adapters and the Kobo display."""

from typing import Mapping, NamedTuple, Union


AGENT_NAMES = {
    "codex": "Codex",
    "antigravity": "Antigravity",
    "claude-code": "Claude Code",
    "gemini-cli": "Gemini CLI",
}

QUESTION_TOOL_NAMES = {
    "request_user_input", "request_user_input_async", "ask_question", "AskUserQuestion", "ask_user",
}
COMMAND_TOOLS = {"bash", "exec_command", "shell_command", "run_command"}
EDIT_TOOLS = {"apply_patch", "edit", "multiedit", "write", "edit_file", "write_file", "write_to_file",
              "replace_file_content", "multi_replace_file_content"}


def question_has_choices(arguments):
    if not isinstance(arguments, Mapping):
        return False
    questions = arguments.get("questions")
    candidates = questions if isinstance(questions, list) else [arguments]
    for question in candidates:
        options = question.get("options") if isinstance(question, Mapping) else None
        if isinstance(options, list) and sum(bool(item) for item in options if isinstance(item, (str, Mapping))) >= 2:
            return True
    return False


def approval_reason(tool_name, choices=False):
    if tool_name in QUESTION_TOOL_NAMES:
        return "choices" if choices else ""
    name = tool_name.lower().removeprefix("functions.")
    if name in COMMAND_TOOLS:
        return "command"
    if name in EDIT_TOOLS:
        return "edit"
    return ""


class PendingQuestion(NamedTuple):
    asked_at: float
    agent_source: str
    project: str
    reason: str = ""


WaitingProject = Union[str, PendingQuestion]
