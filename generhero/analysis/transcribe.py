"""Transcripción de instrumentos con altura (guitarra, bajo, teclado, voz).

Preferido: basic-pitch (Spotify, polifónico, ONNX). Fallback: pYIN monofónico + onsets.
"""
from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

import numpy as np

from ..model import NoteEvent

log = logging.getLogger(__name__)

RANGES = {  # (fmin, fmax) en Hz
    "guitar": (75.0, 1400.0),
    "rhythm": (75.0, 1400.0),
    "bass": (30.0, 400.0),
    "keys": (27.5, 4200.0),
    "vocals": (70.0, 1100.0),
}


MELODIA_TRICK = False
# Mitigación heurística, SIN calibrar con canciones reales: se descartan notas cuyo inicio
# cae donde el stem suena más de este nivel (dB) por debajo de sus partes fuertes
# (percentil 95 de RMS). No comprueba ataque ni altura: sólo energía de banda ancha.
STEM_GATE_DB = -28.0
# pYIN: una nota sólo entra si la mediana de la probabilidad de voz (voiced_prob) de sus
# frames llega a este valor. Punto de partida SIN calibrar (artefacto de investigación
# art_15a71c5d, regla 2: < 0.5 = no jugable). Sólo aplica a pYIN; basic-pitch tiene su
# propio umbral de onset/frame y los valores no son comparables.
PYIN_MIN_VOICED_PROB = 0.5


def gate_by_stem_energy(events: list[NoteEvent], y: np.ndarray, sr: int,
                        floor_db: float = STEM_GATE_DB, hop: int = 512,
                        attack: float = 0.15) -> list[NoteEvent]:
    """Descarta notas cuyo inicio cae donde el stem está casi en silencio.

    Objetivo: el sangrado débil que Demucs deja en cada stem. Limitación: es RMS de banda
    ancha en los primeros `attack` segundos; NO distingue el ataque del instrumento de
    sangrado fuerte, armónicos de distorsión o ruido, ni valida la altura transcrita."""
    if not events or y.size == 0:
        return events
    import librosa
    rms = librosa.feature.rms(y=y, frame_length=2048, hop_length=hop)[0]
    active = rms[rms > 1e-6]
    if active.size == 0:
        return []
    floor = float(np.percentile(active, 95)) * 10 ** (floor_db / 20)
    n = len(rms)
    out = []
    for e in events:
        a = min(max(0, int(e.start * sr / hop)), n - 1)
        b = min(max(a + 1, int(min(e.end, e.start + attack) * sr / hop) + 1), n)
        if float(rms[a:b].max()) >= floor:
            out.append(e)
    return out


def _basic_pitch_backend():
    import onnxruntime  # noqa: F401

    def skip_optional_backend_warnings(record: logging.LogRecord) -> bool:
        return not (
            record.levelno == logging.WARNING
            and Path(record.pathname).parent.name == "basic_pitch"
            and record.getMessage().startswith((
                "Coremltools is not installed.",
                "tflite-runtime is not installed.",
                "Tensorflow is not installed.",
            ))
        )

    root = logging.getLogger()
    root.addFilter(skip_optional_backend_warnings)
    try:
        from basic_pitch import ICASSP_2022_MODEL_PATH
        from basic_pitch.inference import predict
    finally:
        root.removeFilter(skip_optional_backend_warnings)
    return ICASSP_2022_MODEL_PATH, predict


def basic_pitch_available() -> bool:
    try:
        _basic_pitch_backend()
        return True
    except Exception:
        return False


def transcribe_basic_pitch(y: np.ndarray, sr: int, instrument: str) -> list[NoteEvent]:
    import soundfile as sf
    model_path, predict = _basic_pitch_backend()

    fmin, fmax = RANGES.get(instrument, (40.0, 3000.0))
    params = dict(onset_threshold=0.5, frame_threshold=0.3, minimum_note_length=70)
    if instrument == "bass":
        params.update(onset_threshold=0.45, frame_threshold=0.25, minimum_note_length=80)
    elif instrument in ("guitar", "rhythm"):
        params.update(onset_threshold=0.55)
    fd, path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        sf.write(path, y, sr)
        # melodia_trick=False: el "melodia trick" de basic-pitch crea notas a partir de la
        # energía de frames que quedó sin onset asociado. En stems de Demucs es una fuente
        # probable de notas no tocadas (sangrado, reverb). Sin él, toda nota parte de un pico
        # del mapa de onsets (salida del modelo + subidas de energía de frames, infer_onsets),
        # lo que NO garantiza un ataque real del instrumento. Pendiente medir el efecto.
        _, _, events = predict(path, model_path, minimum_frequency=fmin,
                               maximum_frequency=fmax, multiple_pitch_bends=False,
                               melodia_trick=MELODIA_TRICK, **params)
    finally:
        os.unlink(path)
    out = [NoteEvent(float(s), float(e), int(p), float(a)) for s, e, p, a, *_ in events]
    if instrument == "bass":
        out = fix_octaves(_drop_harmonics(out))
    else:
        out = _drop_overtones(out)
    return sorted(out, key=lambda n: (n.start, n.pitch))


_OVERTONES = {12, 19, 24, 28, 31}


def _drop_overtones(events: list[NoteEvent], win: float = 0.04) -> list[NoteEvent]:
    """Quita alturas que son armónicos (8ª, 12ª, 15ª...) de una nota más grave del mismo
    ataque y no más fuertes que ella. Un power chord (raíz + 5ª + 8ª) sobrevive por la 5ª."""
    events = sorted(events, key=lambda e: e.start)
    out: list[NoteEvent] = []
    i = 0
    while i < len(events):
        j = i
        while j + 1 < len(events) and events[j + 1].start - events[i].start <= win:
            j += 1
        grp = sorted(events[i:j + 1], key=lambda e: e.pitch)
        keep: list[NoteEvent] = []
        for e in grp:
            harmonic = any((e.pitch - k.pitch) in _OVERTONES and e.velocity <= 1.15 * k.velocity
                           for k in keep)
            if not harmonic:
                keep.append(e)
        # Redundante: una 5ª justa (+7) transcrita nunca se marca como armónico (7 no está en
        # _OVERTONES y las notas conservadas debajo de ella están a < 7 semitonos), así que ya
        # está en `keep` y esta rama no agrega nada. Sólo reusa eventos transcritos; no crea
        # alturas nuevas.
        pcs = {(e.pitch - grp[0].pitch) % 12 for e in grp}
        if len(keep) == 1 and 7 in pcs:
            fifth = next((e for e in grp if (e.pitch - grp[0].pitch) == 7), None)
            if fifth is not None:
                keep.append(fifth)
        out.extend(keep)
        i = j + 1
    return out


def fix_octaves(events: list[NoteEvent], radius: int = 4) -> list[NoteEvent]:
    """Corrige errores de octava en líneas monofónicas comparando con la mediana local."""
    if len(events) < 3:
        return events
    pitches = np.array([e.pitch for e in events], dtype=float)
    for i, e in enumerate(events):
        lo, hi = max(0, i - radius), min(len(events), i + radius + 1)
        neigh = np.delete(pitches[lo:hi], i - lo)
        med = float(np.median(neigh))
        best = e.pitch
        for cand in (e.pitch - 12, e.pitch + 12):
            if abs(cand - med) + 2 < abs(best - med):
                best = cand
        if best != e.pitch and abs(e.pitch - med) >= 9:
            e.pitch = best
    return events


def _drop_harmonics(events: list[NoteEvent], win: float = 0.04) -> list[NoteEvent]:
    """En bajo, basic-pitch suele reportar armónicos (octava, 12ª). Nos quedamos con la
    nota más grave de cada ataque y sólo agregamos otra si está a <= 7 semitonos."""
    events = sorted(events, key=lambda e: e.start)
    out: list[NoteEvent] = []
    i = 0
    while i < len(events):
        j = i
        while j + 1 < len(events) and events[j + 1].start - events[i].start <= win:
            j += 1
        grp = sorted(events[i:j + 1], key=lambda e: e.pitch)
        root = grp[0]
        out.append(root)
        for e in grp[1:]:
            if e.pitch - root.pitch <= 7 and e.velocity >= 0.8 * root.velocity:
                out.append(e)
        i = j + 1
    return out


def transcribe_pyin(y: np.ndarray, sr: int, instrument: str,
                    min_voiced_prob: float = PYIN_MIN_VOICED_PROB) -> list[NoteEvent]:
    """Transcripción monofónica: pYIN + detección de onsets. Las notas cuya probabilidad de
    voz mediana es menor que `min_voiced_prob` se descartan (altura poco fiable: sangrado,
    reverb, ruido) en vez de presentarse como notas confirmadas."""
    import librosa
    sr_a, hop = 22050, 256
    if sr != sr_a:
        y = librosa.resample(y, orig_sr=sr, target_sr=sr_a)
    fmin, fmax = RANGES.get(instrument, (60.0, 1500.0))
    f0, voiced, prob = librosa.pyin(y, fmin=fmin, fmax=fmax, sr=sr_a, frame_length=2048,
                                    hop_length=hop)
    rms = librosa.feature.rms(y=y, frame_length=2048, hop_length=hop)[0]
    n = min(len(f0), len(rms))
    f0, voiced, rms = f0[:n], voiced[:n], rms[:n]
    prob = np.nan_to_num(np.asarray(prob, dtype=float)[:n], nan=0.0)
    gate = np.percentile(rms[rms > 0], 30) if np.any(rms > 0) else 0
    onsets = set(librosa.onset.onset_detect(y=y, sr=sr_a, hop_length=hop, backtrack=True,
                                            units="frames", delta=0.06).tolist())
    midi = np.where(voiced, librosa.hz_to_midi(np.nan_to_num(f0, nan=1.0)), np.nan)
    events: list[NoteEvent] = []
    cur_start, cur_pitches = None, []

    def close(end_frame):
        nonlocal cur_start, cur_pitches
        if cur_start is not None and len(cur_pitches) >= 3 \
                and float(np.median(prob[cur_start:end_frame])) >= min_voiced_prob:
            p = int(round(float(np.median(cur_pitches))))
            vel = float(np.clip(rms[cur_start:end_frame].mean() / (rms.max() + 1e-9) * 2.5, 0.1, 1))
            events.append(NoteEvent(cur_start * hop / sr_a, end_frame * hop / sr_a, p, vel))
        cur_start, cur_pitches = None, []

    for i in range(n):
        ok = voiced[i] and rms[i] > gate and not np.isnan(midi[i])
        if not ok:
            close(i)
            continue
        if cur_start is None:
            cur_start, cur_pitches = i, [midi[i]]
            continue
        med = np.median(cur_pitches[-5:])
        changed = abs(midi[i] - med) > 0.8 and (i + 2 < n and not np.isnan(midi[i + 2])
                                                 and abs(midi[i + 2] - med) > 0.8)
        if i in onsets or changed:
            close(i)
            cur_start, cur_pitches = i, [midi[i]]
        else:
            cur_pitches.append(midi[i])
    close(n)
    if instrument in ("bass", "vocals"):
        events = fix_octaves(events)
    return events


def transcribe_pitched(y_mono: np.ndarray, sr: int, instrument: str,
                       use_basic_pitch: bool = True) -> tuple[list[NoteEvent], str]:
    if instrument != "vocals" and use_basic_pitch and basic_pitch_available():
        try:
            evs = transcribe_basic_pitch(y_mono, sr, instrument)
            return gate_by_stem_energy(evs, y_mono, sr), "basic-pitch"
        except Exception as e:  # pragma: no cover
            log.warning("basic-pitch falló (%s); usando pYIN", e)
    return gate_by_stem_energy(transcribe_pyin(y_mono, sr, instrument), y_mono, sr), "pyin"
