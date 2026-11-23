"""Detección de tempo/beats y construcción del tempo map.

Como hacen los charters humanos ("tempo mapping"), el tempo map sigue al audio: cada tiempo
detectado cae exactamente en un tiempo del chart. Si el tempo es estable se ajusta una recta
(tempo constante); si cambia, se ajustan tramos.
"""
from __future__ import annotations

import numpy as np

from ..model import RES, TempoEvent, TempoMap, TimeSig

SR_A = 22050
HOP = 256


def _onset_env(y: np.ndarray, sr: int) -> np.ndarray:
    import librosa
    if sr != SR_A:
        y = librosa.resample(y, orig_sr=sr, target_sr=SR_A)
    env = librosa.onset.onset_strength(y=y, sr=SR_A, hop_length=HOP, aggregate=np.median)
    return env / (np.max(env) + 1e-9)


def _fix_gaps(beats: np.ndarray) -> np.ndarray:
    """Corrige beats faltantes (IBI ~2x) o duplicados (IBI ~0.5x)."""
    if len(beats) < 4:
        return beats
    med = np.median(np.diff(beats))
    out = [beats[0]]
    for b in beats[1:]:
        d = b - out[-1]
        if d < 0.6 * med:
            continue
        n = int(round(d / med))
        if n >= 2 and abs(d / n - med) / med < 0.15:
            for _ in range(1, n):
                out.append(out[-1] + d / n)
        out.append(b)
    return np.array(out)


def smooth_beats(beats: np.ndarray, tol: float = 0.025, min_seg: int = 8) -> np.ndarray:
    """Ajusta rectas por tramos de tempo estable (quita el jitter del detector)."""
    beats = _fix_gaps(np.asarray(beats, dtype=float))
    n = len(beats)
    if n < 6:
        return beats
    ibi = np.diff(beats)
    from scipy.ndimage import median_filter
    sm = median_filter(ibi, size=min(9, len(ibi) | 1), mode="nearest")
    bounds = [0]
    seg_mean = sm[0]
    k = 1
    while k < len(sm):
        if abs(sm[k] - seg_mean) / seg_mean > tol:
            # ¿el cambio se sostiene?
            ahead = sm[k:k + min_seg]
            if len(ahead) >= min(min_seg, len(sm) - k) and np.all(np.abs(ahead - seg_mean) / seg_mean > tol):
                bounds.append(k)
                seg_mean = np.median(ahead)
                k += 1
                continue
        cnt = k - bounds[-1] + 1
        seg_mean = seg_mean + (sm[k] - seg_mean) / cnt
        k += 1
    bounds.append(n - 1)
    return _piecewise_fit(beats, bounds)


def _piecewise_fit(beats: np.ndarray, bounds: list[int]) -> np.ndarray:
    """Ajuste lineal por tramos CONTINUO: cada tramo arranca en el último beat ajustado del
    anterior (sin saltos que generen tempos absurdos)."""
    out = beats.copy()
    for k, (a, b) in enumerate(zip(bounds, bounds[1:])):
        idx = np.arange(a, b + 1)
        if k == 0:
            coef = np.polyfit(idx, beats[a:b + 1], 1)
            out[a:b + 1] = np.polyval(coef, idx)
        else:
            x = idx - a
            yv = beats[a:b + 1] - out[a]
            slope = float((x * yv).sum() / max((x * x).sum(), 1))
            out[a:b + 1] = out[a] + slope * x
    return out


def _metrical_level(bpm: float, t: np.ndarray, w: np.ndarray, coh, guess: float) -> float:
    """Elige el nivel métrico correcto entre tempos que comparten la misma subdivisión.

    Un pulso de 300 golpes/min se explica igual con 100 BPM en tresillos que con 75 BPM en
    semicorcheas (o 150 en corcheas). La subdivisión no distingue; el *pulso* sí: en el tempo
    verdadero los golpes fuertes (bombo, caja) caen en fase con la negra (coherencia k=1),
    mientras que en el tempo equivocado se cancelan."""
    cands = {bpm}
    for num, den in ((3, 4), (4, 3), (2, 3), (3, 2)):
        b = bpm * num / den
        if 55 <= b <= 210 and 0.55 * guess <= b <= 1.8 * guess:
            cands.add(b)
    beat = {b: coh(b, t, w, 1)[0] for b in cands}
    best = max(beat, key=beat.get)
    # cambiar sólo si el pulso alternativo es claramente más coherente
    if best != bpm and beat[best] > 2.0 * beat[bpm] + 0.05:
        return float(best)
    return bpm


def coherent_constant_beats(times: np.ndarray, strength: np.ndarray, bpm_guess: float,
                            duration: float, window: float = 30.0
                            ) -> tuple[np.ndarray | None, float, float, float]:
    """Tempo constante por coherencia de fase (como en STRUM): busca el BPM cuyo pulso hace
    que los ataques fuertes de TODA la canción caigan en la misma fase. Devuelve
    (beats, bpm, coherencia, dispersión de fase entre ventanas en rad). Si la fase es estable
    a lo largo de la canción, la grabación tiene tempo fijo (click)."""
    thr = np.percentile(strength, 95)
    sel = strength >= thr
    t, w = times[sel], strength[sel]
    if len(t) < 32:
        return None, bpm_guess, 0.0, np.pi

    def coh(bpm, tt, ww, k=1):
        z = (ww * np.exp(2j * np.pi * k * tt * bpm / 60)).sum() / ww.sum()
        return abs(z), np.angle(z)

    def best_k(bpm, tt, ww):
        # Coherencia con la subdivisión: k=1 pulso, 2 corcheas, 3 tresillos, 4 semicorcheas.
        # (Con feel de tresillo, los golpes en 0, 1/3, 2/3 se cancelan en k=1.)
        return max(((coh(bpm, tt, ww, k)[0], k) for k in (1, 2, 3, 4)))

    grid = np.arange(bpm_guess * 0.8, bpm_guess * 1.25, 0.02)
    rs = np.array([best_k(b, t, w)[0] for b in grid])
    b0 = grid[int(np.argmax(rs))]
    fine = np.arange(b0 - 0.03, b0 + 0.03, 0.001)
    rf = np.array([best_k(b, t, w)[0] for b in fine])
    bpm = float(fine[int(np.argmax(rf))])
    bpm = _metrical_level(bpm, t, w, coh, bpm_guess)
    r, k = best_k(bpm, t, w)
    _, ang_k = coh(bpm, t, w, k)
    P = 60.0 / bpm
    # la fase del armónico k es ambigua entre k posiciones: elegir la que más coincide con
    # el pulso (proyección sobre el primer armónico)
    cands = [((ang_k + 2 * np.pi * j) / k) for j in range(k)]
    ang = max(cands, key=lambda a: float((w * np.cos(2 * np.pi * t / P - a)).sum()))
    # estabilidad de fase por ventanas (en el armónico dominante)
    phases, weights = [], []
    for t0 in np.arange(0, duration, window):
        m = (t >= t0) & (t < t0 + window)
        if m.sum() >= 6:
            rr, aa = coh(bpm, t[m], w[m], k)
            phases.append(aa)
            weights.append(rr)
    if len(phases) >= 2:
        zz = np.average(np.exp(1j * np.array(phases)), weights=np.array(weights) + 1e-9)
        spread = float(np.sqrt(-2 * np.log(max(abs(zz), 1e-9))))  # desvío circular
    else:
        spread = np.pi
    first = (ang / (2 * np.pi)) * P % P
    beats = np.arange(first, duration + P, P)
    return beats, bpm, float(r), spread


def snap_to_onsets(beats: np.ndarray, times: np.ndarray, strength: np.ndarray,
                   search: float = 0.045) -> np.ndarray:
    """Pega cada beat al ataque fuerte más cercano (precisión ~3 ms en vez de ~23 ms)."""
    thr = np.percentile(strength, 85)
    out = beats.copy()
    for i, b in enumerate(beats):
        lo, hi = np.searchsorted(times, b - search), np.searchsorted(times, b + search)
        if hi > lo:
            k = lo + int(np.argmax(strength[lo:hi]))
            if strength[k] >= thr:
                out[i] = times[k]
    return np.maximum.accumulate(out)


def local_fit(beats: np.ndarray, half: int = 4) -> np.ndarray:
    """Regresión lineal local (ventana 2*half+1): quita el jitter pero sigue la deriva
    natural de un baterista humano (tempo map 'beat a beat' como en los charts de la
    comunidad)."""
    n = len(beats)
    out = beats.copy()
    idx = np.arange(n)
    for i in range(n):
        a, b = max(0, i - half), min(n, i + half + 1)
        if b - a >= 3:
            coef = np.polyfit(idx[a:b], beats[a:b], 1)
            out[i] = np.polyval(coef, i)
    return out


def constant_fit(beats: np.ndarray) -> np.ndarray:
    idx = np.arange(len(beats))
    coef = np.polyfit(idx, beats, 1)
    return np.polyval(coef, idx)


def grid_alignment(beats: np.ndarray, times: np.ndarray, strength: np.ndarray,
                   tol: float = 0.03) -> float:
    """Qué tan bien caen los ataques fuertes en la grilla de semicorcheas de estos beats."""
    if len(beats) < 4:
        return 0.0
    thr = np.percentile(strength, 97)
    on = times[strength >= thr]
    on = on[(on >= beats[0]) & (on <= beats[-1])]
    if not len(on):
        return 0.0
    i = np.clip(np.searchsorted(beats, on) - 1, 0, len(beats) - 2)
    frac = (on - beats[i]) / (beats[i + 1] - beats[i])
    step = (beats[i + 1] - beats[i]) / 4
    dist = np.abs(frac * 4 - np.round(frac * 4)) * step
    return float(np.mean(np.clip(1 - dist / tol, 0, 1)))


def detect_beats(y_mono: np.ndarray, sr: int, drums: np.ndarray | None = None,
                 bpm_hint: float | None = None) -> tuple[np.ndarray, int, int, float]:
    """Devuelve (beat_times, beats_por_compás, fase_del_primer_downbeat, bpm)."""
    import librosa
    env = _onset_env(y_mono, sr)
    if drums is not None:
        denv = _onset_env(drums, sr)
        m = min(len(env), len(denv))
        env = 0.4 * env[:m] + 0.6 * denv[:m]
    kw = {"bpm": bpm_hint} if bpm_hint else {"start_bpm": 120.0}
    _, frames = librosa.beat.beat_track(onset_envelope=env, sr=SR_A, hop_length=HOP,
                                        tightness=100, trim=False, **kw)
    beats = librosa.frames_to_time(frames, sr=SR_A, hop_length=HOP)
    if len(beats) < 4:
        dur = len(y_mono) / sr
        beats = np.arange(0.5, dur, 0.5)
    raw = _fix_gaps(np.asarray(beats, dtype=float))
    src = drums if drums is not None else y_mono
    times, strength = precise_onsets(src, sr)
    duration = len(y_mono) / sr
    guess = bpm_hint or 60.0 / float(np.median(np.diff(raw)))
    cbeats, cbpm, coh, spread = coherent_constant_beats(times, strength, guess, duration)
    if cbeats is not None and spread < 0.6 and coh >= 0.15:
        detect_beats.last_model = (f"constante por coherencia de fase (click), {cbpm:.2f} BPM",
                                   round(coh, 3))
        bpb, phase = _downbeats(y_mono, sr, cbeats, drums)
        return cbeats, bpb, phase, cbpm
    # Modelos de tempo, del más simple al más flexible. Gana el que mejor alinea los ataques
    # con la grilla; ante un empate (±0.02) se prefiere el más simple (más limpio).
    snapped = snap_to_onsets(raw, times, strength)
    models = [
        ("constante", constant_fit(raw)),
        ("por tramos", smooth_beats(raw)),
        ("beat a beat (suave)", local_fit(snapped, 8)),
        ("beat a beat", local_fit(snapped, 3)),
    ]
    scored = []
    for name, b in models:
        b = refine_phase(b, src, sr, onsets=(times, strength))
        scored.append((grid_alignment(b, times, strength), name, b))
    best = max(s for s, _, _ in scored)
    score, model, beats = next(x for x in scored if x[0] >= best - 0.02)
    detect_beats.last_model = (model, round(score, 3))
    bpb, phase = _downbeats(y_mono, sr, beats, drums)
    bpm = 60.0 / float(np.median(np.diff(beats)))
    return beats, bpb, phase, bpm


def precise_onsets(y: np.ndarray, sr: int, hop: int = 64, frame: int = 256) -> tuple[np.ndarray, np.ndarray]:
    """Curva de subida de energía con resolución fina (~3 ms) y sin centrar ventanas."""
    import librosa
    if sr != SR_A:
        y = librosa.resample(y, orig_sr=sr, target_sr=SR_A)
    rms = librosa.feature.rms(y=y, frame_length=frame, hop_length=hop, center=False)[0]
    e = np.log(rms + 1e-5)
    d = np.maximum(0, np.diff(e, prepend=e[0]))
    # el frame i termina en i*hop + frame: el ataque está cerca del final del frame
    times = (np.arange(len(d)) * hop + frame - hop / 2) / SR_A
    return times, d


def refine_event_times(events: list, y: np.ndarray, sr: int, before: float = 0.03,
                       after: float = 0.04) -> list:
    """Corrige el tiempo de inicio de cada evento al ataque real más cercano (las
    transcripciones con STFT centrada marcan los golpes ~20 ms antes)."""
    if not events:
        return events
    times, d = precise_onsets(y, sr)
    for e in events:
        lo = np.searchsorted(times, e.start - before)
        hi = np.searchsorted(times, e.start + after)
        if hi > lo:
            k = lo + int(np.argmax(d[lo:hi]))
            if d[k] > 0:
                shift = times[k] - e.start
                e.start += shift
                e.end = max(e.end + shift, e.start + 0.02)
    return events


def refine_phase(beats: np.ndarray, y: np.ndarray, sr: int, search: float = 0.07,
                 onsets: tuple[np.ndarray, np.ndarray] | None = None) -> np.ndarray:
    """Corrige el sesgo de fase del beat tracker: mediana de la distancia entre cada beat y el
    ataque más fuerte cercano."""
    if len(beats) < 8:
        return beats
    times, d = onsets if onsets is not None else precise_onsets(y, sr)
    offs, weights = [], []
    for b in beats:
        sel = (times >= b - search) & (times <= b + search)
        if not np.any(sel):
            continue
        idx = np.flatnonzero(sel)
        k = idx[np.argmax(d[idx])]
        if d[k] > np.percentile(d, 90):
            offs.append(times[k] - b)
            weights.append(d[k])
    if len(offs) < max(4, len(beats) // 5):
        return beats
    shift = float(np.median(offs))
    return beats + shift


def _downbeats(y: np.ndarray, sr: int, beats: np.ndarray, drums) -> tuple[int, int]:
    """Estima compás (3 o 4) y fase: el primer tiempo tiene más bombo y cambios de armonía."""
    import librosa
    src = drums if drums is not None else y
    ys = librosa.resample(src, orig_sr=sr, target_sr=SR_A) if sr != SR_A else src
    S = np.abs(librosa.stft(ys, n_fft=2048, hop_length=HOP))
    freqs = librosa.fft_frequencies(sr=SR_A, n_fft=2048)
    low = S[(freqs > 30) & (freqs < 150)].sum(0)
    low = np.maximum(0, np.diff(low, prepend=low[0]))
    yh = librosa.resample(y, orig_sr=sr, target_sr=SR_A) if sr != SR_A else y
    chroma = librosa.feature.chroma_stft(y=yh, sr=SR_A, hop_length=HOP)
    frames = np.clip(librosa.time_to_frames(beats, sr=SR_A, hop_length=HOP), 0, S.shape[1] - 1)
    lowb = np.array([low[max(0, f - 2):f + 3].max() for f in frames])
    cf = np.clip(frames, 0, chroma.shape[1] - 1)
    cb = chroma[:, cf]
    nov = np.r_[0, np.linalg.norm(np.diff(cb, axis=1), axis=0)]
    feat = lowb / (lowb.max() + 1e-9) + 0.7 * nov / (nov.max() + 1e-9)
    best = (4, 0, -1.0)
    scores = {}
    for bpb in (4, 3):
        sc = []
        for ph in range(bpb):
            sel = feat[ph::bpb]
            rest = np.delete(feat, np.arange(ph, len(feat), bpb))
            sc.append(sel.mean() - (rest.mean() if len(rest) else 0))
        ph = int(np.argmax(sc))
        scores[bpb] = (sc[ph], ph)
    if scores[3][0] > 1.35 * scores[4][0] and scores[3][0] > 0:
        return 3, scores[3][1]
    return 4, scores[4][1]


def tempo_map_from_beats(beats: np.ndarray, bpb: int = 4, phase: int = 0,
                         res: int = RES, extra_sigs: list[tuple[float, int, int]] | None = None
                         ) -> TempoMap:
    """Construye un TempoMap donde cada beat detectado cae en un múltiplo de `res`.

    `phase` = índice (en `beats`) del primer downbeat.
    """
    beats = np.asarray(beats, dtype=float)
    if len(beats) > 4:  # seguridad: beats estrictamente crecientes y sin intervalos absurdos
        med = float(np.median(np.diff(beats)))
        keep = [beats[0]]
        for b in beats[1:]:
            if b - keep[-1] >= 0.4 * med:
                keep.append(b)
        beats = np.array(keep)
    ibi0 = beats[1] - beats[0] if len(beats) > 1 else 0.5
    while len(beats) > 3 and beats[0] < 0.5 * ibi0:
        beats = beats[1:]
        phase = (phase - 1) % bpb
    t0 = beats[0]
    k = max(1, int(round(t0 / ibi0)))
    tempos = [TempoEvent(0, int(round(t0 / k * 1e6)))]
    # agrupar beats en tramos de tempo constante (preservando los extremos)
    ibis = np.diff(beats)
    s = 0
    while s < len(ibis):
        e = s + 1
        while e < len(ibis):
            seg = (beats[e + 1] - beats[s]) / (e + 1 - s)
            if np.max(np.abs(ibis[s:e + 1] - seg)) / seg > 0.002:
                break
            e += 1
        seg = (beats[e] - beats[s]) / (e - s)
        tempos.append(TempoEvent((k + s) * res, int(round(seg * 1e6))))
        s = e
    # compases
    r = (k + phase) % bpb
    sigs = [TimeSig(0, r, 4), TimeSig(r * res, bpb, 4)] if r else [TimeSig(0, bpb, 4)]
    # quitar tempos consecutivos idénticos
    clean = [tempos[0]]
    for t in tempos[1:]:
        if t.us_per_qn != clean[-1].us_per_qn:
            clean.append(t)
    return TempoMap(clean, sigs, res)


def beats_from_tempo_map(tm: TempoMap, end_sec: float, offset: float = 0.0) -> np.ndarray:
    """Tiempos (s) de cada negra de un tempo map, desplazados por `offset`."""
    out = []
    tick = 0
    while True:
        t = tm.tick_to_sec(tick) + offset
        if t > end_sec:
            break
        out.append(t)
        tick += tm.res
    return np.array(out)
