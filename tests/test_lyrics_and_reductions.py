"""Letra original (LRC + alineación), nivel métrico del tempo y reglas de reducción."""
import numpy as np
import pytest

from generhero.analysis import lyrics_online
from generhero.analysis.lyrics_online import align_lyrics, lines_to_text, parse_lrc
from generhero.analysis.tempo import coherent_constant_beats
from generhero.charting.five_lane import reduce_five_lane, select_notes
from generhero.charting.metric import Metric, drop_isolated_fine
from generhero.charting.vocals import chart_vocals_aligned
from generhero.config import load_profile
from generhero.model import GuitarNote, LyricWord, NoteEvent, TempoMap
from generhero.song_names import AudioName, clean_title, parse_audio_name

LRC = """[ar:Alguien]
[00:10.00] Hola mundo
[00:14.00] canto acá
[00:18.00]
"""


def test_parse_lrc_and_clean_title():
    lines = parse_lrc(LRC)
    assert [(l.start, l.text) for l in lines] == [(10.0, "Hola mundo"), (14.0, "canto acá"), (18.0, "")]
    assert parse_lrc(lines_to_text(lines))[1].text == "canto acá"
    assert [l.start for l in parse_lrc("uno\ndos")] == [None, None]
    assert clean_title("Eres (Video Oficial)") == "Eres"
    assert clean_title("Song [Official Lyric Video]") == "Song"


@pytest.mark.parametrize(("stem", "expected"), [
    ("12. I Wanna Be Yours - Arctic Monkeys - AM +lyrics",
     AudioName("I Wanna Be Yours", "Arctic Monkeys", "AM")),
    ("03. The Adults Are Talking — The Strokes — The New Abnormal",
     AudioName("The Adults Are Talking", "The Strokes", "The New Abnormal")),
    ("01 - blink-182 - All the Small Things (Official Video)",
     AudioName("All the Small Things", "blink-182")),
    ("Artist - Song - Part II", AudioName("Song - Part II", "Artist")),
    ("99 Luftballons", AudioName("99 Luftballons")),
    ("Song (Radio Edit) +lyrics", AudioName("Song (Radio Edit)")),
])
def test_parse_audio_name(stem, expected):
    assert parse_audio_name(stem) == expected


@pytest.mark.parametrize(("artist", "title"), [
    ("12. I Wanna Be Yours", "Arctic Monkeys - AM +lyrics"),
    ("", "12. I Wanna Be Yours - Arctic Monkeys - AM +lyrics"),
    ("Arctic Monkeys", "12. I Wanna Be Yours - Arctic Monkeys - AM +lyrics"),
])
def test_lyrics_search_normalizes_filename_fields(monkeypatch, artist, title):
    def get_lyrics(path, params, timeout):
        assert params["artist_name"] == "Arctic Monkeys"
        assert params["track_name"] == "I Wanna Be Yours"
        if path == "get":
            assert params["duration"] == 184
            return {"id": 1, "syncedLyrics": "[00:10.00] Ejemplo"}
        return []

    monkeypatch.setattr(lyrics_online, "_get", get_lyrics)
    found = lyrics_online.fetch_lyrics(artist, title, 184)
    assert found and found.lines[0].text == "Ejemplo"


def test_align_uses_original_text_and_fixes_offset():
    lines = parse_lrc(LRC)
    # Whisper oyó mal una palabra ("mudo") y todo el audio está 1 s más tarde que el .lrc
    whisper = [LyricWord(11.0, 11.4, "Hola"), LyricWord(11.5, 12.2, "mudo"),
               LyricWord(15.0, 15.5, "canto"), LyricWord(15.6, 16.0, "aca")]
    voice = [NoteEvent(11.0, 12.2, 60), NoteEvent(15.0, 16.0, 62)]
    words, line_of, info = align_lyrics(lines, whisper, voice, 30.0)
    assert [w.text for w in words] == ["Hola", "mundo", "canto", "acá"]
    assert line_of == [0, 0, 1, 1]
    assert info["lrc_offset"] == 1.0
    assert abs(words[1].start - 11.5) < 0.05 and abs(words[3].start - 15.6) < 0.05


def test_align_without_whisper_spreads_words_inside_line():
    lines = parse_lrc(LRC)
    voice = [NoteEvent(10.2, 11.5, 60), NoteEvent(14.1, 15.2, 62)]
    words, line_of, _ = align_lyrics(lines, [], voice, 30.0)
    assert all(10.0 <= w.start < 14.0 for w, li in zip(words, line_of) if li == 0)
    assert all(14.0 <= w.start < 18.0 for w, li in zip(words, line_of) if li == 1)
    assert all(a.start < b.start for a, b in zip(words, words[1:]))


def test_vocals_one_note_per_syllable_and_phrase_per_line():
    tm = TempoMap()
    metric = Metric(tm, 480 * 100)
    words = [LyricWord(2.0, 2.9, "Hola"), LyricWord(3.0, 3.9, "mundo"), LyricWord(6.0, 6.8, "sol")]
    ev = [NoteEvent(2.0, 2.45, 60), NoteEvent(2.45, 2.9, 62), NoteEvent(3.0, 3.9, 64),
          NoteEvent(6.0, 6.8, 65)]
    vt = chart_vocals_aligned(ev, words, [0, 0, 1], tm, metric, load_profile()["vocals"], "es")
    assert [n.lyric for n in vt.notes] == ["Ho-", "la", "mun-", "do", "sol"]
    assert vt.notes[0].pitch == 60 and vt.notes[1].pitch == 62
    assert len(vt.phrases) == 2
    for a, b in zip(vt.notes, vt.notes[1:]):
        assert a.tick + a.length <= b.tick


def test_metrical_level_prefers_real_pulse_over_triplet_alias():
    """75 BPM en semicorcheas tiene el mismo pulso que 100 BPM en tresillos: tiene que
    quedarse con 75 (bombo/caja en la negra)."""
    bpm = 75.0
    P = 60 / bpm
    t, w = [], []
    for beat in range(240):
        b = 0.5 + beat * P
        t.append(b), w.append(1.0)  # bombo / caja en cada negra
        for k in (1, 2, 3):  # hi-hat en semicorcheas
            t.append(b + k * P / 4), w.append(0.55)
    t, w = np.array(t), np.array(w)
    _, found, _, _ = coherent_constant_beats(t, w, 100.0, t[-1] + 1)
    assert abs(found - 75.0) < 0.2


def test_isolated_32nds_are_noise_but_runs_survive():
    res = 480
    ticks = [0, 60, 480, 960, 1020, 1080, 1140, 1200]  # fusa suelta en 60, corrida en 960..1200
    out = drop_isolated_fine(ticks, res)
    assert out[1] is None  # 60 => 0 ya ocupado
    assert out[3:] == [960, 1020, 1080, 1140, 1200]


def _expert_line(tm, n=64):
    notes = []
    for k in range(n):
        tick = k * 120  # semicorcheas
        lanes = (k % 5,) if k % 4 else ((k % 4), (k % 4) + 2)
        notes.append(GuitarNote(tick, lanes, 0, "natural", 60 + (k % 5), (60 + (k % 5),),
                                1.0 if k % 4 == 0 else 0.5))
    return notes


def test_reductions_respect_grid_and_runs():
    tm = TempoMap()
    metric = Metric(tm, 480 * 40)
    prof = load_profile()["five_lane"]
    ex = _expert_line(tm)
    for diff, grid in (("medium", 240), ("easy", 480)):
        red = reduce_five_lane(ex, tm, metric, prof[diff], "guitar")
        assert red and all(n.tick % grid == 0 for n in red), diff
        assert {n.tick for n in red} <= {n.tick for n in ex}
        assert max(max(n.lanes) for n in red) < prof[diff]["lanes"]
    hard = select_notes(ex, metric, prof["hard"])
    gaps = np.diff([n.tick for n in hard])
    run = best = 1
    for g in gaps:
        run = run + 1 if g < 240 else 1
        best = max(best, run)
    assert best <= prof["hard"]["max_run"]


def test_midi_lyrics_keep_accents(tmp_path):
    """Los acentos se escriben en Latin-1 (estándar RB/CH) y se leen bien, también si otro
    editor los guardó en UTF-8."""
    import mido

    from generhero.formats.readers import _txt
    from generhero.formats.mid_writer import write_mid
    from generhero.formats.readers import read_mid
    from generhero.model import Chart, Phrase, VocalNote, VocalTrack
    tm = TempoMap()
    ch = Chart(tm)
    ch.end_tick = 480 * 16
    vt = VocalTrack("PART VOCALS", [VocalNote(1920, 240, 60, "ú-"), VocalNote(2400, 240, 62, "ni-"),
                                    VocalNote(2880, 240, 64, "co"), VocalNote(3360, 240, 60, "más")])
    vt.phrases = [Phrase(1920, 1800)]
    ch.vocals.append(vt)
    path = write_mid(ch, tmp_path / "notes.mid")
    back = read_mid(path)
    assert [n.lyric for n in back.vocals[0].notes] == ["ú-", "ni-", "co", "más"]
    raw = [m.text for tr in mido.MidiFile(path).tracks for m in tr if m.type == "lyrics"]
    assert "más" in raw  # mido decodifica Latin-1 => los bytes eran Latin-1
    assert _txt("mÃ¡s") == "más" and _txt("más") == "más"
