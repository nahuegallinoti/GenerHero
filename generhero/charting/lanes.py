"""Asignación de carriles (5-fret) por CONTORNO RELATIVO de altura.

Principios (charting de la comunidad):
- Si la altura sube, el carril sube; si baja, baja; si se repite, se repite el carril.
- Saltos de altura grandes => saltos de carril grandes.
- Los riffs repetidos se chartean idéntico (memoización por compás).
- Los acordes se dibujan con formas coherentes (power chord = 2 notas, triada = 3 notas).

Se resuelve con Viterbi por compás: estado = carril de la raíz del grupo.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class Group:
    """Un 'golpe' del instrumento: nota simple o acorde, en un tick."""
    tick: int
    pitches: tuple[int, ...]
    end_tick: int
    velocity: float = 0.8
    chord_size: int = 1  # 1, 2, 3
    chord_span: int = 0  # carriles que ocupa la forma - 1
    anchor: float | None = None  # carril sugerido (p.ej. el de Expert al reducir)
    lanes: tuple[int, ...] = field(default_factory=tuple)

    @property
    def root(self) -> int:
        return self.pitches[0]

    @property
    def key(self) -> tuple:
        return (self.pitches, self.chord_size)


def chord_shape(pitches: tuple[int, ...], max_chord: int, instrument: str) -> tuple[int, int]:
    """Devuelve (tamaño, span) de la forma del acorde según su contenido de alturas."""
    if max_chord <= 1 or len(pitches) < 2:
        return 1, 0
    pcs = sorted({p % 12 for p in pitches})
    interval = pitches[-1] - pitches[0]
    if instrument == "bass":
        # el bajo casi no hace acordes: sólo double-stops claros (no octavas)
        if len(pcs) >= 2 and interval <= 7:
            return 2, 1
        return 1, 0
    if len(pcs) >= 3 and max_chord >= 3:
        return 3, 2
    if len(pcs) == 1:  # octava
        return 2, 2
    return 2, 1 if interval <= 7 else 2


def _shape_lanes(root_lane: int, size: int, span: int) -> tuple[int, ...]:
    if size == 1:
        return (root_lane,)
    if size == 2:
        return (root_lane, root_lane + span)
    return tuple(range(root_lane, root_lane + 3))


def _desired_step(d: int) -> float:
    a = abs(d)
    if a == 0:
        return 0
    if a <= 2:
        return 1
    if a <= 4:
        return 1.5
    if a <= 7:
        return 2
    if a <= 11:
        return 3
    return 4


def _transition_cost(prev: Group, pl: int, cur: Group, cl: int, beat_ticks: int) -> float:
    d = cur.root - prev.root
    l = cl - pl
    if d == 0:
        if cur.key == prev.key:
            c = 0.0 if l == 0 else 6.0
        else:
            c = 0.0 if l == 0 else 1.0
    elif l == 0:
        c = 4.0 if cur.chord_size == prev.chord_size else 1.5
    elif (l > 0) != (d > 0):
        c = 6.0 + abs(l)
    else:
        c = 0.8 * abs(abs(l) - _desired_step(d))
    gap = cur.tick - prev.tick
    if gap > 2 * beat_ticks:  # tras un silencio largo el contorno importa menos
        c *= 0.4
    return c


def assign_lanes(groups: list[Group], n_lanes: int, measure_of, beat_ticks: int,
                 anchor_weight: float = 0.0) -> None:
    """Asigna `lanes` a cada grupo (in-place)."""
    if not groups:
        return
    pitches = np.array([g.root for g in groups], dtype=float)
    # memorias
    exact_memo: dict[tuple, tuple[tuple[int, ...], ...]] = {}
    rel_memo: dict[tuple, tuple[tuple[int, ...], ...]] = {}
    pitch_lane: dict[int, tuple[int, int]] = {}  # pitch -> (lane, measure)

    # agrupar por compás
    measures: dict[int, list[int]] = {}
    for i, g in enumerate(groups):
        measures.setdefault(measure_of(g.tick), []).append(i)

    prev_idx: int | None = None
    for m in sorted(measures):
        idxs = measures[m]
        mstart = min(groups[i].tick for i in idxs)
        key = tuple((groups[i].tick - mstart, groups[i].key) for i in idxs)
        base = groups[idxs[0]].root
        rkey = tuple((groups[i].tick - mstart,
                      tuple(p - base for p in groups[i].pitches), groups[i].chord_size)
                     for i in idxs)
        reuse = exact_memo.get(key)
        if reuse is None and rkey in rel_memo:
            prev_lanes = rel_memo[rkey]
            reuse = prev_lanes
        if reuse is not None and all(max(l) < n_lanes for l in reuse) and anchor_weight == 0:
            for i, lanes in zip(idxs, reuse):
                groups[i].lanes = lanes
        else:
            roots = sorted({groups[i].root for i in idxs})
            if len(roots) > n_lanes or not _rank_measure(groups, idxs, prev_idx, n_lanes,
                                                          pitches, pitch_lane, m, beat_ticks,
                                                          anchor_weight):
                _viterbi_measure(groups, idxs, prev_idx, n_lanes, pitches, pitch_lane, m,
                                 beat_ticks, anchor_weight)
        lanes_tuple = tuple(groups[i].lanes for i in idxs)
        exact_memo.setdefault(key, lanes_tuple)
        rel_memo.setdefault(rkey, lanes_tuple)
        for i in idxs:
            pitch_lane[groups[i].root] = (groups[i].lanes[0], m)
        prev_idx = idxs[-1]


def _local_range(pitches, idxs) -> tuple[float, float]:
    """Rango de alturas robusto alrededor del compás (ventana de ~48 grupos)."""
    lo_i = max(0, idxs[0] - 24)
    hi_i = min(len(pitches), idxs[-1] + 25)
    win = pitches[lo_i:hi_i]
    lo, hi = np.percentile(win, 8), np.percentile(win, 92)
    if hi - lo < 4:
        mid = (hi + lo) / 2
        lo, hi = mid - 3, mid + 3
    return lo, hi


def _rank_measure(groups, idxs, prev_idx, n_lanes, pitches, pitch_lane, m, beat_ticks,
                  anchor_weight) -> bool:
    """Compás con <= n_lanes alturas distintas: cada altura recibe UN carril (consistencia
    total dentro del riff) y el orden de alturas se respeta estrictamente (contorno).
    Se enumeran todas las combinaciones de carriles crecientes y se elige la de menor costo."""
    import itertools
    roots = sorted({groups[i].root for i in idxs})
    lo, hi = _local_range(pitches, idxs)
    span_of = {}
    for i in idxs:
        g = groups[i]
        span_of[g.root] = max(span_of.get(g.root, 0), g.chord_span)
    best, best_combo = float("inf"), None
    for combo in itertools.combinations(range(n_lanes), len(roots)):
        if any(l + span_of[p] >= n_lanes for p, l in zip(roots, combo)):
            continue
        lane_of = dict(zip(roots, combo))
        c = 0.0
        for j in range(len(roots) - 1):
            c += 0.8 * abs((combo[j + 1] - combo[j]) - _desired_step(roots[j + 1] - roots[j]))
        for p, l in zip(roots, combo):
            target = np.clip((p - lo) / (hi - lo), 0, 1) * (n_lanes - 1 - span_of[p]) + span_of[p] / 2
            c += 0.35 * abs(l + span_of[p] / 2 - target)
            mem = pitch_lane.get(p)
            if mem is not None and m - mem[1] <= 8:
                c += 0.6 * abs(l - mem[0])
        if anchor_weight > 0:
            for i in idxs:
                g = groups[i]
                if g.anchor is not None:
                    c += anchor_weight * abs(lane_of[g.root] - g.anchor) / max(1, len(idxs)) * 2
        if prev_idx is not None:
            pg, g0 = groups[prev_idx], groups[idxs[0]]
            c += _transition_cost(pg, pg.lanes[0], g0, lane_of[g0.root], beat_ticks)
        if c < best:
            best, best_combo = c, lane_of
    if best_combo is None:
        return False
    for i in idxs:
        g = groups[i]
        g.lanes = _shape_lanes(best_combo[g.root], g.chord_size, g.chord_span)
    return True


def _viterbi_measure(groups, idxs, prev_idx, n_lanes, pitches, pitch_lane, m, beat_ticks,
                     anchor_weight):
    lo, hi = _local_range(pitches, idxs)

    def unary(g: Group, lane: int) -> float:
        if lane + g.chord_span >= n_lanes:
            return float("inf")
        center = lane + g.chord_span / 2
        target = np.clip((g.root - lo) / (hi - lo), 0, 1) * (n_lanes - 1 - g.chord_span) + g.chord_span / 2
        c = 0.35 * abs(center - target)
        mem = pitch_lane.get(g.root)
        if mem is not None and m - mem[1] <= 8:
            c += 0.5 * abs(lane - mem[0])
        if g.anchor is not None and anchor_weight > 0:
            c += anchor_weight * abs(lane - g.anchor)
        return c

    n = len(idxs)
    cost = np.full((n, n_lanes), np.inf)
    back = np.zeros((n, n_lanes), dtype=int)
    g0 = groups[idxs[0]]
    for l in range(n_lanes):
        u = unary(g0, l)
        if prev_idx is not None and np.isfinite(u):
            pg = groups[prev_idx]
            u += _transition_cost(pg, pg.lanes[0], g0, l, beat_ticks)
        cost[0, l] = u
    for k in range(1, n):
        g, pg = groups[idxs[k]], groups[idxs[k - 1]]
        for l in range(n_lanes):
            u = unary(g, l)
            if not np.isfinite(u):
                continue
            best, arg = np.inf, 0
            for pl in range(n_lanes):
                if not np.isfinite(cost[k - 1, pl]):
                    continue
                c = cost[k - 1, pl] + _transition_cost(pg, pl, g, l, beat_ticks)
                if c < best:
                    best, arg = c, pl
            cost[k, l] = best + u
            back[k, l] = arg
    l = int(np.argmin(cost[-1]))
    path = [l]
    for k in range(n - 1, 0, -1):
        l = int(back[k, l])
        path.append(l)
    path.reverse()
    for i, l in zip(idxs, path):
        g = groups[i]
        g.lanes = _shape_lanes(l, g.chord_size, g.chord_span)
