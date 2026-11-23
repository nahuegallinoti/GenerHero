"""Detección de secciones (Intro / Verse / Chorus / Bridge / Solo / Outro) por compás."""
from __future__ import annotations

import numpy as np

from ..model import TempoMap


def detect_sections(y_mono: np.ndarray, sr: int, tm: TempoMap, measures: list[int],
                    first_note_tick: int, last_note_tick: int,
                    solos: list[tuple[int, int]] | None = None) -> list[tuple[int, str]]:
    import librosa
    from scipy.cluster.hierarchy import fcluster, linkage

    ms = [m for m in measures if first_note_tick - tm.res * 4 <= m <= last_note_tick]
    if len(ms) < 8:
        return [(ms[0] if ms else 0, "Song")]
    sr_a, hop = 22050, 512
    y = librosa.resample(y_mono, orig_sr=sr, target_sr=sr_a) if sr != sr_a else y_mono
    chroma = librosa.feature.chroma_cqt(y=y, sr=sr_a, hop_length=hop)
    mfcc = librosa.feature.mfcc(y=y, sr=sr_a, hop_length=hop, n_mfcc=13)
    rms = librosa.feature.rms(y=y, hop_length=hop)[0]
    frames = librosa.time_to_frames([tm.tick_to_sec(m) for m in ms] + [tm.tick_to_sec(last_note_tick)],
                                    sr=sr_a, hop_length=hop)
    frames = np.clip(frames, 0, chroma.shape[1] - 1)
    feats, energy = [], []
    for a, b in zip(frames, frames[1:]):
        b = max(b, a + 1)
        feats.append(np.r_[chroma[:, a:b].mean(1), 0.05 * mfcc[1:, a:b].mean(1)])
        energy.append(float(rms[a:b].mean()))
    F = np.array(feats)
    F = (F - F.mean(0)) / (F.std(0) + 1e-9)
    n_meas = len(F)
    k = int(np.clip(round(n_meas / 8), 3, 14))
    bounds = librosa.segment.agglomerative(F.T, k)  # índices de compás donde empieza c/segmento
    bounds = sorted(set([0] + [int(b) for b in bounds]))
    # forzar segmentos de >= 4 compases
    merged = [bounds[0]]
    for b in bounds[1:]:
        if b - merged[-1] >= 4:
            merged.append(b)
    bounds = merged
    seg_feats = [F[a:b].mean(0) for a, b in zip(bounds, bounds[1:] + [n_meas])]
    seg_energy = [float(np.mean(energy[a:b])) for a, b in zip(bounds, bounds[1:] + [n_meas])]
    if len(seg_feats) >= 2:
        # las canciones repiten partes: ~2.5 segmentos por tipo de parte
        Z = linkage(np.array(seg_feats), "average", metric="cosine")
        n_types = int(np.clip(round(len(seg_feats) / 2.5), 2, 6))
        labels = fcluster(Z, t=n_types, criterion="maxclust")
    else:
        labels = np.array([1])
    counts = {l: int((labels == l).sum()) for l in set(labels)}
    mean_e = {l: np.mean([e for e, ll in zip(seg_energy, labels) if ll == l]) for l in counts}
    repeated = [l for l in counts if counts[l] >= 2]
    chorus = max(repeated, key=lambda l: mean_e[l]) if repeated else None
    verse = None
    others = [l for l in repeated if l != chorus]
    if others:
        verse = max(others, key=lambda l: counts[l])
    names: list[str] = []
    n_seg = len(bounds)
    solo_ticks = solos or []
    for i, (b, l) in enumerate(zip(bounds, labels)):
        tick = ms[b]
        quiet = seg_energy[i] < 0.6 * np.median(seg_energy)
        in_solo = any(s <= tick < e for s, e in solo_ticks)
        if i == 0 and (quiet or counts[l] == 1):
            name = "Intro"
        elif i == n_seg - 1 and (quiet or counts[l] == 1):
            name = "Outro"
        elif in_solo:
            name = "Guitar Solo"
        elif l == chorus:
            name = "Chorus"
        elif l == verse:
            name = "Verse"
        elif counts[l] == 1:
            name = "Bridge"
        else:
            name = "Pre-Chorus" if chorus is not None else "Section"
        names.append(name)
    # numerar repeticiones
    totals = {n: names.count(n) for n in names}
    seen: dict[str, int] = {}
    out = []
    for b, name in zip(bounds, names):
        seen[name] = seen.get(name, 0) + 1
        label = f"{name} {seen[name]}" if totals[name] > 1 else name
        out.append((ms[b], label))
    return out
