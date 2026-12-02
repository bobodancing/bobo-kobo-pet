# boboCoding for Kobo

**在 Kobo 上看 AI 工作進度。** 波波會在工具開始工作、等你回答或完成時換狀態。支援 **Codex、Antigravity、Claude Code、Gemini CLI**，可同時連動。待答時回到電腦上的工具操作。

![boboCoding 原生畫面預覽。左側是波波與一則任務完成回覆，右側是 boboView 的六張行情卡片。](docs/images/runtime-preview.png)

*由專案實際渲染器與安裝素材產生，文字和行情為示意資料。*

## 兩種用法

| 想做的事 | 使用方式 |
| --- | --- |
| **先看看波波和任務通知** | 從電腦或 Kobo 的內建瀏覽器開啟網頁版。Kobo 使用可互通的私人 Wi-Fi。 |
| **用全螢幕、長文翻頁、便條、番茄鐘和 boboView** | 安裝原生版。目前實測組合是 **Kobo Libra H2O（N873）／韌體 4.38.23852**。 |

Libra 2、Libra Colour、Clara BW 與 Clara Colour 可參考 [機型相容表](docs/compatibility.md) 試用網頁版並回報。 [Kobo 內建瀏覽器機型清單](https://help.kobo.com/hc/en-us/articles/360017763733-About-Beta-Features)

## 從 Windows 開始

1. 安裝 **Python 3.9 以上**，保留 Tkinter 與 Python Launcher。將專案解壓到沒有空格和特殊符號的資料夾，例如 `C:\boboCoding`。
2. 在專案資料夾開啟終端機，安裝依賴。

   ```powershell
   py -3 -m pip install -r requirements.txt
   ```

3. 雙擊 `start-windows.cmd`。在「總覽」選 **本機預覽模式**，按「啟動服務」和「本機預覽」。在開啟的預覽網址末尾加上 `?demo=1`，就能切換四種示意狀態。
4. **帶到 Kobo**。讓 Kobo 和 Windows 加入同一個可互通的私人網路。切到 **區網模式**並重啟服務，從「Kobo 與工具」複製配對網址，貼到 Kobo 的「更多 → 設定 → 測試版功能 → 網頁瀏覽器」。

## 連動 AI 工具

在控制台的 **Kobo 與工具** 找到你使用的工具，按 **安裝／修復 Hooks**，再依提示重新載入設定。Codex 需要在 Hooks 設定審閱並信任。按該工具列的 **發送測試事件**，就能確認 Kobo 是否顯示對應名稱。接著在工具裡送出一個短任務驗證實際連動。

服務在 Windows 本機接收事件，透過私人區網提供 Kobo 讀取。API 金鑰只在啟用相應的行情來源時設定，另存於 Windows 使用者目錄。 [行情金鑰與連線說明](docs/installation.md#行情與金鑰)

## 安裝原生全螢幕版

Libra H2O 使用者可先安裝標準 NickelMenu，再透過 Windows 控制台 **USB 安裝／重新配對**。安全退出 USB 後，從 Kobo 首頁 **NickelMenu → 桌上寵物** 進入。 [完整步驟、移除與疑難排解](docs/installation.md#原生全螢幕安裝)

## 延伸閱讀

- [支援型號與相容性回報](docs/compatibility.md)
- [免裝 Python 與跨機型移植規劃](docs/roadmap.md)
- [專案目錄、建置與測試](docs/installation.md#開發驗證)
- [授權](LICENSE) · [第三方來源](THIRD_PARTY.md)
