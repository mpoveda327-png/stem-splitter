"""Thin wrapper around Demucs: picks a model for the requested stem count /
quality, runs separation and writes the resulting stems to disk as WAV files.

Also wraps a second, dedicated vocal model (BS-Roformer, via the
`audio-separator` package - the same family of model UVR/Moises use) that
isolates vocals with far less bleed-through of background music than Demucs.
This is used for the vocals stem in every mode (2/4/6 stems) - Demucs alone
is kept only for the other, non-vocal stems in 4/6-stem mode.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import torch

from .paths import models_dir

log = logging.getLogger(__name__)

# Stem layouts Demucs' pretrained models actually produce.
FOUR_STEM_NAMES = ["vocals", "drums", "bass", "other"]
SIX_STEM_NAMES = ["vocals", "drums", "bass", "other", "guitar", "piano"]

# The library's own default: a BS-Roformer checkpoint with the highest
# reported vocal SDR among its bundled models - cleaner vocal/instrumental
# separation than Demucs, at the cost of a separate (large, lazily
# downloaded-on-first-use) model and a second inference pass.
_CLEAN_VOCAL_MODEL = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"

_DEVICE: str | None = None
_FORCE_CPU = False
_SEPARATORS: dict[str, "object"] = {}
_clean_vocal_separator = None


def get_device() -> str:
    """cuda > mps > cpu, so Apple Silicon Macs get the same GPU-accelerated
    path Windows/Linux get with CUDA, instead of always falling back to CPU
    (torch has no CUDA backend on macOS, so a plain `torch.cuda.is_available()`
    check alone would never use the Mac's GPU)."""
    global _DEVICE
    if _DEVICE is None:
        if _FORCE_CPU:
            _DEVICE = "cpu"
        elif torch.cuda.is_available():
            _DEVICE = "cuda"
        elif getattr(torch.backends, "mps", None) is not None and torch.backends.mps.is_available():
            _DEVICE = "mps"
        else:
            _DEVICE = "cpu"
    return _DEVICE


def _mark_device_unusable(model_name: str, exc: Exception) -> None:
    """Some Demucs/Roformer ops still aren't fully supported on PyTorch's MPS
    backend depending on the torch version - rather than crash the job (and
    every job after it) on an unsupported-op error, drop to CPU for the rest
    of the run and let the caller retry once."""
    global _DEVICE, _FORCE_CPU
    log.warning("%s failed on %s (%s); falling back to CPU for the rest of this session.", model_name, get_device(), exc)
    _FORCE_CPU = True
    _DEVICE = "cpu"
    _SEPARATORS.clear()
    global _clean_vocal_separator
    _clean_vocal_separator = None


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


def _get_clean_vocal_separator():
    """Lazily create (and cache) the BS-Roformer Separator. Downloads the
    checkpoint into our own app data dir on first use (its library default
    is `/tmp/...`, not a writable, real path on Windows)."""
    global _clean_vocal_separator
    if _clean_vocal_separator is None:
        from audio_separator.separator import Separator as UvrSeparator

        from .fast_download import patch_slow_downloaders

        patch_slow_downloaders()
        log.info("Loading clean-vocals model (BS-Roformer) on %s", get_device())
        sep = UvrSeparator(
            log_level=logging.WARNING,
            model_file_dir=str(models_dir()),
            output_single_stem=None,
        )
        sep.load_model(_CLEAN_VOCAL_MODEL)
        _clean_vocal_separator = sep
    return _clean_vocal_separator


def _match_length(tensor: "torch.Tensor", length: int) -> "torch.Tensor":
    """BS-Roformer pads audio to its own chunk size internally, so its output
    can be a handful of samples longer/shorter than Demucs' - trim or
    zero-pad so the two can be combined sample-for-sample."""
    import torch.nn.functional as F

    current = tensor.shape[-1]
    if current == length:
        return tensor
    if current > length:
        return tensor[..., :length]
    return F.pad(tensor, (0, length - current))


def _run_clean_vocal_separation(input_path: Path, out_dir: Path) -> list[str]:
    names = {"Vocals": "clean_vocals_tmp", "Instrumental": "clean_instrumental_tmp"}
    sep = _get_clean_vocal_separator()
    # `Separator.output_dir` alone isn't enough: the actual model wrapper
    # (`model_instance`, created at load_model() time) keeps its own copy and
    # is what .separate() actually writes through - confirmed by inspecting
    # the library's own source (it sets both when it redirects output itself).
    sep.output_dir = str(out_dir)
    if sep.model_instance is not None:
        sep.model_instance.output_dir = str(out_dir)
    return sep.separate(str(input_path), custom_output_names=names)


def _separate_clean_vocals(input_path: Path, out_dir: Path) -> dict[str, "torch.Tensor"]:
    """Run the dedicated vocal model on the original mix and return
    {"vocals": tensor, "instrumental": tensor}, read back from the WAV files
    it writes (a separate model/library from Demucs, so its result only
    reaches us as a file, not an in-memory tensor)."""
    from .audio_io import load_wav

    try:
        _run_clean_vocal_separation(input_path, out_dir)
    except RuntimeError as exc:
        if get_device() == "cpu":
            raise
        # Device-specific op unsupported (seen on some MPS/torch combos on
        # Apple Silicon) - drop to CPU and retry once instead of failing the job.
        _mark_device_unusable("Modelo de voz (BS-Roformer)", exc)
        _run_clean_vocal_separation(input_path, out_dir)

    # `.separate()`'s own return value is an unreliable mix of bare filenames
    # and full paths depending on code path (confirmed by testing) - the
    # custom_output_names + output_dir we passed in are what actually
    # controls where these land, so read from there directly instead.
    result: dict[str, torch.Tensor] = {}
    for key, stem_name in (("clean_vocals_tmp", "vocals"), ("clean_instrumental_tmp", "instrumental")):
        path = out_dir / f"{key}.wav"
        if not path.exists():
            continue
        tensor, _sr = load_wav(path)
        result[stem_name] = tensor
        path.unlink(missing_ok=True)
    return result


@dataclass
class SeparationResult:
    stem_paths: dict[str, Path]


def separate(
    input_path: Path,
    stems: int,
    high_quality: bool,
    out_dir: Path,
    clean_vocals: bool = True,
    on_progress: Callable[[str], None] | None = None,
) -> SeparationResult:
    """Run Demucs on `input_path` and write each resulting stem as a .wav file
    inside `out_dir`. Returns the stem name -> file path mapping.

    `clean_vocals` is on by default: the vocals stem comes from a dedicated
    vocal model (BS-Roformer) instead of Demucs, which bleeds far less
    background music into the voice:
    - stems == 2: Demucs is skipped entirely, since that model already
      produces both a clean vocals and a clean instrumental track directly.
    - stems == 4 or 6: Demucs still separates drums/bass/(guitar/piano), but
      "other" is recomputed from the original mix minus every other stem
      (including the clean vocals) instead of using Demucs' own vocals
      guess, so the stems still add back up to the source track.

    Raises on any failure (corrupt file, unsupported codec, OOM, ...) so the
    caller can surface a clear error instead of the job silently hanging.
    """
    from demucs.api import save_audio

    out_dir.mkdir(parents=True, exist_ok=True)

    if stems == 2 and clean_vocals:
        if on_progress:
            on_progress("Cargando modelo de voz (BS-Roformer)...")
        if on_progress:
            on_progress("Separando voz e instrumental (puede tardar varios minutos)...")
        clean = _separate_clean_vocals(input_path, out_dir)
        if on_progress:
            on_progress("Guardando archivos...")
        stem_paths: dict[str, Path] = {}
        for name, tensor in clean.items():
            path = out_dir / f"{name}.wav"
            save_audio(tensor, str(path), samplerate=44100)
            stem_paths[name] = path
        return SeparationResult(stem_paths=stem_paths)

    model_name = _model_name(stems, high_quality)

    if on_progress:
        on_progress(f"Cargando modelo {model_name}...")
    sep = _get_separator(model_name)

    if on_progress:
        on_progress("Separando pistas (puede tardar varios minutos)...")
    try:
        origin, separated = sep.separate_audio_file(str(input_path))
    except RuntimeError as exc:
        if get_device() == "cpu":
            raise
        # Same MPS-op-unsupported safety net as the clean-vocals model below.
        _mark_device_unusable(model_name, exc)
        sep = _get_separator(model_name)
        origin, separated = sep.separate_audio_file(str(input_path))
    separated = dict(separated)

    if clean_vocals:
        if on_progress:
            on_progress("Afinando la voz con el modelo de voz (BS-Roformer)...")
        clean = _separate_clean_vocals(input_path, out_dir)
        clean_vocals_tensor = _match_length(clean["vocals"], origin.shape[-1])
        rest = sum(t for name, t in separated.items() if name not in ("vocals", "other"))
        separated["vocals"] = clean_vocals_tensor
        separated["other"] = origin - clean_vocals_tensor - rest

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
