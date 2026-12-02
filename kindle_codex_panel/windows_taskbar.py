"""Give the console its own icon and identity in the Windows taskbar."""

import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import subprocess
import sys
from uuid import UUID

from .windows_tray import TITLE, WINDOWS_ICON, _function


APP_ID = "boboCoding.WindowsConsole"
_APP_PROPERTIES = UUID("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3")
_PROPERTY_STORE = UUID("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99")


class _GUID(c.Structure):
    _fields_ = [("data1", w.DWORD), ("data2", w.WORD), ("data3", w.WORD),
                ("data4", c.c_ubyte * 8)]


class _PropertyKey(c.Structure):
    _fields_ = [("format_id", _GUID), ("property_id", w.DWORD)]


class _PropertyValue(c.Structure):
    # PROPVARIANT's union can hold a count and a pointer. Keep its full size.
    _fields_ = [("kind", c.c_ushort), ("reserved", c.c_ushort * 3),
                ("string", w.LPWSTR), ("padding", c.c_void_p)]


def identify_process():
    shell = c.WinDLL("shell32")
    identify = _function(shell, "SetCurrentProcessExplicitAppUserModelID", w.LONG, w.LPCWSTR)
    return identify(APP_ID) >= 0


class Taskbar:
    def __init__(self, root):
        root.update_idletasks()
        window = int(root.frame(), 0)
        shell = c.WinDLL("shell32")
        open_store = _function(shell, "SHGetPropertyStoreForWindow", w.LONG, w.HWND,
                               c.POINTER(_GUID), c.POINTER(c.c_void_p))
        self.store = c.c_void_p()
        interface_id = _GUID.from_buffer_copy(_PROPERTY_STORE.bytes_le)
        if open_store(window, c.byref(interface_id), c.byref(self.store)) < 0:
            raise OSError("無法設定 Windows 工作列圖示。")
        vtable = c.cast(self.store, c.POINTER(c.POINTER(c.c_void_p))).contents
        self.release = c.WINFUNCTYPE(w.ULONG, c.c_void_p)(vtable[2])
        self.set_value = c.WINFUNCTYPE(w.LONG, c.c_void_p, c.POINTER(_PropertyKey),
                                      c.POINTER(_PropertyValue))(vtable[6])
        self.keys = []
        interpreter = Path(sys.executable)
        windowed = interpreter.with_name("pythonw.exe")
        launcher = WINDOWS_ICON.parent.parent / "start_windows.py"
        command = subprocess.list2cmdline([str(windowed if windowed.is_file() else interpreter),
                                          "-X", "utf8", str(launcher)])
        # Set the relaunch properties before the ID notifies the shell.
        try:
            for number, text in ((2, command), (3, f"{WINDOWS_ICON},0"), (4, TITLE), (5, APP_ID)):
                key = _PropertyKey(_GUID.from_buffer_copy(_APP_PROPERTIES.bytes_le), number)
                value = _PropertyValue(31, string=text)  # VT_LPWSTR
                if self.set_value(self.store, c.byref(key), c.byref(value)) < 0:
                    raise OSError("無法設定 Windows 工作列圖示。")
                self.keys.append(key)
        except OSError:
            self.close()
            raise

    def close(self):
        empty = _PropertyValue()  # VT_EMPTY removes a property from the window.
        for key in reversed(self.keys):
            self.set_value(self.store, c.byref(key), c.byref(empty))
        self.release(self.store)
