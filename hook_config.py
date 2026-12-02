"""Configure assistant lifecycle Hooks and test the Kobo connection."""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import sys
from tempfile import NamedTemporaryFile
from time import sleep
from uuid import uuid4

from kindle_codex_panel.agents import AGENT_NAMES
from kindle_codex_panel.hook import CLAUDE_EVENTS, GEMINI_EVENTS, post_event
from kindle_codex_panel.model import HOOK_EVENTS


DESCRIPTION = "Kobo Desk Pet lifecycle forwarding"
ANTIGRAVITY_ENTRY = "kobo-desk-pet"
ANTIGRAVITY_FLAT = ("SessionStart", "PreInvocation", "PostInvocation", "Stop")
HOOKS_BY_AGENT = {
    "codex": tuple(sorted(HOOK_EVENTS)),
    "antigravity": (*ANTIGRAVITY_FLAT, "PreToolUse", "PostToolUse"),
    "claude-code": tuple(sorted(CLAUDE_EVENTS)),
    "gemini-cli": tuple(GEMINI_EVENTS),
}
HOOK_READY = {
    "codex": "請在 Codex 的 Hooks 設定審閱並信任。",
    "antigravity": "請在 Antigravity 的 Hooks 設定確認已啟用。",
    "claude-code": "請重新啟動 Claude Code，並於 /hooks 確認設定。",
    "gemini-cli": "請重新啟動 Gemini CLI，並於 /hooks 確認設定。",
}


def _handler(port, agent, *, root=None):
    location = root if root is not None else Path(__file__).resolve().parent
    script = location / "hook.py"
    settings = {}
    if sys.platform == "win32":
        batch_path = str(script.with_name("forward-hook-windows.cmd"))
        if re.search(r'[\s%&^!|<>()"]', batch_path):
            raise ValueError("請把桌上寵物放在無空白及特殊符號的路徑，例如 C:\\kobo-desk-pet。")
        if agent == "claude-code":
            escaped = batch_path.replace("'", "''")
            command = f"& '{escaped}' {port} {agent}"
            settings["shell"] = "powershell"
        else:
            command = f"cmd.exe /d /c {batch_path} {port}"
            if agent != "codex":
                command += " " + agent
    else:
        source = "" if agent == "codex" else f"KCP_AGENT_SOURCE={agent} "
        command = f"env KCP_EVENTS_PORT={port} {source}{shlex.quote(sys.executable)} {shlex.quote(str(script))}"
    timeout = 3000 if agent == "gemini-cli" else 3 if sys.platform == "win32" else 1
    return {"type": "command", "command": command, "timeout": timeout, **settings}


def make_config(port, agent="codex"):
    handler = _handler(port, agent)
    if agent == "antigravity":
        entry = {
            event: [handler] if event in ANTIGRAVITY_FLAT else [{"matcher": "*", "hooks": [handler]}]
            for event in HOOKS_BY_AGENT[agent]
        }
        return {ANTIGRAVITY_ENTRY: {"enabled": True, **entry}}
    return {
        **({"description": DESCRIPTION} if agent == "codex" else {}),
        "hooks": {event: [{"hooks": [handler]}] for event in HOOKS_BY_AGENT[agent]},
    }


def global_hooks_path(agent="codex"):
    home = Path.home()
    config = {
        "codex": ("CODEX_HOME", home / ".codex", "hooks.json"),
        "antigravity": ("ANTIGRAVITY_CONFIG_DIR", home / ".gemini" / "config", "hooks.json"),
        "claude-code": ("CLAUDE_CONFIG_DIR", home / ".claude", "settings.json"),
        "gemini-cli": ("GEMINI_CLI_HOME", home, ".gemini/settings.json"),
    }
    variable, default, filename = config[agent]
    return Path(os.environ.get(variable) or default).expanduser() / filename


def managed_hook_port(handler, agent="codex"):
    if not isinstance(handler, dict) or not isinstance(handler.get("command"), str):
        return None
    marker = "__BOBO_PORT__"
    templates = [_handler(marker, agent)]
    if agent == "antigravity" and sys.platform == "win32":
        legacy_root = Path(__file__).resolve().parents[1] / "antigratity-kobo-desk-pet"
        templates.append(_handler(marker, "codex", root=legacy_root))
    for expected in templates:
        if {"type": "command", **handler, "command": expected["command"]} != expected:
            continue
        pattern = re.escape(expected["command"]).replace(marker, r"([0-9]{1,5})", 1)
        match = re.fullmatch(pattern, handler["command"])
        if match:
            return int(match[1])
    return None


def _scope(document, agent, *, create=False):
    if not isinstance(document, dict):
        raise ValueError("全域 Hooks 檔案格式無法讀取。")
    key = ANTIGRAVITY_ENTRY if agent == "antigravity" else "hooks"
    events = document.setdefault(key, {}) if create else document.get(key, {})
    if not isinstance(events, dict):
        raise ValueError("全域 Hooks 事件格式無法讀取。")
    return events


def _flat(agent, event):
    return agent == "antigravity" and event in ANTIGRAVITY_FLAT


def _wildcard_group(group):
    return (isinstance(group, dict) and group.get("matcher", "") in ("", "*")
            and isinstance(group.get("hooks"), list))


def _handlers(groups, flat):
    if flat:
        return list(groups)
    return [item for group in groups if _wildcard_group(group) for item in group["hooks"]]


def inspect_hooks(file, port, agent="codex"):
    try:
        hooks = _scope(json.loads(file.read_text(encoding="utf-8-sig")), agent)
    except FileNotFoundError:
        return 0, set()
    except ValueError:
        raise ValueError("全域 Hooks 檔案格式無法讀取。") from None
    enabled = agent != "antigravity" or hooks.get("enabled", True) is True
    desired = _handler(port, agent)
    matched = 0
    ports = set()
    for event in HOOKS_BY_AGENT[agent]:
        groups = hooks.get(event, [])
        if not isinstance(groups, list):
            raise ValueError("全域 Hooks 事件格式無法讀取。")
        handlers = _handlers(groups, _flat(agent, event))
        ports.update({managed_hook_port(handler, agent) for handler in handlers} - {None})
        matched += enabled and desired in handlers
    return matched, ports


def _repair(groups, desired, flat, agent):
    def keep(handler):
        return handler == desired or managed_hook_port(handler, agent) is None

    if flat:
        return [handler for handler in groups if keep(handler)]
    kept = []
    for group in groups:
        if _wildcard_group(group):
            handlers = [handler for handler in group["hooks"] if keep(handler)]
            if handlers != group["hooks"]:
                if not handlers and set(group) <= {"matcher", "hooks"}:
                    continue
                group = {**group, "hooks": handlers}
        kept.append(group)
    return kept


def save_hooks(file, config, *, repair=False, agent="codex"):
    file = file.resolve()
    try:
        previous = file.read_bytes()
        existing = json.loads(previous.decode("utf-8-sig"))
    except FileNotFoundError:
        previous = None
        existing = {"description": DESCRIPTION} if agent == "codex" else {}
    target_events = _scope(existing, agent, create=True)
    desired_events = _scope(config, agent)
    changed = previous is None
    if agent == "antigravity" and target_events.get("enabled") is not True:
        target_events["enabled"] = True
        changed = True
    for event in HOOKS_BY_AGENT[agent]:
        groups = desired_events[event]
        target = target_events.setdefault(event, [])
        if not isinstance(target, list):
            raise ValueError("%s 中的 %s 格式無法合併。" % (file, event))
        flat = _flat(agent, event)
        desired = _handlers(groups, flat)[0]
        if repair:
            kept = _repair(target, desired, flat, agent)
            if kept != target:
                target[:] = kept
                changed = True
        if desired not in _handlers(target, flat):
            target.extend(groups)
            changed = True
    if not changed:
        return file, False
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=file.parent,
                                delete=False) as destination:
            temporary = Path(destination.name)
            json.dump(existing, destination, indent=2, ensure_ascii=False)
            destination.write("\n")
        try:
            current = file.read_bytes()
        except FileNotFoundError:
            current = None
        if current != previous:
            raise ValueError("%s 在安裝期間被變更，請重新執行安裝。" % file)
        temporary.replace(file)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return file, True


def save_config(project, config):
    if not project.is_dir():
        raise ValueError("找不到專案資料夾。請貼上 Codex 開啟的資料夾路徑。")
    return save_hooks(project / ".codex" / "hooks.json", config)


def test_animation(port, report=None, agent="codex"):
    endpoint = "http://127.0.0.1:%d/internal/events" % port
    payload = {"session_id": "kobo-test-" + uuid4().hex, "cwd": "Kobo 動畫測試"}

    def deliver(event_name):
        if agent == "antigravity":
            name = "PreInvocation" if event_name == "UserPromptSubmit" else event_name
            raw = {"hookEventName": name, "conversationId": payload["session_id"], "cwd": payload["cwd"],
                   "fullyIdle": True, "lastAssistantMessage": "Kobo 動畫測試完成。"}
        else:
            names = {"UserPromptSubmit": "BeforeAgent", "Stop": "AfterAgent"}
            name = names.get(event_name, event_name) if agent == "gemini-cli" else event_name
            raw = dict(payload, hook_event_name=name, last_assistant_message="Kobo 動畫測試完成。",
                       prompt_response="Kobo 動畫測試完成。")
        return post_event(raw, endpoint, 2, agent=agent)

    def send(event_name):
        if not deliver(event_name):
            raise ValueError("Windows 寵物服務沒有接到測試事件。請先開 start-windows.cmd，並確認連接埠。")

    if report is None:
        report = lambda message: print(message, flush=True)
    send("UserPromptSubmit")
    try:
        report("Windows 已接受測試「工作中」事件。")
        sleep(12)
        send("Stop")
        report("Windows 已接受測試「已完成」事件。")
        sleep(8)
    finally:
        deliver("SessionEnd")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--wizard", action="store_true", help="guide setup or animation test")
    modes.add_argument("--install-global", action="store_true", help="merge into user Hook settings")
    modes.add_argument("--install", type=Path, metavar="PROJECT", help="merge into a Codex project's hooks.json")
    modes.add_argument("--test", action="store_true", help="send sample lifecycle events")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--agent", choices=AGENT_NAMES, default="codex")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port 超出範圍")
    try:
        project = args.install
        testing = args.test
        install_global = args.install_global
        if args.wizard:
            choice = input(f"輸入 1 安裝 {AGENT_NAMES[args.agent]} 全域 Hook，輸入 2 測試 Kobo 連線：").strip()
            if choice == "1":
                install_global = True
            elif choice == "2":
                testing = True
            else:
                raise ValueError("請輸入 1 或 2。")
        if testing:
            test_animation(args.port, agent=args.agent)
        elif install_global:
            path, changed = save_hooks(global_hooks_path(args.agent), make_config(args.port, args.agent),
                                       repair=True, agent=args.agent)
            print(("已寫入 " if changed else "已設定 ") + str(path))
            print(HOOK_READY[args.agent])
        elif project is not None:
            if args.agent != "codex":
                raise ValueError("其他工具請使用 --install-global。")
            path, changed = save_config(project, make_config(args.port))
            print(("已寫入 " if changed else "已設定 ") + str(path))
            print("請重新開啟同一個本機 Codex 專案，在 /hooks 審閱並信任桌寵 Hook，然後送出新任務。")
        else:
            print(json.dumps(make_config(args.port, args.agent), indent=2))
    except (OSError, ValueError, EOFError) as error:
        parser.exit(1, "%s\n" % error)


if __name__ == "__main__":
    main()
