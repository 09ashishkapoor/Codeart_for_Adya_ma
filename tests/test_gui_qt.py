"""Offscreen Qt tests for the PySide6 ASCII Reel Studio front-end."""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image  # noqa: E402

import ascii_gui as gui  # noqa: E402
from studio_common import StudioError  # noqa: E402

_APP = None
_WINDOW = None


def _window():
    global _APP, _WINDOW
    if _APP is None:
        from PySide6.QtWidgets import QApplication
        _APP = QApplication.instance() or QApplication([])
        _APP.setStyleSheet(gui.STYLESHEET)
    if _WINDOW is None:
        _WINDOW = gui.App()
        _WINDOW.show()
    return _WINDOW


def _make_photo(root: Path, name="photo.jpg", size=(240, 320)):
    path = root / name
    Image.new("RGB", size, (18, 12, 8)).save(path)
    return path


class QtWindowTests(unittest.TestCase):
    def setUp(self):
        self.win = _window()

    def test_window_constructs_with_controls_and_preset_cards(self):
        win = self.win
        self.assertEqual(win.windowTitle(), "ASCII Reel Studio")
        self.assertEqual(win._style(), "glyph")
        self.assertTrue(win.render_btn.isEnabled())
        self.assertFalse(win.advanced_panel.isVisible())
        self.assertGreater(len(win._card_buttons), 20)
        names = {getattr(b, "_preset_name", "") for b in win._card_buttons}
        self.assertIn("default", names)
        self.assertIn("kali-yantra", names)

    def test_closing_stops_an_unfinished_preview(self):
        _window()
        with tempfile.TemporaryDirectory() as temp:
            win = gui.App()
            win.photo_pixmap = object()
            win._preview_busy = True
            win._set_preview_mode("still")
            self.assertIn("Preparing", win.preview_label.text())
            win._run_still([sys.executable, "-c", "import time; time.sleep(60)"],
                           Path(temp) / "x.png", "preview")
            deadline = time.monotonic() + 10
            while win._preview_proc is None and time.monotonic() < deadline:
                time.sleep(0.01)
            win.close()
            self.assertIsNotNone(win._preview_proc.wait(timeout=10))

    def test_family_filter_narrows_cards(self):
        win = self.win
        win._set_family("print")
        names = {getattr(b, "_preset_name", "") for b in win._card_buttons}
        self.assertIn("riso-kali", names)
        self.assertNotIn("kali-yantra", names)
        win._set_family("all")

    def test_best_looks_lead_the_gallery_and_have_their_own_filter(self):
        win = self.win
        win._set_family("best")
        best = [b._preset_name for b in win._card_buttons]
        self.assertIn("sacred-script", best)
        self.assertNotIn("xerox", best)
        win._set_family("all")
        self.assertEqual([b._preset_name for b in win._card_buttons][:len(best)], best)

    def test_length_chip_only_lights_for_its_own_length(self):
        win = self.win
        win._set_length(10)
        self.assertTrue(win._len_chips[10].isChecked())
        win._set_length(5)
        self.assertFalse(any(chip.isChecked() for chip in win._len_chips.values()))
        win._set_length(10)

    def test_effective_look_keeps_the_selected_preset(self):
        win = self.win
        previous, own = win._selected_preset, win.look_values
        try:
            win._selected_preset = "ink-scroll"
            win.look_values = {**gui.look.default_values(), "sparks": "9"}
            values = win._effective_look_values()
            self.assertEqual(values["print"], "ink")   # from the preset
            self.assertEqual(values["sparks"], "9")    # from Advanced
            with mock.patch.object(gui.studio_settings, "remember_preset"):
                win._apply_edited_look({**values, "lift": "0"})
            # The edited look stands alone, so lift 0 is not undone by the preset.
            self.assertIsNone(win._preset())
            self.assertEqual(win._effective_look_values()["print"], "ink")
            self.assertEqual(float(win._effective_look_values()["lift"]), 0.0)
        finally:
            win._selected_preset, win.look_values = previous, own
            win._refresh_preset_cards()

    def test_thumbnail_messages_from_an_old_photo_are_ignored(self):
        win = self.win
        with tempfile.TemporaryDirectory() as temp:
            Image.new("RGB", (270, 480), "red").save(Path(temp) / "neon.png")
            win._thumb_dir, win._thumbs = Path(temp), {}
            win._gallery_q.put((win._gallery_job - 1, "thumb neon"))
            win._poll_gallery()
            self.assertNotIn("neon", win._thumbs)
            win._gallery_q.put((win._gallery_job, "thumb neon"))
            win._poll_gallery()
            self.assertIn("neon", win._thumbs)
            win._thumb_dir, win._thumbs = None, {}

    def test_photo_analysis_reuse_and_clear(self):
        win = self.win
        with tempfile.TemporaryDirectory() as temp:
            photo = _make_photo(Path(temp))
            with mock.patch.object(gui, "analyze_source_image",
                                   wraps=gui.analyze_source_image) as decode:
                self.assertTrue(win._analyze(str(photo)))
                self.assertIsNotNone(win.photo_pixmap)
                self.assertIn("240 × 320", win.meta_label.text())
                self.assertTrue(win._ensure_analysis(str(photo)))
                self.assertEqual(decode.call_count, 1)
            win._clear_analysis()
            self.assertIsNone(win.photo_pixmap)
            self.assertEqual(win.meta_label.text(), "")

    def test_reapplying_analysis_keeps_chosen_background(self):
        win = self.win
        with tempfile.TemporaryDirectory() as temp:
            photo = _make_photo(Path(temp))
            win.image_edit.setText(str(photo))
            self.assertTrue(win._ensure_analysis(str(photo)))
            win._set_bg("auto")  # user overrides the dark-photo suggestion
            self.assertTrue(win._ensure_analysis(str(photo)))  # render path
            self.assertEqual(win._bg(), "auto")
            win._clear_analysis()

    def test_fx_values_validate_depth_model(self):
        win = self.win
        win.depth_check.setChecked(True)
        win.depth_model_edit.setText("C:/does/not/exist.onnx")
        with self.assertRaisesRegex(StudioError, "Depth model not found"):
            win._fx_values()
        win.depth_check.setChecked(False)
        values = win._fx_values()
        self.assertEqual(values["depth"], "off")
        self.assertEqual(values["mode"], "braille")

    def test_overlay_command_flags(self):
        win = self.win
        win.title_edit.setText("KALI")
        win.caption_edit.setText("jai mata di")
        win.guides_check.setChecked(True)
        overlay = win._overlay()
        self.assertEqual(overlay["title"], "KALI")
        self.assertTrue(overlay["guides"])
        cmd = gui.build_render_command(
            "photo.jpg", "out/reel.mp4", style="glyph", seconds=6, **overlay)
        self.assertIn("--title", cmd)
        self.assertIn("--caption", cmd)
        self.assertIn("--guides", cmd)
        win.title_edit.clear()
        win.caption_edit.clear()
        win.guides_check.setChecked(False)

    def test_out_hint_does_not_write_files(self):
        win = self.win
        with tempfile.TemporaryDirectory() as temp:
            photo = _make_photo(Path(temp))
            win.image_edit.setText(str(photo))
            win.out_edit.setText(temp)
            win._update_out_hint()
            self.assertIn("photo_ascii.mp4", win.out_hint.text())
            self.assertEqual(list(Path(temp).glob("*.mp4")), [])

    def test_log_pending_cap_and_flush(self):
        win = self.win
        win._clear_log()
        for i in range(gui.LOG_MAX_PENDING + 50):
            win.log_line(f"line {i}")
        self.assertEqual(len(win._log_pending), gui.LOG_MAX_PENDING)
        win._flush_log()
        self.assertIn("line 49", win.log_widget.toPlainText())
        win._clear_log()
        self.assertEqual(win.log_widget.toPlainText(), "")

    def test_poll_processes_bounded_batch_and_frame_progress(self):
        win = self.win
        win.cancel_event = None
        for _ in range(gui.POLL_BATCH + 100):
            win.q.put(("line", "frame 5/100"))
        win._poll()
        self.assertEqual(win.p, 5)
        self.assertEqual(win.total, 100)
        # remaining lines still queued for the next tick
        self.assertGreater(win.q.qsize(), 0)
        while not win.q.empty():
            win.q.get_nowait()
        win._poll_still()

    def _arm_finish(self, win, output: Path):
        win.running = True
        win.output_path = output
        win.cancel_event = threading.Event()
        win._job_kind = "render"
        win.total = 10

    def test_finish_success_shows_done_bar(self):
        win = self.win
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "reel.mp4"
            out.write_bytes(b"x")
            self._arm_finish(win, out)
            win._finish({"code": 0, "cancelled": False, "error": None,
                         "output": str(out)})
            self.assertFalse(win.running)
            self.assertTrue(win.render_btn.isEnabled())
            self.assertTrue(win.done_bar.isVisible())
            self.assertIn("Done", win.status_label.text())

    def test_finish_cancelled_never_succeeds(self):
        win = self.win
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "reel.mp4"
            out.write_bytes(b"x")
            self._arm_finish(win, out)
            win.cancel_event.set()
            win._finish({"code": 0, "cancelled": False, "error": None,
                         "output": str(out)})
            self.assertFalse(win.running)
            self.assertIn("Cancelled", win.status_label.text())

    def test_cancel_is_idempotent(self):
        win = self.win
        win.running = True
        win.cancel_event = threading.Event()
        win.cancel_btn.setEnabled(True)
        self.assertTrue(win._request_cancel())
        self.assertFalse(win._request_cancel())
        win.running = False
        win.cancel_event = None

    def test_start_render_without_photo_warns_and_does_not_run(self):
        win = self.win
        win.image_edit.clear()
        win.running = False
        with mock.patch.object(gui.QMessageBox, "warning") as warn:
            win.start_render()
        warn.assert_called_once()
        self.assertFalse(win.running)


class BatchDialogSettingsTests(unittest.TestCase):
    def test_open_batch_passes_overlay_and_overwrite_to_planned_items(self):
        win = _window()
        planned = []

        def runner(items, **_kwargs):
            planned.extend(items)
            return []

        def run_dialog(dialog):
            dialog._runner = runner
            dialog._start()
            deadline = time.monotonic() + 10
            while dialog._running and time.monotonic() < deadline:
                dialog._poll()
                time.sleep(0.01)
            dialog._timer.stop()
            return 0

        with tempfile.TemporaryDirectory() as temp:
            photo = _make_photo(Path(temp))
            win.image_edit.setText(str(photo))
            win.out_edit.setText(temp)
            win.title_edit.setText("KALI")
            win.overwrite_check.setChecked(True)
            try:
                with mock.patch.object(gui.BatchDialog, "exec", run_dialog):
                    win.open_batch()
            finally:
                win.title_edit.clear()
                win.overwrite_check.setChecked(False)
                win.image_edit.clear()

        self.assertEqual(len(planned), 1)
        command = planned[0].command
        self.assertEqual(command[command.index("--title") + 1], "KALI")
        self.assertIn("--overwrite", command)


class BatchDialogLogTests(unittest.TestCase):
    def test_finish_shows_batch_cpu_cap_warning_in_log(self):
        import batch

        _window()  # ensures a QApplication exists
        dialog = gui.BatchDialog(
            None, images=[], outdir="out", style="glyph", seconds=1.0,
            bg="key", preset="default",
        )
        try:
            warning = (
                f"{batch.CPU_CAP_WARNING_PREFIX} 30% was not applied: "
                "could not create job object: boom"
            )
            dialog._queue.put(("finish", 0, {
                "index": 0, "image": "a.jpg", "status": "ok",
                "log_tail": ["renderer noise", warning],
            }))
            dialog._poll()
            log = dialog.log.toPlainText()
            self.assertIn("[1] a.jpg -> ok", log)
            self.assertIn(warning, log)
            self.assertNotIn("renderer noise", log)
        finally:
            dialog._timer.stop()
            dialog.close()


if __name__ == "__main__":
    unittest.main()
