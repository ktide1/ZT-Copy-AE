# ZT Copy AE

**Paste anything into After Effects with Ctrl+V.** Free and fully open source (MIT) â€” by [ZinkTools](https://zinktools.com).

Copy an image in your browser, a video in Explorer, a screenshot, a GIF from a web page, or a link to a media file. Click into After Effects and press **Ctrl+V**: it's imported into your project (in a `ZT Copy AE` bin) and dropped into the active comp at the playhead.

| You copyâ€¦ | ZT Copy AE doesâ€¦ |
|---|---|
| Files in Explorer (any size: 4K video, huge EXRs, PSDs, audio, `.aep`) | Imports them in place, nothing is copied |
| A folder | Imports every media file in it; numbered frames come in as an **image sequence** |
| An image from a browser / Discord / screenshot tool | Saves it losslessly as PNG (alpha kept) and imports it |
| A GIF or video on a web page | Downloads the **original** file (animated GIF, MP4), not a still frame |
| A URL ending in `.mp4`, `.png`, `.gif`â€¦ | Downloads it, then imports it |
| A file path as text | Imports that file |
| Formats AE can't open: `webp avif jfif mkv webm flv ts ogv ogg opus flac wmaâ€¦` | Converts automatically (images â†’ PNG, video â†’ MP4, audio â†’ WAV) |

Normal AE pastes (layers, keyframes, effects) are left alone.

## Install (Windows)

1. Install [Python 3.9+](https://www.python.org/downloads/) â€” tick **Add python.exe to PATH**.
2. Optional: install ffmpeg (`winget install ffmpeg`) for mkv/webm/flv/ogg/opus/flac conversion.
3. Download this repo (green **Code** button â†’ Download ZIP), unzip, double-click **`install.bat`**.

That's it. It starts with Windows from now on. To remove it, run `uninstall.bat` from `%LOCALAPPDATA%\ZT Copy AE`.

The installer:
- installs `pywin32` and `pillow` with pip
- copies the app to `%LOCALAPPDATA%\ZT Copy AE`
- adds a small listener script to every After Effects `Scripts\Startup` folder it finds (release and Beta). AE installs under `Program Files` need **Run as administrator** for this step. Without it, everything still works, just ~0.5 s slower per paste.
- registers a Task Scheduler task that starts it at logon and restarts it within 2 minutes if it ever stops

## Why it's fast and doesn't stop working

- **No keyboard hook.** Global hooks get silently removed by Windows after sleep or a hang, which is why older clipboard tools "just stop". ZT Copy AE polls the key state every 15 ms instead. That costs nothing and never slows down typing.
- **No AfterFX.exe launch per paste.** A tiny listener inside AE (`app.scheduleTask`) picks up paste jobs from a folder: ~0.1 s instead of 1â€“3 s. If AE was opened before the listener was installed, the first paste loads it automatically.
- **Work happens off the key thread.** Reading the clipboard, saving, converting and downloading all run on a worker thread. It retries for half a second when a browser hasn't finished filling the clipboard yet.
- **Single instance, self-restarting.** Only one copy runs, the watcher restarts itself if anything throws, and a keepalive task relaunches the app if the process ever dies.

## Files

- `zt_copy_ae.py` â€” the app (runs windowless with `pythonw`)
- `listener/ZT_Copy_AE_Listener.jsx` â€” the in-AE job listener
- `install.bat` / `install.ps1`, `uninstall.bat` / `uninstall.ps1`

Pasted images, downloads and conversions are saved to `Documents\ZT Copy AE`. The log is at `%TEMP%\zt_copy_ae\zt_copy_ae.log`.

## License

MIT â€” do whatever you like with it. See [LICENSE](LICENSE).

