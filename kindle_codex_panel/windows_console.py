"""boboCoding's native Windows console."""

from dataclasses import asdict
from datetime import datetime
from queue import Empty, SimpleQueue
import subprocess
from threading import Thread
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser
from weakref import WeakKeyDictionary

import hook_config
import install_kobo
from start_windows import PAIRING_FILE, discover_interfaces

from .agents import AGENT_NAMES
from .boboview import WatchlistFile, item_payload, price_rule, selections
from .boboview_sources import Providers
from .i18n import LANGUAGES, console_text
from .windows_integrations import endpoint, find_kobos, last_pairing, pairing_url, remember_pairing, write_pairing
from .windows_service import ROOT, Service
from .windows_settings import (
    Credentials, DeskNote, LanguagePreference, NetworkSettings, NOTE_LIMIT, settings_directory,
)
from .windows_taskbar import Taskbar, identify_process
from .windows_tray import Instance, TITLE, Tray, WINDOWS_ICON


SURFACE, WHITE, INK, MUTED, LINE = "#f7f8fa", "#ffffff", "#17212a", "#52616c", "#dbe1e5"
ACCENT, TINT, ERROR = "#1d604d", "#eaf5ef", "#973c2d"
FONT = "Microsoft JhengHei UI"
MARKETS = {"TW": "台股", "US": "美股／ETF", "KRAKEN": "Kraken"}
MARKET_IDS = tuple(MARKETS)
MODES = ("區網模式", "本機預覽模式")


def label(parent, text="", *, variable=None, size=11, bold=False, color=INK, bg=WHITE, **kwargs):
    return tk.Label(parent, text=text, textvariable=variable, anchor="w", justify="left",
                    font=(FONT, size, "bold" if bold else "normal"), fg=color, bg=bg, **kwargs)


def card(parent, *, bg=WHITE, pady=11):
    return tk.Frame(parent, bg=bg, highlightbackground=LINE, highlightthickness=1, padx=15, pady=pady)


def row(parent, bg=WHITE):
    frame = tk.Frame(parent, bg=bg)
    frame.pack(fill="x")
    return frame


class InterfaceText(tk.StringVar):
    def __init__(self, root, translate, value=""):
        super().__init__(root)
        self.translate = translate
        self.set(value)

    def set(self, value):
        self.source = value
        self.retranslate()

    def retranslate(self):
        super().set(self.translate(self.source))


class Console:
    def __init__(self, root, directory, instance):
        self.root, self.directory = root, directory
        self.preferences = LanguagePreference(directory)
        self.language = self.preferences.read()
        self.captions = WeakKeyDictionary()
        self.interface_texts = []
        self.service = Service(directory, legacy_pairing=PAIRING_FILE)
        self.credentials = Credentials(directory)
        self.note = DeskNote(directory)
        self.manifest = WatchlistFile(directory / "watchlist.json")
        self.mail = SimpleQueue()
        self.pending = set()
        self.items, self.revision, self.selected = [], None, 0
        self.interfaces = {}
        self.state, self.url = {"kind": "stopped"}, None
        self.hook_result = {agent: self.text("尚未測試") for agent in AGENT_NAMES}
        self.feedback = self.text()
        self.source_results = {market: self.text("尚未執行測試") for market in MARKETS}
        self.closing = False
        self.exited = False
        try:
            self.network = NetworkSettings.load(directory)
        except ValueError as error:
            self.network = NetworkSettings()
            self.feedback.set(str(error))

        root.title(self.word(TITLE))
        root.configure(bg=SURFACE)
        root.geometry("860x720")
        root.minsize(760, 700)
        self.logo = tk.PhotoImage(file=ROOT / "kobo-native" / "bobocoding-mouse.png")
        self.small_logo = self.logo.subsample(max(1, self.logo.width() // 32))
        try:
            root.iconbitmap(str(WINDOWS_ICON))
        except tk.TclError:
            root.iconphoto(True, self.logo)
        self.taskbar = None
        try:
            self.taskbar = Taskbar(root)
        except OSError as error:
            self.feedback.set(str(error))
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", font=(FONT, 10))
        style.configure("TButton", width=0, padding=(11, 7), foreground=INK, background=WHITE, bordercolor=LINE)
        style.map("TButton", background=[("active", TINT)], foreground=[("disabled", "#7a858e")])
        style.configure("Primary.TButton", foreground=WHITE, background=ACCENT, bordercolor=ACCENT)
        style.map("Primary.TButton", background=[("active", "#277158"), ("disabled", "#dce6e1")],
                  foreground=[("disabled", MUTED)])
        style.configure("TCombobox", padding=5, foreground=INK)
        style.configure("TEntry", padding=5)
        style.configure("TCheckbutton", background=WHITE, foreground=INK)

        header = tk.Frame(root, bg=WHITE, padx=22, pady=12)
        header.pack(fill="x")
        tk.Label(header, image=self.small_logo, bg=WHITE).pack(side="left", padx=(0, 9))
        self.label(header, "boboCoding", size=18, bold=True).pack(side="left")
        self.label(header, "控制台", size=13, color=MUTED).pack(side="left", padx=8)
        self.tabs = row(root)
        self.tab_buttons = {}
        self.body = tk.Frame(root, bg=SURFACE, padx=23, pady=15)
        self.body.pack(fill="both", expand=True)
        footer = tk.Frame(root, bg=WHITE, padx=23, pady=9, highlightbackground=LINE, highlightthickness=1)
        footer.pack(fill="x")
        exit_button = self.control(ttk.Button, footer, text="結束控制台", command=self.exit)
        exit_button.pack(side="right")
        feedback = self.label(footer, variable=self.feedback, color=MUTED)
        feedback.pack(side="left", fill="x", expand=True)
        footer.bind("<Configure>", lambda event: feedback.configure(
            wraplength=max(50, event.width - exit_button.winfo_reqwidth() - 56)))
        self.pages = {}
        for name, build in (("總覽", self.build_home), ("boboView", self.build_list),
                            ("行情來源", self.build_sources), ("Kobo 與工具", self.build_links)):
            self.tab_buttons[name] = self.control(tk.Button,
                self.tabs, text=name, command=lambda target=name: self.select_page(target),
                bd=0, padx=17, pady=10, bg=WHITE, fg=MUTED, activebackground=TINT, font=(FONT, 11, "bold"))
            self.tab_buttons[name].pack(side="left", padx=(8 if not self.pages else 0, 0))
            self.pages[name] = tk.Frame(self.body, bg=SURFACE)
            build(self.pages[name])
        self.select_page("總覽")
        self.menu = tk.Menu(root, tearoff=False)
        self.menu.add_command(label=self.word("開啟控制台"), command=self.show)
        self.menu.add_command(label=self.word("停止服務"), command=self.stop)
        self.menu.add_separator()
        self.menu.add_command(label=self.word("結束控制台"), command=self.exit)
        self.tray = None
        try:
            self.tray = Tray(root, instance, self.show, self.popup_menu)
            self.tray.set_title(self.word(TITLE))
        except OSError:
            self.feedback.set("系統匣無法使用，關閉時會最小化視窗。")
        root.protocol("WM_DELETE_WINDOW", self.hide)
        root.after(50, self.deliver)
        root.after(120, self.poll)
        self.scan()
        self.reload_list()
        self.refresh_credentials()

    def word(self, source):
        return console_text(self.language, source)

    def ask_yes_no(self, title, message, **options):
        return messagebox.askyesno(self.word(title), self.word(message), **options)

    def show_error(self, title, message, **options):
        return messagebox.showerror(self.word(title), self.word(message), **options)

    def text(self, value=""):
        variable = InterfaceText(self.root, self.word, value)
        self.interface_texts.append(variable)
        return variable

    def control(self, widget, parent, *, text, **options):
        control = widget(parent, text=self.word(text), **options)
        self.captions[control] = text
        return control

    def label(self, parent, text="", **options):
        return self.control(label, parent, text=text, **options)

    def buttons(self, parent, *actions, bg=WHITE):
        frame = row(parent, bg)
        for title, command in actions:
            self.control(ttk.Button, frame, text=title, command=command).pack(side="left", padx=(0, 7))
        return frame

    def translate_choices(self, field, options):
        selected = max(field.current(), 0)
        field.configure(values=[self.word(item) for item in options])
        field.current(selected)

    def save_language(self):
        chosen = self.language_box.current()
        if chosen < 0:
            return
        language = tuple(LANGUAGES)[chosen]
        try:
            self.preferences.save(language)
        except (OSError, ValueError):
            self.feedback.set("無法儲存語言設定。請確認本機設定資料夾。")
            return
        self.language = language
        self.root.title(self.word(TITLE))
        if self.tray:
            self.tray.set_title(self.word(TITLE))
        for widget, source in list(self.captions.items()):
            if widget.winfo_exists():
                widget.configure(text=self.word(source))
        for variable in self.interface_texts:
            variable.retranslate()
        for index, source in ((0, "開啟控制台"), (1, "停止服務"), (3, "結束控制台")):
            self.menu.entryconfigure(index, label=self.word(source))
        self.translate_choices(self.mode_box, MODES)
        if self.interface_box.current() == 0:
            self.interface.set(self.word("自動選擇網路"))
        self.interface_box.configure(values=[self.word("自動選擇網路"), *self.interfaces])
        self.translate_choices(self.market_box, MARKETS.values())
        self.render_list()
        self.feedback.set("已儲存語言。Kobo 網頁重新整理後套用。原生版下次開啟並連上 Windows 時套用。")

    def select_page(self, name):
        for key, page in self.pages.items():
            page.pack_forget()
            self.tab_buttons[key].configure(bg=TINT if key == name else WHITE,
                                            fg=ACCENT if key == name else MUTED)
        self.pages[name].pack(fill="both", expand=True)

    def job(self, name, work, done, *, message=None, failed=None):
        if name in self.pending:
            return
        self.pending.add(name)
        if message:
            self.feedback.set(message)

        def run():
            try:
                result = work()
            except (ValueError, OSError, subprocess.SubprocessError, ImportError) as error:
                message_text = str(error) if isinstance(error, ValueError) else "本機操作失敗，請確認檔案、連線或套件後重試。"
                self.mail.put((name, failed or self.feedback.set, message_text))
            except Exception:
                # Avoid displaying exception payloads that may come from credentialed requests.
                self.mail.put((name, failed or self.feedback.set, "操作未完成，請重試。"))
            else:
                self.mail.put((name, done, result))
        Thread(target=run, daemon=True, name="boboCoding " + name).start()

    def deliver(self):
        if self.tray:
            self.tray.dispatch()
        if self.exited:
            return
        for _ in range(40):
            try:
                name, action, value = self.mail.get_nowait()
            except Empty:
                break
            self.pending.discard(name)
            action(value)
            if self.exited:
                return
        if not self.exited:
            self.root.after(70, self.deliver)

    def poll(self):
        if self.closing:
            return
        try:
            port = int(self.port.get())
            if not 1 <= port <= 65535:
                raise ValueError()
        except ValueError:
            port = self.network.port

        def inspect():
            state = self.service.status(port)
            url = pairing_url(state)
            known = last_pairing(self.directory)
            attached = find_kobos()
            if len(attached) == 1:
                stored = install_kobo.saved_url(attached[0][0] / ".adds" / "kobo-desk-pet")
                known = endpoint(stored) if stored else {}
                if stored and url and stored != url:
                    known["different"] = True
            elif url and state.get("last_kobo_image"):
                known = endpoint(url)
            if known is not None:
                try:
                    remember_pairing(self.directory, {key: value for key, value in known.items() if key != "different"})
                except OSError:
                    pass
            hooks = {}
            for agent, events in hook_config.HOOKS_BY_AGENT.items():
                try:
                    matched, ports = hook_config.inspect_hooks(
                        hook_config.global_hooks_path(agent), state["port"], agent)
                    detail = f"已設定 {matched}/{len(events)} 個事件 · 埠 {state['port']}"
                    old_ports = sorted(ports - {state["port"]})
                    if old_ports:
                        detail += " · 舊埠 " + "、".join(map(str, old_ports))
                    elif state["port"] in ports and matched < len(events):
                        detail += " · 可執行修復"
                    hooks[agent] = matched == len(events), detail
                except (ValueError, OSError):
                    hooks[agent] = False, "無法檢查 Hooks 設定"
            return state, url, known, hooks

        self.job("status", inspect, self.show_status, failed=lambda _: None)
        self.root.after(2500, self.poll)

    def build_home(self, page):
        language = row(page, SURFACE)
        language.pack_configure(pady=(0, 8))
        self.label(language, "Language / 語言", bold=True, bg=SURFACE).pack(side="left", padx=(0, 9))
        self.language_box = ttk.Combobox(language, values=tuple(LANGUAGES.values()), state="readonly", width=12)
        self.language_box.current(tuple(LANGUAGES).index(self.language))
        self.language_box.pack(side="left", padx=(0, 8))
        self.control(ttk.Button, language, text="儲存語言", command=self.save_language).pack(side="left")

        banner = card(page, bg=TINT, pady=8)
        banner.pack(fill="x", pady=(0, 8))
        control = row(banner, TINT)
        left = tk.Frame(control, bg=TINT)
        left.pack(side="left")
        self.label(left, "Windows 服務", bg=TINT, color=MUTED).pack(anchor="w")
        self.service_text = self.text("正在檢查…")
        self.label(left, variable=self.service_text, bg=TINT, size=19, bold=True, color=ACCENT).pack(anchor="w")
        actions = tk.Frame(control, bg=TINT)
        actions.pack(side="right")
        self.start_button = self.control(ttk.Button, actions, text="啟動服務", style="Primary.TButton", command=self.start)
        self.stop_button = self.control(ttk.Button, actions, text="停止", command=self.stop)
        self.restart_button = self.control(ttk.Button, actions, text="重啟", command=self.restart)
        for button in (self.start_button, self.stop_button, self.restart_button):
            button.pack(side="left", padx=(4, 0))
            button.configure(state="disabled")
        self.control(ttk.Button, actions, text="本機預覽", command=self.preview).pack(side="left", padx=(4, 0))

        conn = card(page, pady=8)
        conn.pack(fill="x", pady=(0, 8))
        self.label(conn, "連線模式與網路", size=13, bold=True).pack(anchor="w", pady=(0, 7))
        form = row(conn)
        self.mode_box = ttk.Combobox(form, state="readonly", width=13,
                                     values=[self.word(item) for item in MODES])
        self.mode_box.current(0 if self.network.mode == "lan" else 1)
        self.mode_box.pack(side="left", padx=(0, 7))
        self.mode_box.bind("<<ComboboxSelected>>", lambda _: self.show_interface())
        self.interface = tk.StringVar()
        self.interface_box = ttk.Combobox(form, textvariable=self.interface, state="readonly", width=16,
                                          values=[self.word("自動選擇網路")])
        if not self.network.interface:
            self.interface_box.current(0)
        self.interface_box.pack(side="left", padx=(0, 7), fill="x", expand=True)
        self.label(form, "連接埠", color=MUTED).pack(side="left", padx=(3, 5))
        self.port = tk.StringVar(value=str(self.network.port))
        ttk.Entry(form, textvariable=self.port, width=6).pack(side="left", padx=(0, 7))
        settings_row = row(conn)
        settings_row.pack_configure(pady=(7, 0))
        self.control(ttk.Button, settings_row, text="儲存設定", command=self.save_network).pack(side="right")
        self.control(ttk.Button, settings_row, text="重新偵測", command=self.scan).pack(side="right", padx=7)
        self.network_note = self.text()
        self.label(settings_row, variable=self.network_note, size=10, color=MUTED, wraplength=430).pack(side="left", fill="x", expand=True)
        conn_row = row(page, SURFACE)
        self.reader_text = self.text("尚未觀測到取圖")
        self.hook_text = self.text("正在檢查全域 Hooks…")
        for column, (title, var) in enumerate((("Kobo 取圖", self.reader_text), ("工具全域 Hooks", self.hook_text))):
            conn_row.grid_columnconfigure(column, weight=1, uniform="info")
            tile = card(conn_row, pady=8)
            tile.grid(row=0, column=column, sticky="nsew", padx=(0, 6) if column == 0 else (6, 0))
            self.label(tile, title, size=13, bold=True).pack(anchor="w")
            self.label(tile, variable=var, color=MUTED, wraplength=300).pack(fill="x", pady=(4, 0))

        market_row = row(page, SURFACE)
        self.market_live = {key: self.text("等候 Windows 服務") for key in MARKETS}
        for index, (market, title) in enumerate(MARKETS.items()):
            market_row.grid_columnconfigure(index, weight=1, uniform="market")
            tile = card(market_row, pady=7)
            tile.grid(row=0, column=index, sticky="nsew", pady=(8, 0), padx=(0 if index == 0 else 5, 0 if index == 2 else 5))
            self.label(tile, title, size=12, bold=True).pack(anchor="w")
            self.label(tile, variable=self.market_live[market], size=10, color=MUTED, wraplength=215).pack(fill="x", pady=(5, 0))

        note = card(page, pady=8)
        note.pack(fill="both", expand=True, pady=(8, 0))
        editor = tk.Frame(note, bg=WHITE)
        editor.pack(fill="both", expand=True)
        editor.grid_rowconfigure(0, weight=1)
        editor.grid_columnconfigure(1, weight=1)
        details = tk.Frame(editor, bg=WHITE)
        details.grid(row=0, column=0, sticky="nw", padx=(0, 12))
        self.label(details, "桌上便條", size=12, bold=True).pack(anchor="w")
        self.label(details, f"最多 {NOTE_LIMIT} 字 · 僅待機顯示", size=10, color=MUTED).pack(anchor="w")
        actions = tk.Frame(editor, bg=WHITE)
        actions.grid(row=0, column=3, sticky="ne", padx=(10, 0))
        self.control(ttk.Button, actions, text="儲存", command=self.save_note).pack(side="left", padx=(0, 5))
        self.control(ttk.Button, actions, text="清除", command=lambda: self.save_note(clear=True)).pack(side="left")
        self.note_editor = tk.Text(editor, height=2, wrap="char", font=(FONT, 11), undo=True,
                                   bg=SURFACE, fg=INK, highlightbackground=LINE, highlightthickness=1, bd=0,
                                   padx=6, pady=3)
        self.note_editor.grid(row=0, column=1, sticky="nsew")
        scrollbar = ttk.Scrollbar(editor, orient="vertical", command=self.note_editor.yview)
        scrollbar.grid(row=0, column=2, sticky="ns", padx=(3, 0))
        self.note_editor.configure(yscrollcommand=scrollbar.set)
        try:
            self.note_editor.insert("1.0", self.note.read())
        except (ImportError, OSError, ValueError):
            self.feedback.set("無法載入桌上便條，請確認繪圖環境，或重新儲存便條。")

    def save_note(self, *, clear=False):
        try:
            value = "" if clear else self.note_editor.get("1.0", "end-1c")
            text = self.note.save(value)
        except ValueError as error:
            self.feedback.set(str(error))
            return
        except ImportError:
            self.feedback.set("缺少用於 Kobo 繪圖的 Pillow 套件，無法檢查便條版面。")
            return
        except OSError:
            self.feedback.set("無法儲存桌上便條，請確認本機設定資料夾與繪圖字型。")
            return
        if text != self.note_editor.get("1.0", "end-1c"):
            self.note_editor.delete("1.0", "end")
            self.note_editor.insert("1.0", text)
        self.feedback.set("已儲存桌上便條。" if text else "已清除桌上便條。")

    def scan(self):
        previous = self.interfaces.get(self.interface.get())
        selected = str(previous) if previous else ("" if self.interface_box.current() == 0 else self.network.interface)

        def found(candidates):
            self.interfaces = {f"{name} · {interface}": interface for interface, name in candidates}
            automatic = self.word("自動選擇網路")
            self.interface_box.configure(values=[automatic, *self.interfaces])
            match = next((name for name, interface in self.interfaces.items() if str(interface) == selected), "")
            if not selected:
                match = automatic
            self.interface.set(match)
            self.show_interface()
        self.job("scan", discover_interfaces, found, failed=lambda _: self.network_note.set("無法偵測 Windows 私人網路。"))

    def show_interface(self):
        local = self.mode_box.current() == 1
        self.interface_box.configure(state="disabled" if local else "readonly")
        if local:
            text = "僅此電腦可預覽。Kobo 連線請使用區網模式。"
        elif self.interface_box.current() == 0:
            text = "自動使用可用的 Windows 私人網路。換網後 Kobo 將重新尋找已配對的電腦。"
        elif self.interface.get() not in self.interfaces:
            text = "請選擇與 Kobo 同網路的私人介面。原先選擇無法使用時，請重新選擇。"
        else:
            text = "Kobo 與 Windows 請連到同一網路。變更介面或連接埠後請重新啟動服務。"
        self.network_note.set(text)

    def get_network(self):
        local = self.mode_box.current() == 1
        interface = self.interfaces.get(self.interface.get())
        try:
            port = int(self.port.get())
        except ValueError:
            raise ValueError("連接埠必須是 1 到 65535 的整數。") from None
        automatic = self.interface_box.current() == 0
        settings = NetworkSettings("local" if local else "lan",
                                   str(interface) if interface else "" if automatic else self.network.interface, port)
        settings.validate()
        if not local and interface is None and not automatic:
            raise ValueError("請先選擇與 Kobo 同網路的私人介面。")
        return settings, interface

    def save_network(self):
        try:
            settings, _ = self.get_network()
            settings.save(self.directory)
        except (OSError, ValueError) as error:
            self.feedback.set(str(error))
            return
        self.network = settings
        self.feedback.set("已儲存網路設定。" + ("運作中的服務須重啟才會套用。" if self.state["kind"] == "panel" else ""))

    def change_service(self, restarting=False):
        if restarting and not self.state.get("owned"):
            self.feedback.set("請先從原啟動入口停止外部服務，再由控制台啟動。")
            return
        try:
            settings, interface = self.get_network()
            settings.save(self.directory)
        except (OSError, ValueError) as error:
            self.feedback.set(str(error))
            return
        self.network = settings
        action = self.service.restart if restarting else self.service.start

        def work():
            if settings.mode == "lan" and interface and interface not in {value for value, _ in discover_interfaces()}:
                raise ValueError("選定的網路介面已變更，請重新偵測與選擇。")
            return action(settings, interface)

        def finished(state):
            self.state = state
            self.feedback.set("Windows 服務已啟動。")
            self.update_service_buttons()
        self.job("service", work, finished, message="正在重啟 Windows 服務…" if restarting else "正在啟動 Windows 服務…")
        self.update_service_buttons()

    def start(self):
        self.change_service()

    def restart(self):
        self.change_service(True)

    def stop(self):
        if not self.state.get("owned"):
            self.feedback.set("請在原本的啟動入口停止服務。" if self.state["kind"] == "panel" else "Windows 服務目前未啟動。")
            return
        self.job("service", self.service.stop, lambda _: self.feedback.set("Windows 服務已停止。"),
                 message="正在停止 Windows 服務…")
        self.update_service_buttons()

    def update_service_buttons(self):
        kind = self.state["kind"]
        busy = "service" in self.pending
        self.start_button.configure(state="normal" if kind in {"stopped", "occupied"} and not busy else "disabled")
        self.stop_button.configure(state="normal" if self.state.get("owned") and not busy else "disabled")
        self.restart_button.configure(state="normal" if kind == "panel" and self.state.get("owned") and not busy else "disabled")

    def show_status(self, value):
        state, self.url, known, hooks = value
        if "service" not in self.pending:
            self.state = state
        kind = state["kind"]
        title = {"stopped": "已停止", "panel": "運行中", "occupied": "連接埠已被占用", "starting": "正在啟動"}[kind]
        if kind == "panel" and not state.get("owned"):
            title += " · 外部啟動"
        self.service_text.set(title)
        if state.get("failure"):
            self.feedback.set(state["failure"])
        self.update_service_buttons()
        stamp = state.get("last_kobo_image")
        age = None
        if stamp:
            last = datetime.fromisoformat(stamp)
            age = (datetime.now(last.tzinfo) - last).total_seconds()
        if age is not None:
            text = ("最近有取圖" if age <= 150 else "近期未取圖") + f" · {last:%m/%d %H:%M:%S}"
        elif state.get("legacy"):
            text = "舊版服務無法提供取圖記錄"
        else:
            text = "尚未觀測到 Kobo 取圖" if kind == "panel" else "等候 Windows 服務啟動"
        self.reader_text.set(text)
        configured = sum(ready for ready, _ in hooks.values())
        self.hook_text.set(f"已設定 {configured}/{len(hooks)} 個工具 · 埠 {state['port']}")
        for agent, (_, detail) in hooks.items():
            self.link_hook_text[agent].set(detail)
        for market, variable in self.market_live.items():
            report = state.get("markets", {}).get(market)
            if report:
                lines = [report["status"]]
                if report["count"]:
                    lines.append(f"{report['quoted']} / {report['count']} 檔已取價")
                elif not any(word in report["status"] for word in ("缺少", "中斷")):
                    lines.append("清單尚無此市場標的")
                lines.extend(report["dates"])
                variable.set("\n".join(lines))
            else:
                variable.set("等候 Windows 服務" if kind != "panel" else "服務未提供行情狀態")
        kraken = state.get("markets", {}).get("KRAKEN", {})
        self.credential_text["KRAKEN"].set("免金鑰 · " + kraken.get("status", "尚未觀測到服務連線"))
        self.refresh_links(state, known, age)
        self.update_credential_applied()

    def preview(self):
        state = self.state
        path = state.get("preview_path")
        if not path and self.url:
            from urllib.parse import urlsplit
            path = urlsplit(self.url).path
        if path and state.get("kind") == "panel":
            webbrowser.open(f"http://127.0.0.1:{state['port']}{path}")
        else:
            self.feedback.set("請先啟動 Windows 服務。舊版服務請使用原啟動視窗的預覽網址。")

    def build_list(self, page):
        self.label(page, "boboView 自選清單", size=17, bold=True, bg=SURFACE).pack(anchor="w")
        self.label(page, "由左至右、由上至下對應 Kobo 的六個卡位。", color=MUTED, bg=SURFACE).pack(anchor="w", pady=(2, 11))
        edit = card(page)
        edit.pack(fill="x", pady=(0, 10))
        form = row(edit)
        self.symbol = tk.StringVar()
        self.market_box = ttk.Combobox(form, values=[self.word(item) for item in MARKETS.values()],
                                       state="readonly", width=13)
        self.market_box.current(0)
        self.market_box.pack(side="left", padx=(0, 6))
        self.label(form, "代號或交易對", size=10, color=MUTED).pack(side="left", padx=(0, 5))
        symbol = ttk.Entry(form, textvariable=self.symbol, width=15)
        symbol.pack(side="left", padx=(0, 6), fill="x", expand=True)
        symbol.bind("<Return>", lambda _: self.edit_list("add"))
        for text, action in (("新增", "add"), ("替換所選", "replace"), ("移除所選", "remove")):
            self.control(ttk.Button, form, text=text, command=lambda op=action: self.edit_list(op)).pack(side="left", padx=(0, 5))
        section = tk.Frame(page, bg=SURFACE)
        section.pack(fill="both", expand=True)
        cards = row(section, SURFACE)
        cards.grid_columnconfigure(0, weight=1)
        viewport = tk.Canvas(cards, width=1, height=1, bg=SURFACE, highlightthickness=0, yscrollincrement=24)
        viewport.grid(row=0, column=0, sticky="ew")
        scrollbar = ttk.Scrollbar(cards, orient="vertical", command=viewport.yview)
        viewport.configure(yscrollcommand=scrollbar.set)
        grid = tk.Frame(viewport, bg=SURFACE)
        grid_window = viewport.create_window(0, 0, anchor="nw", window=grid)
        viewport.bind("<Configure>", lambda event: viewport.itemconfigure(grid_window, width=event.width))

        tile_padding = 16

        def wrap_tile(event):
            tile = event.widget
            width = max(1, event.width - 2 * (tile_padding + 1))
            if width != int(tile.cget("wraplength")):
                tile.configure(wraplength=width)

        def scroll_cards(event):
            if event.delta and scrollbar.winfo_manager():
                steps = max(1, abs(event.delta) // 120)
                viewport.yview_scroll(-steps if event.delta > 0 else steps, "units")
                return "break"

        def reveal_tile(event):
            if not scrollbar.winfo_manager():
                return
            tile = event.widget
            top, height = viewport.canvasy(0), viewport.winfo_height()
            if tile.winfo_y() < top or tile.winfo_y() + tile.winfo_height() > top + height:
                viewport.yview_moveto(tile.winfo_y() / grid.winfo_height())

        viewport.bind("<MouseWheel>", scroll_cards)
        self.tiles = []
        for index in range(6):
            column, line = index % 2, index // 2
            grid.grid_columnconfigure(column, weight=1, uniform="pick")
            tile = tk.Button(grid, bd=0, highlightthickness=1, highlightbackground=LINE,
                             font=(FONT, 13, "bold"), justify="left", anchor="w", padx=tile_padding, pady=8,
                             command=lambda slot=index: self.select_item(slot))
            tile.grid(row=line, column=column, sticky="nsew", padx=(0, 5) if column == 0 else (5, 0), pady=(0, 7))
            tile.bind("<Configure>", wrap_tile)
            tile.bind("<MouseWheel>", scroll_cards)
            tile.bind("<FocusIn>", reveal_tile)
            self.tiles.append(tile)
        tools = row(section, SURFACE)
        self.control(ttk.Button, tools, text="上移", command=lambda: self.edit_list("up")).pack(side="left", padx=(0, 6))
        self.control(ttk.Button, tools, text="下移", command=lambda: self.edit_list("down")).pack(side="left", padx=(0, 6))
        self.alert_button = self.control(ttk.Button, tools, text="到價條件", command=self.edit_alert)
        self.alert_button.pack(side="left", padx=(0, 6))
        self.count = tk.StringVar()
        self.label(tools, variable=self.count, bg=SURFACE, color=MUTED).pack(side="left", padx=(4, 8))
        self.list_save = self.control(ttk.Button, tools, text="儲存清單", style="Primary.TButton", command=self.save_list)
        self.list_save.pack(side="right")
        self.control(ttk.Button, tools, text="重新載入已儲存清單", command=self.reload_list).pack(side="right", padx=7)

        def fit_cards(_):
            content = grid.winfo_reqheight()
            height = max(1, min(content, section.winfo_height() - tools.winfo_reqheight()))
            if height != int(viewport.cget("height")):
                viewport.configure(height=height)
            viewport.configure(scrollregion=(0, 0, grid.winfo_width(), content))
            if content > height:
                if not scrollbar.winfo_manager():
                    scrollbar.grid(row=0, column=1, sticky="ns")
            elif scrollbar.winfo_manager():
                scrollbar.grid_remove()
                viewport.yview_moveto(0)

        section.bind("<Configure>", fit_cards)
        grid.bind("<Configure>", fit_cards)
        self.render_list()

    def select_item(self, index):
        self.selected = index
        if index < len(self.items):
            item = self.items[index]
            self.market_box.current(MARKET_IDS.index(item["market"]))
            self.symbol.set(item["symbol"])
        self.render_list()

    def render_list(self):
        for index, tile in enumerate(self.tiles):
            item = self.items[index] if index < len(self.items) else None
            if item:
                market = self.word(MARKETS[item["market"]])
                caption = f"{item['symbol']}\n{item.get('name') or market} · {market}"
                if item.get("alert"):
                    alarm = item["alert"]
                    operator = ">=" if alarm["operator"] == "gte" else "<="
                    caption += f"\n{self.word('到價條件')} {operator} {alarm['price']}"
            else:
                caption = self.word("未設定")
            selected = index == self.selected
            tile.configure(text=caption, fg=ACCENT if selected else INK if item else MUTED,
                           bg=TINT if selected else WHITE, activebackground=TINT,
                           highlightbackground=ACCENT if selected else LINE)
        self.count.set(f"{len(self.items)} / 6")
        can_edit = self.revision and not ({"watchload", "watchsave"} & self.pending)
        self.list_save.configure(state="normal" if can_edit else "disabled")
        self.alert_button.configure(state="normal" if can_edit and self.selected < len(self.items) else "disabled")

    def set_list(self, items):
        self.items = [item_payload(item) for item in items]
        self.revision = self.manifest.revision(items)
        self.selected = min(self.selected, max(0, len(self.items) - 1))
        self.render_list()

    def reload_list(self):
        if "watchsave" in self.pending:
            return
        self.job("watchload", self.manifest.load, self.set_list)

    def edit_alert(self):
        if not self.revision or self.selected >= len(self.items) or {"watchload", "watchsave"} & self.pending:
            return
        slot = self.selected
        item = self.items[slot]
        window = tk.Toplevel(self.root)
        window.title(f"{self.word('到價條件')} · {item['symbol']}")
        window.transient(self.root)
        settings = card(window)
        settings.pack(fill="both", expand=True, padx=12, pady=12)
        fields = row(settings)
        fields.pack(fill="x")
        alarm = item.get("alert") or {}
        operator = ttk.Combobox(fields, values=(">=", "<="), state="readonly", width=4)
        operator.current(1 if alarm.get("operator") == "lte" else 0)
        operator.pack(side="left", padx=(0, 6))
        price = ttk.Entry(fields, width=19)
        price.insert(0, alarm.get("price", ""))
        price.pack(side="left", fill="x", expand=True)
        self.label(fields, item.get("currency", ""), size=10).pack(side="left", padx=(6, 0))

        def apply(raw):
            try:
                rule = price_rule(raw)
            except ValueError as error:
                self.show_error("到價條件", str(error), parent=window)
                return
            self.items[slot] = {**item, "alert": asdict(rule) if rule else None}
            self.render_list()
            self.feedback.set("到價條件已更新，請儲存清單。")
            window.destroy()

        def save():
            apply({"operator": "lte" if operator.current() == 1 else "gte", "price": price.get()})

        actions = row(settings)
        actions.pack(fill="x", pady=(10, 0))
        self.control(ttk.Button, actions, text="清除", command=lambda: apply(None)).pack(side="left")
        self.control(ttk.Button, actions, text="儲存設定", command=save).pack(side="right")
        price.bind("<Return>", lambda _: save())
        window.bind("<Escape>", lambda _: window.destroy())
        window.wait_visibility()
        window.grab_set()
        price.focus_set()

    def edit_list(self, action):
        if not self.revision or {"watchsave", "watchload"} & self.pending:
            return
        items, slot = self.items.copy(), self.selected
        if action in {"add", "replace"}:
            item = {"market": MARKET_IDS[self.market_box.current()], "symbol": self.symbol.get().strip().upper()}
            if action == "add":
                slot = len(items)
                items.append(item)
            elif slot < len(items):
                original = items[slot]
                if (original["market"], original["symbol"]) == (item["market"], item["symbol"]):
                    return
                items[slot] = item
            else:
                self.feedback.set("請先選擇要替換的卡片。")
                return
        elif slot >= len(items):
            return
        elif action == "remove":
            items.pop(slot)
            slot = min(slot, max(0, len(items) - 1))
        else:
            other = slot - 1 if action == "up" else slot + 1
            if not 0 <= other < len(items):
                return
            items[slot], items[other] = items[other], items[slot]
            slot = other
        try:
            keys = selections(items)
        except ValueError as error:
            self.feedback.set(str(error))
            return
        self.items = [{**item, "symbol": symbol} for item, (_, symbol) in zip(items, keys)]
        self.selected = slot
        if action in {"add", "replace"}:
            self.symbol.set("")
        self.feedback.set("尚未儲存的清單變更")
        self.render_list()

    def save_list(self):
        items, revision = self.items.copy(), self.revision

        def save():
            providers, _ = self.credentials.providers()
            if any(row["market"] == "KRAKEN" for row in items):
                providers.kraken.start()
            try:
                return self.manifest.save(items, providers, revision)
            finally:
                providers.stop()

        def done(value):
            self.set_list(value)
            self.feedback.set("自選清單已儲存。Kobo 下次成功讀取快照時會套用。")

        def failed(message):
            self.feedback.set(message)
            self.render_list()

        self.job("watchsave", save, done, failed=failed, message="正在驗證代號並儲存清單…")
        self.render_list()

    def build_sources(self, page):
        self.label(page, "行情來源與金鑰", size=17, bold=True, bg=SURFACE).pack(anchor="w")
        top = row(page, SURFACE)
        self.applied = self.text()
        self.label(top, variable=self.applied, size=10, color=MUTED, bg=SURFACE).pack(side="left", fill="x", expand=True)
        self.apply_button = self.control(ttk.Button, top, text="套用並重啟", style="Primary.TButton", command=self.restart)
        self.apply_button.pack(side="right")
        self.credential_text = {market: self.text() for market in MARKETS}
        for market, heading, detail in (
            ("TW", "富果 · 台股", "TWSE／TPEx 官方收盤備援"),
            ("US", "Alpaca · 美股／ETF", "IEX · Key ID 與 Secret Key"),
            ("KRAKEN", "Kraken · 加密貨幣", "公開現貨串流"),
        ):
            panel = card(page)
            panel.pack(fill="x", pady=(8, 0))
            main = row(panel)
            self.label(main, heading, size=12, bold=True).pack(side="left")
            self.label(main, variable=self.credential_text[market], color=ACCENT, size=10).pack(side="right")
            self.label(panel, detail, color=MUTED, size=10).pack(anchor="w", pady=(1, 4))
            line = row(panel)
            if market != "KRAKEN":
                self.control(ttk.Button, line, text="設定／更換", command=lambda m=market: self.edit_credentials(m)).pack(side="left", padx=(0, 6))
                self.control(ttk.Button, line, text="清除", command=lambda m=market: self.clear_credentials(m)).pack(side="left", padx=(0, 6))
            self.control(ttk.Button, line, text="測試連線", command=lambda m=market: self.test_source(m)).pack(side="left")
            self.label(line, variable=self.source_results[market], color=MUTED, size=10,
                  wraplength=445).pack(side="left", padx=10, fill="x", expand=True)
        self.credential_text["KRAKEN"].set("免金鑰")

    def refresh_credentials(self):
        try:
            values = self.credentials.status()
        except (OSError, ValueError) as error:
            self.feedback.set(str(error))
            self.credential_revision = None
            for market in ("TW", "US"):
                self.credential_text[market].set("設定無法讀取")
        else:
            self.credential_revision = values["revision"]
            self.credential_text["TW"].set(values["TW"] + (" · 延遲行情" if values["delayed"] else ""))
            self.credential_text["US"].set(values["US"])
        self.update_credential_applied()

    def update_credential_applied(self):
        state = self.state
        revision = getattr(self, "credential_revision", None)
        if revision is None:
            message = "受保護的行情設定無法讀取"
        elif state["kind"] != "panel":
            message = "設定已儲存，啟動服務時套用"
        elif state.get("legacy"):
            message = "由舊版入口啟動，請從原入口停止後重新啟動"
        elif not state.get("market_ready"):
            message = state.get("market_error") or "服務運行中，boboView 未能啟動"
        elif state.get("settings_revision") == revision:
            message = "目前服務已套用"
        elif state.get("owned"):
            message = "設定已儲存，等候重啟套用"
        else:
            message = "請從原入口停止外部服務後重新啟動"
        self.applied.set(message)
        self.apply_button.configure(state="normal" if state["kind"] == "panel" and state.get("owned") else "disabled")

    def edit_credentials(self, market):
        try:
            _, tw, us = self.credentials.resolved()
        except (OSError, ValueError) as error:
            self.feedback.set(str(error))
            return
        window = tk.Toplevel(self.root, bg=WHITE)
        window.title(self.word("富果行情設定" if market == "TW" else "Alpaca 行情設定"))
        window.transient(self.root)
        window.resizable(False, False)
        panel = tk.Frame(window, bg=WHITE, padx=23, pady=18)
        panel.pack(fill="both", expand=True)
        caption = "API 金鑰" if market == "TW" else "Key ID"
        self.label(panel, caption, bold=True).pack(anchor="w")
        first = ttk.Entry(panel, show="•", width=45)
        first.pack(fill="x", pady=(4, 9))
        delayed = tk.BooleanVar(value=tw[1])
        if market == "TW":
            self.control(ttk.Checkbutton, panel, text="使用延遲行情", variable=delayed).pack(anchor="w")
            self.label(panel, "金鑰留空可保留目前的金鑰，只調整延遲設定。", color=MUTED, size=10).pack(anchor="w", pady=8)
        else:
            self.label(panel, "Secret Key", bold=True).pack(anchor="w")
            secret = ttk.Entry(panel, show="•", width=45)
            secret.pack(fill="x", pady=(4, 9))
            if all(us):
                self.label(panel, "更換時請同時輸入新的 Key ID 與 Secret Key。", color=MUTED, size=10).pack(anchor="w", pady=(0, 8))

        def save():
            value = first.get().strip()
            if market == "TW":
                keys = [value or tw[0], delayed.get()]
            else:
                keys = [value, secret.get().strip()]
                if not all(keys):
                    self.show_error("無法儲存", "請同時輸入 Key ID 與 Secret Key。", parent=window)
                    return
            try:
                self.credentials.update(market, keys)
            except (OSError, ValueError) as error:
                self.show_error("無法儲存", str(error) if isinstance(error, ValueError)
                                     else "Windows 無法儲存受保護的行情設定。", parent=window)
                return
            window.destroy()
            self.credential_changed(market, "行情設定已儲存。")

        self.buttons(panel, ("儲存", save), ("取消", window.destroy)).pack(pady=(4, 0))
        window.bind("<Escape>", lambda _: window.destroy())
        window.grab_set()
        first.focus_set()

    def clear_credentials(self, market):
        caption = "富果" if market == "TW" else "Alpaca"
        if not self.ask_yes_no("清除行情金鑰", f"要清除 {caption} 金鑰並停用舊環境變數備援嗎？", parent=self.root):
            return
        try:
            self.credentials.update(market, ["", False] if market == "TW" else ["", ""])
        except (OSError, ValueError):
            self.feedback.set("Windows 無法清除受保護的行情設定。")
            return
        self.credential_changed(market, f"{caption} 金鑰已清除。")

    def credential_changed(self, market, message):
        self.source_results[market].set("設定已更新，請重新測試。")
        self.refresh_credentials()
        self.feedback.set(message)

    def test_source(self, market):
        result = self.source_results[market]
        task = "source-" + market
        if task in self.pending:
            return
        result.set("正在查詢行情…")

        def work():
            providers, revision = self.credentials.providers() if market != "KRAKEN" else (Providers(), None)
            return providers.test_source(market), revision

        def show(value):
            detail, revision = value
            if revision is None or revision == self.credential_revision:
                result.set(detail)
            else:
                result.set("設定已更新，請重新測試。")
        self.job(task, work, show, failed=result.set)

    def build_links(self, page):
        self.label(page, "Kobo 與工具", size=17, bold=True, bg=SURFACE).pack(anchor="w")
        pair = card(page)
        pair.pack(fill="x", pady=(12, 9))
        self.label(pair, "Kobo 配對", size=13, bold=True).pack(anchor="w")
        self.link_network, self.link_pairing = self.text(), self.text()
        self.label(pair, variable=self.link_network, color=MUTED).pack(fill="x", pady=(4, 0))
        self.label(pair, variable=self.link_pairing, color=MUTED, wraplength=720).pack(fill="x", pady=(3, 9))
        line = self.buttons(pair, ("複製配對網址", self.copy_pairing), ("開啟本機預覽", self.preview),
                       ("USB 安裝／重新配對", self.select_kobo))
        self.copy_button = line.winfo_children()[0]
        self.copy_button.configure(state="disabled")

        hook = card(page)
        hook.pack(fill="x")
        self.label(hook, "全域 Hooks", size=13, bold=True).pack(anchor="w")
        self.link_hook_text = {}
        for agent, name in AGENT_NAMES.items():
            ttk.Separator(hook).pack(fill="x", pady=(7, 4))
            line = row(hook)
            self.label(line, name, bold=True).pack(side="left")
            self.control(ttk.Button, line, text="發送測試事件", command=lambda key=agent: self.test_hooks(key)).pack(side="right")
            self.control(ttk.Button, line, text="安裝／修復 Hooks", command=lambda key=agent: self.repair_hooks(key)).pack(
                side="right", padx=(0, 6))
            self.link_hook_text[agent] = self.text("正在檢查…")
            details = row(hook)
            self.label(details, variable=self.link_hook_text[agent], color=MUTED, size=10).pack(side="left")
            self.label(details, variable=self.hook_result[agent], color=MUTED, size=10, wraplength=310).pack(side="right")

    def refresh_links(self, state, known, age):
        url = self.url
        self.copy_button.configure(state="normal" if url else "disabled")
        if url:
            active = endpoint(url)
            self.link_network.set(f"區網 · {active['address']} · 連接埠 {active['port']} · 配對碼 ••••")
            if age is not None and age <= 150:
                self.link_pairing.set("近期已收到區網取圖請求。")
            elif known and (known.get("different") or any(known.get(key) != value for key, value in active.items())):
                self.link_pairing.set("Windows 網路已變更。新版 Kobo 會自動重連，舊版需更新配對。")
            elif known and all(known.get(key) == value for key, value in active.items()):
                self.link_pairing.set("已核對 Kobo 配對設定，等待實機取圖。")
            else:
                self.link_pairing.set("網址可用。接上 Kobo 可確認裝置上的配對設定。")
        elif state.get("mode") == "local":
            self.link_network.set(f"本機預覽 · 127.0.0.1 · 連接埠 {state['port']}")
            self.link_pairing.set("請切到區網模式並啟動服務，以取得 Kobo 配對網址。")
        else:
            selected = self.interfaces.get(self.interface.get()) if self.mode_box.current() == 0 else None
            address = f"{selected.ip} · " if selected else ""
            self.link_network.set(f"{address}連接埠 {state['port']} · 目前無區網配對網址")
            self.link_pairing.set("等待可用的 Windows 私人網路。" if state.get("mode") == "lan"
                                  else "啟動區網服務後可複製網址，或透過 USB 安裝。")

    def copy_pairing(self):
        if self.url:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.url)
            self.feedback.set("配對網址已複製。")

    def select_kobo(self):
        if "usb-write" in self.pending:
            return
        self.job("usb-scan", find_kobos, self.confirm_kobo, message="正在尋找 USB 上的 Kobo…")

    def confirm_kobo(self, devices):
        if not devices:
            self.feedback.set("找不到相容的 Kobo Libra H2O。請接上 USB，在 Kobo 上點「連接」，再試一次。")
            return
        window = tk.Toplevel(self.root, bg=WHITE)
        window.title(self.word("確認 Kobo 目標"))
        window.transient(self.root)
        window.resizable(False, False)
        panel = tk.Frame(window, bg=WHITE, padx=22, pady=17)
        panel.pack(fill="both", expand=True)
        self.label(panel, "選擇要寫入的 Kobo Libra H2O", bold=True).pack(anchor="w")
        descriptions = [f"{drive} · {self.word('韌體')} {revision}" for drive, _, revision in devices]
        target = ttk.Combobox(panel, state="readonly", values=descriptions, width=38)
        target.pack(fill="x", pady=7)
        if len(devices) == 1:
            target.current(0)
        pair_url = self.url
        reconnect = bool(self.state.get("native_reconnect"))
        note = ("將安裝並套用目前的 Windows 區網配對。"
                if pair_url else "目前沒有區網服務，將安裝並保留 Kobo 現有配對。")
        self.label(panel, note, color=MUTED).pack(anchor="w", pady=(0, 9))

        def confirm():
            index = target.current()
            if index < 0:
                return
            selected = devices[index]
            if not self.ask_yes_no("確認寫入 Kobo", f"要更新 {selected[0]} 上的 boboCoding 嗎？", parent=window):
                return
            window.destroy()
            self.job("usb-write", lambda: write_pairing(self.directory, selected, pair_url, reconnect=reconnect),
                     lambda result: self.feedback.set(f"已寫入 {result[0]}。請安全退出 USB 並重開 Kobo。"),
                     message="正在寫入 Kobo，請保持 USB 連接…")

        self.buttons(panel, ("確認安裝", confirm), ("取消", window.destroy))
        window.grab_set()

    def repair_hooks(self, agent):
        try:
            port = self.state["port"] if self.state["kind"] == "panel" else self.get_hook_port()
        except ValueError as error:
            self.feedback.set(str(error))
            return

        def work():
            return hook_config.save_hooks(hook_config.global_hooks_path(agent), hook_config.make_config(port, agent),
                                          repair=True, agent=agent)

        self.job(f"hook-setup-{agent}", work, lambda _: self.feedback.set(hook_config.HOOK_READY[agent]),
                 message=f"正在合併 {AGENT_NAMES[agent]} 全域 Hooks…")

    def get_hook_port(self):
        try:
            port = int(self.port.get())
            if 1 <= port <= 65535:
                return port
        except ValueError:
            pass
        raise ValueError("請先輸入有效的連接埠。")

    def test_hooks(self, agent):
        result = self.hook_result[agent]
        if self.state["kind"] != "panel":
            result.set("請先啟動 Windows 服務。")
            return
        task = f"hook-test-{agent}"
        if task in self.pending:
            return
        result.set("正在發送測試事件…")
        port = self.state["port"]
        self.job(task, lambda: hook_config.test_animation(
            port, lambda text: self.mail.put(("", result.set, text)), agent),
            lambda _: result.set("Windows 已接收測試工作中與完成事件。"), failed=result.set)

    def hide(self):
        if self.tray and self.tray.add():
            self.root.withdraw()
        else:
            self.root.iconify()

    def show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def popup_menu(self):
        self.menu.entryconfigure(1, state="normal" if self.state.get("owned") else "disabled")
        try:
            self.menu.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())
        finally:
            self.menu.grab_release()

    def exit(self):
        if self.closing:
            return
        if "usb-write" in self.pending:
            self.feedback.set("請等 Kobo 安裝完成再結束控制台。")
            return
        if self.service.process is not None or "service" in self.pending:
            self.show()
            if not self.ask_yes_no("結束控制台", "結束控制台會同時停止由控制台啟動的 Windows 服務。要繼續嗎？", parent=self.root):
                return
        self.closing = True

        def done(_):
            if self.taskbar:
                self.taskbar.close()
            if self.tray:
                self.tray.close()
            self.exited = True
            self.root.destroy()

        if "service" in self.pending or self.service.process is not None:
            def failed(message):
                self.closing = False
                self.feedback.set(message)
                self.root.after(120, self.poll)
            self.job("exit", self.service.close, done, failed=failed, message="正在關閉 Windows 服務…")
        else:
            done(None)


def main():
    directory = settings_directory()
    instance = Instance(directory)
    try:
        if not instance.first:
            return 0
        identify_process()
        root = tk.Tk()
        root.withdraw()
        console = Console(root, directory, instance)
        root.deiconify()
        root.mainloop()
        return 0
    finally:
        instance.close()
