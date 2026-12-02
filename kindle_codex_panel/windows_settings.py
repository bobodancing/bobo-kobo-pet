"""Local Windows settings shared by the console and the command-line service."""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from .boboview_sources import Providers
from .i18n import LANGUAGES, ZH, language_code
from .kobo_fullscreen import desk_note_lines


NOTE_LIMIT = 60


def settings_directory():
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "boboCoding"


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile("wb", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def dpapi(data, *, decrypt=False):
    api = ctypes.WinDLL("crypt32", use_last_error=True)
    transform = api.CryptUnprotectData if decrypt else api.CryptProtectData
    transform.argtypes = (ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob))
    transform.restype = wintypes.BOOL
    free = ctypes.WinDLL("kernel32").LocalFree
    free.argtypes = (ctypes.c_void_p,)
    free.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(data)
    source = _Blob(len(data), ctypes.addressof(buffer))
    result = _Blob()
    if not transform(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError("Windows 無法讀寫受保護的行情設定。")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(result.data, 0, result.size)
        free(result.data)


@dataclass(frozen=True)
class NetworkSettings:
    mode: str = "lan"
    interface: str = ""
    port: int = 8787

    @classmethod
    def load(cls, directory):
        try:
            data = json.loads((directory / "console.json").read_bytes())
            value = cls(**data)
            value.validate()
            return value
        except FileNotFoundError:
            return cls()
        except (TypeError, ValueError, OSError):
            raise ValueError("無法讀取控制台的網路設定，請重新選擇並儲存。") from None

    def validate(self):
        if self.mode not in {"lan", "local"} or not isinstance(self.interface, str):
            raise ValueError("請選擇有效的網路模式與介面。")
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("連接埠必須是 1 到 65535 的整數。")

    def save(self, directory):
        self.validate()
        atomic_write(directory / "console.json", json.dumps(vars(self)).encode("utf-8"))


class LanguagePreference:
    def __init__(self, directory):
        self.path = directory / "language.txt"

    def read(self):
        try:
            with self.path.open("rb") as file:
                return language_code(file.read(16).decode("ascii").strip())
        except (OSError, UnicodeError):
            return ZH

    def save(self, language):
        if language not in LANGUAGES:
            raise ValueError("請選擇支援的語言。")
        atomic_write(self.path, (language + "\n").encode("ascii"))


class DeskNote:
    def __init__(self, directory):
        self.path = directory / "desk-note.txt"

    @staticmethod
    def _validate(value):
        text = value.replace("\r\n", "\n").replace("\r", "\n")
        if len(text) > NOTE_LIMIT:
            raise ValueError(f"便條最多 {NOTE_LIMIT} 字，換行也算一字。")
        if any(ord(char) < 32 and char != "\n" for char in text):
            raise ValueError("便條請使用文字與換行。")
        if not text.strip():
            return ""
        desk_note_lines(text)
        return text

    def read(self):
        try:
            with self.path.open("rb") as file:
                content = file.read(4 * NOTE_LIMIT + 1)
        except FileNotFoundError:
            return ""
        return self._validate(content.decode("utf-8"))

    def save(self, value):
        text = self._validate(value)
        atomic_write(self.path, text.encode("utf-8"))
        return text


class Credentials:
    def __init__(self, directory=None, *, protect=dpapi, env=None):
        self.path = (directory or settings_directory()) / "market-settings.dpapi"
        self.protect = protect
        self.env = os.environ if env is None else env

    def read(self):
        try:
            blob = self.path.read_bytes()
        except FileNotFoundError:
            return {}
        try:
            data = json.loads(self.protect(blob, decrypt=True))
            if isinstance(data, dict):
                return data
        except (ValueError, OSError):
            pass
        raise ValueError("無法解開本機行情設定，請使用原本的 Windows 帳戶。")

    def update(self, market, keys):
        if any(isinstance(value, str) and any(not 33 <= ord(char) <= 126 for char in value) for value in keys):
            raise ValueError("金鑰包含無法使用的空格或字元，請重新核對。")
        data = self.read()
        data[market] = keys  # An explicit empty key disables legacy environment fallback.
        data["revision"] = uuid4().hex
        atomic_write(self.path, self.protect(json.dumps(data).encode("utf-8")))

    def resolved(self):
        data = self.read()
        tw_env = [self.env.get("FUGLE_API_KEY", "").strip(), self.env.get("FUGLE_DELAYED") == "1"]
        us_env = [self.env.get(name, "").strip() for name in ("APCA_API_KEY_ID", "APCA_API_SECRET_KEY")]
        tw = data.get("TW", tw_env)
        us = data.get("US", us_env)
        return data, tw, us

    def status(self):
        data, tw, us = self.resolved()
        def label(market, complete):
            if complete:
                return "•••••••• · Windows 使用者保護" if market in data else "•••••••• · Windows 環境變數"
            return "已清除" if market in data else "未設定"

        return {"TW": label("TW", bool(tw[0])), "US": label("US", all(us)), "delayed": tw[1],
                "revision": data.get("revision", "environment")}

    def providers(self):
        data, tw, us = self.resolved()
        return Providers(tw[0], tw[1], alpaca_key=us[0], alpaca_secret=us[1]), data.get("revision", "environment")
