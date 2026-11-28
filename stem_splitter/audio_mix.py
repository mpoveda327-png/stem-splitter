"""Mix separated stems back together at custom per-stem volumes.

Stems are saved by Demucs as 16-bit PCM WAV, so this uses only the stdlib
`wave` module plus numpy for the actual math - no extra audio dependency.
"""
from __future__ import annotations

import io
import wave
from pathlib import Path
from typing import BinaryIO

import numpy as np


def _read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        raw = wf.readframes(wf.getnframes())

    if sampwidth != 2:
        raise ValueError(f"Unexpected sample width {sampwidth} in {path}")

    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    data = data.reshape(-1, n_channels)
    return data, framerate


def _write_wav(buf: BinaryIO, data: np.ndarray, framerate: int) -> None:
    clipped = np.clip(data, -1.0, 1.0)
    int_data = (clipped * 32767.0).astype(np.int16)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(data.shape[1] if data.ndim > 1 else 1)
        wf.setsampwidth(2)
        wf.setframerate(framerate)
        wf.writeframes(int_data.tobytes())


def mix_stems(stem_paths: dict[str, Path], volumes: dict[str, float]) -> io.BytesIO:
    """Sum `stem_paths` scaled by `volumes` (0 = muted, 1 = original, up to 2x)
    and return an in-memory WAV file. Normalizes down only if the combined
    signal would clip, so muting stems doesn't change the perceived loudness
    of the ones left playing.
    """
    arrays: list[np.ndarray] = []
    framerate = 44100
    max_len = 0
    n_channels = 1

    for name, path in stem_paths.items():
        volume = max(0.0, min(float(volumes.get(name, 1.0)), 2.0))
        if volume == 0.0:
            continue
        data, framerate = _read_wav(path)
        n_channels = data.shape[1]
        arrays.append(data * volume)
        max_len = max(max_len, data.shape[0])

    if not arrays:
        # Everything muted: still return a valid (silent) file matching length.
        any_path = next(iter(stem_paths.values()))
        data, framerate = _read_wav(any_path)
        mix = np.zeros_like(data)
    else:
        mix = np.zeros((max_len, n_channels), dtype=np.float32)
        for arr in arrays:
            mix[: arr.shape[0]] += arr
        peak = float(np.max(np.abs(mix))) if mix.size else 0.0
        if peak > 1.0:
            mix /= peak

    buf = io.BytesIO()
    _write_wav(buf, mix, framerate)
    buf.seek(0)
    return buf
