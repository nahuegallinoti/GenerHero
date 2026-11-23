"""Escritor de notes.mid (formato RBN / Clone Hero / YARG)."""
from __future__ import annotations

from pathlib import Path

import mido

from ..model import OPEN, Chart, DrumNote, InstrumentTrack, VocalTrack
from .common import (DIFF_INDEX, MID_DIFF_BASE, MID_TRACK_NAMES, mid_hopo_threshold,
                     natural_hopo_flags, nosus_len)

# Orden dentro de un mismo tick: note_off < meta/sysex < note_on
_ORDER = {"note_off": 0, "meta": 1, "note_on": 2}


class _TrackBuilder:
    def __init__(self, name: str):
        self.name = name
        self.events: list[tuple[int, int, mido.Message | mido.MetaMessage]] = []

    def note(self, tick: int, length: int, pitch: int, velocity: int = 100) -> None:
        length = max(1, int(length))
        self.events.append((tick, _ORDER["note_on"],
                            mido.Message("note_on", note=pitch, velocity=max(1, min(127, velocity)))))
        self.events.append((tick + length, _ORDER["note_off"],
                            mido.Message("note_off", note=pitch, velocity=0)))

    def text(self, tick: int, text: str, kind: str = "text") -> None:
        self.events.append((tick, _ORDER["meta"], mido.MetaMessage(kind, text=text)))

    def sysex(self, tick: int, data: list[int]) -> None:
        self.events.append((tick, _ORDER["meta"], mido.Message("sysex", data=data)))

    def build(self) -> mido.MidiTrack:
        tr = mido.MidiTrack()
        tr.append(mido.MetaMessage("track_name", name=self.name, time=0))
        # orden estable: tick, tipo, nota
        evs = sorted(self.events, key=lambda e: (e[0], e[1],
                                                 getattr(e[2], "note", 0)))
        last = 0
        for tick, _, msg in evs:
            tr.append(msg.copy(time=tick - last))
            last = tick
        tr.append(mido.MetaMessage("end_of_track", time=0))
        return tr


def _tempo_track(chart: Chart) -> mido.MidiTrack:
    tb = _TrackBuilder(chart.meta.name)
    tm = chart.tempo_map
    for ts in tm.timesigs:
        tb.events.append((ts.tick, 1, mido.MetaMessage(
            "time_signature", numerator=ts.num, denominator=ts.den,
            clocks_per_click=24, notated_32nd_notes_per_beat=8)))
    for t in tm.tempos:
        tb.events.append((t.tick, 1, mido.MetaMessage("set_tempo", tempo=int(t.us_per_qn))))
    return tb.build()


def _five_lane_track(chart: Chart, tr: InstrumentTrack) -> mido.MidiTrack:
    tb = _TrackBuilder(MID_TRACK_NAMES[tr.instrument])
    res = chart.res
    nos = nosus_len(res)
    thr = mid_hopo_threshold(res)
    has_open = any(OPEN in n.lanes for notes in tr.notes.values() for n in notes)
    if has_open:
        tb.text(0, "[ENHANCED_OPENS]")
    for diff, notes in tr.notes.items():
        base = MID_DIFF_BASE[diff]
        notes = sorted(notes, key=lambda n: n.tick)
        natural = natural_hopo_flags(notes, thr)
        tap_start: int | None = None
        tap_end = 0
        for n, nat in zip(notes, natural):
            length = n.length if n.length > 0 else nos
            for lane in n.lanes:
                pitch = base - 1 if lane == OPEN else base + lane
                tb.note(n.tick, length, pitch)
            if n.flag == "tap":
                if tap_start is None:
                    tap_start = n.tick
                tap_end = n.tick + 1
                continue
            if tap_start is not None:
                _tap(tb, tap_start, tap_end, diff)
                tap_start = None
            want = {"hopo": True, "strum": False}.get(n.flag, nat)
            if want != nat:
                tb.note(n.tick, 1, base + (5 if want else 6))
        if tap_start is not None:
            _tap(tb, tap_start, tap_end, diff)
    for p in tr.star_power:
        tb.note(p.tick, p.length, 116)
    for p in tr.solos:
        tb.note(p.tick, p.length, 103)
    for tick, text in tr.events:
        tb.text(tick, text)
    return tb.build()


def _tap(tb: _TrackBuilder, start: int, end: int, diff: str) -> None:
    d = DIFF_INDEX[diff]
    tb.sysex(start, [0x50, 0x53, 0x00, 0x00, d, 0x04, 0x01])
    tb.sysex(end, [0x50, 0x53, 0x00, 0x00, d, 0x04, 0x00])


def _drum_track(chart: Chart, tr: InstrumentTrack, dynamics: bool) -> mido.MidiTrack:
    tb = _TrackBuilder("PART DRUMS")
    nos = nosus_len(chart.res)
    for d in range(4):
        tb.text(0, f"[mix {d} drums0]")
    if dynamics:
        tb.text(0, "[ENABLE_CHART_DYNAMICS]")
    tom_ticks: dict[int, set[int]] = {2: set(), 3: set(), 4: set()}
    for diff, notes in tr.notes.items():
        base = MID_DIFF_BASE[diff]
        for n in notes:
            n: DrumNote
            vel = n.velocity if dynamics else 100
            if n.pad == 0 and n.double_kick:
                if diff == "expert":
                    tb.note(n.tick, nos, 95, vel)
                continue
            tb.note(n.tick, nos, base + n.pad, vel)
            if n.pad in (2, 3, 4) and not n.cymbal:
                tom_ticks[n.pad].add(n.tick)
    marker = {2: 110, 3: 111, 4: 112}
    for pad, ticks in tom_ticks.items():
        for t in sorted(ticks):
            tb.note(t, nos, marker[pad])
    for p in tr.star_power:
        tb.note(p.tick, p.length, 116)
    for p in tr.solos:
        tb.note(p.tick, p.length, 103)
    for p in tr.fills:
        for pitch in range(120, 125):
            tb.note(p.tick, p.length, pitch)
    for p, lanes in tr.rolls:
        tb.note(p.tick, p.length, 126 if lanes == 1 else 127)
    for tick, text in tr.events:
        tb.text(tick, text)
    return tb.build()


def _vocal_track(chart: Chart, vt: VocalTrack) -> mido.MidiTrack:
    tb = _TrackBuilder(vt.name)
    if vt.name != "HARM3":
        for p in vt.phrases:
            tb.note(p.tick, p.length, 105)
    for p in vt.star_power:
        tb.note(p.tick, p.length, 116)
    for n in vt.notes:
        pitch = n.pitch if n.pitch is not None else 60
        pitch = max(36, min(84, pitch))
        tb.note(n.tick, max(1, n.length), pitch)
        lyric = n.lyric or "a"
        if n.pitch is None and not lyric.endswith("#") and lyric != "+":
            lyric += "#"
        tb.text(n.tick, lyric, kind="lyrics")
    return tb.build()


def _events_track(chart: Chart) -> mido.MidiTrack:
    tb = _TrackBuilder("EVENTS")
    tb.text(chart.music_start_tick, "[music_start]")
    for tick, name in chart.sections:
        tb.text(tick, f"[section {name}]")
    tb.text(max(0, chart.end_tick - chart.res), "[music_end]")
    tb.text(chart.end_tick, "[end]")
    return tb.build()


def _beat_track(chart: Chart) -> mido.MidiTrack:
    tb = _TrackBuilder("BEAT")
    for tick, downbeat in chart.tempo_map.beat_ticks(chart.end_tick - 1):
        tb.note(tick, chart.res // 4, 12 if downbeat else 13)
    return tb.build()


def write_mid(chart: Chart, path: str | Path, dynamics: bool = False) -> Path:
    path = Path(path)
    mf = mido.MidiFile(type=1, ticks_per_beat=chart.res)
    mf.tracks.append(_tempo_track(chart))
    for inst in ("drums", "bass", "guitar", "rhythm", "keys"):
        tr = chart.tracks.get(inst)
        if tr is None or not any(tr.notes.values()):
            continue
        if inst == "drums":
            mf.tracks.append(_drum_track(chart, tr, dynamics))
        else:
            mf.tracks.append(_five_lane_track(chart, tr))
    for vt in chart.vocals:
        if vt.notes:
            mf.tracks.append(_vocal_track(chart, vt))
    mf.tracks.append(_events_track(chart))
    mf.tracks.append(_beat_track(chart))
    mf.save(str(path))
    return path
