"""Install the pet and its NickelMenu entries on a connected Kobo Libra H2O."""

import argparse
import ipaddress
import json
from pathlib import Path
import re
from shutil import copyfile
import string
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener

from kindle_codex_panel.server import RFC1918_NETWORKS
from kindle_codex_panel.boboview import DETAIL_ASSETS, MARKET_ASSETS, MARKET_FRAME_ASSETS
from kindle_codex_panel.i18n import localized_asset, web_translations
from kindle_codex_panel.kobo_bobo_motion import BOBO_MOTION_ASSETS
from kindle_codex_panel.kobo_room_motion import ROOM_MOTION_ASSETS
from kindle_codex_panel.kobo_reconnect import pairing_key
from kindle_codex_panel.windows_settings import atomic_write, settings_directory
from kindle_codex_panel.kobo_fullscreen import (
    BOBO_ROOM_ASSETS, DEMO, DESK_TEXT_ASSETS, IDLE_VARIANTS, RECONNECT_ASSETS, ROOM_UI_ASSET, TOOLBAR_ASSET,
)
from kindle_codex_panel.kobo_ui import ASSET_TYPES, BUILTIN, ROOT as WEB_SOURCE, pet_catalog
from start_windows import PAIRING_FILE


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "kobo-native"
NICKELMENU = "https://pgaskin.net/NickelMenu/"


def firmware(drive):
    fields = (drive / ".kobo" / "version").read_text(encoding="utf-8-sig").strip().split(",")
    if len(fields) < 3 or not (
        fields[0].upper().startswith("N873") or fields[-1].strip().endswith("000384")
    ):
        raise ValueError("此磁碟的版本檔未辨識出 Kobo Libra H2O（N873）。")
    match = re.fullmatch(r"4\.(\d+)\.(\d+)", fields[2].strip())
    if not match or int(match.group(1)) < 6:
        raise ValueError("這份安裝包適用於 NickelMenu 相容的 4.x 韌體（4.6 以上）。")
    return fields[2].strip()


def choose_drive():
    drives = [
        Path(letter + ":\\") for letter in string.ascii_uppercase
        if (Path(letter + ":\\") / ".kobo" / "version").is_file()
    ]
    if len(drives) == 1:
        return drives[0]
    if not drives:
        raise ValueError("找不到 Kobo。請用 USB 接上筆電，並在 Kobo 上點選「連接」。")
    raise ValueError("找到多台 Kobo。請只連接你要安裝的 Libra H2O。")


def host_line(url):
    parsed = urlsplit(url.strip())
    match = re.fullmatch(r"/panel/([0-9]{4})/kobo/?", parsed.path)
    if (
        parsed.scheme != "http" or not match or parsed.username or parsed.password
        or parsed.query or parsed.fragment
    ):
        raise ValueError("請貼上啟動視窗的 Kobo browser 網址，例如 http://192.168.1.34:8787/panel/1234/kobo/")
    if parsed.hostname == "localhost":
        raise ValueError("這是筆電的本機預覽網址。請雙擊 start-windows.cmd，再貼上 Kobo browser 那一行。")
    try:
        address = ipaddress.IPv4Address(parsed.hostname)
        port = parsed.port
    except ValueError:
        raise ValueError("配對網址必須是筆電的區網 IPv4。") from None
    if address.is_loopback:
        raise ValueError("127.0.0.1 只能在筆電上開。請雙擊 start-windows.cmd，再貼上 Kobo browser 那一行。")
    if port is None:
        port = 80
    if port < 1 or not any(address in network for network in RFC1918_NETWORKS):
        raise ValueError("配對網址必須是筆電的區網 IPv4。")
    return "%s %d %s\n" % (address, port, match.group(1))


def browser_url(pairing):
    host, port, token = pairing.split()
    return "http://%s:%s/panel/%s/kobo/" % (host, port, token)


def detected_url():
    try:
        url = browser_url(host_line(PAIRING_FILE.read_text(encoding="ascii")))
        opener = build_opener(ProxyHandler({}))
        with opener.open(url + "status.json", timeout=2) as reply:
            status = json.loads(reply.read(32768))
        if isinstance(status, dict) and "status" in status and "completion" in status:
            return url
    except (OSError, ValueError):
        pass
    return None


def saved_url(app):
    try:
        url = browser_url((app / "host.conf").read_text(encoding="ascii"))
        return browser_url(host_line(url))
    except (OSError, ValueError):
        return None


def ask_for_url():
    default = detected_url()
    if default:
        print("已找到這台筆電的 Kobo 區網網址：%s" % default)
        prompt = "按 Enter 配對、輸入 0 只安裝展示版，或貼上其他 Kobo browser 網址：\n"
    else:
        print("若要配對，請先雙擊 start-windows.cmd，並讓啟動視窗保持開啟。")
        prompt = "貼上 Kobo browser 那一行的網址，或按 Enter 只安裝展示版：\n"
    while True:
        choice = input(prompt).strip()
        if choice == "0":
            return ""
        url = choice or default or ""
        if url:
            try:
                host_line(url)
            except ValueError as error:
                print(error)
                continue
        return url


def install(drive, url, *, reconnect_key=None):
    revision = firmware(drive)
    menu = drive / ".adds" / "nm"
    if not (menu / "doc").is_file():
        raise ValueError("請先依說明在 Kobo 安裝 NickelMenu，重新開機後再接回電腦。\n" + NICKELMENU)
    pairing = host_line(url) if url else None
    bobo = next((pet for pet in pet_catalog() if pet["id"] == BUILTIN), None)
    if bobo is None:
        raise ValueError("缺少波波的瀏覽器素材，請重新解壓安裝包。")
    app = drive / ".adds" / "kobo-desk-pet"
    previous = saved_url(app)
    reconnect = app / "reconnect.kdp"
    if not pairing and reconnect_key is None and not reconnect.exists() and previous:
        try:
            remembered = browser_url(host_line(PAIRING_FILE.read_text(encoding="ascii")))
        except (OSError, ValueError):
            remembered = None
        if remembered == previous:
            reconnect_key = pairing_key(settings_directory())
    app.mkdir(parents=True, exist_ok=True)
    copyfile(SOURCE / "launch.sh", app / "launch.sh")
    copyfile(SOURCE / "fullscreen.sh", app / "fullscreen.sh")
    copyfile(SOURCE / "bobocoding-mouse.png", menu / ".bobocoding-mouse.png")
    frames = app / "fullscreen"
    frames.mkdir(exist_ok=True)
    for asset in (TOOLBAR_ASSET, ROOM_UI_ASSET, *RECONNECT_ASSETS, *BOBO_ROOM_ASSETS, *MARKET_ASSETS,
                  *BOBO_MOTION_ASSETS, *ROOM_MOTION_ASSETS):
        copyfile(SOURCE / "fullscreen" / asset, frames / (asset + ".kdp"))
    for state in (*DEMO, "offline", *IDLE_VARIANTS):
        filename = f"{BUILTIN}-{state}.pbm"
        copyfile(SOURCE / "fullscreen" / filename, frames / (filename + ".kdp"))
    for default in (ROOM_UI_ASSET, *RECONNECT_ASSETS, *BOBO_ROOM_ASSETS, *DESK_TEXT_ASSETS, *MARKET_FRAME_ASSETS, *DETAIL_ASSETS):
        asset = localized_asset(default)
        copyfile(SOURCE / "fullscreen" / asset, frames / (asset + ".kdp"))
    web = app / "web"
    web_assets = {name for name, _ in ASSET_TYPES.values()}
    web_assets.update(frame for poses in bobo["poses"].values() for frame in poses)
    for name in sorted(web_assets):
        # Keep HTML and PNG assets out of the Kobo book importer's file types.
        destination = web / (name + ".kdp")
        destination.parent.mkdir(parents=True, exist_ok=True)
        copyfile(WEB_SOURCE / name, destination)
    (web / "catalog.json.kdp").write_text(json.dumps([bobo]), encoding="ascii")
    (web / "strings.js.kdp").write_bytes(web_translations())
    binary = app / "kobo-desk-pet"
    staged_binary = binary.with_suffix(".tmp")
    copyfile(SOURCE / binary.name, staged_binary)
    staged_binary.replace(binary)
    if pairing:
        backup_name = app / "host.conf.tmp"
        backup_name.write_text(pairing, encoding="ascii")
        backup_name.replace(app / "host.conf")
    if reconnect_key is not None:
        if len(reconnect_key) != 32:
            raise ValueError("Kobo 配對金鑰格式錯誤。")
        wire = b"BOBOKOBO1 " + reconnect_key.hex().encode("ascii") + b"\n"
        if not reconnect.is_file() or reconnect.read_bytes() != wire:
            atomic_write(reconnect, wire)
            (app / "reconnect-ip.kdp").unlink(missing_ok=True)
    elif pairing and previous != browser_url(pairing):
        reconnect.unlink(missing_ok=True)
        (app / "reconnect-ip.kdp").unlink(missing_ok=True)
    menu_config = (SOURCE / "nickelmenu-config").read_text(encoding="utf-8")
    fallback = browser_url(pairing) if pairing else saved_url(app)
    if fallback:
        menu_config += "menu_item :reader :桌上寵物（Wi-Fi 備援） :nickel_browser :modal:%s\n" % fallback
    staging_menu = menu / "kobo-desk-pet"
    with staging_menu.open("w", encoding="utf-8", newline="\n") as config:
        config.write(menu_config)
    return revision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--drive", type=Path, help="Kobo USB drive root")
    parser.add_argument("--url", help="Kobo browser URL printed by the Windows launcher")
    args = parser.parse_args()
    try:
        drive = args.drive or choose_drive()
        firmware(drive)
        if not (drive / ".adds" / "nm" / "doc").is_file():
            raise ValueError("請先安裝 NickelMenu，重新開機後再接回電腦。\n" + NICKELMENU)
        url = args.url if args.url is not None else ask_for_url()
        local = detected_url() if url else None
        key = pairing_key(settings_directory()) if local and browser_url(host_line(url)) == local else None
        revision = install(drive, url, reconnect_key=key)
    except (OSError, ValueError, EOFError) as error:
        parser.exit(1, "安裝未完成。%s\n" % error)
    print("已安裝到 %s（Kobo 韌體 %s）。安全退出 USB，從首頁 NickelMenu 開啟「桌上寵物」。"
          % (drive, revision))
    print("若選單尚未出現，請重新啟動 Kobo。桌寵右上的逃生門圖示可返回。")
    print("展示、啟動紀錄與彈窗備援可從閱讀中的 NickelMenu 開啟。")
    if url:
        print("已配對，可從閱讀中的 NickelMenu 開啟「桌上寵物（Wi-Fi 備援）」。")


if __name__ == "__main__":
    main()
