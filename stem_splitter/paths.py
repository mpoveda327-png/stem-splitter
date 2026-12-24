"""Filesystem locations used by the app, aware of running as a frozen PyInstaller exe."""
import os
import sys
import tempfile
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path:
    """Directory holding bundled read-only assets (templates/static)."""
    if is_frozen():
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent


def data_dir() -> Path:
    """Writable per-user directory for uploads, job output, ffmpeg copy, etc."""
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    d = Path(base) / "StemSplitter"
    d.mkdir(parents=True, exist_ok=True)
    return d


def uploads_dir() -> Path:
    d = data_dir() / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def jobs_dir() -> Path:
    d = data_dir() / "jobs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def bin_dir() -> Path:
    d = data_dir() / "bin"
    d.mkdir(parents=True, exist_ok=True)
    return d


def models_dir() -> Path:
    """Where extra pretrained models (BS-Roformer, resemble-enhance, ...) get
    cached after their first download, instead of audio-separator's own
    default of /tmp (not a real, writable path on Windows)."""
    d = data_dir() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d
