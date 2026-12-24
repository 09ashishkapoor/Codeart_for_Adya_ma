"""Tests for source/frozen runtime dispatch and packaged command building."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import ascii_gui as gui
import preset_lab
import studio_entry
import studio_runtime


class RuntimeCommandTests(unittest.TestCase):
    def test_source_command_uses_python_and_absolute_script(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            script = root / "ascii_reel.py"
            command = studio_runtime.renderer_command(
                "glyph", python_path=sys.executable, script=script, frozen=False,
            )
            self.assertEqual(command, [str(Path(sys.executable).resolve()), str(script)])

    def test_frozen_command_reenters_same_executable_for_both_styles(self):
        executable = Path(sys.executable).resolve()
        self.assertEqual(
            studio_runtime.renderer_command(
                "glyph", python_path=executable, frozen=True,
            ),
            [str(executable), studio_runtime.RENDER_SWITCH, "glyph"],
        )
        self.assertEqual(
            studio_runtime.renderer_command(
                "line", python_path=executable, frozen=True,
            ),
            [str(executable), studio_runtime.RENDER_SWITCH, "reveal"],
        )

    def test_frozen_gui_command_targets_bundled_renderer(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(
            studio_runtime, "is_frozen", return_value=True,
        ):
            root = Path(temp).resolve()
            source = root / "portrait.jpg"
            expected_engine = {"glyph": "glyph", "line": "reveal"}
            for style in ("glyph", "line"):
                with self.subTest(style=style):
                    output = root / f"reel_{style}.mp4"
                    command = gui.build_render_command(
                        source, output, style=style, seconds=6,
                    )
                    self.assertEqual(command[:3], [
                        str(Path(sys.executable).resolve()),
                        studio_runtime.RENDER_SWITCH,
                        expected_engine[style],
                    ])
                    self.assertEqual(Path(command[3]), source.resolve())
                    self.assertEqual(Path(command[command.index("-o") + 1]), output)

    def test_frozen_preset_preview_targets_bundled_renderer(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(
            studio_runtime, "is_frozen", return_value=True,
        ):
            root = Path(temp).resolve()
            command = preset_lab._still_command(
                root / "portrait.jpg", "kali-yantra", root / "preview.png",
                3.0, root / "ASCII Reel Studio.exe",
            )
            self.assertEqual(command[:3], [
                str(root / "ASCII Reel Studio.exe"),
                studio_runtime.RENDER_SWITCH,
                "glyph",
            ])

    def test_default_output_is_writable_user_folder_only_when_frozen(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            self.assertEqual(
                studio_runtime.default_output_dir(root, frozen=False), root / "out",
            )
            with mock.patch("studio_runtime.Path.home", return_value=root):
                self.assertEqual(
                    studio_runtime.default_output_dir(root, frozen=True),
                    root / "Documents" / "ASCII Reel Studio",
                )


class BundledToolsTests(unittest.TestCase):
    def _bundle(self, root):
        suffix = ".exe" if os.name == "nt" else ""
        for name in (f"ffmpeg/ffmpeg{suffix}", f"ffmpeg/ffprobe{suffix}", "u2net/u2net.onnx"):
            path = root / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"x")
            path.chmod(0o755)

    def test_packaged_app_prefers_its_own_ffmpeg_and_model(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(
            os.environ, {"PATH": os.environ.get("PATH", ""), "U2NET_HOME": "elsewhere"},
        ):
            root = Path(temp).resolve()
            self._bundle(root)
            studio_runtime.use_bundled_tools(root)
            for tool in ("ffmpeg", "ffprobe"):
                self.assertEqual(Path(shutil.which(tool)).parent, root / "ffmpeg")
            self.assertEqual(os.environ["U2NET_HOME"], str(root / "u2net"))
            before = os.environ["PATH"]
            studio_runtime.use_bundled_tools(root)
            self.assertEqual(os.environ["PATH"], before)

    def test_nothing_changes_without_bundled_files_or_from_source(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ):
            before = dict(os.environ)
            studio_runtime.use_bundled_tools(Path(temp))
            studio_runtime.use_bundled_tools()
            self.assertEqual(dict(os.environ), before)


class EntryPointTests(unittest.TestCase):
    def test_internal_switch_dispatches_to_glyph_engine_without_gui(self):
        calls = []

        def engine_main(argv):
            calls.append(list(argv))
            return 0

        fake_engine = types.SimpleNamespace(main=engine_main)
        fake_gui = types.SimpleNamespace(main=mock.Mock(side_effect=AssertionError("GUI loaded")))
        with mock.patch.dict(
            sys.modules, {"ascii_reel": fake_engine, "ascii_gui": fake_gui},
        ):
            code = studio_entry.main([
                studio_runtime.RENDER_SWITCH, "glyph", "photo.jpg", "--bg", "key",
            ])
        self.assertEqual(code, 0)
        self.assertEqual(calls, [["photo.jpg", "--bg", "key"]])
        fake_gui.main.assert_not_called()

    def test_normal_launch_passes_program_name_and_arguments_to_gui(self):
        calls = []

        def gui_main(argv):
            calls.append(list(argv))
            return 7

        fake_gui = types.SimpleNamespace(main=gui_main)
        with mock.patch.dict(sys.modules, {"ascii_gui": fake_gui}):
            code = studio_entry.main(["photo.jpg", "--example"])
        self.assertEqual(code, 7)
        self.assertEqual(calls, [[sys.argv[0], "photo.jpg", "--example"]])

    def test_unknown_internal_renderer_is_rejected(self):
        with mock.patch("sys.stderr"):
            code = studio_entry.main([studio_runtime.RENDER_SWITCH, "unknown"])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
