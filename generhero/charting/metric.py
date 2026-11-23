"""Cuantización a la grilla y peso métrico de cada posición."""
from __future__ import annotations

import bisect
from collections import defaultdict

import numpy as np

from ..model import TempoMap


class Metric:
    """Conoce los compases y da el 'peso métrico' de un tick."""

    def __init__(self, tm: TempoMap, end_tick: int, triplet: bool | None = None):
        self.tm = tm
        self.res = tm.res
        self.measures = tm.measure_ticks(end_tick + tm.res * 8)
        self.triplet = triplet  # feel de la canción (None = decidir por instrumento)

    def measure_index(self, tick: int) -> int:
        return max(0, bisect.bisect_right(self.measures, tick) - 1)

    def measure_start(self, tick: int) -> int:
        return self.measures[self.measure_index(tick)]

    def beat_len(self, tick: int) -> int:
        return self.res * 4 // self.tm.timesig_at(tick).den

    def weight(self, tick: int) -> float:
        ms = self.measure_start(tick)
        pos = tick - ms
        bl = self.beat_len(tick)
        sig = self.tm.timesig_at(tick)
        if pos == 0:
            return 1.0
        if pos % bl == 0:
            beat = pos // bl
            if sig.num % 2 == 0 and beat == sig.num // 2:
                return 0.85
            return 0.75
        if pos % (bl // 2) == 0:
            return 0.5
        if pos % (bl // 4) == 0:
            return 0.3
        if pos % (bl // 3) == 0:
            return 0.35
        return 0.15

    def on_grid(self, tick: int, grid_beats: float) -> bool:
        if grid_beats <= 0:
            return True
        g = int(round(self.beat_len(tick) * grid_beats))
        return (tick - self.measure_start(tick)) % g == 0

    def beats_to_ticks(self, beats: float) -> int:
        return int(round(beats * self.res))


# Grillas candidatas por tiempo (fracciones de negra) y penalización (en ticks @480)
_GRIDS = [(4, 0.0), (8, 14.0), (3, 10.0), (6, 16.0)]


def triplet_feel(raw_ticks: list[float], res: int) -> bool:
    """True si los ataques que no caen en el pulso se explican mucho mejor con tresillos
    que con corcheas/semicorcheas."""
    if len(raw_ticks) < 40:
        return False
    x = np.asarray(raw_ticks) % res
    off = x[(np.minimum(x, res - x) > res / 8)]  # fuera del pulso
    if len(off) < 20:
        return False
    err_s = np.abs(off - np.round(off / (res / 4)) * (res / 4))
    err_t = np.abs(off - np.round(off / (res / 3)) * (res / 3))
    trip = np.mean((err_t < err_s) & (err_t < res / 24))
    straight = np.mean((err_s < err_t) & (err_s < res / 24))
    return bool(trip > 1.5 * straight and trip > 0.3)


def quantize_times(times: list[float], tm: TempoMap, triplet: bool | None = None) -> list[int]:
    """Cuantiza tiempos (s) a ticks eligiendo por cada tiempo de negra la grilla
    (semicorchea, fusa, tresillos) que mejor explica los onsets de ese tiempo."""
    res = tm.res
    raw = [tm.sec_to_tick(t) for t in times]
    by_beat: dict[int, list[int]] = defaultdict(list)
    for i, f in enumerate(raw):
        by_beat[int((f + res / 16) // res)].append(i)
    out = [0] * len(raw)
    scale = res / 480
    grids = _GRIDS
    if triplet if triplet is not None else triplet_feel(raw, res):
        # canción con feel de tresillo (shuffle / 12/8): los tresillos son la grilla natural
        grids = [(3, 0.0), (6, 8.0), (4, 12.0), (8, 18.0)]
    for beat, idxs in by_beat.items():
        base = beat * res
        best = None
        for div, pen in grids:
            step = res / div
            snapped = [base + round((raw[i] - base) / step) * step for i in idxs]
            err = sum(abs(raw[i] - s) for i, s in zip(idxs, snapped)) / len(idxs)
            collisions = len(snapped) - len(set(snapped))
            score = err + pen * scale + collisions * 60 * scale
            if best is None or score < best[0]:
                best = (score, snapped)
        for i, s in zip(idxs, best[1]):
            out[i] = int(round(s))
    return out


def drop_isolated_fine(ticks: list[int], res: int, triplet: bool | None = None) -> list[int | None]:
    """Fusas / seisillos sueltos casi siempre son ruido del transcriptor (un ataque doble, un
    rasgueo abierto), no una figura real: sólo se aceptan dentro de una corrida rápida
    (nota fina con vecinas igual de cerca a ambos lados). Las sueltas se mueven a la
    semicorchea (o tresillo) más cercana; si ahí ya hay un ataque, se descartan (None)."""
    if not ticks:
        return []
    uniq = sorted(set(ticks))
    occupied = set(uniq)
    close = res // 6 + 2
    step = res // 3 if triplet else res // 4
    # largo de la corrida rápida (gaps <= close encadenados) a la que pertenece cada ataque
    run_id, rid = [], 0
    for k in range(len(uniq)):
        if k and uniq[k] - uniq[k - 1] > close:
            rid += 1
        run_id.append(rid)
    run_len: dict[int, int] = {}
    for r in run_id:
        run_len[r] = run_len.get(r, 0) + 1
    moved: dict[int, int | None] = {}
    for k, t in enumerate(uniq):
        if t % (res // 4) == 0 or t % (res // 3) == 0:
            continue
        if run_len[run_id[k]] >= 4:  # corrida real (redoble, trino, punteo rápido)
            continue
        s = int(round(t / step)) * step
        if s in occupied:
            moved[t] = None
        else:
            moved[t] = s
            occupied.add(s)
    return [moved.get(t, t) for t in ticks]
