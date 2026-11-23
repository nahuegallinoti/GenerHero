from collections import defaultdict

from generhero.charting.lanes import Group, assign_lanes
from generhero.config import load_profile
from generhero.formats.common import effective_hopo, mid_hopo_threshold
from generhero.model import KICK


def _riff_groups(riff, bars=4, step=240):
    groups, t = [], 0
    for _ in range(bars):
        for p in riff:
            groups.append(Group(t, (p,), t + step - 20))
            t += step
    return groups


def test_riff_is_consistent_and_follows_contour():
    riff = [40, 40, 43, 45, 40, 40, 47, 45]
    groups = _riff_groups(riff)
    assign_lanes(groups, 5, lambda t: t // 1920, 480)
    lanes_by_pitch = defaultdict(set)
    for g in groups:
        lanes_by_pitch[g.root].add(g.lanes[0])
    assert all(len(v) == 1 for v in lanes_by_pitch.values()), lanes_by_pitch
    order = sorted(lanes_by_pitch, key=lambda p: p)
    lanes = [next(iter(lanes_by_pitch[p])) for p in order]
    assert lanes == sorted(lanes) and len(set(lanes)) == len(lanes)
    # todos los compases iguales
    bars = [tuple(g.lanes for g in groups[i:i + 8]) for i in range(0, 32, 8)]
    assert len(set(bars)) == 1


def test_wide_melody_uses_viterbi_and_keeps_direction():
    mel = [52, 55, 57, 59, 62, 64, 67, 69, 71, 69, 67, 64]  # > 5 alturas por compás
    groups = []
    for i, p in enumerate(mel):
        groups.append(Group(i * 120, (p,), i * 120 + 100))
    assign_lanes(groups, 5, lambda t: t // 1920, 480)
    resets = flats = 0
    for a, b in zip(groups, groups[1:]):
        d = b.root - a.root
        l = b.lanes[0] - a.lanes[0]
        if l == 0:
            flats += 1
        elif (l > 0) != (d > 0):
            resets += 1
    # con 9 alturas ascendentes y 5 carriles, como mucho un "reinicio" de mano
    assert resets <= 1
    assert flats <= 2


def test_reductions_respect_profile(midi_result):
    prof = load_profile()
    chart = midi_result.chart
    for inst in ("guitar", "bass"):
        tr = chart.tracks[inst]
        expert_ticks = {n.tick for n in tr.notes["expert"]}
        for d in ("hard", "medium", "easy"):
            p = prof["five_lane"][d]
            notes = tr.notes[d]
            assert notes
            assert all(n.tick in expert_ticks for n in notes)
            assert all(len(n.lanes) <= p["max_chord"] for n in notes)
            assert all(max(n.lanes) < p["lanes"] for n in notes)
            if not p["allow_hopo"]:
                assert not any(effective_hopo(notes, mid_hopo_threshold(480)))
        n_by = [len(tr.notes[d]) for d in ("expert", "hard", "medium", "easy")]
        assert n_by == sorted(n_by, reverse=True)


def test_drum_reductions(midi_result):
    prof = load_profile()["drums"]
    tr = midi_result.chart.tracks["drums"]
    for d in ("hard", "medium", "easy"):
        by = defaultdict(list)
        for n in tr.notes[d]:
            by[n.tick].append(n)
        for grp in by.values():
            hands = [n for n in grp if n.pad != KICK]
            assert len(hands) <= prof[d]["max_hands"]
            assert len(grp) <= prof[d]["max_gems"]
            if not prof[d]["kick_with_hand"]:
                assert not (hands and any(n.pad == KICK for n in grp))
    # mapeo: bombo, caja roja, hi-hat amarillo platillo
    ex = tr.notes["expert"]
    assert any(n.pad == 0 for n in ex)
    assert any(n.pad == 1 and not n.cymbal for n in ex)
    assert any(n.pad == 2 and n.cymbal for n in ex)


def test_validation_clean(midi_result):
    errors = [i for i in midi_result.issues if i.severity == "error"]
    assert not errors, errors[:5]
