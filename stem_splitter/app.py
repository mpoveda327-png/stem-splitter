from __future__ import annotations

import logging
import mimetypes
import os
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from threading import Thread

# Demucs' model checkpoints come from Hugging Face. huggingface_hub already
# downloads them via its Xet-based transfer (multi-connection, Rust-based,
# faster and more resilient than a single plain HTTP stream on a slow or
# unstable connection) - this just asks it to favor throughput over resource
# usage. Must be set before any huggingface_hub download happens, so as early
# as possible. (The older `HF_HUB_ENABLE_HF_TRANSFER` var is deprecated in
# current huggingface_hub versions - Xet replaced it.)
os.environ.setdefault("HF_XET_HIGH_PERFORMANCE", "1")

from flask import Flask, jsonify, render_template, request, send_file
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.utils import secure_filename

from .audio_mix import mix_stems
from .ffmpeg_setup import ensure_ffmpeg_on_path
from .jobs import VALID_STEMS, job_manager
from .paths import bundle_dir, jobs_dir, uploads_dir
from .separator import get_device
from .voice_enhance import enhance_voice

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)

MAX_CONTENT_LENGTH = 100 * 1024 * 1024  # 100 MB, matches the UI copy
ALLOWED_EXTENSIONS = {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac"}

ensure_ffmpeg_on_path()

app = Flask(
    __name__,
    template_folder=str(bundle_dir() / "templates"),
    static_folder=str(bundle_dir() / "static"),
)
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH


@app.errorhandler(RequestEntityTooLarge)
def handle_too_large(_exc):
    return jsonify(error="El archivo supera el límite de 100 MB."), 413


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/system")
def system_info():
    return jsonify(device=get_device())


@app.post("/api/separate")
def create_separation_job():
    upload = request.files.get("file")
    if upload is None or upload.filename == "":
        return jsonify(error="No se ha recibido ningún archivo."), 400

    ext = Path(upload.filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        return jsonify(error="Formato no soportado. Usa MP3, WAV, FLAC, M4A, OGG o AAC."), 400

    try:
        stems = int(request.form.get("stems", "4"))
    except ValueError:
        return jsonify(error="Número de stems inválido."), 400
    if stems not in VALID_STEMS:
        return jsonify(error="El número de stems debe ser 2, 4 o 6."), 400

    high_quality = request.form.get("high_quality") == "true"
    # BS-Roformer siempre se encarga de la voz (en los 3 modos), no es opcional:
    # separa mucho mejor que el propio Demucs y ya no bleedea música de fondo.
    clean_vocals = True

    job_id = uuid.uuid4().hex
    safe_name = secure_filename(upload.filename) or "input"
    dest_dir = uploads_dir() / job_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = dest_dir / f"input{ext}"

    # Stream straight to disk instead of buffering the whole file in memory:
    # this is what lets a 100 MB upload survive instead of blowing up or
    # stalling, which was the root of the old "se para la subida" bug.
    upload.save(dest_path)

    job = job_manager.create_job(
        original_filename=upload.filename,
        input_path=dest_path,
        stems=stems,
        high_quality=high_quality,
        clean_vocals=clean_vocals,
        job_id=job_id,
    )

    return jsonify(job.to_public_dict()), 202


@app.get("/api/jobs/<job_id>")
def job_status(job_id: str):
    job = job_manager.get(job_id)
    if job is None:
        return jsonify(error="Trabajo no encontrado."), 404
    return jsonify(job.to_public_dict())


@app.get("/api/jobs/<job_id>/download/<stem_name>")
def download_stem(job_id: str, stem_name: str):
    job = job_manager.get(job_id)
    if job is None or job.status != "done":
        return jsonify(error="Trabajo no disponible."), 404
    path = job.stem_files.get(stem_name)
    if path is None or not path.exists():
        return jsonify(error="Pista no encontrada."), 404
    return send_file(path, as_attachment=True, download_name=f"{stem_name}.wav")


@app.get("/api/jobs/<job_id>/download-zip")
def download_zip(job_id: str):
    job = job_manager.get(job_id)
    if job is None or job.status != "done" or job.zip_path is None:
        return jsonify(error="Trabajo no disponible."), 404
    base = Path(job.original_filename).stem or "stems"
    return send_file(job.zip_path, as_attachment=True, download_name=f"{base}_stems.zip")


@app.post("/api/jobs/<job_id>/mix")
def download_mix(job_id: str):
    job = job_manager.get(job_id)
    if job is None or job.status != "done":
        return jsonify(error="Trabajo no disponible."), 404

    payload = request.get_json(silent=True) or {}
    raw_volumes = payload.get("volumes", {})
    if not isinstance(raw_volumes, dict):
        return jsonify(error="Formato de volúmenes inválido."), 400

    # Optional: limit the output to a subset of stems (e.g. a single one),
    # so a stem can be downloaded on its own with its volume already applied
    # instead of only as part of the full mix.
    requested_stems = payload.get("stems")
    if requested_stems is not None:
        if not isinstance(requested_stems, list) or not all(isinstance(s, str) for s in requested_stems):
            return jsonify(error="Formato de stems inválido."), 400
        stem_names = [name for name in requested_stems if name in job.stem_files]
        if not stem_names:
            return jsonify(error="Ninguna pista válida seleccionada."), 400
    else:
        stem_names = list(job.stem_files)

    volumes: dict[str, float] = {}
    for name in stem_names:
        try:
            volumes[name] = float(raw_volumes.get(name, 1.0))
        except (TypeError, ValueError):
            volumes[name] = 1.0

    stem_paths = {name: job.stem_files[name] for name in stem_names}
    try:
        wav_buffer = mix_stems(stem_paths, volumes)
    except Exception:
        log.exception("Could not build custom mix for job %s", job_id)
        return jsonify(error="No se pudo generar la mezcla."), 500

    base = Path(job.original_filename).stem or "mezcla"
    if len(stem_names) == 1:
        pct = round(volumes[stem_names[0]] * 100)
        download_name = f"{base}_{stem_names[0]}_{pct}pct.wav"
    else:
        download_name = f"{base}_mezcla.wav"

    return send_file(
        wav_buffer,
        mimetype="audio/wav",
        as_attachment=True,
        download_name=download_name,
    )


@app.post("/api/jobs/<job_id>/enhance-vocals")
def enhance_vocals(job_id: str):
    job = job_manager.get(job_id)
    if job is None or job.status != "done":
        return jsonify(error="Trabajo no disponible."), 404
    vocals_path = job.stem_files.get("vocals")
    if vocals_path is None or not vocals_path.exists():
        return jsonify(error="Este trabajo no tiene pista de voz."), 404

    out_path = jobs_dir() / job_id / "vocals_enhanced.wav"
    try:
        enhance_voice(vocals_path, out_path)
    except Exception:
        log.exception("Could not enhance vocals for job %s", job_id)
        return jsonify(error="No se pudo mejorar la voz."), 500

    job_manager.add_stem_file(job_id, "vocals_enhanced", out_path)
    return jsonify(stem="vocals_enhanced")


def _wait_for_server(url: str, timeout: float = 20.0) -> bool:
    """Espera a que el servidor Flask (arrancado en otro hilo) ya responda,
    para no abrir la ventana nativa contra una conexion que todavia falla."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(url, timeout=1)
            return True
        except (urllib.error.URLError, OSError):
            time.sleep(0.2)
    return False


def run(host: str = "127.0.0.1", port: int = 5177, show_window: bool = True) -> None:
    """Arranca el servidor Flask (en un hilo) y lo muestra en una ventana
    nativa de verdad (pywebview), no en el navegador del sistema -pedido
    explicito del usuario tras confundir la pestana del navegador con una
    app rota: todo el trabajo (incluido Demucs) sigue corriendo 100% dentro
    de este mismo proceso/`.exe`, en la maquina local, la ventana nativa solo
    cambia COMO se ve la interfaz, no donde corre el procesamiento."""
    server_thread = Thread(
        target=lambda: app.run(host=host, port=port, debug=False, use_reloader=False, threaded=True),
        daemon=True,
    )
    server_thread.start()

    url = f"http://{host}:{port}/"
    if not _wait_for_server(url):
        log.error("El servidor local no respondio a tiempo en %s", url)

    if not show_window:
        # Modo sin ventana (tests, servidor headless): bloquea en el hilo
        # del servidor en vez de salir inmediatamente.
        server_thread.join()
        return

    import webview

    # Off by default: without this, WebView2 silently swallows every
    # download (the stem/zip links and the mix/stem download buttons),
    # with no error and no dialog - just nothing happening on click.
    webview.settings["ALLOW_DOWNLOADS"] = True

    window = webview.create_window("Stem Splitter", url, width=1000, height=880, min_size=(760, 600))

    def confirm_close() -> bool:
        # Separating stems runs in a background thread tied to this same
        # process; closing the window would kill it mid-job with no way to
        # resume - exactly the kind of silent loss this app is meant to fix.
        # Ask first instead of closing outright.
        if not job_manager.has_active_job():
            return True
        return window.create_confirmation_dialog(
            "Separación en curso",
            "Hay una canción separándose. Si cierras ahora se perderá ese "
            "progreso. ¿Cerrar de todas formas?",
        )

    window.events.closing += confirm_close
    webview.start()


if __name__ == "__main__":
    run()
