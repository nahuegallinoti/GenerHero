"""Charter de batería (4-lane Pro) y reducciones.

Mapeo estándar de la comunidad (RB / C3):
  bombo -> kick | caja -> rojo | hi-hat -> amarillo platillo | ride -> azul platillo
  crash -> verde platillo (2º crash -> azul) | tom agudo -> amarillo tom
  tom medio -> azul tom | tom de piso -> verde tom
"""
from __future__ import annotations

import bisect
from collections import defaultdict

from ..model import BLUE, GREEN, KICK, RED, YELLOW, DrumNote, NoteEvent, TempoMap
from .metric import Metric, drop_isolated_fine, quantize_times

LABEL_MAP: dict[str, tuple[int, bool]] = {
    "kick": (KICK, False),
    "snare": (RED, False),
    "rimshot": (RED, False),
    "sidestick": (RED, False),
    "hihat": (YELLOW, True),
    "hihat_open": (YELLOW, True),
    "ride": (BLUE, True),
    "ride_bell": (BLUE, True),
    "crash": (GREEN, True),
    "crash2": (BLUE, True),
    "china": (GREEN, True),
    "splash": (BLUE, True),
    "tom_high": (YELLOW, False),
    "tom_mid": (BLUE, False),
    "tom_floor": (GREEN, False),
}

# prioridad para quedarse con 2 manos
HAND_PRIORITY = {"crash": 6, "china": 6, "snare": 5, "rimshot": 5, "tom_high": 4, "tom_mid": 4,
                 "tom_floor": 4, "crash2": 4, "splash": 3, "ride": 3, "ride_bell": 3,
                 "hihat_open": 2.5, "hihat": 2, "sidestick": 1.5}

BASE_IMPORTANCE = {KICK: 0.85, RED: 0.9}


def _resolve_tick(hits: list[tuple[str, float]], max_hands: int) -> list[DrumNote]:
    """Resuelve un instante: mapeo a pads, conflictos tom/platillo y límite de manos."""
    out: list[DrumNote] = []
    kick = [h for h in hits if h[0] == "kick"]
    hands = [h for h in hits if h[0] != "kick" and h[0] in LABEL_MAP]
    # una sola entrada por label
    seen = {}
    for lab, vel in hands:
        seen[lab] = max(vel, seen.get(lab, 0))
    hands = sorted(seen.items(), key=lambda h: -HAND_PRIORITY.get(h[0], 1))[:max_hands]
    used: dict[int, bool] = {}
    # primero platillos, después toms (los toms se corren si chocan con un platillo)
    for lab, vel in sorted(hands, key=lambda h: not LABEL_MAP[h[0]][1]):
        pad, cym = LABEL_MAP[lab]
        if pad in used:
            if cym:
                alt = [p for p in (BLUE, GREEN, YELLOW) if p not in used]
            else:
                alt = [p for p in (BLUE, GREEN, YELLOW, RED) if p not in used and p > pad] or \
                      [p for p in (RED, YELLOW, BLUE, GREEN) if p not in used]
            if not alt:
                continue
            pad = alt[0]
            if pad == RED:
                cym = False
        used[pad] = cym
        out.append(DrumNote(0, pad, cym, velocity=int(vel * 127), label=lab))
    if kick:
        out.append(DrumNote(0, KICK, False, velocity=int(max(v for _, v in kick) * 127), label="kick"))
    return out


def chart_drums(events: list[NoteEvent], tm: TempoMap, metric: Metric, prof: dict,
                double_kick: bool = True, dynamics: bool = False,
                infer_masked_hats: bool | None = None) -> list[DrumNote]:
    """`infer_masked_hats`: agregar hi-hats que el detector no vio bajo una caja/bombo
    (inferencia por patrón, sin evidencia acústica en ese tick). None = valor del perfil
    (`infer_masked_hats`, por defecto true). El pipeline lo apaga con MIDI de referencia."""
    if infer_masked_hats is None:
        infer_masked_hats = bool(prof.get("infer_masked_hats", True))
    events = [e for e in events if e.label in LABEL_MAP]
    if not events:
        return []
    ticks = quantize_times([e.start for e in events], tm, metric.triplet)
    ticks = drop_isolated_fine(ticks, tm.res, metric.triplet)
    by_tick: dict[int, list[tuple[str, float]]] = defaultdict(list)
    for t, e in zip(ticks, events):
        if t is not None:
            by_tick[t].append((e.label, e.velocity))
    notes: list[DrumNote] = []
    for t in sorted(by_tick):
        for n in _resolve_tick(by_tick[t], prof["max_hands"]):
            n.tick = t
            notes.append(n)
    notes = _hat_continuity(notes, metric, prof["max_hands"], infer_masked_hats)
    _velocities(notes, dynamics)
    if double_kick and prof.get("double_kick_interval_sec"):
        _mark_double_kicks(notes, tm, prof["double_kick_interval_sec"])
    _score(notes, metric)
    return notes


def _hat_continuity(notes: list[DrumNote], metric: Metric, max_hands: int,
                    infer_masked: bool = True) -> list[DrumNote]:
    """Continuidad del patrón de hi-hat (como hacen los charters):
    - si hay hi-hat a ambos lados (misma subdivisión) y en el medio hay caja/bombo sin
      platillo, el hi-hat quedó enmascarado: se agrega (sólo con `infer_masked`; es una
      inferencia por patrón, no un golpe detectado);
    - un 'crash' en medio de una corrida de hi-hat y fuera del inicio de compás es un hi-hat
      (reclasifica un golpe detectado, no agrega notas)."""
    by: dict[int, list[DrumNote]] = defaultdict(list)
    for n in notes:
        by[n.tick].append(n)
    hats = {t for t, g in by.items() if any(n.label in ("hihat", "hihat_open") for n in g)}
    res = metric.res
    added = []
    for t, g in by.items():
        for s in (res // 2, res // 4):
            if (t - s) in hats and (t + s) in hats:
                crash = next((n for n in g if n.label == "crash"), None)
                yellow_taken = any(n.pad == YELLOW for n in g if n is not crash)
                if crash is not None and t != metric.measure_start(t) and not yellow_taken:
                    crash.pad, crash.cymbal, crash.label = YELLOW, True, "hihat"
                elif infer_masked and not any(n.cymbal for n in g) \
                        and any(n.pad in (KICK, RED) for n in g):
                    hands = sum(1 for n in g if n.pad != KICK)
                    if hands < max_hands and not any(n.pad == YELLOW for n in g):
                        vel = int(sum(n.velocity for n in by[t - s]) / len(by[t - s]))
                        added.append(DrumNote(t, YELLOW, True, velocity=vel, label="hihat"))
                break
    return sorted(notes + added, key=lambda n: (n.tick, n.pad))


def _velocities(notes: list[DrumNote], dynamics: bool) -> None:
    if not dynamics:
        for n in notes:
            n.velocity = 100
        return
    for n in notes:
        if n.pad == KICK:
            n.velocity = 100
        elif n.velocity >= 118:
            n.velocity = 127
        elif n.velocity <= 30 and n.pad == RED:
            n.velocity = 1
        else:
            n.velocity = 100


def _mark_double_kicks(notes: list[DrumNote], tm: TempoMap, interval: float) -> None:
    """En corridas de bombo más rápidas que `interval`, los golpes alternos pasan a 2x kick
    (Expert+), como en los charts de RB/CH."""
    kicks = [n for n in notes if n.pad == KICK]
    run: list[DrumNote] = []

    def flush():
        if len(run) >= 3:
            for k, n in enumerate(run):
                if k % 2 == 1:
                    n.double_kick = True
        run.clear()

    for a, b in zip(kicks, kicks[1:]):
        if tm.tick_to_sec(b.tick) - tm.tick_to_sec(a.tick) < interval:
            if not run:
                run.append(a)
            run.append(b)
        else:
            flush()
    flush()


def _score(notes: list[DrumNote], metric: Metric) -> None:
    for n in notes:
        base = BASE_IMPORTANCE.get(n.pad)
        if base is None:
            if n.cymbal:
                base = 1.0 if n.label in ("crash", "china") else (0.5 if n.pad == BLUE else 0.45)
            else:
                base = 0.7
        w = metric.weight(n.tick)
        if n.pad == KICK and w >= 0.99:
            base += 0.2
        if n.pad == RED and 0.74 <= w < 0.99:
            base += 0.15  # backbeat
        n.importance = base + 0.8 * w


# --------------------------------------------------------------------------------------
# Reducciones
# --------------------------------------------------------------------------------------
def _category(n: DrumNote) -> str:
    if n.pad == KICK:
        return "kick"
    if n.cymbal and n.label not in ("crash", "china", "crash2", "splash"):
        return "timekeeping"  # hi-hat / ride
    return "hand"


def _snap_drums(notes: list[DrumNote], metric: Metric, grid: float) -> list[DrumNote]:
    """Golpes en síncopas más finas que la grilla de la dificultad se sacan (p.ej. bombos en
    semicorchea en Hard/Medium): las reducciones sólo usan golpes que existen en Expert."""
    return [n for n in notes if metric.on_grid(n.tick, grid)]


def reduce_drums(expert: list[DrumNote], metric: Metric, prof: dict) -> list[DrumNote]:
    res = metric.res
    notes = [n for n in expert if not n.double_kick]
    grid = prof.get("grid_beats", 0)
    if grid and prof.get("grid_strict"):
        notes = _snap_drums(notes, metric, grid)
    gaps = {
        "kick": prof["kick_min_gap_beats"],
        "timekeeping": prof["cymbal_min_gap_beats"],
        "hand": prof["hand_min_gap_beats"],
    }

    def gap_ticks(cat: str, tick: int) -> int:
        g = gaps[cat] * res
        if prof.get("min_gap_sec"):
            g = max(g, prof["min_gap_sec"] / metric.tm.sec_per_beat_at(tick) * res)
        return int(g * 0.98)

    def score(n: DrumNote) -> float:
        s = n.importance
        if grid and not metric.on_grid(n.tick, grid):
            s *= 0.5
        return s

    kept: list[DrumNote] = []
    for cat in ("hand", "kick", "timekeeping"):
        items = sorted([n for n in notes if _category(n) == cat], key=lambda n: -score(n))
        taken: list[int] = []
        for n in items:
            g = gap_ticks(cat, n.tick)
            j = bisect.bisect_left(taken, n.tick)
            same_tick = j < len(taken) and taken[j] == n.tick  # p.ej. caja + tom juntos
            if not same_tick:
                if j > 0 and n.tick - taken[j - 1] < g:
                    continue
                if j < len(taken) and taken[j] - n.tick < g:
                    continue
            taken.insert(j, n.tick)
            kept.append(n)

    # restricciones por instante
    by_tick: dict[int, list[DrumNote]] = defaultdict(list)
    for n in kept:
        by_tick[n.tick].append(n)
    out: list[DrumNote] = []
    for t in sorted(by_tick):
        group = sorted(by_tick[t], key=lambda n: -score(n))
        hands = [n for n in group if n.pad != KICK][: prof["max_hands"]]
        kick = [n for n in group if n.pad == KICK]
        if kick and hands:
            if not prof["kick_with_hand"]:
                # Easy: nunca bombo + mano. Gana la de mayor importancia.
                if score(kick[0]) > score(hands[0]):
                    hands = []
                else:
                    kick = []
            elif len(hands) >= 2 and not prof["kick_with_two_hands"]:
                hands = hands[:1]
        chosen = hands + kick
        chosen = sorted(chosen, key=lambda n: -score(n))[: prof["max_gems"]]
        for n in sorted(chosen, key=lambda n: n.pad):
            out.append(DrumNote(n.tick, n.pad, n.cymbal, False, n.velocity, n.label, n.importance))
    return out
