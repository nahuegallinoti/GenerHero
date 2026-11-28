"""Fidelidad al audio: no generar notas donde el stem no suena; stems con ganancia común."""
import numpy as np
import soundfile as sf

from generhero.analysis.audio import write_ogg
from generhero.analysis.transcribe import gate_by_stem_energy
from generhero.model import NoteEvent

SR = 22050


def _stem():
    """1 s de tono fuerte, 1 s de 'sangrado' a -45 dB, 1 s de silencio."""
    t = np.arange(SR) / SR
    loud = 0.5 * np.sin(2 * np.pi * 220 * t)
    bleed = loud * 10 ** (-45 / 20)
    return np.concatenate([loud, bleed, np.zeros(SR)]).astype(np.float32)


def test_gate_keeps_audible_and_drops_bleed():
    y = _stem()
    evs = [NoteEvent(0.2, 0.5, 57), NoteEvent(1.3, 1.6, 57), NoteEvent(2.4, 2.7, 57)]
    kept = gate_by_stem_energy(evs, y, SR)
    assert [e.start for e in kept] == [0.2]


def test_gate_quiet_but_real_part_survives():
    # una parte limpia 20 dB más baja que el estribillo sigue siendo real
    t = np.arange(SR) / SR
    loud = 0.5 * np.sin(2 * np.pi * 220 * t)
    y = np.concatenate([loud, loud * 0.1]).astype(np.float32)
    kept = gate_by_stem_energy([NoteEvent(0.2, 0.4, 57), NoteEvent(1.2, 1.4, 57)], y, SR)
    assert len(kept) == 2


def test_gate_silent_stem_returns_nothing():
    assert gate_by_stem_energy([NoteEvent(0.1, 0.3, 60)], np.zeros(SR, np.float32), SR) == []


def test_write_ogg_fixed_gain_keeps_balance(tmp_path):
    s = np.sin(2 * np.pi * 440 * np.arange(SR) / SR)
    # a pasa de 1.0: normalizado por separado quedaría 1.0 vs 0.4 (2.5x) en vez de 4x
    a = np.stack([1.6 * s, 1.6 * s]).astype(np.float32)
    b = np.stack([0.4 * s, 0.4 * s]).astype(np.float32)
    write_ogg(tmp_path / "a.ogg", a, SR, gain=0.5)
    write_ogg(tmp_path / "b.ogg", b, SR, gain=0.5)
    ra, _ = sf.read(str(tmp_path / "a.ogg"))
    rb, _ = sf.read(str(tmp_path / "b.ogg"))
    mid = slice(SR // 4, 3 * SR // 4)  # lejos de los bordes del códec
    ratio = np.mean(np.abs(ra[mid])) / np.mean(np.abs(rb[mid]))
    assert 3.5 < ratio < 4.5  # 1.6/0.4 = 4: misma ganancia para los dos


def test_stem_export_gain_prevents_sum_clipping():
    from generhero.pipeline import stem_export_gain
    s = np.sin(2 * np.pi * 440 * np.arange(SR) / SR).astype(np.float32)
    parts = [np.stack([0.7 * s, 0.7 * s]), np.stack([0.6 * s, 0.6 * s])]  # cada uno < 1, suma 1.3
    g = stem_export_gain(parts)
    assert abs(g - 1 / 1.3) < 1e-3
    assert np.max(np.abs(sum(p * g for p in parts))) <= 1.0 + 1e-6
    assert stem_export_gain([np.stack([0.2 * s, 0.2 * s])]) == 1.0  # nunca amplifica


def test_residual_rest_reconstructs_mix():
    from generhero.pipeline import residual_rest
    rng = np.random.default_rng(0)
    y = rng.standard_normal((2, SR)).astype(np.float32) * 0.2
    g = y * 0.5 + 0.01  # "stems" que no suman la mezcla exactamente
    b = y * 0.3
    rest = residual_rest(y, [g, b[..., :-10]])  # largos distintos: se recorta al mínimo
    n = rest.shape[-1]
    assert n == SR - 10
    assert np.allclose(rest + g[..., :n] + b[..., :n], y[..., :n], atol=1e-6)


def test_demo_audio_prefers_original_mix(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from generhero.web import server
    s = np.stack([0.3 * np.sin(2 * np.pi * 440 * np.arange(SR) / SR)] * 2).astype(np.float32)
    folder = tmp_path / "song"
    folder.mkdir()
    for n in ("song", "guitar"):
        write_ogg(folder / f"{n}.ogg", s, SR)
    monkeypatch.setattr(server, "JOBS_DIR", tmp_path / "jobs")
    server._jobs["t1"] = {"status": "done", "folder": str(folder)}
    try:
        c = TestClient(server.app)
        # sin mezcla original: reconstrucción aproximada (song + stems), cacheada aparte
        assert c.get("/api/jobs/t1/audio").status_code == 200
        assert (tmp_path / "jobs" / "t1" / "full_mix.ogg").exists()
        # con mezcla original escrita por el pipeline: se sirve ésa
        write_ogg(tmp_path / "jobs" / "t1" / server.ORIGINAL_MIX, s * 0.5, SR)
        r = c.get("/api/jobs/t1/audio")
        assert r.content == (tmp_path / "jobs" / "t1" / server.ORIGINAL_MIX).read_bytes()
    finally:
        server._jobs.pop("t1", None)


# ---------------------------------------------------------------- demo: stem + backing
def _tone(f, a, n=2 * SR):
    s = a * np.sin(2 * np.pi * f * np.arange(n) / SR)
    return np.stack([s, s]).astype(np.float32)


def _synthetic_stems():
    """Stems a frecuencias distintas (bins exactos con ventana de SR//2 muestras) y una mezcla
    con contenido NO asignado (ruido) y pico > 1, para forzar ganancia < 1."""
    stems = {"guitar": _tone(440, 0.8), "bass": _tone(110, 0.6), "drums": _tone(330, 0.2),
             "vocals": _tone(660, 0.3), "piano": _tone(880, 0.1), "other": _tone(220, 0.3)}
    rng = np.random.default_rng(1)
    y = sum(stems.values()) + 0.02 * rng.standard_normal((2, 2 * SR)).astype(np.float32)
    return y.astype(np.float32), stems


def _bin(x, f):
    mid = x[SR // 2: SR, 0]  # SR//2 muestras -> resolución 2 Hz, lejos de los bordes
    spec = np.abs(np.fft.rfft(mid * np.hanning(len(mid))))
    return spec[int(round(f * len(mid) / SR))]


def test_common_gain_keeps_linear_relations():
    from generhero.pipeline import common_gain
    y, st = _synthetic_stems()
    back = y - st["guitar"]
    g = common_gain([y, st["guitar"], back])
    assert g < 1.0
    for s in (y, st["guitar"], back):
        assert np.max(np.abs(s * g)) <= 1.0 + 1e-6  # write_ogg(gain=g) no recorta
    assert np.allclose(back * g + st["guitar"] * g, y * g, atol=1e-5)
    assert common_gain([_tone(440, 0.5)]) == 1.0  # nunca amplifica


def test_stem_exports_reconstruct_mix_and_mute_instrument(tmp_path):
    from generhero.pipeline import write_stem_exports
    y, st = _synthetic_stems()
    folder, jobs = tmp_path / "song", tmp_path / "job"
    folder.mkdir()
    streams, info = write_stem_exports(folder, y, st, SR, jobs / "original_mix.ogg")
    assert streams["GuitarStream"] == "guitar.ogg" and info["stem_export_gain"] < 1.0
    mix, _ = sf.read(str(jobs / "original_mix.ogg"))
    gtr, _ = sf.read(str(folder / "guitar.ogg"))
    back, _ = sf.read(str(jobs / "backing_guitar.ogg"))
    n = min(len(mix), len(gtr), len(back))
    mix, gtr, back = mix[:n], gtr[:n], back[:n]
    mid = slice(SR // 4, n - SR // 4)
    # reconstrucción: backing + stem ≈ mezcla (sólo error de códec; umbral -26 dB SIN calibrar)
    err = np.sqrt(np.mean((back[mid] + gtr[mid] - mix[mid]) ** 2))
    assert err < 0.05 * np.sqrt(np.mean(mix[mid] ** 2))
    # stem silenciado: la guitarra (440 Hz) desaparece del backing, el resto queda igual
    assert _bin(back, 440) < 0.05 * _bin(mix, 440)
    for f in (110, 220, 660):
        assert abs(_bin(back, f) / _bin(mix, f) - 1) < 0.1
    # misma ganancia en stem y mezcla: el 440 Hz del stem iguala al de la mezcla
    assert abs(_bin(gtr, 440) / _bin(mix, 440) - 1) < 0.1
    # resto + 5 stems ≈ mezcla (6 codificaciones; tolerancia SIN calibrar)
    total = sf.read(str(folder / "song.ogg"))[0][:n]
    for name in ("guitar", "bass", "drums", "vocals", "keys"):
        total = total + sf.read(str(folder / f"{name}.ogg"))[0][:n]
    err6 = np.sqrt(np.mean((total[mid] - mix[mid]) ** 2))
    assert err6 < 0.1 * np.sqrt(np.mean(mix[mid] ** 2))


def test_backing_and_tracks_endpoints(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from generhero.pipeline import write_stem_exports
    from generhero.web import server
    y, st = _synthetic_stems()
    folder = tmp_path / "song"
    folder.mkdir()
    monkeypatch.setattr(server, "JOBS_DIR", tmp_path / "jobs")
    write_stem_exports(folder, y, st, SR, tmp_path / "jobs" / "t2" / server.ORIGINAL_MIX)
    server._jobs["t2"] = {"status": "done", "folder": str(folder)}
    try:
        c = TestClient(server.app)
        tr = c.get("/api/jobs/t2/tracks").json()
        assert set(tr["instruments"]) == {"guitar", "bass", "drums", "vocals", "keys"}
        assert c.get("/api/jobs/t2/backing/guitar").status_code == 200
        assert c.get("/api/jobs/t2/backing/other").status_code == 404
        (tmp_path / "jobs" / "t2" / "backing_bass.ogg").unlink()
        assert "bass" not in c.get("/api/jobs/t2/tracks").json()["instruments"]
    finally:
        server._jobs.pop("t2", None)
