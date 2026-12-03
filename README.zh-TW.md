# boboCoding for Kobo

[English](README.md)

把 Kobo 變成桌上寵物。抬頭看一眼波波，就知道 **Codex、Antigravity、Claude Code 或 Gemini CLI** 正在工作、等你回答，還是已經完成。

![boboCoding 原生畫面預覽，包含波波的任務回覆和 boboView 六張行情卡片](docs/images/runtime-preview.png)

*原生畫面預覽，任務和行情為示意資料。*

## 在 Kobo 上能做什麼

- **桌上寵物。** 波波會散步、回應觸碰，也會隨任務換動作。對話框會提示可辨識的待答原因，也可以翻看長回覆或顯示桌上便條。Codex 或 Antigravity 工作時可顯示 5 小時與每週剩餘額度。
- **番茄鐘。** 獨立專注房間有三種節奏、四輪一組和長休。專注時波波敲計算機，休息時趴睡。Kobo 在 Wi-Fi 斷線時也會繼續計時。
- **boboView。** 六張卡片可混排台股、美股／ETF 和 Kraken 交易對，並顯示報價狀態與時間。點開可看走勢和到價條件。美股看正規盤，Kraken 看近 24 小時，更新期間保留上一張有效圖。

繁體中文和英文可從 Windows 控制台選擇，Kobo 下次連線開啟時會套用。

## 從 Windows 開始

1. 安裝 **Python 3.9 以上**，保留 Tkinter 和 Python Launcher。將專案放到沒有空格和特殊符號的資料夾，例如 `C:\boboCoding`，再安裝依賴。

   ```powershell
   py -3 -m pip install -r requirements.txt
   ```

2. 雙擊 [start-windows.cmd](start-windows.cmd)。在「總覽」選「本機預覽模式」，啟動服務後開啟預覽。網址加上 `?demo=1` 可看示意狀態。
3. 若要用 Kobo 瀏覽器試用，讓兩台裝置連上同一私人網路，以「區網模式」啟動服務，再到 Kobo 瀏覽器開啟「Kobo 與工具」提供的配對網址。
4. 在「Kobo 與工具」為你的工具安裝或修復 Hooks，依工具提示重新載入或信任，再發送測試事件。遇到待答或核准時，回到電腦上的工具操作。 [Hooks 設定](docs/installation.md#啟用-hooks)

在控制台的「boboView」編輯自選清單與到價條件，在「行情來源」管理金鑰。 [自選清單與行情來源](docs/installation.md#行情與金鑰)

## 安裝或更新原生全螢幕版

全螢幕版適用於裝有 NickelMenu 的 **Kobo Libra H2O（N873）**，參考韌體為 **4.38.23852**。其他機型可先用瀏覽器查看任務狀態和短回覆。 [機型相容性](docs/compatibility.md)

1. 如有需要，先安裝 [NickelMenu](https://github.com/pgaskin/NickelMenu#installation)。在 Windows 啟動區網服務，再用 USB 接上 Kobo 並點「連接」。
2. 在「Kobo 與工具」點「USB 安裝／重新配對」。已配對的裝置可執行 [install-kobo.cmd](install-kobo.cmd)，輸入 `0` 保留配對。
3. 安全退出 USB，從 Kobo 首頁的 **NickelMenu → 桌上寵物** 開啟。若入口還沒出現，請重新啟動 Kobo。

## 延伸閱讀

- [安裝與疑難排解](docs/installation.md) · [番茄鐘操作](docs/installation.md#番茄鐘)
- 額度條需要在 Windows 登入對應工具的 CLI。Antigravity 可先用 `agy usage` 確認能讀到額度，設定完成後重啟 Windows 服務。 [Antigravity CLI 設定](https://antigravity.google/docs/cli-getting-started?hl=en)
- [開發規劃](docs/roadmap.md) · [授權](LICENSE) · [第三方來源](THIRD_PARTY.md)
