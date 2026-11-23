"""Lectura de un MIDI de referencia (transcripción, export de Guitar Pro / MuseScore...).

- Clasifica las pistas por programa GM, canal 10 (batería) y nombre.
- Convierte las notas a NoteEvent en segundos usando el tempo map del propio MIDI.
- Alinea el MIDI con el audio por correlación cruzada de envolventes de onsets.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import mido
import numpy as np

from ..model import NoteEvent, TempoEvent, TempoMap, TimeSig

# Mapa General MIDI de percusión -> etiqueta de batería
GM_DRUMS = {
    35: "kick", 36: "kick",
    37: "sidestick", 38: "snare", 40: "snare", 39: "snare",
    42: "hihat", 44: "hihat", 46: "hihat_open",
    49: "crash", 57: "crash2", 52: "china", 55: "splash",
    51: "ride", 59: "ride", 53: "ride_bell",
    41: "tom_floor", 43: "tom_floor",
    45: "tom_mid", 47: "tom_mid",
    48: "tom_high", 50: "tom_high",
}

NAME_HINTS = [
    ("vocals", r"vocal|voice|voz|vox|singer|lyric|melod|canto|lead vox"),
    ("drums", r"drum|bater[ií]a|perc|kit"),
    ("bass", r"bass|bajo"),
    ("keys", r"key|piano|synth|organ|teclad|rhodes"),
    ("rhythm", r"rhythm|ritm"),
    ("guitar", r"guit|gtr|lead|solo|dist"),
]


@dataclass
class MidiTrackInfo:
    index: int
    name: str
    program: int | None
    channel: int | None
    n_notes: int
    is_drum: bool
    mean_pitch: float
    guess: str | None


def _program_family(program: int | None) -> str | None:
    if program is None:
        return None
    if 0 <= program <= 7 or 16 <= program <= 23 or 80 <= program <= 95:
        return "keys"
    if 24 <= program <= 31:
        return "guitar"
    if 32 <= program <= 39:
        return "bass"
    if 52 <= program <= 54 or 64 <= program <= 79:
        return "vocals"  # coros / vientos líderes suelen llevar la melodía
    return None


def _tempo_map(mf: mido.MidiFile) -> TempoMap:
    tempos, sigs = [], []
    for tr in mf.tracks:
        t = 0
        for msg in tr:
            t += msg.time
            if msg.type == "set_tempo":
                tempos.append(TempoEvent(t, msg.tempo))
            elif msg.type == "time_signature":
                sigs.append(TimeSig(t, msg.numerator, msg.denominator))
    tempos = list({x.tick: x for x in tempos}.values())
    sigs = list({x.tick: x for x in sigs}.values())
    return TempoMap(tempos or None, sigs or None, res=mf.ticks_per_beat)


def _track_notes(tr: mido.MidiTrack) -> tuple[list[tuple[int, int, int, int, int]], int | None]:
    """(start_tick, end_tick, pitch, velocity, channel), programa."""
    t = 0
    open_: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
    out = []
    program = None
    for msg in tr:
        t += msg.time
        if msg.type == "program_change" and program is None:
            program = msg.program
        elif msg.type == "note_on" and msg.velocity > 0:
            open_[(msg.channel, msg.note)].append((t, msg.velocity))
        elif msg.type in ("note_off", "note_on"):
            key = (msg.channel, msg.note)
            if open_[key]:
                st, vel = open_[key].pop(0)
                out.append((st, t, msg.note, vel, msg.channel))
    return sorted(out), program


def _split_by_channel(mf: mido.MidiFile):
    """Los MIDI tipo 0 tienen todo en una pista: separamos por canal."""
    tracks = []
    for i, tr in enumerate(mf.tracks):
        notes, program = _track_notes(tr)
        if not notes:
            continue
        chans = sorted({n[4] for n in notes})
        if len(chans) > 1 and mf.type == 0:
            for ch in chans:
                tracks.append((i, f"{tr.name or 'Track'} ch{ch + 1}", [n for n in notes if n[4] == ch],
                               program if ch != 9 else None))
        else:
            tracks.append((i, tr.name or f"Track {i}", notes, program))
    return tracks


def inspect_midi(path: str | Path) -> list[MidiTrackInfo]:
    mf = mido.MidiFile(str(path))
    infos = []
    for k, (i, name, notes, program) in enumerate(_split_by_channel(mf)):
        is_drum = all(n[4] == 9 for n in notes)
        guess = "drums" if is_drum else None
        if guess is None:
            for inst, rx in NAME_HINTS:
                if re.search(rx, name, re.I):
                    guess = inst
                    break
        if guess is None:
            guess = _program_family(program)
        infos.append(MidiTrackInfo(k, name, program, notes[0][4], len(notes), is_drum,
                                   float(np.mean([n[2] for n in notes])), guess))
    return infos


def auto_assign(infos: list[MidiTrackInfo]) -> dict[str, int]:
    """Elige la mejor pista para cada instrumento (la de más notas)."""
    out: dict[str, int] = {}
    by = defaultdict(list)
    for t in infos:
        if t.guess:
            by[t.guess].append(t)
    for inst, lst in by.items():
        lst.sort(key=lambda t: -t.n_notes)
        if inst == "guitar" and len(lst) >= 2 and "rhythm" not in by:
            # dos guitarras: la más aguda = lead, la otra = rhythm
            a, b = sorted(lst[:2], key=lambda t: -t.mean_pitch)
            out["guitar"], out["rhythm"] = a.index, b.index
        else:
            out[inst] = lst[0].index
    return out


def load_midi_events(path: str | Path, assign: dict[str, int]
                     ) -> tuple[dict[str, list[NoteEvent]], TempoMap]:
    mf = mido.MidiFile(str(path))
    tm = _tempo_map(mf)
    tracks = _split_by_channel(mf)
    out: dict[str, list[NoteEvent]] = {}
    for inst, k in assign.items():
        if k is None or k >= len(tracks):
            continue
        _, _, notes, _ = tracks[k]
        evs = []
        for st, en, pitch, vel, ch in notes:
            s, e = tm.tick_to_sec(st), tm.tick_to_sec(en)
            if inst == "drums":
                label = GM_DRUMS.get(pitch)
                if label is None:
                    continue
                evs.append(NoteEvent(s, s + 0.05, pitch, vel / 127, label))
            else:
                evs.append(NoteEvent(s, e, pitch, vel / 127))
        out[inst] = evs
    return out, tm


def align_offset(midi_events: dict[str, list[NoteEvent]], audio_env: np.ndarray,
                 env_rate: float, max_shift: float = 20.0) -> tuple[float, float]:
    """Offset (s) a sumar a los tiempos del MIDI para alinear con el audio, y confianza."""
    n = len(audio_env)
    sym = np.zeros(n)
    for evs in midi_events.values():
        for e in evs:
            i = int(e.start * env_rate)
            if 0 <= i < n:
                sym[i] += e.velocity
    from scipy.ndimage import gaussian_filter1d
    from scipy.signal import correlate, correlation_lags
    sym = gaussian_filter1d(sym, 2)
    env = gaussian_filter1d(audio_env.astype(float), 2)
    a = (env - env.mean()) / (env.std() + 1e-9)
    s = (sym - sym.mean()) / (sym.std() + 1e-9)
    max_lag = int(max_shift * env_rate)
    corr = correlate(a, s, mode="full", method="fft")
    lags = correlation_lags(len(a), len(s), mode="full")
    sel = np.abs(lags) <= max_lag
    corr, lags = corr[sel], lags[sel]
    best = int(np.argmax(corr))
    conf = float(corr[best] / (np.sort(corr)[-len(corr) // 20] + 1e-9)) if len(corr) > 20 else 1.0
    return lags[best] / env_rate, conf
