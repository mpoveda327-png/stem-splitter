"""Optional "mejorar voz" step: runs the extracted vocals stem through
DeepFilterNet (speech denoising/enhancement), the closest open-source
equivalent to Adobe Podcast's "Enhance Speech" filter, for the podcast/talk
use case rather than music (it's trained on speech, not full songs).
"""
from __future__ import annotations

import logging
from pathlib import Path

from . import _df_compat  # noqa: F401 - import side effect, see that module
from .audio_io import load_wav, save_wav
from .separator import _mark_device_unusable, get_device

log = logging.getLogger(__name__)

_model = None
_df_state = None


def _get_model():
    global _model, _df_state
    if _model is None:
        import torch
        from df.enhance import init_df

        from .fast_download import patch_slow_downloaders

        patch_slow_downloaders()
        log.info("Loading DeepFilterNet (voice enhance) on %s", get_device())
        model, df_state, _suffix = init_df(log_file=None)
        try:
            model = model.to(get_device())
        except RuntimeError as exc:
            _mark_device_unusable("DeepFilterNet", exc)
            model = model.to(get_device())
        _model = model
        _df_state = df_state
    return _model, _df_state


def enhance_voice(input_path: Path, output_path: Path) -> None:
    """Reads `input_path` (any stem WAV), runs DeepFilterNet, writes the
    enhanced result to `output_path` at the original sample rate."""
    import torch
    import torchaudio.functional as AF
    from df.enhance import enhance

    audio, sample_rate = load_wav(input_path)
    # DeepFilterNet only does mono speech enhancement.
    mono = audio.mean(dim=0, keepdim=True)

    model, df_state = _get_model()
    model_sr = df_state.sr()
    resampled = AF.resample(mono, sample_rate, model_sr) if sample_rate != model_sr else mono

    device = get_device()
    try:
        enhanced = enhance(model, df_state, resampled.to(device))
    except RuntimeError as exc:
        if device == "cpu":
            raise
        _mark_device_unusable("DeepFilterNet", exc)
        model, df_state = _get_model()
        enhanced = enhance(model, df_state, resampled.to(get_device()))

    enhanced = enhanced.detach().cpu()
    restored = AF.resample(enhanced, model_sr, sample_rate) if sample_rate != model_sr else enhanced
    save_wav(output_path, restored, sample_rate)
