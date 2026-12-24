"""Background job queue for stem separation.

This is the piece that fixes the "se para la subida y separacion" bug from
the old Vercel-hosted version: that setup ran the whole upload+Demucs
pipeline inside a single serverless HTTP request, so it died whenever
separation took longer than the platform's execution-time limit (or the
upload exceeded its body-size limit). Here the HTTP request only saves the
file and enqueues a job; a dedicated worker thread does the actual (slow,
CPU-bound) separation with no request/response in the loop, so there is no
timeout to hit. Any failure is caught and stored on the job instead of
silently killing the worker thread.
"""
from __future__ import annotations

import logging
import queue
import shutil
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .paths import jobs_dir
from .separator import separate

log = logging.getLogger(__name__)

VALID_STEMS = (2, 4, 6)


@dataclass
class Job:
    id: str
    original_filename: str
    input_path: Path
    stems: int
    high_quality: bool
    clean_vocals: bool = False
    status: str = "queued"  # queued -> processing -> done | error
    message: str = "En cola..."
    created_at: float = field(default_factory=time.time)
    stem_files: dict[str, Path] = field(default_factory=dict)
    zip_path: Optional[Path] = None
    error: Optional[str] = None

    def to_public_dict(self) -> dict:
        return {
            "id": self.id,
            "status": self.status,
            "message": self.message,
            "stems": sorted(self.stem_files.keys()),
            "error": self.error,
        }


class JobManager:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._queue: "queue.Queue[str]" = queue.Queue()
        self._worker = threading.Thread(target=self._run_worker, daemon=True)
        self._worker.start()

    def create_job(
        self,
        original_filename: str,
        input_path: Path,
        stems: int,
        high_quality: bool,
        clean_vocals: bool = False,
        job_id: Optional[str] = None,
    ) -> Job:
        if stems not in VALID_STEMS:
            raise ValueError(f"stems must be one of {VALID_STEMS}")

        job_id = job_id or uuid.uuid4().hex
        job = Job(
            id=job_id,
            original_filename=original_filename,
            input_path=input_path,
            stems=stems,
            high_quality=high_quality,
            clean_vocals=clean_vocals,
        )
        with self._lock:
            self._jobs[job_id] = job
        self._queue.put(job_id)
        return job

    def get(self, job_id: str) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(job_id)

    def has_active_job(self) -> bool:
        with self._lock:
            return any(j.status in ("queued", "processing") for j in self._jobs.values())

    def _set(self, job_id: str, **changes) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            for key, value in changes.items():
                setattr(job, key, value)

    def _run_worker(self) -> None:
        while True:
            job_id = self._queue.get()
            try:
                self._process(job_id)
            except Exception:  # pragma: no cover - last-resort safety net
                log.exception("Unexpected error processing job %s", job_id)
                self._set(
                    job_id,
                    status="error",
                    message="Error interno inesperado.",
                    error="internal_error",
                )
            finally:
                self._queue.task_done()

    def _process(self, job_id: str) -> None:
        job = self.get(job_id)
        if job is None:
            return

        self._set(job_id, status="processing", message="Preparando...")

        out_dir = jobs_dir() / job_id
        try:

            def on_progress(message: str) -> None:
                self._set(job_id, message=message)

            result = separate(
                input_path=job.input_path,
                stems=job.stems,
                high_quality=job.high_quality,
                out_dir=out_dir,
                clean_vocals=job.clean_vocals,
                on_progress=on_progress,
            )
        except FileNotFoundError as exc:
            log.warning("ffmpeg/model file missing for job %s: %s", job_id, exc)
            self._set(
                job_id,
                status="error",
                message="Falta un componente necesario (ffmpeg o el modelo). Revisa tu conexión a internet e inténtalo de nuevo.",
                error=str(exc),
            )
            return
        except Exception as exc:
            log.exception("Separation failed for job %s", job_id)
            self._set(
                job_id,
                status="error",
                message="No se pudo separar este archivo. Comprueba que es un audio válido y vuelve a intentarlo.",
                error=str(exc),
            )
            return
        finally:
            # The uploaded source file is no longer needed either way.
            job.input_path.unlink(missing_ok=True)

        zip_path = out_dir / "stems.zip"
        try:
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for name, path in result.stem_paths.items():
                    zf.write(path, arcname=f"{name}.wav")
        except Exception:
            log.exception("Could not build zip for job %s", job_id)
            zip_path = None

        self._set(
            job_id,
            status="done",
            message="Listo.",
            stem_files=result.stem_paths,
            zip_path=zip_path,
        )

    def add_stem_file(self, job_id: str, name: str, path: Path) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.stem_files[name] = path

    def purge(self, job_id: str) -> None:
        job = self.get(job_id)
        if job is None:
            return
        shutil.rmtree(jobs_dir() / job_id, ignore_errors=True)
        with self._lock:
            self._jobs.pop(job_id, None)


job_manager = JobManager()
