"""QA, second round on tranche 1 (voci 9-12): the cut of released arrivals, the hash of the tables,
the growing feed gaps, the 5 s rule in the offline measure."""
import importlib.util
import json
import os

import pytest

import drivenow.simulation as simmod
from drivenow.network import demo_city
from drivenow.simulation import SimConfig, Simulation, generate_arrivals

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _tool(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "tools", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _pair(monkeypatch, trim=15, **cfg):
    monkeypatch.setattr(simmod, "ARRIVAL_TRIM", trim)
    out = []
    for keep in (True, False):
        s = Simulation(demo_city(), SimConfig(**{"seed": 9, "demand": 240, "dt": 1.0, **cfg}))
        s.keep_arrivals = keep
        out.append(s)
    return out


def _state(s):
    return (s.generated, s.rejected, round(s.t, 3), sorted((v.id, round(v.pos, 4), v.edge) for v in s.vehicles),
            [(q, [v.id for v in dq]) for q, dq in sorted(s.queues.items())])


def test_trim_then_demand_change_gives_the_same_cars_as_keeping_everything(monkeypatch):
    kept, cut = _pair(monkeypatch)
    for demand in (240, 700, 0, 120):          # the demand changes after arrivals were already thrown away
        for s in (kept, cut):
            s.cfg.demand = demand
        kept.run(160)
        cut.run(160)
        assert cut._arrivals_dropped > 0
        assert _state(kept) == _state(cut)
    ids = [a.vid for a in cut._arrivals]
    assert ids == list(range(cut._arrivals_dropped, cut._arrivals_dropped + len(ids)))   # no duplicate, no gap
    assert cut._arrivals_dropped + len(cut._arrivals) == len(kept._arrivals)


def test_trim_never_repeats_or_skips_a_car_id(monkeypatch):
    _, cut = _pair(monkeypatch, trim=3, demand=360)        # the smallest cut: nearly every step throws some away
    seen = []
    orig = simmod.Vehicle

    def spy(vid, *a, **k):
        seen.append(vid)
        return orig(vid, *a, **k)

    monkeypatch.setattr(simmod, "Vehicle", spy)
    cut.run(600)
    assert cut._arrivals_dropped > 20
    assert seen == list(range(len(seen))) and len(seen) == cut.generated + cut.rejected


def test_generate_until_stops_new_cars_after_a_trim(monkeypatch):
    kept, cut = _pair(monkeypatch)
    for s in (kept, cut):
        s.generate_until = 300
    kept.run(600)
    cut.run(600)
    assert cut._arrivals_dropped > 0 and _state(kept) == _state(cut)


def test_arrivals_hash_of_the_committed_table_does_not_move_even_with_a_tiny_trim(monkeypatch):
    de = _tool("demo_experiment")
    monkeypatch.setattr(simmod, "ARRIVAL_TRIM", 5)
    rows = json.load(open(os.path.join(ROOT, "docs", "benchmarks", "demo-controllori.json")))["runs"]
    ref = next(r for r in rows if r["seed"] == 1 and r["penetration"] == 1.0 and r["control"] == "fixed")
    new = de.run(1, 1.0, 10.0, 220.0, 0.0, False, "fixed")
    assert new["arrivals_sha256"] == ref["arrivals_sha256"]
    assert new["generated"] <= ref["generated"]       # (no drain here: same flow, cut at 10 min)


def test_blocks_made_late_equal_blocks_made_at_once():
    net = demo_city()
    whole = generate_arrivals(net, 300, 0.5, 7, 0.0, 3000.0, 0)
    parts, first = [], 0
    for t0, t1 in ((0, 650), (650, 1900), (1900, 3000)):
        parts += generate_arrivals(net, 300, 0.5, 7, float(t0), float(t1), first)
        first = len(parts)
    assert parts == whole


# -- feed gaps and the 5 s rule ---------------------------------------------------------------

def test_gaps_extension_does_not_change_the_default_four_hours_or_regenerate_the_old_ones():
    from drivenow.hamburg.signals import dropout_gaps
    from tests.test_feed_age import make_world
    w = make_world()
    w.feed_dropout, w.feed_seed, w._gaps_until, w.feed_gaps = 20.0, 5, 0.0, []
    w._extend_gaps(0.0)
    first = list(w.feed_gaps)
    assert first == [(w.T0 + a, w.T0 + b) for a, b in dropout_gaps(5, 20.0, 4 * 3600.0)]
    w._extend_gaps(1000.0)                    # still inside the made span minus one hour: nothing is redone
    assert w.feed_gaps == first
    for hour in (4, 9, 20, 40):               # growing in steps: always a prefix-compatible list
        before = list(w.feed_gaps)
        w._extend_gaps(hour * 3600.0)
        assert w.feed_gaps[:len(before)] == before
        assert w.feed_gaps[-1][1] - w.T0 > hour * 3600.0 - 3600.0
    assert len(w.feed_gaps) == len(set(w.feed_gaps))


def test_gaps_off_when_dropout_is_zero_even_after_many_hours():
    from tests.test_feed_age import make_world
    w = make_world()
    w.feed_dropout, w.feed_seed, w._gaps_until, w.feed_gaps = 0.0, 5, 0.0, []
    w._extend_gaps(0.0)
    w._extend_gaps(50 * 3600.0)
    assert w.feed_gaps == []


def test_forecast_accuracy_exactly_five_seconds_keeps_the_sure_windows_and_5_01_drops_them():
    from tests.test_feed_age import _ClassedStub
    fa = _tool("forecast_accuracy")
    w, sure = fa.forecast(_ClassedStub(), True, 1, 100.0, 120.0, 5.0)
    assert sure == [(10.0, 20.0)] and w == [(10.0, 35.0)]
    w, sure = fa.forecast(_ClassedStub(), True, 1, 100.0, 120.0, 5.5)
    assert sure == [] and w[0] == pytest.approx((4.5, 29.5))


def test_saving_over_a_file_of_another_version_refuses_a_version_of_another_type(tmp_path):
    from drivenow.probe import ProbeLearner
    from drivenow.probe_memory import salva_orari
    path = tmp_path / "o.json"
    text = '{"versione": "1", "orari": {}}'      # a string "1" is not the number 1
    path.write_text(text)
    from zoneinfo import ZoneInfo
    with pytest.raises(ValueError, match="versione"):
        salva_orari(ProbeLearner(), str(path), lambda t: t, 1_700_000_000.0, ZoneInfo("Europe/Berlin"), (set(), set()))
    assert path.read_text() == text
