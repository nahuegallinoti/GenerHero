import numpy as np

from generhero.analysis.tempo import smooth_beats, tempo_map_from_beats
from generhero.model import TempoEvent, TempoMap, TimeSig


def test_tick_sec_roundtrip():
    tm = TempoMap([TempoEvent(0, 500_000), TempoEvent(1920, 400_000)], [TimeSig(0, 4, 4)])
    assert abs(tm.tick_to_sec(1920) - 2.0) < 1e-9
    assert abs(tm.tick_to_sec(2400) - 2.4) < 1e-9
    for t in (0, 100, 1919, 1920, 5000):
        assert abs(tm.sec_to_tick(tm.tick_to_sec(t)) - t) < 1e-6


def test_beats_land_on_grid():
    rng = np.random.default_rng(1)
    beats = 1.3 + np.arange(64) * 0.5 + rng.normal(0, 0.004, 64)
    sm = smooth_beats(beats)
    tm = tempo_map_from_beats(sm, 4, 1)
    ticks = [tm.sec_to_tick(b) for b in sm]
    # cada beat cae en un múltiplo de la resolución
    assert all(abs(t - round(t / 480) * 480) < 2 for t in ticks)
    # tempo constante => pocos eventos de tempo
    assert len(tm.tempos) <= 3
    assert abs(tm.tempos[-1].bpm - 120) < 0.5


def test_downbeat_phase_makes_measure_start():
    beats = 2.0 + np.arange(40) * 0.5
    tm = tempo_map_from_beats(beats, 4, phase=2)
    # el beat índice 2 debe ser inicio de compás
    t = round(tm.sec_to_tick(beats[2]))
    assert t in tm.measure_ticks(t + 10)


def test_tempo_change_detected():
    a = 1.0 + np.arange(32) * 0.5
    b = a[-1] + 0.4 + np.arange(32) * 0.4
    tm = tempo_map_from_beats(smooth_beats(np.r_[a, b]), 4, 0)
    bpms = sorted({round(t.bpm) for t in tm.tempos})
    assert 120 in bpms and 150 in bpms
