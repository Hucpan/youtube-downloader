"""YouTube Downloader — GUI for yt-dlp.

Modes:
  1. Видео               — MP4 (best / 1080 / 720 / 480)
  2. Видео + текст       — MP4 with embedded subtitles + .srt + clean .txt next to it
  3. Только текст        — .srt (with timecodes) + clean .txt transcript, no video
  4. Только аудио        — MP3
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog

import customtkinter as ctk
import yt_dlp

APP_NAME = "YouTube Downloader"
CONFIG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "YTDownloader")
CONFIG_FILE = os.path.join(CONFIG_DIR, "settings.json")
DEFAULT_DIR = os.path.join(os.path.expanduser("~"), "Downloads", "YouTube")

MODES = [
    ("video", "🎬  Видео", "MP4 файл без текста"),
    ("video_text", "🎬+📝  Видео + текст", "MP4 со встроенными субтитрами,\nплюс .srt и .txt рядом"),
    ("text", "📝  Только текст", ".srt с таймкодами и чистый .txt,\nвидео не скачивается"),
    ("audio", "🎵  Только аудио", "MP3 192 kbps"),
]
QUALITIES = {"Лучшее": None, "1080p": 1080, "720p": 720, "480p": 480}
LANGS = {
    "Русский + English": ["ru", "en"],
    "Русский": ["ru"],
    "English": ["en"],
    "Язык оригинала": None,  # resolved per video
}


# ---------------------------------------------------------------- helpers
def resource_path(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def find_ffmpeg():
    """Return directory containing ffmpeg.exe, or None."""
    exe_dir = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
    candidates = [exe_dir, os.path.join(exe_dir, "ffmpeg")]
    for c in candidates:
        if os.path.isfile(os.path.join(c, "ffmpeg.exe")):
            return c
    w = shutil.which("ffmpeg")
    if w:
        return os.path.dirname(w)
    pattern = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages",
                           "*FFmpeg*", "*", "bin", "ffmpeg.exe")
    hits = glob.glob(pattern)
    if hits:
        return os.path.dirname(sorted(hits)[-1])
    return None


def find_js_runtimes():
    """YouTube needs a JS runtime (deno or node) to unlock all formats."""
    rt = {}
    for name in ("deno", "node"):
        p = shutil.which(name)
        if not p and name == "node":
            c = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "nodejs", "node.exe")
            p = c if os.path.isfile(c) else None
        if p:
            rt[name] = {"path": p}
    return rt


JS_RUNTIMES = find_js_runtimes()


def load_config():
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(cfg):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


TAG_RE = re.compile(r"<[^>]+>")
TIME_RE = re.compile(r"^\d{2}:\d{2}:\d{2}[,.]\d{3}\s*-->")


def srt_to_text(srt_path):
    """Turn .srt/.vtt into readable plain text: no numbers, no timecodes,
    no duplicated rolling lines from YouTube auto-captions."""
    with open(srt_path, encoding="utf-8", errors="replace") as f:
        raw = f.read()
    out, recent = [], []
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.isdigit() or TIME_RE.match(s) or s.startswith(("WEBVTT", "Kind:", "Language:")):
            continue
        s = TAG_RE.sub("", s).replace("&nbsp;", " ").replace("&amp;", "&").strip()
        if not s or s in recent:
            continue
        out.append(s)
        recent = (recent + [s])[-4:]
    # join into paragraphs (~ every 8 lines) for readability
    paras, buf = [], []
    for i, s in enumerate(out, 1):
        buf.append(s)
        if len(buf) >= 14 or s.endswith((".", "!", "?", "…")) and len(buf) >= 5:
            paras.append(" ".join(buf))
            buf = []
    if buf:
        paras.append(" ".join(buf))
    return "\n\n".join(paras)


def make_transcripts(ydl, info, log):
    """Create clean .txt next to every downloaded .srt (works for playlists too)."""
    if not info:
        return
    if info.get("_type") == "playlist" or info.get("entries"):
        for e in info.get("entries") or []:
            make_transcripts(ydl, e, log)
        return
    base = os.path.splitext(ydl.prepare_filename(info))[0]
    subs = glob.glob(glob.escape(base) + ".*.srt") or glob.glob(glob.escape(base) + ".*.vtt")
    if not subs:
        log(f"⚠ Нет субтитров на выбранном языке: {info.get('title', '')}")
        return
    for sub in subs:
        txt_path = os.path.splitext(sub)[0] + ".txt"
        try:
            text = srt_to_text(sub)
            if text.strip():
                with open(txt_path, "w", encoding="utf-8") as f:
                    f.write(f"{info.get('title', '')}\n{info.get('webpage_url', '')}\n\n{text}\n")
                log(f"📝 Текст: {os.path.basename(txt_path)}")
        except Exception as e:
            log(f"Не удалось сделать текст из {os.path.basename(sub)}: {e}")


# ---------------------------------------------------------------- app
class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        self.title(APP_NAME)
        self.geometry("760x720")
        self.minsize(680, 640)
        try:
            self.iconbitmap(resource_path("icon.ico"))
        except Exception:
            pass

        self.cfg = load_config()
        self.mode = tk.StringVar(value=self.cfg.get("mode", "video"))
        self.quality = tk.StringVar(value=self.cfg.get("quality", "Лучшее"))
        self.lang = tk.StringVar(value=self.cfg.get("lang", "Русский + English"))
        self.folder = tk.StringVar(value=self.cfg.get("folder", DEFAULT_DIR))
        self.playlist = tk.BooleanVar(value=False)
        self.busy = False
        self.cancel_flag = False
        self.ffmpeg_dir = find_ffmpeg()

        self._build()
        self._on_mode()
        if not self.ffmpeg_dir:
            self.log("⚠ ffmpeg не найден. Установите его: winget install Gyan.FFmpeg\n"
                     "  Без ffmpeg видео будет в худшем качестве, MP3 и встраивание субтитров не работают.")
        if not JS_RUNTIMES:
            self.log("⚠ Не найден Node.js или Deno — YouTube может отдавать не все форматы.\n"
                     "  Установите: winget install OpenJS.NodeJS.LTS")

    # ---------- UI
    def _build(self):
        pad = {"padx": 20}

        ctk.CTkLabel(self, text="▶  YouTube Downloader", font=ctk.CTkFont(size=24, weight="bold"),
                     text_color="#ff4e45").pack(anchor="w", pady=(18, 4), **pad)
        ctk.CTkLabel(self, text="Вставьте ссылку, выберите что скачать и нажмите «Скачать»",
                     text_color="gray70").pack(anchor="w", **pad)

        # URL row
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", pady=(14, 6), **pad)
        self.url_entry = ctk.CTkEntry(row, placeholder_text="https://www.youtube.com/watch?v=...",
                                      height=40, font=ctk.CTkFont(size=14))
        self.url_entry.pack(side="left", fill="x", expand=True)
        self.url_entry.bind("<Return>", lambda e: self.start())
        ctk.CTkButton(row, text="📋 Вставить", width=110, height=40, fg_color="gray30",
                      hover_color="gray40", command=self.paste).pack(side="left", padx=(8, 0))

        ctk.CTkCheckBox(self, text="Если это плейлист — скачать весь плейлист", variable=self.playlist
                        ).pack(anchor="w", pady=(2, 10), **pad)

        # Mode cards
        cards = ctk.CTkFrame(self, fg_color="transparent")
        cards.pack(fill="x", **pad)
        self.cards = {}
        for i, (key, title, desc) in enumerate(MODES):
            card = ctk.CTkFrame(cards, corner_radius=12, border_width=2, border_color="gray25")
            card.grid(row=i // 2, column=i % 2, sticky="nsew", padx=5, pady=5)
            cards.grid_columnconfigure(i % 2, weight=1)
            t = ctk.CTkLabel(card, text=title, font=ctk.CTkFont(size=16, weight="bold"), anchor="w")
            t.pack(anchor="w", padx=14, pady=(10, 0))
            d = ctk.CTkLabel(card, text=desc, text_color="gray65", justify="left", anchor="w")
            d.pack(anchor="w", padx=14, pady=(2, 10))
            for w in (card, t, d):
                w.bind("<Button-1>", lambda e, k=key: self._select_mode(k))
                w.configure(cursor="hand2")
            self.cards[key] = card

        # Options
        opts = ctk.CTkFrame(self, fg_color="transparent")
        opts.pack(fill="x", pady=(10, 0), **pad)
        ctk.CTkLabel(opts, text="Качество:").grid(row=0, column=0, sticky="w")
        self.q_menu = ctk.CTkSegmentedButton(opts, values=list(QUALITIES), variable=self.quality)
        self.q_menu.grid(row=0, column=1, sticky="w", padx=10, pady=4)
        ctk.CTkLabel(opts, text="Язык текста:").grid(row=1, column=0, sticky="w")
        self.l_menu = ctk.CTkOptionMenu(opts, values=list(LANGS), variable=self.lang, width=200)
        self.l_menu.grid(row=1, column=1, sticky="w", padx=10, pady=4)

        frow = ctk.CTkFrame(self, fg_color="transparent")
        frow.pack(fill="x", pady=(8, 0), **pad)
        ctk.CTkLabel(frow, text="Папка:").pack(side="left")
        ctk.CTkEntry(frow, textvariable=self.folder).pack(side="left", fill="x", expand=True, padx=8)
        ctk.CTkButton(frow, text="Выбрать…", width=90, fg_color="gray30", hover_color="gray40",
                      command=self.pick_folder).pack(side="left")
        ctk.CTkButton(frow, text="📂 Открыть", width=90, fg_color="gray30", hover_color="gray40",
                      command=self.open_folder).pack(side="left", padx=(6, 0))

        # Download button + progress
        self.go_btn = ctk.CTkButton(self, text="⬇  СКАЧАТЬ", height=48, font=ctk.CTkFont(size=17, weight="bold"),
                                    fg_color="#e62117", hover_color="#b3150d", command=self.start)
        self.go_btn.pack(fill="x", pady=(16, 8), **pad)
        self.progress = ctk.CTkProgressBar(self, height=12, progress_color="#e62117")
        self.progress.set(0)
        self.progress.pack(fill="x", **pad)
        self.status = ctk.CTkLabel(self, text="Готов к работе", text_color="gray70", anchor="w")
        self.status.pack(fill="x", pady=(4, 4), **pad)

        self.logbox = ctk.CTkTextbox(self, height=140, font=ctk.CTkFont(family="Consolas", size=12))
        self.logbox.pack(fill="both", expand=True, pady=(0, 16), **pad)
        self.logbox.configure(state="disabled")

    def _select_mode(self, key):
        if self.busy:
            return
        self.mode.set(key)
        self._on_mode()

    def _on_mode(self):
        m = self.mode.get()
        for k, card in self.cards.items():
            card.configure(border_color="#e62117" if k == m else "gray25",
                           fg_color=("gray85", "#2b1d1d") if k == m else ("gray90", "gray17"))
        self.q_menu.configure(state="normal" if m in ("video", "video_text") else "disabled")
        self.l_menu.configure(state="normal" if m in ("video_text", "text") else "disabled")

    # ---------- small actions
    def paste(self):
        try:
            self.url_entry.delete(0, "end")
            self.url_entry.insert(0, self.clipboard_get().strip())
        except Exception:
            pass

    def pick_folder(self):
        d = filedialog.askdirectory(initialdir=self.folder.get() or DEFAULT_DIR)
        if d:
            self.folder.set(os.path.normpath(d))

    def open_folder(self):
        d = self.folder.get()
        os.makedirs(d, exist_ok=True)
        os.startfile(d)

    def log(self, msg):
        def _do():
            self.logbox.configure(state="normal")
            self.logbox.insert("end", msg + "\n")
            self.logbox.see("end")
            self.logbox.configure(state="disabled")
        self.after(0, _do)

    def set_status(self, text, frac=None):
        def _do():
            self.status.configure(text=text)
            if frac is not None:
                self.progress.set(max(0, min(1, frac)))
        self.after(0, _do)

    # ---------- download
    def start(self):
        if self.busy:
            self.cancel_flag = True
            self.set_status("Отмена…")
            return
        url = self.url_entry.get().strip()
        if not url.startswith("http"):
            self.set_status("⚠ Вставьте ссылку на видео")
            return
        self.cfg.update(mode=self.mode.get(), quality=self.quality.get(), lang=self.lang.get(),
                        folder=self.folder.get())
        save_config(self.cfg)
        self.busy, self.cancel_flag = True, False
        self.go_btn.configure(text="✖  ОТМЕНА", fg_color="gray35", hover_color="gray45")
        self.progress.set(0)
        threading.Thread(target=self._worker, args=(url,), daemon=True).start()

    def _finish(self, ok, msg):
        def _do():
            self.busy = False
            self.go_btn.configure(text="⬇  СКАЧАТЬ", fg_color="#e62117", hover_color="#b3150d")
            self.status.configure(text=msg)
            if ok:
                self.progress.set(1)
                self.url_entry.delete(0, "end")
        self.after(0, _do)

    def _hook(self, d):
        if self.cancel_flag:
            raise yt_dlp.utils.DownloadCancelled("Отменено пользователем")
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes", 0)
            frac = done / total if total else 0
            speed = d.get("speed") or 0
            eta = d.get("eta")
            name = os.path.basename(d.get("filename", ""))[:50]
            txt = f"{frac*100:5.1f}%  {done/1e6:.1f}/{total/1e6:.1f} МБ  {speed/1e6:.1f} МБ/с"
            if eta is not None:
                txt += f"  осталось {int(eta)//60}:{int(eta)%60:02d}"
            self.set_status(f"Скачивание: {name}   {txt}", frac)
        elif d["status"] == "finished":
            self.set_status("Обработка файла (ffmpeg)…", 1)

    def _pp_hook(self, d):
        if d["status"] == "started":
            names = {"FFmpegMerger": "Склейка видео и звука", "FFmpegExtractAudio": "Конвертация в MP3",
                     "FFmpegEmbedSubtitle": "Встраивание субтитров", "FFmpegSubtitlesConvertor": "Конвертация субтитров"}
            n = names.get(d.get("postprocessor"))
            if n:
                self.set_status(n + "…")

    def _build_opts(self, sub_langs):
        mode, folder = self.mode.get(), self.folder.get()
        height = QUALITIES.get(self.quality.get())
        os.makedirs(folder, exist_ok=True)
        tmpl = "%(title).150B [%(id)s].%(ext)s"
        if self.playlist.get():
            tmpl = "%(playlist_title|Плейлист).80B/%(playlist_index|0)03d - " + tmpl
        opts = {
            "outtmpl": os.path.join(folder, tmpl),
            "noplaylist": not self.playlist.get(),
            "progress_hooks": [self._hook],
            "postprocessor_hooks": [self._pp_hook],
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "windowsfilenames": True,
            "ignoreerrors": "only_download" if self.playlist.get() else False,
            "logger": _Logger(self.log),
            "postprocessors": [],
            "retries": 10,
            "fragment_retries": 10,
        }
        if self.ffmpeg_dir:
            opts["ffmpeg_location"] = self.ffmpeg_dir
        opts["js_runtimes"] = JS_RUNTIMES

        hcap = f"[height<={height}]" if height else ""
        if mode in ("video", "video_text"):
            if self.ffmpeg_dir:
                opts["format"] = f"bv*{hcap}+ba/b{hcap}/b"
                # best resolution first, then H.264 + AAC so the MP4 plays everywhere
                opts["format_sort"] = ["res", "fps", "vcodec:h264", "acodec:aac"]
                opts["merge_output_format"] = "mp4"
            else:
                opts["format"] = f"b{hcap}[ext=mp4]/b"
        elif mode == "audio":
            opts["format"] = "ba/b"
            if self.ffmpeg_dir:
                opts["postprocessors"].append({"key": "FFmpegExtractAudio", "preferredcodec": "mp3",
                                               "preferredquality": "192"})
        elif mode == "text":
            opts["skip_download"] = True

        if mode in ("video_text", "text"):
            opts.update(writesubtitles=True, writeautomaticsub=True, subtitleslangs=sub_langs,
                        subtitlesformat="srt/vtt/best")
            if self.ffmpeg_dir:
                opts["postprocessors"].append({"key": "FFmpegSubtitlesConvertor", "format": "srt",
                                               "when": "before_dl"})
                if mode == "video_text":
                    opts["postprocessors"].append({"key": "FFmpegEmbedSubtitle", "already_have_subtitle": True})
        return opts

    def _resolve_langs(self, url):
        langs = LANGS[self.lang.get()]
        if langs is not None:
            return langs
        # "Язык оригинала": ask YouTube which language the video is in
        try:
            with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True,
                                   "js_runtimes": JS_RUNTIMES,
                                   "noplaylist": not self.playlist.get(), "extract_flat": "in_playlist"}) as y:
                info = y.extract_info(url, download=False)
            if info.get("_type") == "playlist":
                return ["ru", "en"]
            lang = info.get("language")
            if not lang:
                orig = [k for k in (info.get("automatic_captions") or {}) if k.endswith("-orig")]
                lang = orig[0][:-5] if orig else None
            if lang:
                self.log(f"Язык оригинала: {lang}")
                return [lang, f"{lang}-orig"]
        except Exception:
            pass
        return ["ru", "en"]

    def _worker(self, url):
        mode = self.mode.get()
        try:
            self.log(f"\n━━━ {dict((k, t) for k, t, _ in MODES)[mode].split('  ', 1)[1]}: {url}")
            sub_langs = self._resolve_langs(url) if mode in ("video_text", "text") else []
            if mode in ("video_text", "text"):
                # YouTube auto-captions are listed as e.g. "ru" (translated) and "en-orig"; prefer real tracks
                sub_langs = [l for l in sub_langs]
            opts = self._build_opts(sub_langs)
            with yt_dlp.YoutubeDL(opts) as ydl:
                self.set_status("Получаю информацию о видео…", 0)
                info = ydl.extract_info(url, download=True)
                if mode in ("video_text", "text"):
                    make_transcripts(ydl, info, self.log)
            title = (info or {}).get("title", "")
            n = len(info.get("entries") or []) if info and info.get("_type") == "playlist" else 1
            self.log(f"✅ Готово: {title}" + (f" ({n} шт.)" if n > 1 else ""))
            self._finish(True, f"✅ Готово! Файлы в папке: {self.folder.get()}")
        except yt_dlp.utils.DownloadCancelled:
            self.log("✖ Отменено")
            self._finish(False, "Отменено")
        except Exception as e:
            msg = re.sub(r"\x1b\[[0-9;]*m", "", str(e))
            self.log(f"❌ Ошибка: {msg}")
            self._finish(False, "❌ Ошибка — подробности в журнале ниже")


class _Logger:
    def __init__(self, log):
        self.log = log

    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    def warning(self, msg):
        if "No supported JavaScript runtime" in msg or "SABR" in msg:
            return
        self.log("⚠ " + re.sub(r"\x1b\[[0-9;]*m", "", msg)[:300])

    def error(self, msg):
        self.log("❌ " + re.sub(r"\x1b\[[0-9;]*m", "", msg)[:500])


if __name__ == "__main__":
    App().mainloop()
