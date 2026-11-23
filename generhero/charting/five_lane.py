"""Charter de 5 carriles (guitarra, bajo, rhythm, teclado) y sus reducciones."""
from __future__ import annotations

from collections import defaultdict

import numpy as np

from ..model import OPEN, GuitarNote, NoteEvent, TempoMap
from .lanes import Group, assign_lanes, chord_shape
from .metric import Metric, drop_isolated_fine, quantize_times


# --------------------------------------------------------------------------------------
# Expert
# --------------------------------------------------------------------------------------
def _clean_events(events: list[NoteEvent]) -> list[NoteEvent]:
    if not events:
        return []
    vel = np.array([e.velocity for e in events])
    thr = 0.25 * float(np.median(vel))
    return [e for e in events if e.end - e.start >= 0.03 and e.velocity >= thr]


def _merge_strums(events: list[NoteEvent], window: float) -> list[NoteEvent]:
    """Un rasgueo toca las cuerdas con unos ms de diferencia: el transcriptor lo ve como
    varias notas casi juntas, que al cuantizar quedan en fusas distintas. Se juntan en un
    solo ataque (el primero fuerte del grupo)."""
    if window <= 0 or not events:
        return events
    events = sorted(events, key=lambda e: e.start)
    out: list[NoteEvent] = []
    cluster: list[NoteEvent] = [events[0]]

    def flush():
        vmax = max(e.velocity for e in cluster)
        t0 = min(e.start for e in cluster if e.velocity >= 0.5 * vmax)
        for e in cluster:
            e.start = t0
            e.end = max(e.end, t0 + 0.03)
        out.extend(cluster)

    for e in events[1:]:
        # en un rasgueo las cuerdas anteriores siguen sonando; en un punteo rápido no
        ringing = any(c.end > e.start + 0.03 for c in cluster)
        if e.start - cluster[0].start <= window and ringing:
            cluster.append(e)
        else:
            flush()
            cluster = [e]
    flush()
    return out


def _pcs(g: Group) -> frozenset:
    return frozenset(p % 12 for p in g.pitches)


def _smooth_harmony(groups: list[Group], max_chord: int, instrument: str, beat: int) -> None:
    """Mientras la armonía no cambia, todos los rasgueos usan la MISMA forma (como lo
    chartea una persona): el transcriptor detecta en cada rasgueo un subconjunto distinto
    de cuerdas, lo que hacía saltar los acordes de forma en cada golpe."""
    if max_chord <= 1:
        return
    canon: Group | None = None
    run: list[int] = []

    def close():
        if canon is None or len(run) < 2:
            return
        for i in run:
            g = groups[i]
            g.pitches, g.chord_size, g.chord_span = canon.pitches, canon.chord_size, canon.chord_span

    for i, g in enumerate(groups):
        pcs = _pcs(g)
        compatible = False
        if canon is not None and g.tick - groups[run[-1]].tick <= 2 * beat:
            cp = _pcs(canon)
            if g.chord_size >= 2:
                compatible = len(pcs & cp) / len(pcs | cp) >= 0.5 and \
                    (g.root % 12) in cp
            else:
                # una sola cuerda detectada en medio de un rasgueo del mismo acorde
                nxt = groups[i + 1] if i + 1 < len(groups) else None
                compatible = pcs <= cp and nxt is not None and nxt.chord_size >= 2 \
                    and _pcs(nxt) & cp == _pcs(nxt) and nxt.tick - g.tick <= beat
        if compatible:
            run.append(i)
            # el acorde canónico es el más completo del tramo
            if g.chord_size >= 2 and len(pcs) > len(_pcs(canon)) and pcs >= _pcs(canon):
                canon = g
            continue
        close()
        canon, run = (g, [i]) if g.chord_size >= 2 else (None, [])
    close()


def build_groups(events: list[NoteEvent], tm: TempoMap, max_chord: int,
                 instrument: str, triplet: bool | None = None) -> list[Group]:
    events = _clean_events(events)
    if not events:
        return []
    events = _merge_strums(events, 0.035 if instrument == "bass" else 0.06)
    ticks = quantize_times([e.start for e in events], tm, triplet)
    ticks = drop_isolated_fine(ticks, tm.res, triplet)
    by_tick: dict[int, list[NoteEvent]] = defaultdict(list)
    for t, e in zip(ticks, events):
        if t is not None:
            by_tick[t].append(e)
    groups: list[Group] = []
    for t in sorted(by_tick):
        evs = by_tick[t]
        # quitar armónicos/duplicados: alturas únicas, ordenadas
        pitches = sorted({e.pitch for e in evs})
        # descartar alturas muy débiles respecto de la más fuerte del grupo
        vmax = max(e.velocity for e in evs)
        strong = sorted({e.pitch for e in evs if e.velocity >= 0.45 * vmax}) or pitches
        # para acordes, quedarse con hasta 4 alturas desde la más grave
        strong = tuple(strong[:4])
        size, span = chord_shape(strong, max_chord, instrument)
        if size == 1:
            strong = (strong[0],)
        end = max(e.end for e in evs)
        groups.append(Group(t, strong, int(tm.sec_to_tick(end)), vmax, size, span))
    _smooth_harmony(groups, max_chord, instrument, tm.res)
    return groups


def _apply_sustains(notes: list[GuitarNote], ends: list[int], metric: Metric,
                    min_sus_beats: float, gap_beats: float) -> None:
    res = metric.res
    for i, n in enumerate(notes):
        raw_len = ends[i] - n.tick
        nxt = notes[i + 1].tick if i + 1 < len(notes) else None
        length = raw_len
        if nxt is not None:
            length = min(length, nxt - n.tick - int(gap_beats * res))
        # redondear a 1/16
        step = res // 4
        length = (length // step) * step
        n.length = length if length >= int(min_sus_beats * res) else 0


def chart_five_lane(events: list[NoteEvent], tm: TempoMap, metric: Metric, prof: dict,
                    instrument: str, open_notes: bool = False, taps: bool = False) -> list[GuitarNote]:
    groups = build_groups(events, tm, prof["max_chord"], instrument, metric.triplet)
    if not groups:
        return []
    assign_lanes(groups, prof["lanes"], metric.measure_index, metric.res)
    notes = [GuitarNote(g.tick, g.lanes, 0, "natural", g.root, g.pitches, g.velocity)
             for g in groups]
    _apply_sustains(notes, [g.end_tick for g in groups], metric,
                    prof["min_sustain_beats"], prof["sustain_gap_beats"])
    if open_notes and instrument == "bass":
        _mark_open_notes(notes)
    if taps and prof.get("allow_tap"):
        _mark_taps(notes, tm)
    _score_importance(notes, metric)
    return notes


def _mark_open_notes(notes: list[GuitarNote]) -> None:
    """En bajo: la nota más grave (cuerda al aire) usada como pedal => open."""
    singles = [n for n in notes if not n.is_chord]
    if not singles:
        return
    low = min(n.pitch for n in singles)
    count = sum(1 for n in singles if n.pitch == low)
    if count >= max(8, 0.08 * len(singles)):
        for n in singles:
            if n.pitch == low:
                n.lanes = (OPEN,)


def _mark_taps(notes: list[GuitarNote], tm: TempoMap) -> None:
    """Pasajes legato muy rápidos (>= 10 notas/s, 6+ notas simples) => tap."""
    run: list[GuitarNote] = []

    def flush():
        if len(run) >= 6:
            for n in run:
                n.flag = "tap"
        run.clear()

    for a, b in zip(notes, notes[1:]):
        dt = tm.tick_to_sec(b.tick) - tm.tick_to_sec(a.tick)
        if dt <= 0.1 and not a.is_chord and not b.is_chord and a.lanes != b.lanes:
            if not run:
                run.append(a)
            run.append(b)
        else:
            flush()
    flush()


def _score_importance(notes: list[GuitarNote], metric: Metric) -> None:
    res = metric.res
    prev = None
    for n in notes:
        w = metric.weight(n.tick)
        if n.length > 0:
            w += 0.3
        if n.is_chord:
            w += 0.15
        if prev is not None:
            if n.pitches != prev.pitches:
                w += 0.15
            if n.tick - prev.tick >= res:
                w += 0.15  # inicio de frase / nota tras silencio
        else:
            w += 0.3
        w += 0.2 * min(1.0, n.importance)  # importance llega con la velocidad
        n.importance = w
        prev = n


# --------------------------------------------------------------------------------------
# Reducciones
# --------------------------------------------------------------------------------------
def _min_gap_ticks(tick: int, prof: dict, metric: Metric) -> int:
    beats = prof["min_gap_beats"]
    if prof.get("slow_bpm") and metric.tm.bpm_at(tick) < prof["slow_bpm"]:
        beats /= 2
    gap = beats * metric.res
    if prof.get("min_gap_sec"):
        gap = max(gap, prof["min_gap_sec"] / metric.tm.sec_per_beat_at(tick) * metric.res)
    return int(round(gap * 0.98))


def select_notes(items: list, metric: Metric, prof: dict, importance=lambda n: n.importance,
                 gap_fn=None) -> list:
    """Selección greedy por importancia respetando gap mínimo, grilla (blanda) y corridas."""
    if not items:
        return []
    gap_fn = gap_fn or (lambda t: _min_gap_ticks(t, prof, metric))
    grid = prof.get("grid_beats", 0)

    def score(n):
        s = importance(n)
        if grid and not metric.on_grid(n.tick, grid):
            s *= 0.5
        return s

    if grid and prof.get("grid_strict"):
        items = _snap_to_grid(items, metric, grid, importance)
    order = sorted(range(len(items)), key=lambda i: -score(items[i]))
    taken_ticks: list[int] = []
    import bisect
    keep = set()
    for i in order:
        t = items[i].tick
        g = gap_fn(t)
        j = bisect.bisect_left(taken_ticks, t)
        ok = True
        if j > 0 and t - taken_ticks[j - 1] < g:
            ok = False
        if j < len(taken_ticks) and taken_ticks[j] - t < g:
            ok = False
        if ok:
            taken_ticks.insert(j, t)
            keep.add(i)
    chosen = [items[i] for i in sorted(keep)]
    max_run = prof.get("max_run", 0)
    if max_run and len(chosen) > max_run:
        run_gap = prof.get("run_gap_beats")
        tight_fn = (lambda t: run_gap * metric.res * 0.98) if run_gap else \
            (lambda t: gap_fn(t) * 1.05)
        chosen = _break_runs(chosen, max_run, tight_fn, score)
    return chosen


def _snap_to_grid(items: list, metric: Metric, grid: float, importance) -> list:
    """Dificultades bajas: las síncopas más finas que la grilla se sacan (las reducciones
    tienen que salir de Expert, así que no se mueven). Sólo se conserva una síncopa si es
    una nota larga y aislada (fácil de leer)."""
    res = metric.res
    out = []
    for k, n in enumerate(items):
        if metric.on_grid(n.tick, grid):
            out.append(n)
            continue
        prev_gap = n.tick - items[k - 1].tick if k else 10 ** 9
        if getattr(n, "length", 0) >= res and prev_gap >= res:
            out.append(n)
    return out


def _break_runs(chosen: list, max_run: int, tight_fn, score) -> list:
    changed = True
    while changed:
        changed = False
        run = [0]
        for k in range(1, len(chosen) + 1):
            tight = k < len(chosen) and chosen[k].tick - chosen[k - 1].tick <= tight_fn(chosen[k].tick)
            if tight:
                run.append(k)
                continue
            if len(run) > max_run:
                interior = run[1:-1] or run
                worst = min(interior, key=lambda i: score(chosen[i]))
                chosen = chosen[:worst] + chosen[worst + 1:]
                changed = True
                break
            run = [k]
    return chosen


def _chord_policy(chosen: list[GuitarNote], metric: Metric, prof: dict) -> list[bool]:
    """Qué notas de la reducción siguen siendo acorde. En dificultades bajas los acordes van
    en los tiempos fuertes, sostenidos, o repitiendo el mismo acorde (rasgueo); un cambio de
    acorde necesita un mínimo de tiempo desde el anterior."""
    res = metric.res
    min_change = prof.get("chord_min_gap_beats", 0) * res
    keep, last_change, last_pcs = [], -10 ** 9, None
    for n in chosen:
        if not n.is_chord:
            keep.append(False)
            continue
        pcs = frozenset(p % 12 for p in (n.pitches or (n.pitch,)))
        same = pcs == last_pcs
        strong = metric.weight(n.tick) >= 0.75 or n.length >= res
        ok = same or (strong and n.tick - last_change >= min_change) or not min_change
        keep.append(ok)
        if ok and not same:
            last_change, last_pcs = n.tick, pcs
    return keep


def _limit_jumps(groups: list[Group], max_jump: int, beat: int, n_lanes: int) -> None:
    """Sin saltos de carril grandes entre notas rápidas (Medium/Easy)."""
    for a, b in zip(groups, groups[1:]):
        if b.tick - a.tick >= beat:
            continue
        d = b.lanes[0] - a.lanes[0]
        if abs(d) > max_jump:
            root = a.lanes[0] + (max_jump if d > 0 else -max_jump)
            span = b.lanes[-1] - b.lanes[0]
            root = max(0, min(root, n_lanes - 1 - span))
            b.lanes = tuple(l - b.lanes[0] + root for l in b.lanes)


def reduce_five_lane(expert: list[GuitarNote], tm: TempoMap, metric: Metric, prof: dict,
                     instrument: str, expert_lanes: int = 5) -> list[GuitarNote]:
    chosen = select_notes(expert, metric, prof)
    if not chosen:
        return []
    n_lanes = prof["lanes"]
    chord_ok = _chord_policy(chosen, metric, prof)
    groups = []
    for n, cok in zip(chosen, chord_ok):
        pitches = n.pitches or (n.pitch,)
        size, span = chord_shape(tuple(sorted(pitches)), prof["max_chord"], instrument)
        if not cok:
            size, span = 1, 0
        span = min(span, prof.get("chord_max_span", 4))
        root_lane = n.lanes[0] if n.lanes[0] != OPEN else 0
        anchor = root_lane * (n_lanes - 1) / max(1, expert_lanes - 1)
        sp = tuple(sorted(pitches))
        g = Group(n.tick, sp[:1] if size == 1 else sp, n.tick + n.length, 0.8, size, span,
                  anchor=anchor)
        groups.append(g)
    assign_lanes(groups, n_lanes, metric.measure_index, metric.res, anchor_weight=0.6)
    if prof.get("max_jump"):
        _limit_jumps(groups, prof["max_jump"], metric.res, n_lanes)
    out = []
    for n, g in zip(chosen, groups):
        lanes = (OPEN,) if n.lanes == (OPEN,) else g.lanes
        flag = n.flag
        if flag == "tap" and not prof.get("allow_tap"):
            flag = "natural"
        if not prof.get("allow_hopo"):
            flag = "strum"
        out.append(GuitarNote(n.tick, lanes, 0, flag, n.pitch, n.pitches, n.importance))
    ends = [n.tick + n.length if n.length else n.tick for n in chosen]
    _apply_sustains(out, ends, metric, prof["min_sustain_beats"], prof["sustain_gap_beats"])
    return out
