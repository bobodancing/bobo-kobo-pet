"""Start the pet panel on a private IPv4 network or on loopback."""

import argparse
import errno
from http.client import HTTPConnection, HTTPException
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile

from kindle_codex_panel.kobo_questions import KoboQuestions
from kindle_codex_panel.antigravity import AntigravityQuestions
from kindle_codex_panel.boboview import QuoteError, Watchlist
from kindle_codex_panel.server import _generate_token, _trusted_reader_networks
from kindle_codex_panel.server import main as serve
from kindle_codex_panel.windows_settings import Credentials, DeskNote, LanguagePreference, atomic_write, settings_directory
from kindle_codex_panel.kobo_usage import UsageMonitor
from kindle_codex_panel.kobo_reconnect import KoboLan, pairing_key


PAIRING_FILE = Path(__file__).resolve().with_name("kobo-pairing-url.txt")

IPV4_ADDRESSES = (
    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
    "$ErrorActionPreference = 'Stop'; "
    "$trusted = @(Get-NetConnectionProfile | Where-Object NetworkCategory -in 'Private','DomainAuthenticated' | "
    "Select-Object -ExpandProperty InterfaceIndex); "
    "if (!$trusted.Count) { return }; "
    "$physical = @(Get-NetAdapter -Physical | Where-Object Status -eq 'Up' | Select-Object -ExpandProperty ifIndex); "
    "if (!$physical.Count) { return }; "
    "$eligible = @(Get-NetIPAddress -AddressFamily IPv4 -AddressState Preferred | "
    "Where-Object { $_.InterfaceIndex -in $physical -and $_.InterfaceIndex -in $trusted }); "
    "if ($eligible.Count -gt 1) { "
    "$route = @(Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | "
    "Sort-Object RouteMetric | Select-Object -ExpandProperty InterfaceIndex); "
    "$eligible = $eligible | Sort-Object @{Expression={ $rank=[array]::IndexOf($route,$_.InterfaceIndex); "
    "if ($rank -ge 0) {$rank} else {65535} }}, InterfaceIndex }; "
    "$eligible | Select-Object InterfaceAlias, IPAddress, PrefixLength | ConvertTo-Json -Compress"
)


def private_interface(value):
    if "/" not in value:
        raise ValueError("an IPv4 address and subnet prefix are required")
    interface = ipaddress.IPv4Interface(value)
    _trusted_reader_networks([str(interface.network)])
    return interface


def discover_interfaces():
    response = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", IPV4_ADDRESSES],
        capture_output=True, encoding="utf-8-sig", errors="replace", check=True, timeout=12,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if not response.stdout.strip():
        return []
    data = json.loads(response.stdout)
    rows = data if isinstance(data, list) else [data]
    candidates = {}
    for row in rows:
        try:
            interface = private_interface("%s/%s" % (row["IPAddress"], row["PrefixLength"]))
        except (TypeError, KeyError, ValueError):
            continue
        candidates[interface] = str(row.get("InterfaceAlias", interface.ip))
    return list(candidates.items())


def choose_interface(candidates):
    if len(candidates) == 1:
        return candidates[0][0]
    print("Choose the network used by the Kobo (usually Wi-Fi):", flush=True)
    for index, (interface, name) in enumerate(candidates, 1):
        print("  %d. %s  %s" % (index, name, interface))
    while True:
        choice = input("Network number: ").strip()
        if choice.isascii() and choice.isdecimal() and 1 <= int(choice) <= len(candidates):
            return candidates[int(choice) - 1][0]


def panel_token():
    location = Path(__file__).with_name("kobo-host-token.txt")
    try:
        token = location.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        token = _generate_token()
        try:
            with location.open("x", encoding="ascii") as destination:
                destination.write(token + "\n")
        except FileExistsError:
            token = location.read_text(encoding="ascii").strip()
    if len(token) != 4 or not token.isascii() or not token.isdecimal():
        raise ValueError("kobo-host-token.txt needs a four-digit code.")
    return token


def announce_lan(ip, port, token):
    url = "http://%s:%d/panel/%s/kobo/" % (ip, port, token)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="ascii", dir=PAIRING_FILE.parent,
                                delete=False) as file:
            temporary = Path(file.name)
            file.write(url + "\n")
        temporary.replace(PAIRING_FILE)
    except OSError:
        print("無法儲存區網網址。安裝時請手動貼上這行網址。", flush=True)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    print("Kobo browser（安裝與配對用）: " + url, flush=True)


def announce_preview(port, token):
    print("僅限筆電預覽（無法配對 Kobo）:", flush=True)
    print("http://127.0.0.1:%d/panel/%s/kobo/" % (port, token), flush=True)


def kobo_responding(host, port, token):
    connection = HTTPConnection(str(host), port, timeout=2)
    try:
        connection.request("GET", "/panel/%s/kobo/frame.pbm" % token)
        response = connection.getresponse()
        return (
            response.status == 200
            and response.getheader("Content-Type") == "image/x-portable-bitmap"
            and response.read(11) == b"P4\n632 840\n"
        )
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


def markets_responding(port):
    connection = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", "/boboview/watchlist")
        return connection.getresponse().status == 200
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


def start_panel(options, host, port, token, announce, kobo_lan=None):
    directory = settings_directory()
    config = directory / "watchlist.json"
    marker = directory / f"service-{port}.running"
    pid = str(os.getpid()).encode("ascii")
    credential_revision = None
    market_error = ""
    watchlist = None
    try:
        providers, credential_revision = Credentials().providers()
        watchlist = Watchlist(config, providers)
    except ImportError:
        market_error = "缺少用於 Kobo 繪圖的 Pillow 套件。"
    except QuoteError:
        market_error = "無法讀取 boboView 自選清單。"
    except (OSError, ValueError):
        market_error = "無法讀取本機行情設定或自選清單。"
    if market_error:
        credential_revision = None
        print("boboView 無法啟動。" + market_error, file=sys.stderr)

    def ready(actual_port, code):
        try:
            atomic_write(marker, pid)
        except OSError:
            pass
        announce(actual_port, code)
        if watchlist is not None:
            print(f"boboView 設定  http://127.0.0.1:{actual_port}/boboview/", flush=True)

    codex_questions = KoboQuestions()
    antigravity_questions = AntigravityQuestions()

    def awaiting_answer():
        pending = (codex_questions.pending_question(), antigravity_questions.pending_question())
        return max((question for question in pending if question is not None), default=None)

    try:
        return serve(options, on_ready=ready, waiting_project=awaiting_answer, usage=UsageMonitor.discover(), kobo_lan=kobo_lan,
                     desk_note=DeskNote(directory).read, language_preference=LanguagePreference(directory).read,
                     watchlist=watchlist, windows_status={
                         "mode": "local" if str(host) == "127.0.0.1" else "lan",
                         "address": str(host), "settings_revision": credential_revision,
                         "market_ready": watchlist is not None, "market_error": market_error,
                     })
    except OSError as error:
        if error.errno != errno.EADDRINUSE and getattr(error, "winerror", None) != 10048:
            raise
    finally:
        try:
            if marker.read_bytes() == pid:
                marker.unlink(missing_ok=True)
        except OSError:
            pass
    if host and kobo_responding(host, port, token):
        print(f"桌寵服務已在連接埠 {port} 運作。請保留原本的啟動視窗。", flush=True)
        announce(port, token)
        if markets_responding(port):
            print(f"boboView 設定  http://127.0.0.1:{port}/boboview/", flush=True)
        else:
            print("目前的服務沒有提供 boboView 設定頁。請使用新版啟動檔。", flush=True)
        return 0
    print(
        f"連接埠 {port} 已被占用，無法用目前的網路位址與配對碼連上桌寵服務。"
        "請關閉占用該連接埠的程式或舊的桌寵視窗，再重新啟動。",
        file=sys.stderr,
    )
    return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--local", action="store_true", help="preview on this PC only")
    mode.add_argument("--auto-network", action="store_true", help="follow the active private physical Windows network")
    mode.add_argument("--address", type=private_interface, metavar="IP/PREFIX",
                      help="use the specified Windows address and subnet prefix")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--token", help="keep the same four-digit panel URL code")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if args.token is not None and (
        len(args.token) != 4 or not args.token.isascii() or not args.token.isdecimal()
    ):
        parser.error("--token must contain four ASCII digits")
    try:
        token = args.token or (_generate_token() if args.local else panel_token())
    except (OSError, ValueError) as error:
        parser.error("Cannot store the pairing code: %s" % error)
    options = ["--port", str(args.port), "--token", token]
    if args.local:
        return start_panel(options, "127.0.0.1", args.port, token, announce_preview)

    interface = args.address
    if interface is None and not args.auto_network:
        try:
            candidates = discover_interfaces()
        except (OSError, ValueError, subprocess.SubprocessError):
            candidates = []
        if not candidates:
            parser.error(
                "No supported private IPv4 network found. Run ipconfig and retry with "
                "--address IP/PREFIX, or use --local for a preview on this PC."
            )
        try:
            interface = choose_interface(candidates)
        except (EOFError, KeyboardInterrupt):
            return 1
    def network_changed(address):
        if address:
            announce_lan(address, args.port, token)
        else:
            print("等待可用的 Windows 私人網路或網域網路。", flush=True)

    try:
        lan = KoboLan(pairing_key(settings_directory()), discover_interfaces, interface, on_change=network_changed)
    except (OSError, ValueError) as error:
        parser.error("Cannot load the Kobo reconnect pairing: %s" % error)

    options += ["--host", "0.0.0.0"]
    return start_panel(options, interface.ip if interface else None, args.port, token,
                       lambda *_: print("正在尋找可用的 Windows 私人網路或網域網路。", flush=True), lan)


if __name__ == "__main__":
    if len(sys.argv) == 1 and sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.SetProcessDPIAware()
        try:
            from kindle_codex_panel.windows_console import main as console
            raise SystemExit(console())
        except ImportError:
            ctypes.windll.user32.MessageBoxW(
                None, "無法開啟控制台。請確認 Python 已安裝 Tkinter。", "boboCoding 控制台", 0x10)
            raise SystemExit(1) from None
    raise SystemExit(main())
