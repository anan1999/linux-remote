# Linux Remote

**Mirror Android or an embedded Linux desktop over USB. Control it from Windows or Ubuntu.**

[繁體中文](#繁體中文) · [Build from source](DEVELOPMENT.md) · [MIT](LICENSE) · [Third-party components](THIRD_PARTY.md)

Linux Remote captures the existing DRM display of a compatible ARM64 board. Keep your own application running. No IP address, desktop sharing service or application integration is required.

| On the board | Over USB | On your computer |
| --- | --- | --- |
| DRM/KMS → RGB + NV12 composition → JPEG | Authenticated loopback stream via ADB | TurboJPEG → SDL2 window |
| Optional uinput keyboard and mouse | Control messages with a release watchdog | Board, display, resolution and FPS menus |

## Try the 0.6.0 preview

[Download one ZIP for Windows and Ubuntu (x64)](https://github.com/anan1999/linux-remote/releases/latest/download/LinuxRemote-Windows-Ubuntu-x64.zip). Extract the entire folder and open **LinuxRemote-Windows-x64.exe** or **LinuxRemote-Ubuntu-x64**. On Ubuntu, allow execution in the file properties if needed. Connect the USB data cable, authorize ADB, choose the board and active output, then click **開始連線**. The launcher is in Traditional Chinese. No configuration file is required.

Use 720p / 30 FPS first. Original resolution preserves dimensions and uses lossy JPEG quality 85. The selected rate is a ceiling. Run a separate viewer per board. Only one capture session can own a board.

| Shortcut | Action |
| --- | --- |
| F8 | Switch the 30 / 60 FPS ceiling |
| F9 | Save the displayed JPEG |
| F10 | Start or stop silent MKV recording on the computer |
| F11 | Toggle fullscreen |
| Esc | Release keyboard and mouse, then click to resume |

Screenshots and recordings go to **LinuxRemote** in your home folder. Recording reuses displayed JPEG frames with variable timestamps. A resolution change ends the recording. Disk writes run on a dedicated worker. If the eight-job queue fills, recording drops frames to keep the viewer responsive. Check available storage before recording. The diagnostics button exports local numeric counters and a status category, excluding raw logs, serials, screenshots and paths.

## Android and Linux in one launcher

Connect an Android 5.0+ device with USB debugging enabled and accept its authorization prompt. The menu detects Android before trying any Linux commands. Choose the display, FPS ceiling and size, then connect. The portable ZIP includes scrcpy 3.3.1 in a separate directory. Android uses scrcpy shortcuts. Apply new FPS or size settings by reconnecting. Android does not need root or Python. The Linux-only media buttons are disabled during Android sessions.

## Live audio

Choose **播放裝置聲音** (default) or **靜音** before connecting. Reconnect to apply changes. CLI users can pass `--no-audio`. Only device playback is requested. The microphone is never selected.

- Android 11+ uses scrcpy output forwarding. Unlock Android 11 before connecting. Device speakers may go silent. Older versions or restricted apps may provide video only.
- Linux uses `pactl` and `parec` on the board with an existing PulseAudio or PipeWire-Pulse default sink monitor. Raw stereo 48 kHz / 16-bit PCM adds about 192 kB/s. Applications bypassing the sound server may be silent. Missing audio does not block video. The native viewer uses a separate bounded queue. Browser mode and F10 recordings remain silent.
- For diagnostics, check that the board has a running sound server and a monitor matching its default sink. The app does not start services or change volume.

## Compatibility

* Windows x64 or Ubuntu x64 with a graphical session and SDL2 accelerated rendering. Ubuntu 22.04 is the reference Linux host. Other versions need validation.
* Linux ARM64 target with Python 3.7+, glibc, libdrm.so.2, libjpeg.so.62, an active readable DRM output, writable temporary storage and authorized ADB. These requirements apply only to Linux targets.
* Control requires root ADB and writable /dev/uinput. Non-root users with DRM device access can attempt view-only mode. Some kernels restrict framebuffer export even with device permissions. Linux Remote never runs adb root. Secondary or ambiguous outputs can be view-only.
* Only connect trusted development devices. The helper is uploaded for the session. It listens on loopback, uses a random token and attempts cleanup on disconnect. A hard USB removal can prevent cleanup.
* Linear RGB and supported NV12 layouts are handled. Protected, tiled, compressed or inaccessible planes can prevent capture. Small RGB cursor layers can be omitted. A board with a different BSP needs testing with actual moving video.

## What the numbers mean

The panel separates receive, decode and display rates. Host processing time starts at frame receipt. CPU is the board helper process as a percentage of one logical core. Temperature is the highest available sensor reading. Missing metrics appear as a dash.

After two seconds without changes the helper polls at up to 5 Hz. Remote input wakes it and a changed frame restores active pacing. An external change can take about 200 ms to detect while idle. Identical pixels skip JPEG compression and transmission. Thermal limits still apply.

On a QTI Linux ARM64 board with a static 1280×720 preview, two 10-second view-only trials gave final CPU samples of **56.8% before** and **14.1% after** idle polling. Both used an Ubuntu virtual X display. These samples describe idle cost only. They do not establish sustained video FPS, physical display latency or AI throughput.

Hardware H.264 is experimental and outside the standard launcher. The earlier 25-second test decoded 960 frames and presented 460. No sustained 1080p60 claim is made.

## 繁體中文

Android 手機、Android 開發板和 Linux 桌面皆可連線。Android 請開啟 USB 偵錯並授權，透過內附 scrcpy 操作，不需 root。調整 FPS 或解析度後按「切換裝置／螢幕」重新套用。以下為 Linux 操作方式。

將開發板的 Linux 桌面透過 USB 顯示在 Windows 或 Ubuntu，可直接操作自己的 AP。[下載 Windows 與 Ubuntu 雙平台合併包（x64）](https://github.com/anan1999/linux-remote/releases/latest/download/LinuxRemote-Windows-Ubuntu-x64.zip)，建置步驟見 [DEVELOPMENT.md](DEVELOPMENT.md)。

音訊預設「播放裝置聲音」，可選「靜音」，重新連線後生效。Android 11 以上可轉送聲音，裝置端可能靜音。Linux 需有可用的 PulseAudio 播放監聽來源。F10 錄影仍為無聲。

1. 完整解壓可攜包，插上 USB 資料線，確認已授權 ADB。
2. 雙擊符合電腦系統的啟動檔，選板子、螢幕、更新率與解析度，按「開始連線」。
3. F9 截圖、F10 開始或停止錄影、F11 全螢幕、Esc 釋放鍵鼠。檔案儲存在家目錄的 LinuxRemote。
4. 若影片區空白或畫面暫停，查看「診斷資訊」。回報時可用「匯出匿名診斷」，不必貼出裝置序號或桌面截圖。

預設為省負載模式。原始解析度仍採 JPEG 壓縮，60 FPS 是上限。非 root 僅能嘗試觀看，需板端驅動允許讀取畫面。硬體編碼與不同廠牌的多圖層影片仍需實機驗證。
