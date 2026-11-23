"""Perfiles de dificultad y opciones de generación."""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path

from .model import DIFFICULTIES

PROFILE_DIR = Path(__file__).parent / "profiles"


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_profile(path: str | Path | None = None) -> dict:
    """Carga el perfil por defecto y, si se da, mezcla encima un perfil del usuario."""
    base = json.loads((PROFILE_DIR / "default.json").read_text(encoding="utf-8"))
    if path:
        base = _deep_merge(base, json.loads(Path(path).read_text(encoding="utf-8")))
    return base


@dataclass
class Options:
    instruments: list[str] = field(default_factory=lambda: ["guitar", "bass", "drums", "vocals"])
    difficulties: list[str] = field(default_factory=lambda: list(DIFFICULTIES))
    formats: list[str] = field(default_factory=lambda: ["mid"])  # mid, chart
    use_stems: bool = True  # Demucs si está disponible
    export_stems: bool = False  # escribir guitar.ogg/bass.ogg/... ademas de song.ogg
    use_basic_pitch: bool = True
    use_whisper: bool = True
    whisper_model: str = "small"
    language: str | None = None
    lyrics_text: str | None = None
    fetch_lyrics: bool = True  # buscar la letra original en LRCLIB
    open_notes: bool = False  # notas open en bajo (sólo CH/YARG)
    taps: bool = False
    double_kick: bool = True  # generar Expert+ (2x kick)
    drum_dynamics: bool = False
    harmonies: bool = False
    lead_in: bool = True  # agregar silencio inicial si la primera nota llega muy pronto
    profile_path: str | None = None
    midi_track_map: dict[str, int] | None = None  # instrumento -> índice de pista del MIDI
    use_midi_tempo: bool = True
    device: str | None = None  # "cuda" / "cpu" / None = auto
    bpm_hint: float | None = None  # ayuda al detector de tempo (evita doble/mitad de tempo)

    def validate(self) -> None:
        from .model import INSTRUMENTS
        bad = [i for i in self.instruments if i not in INSTRUMENTS]
        if bad:
            raise ValueError(f"Instrumentos inválidos: {bad}. Válidos: {INSTRUMENTS}")
        badd = [d for d in self.difficulties if d not in DIFFICULTIES]
        if badd:
            raise ValueError(f"Dificultades inválidas: {badd}")
        if "expert" not in self.difficulties:
            # Expert se genera siempre internamente (las reducciones salen de ahí), pero sólo
            # se escribe si el usuario lo pidió.
            pass
        for f in self.formats:
            if f not in ("mid", "chart"):
                raise ValueError(f"Formato inválido: {f}")
