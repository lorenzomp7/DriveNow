"""AdaptivePlan (voce 23): Max Pressure and longest queue in the internal simulator."""

import math
import random

import pytest

from drivenow.committed import AgentTiming
from drivenow.network import SIGNAL, demo_city
from drivenow.signals import AdaptivePlan, Phase, SignalPlan, two_group_plan

DT = 0.2
TWO = [{"NS": "G", "EW": "r"}, {"NS": "r", "EW": "G"}]
THREE = [{"A": "G", "B": "r", "C": "r"}, {"A": "r", "B": "G", "C": "r"}, {"A": "r", "B": "r", "C": "G"}]


def random_queues(rng, groups):
    return {g: (float(rng.randint(0, 8)), round(rng.random() * 3, 2)) for g in groups}


def drive(plan, seed, seconds=1000.0, groups=("NS", "EW")):
    """Step the plan every 0.2 s with random queues; the log per step: (t, {group: colour})."""
    rng = random.Random(seed)
    log = []
    for k in range(1, int(seconds / DT) + 1):
        t = round(k * DT, 6)
        plan.update(t, random_queues(rng, groups))
        log.append((t, {g: plan.state(t, g) for g in groups}))
    return log


def runs(log, group, colour):
    """Lengths of the stretches in which ``group`` shows ``colour``, with the time each began."""
    out, begin = [], None
    for t, st in log:
        if st[group] == colour and begin is None:
            begin = t
        elif st[group] != colour and begin is not None:
            out.append((begin, t - begin))
            begin = None
    return out


@pytest.mark.parametrize("control", ["maxpressure", "longest"])
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_rules_hold_over_1000_seconds(control, seed):
    plan = AdaptivePlan(TWO, control)
    log = drive(plan, seed)
    for g in ("NS", "EW"):
        greens = runs(log, g, "G")
        assert len(greens) > 3, "the light must change now and then"
        for begin, length in greens[1:-1]:           # the first and last may be cut by the run
            assert length >= 10.0 - DT, (g, begin, length)         # minimum green
            assert length <= 60.0 + DT, (g, begin, length)         # maximum green: never more than 60 s
        for begin, length in runs(log, g, "y")[:-1]:
            assert abs(length - 3.0) <= DT + 1e-6, (g, begin, length)      # yellow 3 s
            assert abs(begin - round(begin / 5.0) * 5.0) < 1e-6, (g, begin)  # only at multiples of 5 s


def test_default_timing_and_no_cycle():
    plan = AdaptivePlan(TWO, "longest")
    assert plan.timing == AgentTiming(min_green=10, max_green=60, yellow=3, all_red=0,
                                      decision_interval=5, decision_offset=0)
    assert plan.cycle is None
    with pytest.raises(ValueError):
        AdaptivePlan(TWO, "fixed")
    with pytest.raises(ValueError):
        AdaptivePlan(TWO[:1], "longest")


def at(plan, until, queues):
    t = plan.t_u
    while t < until - 1e-9:
        t = round(t + DT, 6)
        plan.update(t, queues)


def test_nothing_changes_before_the_minimum_green():
    plan = AdaptivePlan(TWO, "maxpressure")
    at(plan, 5.0, {"NS": (0, 0), "EW": (9, 0)})          # the decision at 5 s: green only 5 s old
    assert plan.state(5.0, "NS") == "G"
    at(plan, 9.8, {"NS": (0, 0), "EW": (9, 0)})
    assert plan.state(9.8, "NS") == "G"


def test_max_pressure_and_longest_queue_choose_different_phases():
    q = {"NS": (3.0, 0.0), "EW": (5.0, 5.0)}   # pressure NS 3, EW 0; longest queue EW
    mp, lq = AdaptivePlan(TWO, "maxpressure"), AdaptivePlan(TWO, "longest")
    at(mp, 10.0, q)
    at(lq, 10.0, q)
    assert mp.state(10.0, "NS") == "G"                    # keeps NS: more pressure
    assert lq.state(10.0, "NS") == "y"                    # the decision at 10 s: EW has the longest queue
    at(lq, 13.2, q)
    assert lq.state(13.2, "NS") == "r" and lq.state(13.2, "EW") == "G"
    q2 = {"NS": (1.0, 0.0), "EW": (7.0, 2.0)}             # pressure NS 1, EW 5
    mp2 = AdaptivePlan(TWO, "maxpressure")
    at(mp2, 10.0, q2)
    assert mp2.state(10.0, "NS") == "y"


def test_a_tie_keeps_the_phase_then_the_lowest_index():
    q = {"A": (2.0, 0.0), "B": (2.0, 0.0), "C": (2.0, 0.0)}
    plan = AdaptivePlan(THREE, "longest")
    at(plan, 30.0, q)
    assert plan.state(30.0, "A") == "G"                   # tied: stays
    forced = AdaptivePlan(THREE, "longest")
    at(forced, 60.0, q)                                    # green 60 s old: must change, others tied
    assert forced.state(60.0, "A") == "y"
    at(forced, 63.2, q)
    assert forced.state(63.2, "B") == "G"                  # lowest index among the others


def test_after_sixty_seconds_it_changes_even_if_the_current_phase_is_best():
    plan = AdaptivePlan(TWO, "maxpressure")
    q = {"NS": (9.0, 0.0), "EW": (1.0, 0.0)}
    at(plan, 55.0, q)
    assert plan.state(55.0, "NS") == "G"
    at(plan, 60.0, q)
    assert plan.state(60.0, "NS") == "y"                   # the first decision at or after 60 s


def test_from_plan_takes_the_green_phases_of_the_demo_city():
    city = demo_city()
    signals = [n for n in city.nodes.values() if n.kind == SIGNAL and n.plan is not None]
    assert signals
    for node in signals:
        ap = AdaptivePlan.from_plan(node.plan, "maxpressure")
        assert len(ap.greens) == 2
        assert set(ap.groups) == set(node.plan.groups)
    mixed = SignalPlan([Phase(20, {"A": "G", "B": "r"}), Phase(3, {"A": "G", "B": "y"}),
                        Phase(20, {"A": "r", "B": "G"}), Phase(3, {"A": "r", "B": "y"}), Phase(2, {"A": "r", "B": "r"})])
    assert len(AdaptivePlan.from_plan(mixed, "longest").greens) == 2     # the phases with y or without G are not greens


@pytest.mark.parametrize("control", ["maxpressure", "longest"])
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_no_false_green_the_certain_windows_hold(control, seed):
    plan = AdaptivePlan(TWO, control)
    rng = random.Random(seed)
    promised, truth = [], {}
    for k in range(1, int(1000 / DT) + 1):
        t = round(k * DT, 6)
        plan.update(t, random_queues(rng, ("NS", "EW")))
        truth[k] = {g: plan.state(t, g) for g in ("NS", "EW")}
        for g in ("NS", "EW"):
            for s, e in plan.green_windows(t, g, 120.0):
                promised.append((g, t + s, t + e))
    assert promised, "the test has teeth only if some window is given"
    beyond = 0
    for g, s, e in promised:
        x = math.ceil((s + 0.01) / DT - 1e-9) * DT
        while x < e - 0.01 and x < 1000.0:
            assert truth[round(x / DT)][g] == "G", (g, s, e, x)    # certain: it is green when the car gets there
            x += DT
        beyond += e > 5.0 + s
    assert beyond


def test_future_state_is_green_only_inside_a_certain_window():
    plan = AdaptivePlan(TWO, "maxpressure")
    rng = random.Random(7)
    for k in range(1, 600):
        t = round(k * DT, 6)
        plan.update(t, random_queues(rng, ("NS", "EW")))
        for g in ("NS", "EW"):
            wins = plan.green_windows(t, g, 200.0)
            for ahead in (0.1, 1.1, 2.9, 7.5, 12.3, 30.7, 90.5):    # never on an edge of a window
                inside = any(s <= ahead < e for s, e in wins)
                assert (plan.state(t + ahead, g) == "G") == inside, (t, g, ahead, wins)


def test_green_windows_end_with_what_is_known():
    plan = AdaptivePlan(TWO, "longest")
    at(plan, 7.0, {"NS": (1, 0), "EW": (1, 0)})
    assert plan.green_windows(7.0, "NS", 200.0) == [(0.0, 3.0)]     # the next decision, at 10 s, may switch
    assert plan.green_windows(7.0, "EW", 200.0) == []               # red: no certain window, never a guess
    assert plan.green_windows(10.5, "NS", 200.0) == []              # past the next decision: nothing known
    assert plan.green_windows(2.0, "NS", 200.0) == []               # before the last update: no state
    # a green that is already old: certain only up to the next decision
    old = AdaptivePlan(TWO, "longest")
    at(old, 41.0, {"NS": (9, 0), "EW": (1, 0)})
    assert old.green_windows(41.0, "NS", 200.0) == [(0.0, 4.0)]


def test_the_next_green_is_known_during_the_yellow():
    plan = AdaptivePlan(TWO, "longest")
    q = {"NS": (0.0, 0.0), "EW": (6.0, 0.0)}
    at(plan, 10.0, q)                                      # decided at 10 s: NS yellow until 13, then EW
    assert plan.state(10.0, "NS") == "y"
    assert plan.time_to_change(10.0, "NS") == (3.0, "r")
    # the green of EW begins at 13 and may end at the first decision from 13 + 10 = 23: 25
    assert plan.green_windows(10.0, "EW", 200.0) == [(3.0, 15.0)]
    assert plan.green_windows(10.0, "NS", 200.0) == []
    at(plan, 11.0, q)
    assert plan.time_to_change(11.0, "EW") == (math.inf, "r")
    at(plan, 20.0, q)
    assert plan.time_to_change(20.0, "EW") == (math.inf, "G")


def test_same_seed_same_log():
    a = drive(AdaptivePlan(TWO, "maxpressure"), 5, 200.0)
    b = drive(AdaptivePlan(TWO, "maxpressure"), 5, 200.0)
    assert a == b


def test_update_refuses_time_going_back():
    plan = AdaptivePlan(TWO, "longest")
    plan.update(5.0, {})
    with pytest.raises(ValueError):
        plan.update(4.0, {})


# ---------------------------------------------------------------- real maximum green (giro 2, punto 5)
def test_a_green_never_lasts_more_than_the_maximum_even_when_it_starts_after_the_yellow():
    plan = AdaptivePlan(TWO, "longest")
    q = {"NS": (2.0, 0.0), "EW": (2.0, 0.0)}      # tied: only the maximum changes the phase
    seen = {}
    t = 0.0
    while t < 125.0:
        t = round(t + DT, 6)
        plan.update(t, q)
        for g in ("NS", "EW"):
            if plan.state(t, g) == "y":
                seen.setdefault(g, t)
    assert abs(seen["NS"] - 60.0) < 1e-6          # green 0..60: 55 + 5 is not above 60, 60 + 5 is
    # the second green begins at 63: at 115 it is 52 s old (57 <= 60: goes on), at 120 it is 57 s old
    assert abs(seen["EW"] - 120.0) < 1e-6
    assert 120.0 - 63.0 <= 60.0                   # 57 s: under the maximum, not 62


def test_the_minimum_green_is_still_ten_seconds():
    plan = AdaptivePlan(TWO, "longest")
    ew = {"NS": (0, 0), "EW": (9, 0)}
    at(plan, 5.0, ew)
    assert plan.state(5.0, "NS") == "G"                     # decision at 5: the green is 5 s old
    at(plan, 10.0, ew)
    assert plan.state(10.0, "NS") == "y"                    # decision at 10: 10 s, may change
    ns = {"NS": (9, 0), "EW": (0, 0)}
    at(plan, 20.0, ns)                                      # EW green began at 13: at 15 it is 2 s, at 20 it is 7 s
    assert plan.state(20.0, "EW") == "G"
    at(plan, 25.0, ns)
    assert plan.state(25.0, "EW") == "y"                    # at 25 it is 12 s old: >= 10


# ---------------------------------------------------------------- all red (giro 2, punto 4)
def test_from_plan_keeps_the_all_red_of_the_fixed_plan():
    fixed = two_group_plan(30, 30, yellow=3.0, all_red=2.0, groups=("NS", "EW"))
    plan = AdaptivePlan.from_plan(fixed, "longest")
    assert plan.timing.all_red == 2.0 and plan.timing.yellow == 3.0
    assert AdaptivePlan.from_plan(two_group_plan(30, 30, all_red=0.0), "longest").timing.all_red == 0.0
    q = {"NS": (0.0, 0.0), "EW": (6.0, 0.0)}
    at(plan, 10.0, q)                                       # decided at 10: yellow 10-13, all red 13-15, EW from 15
    assert plan.state(10.0, "NS") == "y"
    at(plan, 12.8, q)
    assert plan.state(12.8, "NS") == "y"
    at(plan, 13.2, q)
    assert plan.state(13.2, "NS") == "r" and plan.state(13.2, "EW") == "r"      # all red
    at(plan, 14.8, q)
    assert plan.state(14.8, "EW") == "r"
    at(plan, 15.0, q)
    assert plan.state(15.0, "EW") == "G"


def test_the_all_red_delays_the_certain_green():
    plan = AdaptivePlan.from_plan(two_group_plan(30, 30, all_red=2.0, groups=("NS", "EW")), "longest")
    at(plan, 10.0, {"NS": (0.0, 0.0), "EW": (6.0, 0.0)})
    # EW green from 15 (5 s from now), at least ten seconds: the first decision from 25 is at 25 -> 15 s from now
    assert plan.green_windows(10.0, "EW", 200.0) == [(5.0, 15.0)]
    assert plan.green_windows(10.0, "NS", 200.0) == []


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_no_false_green_with_an_all_red(seed):
    plan = AdaptivePlan.from_plan(two_group_plan(30, 30, all_red=2.0, groups=("NS", "EW")), "maxpressure")
    rng = random.Random(seed)
    promised, truth = [], {}
    for k in range(1, int(600 / DT) + 1):
        t = round(k * DT, 6)
        plan.update(t, random_queues(rng, ("NS", "EW")))
        truth[k] = {g: plan.state(t, g) for g in ("NS", "EW")}
        for g in ("NS", "EW"):
            promised += [(g, t + s, t + e) for s, e in plan.green_windows(t, g, 120.0)]
    assert promised
    for g, s, e in promised:
        x = math.ceil((s + 0.01) / DT - 1e-9) * DT
        while x < e - 0.01 and x < 600.0:
            assert truth[round(x / DT)][g] == "G", (g, s, e, x)
            x += DT


# ---------------------------------------------------------------- Max Pressure per movement (giro 2, punto 3)
def test_max_pressure_counts_each_movement_and_differs_from_the_longest_queue():
    # NS has the longest queue (6) but both its movements lead into full roads (3 and 3 stopped there):
    # pressure (3-3) + (3-3) = 0. EW has 4 cars and free exits: (2-0) + (2-0) = 4.
    queues = {"NS": (6.0, 3.0), "EW": (4.0, 0.0)}
    movements = {"NS": [(3.0, 3.0), (3.0, 3.0)], "EW": [(2.0, 0.0), (2.0, 0.0)]}
    mp, lq = AdaptivePlan(TWO, "maxpressure"), AdaptivePlan(TWO, "longest")
    for plan in (mp, lq):
        t = 0.0
        while t < 10.0 - 1e-9:
            t = round(t + DT, 6)
            plan.update(t, queues, movements)
    assert mp.state(10.0, "NS") == "y"          # Max Pressure switches to EW
    assert lq.state(10.0, "NS") == "G"          # the longest queue stays with NS


def test_without_movements_max_pressure_uses_the_group_figures():
    plan = AdaptivePlan(TWO, "maxpressure")
    at(plan, 10.0, {"NS": (1.0, 0.0), "EW": (7.0, 2.0)})
    assert plan.state(10.0, "NS") == "y"
