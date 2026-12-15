"""Beat clock and travelling light front shared by the reel effects.

A :class:`Beat` holds three per-frame curves at the clip's frame rate:

* ``energy``   -- a pulse that peaks on every beat and decays between them,
* ``accent``   -- the same pulse, but only on the first beat of each bar,
* ``front``    -- the phase inside the current beat, a travelling position.

The clock is built either from a fixed BPM (rounded to an integer number of
beats per clip, so the loop closes) or from analysed audio beat times for
one-shot renders.  :func:`apply_beat` turns a beat into a travelling brightness
band, a tip flash and a subtle breathing gain on an RGB frame.
"""

from __future__ import annotations

import math
import numbers
from dataclasses import dataclass
from typing import Sequence

import numpy as np

from studio_common import StudioError


_PULSE_WIDTH = 0.22          # gaussian half-width in beat units
_FRONT_GAIN = 70.0           # peak brightness added by the travelling band
_TIP_GAIN = 110.0            # peak brightness added by the tip flash
_BREATHE_GAIN = 0.02         # whole-frame gain at full energy
_AUDIO_DECAY_SECONDS = 0.25  # spike decay after a detected beat
_AUDIO_DEFAULT_INTERVAL = 0.5
_FRONT_TINT = np.array((1.0, 0.95, 0.85), dtype=np.float32)
_TIP_TINT = np.array((1.0, 0.72, 0.38), dtype=np.float32)


@dataclass(frozen=True, slots=True)
class Beat:
    """Per-frame beat clock: pulse energy, bar accents and travelling front."""

    bpm: float
    beats: int
    beats_per_bar: int
    energy: np.ndarray
    accent: np.ndarray
    front: np.ndarray
    audio: bool


def _positive_int(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, numbers.Integral) or value <= 0:
        raise StudioError(f"{name} must be a positive integer")
    return int(value)


def _positive_float(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise StudioError(f"{name} must be a positive number")
    result = float(value)
    if not math.isfinite(result) or result <= 0.0:
        raise StudioError(f"{name} must be a positive number")
    return result


def _finite_number(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise StudioError(f"{name} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise StudioError(f"{name} must be a finite number")
    return result


def _audio_times(values) -> list[float]:
    """Validate an audio beat sequence: finite, nonnegative, sorted."""
    if isinstance(values, (str, bytes)):
        raise StudioError("audio beats must be a sequence of seconds")
    try:
        items = list(values)
    except TypeError as exc:
        raise StudioError("audio beats must be a sequence of seconds") from exc
    times: list[float] = []
    previous = -math.inf
    for item in items:
        if isinstance(item, bool) or not isinstance(item, numbers.Real):
            raise StudioError("audio beats must be finite nonnegative seconds")
        moment = float(item)
        if not math.isfinite(moment) or moment < 0.0:
            raise StudioError("audio beats must be finite nonnegative seconds")
        if moment < previous:
            raise StudioError("audio beats must be sorted")
        times.append(moment)
        previous = moment
    return times


def _pulse(distance, width: float) -> np.ndarray:
    """Gaussian pulse for a distance in beat units (``0`` on the beat)."""
    return np.exp(-0.5 * (np.asarray(distance, dtype=np.float64) / width) ** 2)


def _spike_train(frame_times, times: Sequence[float], fps: float,
                 frame_count: int, decay: float = _AUDIO_DECAY_SECONDS) -> np.ndarray:
    """Decaying spikes aligned to the first frame at or after each beat."""
    curve = np.zeros(frame_count, dtype=np.float64)
    for moment in times:
        start = int(math.ceil(moment * fps - 1e-9))
        if start >= frame_count:
            continue
        start = max(start, 0)
        elapsed = frame_times[start:] - frame_times[start]
        np.maximum(curve[start:], np.exp(-elapsed / decay), out=curve[start:])
    return curve


def _audio_front(frame_times, times: Sequence[float], frame_count: int) -> np.ndarray:
    """Time since the last beat, normalized by the local beat interval."""
    moments = np.asarray(times, dtype=np.float64)
    count = moments.size
    following = np.empty(count, dtype=np.float64)
    if count > 1:
        following[:-1] = moments[1:]
        last_interval = moments[-1] - moments[-2]
    else:
        last_interval = _AUDIO_DEFAULT_INTERVAL
    following[-1] = moments[-1] + max(last_interval, 1e-3)
    local = np.maximum(following - moments, 1e-3)

    index = np.searchsorted(moments, frame_times, side="right") - 1
    front = np.zeros(frame_count, dtype=np.float64)
    active = index >= 0
    elapsed = frame_times[active] - moments[index[active]]
    front[active] = np.clip(elapsed / local[index[active]], 0.0, 1.0)
    return front


def build_beat(frame_count, fps, *, bpm=0.0, beats_per_bar=4, accent=1.0,
               audio_beats=None) -> Beat | None:
    """Resolve a loop-safe beat clock, or ``None`` when there is no beat.

    ``bpm`` drives the fixed clock and is rounded to an integer number of beats
    per clip (the returned ``bpm`` is the effective value).  ``audio_beats`` is
    a sorted sequence of beat times in seconds; it wins when non-empty and marks
    ``accent`` on every ``beats_per_bar``-th beat.  Audio loop closure is the
    caller's concern (one-shots); the BPM clock always closes.
    """
    frames = _positive_int(frame_count, "frame_count")
    rate = _positive_float(fps, "fps")
    per_bar = _positive_int(beats_per_bar, "beats_per_bar")
    accent_strength = _finite_number(accent, "accent")
    if not 0.0 <= accent_strength <= 1.0:
        raise StudioError("accent must be between 0 and 1")
    tempo = _finite_number(bpm, "bpm")

    times: list[float] = []
    if audio_beats is not None:
        times = _audio_times(audio_beats)

    duration = frames / rate
    phase = np.arange(frames, dtype=np.float64) / float(frames)

    if times:
        usable = [t for t in times if t <= duration + 1e-9]
        if not usable:
            return None
        frame_times = np.arange(frames, dtype=np.float64) / rate
        energy = _spike_train(frame_times, usable, rate, frames)
        accent_times = [t for i, t in enumerate(usable) if i % per_bar == 0]
        accent_values = _spike_train(frame_times, accent_times, rate, frames)
        front = _audio_front(frame_times, usable, frames)
        beat_count = len(usable)
        if beat_count > 1:
            interval = float(np.median(np.diff(np.asarray(usable, dtype=np.float64))))
            tempo = 60.0 / interval if interval > 0 else 0.0
        else:
            tempo = 0.0
        return Beat(
            bpm=float(tempo),
            beats=beat_count,
            beats_per_bar=per_bar,
            energy=np.ascontiguousarray(energy, dtype=np.float32),
            accent=np.ascontiguousarray(accent_values * accent_strength, dtype=np.float32),
            front=np.ascontiguousarray(front, dtype=np.float32),
            audio=True,
        )

    if tempo <= 0.0:
        return None

    beats = max(1, int(round(tempo * duration / 60.0)))
    effective_bpm = beats * 60.0 / duration
    beat_pos = phase * beats

    fraction = np.mod(beat_pos, 1.0)
    near_beat = np.minimum(fraction, 1.0 - fraction)
    energy = _pulse(near_beat, _PULSE_WIDTH)

    bar_pos = np.mod(beat_pos, float(per_bar))
    near_bar = np.minimum(bar_pos, per_bar - bar_pos)
    accent_values = _pulse(near_bar, _PULSE_WIDTH) * accent_strength

    return Beat(
        bpm=float(effective_bpm),
        beats=beats,
        beats_per_bar=per_bar,
        energy=np.ascontiguousarray(energy, dtype=np.float32),
        accent=np.ascontiguousarray(accent_values, dtype=np.float32),
        front=np.ascontiguousarray(fraction, dtype=np.float32),
        audio=False,
    )


def beats_from_audio(path) -> list[float]:
    """Return detected beat times in seconds using optional ``librosa``."""
    try:
        import librosa
    except Exception as exc:
        raise StudioError("audio analysis requires librosa (pip install librosa)") from exc
    try:
        signal, sample_rate = librosa.load(str(path), sr=22050, mono=True)
        _tempo, beat_frames = librosa.beat.beat_track(y=signal, sr=sample_rate)
        beat_times = librosa.frames_to_time(np.asarray(beat_frames), sr=sample_rate)
    except Exception as exc:
        detail = " ".join(str(exc).split())[:200]
        raise StudioError(f"could not analyse audio: {detail or type(exc).__name__}") from exc

    values = np.asarray(beat_times, dtype=np.float64).ravel()
    values = values[np.isfinite(values) & (values >= 0.0)]
    values.sort()
    return [float(t) for t in values]


def _strength(value, name: str) -> float:
    result = _finite_number(value, name)
    if result < 0.0:
        raise StudioError(f"{name} must be nonnegative")
    return result


def _tip_point(tip) -> tuple[float, float]:
    try:
        tx, ty = (float(part) for part in tip)
    except (TypeError, ValueError) as exc:
        raise StudioError("tip must be normalized (x, y)") from exc
    if not (math.isfinite(tx) and math.isfinite(ty)):
        raise StudioError("tip must be normalized (x, y)")
    return min(max(tx, 0.0), 1.0), min(max(ty, 0.0), 1.0)


def apply_beat(frame, index, beat, *, front=0.0, flash=0.0, tip=(0.5, 0.15),
               width=0.18) -> np.ndarray:
    """Add the beat's travelling front, tip flash and breathing gain to a frame.

    ``front`` and ``flash`` are effect strengths; with both at zero the frame is
    returned untouched.  ``frame`` is RGB float32 ``(H, W, 3)`` in 0..255.
    """
    data = np.asarray(frame)
    if data.ndim != 3 or data.shape[2] != 3:
        raise StudioError("beat frame must be an RGB array")
    front_strength = _strength(front, "front")
    flash_strength = _strength(flash, "flash")
    sigma = _positive_float(width, "width")
    if front_strength <= 0.0 and flash_strength <= 0.0:
        return frame
    if not isinstance(beat, Beat):
        raise StudioError("beat must be a Beat")

    frames = beat.energy.size
    if frames <= 0:
        return frame
    slot = int(index) % frames
    energy = float(beat.energy[slot])
    accent = float(beat.accent[slot])
    position = float(beat.front[slot])
    if not math.isfinite(energy):
        energy = 0.0
    if not math.isfinite(accent):
        accent = 0.0
    if not math.isfinite(position):
        position = 0.0
    position = min(max(position, 0.0), 1.0)

    height, w = data.shape[:2]
    out = np.array(data, dtype=np.float32, copy=True)
    yy = np.arange(height, dtype=np.float32) / max(height - 1, 1)
    xx = np.arange(w, dtype=np.float32) / max(w - 1, 1)
    sigma = min(max(sigma, 0.01), 1.0)
    mix = min(1.0, front_strength + flash_strength)

    if front_strength > 0.0 and energy > 0.0:
        band = np.exp(-0.5 * ((yy - position) / sigma) ** 2).astype(np.float32)
        amplitude = np.float32(_FRONT_GAIN * front_strength * energy)
        out += (band[:, None, None] * amplitude) * _FRONT_TINT

    if flash_strength > 0.0 and energy > 0.0:
        tx, ty = _tip_point(tip)
        gx = np.exp(-0.5 * ((xx - tx) / (sigma * 0.55)) ** 2)
        gy = np.exp(-0.5 * ((yy - ty) / (sigma * 0.35)) ** 2)
        blob = (gy[:, None] * gx[None, :]).astype(np.float32)
        amplitude = np.float32(
            _TIP_GAIN * flash_strength * energy * (0.35 + 0.65 * accent)
        )
        out += (blob[:, :, None] * amplitude) * _TIP_TINT

    if energy > 0.0:
        out *= np.float32(1.0 + _BREATHE_GAIN * energy * mix)
    np.clip(out, 0.0, 255.0, out=out)
    return out


def describe_beat(beat) -> str:
    """Return a short human-readable summary of a beat clock."""
    if beat is None:
        return "no beat"
    clock = "audio beat" if beat.audio else f"{beat.bpm:g} bpm"
    return (
        f"{clock} · {beat.beats_per_bar}/4 · {beat.beats} beats · "
        f"{beat.energy.size} frames"
    )


__all__ = ["Beat", "apply_beat", "beats_from_audio", "build_beat", "describe_beat"]
