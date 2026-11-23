from generhero.formats.common import effective_hopo, mid_hopo_threshold
from generhero.formats.readers import read_chart, read_mid


def _compare(orig, back, inst):
    for d, notes in orig.tracks[inst].notes.items():
        got = back.tracks[inst].notes[d]
        assert len(got) == len(notes), (inst, d)
        if inst == "drums":
            a = sorted((n.tick, n.pad, n.cymbal, n.double_kick) for n in notes)
            b = sorted((n.tick, n.pad, n.cymbal, n.double_kick) for n in got)
            assert a == b, (inst, d)
        else:
            assert [(n.tick, n.lanes) for n in notes] == [(n.tick, n.lanes) for n in got]
            thr = mid_hopo_threshold(480)
            assert effective_hopo(notes, thr) == effective_hopo(got, thr)


def test_mid_roundtrip(midi_result):
    back = read_mid(midi_result.folder / "notes.mid")
    for inst in midi_result.chart.tracks:
        _compare(midi_result.chart, back, inst)
    assert [p.tick for p in back.tracks["guitar"].star_power] == \
           [p.tick for p in midi_result.chart.tracks["guitar"].star_power]
    assert back.sections == midi_result.chart.sections


def test_chart_roundtrip(midi_result):
    back = read_chart(midi_result.folder / "notes.chart")
    for inst in midi_result.chart.tracks:
        orig = midi_result.chart.tracks[inst]
        for d, notes in orig.notes.items():
            got = back.tracks[inst].notes[d]
            if inst == "drums":
                assert sorted((n.tick, n.pad, n.cymbal) for n in notes) == \
                       sorted((n.tick, n.pad, n.cymbal) for n in got)
            else:
                assert [(n.tick, n.lanes) for n in notes] == [(n.tick, n.lanes) for n in got]


def test_song_folder_contents(midi_result):
    names = {p.name for p in midi_result.folder.iterdir()}
    assert {"notes.mid", "notes.chart", "song.ini", "song.ogg"} <= names
    ini = (midi_result.folder / "song.ini").read_text(encoding="utf-8")
    assert "name = Synth" in ini and "pro_drums = True" in ini
    assert midi_result.zip_path.exists()
