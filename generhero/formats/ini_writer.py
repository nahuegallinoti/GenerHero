"""Escritor de song.ini."""
from __future__ import annotations

from pathlib import Path

from ..model import Chart

_DIFF_KEYS = {
    "guitar": "diff_guitar",
    "bass": "diff_bass",
    "rhythm": "diff_rhythm",
    "keys": "diff_keys",
    "drums": "diff_drums",
    "vocals": "diff_vocals",
}


def write_ini(chart: Chart, path: str | Path) -> Path:
    m = chart.meta
    tiers = chart.difficulty_tiers
    lines = [
        "[song]",
        f"name = {m.name}",
        f"artist = {m.artist}",
        f"album = {m.album}",
        f"genre = {m.genre}",
        f"year = {m.year}",
        f"charter = {m.charter}",
        f"song_length = {m.song_length_ms}",
        f"preview_start_time = {m.preview_start_ms}",
        f"loading_phrase = {m.loading_phrase}",
        f"delay = {m.delay_ms}",
        "icon = ",
    ]
    for inst, key in _DIFF_KEYS.items():
        lines.append(f"{key} = {tiers.get(inst, -1)}")
    if "drums" in tiers:
        lines.append(f"diff_drums_real = {tiers['drums'] if chart.pro_drums else -1}")
        lines.append(f"pro_drums = {'True' if chart.pro_drums else 'False'}")
    harm = [v for v in chart.vocals if v.name.startswith("HARM")]
    lines.append(f"diff_vocals_harm = {tiers.get('vocals', -1) if harm else -1}")
    present = [v for k, v in tiers.items() if v >= 0]
    lines.append(f"diff_band = {round(sum(present) / len(present)) if present else -1}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return Path(path)
