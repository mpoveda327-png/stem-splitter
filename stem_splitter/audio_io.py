"""Tiny torch-tensor WAV read/write helpers built on `soundfile`.

Used instead of `torchaudio.load`/`torchaudio.save`: torchaudio's own loader
now requires the extra `torchcodec` package (not bundled here), so calling it
raises at runtime even though torchaudio itself imports fine.
"""
from __future__ import annotations

from pathlib import Path

import soundfile as sf
import torch


def load_wav(path: "str | Path") -> tuple[torch.Tensor, int]:
    """Returns (tensor, sample_rate) with tensor shaped [channels, samples],
    matching torchaudio.load's convention."""
    data, sample_rate = sf.read(str(path), always_2d=True, dtype="float32")
    return torch.from_numpy(data.T).contiguous(), sample_rate


def save_wav(path: "str | Path", tensor: torch.Tensor, sample_rate: int) -> None:
    """tensor shaped [channels, samples], matching torchaudio.save's convention."""
    data = tensor.detach().cpu().numpy().T
    sf.write(str(path), data, sample_rate)
