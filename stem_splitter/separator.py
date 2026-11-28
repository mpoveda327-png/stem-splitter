"""Thin wrapper around Demucs: picks a model for the requested stem count /
quality, runs separation and writes the resulting stems to disk as WAV files.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import torch

log = logging.getLogger(__name__)

# Stem layouts Demucs' pretrained models actually produce.
FOUR_STEM_NAMES = ["vocals", "drums", "bass", "other"]
SIX_STEM_NAMES = ["vocals", "drums", "bass", "other", "guitar", "piano"]

_DEVICE: str | None = None
_SEPARATORS: dict[str, "object"] = {}


def get_device() -> str:
    global _DEVICE
    if _DEVICE is None:
        _DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
    return _DEVICE


def _model_name(stems: int, high_quality: bool) -> str:
    if stems == 6:
        return "htdemucs_6s"
    return "htdemucs_ft" if high_quality else "htdemucs"


def _get_separator(model_name: str):
    """Demucs model loading is slow (downloads + builds the network), so we
    cache one Separator instance per model name for the process lifetime."""
    sep = _SEPARATORS.get(model_name)
    if sep is None:
        from demucs.api import Separator

        log.info("Loading Demucs model %s on %s", model_name, get_device())
        sep = Separator(model=model_name, device=get_device())
        _SEPARATORS[model_name] = sep
    return sep


@dataclass
class SeparationResult:
    stem_paths: dict[str, Path]


def separate(
    input_path: Path,
    stems: int,
    high_quality: bool,
    out_dir: Path,
    on_progress: Callable[[str], None] | None = None,
) -> SeparationResult:
    """Run Demucs on `input_path` and write each resulting stem as a .wav file
    inside `out_dir`. Returns the stem name -> file path mapping.

    Raises on any failure (corrupt file, unsupported codec, OOM, ...) so the
    caller can surface a clear error instead of the job silently hanging.
    """
    from demucs.api import save_audio

    out_dir.mkdir(parents=True, exist_ok=True)
    model_name = _model_name(stems, high_quality)

    if on_progress:
        on_progress(f"Cargando modelo {model_name}...")
    sep = _get_separator(model_name)

    if on_progress:
        on_progress("Separando pistas (puede tardar varios minutos)...")
    _origin, separated = sep.separate_audio_file(str(input_path))

    if on_progress:
        on_progress("Guardando archivos...")

    stem_paths: dict[str, Path] = {}

    if stems == 2:
        vocals = separated["vocals"]
        instrumental = sum(t for name, t in separated.items() if name != "vocals")
        to_save = {"vocals": vocals, "instrumental": instrumental}
    else:
        # 4 or 6 stems: Demucs already produced exactly the stems we need.
        to_save = separated

    for name, tensor in to_save.items():
        path = out_dir / f"{name}.wav"
        save_audio(tensor, str(path), samplerate=sep.samplerate)
        stem_paths[name] = path

    return SeparationResult(stem_paths=stem_paths)
