"""Servidor local: subir canción (+ MIDI opcional), generar, descargar y probar el chart."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import sys
import threading
import traceback
import uuid
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path

import re

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from ..config import Options
from ..model import DIFFICULTIES, INSTRUMENTS, SongMeta
from ..song_names import lyrics_identity, parse_audio_name

log = logging.getLogger("generhero.web")

STATIC = Path(__file__).parent / "static"
BASE = Path(os.environ.get("GENERHERO_HOME", Path.cwd() / "generhero_data"))
JOBS_DIR = BASE / "jobs"
OUTPUT_DIR = Path(os.environ.get("GENERHERO_OUTPUT", Path.cwd() / "output"))

# Páginas que pueden usar este generador local: la propia PC y la web publicada.
# Se pueden agregar más con la variable GENERHERO_ALLOWED_ORIGINS (separadas por coma).
PUBLISHED_ORIGINS: list[str] = ["https://generhero.vercel.app"]
ALLOWED_ORIGINS = PUBLISHED_ORIGINS + [
    o.strip() for o in os.environ.get("GENERHERO_ALLOWED_ORIGINS", "").split(",") if o.strip()]
LOCAL_ORIGIN_RE = r"https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?"


def origin_allowed(origin: str | None) -> bool:
    if not origin:
        return True  # sin Origin = no es un pedido cross-site de un navegador
    return origin in ALLOWED_ORIGINS or re.fullmatch(LOCAL_ORIGIN_RE, origin) is not None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if sys.platform != "win32":
        yield
        return
    loop = asyncio.get_running_loop()
    previous_handler = loop.get_exception_handler()

    def handle_loop_error(loop, context):
        exc = context.get("exception")
        if isinstance(exc, ConnectionResetError) and getattr(exc, "winerror", None) == 10054:
            frames = traceback.extract_tb(exc.__traceback__)
            if frames and frames[-1].name == "_call_connection_lost" and (
                Path(frames[-1].filename).parent.name == "asyncio"
                and Path(frames[-1].filename).name == "proactor_events.py"
            ):
                log.debug("El cliente cerró la conexión antes de que asyncio terminara de cerrarla.")
                return
        if previous_handler is None:
            loop.default_exception_handler(context)
        else:
            previous_handler(loop, context)

    loop.set_exception_handler(handle_loop_error)
    try:
        yield
    finally:
        loop.set_exception_handler(previous_handler)


app = FastAPI(title="GenerHero", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_origin_regex=LOCAL_ORIGIN_RE,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["X-GenerHero", "Content-Type"],
)


# Registrado después de CORS => queda por fuera y ve también las respuestas de preflight.
@app.middleware("http")
async def guard_origin(request: Request, call_next):
    """Bloquea pedidos de otros sitios web (evita que cualquier página use tu generador)."""
    origin = request.headers.get("origin")
    if request.url.path.startswith("/api/") and not origin_allowed(origin):
        return JSONResponse({"detail": "Origen no permitido"}, status_code=403)
    if request.method == "OPTIONS" and origin_allowed(origin):
        resp = await call_next(request)
        # Chrome pide permiso explícito para que una web pública hable con localhost
        resp.headers["Access-Control-Allow-Private-Network"] = "true"
        return resp
    return await call_next(request)

_jobs: dict[str, dict] = {}
_gpu_lock = threading.Lock()  # un trabajo pesado a la vez


def _save_upload(up: UploadFile, folder: Path, name: str | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    fname = name or Path(up.filename or "file").name
    path = folder / fname
    with path.open("wb") as f:
        shutil.copyfileobj(up.file, f)
    return path


_caps_cache: dict | None = None


@app.get("/api/capabilities")
def capabilities():
    global _caps_cache
    if _caps_cache is None:
        _caps_cache = _compute_capabilities()
    return _caps_cache


def _compute_capabilities() -> dict:
    from ..analysis.lyrics import whisper_available
    from ..analysis.stems import demucs_available
    from ..analysis.transcribe import basic_pitch_available
    cuda = False
    try:
        import torch
        cuda = bool(torch.cuda.is_available())
    except Exception:
        pass
    return {
        "instruments": INSTRUMENTS,
        "difficulties": DIFFICULTIES,
        "demucs": demucs_available(),
        "basic_pitch": basic_pitch_available(),
        "whisper": whisper_available(),
        "cuda": cuda,
        "output_dir": str(OUTPUT_DIR.resolve()),
        "default_songs_dir": str(Path.home() / "Documents" / "Clone Hero" / "Songs"),
    }


# ------------------------------------------------------------------------------ letra
@app.get("/api/audio/metadata")
def audio_metadata(filename: str):
    return asdict(parse_audio_name(Path(filename).stem))


@app.get("/api/lyrics")
def lyrics(artist: str = "", title: str = "", duration: float | None = None):
    """Busca la letra original (LRCLIB) para mostrarla y editarla antes de generar."""
    from ..analysis.lyrics_online import fetch_lyrics, lines_to_text
    found = fetch_lyrics(artist, title, duration)
    if not found:
        artist, title = lyrics_identity(artist, title)
        return {"found": False, "title": title, "artist": artist}
    return {"found": True, "synced": found.synced, "source": found.source,
            "text": lines_to_text(found.lines), "lines": len([l for l in found.lines if l.text])}


# ------------------------------------------------------------------------------ MIDI
@app.post("/api/midi/inspect")
def midi_inspect(midi: UploadFile = File(...)):
    from ..symbolic.midi_input import auto_assign, inspect_midi
    token = uuid.uuid4().hex[:12]
    path = _save_upload(midi, JOBS_DIR / "midi" / token, "reference.mid")
    try:
        infos = inspect_midi(path)
    except Exception as e:
        raise HTTPException(400, f"No se pudo leer el MIDI: {e}")
    return {"token": token, "tracks": [asdict(i) for i in infos], "assign": auto_assign(infos)}


# ------------------------------------------------------------------------------ trabajos
def _run_job(job_id: str, audio: Path | None, midi: Path | None, meta: SongMeta,
             opts: Options) -> None:
    from ..pipeline import NoPlayableChartError, generate
    job = _jobs[job_id]

    def progress(p: float, msg: str) -> None:
        job["progress"] = round(p, 1)
        job["message"] = msg
        job["log"].append(msg)

    with _gpu_lock:
        job["status"] = "running"
        try:
            res = generate(audio, OUTPUT_DIR, meta, opts, midi_path=midi, progress=progress,
                           mix_out=JOBS_DIR / job_id / ORIGINAL_MIX)
            (JOBS_DIR / job_id / "preview.json").write_text(json.dumps(res.preview),
                                                            encoding="utf-8")
            job.update(status="done", folder=str(res.folder), zip=str(res.zip_path),
                       report=res.report)
        except NoPlayableChartError as e:
            job.update(status="error", error=str(e))
        except Exception as e:
            log.exception("Fallo el trabajo %s", job_id)
            job.update(status="error", error=f"{e}", trace=traceback.format_exc())


@app.post("/api/jobs")
def create_job(audio: UploadFile | None = File(None), midi: UploadFile | None = File(None),
               midi_token: str | None = Form(None), meta: str = Form("{}"),
               options: str = Form("{}")):
    job_id = uuid.uuid4().hex[:12]
    folder = JOBS_DIR / job_id
    audio_path = _save_upload(audio, folder) if audio is not None and audio.filename else None
    midi_path = None
    if midi is not None and midi.filename:
        midi_path = _save_upload(midi, folder, "reference.mid")
    elif midi_token:
        cand = JOBS_DIR / "midi" / Path(midi_token).name / "reference.mid"
        if cand.exists():
            midi_path = cand
    if audio_path is None and midi_path is None:
        raise HTTPException(400, "Subí un audio (y opcionalmente un MIDI).")
    m = json.loads(meta or "{}")
    o = json.loads(options or "{}")
    song_meta = SongMeta(**{k: v for k, v in m.items() if k in SongMeta.__dataclass_fields__})
    if audio_path is not None and not m.get("name"):
        inferred = parse_audio_name(audio_path.stem)
        song_meta.name = inferred.title
        if inferred.artist and song_meta.artist in ("", "Unknown"):
            song_meta.artist = inferred.artist
        if not song_meta.album:
            song_meta.album = inferred.album
    opts = Options(**{k: v for k, v in o.items() if k in Options.__dataclass_fields__})
    if opts.midi_track_map:
        opts.midi_track_map = {k: int(v) for k, v in opts.midi_track_map.items() if v not in (None, "", -1, "-1")}
    try:
        opts.validate()
    except ValueError as e:
        raise HTTPException(400, str(e))
    _jobs[job_id] = {"id": job_id, "status": "queued", "progress": 0, "message": "En cola",
                     "log": [], "name": song_meta.name, "artist": song_meta.artist}
    threading.Thread(target=_run_job, args=(job_id, audio_path, midi_path, song_meta, opts),
                     daemon=True).start()
    return {"id": job_id}


def _job(job_id: str) -> dict:
    job = _jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "Trabajo no encontrado")
    return job


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    job = _job(job_id)
    out = {k: v for k, v in job.items() if k not in ("trace",)}
    out["log"] = job["log"][-30:]
    return out


@app.get("/api/jobs/{job_id}/preview")
def job_preview(job_id: str):
    p = JOBS_DIR / Path(job_id).name / "preview.json"
    if not p.exists():
        raise HTTPException(404, "Sin vista previa todavía")
    return JSONResponse(json.loads(p.read_text(encoding="utf-8")))


@app.get("/api/jobs/{job_id}/audio")
def job_audio(job_id: str):
    job = _job(job_id)
    if job.get("status") != "done":
        raise HTTPException(404, "Todavía no está listo")
    folder = Path(job["folder"])
    f = folder / "song.ogg"
    if not f.exists():
        raise HTTPException(404, "Este chart no tiene audio")
    stems = [folder / f"{n}.ogg" for n in STEM_FILES if (folder / f"{n}.ogg").exists()]
    if stems:
        # Con stems exportados, song.ogg es sólo el resto ("other"). Preferir la mezcla
        # original que escribió el pipeline; si no existe (carpeta generada antes de este
        # cambio), reconstruirla sumando stems: es una APROXIMACIÓN (separación estimada +
        # segunda compresión Vorbis), no el MP3 original.
        orig = JOBS_DIR / Path(job_id).name / ORIGINAL_MIX
        f = orig if orig.exists() else _full_mix(f, stems,
                                                 JOBS_DIR / Path(job_id).name / "full_mix.ogg")
    return FileResponse(f, media_type="audio/ogg")


STEM_FILES = ("guitar", "rhythm", "bass", "keys", "drums", "vocals")
ORIGINAL_MIX = "original_mix.ogg"  # fuera de la carpeta de la canción: no entra en el .zip


def _read_audio(path: Path) -> tuple["np.ndarray", int]:
    import numpy as np
    import soundfile as sf
    with sf.SoundFile(str(path)) as fh:
        sr = fh.samplerate
        blocks = [b.copy() for b in fh.blocks(blocksize=65536, dtype="float32", always_2d=True)]
    data = np.concatenate(blocks) if blocks else np.zeros((0, 2), dtype=np.float32)
    if data.shape[1] == 1:
        data = np.repeat(data, 2, axis=1)
    return data[:, :2], sr


def _full_mix(song: Path, stems: list[Path], cache: Path) -> Path:
    """song.ogg + stems sumados (cacheado por trabajo)."""
    newest = max(p.stat().st_mtime for p in [song, *stems])
    if cache.exists() and cache.stat().st_mtime >= newest:
        return cache
    from ..analysis.audio import write_ogg
    mix, sr = _read_audio(song)
    for p in stems:
        d, _ = _read_audio(p)
        n = min(len(mix), len(d))
        mix = mix[:n] + d[:n]
    cache.parent.mkdir(parents=True, exist_ok=True)
    write_ogg(cache, mix.T, sr)  # normaliza si la suma pasa de 1.0
    return cache


@app.get("/api/jobs/{job_id}/stem/{name}")
def job_stem(job_id: str, name: str):
    job = _job(job_id)
    f = Path(job["folder"]) / f"{Path(name).name}.ogg"
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="audio/ogg")


DEMO_INSTRUMENTS = ("guitar", "bass", "drums", "vocals", "keys")


@app.get("/api/jobs/{job_id}/tracks")
def job_tracks(job_id: str):
    """Qué puede usar la demo: instrumentos con stem + backing escritos por el pipeline con
    la misma fuente y ganancia que original_mix.ogg. Sin ellos, modo de mezcla única."""
    job = _job(job_id)
    if job.get("status") != "done":
        raise HTTPException(404, "Todavía no está listo")
    folder, jdir = Path(job["folder"]), JOBS_DIR / Path(job_id).name
    ok = [i for i in DEMO_INSTRUMENTS
          if (folder / f"{i}.ogg").exists() and (jdir / f"backing_{i}.ogg").exists()]
    return {"instruments": ok, "mix": (jdir / ORIGINAL_MIX).exists() or (folder / "song.ogg").exists()}


@app.get("/api/jobs/{job_id}/backing/{inst}")
def job_backing(job_id: str, inst: str):
    """original_mix − stem(inst), precalculado en float32 por el pipeline. No se reconstruye
    a partir de OGG decodificados: si no existe, 404 y la demo usa la mezcla única."""
    _job(job_id)
    if inst not in DEMO_INSTRUMENTS:
        raise HTTPException(404)
    f = JOBS_DIR / Path(job_id).name / f"backing_{inst}.ogg"
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="audio/ogg")


@app.get("/api/jobs/{job_id}/download")
def job_download(job_id: str):
    job = _job(job_id)
    if job.get("status") != "done":
        raise HTTPException(404, "Todavía no está listo")
    z = Path(job["zip"])
    return FileResponse(z, filename=z.name, media_type="application/zip")


@app.post("/api/jobs/{job_id}/install")
def job_install(job_id: str, songs_dir: str = Form(...)):
    """Copia la carpeta generada a la carpeta Songs de Clone Hero / YARG."""
    job = _job(job_id)
    if job.get("status") != "done":
        raise HTTPException(400, "Todavía no está listo")
    dest_root = Path(songs_dir).expanduser()
    if not dest_root.exists():
        raise HTTPException(400, f"No existe la carpeta: {dest_root}")
    src = Path(job["folder"])
    dest = dest_root / src.name
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest)
    return {"installed": str(dest)}


# ------------------------------------------------------------------------------ probar charts existentes
@app.post("/api/preview-upload")
def preview_upload(chart: UploadFile = File(...), audio: UploadFile | None = File(None)):
    """Cargar un notes.mid / notes.chart (+ audio) para verlo y jugarlo en la demo."""
    from ..formats.readers import read_any
    from ..pipeline import chart_to_preview
    job_id = "pv" + uuid.uuid4().hex[:10]
    folder = JOBS_DIR / job_id
    suffix = Path(chart.filename or "notes.mid").suffix.lower() or ".mid"
    cpath = _save_upload(chart, folder, "notes" + suffix)
    try:
        ch = read_any(cpath)
    except Exception as e:
        raise HTTPException(400, f"No se pudo leer el chart: {e}")
    (folder / "preview.json").write_text(json.dumps(chart_to_preview(ch)), encoding="utf-8")
    job = {"id": job_id, "status": "done", "progress": 100, "message": "Chart cargado", "log": [],
           "folder": str(folder), "zip": "", "name": ch.meta.name, "artist": ch.meta.artist}
    if audio is not None and audio.filename:
        _save_upload(audio, folder, "song" + (Path(audio.filename).suffix or ".ogg"))
        src = next(folder.glob("song.*"))
        if src.name != "song.ogg":
            src.rename(folder / "song.ogg")
    _jobs[job_id] = job
    return {"id": job_id}


# La web (los mismos archivos que se publican en Vercel), servida en la raíz.
app.mount("/", StaticFiles(directory=STATIC, html=True), name="web")


def main(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    import uvicorn
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    threading.Thread(target=capabilities, daemon=True).start()  # precarga (torch tarda)
    if open_browser:
        import webbrowser
        threading.Timer(1.5, lambda: webbrowser.open(f"http://{host}:{port}")).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")
