"""Escritor de notes.chart (formato Moonscraper / Clone Hero)."""
from __future__ import annotations

import math
from pathlib import Path

from ..model import OPEN, Chart, DrumNote
from .common import CHART_DIFF, CHART_INST_NAMES, chart_hopo_threshold, natural_hopo_flags


def _q(s: str) -> str:
    return '"' + s.replace('"', "'") + '"'


def _song_section(chart: Chart, streams: dict[str, str]) -> list[str]:
    m = chart.meta
    lines = [
        f"  Name = {_q(m.name)}",
        f"  Artist = {_q(m.artist)}",
        f"  Charter = {_q(m.charter)}",
        f"  Album = {_q(m.album)}",
        f"  Year = {_q(', ' + m.year if m.year else '')}",
        "  Offset = 0",
        f"  Resolution = {chart.res}",
        "  Player2 = bass",
        "  Difficulty = 0",
        f"  PreviewStart = {m.preview_start_ms / 1000:.3f}",
        "  PreviewEnd = 0",
        f"  Genre = {_q(m.genre)}",
        '  MediaType = "cd"',
    ]
    for key, fname in streams.items():
        lines.append(f"  {key} = {_q(fname)}")
    return lines


def _sync_section(chart: Chart) -> list[str]:
    rows: list[tuple[int, int, str]] = []
    for ts in chart.tempo_map.timesigs:
        if ts.den == 4:
            rows.append((ts.tick, 0, f"TS {ts.num}"))
        else:
            rows.append((ts.tick, 0, f"TS {ts.num} {int(math.log2(ts.den))}"))
    for t in chart.tempo_map.tempos:
        rows.append((t.tick, 1, f"B {round(t.bpm * 1000)}"))
    rows.sort()
    return [f"  {tick} = {txt}" for tick, _, txt in rows]


def _events_section(chart: Chart) -> list[str]:
    rows: list[tuple[int, int, str]] = []
    for tick, name in chart.sections:
        rows.append((tick, 0, f"E {_q('section ' + name)}"))
    if chart.vocals:
        vt = chart.vocals[0]
        for p in vt.phrases:
            rows.append((p.tick, 1, f"E {_q('phrase_start')}"))
            rows.append((p.end, -1, f"E {_q('phrase_end')}"))
        for n in vt.notes:
            if n.lyric and n.lyric != "+":
                rows.append((n.tick, 2, f"E {_q('lyric ' + n.lyric)}"))
    rows.append((chart.end_tick, 3, f"E {_q('end')}"))
    rows.sort(key=lambda r: (r[0], r[1]))
    return [f"  {tick} = {txt}" for tick, _, txt in rows]


def _five_lane_rows(chart: Chart, inst: str, diff: str) -> list[str]:
    tr = chart.tracks[inst]
    notes = sorted(tr.notes.get(diff, []), key=lambda n: n.tick)
    nat = natural_hopo_flags(notes, chart_hopo_threshold(chart.res))
    rows: list[tuple[int, int, str]] = []
    for n, h in zip(notes, nat):
        for lane in n.lanes:
            rows.append((n.tick, 0, f"N {7 if lane == OPEN else lane} {n.length}"))
        if n.flag == "tap":
            rows.append((n.tick, 0, "N 6 0"))
        else:
            want = {"hopo": True, "strum": False}.get(n.flag, h)
            if want != h:
                rows.append((n.tick, 0, "N 5 0"))
    for p in tr.star_power:
        rows.append((p.tick, 1, f"S 2 {p.length}"))
    for p in tr.solos:
        rows.append((p.tick, 2, "E solo"))
        rows.append((p.end, 2, "E soloend"))
    rows.sort(key=lambda r: (r[0], r[1]))
    return [f"  {tick} = {txt}" for tick, _, txt in rows]


def _drum_rows(chart: Chart, diff: str) -> list[str]:
    tr = chart.tracks["drums"]
    rows: list[tuple[int, int, str]] = []
    for n in sorted(tr.notes.get(diff, []), key=lambda n: (n.tick, n.pad)):
        n: DrumNote
        if n.pad == 0 and n.double_kick:
            if diff == "expert":
                rows.append((n.tick, 0, "N 32 0"))
            continue
        rows.append((n.tick, 0, f"N {n.pad} 0"))
        # En .chart los colores son TOMS por defecto: marcar platillos con 66/67/68
        if n.cymbal and n.pad in (2, 3, 4):
            rows.append((n.tick, 0, f"N {64 + n.pad} 0"))
        if n.pad > 0 and n.velocity >= 127:
            rows.append((n.tick, 0, f"N {33 + n.pad} 0"))
        elif n.pad > 0 and n.velocity <= 1:
            rows.append((n.tick, 0, f"N {39 + n.pad} 0"))
    for p in tr.star_power:
        rows.append((p.tick, 1, f"S 2 {p.length}"))
    for p in tr.fills:
        rows.append((p.tick, 1, f"S 64 {p.length}"))
    for p, lanes in tr.rolls:
        rows.append((p.tick, 1, f"S {65 if lanes == 1 else 66} {p.length}"))
    for p in tr.solos:
        rows.append((p.tick, 2, "E solo"))
        rows.append((p.end, 2, "E soloend"))
    rows.sort(key=lambda r: (r[0], r[1]))
    return [f"  {tick} = {txt}" for tick, _, txt in rows]


def write_chart(chart: Chart, path: str | Path, streams: dict[str, str] | None = None) -> Path:
    path = Path(path)
    streams = streams or {"MusicStream": "song.ogg"}
    out: list[str] = []

    def section(name: str, lines: list[str]) -> None:
        out.append(f"[{name}]")
        out.append("{")
        out.extend(lines)
        out.append("}")

    section("Song", _song_section(chart, streams))
    section("SyncTrack", _sync_section(chart))
    section("Events", _events_section(chart))
    for inst in ("guitar", "bass", "rhythm", "keys", "drums"):
        tr = chart.tracks.get(inst)
        if tr is None:
            continue
        for diff in ("expert", "hard", "medium", "easy"):
            if not tr.notes.get(diff):
                continue
            name = CHART_DIFF[diff] + CHART_INST_NAMES[inst]
            rows = _drum_rows(chart, diff) if inst == "drums" else _five_lane_rows(chart, inst, diff)
            section(name, rows)
    path.write_text("\r\n".join(out) + "\r\n", encoding="utf-8-sig")
    return path
