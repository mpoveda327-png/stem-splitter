"""Resilient, resumable, (where possible) parallel HTTP downloader.

`audio-separator` and `deepfilternet` each ship their own one-shot,
single-connection, zero-retry downloader for their model checkpoints (one of
them even calls `sys.exit(1)` on an HTTP error, killing the whole process).
Fine on a solid connection, but on a weak/unstable one a single dropped
connection means restarting a 600MB+ download from zero - and a lone TCP
stream often can't use a flaky line's full throughput anyway.

`download()` replaces that: it retries with backoff, resumes an interrupted
download instead of restarting it, and splits large files across a few
parallel HTTP Range requests when the server supports them (confirmed, via
testing against the actual model hosts used here, to be GitHub-releases /
GitHub-Pages-CDN-backed storage, which does serve Range requests).

`patch_slow_downloaders()` monkeypatches both libraries to use it - call it
once before constructing/loading either model.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Callable, Optional

import requests

log = logging.getLogger(__name__)

_CHUNK = 256 * 1024
_CONNECT_TIMEOUT = 15
_READ_TIMEOUT = 60
_MAX_ATTEMPTS = 6
_PARALLEL_CONNECTIONS = 4
_PARALLEL_MIN_SIZE = 16 * 1024 * 1024

OnProgress = Optional[Callable[[int, Optional[int]], None]]


def download(url: str, dest: Path, on_progress: OnProgress = None) -> None:
    """Downloads `url` to `dest`. Safe to call again after a failed or
    interrupted attempt - it resumes instead of starting over. Writes to a
    sibling `*.part` file and only renames to `dest` once complete, so a
    truncated download is never mistaken for a finished one."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")

    total, accepts_ranges = _probe(url)

    if accepts_ranges and total and total >= _PARALLEL_MIN_SIZE and not part.exists():
        try:
            _download_parallel(url, part, total, on_progress)
            part.rename(dest)
            return
        except Exception:
            log.warning("Descarga en paralelo fallida, probando con una sola conexion (reanudable)", exc_info=True)
            part.unlink(missing_ok=True)

    _download_resumable(url, part, total, accepts_ranges, on_progress)
    part.rename(dest)


def _probe(url: str) -> tuple[Optional[int], bool]:
    try:
        r = requests.head(url, timeout=_CONNECT_TIMEOUT, allow_redirects=True)
        size = int(r.headers.get("content-length") or 0) or None
        accepts_ranges = r.headers.get("accept-ranges", "").lower() == "bytes"
        return size, accepts_ranges
    except requests.RequestException:
        return None, False


def _sleep_before_retry(attempt: int, url: str, exc: Exception) -> None:
    wait = min(30, 2**attempt)
    log.warning("Fallo descargando %s (intento %d/%d): %s - reintentando en %ds", url, attempt, _MAX_ATTEMPTS, exc, wait)
    time.sleep(wait)


def _download_resumable(url: str, part: Path, total: Optional[int], accepts_ranges: bool, on_progress: OnProgress) -> None:
    attempt = 0
    while True:
        attempt += 1
        existing = part.stat().st_size if part.exists() else 0
        headers = {}
        mode = "wb"
        if existing and accepts_ranges:
            headers["Range"] = f"bytes={existing}-"
            mode = "ab"
        elif existing:
            # Server can't resume a range - the partial bytes can't be trusted, start over.
            existing = 0
        try:
            with requests.get(url, stream=True, timeout=(_CONNECT_TIMEOUT, _READ_TIMEOUT), headers=headers) as r:
                r.raise_for_status()
                downloaded = existing
                with open(part, mode) as f:
                    for chunk in r.iter_content(chunk_size=_CHUNK):
                        if not chunk:
                            continue
                        f.write(chunk)
                        downloaded += len(chunk)
                        if on_progress:
                            on_progress(downloaded, total)
            if total and part.stat().st_size < total:
                raise OSError(f"Descarga incompleta: {part.stat().st_size} de {total} bytes")
            return
        except (requests.RequestException, OSError) as exc:
            if attempt >= _MAX_ATTEMPTS:
                raise
            _sleep_before_retry(attempt, url, exc)


def _split_ranges(total: int, n: int) -> list[tuple[int, int]]:
    size = total // n
    ranges = []
    start = 0
    for i in range(n):
        end = total - 1 if i == n - 1 else start + size - 1
        ranges.append((start, end))
        start = end + 1
    return ranges


def _download_parallel(url: str, part: Path, total: int, on_progress: OnProgress) -> None:
    import concurrent.futures
    import threading

    with open(part, "wb") as f:
        f.truncate(total)

    lock = threading.Lock()
    done = 0

    def fetch(start: int, end: int) -> None:
        nonlocal done
        pos = start
        attempt = 0
        while pos <= end:
            attempt += 1
            try:
                headers = {"Range": f"bytes={pos}-{end}"}
                with requests.get(url, stream=True, timeout=(_CONNECT_TIMEOUT, _READ_TIMEOUT), headers=headers) as r:
                    r.raise_for_status()
                    with open(part, "r+b") as f:
                        f.seek(pos)
                        for chunk in r.iter_content(chunk_size=_CHUNK):
                            if not chunk:
                                continue
                            f.write(chunk)
                            pos += len(chunk)
                            with lock:
                                done += len(chunk)
                                if on_progress:
                                    on_progress(done, total)
                return
            except (requests.RequestException, OSError) as exc:
                if attempt >= _MAX_ATTEMPTS:
                    raise
                _sleep_before_retry(attempt, url, exc)

    ranges = _split_ranges(total, _PARALLEL_CONNECTIONS)
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(ranges)) as pool:
        futures = [pool.submit(fetch, start, end) for start, end in ranges]
        for fut in futures:
            fut.result()


_patched = False


def patch_slow_downloaders() -> None:
    """Swaps audio-separator's and DeepFilterNet's own downloaders for
    `download()` above. Idempotent - safe to call every time before using
    either library."""
    global _patched
    if _patched:
        return
    _patched = True

    try:
        _patch_audio_separator()
    except Exception:
        log.exception("No se pudo aplicar el parche de descarga a audio-separator")

    try:
        _patch_deepfilternet()
    except Exception:
        log.exception("No se pudo aplicar el parche de descarga a DeepFilterNet")


def _patch_audio_separator() -> None:
    from audio_separator.separator.separator import Separator as UvrSeparator

    def download_file_if_not_exists(self, url, output_path, verify_checksum=False):
        import os

        if os.path.isfile(output_path):
            if not verify_checksum or self.verify_model_file_checksum(output_path):
                self.logger.debug(f"File already exists at {output_path}, skipping download")
                return
            self.logger.warning(f"Existing file {output_path} does not match its published SHA-256 checksum; re-downloading it")
            os.remove(output_path)

        self.logger.info(f"Downloading file from {url} to {output_path} (reanudable, en paralelo si el servidor lo permite)")
        download(url, Path(output_path))

        if verify_checksum and not self.verify_model_file_checksum(output_path):
            os.remove(output_path)
            raise RuntimeError(f"Downloaded file from {url} does not match its published SHA-256 checksum")

    UvrSeparator.download_file_if_not_exists = download_file_if_not_exists


def _patch_deepfilternet() -> None:
    from . import _df_compat  # noqa: F401 - import side effect, must run before `import df`

    from df import utils as df_utils
    from df import enhance as df_enhance

    def download_file(url: str, download_dir: str, extract: bool = False) -> str:
        import zipfile

        local_filename = Path(download_dir) / url.split("/")[-1]
        download(url, local_filename)

        if extract:
            if local_filename.suffix != ".zip":
                raise RuntimeError("File not supported. Cannot extract.")
            with zipfile.ZipFile(local_filename) as zf:
                zf.extractall(download_dir)
            local_filename.unlink()

        return str(local_filename)

    # `df.enhance` did `from df.utils import download_file`, so it holds its
    # own reference - patching df.utils alone wouldn't affect that call site.
    df_utils.download_file = download_file
    df_enhance.download_file = download_file
