"""Shared interface vocabulary. Callers pass UI copy, never user content."""

import json
import re
from functools import lru_cache

ZH = "zh-TW"
EN = "en"
LANGUAGES = {ZH: "繁體中文", EN: "English"}

KOBO_EN = {
    "桌上寵物": "Desk pet",
    "換寵物": "Change pet",
    "寵物回報": "Pet report",
    "連線中": "Connecting",
    "正在連線到工作台": "Connecting to Windows",
    "短動畫": "Animations",
    "預覽情境": "Demo scenarios",
    "展示模式": "Demo mode",
    "請啟用瀏覽器的 JavaScript 來讀取任務。": "Enable JavaScript to see task updates.",
    "待機": "Idle",
    "我在這裡等你。": "I'm here when you need me.",
    "工作中": "Working",
    "Codex 正在處理任務。": "Codex is working on a task.",
    "等你回覆": "Waiting for you",
    "有一件事需要你確認。": "Something needs your attention.",
    "已完成": "Done",
    "Codex 已結束這輪任務。": "Codex finished this turn.",
    "需處理": "Needs attention",
    "執行遇到問題。": "The task ran into a problem.",
    "離線": "Offline",
    "暫時連不上工作台。": "Can't reach Windows right now.",
    "找不到寵物素材": "Pet artwork unavailable",
    "進度待更新": "Update pending",
    "上次回報": "Last report",
    "進度": "Progress",
    "便條": "Note",
    "波波": "Bobo",
    "米粒": "Mili",
    "執行": "Work",
    "等你": "Waiting",
    "完成": "Done",
    "M8 樣本外驗收": "M8 out-of-sample review",
    "檢查行情資料": "Check market data",
    "樣本外回測": "Run out-of-sample test",
    "輸出驗收報告": "Export review report",
    "行情資料整理好了。我正在算費後績效。": "The data is ready. I'm calculating returns after fees.",
    "有一段行情少了資料，等你決定怎麼處理。": "Some market data is missing. How should I handle it?",
    "回測跑完了。費後績效與最大回撤已寫入報告，等你驗收。":
        "The backtest is done. Returns after fees and max drawdown are in the report.",
    "{name} 有問題等你回答": "{name} has a question",
    "請回到電腦上的 {name} 回覆。": "Reply in {name} on your computer.",
    "等你從選項中做選擇。": "Choose from the available options.",
    "等你核准執行指令。": "Waiting for approval to run a command.",
    "等你核准變更檔案。": "Waiting for approval to change files.",
    "{name} 正在處理任務": "{name} is working",
    "{name} 需要你確認": "{name} needs approval",
    "{name} 已結束這輪任務": "{name} finished this turn",
    "{name} 執行遇到問題": "{name} ran into a problem",
    "準備專注": "Ready to focus",
    "開始 25 分鐘": "Start 25 min",
    "開始專注": "Start focus",
    "節奏": "Rhythm",
    "短專注": "Short focus",
    "經典": "Classic",
    "長專注": "Long focus",
    "第 {round}／4 輪": "Round {round} / 4",
    "休息 {minutes} 分鐘": "{minutes} min break",
    "專注中": "Focusing",
    "暫停": "Pause",
    "專注暫停": "Focus paused",
    "繼續": "Resume",
    "專注結束": "Focus complete",
    "專注完成": "Focus complete",
    "開始休息": "Start break",
    "開始長休息": "Start long break",
    "開始長休": "Start long break",
    "長休息中": "On a long break",
    "長休息暫停": "Long break paused",
    "長休息結束": "Long break complete",
    "長休結束": "Long break complete",
    "休息中": "On a break",
    "休息暫停": "Break paused",
    "休息結束": "Break complete",
    "開始下一輪": "Start next round",
    "開始下一組": "Start next set",
    "結束本輪": "End round",
    "有問題待答": "Reply needed",
    "返回桌寵": "Back to pet",
    "← 返回桌寵": "← Desk pet",
    "專注房間": "Focus room",
    "分鐘": "min",
    "未設定": "Empty slot",
    "近 24 小時": "Past 24h",
    "較昨收": "Prev. close",
    "示意行情": "Demo quotes",
    "區網離線": "LAN offline",
    "台灣時間 · 每 60 秒檢查": "Taiwan time · 60s",
}


def language_code(value):
    return value if value in LANGUAGES else ZH


def tr(language, message, **values):
    if language == EN:
        message = KOBO_EN.get(message, CONSOLE_EN.get(message, MARKET_EN.get(message, message)))
    return message.format(**values) if values else message


def localized_asset(name):
    return name.removesuffix(".pbm") + "-en.pbm"


def web_translations():
    return ("window.BOBO_EN = " + json.dumps(KOBO_EN, ensure_ascii=False) + ";\n").encode("utf-8")


# Provider values are also consumed by the existing Chinese settings page.
# Keep the provider labels stable and translate them at the display boundary.
MARKET_EN = {
    "到價": "Alert",
    "{price} {currency} 以上": "At or above {price} {currency}",
    "{price} {currency} 以下": "At or below {price} {currency}",
    "到價條件": "Price alert",
    "首次到價": "First reached",
    "到價條件格式錯誤。": "Invalid price alert format.",
    "請輸入有效的正數到價價格。": "Enter a valid positive alert price.",
    "到價條件已更新，請儲存清單。": "Price alert updated. Save the watchlist to apply it.",
    "← 六卡總覽": "← Watchlist",
    "今日走勢": "Today's chart",
    "分時走勢": "Intraday chart",
    "分時資料不足": "Not enough intraday data",
    "載入中": "Loading…",
    "正規盤 · IEX · 美東時間": "Regular session · IEX · Eastern time",
    "近 24 小時 · 台北時間": "Last 24 hours · Taipei time",
    "盤中資料累積中": "Waiting for more session data",
    "走勢更新中斷": "Chart update interrupted",
    "區間截至": "Last completed bar",
    "報價": "Quote",
    "報價與到價 · 台北時間": "Quotes & alerts · Taipei time",
    "請在 Windows 安裝 tzdata": "Install tzdata on Windows",
    "查無美股交易時段": "No US trading session found",
    "走勢標的與請求不符": "Chart symbol did not match",
    "無法取得詳情": "Can't load details",
    "收盤": "Close",
    "最近成交": "Last trade",
    "IEX 成交": "IEX trade",
    "未取價": "No quote",
    "台灣時間": "Taiwan time",
    "供應商回應超過大小上限": "Provider response too large",
    "行情權限不足": "Quote access denied",
    "找不到代號或交易對": "Symbol or pair not found",
    "供應商查詢過於頻繁": "Provider rate limited",
    "供應商暫時無法提供資料": "Provider unavailable",
    "查詢逾時": "Request timed out",
    "供應商連線憑證驗證失敗": "Provider certificate check failed",
    "無法連線到供應商": "Provider unreachable",
    "供應商回應無法讀取": "Unreadable provider response",
    "未知的官方收盤來源": "Unknown closing price source",
    "官方收盤查詢逾時": "Closing price request timed out",
    "官方收盤憑證驗證失敗": "Closing price certificate check failed",
    "官方收盤連線失敗": "Closing price source unreachable",
    "官方收盤回應超過大小上限": "Closing price response too large",
    "無法讀取官方收盤資料": "Can't read official closing prices",
    "收盤價": "Close",
    "尚無收盤價": "No closing price",
    "Kraken 連線中": "Kraken connecting",
    "Kraken 不支援此交易對": "Unsupported Kraken pair",
    "最新成交": "Last trade",
    "更新中斷": "Updates interrupted",
    "等候 Kraken 成交": "Waiting for a Kraken trade",
    "缺少 websocket-client": "websocket-client missing",
    "Kraken 串流逾時": "Kraken stream timed out",
    "Kraken 連線中斷": "Kraken disconnected",
    "Kraken 無法訂閱交易對清單": "Kraken subscription failed",
    "Kraken 已連線": "Kraken connected",
    "Kraken 憑證驗證失敗": "Kraken certificate check failed",
    "Kraken 達到連線額度限制（HTTP 429）": "Kraken rate limited (HTTP 429)",
    "IEX 尚無成交": "No IEX trade",
    "IEX 行情": "IEX quote",
    "富果盤中待更新": "Waiting for Fugle intraday quote",
    "IEX 行情待更新": "Waiting for IEX quote",
    "缺少 Alpaca 金鑰": "Alpaca keys missing",
    "認證失敗（HTTP 401）": "Authentication failed (HTTP 401)",
    "認證或行情權限不足（HTTP 403）": "Authentication or quote access denied (HTTP 403)",
    "達到供應商查詢額度限制（HTTP 429）": "Provider rate limited (HTTP 429)",
    "富果": "Fugle",
    "未設定完整的 Key ID 與 Secret Key": "Key ID and Secret Key required",
    "供應商回應格式錯誤": "Invalid provider response",
    "未在測試時間內收到成交與 24 小時漲跌幅": "No trade and 24h change received during the test",
    "缺少富果金鑰": "Fugle key missing",
    "富果查無此代號": "Symbol not found on Fugle",
    "部分來源中斷": "Some sources unavailable",
    "官方收盤查詢未完成": "Official closing price request failed",
    "官方上市／上櫃收盤表找不到代號": "Symbol absent from TWSE and TPEx closing prices",
    "Alpaca 查無此美股或 ETF": "US stock or ETF not found on Alpaca",
    "富果尚無成交行情": "No Fugle trade",
    "休市": "Market closed",
    "已收盤": "Session closed",
    "盤中": "Market open",
    "延遲": "Delayed",
    "富果盤中／收盤": "Fugle intraday / close",
    "官方來源部分或全部中斷": "Official sources partly or fully unavailable",
    "官方收盤更新中斷": "Official close unavailable",
    "官方尚無此股收盤": "No official close",
    "等候報價": "Waiting for quote",
    "IEX 更新中斷": "IEX updates interrupted",
    "台積電": "TSMC",
    "比特幣": "Bitcoin",
    "以太幣": "Ethereum",
    "萊特幣": "Litecoin",
    "狗狗幣": "Dogecoin",
    "元大台灣50": "Yuanta Taiwan 50",
}


CONSOLE_EN = {
    "boboCoding 控制台": "boboCoding Console",
    "控制台": "Console",
    "總覽": "Overview",
    "行情來源": "Quote Sources",
    "Kobo 與工具": "Kobo & Agents",
    "儲存語言": "Save language",
    "已儲存語言。Kobo 網頁重新整理後套用。原生版下次開啟並連上 Windows 時套用。":
        "Language saved. Reload the Kobo web page. The native app applies it the next time it opens and connects to Windows.",
    "無法儲存語言設定。請確認本機設定資料夾。": "Can't save the language. Check the local settings folder.",
    "請選擇支援的語言。": "Choose a supported language.",
    "開啟控制台": "Open console",
    "停止服務": "Stop service",
    "結束控制台": "Exit console",
    "系統匣無法使用，關閉時會最小化視窗。": "System tray unavailable. Closing will minimize the window.",
    "無法註冊系統匣視窗。": "Can't register the system tray window.",
    "無法建立系統匣視窗。": "Can't create the system tray window.",
    "本機操作失敗，請確認檔案、連線或套件後重試。": "Check local files, connectivity and dependencies, then retry.",
    "操作未完成，請重試。": "The operation didn't finish. Try again.",
    "可執行修復": "Repair available",
    "無法檢查 Hooks 設定": "Can't check hook settings",
    "Windows 服務": "Windows service",
    "正在檢查…": "Checking…",
    "啟動服務": "Start service",
    "停止": "Stop",
    "重啟": "Restart",
    "本機預覽": "Local preview",
    "連線模式與網路": "Connection and network",
    "區網模式": "LAN mode",
    "本機預覽模式": "Local preview",
    "自動選擇網路": "Select network automatically",
    "自動使用可用的 Windows 私人網路。換網後 Kobo 將重新尋找已配對的電腦。":
        "Follow the trusted Windows network. Kobo finds its paired PC after a network change.",
    "等待可用的 Windows 私人網路。": "Waiting for a trusted Windows network.",
    "Windows 網路已變更。新版 Kobo 會自動重連，舊版需更新配對。":
        "Windows network changed. An updated Kobo reconnects automatically. Older installations need re-pairing.",
    "連接埠": "Port",
    "儲存設定": "Save settings",
    "重新偵測": "Rescan",
    "尚未觀測到取圖": "No image requests yet",
    "正在檢查全域 Hooks…": "Checking global hooks…",
    "Kobo 取圖": "Kobo image requests",
    "工具全域 Hooks": "Global agent hooks",
    "等候 Windows 服務": "Waiting for Windows service",
    "台股": "TW stocks",
    "美股／ETF": "US stocks / ETFs",
    "桌上便條": "Desk note",
    "僅待機顯示": "Shown when idle",
    "儲存": "Save",
    "清除": "Clear",
    "無法載入桌上便條，請確認繪圖環境，或重新儲存便條。": "Can't load the note. Check the rendering setup or save the note again.",
    "缺少用於 Kobo 繪圖的 Pillow 套件，無法檢查便條版面。": "Install Pillow to check the Kobo note layout.",
    "無法儲存桌上便條，請確認本機設定資料夾與繪圖字型。": "Can't save the note. Check the local settings folder and fonts.",
    "已儲存桌上便條。": "Desk note saved.",
    "已清除桌上便條。": "Desk note cleared.",
    "便條請使用文字與換行。": "Use plain text and line breaks in desk notes.",
    "無法偵測 Windows 私人網路。": "Can't find a private Windows network.",
    "僅此電腦可預覽。Kobo 連線請使用區網模式。": "Preview is available on this computer. Use LAN mode to connect a Kobo.",
    "請選擇與 Kobo 同網路的私人介面。原先選擇無法使用時，請重新選擇。":
        "Choose a private interface on the same network as your Kobo.",
    "Kobo 與 Windows 請連到同一網路。變更介面或連接埠後請重新啟動服務。":
        "Connect Kobo and Windows to the same network. Restart after changing the interface or port.",
    "無法讀取控制台的網路設定，請重新選擇並儲存。": "Can't load network settings. Select them again and save.",
    "請選擇有效的網路模式與介面。": "Choose a valid connection mode and network interface.",
    "連接埠必須是 1 到 65535 的整數。": "Port must be an integer from 1 to 65535.",
    "請先選擇與 Kobo 同網路的私人介面。": "Select a private interface on the same network as your Kobo.",
    "已儲存網路設定。": "Network settings saved.",
    "已儲存網路設定。運作中的服務須重啟才會套用。": "Network settings saved. Restart the service to apply them.",
    "請先從原啟動入口停止外部服務，再由控制台啟動。":
        "Stop the service from the launcher that started it, then start it here.",
    "選定的網路介面已變更，請重新偵測與選擇。": "The selected interface changed. Rescan and choose it again.",
    "原先的私人網路介面無法使用，請重新選擇。": "The saved network interface is unavailable. Choose another.",
    "控制台正在關閉。": "The console is closing.",
    "服務正在啟動。": "The service is starting.",
    "Windows 服務未能啟動。請確認 Python、網路介面及本機配對碼設定。":
        "Windows service couldn't start. Check Python, the network interface and local pairing settings.",
    "Windows 服務已啟動。": "Windows service started.",
    "正在啟動 Windows 服務…": "Starting Windows service…",
    "正在重啟 Windows 服務…": "Restarting Windows service…",
    "請在原本的啟動入口停止服務。": "Stop the service from the launcher that started it.",
    "Windows 服務目前未啟動。": "Windows service is stopped.",
    "Windows 服務已停止。": "Windows service stopped.",
    "正在停止 Windows 服務…": "Stopping Windows service…",
    "已停止": "Stopped",
    "運行中": "Running",
    "連接埠已被占用": "Port in use",
    "正在啟動": "Starting",
    "外部啟動": "Started elsewhere",
    "最近有取圖": "Recently fetched",
    "近期未取圖": "No recent fetch",
    "舊版服務無法提供取圖記錄": "Older service doesn't report image requests",
    "尚未觀測到 Kobo 取圖": "No Kobo image requests yet",
    "等候 Windows 服務啟動": "Waiting for Windows service",
    "清單尚無此市場標的": "No symbols for this market",
    "服務未提供行情狀態": "Service has no quote status",
    "免金鑰": "No key required",
    "尚未觀測到服務連線": "No service connection observed yet",
    "請先啟動 Windows 服務。舊版服務請使用原啟動視窗的預覽網址。":
        "Start the Windows service. For an older service, use the preview link in its launcher.",
    "boboView 自選清單": "boboView Watchlist",
    "由左至右、由上至下對應 Kobo 的六個卡位。": "Kobo displays these six slots left to right, top to bottom.",
    "代號或交易對": "Symbol or pair",
    "新增": "Add",
    "替換所選": "Replace",
    "移除所選": "Remove",
    "上移": "Move up",
    "下移": "Move down",
    "儲存清單": "Save watchlist",
    "重新載入已儲存清單": "Reload saved list",
    "未設定": "Not set",
    "請先選擇要替換的卡片。": "Select a slot to replace.",
    "尚未儲存的清單變更": "Unsaved watchlist changes",
    "自選清單已儲存。Kobo 下次成功讀取快照時會套用。": "Watchlist saved. Kobo will apply it on the next successful fetch.",
    "正在驗證代號並儲存清單…": "Checking symbols and saving the list…",
    "自選清單最多六檔。": "The watchlist holds up to six symbols.",
    "自選項目格式錯誤。": "Invalid watchlist entry.",
    "請輸入有效的標的，例如台股 2330、美股 AAPL 或 Kraken BTC/USD。":
        "Enter a valid symbol, such as TW 2330, US AAPL or Kraken BTC/USD.",
    "無法讀取已儲存的 boboView 清單。": "Can't read the saved boboView watchlist.",
    "自選清單已由另一個視窗更新。請重新載入後再儲存。": "Another window updated the watchlist. Reload before saving.",
    "行情來源與金鑰": "Quote sources and API keys",
    "套用並重啟": "Apply and restart",
    "富果 · 台股": "Fugle · TW stocks",
    "TWSE／TPEx 官方收盤備援": "TWSE / TPEx official closing prices as fallback",
    "Alpaca · 美股／ETF": "Alpaca · US stocks / ETFs",
    "IEX · Key ID 與 Secret Key": "IEX · Key ID and Secret Key",
    "Kraken · 加密貨幣": "Kraken · Crypto",
    "公開現貨串流": "Public spot market feed",
    "設定／更換": "Set or replace",
    "測試連線": "Test connection",
    "尚未執行測試": "Connection not tested",
    "設定無法讀取": "Settings unavailable",
    "延遲行情": "Delayed quotes",
    "受保護的行情設定無法讀取": "Can't read protected quote settings",
    "設定已儲存，啟動服務時套用": "Saved. Settings apply when the service starts.",
    "由舊版入口啟動，請從原入口停止後重新啟動": "Restart from the original launcher to apply settings.",
    "服務運行中，boboView 未能啟動": "Service is running. boboView couldn't start.",
    "目前服務已套用": "Settings are active",
    "設定已儲存，等候重啟套用": "Saved. Restart to apply settings.",
    "請從原入口停止外部服務後重新啟動": "Stop and restart the service from the original launcher.",
    "缺少用於 Kobo 繪圖的 Pillow 套件。": "Pillow is required to render Kobo images.",
    "無法讀取本機行情設定或自選清單。": "Can't read quote settings or the watchlist.",
    "富果行情設定": "Fugle settings",
    "Alpaca 行情設定": "Alpaca settings",
    "API 金鑰": "API key",
    "使用延遲行情": "Use delayed quotes",
    "金鑰留空可保留目前的金鑰，只調整延遲設定。": "Leave the key blank to keep it and change only the delay setting.",
    "更換時請同時輸入新的 Key ID 與 Secret Key。": "Enter both a new Key ID and a new Secret Key.",
    "無法儲存": "Couldn't save",
    "請同時輸入 Key ID 與 Secret Key。": "Enter both the Key ID and the Secret Key.",
    "Windows 無法儲存受保護的行情設定。": "Windows couldn't save the protected quote settings.",
    "Windows 無法清除受保護的行情設定。": "Windows couldn't clear the protected quote settings.",
    "Windows 無法讀寫受保護的行情設定。": "Windows couldn't access the protected quote settings.",
    "無法解開本機行情設定，請使用原本的 Windows 帳戶。": "Use the Windows account that saved the protected quote settings.",
    "金鑰包含無法使用的空格或字元，請重新核對。": "The key contains invalid spaces or characters. Check it and try again.",
    "Windows 使用者保護": "Windows user protection",
    "Windows 環境變數": "Windows environment",
    "已清除": "Cleared",
    "行情設定已儲存。": "Quote settings saved.",
    "取消": "Cancel",
    "清除行情金鑰": "Clear API keys",
    "設定已更新，請重新測試。": "Settings changed. Run the test again.",
    "正在查詢行情…": "Fetching a quote…",
    "Kobo 配對": "Kobo pairing",
    "複製配對網址": "Copy pairing URL",
    "開啟本機預覽": "Open local preview",
    "USB 安裝／重新配對": "Install / pair via USB",
    "全域 Hooks": "Global hooks",
    "發送測試事件": "Send test event",
    "安裝／修復 Hooks": "Install / repair hooks",
    "尚未測試": "Not tested",
    "Windows 位址、連接埠或配對碼已變更。請用 USB 重新配對。":
        "The Windows address, port or pairing code changed. Pair again via USB.",
    "近期已收到區網取圖請求。": "Received a recent LAN image request.",
    "已核對 Kobo 配對設定，等待實機取圖。": "Kobo pairing verified. Waiting for an image request.",
    "網址可用。接上 Kobo 可確認裝置上的配對設定。": "Pairing URL ready. Connect Kobo to verify the settings on the device.",
    "請切到區網模式並啟動服務，以取得 Kobo 配對網址。": "Start the service in LAN mode to get a Kobo pairing URL.",
    "目前無區網配對網址": "No LAN pairing URL",
    "啟動區網服務後可複製網址，或透過 USB 安裝。": "Start LAN service to copy a pairing URL, or install via USB.",
    "配對網址已複製。": "Pairing URL copied.",
    "正在尋找 USB 上的 Kobo…": "Looking for Kobo over USB…",
    "找不到相容的 Kobo Libra H2O。請接上 USB，在 Kobo 上點「連接」，再試一次。":
        "No compatible Kobo Libra H2O found. Connect USB, tap Connect on Kobo, and try again.",
    "確認 Kobo 目標": "Confirm Kobo device",
    "選擇要寫入的 Kobo Libra H2O": "Select a Kobo Libra H2O to update",
    "韌體": "Firmware",
    "將安裝並套用目前的 Windows 區網配對。": "The installer will apply the current Windows LAN pairing.",
    "目前沒有區網服務，將安裝並保留 Kobo 現有配對。":
        "LAN service is unavailable. The installer will keep the Kobo's existing pairing.",
    "確認寫入 Kobo": "Confirm Kobo update",
    "正在寫入 Kobo，請保持 USB 連接…": "Updating Kobo. Keep USB connected…",
    "確認安裝": "Install",
    "USB 裝置已變更，請重新選擇 Kobo。": "USB device changed. Select the Kobo again.",
    "請先輸入有效的連接埠。": "Enter a valid port first.",
    "請先啟動 Windows 服務。": "Start the Windows service first.",
    "正在發送測試事件…": "Sending test events…",
    "Windows 已接收測試工作中與完成事件。": "Windows received the working and completed test events.",
    "Windows 已接受測試「工作中」事件。": "Windows received the working test event.",
    "Windows 已接受測試「已完成」事件。": "Windows received the completed test event.",
    "Windows 寵物服務沒有接到測試事件。請先開 start-windows.cmd，並確認連接埠。":
        "Windows didn't receive the test event. Run start-windows.cmd and check the port.",
    "請在 Codex 的 Hooks 設定審閱並信任。": "Review and trust the hooks in Codex.",
    "請在 Antigravity 的 Hooks 設定確認已啟用。": "Check that the hooks are enabled in Antigravity.",
    "請重新啟動 Claude Code，並於 /hooks 確認設定。": "Restart Claude Code and verify the settings with /hooks.",
    "請重新啟動 Gemini CLI，並於 /hooks 確認設定。": "Restart Gemini CLI and verify the settings with /hooks.",
    "請把桌上寵物放在無空白及特殊符號的路徑，例如 C:\\kobo-desk-pet。":
        "Use a boboCoding folder without spaces or special characters, for example C:\\kobo-desk-pet.",
    "全域 Hooks 檔案格式無法讀取。": "Can't read the global hooks file.",
    "全域 Hooks 事件格式無法讀取。": "Can't read the global hook events.",
    "請等 Kobo 安裝完成再結束控制台。": "Wait for the Kobo installation before closing the console.",
    "結束控制台會同時停止由控制台啟動的 Windows 服務。要繼續嗎？":
        "Closing the console also stops the Windows service it started. Continue?",
    "正在關閉 Windows 服務…": "Stopping Windows service…",
}


CONSOLE_REPORTS = tuple((re.compile(source), target) for source, target in (
    (r"已設定 (\d+/\d+) 個事件", "{} events configured"),
    (r"已設定 (\d+/\d+) 個工具", "{} agents configured"),
    (r"埠 (\d+)", "port {}"),
    (r"舊埠 (.*)", "old ports {}"),
    (r"最多 (\d+) 字", "Up to {} characters"),
    (r"(\d+ / \d+) 檔已取價", "{} symbols quoted"),
    (r"便條最多 (\d+) 字，換行也算一字。", "A note can contain up to {} characters, including line breaks."),
    (r"便條在 Kobo 對話框最多顯示 (\d+) 行，請減少換行。", "The note must fit in {} lines on Kobo. Remove some line breaks."),
    (r"服務程序已結束（代碼 (-?\d+)）。請重試或檢查連接埠。", "Service exited (code {}). Check the port and try again."),
    (r"連接埠 (\d+) 已有 boboCoding 服務。請先從原入口停止。", "boboCoding is already running on port {}. Stop it from the original launcher."),
    (r"連接埠 (\d+) 已由其他程式占用。請選擇另一個連接埠。", "Another program uses port {}. Choose another port."),
    (r"啟動時發現連接埠 (\d+) 已有其他服務。", "Startup found another service on port {}."),
    (r"連接埠 (\d+) 已被占用，原本的服務繼續執行。", "Port {} is in use. The original service is still running."),
    (r"(\S+) 已在清單中。", "{} is already on the watchlist."),
    (r"要清除 (.*) 金鑰並停用舊環境變數備援嗎？", "Clear {} keys and disable the environment variable fallback?"),
    (r"(.*) 金鑰已清除。", "{} keys cleared."),
    (r"區網 · (\S+) · 連接埠 (\d+) · 配對碼 ••••", "LAN · {} · port {} · code ••••"),
    (r"本機預覽 · 127\.0\.0\.1 · 連接埠 (\d+)", "Local preview · 127.0.0.1 · port {}"),
    (r"連接埠 (\d+)", "Port {}"),
    (r"要更新 (.*) 上的 boboCoding 嗎？", "Update boboCoding on {}?"),
    (r"已寫入 (.*)。請安全退出 USB 並重開 Kobo。", "Updated {}. Eject USB safely and restart Kobo."),
    (r"正在合併 (.*) 全域 Hooks…", "Merging global hooks for {}…"),
    (r"(.*) 中的 (.*) 格式無法合併。", "Can't merge {} ({}, invalid event format)."),
    (r"(.*) 在安裝期間被變更，請重新執行安裝。", "{} changed during installation. Run the installer again."),
))


@lru_cache(maxsize=256)
def console_text(language, value):
    if language != EN:
        return value
    if value in CONSOLE_EN:
        return CONSOLE_EN[value]
    for source, target in CONSOLE_REPORTS:
        if match := source.fullmatch(value):
            return target.format(*(MARKET_EN.get(part, part) for part in match.groups()))
    provider = market_text(language, value)
    if provider != value and not re.search(r"[\u3400-\u9fff]", provider):
        return provider
    for separator in ("\n", " · "):
        if separator in value:
            return separator.join(console_text(language, part) for part in value.split(separator))
    symbol, separator, problem = value.partition("：")
    if separator and re.fullmatch(r"[A-Z0-9./^=-]+", symbol):
        return f"{symbol}: {console_text(language, problem)}"
    return KOBO_EN.get(value, provider)


def market_text(language, value):
    if language != EN:
        return value
    exact = MARKET_EN.get(value)
    if exact:
        return exact
    # Modes combine diagnostics using the same separators as the provider UI.
    if value.startswith(("官方收盤（", "部分使用官方收盤（")):
        partial, _, reasons = value.partition("（")
        reasons, _, suffix = reasons.partition("）")
        prefix = "Partial official close" if partial.startswith("部分使用") else "Official close"
        return f"{prefix} ({market_text(language, reasons)})" + market_text(language, suffix)
    for separator in ("\n", " · ", "・", "、", "；"):
        if separator in value:
            return separator.join(market_text(language, part) for part in value.split(separator))
    if value == "富果盤中／收盤（延遲）":
        return "Fugle intraday / close (delayed)"
    for source, target in MARKET_REPORTS:
        match = source.fullmatch(value)
        if match:
            return target.format(*(market_text(language, part) for part in match.groups()))
    return value


MARKET_REPORTS = tuple((re.compile(source), target) for source, target in (
    (r"(\w+) 收盤資料格式錯誤", "{} returned invalid closing data"),
    (r"(\w+) 無法辨識收盤欄位", "{} closing price fields unrecognized"),
    (r"尚無 (\S+) 收盤價", "No closing price for {}"),
    (r"(\S+) (\S+) ([\d.]+) TWD", "{} {} {} TWD"),
    (r"(\S+) 收盤價", "{} close"),
))
