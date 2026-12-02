"""Identities shared by the local Hook adapters and the Kobo display."""

from typing import NamedTuple, Union


AGENT_NAMES = {
    "codex": "Codex",
    "antigravity": "Antigravity",
    "claude-code": "Claude Code",
    "gemini-cli": "Gemini CLI",
}


class PendingQuestion(NamedTuple):
    asked_at: float
    agent_source: str
    project: str


WaitingProject = Union[str, PendingQuestion]
