"""Orquestación completa: audio (+ MIDI opcional) -> carpeta de canción lista para jugar."""
from __future__ import annotations

import json
import logging
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from .analysis.audio import load_audio, pad_start, peak, to_mono, write_ogg
from .analysis.tempo import beats_from_tempo_map, detect_beats, tempo_map_from_beats
from .charting.drums import chart_drums, reduce_drums
from .charting.five_lane import chart_five_lane, reduce_five_lane
from .charting.metric import Metric
from .charting.structure import compute_tiers, drum_fills, solo_phrases, star_power_phrases
from .charting.vocals import chart_vocals, chart_vocals_aligned
from .config import Options, load_profile
from .formats.chart_writer import write_chart
from .formats.ini_writer import write_ini
from .formats.mid_writer import write_mid
from .model import (DIFFICULTIES, Chart, InstrumentTrack, LyricWord, NoteEvent, Phrase,
                    SongMeta, VocalTrack)
from .validate import summarize, validate

log = logging.getLogger(__name__)

Progress = Callable[[float, str], None]

STEM_FOR = {"guitar": "guitar", "rhythm": "guitar", "bass": "bass", "keys": "piano",
            "drums": "drums", "vocals": "vocals"}


@dataclass
class Result:
    folder: Path
    zip_path: Path
    chart: Chart
    issues: list
    report: dict
    preview: dict = field(default_factory=dict)


class NoPlayableChartError(ValueError):
    """La selección no produjo ninguna pista jugable."""


def safe_name(s: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", s).strip().rstrip(".")
    return s or "song"


def _noop(p: float, m: str) -> None:
    log.info("[%3d%%] %s", int(p), m)


def estimated_audio_parts(chart: Chart, midi_events: dict) -> list[str]:
    """Partes presentes en el chart cuya fuente no es una pista MIDI."""
    generated = set(chart.tracks)
    if chart.vocals:
        generated.add("vocals")
    return sorted(generated - set(midi_events))


# Umbral heurístico sin calibrar: puede omitir partes reales y no demuestra precisión.
MIN_PART_EVENTS = 8


def duplicate_source_reason(inst: str, audio_insts: list[str], classic_stems: bool
                            ) -> str | None:
    """Motivo para NO transcribir `inst` desde audio: saldría de la misma señal que otra
    parte pedida, así que sería una copia de ese chart y no una parte identificada."""
    if inst == "rhythm" and "guitar" in audio_insts:
        return ("Rhythm se omite: sin MIDI sale del mismo stem que Guitarra y sería una copia "
                "de ese chart. Para generarlo cargá un MIDI con la pista de rhythm.")
    if inst == "keys" and classic_stems and ("guitar" in audio_insts or "rhythm" in audio_insts):
        return ("Teclado se omite: sin Demucs, teclado y guitarra salen de la misma banda de "
                "frecuencias y el chart sería una copia del de guitarra.")
    return None


def stem_export_gain(parts: list[np.ndarray]) -> float:
    """Ganancia común para exportar stems: ni cada stem ni su SUMA (lo que reproduce el
    juego) deben pasar de 1.0. Sólo se reduce, nunca se amplifica."""
    if not parts:
        return 1.0
    acc = parts[0].astype(np.float32, copy=True)
    for p in parts[1:]:
        n = min(acc.shape[-1], p.shape[-1])
        acc = acc[..., :n] + p[..., :n]
    pk = max([peak(acc)] + [peak(p) for p in parts])
    return 1.0 / pk if pk > 1.0 else 1.0


def residual_rest(y: np.ndarray, parts: list[np.ndarray]) -> np.ndarray:
    """Resto = mezcla − stems exportados. Así resto + stems == mezcla (antes del códec),
    aunque los stems del separador no sumen exactamente la mezcla."""
    n = min([y.shape[-1]] + [p.shape[-1] for p in parts])
    rest = y[..., :n].astype(np.float32, copy=True)
    for p in parts:
        rest -= p[..., :n]
    return rest


def common_gain(signals: list[np.ndarray]) -> float:
    """Una sola ganancia para TODAS las señales que se escriben a disco (mezcla, resto,
    stems, backings): 1/pico máximo si alguna pasa de 1.0, si no 1.0. Con la misma
    ganancia, write_ogg(gain=...) no recorta nada y las relaciones lineales entre señales
    (resto + stems = mezcla, backing + stem = mezcla) se conservan antes del códec."""
    pk = max([peak(s) for s in signals] + [0.0])
    return 1.0 / pk if pk > 1.0 else 1.0


DEMO_STEMS = {"guitar": "guitar", "bass": "bass", "drums": "drums", "vocals": "vocals",
              "keys": "piano"}  # archivo exportado -> stem del separador


def write_stem_exports(folder: Path, y: np.ndarray, stems: dict[str, np.ndarray], sr: int,
                       mix_out: str | Path | None = None) -> tuple[dict, dict]:
    """Escribe song.ogg (resto) + stems en `folder` y, si `mix_out`, la mezcla original y un
    backing por instrumento (`backing_<inst>.ogg` = mezcla − stem) junto a `mix_out`.
    Todo sale de la MISMA fuente float32 (`y` y los stems del separador, recortados al mismo
    largo) y con la MISMA ganancia (`common_gain`), codificado una sola vez. Devuelve
    (streams para notes.chart, métricas para el informe)."""
    parts = {inst: stems[src] for inst, src in DEMO_STEMS.items()}
    rest = residual_rest(y, list(parts.values()))
    n = rest.shape[-1]
    yv = y[..., :n].astype(np.float32, copy=False)
    parts = {k: v[..., :n] for k, v in parts.items()}
    backings = {k: yv - v for k, v in parts.items()} if mix_out is not None else {}
    gain = common_gain([yv, rest, *parts.values(), *backings.values()])
    info = {"stem_export_gain": round(gain, 4)}
    if "other" in stems:
        other = stems["other"][..., :n]
        err = float(np.sqrt(np.mean((rest[..., :other.shape[-1]] - other) ** 2)))
        info["stem_unassigned_db"] = round(20 * np.log10(max(err, 1e-9) / max(_rms(yv), 1e-9)), 1)
    for inst, sig in parts.items():
        write_ogg(folder / f"{inst}.ogg", sig, sr, gain=gain)
    write_ogg(folder / "song.ogg", rest, sr, gain=gain)
    if mix_out is not None:
        out = Path(mix_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        write_ogg(out, yv, sr, gain=gain)  # mezcla original (+ lead-in) para la demo
        for inst, sig in backings.items():
            write_ogg(out.parent / f"backing_{inst}.ogg", sig, sr, gain=gain)
    streams = {"MusicStream": "song.ogg", "GuitarStream": "guitar.ogg",
               "BassStream": "bass.ogg", "DrumStream": "drums.ogg",
               "VocalStream": "vocals.ogg", "KeysStream": "keys.ogg"}
    return streams, info


def generate(audio_path: str | Path | None, out_dir: str | Path, meta: SongMeta,
             opts: Options, midi_path: str | Path | None = None,
             progress: Progress | None = None, mix_out: str | Path | None = None) -> Result:
    """`mix_out`: si se exportan stems, escribe ahí también la mezcla ORIGINAL decodificada
    (con el mismo lead-in), para que la demo no dependa de reconstruirla sumando stems."""
    progress = progress or _noop
    opts.validate()
    profile = load_profile(opts.profile_path)
    report: dict = {"methods": {}, "warnings": [], "started": time.strftime("%Y-%m-%d %H:%M:%S")}
    instruments = list(dict.fromkeys(opts.instruments))

    # ---------------------------------------------------------------- audio
    if audio_path is None and midi_path is None:
        raise ValueError("Hace falta un audio o un MIDI")
    if audio_path is not None:
        progress(2, "Cargando audio")
        y, sr = load_audio(audio_path)
    else:
        y, sr = None, 44100
    mono = to_mono(y) if y is not None else None

    # ---------------------------------------------------------------- MIDI
    midi_events: dict[str, list[NoteEvent]] = {}
    midi_tm = None
    if midi_path is not None:
        from .symbolic.midi_input import auto_assign, inspect_midi, load_midi_events
        progress(5, "Leyendo MIDI de referencia")
        infos = inspect_midi(midi_path)
        assign = opts.midi_track_map or auto_assign(infos)
        assign = {k: v for k, v in assign.items() if k in instruments}
        midi_events, midi_tm = load_midi_events(midi_path, assign)
        report["midi_tracks"] = {k: infos[v].name for k, v in assign.items() if v < len(infos)}
        for inst in midi_events:
            report["methods"][inst] = "MIDI de referencia"

    # ---------------------------------------------------------------- stems
    need_audio_insts = [i for i in instruments if i not in midi_events]
    stems: dict[str, np.ndarray] = {}
    classic_stems = False
    if y is not None and (need_audio_insts or opts.export_stems or midi_tm is None):
        from .analysis.stems import separate
        progress(8, "Separando instrumentos (Demucs)" if opts.use_stems
                 else "Analizando la mezcla (HPSS)")
        stems, method = separate(y, sr, use_demucs=opts.use_stems, device=opts.device)
        report["methods"]["stems"] = method
        classic_stems = "hpss" in method
        if classic_stems:
            report["warnings"].append(
                "Análisis clásico (HPSS y filtros): las pistas estimadas desde la mezcla "
                "pueden incluir notas de otros instrumentos."
            )

    # ---------------------------------------------------------------- tempo
    progress(35, "Detectando tempo y compases")
    offset = 0.0
    if midi_tm is not None and opts.use_midi_tempo:
        if mono is not None:
            from .analysis.tempo import SR_A, precise_onsets
            from .symbolic.midi_input import align_offset
            src = to_mono(stems["drums"]) if "drums" in stems and "drums" in midi_events else mono
            times, env = precise_onsets(src, sr)
            offset, conf = align_offset(midi_events, env, SR_A / 64)
            offset += float(times[0])
            report["midi_offset_sec"] = round(offset, 3)
            report["midi_alignment_confidence"] = round(conf, 2)
            if conf < 1.3:
                report["warnings"].append("El MIDI podría no estar bien alineado con el audio "
                                          f"(offset {offset:+.2f}s, confianza baja). Revisá la sincronía.")
        last = max((e.end for evs in midi_events.values() for e in evs), default=10.0)
        beats = beats_from_tempo_map(midi_tm, last + 8.0) + offset
        sig0 = midi_tm.timesigs[0]
        bpb = max(1, int(round(sig0.num * 4 / sig0.den)))
        phase = 0
        for evs in midi_events.values():
            for e in evs:
                e.start += offset
                e.end += offset
        report["methods"]["tempo"] = "tempo map del MIDI"
    else:
        drum_mono = to_mono(stems["drums"]) if "drums" in stems else None
        beats, bpb, phase, bpm = detect_beats(mono, sr, drum_mono, opts.bpm_hint)
        model, score = getattr(detect_beats, "last_model", ("?", 0))
        report["methods"]["tempo"] = f"beat tracking ≈{bpm:.1f} BPM, {bpb}/4, tempo {model}"
        report["tempo_grid_alignment"] = score

    # ---------------------------------------------------------------- transcripción
    events: dict[str, list[NoteEvent]] = dict(midi_events)
    words: list[LyricWord] = []
    n_inst = max(1, len(need_audio_insts))
    mix_rms = _rms(mono) if mono is not None else 0.0
    for k, inst in enumerate(need_audio_insts):
        if y is None:
            break
        progress(40 + 30 * k / n_inst, f"Transcribiendo {inst}")
        stem = stems.get(STEM_FOR[inst])
        if stem is None:
            continue
        sm = to_mono(stem)
        if _rms(sm) < max(1e-3, 0.04 * mix_rms):
            report["warnings"].append(f"{inst} se omite: el stem está casi en silencio; "
                                      "esto no demuestra que la parte esté ausente.")
            continue
        why = duplicate_source_reason(inst, need_audio_insts, classic_stems)
        if why:
            report["warnings"].append(why)
            continue
        from .analysis.tempo import refine_event_times
        if inst == "drums":
            from .analysis.drums import transcribe_drums
            # transcribe_drums ya ajusta los ataques cuando hay grilla (>= 16 beats); un
            # segundo ajuste podía saltar al golpe vecino (flams, hi-hat en semicorcheas)
            evs = transcribe_drums(sm, sr, beats=beats)
            events[inst] = evs if len(beats) >= 16 else refine_event_times(evs, sm, sr)
            report["methods"][inst] = "ADT por bandas (calibrado con la grilla)"
        else:
            from .analysis.transcribe import transcribe_pitched
            evs, how = transcribe_pitched(sm, sr, inst, opts.use_basic_pitch and not classic_stems)
            events[inst] = refine_event_times(evs, sm, sr) if inst != "vocals" else evs
            report["methods"][inst] = how + (" · stem de guitarra" if inst == "rhythm" else "")
        if len(events[inst]) < MIN_PART_EVENTS:
            report["warnings"].append(
                f"No se generó {inst}: sólo {len(events[inst])} eventos superaron los filtros "
                "heurísticos; podrían ser filtraciones o una parte real poco frecuente.")
            report["methods"][inst] += " · omitido (evidencia insuficiente)"
            del events[inst]
    # ---------------------------------------------------------------- letra
    lyric_lines = None
    lyrics_src = ""
    aligned: list[LyricWord] = []
    aligned_lines: list[int] = []
    if "vocals" in instruments and y is not None and events.get("vocals"):
        from .analysis.lyrics_online import fetch_lyrics, parse_lrc
        if (opts.lyrics_text or "").strip():
            lyric_lines = parse_lrc(opts.lyrics_text)
            lyrics_src = "letra pegada" + (" (sincronizada)" if any(
                l.start is not None for l in lyric_lines) else "")
        elif opts.fetch_lyrics:
            progress(68, "Buscando la letra original (LRCLIB)")
            found = fetch_lyrics(meta.artist, meta.name, y.shape[-1] / sr)
            if found:
                lyric_lines = found.lines
                lyrics_src = found.source + (" sincronizada" if found.synced else "")
            else:
                report["warnings"].append(
                    f"No se encontró la letra de «{meta.artist} - {meta.name}» en LRCLIB: "
                    "se usa la que reconozca Whisper (podés pegar la letra en las opciones).")
    if "vocals" in instruments and y is not None and opts.use_whisper and "vocals" in stems \
            and events.get("vocals"):
        from .analysis.lyrics import transcribe_lyrics, whisper_available
        if whisper_available():
            progress(70, "Sincronizando la letra (Whisper)" if lyric_lines
                     else "Transcribiendo la letra (Whisper)")
            prompt = " ".join(l.text for l in lyric_lines if l.text) if lyric_lines else None
            try:
                words = transcribe_lyrics(to_mono(stems["vocals"]), sr, opts.whisper_model,
                                          opts.language, opts.device, prompt=prompt)
                report["methods"]["lyrics"] = f"whisper {opts.whisper_model}"
            except Exception as e:
                report["warnings"].append(f"No se pudo transcribir la letra: {e}")
    if lyric_lines:
        from .analysis.lyrics_online import align_lyrics
        aligned, aligned_lines, info = align_lyrics(lyric_lines, words, events.get("vocals"),
                                                    y.shape[-1] / sr)
        report["lyrics_alignment"] = info
        how = (f"{info['matched']}/{info['words']} palabras ubicadas con Whisper" if words
               else "tiempos por línea + voz detectada")
        report["methods"]["lyrics"] = f"{lyrics_src} · {how}"

    # ---------------------------------------------------------------- lead-in
    first = min((e.start for evs in events.values() for e in evs), default=3.0)
    pad = 0.0
    if opts.lead_in and first < profile["lead_in_sec"]:
        pad = profile["lead_in_sec"] - first
    if pad > 0:
        pad = round(pad, 3)
        for evs in events.values():
            for e in evs:
                e.start += pad
                e.end += pad
        for w in [*words, *aligned]:
            w.start += pad
            w.end += pad
        beats = np.asarray(beats) + pad
        if y is not None:
            y = pad_start(y, sr, pad)
            mono = to_mono(y)
            stems = {k: pad_start(v, sr, pad) for k, v in stems.items()}
        report["lead_in_padding_sec"] = pad
    beats = np.asarray(beats)
    dropped = int(np.sum(beats < 0.0))
    beats = beats[beats >= 0.0]
    phase = (phase - dropped) % bpb

    tm = tempo_map_from_beats(beats, bpb, phase)
    duration = (y.shape[-1] / sr) if y is not None else max(
        (e.end for evs in events.values() for e in evs), default=10.0) + 3.0
    end_tick = int(tm.sec_to_tick(duration))
    # feel de la canción (recto o tresillo), decidido una vez con la batería si existe
    from .charting.metric import triplet_feel
    feel_src = events.get("drums") or [e for evs in events.values() for e in evs]
    triplet = triplet_feel([tm.sec_to_tick(e.start) for e in feel_src], tm.res)
    report["feel"] = "tresillo (shuffle / 12/8)" if triplet else "recto"
    metric = Metric(tm, end_tick, triplet)
    chart = Chart(tm, meta=meta)
    chart.end_tick = end_tick

    # ---------------------------------------------------------------- charting
    progress(75, "Generando charts")
    vocal_track: VocalTrack | None = None
    if "vocals" in instruments and events.get("vocals"):
        if aligned:
            vocal_track = chart_vocals_aligned(events["vocals"], aligned, aligned_lines, tm, metric,
                                               profile["vocals"], opts.language)
        else:
            vocal_track = chart_vocals(events["vocals"], tm, metric, profile["vocals"], words,
                                       opts.lyrics_text)
        if vocal_track.notes:
            chart.vocals.append(vocal_track)
            if opts.harmonies:
                h1 = VocalTrack("HARM1", vocal_track.notes, vocal_track.phrases)
                chart.vocals.append(h1)

    for inst in instruments:
        if inst == "vocals" or not events.get(inst):
            continue
        tr = InstrumentTrack(inst)
        if inst == "drums":
            # con MIDI los hi-hats son los del MIDI: no se infieren hi-hats "enmascarados"
            ex = chart_drums(events[inst], tm, metric, profile["drums"]["expert"],
                             opts.double_kick, opts.drum_dynamics,
                             infer_masked_hats=False if inst in midi_events else None)
            if not ex:
                continue
            tr.notes["expert"] = ex
            for d in DIFFICULTIES[1:]:
                tr.notes[d] = reduce_drums(ex, metric, profile["drums"][d])
        else:
            ex = chart_five_lane(events[inst], tm, metric, profile["five_lane"]["expert"], inst,
                                 opts.open_notes, opts.taps)
            if not ex:
                continue
            tr.notes["expert"] = ex
            for d in DIFFICULTIES[1:]:
                tr.notes[d] = reduce_five_lane(ex, tm, metric, profile["five_lane"][d], inst)
            tr.open_notes = opts.open_notes and inst == "bass"
        chart.tracks[inst] = tr

    # Sólo las partes efectivamente generadas; MIDI y audio pueden coexistir en un trabajo.
    report["audio_estimated_parts"] = estimated_audio_parts(chart, midi_events)
    for inst in report["audio_estimated_parts"]:
        report["warnings"].append(
            f"{inst}: notas estimadas desde audio; pueden contener errores u omisiones. "
            "Los filtros heurísticos no garantizan su precisión; revisá el chart.")

    # ---------------------------------------------------------------- estructura
    progress(85, "Overdrive, solos, secciones y fills")
    for inst, tr in chart.tracks.items():
        if inst in ("guitar", "keys"):
            tr.solos = solo_phrases(tr.notes["expert"], vocal_track, tm, metric)
        tr.star_power = star_power_phrases(tr.notes, tm, metric, profile["star_power"])
    if vocal_track and vocal_track.phrases:
        vocal_track.star_power = _vocal_sp(vocal_track, tm, profile["star_power"])
        for v in chart.vocals[1:]:
            v.star_power = vocal_track.star_power
    all_ticks = [n.tick for tr in chart.tracks.values() for n in tr.notes.get("expert", [])]
    if vocal_track:
        all_ticks += [n.tick for n in vocal_track.notes]
    if all_ticks and mono is not None:
        from .analysis.sections import detect_sections
        solos = [(p.tick, p.end) for tr in chart.tracks.values() for p in tr.solos]
        try:
            chart.sections = detect_sections(mono, sr, tm, metric.measures, min(all_ticks),
                                             max(all_ticks), solos)
        except Exception as e:  # pragma: no cover
            report["warnings"].append(f"No se pudieron detectar secciones: {e}")
    if not chart.sections and all_ticks:
        chart.sections = _fallback_sections(metric, min(all_ticks), max(all_ticks))
    if "drums" in chart.tracks:
        tr = chart.tracks["drums"]
        tr.fills = drum_fills(tr.notes["expert"], chart.sections, metric, profile["drum_fills"],
                              tr.star_power, tr.notes)

    # ---------------------------------------------------------------- meta
    meta.song_length_ms = int(duration * 1000)
    chorus = next((t for t, n in chart.sections if n.startswith("Chorus")), None)
    meta.preview_start_ms = int(tm.tick_to_sec(chorus) * 1000) if chorus is not None else int(duration * 300)
    if all_ticks:
        last = max(all_ticks)
        measures_after = [m for m in metric.measures if m > last]
        chart.end_tick = min(end_tick, measures_after[1] if len(measures_after) > 1 else end_tick)
    compute_tiers(chart)

    # ---------------------------------------------------------------- validación
    progress(90, "Validando")
    issues = validate(chart, profile)
    # quitar dificultades no pedidas
    for tr in chart.tracks.values():
        for d in list(tr.notes):
            if d not in opts.difficulties:
                del tr.notes[d]
    if not chart.vocals and not any(any(tr.notes.values()) for tr in chart.tracks.values()):
        raise NoPlayableChartError(
            "No se generaron notas jugables para la selección. Probá otros instrumentos "
            "o asigná un MIDI de referencia."
        )

    # ---------------------------------------------------------------- escritura
    progress(93, "Escribiendo archivos")
    folder = Path(out_dir) / safe_name(f"{meta.artist} - {meta.name}")
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    streams = {}
    if y is not None:
        if opts.export_stems and stems and "demucs" in report["methods"].get("stems", ""):
            # Con stems, song.ogg es SÓLO el resto: "other" de Demucs + lo que Demucs no
            # asignó a ningún stem (mezcla − stems exportados). Mezcla, resto, stems y
            # backings de la demo comparten fuente y ganancia (ver write_stem_exports).
            streams, info = write_stem_exports(folder, y, stems, sr, mix_out)
            report.update(info)
        else:
            # sin stems: song.ogg es la mezcla original decodificada (+ lead-in)
            write_ogg(folder / "song.ogg", y, sr)
            if opts.export_stems:
                report["warnings"].append(
                    "No se exportaron stems (hacen falta Demucs y su separación): en el juego y "
                    "en la demo se oye la mezcla completa y tu instrumento no se silencia al fallar.")
    if "mid" in opts.formats:
        write_mid(chart, folder / "notes.mid", dynamics=opts.drum_dynamics)
    if "chart" in opts.formats:
        write_chart(chart, folder / "notes.chart", streams or None)
    write_ini(chart, folder / "song.ini")

    report.update({
        "song": {"name": meta.name, "artist": meta.artist, "duration_sec": round(duration, 2)},
        "options": {k: v for k, v in opts.__dict__.items() if k != "lyrics_text"},
        "tiers": chart.difficulty_tiers,
        "counts": {inst: {d: len(ns) for d, ns in tr.notes.items()} for inst, tr in chart.tracks.items()},
        "vocal_notes": len(vocal_track.notes) if vocal_track else 0,
        "sections": [{"tick": t, "sec": round(tm.tick_to_sec(t), 2), "name": n} for t, n in chart.sections],
        "tempo_events": len(tm.tempos),
        "issues_summary": summarize(issues),
        "issues": [i.to_dict() for i in issues[:300]],
        "finished": time.strftime("%Y-%m-%d %H:%M:%S"),
    })
    (folder / "generhero_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False),
                                                  encoding="utf-8")
    preview = chart_to_preview(chart)
    progress(97, "Empaquetando .zip")
    zip_base = Path(out_dir) / folder.name
    zip_path = Path(shutil.make_archive(str(zip_base), "zip", root_dir=folder.parent,
                                        base_dir=folder.name))
    progress(100, "Listo")
    return Result(folder, zip_path, chart, issues, report, preview)


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(x.astype(np.float64) ** 2))) if x.size else 0.0


def _vocal_sp(vt: VocalTrack, tm, prof: dict) -> list[Phrase]:
    out, last = [], -1e9
    for p in vt.phrases:
        t = tm.tick_to_sec(p.tick)
        if t - last >= prof["seconds_between"] * 1.1 and any(p.tick <= n.tick < p.end for n in vt.notes):
            out.append(Phrase(p.tick, p.length))
            last = t
    return out


def _fallback_sections(metric: Metric, first: int, last: int) -> list[tuple[int, str]]:
    ms = [m for m in metric.measures if first - metric.res * 4 <= m <= last]
    return [(m, f"Section {i // 8 + 1}") for i, m in enumerate(ms) if i % 8 == 0]


def chart_to_preview(chart: Chart) -> dict:
    """Chart -> JSON liviano para la autopista del navegador (tiempos en segundos)."""
    tm = chart.tempo_map
    s = tm.tick_to_sec
    out: dict = {"tracks": {}, "vocals": [], "sections": [], "beats": [], "star_power": {}}
    for inst, tr in chart.tracks.items():
        out["tracks"][inst] = {}
        for d, notes in tr.notes.items():
            if inst == "drums":
                out["tracks"][inst][d] = [[round(s(n.tick), 4), n.pad, int(n.cymbal), int(n.double_kick)]
                                          for n in notes]
            else:
                out["tracks"][inst][d] = [[round(s(n.tick), 4), list(n.lanes),
                                           round(s(n.tick + n.length) - s(n.tick), 4) if n.length else 0,
                                           n.flag] for n in notes]
        out["star_power"][inst] = [[round(s(p.tick), 4), round(s(p.end), 4)] for p in tr.star_power]
    for vt in chart.vocals[:1]:
        out["vocals"] = [[round(s(n.tick), 4), round(s(n.tick + n.length), 4), n.pitch, n.lyric]
                         for n in vt.notes]
        out["vocal_phrases"] = [[round(s(p.tick), 4), round(s(p.end), 4)] for p in vt.phrases]
    out["sections"] = [[round(s(t), 3), n] for t, n in chart.sections]
    out["beats"] = [[round(s(t), 4), int(db)] for t, db in tm.beat_ticks(chart.end_tick)]
    return out
