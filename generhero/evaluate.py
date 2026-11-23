"""Evaluación contra un chart de referencia (p.ej. uno hecho por la comunidad).

Métricas por instrumento/dificultad:
- F1 de onsets (±tol s), precisión y recall.
- Precisión de carril exacto sobre los onsets emparejados.
- Acuerdo de contorno: el signo del movimiento de carril entre notas consecutivas emparejadas.
- Ratio de densidad (notas generadas / notas de referencia).
"""
from __future__ import annotations

import numpy as np

from .model import Chart


def _times(chart: Chart, notes) -> list[float]:
    return [chart.tempo_map.tick_to_sec(n.tick) for n in notes]


def match_onsets(pred: list[float], ref: list[float], tol: float) -> list[tuple[int, int]]:
    """Emparejamiento greedy 1 a 1 por cercanía temporal."""
    pairs = []
    j = 0
    used = set()
    for i, t in enumerate(pred):
        while j < len(ref) and ref[j] < t - tol:
            j += 1
        best, bd = None, tol + 1e-9
        k = j
        while k < len(ref) and ref[k] <= t + tol:
            if k not in used and abs(ref[k] - t) < bd:
                best, bd = k, abs(ref[k] - t)
            k += 1
        if best is not None:
            used.add(best)
            pairs.append((i, best))
    return pairs


def _group(notes):
    """Agrupa notas de batería por tick (una 'gema' por pad)."""
    return sorted(notes, key=lambda n: (n.tick, getattr(n, "pad", 0)))


def evaluate(pred: Chart, ref: Chart, tol: float = 0.05, offset: float = 0.0) -> dict:
    out: dict = {}
    for inst, rtr in ref.tracks.items():
        ptr = pred.tracks.get(inst)
        if ptr is None:
            continue
        out[inst] = {}
        for diff, rnotes in rtr.notes.items():
            pnotes = ptr.notes.get(diff)
            if not pnotes or not rnotes:
                continue
            if inst == "drums":
                out[inst][diff] = _eval_drums(pred, pnotes, ref, rnotes, tol, offset)
            else:
                out[inst][diff] = _eval_five(pred, pnotes, ref, rnotes, tol, offset)
    return out


def _prf(n_match, n_pred, n_ref) -> dict:
    p = n_match / n_pred if n_pred else 0.0
    r = n_match / n_ref if n_ref else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return {"precision": round(p, 3), "recall": round(r, 3), "f1": round(f, 3)}


def _eval_five(pred, pn, ref, rn, tol, offset) -> dict:
    pt = [t + offset for t in _times(pred, pn)]
    rt = _times(ref, rn)
    pairs = match_onsets(pt, rt, tol)
    res = _prf(len(pairs), len(pn), len(rn))
    if pairs:
        lane_ok = sum(1 for i, j in pairs if pn[i].lanes == rn[j].lanes)
        res["lane_accuracy"] = round(lane_ok / len(pairs), 3)
        agree = total = 0
        for (i1, j1), (i2, j2) in zip(pairs, pairs[1:]):
            dp = np.sign(pn[i2].lanes[0] - pn[i1].lanes[0])
            dr = np.sign(rn[j2].lanes[0] - rn[j1].lanes[0])
            total += 1
            agree += int(dp == dr)
        res["contour_agreement"] = round(agree / total, 3) if total else None
        chord_ok = sum(1 for i, j in pairs if (len(pn[i].lanes) > 1) == (len(rn[j].lanes) > 1))
        res["chord_agreement"] = round(chord_ok / len(pairs), 3)
    res["density_ratio"] = round(len(pn) / len(rn), 3)
    return res


def _eval_drums(pred, pn, ref, rn, tol, offset) -> dict:
    res = {}
    allp = _group(pn)
    allr = _group(rn)
    pt = [t + offset for t in _times(pred, allp)]
    rt = _times(ref, allr)
    # onsets (cualquier pad)
    up = sorted(set(round(t, 4) for t in pt))
    ur = sorted(set(round(t, 4) for t in rt))
    res["onsets"] = _prf(len(match_onsets(up, ur, tol)), len(up), len(ur))
    # por pad (incluyendo tipo platillo/tom)
    names = {0: "kick", 1: "red", 2: "yellow", 3: "blue", 4: "green"}
    for pad, name in names.items():
        a = [t for t, n in zip(pt, allp) if n.pad == pad]
        b = [t for t, n in zip(rt, allr) if n.pad == pad]
        if b:
            res[name] = _prf(len(match_onsets(a, b, tol)), len(a), len(b))
    res["density_ratio"] = round(len(pn) / len(rn), 3)
    return res


def best_offset(pred: Chart, ref: Chart, search: float = 0.2, step: float = 0.01) -> float:
    """Offset global que maximiza el F1 de onsets (como en STRUM, ±200 ms)."""
    best, bo = -1.0, 0.0
    for off in np.arange(-search, search + 1e-9, step):
        ev = evaluate(pred, ref, offset=float(off))
        f1s = [d.get("f1", d.get("onsets", {}).get("f1", 0)) for inst in ev.values()
               for d in [inst.get("expert", {})] if d]
        score = float(np.mean(f1s)) if f1s else 0
        if score > best:
            best, bo = score, float(off)
    return bo
