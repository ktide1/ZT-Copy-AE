"""
ZT Copy AE - paste anything into After Effects with Ctrl+V.
https://github.com/ktide1/ZT-Copy-AE  (MIT licensed)

Copy in Explorer, a browser, Discord, a screenshot tool... then press Ctrl+V in
After Effects. Whatever is on the clipboard is imported and dropped into the
active comp at the playhead:

  * files and folders copied in Explorer (any size; imported in place, never copied)
  * numbered image folders  -> imported as an image sequence
  * images copied from a browser or screenshot tool (lossless PNG, alpha kept)
  * animated GIFs / videos copied from a web page -> the original file is downloaded
  * a copied URL that points at a media file -> downloaded, then imported
  * a copied file path (plain text)
  * formats AE can't open (webp, avif, heic, mkv, webm, flv, ogg, opus, flac...)
    are converted automatically (images with Pillow, video/audio with ffmpeg)

How it stays fast:
  * no global keyboard hook (Windows silently kills those after sleep/hangs);
    it polls the key state every 15 ms, which costs nothing and never lags typing
  * a tiny listener script runs inside AE and picks up paste jobs from a folder,
    so no AfterFX.exe process is started per paste (~0.1 s instead of 1-3 s)
  * all clipboard reading, saving, converting and downloading runs on a worker thread
"""

import ctypes, io, json, os, re, shutil, struct, subprocess, sys, tempfile, threading, time, traceback
import queue, urllib.parse, urllib.request
from ctypes import wintypes
from datetime import datetime

VERSION = "1.0.2"

try:
    import win32api, win32clipboard, win32con, win32gui, win32process
except ImportError:
    ctypes.windll.user32.MessageBoxW(None, "ZT Copy AE needs pywin32.\n\nRun install.bat again.", "ZT Copy AE", 0x10)
    sys.exit(1)

# ---------------------------------------------------------------- paths / config
HOME      = os.path.expanduser("~")
SAVE_DIR  = os.path.join(HOME, "Documents", "ZT Copy AE")           # pasted images, downloads, conversions
WORK_DIR  = os.path.join(tempfile.gettempdir(), "zt_copy_ae")
JOB_DIR   = os.path.join(WORK_DIR, "jobs")
LOG_FILE  = os.path.join(WORK_DIR, "zt_copy_ae.log")
HERE      = os.path.dirname(os.path.abspath(__file__))
LISTENER  = os.path.join(HERE, "listener", "ZT_Copy_AE_Listener.jsx")
for d in (SAVE_DIR, JOB_DIR):
    os.makedirs(d, exist_ok=True)

# What After Effects opens natively (imported as-is)
AE_NATIVE = {
    # images
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".tga", ".psd", ".exr", ".hdr",
    ".dpx", ".cin", ".sgi", ".rla", ".rpf", ".pict", ".pct", ".ico", ".svg", ".ai", ".eps", ".pdf",
    ".heif", ".heic", ".crw", ".cr2", ".cr3", ".nef", ".arw", ".dng", ".orf", ".raf", ".rw2",
    # video
    ".mp4", ".m4v", ".mov", ".avi", ".mxf", ".mpg", ".mpeg", ".m2v", ".mts", ".m2ts", ".r3d",
    ".braw", ".dv", ".3gp", ".mp2", ".vob", ".mod", ".wmv", ".gif",
    # audio
    ".wav", ".aif", ".aiff", ".mp3", ".aac", ".m4a", ".mpa",
    # projects / 3D
    ".aep", ".aepx", ".prproj", ".c4d", ".obj", ".glb", ".gltf", ".fbx", ".json", ".csv", ".tsv",
}
# Converted first, then imported
IMG_CONVERT   = {".webp", ".avif", ".jfif", ".jxl", ".qoi", ".dds", ".pcx", ".ppm", ".pgm", ".pbm"}
VIDEO_CONVERT = {".mkv", ".webm", ".flv", ".ts", ".ogv", ".f4v", ".rmvb", ".rm", ".asf", ".divx", ".y4m", ".apng"}
AUDIO_CONVERT = {".ogg", ".oga", ".opus", ".flac", ".wma", ".ac3", ".alac", ".amr", ".caf", ".weba"}
MEDIA_EXTS    = AE_NATIVE | IMG_CONVERT | VIDEO_CONVERT | AUDIO_CONVERT
SEQ_EXTS      = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".tga", ".exr", ".dpx", ".bmp", ".psd", ".hdr", ".cin"}
WEB_GRAB_EXTS = {".gif", ".mp4", ".webm", ".mov", ".m4v", ".apng"}   # prefer original over the clipboard bitmap

CF_PNG  = win32clipboard.RegisterClipboardFormat("PNG")
CF_HTML = win32clipboard.RegisterClipboardFormat("HTML Format")
jobs    = queue.Queue()
ae_exe  = {"path": None}           # last seen AfterFX*.exe, for the fallback launch


# ---------------------------------------------------------------- logging
def log(msg):
    try:
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 1_000_000:
            os.replace(LOG_FILE, LOG_FILE + ".old")
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now():%m-%d %H:%M:%S}] {msg}\n")
    except Exception:
        pass


# ---------------------------------------------------------------- single instance
def single_instance():
    h = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\ZT_Copy_AE_Mutex")
    if ctypes.windll.kernel32.GetLastError() == 183:        # ERROR_ALREADY_EXISTS
        sys.exit(0)
    return h


# ---------------------------------------------------------------- AE window detection
_fg_cache = {"hwnd": None, "pid": None, "ae": False}

def ae_foreground():
    """True if the focused window belongs to any After Effects (release or Beta)."""
    hwnd = win32gui.GetForegroundWindow()
    if not hwnd:
        return False
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
    except Exception:
        return False
    if pid == _fg_cache["pid"]:
        return _fg_cache["ae"]
    is_ae = False
    try:
        h = win32api.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
        try:
            exe = win32process.GetModuleFileNameEx(h, 0)
        finally:
            win32api.CloseHandle(h)
        name = os.path.basename(exe).lower()
        is_ae = name.startswith("afterfx") and name.endswith(".exe")
        if is_ae:
            ae_exe["path"] = exe
    except Exception:
        pass
    _fg_cache.update(pid=pid, ae=is_ae)
    return is_ae


# ---------------------------------------------------------------- clipboard
def _open_clipboard():
    for _ in range(25):                     # another app may hold it for a moment
        try:
            win32clipboard.OpenClipboard()
            return True
        except Exception:
            time.sleep(0.02)
    return False


def _html_media_src(html):
    """Original media URL from the HTML a browser puts on the clipboard (gif/video only)."""
    try:
        base = re.search(r"SourceURL:(\S+)", html)
        for m in re.finditer(r'<(?:img|video|source)[^>]+src="([^"]+)"', html, re.I):
            src = m.group(1).replace("&amp;", "&")
            if src.startswith("data:"):
                continue
            if base:
                src = urllib.parse.urljoin(base.group(1), src)
            if os.path.splitext(urllib.parse.urlparse(src).path)[1].lower() in WEB_GRAB_EXTS:
                return src
    except Exception:
        pass
    return None


def read_clipboard():
    """-> (kind, data). Only raw bytes are copied while the clipboard is open."""
    if not _open_clipboard():
        return None, None
    try:
        avail = win32clipboard.IsClipboardFormatAvailable
        get = win32clipboard.GetClipboardData
        if avail(win32con.CF_HDROP):
            return "files", list(get(win32con.CF_HDROP))
        if avail(CF_HTML):
            raw = get(CF_HTML)
            html = raw.decode("utf-8", "ignore") if isinstance(raw, bytes) else raw
            src = _html_media_src(html)
            if src:
                return "url", src
        if avail(CF_PNG):
            return "png", get(CF_PNG)
        if avail(17):                                         # CF_DIBV5 (keeps alpha)
            return "dib", get(17)
        if avail(win32con.CF_DIB):
            return "dib", get(win32con.CF_DIB)
        if avail(win32con.CF_UNICODETEXT):
            t = (get(win32con.CF_UNICODETEXT) or "").strip().strip('"')
            if "\n" in t or len(t) > 2000:
                return None, None
            if t.startswith(("http://", "https://")):
                ext = os.path.splitext(urllib.parse.urlparse(t).path)[1].lower()
                if ext in MEDIA_EXTS:
                    return "url", t
            elif len(t) < 400 and re.match(r"^([a-zA-Z]:\\|\\\\)", t) and os.path.exists(t):
                return "files", [t]
    except Exception as e:
        log(f"clipboard read error: {e!r}")
    finally:
        try:
            win32clipboard.CloseClipboard()
        except Exception:
            pass
    return None, None


# ---------------------------------------------------------------- saving / downloading
def unique(name):
    base, ext = os.path.splitext(name)
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base)[:80] or "paste"
    p = os.path.join(SAVE_DIR, base + ext)
    i = 1
    while os.path.exists(p):
        p = os.path.join(SAVE_DIR, f"{base}_{i}{ext}")
        i += 1
    return p


def stamp(ext):
    return unique(f"paste_{datetime.now():%Y-%m-%d_%H-%M-%S}{ext}")


def save_png_bytes(data):
    dst = stamp(".png")
    with open(dst, "wb") as f:
        f.write(data)
    return dst


def save_dib(data):
    """CF_DIB / CF_DIBV5 -> PNG (Pillow) or BMP (no Pillow needed)."""
    hdr = struct.unpack_from("<I", data, 0)[0]
    bits, compression, colors = struct.unpack_from("<H", data, 14)[0], struct.unpack_from("<I", data, 16)[0], struct.unpack_from("<I", data, 32)[0]
    masks = 12 if (compression == 3 and hdr == 40) else 0     # BI_BITFIELDS masks follow a v1 header
    palette = (colors or (1 << bits if bits <= 8 else 0)) * 4
    bmp = b"BM" + struct.pack("<IHHI", 14 + len(data), 0, 0, 14 + hdr + masks + palette) + data
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(bmp))
        img.load()
        if img.mode == "RGBA" and img.getchannel("A").getextrema() == (0, 0):
            img = img.convert("RGB")              # apps that write 32-bit with an empty alpha
        dst = stamp(".png")
        img.save(dst, "PNG", compress_level=1)
        return dst
    except ImportError:
        dst = stamp(".bmp")
        with open(dst, "wb") as f:
            f.write(bmp)
        return dst


def download(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 ZT-Copy-AE"})
    with urllib.request.urlopen(req, timeout=30) as r:
        name = os.path.basename(urllib.parse.unquote(urllib.parse.urlparse(r.geturl()).path)) or "download"
        if not os.path.splitext(name)[1]:
            ctype = (r.headers.get("Content-Type") or "").split(";")[0]
            name += {"image/gif": ".gif", "video/mp4": ".mp4", "video/webm": ".webm", "image/png": ".png",
                     "image/jpeg": ".jpg", "image/webp": ".webp"}.get(ctype, ".bin")
        dst = unique(name)
        with open(dst + ".part", "wb") as f:
            shutil.copyfileobj(r, f, 4 << 20)                # streamed, any size
    os.replace(dst + ".part", dst)
    return dst


# ---------------------------------------------------------------- format conversion
FFMPEG = shutil.which("ffmpeg")
NOWIN  = 0x08000000                                           # CREATE_NO_WINDOW

def _ffmpeg(args):
    r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y"] + args,
                       creationflags=NOWIN, capture_output=True, text=True)
    return r.returncode == 0, r.stderr[-400:]


def _codecs(path):
    probe = shutil.which("ffprobe")
    if not probe:
        return None, "?"
    try:
        r = subprocess.run([probe, "-v", "error", "-show_entries", "stream=codec_type,codec_name", "-of", "json", path],
                           creationflags=NOWIN, capture_output=True, text=True, timeout=20)
        streams = json.loads(r.stdout).get("streams", [])
        v = next((s["codec_name"] for s in streams if s.get("codec_type") == "video"), None)
        a = next((s["codec_name"] for s in streams if s.get("codec_type") == "audio"), None)
        return v, a
    except Exception:
        return None, "?"


def convert(path):
    """Return a path AE can import (the original when it already can)."""
    ext = os.path.splitext(path)[1].lower()
    stem = os.path.splitext(os.path.basename(path))[0]
    if ext in IMG_CONVERT:
        try:
            from PIL import Image
            try:
                import pillow_avif  # noqa: F401  (optional)
            except ImportError:
                pass
            dst = unique(stem + ".png")
            with Image.open(path) as im:
                if getattr(im, "n_frames", 1) > 1 and FFMPEG:        # animated webp -> video
                    raise ValueError("animated")
                im.save(dst, "PNG", compress_level=1)
            return dst
        except Exception:
            pass                                                     # fall through to ffmpeg
    if FFMPEG and (ext in IMG_CONVERT or ext in VIDEO_CONVERT):
        dst = unique(stem + ".mp4")
        # 1) remux (instant, no quality loss) when AE can already decode the codecs
        v, a = _codecs(path)
        ok = False
        if v in ("h264", "hevc", "mpeg4", "prores", "mjpeg") and a in (None, "aac", "mp3", "pcm_s16le"):
            ok, _ = _ffmpeg(["-i", path, "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy", "-movflags", "+faststart", dst])
        if not ok:
            ok, err = _ffmpeg(["-i", path, "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "libx264", "-preset", "veryfast",
                               "-crf", "14", "-pix_fmt", "yuv420p", "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                               "-c:a", "aac", "-b:a", "320k", dst])
            if not ok:
                log(f"ffmpeg failed on {path}: {err}")
                return path
        return dst
    if FFMPEG and ext in AUDIO_CONVERT:
        dst = unique(stem + ".wav")
        ok, err = _ffmpeg(["-i", path, "-vn", "-c:a", "pcm_s16le", dst])
        return dst if ok else path
    return path


# ---------------------------------------------------------------- folders / sequences
_SEQ = re.compile(r"^(.*?)(\d+)(\.[^.]+)$")

def expand(paths):
    """Files stay files; folders become their media files, numbered runs become sequences."""
    out = []
    for p in paths:
        if os.path.isfile(p):
            out.append({"path": p})
        elif os.path.isdir(p):
            for root, dirs, names in os.walk(p):
                dirs.sort()
                groups, singles = {}, []
                for n in sorted(names):
                    ext = os.path.splitext(n)[1].lower()
                    if ext not in MEDIA_EXTS:
                        continue
                    m = _SEQ.match(n)
                    if m and ext in SEQ_EXTS:
                        groups.setdefault((m.group(1), ext), []).append(n)
                    else:
                        singles.append(n)
                for (_, _), files in sorted(groups.items()):
                    if len(files) >= 3:
                        out.append({"path": os.path.join(root, files[0]), "seq": True})
                    else:
                        singles += files
                out += [{"path": os.path.join(root, n)} for n in sorted(singles)]
    return out


# ---------------------------------------------------------------- talking to AE
JSX_IMPORT = r"""
(function () {
  var items = %s, made = [], failed = [];
  if (!app.project) app.newProject();
  app.beginUndoGroup("ZT Copy AE Paste");
  try {
    var bin = null;
    for (var b = 1; b <= app.project.numItems; b++) {
      var it = app.project.item(b);
      if (it instanceof FolderItem && it.name === "ZT Copy AE" && it.parentFolder === app.project.rootFolder) { bin = it; break; }
    }
    for (var i = 0; i < items.length; i++) {
      var f = new File(items[i].path);
      try {
        var io = new ImportOptions(f);
        if (items[i].seq && io.canSequence) { io.sequence = true; io.forceAlphabetical = false; }
        if (io.canImportAs(ImportAsType.FOOTAGE)) io.importAs = ImportAsType.FOOTAGE;
        var item = app.project.importFile(io);
        if (!bin) bin = app.project.items.addFolder("ZT Copy AE");
        try { item.parentFolder = bin; } catch (e) {}
        made.push(item);
      } catch (e) { failed.push(f.displayName + "  (" + e.message + ")"); }
    }
    var comp = app.project.activeItem;
    if (!(comp instanceof CompItem)) { try { comp = app.activeViewer && app.activeViewer.type === ViewerType.VIEWER_COMPOSITION ? app.project.activeItem : null; } catch (e) { comp = null; } }
    if (comp instanceof CompItem) {
      for (var j = made.length - 1; j >= 0; j--) {
        if (!(made[j] instanceof FootageItem || made[j] instanceof CompItem)) continue;  // AVItem isn't a global in AE
        try { var L = comp.layers.add(made[j]); L.startTime = comp.time; } catch (e) {}
      }
    }
  } finally { app.endUndoGroup(); }
  if (failed.length) alert("ZT Copy AE could not import:\n\n" + failed.join("\n"));
})();
"""


def listener_alive():
    try:
        return time.time() - os.path.getmtime(os.path.join(JOB_DIR, "heartbeat.txt")) < 3
    except OSError:
        return False


def run_in_ae(jsx):
    """Hand a script to AE: via the in-AE listener (fast) or by launching AfterFX -r (fallback)."""
    name = f"job_{time.time_ns()}.jsx"
    if listener_alive():
        tmp = os.path.join(JOB_DIR, name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(jsx)
        os.replace(tmp, os.path.join(JOB_DIR, name))           # atomic: AE never reads half a file
        return "listener"
    exe = ae_exe["path"]
    if not exe:
        log("AE path unknown; cannot run script")
        return "none"
    # Bootstrap the listener into this AE session too, so the next paste is fast.
    boot = ""
    try:
        with open(LISTENER, encoding="utf-8") as fh:
            boot = fh.read() + "\n"                       # inlined: $.evalFile is unreliable under -r
    except OSError:
        pass
    path = os.path.join(WORK_DIR, name)
    with open(path, "w", encoding="utf-8-sig") as fh:
        fh.write(boot + jsx)
    subprocess.Popen([exe, "-r", path], creationflags=NOWIN)
    return "launch"


def import_to_ae(items):
    data = [{"path": it["path"].replace("\\", "/"), "seq": bool(it.get("seq"))} for it in items]
    return run_in_ae(JSX_IMPORT % json.dumps(data))


# ---------------------------------------------------------------- the paste pipeline
def gather(kind, data):
    if kind == "files":
        items = expand(data)
    elif kind == "png":
        items = [{"path": save_png_bytes(data)}]
    elif kind == "dib":
        items = [{"path": save_dib(data)}]
    elif kind == "url":
        log(f"downloading {data}")
        items = [{"path": download(data)}]
    else:
        return []
    for it in items:
        if not it.get("seq"):
            it["path"] = convert(it["path"])
    return items


def handle_paste():
    t0 = time.perf_counter()
    kind = data = None
    for _ in range(8):                           # browsers fill the clipboard a beat late
        kind, data = read_clipboard()
        if kind:
            break
        time.sleep(0.06)
    if not kind:
        return                                   # AE-internal paste (layers, keys, effects) - leave it alone
    try:
        items = gather(kind, data)
    except Exception as e:
        if kind == "url":                        # web grab failed: fall back to the bitmap if there is one
            log(f"download failed ({e!r}); trying clipboard bitmap")
            if _open_clipboard():
                try:
                    png = win32clipboard.GetClipboardData(CF_PNG) if win32clipboard.IsClipboardFormatAvailable(CF_PNG) else None
                finally:
                    win32clipboard.CloseClipboard()
                if png:
                    items = [{"path": save_png_bytes(png)}]
                else:
                    raise
            else:
                raise
        else:
            raise
    if not items:
        log(f"{kind}: nothing importable")
        return
    how = import_to_ae(items)
    log(f"pasted {len(items)} ({kind}, {how}, {int((time.perf_counter() - t0) * 1000)} ms): "
        f"{items[0]['path']}{' ...' if len(items) > 1 else ''}")


def worker():
    while True:
        jobs.get()
        time.sleep(0.04)                         # let AE run its own paste first
        while not jobs.empty():                  # several Ctrl+V in a burst -> one import
            jobs.get_nowait()
        try:
            handle_paste()
        except Exception:
            log("ERROR " + traceback.format_exc().strip().replace("\n", " | "))


# ---------------------------------------------------------------- key watching
def watch_keys():
    gks = ctypes.windll.user32.GetAsyncKeyState
    gks.restype = ctypes.c_short
    VK_CONTROL, VK_V, VK_SHIFT, VK_MENU = 0x11, 0x56, 0x10, 0x12
    was = False
    while True:
        v = gks(VK_V)
        down = bool(v & 0x8000) and bool(gks(VK_CONTROL) & 0x8000)
        tapped = bool(v & 1) and bool(gks(VK_CONTROL) & 0x8000)     # catches very short taps
        if (down or tapped) and not was:
            if not (gks(VK_SHIFT) & 0x8000) and not (gks(VK_MENU) & 0x8000) and ae_foreground():
                jobs.put(1)
            was = True
        elif not down:
            was = False
        time.sleep(0.015)


def main():
    if "--version" in sys.argv:
        print(VERSION); return
    _mutex = single_instance()
    for n in os.listdir(WORK_DIR):                       # leftovers from fallback launches
        if n.startswith("job_") and n.endswith(".jsx"):
            try:
                os.remove(os.path.join(WORK_DIR, n))
            except OSError:
                pass
    log(f"ZT Copy AE {VERSION} started (ffmpeg: {'yes' if FFMPEG else 'no'})")
    threading.Thread(target=worker, daemon=True).start()
    while True:                                  # never die: restart the watcher if anything throws
        try:
            watch_keys()
        except Exception:
            log("watcher crashed, restarting: " + traceback.format_exc().strip().replace("\n", " | "))
            time.sleep(1)


if __name__ == "__main__":
    main()


