"""Validador (lint) del chart: verifica reglas de formato y de reducción."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass

from .formats.common import effective_hopo, mid_hopo_threshold
from .model import KICK, OPEN, Chart


@dataclass
class Issue:
    severity: str  # error | warning | info
    instrument: str
    difficulty: str
    tick: int
    seconds: float
    message: str

    def to_dict(self) -> dict:
        return asdict(self)


def validate(chart: Chart, profile: dict) -> list[Issue]:
    tm = chart.tempo_map
    issues: list[Issue] = []

    def add(sev, inst, diff, tick, msg):
        issues.append(Issue(sev, inst, diff, tick, round(tm.tick_to_sec(tick), 3), msg))

    for inst, tr in chart.tracks.items():
        expert_ticks = {n.tick for n in tr.notes.get("expert", [])}
        for diff, notes in tr.notes.items():
            if inst == "drums":
                prof = profile["drums"][diff]
                _check_drums(notes, prof, diff, inst, add)
            else:
                prof = profile["five_lane"][diff]
                _check_five(notes, prof, diff, inst, add, chart.res)
            if diff != "expert" and expert_ticks:
                extra = [n.tick for n in notes if n.tick not in expert_ticks]
                for t in extra[:5]:
                    add("error", inst, diff, t, "Nota que no existe en Expert (las reducciones deben salir de Expert)")
            for p in tr.star_power:
                if not any(p.tick <= n.tick < p.end for n in notes):
                    add("error", inst, diff, p.tick, "Frase de Star Power sin notas")
        for f in tr.fills:
            if any(f.tick < p.end and p.tick < f.end for p in tr.star_power):
                add("error", inst, "all", f.tick, "Fill de activación solapado con Star Power")
    for vt in chart.vocals:
        _check_vocals(vt, add)
    # inicio
    firsts = [n.tick for tr in chart.tracks.values() for ns in tr.notes.values() for n in ns[:1]]
    if firsts and tm.tick_to_sec(min(firsts)) < 1.5:
        add("warning", "all", "all", min(firsts), "La primera nota llega antes de 1.5 s (poco tiempo para prepararse)")
    for t in tm.tempos[1:]:
        if not (30 <= t.bpm <= 400):
            add("warning", "tempo", "all", t.tick, f"Tempo fuera de rango razonable: {t.bpm:.1f} BPM")
    return issues


def _check_five(notes, prof, diff, inst, add, res):
    prev = None
    for n in notes:
        lanes = [l for l in n.lanes if l != OPEN]
        if len(n.lanes) > prof["max_chord"]:
            add("error", inst, diff, n.tick, f"Acorde de {len(n.lanes)} notas (máx {prof['max_chord']})")
        if lanes and max(lanes) >= prof["lanes"]:
            add("error", inst, diff, n.tick, f"Carril {max(lanes)} no permitido en {diff}")
        if prev is not None:
            if n.tick - prev.tick < 10:
                add("error", inst, diff, n.tick, "Notas a menos de 10 ticks (se fusionan en acorde)")
            if prev.length and prev.tick + prev.length > n.tick:
                add("error", inst, diff, prev.tick, "Sustain que se superpone con la nota siguiente")
        prev = n
    if not prof.get("allow_hopo"):
        hop = effective_hopo(notes, mid_hopo_threshold(res))
        for n, h in zip(notes, hop):
            if h:
                add("warning", inst, diff, n.tick, "HOPO en una dificultad que no los usa")
                break


def _check_drums(notes, prof, diff, inst, add):
    by = defaultdict(list)
    for n in notes:
        by[n.tick].append(n)
    for t, grp in by.items():
        hands = [n for n in grp if n.pad != KICK]
        kicks = [n for n in grp if n.pad == KICK and not n.double_kick]
        if len(hands) > prof["max_hands"]:
            add("error", inst, diff, t, f"{len(hands)} golpes de mano simultáneos (máx {prof['max_hands']})")
        if len(hands) + len(kicks) > prof["max_gems"]:
            add("error", inst, diff, t, f"{len(hands) + len(kicks)} gemas simultáneas (máx {prof['max_gems']})")
        pads = [n.pad for n in hands]
        if len(pads) != len(set(pads)):
            add("error", inst, diff, t, "Tom y platillo del mismo color a la vez")
        if kicks and hands and not prof["kick_with_hand"]:
            add("error", inst, diff, t, "Bombo + mano a la vez (no permitido en esta dificultad)")
        if diff != "expert" and any(n.double_kick for n in grp):
            add("error", inst, diff, t, "2x kick fuera de Expert")


def _check_vocals(vt, add):
    prev = None
    for n in vt.notes:
        if n.pitch is not None and not (36 <= n.pitch <= 84):
            add("error", "vocals", vt.name, n.tick, f"Altura {n.pitch} fuera de rango 36-84")
        if prev is not None and prev.tick + prev.length > n.tick:
            add("error", "vocals", vt.name, n.tick, "Notas de voz superpuestas")
        if vt.phrases and not any(p.tick <= n.tick < p.end for p in vt.phrases):
            add("error", "vocals", vt.name, n.tick, "Nota de voz fuera de una frase")
        prev = n
    for a, b in zip(vt.phrases, vt.phrases[1:]):
        if a.end > b.tick:
            add("error", "vocals", vt.name, b.tick, "Frases de voz superpuestas")
    for p in vt.phrases:
        first = next((n for n in vt.notes if p.tick <= n.tick < p.end), None)
        if first is not None and first.lyric == "+":
            add("warning", "vocals", vt.name, first.tick, "Frase que empieza con '+'")


def summarize(issues: list[Issue]) -> dict:
    out = {"error": 0, "warning": 0, "info": 0}
    for i in issues:
        out[i.severity] = out.get(i.severity, 0) + 1
    return out
