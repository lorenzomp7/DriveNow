"""QA delle voci 9-12: casi limite e mutazioni sopravvissute alla prima tornata di test."""
import datetime
import json
import math
import os
from collections import Counter
from zoneinfo import ZoneInfo

import pytest

from drivenow.hamburg.signals import CyclePredictor, SignalHistory
from drivenow.network import demo_city
from drivenow.probe import ProbeLearner, Timing
from drivenow.signal_store import classifica
from drivenow.simulation import ARRIVAL_BLOCK, generate_arrivals

TZ = ZoneInfo("Europe/Berlin")
NO_HOLIDAYS = (set(), set())


# -- voce 9: arrivals ----------------------------------------------------------------------------

def test_arrival_blocks_have_their_own_streams_and_chunks_do_not_matter():
    net = demo_city()
    dt = 0.2
    whole = generate_arrivals(net, 600, dt, 7, 0.0, 2 * ARRIVAL_BLOCK)
    pieces = []
    for a, b in ((0, 130), (130, 600), (600, 777), (777, 1200)):
        pieces += generate_arrivals(net, 600, dt, 7, a, b, len(pieces))
    assert [(x.t, x.entry, x.route, x.vid) for x in whole] == [(x.t, x.entry, x.route, x.vid) for x in pieces]
    assert [x.vid for x in whole] == list(range(len(whole)))
    # The second block is not a copy of the first (each block has its own random stream).
    first = {(round(x.t / dt) % round(ARRIVAL_BLOCK / dt), x.entry) for x in whole if x.t <= ARRIVAL_BLOCK}
    second = {(round(x.t / dt) % round(ARRIVAL_BLOCK / dt), x.entry) for x in whole if x.t > ARRIVAL_BLOCK}
    assert first and second and first != second


def test_arrivals_with_no_demand_or_empty_interval():
    net = demo_city()
    assert generate_arrivals(net, 0, 0.2, 1, 0, 100) == []
    assert generate_arrivals(net, -5, 0.2, 1, 0, 100) == []
    assert generate_arrivals(net, 600, 0.2, 1, 100, 100) == []
    assert generate_arrivals(net, 600, 0.2, 1, 100, 50) == []


def test_equipped_out_of_range_penetration_is_clamped():
    from drivenow.simulation import equipped
    assert [equipped(1, 5, p) for p in (-1.0, 0.0)] == [False, False]
    assert [equipped(1, 5, p) for p in (1.0, 2.0)] == [True, True]
    assert equipped(1, 5, float("nan")) is False     # unknown quota: nobody follows


# -- voce 10: classifica ai confini -------------------------------------------------------------

def _at(h, m=0, s=0, day=16):
    return datetime.datetime(2026, 12, day, h, m, s, tzinfo=TZ).timestamp()


@pytest.mark.parametrize("h,m,s,band", [
    (5, 59, 59, "notte"), (6, 0, 0, "6-9"), (8, 59, 59, "6-9"), (9, 0, 0, "9-16"), (15, 59, 59, "9-16"),
    (16, 0, 0, "16-19"), (18, 59, 59, "16-19"), (19, 0, 0, "19-22"), (21, 59, 59, "19-22"), (22, 0, 0, "notte"),
    (0, 0, 0, "notte")])
def test_classifica_band_boundaries(h, m, s, band):
    assert classifica(_at(h, m, s), TZ, NO_HOLIDAYS)[0] == band


def test_classifica_kind_of_day_and_seconds_of_day():
    assert classifica(_at(10, day=16), TZ, NO_HOLIDAYS)[1] == "feriale"     # Wednesday
    assert classifica(_at(10, day=19), TZ, NO_HOLIDAYS)[1] == "sabato"
    assert classifica(_at(10, day=20), TZ, NO_HOLIDAYS)[1] == "festivo"     # Sunday
    assert classifica(_at(10, day=25), TZ, NO_HOLIDAYS)[1] == "festivo"     # Christmas
    assert classifica(_at(1, 2, 3), TZ, NO_HOLIDAYS)[3] == pytest.approx(3723)


# -- voce 11: the discarded cycles are counted once ---------------------------------------------

def test_discarded_cycles_are_not_counted_again_when_asked_later():
    rows = []
    for k in range(40):
        t0 = 1000 + k * 60
        rows += [(t0, 0, 2), (t0 + 10, 3, 1), (t0 + 35, 2, 1), (t0 + 38, 1, 1)]
    bad = 20
    rows = [r for r in rows if not (r[2] == 1 and 1000 + bad * 60 <= r[0] < 1000 + (bad + 1) * 60)]
    rows += [(1000 + bad * 60 + 5, 3, 1), (1000 + bad * 60 + 50, 4, 1), (1000 + bad * 60 + 52, 1, 1)]
    p = CyclePredictor(SignalHistory(rows), {1: 2}, lookback_cycles=10)
    for k in (22, 23, 24, 25, 26):    # five different cycles, each looking back over the bad one
        p.profile(1, 1000 + k * 60 + 5)
    assert p.discarded_cycles(1) == 1
    assert p.discarded_cycles(99) == 0


# -- voce 10: a damaged file never becomes a promised green --------------------------------------

def _file(tmp_path, text):
    p = tmp_path / "orari.json"
    p.write_text(text)
    return str(p)


def _entry(**kw):
    e = {"ciclo": 90, "fase": 10, "verde": 40, "livello": "confirmed", "osservazioni": 9, "giorno": 1}
    e.update(kw)
    return {"versione": 1, "orari": {"A": {"16-19": {"feriale": e}}}}


WED = datetime.datetime(2026, 12, 16, 16, 30, tzinfo=TZ).timestamp()


def _load(path):
    from drivenow.probe_memory import carica_orari
    return carica_orari(path, WED, TZ, NO_HOLIDAYS, lambda u: u)


def test_the_good_entry_loads(tmp_path):
    assert set(_load(_file(tmp_path, json.dumps(_entry())))) == {"A"}
    assert set(_load(_file(tmp_path, json.dumps(_entry(fase=-30))))) == {"A"}     # a phase is taken modulo the cycle


@pytest.mark.parametrize("bad", [
    {"ciclo": 0}, {"ciclo": -90}, {"ciclo": 0.5}, {"ciclo": 1e9}, {"ciclo": True}, {"ciclo": "x"}, {"ciclo": None},
    {"verde": 0}, {"verde": -3}, {"verde": 90}, {"verde": 500}, {"verde": "x"}, {"fase": "x"}, {"fase": None}])
def test_impossible_timings_are_not_loaded(tmp_path, bad):
    assert _load(_file(tmp_path, json.dumps(_entry(**bad)))) == {}


@pytest.mark.parametrize("field", ["ciclo", "verde", "fase"])
@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_numbers_are_not_loaded(tmp_path, field, token):
    text = json.dumps(_entry(**{field: 12345})).replace("12345", token)
    assert _load(_file(tmp_path, text)) == {}


@pytest.mark.parametrize("text", [
    "", "   ", "{", '{"versione":1,"orari":{"A"', "[1,2]", "null", '"x"', '{"versione":2,"orari":{}}',
    '{"versione":1}', '{"versione":1,"orari":null}', '{"versione":1,"orari":[1]}', '{"versione":1,"orari":"x"}',
    '{"versione":1,"orari":{"A":5}}', '{"versione":1,"orari":{"A":{"16-19":null}}}',
    '{"versione":1,"orari":{"A":{"16-19":{"feriale":[]}}}}', "\x00\xff"])
def test_corrupt_or_odd_files_give_nothing_and_do_not_crash(tmp_path, text):
    assert _load(_file(tmp_path, text)) == {}


def test_directory_instead_of_a_file_gives_nothing(tmp_path):
    assert _load(str(tmp_path)) == {}


def test_saving_over_a_damaged_file_starts_again(tmp_path):
    from drivenow.probe_memory import salva_orari
    from tests.test_probe import drive
    for text in ("{", "[]", '{"versione":1,"orari":[1]}', '{"versione":1,"orari":{"A":5}}'):
        path = _file(tmp_path, text)
        p = ProbeLearner()
        end = drive(p, anchor=WED, start=WED, minutes=30)
        assert salva_orari(p, path, lambda t: t, end, TZ, NO_HOLIDAYS) == 1
        assert json.loads(open(path).read())["orari"]["A"]["16-19"]["feriale"]["ciclo"] == 90


def test_the_server_does_not_import_probe_memory():
    import ast
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent / "drivenow"
    for f in root.rglob("*.py"):
        if f.name == "probe_memory.py":
            continue
        for node in ast.walk(ast.parse(f.read_text())):
            names = [a.name for a in node.names] if isinstance(node, (ast.Import, ast.ImportFrom)) else []
            if isinstance(node, ast.ImportFrom):
                names.append(node.module or "")
            assert not any("probe_memory" in n for n in names), f


def test_a_remembered_timing_needs_two_green_starts_to_be_confirmed():
    prior = Timing(cycle=90.0, anchor=1000.0, green=40.0, fit=0.0, level="suspected", onsets=9)
    now = 1000.0 + 90 * 12 + 30
    one = ProbeLearner()
    one.seed_timing("A", prior)
    one.onsets["A"] = [1000.0 + 90 * 11]
    assert one.green_windows("A", now, 120) is None          # default learner: suspected is not used
    two = ProbeLearner()
    two.seed_timing("A", prior)
    two.onsets["A"] = [1000.0 + 90 * 10, 1000.0 + 90 * 11]
    assert two.timing("A", now).level == "confirmed"
    old = ProbeLearner()                                      # two starts, but older than `recent`
    old.seed_timing("A", prior)
    old.onsets["A"] = [1000.0 + 90 * 2, 1000.0 + 90 * 3]
    assert old.green_windows("A", now, 120) is None


# -- voce 12: the safe windows age too ------------------------------------------------------------

def test_world_sure_windows_are_not_certain_beyond_five_seconds():
    from tests.test_feed_age import make_world
    w = make_world(delay=8.0)
    w._predict_full = lambda ds, real, horizon: ([(10.0, 35.0)], [(10.0, 20.0)])
    wins, _, status, sure, _, age = w._forecast(1, 5.0)
    assert status == "uncertain" and age == pytest.approx(8.0)
    assert wins == [(2.0, 27.0)] and sure == []   # beyond 5 s: shifted windows, none certain


def test_world_cache_does_not_mix_ages():
    from tests.test_feed_age import make_world
    w = make_world(delay=0.0)
    calls = Counter()
    base = w._predict_full

    def spy(ds, real, horizon):
        calls[horizon] += 1
        return base(ds, real, horizon)
    w._predict_full = spy
    w._forecast(1, 5.0)
    w._forecast(1, 5.0)
    assert calls[120] == 1                                   # the cache works at age 0
    w.feed_delay = 8.0
    wins, _, status, _, _, age = w._forecast(1, 5.0)
    assert age == pytest.approx(8.0) and status == "uncertain" and calls[128] == 1


# -- without SUMO: the programme streams, the age in the snapshot, a file of another version -------------

def test_hamburg_world_reads_program_ds_from_lanes_json(monkeypatch):
    import json as _json
    import os as _os

    from drivenow.hamburg import world as hw

    class Stop(Exception):
        pass

    def stop(self, *a, **k):
        raise Stop

    monkeypatch.setattr(hw.SumoWorld, "__init__", stop)     # everything before the SUMO start is read
    with pytest.raises(Stop):
        hw.HamburgWorld(scenario="willy-brandt")
    lanes = _json.load(open(_os.path.join(hw.scenario_dir("willy-brandt"), "lanes.json")))
    expected = {t["datastreams"]["primary_signal"]: t["datastreams"]["signal_program"]
                for t in lanes if "primary_signal" in t["datastreams"] and "signal_program" in t["datastreams"]}
    assert expected, "the recording has programme streams"
    # the predictor of the world is built before the SUMO start; get it through the failing constructor
    captured = {}
    orig = hw.CyclePredictor

    def spy(*a, **k):
        captured["program_ds"] = k.get("program_ds")
        return orig(*a, **k)

    monkeypatch.setattr(hw, "CyclePredictor", spy)
    with pytest.raises(Stop):
        hw.HamburgWorld(scenario="willy-brandt")
    assert captured["program_ds"] == expected


def test_snapshot_group_has_the_age_as_sixth_element(monkeypatch):
    from types import SimpleNamespace

    from drivenow.hamburg import world as hw
    from drivenow.network import SIGNAL
    from tests.test_feed_age import make_world

    w = make_world(delay=8.0)
    w.net = SimpleNamespace(nodes={"J": SimpleNamespace(kind=SIGNAL, id="J", group_of={"x": "1", "y": "probe:E"})})
    w.vehicles, w.t = {}, 5.0
    w.probe = ProbeLearner()
    w.history.code_at = lambda ds, real: 3
    monkeypatch.setattr(hw.SumoWorld, "snapshot", lambda self: {})
    snap = w.snapshot()
    g = snap["signals"]["J"]
    assert len(g["1"]) == 6 and g["1"][5] == 8 and g["1"][3] is False     # age 8 s, not certain
    probe_group = g.get("probe:E")
    assert probe_group is None or probe_group[5] is None                   # learnt from the cars: no age
    w0 = make_world(delay=0.0)
    w0.net, w0.vehicles, w0.t, w0.probe = w.net, {}, 5.0, ProbeLearner()
    w0.history.code_at = lambda ds, real: 3
    assert w0.snapshot()["signals"]["J"]["1"][5] == 0


def test_saving_over_a_file_of_another_version_is_refused_and_leaves_it_alone(tmp_path):
    from drivenow.probe_memory import salva_orari
    from tests.test_probe import drive
    text = '{"versione": 2, "orari": {"Z": 1}}'
    path = _file(tmp_path, text)
    p = ProbeLearner()
    end = drive(p, anchor=WED, start=WED, minutes=30)
    with pytest.raises(ValueError, match="versione"):
        salva_orari(p, path, lambda t: t, end, TZ, NO_HOLIDAYS)
    assert open(path).read() == text and os.listdir(tmp_path) == [os.path.basename(path)]


# -- voce 10 (giro 2): a number as text, a boolean phase and an infinite observation count -------

@pytest.mark.parametrize("bad", [{"ciclo": "90"}, {"verde": "40"}, {"fase": "10"}, {"fase": True}, {"fase": False}])
def test_text_and_boolean_values_are_not_loaded(tmp_path, bad):
    assert _load(_file(tmp_path, json.dumps(_entry(**bad)))) == {}


@pytest.mark.parametrize("token", ["Infinity", "-Infinity", "NaN"])
def test_infinite_observation_count_does_not_stop_the_tool(tmp_path, token):
    text = json.dumps(_entry(osservazioni=12345)).replace("12345", token)
    _load(_file(tmp_path, text))     # must not raise (OverflowError / ValueError); the entry may or may not load
