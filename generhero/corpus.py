"""Estadísticas de un corpus de charts (p.ej. tu carpeta Songs de Clone Hero) para calibrar
los perfiles de reducción con las prácticas reales de la comunidad."""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from .formats.readers import read_any
from .model import KICK, OPEN


def find_charts(root: str | Path) -> list[Path]:
    root = Path(root)
    out = []
    for p in root.rglob("*"):
        if p.name.lower() in ("notes.mid", "notes.chart"):
            out.append(p)
    # si hay .mid y .chart en la misma carpeta, preferir .mid
    by_dir = {}
    for p in sorted(out, key=lambda p: p.suffix != ".mid"):
        by_dir.setdefault(p.parent, p)
    return list(by_dir.values())


def chart_stats(path: Path) -> dict:
    ch = read_any(path)
    tm = ch.tempo_map
    res = tm.res
    out: dict = {}
    for inst, tr in ch.tracks.items():
        out[inst] = {}
        for diff, notes in tr.notes.items():
            if len(notes) < 10:
                continue
            ticks = sorted({n.tick for n in notes})
            dur = tm.tick_to_sec(ticks[-1]) - tm.tick_to_sec(ticks[0])
            gaps_beats = np.diff(ticks) / res
            s = {"nps": len(ticks) / max(dur, 1), "gap_p5": float(np.percentile(gaps_beats, 5)),
                 "gap_p25": float(np.percentile(gaps_beats, 25))}
            if inst == "drums":
                by = defaultdict(list)
                for n in notes:
                    by[n.tick].append(n)
                s["max_gems"] = max(len(v) for v in by.values())
                s["max_hands"] = max(sum(1 for n in v if n.pad != KICK) for v in by.values())
                s["kick_with_hand_ratio"] = float(np.mean([any(n.pad == KICK for n in v) and any(n.pad != KICK for n in v) for v in by.values()]))
            else:
                s["chord_ratio"] = float(np.mean([len(n.lanes) > 1 for n in notes]))
                s["max_chord"] = max(len(n.lanes) for n in notes)
                lanes = [l for n in notes for l in n.lanes if l != OPEN]
                s["lanes_used"] = (max(lanes) + 1) if lanes else 0
                s["sustain_ratio"] = float(np.mean([n.length > 0 for n in notes]))
            out[inst][diff] = s
    return out


def corpus_stats(root: str | Path, limit: int | None = None, progress=None) -> dict:
    paths = find_charts(root)[:limit]
    agg: dict = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    ok = 0
    for i, p in enumerate(paths):
        if progress:
            progress(i, len(paths), p)
        try:
            st = chart_stats(p)
        except Exception:
            continue
        ok += 1
        for inst, byd in st.items():
            for d, s in byd.items():
                for k, v in s.items():
                    agg[inst][d][k].append(v)
    summary = {"charts": ok}
    for inst, byd in agg.items():
        summary[inst] = {}
        for d, ks in byd.items():
            summary[inst][d] = {k: {"median": float(np.median(v)), "p90": float(np.percentile(v, 90)),
                                    "n": len(v)} for k, v in ks.items()}
    return summary


def suggest_profile(summary: dict) -> dict:
    """Convierte las estadísticas en un perfil (sólo sobreescribe lo que se puede inferir)."""
    prof: dict = {"five_lane": {}, "drums": {}}
    for inst in ("guitar", "bass", "keys", "rhythm"):
        for d, s in summary.get(inst, {}).items():
            if d == "expert" or "gap_p5" not in s:
                continue
            p = prof["five_lane"].setdefault(d, {})
            p["min_gap_beats"] = round(max(p.get("min_gap_beats", 0), s["gap_p5"]["median"]), 3)
            p["max_chord"] = int(round(s["max_chord"]["median"]))
            p["lanes"] = int(round(s["lanes_used"]["median"]))
    for d, s in summary.get("drums", {}).items():
        if d == "expert":
            continue
        p = prof["drums"].setdefault(d, {})
        p["max_gems"] = int(round(s["max_gems"]["median"]))
        p["max_hands"] = int(round(s["max_hands"]["median"]))
        p["kick_with_hand"] = s["kick_with_hand_ratio"]["median"] > 0.01
    return prof


def write_profile(summary: dict, path: str | Path) -> Path:
    Path(path).write_text(json.dumps(suggest_profile(summary), indent=2), encoding="utf-8")
    return Path(path)
