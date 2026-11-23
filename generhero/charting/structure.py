"""Elementos estructurales: Star Power/Overdrive, solos, fills de batería, dificultad."""
from __future__ import annotations

import numpy as np

from ..model import GREEN, KICK, Chart, DrumNote, Phrase, TempoMap, VocalTrack
from .metric import Metric


def _note_end(n) -> int:
    return n.tick + max(getattr(n, "length", 0), 1)


def star_power_phrases(notes_by_diff: dict[str, list], tm: TempoMap, metric: Metric,
                       prof: dict, avoid: list[Phrase] | None = None) -> list[Phrase]:
    """Frases de 1-2 compases, ~cada `seconds_between` s, mismas en todas las dificultades.
    Cada frase debe tener al menos una nota en cada dificultad."""
    expert = notes_by_diff.get("expert") or next(iter(notes_by_diff.values()), [])
    if len(expert) < 8:
        return []
    avoid = avoid or []
    measures = metric.measures
    t_first = tm.tick_to_sec(expert[0].tick)
    t_last = tm.tick_to_sec(expert[-1].tick)
    n_target = max(1, int((t_last - t_first) / prof["seconds_between"]))
    ticks = np.array([n.tick for n in expert])
    diff_ticks = {d: np.array([n.tick for n in ns]) for d, ns in notes_by_diff.items()}

    candidates = []
    for i, ms in enumerate(measures[:-1]):
        for span in (1, 2):
            if i + span >= len(measures):
                continue
            me = measures[i + span]
            beats = (me - ms) / tm.res
            if beats < prof["min_beats"] or beats > prof["max_beats"]:
                continue
            inside = ticks[(ticks >= ms) & (ticks < me)]
            if len(inside) < 2:
                continue
            if any(len(dt[(dt >= ms) & (dt < me)]) == 0 for dt in diff_ticks.values()):
                continue
            if any(p.tick < me and ms < p.end for p in avoid):
                continue
            score = len(inside) / beats + (0.5 if span == 1 else 0.0)
            candidates.append((ms, me, score, tm.tick_to_sec(ms)))

    chosen: list[tuple[int, int]] = []
    slot = (t_last - t_first) / n_target
    for k in range(n_target):
        lo, hi = t_first + k * slot + slot * 0.25, t_first + (k + 1) * slot
        pool = [c for c in candidates if lo <= c[3] < hi
                and all(c[0] >= e + 4 * tm.res * 4 or c[1] <= s - 4 * tm.res * 4 for s, e in chosen)]
        if pool:
            best = max(pool, key=lambda c: c[2])
            chosen.append((best[0], best[1]))
    phrases = []
    for ms, me in sorted(chosen):
        inside = [n for n in expert if ms <= n.tick < me]
        start = inside[0].tick
        end = max(_note_end(n) for n in inside)
        phrases.append(Phrase(start, end - start))
    return phrases


def solo_phrases(notes: list, vocals: VocalTrack | None, tm: TempoMap,
                 metric: Metric) -> list[Phrase]:
    """Solo = tramo de >= 4 compases con densidad alta y sin voz."""
    if len(notes) < 32:
        return []
    ms = metric.measures
    counts = np.zeros(len(ms))
    for n in notes:
        counts[metric.measure_index(n.tick)] += 1
    active = counts[counts > 0]
    if not len(active):
        return []
    thr = max(np.median(active) * 1.7, 8)
    vocal_measures = set()
    if vocals:
        for v in vocals.notes:
            vocal_measures.add(metric.measure_index(v.tick))
    flags = [(counts[i] >= thr and i not in vocal_measures) for i in range(len(ms))]
    out, i = [], 0
    while i < len(flags):
        if flags[i]:
            j = i
            while j + 1 < len(flags) and (flags[j + 1] or (j + 2 < len(flags) and flags[j + 2])):
                j += 1
            if j - i + 1 >= 4:
                start = next((n.tick for n in notes if n.tick >= ms[i]), ms[i])
                end_m = ms[j + 1] if j + 1 < len(ms) else ms[j] + tm.res * 4
                last = [n for n in notes if n.tick < end_m]
                end = _note_end(last[-1]) if last else end_m
                out.append(Phrase(start, end - start))
            i = j + 1
        else:
            i += 1
    return out


def drum_fills(expert: list[DrumNote], sections: list[tuple[int, str]], metric: Metric,
               prof: dict, star_power: list[Phrase], all_diffs: dict[str, list[DrumNote]]) -> list[Phrase]:
    """Fills de activación: terminan en un platillo crash en el primer tiempo de un compás,
    no se solapan con Star Power, separados por >= N compases."""
    res = metric.res
    crash_ticks = {n.tick for n in expert if n.cymbal and n.pad in (GREEN, 3) and
                   n.label in ("crash", "china", "crash2", "splash", "")}
    section_ticks = {t for t, _ in sections}
    ms = metric.measures
    fills: list[Phrase] = []
    last_m = -999
    for i, m in enumerate(ms):
        if i < prof["skip_first_measures"] or i - last_m < prof["min_measures_between"]:
            continue
        if m not in crash_ticks:
            continue
        # preferir finales de sección o cada 8 compases
        if m not in section_ticks and i % 4 != 0:
            continue
        start = m - int(prof["length_beats"] * res)
        end = m + res // 8
        if any(p.tick < end and start < p.end for p in star_power):
            continue
        if not all(any(n.tick == m for n in ns) for ns in all_diffs.values()):
            continue
        # debe haber algo para tocar dentro del fill
        if not any(start <= n.tick < m and n.pad != KICK for n in expert):
            continue
        fills.append(Phrase(start, end - start))
        last_m = i
    return fills


TIER_BOUNDS = {
    "guitar": [1.5, 2.5, 3.5, 4.5, 6.0, 7.5],
    "rhythm": [1.5, 2.5, 3.5, 4.5, 6.0, 7.5],
    "bass": [1.2, 2.0, 3.0, 4.0, 5.5, 7.0],
    "keys": [1.5, 2.5, 3.5, 4.5, 6.0, 7.5],
    "drums": [3.0, 4.0, 5.0, 6.0, 7.5, 9.0],
    "vocals": [0.8, 1.2, 1.6, 2.0, 2.5, 3.0],
}


def difficulty_tier(instrument: str, notes: list, tm: TempoMap) -> int:
    if len(notes) < 2:
        return 0
    ticks = sorted({n.tick for n in notes})
    dur = tm.tick_to_sec(ticks[-1]) - tm.tick_to_sec(ticks[0])
    nps = len(ticks) / max(dur, 1.0)
    bounds = TIER_BOUNDS.get(instrument, TIER_BOUNDS["guitar"])
    return int(sum(nps > b for b in bounds))


def compute_tiers(chart: Chart) -> None:
    tiers = {}
    for inst, tr in chart.tracks.items():
        ex = tr.notes.get("expert") or next(iter(tr.notes.values()), [])
        tiers[inst] = difficulty_tier(inst, ex, chart.tempo_map)
    if chart.vocals and chart.vocals[0].notes:
        tiers["vocals"] = difficulty_tier("vocals", chart.vocals[0].notes, chart.tempo_map)
    chart.difficulty_tiers = tiers
