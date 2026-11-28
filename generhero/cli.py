"""Línea de comandos de GenerHero.

  generhero ui                         abre la app web
  generhero generate cancion.mp3 ...   genera un chart
  generhero evaluate gen/ ref/         compara un chart generado contra uno humano
  generhero corpus Songs/ -o perfil.json   calibra perfiles con charts de la comunidad
  generhero midi archivo.mid           muestra las pistas de un MIDI
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

from .model import DIFFICULTIES, INSTRUMENTS
from .song_names import AudioName, parse_audio_name


def _csv(s: str) -> list[str]:
    return [x.strip().lower() for x in s.split(",") if x.strip()]


def cmd_generate(a) -> int:
    from .config import Options
    from .model import SongMeta
    from .pipeline import NoPlayableChartError, generate
    audio = Path(a.audio) if a.audio else None
    inferred = parse_audio_name(audio.stem) if audio else AudioName("Song")
    meta = SongMeta(name=a.title or inferred.title, artist=a.artist or inferred.artist or "Unknown",
                    album=a.album or inferred.album, year=a.year or "", genre=a.genre, charter=a.charter)
    opts = Options(instruments=_csv(a.instruments), difficulties=_csv(a.difficulties),
                   formats=_csv(a.format), use_stems=not a.no_stems, export_stems=a.export_stems,
                   use_whisper=not a.no_whisper, fetch_lyrics=not a.no_lyrics_search,
                   language=a.language, open_notes=a.open_notes,
                   taps=a.taps, double_kick=not a.no_double_kick, drum_dynamics=a.dynamics,
                   lead_in=not a.no_lead_in, profile_path=a.profile, bpm_hint=a.bpm,
                   device=a.device,
                   lyrics_text=Path(a.lyrics).read_text(encoding="utf-8") if a.lyrics else None)

    def progress(p, m):
        print(f"[{p:5.1f}%] {m}", flush=True)

    try:
        res = generate(audio, a.out, meta, opts, midi_path=a.midi, progress=progress)
    except NoPlayableChartError as e:
        print(e, file=sys.stderr)
        return 1
    s = res.report["issues_summary"]
    print(f"\nListo: {res.folder}\nZip:   {res.zip_path}")
    print(f"Validación: {s['error']} errores, {s['warning']} avisos")
    for w in res.report.get("warnings", []):
        print("AVISO:", w)
    return 0


def cmd_evaluate(a) -> int:
    from .evaluate import best_offset, evaluate
    from .formats.readers import read_any
    pred, ref = read_any(a.generated), read_any(a.reference)
    off = a.offset
    rep = Path(a.generated) / "generhero_report.json" if Path(a.generated).is_dir() else None
    if off is None and rep and rep.exists():
        off = -json.loads(rep.read_text(encoding="utf-8")).get("lead_in_padding_sec", 0.0)
    off = off or 0.0
    off += best_offset(pred, ref, search=0.15) if a.search_offset else 0.0
    print(json.dumps({"offset": round(off, 3), "results": evaluate(pred, ref, a.tol, off)},
                     indent=2, ensure_ascii=False))
    return 0


def cmd_corpus(a) -> int:
    from .corpus import corpus_stats, write_profile

    def prog(i, n, p):
        if i % 25 == 0:
            print(f"{i}/{n} {p.parent.name}", file=sys.stderr, flush=True)

    summ = corpus_stats(a.folder, a.limit, prog)
    print(json.dumps(summ, indent=2))
    if a.output:
        write_profile(summ, a.output)
        print(f"Perfil sugerido escrito en {a.output} (usalo con --profile)", file=sys.stderr)
    return 0


def cmd_midi(a) -> int:
    from .symbolic.midi_input import auto_assign, inspect_midi
    infos = inspect_midi(a.file)
    for t in infos:
        print(f"[{t.index}] {t.name!r:30} notas={t.n_notes:5d} programa={t.program} "
              f"{'BATERÍA ' if t.is_drum else ''}-> {t.guess}")
    print("Asignación automática:", auto_assign(infos))
    return 0


def cmd_ui(a) -> int:
    from .web.server import main as serve
    serve(a.host, a.port, not a.no_browser)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="generhero", description="Generador de charts para Clone Hero / YARG / Rock Band")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd")

    u = sub.add_parser("ui", help="Abrir la app web")
    u.add_argument("--host", default="127.0.0.1")
    u.add_argument("--port", type=int, default=8765)
    u.add_argument("--no-browser", action="store_true")
    u.set_defaults(fn=cmd_ui)

    g = sub.add_parser("generate", help="Generar un chart")
    g.add_argument("audio", nargs="?", help="Audio de la canción")
    g.add_argument("--midi", help="MIDI de referencia (opcional)")
    g.add_argument("-o", "--out", default="output")
    g.add_argument("-i", "--instruments", default="guitar,bass,drums,vocals",
                   help=f"Lista separada por comas de: {','.join(INSTRUMENTS)}")
    g.add_argument("-d", "--difficulties", default=",".join(DIFFICULTIES))
    g.add_argument("-f", "--format", default="mid", help="mid,chart")
    g.add_argument("--title")
    g.add_argument("--artist")
    g.add_argument("--album")
    g.add_argument("--year")
    g.add_argument("--genre", default="rock")
    g.add_argument("--charter", default="GenerHero")
    g.add_argument("--lyrics", help="Archivo de texto con la letra")
    g.add_argument("--language")
    g.add_argument("--bpm", type=float, help="BPM aproximado (corrige doble/mitad de tempo)")
    g.add_argument("--profile", help="Perfil JSON de reducciones")
    g.add_argument("--device", help="cuda / cpu")
    g.add_argument("--no-stems", action="store_true")
    g.add_argument("--export-stems", action="store_true")
    g.add_argument("--no-whisper", action="store_true")
    g.add_argument("--no-lyrics-search", action="store_true",
                   help="No buscar la letra original en internet (LRCLIB)")
    g.add_argument("--open-notes", action="store_true")
    g.add_argument("--taps", action="store_true")
    g.add_argument("--no-double-kick", action="store_true")
    g.add_argument("--dynamics", action="store_true")
    g.add_argument("--no-lead-in", action="store_true")
    g.set_defaults(fn=cmd_generate)

    e = sub.add_parser("evaluate", help="Comparar contra un chart de referencia")
    e.add_argument("generated")
    e.add_argument("reference")
    e.add_argument("--tol", type=float, default=0.05)
    e.add_argument("--offset", type=float)
    e.add_argument("--search-offset", action="store_true")
    e.set_defaults(fn=cmd_evaluate)

    c = sub.add_parser("corpus", help="Estadísticas de una carpeta de charts y perfil sugerido")
    c.add_argument("folder")
    c.add_argument("-o", "--output")
    c.add_argument("--limit", type=int)
    c.set_defaults(fn=cmd_corpus)

    m = sub.add_parser("midi", help="Ver las pistas de un MIDI")
    m.add_argument("file")
    m.set_defaults(fn=cmd_midi)

    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO if a.verbose else logging.WARNING)
    if not getattr(a, "fn", None):
        a = p.parse_args(["ui"] + (argv or []))
    # Los modelos públicos se descargan de forma anónima, incluso con una sesión guardada.
    os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
