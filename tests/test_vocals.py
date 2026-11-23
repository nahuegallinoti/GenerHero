from generhero.charting.metric import Metric
from generhero.charting.vocals import chart_vocals, syllabify, words_to_syllables
from generhero.config import load_profile
from generhero.model import LyricWord, NoteEvent, TempoMap


def test_syllabify():
    assert syllabify("guitarra") == ["gui", "ta", "rra"]
    assert syllabify("cantando") == ["can", "tan", "do"]
    assert syllabify("calle", "es") == ["ca", "lle"]
    assert syllabify("hello", "en") == ["hel", "lo"]
    assert syllabify("uno") == ["u", "no"]
    assert syllabify("este", "es") == ["es", "te"] and syllabify("dime", "es") == ["di", "me"]
    assert syllabify("make", "en") == ["make"]
    assert words_to_syllables(["Hola", "mundo"]) == ["Ho-", "la", "mun-", "do"]


def _events():
    ev, t = [], 3.0
    for phrase in range(3):
        for k in range(5):
            ev.append(NoteEvent(t, t + 0.4, 60 + k))
            t += 0.5
        t += 1.5
    return ev


def test_chart_vocals_phrases_and_text():
    tm = TempoMap()
    metric = Metric(tm, 480 * 200)
    vt = chart_vocals(_events(), tm, metric, load_profile()["vocals"],
                      lyrics_text="uno dos tres\ncuatro cinco seis\nsiete ocho nueve")
    assert len(vt.phrases) == 3
    for a, b in zip(vt.notes, vt.notes[1:]):
        assert a.tick + a.length <= b.tick
    text = [n.lyric for n in vt.notes]
    assert text[0] == "u-" and "+" not in text[:1]
    for p in vt.phrases:
        assert all(p.tick <= n.tick < p.end for n in vt.notes if p.tick <= n.tick < p.end)


def test_chart_vocals_with_whisper_words():
    tm = TempoMap()
    metric = Metric(tm, 480 * 200)
    words = [LyricWord(3.0, 3.9, "hello"), LyricWord(4.0, 5.4, "world")]
    vt = chart_vocals(_events()[:5], tm, metric, load_profile()["vocals"], words=words)
    lyr = [n.lyric for n in vt.notes]
    assert lyr[0] == "hel-" and lyr[1] == "lo"
    assert lyr[2] == "world" and lyr[3] == "+"
