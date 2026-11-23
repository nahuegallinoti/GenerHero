"""Constantes y reglas compartidas entre formatos."""
from __future__ import annotations

from ..model import OPEN, GuitarNote

MID_TRACK_NAMES = {
    "guitar": "PART GUITAR",
    "bass": "PART BASS",
    "rhythm": "PART RHYTHM",
    "keys": "PART KEYS",
    "drums": "PART DRUMS",
}
MID_NAME_TO_INST = {v: k for k, v in MID_TRACK_NAMES.items()}
MID_NAME_TO_INST.update({"PART DRUM": "drums", "T1 GEMS": "guitar"})

CHART_INST_NAMES = {
    "guitar": "Single",
    "bass": "DoubleBass",
    "rhythm": "DoubleRhythm",
    "keys": "Keyboard",
    "drums": "Drums",
}
CHART_NAME_TO_INST = {v: k for k, v in CHART_INST_NAMES.items()}
CHART_NAME_TO_INST["SingleBass"] = "bass"

CHART_DIFF = {"expert": "Expert", "hard": "Hard", "medium": "Medium", "easy": "Easy"}
CHART_DIFF_REV = {v: k for k, v in CHART_DIFF.items()}

MID_DIFF_BASE = {"easy": 60, "medium": 72, "hard": 84, "expert": 96}
DIFF_INDEX = {"easy": 0, "medium": 1, "hard": 2, "expert": 3}

# Largo de una nota "sin sustain" en .mid: 1/32 (debajo del corte de sustain de 1/12 step)
def nosus_len(res: int) -> int:
    return res // 8


def mid_hopo_threshold(res: int) -> int:
    return res // 3 + 1


def chart_hopo_threshold(res: int) -> int:
    return int(65 / 192 * res)


def natural_hopo_flags(notes: list[GuitarNote], threshold: int) -> list[bool]:
    """Para cada nota, si el juego la consideraría HOPO de forma natural."""
    out: list[bool] = []
    prev: GuitarNote | None = None
    for n in notes:
        is_hopo = False
        if prev is not None and len(n.lanes) == 1:
            gap = n.tick - prev.tick
            if 0 < gap <= threshold and n.lanes[0] not in prev.lanes:
                is_hopo = True
        out.append(is_hopo)
        prev = n
    return out


def effective_hopo(notes: list[GuitarNote], threshold: int) -> list[bool]:
    """Estado final (HOPO o no) teniendo en cuenta los flags forzados."""
    nat = natural_hopo_flags(notes, threshold)
    out = []
    for n, h in zip(notes, nat):
        if n.flag == "hopo":
            out.append(True)
        elif n.flag == "strum":
            out.append(False)
        elif n.flag == "tap":
            out.append(True)
        else:
            out.append(h)
    return out
