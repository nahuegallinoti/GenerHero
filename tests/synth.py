"""Canción sintética con verdad conocida (batería, bajo, guitarra) para tests."""
from __future__ import annotations

from pathlib import Path

import mido
import numpy as np

SR = 44100


def _env(n, decay):
    return np.exp(-np.arange(n) / (decay * SR))


def _tone(freq, dur, kind="saw", decay=0.6):
    n = int(dur * SR)
    t = np.arange(n) / SR
    if kind == "sine":
        w = np.sin(2 * np.pi * freq * t)
    else:
        w = 2 * ((freq * t) % 1.0) - 1
        w = 0.6 * w + 0.4 * np.sin(2 * np.pi * freq * t)
    return w * _env(n, decay) * np.minimum(1, np.arange(n) / (0.003 * SR))


def _kick():
    n = int(0.25 * SR)
    t = np.arange(n) / SR
    f = 50 + 90 * np.exp(-t * 30)
    return np.sin(2 * np.pi * np.cumsum(f) / SR) * _env(n, 0.09)


def _snare(rng):
    n = int(0.2 * SR)
    t = np.arange(n) / SR
    return (0.6 * rng.standard_normal(n) + 0.5 * np.sin(2 * np.pi * 190 * t)) * _env(n, 0.06)


def _hat(rng):
    n = int(0.06 * SR)
    x = rng.standard_normal(n)
    x = np.diff(x, prepend=0)  # pasa-altos
    return 0.4 * x * _env(n, 0.012)


def make_song(bpm: float = 120.0, bars: int = 16, start: float = 1.0, seed: int = 0):
    """Devuelve (audio estéreo, verdad) donde verdad = dict con tiempos por instrumento."""
    rng = np.random.default_rng(seed)
    spb = 60 / bpm
    total = start + bars * 4 * spb + 2.0
    y = np.zeros(int(total * SR))
    truth = {"kick": [], "snare": [], "hihat": [], "bass": [], "guitar": []}

    def add(sig, t, gain):
        i = int(t * SR)
        j = min(len(y), i + len(sig))
        y[i:j] += gain * sig[: j - i]

    riff = [40, 40, 43, 45, 40, 40, 47, 45]  # E E G A E E B A (corcheas)
    for bar in range(bars):
        for beat in range(4):
            t = start + (bar * 4 + beat) * spb
            if beat in (0, 2):
                add(_kick(), t, 0.9)
                truth["kick"].append(t)
            else:
                add(_snare(rng), t, 0.6)
                truth["snare"].append(t)
            for h in range(2):
                add(_hat(rng), t + h * spb / 2, 0.5)
                truth["hihat"].append(t + h * spb / 2)
        for k, p in enumerate(riff):
            t = start + bar * 4 * spb + k * spb / 2
            f = 440 * 2 ** ((p - 69) / 12)
            add(_tone(f / 2, spb / 2 * 0.95, "sine", 0.4), t, 0.5)  # bajo una octava abajo
            truth["bass"].append((t, p - 12))
            add(_tone(f, spb / 2 * 0.95, "saw", 0.5), t, 0.25)
            truth["guitar"].append((t, p))
    y /= np.max(np.abs(y)) * 1.1
    return np.stack([y, y]).astype(np.float32), truth


def write_song(path: Path, **kw) -> dict:
    import soundfile as sf
    y, truth = make_song(**kw)
    sf.write(str(path), y.T, SR)
    return truth


def write_midi(path: Path, bpm: float = 120.0, bars: int = 16, start_beats: int = 0) -> None:
    """MIDI multipista equivalente (batería canal 10, bajo, guitarra)."""
    tpq = 480
    mf = mido.MidiFile(type=1, ticks_per_beat=tpq)
    meta = mido.MidiTrack()
    meta.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(bpm)))
    meta.append(mido.MetaMessage("time_signature", numerator=4, denominator=4))
    mf.tracks.append(meta)

    def track(name, program, channel, notes):
        tr = mido.MidiTrack()
        tr.append(mido.MetaMessage("track_name", name=name))
        if program is not None:
            tr.append(mido.Message("program_change", program=program, channel=channel))
        evs = []
        for tick, length, pitch in notes:
            evs.append((tick, 1, mido.Message("note_on", note=pitch, velocity=100, channel=channel)))
            evs.append((tick + length, 0, mido.Message("note_off", note=pitch, velocity=0, channel=channel)))
        evs.sort(key=lambda e: (e[0], e[1]))
        last = 0
        for t, _, m in evs:
            tr.append(m.copy(time=t - last))
            last = t
        mf.tracks.append(tr)

    riff = [40, 40, 43, 45, 40, 40, 47, 45]
    drums, bass, gtr = [], [], []
    for bar in range(bars):
        b0 = (start_beats + bar * 4) * tpq
        for beat in range(4):
            t = b0 + beat * tpq
            drums.append((t, 60, 36 if beat in (0, 2) else 38))
            drums.append((t, 60, 42))
            drums.append((t + tpq // 2, 60, 42))
        for k, p in enumerate(riff):
            t = b0 + k * tpq // 2
            bass.append((t, tpq // 2 - 20, p - 12))
            gtr.append((t, tpq // 2 - 20, p))
    track("Drums", None, 9, drums)
    track("Bass", 33, 1, bass)
    track("Distortion Guitar", 30, 2, gtr)
    mf.save(str(path))
