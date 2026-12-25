"""Headless regression tests for the ASCII Studio GUI logic (Qt front-end)."""

from __future__ import annotations

import io
import json
import os
import queue
import signal
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import ascii_gui as gui
import studio_gui_logic as logic
from studio_common import FOCUS_MAX, FOCUS_MIN, GUI_MAX_SECONDS, GUI_MIN_SECONDS, StudioError


class FakePipe(io.StringIO):
    def __init__(self, text=""):
        super().__init__(text)
        self.close_calls = 0

    def close(self):
        self.close_calls += 1
        super().close()


class FakeProcess:
    def __init__(self, *, stdout="", wait_results=(0,), pid=4321):
        self.pid = pid
        self.stdout = FakePipe(stdout)
        self.stdin = None
        self.stderr = None
        self.wait_results = iter(wait_results)
        self.wait_calls = []
        self.terminate_calls = 0
        self.kill_calls = 0

    def wait(self, timeout=None):
        self.wait_calls.append(timeout)
        result = next(self.wait_results)
        if isinstance(result, BaseException):
            raise result
        return result

    def poll(self):
        return None

    def terminate(self):
        self.terminate_calls += 1

    def kill(self):
        self.kill_calls += 1



class PathAndCommandTests(unittest.TestCase):
    def test_resolve_path_expands_user_and_normalizes_absolute_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            with mock.patch.dict(os.environ, {"HOME": str(root), "USERPROFILE": str(root)}):
                self.assertEqual(gui.resolve_path("~/photo.jpg"), root / "photo.jpg")

            nested = root / "nested"
            nested.mkdir()
            self.assertEqual(
                gui.resolve_path(nested / ".." / "photo.jpg"),
                root / "photo.jpg",
            )

    def test_both_styles_use_absolute_paths_seconds_and_shared_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            source = root / "portrait.jpg"
            expected_margins = {"glyph": "0.06", "line": "0.12"}
            for style in ("glyph", "line"):
                with self.subTest(style=style):
                    output = root / f"portrait_{style}.mp4"
                    with mock.patch.object(
                        logic, "validate_render_args", wraps=logic.validate_render_args
                    ) as validate:
                        command = gui.build_render_command(
                            source, output, style=style, seconds=12.375,
                            bg="key", focus="0.5,0.36",
                        )
                    self.assertTrue(Path(command[0]).is_absolute())
                    self.assertTrue(Path(command[1]).is_absolute())
                    self.assertEqual(Path(command[2]), source)
                    self.assertEqual(Path(command[command.index("-o") + 1]), output)
                    self.assertEqual(command[command.index("--seconds") + 1], "12.375")
                    self.assertEqual(command[command.index("--margin") + 1], expected_margins[style])
                    self.assertNotIn("--frames", command)
                    kwargs = validate.call_args.kwargs
                    self.assertEqual(kwargs["frames"], 0)
                    self.assertEqual(kwargs["margin"], float(expected_margins[style]))
                    self.assertEqual(kwargs["focus"], (0.5, 0.36))
                    self.assertEqual(kwargs["output"], output)
                    if style == "line":
                        focus = command[command.index("--focus") + 1]
                        self.assertEqual(len(focus.split(",")), 2)
                    else:
                        self.assertNotIn("--focus", command)

    def test_default_glyph_look_adds_no_flags(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            command = gui.build_render_command(
                root / "portrait.jpg", root / "reel.mp4",
                style="glyph", seconds=10, look_values=gui.look.default_values(),
            )
            for flag in ("--aura", "--camera", "--bloom", "--look", "--glow"):
                self.assertNotIn(flag, command)

    def test_look_flags_are_glyph_only(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            look_values = {"aura": "70,170,255", "camera": "both", "pan_y": "0.04"}
            glyph = gui.build_render_command(
                root / "portrait.jpg", root / "reel_glyph.mp4",
                style="glyph", seconds=10, look_values=look_values,
            )
            self.assertEqual(
                glyph[glyph.index("--aura"):],
                ["--aura", "70,170,255", "--camera", "both", "--pan-y", "0.04"],
            )
            line = gui.build_render_command(
                root / "portrait.jpg", root / "reel_line.mp4",
                style="line", seconds=7, look_values=look_values,
            )
            for flag in ("--aura", "--camera", "--pan-y"):
                self.assertNotIn(flag, line)

    def test_look_preset_is_forwarded_and_invalid_looks_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            command = gui.build_render_command(
                root / "portrait.jpg", root / "reel.mp4",
                style="glyph", seconds=10, look_values={"look": "warm"},
            )
            self.assertEqual(command[command.index("--look") + 1], "warm")
            self.assertNotIn("--aura", command)
            with self.assertRaises(StudioError):
                gui.build_render_command(
                    root / "portrait.jpg", root / "reel.mp4",
                    style="glyph", seconds=10, look_values={"aura": "nope"},
                )

    def test_invalid_reveal_is_rejected_before_launch(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for reveal in (-0.1, 61, float("nan"), float("inf")):
                with self.subTest(reveal=reveal):
                    with self.assertRaises(StudioError):
                        gui.build_render_command(
                            root / "portrait.jpg", root / "reel.mp4",
                            style="glyph", seconds=10, reveal=reveal,
                        )

    def test_glyph_reveal_flag_is_optional_and_line_ignores_it(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            glyph = gui.build_render_command(
                root / "portrait.jpg", root / "reel_glyph.mp4",
                style="glyph", seconds=10, reveal=0.5,
            )
            self.assertEqual(glyph[glyph.index("--reveal") + 1], "0.5")
            self.assertEqual(glyph[glyph.index("--focus") + 1], gui.DEFAULT_FOCUS)
            default = gui.build_render_command(
                root / "portrait.jpg", root / "reel_default.mp4",
                style="glyph", seconds=10,
            )
            self.assertNotIn("--reveal", default)
            self.assertNotIn("--focus", default)
            line = gui.build_render_command(
                root / "portrait.jpg", root / "reel_line.mp4",
                style="line", seconds=7, reveal=0.5,
            )
            self.assertNotIn("--reveal", line)

    def test_duration_resolution_uses_shared_full_render_contract(self):
        resolution = gui.resolve_frame_count(12.375, 0)
        self.assertEqual(resolution["frames"], 371)
        self.assertTrue(resolution["is_full"])
        self.assertEqual(resolution["render_kind"], "full")

    def test_seconds_command_text_round_trips_for_cli_frame_rounding(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            seconds = 10.016666666666666
            expected_frames = gui.resolve_frame_count(seconds, 0)["frames"]
            for style in ("glyph", "line"):
                with self.subTest(style=style):
                    command = gui.build_render_command(
                        root / "portrait.jpg", root / f"{style}.mp4",
                        style=style, seconds=seconds,
                    )
                    rendered = command[command.index("--seconds") + 1]
                    self.assertEqual(rendered, format(seconds, ".17g"))
                    self.assertEqual(float(rendered), seconds)
                    self.assertEqual(
                        gui.resolve_frame_count(float(rendered), 0)["frames"],
                        expected_frames,
                    )

    def test_invalid_duration_focus_and_output_are_rejected_before_launch(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "portrait.jpg"
            output = root / "portrait.mp4"
            for seconds in (float("nan"), float("inf"), GUI_MIN_SECONDS - 0.1,
                            GUI_MAX_SECONDS + 0.1):
                with self.subTest(seconds=seconds), self.assertRaises(StudioError):
                    gui.build_render_command(source, output, style="line", seconds=seconds)
            for focus in ("0.5", "0.5,0.2,0.3", "nan,0.2", "0.5,-0.1"):
                with self.subTest(focus=focus), self.assertRaises(StudioError):
                    gui.build_render_command(
                        source, output, style="line", seconds=7, focus=focus,
                    )
            with self.assertRaises(StudioError):
                gui.build_render_command(
                    source, root / "portrait.mov", style="glyph", seconds=10,
                )

    def test_existing_directory_output_is_rejected_before_analysis_or_mkdir(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "portrait.jpg"
            output = root / "portrait.mp4"
            output.mkdir()
            with mock.patch.object(logic, "validate_render_args") as validate, \
                    mock.patch.object(logic, "analyze_source_image") as analyze:
                with self.assertRaisesRegex(StudioError, "directory"):
                    gui.build_render_command(source, output, style="glyph", seconds=10)
            validate.assert_not_called()
            analyze.assert_not_called()
            self.assertTrue(output.is_dir())

    def test_output_folder_validation_checks_selected_folder_and_existing_ancestor(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            regular_file = root / "not-a-folder"
            regular_file.write_text("file", encoding="utf-8")
            with self.assertRaisesRegex(StudioError, "not a directory"):
                gui.validate_output_directory(regular_file)
            with self.assertRaisesRegex(StudioError, "not a directory"):
                gui.validate_output_directory(regular_file / "child" / "out")

            valid = root / "new" / "nested" / "out"
            self.assertEqual(gui.validate_output_directory(valid), valid.resolve())
            self.assertFalse(valid.exists())

    def test_command_rejects_regular_file_output_ancestor_before_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            regular_file = root / "not-a-folder"
            regular_file.write_text("file", encoding="utf-8")
            output = regular_file / "child" / "reel.mp4"
            with mock.patch.object(logic, "validate_render_args") as validate:
                with self.assertRaisesRegex(StudioError, "not a directory"):
                    gui.build_render_command(
                        root / "portrait.jpg", output, style="glyph", seconds=10,
                    )
            validate.assert_not_called()

    def test_focus_spinbox_range_is_the_shared_range(self):
        self.assertEqual((FOCUS_MIN, FOCUS_MAX), (0.0, 1.0))
        self.assertEqual((GUI_MIN_SECONDS, GUI_MAX_SECONDS), (4.0, 30.0))


class AnalysisTests(unittest.TestCase):
    def test_exif_orientation_is_applied_before_dimensions_and_pixels(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "oriented.jpg"
            image = Image.new("RGB", (2, 3), (0, 0, 0))
            image.putpixel((1, 0), (0, 0, 220))
            image.putpixel((1, 1), (0, 0, 220))
            image.putpixel((0, 2), (220, 0, 0))
            image.putpixel((1, 2), (0, 0, 220))
            exif = Image.Exif()
            exif[274] = 6
            image.save(source, exif=exif, quality=95, subsampling=0)

            oriented, width, height, corners = gui.analyze_source_image(source)

            self.assertEqual((width, height), (3, 2))
            self.assertEqual(oriented.size, (3, 2))
            red, green, blue = oriented.getpixel((0, 0))
            self.assertGreater(red, 180)
            self.assertLess(green, 60)
            self.assertLess(blue, 60)
            self.assertGreaterEqual(corners, 0.0)
            self.assertLessEqual(corners, 1.0)

class CancellationAndProcessTests(unittest.TestCase):
    def test_cancellation_before_popen_skips_child_and_cleans_temp(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "reel.mp4"
            event = threading.Event()
            event.set()
            messages = queue.Queue()
            popen = mock.Mock()
            with mock.patch.object(logic, "cleanup_temporary_videos") as cleanup:
                gui.run_renderer(
                    ["renderer"], cwd=temp, output_path=output,
                    cancel_event=event, messages=messages, popen_factory=popen,
                )
            popen.assert_not_called()
            cleanup.assert_called_once_with(output.resolve())
            result = messages.get_nowait()
            self.assertEqual(result[0], "done")
            self.assertTrue(result[1]["cancelled"])

    def test_cancellation_during_popen_is_checked_immediately_afterward(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "reel.mp4"
            event = threading.Event()
            proc = FakeProcess(
                stdout="frame 1/30\n",
                wait_results=(subprocess.TimeoutExpired("renderer", 1), -15),
            )
            messages = queue.Queue()
            processes = []

            def popen(*args, **kwargs):
                event.set()
                return proc

            with mock.patch.object(logic, "terminate_process_tree") as terminate, \
                    mock.patch.object(logic, "cleanup_temporary_videos") as cleanup:
                gui.run_renderer(
                    ["renderer"], cwd=temp, output_path=output,
                    cancel_event=event, messages=messages,
                    on_process=processes.append, popen_factory=popen,
                )

            terminate.assert_called_once_with(proc)
            cleanup.assert_called_once_with(output.resolve())
            self.assertEqual(processes, [proc, None])
            self.assertEqual(proc.stdout.close_calls, 1)
            result = messages.get_nowait()[1]
            self.assertTrue(result["cancelled"])
            self.assertEqual(result["code"], -15)

    def test_renderer_failure_cleans_temp_but_is_not_cancellation(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "reel.mp4"
            output.write_bytes(b"previous-final")
            proc = FakeProcess(stdout="frame 1/30\nencoder failed\n", wait_results=(7,))
            messages = queue.Queue()
            with mock.patch.object(logic, "cleanup_temporary_videos") as cleanup, \
                    mock.patch.object(logic, "terminate_process_tree") as terminate:
                gui.run_renderer(
                    ["renderer"], cwd=temp, output_path=output,
                    cancel_event=threading.Event(), messages=messages,
                    popen_factory=lambda *a, **k: proc,
                )
            cleanup.assert_called_once_with(output.resolve())
            terminate.assert_called_once_with(proc)
            self.assertEqual(output.read_bytes(), b"previous-final")
            self.assertEqual(proc.stdout.close_calls, 1)
            lines = []
            while not messages.empty():
                lines.append(messages.get_nowait())
            result = next(item[1] for item in lines if item[0] == "done")
            self.assertFalse(result["cancelled"])
            self.assertEqual(result["code"], 7)
            self.assertEqual(gui.classify_finish(
                result["code"], output, cancelled=result["cancelled"],
                error=result["error"],
            ), "failed")

    def test_process_creation_uses_group_on_windows_and_session_on_posix(self):
        windows = gui.renderer_popen_kwargs(platform="win32")
        self.assertNotIn("start_new_session", windows)
        self.assertTrue(windows["creationflags"] & getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        self.assertTrue(windows["creationflags"] & getattr(subprocess, "CREATE_NO_WINDOW", 0))
        posix = gui.renderer_popen_kwargs(platform="linux")
        self.assertTrue(posix["start_new_session"])
        self.assertNotIn("creationflags", posix)

    def test_windows_termination_selects_taskkill_tree_and_force(self):
        proc = FakeProcess(wait_results=(1,))
        self.assertEqual(
            gui.process_tree_command(proc.pid, platform="win32"),
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
        )
        with mock.patch.object(gui.subprocess, "run") as run:
            gui.terminate_process_tree(proc, timeout=2, platform="win32")
        self.assertEqual(run.call_args.args[0], [
            "taskkill", "/PID", str(proc.pid), "/T", "/F",
        ])
        self.assertEqual(proc.wait_calls, [2])
        self.assertEqual(proc.stdout.close_calls, 1)

    def test_process_termination_and_pipe_close_are_idempotent(self):
        proc = FakeProcess(wait_results=(0,))
        with mock.patch.object(gui.subprocess, "run") as run:
            gui.terminate_process_tree(proc, timeout=1, platform="win32")
            gui.terminate_process_tree(proc, timeout=1, platform="win32")
        run.assert_called_once()
        self.assertEqual(proc.wait_calls, [1])
        self.assertEqual(proc.stdout.close_calls, 1)

    def test_posix_termination_escalates_process_group_and_reaps(self):
        timeout = subprocess.TimeoutExpired("renderer", 2)
        proc = FakeProcess(wait_results=(timeout, 0))
        with mock.patch.object(gui.os, "killpg", create=True) as killpg, \
                mock.patch.object(gui.signal, "SIGKILL", 9, create=True):
            gui.terminate_process_tree(proc, timeout=2, platform="linux")
        self.assertEqual(killpg.call_args_list, [
            mock.call(proc.pid, signal.SIGTERM),
            mock.call(proc.pid, 9),
        ])
        self.assertEqual(proc.wait_calls, [2, 2])
        self.assertEqual(proc.kill_calls, 1)
        self.assertEqual(proc.stdout.close_calls, 1)

    def test_shared_temp_cleanup_preserves_final_and_unrelated_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "reel.mp4"
            temporary = root / f".reel.{'a' * 32}.tmp.mp4"
            unrelated = root / f".other.{'b' * 32}.tmp.mp4"
            output.write_bytes(b"final")
            temporary.write_bytes(b"partial")
            unrelated.write_bytes(b"unrelated")

            removed = gui.cleanup_temporary_videos(output)

            self.assertEqual(removed, 1)
            self.assertFalse(temporary.exists())
            self.assertEqual(output.read_bytes(), b"final")
            self.assertTrue(unrelated.exists())


class FinishAndCloseTests(unittest.TestCase):
    def test_finish_state_classification(self):
        self.assertEqual(gui.classify_finish(0, "reel.mp4", output_exists=True), "success")
        self.assertEqual(gui.classify_finish(0, "reel.mp4", output_exists=False), "failed")
        self.assertEqual(gui.classify_finish(7, "reel.mp4", output_exists=True), "failed")
        self.assertEqual(gui.classify_finish(
            0, "reel.mp4", output_exists=True, cancelled=True,
        ), "cancelled")
        self.assertEqual(gui.classify_finish(
            0, "reel.mp4", output_exists=True, error="ffmpeg failed",
        ), "failed")

class PresetAndBatchPlanTests(unittest.TestCase):
    def test_preset_flag_is_forwarded_and_default_adds_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            glyph = gui.build_render_command(
                root / "portrait.jpg", root / "glyph.mp4",
                style="glyph", seconds=10, preset="glyph",
            )
            self.assertEqual(glyph[-2:], ["--preset", "glyph"])
            line = gui.build_render_command(
                root / "portrait.jpg", root / "line.mp4",
                style="line", seconds=7, preset="reveal",
            )
            self.assertEqual(line[-2:], ["--preset", "reveal"])
            for preset in (None, "", gui.DEFAULT_PRESET):
                with self.subTest(preset=preset):
                    command = gui.build_render_command(
                        root / "portrait.jpg", root / "plain.mp4",
                        style="glyph", seconds=10, preset=preset,
                    )
                    self.assertNotIn("--preset", command)

    def test_explicit_preset_file_is_validated_and_forwarded(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            preset = root / "custom.json"
            preset.write_text(json.dumps({
                "version": 1, "style": "glyph", "settings": {"crf": 20},
            }), encoding="utf-8")
            command = gui.build_render_command(
                root / "portrait.jpg", root / "out.mp4",
                style="glyph", seconds=10, preset=str(preset),
            )
            self.assertEqual(command[-2:], ["--preset", str(preset)])

    def test_preset_style_mismatch_and_unknown_presets_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaisesRegex(StudioError, "style"):
                gui.build_render_command(
                    root / "portrait.jpg", root / "out.mp4",
                    style="line", seconds=7, preset="glyph",
                )
            with self.assertRaisesRegex(StudioError, "style"):
                gui.build_render_command(
                    root / "portrait.jpg", root / "out.mp4",
                    style="glyph", seconds=10, preset="reveal",
                )
            with self.assertRaisesRegex(StudioError, "preset not found"):
                gui.build_render_command(
                    root / "portrait.jpg", root / "out.mp4",
                    style="glyph", seconds=10, preset="definitely-not-a-preset",
                )

    def test_overwrite_flag_is_opt_in_and_appended_last(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            default = gui.build_render_command(
                root / "portrait.jpg", root / "plain.mp4",
                style="glyph", seconds=10,
            )
            self.assertNotIn("--overwrite", default)
            forced = gui.build_render_command(
                root / "portrait.jpg", root / "forced.mp4",
                style="glyph", seconds=10, preset="glyph", overwrite=True,
            )
            self.assertEqual(forced[-1], "--overwrite")
            self.assertEqual(forced[-3:-1], ["--preset", "glyph"])

    def test_plan_batch_items_preserves_order_and_names_outputs(self):
        from batch import BatchItem

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            images = []
            for name in ("b.png", "a.jpg", "c.webp"):
                path = root / name
                path.write_bytes(b"not decoded by the planner")
                images.append(path)
            outdir = root / "out"

            items = gui.plan_batch_items(
                images, outdir, style="line", seconds=7, bg="key",
                focus="0.5,0.4", preset="reveal",
            )

            self.assertEqual([item.image.name for item in items],
                             ["b.png", "a.jpg", "c.webp"])
            self.assertEqual([item.output.name for item in items],
                             ["b_reveal.mp4", "a_reveal.mp4", "c_reveal.mp4"])
            self.assertEqual({item.output.parent for item in items}, {outdir.resolve()})
            for item in items:
                self.assertIsInstance(item, BatchItem)
                self.assertEqual(item.style, "line")
                self.assertEqual(item.seconds, 7.0)
                self.assertEqual(item.command[-2:], ("--preset", "reveal"))

    def test_plan_batch_items_applies_overlay_text_to_every_item(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root / "kali.png"
            image.write_bytes(b"not decoded by the planner")
            outdir = root / "out"
            outdir.mkdir()
            (outdir / "kali_ascii.caption.txt").write_text("old", encoding="utf-8")
            overlay = {"title": "KALI", "mantra": "om", "end_card": "end",
                       "hud": "hud", "caption": "jai", "guides": True}

            items = gui.plan_batch_items(
                [image], outdir, style="glyph", seconds=10, bg="key",
                focus=gui.DEFAULT_FOCUS, overlay=overlay,
            )

            command = items[0].command
            for flag, value in (("--title", "KALI"), ("--mantra", "om"),
                                ("--end-card", "end"), ("--hud", "hud"),
                                ("--caption", "jai")):
                self.assertEqual(command[command.index(flag) + 1], value)
            self.assertIn("--guides", command)
            # an existing caption sidecar must not be clobbered
            self.assertEqual(items[0].output.name, "kali_ascii_002.mp4")

    def test_plan_batch_items_overwrite_reuses_names_but_keeps_items_apart(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            images = [root / "kali.png", root / "kali.jpg"]
            for image in images:
                image.write_bytes(b"not decoded by the planner")
            outdir = root / "out"
            outdir.mkdir()
            (outdir / "kali_ascii.mp4").write_bytes(b"previous final")

            items = gui.plan_batch_items(
                images, outdir, style="glyph", seconds=10, bg="key",
                focus=gui.DEFAULT_FOCUS, overwrite=True,
            )

            self.assertEqual([item.output.name for item in items],
                             ["kali_ascii.mp4", "kali_ascii_002.mp4"])
            for item in items:
                self.assertIn("--overwrite", item.command)

    def test_plan_batch_items_numbers_duplicate_stems_and_existing_outputs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first = root / "kali.png"
            second = root / "kali.jpg"
            for image in (first, second):
                image.write_bytes(b"not decoded by the planner")
            outdir = root / "out"
            outdir.mkdir()

            items = gui.plan_batch_items(
                [first, second], outdir, style="glyph", seconds=10,
                bg="auto", focus=gui.DEFAULT_FOCUS,
            )
            self.assertEqual(
                [item.output.name for item in items],
                ["kali_ascii.mp4", "kali_ascii_002.mp4"],
            )
            for item in items:
                self.assertNotIn("--overwrite", item.command)

            (outdir / "kali_ascii.mp4").write_bytes(b"previous final")
            items = gui.plan_batch_items(
                [first, second], outdir, style="glyph", seconds=10,
                bg="auto", focus=gui.DEFAULT_FOCUS,
            )
            self.assertEqual(
                [item.output.name for item in items],
                ["kali_ascii_002.mp4", "kali_ascii_003.mp4"],
            )
            self.assertEqual(len({item.output for item in items}), 2)

    def test_plan_batch_items_glyph_default_has_no_preset(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "photo.png"
            source.write_bytes(b"x")
            items = gui.plan_batch_items(
                [source], root / "out", style="glyph", seconds=10,
                bg="auto", focus=gui.DEFAULT_FOCUS,
            )
            self.assertEqual(items[0].output.name, "photo_ascii.mp4")
            self.assertNotIn("--preset", items[0].command)

    def test_pair_looks_deals_in_turn_and_respects_own_looks(self):
        photos = [("a", None, None), ("b", "aarti", "key"), ("c", None, None),
                  ("d", None, None)]
        self.assertEqual(gui.pair_looks(photos, ["neon", "xerox"]), [
            ("a", "neon", None), ("b", "aarti", "key"), ("c", "neon", None),
            ("d", "xerox", None)])
        self.assertEqual(gui.pair_looks(photos[:2], ["neon", "xerox"], every=True), [
            ("a", "neon", None), ("a", "xerox", None), ("b", "aarti", "key")])
        self.assertEqual(gui.pair_looks(photos, []), [("b", "aarti", "key")])

    def test_plan_batch_items_gives_each_image_its_look_and_background(self):
        with tempfile.TemporaryDirectory() as temp:
            photo = Path(temp) / "a.png"
            photo.write_bytes(b"x")
            items = gui.plan_batch_items(
                [photo] * 3, Path(temp) / "out", style="glyph", seconds=10, bg="auto",
                focus=gui.DEFAULT_FOCUS, looks=["neon", "default", "neon"],
                backgrounds=[None, "key", None], look_values={"bloom": "0.3"},
            )
            self.assertEqual([item.look for item in items], ["neon", "default", "neon"])
            self.assertEqual([item.output.name for item in items], [
                "a_ascii_neon.mp4", "a_ascii_default.mp4", "a_ascii_neon_002.mp4"])
            self.assertEqual([item.command[item.command.index("--bg") + 1]
                              for item in items], ["auto", "key", "auto"])
            for item in items:
                # Explicit look flags would flatten every look into one.
                self.assertEqual("--bloom" in item.command, item.look == "default")
                self.assertEqual("--preset" in item.command, item.look != "default")
            with self.assertRaisesRegex(StudioError, "one look"):
                gui.plan_batch_items(
                    [photo], temp, style="glyph", seconds=10, bg="auto",
                    focus=gui.DEFAULT_FOCUS, looks=["neon", "xerox"])

    def test_plan_batch_items_one_look_keeps_names_and_advanced_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            photo = Path(temp) / "a.png"
            photo.write_bytes(b"x")
            items = gui.plan_batch_items(
                [photo], Path(temp) / "out", style="glyph", seconds=10, bg="auto",
                focus=gui.DEFAULT_FOCUS, looks=["neon"], look_values={"bloom": "0.3"},
            )
            self.assertEqual(items[0].output.name, "a_ascii.mp4")
            self.assertIn("--bloom", items[0].command)

    def test_render_command_carries_music_and_post_images(self):
        with tempfile.TemporaryDirectory() as temp:
            photo, song = Path(temp) / "a.png", Path(temp) / "song.mp3"
            photo.write_bytes(b"x")
            song.write_bytes(b"x")
            for style in ("glyph", "line"):
                command = gui.build_render_command(
                    photo, Path(temp) / "a.mp4", style=style, seconds=6,
                    music=str(song), music_start=12.5, post_images=True)
                self.assertEqual(command[command.index("--music") + 1],
                                 str(song.resolve()))
                self.assertEqual(command[command.index("--music-start") + 1], "12.5")
                self.assertIn("--post-images", command)
            with self.assertRaisesRegex(StudioError, "music file not found"):
                gui.build_render_command(photo, Path(temp) / "a.mp4", style="glyph",
                                         seconds=6, music=str(song) + "x")

    def test_plan_batch_items_rejects_first_invalid_image(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            good = root / "good.jpg"
            good.write_bytes(b"x")
            missing = root / "missing.jpg"
            with self.assertRaisesRegex(StudioError, "image not found"):
                gui.plan_batch_items(
                    [good, missing], root / "out", style="glyph", seconds=10,
                    bg="auto", focus=gui.DEFAULT_FOCUS,
                )
            with self.assertRaisesRegex(StudioError, "render style"):
                gui.plan_batch_items(
                    [good], root / "out", style="nope", seconds=10,
                    bg="auto", focus=gui.DEFAULT_FOCUS,
                )

    def test_discover_presets_always_starts_with_default(self):
        names = gui.discover_presets()
        self.assertEqual(names[0], gui.DEFAULT_PRESET)
        self.assertIn("living-color", names)
        self.assertNotIn("teletext", names)  # retired
        self.assertIn("reveal", names)
        self.assertEqual(len(names), len(set(names)))


class GlyphFxCommandTests(unittest.TestCase):
    def test_glyph_fx_flags_are_forwarded_and_line_ignores_them(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.png"
            Image.new("RGB", (8, 8), "white").save(source)
            output = root / "out.mp4"
            fx = {
                "mode": "ramp",
                "depth": "on",
                "depth_strength": "0.5",
                "depth_focus": "0.45",
                "depth_defocus": "0.3",
                "depth_model": "models/depth.onnx",
                "depth_preprocess": "imagenet-rgb",
            }
            command = gui.build_render_command(
                source, output, style="glyph", seconds=10, bg="auto",
                fx_values=fx,
            )
            self.assertEqual(command[command.index("--mode") + 1], "ramp")
            self.assertEqual(command[command.index("--depth") + 1], "on")
            self.assertEqual(
                command[command.index("--depth-strength") + 1], "0.5"
            )
            self.assertEqual(command[command.index("--depth-focus") + 1], "0.45")
            self.assertEqual(
                command[command.index("--depth-defocus") + 1], "0.3"
            )
            self.assertEqual(
                command[command.index("--depth-model") + 1],
                "models/depth.onnx",
            )
            self.assertEqual(
                command[command.index("--depth-preprocess") + 1],
                "imagenet-rgb",
            )

            line = gui.build_render_command(
                source, output, style="line", seconds=7, bg="key",
                fx_values=fx,
            )
            self.assertNotIn("--mode", line)
            self.assertNotIn("--depth", line)
            self.assertNotIn("--depth-model", line)

    def test_batch_plan_forwards_fx_values(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            images = []
            for name in ("a.png", "b.png"):
                path = root / name
                Image.new("RGB", (8, 8), "white").save(path)
                images.append(path)
            items = gui.plan_batch_items(
                images, root, style="glyph", seconds=10, bg="auto",
                focus=gui.DEFAULT_FOCUS,
                fx_values={"mode": "ramp", "depth": "on",
                           "depth_model": "models/depth.onnx"},
            )
            self.assertEqual(len(items), 2)
            for item in items:
                self.assertIn("--mode", item.command)
                self.assertIn("--depth", item.command)
                self.assertEqual(item.output.name.endswith("_ascii.mp4"), True)


if __name__ == "__main__":
    unittest.main()
