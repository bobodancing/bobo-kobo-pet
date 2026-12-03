# 安裝與驗證

## Windows 準備

1. 安裝 Python 3.9 以上，保留 Tkinter 與 Python Launcher。
2. 解壓到沒有空格和特殊符號的路徑，例如 `C:\boboCoding`。這樣 Windows Hook 命令可正確找到轉送腳本。
3. 在專案資料夾執行以下指令。Pillow 用於原生畫面繪製，`websocket-client` 用於 boboView 的 Kraken 即時報價，`tzdata` 提供美股線圖使用的美東時區資料。

   ```powershell
   py -3 -m pip install -r requirements.txt
   ```

4. 雙擊 [start-windows.cmd](../start-windows.cmd)。使用「本機預覽模式」可在電腦上先試，使用「區網模式」則要選擇 Kobo 所在的私人網路介面。切換模式後重新啟動服務。

## 瀏覽器快速試用

1. Windows 啟動區網模式後，到「Kobo 與工具」複製配對網址。
2. 在 Kobo 的內建瀏覽器輸入該網址。實際網址由 Windows 產生，包含區網位址、連接埠與配對碼。
3. 可在網址末尾加上 `?demo=1` 試四種狀態。日常使用原配對網址並存成書籤。

Kobo 與電腦應在可互通的私人網路。若電腦預覽正常但 Kobo 連不上，先核對區網 IP、連接埠與 Windows 防火牆規則，也可查看控制台是否曾收到 Kobo 連線。連上瀏覽器版即可試用桌寵與任務摘要，安裝原生版可增加完整功能。

## 原生全螢幕安裝

此流程的實測組合為 **Kobo Libra H2O（N873）／4.38.23852**。其他機型及韌體請先查 [相容性表](compatibility.md)。

1. 如果 Kobo 尚無 NickelMenu，從上游下載符合韌體的 `KoboRoot.tgz`，用 USB 複製到 Kobo 的 `.kobo` 資料夾，安全退出，等 Kobo 套用並重啟。首頁應出現 NickelMenu。 [NickelMenu 官方安裝說明](https://github.com/pgaskin/NickelMenu#installation)
2. 在 Windows 控制台啟動區網模式。重新接上 Kobo，在裝置上點「連接」。
3. 在「Kobo 與工具」點「USB 安裝／重新配對」，確認型號與磁碟。也可執行 [install-kobo.cmd](../install-kobo.cmd)。已配對時，命令列安裝可輸入 `0` 保留原配對。
4. 安全退出 USB。若首頁入口尚未出現，重新啟動 Kobo。從首頁 **NickelMenu → 桌上寵物** 開啟。桌寵右上的逃生門圖示可回到原廠畫面。

在 Windows 控制台選「自動選擇網路」，並以新版「USB 安裝／重新配對」更新 Kobo 一次。往後 Kobo 與 Windows 連到可互通的私人或受管理網域網路時，桌寵會自動尋找原本配對的電腦；對話框會顯示尋找進度，暫時找不到時可點「重新搜尋」。區網探索使用 UDP 8794，取圖使用控制台設定的 TCP 連接埠；若 Windows 將 Wi-Fi 標為公用，控制台會等待可用的私人或網域網路。更換電腦時請用「USB 安裝／重新配對」更新信任，改埠後也請在控制台修復使用中的 Hooks。

要使用雙語介面，先更新並重新啟動 Windows 控制台與服務，再透過 USB 安裝新版原生程式與素材。既有裝置可執行 `install-kobo.cmd` 並輸入 `0` 以沿用配對。完成首次升級後，可在控制台「總覽」的 **Language / 語言** 選擇語言並儲存。控制台立即更新，瀏覽器重新整理後更新，原生版在下次連線開啟時套用。原生版離線開啟會沿用上次成功套用的語言。正在跑的番茄鐘會照常運作。

若原生頁面無法開啟，可先用瀏覽器試用。回報時可附 Kobo 磁碟內 `.adds/kobo-desk-pet/fullscreen.log` 的相關錯誤行，先清理私人網址和配對資訊。

若要移除 boboCoding，可在 Kobo 接上 USB 後，移除 `.adds/nm/kobo-desk-pet` 選單設定、`.adds/nm/.bobocoding-mouse.png` 與 `.adds/kobo-desk-pet/` 目錄。安全退出並重啟 Kobo，原先安裝的 NickelMenu 可繼續使用。

## 番茄鐘

從桌寵點碼錶進入專注房間。預設的經典節奏是專注 25 分鐘、短休 5 分鐘。準備畫面上的「節奏」也可選 15／3 或 50／10。所選節奏在本次開啟 boboCoding 期間有效。

每組四輪。完成一輪後按下休息按鈕，第四輪後為 15 分鐘長休。休息結束後，按按鈕開始下一輪或下一組。提早結束一輪專注可從該輪重來，提早結束休息則可接下一輪。

專注到點時波波會抬頭抖耳，休息到點時會醒來伸懶腰。黑底提示和下一步按鈕會保留到你繼續。若停留在專注房間約 25 秒，波波會再提醒一次。用 USB 更新原生版即可取得新版動畫。

番茄鐘由 Kobo 本機計時。返回桌寵、在 boboView 看行情或暫時失去區網連線時會繼續倒數。退出 boboCoding 後再開啟會從新的一組開始。

## 啟用 Hooks

1. 開啟「Kobo 與工具」，在 Codex、Antigravity、Claude Code 或 Gemini CLI 的對應列按「安裝／修復 Hooks」。
2. 依各工具提示重新載入設定。Codex 需審閱並信任桌寵 Hook。其他工具的既有設定由各工具各自管理。
3. 按該列「發送測試事件」，查看 Kobo 是否顯示正確名稱。再送出一個實際短任務確認工作中與完成。待答只顯示提醒，回答在電腦上完成。

## 行情與金鑰

boboView 可在控制台的「行情來源」設定富果或 Alpaca 金鑰。Windows 使用 DPAPI 將設定保存在目前使用者的 `%LOCALAPPDATA%\boboCoding` 目錄。控制台也能讀取既有的行情環境變數。Kraken 與台股官方收盤備援可免金鑰。桌寵、Hook 與番茄鐘可獨立使用。

在控制台的 boboView 自選清單選取標的，可設定一個大於等於或小於等於的價位條件。Windows 先以第一筆有效報價建立基準，接著在新報價從未達變成達標時，於該卡標示「到價」。回到未達後可再次觸發。重新啟動服務會重新建立基準。

在 Kobo 點選已設定的行情卡可查看單檔，點右上角回到六卡總覽。台股沿用富果分時。美股及 ETF 使用已設定的 Alpaca 金鑰讀取 IEX 的 5 分鐘資料，盤中顯示當日正規盤，其他時段顯示最近一個已結束的交易日。Kraken 使用公開行情，顯示近 24 小時已完成的 5 分鐘區間。

首次取圖時會顯示「載入中」。已有走勢時，背景更新或暫時斷線會保留現有線圖。已安裝詳情頁的 Kobo 只需在 Windows 補齊上述依賴並重啟服務，即可使用新走勢。若也要更新首次取圖前的載入畫面，可用 `install-kobo.cmd` 更新素材並保留配對。

回報問題時，請留意配對網址包含四位配對碼。截圖或記錄若顯示配對資訊、API 金鑰或個人路徑，請先遮住這些欄位。

## 開發驗證

| 路徑 | 用途 |
| --- | --- |
| 專案根目錄 | Windows 啟動、安裝、Hook 和依賴清單。 |
| `kindle_codex_panel/` | Windows 服務、控制台、Hook 轉接與共用的瀏覽器素材。 |
| `kobo-native/` | Kobo 原生程式、電子紙素材與測試。離線彈窗所需的網頁和角色清單會在安裝時從共用素材產生。 |
| `docs/` | 使用指南、相容性、發行規劃與預覽圖片。 |

在專案根目錄執行下列指令。原生模擬另外需要 Zig 與 Node.js。

```powershell
py -3 -m unittest discover -s kobo-native/tests
py -3 kobo-native/tests/test_fullscreen.py
```

若要為目前的 Libra H2O 目標重建原生執行檔，可用下列指令。套件已附可安裝的 ARM 執行檔。

```text
py -3 kobo-native/build_native.py
```
