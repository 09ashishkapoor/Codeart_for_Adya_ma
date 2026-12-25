"""Headless tests for sequential batch rendering and its manifest."""

from __future__ import annotations

import csv
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import batch
from studio_common import StudioError, require_ffmpeg

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ascii_reel.py"
PYTHON = sys.executable


def skip_without_ffmpeg(testcase):
    try:
        require_ffmpeg()
    except StudioError as exc:
        testcase.skipTest(f"ffmpeg/libx264 unavailable: {exc}")


def write_image(path, index):
    """A deterministic 360x640 portrait-ish synthetic source."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (360, 640), (10 + index * 7, 8, 20 + index * 5))
    px = image.load()
    for y in range(0, 640, 4):
        for x in range(0, 360, 4):
            edge = 1 if (x - 180) ** 2 + (y - 300) ** 2 < 120 * 120 else 0
            px[x, y] = (min(255, 40 + y // 4 + index * 10), 30 + edge * 120, 60)
    image.save(path)
    return path


def glyph_command(image, output):
    return (
        PYTHON, str(SCRIPT), str(image),
        "--frames", "1", "--seconds", "1", "--bg", "key",
        "-o", str(output),
    )


def glyph_item(image, output):
    return batch.BatchItem(
        image=Path(image), output=Path(output),
        command=glyph_command(image, output), style="glyph", seconds=1.0,
    )


def writer_command(output, payload=b"mp4"):
    """A cheap stand-in renderer that just creates the expected output file."""
    return (
        PYTHON, "-c",
        "from pathlib import Path; "
        f"p = Path({str(output)!r}); p.parent.mkdir(parents=True, exist_ok=True); "
        f"p.write_bytes({payload!r})",
    )


class BatchTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.out = self.root / "out"

    def tearDown(self):
        self.temp.cleanup()

    def manifest(self):
        return json.loads((self.out / batch.MANIFEST_JSON).read_text(encoding="utf-8"))

    def csv_rows(self):
        with open(self.out / batch.MANIFEST_CSV, encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))


class RealRenderBatchTests(BatchTestCase):
    def test_five_images_render_and_manifest_records_all_ok(self):
        skip_without_ffmpeg(self)
        images = [write_image(self.root / f"photo_{index}.jpg", index)
                  for index in range(5)]
        items = [glyph_item(image, self.out / f"photo_{index}.mp4")
                 for index, image in enumerate(images)]

        records = batch.run_batch(items, manifest_dir=self.out)

        self.assertEqual([record["status"] for record in records], ["ok"] * 5)
        for record in records:
            output = self.out / record["output"]
            self.assertTrue(output.is_file())
            self.assertGreater(output.stat().st_size, 0)
            self.assertEqual(output.read_bytes()[4:8], b"ftyp")
            self.assertEqual(record["style"], "glyph")
            self.assertEqual(record["seconds"], 1.0)
            self.assertEqual(record["exit_code"], 0)
            self.assertGreaterEqual(record["elapsed_seconds"], 0.0)
            self.assertLessEqual(len(record["log_tail"]), batch.LOG_TAIL_LINES)

        manifest = self.manifest()
        self.assertEqual(manifest["summary"], {
            "total": 5, "succeeded": 5, "failed": 0, "cancelled": 0, "skipped": 0,
        })
        self.assertEqual(len(manifest["items"]), 5)
        self.assertEqual([item["image"] for item in manifest["items"]],
                         [f"photo_{index}.jpg" for index in range(5)])
        rows = self.csv_rows()
        self.assertEqual(len(rows), 5)
        self.assertEqual({row["status"] for row in rows}, {"ok"})

    def test_missing_source_fails_only_that_item_and_cleans_temp(self):
        skip_without_ffmpeg(self)
        image = write_image(self.root / "good.jpg", 1)
        missing = self.root / "missing.jpg"
        bad_output = self.out / "missing.mp4"
        good_output = self.out / "good.mp4"
        self.out.mkdir()
        leftover = self.out / f".missing.{'a' * 32}.tmp.mp4"
        leftover.write_bytes(b"partial")

        records = batch.run_batch(
            [glyph_item(missing, bad_output), glyph_item(image, good_output)],
            manifest_dir=self.out,
        )

        self.assertEqual([record["status"] for record in records], ["failed", "ok"])
        self.assertNotEqual(records[0]["exit_code"], 0)
        self.assertTrue(records[0]["log_tail"])
        self.assertFalse(bad_output.exists())
        self.assertFalse(leftover.exists())
        self.assertTrue(good_output.is_file())
        manifest = self.manifest()
        self.assertEqual(manifest["summary"]["failed"], 1)
        self.assertEqual(manifest["summary"]["succeeded"], 1)

    def test_cancellation_terminates_running_item_and_skips_the_rest(self):
        sleeper_output = self.out / "sleeper.mp4"
        later_output = self.out / "later.mp4"
        sleeper = batch.BatchItem(
            image=self.root / "a.jpg", output=sleeper_output,
            command=(PYTHON, "-c", "import time; time.sleep(60)"),
            style="glyph", seconds=1.0,
        )
        later = batch.BatchItem(
            image=self.root / "b.jpg", output=later_output,
            command=writer_command(later_output), style="glyph", seconds=1.0,
        )
        event = threading.Event()
        timer = threading.Timer(0.4, event.set)
        started = time.monotonic()
        timer.start()
        try:
            records = batch.run_batch(
                [sleeper, later], manifest_dir=self.out, cancel_event=event,
            )
        finally:
            timer.cancel()

        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 20)
        self.assertEqual([record["status"] for record in records],
                         ["cancelled", "skipped"])
        self.assertFalse(later_output.exists())
        manifest = self.manifest()
        self.assertEqual(manifest["summary"]["cancelled"], 1)
        self.assertEqual(manifest["summary"]["skipped"], 1)

    def test_manifest_is_written_even_for_an_empty_queue(self):
        records = batch.run_batch([], manifest_dir=self.out)
        self.assertEqual(records, [])
        self.assertEqual(self.manifest()["summary"], {
            "total": 0, "succeeded": 0, "failed": 0, "cancelled": 0, "skipped": 0,
        })
        self.assertEqual(self.csv_rows(), [])


class BatchCallbackTests(BatchTestCase):
    def test_callbacks_receive_indices_and_records_in_order(self):
        first_output = self.out / "first.mp4"
        second_output = self.out / "second.mp4"
        items = [
            batch.BatchItem(
                image=self.root / "one.jpg", output=first_output,
                command=writer_command(first_output), style="glyph", seconds=2.5,
            ),
            batch.BatchItem(
                image=self.root / "two.jpg", output=second_output,
                command=writer_command(second_output), style="glyph", seconds=2.5,
            ),
        ]
        started, finished = [], []
        records = batch.run_batch(
            items, manifest_dir=self.out,
            on_start=lambda index, item: started.append((index, item.output.name)),
            on_finish=lambda index, record: finished.append((index, record["status"])),
        )
        self.assertEqual(started, [(0, "first.mp4"), (1, "second.mp4")])
        self.assertEqual(finished, [(0, "ok"), (1, "ok")])
        self.assertEqual([record["status"] for record in records], ["ok", "ok"])
        self.assertEqual([record["index"] for record in records], [0, 1])

    def test_pre_set_cancellation_skips_without_starting_callbacks(self):
        output = self.out / "never.mp4"
        item = batch.BatchItem(
            image=self.root / "one.jpg", output=output,
            command=writer_command(output), style="glyph", seconds=2.5,
        )
        event = threading.Event()
        event.set()
        started, finished = [], []
        records = batch.run_batch(
            [item, item], manifest_dir=self.out, cancel_event=event,
            on_start=lambda index, _item: started.append(index),
            on_finish=lambda index, record: finished.append((index, record["status"])),
        )
        self.assertEqual(started, [])
        self.assertEqual(finished, [(0, "skipped"), (1, "skipped")])
        self.assertFalse(output.exists())
        self.assertEqual([record["status"] for record in records],
                         ["skipped", "skipped"])


class BatchRetryTests(BatchTestCase):
    def test_previous_ok_items_are_kept_and_the_rest_rerun(self):
        marker = self.root / "ready"
        output = self.out / "b.mp4"
        # Fails until the marker exists, like a render whose cause was fixed.
        script = (f"import pathlib,sys\nif not pathlib.Path({str(marker)!r}).exists():"
                  f" sys.exit(3)\npathlib.Path({str(output)!r}).write_bytes(b'x')")
        good = self.out / "a.mp4"
        items = [
            batch.BatchItem(self.root / "a.jpg", good, (
                sys.executable, "-c",
                f"import pathlib; pathlib.Path({str(good)!r}).open('ab').write(b'x')"),
                "glyph", 1.0, "neon"),
            batch.BatchItem(self.root / "b.jpg", output,
                            (sys.executable, "-c", script), "glyph", 1.0, "xerox"),
        ]
        self.out.mkdir()
        first = batch.run_batch(items, manifest_dir=self.out)
        self.assertEqual([r["status"] for r in first], ["ok", "failed"])
        marker.touch()
        started = []
        second = batch.run_batch(items, manifest_dir=self.out, previous=first,
                                 on_start=lambda index, item: started.append(index))
        self.assertEqual(started, [1])
        self.assertEqual([r["status"] for r in second], ["ok", "ok"])
        self.assertEqual(good.read_bytes(), b"x")  # not rendered twice
        self.assertEqual([i["look"] for i in self.manifest()["items"]],
                         ["neon", "xerox"])


class BatchFileRemovalTests(BatchTestCase):
    def test_failed_command_does_not_stop_a_following_cheap_item(self):
        bad = batch.BatchItem(
            image=self.root / "missing.jpg", output=self.out / "missing.mp4",
            command=(PYTHON, "-c", "raise SystemExit(3)"),
            style="glyph", seconds=1.0,
        )
        good_output = self.out / "good.mp4"
        good = batch.BatchItem(
            image=self.root / "good.jpg", output=good_output,
            command=writer_command(good_output), style="glyph", seconds=1.0,
        )
        records = batch.run_batch([bad, good], manifest_dir=self.out)
        self.assertEqual(records[0]["status"], "failed")
        self.assertEqual(records[0]["exit_code"], 3)
        self.assertEqual(records[1]["status"], "ok")
        self.assertTrue(good_output.is_file())


class BatchCpuCapGuardTests(BatchTestCase):
    def test_non_windows_platform_skips_job_setup(self):
        class FakeProc:
            pid = 12345

        for platform in ("linux", "darwin"):
            with mock.patch.object(
                batch, "_create_capped_job",
                side_effect=AssertionError("job setup must be skipped"),
            ):
                self.assertEqual(
                    batch._apply_batch_cpu_cap(FakeProc(), platform=platform),
                    (None, None),
                )


@unittest.skipUnless(sys.platform == "win32", "Windows job objects only")
class BatchCpuCapWindowsTests(BatchTestCase):
    def _api(self):
        return batch._win32_job_api()

    def _close_handle_result(self, handle):
        api = self._api()
        ctypes = api["ctypes"]
        ctypes.set_last_error(0)
        closed = api["kernel32"].CloseHandle(handle)
        return bool(closed), ctypes.get_last_error()

    def _is_process_in_job(self, job, pid):
        from ctypes import wintypes

        api = self._api()
        ctypes = api["ctypes"]
        kernel32 = api["kernel32"]
        kernel32.IsProcessInJob.argtypes = [
            wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL),
        ]
        kernel32.IsProcessInJob.restype = wintypes.BOOL
        process = kernel32.OpenProcess(0x1000, False, pid)
        self.assertTrue(process, f"OpenProcess failed for pid {pid}")
        try:
            result = wintypes.BOOL(0)
            ok = kernel32.IsProcessInJob(process, job, ctypes.byref(result))
            self.assertTrue(ok, "IsProcessInJob failed")
            return bool(result.value)
        finally:
            kernel32.CloseHandle(process)

    def _handle_is_valid(self, handle):
        from ctypes import wintypes

        api = self._api()
        ctypes = api["ctypes"]
        kernel32 = api["kernel32"]
        kernel32.GetHandleInformation.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.GetHandleInformation.restype = wintypes.BOOL
        flags = wintypes.DWORD(0)
        return bool(kernel32.GetHandleInformation(handle, ctypes.byref(flags)))

    def test_create_capped_job_sets_enable_and_hard_cap_with_30_percent(self):
        self.assertEqual(batch.BATCH_CPU_LIMIT_PERCENT, 30)
        job = batch._create_capped_job()
        try:
            flags, rate = batch._query_cpu_cap(job)
        finally:
            batch._close_cpu_cap_job(job)
        self.assertEqual(flags, 0x1 | 0x4)
        self.assertEqual(rate, 3000)
        closed, error = self._close_handle_result(job)
        self.assertFalse(closed)
        self.assertEqual(error, 6)  # ERROR_INVALID_HANDLE: handle was released

    def test_cpu_limit_is_clamped_and_can_be_changed_or_lifted(self):
        self.assertEqual(batch._cpu_percent(None), 30)
        self.assertEqual(batch._cpu_percent(lambda: 10), 10)
        self.assertEqual(batch._cpu_percent(1), 5)
        self.assertEqual(batch._cpu_percent(250), 100)
        job = batch._create_capped_job(10)
        try:
            self.assertEqual(batch._query_cpu_cap(job), (0x1 | 0x4, 1000))
            batch._set_job_cpu_cap(job, 60)
            self.assertEqual(batch._query_cpu_cap(job), (0x1 | 0x4, 6000))
            batch._set_job_cpu_cap(job, 100)
            self.assertEqual(batch._query_cpu_cap(job)[0], 0)
        finally:
            batch._close_cpu_cap_job(job)

    def test_batch_applies_a_limit_changed_while_an_item_runs(self):
        output = self.out / "live.mp4"
        item = batch.BatchItem(
            image=self.root / "a.jpg", output=output,
            command=(PYTHON, "-c",
                     "import time; from pathlib import Path; time.sleep(1.0); "
                     f"p = Path({str(output)!r}); p.parent.mkdir(exist_ok=True); "
                     "p.write_bytes(b'x')"),
            style="glyph", seconds=1.0,
        )
        calls = []

        def limit():
            calls.append(None)
            return 10 if len(calls) < 3 else 50

        with mock.patch.object(batch, "_set_job_cpu_cap",
                               wraps=batch._set_job_cpu_cap) as set_cap:
            records = batch.run_batch(
                [item], manifest_dir=self.out, cpu_limit=limit)

        self.assertEqual(records[0]["status"], "ok")
        self.assertEqual([call.args[1] for call in set_cap.call_args_list], [10, 50])

    def test_batch_assigns_child_and_grandchild_and_closes_job(self):
        output = self.out / "probe.mp4"
        pids_file = self.root / "pids.json"
        release_file = self.root / "release"
        child_code = (
            "import json, os, subprocess, sys, time\n"
            "from pathlib import Path\n"
            "grand = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
            f"pids_path = Path({str(pids_file)!r})\n"
            f"pids_tmp = Path({str(pids_file) + '.tmp'!r})\n"
            "pids_tmp.write_text(json.dumps("
            "{'child': os.getpid(), 'grandchild': grand.pid}), encoding='utf-8')\n"
            "os.replace(pids_tmp, pids_path)\n"
            f"release = Path({str(release_file)!r})\n"
            "deadline = time.monotonic() + 20\n"
            "while not release.exists() and time.monotonic() < deadline:\n"
            "    time.sleep(0.02)\n"
            "grand.kill(); grand.wait()\n"
            f"out = Path({str(output)!r}); out.parent.mkdir(parents=True, exist_ok=True); "
            "out.write_bytes(b'mp4')\n"
        )
        item = batch.BatchItem(
            image=self.root / "a.jpg", output=output,
            command=(PYTHON, "-c", child_code), style="glyph", seconds=1.0,
        )

        jobs, closed, closed_valid_after = [], [], []
        original_apply = batch._apply_batch_cpu_cap
        original_close = batch._close_cpu_cap_job

        def apply_spy(proc, **kwargs):
            job, warning = original_apply(proc, **kwargs)
            jobs.append(job)
            return job, warning

        def close_spy(handle):
            if handle:
                self.assertTrue(self._handle_is_valid(handle))
                closed.append(handle)
            original_close(handle)
            if handle:
                closed_valid_after.append(self._handle_is_valid(handle))

        records = []
        errors = []
        with mock.patch.object(batch, "_apply_batch_cpu_cap", side_effect=apply_spy), \
                mock.patch.object(batch, "_close_cpu_cap_job", side_effect=close_spy):
            def run():
                try:
                    records.extend(batch.run_batch([item], manifest_dir=self.out))
                except Exception as exc:  # pragma: no cover - surfaced below
                    errors.append(exc)

            worker = threading.Thread(target=run, daemon=True)
            worker.start()
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and not (jobs and pids_file.exists()):
                time.sleep(0.02)
            self.assertEqual(errors, [])
            self.assertTrue(jobs and jobs[0], "capped job was not created")
            self.assertTrue(pids_file.exists(), "child did not report pids")
            pids = json.loads(pids_file.read_text(encoding="utf-8"))

            job = jobs[0]
            flags, rate = batch._query_cpu_cap(job)
            self.assertEqual(flags, 0x1 | 0x4)
            self.assertEqual(rate, 3000)
            self.assertTrue(self._is_process_in_job(job, pids["child"]))
            self.assertTrue(self._is_process_in_job(job, pids["grandchild"]))
            release_file.write_text("go", encoding="utf-8")
            worker.join(timeout=20)

        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual([record["status"] for record in records], ["ok"])
        self.assertTrue(output.is_file())
        self.assertEqual(closed, jobs)
        self.assertEqual(closed_valid_after, [False])

    def test_create_failure_warns_in_log_tail_manifest_and_keeps_rendering(self):
        output = self.out / "warn.mp4"
        item = batch.BatchItem(
            image=self.root / "a.jpg", output=output,
            command=writer_command(output), style="glyph", seconds=1.0,
        )
        with mock.patch.object(
            batch, "_create_capped_job", side_effect=OSError("job objects unavailable"),
        ):
            records = batch.run_batch([item], manifest_dir=self.out)

        self.assertEqual(records[0]["status"], "ok")
        self.assertTrue(output.is_file())
        warnings = [line for line in records[0]["log_tail"]
                    if line.startswith(batch.CPU_CAP_WARNING_PREFIX)]
        self.assertEqual(len(warnings), 1)
        self.assertIn("30%", warnings[0])
        self.assertIn("job objects unavailable", warnings[0])
        self.assertIn(warnings[0], self.manifest()["items"][0]["log_tail"])
        self.assertIn(warnings[0], self.csv_rows()[0]["log_tail"])

    def test_cancel_path_closes_job_handle(self):
        output = self.out / "sleeper.mp4"
        item = batch.BatchItem(
            image=self.root / "a.jpg", output=output,
            command=(PYTHON, "-c", "import time; time.sleep(60)"),
            style="glyph", seconds=1.0,
        )
        jobs, closed, closed_valid_after = [], [], []
        original_apply = batch._apply_batch_cpu_cap
        original_close = batch._close_cpu_cap_job

        def apply_spy(proc, **kwargs):
            job, warning = original_apply(proc, **kwargs)
            jobs.append(job)
            return job, warning

        def close_spy(handle):
            if handle:
                self.assertTrue(self._handle_is_valid(handle))
                closed.append(handle)
            original_close(handle)
            if handle:
                closed_valid_after.append(self._handle_is_valid(handle))

        event = threading.Event()
        timer = threading.Timer(0.3, event.set)
        timer.start()
        try:
            with mock.patch.object(
                batch, "_apply_batch_cpu_cap", side_effect=apply_spy,
            ), mock.patch.object(
                batch, "_close_cpu_cap_job", side_effect=close_spy,
            ):
                records = batch.run_batch(
                    [item], manifest_dir=self.out, cancel_event=event,
                )
        finally:
            timer.cancel()

        self.assertEqual([record["status"] for record in records], ["cancelled"])
        self.assertEqual(len(jobs), 1)
        self.assertTrue(jobs[0])
        self.assertEqual(closed, jobs)
        self.assertEqual(closed_valid_after, [False])
        self.assertGreaterEqual(records[0]["elapsed_seconds"], 0.0)
        self.assertFalse(output.exists())

    def test_warning_survives_renderer_output_at_log_tail_limit(self):
        output = self.out / "noisy.mp4"
        line_count = batch.LOG_TAIL_LINES + 5
        code = (
            "from pathlib import Path\n"
            f"for i in range({line_count}):\n"
            "    print(f'noise {i}')\n"
            f"p = Path({str(output)!r})\n"
            "p.parent.mkdir(parents=True, exist_ok=True)\n"
            "p.write_bytes(b'mp4')\n"
        )
        item = batch.BatchItem(
            image=self.root / "a.jpg", output=output,
            command=(PYTHON, "-c", code), style="glyph", seconds=1.0,
        )
        with mock.patch.object(
            batch, "_create_capped_job", side_effect=OSError("cap unavailable"),
        ):
            records = batch.run_batch([item], manifest_dir=self.out)

        record = records[0]
        self.assertEqual(record["status"], "ok")
        self.assertTrue(output.is_file())
        warnings = [line for line in record["log_tail"]
                    if line.startswith(batch.CPU_CAP_WARNING_PREFIX)]
        self.assertEqual(len(warnings), 1)
        self.assertIn("cap unavailable", warnings[0])
        self.assertEqual(record["log_tail"][-1], warnings[0])
        self.assertLessEqual(len(record["log_tail"]), batch.LOG_TAIL_LINES)
        self.assertIn("noise 6", " | ".join(record["log_tail"]))

    def test_failure_with_warning_keeps_bound_and_both_lines(self):
        output = self.out / "missing_output.mp4"
        line_count = batch.LOG_TAIL_LINES + 5
        code = (
            f"for i in range({line_count}):\n"
            "    print(f'noise {i}')\n"
        )
        item = batch.BatchItem(
            image=self.root / "a.jpg", output=output,
            command=(PYTHON, "-c", code), style="glyph", seconds=1.0,
        )
        with mock.patch.object(
            batch, "_create_capped_job", side_effect=OSError("cap unavailable"),
        ):
            records = batch.run_batch([item], manifest_dir=self.out)

        record = records[0]
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["exit_code"], 0)
        self.assertLessEqual(len(record["log_tail"]), batch.LOG_TAIL_LINES)
        joined = " | ".join(record["log_tail"])
        self.assertIn(f"renderer finished without creating {output.name}", joined)
        self.assertIn(f"{batch.CPU_CAP_WARNING_PREFIX} 30% was not applied", joined)
        self.assertIn("cap unavailable", joined)
        self.assertNotIn("noise 0", joined)
        self.assertIn(f"noise {line_count - 1}", joined)

    def test_popen_failure_logs_single_error_and_skips_job_setup(self):
        output = self.out / "never.mp4"
        item = batch.BatchItem(
            image=self.root / "a.jpg", output=output,
            command=(str(self.root / "no-such-renderer.exe"),),
            style="glyph", seconds=1.0,
        )
        with mock.patch.object(batch, "_apply_batch_cpu_cap") as apply_cap:
            records = batch.run_batch([item], manifest_dir=self.out)

        record = records[0]
        self.assertEqual(record["status"], "failed")
        self.assertIsNone(record["exit_code"])
        apply_cap.assert_not_called()
        self.assertEqual(len(record["log_tail"]), 1)
        self.assertTrue(
            record["log_tail"][0].startswith("could not start renderer: "),
            record["log_tail"],
        )
        self.assertLessEqual(len(record["log_tail"]), batch.LOG_TAIL_LINES)
        self.assertFalse(output.exists())

    def test_assign_failure_warns_and_closes_created_job(self):
        output = self.out / "assign.mp4"
        item = batch.BatchItem(
            image=self.root / "a.jpg", output=output,
            command=writer_command(output), style="glyph", seconds=1.0,
        )
        closed, closed_valid_after = [], []
        original_close = batch._close_cpu_cap_job

        def close_spy(handle):
            if handle:
                self.assertTrue(self._handle_is_valid(handle))
                closed.append(handle)
            original_close(handle)
            if handle:
                closed_valid_after.append(self._handle_is_valid(handle))

        with mock.patch.object(
            batch, "_assign_process_to_job",
            side_effect=PermissionError("access denied"),
        ), mock.patch.object(batch, "_close_cpu_cap_job", side_effect=close_spy):
            records = batch.run_batch([item], manifest_dir=self.out)

        self.assertEqual(records[0]["status"], "ok")
        self.assertTrue(output.is_file())
        self.assertTrue(any(
            line.startswith(batch.CPU_CAP_WARNING_PREFIX) and "access denied" in line
            for line in records[0]["log_tail"]
        ))
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed_valid_after, [False])


if __name__ == "__main__":
    unittest.main()
