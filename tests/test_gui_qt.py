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


class BatchDialogLookTests(unittest.TestCase):
    def setUp(self):
        _window()  # ensures a QApplication exists
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.photos = [_make_photo(root, f"{name}.jpg") for name in "abc"]
        self.planned = []

        def runner(items, **kwargs):
            self.planned = list(items)
            self.previous = kwargs.get("previous")
            return [{"index": n, "image": item.image.name, "look": item.look,
                     "status": "failed" if n == 1 and not self.previous else "ok"}
                    for n, item in enumerate(items)]

        # Never touch the real settings file.
        home = mock.patch.object(Path, "home", return_value=root)
        home.start()
        self.addCleanup(home.stop)
        self.dialog = gui.BatchDialog(
            None, images=self.photos, outdir=str(root / "out"), style="glyph",
            seconds=6.0, bg="key", preset="neon", runner=runner)
        self.addCleanup(self.dialog.close)
        self.addCleanup(self.dialog._timer.stop)

    def _rows(self):
        widget = self.dialog.list_widget
        return [widget.item(i).text() for i in range(widget.count())]

    def _click(self, name):
        item = self.dialog._look_items[name]
        item.setSelected(not item.isSelected())

    def test_looks_are_dealt_in_click_order_and_rendered_that_way(self):
        dialog = self.dialog
        self._click("xerox")
        self._click("blood-moon")
        self._click("neon")  # taken out again
        self.assertEqual(dialog._looks, ["xerox", "blood-moon"])
        self.assertEqual(self._rows(), [
            "a.jpg   →   Xerox", "b.jpg   →   Blood moon", "c.jpg   →   Xerox"])

        self._run(dialog._start)
        self.assertEqual([(item.image.name, item.look) for item in self.planned], [
            ("a.jpg", "xerox"), ("b.jpg", "blood-moon"), ("c.jpg", "xerox")])

    def _run(self, start):
        start()
        deadline = time.monotonic() + 10
        while self.dialog._running and time.monotonic() < deadline:
            self.dialog._poll()
            time.sleep(0.01)
        self.assertFalse(self.dialog._running)

    def test_every_look_mode_and_own_choices_reach_the_plan(self):
        dialog = self.dialog
        self._click("xerox")
        dialog.every_btn.setChecked(True)
        dialog.list_widget.item(1).setSelected(True)
        for combo, value in ((dialog.own_look, "aarti"), (dialog.own_bg, "auto")):
            combo.setCurrentIndex(combo.findData(value))
            combo.activated.emit(combo.currentIndex())
        self.assertEqual(self._rows(), [
            "a.jpg   →   2 looks", "b.jpg   →   Aarti (own look)   ·   Cut out",
            "c.jpg   →   2 looks"])
        self.assertEqual(dialog.start_btn.text(), "Start batch · 5 reels")
        self._run(dialog._start)
        self.assertEqual(
            [(item.image.name, item.look, item.command[item.command.index("--bg") + 1])
             for item in self.planned],
            [("a.jpg", "neon", "key"), ("a.jpg", "xerox", "key"),
             ("b.jpg", "aarti", "auto"),
             ("c.jpg", "neon", "key"), ("c.jpg", "xerox", "key")])

    def test_retry_reruns_the_same_items_with_their_records(self):
        dialog = self.dialog
        self._run(dialog._start)
        self.assertEqual(dialog.retry_btn.text(), "Retry 1 unfinished")
        self.assertFalse(dialog.retry_btn.isHidden())
        first = self.planned
        self._run(dialog._retry)
        self.assertEqual(self.planned, first)
        self.assertEqual([r["status"] for r in self.previous], ["ok", "failed", "ok"])
        self.assertTrue(dialog.retry_btn.isHidden())

    def test_mixes_are_saved_loaded_and_deleted(self):
        dialog = self.dialog
        dialog._choose_looks(["xerox", "neon"])
        with mock.patch.object(gui.QInputDialog, "getText",
                               return_value=("Navratri", True)):
            dialog._save_mix()
        dialog._choose_looks([])
        actions = {action.text(): action for action in dialog._mix_menu().actions()}
        actions["Navratri"].trigger()
        self.assertEqual(dialog._looks, ["xerox", "neon"])
        dialog._store_mix("Navratri", [])
        self.assertEqual(gui.studio_settings.saved_mixes(), {})

    def test_cutout_choices_come_back_to_the_queue(self):
        dialog = self.dialog

        class Proc:
            stdout = open(os.devnull, encoding="utf-8")

            def wait(self):
                return 0

            def poll(self):
                return 0

        def choose(cutouts):
            cutouts._messages.put("photo 0")
            cutouts._messages.put("failed 2 broken file")
            cutouts._poll()
            self.assertEqual(cutouts._cards[2]["error"], "broken file")
            self.assertIn("1 could not be cut out", cutouts.status.text())
            cutouts._cards[0]["buttons"]["auto"].click()
            cutouts.done(gui.QDialog.Accepted)
            return gui.QDialog.Accepted

        with mock.patch.object(gui.subprocess, "Popen", return_value=Proc()), \
                mock.patch.object(gui.CutoutDialog, "exec", choose):
            dialog._check_cutouts()
        self.assertEqual([bg for _, _, bg in dialog._photos()], ["auto", None, None])

    def test_reordering_photos_updates_the_shown_looks(self):
        self._click("xerox")
        self.dialog.list_widget.setCurrentRow(0)
        self.dialog._move(1)
        _APP.processEvents()
        self.assertEqual(self._rows(), [
            "b.jpg   →   Neon", "a.jpg   →   Xerox", "c.jpg   →   Neon"])

    def test_same_photo_is_not_queued_twice(self):
        self.dialog._append(self.photos[0])
        self.assertEqual(self.dialog._paths(), [str(path) for path in self.photos])

    def test_no_look_is_refused_and_unused_looks_are_mentioned(self):
        dialog = self.dialog
        dialog._choose_looks([])
        with mock.patch.object(gui.QMessageBox, "information") as info:
            dialog._start()
        info.assert_called_once()
        self.assertFalse(dialog._running)
        dialog._choose_looks(list(dialog._look_items)[:5])
        self.assertIn("Only 3 will be used", dialog.mix_label.text())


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
            dialog._queue.put(("finish", 1, {
                "index": 1, "image": "b.jpg", "status": "failed",
                "log_tail": ["renderer noise", "error: cannot decode image"],
            }))
            dialog._poll()
            log = dialog.log.toPlainText()
            self.assertIn("[2] b.jpg -> failed\n    error: cannot decode image", log)
            self.assertIn("[1] a.jpg -> ok", log)
            self.assertIn(warning, log)
            self.assertNotIn("renderer noise", log)
        finally:
            dialog._timer.stop()
            dialog.close()


if __name__ == "__main__":
    unittest.main()
