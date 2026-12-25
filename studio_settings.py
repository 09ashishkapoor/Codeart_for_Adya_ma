"""Tiny, failure-safe preferences for the ASCII Reel Studio GUI.

Preferences live in ``~/.ascii_reel_studio.json`` (version 1) and only remember
the last output folder and the recent source images.  Loading never raises:
a missing, unreadable, or corrupt file simply yields the defaults.  Saving is
atomic and reports a :class:`studio_common.StudioError` on failure.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from studio_common import StudioError, write_json_atomic

SETTINGS_VERSION = 1
SETTINGS_NAME = ".ascii_reel_studio.json"
MAX_RECENT = 12
DEFAULT_BATCH_CPU = 30
#: The look a first launch opens with.
DEFAULT_PRESET = "living-color"


def _defaults():
    return {"version": SETTINGS_VERSION, "out": "", "recent": [],
            "batch_cpu": DEFAULT_BATCH_CPU, "preset": DEFAULT_PRESET, "mixes": {}}


def _path(path=None):
    return Path(path) if path is not None else Path.home() / SETTINGS_NAME


def _clean_recent(values):
    """Dedupe case-insensitively on the host, newest first, capped at MAX_RECENT."""
    seen = set()
    recent = []
    for value in values:
        if not isinstance(value, str):
            continue
        text = value.strip()
        if not text:
            continue
        key = os.path.normcase(text)
        if key in seen:
            continue
        seen.add(key)
        recent.append(text)
        if len(recent) >= MAX_RECENT:
            break
    return recent


def _clean_mixes(values):
    """Keep named, non-empty lists of look names."""
    mixes = {}
    for name, looks in values.items():
        looks = [look for look in looks if isinstance(look, str) and look.strip()] \
            if isinstance(looks, (list, tuple)) else []
        if isinstance(name, str) and name.strip() and looks:
            mixes[name.strip()] = looks
    return mixes


def _sanitize(raw):
    settings = _defaults()
    if not isinstance(raw, dict):
        return settings
    version = raw.get("version", SETTINGS_VERSION)
    if isinstance(version, bool) or not isinstance(version, int):
        return settings
    if version != SETTINGS_VERSION:
        return settings
    out = raw.get("out")
    if isinstance(out, str):
        settings["out"] = out.strip()
    recent = raw.get("recent")
    if isinstance(recent, (list, tuple)):
        settings["recent"] = _clean_recent(recent)
    cpu = raw.get("batch_cpu")
    if isinstance(cpu, int) and not isinstance(cpu, bool) and 5 <= cpu <= 100:
        settings["batch_cpu"] = cpu
    preset = raw.get("preset")
    if isinstance(preset, str) and preset.strip():
        settings["preset"] = preset.strip()
    mixes = raw.get("mixes")
    if isinstance(mixes, dict):
        settings["mixes"] = _clean_mixes(mixes)
    return settings


def load_settings(path=None):
    """Return sanitized preferences; missing/corrupt files yield defaults."""
    settings_path = _path(path)
    try:
        raw = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _defaults()
    return _sanitize(raw)


def save_settings(settings, path=None):
    """Atomically persist preferences; raise StudioError on any write failure."""
    try:
        payload = _sanitize(dict(settings))
    except (TypeError, ValueError) as exc:
        raise StudioError(f"invalid settings: {exc}") from exc
    payload["version"] = SETTINGS_VERSION
    write_json_atomic(_path(path), payload)
    return payload


def remember_out(path):
    """Remember the last output folder and return the saved settings."""
    settings = load_settings()
    settings["out"] = str(path).strip()
    return save_settings(settings)


def remember_image(path):
    """Move ``path`` to the front of the recent list and save."""
    settings = load_settings()
    settings["recent"] = _clean_recent([str(path)] + list(settings["recent"]))
    return save_settings(settings)


def remember_batch_cpu(percent):
    """Remember the batch CPU limit and return the saved settings."""
    settings = load_settings()
    settings["batch_cpu"] = int(percent)
    return save_settings(settings)


def remember_preset(name):
    """Remember the last chosen look and return the saved settings."""
    settings = load_settings()
    settings["preset"] = str(name)
    return save_settings(settings)


def saved_mixes():
    """Return the named sets of looks saved in the batch window."""
    return dict(load_settings()["mixes"])


def save_mix(name, looks):
    """Save a named set of looks, or delete it when ``looks`` is empty."""
    settings = load_settings()
    settings["mixes"].pop(name, None)
    settings["mixes"][name] = list(looks)
    return save_settings(settings)


def recent_images():
    """Return the remembered source images, newest first."""
    return list(load_settings()["recent"])


__all__ = [
    "MAX_RECENT", "SETTINGS_NAME", "SETTINGS_VERSION", "load_settings",
    "recent_images", "remember_batch_cpu", "remember_image", "remember_out",
    "remember_preset", "save_mix", "save_settings", "saved_mixes",
]
