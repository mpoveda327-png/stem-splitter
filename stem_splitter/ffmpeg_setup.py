"""Makes sure a real `ffmpeg` executable is resolvable on PATH.

Demucs shells out to `ffmpeg` to decode mp3/m4a/ogg/aac. On a normal dev
machine that's usually already installed; inside the packaged .exe there is
no system ffmpeg, so we bundle `imageio-ffmpeg` (which ships a static ffmpeg
binary) and expose it under the exact name `ffmpeg.exe` on PATH.
"""
import logging
import os
import shutil
from pathlib import Path

from .paths import bin_dir

log = logging.getLogger(__name__)


def ensure_ffmpeg_on_path() -> None:
    exe_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    target_dir = bin_dir()
    target = target_dir / exe_name

    if shutil.which("ffmpeg") and not target.exists():
        # A system ffmpeg is already available, nothing to do.
        return

    try:
        import imageio_ffmpeg

        source = Path(imageio_ffmpeg.get_ffmpeg_exe())
        if not target.exists() or target.stat().st_size != source.stat().st_size:
            shutil.copy2(source, target)
            if os.name != "nt":
                target.chmod(0o755)
    except Exception:
        log.exception("Could not provision a bundled ffmpeg binary")
        return

    path = os.environ.get("PATH", "")
    if str(target_dir) not in path.split(os.pathsep):
        os.environ["PATH"] = str(target_dir) + os.pathsep + path
