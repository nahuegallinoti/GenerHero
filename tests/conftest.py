import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from synth import write_midi, write_song  # noqa: E402


@pytest.fixture(scope="session")
def song_files(tmp_path_factory):
    d = tmp_path_factory.mktemp("song")
    truth = write_song(d / "Test - Synth.wav")
    write_midi(d / "synth.mid")
    return d / "Test - Synth.wav", d / "synth.mid", truth


@pytest.fixture(scope="session")
def midi_result(song_files, tmp_path_factory):
    from generhero.config import Options
    from generhero.model import SongMeta
    from generhero.pipeline import generate
    audio, midi, _ = song_files
    out = tmp_path_factory.mktemp("out_midi")
    return generate(audio, out, SongMeta(name="Synth", artist="Test"),
                    Options(instruments=["guitar", "bass", "drums"], formats=["mid", "chart"],
                            use_stems=False, use_whisper=False),
                    midi_path=midi, progress=lambda p, m: None)
