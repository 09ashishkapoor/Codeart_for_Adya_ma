#!/usr/bin/env python3
"""
ASCII Reel Studio — a small desktop front-end for the reel generators.

Pick a photo, pick a style, press Render.
Runs ascii_reel.py (glyph art) or reveal_reel.py (line drawn, then filled)
in a subprocess so the window stays responsive.
"""

import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox

try:
    from PIL import Image, ImageTk
except Exception:  # pragma: no cover
    Image = ImageTk = None

BASE = Path(__file__).resolve().parent
SCRIPT = BASE / "ascii_reel.py"
REVEAL = BASE / "reveal_reel.py"
FPS = 30
STYLES = {
    "glyph": {"script": SCRIPT, "suffix": "_ascii", "label": "Glyph art"},
    "line": {"script": REVEAL, "suffix": "_reveal", "label": "Line reveal"},
}
STYLE_SECONDS = {"glyph": 10, "line": 7}

# --- look -------------------------------------------------------------------
BG = "#101014"
PANEL = "#17171d"
FIELD = "#1f1f28"
BORDER = "#2b2b36"
TEXT = "#e9e6de"
MUTED = "#8b8794"
ACCENT = "#eaa23c"
ACCENT_HOVER = "#f6b95f"
ACCENT_FG = "#1a1206"
ERROR = "#e0554a"
OK = "#5fbf8f"

FONT_TITLE = ("Segoe UI Semibold", 18)
FONT_UI = ("Segoe UI", 10)
FONT_UI_B = ("Segoe UI Semibold", 10)
FONT_SMALL = ("Segoe UI", 9)
FONT_MONO = ("Consolas", 9)


def dpi_aware():
    try:
        from ctypes import windll
        windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("ASCII Reel Studio")
        self.configure(bg=BG)
        self.geometry("960x930")
        self.minsize(880, 860)

        self.q = queue.Queue()
        self.proc = None
        self.running = False
        self.output_path = None
        self.photo = None

        self.image_var = tk.StringVar()
        self.out_var = tk.StringVar(value=str(Path.home() / "Documents" / "ascii_stuff" / "out"))
        self.bg_var = tk.StringVar(value="auto")
        self.style_var = tk.StringVar(value="line")
        self.face_var = tk.StringVar(value="0.36")
        self.length_var = tk.StringVar(value="7")
        self._last_style = None
        self.open_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="Ready")

        self._build()
        self._poll()

        for v in (self.image_var, self.out_var, self.style_var):
            v.trace_add("write", lambda *_: self._update_out_hint())
        self._update_out_hint()
        self.style_var.trace_add("write", lambda *_: self._sync_style())
        self._sync_style()

    # -- construction --------------------------------------------------------
    def _build(self):
        self.p, self.total = 0, 1

        head = tk.Frame(self, bg=BG)
        head.pack(fill="x", padx=20, pady=(18, 8))

        tk.Label(head, text="ASCII Reel Studio", bg=BG, fg=TEXT,
                 font=FONT_TITLE).pack(side="left")
        tk.Label(head, text="   photo → 1080×1920 · 30 fps · glyph or line",
                 bg=BG, fg=MUTED, font=FONT_SMALL).pack(side="left", pady=(6, 0))

        self.status = tk.Label(head, textvariable=self.status_var, bg=FIELD, fg=MUTED,
                               font=FONT_SMALL, padx=10, pady=3)
        self.status.pack(side="right")

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=20, pady=(4, 8))
        body.columnconfigure(0, weight=3, uniform="c")
        body.columnconfigure(1, weight=2, uniform="c")
        body.rowconfigure(0, weight=1)

        left = self._card(body)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        right = self._card(body)
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        self._build_left(left)
        self._build_right(right)

        # progress + log
        bottom = tk.Frame(self, bg=BG)
        bottom.pack(fill="x", padx=20, pady=(0, 16))
        self.progress = tk.Canvas(bottom, height=6, bg=FIELD, highlightthickness=0)
        self.progress.pack(fill="x", pady=(0, 8))
        self.progress.bind("<Configure>", lambda e: self._draw_progress(self.p, self.total))

        self.log = tk.Text(bottom, height=7, bg=PANEL, fg=MUTED, font=FONT_MONO,
                           relief="flat", padx=10, pady=8, wrap="word",
                           insertbackground=TEXT, highlightthickness=1,
                           highlightbackground=BORDER, state="disabled")
        self.log.pack(fill="both", expand=True)

    def _card(self, parent):
        f = tk.Frame(parent, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        return f

    def _label(self, parent, text, muted=False, font=FONT_UI):
        return tk.Label(parent, text=text, bg=PANEL, fg=MUTED if muted else TEXT,
                        font=font, anchor="w")

    def _entry(self, parent, var):
        e = tk.Entry(parent, textvariable=var, bg=FIELD, fg=TEXT, font=FONT_SMALL,
                     relief="flat", insertbackground=TEXT, highlightthickness=1,
                     highlightbackground=BORDER, highlightcolor=ACCENT)
        return e

    def _ghost_button(self, parent, text, command):
        b = tk.Button(parent, text=text, command=command, bg=FIELD, fg=TEXT,
                      activebackground=BORDER, activeforeground=TEXT,
                      font=FONT_SMALL, relief="flat", cursor="hand2",
                      padx=10, pady=4, bd=0, highlightthickness=0)
        b.bind("<Enter>", lambda e: b.configure(bg=BORDER))
        b.bind("<Leave>", lambda e: b.configure(bg=FIELD))
        return b

    def _build_left(self, card):
        pad = {"padx": 16, "pady": (0, 2)}

        self._label(card, "SOURCE PHOTO", font=FONT_UI_B).pack(fill="x", padx=16, pady=(14, 4))
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=16)
        self.image_entry = self._entry(row, self.image_var)
        self.image_entry.pack(side="left", fill="x", expand=True, ipady=5)
        self._ghost_button(row, "Browse", self.pick_image).pack(side="left", padx=(8, 0))

        self._label(card, "OUTPUT FOLDER", font=FONT_UI_B).pack(fill="x", padx=16, pady=(16, 4))
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=16)
        self.out_entry = self._entry(row, self.out_var)
        self.out_entry.pack(side="left", fill="x", expand=True, ipady=5)
        self._ghost_button(row, "Browse", self.pick_out).pack(side="left", padx=(8, 0))

        self.out_hint = tk.Label(card, text="", bg=PANEL, fg=MUTED, font=FONT_SMALL,
                                 anchor="w")
        self.out_hint.pack(fill="x", padx=16, pady=(4, 0))

        tk.Frame(card, bg=BORDER, height=1).pack(fill="x", padx=16, pady=(16, 12))

        cols = tk.Frame(card, bg=PANEL)
        cols.pack(fill="x", padx=16)

        left = tk.Frame(cols, bg=PANEL)
        left.pack(side="left", fill="y")
        self._label(left, "BACKGROUND", font=FONT_UI_B).pack(anchor="w", pady=(0, 2))
        self._radio(left, "Auto cut", "auto").pack(anchor="w")
        self._radio(left, "Black key", "key").pack(anchor="w")

        right = tk.Frame(cols, bg=PANEL)
        right.pack(side="left", fill="y", padx=(30, 0))
        self._label(right, "STYLE", font=FONT_UI_B).pack(anchor="w", pady=(0, 2))
        self._radio(right, "Glyph art", "glyph", self.style_var).pack(anchor="w")
        self._radio(right, "Line reveal", "line", self.style_var).pack(anchor="w")

        self.style_hint = tk.Label(card, text="", bg=PANEL, fg=MUTED, font=FONT_SMALL,
                                   anchor="w", justify="left", wraplength=400)
        self.style_hint.pack(fill="x", padx=16, pady=(6, 0))

        self.face_row = tk.Frame(card, bg=PANEL)
        self.face_row.pack(fill="x", padx=16, pady=(6, 0))
        self.face_label = tk.Label(self.face_row, text="Reveal starts at", bg=PANEL,
                                   fg=MUTED, font=FONT_SMALL)
        self.face_label.pack(side="left")
        self.face_spin = tk.Spinbox(self.face_row, from_=0.10, to=0.90, increment=0.01,
                                    textvariable=self.face_var, width=5,
                                    bg=FIELD, fg=TEXT, buttonbackground=FIELD, relief="flat",
                                    font=FONT_UI, insertbackground=TEXT, highlightthickness=1,
                                    highlightbackground=BORDER, justify="center")
        self.face_spin.pack(side="left", padx=8, ipady=2)
        self.face_note = tk.Label(self.face_row, text="face height", bg=PANEL,
                                  fg=MUTED, font=FONT_SMALL)
        self.face_note.pack(side="left")

        tk.Frame(card, bg=BORDER, height=1).pack(fill="x", padx=16, pady=(14, 10))

        self._label(card, "LENGTH", font=FONT_UI_B).pack(fill="x", padx=16, pady=(0, 4))
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=16)
        spin = tk.Spinbox(row, from_=4, to=30, textvariable=self.length_var, width=4,
                          bg=FIELD, fg=TEXT, buttonbackground=FIELD, relief="flat",
                          font=FONT_UI, insertbackground=TEXT, highlightthickness=1,
                          highlightbackground=BORDER, justify="center")
        spin.pack(side="left", ipady=3)
        tk.Label(row, text="seconds", bg=PANEL, fg=MUTED, font=FONT_SMALL).pack(side="left", padx=8)

        tk.Frame(card, bg=BORDER, height=1).pack(fill="x", padx=16, pady=(18, 14))

        self.render_btn = tk.Button(card, text="Render reel", command=self.start_render,
                                    bg=ACCENT, fg=ACCENT_FG, activebackground=ACCENT_HOVER,
                                    activeforeground=ACCENT_FG, font=FONT_UI_B,
                                    relief="flat", cursor="hand2", padx=16, pady=9, bd=0,
                                    highlightthickness=0)
        self.render_btn.pack(fill="x", padx=16)
        self.render_btn.bind("<Enter>", lambda e: self.render_btn.configure(bg=ACCENT_HOVER)
                             if not self.running else None)
        self.render_btn.bind("<Leave>", lambda e: self.render_btn.configure(bg=ACCENT)
                             if not self.running else None)

        self.cancel_btn = tk.Button(card, text="Cancel", command=self.cancel_render,
                                    bg=PANEL, fg=MUTED, activebackground=PANEL,
                                    activeforeground=TEXT, font=FONT_SMALL,
                                    relief="flat", cursor="hand2", bd=0, highlightthickness=0,
                                    state="disabled")
        self.cancel_btn.pack(pady=(8, 0))

        self.open_check = tk.Checkbutton(card, text="Open folder when finished",
                                         variable=self.open_var, bg=PANEL, fg=MUTED,
                                         activebackground=PANEL, activeforeground=TEXT,
                                         selectcolor=FIELD, font=FONT_SMALL,
                                         highlightthickness=0, bd=0, anchor="w")
        self.open_check.pack(fill="x", padx=16, pady=(12, 14))

    def _radio(self, parent, text, value, var=None):
        return tk.Radiobutton(parent, text=text, value=value, variable=var or self.bg_var,
                              bg=PANEL, fg=TEXT, activebackground=PANEL,
                              activeforeground=TEXT, selectcolor=FIELD,
                              font=FONT_SMALL, highlightthickness=0, bd=0)

    def _build_right(self, card):
        self._label(card, "PREVIEW", font=FONT_UI_B).pack(fill="x", padx=16, pady=(14, 8))

        self.preview = tk.Label(card, bg=FIELD, fg=MUTED, text="choose a photo",
                                font=FONT_SMALL, width=30, height=13)
        self.preview.pack(fill="both", expand=True, padx=16)

        self.meta = tk.Label(card, text="", bg=PANEL, fg=TEXT, font=FONT_SMALL,
                             anchor="w", justify="left")
        self.meta.pack(fill="x", padx=16, pady=(10, 0))

        self.hint = tk.Label(card, text="", bg=PANEL, fg=MUTED, font=FONT_SMALL,
                             anchor="w", justify="left", wraplength=250)
        self.hint.pack(fill="x", padx=16, pady=(2, 14))

    # -- actions -------------------------------------------------------------
    def _update_out_hint(self):
        img = self.image_var.get().strip().strip('"')
        stem = Path(img).stem if img else "photo"
        suffix = STYLES[self.style_var.get()]["suffix"]
        self.out_hint.configure(text=f"writes  {stem}{suffix}.mp4")

    def _sync_style(self):
        style = self.style_var.get()
        line = style == "line"

        # each engine gets its own natural length; only move the value when the
        # field still holds the other engine's default
        target = str(STYLE_SECONDS[style])
        try:
            current = float(self.length_var.get())
        except Exception:
            current = None
        if self._last_style is None:
            self.length_var.set(target)
        elif current is not None and abs(current - STYLE_SECONDS[self._last_style]) < 1e-6:
            self.length_var.set(target)
        self._last_style = style

        self.face_spin.configure(state="normal" if line else "disabled")
        tone = MUTED if line else BORDER
        self.face_label.configure(fg=tone)
        self.face_note.configure(fg=tone)
        self.style_hint.configure(
            text=("Contours are plotted as pen strokes, then colour floods in from the face. "
                  "Best on a subject with a clean silhouette.") if line else
            ("Brightness becomes glyph density; edges become directional characters. "
             "Seamless ten second loop."))
        self._update_out_hint()

    def pick_image(self):
        p = filedialog.askopenfilename(
            title="Choose a photo",
            filetypes=[("Images", "*.jpg *.jpeg *.png *.webp *.avif *.bmp *.tif *.tiff"),
                       ("All files", "*.*")])
        if not p:
            return
        self.image_var.set(p)
        self._analyze(p)

    def pick_out(self):
        p = filedialog.askdirectory(title="Choose an output folder")
        if p:
            self.out_var.set(p)

    def _analyze(self, path):
        w = h = 0
        corners = 0.0
        try:
            im = Image.open(path).convert("RGB")
            w, h = im.size
            small = im.resize((40, 40))
            import numpy as np
            a = np.asarray(small, dtype=np.float32)
            border = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
            corners = float(border.mean() / 255.0)
            self._show_thumb(im)
        except Exception as e:
            self.log_line(f"could not read image: {e}")

        if w and h:
            ratio = w / h
            if abs(ratio - 9 / 16) < 0.03:
                shape = "9:16 — fills the frame"
            elif 0.6 <= ratio <= 0.82:
                shape = "portrait — fits with thin bars"
            elif ratio < 0.6:
                shape = "very tall — side bars"
            elif ratio <= 1.05:
                shape = "square — large top/bottom bars"
            else:
                shape = "wide — subject will be small"
            self.meta.configure(text=f"{w} × {h}   ·   {shape}")

            if corners > 0.30:
                self.bg_var.set("auto")
                self.hint.configure(
                    text=f"Light background detected ({int(corners*100)}% border brightness). "
                         f"Auto cut is selected; black key would leave it as glyphs.",
                    fg=MUTED)
            else:
                self.bg_var.set("key")
                self.hint.configure(
                    text="Dark background detected. Black key keeps it clean and is faster; "
                         "auto cut also works.",
                    fg=MUTED)

    def _show_thumb(self, im):
        if ImageTk is None:
            return
        im = im.copy()
        im.thumbnail((330, 330))
        self.photo = ImageTk.PhotoImage(im)
        self.preview.configure(image=self.photo, text="", width=im.width, height=im.height)

    # -- render --------------------------------------------------------------
    def start_render(self):
        if self.running:
            return
        img = self.image_var.get().strip().strip('"')
        outdir = self.out_var.get().strip().strip('"')

        if not img or not Path(img).is_file():
            messagebox.showerror("No photo", "Choose an input photo first.")
            return
        if not outdir:
            messagebox.showerror("No output folder", "Choose an output folder.")
            return
        try:
            secs = float(self.length_var.get())
            if not (3 <= secs <= 60):
                raise ValueError
        except Exception:
            messagebox.showerror("Bad length", "Length must be a number between 3 and 60 seconds.")
            return

        outdir = Path(outdir)
        try:
            outdir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            messagebox.showerror("Output folder", f"Cannot create folder:\n{e}")
            return

        style = STYLES[self.style_var.get()]
        out = outdir / (Path(img).stem + style["suffix"] + ".mp4")
        frames = int(secs * FPS)

        if self.style_var.get() == "line":
            try:
                face = float(self.face_var.get())
                if not (0.0 <= face <= 1.0):
                    raise ValueError
            except Exception:
                messagebox.showerror("Bad focus", "Reveal start must be between 0 and 1.")
                return
            cmd = [sys.executable, str(style["script"]), img,
                   "--bg", self.bg_var.get(),
                   "--focus", f"0.5,{face:.2f}",
                   "-o", str(out),
                   "--seconds", f"{secs:g}",
                   "--frames", str(frames)]
        else:
            cmd = [sys.executable, str(style["script"]), img,
                   "--bg", self.bg_var.get(),
                   "-o", str(out),
                   "--frames", str(frames)]

        self.output_path = out
        self.total = frames
        self.p = 0
        self._draw_progress(0, frames)
        self._clear_log()
        self.log_line("$ " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
        self.log_line("")

        self.running = True
        self.render_btn.configure(state="disabled", bg=BORDER, fg=MUTED)
        self.cancel_btn.configure(state="normal", fg=TEXT)
        self._status("Rendering…", MUTED)

        t = threading.Thread(target=self._worker, args=(cmd,), daemon=True)
        t.start()

    def _worker(self, cmd):
        try:
            self.proc = subprocess.Popen(
                cmd, cwd=str(BASE), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            for line in self.proc.stdout:
                self.q.put(("line", line.rstrip()))
            code = self.proc.wait()
            self.q.put(("done", code))
        except Exception as e:
            self.q.put(("line", f"error: {e}"))
            self.q.put(("done", -1))

    def cancel_render(self):
        if self.proc and self.running:
            self.log_line("cancelling…")
            try:
                self.proc.terminate()
            except Exception:
                pass

    # -- queue / log ---------------------------------------------------------
    def _poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                if msg[0] == "line":
                    self._handle_line(msg[1])
                elif msg[0] == "done":
                    self._finish(msg[1])
        except queue.Empty:
            pass
        self.after(90, self._poll)

    def _handle_line(self, line):
        if not line.strip():
            return
        m = re.search(r"frame\s+(\d+)/(\d+)", line)
        if m:
            self.p = int(m.group(1))
            self.total = int(m.group(2))
            self._draw_progress(self.p, self.total)
            self.status_var.set(f"Rendering… {int(100*self.p/max(1,self.total))}%")
            return
        self.log_line(line)

    def _finish(self, code):
        self.running = False
        self.proc = None
        self.render_btn.configure(state="normal", bg=ACCENT, fg=ACCENT_FG)
        self.cancel_btn.configure(state="disabled", fg=MUTED)
        if code == 0:
            self.p = self.total
            self._draw_progress(self.total, self.total)
            self._status("Done", OK)
            self.log_line("")
            self.log_line(f"✓ wrote {self.output_path}")
            if self.open_var.get():
                self._open_folder()
        else:
            self._status("Stopped", ERROR)
            self.log_line("")
            self.log_line(f"renderer exited with code {code}")

    def _open_folder(self):
        if not self.output_path:
            return
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(Path(self.output_path).parent))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(Path(self.output_path).parent)])
            else:
                subprocess.Popen(["xdg-open", str(Path(self.output_path).parent)])
        except Exception as e:
            self.log_line(f"could not open folder: {e}")

    def _status(self, text, color):
        self.status_var.set(text)
        self.status.configure(fg=color)

    def log_line(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    # -- progress bar --------------------------------------------------------
    def _draw_progress(self, value, total):
        self.p, self.total = value, max(1, total)
        self.progress.delete("all")
        w = max(1, self.progress.winfo_width())
        h = int(self.progress["height"])
        frac = min(1.0, value / self.total)
        self.progress.create_rectangle(0, 0, w, h, fill=FIELD, outline="")
        if frac > 0:
            self.progress.create_rectangle(0, 0, int(w * frac), h, fill=ACCENT, outline="")


if __name__ == "__main__":
    dpi_aware()
    App().mainloop()
