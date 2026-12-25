"""Sequential, cancellable batch rendering with a JSON/CSV manifest.

The GUI is a thin launcher: it validates a queue through
``ascii_gui.plan_batch_items`` and hands the resulting frozen ``BatchItem``
records to :func:`run_batch` on a worker thread.  Nothing here imports Tk, and
``ascii_gui`` is imported lazily so the GUI can import this module in turn.
"""

from __future__ import annotations

import csv
import subprocess
import sys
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

# Batch-only ceiling: the renderer and every descendant (ffmpeg) share a
# Windows Job Object hard cap of this percentage of total machine CPU.  This is
# the default; callers may pass their own limit, and 100 means uncapped.
BATCH_CPU_LIMIT_PERCENT = 30
MIN_CPU_LIMIT_PERCENT = 5
CPU_CAP_WARNING_PREFIX = "warning: batch CPU cap"

# JobObjectCpuRateControlInformation (15): ControlFlags ENABLE|HARD_CAP and
# CpuRate in hundredths of a percent of total processor cycles (30% -> 3000).
_JOB_OBJECT_CPU_RATE_CONTROL_INFORMATION_CLASS = 15
_JOB_OBJECT_CPU_RATE_CONTROL_ENABLE = 0x1
_JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP = 0x4
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_TERMINATE = 0x0001

_WIN32_JOB_API = None

_CSV_COLUMNS = (
    "index", "image", "output", "style", "look", "seconds", "status",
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
    look: str = "default"


def run_batch(items, *, manifest_dir, cancel_event=None, on_start=None,
              on_finish=None, popen_kwargs=None, terminate=None, cpu_limit=None,
              previous=None):
    """Run ``items`` sequentially, returning one record per item.

    ``on_start(index, item)`` fires before a process is spawned and
    ``on_finish(index, record)`` after an item finishes or is skipped, both on
    the calling thread.  Cancellation is observed every 50 ms; the running
    process tree is terminated and the remaining items are recorded as
    ``skipped``.  ``manifest.json`` and ``manifest.csv`` are always written to
    ``manifest_dir``, even when an item or callback raises.

    ``cpu_limit`` is a percentage of total machine CPU, or a callable returning
    one; a callable is re-read while rendering, so the limit can change live.

    ``previous`` holds the records of an earlier run of the same ``items``.
    Items that were ``ok`` then are kept as they are, so only the rest render,
    and the manifest still describes the whole queue.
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
            if previous and previous[index]["status"] == "ok":
                records.append(previous[index])
                continue
            if cancel_event.is_set():
                record = _skipped_record(index, item)
            else:
                if on_start is not None:
                    on_start(index, item)
                record = _run_item(
                    index, item, cancel_event, spawn_kwargs, terminate, cpu_limit)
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
        "look": item.look,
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


def _format_error(exc):
    return " ".join(str(exc).split()) or exc.__class__.__name__


def _win32_job_api():
    """Bind kernel32 job-object calls with explicit signatures (cached)."""
    global _WIN32_JOB_API
    if _WIN32_JOB_API is not None:
        return _WIN32_JOB_API
    import ctypes
    from ctypes import wintypes

    class CpuRateControlInformation(ctypes.Structure):
        # Win32 union { DWORD CpuRate; DWORD Weight; } shares one DWORD.
        _fields_ = [
            ("ControlFlags", wintypes.DWORD),
            ("CpuRate", wintypes.DWORD),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    ]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryInformationJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    _WIN32_JOB_API = {
        "ctypes": ctypes,
        "kernel32": kernel32,
        "info": CpuRateControlInformation,
        "dword": wintypes.DWORD,
    }
    return _WIN32_JOB_API


def _cpu_percent(cpu_limit):
    """Resolve a limit (number, callable or None) to a whole percentage."""
    value = cpu_limit() if callable(cpu_limit) else cpu_limit
    if value is None:
        return BATCH_CPU_LIMIT_PERCENT
    return max(MIN_CPU_LIMIT_PERCENT, min(100, int(value)))


def _set_job_cpu_cap(job, percent):
    """Hard-cap ``job`` to ``percent`` of the machine; 100 lifts the cap."""
    api = _win32_job_api()
    ctypes = api["ctypes"]
    info = api["info"]()
    if percent < 100:
        info.ControlFlags = (
            _JOB_OBJECT_CPU_RATE_CONTROL_ENABLE
            | _JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP
        )
        info.CpuRate = int(percent) * 100
    if not api["kernel32"].SetInformationJobObject(
        job, _JOB_OBJECT_CPU_RATE_CONTROL_INFORMATION_CLASS,
        ctypes.byref(info), ctypes.sizeof(info),
    ):
        raise ctypes.WinError(ctypes.get_last_error())


def _create_capped_job(percent=BATCH_CPU_LIMIT_PERCENT):
    """Create a Job Object limited to ``percent`` of the machine."""
    api = _win32_job_api()
    ctypes = api["ctypes"]
    kernel32 = api["kernel32"]
    handle = kernel32.CreateJobObjectW(None, None)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if percent < 100:  # a new job is already uncapped
            _set_job_cpu_cap(handle, percent)
    except BaseException:
        kernel32.CloseHandle(handle)
        raise
    return handle


def _query_cpu_cap(job=None):
    """Return ``(ControlFlags, CpuRate)`` for ``job`` (None = caller's job)."""
    api = _win32_job_api()
    ctypes = api["ctypes"]
    kernel32 = api["kernel32"]
    info = api["info"]()
    returned = api["dword"](0)
    if not kernel32.QueryInformationJobObject(
        job, _JOB_OBJECT_CPU_RATE_CONTROL_INFORMATION_CLASS,
        ctypes.byref(info), ctypes.sizeof(info), ctypes.byref(returned),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    return int(info.ControlFlags), int(info.CpuRate)


def _assign_process_to_job(job, pid):
    api = _win32_job_api()
    ctypes = api["ctypes"]
    kernel32 = api["kernel32"]
    process = kernel32.OpenProcess(
        _PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, int(pid),
    )
    if not process:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not kernel32.AssignProcessToJobObject(job, process):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.CloseHandle(process)


def _close_cpu_cap_job(handle):
    if not handle:
        return
    try:
        _win32_job_api()["kernel32"].CloseHandle(handle)
    except Exception:
        pass


def _apply_batch_cpu_cap(proc, *, platform=None, percent=BATCH_CPU_LIMIT_PERCENT):
    """Attach a freshly spawned renderer to a hard-capped job object.

    Returns ``(job_handle, warning)``.  Non-Windows is a no-op ``(None, None)``.
    On Windows the job is assigned immediately after Popen; a suspended-start
    handshake would shrink the small interpreter-startup window before the
    assignment lands, but the renderer does not saturate CPU during imports or
    decode, so immediate assignment keeps the shared Popen contract simple.
    Descendants (ffmpeg) inherit job membership automatically.
    """
    platform = platform or sys.platform
    if platform != "win32":
        return None, None
    try:
        job = _create_capped_job(percent)
    except Exception as exc:
        return None, (
            f"{CPU_CAP_WARNING_PREFIX} {percent}% was not applied: "
            f"could not create job object: {_format_error(exc)}"
        )
    try:
        _assign_process_to_job(job, proc.pid)
    except Exception as exc:
        _close_cpu_cap_job(job)
        return None, (
            f"{CPU_CAP_WARNING_PREFIX} {percent}% was not applied: "
            f"could not assign renderer: {_format_error(exc)}"
        )
    return job, None


def _run_item(index, item, cancel_event, spawn_kwargs, terminate, cpu_limit=None):
    """Spawn one renderer, poll for cancellation, and classify the outcome."""
    started = time.monotonic()
    tail = deque(maxlen=LOG_TAIL_LINES)
    lock = threading.Lock()
    output = Path(item.output)
    proc = None
    cancelled = False
    error = None
    error_in_tail = False
    warnings = []

    try:
        proc = subprocess.Popen(list(item.command), **spawn_kwargs)
    except (OSError, ValueError) as exc:
        error = " ".join(str(exc).split()) or exc.__class__.__name__
        error_in_tail = True
        with lock:
            tail.append(f"could not start renderer: {error}")

    if proc is not None:
        percent = _cpu_percent(cpu_limit)
        job, warning = _apply_batch_cpu_cap(proc, percent=percent)
        if warning:
            warnings.append(warning)
        try:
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
                    wanted = _cpu_percent(cpu_limit)
                    if job and wanted != percent:
                        percent = wanted
                        try:
                            _set_job_cpu_cap(job, percent)
                        except Exception as exc:
                            warnings.append(
                                f"{CPU_CAP_WARNING_PREFIX} {percent}% was not "
                                f"applied: {_format_error(exc)}")
                    cancel_event.wait(CANCEL_POLL_SECONDS)
            finally:
                reader.join(timeout=2.0)
            if proc.poll() is None:
                try:
                    proc.wait(timeout=TERMINATE_GRACE_SECONDS)
                except (subprocess.TimeoutExpired, OSError):
                    pass
        finally:
            _close_cpu_cap_job(job)

    exit_code = proc.poll() if proc is not None else None
    elapsed = time.monotonic() - started
    with lock:
        snapshot = list(tail)
    snapshot.extend(warnings)

    if cancelled:
        status = "cancelled"
    elif error is not None or exit_code != 0:
        status = "failed"
    elif not output.is_file():
        status = "failed"
        error = f"renderer finished without creating {output.name}"
    else:
        status = "ok"

    if (error is not None and not error_in_tail
            and not any(error == line for line in snapshot)):
        snapshot.append(error)
    # Enforce the bound after every append so warnings and the final error
    # survive while the oldest renderer lines are dropped first.
    snapshot = snapshot[-LOG_TAIL_LINES:]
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
                    record["look"],
                    record["seconds"],
                    record["status"],
                    "" if record["exit_code"] is None else record["exit_code"],
                    record["elapsed_seconds"],
                    " | ".join(record["log_tail"]),
                ])
    except OSError as exc:
        raise StudioError(f"cannot write manifest CSV: {exc}") from exc


__all__ = [
    "BatchItem", "run_batch", "BATCH_CPU_LIMIT_PERCENT", "CPU_CAP_WARNING_PREFIX",
    "LOG_TAIL_LINES", "MANIFEST_JSON", "MANIFEST_CSV",
]
