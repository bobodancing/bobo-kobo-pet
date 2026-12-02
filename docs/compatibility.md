# 裝置與韌體相容性

| 裝置 | 瀏覽器版 | 原生全螢幕版 |
| --- | --- | --- |
| Kobo Libra H2O | 具備內建瀏覽器 | **已實測**，型號 N873、韌體 4.38.23852 |
| Kobo Libra 2 | 具備內建瀏覽器，boboCoding 待實測 | **首選移植候選**，1264 × 1680，待驗證觸控、局部刷新與退出 |
| Kobo Libra Colour | 具備內建瀏覽器，boboCoding 待實測 | 候選，1264 × 1680，待驗證彩色面板上的黑白顯示及刷新 |
| Kobo Clara BW／Clara Colour | 具備內建瀏覽器，boboCoding 待實測 | 候選，1072 × 1448，需適配顯示與觸控，並檢查六卡行情及長文可讀性 |
| 其他具備內建瀏覽器的 Kobo | 可嘗試瀏覽器版並回報體驗 | 尚無實測紀錄 |

[Kobo 瀏覽器機型列表](https://help.kobo.com/hc/en-us/articles/360017763733-About-Beta-Features) · [Libra 2 規格](https://ereader.kobo.com/en-au/products/certified-refurbished-kobo-libra-2) · [Libra Colour／Clara 系列規格](https://www.kobo.com/blog/kobos-spring-2024-update-on-new-features-and-fixes)

現有原生安裝器只接受 Libra H2O 與符合條件的 4.x 韌體。上表的實測組合是公開支援的依據。NickelMenu 上游目前標示韌體 5.x 尚未支援，6.0+ 測試韌體也超出本安裝器的範圍。兩台裝置即使解析度相同，顯示驅動、觸控事件和恢復原廠介面的方式也需要各自驗證。

[安裝器型號檢查](../install_kobo.py) · [原生顯示與觸控](../kobo-native/fullscreen.c) · [NickelMenu 相容說明](https://github.com/pgaskin/NickelMenu#installation) · [Kobo 6.0+ 測試韌體](https://help.kobo.com/hc/en-us/articles/44033559633175-Learn-more-about-the-Kobo-eReader-beta-software-6-0)

## 回報測試結果

- Kobo 型號與完整韌體版本
- Windows 版本及使用的入口（瀏覽器／標準 NickelMenu）
- 能否開頁、是否收到即時事件、文字是否可讀
- 原生測試附上觸控、返回原廠介面、旋轉、喚醒與局部刷新殘影
- 若失敗，附重現步驟及已移除私人資訊的錯誤文字
