"""Use the existing Kobo installer and Codex Hook merge from the console."""

import json
import string
from pathlib import Path
from urllib.parse import urlsplit

import install_kobo

from .windows_settings import atomic_write
from .kobo_reconnect import pairing_key


def find_kobos():
    choices = []
    for letter in string.ascii_uppercase:
        drive = Path(letter + ":\\")
        version = drive / ".kobo" / "version"
        try:
            if version.is_file():
                choices.append((drive, version.read_bytes(), install_kobo.firmware(drive)))
        except (OSError, ValueError):
            continue
    return choices


def pairing_url(state):
    if state.get("kind") != "panel":
        return None
    if state.get("legacy"):
        url = install_kobo.detected_url()
        return url if url and urlsplit(url).port == state["port"] else None
    if state.get("mode") == "lan" and state.get("address"):
        return f"http://{state['address']}:{state['port']}{state['preview_path']}"
    return None


def endpoint(url):
    parts = urlsplit(url)
    return {"address": parts.hostname, "port": parts.port or 80}


def last_pairing(directory):
    try:
        data = json.loads((directory / "kobo-pairing.json").read_bytes())
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def remember_pairing(directory, data):
    if data != last_pairing(directory):
        atomic_write(directory / "kobo-pairing.json", json.dumps(data).encode("utf-8"))


def write_pairing(directory, device, url, *, reconnect=False):
    drive, identity, _ = device
    if (drive / ".kobo" / "version").read_bytes() != identity:
        raise ValueError("USB 裝置已變更，請重新選擇 Kobo。")
    key = pairing_key(directory) if url and reconnect else None
    revision = install_kobo.install(drive, url or "", reconnect_key=key)
    if url:
        if install_kobo.saved_url(drive / ".adds" / "kobo-desk-pet") != url:
            raise OSError("安裝完成，但未能核對配對檔。")
        try:
            remember_pairing(directory, endpoint(url))
        except OSError:
            pass
    return drive, revision
