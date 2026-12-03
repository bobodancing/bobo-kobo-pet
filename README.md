# boboCoding for Kobo

[繁體中文](README.zh-TW.md)

Turn your Kobo into a desk pet. Glance at Bobo to see whether **Codex, Antigravity, Claude Code, or Gemini CLI** is working, waiting for you, or finished.

![English Kobo preview with Bobo's task result and the boboView watchlist](docs/images/runtime-preview-en.png)

*Native app preview with sample tasks and quotes.*

## On your Kobo

- **Desk pet.** Bobo walks, reacts to taps, and changes pose with your task. See a short reason when available, page through long replies, or display a desk note. Codex and Antigravity can show 5-hour and weekly quota bars while working.
- **Pomodoro.** A separate focus room with three presets, four-round sets, and a long break. Bobo taps a calculator during focus and naps during breaks. The timer runs on the Kobo, even if Wi-Fi drops.
- **boboView.** Track up to six Taiwan stocks, US stocks or ETFs, and Kraken pairs in one view. Each card shows quote status and time. Tap for the chart and price alert. US charts show the regular session, and Kraken charts cover the last 24 hours. The last available chart stays visible while it updates.

Pick English or Traditional Chinese in the Windows console. The Kobo app applies your choice the next time it opens while connected.

## Get started on Windows

1. Install **Python 3.9 or newer** with Tkinter and the Python Launcher. Put the project in a folder without spaces or special characters, such as `C:\boboCoding`, then install the dependencies.

   ```powershell
   py -3 -m pip install -r requirements.txt
   ```

2. Double-click [start-windows.cmd](start-windows.cmd). To switch to English on first launch, select **English** under **Language / 語言** in **總覽** (Overview) and click **儲存語言** (Save language).
3. Choose **Local preview**, start the service, and open the preview. Add `?demo=1` to see sample states. To try it in the Kobo browser, put both devices on the same private network, start the service in **LAN mode**, and open the pairing URL from **Kobo & Agents**.
4. In **Kobo & Agents**, install or repair your tool’s hooks, follow its prompts to reload or trust them, and send a test event. Reply to questions or approval requests in the tool on your PC. [Hook setup](docs/installation.md#啟用-hooks)

Edit your watchlist and price alerts in the console’s **boboView** tab. Manage market data keys under **Quote Sources**. [Watchlist and data sources](docs/installation.md#行情與金鑰)

## Install or update the native app

The full-screen app targets **Kobo Libra H2O (N873)** with NickelMenu. Reference firmware is **4.38.23852**. Other Kobo models can try the browser version for task status and short replies. [Device compatibility](docs/compatibility.md)

1. Install [NickelMenu](https://github.com/pgaskin/NickelMenu#installation) if needed. Start the Windows service in **LAN mode**, connect the Kobo over USB, and tap **Connect**.
2. In **Kobo & Agents**, select **Install / pair via USB**. To update an already-paired device, run [install-kobo.cmd](install-kobo.cmd) and enter `0` to keep the pairing.
3. Safely eject the Kobo and open **NickelMenu → 桌上寵物** from the home screen. Restart the Kobo if the entry has yet to appear.

## More information

- [Installation and troubleshooting](docs/installation.md) · [Pomodoro controls](docs/installation.md#番茄鐘) (Traditional Chinese)
- Quota bars use the corresponding CLI signed in on Windows. For Antigravity, check access with `agy usage` and restart the Windows service after setup. [Antigravity CLI setup](https://antigravity.google/docs/cli-getting-started?hl=en)
- [Roadmap](docs/roadmap.md) (Traditional Chinese) · [License](LICENSE) · [Third-party credits](THIRD_PARTY.md)
