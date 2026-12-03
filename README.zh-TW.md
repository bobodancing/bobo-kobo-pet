# boboCoding for Kobo

[English](README.md)

**在 Kobo 上看 AI 工作進度。** 波波會在工具開始工作、等你回答或完成時換狀態。支援 **Codex、Antigravity、Claude Code、Gemini CLI**，可同時連動。待答時回到電腦上的工具操作。

![boboCoding 原生畫面預覽，左側是波波與任務完成回覆，右側是 boboView 的六張行情卡片。](docs/images/runtime-preview.png)

*由專案渲染器與安裝素材產生，任務文字和行情為示意資料。*

## 兩種用法

| 想做的事 | 使用方式 |
| --- | --- |
| **先看看波波和任務通知** | 從電腦或 Kobo 的內建瀏覽器開啟網頁版。Kobo 使用可互通的私人 Wi-Fi。 |
| **用全螢幕、長文翻頁、便條、番茄鐘和 boboView** | 安裝原生版。支援 **Kobo Libra H2O（N873）**，參考韌體 **4.38.23852**。 |

其他機型可先試用網頁版。 [機型相容表](docs/compatibility.md)

## 從 Windows 開始

1. 安裝 **Python 3.9 以上**，保留 Tkinter 與 Python Launcher。將專案解壓到沒有空格和特殊符號的資料夾，例如 `C:\boboCoding`。
2. 在專案資料夾開啟終端機並安裝依賴。

   ```powershell
   py -3 -m pip install -r requirements.txt
   ```

3. 雙擊 [start-windows.cmd](start-windows.cmd)。在「總覽」選 **本機預覽模式**，按「啟動服務」和「本機預覽」。在預覽網址末尾加上 `?demo=1`，即可切換四種示意狀態。
4. 讓 Kobo 和 Windows 加入同一個可互通的私人網路。切到 **區網模式**並啟動或重啟服務，從「Kobo 與工具」複製配對網址，貼到 Kobo 的內建瀏覽器。

在 Windows 控制台的 **boboView** 分頁可編輯六檔自選清單。

## 連動 AI 工具

在控制台的「Kobo 與工具」找到你使用的工具，按「安裝／修復 Hooks」，再依提示重新載入設定。Codex 需要在 Hooks 設定審閱並信任。按該工具列的「發送測試事件」，確認 Kobo 顯示對應名稱，再到工具裡送出一個短任務驗證連動。

Windows 服務在本機接收 Hook 事件，透過私人區網提供 Kobo 讀取。桌寵與番茄鐘可免行情金鑰使用。 [行情金鑰與連線說明](docs/installation.md#行情與金鑰)

有可辨識的待答類型時，對話框會再提示你選擇、核准指令或核准檔案變更。回覆和核准在電腦上的對應工具操作。

### 原生桌寵的工作額度

Codex 或 Antigravity 工作時，波波會在狀態旁顯示目前任務的 **5h** 與 **weekly** 剩餘額度。Antigravity 依任務模型選擇額度群組。Windows 透過本機已登入的 CLI 在背景讀取額度。請透過 USB 更新原生版後重新啟動 Windows 服務。 [Antigravity CLI 安裝說明](https://antigravity.google/docs/cli-getting-started?hl=en)

若 Kobo 已顯示 Antigravity「工作中」但沒有額度條，請確認啟動 boboCoding 的 Windows 使用者已安裝並登入 Antigravity CLI。若 `agy` 未加入 PATH，可用 PowerShell 執行 `& "$env:LOCALAPPDATA\agy\bin\agy.exe" usage` 檢查預設安裝位置是否能讀到額度。讀到額度後，在控制台「總覽」點「重啟」，再執行一個 Antigravity 任務確認。

## 安裝或更新原生全螢幕版

1. 若尚未安裝，先在 Libra H2O 安裝 [官方 NickelMenu](https://github.com/pgaskin/NickelMenu#installation)。
2. 在 Windows 控制台啟動區網服務，接上 Kobo USB 並在裝置上點「連接」。
3. 在「Kobo 與工具」點「USB 安裝／重新配對」並確認裝置。既有裝置可改用 [install-kobo.cmd](install-kobo.cmd)，輸入 `0` 保留配對。
4. 安全退出 USB。若尚未看到選單入口，重新啟動 Kobo。從首頁 **NickelMenu → 桌上寵物** 開啟。碼錶進入番茄鐘，折線圖開啟 boboView，逃生門圖示用來退出。

開始專注時，倒數與 12 格開場同步開始。波波專注時會輕按計算機，休息時會做呼吸小動作。桌寵與 boboView 的動作間隔也縮短了。

開始前可從「節奏」選 15／3、25／5 或 50／10 分鐘。每組四輪，第四輪後休息 15 分鐘。每次休息和下一輪都由你按下按鈕開始。 [番茄鐘操作](docs/installation.md#番茄鐘)

在 boboView 點卡片可查看報價、到價條件與走勢。美股及 ETF 顯示 Alpaca IEX 正規盤，Kraken 顯示近 24 小時台北時間的走勢。兩者都使用已結束的 5 分鐘區間，並分開標示報價與走勢時間。台股走勢沿用富果。 [行情與到價條件](docs/installation.md#行情與金鑰)

首次升級雙語版需透過 USB 安裝新版原生程式與素材。之後在 Windows 控制台「總覽」上方的 **Language / 語言** 選 **繁體中文** 或 **English** 並儲存。控制台立即切換，網頁重新整理後更新，原生版在下次連上 Windows 開啟時套用。離線開啟會沿用上次成功套用的語言。正在跑的番茄鐘會維持本次語言並繼續倒數。

## 延伸閱讀

- [完整安裝、移除與疑難排解](docs/installation.md)
- [支援型號與相容性回報](docs/compatibility.md)
- [免裝 Python 與跨機型移植規劃](docs/roadmap.md)
- [授權](LICENSE) · [第三方來源](THIRD_PARTY.md)
