"""Integrate the Tk console with the Windows notification area."""

import ctypes as c
from ctypes import wintypes as w
from hashlib import sha256
from pathlib import Path
from queue import Empty, SimpleQueue


TITLE = "boboCoding 控制台"
WINDOWS_ICON = Path(__file__).with_name("bobocoding.ico")
_TRAY_EVENT = 0x8001
_WindowProc = c.WINFUNCTYPE(w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


def _function(dll, name, result, *arguments):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = result, arguments
    return fn


class _NotifyIcon(c.Structure):
    _fields_ = [
        ("size", w.DWORD), ("window", w.HWND), ("icon_id", w.UINT), ("flags", w.UINT),
        ("message", w.UINT), ("icon", w.HICON), ("tip", w.WCHAR * 128), ("state", w.DWORD),
        ("state_mask", w.DWORD), ("info", w.WCHAR * 256), ("version", w.UINT),
        ("info_title", w.WCHAR * 64), ("info_flags", w.DWORD), ("guid", c.c_byte * 16),
        ("balloon_icon", w.HICON),
    ]


class _WindowClass(c.Structure):
    _fields_ = [
        ("style", w.UINT), ("procedure", _WindowProc), ("class_extra", c.c_int),
        ("window_extra", c.c_int), ("instance", w.HINSTANCE), ("icon", w.HICON),
        ("cursor", w.HANDLE), ("background", w.HBRUSH), ("menu", w.LPCWSTR), ("name", w.LPCWSTR),
    ]


class Instance:
    def __init__(self, directory):
        kernel = c.WinDLL("kernel32", use_last_error=True)
        user = c.WinDLL("user32")
        digest = sha256(str(directory).casefold().encode("utf-8")).hexdigest()[:24]
        self.window_class = "boboCoding.Tray." + digest
        create = _function(kernel, "CreateMutexW", w.HANDLE, c.c_void_p, w.BOOL, w.LPCWSTR)
        self._close = _function(kernel, "CloseHandle", w.BOOL, w.HANDLE)
        self.register = _function(user, "RegisterWindowMessageW", w.UINT, w.LPCWSTR)
        self.message = self.register("boboCoding.restore." + digest)
        self.handle = create(None, False, "Local\\boboCoding." + digest)
        error = c.get_last_error()
        if not self.handle:
            raise OSError("無法檢查是否已開啟 boboCoding 控制台。")
        self.first = error != 183  # ERROR_ALREADY_EXISTS
        if not self.first:
            find = _function(user, "FindWindowW", w.HWND, w.LPCWSTR, w.LPCWSTR)
            post = _function(user, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
            window = find(self.window_class, TITLE)
            if window:
                post(window, self.message, 0, 0)

    def close(self):
        self._close(self.handle)


class Tray:
    def __init__(self, root, instance, show, popup):
        self.root, self.show, self.popup = root, show, popup
        user = c.WinDLL("user32")
        kernel = c.WinDLL("kernel32")
        shell = c.WinDLL("shell32")
        self.notify = _function(shell, "Shell_NotifyIconW", w.BOOL, w.DWORD, c.POINTER(_NotifyIcon))
        self.taskbar = instance.register("TaskbarCreated")
        self.restore = instance.message
        self.icon_visible = False
        self.events = SimpleQueue()
        self.callback = _WindowProc(self._message)
        self.default = _function(user, "DefWindowProcW", w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        self.destroy = _function(user, "DestroyWindow", w.BOOL, w.HWND)
        self.unregister = _function(user, "UnregisterClassW", w.BOOL, w.LPCWSTR, w.HINSTANCE)
        module = _function(kernel, "GetModuleHandleW", w.HINSTANCE, w.LPCWSTR)(None)
        self.info = _WindowClass(0, self.callback, 0, 0, module, None, None, None, None, instance.window_class)
        register = _function(user, "RegisterClassW", w.WORD, c.POINTER(_WindowClass))
        create = _function(user, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                           c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, c.c_void_p)
        if not register(c.byref(self.info)):
            raise OSError("無法註冊系統匣視窗。")
        self.window = create(0, self.info.name, TITLE, 0, 0, 0, 0, 0, None, None, module, None)
        if not self.window:
            self.unregister(self.info.name, module)
            raise OSError("無法建立系統匣視窗。")
        root.update_idletasks()
        get_parent = _function(user, "GetParent", w.HWND, w.HWND)
        send = _function(user, "SendMessageW", w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        load = _function(user, "LoadIconW", w.HICON, w.HINSTANCE, c.c_void_p)
        load_file = _function(user, "LoadImageW", w.HANDLE, w.HINSTANCE, w.LPCWSTR, w.UINT,
                              c.c_int, c.c_int, w.UINT)
        metric = _function(user, "GetSystemMetrics", c.c_int, c.c_int)
        self.destroy_icon = _function(user, "DestroyIcon", w.BOOL, w.HICON)
        self.file_icon = load_file(None, str(WINDOWS_ICON), 1, metric(49), metric(50), 0x10)
        icon = self.file_icon or send(get_parent(root.winfo_id()) or root.winfo_id(), 0x007F, 0, 0) or load(None, 32512)
        self.data = _NotifyIcon(c.sizeof(_NotifyIcon), self.window, 1, 7, _TRAY_EVENT, icon, TITLE)
        self.add()

    def add(self):
        if not self.icon_visible:
            self.icon_visible = bool(self.notify(0, c.byref(self.data)))  # NIM_ADD
        return self.icon_visible

    def set_title(self, title):
        self.data.tip = title
        if self.icon_visible:
            self.notify(1, c.byref(self.data))  # NIM_MODIFY

    def _message(self, hwnd, message, wparam, lparam):
        # A Win32 callback can arrive inside a Tcl call. Defer all Tk operations.
        if message == _TRAY_EVENT:
            if lparam in (0x0202, 0x0203):
                self.events.put(self.show)
            elif lparam in (0x0205, 0x007B):
                self.events.put(self.popup)
            return 0
        if message == self.restore:
            self.events.put(self.show)
            return 0
        if message == self.taskbar and self.taskbar:
            self.icon_visible = False
            self.events.put(self.add)
        return self.default(hwnd, message, wparam, lparam)

    def dispatch(self):
        for _ in range(10):
            try:
                action = self.events.get_nowait()
            except Empty:
                return
            action()

    def close(self):
        if self.icon_visible:
            self.notify(2, c.byref(self.data))  # NIM_DELETE
        if self.file_icon:
            self.destroy_icon(self.file_icon)
        self.destroy(self.window)
        self.unregister(self.info.name, self.info.instance)
