#!/usr/bin/env python3
"""
ASCII Reel Studio — PySide6 desktop front-end (Concept A: one-page studio).

Layout follows the job, left to right: photo -> style/length -> preview ->
look cards -> render.  Advanced controls (look sliders, depth, overlays)
are hidden until "Advanced" is on.  All rendering happens by shelling the
existing engines (ascii_reel.py / reveal_reel.py); every headless helper
lives in studio_gui_logic.py and is re-exported here for batch.py/tests.
"""

from __future__ import annotations

import hashlib
import io
import json
import queue
import os
import re
import signal
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QColor, QDesktopServices, QIcon, QKeySequence, QPainter, QPixmap, QShortcut,
)
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDialog,
    QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QGridLayout,
    QGroupBox, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QRadioButton,
    QScrollArea, QSlider, QSpinBox, QToolButton, QVBoxLayout, QWidget,
    QSizePolicy,
)
from studio_common import SAFE_BOTTOM, SAFE_TOP, StudioError, unique_output_path
import look
import preset_lab
import render_preset
import studio_settings
import studio_runtime
from studio_theme import STYLESHEET, apply_theme  # noqa: F401

# --- re-exported headless logic (batch.py + tests import these from here) ---
from studio_gui_logic import (  # noqa: E402,F401
    ACCENT, ACCENT_FG, ACCENT_HOVER, BASE, BG, BORDER, DEFAULT_FOCUS,
    DEFAULT_PRESET, ERROR, FIELD, FONT_MONO, FONT_SMALL, FONT_TITLE, FONT_UI,
    FONT_UI_B, IMAGE_SUFFIXES, LOG_MAX_LINES, LOG_MAX_PENDING, LOOK_GROUPS,
    process_tree_command,
    MUTED, OK, PANEL, POLL_BATCH, SCRIPT, REVEAL, STYLES, STYLE_MARGINS,
    STYLE_SECONDS, TEXT, analyze_source_image, build_render_command,
    classify_finish, describe_analysis, discover_presets, pair_looks,
    plan_batch_items, _analysis_key, _preset_value, parse_focus,
    renderer_popen_kwargs, resolve_path, run_renderer, terminate_process_tree,
    validate_output_directory, validate_render_args,
    cleanup_temporary_videos, output_artifact_paths,
)
from studio_common import resolve_frame_count  # noqa: E402,F401

#: Filter chips above the look gallery: (family key, label).
FAMILIES = (
    ("all", "All"), ("best", "★ Best"), ("devotional", "Devotional"),
    ("colour", "Colour"), ("mono", "Mono"), ("print", "Paper"),
    ("signal", "Screen"), ("motion", "Motion"), ("personal", "Mine"),
)
THUMB = QSize(108, 144)
GALLERY_COLUMNS = 3
MUSIC_FILTER = "Audio (*.mp3 *.m4a *.aac *.wav *.flac *.ogg *.opus *.wma);;All files (*)"
#: Batch queue rows: own look and own background, beside the path in UserRole.
OWN_LOOK, OWN_BG = Qt.UserRole + 1, Qt.UserRole + 2
BG_NAMES = {"auto": "Cut out", "key": "Keep photo"}
IMAGE_FILTER = "Images (*.jpg *.jpeg *.png *.webp *.avif *.bmp *.tif *.tiff)"


def _pixmap_from_pil(im, max_w=1080, max_h=1920):
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    pix = QPixmap()
    if not pix.loadFromData(buf.getvalue()):
        return None
    return pix.scaled(max_w, max_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def _look_title(name):
    """Card label for a preset file name."""
    return "Basic" if name == DEFAULT_PRESET else name.replace("-", " ").capitalize()


def _open_path(path):
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


class LookDialog(QDialog):
    """Edit glyph look values (same field groups as the old Tk dialog)."""

    def __init__(self, parent, values, on_apply, on_saved=None):
        super().__init__(parent)
        self.setWindowTitle("Glyph look")
        self.values = dict(values)
        self.on_apply = on_apply
        self.on_saved = on_saved
        self.defaults = look.default_values()
        self.vars = {}
        self._build()
        self.setMinimumWidth(520)

    def _build(self):
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body.setObjectName("scrollBody")
        layout = QVBoxLayout(body)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        self.resize(560, 640)
        specs = {spec.dest: spec for spec in look.LOOK_FIELDS}
        self.glow_check = QCheckBox("Enable glow")
        self.glow_check.setChecked(self.values.get("glow", "auto") != "off")
        for title, dests in LOOK_GROUPS:
            group = QGroupBox(title.title())
            form = QFormLayout(group)
            if title == "GLOW":
                form.addRow(self.glow_check)
            for dest in dests:
                if dest in specs:
                    form.addRow(self._field_label(specs[dest]),
                                self._make_field(specs[dest]))
            layout.addWidget(group)
        row = QHBoxLayout()
        for text, slot in (("Reset", self._reset), ("Cancel", self.reject),
                           ("Apply", self._apply)):
            btn = QPushButton(text)
            btn.clicked.connect(slot)
            if text == "Apply":
                btn.setObjectName("primary")
            row.addWidget(btn)
        outer.addLayout(row)

    @staticmethod
    def _field_label(spec):
        return QLabel(spec.flag.lstrip("-").replace("-", " ").title())

    def _make_field(self, spec):
        raw = str(self.values.get(spec.dest, self.defaults.get(spec.dest, "")))
        if spec.kind == "choice":
            combo = QComboBox()
            combo.addItems(list(spec.choices))
            if raw in spec.choices:
                combo.setCurrentText(raw)
            self.vars[spec.dest] = combo
            return combo
        if spec.kind == "color":
            wrap = QWidget()
            lay = QHBoxLayout(wrap)
            lay.setContentsMargins(0, 0, 0, 0)
            edit = QLineEdit(raw)
            pick = QPushButton("Pick")
            pick.clicked.connect(lambda: self._pick_color(edit))
            lay.addWidget(edit)
            lay.addWidget(pick)
            self.vars[spec.dest] = edit
            return wrap
        if spec.kind == "int":
            spin = QSpinBox()
            spin.setRange(int(spec.low or 0), int(spec.high or 9999))
            try:
                spin.setValue(int(float(raw or 0)))
            except ValueError:
                pass
            self.vars[spec.dest] = spin
            return spin
        if spec.kind == "float":
            spin = QDoubleSpinBox()
            spin.setRange(float(spec.low or 0.0), float(spec.high or 9999.0))
            spin.setSingleStep(0.05)
            try:
                spin.setValue(float(raw or 0))
            except ValueError:
                pass
            self.vars[spec.dest] = spin
            return spin
        edit = QLineEdit(raw)
        self.vars[spec.dest] = edit
        return edit

    def _pick_color(self, edit):
        current = QColor(edit.text().strip())
        color = QColorDialog.getColor(
            current if current.isValid() else QColor("#eaa23c"), self, "Pick colour")
        if color.isValid():
            edit.setText(color.name())

    def _collect(self):
        values = dict(self.values)
        for dest, widget in self.vars.items():
            if isinstance(widget, QComboBox):
                values[dest] = widget.currentText()
            elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                values[dest] = repr(widget.value())
            else:
                values[dest] = widget.text().strip()
        if not self.glow_check.isChecked():
            values["bloom"] = "0"
            values["aura"] = "off"
        return values

    def _reset(self):
        self.values = dict(self.defaults)
        for dest, widget in self.vars.items():
            raw = str(self.defaults.get(dest, ""))
            if isinstance(widget, QComboBox):
                idx = widget.findText(raw)
                if idx >= 0:
                    widget.setCurrentIndex(idx)
            elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                try:
                    widget.setValue(float(raw or 0))
                except ValueError:
                    pass
            elif isinstance(widget, QLineEdit):
                widget.setText(raw)

    def _apply(self):
        values = self._collect()
        try:
            look.look_from_values(values)
        except StudioError as exc:
            QMessageBox.warning(self, "Look", str(exc))
            return
        self.on_apply(values)
        self.accept()


class CutoutDialog(QDialog):
    """Show the cut-out of every queued photo, with a choice to keep the photo.

    The cut-outs are made in the renderers' own cache, so the batch reuses them.
    """

    COLUMNS = 5
    PICTURE = QSize(168, 224)

    def __init__(self, parent, photos, *, cache_dir):
        """``photos`` holds ``(path, background)`` with ``auto`` or ``key``."""
        super().__init__(parent)
        self.setWindowTitle("Check cut-outs")
        self.resize(980, 760)
        self._cards = []
        self._messages = queue.Queue()
        self._proc = None
        self._done = self._failed = 0
        import tempfile
        self._temp = tempfile.TemporaryDirectory(
            prefix="ascii_cutouts_", ignore_cleanup_errors=True)
        self._folder = Path(self._temp.name)

        layout = QVBoxLayout(self)
        hint = QLabel("Choose Keep photo wherever the cut-out lost a part you want. "
                      "That reel will then use the whole picture.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("scrollBody")
        grid = QGridLayout(body)
        grid.setSpacing(10)
        grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        for number, (path, background) in enumerate(photos):
            grid.addWidget(self._card(number, path, background),
                           number // self.COLUMNS, number % self.COLUMNS)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)
        row = QHBoxLayout()
        self.status = QLabel()
        self.status.setObjectName("muted")
        row.addWidget(self.status, 1)
        done = QPushButton("Use these choices")
        done.setObjectName("primary")
        done.clicked.connect(self.accept)
        row.addWidget(done)
        cancel = QPushButton("Cancel")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        layout.addLayout(row)
        self._show_status()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._timer.start(100)
        self._start([path for path, _ in photos], cache_dir)

    def _card(self, number, path, background):
        card = QWidget()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        picture = QLabel("Waiting…")
        picture.setObjectName("preview")
        picture.setAlignment(Qt.AlignCenter)
        picture.setWordWrap(True)
        picture.setFixedSize(self.PICTURE + QSize(2, 2))
        layout.addWidget(picture)
        name = QLabel()
        name.setText(name.fontMetrics().elidedText(
            Path(path).name, Qt.ElideMiddle, self.PICTURE.width()))
        name.setToolTip(str(path))
        layout.addWidget(name)
        group = QButtonGroup(card)
        row = QHBoxLayout()
        row.setSpacing(4)
        buttons = {}
        for key, text in BG_NAMES.items():
            btn = QPushButton(text)
            btn.setObjectName("chip")
            btn.setCheckable(True)
            btn.setAutoDefault(False)
            btn.setChecked(key == background)
            btn.clicked.connect(lambda _=False, n=number: self._draw(n))
            group.addButton(btn)
            row.addWidget(btn)
            buttons[key] = btn
        layout.addLayout(row)
        self._cards.append({"picture": picture, "buttons": buttons, "error": ""})
        return card

    def _start(self, photos, cache_dir):
        listing = self._folder / "photos.json"
        listing.write_text(json.dumps([str(resolve_path(p)) for p in photos]),
                           encoding="utf-8")
        cmd = [*studio_runtime.renderer_command("cutouts", script=BASE / "cutouts.py"),
               str(listing), "--cache", str(cache_dir), "--out", str(self._folder)]
        kwargs = renderer_popen_kwargs(cwd=BASE)
        if sys.platform == "win32":
            kwargs["creationflags"] |= subprocess.BELOW_NORMAL_PRIORITY_CLASS
        try:
            proc = self._proc = subprocess.Popen(cmd, **kwargs)
        except OSError as exc:
            self.status.setText(f"Could not start: {exc}")
            return

        def read():
            last = ""
            with proc.stdout:
                for line in proc.stdout:
                    last = line.strip() or last
                    self._messages.put(line.strip())
            if proc.wait() and self._done + self._failed < len(photos):
                self._messages.put(f"stopped {last}")

        threading.Thread(target=read, daemon=True).start()

    def background(self, number):
        return "key" if self._cards[number]["buttons"]["key"].isChecked() else "auto"

    def _draw(self, number):
        card = self._cards[number]
        keep = self.background(number) == "key"
        pix = QPixmap(str(self._folder / f"{number}_{'photo' if keep else 'cut'}.png"))
        if pix.isNull():
            card["picture"].setPixmap(QPixmap())
            card["picture"].setText(card["error"] or "Cutting out…")
        else:
            card["picture"].setPixmap(pix.scaled(
                self.PICTURE, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def _show_status(self):
        total = len(self._cards)
        finished = self._done + self._failed
        text = f"{finished} of {total} ready" if finished < total else "All ready"
        if self._failed:
            text += f" · {self._failed} could not be cut out"
        self.status.setText(text)

    def _poll(self):
        try:
            while True:
                kind, _, rest = self._messages.get_nowait().partition(" ")
                if kind == "stopped":
                    self.status.setText(f"Stopped early: {rest}")
                    continue
                if kind not in ("photo", "cut", "failed"):
                    continue  # model chatter
                number, _, detail = rest.partition(" ")
                card = self._cards[int(number)]
                if kind == "cut":
                    self._done += 1
                elif kind == "failed":
                    self._failed += 1
                    card["error"] = detail
                self._draw(int(number))
                self._show_status()
        except queue.Empty:
            pass

    def done(self, result):
        # Every way of closing ends here.
        self._timer.stop()
        if self._proc is not None and self._proc.poll() is None:
            self._proc.kill()
            self._proc.wait()
        self._temp.cleanup()
        super().done(result)


class BatchDialog(QDialog):
    """Queue editor + sequential runner (manifest written by batch.run_batch)."""

    def __init__(self, parent, *, images, outdir, style, seconds, bg, preset,
                 fx_values=None, look_values=None, reveal=0.0, focus=DEFAULT_FOCUS,
                 runner=None, overlay=None, overwrite=False, look_icon=None):
        super().__init__(parent)
        self.setWindowTitle("Batch queue")
        self.resize(1020, 820)
        self._outdir = outdir
        self._style = style
        self._seconds = seconds
        self._bg = bg
        self._focus = focus
        self._fx = fx_values
        self._look = look_values or {}
        self._reveal = reveal
        self._overlay = dict(overlay or {})
        self._overwrite = bool(overwrite)
        self._runner = runner
        self._cancel = threading.Event()
        self._queue = queue.Queue()
        self._running = False
        self._close_after_finish = False
        # Plain int: written by the slider, read by the worker thread.
        self._cpu_limit = studio_settings.load_settings()["batch_cpu"]

        # look_icon(name) returns a thumbnail, or None while it is being drawn.
        self._look_icon = look_icon
        self._looks = []  # chosen look names, in the order they were clicked
        self._items = self._records = None  # the last run, kept for a retry

        layout = QVBoxLayout(self)
        columns = QHBoxLayout()
        photos = QGroupBox("1 · Photos")
        photos_layout = QVBoxLayout(photos)
        row = QHBoxLayout()
        for text, slot in (("Add photos…", self._add_files),
                           ("Add folder…", self._add_folder),
                           ("Remove", self._remove), ("↑", lambda: self._move(-1)),
                           ("↓", lambda: self._move(1))):
            btn = QPushButton(text)
            btn.clicked.connect(slot)
            btn.setAutoDefault(False)
            if len(text) == 1:
                btn.setFixedWidth(36)
            row.addWidget(btn)
        photos_layout.addLayout(row)
        self.list_widget = QListWidget()
        self.list_widget.setDragDropMode(QListWidget.InternalMove)
        self.list_widget.setSelectionMode(QListWidget.ExtendedSelection)
        self.list_widget.setTextElideMode(Qt.ElideMiddle)
        self.list_widget.itemSelectionChanged.connect(self._show_own_choices)
        photos_layout.addWidget(self.list_widget)
        columns.addWidget(photos, 3)
        looks_box = self._build_looks(preset or DEFAULT_PRESET)
        photos_layout.addLayout(self._build_own_choices())
        columns.addWidget(looks_box, 2)
        layout.addLayout(columns, 3)
        self.mix_label = QLabel()
        self.mix_label.setObjectName("muted")
        self.mix_label.setWordWrap(True)
        layout.addWidget(self.mix_label)
        # A drag inserts the row before filling it, so redraw once it settles.
        self._pair_timer = QTimer(self)
        self._pair_timer.setSingleShot(True)
        self._pair_timer.timeout.connect(self._show_pairs)
        model = self.list_widget.model()
        for signal_ in (model.rowsInserted, model.rowsRemoved, model.rowsMoved):
            signal_.connect(lambda *_args: self._pair_timer.start(0))
        form = QFormLayout()
        form.addRow("Output folder", QLabel(outdir or "(choose in main window)"))
        names = [key.replace("_", " ") for key, value in self._overlay.items()
                 if value and key != "music_start"]
        form.addRow("Text && extras", QLabel(", ".join(names) or "none"))
        form.addRow("Existing files",
                    QLabel("overwrite" if self._overwrite else "keep (number new files)"))
        self.cpu_slider = QSlider(Qt.Horizontal)
        self.cpu_slider.setRange(1, 20)  # steps of 5%
        self.cpu_slider.setPageStep(2)
        self.cpu_slider.setValue(round(self._cpu_limit / 5))
        self.cpu_label = QLabel()
        self.cpu_label.setMinimumWidth(170)
        self.cpu_slider.valueChanged.connect(self._set_cpu_limit)
        cpu_row = QHBoxLayout()
        cpu_row.addWidget(self.cpu_slider, 1)
        cpu_row.addWidget(self.cpu_label)
        form.addRow("CPU limit", cpu_row)
        if sys.platform != "win32":
            self.cpu_slider.setEnabled(False)
            self.cpu_label.setText("Windows only")
        else:
            self._show_cpu_limit()
        layout.addLayout(form)
        self.status = QLabel("Add photos, choose looks, then Start.")
        layout.addWidget(self.status)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(LOG_MAX_LINES)
        layout.addWidget(self.log, 1)
        row = QHBoxLayout()
        self.start_btn = QPushButton("Start batch")
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self._start)
        self.retry_btn = QPushButton()
        self.retry_btn.setToolTip("Render only the reels that failed or were cancelled")
        self.retry_btn.clicked.connect(self._retry)
        self.retry_btn.setVisible(False)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._cancel_batch)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.reject)
        row.addWidget(self.start_btn)
        row.addWidget(self.retry_btn)
        row.addWidget(self.cancel_btn)
        row.addWidget(close_btn)
        layout.addLayout(row)
        for path in images or []:
            self._append(path)
        self._show_pairs()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._timer.start(100)

    # -- looks --------------------------------------------------------------
    def _build_looks(self, preset):
        box = QGroupBox("2 · Looks")
        layout = QVBoxLayout(box)
        catalog = preset_lab.preset_catalog(
            "reveal" if self._style == "line" else "glyph")
        names = [item["name"] for item in catalog] + [DEFAULT_PRESET]
        best = [item["name"] for item in catalog if "best" in item["tags"]]
        row = QHBoxLayout()
        for text, chosen in (("★ Best", best), ("All", names), ("Clear", [])):
            btn = QPushButton(text)
            btn.setAutoDefault(False)
            btn.clicked.connect(lambda _=False, c=chosen: self._choose_looks(c))
            btn.setVisible(text != "★ Best" or bool(best))
            row.addWidget(btn)
        self.mix_btn = QPushButton("Mixes ▾")
        self.mix_btn.setToolTip("Save these looks under a name, or load a saved set")
        self.mix_btn.setAutoDefault(False)
        self.mix_btn.clicked.connect(lambda: self._mix_menu().exec(
            self.mix_btn.mapToGlobal(self.mix_btn.rect().bottomLeft())))
        row.addWidget(self.mix_btn)
        layout.addLayout(row)
        row = QHBoxLayout()
        row.setSpacing(4)
        self._deal_group = QButtonGroup(self)
        self.turn_btn = App._toggle("In turn", self._deal_group,
                                    "Photo 1 gets look 1, photo 2 gets look 2, and so on")
        self.every_btn = App._toggle("Every look on every photo", self._deal_group,
                                     "Makes one reel for each photo and look")
        self.turn_btn.setChecked(True)
        self.every_btn.toggled.connect(lambda _checked: self._show_pairs())
        for btn, stretch in ((self.turn_btn, 1), (self.every_btn, 2)):
            btn.setObjectName("chip")
            btn.setAutoDefault(False)
            row.addWidget(btn, stretch)
        layout.addLayout(row)
        self.look_list = QListWidget()
        # One click adds a look and a second click takes it out again.
        self.look_list.setSelectionMode(QListWidget.MultiSelection)
        self.look_list.setIconSize(QSize(36, 48))
        self._look_items = {}
        for name in names:
            item = QListWidgetItem(_look_title(name))
            item.setData(Qt.UserRole, name)
            self.look_list.addItem(item)
            self._look_items[name] = item
        self._icons_pending = set(names) if self._look_icon else set()
        self._load_look_icons()
        layout.addWidget(self.look_list)
        self._choose_looks([preset if preset in self._look_items else DEFAULT_PRESET])
        self.look_list.itemSelectionChanged.connect(self._looks_changed)
        return box

    def _load_look_icons(self):
        for name in list(self._icons_pending):
            icon = self._look_icon(name)
            if icon is not None:
                self._look_items[name].setIcon(icon)
                self._icons_pending.discard(name)

    def _choose_looks(self, names):
        self.look_list.blockSignals(True)
        for name, item in self._look_items.items():
            item.setSelected(name in names)
        self.look_list.blockSignals(False)
        self._looks = list(names)
        self._number_looks()

    def _looks_changed(self):
        selected = [name for name, item in self._look_items.items()
                    if item.isSelected()]
        self._looks = [name for name in self._looks if name in selected] + [
            name for name in selected if name not in self._looks]
        self._number_looks()

    def _number_looks(self):
        for name, item in self._look_items.items():
            title = _look_title(name)
            item.setText(f"{self._looks.index(name) + 1} · {title}"
                         if name in self._looks else title)
        self.look_list.viewport().update()
        if hasattr(self, "_pair_timer"):
            self._show_pairs()

    # -- saved mixes --------------------------------------------------------
    def _mix_menu(self):
        menu = QMenu(self)
        mixes = studio_settings.saved_mixes()
        for name, looks in mixes.items():
            menu.addAction(name, lambda n=looks: self._load_mix(n))
        if mixes:
            menu.addSeparator()
        save = menu.addAction("Save these looks as…", self._save_mix)
        save.setEnabled(bool(self._looks))
        if mixes:
            delete = menu.addMenu("Delete")
            for name in mixes:
                delete.addAction(name, lambda n=name: self._store_mix(n, []))
        return menu

    def _load_mix(self, looks):
        known = [name for name in looks if name in self._look_items]
        self._choose_looks(known)
        if len(known) < len(looks):
            self.status.setText(
                f"{len(looks) - len(known)} look(s) in this mix are not available here.")

    def _save_mix(self):
        name, ok = QInputDialog.getText(self, "Save mix", "Name for this set of looks:")
        name = name.strip()
        if not ok or not name:
            return
        if name in studio_settings.saved_mixes() and QMessageBox.question(
                self, "Save mix", f"Replace the saved mix “{name}”?") != QMessageBox.Yes:
            return
        self._store_mix(name, self._looks)

    def _store_mix(self, name, looks):
        try:
            studio_settings.save_mix(name, looks)
        except StudioError as exc:
            QMessageBox.warning(self, "Saved mixes", str(exc))
            return
        self.status.setText(f"{'Saved' if looks else 'Deleted'} mix “{name}”.")

    # -- choices for single photos ------------------------------------------
    def _build_own_choices(self):
        row = QHBoxLayout()
        row.addWidget(QLabel("Selected"))
        self.own_look = QComboBox()
        self.own_look.setToolTip("Look for the selected photos only")
        self.own_look.addItem("Look: from the mix", None)
        for name in self._look_items:
            self.own_look.addItem(f"Look: {_look_title(name)}", name)
        self.own_bg = QComboBox()
        self.own_bg.setToolTip("Background for the selected photos only")
        self.own_bg.addItem(f"{BG_NAMES[self._bg]} (default)", None)
        for key, text in BG_NAMES.items():
            self.own_bg.addItem(text, key)
        for combo, role in ((self.own_look, OWN_LOOK), (self.own_bg, OWN_BG)):
            combo.setEnabled(False)
            combo.setMinimumContentsLength(8)
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.activated.connect(
                lambda _index, c=combo, r=role: self._set_own(r, c.currentData()))
            row.addWidget(combo, 1)
        check = QPushButton("Check cut-outs…")
        check.setToolTip("See every cut-out before rendering")
        check.setAutoDefault(False)
        check.clicked.connect(self._check_cutouts)
        row.addWidget(check)
        self.check_btn = check
        return row

    def _show_own_choices(self):
        selected = self.list_widget.selectedItems()
        for combo, role in ((self.own_look, OWN_LOOK), (self.own_bg, OWN_BG)):
            combo.setEnabled(bool(selected))
            values = {item.data(role) for item in selected}
            # Blank when the selected photos differ.
            combo.setCurrentIndex(combo.findData(values.pop()) if len(values) == 1
                                  else -1 if values else 0)

    def _set_own(self, role, value):
        for item in self.list_widget.selectedItems():
            item.setData(role, value)
        self._show_pairs()

    def _check_cutouts(self):
        items = [self.list_widget.item(i) for i in range(self.list_widget.count())]
        if not items:
            QMessageBox.information(self, "Check cut-outs", "Add at least one photo.")
            return
        try:
            outdir = validate_output_directory(self._outdir)
        except StudioError as exc:
            QMessageBox.warning(self, "Output folder", str(exc))
            return
        dialog = CutoutDialog(
            self, [(item.data(Qt.UserRole), item.data(OWN_BG) or self._bg)
                   for item in items], cache_dir=outdir / "cut_cache")
        if dialog.exec() == QDialog.Accepted:
            for number, item in enumerate(items):
                chosen = dialog.background(number)
                item.setData(OWN_BG, None if chosen == self._bg else chosen)
            self._show_own_choices()
            self._show_pairs()

    # -- pairing ------------------------------------------------------------
    def _photos(self):
        rows = [self.list_widget.item(i) for i in range(self.list_widget.count())]
        return [(row.data(Qt.UserRole), row.data(OWN_LOOK), row.data(OWN_BG))
                for row in rows]

    def _show_pairs(self):
        """Write what each photo will get beside its name."""
        photos, looks = self._photos(), self._looks
        every = self.every_btn.isChecked()
        for index, (path, own_look, own_bg) in enumerate(photos):
            text = Path(path).name
            if own_look is not None:
                text += f"   →   {_look_title(own_look)} (own look)"
            elif every and len(looks) > 1:
                text += f"   →   {len(looks)} looks"
            elif looks:
                text += f"   →   {_look_title(looks[0 if every else index % len(looks)])}"
            if own_bg is not None:
                text += f"   ·   {BG_NAMES[own_bg]}"
            self.list_widget.item(index).setText(text)
        reels = len(pair_looks(photos, looks, every=every))
        self.start_btn.setText(f"Start batch · {reels} reel{'s' if reels != 1 else ''}"
                               if reels else "Start batch")
        if not looks:
            text = "Choose at least one look."
        elif len(looks) == 1:
            text = "Every photo gets the same look. Click more looks to mix them."
        elif every:
            text = f"Every photo is rendered once in each of the {len(looks)} looks."
        else:
            text = f"{len(looks)} looks are given to the photos in turn, top to bottom."
            unused = len(looks) - len(photos)
            if photos and unused > 0:
                text += (f" Only {len(photos)} will be used: add {unused} more "
                         f"photo{'s' if unused > 1 else ''} to use them all.")
        if len(looks) > 1 and look.look_cli_args(self._look):
            text += " Your Advanced look changes apply only to Basic."
        self.mix_label.setText(text)

    def _set_cpu_limit(self, step):
        self._cpu_limit = step * 5
        self._show_cpu_limit()

    def _show_cpu_limit(self):
        if self._cpu_limit >= 100:
            self.cpu_label.setText("100% · no limit")
            return
        cores = (os.cpu_count() or 1) * self._cpu_limit / 100
        self.cpu_label.setText(f"{self._cpu_limit}% · about {cores:.1f} cores")

    def done(self, result):
        # Every way of closing ends here; save once rather than on each tick.
        try:
            studio_settings.remember_batch_cpu(self._cpu_limit)
        except StudioError:
            pass  # a preference that cannot be saved must not block closing
        super().done(result)

    # -- queue editing ------------------------------------------------------
    def _append(self, path):
        text = str(path)
        if text and text not in self._paths():
            item = QListWidgetItem(Path(text).name)
            item.setData(Qt.UserRole, text)
            item.setToolTip(text)
            self.list_widget.addItem(item)

    def _paths(self):
        return [self.list_widget.item(i).data(Qt.UserRole)
                for i in range(self.list_widget.count())]

    def _add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add photos", "", IMAGE_FILTER)
        for path in paths:
            self._append(path)

    def _add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Add folder of photos")
        if folder:
            for path in sorted(Path(folder).iterdir()):
                if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES:
                    self._append(str(path))

    def _remove(self):
        for item in self.list_widget.selectedItems():
            self.list_widget.takeItem(self.list_widget.row(item))

    def _move(self, step):
        row = self.list_widget.currentRow()
        new = row + step
        if 0 <= row < self.list_widget.count() and 0 <= new < self.list_widget.count():
            item = self.list_widget.takeItem(row)
            self.list_widget.insertItem(new, item)
            self.list_widget.setCurrentRow(new)

    # -- running ------------------------------------------------------------
    def _start(self):
        if self._running:
            return
        photos = self._photos()
        if not photos:
            QMessageBox.information(self, "Batch queue", "Add at least one photo.")
            return
        pairs = pair_looks(photos, self._looks, every=self.every_btn.isChecked())
        # A photo without any look would silently be left out.
        if not self._looks and any(own is None for _, own, _ in photos):
            QMessageBox.information(self, "Batch queue", "Choose at least one look.")
            return

        def plan():
            from studio_gui_logic import plan_batch_items
            return plan_batch_items(
                [path for path, _, _ in pairs], self._outdir,
                style=self._style, seconds=self._seconds,
                bg=self._bg, focus=self._focus, look_values=self._look,
                fx_values=self._fx, reveal=self._reveal,
                looks=[name for _, name, _ in pairs],
                backgrounds=[background for _, _, background in pairs],
                overlay=self._overlay, overwrite=self._overwrite)

        self._run(plan)

    def _retry(self):
        if not self._running and self._items and self._records:
            self._run(lambda: self._items, previous=self._records)

    def _run(self, plan, previous=None):
        def work():
            try:
                items = plan()
                self._items, self._records = items, None
                self._queue.put(("planned", len(items)))
                total = len(items)

                def on_start(index, item):
                    self._queue.put((
                        "start", index, total,
                        f"{Path(item.image).name} · {_look_title(item.look)}"))

                def on_finish(index, record):
                    self._queue.put(("finish", index, record))

                records = (self._runner or self._default_runner())(
                    items, manifest_dir=self._outdir, cancel_event=self._cancel,
                    on_start=on_start, on_finish=on_finish,
                    cpu_limit=lambda: self._cpu_limit,
                    **({"previous": previous} if previous else {}))
                self._queue.put(("done", records))
            except Exception as exc:  # GUI boundary
                self._queue.put(("error", str(exc)))

        self._running = True
        self._cancel.clear()
        self.start_btn.setEnabled(False)
        self.check_btn.setEnabled(False)
        self.retry_btn.setVisible(False)
        self.cancel_btn.setEnabled(True)
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _default_runner():
        import batch as batch_module
        return batch_module.run_batch

    def _cancel_batch(self):
        self._cancel.set()
        self.status.setText("Cancelling…")

    def reject(self):
        """Close / Esc / title-bar X: cancel first, close once the worker ends."""
        if not self._running:
            super().reject()
            return
        if QMessageBox.question(
                self, "Batch in progress",
                "Cancel the batch and close this window?") == QMessageBox.Yes:
            self._close_after_finish = True
            self._cancel_batch()

    def _finished(self):
        self._running = False
        self.start_btn.setEnabled(True)
        self.check_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)

    def _poll(self):
        try:
            while True:
                msg = self._queue.get_nowait()
                kind = msg[0]
                if kind == "planned":
                    self.status.setText(f"Rendering {msg[1]} item(s)…")
                elif kind == "start":
                    self.status.setText(f"Rendering {msg[1] + 1} of {msg[2]}: {msg[3]}")
                elif kind == "finish":
                    record = msg[2]
                    name = record["image"]
                    if record.get("look"):
                        name += f" · {_look_title(record['look'])}"
                    self.log.appendPlainText(
                        f"[{record['index'] + 1}] {name} -> {record['status']}")
                    import batch as batch_module
                    for line in record.get("log_tail", ()):
                        if line.startswith(batch_module.CPU_CAP_WARNING_PREFIX) or (
                                record["status"] == "failed"
                                and line.startswith("error:")):
                            self.log.appendPlainText(f"    {line}")
                elif kind == "done":
                    self._finished()
                    self._records = msg[1]
                    left = sum(1 for r in msg[1] if r["status"] != "ok")
                    self.retry_btn.setText(f"Retry {left} unfinished")
                    self.retry_btn.setVisible(left > 0)
                    ok = sum(1 for r in msg[1] if r["status"] == "ok")
                    self.status.setText(f"Done: {ok}/{len(msg[1])} ok · manifest in {self._outdir}")
                elif kind == "error":
                    self._finished()
                    self.status.setText("Failed: see the log")
                    self.log.appendPlainText(msg[1])
        except queue.Empty:
            pass
        if self._icons_pending:
            self._load_look_icons()
        if self._close_after_finish and not self._running:
            self._close_after_finish = False
            super().reject()


class App(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ASCII Reel Studio")
        self.setAcceptDrops(True)
        self.resize(1440, 900)
        self.setMinimumSize(1140, 680)

        self.q = queue.Queue()
        self._still_q = queue.Queue()
        self._log_pending = []
        self._analysis = None
        self.proc = None
        self._proc_lock = threading.Lock()
        self.cancel_event = None
        self.worker_thread = None
        self.running = False
        self._job_kind = "render"
        self._close_after_finish = False
        self.output_path = None
        self.photo_pixmap = None
        self.still_pixmap = None
        self.p, self.total = 0, 1

        self.settings = studio_settings.load_settings()
        self._recent = list(self.settings.get("recent") or [])
        remembered_out = self.settings.get("out") or str(
            studio_runtime.default_output_dir(BASE)
        )
        self.look_values = look.default_values()
        self._look_current = "default"
        self._last_style = None
        self._preview_mode = "photo"
        self._preview_busy = False
        self._preview_stale = False
        self._preview_proc = None
        self._closed = False
        import tempfile
        self._preview_dir = Path(tempfile.mkdtemp(prefix="ascii_preview_"))
        self._catalog = []
        self._catalog_style = None
        self._family = "all"
        self._selected_preset = self._glyph_look = self.settings["preset"]
        self._card_buttons = []
        self._thumbs = {}
        self._thumb_dir = None
        self._gallery_proc = None
        self._gallery_job = 0
        self._gallery_q = queue.Queue()
        self._gallery_timer = QTimer(self)
        self._gallery_timer.setSingleShot(True)
        self._gallery_timer.setInterval(250)
        self._gallery_timer.timeout.connect(self._start_gallery)

        self._build(str(remembered_out))
        self._sync_style()
        self._update_out_hint()
        self._update_look_summary()
        for keys, slot in (("Ctrl+O", self.pick_image), ("Ctrl+Return", self.start_render),
                           ("Esc", self.cancel_render)):
            QShortcut(QKeySequence(keys), self, activated=slot)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._timer.start(90)

    # -- construction ---------------------------------------------------------
    def _build(self, remembered_out):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)

        # top bar
        top = QHBoxLayout()
        title = QLabel("ASCII Reel Studio")
        title.setObjectName("title")
        top.addWidget(title)
        self.top_summary = QLabel()
        self.top_summary.setObjectName("muted")
        top.addWidget(self.top_summary)
        top.addStretch(1)
        self.advanced_check = QCheckBox("Advanced")
        self.advanced_check.toggled.connect(
            lambda checked: self.advanced_panel.setVisible(bool(checked)))
        top.addWidget(self.advanced_check)
        batch_btn = QPushButton("▤ Batch queue")
        batch_btn.clicked.connect(self.open_batch)
        top.addWidget(batch_btn)
        root.addLayout(top)

        body = QHBoxLayout()
        body.setSpacing(12)
        root.addLayout(body, 1)
        body.addWidget(self._build_left(remembered_out), 0)
        body.addWidget(self._build_center(), 1)
        body.addWidget(self._build_right(), 0)
        root.addWidget(self._build_bottom())

    def _group(self, title):
        box = QGroupBox(title)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(6)
        return box, lay

    def _build_left(self, remembered_out):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        panel = QWidget()
        panel.setObjectName("scrollBody")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 6, 0)
        lay.setSpacing(4)

        box, bl = self._group("1 · Photo")
        self.image_edit = QLineEdit()
        self.image_edit.setPlaceholderText("Photo path…")
        self.image_edit.editingFinished.connect(self._on_image_typed)
        bl.addWidget(self.image_edit)
        row = QHBoxLayout()
        browse = QPushButton("Choose photo…")
        browse.setToolTip("Ctrl+O, or drop a photo anywhere in the window")
        browse.clicked.connect(self.pick_image)
        self.recent_btn = QPushButton("Recent")
        self.recent_btn.clicked.connect(self._show_recent_menu)
        row.addWidget(browse, 1)
        row.addWidget(self.recent_btn)
        bl.addLayout(row)
        self.meta_label = QLabel()
        self.meta_label.setObjectName("muted")
        self.meta_label.setWordWrap(True)
        bl.addWidget(self.meta_label)
        self.hint_label = QLabel()
        self.hint_label.setWordWrap(True)
        self.hint_label.setObjectName("muted")
        bl.addWidget(self.hint_label)
        lay.addWidget(box)

        box, bl = self._group("2 · Style && length")
        bl.addWidget(QLabel("Background"))
        self.bg_group = QButtonGroup(self)
        self.bg_auto = self._toggle("✂ Cut out", self.bg_group,
                                    "Remove the background and keep the subject")
        self.bg_key = self._toggle("Keep photo", self.bg_group,
                                   "Use the whole photo. Best for photos already on "
                                   "black, or when the cut-out loses parts.")
        self.bg_auto.setChecked(True)
        self.bg_auto.toggled.connect(self._on_background_changed)
        bl.addLayout(self._row(self.bg_auto, self.bg_key))
        bl.addWidget(QLabel("Style"))
        self.style_group = QButtonGroup(self)
        self.style_glyph = self._toggle("Glyph loop", self.style_group, "Seamless loop")
        self.style_line = self._toggle("Line reveal", self.style_group, "One-shot drawing")
        self.style_glyph.setChecked(True)
        self.style_glyph.toggled.connect(lambda c: c and self._sync_style())
        self.style_line.toggled.connect(lambda c: c and self._sync_style())
        bl.addLayout(self._row(self.style_glyph, self.style_line))
        self.style_hint = QLabel()
        self.style_hint.setWordWrap(True)
        self.style_hint.setObjectName("muted")
        bl.addWidget(self.style_hint)
        self.face_row = QWidget()
        fr = QHBoxLayout(self.face_row)
        fr.setContentsMargins(0, 0, 0, 0)
        fr.addWidget(QLabel("Line origin (face height)"), 1)
        self.face_spin = QDoubleSpinBox()
        self.face_spin.setRange(0.05, 0.95)
        self.face_spin.setSingleStep(0.01)
        self.face_spin.setValue(0.36)
        fr.addWidget(self.face_spin)
        bl.addWidget(self.face_row)
        bl.addWidget(QLabel("Length"))
        len_row = QHBoxLayout()
        len_row.setSpacing(4)
        self._len_group = QButtonGroup(self)
        self._len_chips = {}
        for secs in (6, 7, 10, 12):
            chip = QPushButton(f"{secs}s")
            chip.setObjectName("chip")
            chip.setCheckable(True)
            chip.clicked.connect(lambda _=False, s=secs: self._set_length(s))
            self._len_group.addButton(chip)
            self._len_chips[secs] = chip
            len_row.addWidget(chip)
        self.length_spin = QSpinBox()
        self.length_spin.setRange(4, 30)
        self.length_spin.setValue(10)
        self.length_spin.setSuffix(" s")
        self.length_spin.setFixedWidth(72)
        self.length_spin.valueChanged.connect(self._sync_len_chips)
        len_row.addWidget(self.length_spin)
        self._sync_len_chips(self.length_spin.value())
        bl.addLayout(len_row)
        lay.addWidget(box)

        box, bl = self._group("Output")
        row = QHBoxLayout()
        self.out_edit = QLineEdit(remembered_out)
        self.out_edit.textChanged.connect(self._update_out_hint)
        out_btn = QPushButton("Browse")
        out_btn.clicked.connect(self.pick_out)
        row.addWidget(self.out_edit, 1)
        row.addWidget(out_btn)
        bl.addLayout(row)
        self.overwrite_check = QCheckBox("Overwrite existing")
        self.overwrite_check.toggled.connect(self._update_out_hint)
        bl.addWidget(self.overwrite_check)
        self.open_check = QCheckBox("Open folder when finished")
        self.open_check.setChecked(True)
        bl.addWidget(self.open_check)
        self.post_check = QCheckBox("Also save images for a post")
        self.post_check.setToolTip(
            "Writes a 9:16 cover for stories and two 4:5 images for a feed post")
        bl.addWidget(self.post_check)
        lay.addWidget(box)

        box, bl = self._group("Music (optional)")
        row = QHBoxLayout()
        self.music_edit = QLineEdit()
        self.music_edit.setPlaceholderText("No music")
        self.music_edit.setClearButtonEnabled(True)
        music_btn = QPushButton("Choose…")
        music_btn.clicked.connect(self.pick_music)
        row.addWidget(self.music_edit, 1)
        row.addWidget(music_btn)
        bl.addLayout(row)
        self.music_start_spin = self._dbl(0.0, 3600.0, 0.0, 1.0)
        self.music_start_spin.setDecimals(1)
        self.music_start_spin.setSuffix(" s")
        self.music_start_spin.setEnabled(False)
        self.music_edit.textChanged.connect(
            lambda text: self.music_start_spin.setEnabled(bool(text.strip())))
        bl.addWidget(self._labeled("Start the song at", self.music_start_spin))
        hint = QLabel("Fades out at the end. Use music you have the right to post.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        bl.addWidget(hint)
        lay.addWidget(box)

        self.advanced_panel = QWidget()
        al = QVBoxLayout(self.advanced_panel)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(4)
        box, bl = self._group("Look (glyph)")
        row = QHBoxLayout()
        self.look_combo = QComboBox()
        self.look_combo.addItems(self._look_names())
        self.look_combo.currentTextChanged.connect(self._select_look)
        edit_btn = QPushButton("Edit…")
        edit_btn.clicked.connect(self.edit_look)
        row.addWidget(self.look_combo, 1)
        row.addWidget(edit_btn)
        bl.addLayout(row)
        self.look_summary = QLabel()
        self.look_summary.setWordWrap(True)
        self.look_summary.setObjectName("muted")
        bl.addWidget(self.look_summary)
        al.addWidget(box)

        box, bl = self._group("Glyph FX")
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(["braille", "ramp"])
        bl.addWidget(self._labeled("Characters", self.mode_combo))
        self.depth_check = QCheckBox("Depth (3D focus / defocus blur)")
        self.depth_check.toggled.connect(self._sync_depth)
        bl.addWidget(self.depth_check)
        self.depth_strength = self._dbl(0.0, 1.0, 0.25, 0.05)
        self.depth_focus = self._dbl(0.0, 1.0, 0.4, 0.05)
        self.depth_defocus = self._dbl(0.0, 1.0, 0.0, 0.05)
        bl.addWidget(self._labeled("Depth strength", self.depth_strength))
        bl.addWidget(self._labeled("Focus point (0 left · 1 right)", self.depth_focus))
        bl.addWidget(self._labeled("Defocus (0 = sharp)", self.depth_defocus))
        self.depth_preprocess = QComboBox()
        self.depth_preprocess.addItems(["auto", "imagenet-rgb", "imagenet-bgr", "none"])
        bl.addWidget(self._labeled("Model preprocessing", self.depth_preprocess))
        default_depth = BASE / "models" / "depth_anything_v2_small.onnx"
        row = QHBoxLayout()
        self.depth_model_edit = QLineEdit(
            str(default_depth) if default_depth.is_file() else "")
        self.depth_model_edit.setPlaceholderText("Depth ONNX model path…")
        model_btn = QPushButton("Model…")
        model_btn.clicked.connect(self.choose_depth_model)
        row.addWidget(self.depth_model_edit, 1)
        row.addWidget(model_btn)
        bl.addLayout(row)
        self.fx_summary = QLabel()
        self.fx_summary.setObjectName("muted")
        bl.addWidget(self.fx_summary)
        al.addWidget(box)

        box, bl = self._group("Text on the reel (optional)")
        self.title_edit = QLineEdit()
        self.mantra_edit = QLineEdit()
        self.end_edit = QLineEdit()
        self.hud_edit = QLineEdit()
        self.caption_edit = QLineEdit()
        for label, edit in (("Title", self.title_edit), ("Mantra", self.mantra_edit),
                            ("End card", self.end_edit), ("HUD", self.hud_edit),
                            ("Caption (.txt beside video)", self.caption_edit)):
            bl.addWidget(self._labeled(label, edit))
        self.guides_check = QCheckBox("Instagram safe-area guides")
        bl.addWidget(self.guides_check)
        self.reveal_spin = self._dbl(0.0, 10.0, 0.0, 0.5)
        bl.addWidget(self._labeled("Reveal intro seconds (0 = off)", self.reveal_spin))
        al.addWidget(box)
        lay.addWidget(self.advanced_panel)
        self.advanced_panel.setVisible(False)
        lay.addStretch(1)
        scroll.setWidget(panel)
        scroll.setFixedWidth(330)
        return scroll

    @staticmethod
    def _toggle(text, group, tip):
        btn = QPushButton(text)
        btn.setCheckable(True)
        btn.setToolTip(tip)
        group.addButton(btn)
        return btn

    @staticmethod
    def _row(*widgets):
        row = QHBoxLayout()
        row.setSpacing(4)
        for widget in widgets:
            row.addWidget(widget, 1)
        return row

    @staticmethod
    def _dbl(lo, hi, val, step):
        spin = QDoubleSpinBox()
        spin.setRange(lo, hi)
        spin.setSingleStep(step)
        spin.setValue(val)
        return spin

    @staticmethod
    def _labeled(label, widget):
        wrap = QWidget()
        lay = QVBoxLayout(wrap)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        cap = QLabel(label)
        cap.setObjectName("muted")
        lay.addWidget(cap)
        lay.addWidget(widget)
        return wrap

    def _build_center(self):
        box, lay = self._group("Preview")
        row = QHBoxLayout()
        self._preview_group = QButtonGroup(self)
        self._preview_buttons = {}
        for mode, text in (("photo", "Photo"), ("still", "Styled still")):
            btn = QPushButton(text)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _=False, m=mode: self._set_preview_mode(m))
            self._preview_group.addButton(btn)
            self._preview_buttons[mode] = btn
            row.addWidget(btn)
            if mode == "photo":
                btn.setChecked(True)
        row.addStretch(1)
        self.zones_check = QCheckBox("Instagram zones")
        self.zones_check.setToolTip(
            "Shade where Instagram draws its own buttons and caption.\n"
            "Preview only; never part of the reel.")
        self.zones_check.toggled.connect(lambda _checked: self._show_preview())
        row.addWidget(self.zones_check)
        lay.addLayout(row)
        self.preview_label = QLabel()
        self.preview_label.setAlignment(Qt.AlignCenter)
        self.preview_label.setObjectName("preview")
        # Ignored: otherwise the pixmap becomes the label's minimum size and the
        # window can grow but never shrink.
        self.preview_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.preview_label.setMinimumSize(260, 320)
        self.preview_label.setCursor(Qt.PointingHandCursor)
        self.preview_label.mousePressEvent = lambda e: (
            self.pick_image() if self.photo_pixmap is None else None)
        self.preview_label.setText(self.EMPTY_PREVIEW)
        lay.addWidget(self.preview_label, 1)
        self.preview_state = QLabel(
            "Pick a look on the right; the still preview updates here.")
        self.preview_state.setWordWrap(True)
        self.preview_state.setObjectName("muted")
        lay.addWidget(self.preview_state)
        return box

    def _build_right(self):
        box, lay = self._group("3 · Pick a look")
        self.preset_search = QLineEdit()
        self.preset_search.setPlaceholderText("Search looks… (try “gold”)")
        self.preset_search.textChanged.connect(self._refresh_preset_cards)
        lay.addWidget(self.preset_search)
        chips = QGridLayout()
        chips.setSpacing(4)
        self._family_group = QButtonGroup(self)
        for i, (fam, label) in enumerate(FAMILIES):
            btn = QPushButton(label)
            btn.setProperty("family", fam)
            btn.setObjectName("chip")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _=False, f=fam: self._set_family(f))
            self._family_group.addButton(btn)
            chips.addWidget(btn, i // 5, i % 5)
            if fam == "all":
                btn.setChecked(True)
        lay.addLayout(chips)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        cards = QWidget()
        cards.setObjectName("scrollBody")
        self._cards_grid = QGridLayout(cards)
        self._cards_grid.setContentsMargins(0, 0, 4, 0)
        self._cards_grid.setSpacing(6)
        self._cards_grid.setAlignment(Qt.AlignTop)
        scroll.setWidget(cards)
        lay.addWidget(scroll, 1)

        self.preset_info = QLabel()
        self.preset_info.setWordWrap(True)
        self.preset_info.setObjectName("muted")
        lay.addWidget(self.preset_info)
        row = QGridLayout()
        for i, (text, slot) in enumerate((("Refresh preview", self.preview_still),
                           ("Render 6 s test", self.audition),
                           ("Save as my look…", self.save_current_preset),
                           ("Import…", self.import_preset))):
            btn = QPushButton(text)
            btn.setMinimumWidth(0)
            btn.clicked.connect(slot)
            row.addWidget(btn, i // 2, i % 2)
        lay.addLayout(row)
        box.setFixedWidth(404)
        return box

    def _build_bottom(self):
        wrap = QWidget()
        lay = QVBoxLayout(wrap)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        row = QHBoxLayout()
        self.out_hint = QLabel()
        self.out_hint.setObjectName("muted")
        self.out_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.addWidget(self.out_hint, 1)
        self.status_label = QLabel("Ready")
        row.addWidget(self.status_label)
        lay.addLayout(row)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        lay.addWidget(self.progress)
        row = QHBoxLayout()
        self.still_btn = QPushButton("Save still PNG")
        self.still_btn.clicked.connect(self.save_still)
        row.addWidget(self.still_btn)
        self.proof_btn = QPushButton("6-frame proof")
        self.proof_btn.clicked.connect(lambda: self.proof_render(full=False))
        row.addWidget(self.proof_btn)
        row.addStretch(1)
        self.cancel_btn = QPushButton("■ Cancel")
        self.cancel_btn.setToolTip("Esc")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel_render)
        row.addWidget(self.cancel_btn)
        self.render_btn = QPushButton("▶  Render reel")
        self.render_btn.setObjectName("primary")
        self.render_btn.setToolTip("Ctrl+Enter")
        self.render_btn.clicked.connect(self.start_render)
        row.addWidget(self.render_btn)
        self.log_toggle = QPushButton("Details ▸")
        self.log_toggle.setCheckable(True)
        self.log_toggle.toggled.connect(
            lambda checked: self.log_widget.setVisible(bool(checked)))
        row.addWidget(self.log_toggle)
        lay.addLayout(row)
        self.done_bar = QWidget()
        drow = QHBoxLayout(self.done_bar)
        drow.setContentsMargins(0, 0, 0, 0)
        self.done_label = QLabel()
        drow.addWidget(self.done_label)
        for text, slot in (("Open video", self._open_output_file),
                           ("Open folder", self._open_folder),
                           ("Copy caption", self._copy_caption)):
            btn = QPushButton(text)
            btn.clicked.connect(slot)
            drow.addWidget(btn)
        lay.addWidget(self.done_bar)
        self.done_bar.setVisible(False)
        self.log_widget = QPlainTextEdit()
        self.log_widget.setReadOnly(True)
        self.log_widget.setMaximumBlockCount(LOG_MAX_LINES)
        self.log_widget.setMinimumHeight(110)
        self.log_widget.setVisible(False)
        lay.addWidget(self.log_widget)
        return wrap

    EMPTY_PREVIEW = "Drop a photo anywhere in this window\nor click here to choose one"

    # -- small accessors --------------------------------------------------------
    def _style(self):
        return "line" if self.style_line.isChecked() else "glyph"

    def _bg(self):
        return "key" if self.bg_key.isChecked() else "auto"

    def _set_bg(self, value):
        (self.bg_key if value == "key" else self.bg_auto).setChecked(True)

    def _image_path(self):
        return self.image_edit.text().strip().strip('"')

    def _outdir(self):
        return self.out_edit.text().strip().strip('"')

    def _preset(self):
        return None if self._selected_preset == DEFAULT_PRESET else self._selected_preset

    def _overlay(self):
        return {
            "title": self.title_edit.text().strip(),
            "mantra": self.mantra_edit.text().strip(),
            "end_card": self.end_edit.text().strip(),
            "hud": self.hud_edit.text().strip(),
            "caption": self.caption_edit.text().strip(),
            "guides": self.guides_check.isChecked(),
        }

    def _extras(self):
        """Settings for a finished reel; previews and proofs leave them out."""
        return {
            "music": self.music_edit.text().strip().strip('"'),
            "music_start": self.music_start_spin.value(),
            "post_images": self.post_check.isChecked(),
        }

    def pick_music(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose music", "", MUSIC_FILTER)
        if path:
            self.music_edit.setText(path)

    def _set_length(self, secs):
        self.length_spin.setValue(int(secs))

    def _sync_len_chips(self, value):
        # An exclusive group refuses to uncheck its last button, which would
        # leave a chip lit for a length that is no longer selected.
        self._len_group.setExclusive(False)
        for secs, chip in self._len_chips.items():
            chip.setChecked(secs == value)
        self._len_group.setExclusive(True)

    def _set_preview_mode(self, mode):
        self._preview_mode = mode
        for name, btn in getattr(self, "_preview_buttons", {}).items():
            btn.setChecked(name == mode)
        self._show_preview()

    # -- photo ------------------------------------------------------------------
    def pick_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a photo", "", IMAGE_FILTER)
        if path:
            self._load_photo(path)

    def _on_image_typed(self):
        path = self._image_path()
        if path and Path(path).is_file():
            self._load_photo(path)

    def _load_photo(self, path):
        self.image_edit.setText(str(path))
        self._remember_image(str(path))
        self._remember_out(self._outdir())
        self.still_pixmap = None
        self._set_preview_mode("photo")
        if self._ensure_analysis(str(path)):
            # Suggest a background only when a photo is loaded; rendering must
            # not undo a choice the user made afterwards.
            self._set_bg(self._analysis["bg"])
            self._schedule_gallery()
            self.preview_still()
        self._update_out_hint()

    def set_photo(self, path):
        """Public hook used by drag-drop and tests."""
        self._load_photo(path)

    def _show_recent_menu(self):
        if not self._recent:
            self.log_line("No recent images yet.")
            return
        menu = self._recent_menu()
        menu.popup(self.recent_btn.mapToGlobal(
            self.recent_btn.rect().bottomLeft()))

    def _recent_menu(self):
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        for path in self._recent:
            menu.addAction(Path(path).name or path,
                           lambda p=path: self._load_photo(p))
        return menu

    def pick_out(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose output folder")
        if folder:
            self.out_edit.setText(folder)
            self._remember_out(folder)

    def _remember_image(self, path):
        try:
            studio_settings.remember_image(str(path))
            self._recent = studio_settings.recent_images()
        except StudioError as exc:
            self.log_line(f"Could not save recent images: {exc}")

    def _remember_out(self, path):
        if str(path).strip():
            try:
                studio_settings.remember_out(str(path).strip())
            except StudioError as exc:
                self.log_line(f"Could not save output folder: {exc}")

    # -- analysis -----------------------------------------------------------------
    def _clear_analysis(self):
        self._analysis = None
        self.photo_pixmap = None
        self.still_pixmap = None
        self.preview_label.setPixmap(QPixmap())
        self.preview_label.setText(self.EMPTY_PREVIEW)
        self.meta_label.setText("")
        self.hint_label.setText("")

    def _apply_analysis(self, record):
        self.photo_pixmap = _pixmap_from_pil(record["image"].copy())
        self.meta_label.setText(record["meta"])
        self.hint_label.setText(record["hint"])
        self._show_preview()

    def _show_preview(self):
        still = self._preview_mode == "still"
        pix = self.still_pixmap if still else self.photo_pixmap
        if pix is None:
            self.preview_label.setPixmap(QPixmap())
            self.preview_label.setText(
                self.EMPTY_PREVIEW if not still or self.photo_pixmap is None
                else "Preparing your preview…" if self._preview_busy
                else "No styled still yet. Pick a look on the right.")
            return
        self.preview_label.setText("")
        size = self.preview_label.contentsRect().size()
        shown = pix.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        if still and self.zones_check.isChecked():
            self._shade_zones(shown)
        self.preview_label.setPixmap(shown)

    @staticmethod
    def _shade_zones(pix):
        """Shade the bands Instagram covers with its own interface."""
        w, h = pix.width(), pix.height()
        top, bottom, rail = round(h * SAFE_TOP), round(h * SAFE_BOTTOM), round(w * 0.86)
        painter = QPainter(pix)
        shade = QColor(255, 60, 60, 70)
        painter.fillRect(QRect(0, 0, w, top), shade)
        painter.fillRect(QRect(0, bottom, w, h - bottom), shade)
        painter.fillRect(QRect(rail, h // 2, w - rail, bottom - h // 2), shade)
        painter.end()

    def _analyze(self, path):
        self._clear_analysis()
        try:
            im, w, h, corners = analyze_source_image(path)
        except Exception as exc:
            self.log_line(f"Could not read image: {exc}")
            self._status("Analysis failed", ERROR)
            return False
        record = describe_analysis(w, h, corners)
        record["image"] = im
        try:
            record["key"] = _analysis_key(path)
        except (OSError, RuntimeError):
            record["key"] = None
        self._analysis = record
        self._apply_analysis(record)
        return True

    def _ensure_analysis(self, path):
        try:
            key = _analysis_key(path)
        except (OSError, RuntimeError) as exc:
            self._clear_analysis()
            self.log_line(f"Could not read image: {exc}")
            self._status("Analysis failed", ERROR)
            return False
        record = self._analysis
        if key is not None and record is not None and record.get("key") == key:
            self._apply_analysis(record)
            return True
        return self._analyze(path)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # The layout has not resized the preview yet; rescale on the next tick.
        QTimer.singleShot(0, self._show_preview)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        images = [p for p in urls if Path(p).suffix.lower() in IMAGE_SUFFIXES]
        if images:
            self._load_photo(images[0])
            event.acceptProposedAction()

    # -- style / fx sync ---------------------------------------------------------
    def _sync_style(self):
        style = self._style()
        line = style == "line"
        target = STYLE_SECONDS[style]
        if self._last_style is None or \
                self.length_spin.value() == STYLE_SECONDS[self._last_style]:
            self.length_spin.setValue(target)
        if self._last_style == "line" and not line:
            # Line reveal has its own presets; come back to the look in use.
            self._selected_preset = self._glyph_look
        self._last_style = style
        self.face_row.setVisible(line)
        self.style_hint.setText(
            "Contours are plotted as pen strokes, then colour floods in from "
            "the face. One-shot arc; it does not loop seamlessly."
            if line else
            "Brightness becomes glyph density. Seamless loop of the chosen "
            "duration; add a Reveal intro in Advanced for a drawn opening.")
        self._sync_depth()
        self._refresh_preset_cards()
        self._update_out_hint()
        self._update_fx_summary()
        self._on_background_changed()

    def _sync_depth(self, *_args):
        line = self._style() == "line"
        enabled = not line and self.depth_check.isChecked()
        for widget in (self.depth_strength, self.depth_focus, self.depth_defocus,
                       self.depth_model_edit, self.depth_preprocess):
            widget.setEnabled(enabled)
        self.mode_combo.setEnabled(not line)
        self.depth_check.setEnabled(not line)
        self._update_fx_summary()

    def _update_fx_summary(self):
        if self._style() == "line":
            self.fx_summary.setText("Line reveal uses its own palette.")
            return
        text = self.mode_combo.currentText()
        if self.depth_check.isChecked():
            model = Path(self.depth_model_edit.text()).name or "no model"
            text += f" · depth on · {model}"
            if self.depth_defocus.value() > 0:
                text += f" · defocus {self.depth_defocus.value():g}"
        else:
            text += " · depth off"
        self.fx_summary.setText(text)

    def choose_depth_model(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose a depth ONNX model", "", "ONNX model (*.onnx);;All files (*)")
        if path:
            self.depth_model_edit.setText(path)
            self._sync_depth()

    def _fx_values(self):
        values = {
            "mode": self.mode_combo.currentText().strip(),
            "depth": "on" if self.depth_check.isChecked() else "off",
            "depth_strength": repr(self.depth_strength.value()),
            "depth_focus": repr(self.depth_focus.value()),
            "depth_defocus": repr(self.depth_defocus.value()),
            "depth_model": self.depth_model_edit.text().strip().strip('"'),
            "depth_preprocess": self.depth_preprocess.currentText(),
        }
        if values["depth"] == "on":
            if not values["depth_model"]:
                raise StudioError(
                    "Choose a local Depth Anything/MiDaS ONNX model for depth.")
            model = resolve_path(values["depth_model"])
            if not model.is_file():
                raise StudioError(f"Depth model not found: {model}")
            values["depth_model"] = str(model)
        look.look_from_values(values)
        return values

    # -- look ---------------------------------------------------------------------
    def _look_names(self):
        names = list(look.PRESETS)
        names.extend(n for n in look.saved_looks() if n not in names)
        names.append("custom")
        return names

    def _select_look(self, name):
        if not name:
            return
        if name == "custom":
            self.look_values["look"] = ""
        else:
            try:
                resolved = look.look_from_values({"look": name})
            except StudioError as exc:
                QMessageBox.warning(self, "Look", str(exc))
                self.look_combo.setCurrentText(self._look_current)
                return
            self.look_values = look.values_from_look(resolved)
            self.look_values["look"] = "" if name == "default" else name
        self._look_current = name
        self._update_look_summary()

    def _apply_look_values(self, values):
        self.look_values = dict(values)
        try:
            resolved = look.look_from_values(values)
        except StudioError:
            resolved = None
        name = "default" if resolved == look.DEFAULT_LOOK else "custom"
        self._look_current = name
        idx = self.look_combo.findText(name)
        if idx < 0:
            self.look_combo.addItem(name)
            idx = self.look_combo.count() - 1
        self.look_combo.setCurrentIndex(idx)
        self._update_look_summary()
        self.log_line("Look updated.")

    def _update_look_summary(self):
        try:
            self.look_summary.setText(look.describe(self.look_values))
        except StudioError as exc:
            self.look_summary.setText(str(exc))

    def edit_look(self):
        try:
            values = self._effective_look_values()
        except StudioError as exc:
            QMessageBox.warning(self, "Look", str(exc))
            return
        LookDialog(self, values, self._apply_edited_look).exec()

    def _apply_edited_look(self, values):
        # The dialog holds the whole look.  Leaving the preset selected as well
        # would undo any value that was set back to its engine default.
        self._apply_look_values(values)
        if self._preset() is not None:
            source = _look_title(self._selected_preset)
            self._select_preset(DEFAULT_PRESET, f"Custom look, based on {source}")
        elif self.photo_pixmap is not None:
            self.preview_still()

    # -- preset cards ---------------------------------------------------------------
    def _set_family(self, family):
        self._family = family
        for btn in self._family_group.buttons():
            btn.setChecked(btn.property("family") == family)
        self._refresh_preset_cards()

    def refresh_preset_menu(self):
        """Reload preset files after import/save (name kept for old callers)."""
        self._catalog_style = None
        self._refresh_preset_cards()

    def _refresh_preset_cards(self):
        if not hasattr(self, "_cards_grid"):
            return
        while self._cards_grid.count():
            item = self._cards_grid.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        style = "reveal" if self._style() == "line" else "glyph"
        if self._catalog_style != style:
            # Reading every preset file on each search keystroke is wasteful.
            self._catalog = preset_lab.preset_catalog(style)
            self._catalog_style = style
        if self._selected_preset != DEFAULT_PRESET and self._selected_preset not in {
                it["name"] for it in self._catalog}:
            self._selected_preset = DEFAULT_PRESET
            self.preset_info.setText("")
        for it in self._catalog:
            if it["name"] == self._selected_preset:
                self.preset_info.setText(it["intent"] or it["description"])
        query = self.preset_search.text().strip().lower()
        items = [it for it in self._catalog
                 if (self._family in ("all", it["family"])
                     or (self._family == "best" and "best" in it["tags"]))
                 and (not query or query in it["name"].lower()
                      or query in " ".join(it["tags"]).lower()
                      or query in (it["intent"] or it["description"]).lower())]
        cards = [(it["name"], it["family"], it["intent"] or it["description"])
                 for it in items]
        if self._family in ("all", "personal") and not query:
            cards.append((DEFAULT_PRESET, "personal",
                          "No look: plain engine defaults plus your Advanced settings"))
        for i, (name, family, desc) in enumerate(cards):
            card = QToolButton()
            card.setObjectName("card")
            card.setCheckable(True)
            card.setChecked(name == self._selected_preset)
            if style == "glyph":
                card.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
                card.setIconSize(THUMB)
                card.setIcon(self._thumb_icon(name))
            card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            card.setText(_look_title(name))
            card.setToolTip(desc or name)
            card.clicked.connect(lambda _=False, n=name, d=desc, f=family:
                                 self._select_preset(n, d, f))
            self._cards_grid.addWidget(card, i // GALLERY_COLUMNS, i % GALLERY_COLUMNS)
            card._preset_name = name
        self._card_buttons = [self._cards_grid.itemAt(i).widget()
                              for i in range(self._cards_grid.count())]
        self._update_out_hint()

    # -- look thumbnails --------------------------------------------------------
    def _thumb_icon(self, name):
        if name not in self._thumbs:
            pix = QPixmap()
            if self._thumb_dir is not None:
                pix.load(str(self._thumb_dir / f"{name}.png"))
            if pix.isNull():
                pix = QPixmap(THUMB)
                pix.fill(QColor("#0b0b0f"))
                return QIcon(pix)  # not cached: the real one is on its way
            # Crop to the upper part, where the face is.
            height = round(pix.width() * THUMB.height() / THUMB.width())
            pix = pix.copy(0, round((pix.height() - height) * 0.35), pix.width(), height)
            self._thumbs[name] = QIcon(pix.scaled(
                THUMB * 2, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        return self._thumbs[name]

    def _ready_thumb(self, name):
        """The look's thumbnail, or None while it is still being drawn."""
        if name in self._thumbs or (self._thumb_dir / f"{name}.png").is_file():
            return self._thumb_icon(name)
        return None

    def _on_background_changed(self, *_args):
        if self.photo_pixmap is not None:
            self._schedule_gallery()
            self.preview_still()

    def _schedule_gallery(self):
        """Restart the thumbnails shortly; several changes in a row cost one run."""
        self._gallery_timer.start()

    def _stop_gallery(self):
        self._gallery_job += 1  # late messages from the old worker are ignored
        proc, self._gallery_proc = self._gallery_proc, None
        if proc is not None and proc.poll() is None:
            proc.kill()  # a single process without children

    def _start_gallery(self):
        """Render every look on the current photo in one background process."""
        self._stop_gallery()
        if self._preview_busy:
            # The preview comes first, and leaves its cutout for this to reuse.
            self._gallery_timer.start()
            return
        source = self._image_path()
        if self._style() == "line" or not source or not Path(source).is_file():
            return
        try:
            key = repr((_analysis_key(source), self._bg()))
        except (OSError, RuntimeError):
            return
        folder = self._preview_dir / "thumbs" / hashlib.sha1(key.encode()).hexdigest()[:16]
        if folder != self._thumb_dir:
            self._thumb_dir = folder
            self._thumbs = {}
            for card in self._card_buttons:
                card.setIcon(self._thumb_icon(card._preset_name))
        names = [item["name"] for item in self._catalog] + [DEFAULT_PRESET]
        names.sort(key=lambda name: name != self._selected_preset)
        names = [name for name in names if not (folder / f"{name}.png").is_file()]
        if not names:
            return
        cmd = [*studio_runtime.renderer_command("gallery", script=BASE / "gallery.py"),
               str(resolve_path(source)), "--bg", self._bg(), "--out", str(folder),
               "--cache", str(self._preview_dir), "--presets", ",".join(names)]
        kwargs = renderer_popen_kwargs(cwd=BASE)
        if sys.platform == "win32":
            # Never compete with the preview, a render, or the desktop.
            kwargs["creationflags"] |= subprocess.BELOW_NORMAL_PRIORITY_CLASS
        try:
            proc = subprocess.Popen(cmd, **kwargs)
        except OSError as exc:
            self.log_line(f"Could not start look thumbnails: {exc}")
            return
        self._gallery_proc = proc
        job = self._gallery_job

        def read():
            with proc.stdout:
                for line in proc.stdout:
                    self._gallery_q.put((job, line.strip()))
            proc.wait()

        threading.Thread(target=read, daemon=True).start()

    def _poll_gallery(self):
        try:
            while True:
                job, line = self._gallery_q.get_nowait()
                if job != self._gallery_job:
                    continue
                kind, _, name = line.partition(" ")
                if kind == "thumb":
                    for card in self._card_buttons:
                        if card._preset_name == name:
                            card.setIcon(self._thumb_icon(name))
                elif kind in ("failed", "error:"):
                    self.log_line(f"Look thumbnail: {line}")
        except queue.Empty:
            pass

    def _show_thumb_as_still(self):
        """Show the small render at once while the full-size still is made."""
        path = self._thumb_dir / f"{self._selected_preset}.png" if self._thumb_dir else None
        pix = QPixmap(str(path)) if path is not None and path.is_file() else QPixmap()
        if self._style() == "glyph" and not pix.isNull():
            self.still_pixmap = pix
            self._set_preview_mode("still")

    def _select_preset(self, name, desc="", family="personal"):
        self._selected_preset = name
        if self._style() == "glyph":
            self._glyph_look = name
            try:
                studio_settings.remember_preset(name)
            except StudioError as exc:
                self.log_line(f"Could not save the chosen look: {exc}")
        for btn in getattr(self, "_card_buttons", []):
            btn.setChecked(getattr(btn, "_preset_name", "") == name)
        self.preset_info.setText(desc or family)
        self._update_out_hint()
        if self._image_path() and Path(self._image_path()).is_file():
            self._show_thumb_as_still()
            self.preview_still()

    def _effective_look_values(self):
        """The full look on screen: the selected preset plus Advanced changes."""
        if self._preset() is None:
            return dict(self.look_values)
        defaults, _ = render_preset.load_render_preset(self._preset(), style="glyph")
        base = {key: value for key, value in defaults.items()
                if key in ("glow", "look") or key in render_preset._LOOK_KEYS}
        values = look.values_from_look(look.look_from_values(base))
        plain = look.values_from_look(look.DEFAULT_LOOK)
        own = look.values_from_look(look.look_from_values(self.look_values))
        values.update({key: value for key, value in own.items() if value != plain[key]})
        return values

    def _require_photo(self):
        path = self._image_path()
        if not path or not Path(path).is_file():
            QMessageBox.information(self, "No photo",
                                    "Choose a photo first — drop it on the window.")
            return None
        return path

    def _still_command(self, source, target):
        """Still-frame command using the same settings as a full render."""
        style = self._style()
        cmd = [
            *studio_runtime.renderer_command(style, script=STYLES[style]["script"]),
            str(source), "--bg", self._bg(), "--still", "3", "-o", str(target),
        ]
        if style == "line":
            cmd += ["--focus", f"0.5,{self.face_spin.value():g}"]
        else:
            cmd += look.look_cli_args(self.look_values)
            cmd += look.look_cli_args(self._fx_values())
        if self._preset():
            cmd += ["--preset", self._preset()]
        return cmd

    def _run_still(self, cmd, target, kind):
        def work():
            try:
                proc = subprocess.Popen(
                    cmd, **{**renderer_popen_kwargs(cwd=BASE), "bufsize": -1})
                if kind == "preview":
                    self._preview_proc = proc
                    if self._closed:
                        proc.kill()
                output, _ = proc.communicate()
                if proc.returncode != 0 or not Path(target).is_file():
                    detail = " ".join((output or "").split())[-600:]
                    raise StudioError(detail or "the renderer produced no image")
                self._still_q.put((kind, str(target)))
            except Exception as exc:  # GUI boundary
                self._still_q.put(("error" if kind == "saved" else "preview_error",
                                   str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def preview_still(self):
        source = self._require_photo()
        if source is None:
            return
        if self._preview_busy:
            # Coalesce rapid clicks: render once more with the latest settings.
            self._preview_stale = True
            return
        target = self._preview_dir / "preview.png"
        try:
            cmd = self._still_command(source, target) + ["--overwrite"]
        except (StudioError, ValueError, OSError) as exc:
            self.preview_state.setText(f"Still failed: {exc}")
            return
        self._preview_busy = True
        self._set_preview_mode("still")
        self.preview_state.setText(f"Rendering {_look_title(self._selected_preset)}…")
        self._run_still(cmd, target, "preview")

    def save_still(self):
        source = self._require_photo()
        if source is None or self.running:
            return
        try:
            outdir = validate_output_directory(resolve_path(self._outdir()))
            outdir.mkdir(parents=True, exist_ok=True)
        except (StudioError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "Output folder", str(exc))
            return
        label = f"_{self._preset()}" if self._preset() else STYLES[self._style()]["suffix"]
        target = unique_output_path(
            outdir / f"{Path(source).stem}{label}_still.png",
            scheme="timestamp", caption=False)
        try:
            cmd = self._still_command(source, target)
        except (StudioError, ValueError, OSError) as exc:
            QMessageBox.warning(self, "Glyph FX", str(exc))
            return
        self.preview_state.setText("Saving still…")
        self._run_still(cmd, target, "saved")

    def audition(self):
        preset = self._preset()
        if preset is None:
            QMessageBox.information(self, "Audition", "Pick a look card first.")
            return
        if self._require_photo() is None:
            return
        self.style_glyph.setChecked(True)
        self._selected_preset = preset
        self.length_spin.setValue(6)
        self.start_render()

    def save_current_preset(self):
        if self._style() != "glyph":
            QMessageBox.information(
                self, "Save preset",
                "Switch to Glyph loop before saving a v2 preset.")
            return
        try:
            values = self._effective_look_values()
            plain = look.values_from_look(look.DEFAULT_LOOK)
            values.update({key: value for key, value in self._fx_values().items()
                           if value != plain[key]})
            # Presets are portable, so they may not name local files.
            values.update(depth_model="", audio="")
            render = {"seconds": float(self.length_spin.value()), "seed": 1234,
                      "margin": 0.06, "safe_area": True, "bg": self._bg(),
                      "crf": 18, "reveal": float(self.reveal_spin.value()),
                      "focus": [0.5, float(self.face_spin.value() or 0.36)]}
        except (StudioError, ValueError) as exc:
            QMessageBox.warning(self, "Save preset", str(exc))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save current as preset", str(render_preset.PRESET_DIR),
            "Preset JSON (*.json)")
        if not path:
            return
        try:
            payload = preset_lab.build_preset_v2(
                Path(path).stem, look_values=values, render=render,
                family="personal", tags=["personal", "gui"],
                intent="saved from the GUI")
            saved = preset_lab.save_preset_v2(path, payload)
        except (StudioError, OSError, ValueError) as exc:
            QMessageBox.warning(self, "Save preset", str(exc))
            return
        self.refresh_preset_menu()
        self._schedule_gallery()
        self.log_line(f"Saved preset {saved.name}")

    def import_preset(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Import preset", str(Path.home()), "Preset JSON (*.json)")
        if not path:
            return
        try:
            dest = preset_lab.import_preset(path)
        except (StudioError, OSError, ValueError) as exc:
            QMessageBox.warning(self, "Import preset", str(exc))
            return
        self.refresh_preset_menu()
        self._schedule_gallery()
        self.log_line(f"Imported {dest.name}")

    # -- output hint ------------------------------------------------------------------
    def _update_out_hint(self, *_args):
        if not hasattr(self, "out_hint"):
            return
        img = self._image_path()
        stem = Path(img).stem if img else "photo"
        suffix = STYLES[self._style()]["suffix"]
        name = f"{stem}{suffix}.mp4"
        outdir = self._outdir()
        preset = self._selected_preset
        summary = f"{preset} → {name}"
        self.top_summary.setText(summary)
        self.out_hint.setToolTip("")
        if not outdir:
            self.out_hint.setText(f"Writes {name}")
            return
        try:
            base = (resolve_path(outdir) / name).resolve()
            target = unique_output_path(
                base, overwrite=bool(self.overwrite_check.isChecked()),
                scheme="timestamp", caption=bool(self.caption_edit.text().strip()))
        except (StudioError, OSError, RuntimeError, ValueError):
            self.out_hint.setText(f"Writes {name}")
            return
        self.out_hint.setText(f"Writes  {target.name}   in   {target.parent}")
        self.out_hint.setToolTip(str(target))

    # -- batch --------------------------------------------------------------------------
    def open_batch(self):
        try:
            fx = self._fx_values() if self._style() != "line" else None
        except (StudioError, ValueError, OSError) as exc:
            QMessageBox.warning(self, "Glyph FX", str(exc))
            return
        import batch as batch_module
        focus = DEFAULT_FOCUS if self._style() != "line" \
            else f"0.5,{self.face_spin.value():g}"
        BatchDialog(
            self, images=[self._image_path()] if Path(self._image_path()).is_file() else [],
            outdir=self._outdir(),
            style=self._style(), seconds=float(self.length_spin.value()),
            bg=self._bg(), preset=self._selected_preset, fx_values=fx,
            look_values=self.look_values, reveal=float(self.reveal_spin.value()),
            focus=focus, runner=batch_module.run_batch,
            overlay={**self._overlay(), **self._extras()},
            overwrite=self.overwrite_check.isChecked(),
            look_icon=self._ready_thumb if self._thumb_dir is not None
            and self._style() == "glyph" else None).exec()

    # -- render ---------------------------------------------------------------------------
    def _validated_inputs(self):
        """Return (img, outdir, secs) or raise StudioError with a user message."""
        img_text = self._image_path()
        if not img_text:
            raise StudioError("Choose a photo first.")
        img = resolve_path(img_text)
        if not img.is_file():
            raise StudioError("Choose a photo first.")
        if not self._outdir():
            raise StudioError("Choose an output folder.")
        outdir = validate_output_directory(resolve_path(self._outdir()))
        return img, outdir, float(self.length_spin.value())

    def start_render(self):
        self.proof_render(full=True)

    def proof_render(self, full=True):
        if self.running:
            return
        try:
            img, outdir, secs = self._validated_inputs()
        except (StudioError, OSError, RuntimeError, ValueError) as exc:
            QMessageBox.warning(self, "Check settings", str(exc))
            return
        style_key = self._style()
        try:
            fx = self._fx_values() if style_key != "line" else None
        except (StudioError, ValueError, OSError) as exc:
            QMessageBox.warning(self, "Glyph FX", str(exc))
            return
        overwrite = bool(self.overwrite_check.isChecked())
        overlay = {**self._overlay(), **(self._extras() if full else {})}
        suffix = STYLES[style_key]["suffix"] if full else "_proof"
        # proof always gets a fresh timestamped name and never overwrites
        try:
            base = (outdir / (img.stem + suffix + ".mp4")).resolve()
            out = unique_output_path(
                base, overwrite=overwrite and full, scheme="timestamp",
                caption=bool(overlay["caption"]) and full)
            focus = f"0.5,{self.face_spin.value():g}" if style_key == "line" \
                else DEFAULT_FOCUS
            frames = resolve_frame_count(secs, 0)["frames"]
            build_render_command(
                img, out, style=style_key, seconds=secs, bg=self._bg(),
                focus=focus, look_values=self.look_values, fx_values=fx,
                reveal=float(self.reveal_spin.value()), preset=self._preset(),
                overwrite=overwrite and full, **overlay)
        except (StudioError, ValueError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "Check settings", str(exc))
            return
        self._remember_image(str(img))
        self._remember_out(str(outdir))
        if not self._ensure_analysis(str(img)):
            QMessageBox.warning(
                self, "Bad photo", "The photo could not be fully decoded. See Details.")
            return
        try:
            cmd = build_render_command(
                img, out, style=style_key, seconds=secs, bg=self._bg(),
                focus=focus, look_values=self.look_values, fx_values=fx,
                reveal=float(self.reveal_spin.value()), preset=self._preset(),
                overwrite=overwrite and full, **overlay)
            if not full:
                cmd = cmd[:]
                idx = cmd.index("--seconds")
                cmd[idx + 1] = format(secs, ".17g")
                cmd.insert(idx + 2, "--frames")
                cmd.insert(idx + 3, "6")
                for flag in ("--title", "--mantra", "--end-card", "--hud", "--caption"):
                    if flag in cmd:
                        j = cmd.index(flag)
                        del cmd[j:j + 2]
                if "--guides" in cmd:
                    cmd.remove("--guides")
            outdir.mkdir(parents=True, exist_ok=True)
        except (StudioError, ValueError, OSError) as exc:
            QMessageBox.warning(self, "Cannot start render", str(exc))
            return
        self._start_job(cmd, out, "render" if full else "proof", frames=frames)

    def _start_job(self, cmd, out, kind, frames=None):
        if self.running:
            return
        self.output_path = out
        self._job_kind = kind
        self.total = frames or 1
        self.p = 0
        self._draw_progress(0, self.total)
        self._clear_log()
        self.log_line("$ " + subprocess.list2cmdline([str(c) for c in cmd]))
        cancel_event = threading.Event()
        self.cancel_event = cancel_event
        with self._proc_lock:
            self.proc = None
        self.running = True
        self._close_after_finish = False
        self.render_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.done_bar.setVisible(False)
        self._status("Rendering…" if kind == "render" else "Rendering proof…", MUTED)

        def work():
            run_renderer(cmd, cwd=BASE, output_path=out,
                         cancel_event=cancel_event, messages=self.q,
                         on_process=self._set_proc)

        thread = threading.Thread(target=work, daemon=True)
        self.worker_thread = thread
        thread.start()

    def _set_proc(self, proc):
        with self._proc_lock:
            self.proc = proc

    def _request_cancel(self):
        event = self.cancel_event
        if event is None or event.is_set():
            return False
        event.set()
        self.cancel_btn.setEnabled(False)
        self._status("Cancelling…", ACCENT)
        self.log_line("Cancelling…")
        with self._proc_lock:
            proc = self.proc
        if proc is not None:
            threading.Thread(target=self._terminate_quietly, args=(proc,),
                             daemon=True).start()
        return True

    def _terminate_quietly(self, proc):
        try:
            terminate_process_tree(proc)
        except Exception as exc:
            self.q.put(("line", f"Could not stop renderer immediately: {exc}"))

    def cancel_render(self):
        if self.running:
            self._request_cancel()

    def closeEvent(self, event):
        if not self.running:
            self._gallery_timer.stop()
            self._stop_gallery()
            self._closed = True
            if self._preview_proc is not None and self._preview_proc.poll() is None:
                self._preview_proc.kill()  # nobody is left to see it
            shutil.rmtree(self._preview_dir, ignore_errors=True)
            super().closeEvent(event)
            return
        confirm = QMessageBox.question(
            self, "Render in progress",
            "Cancel the current render and close ASCII Reel Studio?")
        if confirm == QMessageBox.Yes:
            self._close_after_finish = True
            self._request_cancel()
            event.ignore()
        else:
            event.ignore()

    # -- queue / log -----------------------------------------------------------------------
    def _poll(self):
        processed = 0
        try:
            while processed < POLL_BATCH:
                msg = self.q.get_nowait()
                processed += 1
                if msg[0] == "line":
                    self._handle_line(msg[1])
                elif msg[0] == "done":
                    self._finish(msg[1])
        except queue.Empty:
            pass
        self._flush_log()
        self._poll_gallery()
        self._poll_still()

    def _poll_still(self):
        try:
            while True:
                kind, payload = self._still_q.get_nowait()
                if kind in ("preview", "preview_error"):
                    self._preview_busy = False
                    if self._preview_stale:
                        self._preview_stale = False
                        self.preview_still()
                        continue
                if kind in ("error", "preview_error"):
                    self._show_preview()
                    self.preview_state.setText(f"Still failed: {payload}")
                    self.log_line(f"Still failed: {payload}")
                else:
                    from PIL import Image as PILImage
                    with PILImage.open(payload) as im:
                        self.still_pixmap = _pixmap_from_pil(im.copy())
                    self._set_preview_mode("still")
                    self.preview_state.setText(
                        f"Saved: {payload}" if kind == "saved"
                        else f"{_look_title(self._selected_preset)} · full-size still")
                    self.log_line(f"Still: {payload}")
        except queue.Empty:
            pass
        except Exception as exc:
            self.log_line(f"Could not show still: {exc}")

    def _handle_line(self, line):
        if not line.strip():
            return
        if re.match(r"^\s*(?:✓\s*)?wrote\b", line):
            return
        m = re.search(r"frame\s+(\d+)/(\d+)", line)
        if m:
            if self.cancel_event is not None and self.cancel_event.is_set():
                return
            self._draw_progress(int(m.group(1)), int(m.group(2)))
            return
        self.log_line(line)

    def _finish(self, result):
        if not self.running:
            return
        output = Path(result.get("output") or self.output_path)
        cancelled = bool(result.get("cancelled")) or (
            self.cancel_event is not None and self.cancel_event.is_set())
        state = classify_finish(result.get("code"), output, cancelled=cancelled,
                                error=result.get("error"))
        close_after = self._close_after_finish
        cleanup_error = None
        if state != "success":
            from studio_common import cleanup_temporary_videos
            try:
                cleanup_temporary_videos(output)
            except Exception as exc:
                cleanup_error = str(exc)
        self.running = False
        self._close_after_finish = False
        self.cancel_event = None
        self.worker_thread = None
        self.output_path = output
        with self._proc_lock:
            self.proc = None
        self.render_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        try:
            if state == "success":
                self._draw_progress(self.total, self.total)
                self._status("Done", OK)
                self.log_line(f"✓ wrote {output}")
                self.done_label.setText(f"✓ {output.name}")
                self.done_bar.setVisible(True)
                if self.open_check.isChecked() and self._job_kind == "render":
                    self._open_folder()
            elif state == "cancelled":
                self._status("Cancelled", ERROR)
                self.log_line("Cancelled — renderer stopped.")
            else:
                self._status("Failed", ERROR)
                if result.get("error"):
                    self.log_line(f"Failed: {result['error']}")
                elif result.get("code") != 0:
                    self.log_line(
                        f"Failed: renderer exited with code {result.get('code')}.")
                else:
                    self.log_line(f"Failed: expected output was not created: {output}")
            if cleanup_error:
                self.log_line(f"could not clean temporary video: {cleanup_error}")
        finally:
            if close_after:
                self.close()

    def _open_folder(self):
        if self.output_path:
            _open_path(Path(self.output_path).parent)

    def _open_output_file(self):
        if self.output_path:
            _open_path(self.output_path)

    def _copy_caption(self):
        caption = self.caption_edit.text().strip()
        sidecar = Path(self.output_path).with_suffix(".caption.txt") \
            if self.output_path else None
        text = caption
        if not text and sidecar and sidecar.is_file():
            text = sidecar.read_text(encoding="utf-8")
        if text:
            QApplication.clipboard().setText(text)
            self._status("Caption copied", OK)
        else:
            self._status("No caption to copy", MUTED)

    def _status(self, text, color):
        self.status_label.setText(text)
        self.status_label.setStyleSheet(f"color:{color};")

    def log_line(self, text):
        pending = self._log_pending
        pending.append(text)
        if len(pending) > LOG_MAX_PENDING:
            del pending[:len(pending) - LOG_MAX_PENDING]

    def _flush_log(self):
        if not self._log_pending:
            return
        lines, self._log_pending = self._log_pending, []
        self.log_widget.appendPlainText("\n".join(lines))

    def _clear_log(self):
        self._log_pending = []
        self.log_widget.clear()

    def _draw_progress(self, value, total):
        self.p, self.total = int(value), max(1, int(total))
        pct = int(100 * min(1.0, self.p / self.total))
        self.progress.setRange(0, 100)
        self.progress.setValue(pct)
        if self.total > 1:
            self.status_label.setText(f"Rendering… {pct}% · frame {self.p}/{self.total}")


def main(argv=None):
    args = list(argv if argv is not None else sys.argv)
    app = QApplication(args)
    apply_theme(app)
    window = App()
    window.show()
    # `pythonw ascii_gui.py photo.jpg` opens straight onto that photo.
    for arg in args[1:]:
        if Path(arg).is_file() and Path(arg).suffix.lower() in IMAGE_SUFFIXES:
            window.set_photo(arg)
            break
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
