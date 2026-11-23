"""Modelo de datos del chart.

Todo el chart vive en ticks a una resolución fija (RES = 480 ticks por negra), con un
TempoMap que convierte ticks <-> segundos de audio.
"""
from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from typing import Iterable

RES = 480  # ticks por negra

DIFFICULTIES = ["expert", "hard", "medium", "easy"]
FIVE_LANE = ["guitar", "bass", "rhythm", "keys"]
INSTRUMENTS = FIVE_LANE + ["drums", "vocals"]

OPEN = 7  # carril "open" (barra), igual que en .chart

# Pads de batería
KICK, RED, YELLOW, BLUE, GREEN = 0, 1, 2, 3, 4


# --------------------------------------------------------------------------------------
# Tempo map
# --------------------------------------------------------------------------------------
@dataclass
class TempoEvent:
    tick: int
    us_per_qn: int  # microsegundos por negra

    @property
    def bpm(self) -> float:
        return 60_000_000 / self.us_per_qn


@dataclass
class TimeSig:
    tick: int
    num: int = 4
    den: int = 4


class TempoMap:
    """Tempo map por tramos con conversión tick <-> segundos."""

    def __init__(self, tempos: list[TempoEvent] | None = None,
                 timesigs: list[TimeSig] | None = None, res: int = RES):
        self.res = res
        self.tempos: list[TempoEvent] = sorted(tempos or [TempoEvent(0, 500_000)],
                                               key=lambda t: t.tick)
        if self.tempos[0].tick != 0:
            self.tempos.insert(0, TempoEvent(0, self.tempos[0].us_per_qn))
        self.timesigs: list[TimeSig] = sorted(timesigs or [TimeSig(0, 4, 4)],
                                              key=lambda t: t.tick)
        if self.timesigs[0].tick != 0:
            self.timesigs.insert(0, TimeSig(0, 4, 4))
        self._rebuild()

    def _rebuild(self) -> None:
        self._ticks = [t.tick for t in self.tempos]
        self._secs = [0.0]
        for a, b in zip(self.tempos, self.tempos[1:]):
            self._secs.append(self._secs[-1] + (b.tick - a.tick) / self.res * a.us_per_qn / 1e6)

    # -- conversiones ---------------------------------------------------------------
    def tick_to_sec(self, tick: float) -> float:
        i = max(0, bisect.bisect_right(self._ticks, tick) - 1)
        t = self.tempos[i]
        return self._secs[i] + (tick - t.tick) / self.res * t.us_per_qn / 1e6

    def sec_to_tick(self, sec: float) -> float:
        i = max(0, bisect.bisect_right(self._secs, sec) - 1)
        t = self.tempos[i]
        return t.tick + (sec - self._secs[i]) * 1e6 / t.us_per_qn * self.res

    def bpm_at(self, tick: float) -> float:
        i = max(0, bisect.bisect_right(self._ticks, tick) - 1)
        return self.tempos[i].bpm

    def sec_per_beat_at(self, tick: float) -> float:
        return 60.0 / self.bpm_at(tick)

    # -- compases ---------------------------------------------------------------------
    def timesig_at(self, tick: float) -> TimeSig:
        idx = max(0, bisect.bisect_right([t.tick for t in self.timesigs], tick) - 1)
        return self.timesigs[idx]

    def measure_ticks(self, end_tick: int) -> list[int]:
        """Ticks de inicio de cada compás hasta end_tick (inclusive el último)."""
        out: list[int] = []
        sigs = self.timesigs + [TimeSig(10**12)]
        for a, b in zip(sigs, sigs[1:]):
            length = a.num * self.res * 4 // a.den
            t = a.tick
            while t < b.tick and t <= end_tick:
                out.append(t)
                t += length
            if t > end_tick:
                break
        return out

    def beat_ticks(self, end_tick: int) -> list[tuple[int, bool]]:
        """(tick, es_primer_tiempo) para cada tiempo hasta end_tick."""
        out = []
        measures = self.measure_ticks(end_tick)
        for i, m in enumerate(measures):
            sig = self.timesig_at(m)
            beat_len = self.res * 4 // sig.den
            nxt = measures[i + 1] if i + 1 < len(measures) else m + sig.num * beat_len
            t = m
            while t < nxt and t <= end_tick:
                out.append((t, t == m))
                t += beat_len
        return out


# --------------------------------------------------------------------------------------
# Eventos de transcripción (en segundos), comunes a audio y MIDI
# --------------------------------------------------------------------------------------
@dataclass
class NoteEvent:
    start: float
    end: float
    pitch: int = 0
    velocity: float = 0.8
    label: str | None = None  # para batería: kick, snare, hihat, crash, ride, tom_high...


@dataclass
class LyricWord:
    start: float
    end: float
    text: str


# --------------------------------------------------------------------------------------
# Notas de chart (en ticks)
# --------------------------------------------------------------------------------------
@dataclass
class GuitarNote:
    tick: int
    lanes: tuple[int, ...]  # 0..4 o (OPEN,)
    length: int = 0  # 0 = sin sustain
    flag: str = "natural"  # natural | hopo | strum | tap
    pitch: int = 0  # altura de referencia (raíz) para remapeos
    pitches: tuple[int, ...] = ()
    importance: float = 0.0

    @property
    def is_chord(self) -> bool:
        return len(self.lanes) > 1


@dataclass
class DrumNote:
    tick: int
    pad: int  # 0 kick, 1 rojo, 2 amarillo, 3 azul, 4 verde
    cymbal: bool = False
    double_kick: bool = False  # sólo Expert+ (nota 95)
    velocity: int = 100  # 127 acento, 1 ghost
    label: str = ""
    importance: float = 0.0


@dataclass
class VocalNote:
    tick: int
    length: int
    pitch: int | None  # None = talky (#)
    lyric: str = ""


@dataclass
class Phrase:
    tick: int
    length: int

    @property
    def end(self) -> int:
        return self.tick + self.length

    def contains(self, tick: int) -> bool:
        return self.tick <= tick < self.end


@dataclass
class InstrumentTrack:
    instrument: str
    notes: dict[str, list] = field(default_factory=dict)  # dificultad -> notas
    star_power: list[Phrase] = field(default_factory=list)
    solos: list[Phrase] = field(default_factory=list)
    fills: list[Phrase] = field(default_factory=list)  # drums (activación)
    rolls: list[tuple[Phrase, int]] = field(default_factory=list)  # (frase, lanes 1|2)
    events: list[tuple[int, str]] = field(default_factory=list)
    open_notes: bool = False


@dataclass
class VocalTrack:
    name: str = "PART VOCALS"
    notes: list[VocalNote] = field(default_factory=list)
    phrases: list[Phrase] = field(default_factory=list)
    star_power: list[Phrase] = field(default_factory=list)


@dataclass
class SongMeta:
    name: str = "Unknown"
    artist: str = "Unknown"
    album: str = ""
    genre: str = "rock"
    year: str = ""
    charter: str = "GenerHero"
    loading_phrase: str = "Chart generado automáticamente con GenerHero"
    preview_start_ms: int = 0
    song_length_ms: int = 0
    delay_ms: int = 0


@dataclass
class Chart:
    tempo_map: TempoMap
    meta: SongMeta = field(default_factory=SongMeta)
    tracks: dict[str, InstrumentTrack] = field(default_factory=dict)
    vocals: list[VocalTrack] = field(default_factory=list)  # [PART VOCALS] o [HARM1..3]
    sections: list[tuple[int, str]] = field(default_factory=list)
    end_tick: int = 0
    music_start_tick: int = 0
    pro_drums: bool = True
    difficulty_tiers: dict[str, int] = field(default_factory=dict)

    @property
    def res(self) -> int:
        return self.tempo_map.res


def iter_ticks(notes: Iterable) -> list[int]:
    return sorted({n.tick for n in notes})
