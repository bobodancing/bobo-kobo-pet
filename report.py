"""Publish an explicit backtest checkpoint to Kindle Codex Panel."""

import argparse
from http.client import HTTPConnection
import json


def step(value):
    state, separator, label = value.partition(":")
    if not separator or not label.strip() or state not in {"pending", "active", "done", "failed"}:
        raise argparse.ArgumentTypeError("格式為 pending|active|done|failed:步驟名稱")
    return {"state": state, "label": label}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("status", choices=("idle", "working", "waiting_approval", "done", "failed"))
    parser.add_argument("--project", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--message", default="")
    parser.add_argument("--step", action="append", type=step)
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port 超出範圍")
    if args.step and len(args.step) > 5:
        parser.error("最多五個步驟")
    event = {
        "hook_event_name": "PanelUpdate",
        "status": args.status,
        "project": args.project,
        "title": args.title,
        "tests": args.message or "not_run",
        "steps": args.step or [],
    }
    connection = HTTPConnection("127.0.0.1", port=args.port, timeout=2)
    try:
        connection.request(
            "POST", "/internal/events", json.dumps(event).encode("utf-8"),
            {"Content-Type": "application/json"},
        )
        response = connection.getresponse()
        if response.status != 202:
            parser.exit(1, "回報未送出，HTTP %d\n" % response.status)
    except OSError:
        parser.exit(1, "連不上桌上寵物服務。請確認 Mac 已啟動服務及連接埠正確。\n")
    finally:
        connection.close()
    print("已送出回報。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
