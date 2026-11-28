from generhero.config import Options
from generhero.evaluate import evaluate
from generhero.model import SongMeta
from generhero.pipeline import generate


def test_estimated_parts_exclude_midi_and_missing_parts():
    from types import SimpleNamespace
    from generhero.pipeline import estimated_audio_parts

    chart = SimpleNamespace(tracks={"guitar": object(), "bass": object()}, vocals=[object()])
    assert estimated_audio_parts(chart, {"guitar": [object()], "drums": [object()]}) == ["bass", "vocals"]
    assert estimated_audio_parts(SimpleNamespace(tracks={}, vocals=[]), {}) == []


def test_audio_only_pipeline(song_files, midi_result, tmp_path):
    audio, _, truth = song_files
    res = generate(audio, tmp_path, SongMeta(name="Audio", artist="Test"),
                   Options(instruments=["guitar", "drums"], use_stems=False, use_whisper=False),
                   progress=lambda p, m: None)
    assert (res.folder / "notes.mid").exists()
    assert abs(res.chart.tempo_map.tempos[-1].bpm - 120) < 1.0
    assert not res.chart.tracks
    assert any("HPSS no identifica" in w for w in res.report["warnings"])
    assert not [i for i in res.issues if i.severity == "error"]


def test_web_api(song_files):
    from fastapi.testclient import TestClient

    from generhero.web.server import app
    c = TestClient(app)
    caps = c.get("/api/capabilities").json()
    assert "guitar" in caps["instruments"]
    _, midi, _ = song_files
    with open(midi, "rb") as f:
        r = c.post("/api/midi/inspect", files={"midi": ("synth.mid", f)})
    assert r.status_code == 200
    assign = r.json()["assign"]
    assert set(assign) == {"drums", "bass", "guitar"}
    assert c.get("/").status_code == 200
    assert c.get("/chartio.js").status_code == 200


def test_web_origin_guard():
    from fastapi.testclient import TestClient

    from generhero.web import server
    c = TestClient(server.app)
    assert c.get("/api/capabilities", headers={"Origin": "https://evil.example"}).status_code == 403
    assert c.get("/api/capabilities", headers={"Origin": "http://127.0.0.1:8765"}).status_code == 200
    pre = c.options("/api/jobs", headers={"Origin": "http://localhost:8765",
                                          "Access-Control-Request-Method": "POST",
                                          "Access-Control-Request-Headers": "x-generhero"})
    assert pre.status_code == 200
    assert pre.headers.get("access-control-allow-private-network") == "true"
    for origin in server.PUBLISHED_ORIGINS:
        assert c.get("/api/capabilities", headers={"Origin": origin}).status_code == 200
