"""Agent-switched SUMO lights and committed windows. Skipped when SUMO is not installed."""

import os

import pytest

pytest.importorskip("traci")
pytest.importorskip("sumolib")

from drivenow.committed import AgentTiming, CommittedSignalSource  # noqa: E402
from tools import ppo_bench  # noqa: E402

NET = os.path.join(os.path.dirname(__file__), "..", "data", "sumo", "2_2_intersections.net.xml")


def _world(advice, label, seed=4, **kw):
    try:
        return ppo_bench.AgentWorld(NET, ppo_bench.random_policy(seed), ppo_bench.TIMINGS["rules"],
                                    advice=advice, demand=216, penetration=1.0, seed=seed, label=label, **kw)
    except RuntimeError as exc:
        pytest.skip(str(exc))


def _run(w, until):
    while w.t < until:
        w.step()


def test_certain_windows_are_always_green_and_the_agent_keeps_its_rules():
    w = _world("certain", "bench_test_a")
    try:
        greens = {}
        tl = w.conn.trafficlight
        for _ in range(int(300 / w.dt)):
            w.step()
            for a in w.agents:
                phase = tl.getPhase(a)
                elapsed = tl.getPhaseDuration(a) - (tl.getNextSwitch(a) - w.t)
                if phase % 2 == 0:
                    greens[a] = max(greens.get(a, 0.0), elapsed)
                    assert elapsed <= 60 + 1.01   # the maximum green, up to the decision that ends it
        assert w.switches > 10
        assert w.source.certain_given > 100
        assert w.false_green == 0.0
        assert w.stats[True].red_runs == 0
    finally:
        w.close()


def test_the_check_sees_a_false_promise():
    # Windows computed for a 20 s minimum green while the agent may switch after 5 s.
    w = _world("certain", "bench_test_b")
    try:
        w.source = CommittedSignalSource(w.conn, w.net_path, AgentTiming(min_green=20, max_green=60),
                                         mode="certain", record=True, state_from="program")
        w.advisor.windows_fn = w.source
        _run(w, 300)
        assert w.false_green > 0
    finally:
        w.close()


def test_committed_mode_flags_the_likely_windows_as_not_certain():
    w = _world("committed", "bench_test_c")
    try:
        _run(w, 60)
        edge, nxt = next(k for k in w.source.movements if k[1] is not None)
        got = w.source(edge, nxt, w.t)
        assert got is not None
        windows, group, certain = got
        assert windows and group.startswith(w.source.movements[(edge, nxt)].tl)
        assert certain is False or windows == w.source.windows(edge, nxt, w.t).likely
    finally:
        w.close()


def test_every_case_gets_the_same_cars(tmp_path):
    a = ppo_bench.write_routes(NET, 216, 300, 7, str(tmp_path / "a"))
    b = ppo_bench.write_routes(NET, 216, 300, 7, str(tmp_path / "b"))
    assert ppo_bench.sha256(a) == ppo_bench.sha256(b)
    rows = [ppo_bench.run_case(NET, c, t, adv, 7, a, until=200, warmup=50, policy_factory=ppo_bench.random_policy)
            for c, t, adv in (("fixed", "", "none"), ("ppo", "rules", "committed"))]
    assert all(r["false_green_s"] == 0 for r in rows)
    assert all(r["trips"] > 20 for r in rows)
    assert all(r["unknown_lights"] == "block" for r in rows)   # the default, recorded with the run


def test_the_rule_for_lights_without_data_can_be_the_old_one(tmp_path):
    a = ppo_bench.write_routes(NET, 216, 300, 7, str(tmp_path / "a"))
    row = ppo_bench.run_case(NET, "ppo", "rules", "certain", 7, a, until=60, warmup=10,
                             policy_factory=ppo_bench.random_policy, unknown_lights="ignore")
    assert row["unknown_lights"] == "ignore" and row["false_green_s"] == 0
    # Every car counts (Piano N°6): finished or not, the same cars in every case.
    assert all(r["vehicles_total"] == r["trips"] + r["unfinished"] for r in rows)


def test_sumo_glosa_case_and_draining(tmp_path):
    a = ppo_bench.write_routes(NET, 216, 120, 7, str(tmp_path / "g"))
    rows = [ppo_bench.run_case(NET, "fixed", "", adv, 7, a, until=900, warmup=0, duration=120)
            for adv in ("none", "sumo-glosa")]
    for r in rows:
        assert r["unfinished"] == 0 and r["end_s"] < 900     # stopped once the network was empty
    assert rows[0]["vehicles_total"] == rows[1]["vehicles_total"] > 10
    assert rows[1]["glosa_equipped"] == rows[1]["departed"] == rows[1]["vehicles_total"]
    with pytest.raises(ValueError):
        ppo_bench.run_case(NET, "ppo", "rules", "sumo-glosa", 7, a, until=10, warmup=0,
                           policy_factory=ppo_bench.random_policy)


def test_agent_state_has_the_repository_layout():
    w = _world("none", "bench_test_d")
    try:
        _run(w, 5)
        state = w.agent_state()
        assert list(state) == ppo_bench.intersections(NET)
        # 2x2: four approaches per intersection, then phase and seconds in it (+ time: 7 inputs).
        assert all(len(s) == 6 for s in state.values())
        assert all(s[4] in (0.0, 1.0, 2.0, 3.0) for s in state.values())
    finally:
        w.close()


def test_colours_alone_never_promise_a_false_green_in_sumo():
    """Punto 59: the state read from the colours (as with LibSignal, whose phase index means
    nothing) gives certain windows that are always green, under the same agent and rules."""
    w = _world("certain", "bench_test_colours")
    try:
        colours = CommittedSignalSource(w.conn, w.net_path, w.timing, mode="certain", record=True,
                                        state_from="colors")
        false_green = 0.0
        for _ in range(int(300 / w.dt)):
            w.step()
            colours.observe(w.t)
            for key in list(colours.movements):
                colours(key[0], key[1], w.t)
            if colours.check(w.t, tolerance=w.dt / 2):
                false_green += w.dt
        assert colours.certain_given > 100
        assert colours.inconsistent == set()       # the real 3 s yellow matches the rules
        assert colours.verified == set(w.agents)   # every light showed a whole change
        assert false_green == 0.0
    finally:
        w.close()


def test_markdown_rounds_the_mean_car_counts():
    meta = {"net": "n.net.xml", "demand": 300, "duration": 1800, "until": 3600, "warmup": 0, "dt": 0.2,
            "seeds": [1, 2, 3], "agent": "nessuno"}
    row = {"controller": "fixed", "timing": "", "advice": "none", "trips": 1177.33, "vehicles_total": 1177.67,
           "false_green_s": 0.0}
    for k in ("travel_time_s", "insertion_delay_s", "stops", "brake_energy_kj"):
        row[k], row[k + "_sd"] = 1.0, 0.1
    text = ppo_bench.markdown([row], meta)
    assert "| 1177 / 1178 |" in text and "1177.33" not in text   # means over the seeds, rounded
