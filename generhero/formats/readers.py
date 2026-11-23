"""Lectores de notes.mid y notes.chart -> Chart.

Se usan para: evaluar contra charts humanos, calibrar perfiles con un corpus de charts de la
comunidad, previsualizar y testear (round-trip).
"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

import mido

from ..model import (OPEN, Chart, DrumNote, GuitarNote, InstrumentTrack, Phrase, SongMeta,
                     TempoEvent, TempoMap, TimeSig, VocalNote, VocalTrack)
from .common import (CHART_DIFF_REV, CHART_NAME_TO_INST, MID_DIFF_BASE, MID_NAME_TO_INST,
                     chart_hopo_threshold, natural_hopo_flags)


# --------------------------------------------------------------------------------------
# .mid
# --------------------------------------------------------------------------------------
def _txt(s: str) -> str:
    """mido lee el texto como Latin-1 (lo estándar en RB/CH); si en realidad era UTF-8
    (algunos editores lo escriben así), se recupera."""
    try:
        return s.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return s


def _abs_events(track: mido.MidiTrack):
    t = 0
    for msg in track:
        t += msg.time
        yield t, msg


def _note_spans(track: mido.MidiTrack) -> list[tuple[int, int, int, int]]:
    """(start, end, pitch, velocity) emparejando note_on/note_off."""
    open_: dict[int, list[tuple[int, int]]] = defaultdict(list)
    out = []
    for t, msg in _abs_events(track):
        if msg.type == "note_on" and msg.velocity > 0:
            open_[msg.note].append((t, msg.velocity))
        elif msg.type in ("note_off", "note_on"):
            if open_[msg.note]:
                st, vel = open_[msg.note].pop(0)
                out.append((st, t, msg.note, vel))
    return sorted(out)


def _spans_to_phrases(spans, pitch: int) -> list[Phrase]:
    return [Phrase(s, e - s) for s, e, p, _ in spans if p == pitch]


def _in_any(tick: int, phrases: list[Phrase]) -> bool:
    return any(p.tick <= tick < max(p.end, p.tick + 1) for p in phrases)


def read_mid(path: str | Path) -> Chart:
    mf = mido.MidiFile(str(path))
    res = mf.ticks_per_beat
    tempos: list[TempoEvent] = []
    sigs: list[TimeSig] = []
    for tr in mf.tracks:
        for t, msg in _abs_events(tr):
            if msg.type == "set_tempo":
                tempos.append(TempoEvent(t, msg.tempo))
            elif msg.type == "time_signature":
                sigs.append(TimeSig(t, msg.numerator, msg.denominator))
    # deduplicar por tick
    tempos = list({t.tick: t for t in tempos}.values())
    sigs = list({s.tick: s for s in sigs}.values())
    chart = Chart(TempoMap(tempos or None, sigs or None, res=res))
    sus_cut = res // 3  # 1/12 step
    end_tick = 0

    for tr in mf.tracks:
        name = tr.name.strip() if tr.name else ""
        spans = _note_spans(tr)
        texts = [(t, _txt(m.text)) for t, m in _abs_events(tr) if m.type in ("text", "lyrics")]
        if spans:
            end_tick = max(end_tick, max(s[1] for s in spans))
        if name in MID_NAME_TO_INST:
            inst = MID_NAME_TO_INST[name]
            it = InstrumentTrack(inst)
            it.star_power = _spans_to_phrases(spans, 116)
            it.solos = _spans_to_phrases(spans, 103)
            if inst == "drums":
                _read_mid_drums(it, spans)
            else:
                enhanced = any("ENHANCED_OPENS" in x for _, x in texts)
                taps = _sysex_taps(tr) + _spans_to_phrases(spans, 104)
                _read_mid_five(it, spans, sus_cut, enhanced, taps, res)
            chart.tracks[inst] = it
        elif name in ("PART VOCALS", "HARM1", "HARM2", "HARM3", "PART HARM1", "PART HARM2",
                      "PART HARM3"):
            vt = VocalTrack(name.replace("PART HARM", "HARM"))
            lyr = {t: x for t, m in _abs_events(tr) if m.type == "lyrics" for x in [_txt(m.text)]}
            if not lyr:
                lyr = {t: x for t, x in texts if not x.startswith("[")}
            for s, e, p, _ in spans:
                if 36 <= p <= 84:
                    text = lyr.get(s, "")
                    pitch = None if text.endswith("#") or text.endswith("^") else p
                    vt.notes.append(VocalNote(s, e - s, pitch, text))
            vt.phrases = _spans_to_phrases(spans, 105) or _spans_to_phrases(spans, 106)
            vt.star_power = _spans_to_phrases(spans, 116)
            chart.vocals.append(vt)
        elif name == "EVENTS":
            for t, x in texts:
                m = re.match(r"\[?(?:section|prc)[ _](.+?)\]?$", x.strip())
                if m:
                    chart.sections.append((t, m.group(1)))
                elif x.strip("[]") == "end":
                    chart.end_tick = t
    if not chart.end_tick:
        chart.end_tick = end_tick
    return chart


def _sysex_taps(tr: mido.MidiTrack) -> list[Phrase]:
    out, start = [], None
    for t, msg in _abs_events(tr):
        if msg.type == "sysex" and len(msg.data) >= 7 and msg.data[0] == 0x50 and msg.data[1] == 0x53:
            if msg.data[5] == 0x04:
                if msg.data[6] == 1:
                    start = t
                elif start is not None:
                    out.append(Phrase(start, max(1, t - start)))
                    start = None
    return out


def _read_mid_five(it: InstrumentTrack, spans, sus_cut: int, enhanced: bool,
                   taps: list[Phrase], res: int) -> None:
    for diff, base in MID_DIFF_BASE.items():
        by_tick: dict[int, list[tuple[int, int]]] = defaultdict(list)
        force_h = [Phrase(s, max(1, e - s)) for s, e, p, _ in spans if p == base + 5]
        force_s = [Phrase(s, max(1, e - s)) for s, e, p, _ in spans if p == base + 6]
        for s, e, p, _ in spans:
            lane = p - base
            if 0 <= lane <= 4:
                by_tick[s].append((lane, e - s))
            elif lane == -1 and enhanced:
                by_tick[s].append((OPEN, e - s))
        notes = []
        for t in sorted(by_tick):
            lanes = tuple(sorted({l for l, _ in by_tick[t]}))
            if OPEN in lanes and len(lanes) > 1:
                lanes = tuple(l for l in lanes if l != OPEN)
            length = max(ln for _, ln in by_tick[t])
            flag = "natural"
            if _in_any(t, taps):
                flag = "tap"
            elif _in_any(t, force_h):
                flag = "hopo"
            elif _in_any(t, force_s):
                flag = "strum"
            notes.append(GuitarNote(t, lanes, length if length > sus_cut else 0, flag))
        if notes:
            it.notes[diff] = notes
            if any(OPEN in n.lanes for n in notes):
                it.open_notes = True


def _read_mid_drums(it: InstrumentTrack, spans) -> None:
    toms = {pad: [Phrase(s, max(1, e - s)) for s, e, p, _ in spans if p == mk]
            for pad, mk in ((2, 110), (3, 111), (4, 112))}
    it.fills = [Phrase(s, e - s) for s, e, p, _ in spans if p == 120]
    for diff, base in MID_DIFF_BASE.items():
        notes = []
        for s, e, p, v in spans:
            pad = p - base
            if 0 <= pad <= 4:
                cym = pad in (2, 3, 4) and not _in_any(s, toms[pad])
                notes.append(DrumNote(s, pad, cym, velocity=v))
            elif diff == "expert" and p == 95:
                notes.append(DrumNote(s, 0, double_kick=True, velocity=v))
        if notes:
            it.notes[diff] = sorted(notes, key=lambda n: (n.tick, n.pad))


# --------------------------------------------------------------------------------------
# .chart
# --------------------------------------------------------------------------------------
_SECTION_RE = re.compile(r"^\[(.+?)\]\s*$")
_ROW_RE = re.compile(r"^\s*(\d+)\s*=\s*(\w+)\s+(.*)$")


def _parse_chart_sections(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    cur = None
    for line in text.splitlines():
        line = line.strip().lstrip("﻿")
        m = _SECTION_RE.match(line)
        if m:
            cur = m.group(1)
            out[cur] = []
        elif line in ("{", "}") or not line:
            continue
        elif cur is not None:
            out[cur].append(line)
    return out


def read_chart(path: str | Path) -> Chart:
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    secs = _parse_chart_sections(text)
    meta = SongMeta()
    res = 192
    for line in secs.get("Song", []):
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip().strip('"')
        if k == "Resolution":
            res = int(float(v))
        elif k == "Name":
            meta.name = v
        elif k == "Artist":
            meta.artist = v
        elif k == "Charter":
            meta.charter = v
    tempos, sigs = [], []
    for line in secs.get("SyncTrack", []):
        m = _ROW_RE.match(line)
        if not m:
            continue
        tick, kind, args = int(m.group(1)), m.group(2), m.group(3).split()
        if kind == "B":
            tempos.append(TempoEvent(tick, round(60_000_000_000 / int(args[0]))))
        elif kind == "TS":
            den = 2 ** int(args[1]) if len(args) > 1 else 4
            sigs.append(TimeSig(tick, int(args[0]), den))
    chart = Chart(TempoMap(tempos or None, sigs or None, res=res), meta=meta)
    vt = VocalTrack()
    phrase_start = None
    end_tick = 0
    for line in secs.get("Events", []):
        m = _ROW_RE.match(line)
        if not m:
            continue
        tick, txt = int(m.group(1)), m.group(3).strip().strip('"')
        end_tick = max(end_tick, tick)
        if txt.startswith("section ") or txt.startswith("prc_"):
            chart.sections.append((tick, txt.split(" ", 1)[1] if " " in txt else txt[4:]))
        elif txt.startswith("lyric "):
            vt.notes.append(VocalNote(tick, 0, None, txt[6:]))
        elif txt == "phrase_start":
            phrase_start = tick
        elif txt == "phrase_end" and phrase_start is not None:
            vt.phrases.append(Phrase(phrase_start, tick - phrase_start))
            phrase_start = None
        elif txt == "end":
            chart.end_tick = tick
    if vt.notes:
        chart.vocals.append(vt)

    for name, rows in secs.items():
        prefix = next((k for k in CHART_DIFF_REV if name.startswith(k)), None)
        if prefix is None:
            continue
        diff = CHART_DIFF_REV[prefix]
        inst = CHART_NAME_TO_INST.get(name[len(prefix):])
        if inst is None:
            continue
        it = chart.tracks.setdefault(inst, InstrumentTrack(inst))
        by_tick: dict[int, list[tuple[int, int]]] = defaultdict(list)
        sp, fills = [], []
        for line in rows:
            m = _ROW_RE.match(line)
            if not m:
                continue
            tick, kind, args = int(m.group(1)), m.group(2), m.group(3).split()
            end_tick = max(end_tick, tick)
            if kind == "N":
                by_tick[tick].append((int(args[0]), int(args[1]) if len(args) > 1 else 0))
            elif kind == "S" and args[0] == "2":
                sp.append(Phrase(tick, int(args[1])))
            elif kind == "S" and args[0] == "64":
                fills.append(Phrase(tick, int(args[1])))
        if not it.star_power:
            it.star_power = sp
        if inst == "drums":
            it.fills = it.fills or fills
            notes = []
            for t in sorted(by_tick):
                types = {ty for ty, _ in by_tick[t]}
                for ty in sorted(types):
                    if 0 <= ty <= 4:
                        notes.append(DrumNote(t, ty, cymbal=(ty in (2, 3, 4) and (64 + ty) in types)))
                    elif ty == 32:
                        notes.append(DrumNote(t, 0, double_kick=True))
            it.notes[diff] = notes
        else:
            notes, forced, tap = [], [], []
            for t in sorted(by_tick):
                lanes = tuple(sorted({ty if ty < 5 else OPEN for ty, _ in by_tick[t]
                                      if ty <= 4 or ty == 7}))
                if not lanes:
                    continue
                length = max(ln for ty, ln in by_tick[t] if ty <= 4 or ty == 7)
                types = {ty for ty, _ in by_tick[t]}
                notes.append(GuitarNote(t, lanes, length))
                forced.append(5 in types)
                tap.append(6 in types)
            nat = natural_hopo_flags(notes, chart_hopo_threshold(res))
            for n, f, tp, h in zip(notes, forced, tap, nat):
                if tp:
                    n.flag = "tap"
                elif f:
                    n.flag = "strum" if h else "hopo"
            it.notes[diff] = notes
    chart.end_tick = chart.end_tick or end_tick
    return chart


def read_any(path: str | Path) -> Chart:
    p = Path(path)
    if p.is_dir():
        for name in ("notes.mid", "notes.chart"):
            if (p / name).exists():
                return read_any(p / name)
        raise FileNotFoundError(f"No hay notes.mid ni notes.chart en {p}")
    if p.suffix.lower() == ".chart":
        return read_chart(p)
    return read_mid(p)
