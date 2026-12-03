"""Inspect and control the Windows panel without touching unrelated processes."""

from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
from threading import RLock
from time import monotonic, sleep
from urllib.parse import urlsplit


STATUS_PATH = "/internal/windows-status"
ROOT = Path(__file__).resolve().parent.parent


def _request(port, path):
    connection = HTTPConnection("127.0.0.1", port, timeout=0.7)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, response.getheader("Server", ""), response.read(12288)
    finally:
        connection.close()


def probe(port):
    try:
        status, header, body = _request(port, STATUS_PATH)
        if status == 200 and header.startswith("KindleCodexPanel/"):
            data = json.loads(body)
            if isinstance(data, dict) and data.get("application") == "boboCoding":
                if not re.fullmatch(r"/panel/[0-9]{4}/kobo/", data.get("preview_path", "")):
                    return {"kind": "occupied", "port": port}
                return {**data, "kind": "panel", "port": port}
        elif status == 404 and header.startswith("KindleCodexPanel/"):
            status, header, body = _request(port, "/healthz")
            if status == 200 and json.loads(body).get("ok") is True:
                return {"kind": "panel", "port": port, "legacy": True}
        return {"kind": "occupied", "port": port}
    except (TypeError, ValueError, AttributeError, OSError, HTTPException):
        with socket.socket() as listener:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                listener.bind(("0.0.0.0", port))
            except OSError:
                return {"kind": "occupied", "port": port}
        return {"kind": "stopped", "port": port}


class Service:
    def __init__(self, directory, *, executable=None, extra_env=None, legacy_pairing=None):
        self.directory = directory
        self.executable = executable or Path(sys.executable).with_name("python.exe")
        self.env = extra_env
        self.legacy_pairing = legacy_pairing
        self.lock = RLock()
        self.process = None
        self.port = None
        self.failure = ""
        self.closed = False

    def status(self, port):
        with self.lock:
            if self.process is not None:
                code = self.process.poll()
                if code is None:
                    state = probe(self.port)
                    if state.get("pid") == self.process.pid:
                        return {**state, "owned": True}
                    return {"kind": "starting", "port": self.port, "owned": True}
                self.failure = f"服務程序已結束（代碼 {code}）。請重試或檢查連接埠。"
                self.process = None

            state = probe(port)
            if state["kind"] == "panel":
                return state
            for marker in self.directory.glob("service-*.running"):
                try:
                    other = int(marker.stem.removeprefix("service-"))
                    expected = int(marker.read_bytes())
                    if not 1 <= other <= 65535 or other == port:
                        continue
                except (OSError, ValueError):
                    continue
                existing = probe(other)
                if existing.get("pid") == expected:
                    return existing
            if self.legacy_pairing is not None:
                try:
                    previous = urlsplit(self.legacy_pairing.read_text(encoding="ascii").strip()).port
                except (OSError, ValueError):
                    previous = None
                if previous and previous != port:
                    existing = probe(previous)
                    if existing.get("legacy"):
                        return existing
            return {**state, "failure": self.failure}

    def start(self, settings, interface):
        with self.lock:
            if self.closed:
                raise ValueError("控制台正在關閉。")
            state = self.status(settings.port)
            if state["kind"] == "panel":
                raise ValueError(f"連接埠 {state['port']} 已有 boboCoding 服務。請先從原入口停止。")
            if state["kind"] == "occupied":
                raise ValueError(f"連接埠 {settings.port} 已由其他程式占用。請選擇另一個連接埠。")
            if self.process is not None:
                raise ValueError("服務正在啟動。")
            args = [str(self.executable), "-X", "utf8", str(ROOT / "start_windows.py"), "--port", str(settings.port)]
            if settings.mode == "local":
                args.append("--local")
            elif not settings.interface:
                args.append("--auto-network")
            elif interface:
                args.extend(("--address", str(interface)))
            else:
                raise ValueError("原先的私人網路介面無法使用，請重新選擇。")
            self.port = settings.port
            self.failure = ""
            self.process = subprocess.Popen(args, cwd=ROOT, stdin=subprocess.DEVNULL,
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                            env=self.env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            deadline = monotonic() + 9
            while monotonic() < deadline and self.process.poll() is None:
                current = probe(self.port)
                if current.get("pid") == self.process.pid:
                    return {**current, "owned": True}
                sleep(0.12)
            self.stop()
            state = probe(settings.port)
            if state["kind"] in {"panel", "occupied"}:
                raise ValueError(f"啟動時發現連接埠 {settings.port} 已有其他服務。")
            raise ValueError("Windows 服務未能啟動。請確認 Python、網路介面及本機配對碼設定。")

    def stop(self):
        with self.lock:
            if self.process is not None:
                if self.process.poll() is None:
                    if os.name == "nt":
                        # The quota readers are children of this owned service, not of the console.
                        try:
                            subprocess.run(
                                ["taskkill.exe", "/PID", str(self.process.pid), "/T", "/F"],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=4,
                            )
                        except (OSError, subprocess.TimeoutExpired):
                            pass
                    if self.process.poll() is None:
                        self.process.terminate()
                    self.process.wait(timeout=5)
                marker = self.directory / f"service-{self.port}.running"
                try:
                    if marker.read_bytes() == str(self.process.pid).encode("ascii"):
                        marker.unlink(missing_ok=True)
                except OSError:
                    pass
                self.process = None
            self.failure = ""

    def restart(self, settings, interface):
        with self.lock:
            if self.port != settings.port and probe(settings.port)["kind"] != "stopped":
                raise ValueError(f"連接埠 {settings.port} 已被占用，原本的服務繼續執行。")
            self.stop()
            return self.start(settings, interface)

    def close(self):
        with self.lock:
            self.stop()
            self.closed = True
