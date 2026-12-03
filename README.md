# boboCoding for Kobo

[繁體中文](README.zh-TW.md)

Turn your Kobo into a desk pet that shows when **Codex, Antigravity, Claude Code, or Gemini CLI** is working, waiting for you, or finished. Bobo can also run a Pomodoro timer and show a six-symbol market watchlist in the native app.

![English Kobo preview with Bobo's task result on the left and the boboView market watchlist on the right](docs/images/runtime-preview-en.png)

*Rendered from the native app's artwork with sample tasks and quotes.*

## Choose how to use it

| Mode | What you get | What you need |
| --- | --- | --- |
| **Browser** | Bobo, task status, and short completion messages | A Windows PC or a Kobo with a built-in browser |
| **Native fullscreen** | Everything above, plus paged replies, desk notes, a Pomodoro timer, and boboView | **Kobo Libra H2O (N873)** with NickelMenu. Reference firmware **4.38.23852** |

For other Kobo models, start with the browser mode. [Device compatibility](docs/compatibility.md)

## Quick start on Windows

1. Install Python **3.9 or newer** with Tkinter and the Python Launcher. Download or clone this repository into a folder without spaces or special characters, such as `C:\boboCoding`.
2. From that folder, install the dependencies.

   ```powershell
   py -3 -m pip install -r requirements.txt
   ```

3. Double-click [start-windows.cmd](start-windows.cmd). To switch to English on first launch, find **Language / 語言** at the top of **總覽** (Overview), select **English**, and click **儲存語言** (Save language).
4. In **Overview**, choose **Local preview**, click **Start service**, then click the **Local preview** button. Add `?demo=1` to the preview URL to try the sample states.
5. To use your Kobo, connect it and the PC to the same private network. Select **LAN mode** and the appropriate network interface, then start or restart the service. In **Kobo & Agents**, click **Copy pairing URL** and open it in the Kobo's built-in browser.

Open the **boboView** tab in the Windows console to edit the six-symbol watchlist.

## Connect an AI agent

In **Kobo & Agents**, find your tool and click **Install / repair hooks**. Follow the tool's prompts to reload or approve its hooks. For Codex, review and trust the hooks in its Hooks settings. Click **Send test event** to check the connection, then run a short task from the agent itself. If an agent is waiting for a response, answer on your PC.

When the event identifies what the agent needs, the pet displays a short hint about choosing an option, approving a command, or approving file changes.

The Windows service receives hook events locally and serves the Kobo over your private network. Market data keys are optional for the desk pet and timer. [Hook and market data setup](docs/installation.md)

### Quota bars on the native desk pet

While Codex or Antigravity is working, Bobo shows the selected task's remaining **5h** and **weekly** quota next to its status. Antigravity uses the quota group for the task's model. Windows reads usage through your signed-in Codex or Antigravity CLI and updates it in the background. Install or update the native app over USB, then restart the Windows service to enable the feature. [Antigravity CLI setup](https://antigravity.google/docs/cli-getting-started?hl=en)

If the Kobo shows Antigravity as **Working** and the quota bars are missing, check that the Windows user running boboCoding has Antigravity CLI installed and signed in. If `agy` is missing from PATH, try `& "$env:LOCALAPPDATA\agy\bin\agy.exe" usage` in PowerShell to check the default install location. Once the command returns quota data, click **Restart** in the console's **Overview** and run an Antigravity task again.

## Install or update the native app

1. Install the [official NickelMenu](https://github.com/pgaskin/NickelMenu#installation) on the Libra H2O if needed.
2. Start the Windows service in **LAN mode**. Connect your Kobo over USB and tap **Connect** on the device.
3. In **Kobo & Agents**, choose **Install / pair via USB** and confirm the device. If you're upgrading a Kobo that is already paired, run [install-kobo.cmd](install-kobo.cmd) and enter `0` to keep its pairing.
4. Safely eject your Kobo. Restart it if the entry hasn't appeared, then open **NickelMenu → 桌上寵物** from the Kobo home screen. The stopwatch opens the Pomodoro timer, the line chart opens boboView, and the door icon exits.

Starting a focus session plays a 12-frame opening as the timer starts. Bobo taps the calculator during focus and breathes gently during breaks. The desk pet and boboView also move more often.

Open **Rhythm** before starting a focus session to choose 15/3, 25/5, or 50/10 minutes. A set has four focus rounds, with a 15-minute long break after the fourth. Start each break and focus round when you're ready. [Pomodoro controls](docs/installation.md#番茄鐘)

In **boboView**, tap a card to see the quote, price alert, and chart. US stocks and ETFs show the latest regular session available from Alpaca IEX. Kraken pairs show a rolling 24-hour chart in Taipei time. Both use completed five-minute bars, with the chart time shown separately from the quote time. Taiwan stock charts use Fugle. [Watchlist, credentials, and alerts](docs/installation.md#行情與金鑰)

For the bilingual update, install the new native package over USB once. Afterward, save **繁體中文** or **English** in the Windows console. The console switches immediately and the web page switches on refresh. The native app switches the next time it opens while connected to Windows. Offline launches use the last applied language. A running Pomodoro keeps counting in its current language.

## More information

- [Installation, troubleshooting, and developer tests](docs/installation.md) (Traditional Chinese)
- [Device compatibility and how to share test results](docs/compatibility.md) (Traditional Chinese)
- [Roadmap](docs/roadmap.md) (Traditional Chinese)
- [License](LICENSE) · [Third-party credits](THIRD_PARTY.md)
