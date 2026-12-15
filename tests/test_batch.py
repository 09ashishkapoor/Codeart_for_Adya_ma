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


if __name__ == "__main__":
    unittest.main()
