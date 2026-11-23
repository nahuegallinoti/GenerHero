"""Transcripción de batería (ADT clásica por perfil de bandas).

1. Se calcula el flujo espectral (aumento de energía) en 5 bandas:
   sub (bombo), grave-medio (cuerpo de caja / toms), medio, ruido (cascabel de caja) y agudo
   (platillos).
2. Se detectan golpes sobre el máximo de las bandas normalizadas.
3. Cada golpe se clasifica (multi-etiqueta) por el PERFIL relativo entre bandas, lo que evita
   el cruce típico (la caja no dispara bombos falsos, el hi-hat no dispara cajas).
4. Platillos: hi-hat (decaimiento corto) vs crash (largo). Toms: agudo/medio/piso por centroide.
"""
from __future__ import annotations

import numpy as np

from ..model import NoteEvent

SR_D = 44100
HOP = 256
BANDS = {
    "sub": (35, 110),
    "lowmid": (120, 350),
    "mid": (350, 1500),
    "noise": (1500, 5000),
    "high": (6000, 16000),
}


def _band_flux(S: np.ndarray, freqs: np.ndarray, lo: float, hi: float) -> np.ndarray:
    band = np.log1p(10 * S[(freqs >= lo) & (freqs < hi)])
    flux = np.maximum(0, np.diff(band, axis=1, prepend=band[:, :1])).mean(0)
    ref = np.percentile(flux, 99.5) + 1e-9
    return flux / ref


def _otsu(values: list[float], bins: int = 64) -> float:
    """Umbral que mejor separa dos grupos (golpe real vs. sangrado) en escala log."""
    x = np.log(np.asarray(values, dtype=float) + 1e-4)
    if len(x) < 16 or x.max() - x.min() < 1e-6:
        return 0.0
    hist, edges = np.histogram(x, bins=bins)
    p = hist / hist.sum()
    centers = (edges[:-1] + edges[1:]) / 2
    w0 = np.cumsum(p)
    m0 = np.cumsum(p * centers)
    mt = m0[-1]
    w1 = 1 - w0
    valid = (w0 > 0.02) & (w1 > 0.02)
    between = np.where(valid, (mt * w0 - m0) ** 2 / (w0 * w1 + 1e-12), 0)
    k = int(np.argmax(between))
    return float(np.exp(edges[k + 1]) - 1e-4)


_GRID = np.array([0, 0.25, 1 / 3, 0.5, 2 / 3, 0.75, 1.0])


def _grid_dist(times: np.ndarray, beats: np.ndarray) -> np.ndarray:
    """Distancia (s) de cada tiempo a la posición de grilla más cercana (16avos o tresillos)."""
    i = np.clip(np.searchsorted(beats, times) - 1, 0, len(beats) - 2)
    span = beats[i + 1] - beats[i]
    p = (times - beats[i]) / span
    return np.min(np.abs(p[:, None] - _GRID[None, :]), axis=1) * span


def grid_calibrate(events: list[NoteEvent], beats: np.ndarray, tol: float = 0.02,
                   labels: tuple[str, ...] = ("kick", "snare", "hihat", "crash")) -> list[NoteEvent]:
    """Calibra el umbral de cada pieza con la grilla rítmica de ESTA canción.

    Los golpes reales caen en la grilla (16avos / tresillos); el sangrado de otros
    instrumentos cae al azar. Por deciles de intensidad, se descartan los rangos cuyos golpes
    no caen en la grilla claramente por encima del azar."""
    beats = np.asarray(beats)
    if len(beats) < 16:
        return events
    rng = np.random.default_rng(0)
    rnd = rng.uniform(beats[0], beats[-1], 4000)
    base = float(np.mean(_grid_dist(rnd, beats) < tol))
    out = [e for e in events if e.label not in labels]
    for lab in labels:
        evs = [e for e in events if e.label == lab and beats[0] <= e.start < beats[-1]]
        if len(evs) < 30:
            out.extend(e for e in events if e.label == lab)
            continue
        vel = np.array([e.velocity for e in evs])
        on = _grid_dist(np.array([e.start for e in evs]), beats) < tol
        order = np.argsort(vel)
        deciles = np.array_split(order, 10)
        ratios = [float(on[d].mean()) for d in deciles]
        top = max(np.mean(ratios[-3:]), base + 1e-3)
        need = base + 0.45 * (top - base)
        cut = 0
        for k in range(9, -1, -1):  # desde el más fuerte hacia abajo
            if ratios[k] < need:
                cut = k + 1
                break
        keep_idx = np.concatenate(deciles[cut:]) if cut < 10 else np.array([], dtype=int)
        out.extend(evs[i] for i in keep_idx)
        out.extend(e for e in events if e.label == lab and not (beats[0] <= e.start < beats[-1]))
    return sorted(out, key=lambda e: e.start)


def transcribe_drums(y_mono: np.ndarray, sr: int, sensitivity: float = 1.0,
                     beats: np.ndarray | None = None) -> list[NoteEvent]:
    import librosa
    if sr != SR_D:
        y_mono = librosa.resample(y_mono, orig_sr=sr, target_sr=SR_D)
    S = np.abs(librosa.stft(y_mono, n_fft=2048, hop_length=HOP))
    freqs = librosa.fft_frequencies(sr=SR_D, n_fft=2048)
    t = librosa.frames_to_time(np.arange(S.shape[1]), sr=SR_D, hop_length=HOP)
    flux = {k: _band_flux(S, freqs, lo, hi) for k, (lo, hi) in BANDS.items()}
    curve = np.max(np.stack([flux[k] for k in BANDS]), axis=0)
    wait = int(0.04 * SR_D / HOP)
    peaks = librosa.util.peak_pick(curve, pre_max=3, post_max=3, pre_avg=12, post_avg=6,
                                   delta=0.07 / sensitivity, wait=wait)
    high_energy = S[(freqs >= 6000) & (freqs < 16000)].sum(0)
    lm_mask = (freqs >= 70) & (freqs < 450)
    win = int(0.35 * SR_D / HOP)

    events: list[NoteEvent] = []
    toms: list[tuple[int, float, float]] = []
    vals = []
    for f in peaks:
        sl = slice(max(0, f - 1), f + 3)
        vals.append({k: float(flux[k][sl].max()) for k in BANDS})
    # umbral por canción: con grilla de tempo se calibra después (grid_calibrate); sin
    # grilla, Otsu sobre los valores de cada banda en los golpes
    base = 0.28 / sensitivity
    if beats is not None:
        th = {k: base for k in ("sub", "noise", "high")}
    else:
        th = {k: max(base, _otsu([v[k] for v in vals]) / sensitivity) for k in ("sub", "noise", "high")}
    for f, v in zip(peaks, vals):
        kb, lm, md, nz, hi = v["sub"], v["lowmid"], v["mid"], v["noise"], v["high"]
        kick = kb > th["sub"] and kb >= 0.6 * lm and kb >= 0.5 * nz
        snare = nz > th["noise"] and (lm > 0.2 or md > 0.25) and nz >= 0.55 * hi
        cym = hi > min(th["high"], 0.5) and (not snare or hi > 1.6 * nz or hi > 0.75)
        tom = (not snare and not kick and lm > 0.4 and lm > 1.3 * kb and nz < 0.5 * lm)
        if kick:
            events.append(NoteEvent(t[f], t[f] + 0.05, 36, kb, "kick"))
        if snare:
            events.append(NoteEvent(t[f], t[f] + 0.05, 38, nz, "snare"))
        if cym:
            start = high_energy[f]
            later = high_energy[min(len(high_energy) - 1, f + win)]
            long_decay = later / (start + 1e-9) > 0.35
            label = "crash" if (long_decay and hi > 0.5) else "hihat"
            events.append(NoteEvent(t[f], t[f] + 0.05, 49 if label == "crash" else 42,
                                    hi, label))
        if tom:
            spec = S[lm_mask, f]
            centroid = float((spec * freqs[lm_mask]).sum() / (spec.sum() + 1e-9))
            toms.append((f, centroid, lm))
    if toms:
        cents = np.array([c for _, c, _ in toms])
        lo, hi_c = np.percentile(cents, 33), np.percentile(cents, 67)
        for f, c, strength in toms:
            label = "tom_high" if c >= hi_c else ("tom_mid" if c >= lo else "tom_floor")
            events.append(NoteEvent(t[f], t[f] + 0.05, 45, strength, label))
    events.sort(key=lambda e: e.start)
    if beats is not None and len(beats) >= 16:
        from .tempo import refine_event_times
        events = grid_calibrate(refine_event_times(events, y_mono, SR_D), beats)
    return _normalize_velocity(events)


def _normalize_velocity(events: list[NoteEvent]) -> list[NoteEvent]:
    """Intensidad 0..1 relativa a cada pieza (percentil 95 = 1)."""
    by: dict[str, list[NoteEvent]] = {}
    for e in events:
        by.setdefault(e.label or "", []).append(e)
    for evs in by.values():
        ref = float(np.percentile([e.velocity for e in evs], 95)) or 1.0
        for e in evs:
            e.velocity = float(min(1.0, e.velocity / ref))
    return events
