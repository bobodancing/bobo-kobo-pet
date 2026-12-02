# 上游專案與第三方說明

- boboCoding 的 Python 狀態服務、Hooks 與事件介面基於 [Kindle Codex Panel](https://github.com/iyuenan3/kindle-codex-panel)。基準版本為 `3a2c542a7c2ad885ee717f83c3a64edf9da0b58b`，授權為 Apache 2.0。此版本加入 Kobo 原生全螢幕、瀏覽器頁面、Windows 控制台與多工具連動。
- 黑白像素角色與對話框的設計參考 [Silverfish](https://github.com/theusmaoliveiras/silverfish.koplugin)。
- Kobo 端 ARM 執行檔以 Zig 建置並靜態連結 musl。相關著作權與授權保存在 [MUSL-COPYRIGHT](kobo-native/MUSL-COPYRIGHT)。
- 原生入口使用 [NickelMenu](https://github.com/pgaskin/NickelMenu) 的標準安裝版本，請由該專案下載。本資料夾提供 boboCoding 的選單設定。 [NickelMenu 授權](https://github.com/pgaskin/NickelMenu/blob/master/LICENSE)
- Windows 執行時的 Python 套件由 [requirements.txt](requirements.txt) 指定，並透過 pip 安裝。
