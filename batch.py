"""Sequential, cancellable batch rendering with a JSON/CSV manifest.

The GUI is a thin launcher: it validates a queue through
``ascii_gui.plan_batch_items`` and hands the resulting frozen ``BatchItem``
records to :func:`run_batch` on a worker thread.  Nothing here imports Tk, and
``ascii_gui`` is imported lazily so the GUI can import this module in turn.
"""

from __future__ import annotations

import csv
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from studio_common import StudioError, cleanup_temporary_videos, write_json_atomic

BASE = Path(__file__).resolve().parent
LOG_TAIL_LINES = 20
CANCEL_POLL_SECONDS = 0.05
TERMINATE_GRACE_SECONDS = 5.0
MANIFEST_JSON = "manifest.json"
MANIFEST_CSV = "manifest.csv"

_CSV_COLUMNS = (
    "index", "image", "output", "style", "seconds", "status",
    "exit_code", "elapsed_seconds", "log_tail",
)
_STATUSES = ("ok", "failed", "cancelled", "skipped")


@dataclass(frozen=True)
class BatchItem:
    """One queued render: a frozen, cwd-independent command and its metadata."""

    image: Path
    output: Path
    command: tuple[str, ...]
    style: str
    seconds: float


def run_batch(items, *, manifest_dir, cancel_event=None, on_start=None,
              on_finish=None, popen_kwargs=None, terminate=None):
    """Run ``items`` sequentially, returning one record per item.

    ``on_start(index, item)`` fires before a process is spawned and
    ``on_finish(index, record)`` after an item finishes or is skipped, both on
    the calling thread.  Cancellation is observed every 50 ms; the running
    process tree is terminated and the remaining items are recorded as
    ``skipped``.  ``manifest.json`` and ``manifest.csv`` are always written to
    ``manifest_dir``, even when an item or callback raises.
    """

    import ascii_gui  # lazy: ascii_gui imports batch inside its dialog opener

    items = list(items)
    cancel_event = cancel_event or threading.Event()
    terminate = terminate or ascii_gui.terminate_process_tree
    spawn_kwargs = ascii_gui.renderer_popen_kwargs(cwd=BASE)
    if popen_kwargs is not None:
        extra = popen_kwargs() if callable(popen_kwargs) else dict(popen_kwargs)
        spawn_kwargs.update(extra)

    records = []
    try:
        for index, item in enumerate(items):
            if cancel_event.is_set():
                record = _skipped_record(index, item)
            else:
                if on_start is not None:
                    on_start(index, item)
                record = _run_item(index, item, cancel_event, spawn_kwargs, terminate)
            records.append(record)
            if on_finish is not None:
                on_finish(index, record)
        return records
    finally:
        _write_manifest(manifest_dir, records)


def _base_record(index, item, status, *, exit_code, elapsed, log_tail):
    return {
        "index": index,
        "image": Path(item.image).name,
        "output": Path(item.output).name,
        "style": item.style,
        "seconds": float(item.seconds),
        "status": status,
        "exit_code": exit_code,
        "elapsed_seconds": round(float(elapsed), 3),
        "log_tail": list(log_tail),
    }


def _skipped_record(index, item):
    return _base_record(index, item, "skipped", exit_code=None, elapsed=0.0,
                        log_tail=())


def _read_lines(stream, tail, lock):
    """Drain a merged stdout/stderr pipe into a bounded tail until EOF."""
    if stream is None:
        return
    try:
        for line in stream:
            text = line.rstrip("\r\n")
            if not text:
                continue
            with lock:
                tail.append(text)
    except (OSError, ValueError):
        pass
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass


def _cleanup(output):
    try:
        cleanup_temporary_videos(output)
    except Exception:
        pass


def _run_item(index, item, cancel_event, spawn_kwargs, terminate):
    """Spawn one renderer, poll for cancellation, and classify the outcome."""
    started = time.monotonic()
    tail = deque(maxlen=LOG_TAIL_LINES)
    lock = threading.Lock()
    output = Path(item.output)
    proc = None
    cancelled = False
    error = None

    try:
        proc = subprocess.Popen(list(item.command), **spawn_kwargs)
    except (OSError, ValueError) as exc:
        error = " ".join(str(exc).split()) or exc.__class__.__name__
        with lock:
            tail.append(f"could not start renderer: {error}")

    if proc is not None:
        reader = threading.Thread(
            target=_read_lines, args=(proc.stdout, tail, lock), daemon=True,
        )
        reader.start()
        try:
            while proc.poll() is None:
                if cancel_event.is_set():
                    cancelled = True
                    try:
                        terminate(proc)
                    except Exception as exc:
                        error = " ".join(str(exc).split()) or exc.__class__.__name__
                    break
                cancel_event.wait(CANCEL_POLL_SECONDS)
        finally:
            reader.join(timeout=2.0)
        if proc.poll() is None:
            try:
                proc.wait(timeout=TERMINATE_GRACE_SECONDS)
            except (subprocess.TimeoutExpired, OSError):
                pass

    exit_code = proc.poll() if proc is not None else None
    elapsed = time.monotonic() - started
    with lock:
        snapshot = list(tail)

    if cancelled:
        status = "cancelled"
    elif error is not None or exit_code != 0:
        status = "failed"
    elif not output.is_file():
        status = "failed"
        error = f"renderer finished without creating {output.name}"
        snapshot.append(error)
    else:
        status = "ok"

    if error is not None and not any(error == line for line in snapshot):
        snapshot.append(error)
    if status != "ok":
        _cleanup(output)
    return _base_record(index, item, status, exit_code=exit_code,
                        elapsed=elapsed, log_tail=snapshot)


def _summary(records):
    counts = {status: 0 for status in _STATUSES}
    for record in records:
        status = record.get("status")
        if status in counts:
            counts[status] += 1
    return {
        "total": len(records),
        "succeeded": counts["ok"],
        "failed": counts["failed"],
        "cancelled": counts["cancelled"],
        "skipped": counts["skipped"],
    }


def _write_manifest(manifest_dir, records):
    directory = Path(manifest_dir)
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StudioError(f"cannot create manifest folder: {exc}") from exc

    write_json_atomic(
        directory / MANIFEST_JSON, {"summary": _summary(records), "items": records},
    )
    try:
        with open(directory / MANIFEST_CSV, "w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(_CSV_COLUMNS)
            for record in records:
                writer.writerow([
                    record["index"],
                    record["image"],
                    record["output"],
                    record["style"],
                    record["seconds"],
                    record["status"],
                    "" if record["exit_code"] is None else record["exit_code"],
                    record["elapsed_seconds"],
                    " | ".join(record["log_tail"]),
                ])
    except OSError as exc:
        raise StudioError(f"cannot write manifest CSV: {exc}") from exc


__all__ = ["BatchItem", "run_batch", "LOG_TAIL_LINES", "MANIFEST_JSON", "MANIFEST_CSV"]
