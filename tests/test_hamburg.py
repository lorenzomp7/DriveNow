import json
import os

import pytest

from drivenow.hamburg.signals import GREEN, CyclePredictor, SignalHistory, valid_cycle

DATA_ROOT = os.path.join(os.path.dirname(__file__), "..", "data", "hamburg")
SCENARIOS = [s for s in ("willy-brandt", "gaertnerstrasse") if os.path.exists(os.path.join(DATA_ROOT, s, "routes.rou.xml"))]


def synthetic(cycles=30, C=60, green=(10, 35), jitter=None):
    """Signal 1 green from second 10 to 35 of every 60 s cycle; stream 2 marks cycle starts."""
    rows = []
    for k in range(cycles):
        t0 = 1000 + k * C
        g0, g1 = green
        if jitter and k % 2:
            g1 += jitter
        rows += [(t0, 0, 2), (t0 + g0, 3, 1), (t0 + g1, 2, 1), (t0 + g1 + 3, 1, 1)]
    return SignalHistory(rows)


def test_history_state_and_oracle_windows():
    h = synthetic()
    assert h.code_at(1, 1000 + 20) == 3
    assert h.code_at(1, 1000 + 40) == 1
    w = h.green_windows(1, 1000 + 5, 120)
    assert w[0] == (5, 30)
    assert w[1] == (65, 90)


def test_predictor_learns_fixed_cycle():
    h = synthetic()
    p = CyclePredictor(h, {1: 2}, lookback_cycles=10, threshold=0.8)
    t = 1000 + 25 * 60 + 5  # 5 s into a cycle, using only the past
    w = p.green_windows(1, t, 120)
    assert w[0] == pytest.approx((5, 30))
    assert w[1] == pytest.approx((65, 90))


def test_predictor_is_cautious_when_green_varies():
    # Every other cycle the green lasts 15 s longer: the extra part is only 50% likely.
    h = synthetic(jitter=15)
    p = CyclePredictor(h, {1: 2}, lookback_cycles=10, threshold=0.8)
    t = 1000 + 26 * 60 + 5
    w = p.green_windows(1, t, 60)
    assert w[0][1] == pytest.approx(30)  # the certain part only


def test_predictor_without_history_gives_no_forecast():
    h = SignalHistory([(1000, 3, 1)])
    assert CyclePredictor(h, {1: 2}).green_windows(1, 1010, 60) is None


def test_predictor_infers_cycle_when_feed_is_missing():
    # Same fixed cycle, but the cycle-second stream (2) stops after cycle 5.
    h = synthetic()
    rows = [(t, c, ds) for ds in h.times for t, c in zip(h.times[ds], h.codes[ds]) if ds == 1 or t < 1000 + 5 * 60]
    h = SignalHistory(rows)
    p = CyclePredictor(h, {1: 2}, lookback_cycles=10)
    t = 1000 + 25 * 60 + 5
    w = p.green_windows(1, t, 120)
    assert w[0] == pytest.approx((5, 30), abs=1)
    assert w[1] == pytest.approx((65, 90), abs=1)


def test_predictor_without_cycle_uses_green_share():
    # A main road that turns red only twice in 40 minutes: no cycle, mostly green.
    rows = [(0, 3, 1), (900, 1, 1), (915, 3, 1), (1800, 1, 1), (1812, 3, 1)]
    p = CyclePredictor(SignalHistory(rows), {}, threshold=0.8)
    w = p.green_windows(1, 2400, 60)
    assert w == [(0.0, 61.0)]


# -- N°11: cycles with impossible colour sequences are left out ---------------------------

@pytest.mark.parametrize("changes, ok", [
    ([(0, 1), (10, 4), (12, 3), (40, 2), (43, 1)], True),             # red, red-amber, green, amber, red
    ([(0, 1), (10, 4), (12, 6), (40, 2), (43, 1)], True),             # 6 counts as green
    ([(0, 1), (10, 3), (40, 2), (43, 1)], True),                      # red straight to green (as in the recordings)
    ([(0, 1), (10, 4), (20, 3), (40, 2), (43, 1)], True),             # red-amber of exactly 10 s
    ([(0, 3), (30, 2), (33, 1), (60, 4)], True),                      # a cycle can start anywhere
    ([(0, 3)], True),
    ([(0, 1), (10, 2)], False),                                       # red -> amber
    ([(0, 2), (3, 3)], False),                                        # amber -> green
    ([(0, 2), (3, 4)], False),                                        # amber -> red-amber
    ([(0, 3), (30, 4)], False),                                       # green -> red-amber
    ([(0, 4), (2, 1)], False),                                        # red-amber -> red
    ([(0, 4), (2, 2)], False),                                        # red-amber -> amber
    ([(0, 1), (10, 4), (21, 3), (40, 2), (43, 1)], False),            # red-amber 11 s
    ([(0, 1), (10, 3), (40, 2), (51, 1)], False),                     # amber after green 11 s
    ([(0, 1), (10, 0), (20, 3)], False),                              # dark
    ([(0, 1), (10, 9), (20, 3)], False),                              # unknown
    ([(0, 1), (10, 5), (20, 3)], False),                              # flashing amber
    ([(0, 9), (10, 3)], False),                                       # unknown at the start
    ([], False),
])
def test_valid_cycle(changes, ok):
    assert valid_cycle(changes) is ok


def test_valid_cycle_edges_count_as_lower_bounds():
    # The last state's length is only known up to the end of the window.
    assert valid_cycle([(0, 3), (30, 2)], end=50) is False       # amber already 20 s
    assert valid_cycle([(0, 3), (30, 2)], end=38) is True
    assert valid_cycle([(0, 3), (30, 2)]) is True                # no end given: nothing to say


def test_profile_skips_invalid_cycles_and_counts_them():
    rows = []
    for k in range(30):
        t0 = 1000 + k * 60
        rows += [(t0, 0, 2), (t0 + 10, 3, 1), (t0 + 35, 2, 1), (t0 + 38, 1, 1)]
    # Cycle 20 goes green -> red-amber -> red: impossible. The state is green most of it.
    bad = 20
    rows = [r for r in rows if not (r[2] == 1 and 1000 + bad * 60 <= r[0] < 1000 + (bad + 1) * 60)]
    rows += [(1000 + bad * 60 + 5, 3, 1), (1000 + bad * 60 + 50, 4, 1), (1000 + bad * 60 + 52, 1, 1)]
    h = SignalHistory(rows)
    t = 1000 + 25 * 60 + 5
    checked = CyclePredictor(h, {1: 2}, lookback_cycles=10)
    plain = CyclePredictor(h, {1: 2}, lookback_cycles=10, validate_cycles=False)
    only_good = SignalHistory([r for r in rows if not (r[2] == 1 and 1000 + bad * 60 <= r[0] < 1000 + (bad + 1) * 60)]
                              + [(1000 + bad * 60 + 10, 3, 1), (1000 + bad * 60 + 35, 2, 1), (1000 + bad * 60 + 38, 1, 1)])
    good = CyclePredictor(only_good, {1: 2}, lookback_cycles=10)
    prof_checked = checked.profile(1, t)[1]
    assert checked.discarded_cycles(1) == 1
    assert plain.profile(1, t)[1] != prof_checked
    assert plain.discarded_cycles(1) == 0
    # The same profile as the one built from valid cycles alone.
    assert prof_checked == good.profile(1, t)[1]
    assert prof_checked[10:35] == [1.0] * 25


def test_cluster_method_also_skips_invalid_cycles():
    rows = []
    for k in range(30):
        t0 = 1000 + k * 60
        rows += [(t0, 0, 2), (t0 + 10, 3, 1), (t0 + 35, 2, 1), (t0 + 38, 1, 1)]
    h = SignalHistory(rows + [(1000 + 20 * 60 + 40, 4, 1), (1000 + 20 * 60 + 41, 1, 1)])
    p = CyclePredictor(h, {1: 2}, lookback_cycles=10, method="cluster")
    p.green_windows(1, 1000 + 25 * 60 + 5, 60)
    assert p.discarded_cycles(1) >= 1


def test_all_cycles_invalid_gives_no_forecast_never_green():
    rows = []
    for k in range(30):
        t0 = 1000 + k * 60
        rows += [(t0, 0, 2), (t0 + 10, 3, 1), (t0 + 20, 4, 1)]   # green -> red-amber every cycle
    p = CyclePredictor(SignalHistory(rows), {1: 2}, lookback_cycles=10)
    assert p.green_windows(1, 1000 + 25 * 60 + 5, 60) is None
    assert p.discarded_cycles(1) > 0


# -- N°10: the cycles are kept apart by the signal programme, when the feed gives it ------------

def with_programs(split=15, cycles=30):
    """Signal 1 turns green at 10-35 s under programme 1 (cycles before ``split``) and at 20-45 s under programme 2."""
    rows = [(1000, 1, 3), (1000 + split * 60, 2, 3)]
    for k in range(cycles):
        t0 = 1000 + k * 60
        g0, g1 = (10, 35) if k < split else (20, 45)
        rows += [(t0, 0, 2), (t0 + g0, 3, 1), (t0 + g1, 2, 1), (t0 + g1 + 3, 1, 1)]
    return SignalHistory(rows)


def test_program_ds_splits_the_cycles_by_programme():
    h = with_programs()
    t = 1000 + 25 * 60 + 5
    mixed = CyclePredictor(h, {1: 2}, lookback_cycles=20).profile(1, t)[1]
    split = CyclePredictor(h, {1: 2}, lookback_cycles=20, program_ds={1: 3}).profile(1, t)[1]
    assert split[20:45] == [1.0] * 25 and split[:20] == [0.0] * 20      # programme 2 only
    assert mixed != split and 0.0 < mixed[12] < 1.0                     # the old programme blurred the profile
    # The cluster method takes the programme into account too.
    c = CyclePredictor(h, {1: 2}, lookback_cycles=20, program_ds={1: 3}, method="cluster")
    assert c.green_windows(1, t, 60)[0] == pytest.approx((15, 40))


def test_program_ds_without_data_changes_nothing():
    h = synthetic()
    t = 1000 + 25 * 60 + 5
    plain = CyclePredictor(h, {1: 2}, lookback_cycles=10)
    keyed = CyclePredictor(h, {1: 2}, lookback_cycles=10, program_ds={1: 99})   # a programme stream nobody recorded
    assert plain.profile(1, t)[1] == keyed.profile(1, t)[1]
    assert plain.green_windows(1, t, 120) == keyed.green_windows(1, t, 120)


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_built_files_are_consistent(scenario):
    data = os.path.join(DATA_ROOT, scenario)
    links = json.load(open(os.path.join(data, "links.json")))
    lanes = json.load(open(os.path.join(data, "lanes.json")))
    known = {t["datastreams"].get("primary_signal") for t in lanes}
    assert links and all(v["ds"] in known for v in links.values() if v["ds"])
    h = SignalHistory.load(os.path.join(data, "signals.csv.gz"))
    scen = json.load(open(os.path.join(data, "scenario.json")))
    used = {v["ds"] for v in links.values() if v["ds"]}
    with_data = [ds for ds in used if ds in h]
    assert len(with_data) >= 0.8 * len(used)
    # Most signals change during the first minutes of the test hour (some only on demand).
    changing = [ds for ds in with_data if h.changes(ds, scen["start"], scen["start"] + 600)]
    assert len(changing) >= 0.5 * len(with_data)


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_sumo_runs_the_recorded_lights(scenario):
    pytest.importorskip("traci")
    from drivenow.hamburg.world import SUMO_CHAR, HamburgWorld

    try:
        w = HamburgWorld(scenario=scenario, penetration=1.0, label="hh_test_" + scenario)
    except RuntimeError as exc:
        pytest.skip(str(exc))
    try:
        for _ in range(int(90 / w.dt)):
            w.step()
        checked = 0
        for key, rec in w.links.items():
            if rec["how"] != "direct" or rec["ds"] not in w.history:
                continue  # links without recorded data follow SUMO's own programme
            tls, idx = key.split("|")
            state = w.conn.trafficlight.getRedYellowGreenState(tls)[int(idx)]
            expected = SUMO_CHAR.get(w.history.code_at(rec["ds"], w.T0 + w.t), "O")
            assert state == expected, (key, state, expected)
            checked += 1
        assert checked >= 10
        snap = w.snapshot()
        assert snap["vehicles"] and snap["signals"]
        assert any(row[11] == "signal" for row in snap["vehicles"])
        # N°2: every group carries the live quality of its forecast (None until it is known).
        for groups in snap["signals"].values():
            for g in groups.values():
                assert len(g) == 6
                assert g[4] is None or 0.0 <= g[4] <= 1.0
                assert g[5] is None or g[5] >= 0
        # The advice's source: (windows, group, certain, quality, sure windows), or None if hidden.
        seen = 0
        for e in list(w.edge_ds)[:20]:
            sig = w._windows(e, None, w.t)
            if sig is None:
                continue
            seen += 1
            assert len(sig) == 5
            q = sig[3]
            if q is not None:
                assert q >= w.quality_monitor.minimum
                assert sig[2] == (q >= w.quality_monitor.certain_at)
            else:
                assert sig[2] is False
        assert seen
        assert sum(w.forecast_calls.values()) > 0
    finally:
        w.close()


def test_road_events_read_for_willy_brandt_in_the_simulation():
    # The police messages and city roadworks read on 23 Nov 2026 (road_events.json), applied
    # as they were then: lanes and streets closed in SUMO; known to the advice or not.
    pytest.importorskip("traci")
    from drivenow.hamburg.world import HamburgWorld
    w = HamburgWorld(scenario="willy-brandt", penetration=0.5, label="hh_events_aware", road_events="aware")
    try:
        names = {w.net.edges[e].name for ev in w.road_events for e in ev.edges}
        assert "Willy-Brandt-Straße" in names and "Repsoldstraße" in names
        assert "Spaldingstraße" not in names                 # only Mo-Fr 10-16: not in force when read
        assert w.clock0 and w.advisor.blocked_fn is not None
        closed = [e for ev in w.road_events if ev.blocked for e in ev.edges]
        assert closed and all(e in w._closed_edges for e in closed)
        lane = next(ev for ev in w.road_events if ev.lanes_closed and "Willy-Brandt" in ev.text)
        e = lane.edges[0]
        assert "passenger" in w.conn.lane.getDisallowed(e + "_0")      # the right lane is shut
        assert "passenger" not in w.conn.lane.getDisallowed(e + "_1")  # the others stay open
        for _ in range(100):
            w.step()
    finally:
        w.close()
    u = HamburgWorld(scenario="willy-brandt", penetration=0.5, label="hh_events_unaware", road_events="unaware")
    try:
        assert u.road_events and u.advisor.blocked_fn is None and u._closed_edges
    finally:
        u.close()


def test_open_street_data_in_the_hamburg_simulation():
    # public_data.json (read 23 Nov 2026): official limits at the recorded hour, zebra crossings,
    # and the traffic file built from the 2019 volumes.
    pytest.importorskip("traci")
    from drivenow.hamburg.world import HamburgWorld
    w = HamburgWorld(scenario="gaertnerstrasse", penetration=0.5, label="hh_public", official_limits=True,
                     crossings=True, demand="dtv")
    try:
        assert w.official_limits and w.crossings and w.advisor.crossings_fn is not None
        e, kmh = next((e, k) for e, k in w.official_limits.items() if k == 30)
        assert w.net.edges[e].speed == pytest.approx(30 / 3.6)
        assert w.conn.lane.getMaxSpeed(e + "_0") == pytest.approx(30 / 3.6)
        assert w._route_file.endswith("routes_dtv.rou.xml")
        for _ in range(50):
            w.step()
    finally:
        w.close()
    plain = HamburgWorld(scenario="gaertnerstrasse", penetration=0.5, label="hh_plain")
    try:
        assert not plain.official_limits and plain.advisor.crossings_fn is None
        assert plain._route_file.endswith("routes.rou.xml")
    finally:
        plain.close()


def test_willy_brandt_advice_never_looks_past_a_light_without_data():
    # N°1: a light without data (no forecast, not learned yet) may be red: no advice may be
    # given for a light beyond it.
    pytest.importorskip("traci")
    from drivenow.hamburg.world import HamburgWorld

    try:
        w = HamburgWorld(scenario="willy-brandt", penetration=1.0, label="hh_unknown")
    except RuntimeError as exc:
        pytest.skip(str(exc))
    try:
        for _ in range(int(90 / w.dt)):
            w.step()
        occ = w.occupancy()
        seen_unknown = 0
        for veh in w.vehicles.values():
            if not veh.route:
                continue
            controls, _ = w.advisor.controls_ahead(veh.route, veh.idx, veh.pos, w.t, occ, veh.v)
            kinds = [c.kind for c in controls]
            if "unknown" in kinds:
                seen_unknown += 1
                assert "signal" not in kinds[kinds.index("unknown"):], kinds
            adv, nc = veh.advice, veh.next_control
            if adv is not None and nc is not None and nc.kind == "unknown":
                # The nearest light has no data: no green advice at all.
                assert adv.kind not in ("go", "slow", "stop"), adv
                assert any(n.startswith("unknown:") for n in adv.notes)
        assert seen_unknown > 0
        # N°37: Hamburg's statistical forecast is flagged as a forecast ([5]); the oracle is not.
        sig = next(s for e in w.edge_ds if (s := w._windows(e, None, w.t)) is not None)
        assert len(sig) == 6 and sig[5] is True and sig[2] is True
        w.forecast = "oracle"
        w._wcache.clear()
        sig = next(s for e in w.edge_ds if (s := w._windows(e, None, w.t)) is not None)
        assert len(sig) == 2
        w.forecast = "predict"
        w._wcache.clear()
        w.advisor.unknown_lights = "ignore"
        for veh in w.vehicles.values():
            if veh.route:
                controls, _ = w.advisor.controls_ahead(veh.route, veh.idx, veh.pos, w.t, occ, veh.v)
                assert all(c.kind != "unknown" for c in controls)
    finally:
        w.close()


# -- N°2: quality of the forecast measured live ---------------------------------

def plan_change(before=25, after=10, C=60, a=(5, 40), b=(40, 55)):
    """``before`` cycles with green ``a``, then ``after`` cycles with green ``b``."""
    rows = []
    for k in range(before + after):
        t0 = 1000 + k * C
        g0, g1 = a if k < before else b
        rows += [(t0, 0, 2), (t0 + g0, 3, 1), (t0 + g1, 2, 1), (t0 + g1 + 3, 1, 1)]
    return SignalHistory(rows), 1000 + before * C


def test_quality_is_high_for_a_steady_cycle():
    from drivenow.hamburg.signals import QualityMonitor
    h = synthetic()
    p = CyclePredictor(h, {1: 2}, lookback_cycles=10, threshold=0.8)
    m = QualityMonitor(h, p.green_windows)
    q = m.quality(1, 1000 + 25 * 60)
    assert q is not None and q >= 0.95
    assert m.status(q) == "certain"


def test_quality_drops_after_a_plan_change_and_the_light_is_hidden():
    from drivenow.hamburg.signals import QualityMonitor
    h, tc = plan_change()
    p = CyclePredictor(h, {1: 2}, lookback_cycles=20, threshold=0.8)
    m = QualityMonitor(h, p.green_windows)
    assert m.status(m.quality(1, tc - 1)) == "certain"
    hidden_at = next((t for t in range(tc, tc + 121) if m.status(m.quality(1, t)) == "hidden"), None)
    assert hidden_at is not None, "the quality never fell below 0.5 within 120 s of the plan change"
    # A source that hides the light: the advisor no longer has a signal control for it.
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city
    net = demo_city()

    def windows(edge, nxt, t):
        if edge != "W0>J00":
            return None
        q = m.quality(1, hidden_at)
        if m.status(q) == "hidden":
            return None
        return p.green_windows(1, hidden_at, 120), "1", m.status(q) == "certain", q, None

    adv = Advisor(net, windows_fn=windows)
    controls, _ = adv.controls_ahead(["W0>J00", "J00>J10"], 0, 0.0, 0.0, {}, 50 / 3.6)
    assert not [c for c in controls if c.kind == "signal" and c.node == "J00"]


def test_quality_skips_unknown_states_and_needs_enough_samples():
    from drivenow.hamburg.signals import QualityMonitor
    h = synthetic()
    p = CyclePredictor(h, {1: 2}, lookback_cycles=10, threshold=0.8)
    t = 1000 + 25 * 60
    # Forecasts only for the last 30 s: too few samples to judge.
    m = QualityMonitor(h, lambda ds, s, hz: p.green_windows(ds, s, hz) if s >= t - 30 else None)
    assert m.quality(1, t) is None
    assert m.status(None) == "uncertain"
    # A signal whose state is unknown (code 9) the whole time: nothing to compare with.
    rows = [(1000 + k * 60, 0, 2) for k in range(30)] + [(1000, 9, 1)]
    h9 = SignalHistory(rows)
    m9 = QualityMonitor(h9, lambda ds, s, hz: [(0.0, 3.0)])
    assert m9.quality(1, t) is None


def test_quality_uses_only_the_past():
    from drivenow.hamburg.signals import QualityMonitor
    h, tc = plan_change()
    t = tc + 50
    past = SignalHistory([(tt, c, ds) for ds in h.times for tt, c in zip(h.times[ds], h.codes[ds]) if tt <= t])
    full = QualityMonitor(h, CyclePredictor(h, {1: 2}).green_windows).quality(1, t)
    trunc = QualityMonitor(past, CyclePredictor(past, {1: 2}).green_windows).quality(1, t)
    assert full == trunc


def test_quality_is_incremental_and_restarts_when_time_goes_back():
    from drivenow.hamburg.signals import QualityMonitor
    h, tc = plan_change()
    p = CyclePredictor(h, {1: 2})
    m = QualityMonitor(h, p.green_windows)
    seq = [m.quality(1, t) for t in range(tc - 10, tc + 60, 7)]
    fresh = [QualityMonitor(h, p.green_windows).quality(1, t) for t in range(tc - 10, tc + 60, 7)]
    assert seq == fresh
    assert m.quality(1, tc - 200) == QualityMonitor(h, p.green_windows).quality(1, tc - 200)


def test_stalled_feed_makes_the_quality_invalid():
    # As PrioBike: data more than 10 minutes old make the quality invalid and the
    # forecast is withdrawn. Judged on the whole feed (every stream), not one signal.
    from drivenow.hamburg.signals import QualityMonitor
    h = synthetic()
    last = max(max(ts) for ts in h.times.values())
    p = CyclePredictor(h, {1: 2}, lookback_cycles=10, threshold=0.8)
    m = QualityMonitor(h, p.green_windows)
    assert h.last_update(last + 5) == last and h.last_update(999) is None
    assert not m.stale(last + 600) and m.stale(last + 601)
    assert m.status(m.quality(1, last + 500)) == "certain"
    # Seconds of a stale feed are not compared: soon nothing is left to judge on.
    assert m.quality(1, last + 601 + 120) is None


def test_a_long_red_is_not_a_stalled_feed():
    # Signal 1 stays red for 20 minutes while stream 2 keeps reporting: the feed is alive.
    rows = []
    for k in range(50):
        t0 = 1000 + k * 60
        rows.append((t0, 0, 2))
        if k < 25:
            rows += [(t0 + 10, 3, 1), (t0 + 35, 2, 1), (t0 + 38, 1, 1)]
    h = SignalHistory(rows)
    from drivenow.hamburg.signals import QualityMonitor
    m = QualityMonitor(h, CyclePredictor(h, {1: 2}).green_windows)
    t = 1000 + 45 * 60
    assert not m.stale(t)
    assert m.quality(1, t) is not None


def test_world_withdraws_the_forecast_while_the_recorded_feed_is_stalled():
    # Gärtnerstraße's recording has no row at all from 314 s to 1550 s after the start.
    from drivenow.hamburg.world import HamburgWorld
    pytest.importorskip("traci")
    try:
        w = HamburgWorld(scenario="gaertnerstrasse", penetration=0.5, label="hh_stale")
    except RuntimeError as exc:
        pytest.skip(str(exc))
    try:
        edges = [e for e, ds in w.edge_ds.items() if ds in w.history]
        assert edges
        assert all(w._windows(e, None, 1200.0) is None for e in edges)
        assert all(w._forecast(w.edge_ds[e], 1200.0)[2] == "hidden" for e in edges)
        assert any(w._windows(e, None, 200.0) is not None for e in edges)
    finally:
        w.close()


# -- N°36: certain / probable / uncertain seconds ---------------------------------

def extended(cycles=30, C=60):
    """Green 10-35 every cycle, stretched to 50 in four cycles out of five."""
    rows = []
    for k in range(cycles):
        t0 = 1000 + k * C
        g1 = 50 if k % 5 else 35
        rows += [(t0, 0, 2), (t0 + 10, 3, 1), (t0 + g1, 2, 1), (t0 + g1 + 3, 1, 1)]
    return SignalHistory(rows)


@pytest.mark.parametrize("kw,t,expected", [
    ({}, 1000 + 25 * 60 + 5, [(5.0, 30.0), (65.0, 90.0)]),
    ({}, 1000 + 26 * 60 + 20, [(0.0, 15.0), (50.0, 75.0), (110.0, 121.0)]),
    ({}, 1000 + 26 * 60 + 33, [(0.0, 2.0), (37.0, 62.0), (97.0, 121.0)]),
    ({}, 1000 + 27 * 60 + 50, [(20.0, 45.0), (80.0, 105.0)]),
    ({"jitter": 15}, 1000 + 26 * 60 + 20, [(0.0, 30.0), (50.0, 75.0), (110.0, 121.0)]),
    ({"jitter": 15}, 1000 + 26 * 60 + 33, [(0.0, 17.0), (37.0, 62.0), (97.0, 121.0)]),
])
def test_green_windows_unchanged_by_refactor(kw, t, expected):
    p = CyclePredictor(synthetic(**kw), {1: 2}, lookback_cycles=10)
    assert p.green_windows(1, t, 120) == expected


def test_green_windows_unchanged_without_a_cycle():
    rows = [(0, 3, 1), (900, 1, 1), (915, 3, 1), (1800, 1, 1), (1812, 3, 1)]
    p = CyclePredictor(SignalHistory(rows), {})
    assert p.green_windows(1, 2400, 60) == [(0.0, 61.0)]
    assert p.green_windows(1, 1805, 60) == [(1.0, 61.0)]


def test_classes_split_certain_and_probable():
    from drivenow.hamburg.signals import merge_classes
    p = CyclePredictor(extended(), {1: 2}, lookback_cycles=10)
    t = 1000 + 26 * 60 + 5
    cls = p.classed_windows(1, t, 120)
    assert cls == [(5.0, 30.0, "certain"), (30.0, 45.0, "probable"),
                   (65.0, 90.0, "certain"), (90.0, 105.0, "probable")]
    windows, sure = merge_classes(cls)
    assert windows == [(5.0, 45.0), (65.0, 105.0)]
    assert sure == [(5.0, 30.0), (65.0, 90.0)]
    # Without probable stretches there is nothing apart to keep.
    assert merge_classes([(5.0, 30.0, "certain")]) == ([(5.0, 30.0)], None)


def test_unsure_band_is_never_green():
    # The stretch is green one cycle out of two (p = 0.5): never counted, not even
    # to stretch a green that is running now.
    p = CyclePredictor(synthetic(jitter=15), {1: 2}, lookback_cycles=10)
    for t in (1000 + 26 * 60 + 5, 1000 + 27 * 60 + 33):
        for a, b, _ in p.classed_windows(1, t, 120):
            for k in range(int(a), int(b)):
                s = int((t + k - 1000) % 60)
                assert not 35 <= s < 50, (t, a, b)
    assert p.classed_windows(1, 1000 + 27 * 60 + 33, 120)[0] == (0.0, 2.0, "certain")


def test_classes_use_only_the_past():
    h = extended()
    t = 1000 + 26 * 60 + 5
    past = SignalHistory([(tt, c, ds) for ds in h.times for tt, c in zip(h.times[ds], h.codes[ds]) if tt <= t])
    assert CyclePredictor(h, {1: 2}).classed_windows(1, t, 120) == CyclePredictor(past, {1: 2}).classed_windows(1, t, 120)


def test_world_with_classes_gives_sure_windows_inside_the_windows():
    pytest.importorskip("traci")
    from drivenow.glosa import intersect_windows
    from drivenow.hamburg.world import HamburgWorld
    try:
        w = HamburgWorld(scenario="willy-brandt", penetration=1.0, label="hh_classes", classes=True)
    except RuntimeError as exc:
        pytest.skip(str(exc))
    try:
        for _ in range(int(30 / w.dt)):
            w.step()
        sigs = [w._windows(e, None, w.t) for e in w.edge_ds]
        sigs = [s for s in sigs if s is not None]
        assert sigs
        for s in sigs:
            assert len(s) == 5
            if s[4] is not None:   # the certain part lies inside the windows
                assert intersect_windows(s[0], s[4]) == sorted(s[4])
    finally:
        w.close()


def test_world_hides_a_light_whose_quality_is_too_low():
    # N°2 in the real world: with a minimum no quality can reach, every light with a
    # known quality gives no windows to the advice, and the map shows no countdown.
    pytest.importorskip("traci")
    from drivenow.hamburg.world import HamburgWorld
    try:
        w = HamburgWorld(scenario="gaertnerstrasse", penetration=0.5, label="hh_hidden", quality_min=1.01)
    except RuntimeError as exc:
        pytest.skip(str(exc))
    try:
        for _ in range(int(10 / w.dt)):
            w.step()
        real = w.T0 + w.t
        hidden = 0
        for e, ds in w.edge_ds.items():
            if ds not in w.history or w.predictor.green_windows(ds, real, 120) is None:
                continue
            if w.quality_monitor.quality(ds, real) is None:
                continue
            assert w._windows(e, None, w.t) is None
            hidden += 1
        assert hidden > 0 and w.forecast_calls["hidden"] >= hidden
        groups = [(ds_s, g) for gs in w.snapshot()["signals"].values() for ds_s, g in gs.items()
                  if not ds_s.startswith("probe:")]
        shown = [g for _, g in groups if g[4] is not None]
        assert shown
        for g in shown:
            assert g[1] is None and g[2] is None and g[3] is False
    finally:
        w.close()


def test_oracle_has_no_quality_monitor():
    pytest.importorskip("traci")
    from drivenow.hamburg.world import HamburgWorld
    try:
        w = HamburgWorld(scenario="gaertnerstrasse", penetration=0.5, label="hh_oracle", forecast="oracle")
    except RuntimeError as exc:
        pytest.skip(str(exc))
    try:
        assert w.quality_monitor is None
        for _ in range(int(5 / w.dt)):
            w.step()
        sigs = [w._windows(e, None, w.t) for e in w.edge_ds]
        sigs = [s for s in sigs if s is not None]
        assert sigs
        for s in sigs:
            assert s[2] is True and s[3] is None
        for gs in w.snapshot()["signals"].values():
            for ds_s, g in gs.items():
                if not ds_s.startswith("probe:"):
                    assert g[3] is True and g[4] is None
    finally:
        w.close()


# -- N°3: forecast from the group of similar cycles -------------------------------

def programmes(pattern="AAB", cycles=30, C=60, A=(10, 30), B=(10, 55)):
    rows = []
    for k in range(cycles):
        t0 = 1000 + k * C
        g0, g1 = A if pattern[k % len(pattern)] == "A" else B
        rows += [(t0, 0, 2), (t0 + g0, 3, 1), (t0 + g1, 2, 1), (t0 + g1 + 3, 1, 1)]
    return SignalHistory(rows)


def test_cluster_method_is_checked():
    with pytest.raises(ValueError):
        CyclePredictor(synthetic(), {1: 2}, method="magic")


def test_cluster_picks_the_running_programme():
    h = programmes("AAB")
    tB = 1000 + 26 * 60 + 35          # cycle 26 runs programme B (26 % 3 == 2), 35 s in
    cl = CyclePredictor(h, {1: 2}, method="cluster")
    pr = CyclePredictor(h, {1: 2}, method="profile")
    assert cl.green_windows(1, tB, 120)[0] == pytest.approx((0, 20))
    assert pr.green_windows(1, tB, 120)[0][1] <= 1
    tA = 1000 + 24 * 60 + 32          # cycle 24 runs programme A, already amber
    w = cl.green_windows(1, tA, 120)
    assert w[0][0] == pytest.approx(38)   # red until the next cycle's green


def test_cluster_next_cycle_uses_largest_or_profile():
    h = programmes("ABB")                 # B is the larger group, but only 2/3 of the cycles
    t = 1000 + 24 * 60 + 5                # cycle 24 is A (24 % 3 == 0)
    largest = CyclePredictor(h, {1: 2}, method="cluster", cluster_later="largest").green_windows(1, t, 120)
    profile = CyclePredictor(h, {1: 2}, method="cluster", cluster_later="profile").green_windows(1, t, 120)
    nxt = lambda w: next(b for a, b in w if a > 55)
    assert nxt(largest) == pytest.approx(55 + 55)     # next cycle: B's long green
    assert nxt(profile) == pytest.approx(55 + 30)     # next cycle: only the green every cycle shares
    with pytest.raises(ValueError):
        CyclePredictor(h, {1: 2}, method="cluster", cluster_later="magic")


def test_cluster_equals_profile_for_a_fixed_cycle():
    h = synthetic()
    for t in (1000 + 25 * 60 + 5, 1000 + 26 * 60 + 20, 1000 + 26 * 60 + 33):
        assert CyclePredictor(h, {1: 2}, method="cluster").green_windows(1, t, 120) == \
            CyclePredictor(h, {1: 2}).green_windows(1, t, 120)


def test_cluster_uses_only_the_past():
    h = programmes("AAB")
    for t in (1000 + 26 * 60 + 35, 1000 + 24 * 60 + 32):
        past = SignalHistory([(tt, c, ds) for ds in h.times for tt, c in zip(h.times[ds], h.codes[ds]) if tt <= t])
        for classes in (False, True):
            full = CyclePredictor(h, {1: 2}, method="cluster")
            trunc = CyclePredictor(past, {1: 2}, method="cluster")
            if classes:
                assert full.classed_windows(1, t, 120) == trunc.classed_windows(1, t, 120)
            else:
                assert full.green_windows(1, t, 120) == trunc.green_windows(1, t, 120)


def test_no_forecast_before_the_signal_has_any_record():
    # The cycle stream runs, but the signal itself first reports only later: before that
    # nothing is known about it, which is not the same as "never green".
    h = synthetic()
    rows = [(t, c, ds) for ds in h.times for t, c in zip(h.times[ds], h.codes[ds]) if ds == 2 or t >= 1000 + 20 * 60]
    p = CyclePredictor(SignalHistory(rows), {1: 2})
    assert p.green_windows(1, 1000 + 10 * 60 + 5, 120) is None


def test_offline_accuracy_leaves_out_moments_of_a_stalled_feed():
    # Gärtnerstraße's recording is silent from 314 s to 1550 s: from 914 s the world
    # withdraws every forecast, and the offline measure leaves those moments out too.
    import importlib.util
    path = os.path.join(os.path.dirname(__file__), "..", "tools", "forecast_accuracy.py")
    spec = importlib.util.spec_from_file_location("forecast_accuracy", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    res = mod.main(["--scenario", "gaertnerstrasse", "--minutes", "25", "--stride", "500",
                    "--predictor", "profile", "--classes", "off"])
    v = res["variants"][0]
    n = len(res["signals"])
    assert v["stale_moments"] > 0 and v["stale_moments"] <= n      # the origin at 1000 s
    assert v["moments"] + v["stale_moments"] <= 3 * n


def test_hamburg_sumo_glosa_baseline_counts_every_car():
    # Piano N°6 and N°8: SUMO's own GLOSA on the recorded lights, every car counted at the end.
    pytest.importorskip("traci")
    from drivenow.hamburg.world import HamburgWorld

    try:
        w = HamburgWorld(scenario="gaertnerstrasse", penetration=1.0, label="hh_glosa", baseline="sumo-glosa",
                         warmup=30.0)
    except RuntimeError as exc:
        pytest.skip(str(exc))
    try:
        assert not w.learn_lights
        for _ in range(int(90 / w.dt)):
            w.step()
        assert w.departed > 0 and w.glosa_equipped == w.departed
        on_road = len(w.vehicles)
        w.finish()
        g = w.stats[True]
        assert g.unfinished >= on_road and w.stats[False].trips == 0
        # Measured: only the cars that asked to enter after the warm-up.
        m = w.measured[True]
        assert 0 < m.trips + m.unfinished < g.trips + g.unfinished
    finally:
        w.close()
