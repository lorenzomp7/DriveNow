import pytest

from drivenow.committed import AgentTiming, committed_windows

T = AgentTiming(min_green=5, max_green=60, yellow=3, decision_interval=1)


def test_green_just_started_is_certain_for_the_minimum_green():
    w = committed_windows("green", since=100.0, now=100.0, timing=T)
    assert w.certain == [(0.0, 5.0)]
    assert w.likely == [(0.0, 60.0)]


def test_green_past_its_minimum_is_certain_only_to_the_next_decision():
    w = committed_windows("green", since=80.2, now=100.2, timing=T)
    assert w.certain == [(0.0, 0.8)]        # the agent may switch at t = 101
    assert w.likely == [(0.0, 40.8)]        # first decision once 60 s are reached: t = 141


def test_green_close_to_its_maximum_has_nothing_uncertain_left():
    w = committed_windows("green", since=41.0, now=100.5, timing=T)
    assert w.certain == w.likely == [(0.0, 0.5)]


def test_a_decision_due_now_is_still_to_come():
    # Advice at t = 101 comes before the decision taken at t = 101: the green may end right now.
    w = committed_windows("green", since=80.0, now=101.0, timing=T)
    assert w.certain == []


def test_conflicting_green_gives_a_certain_window_only_when_the_maximum_is_short():
    w = committed_windows("conflict_green", since=0.0, now=0.0, timing=T)
    assert w.certain == []                  # our green starts between t = 8 and t = 63
    assert w.likely == [(63.0, 68.0)]       # green by 63 at the latest, for at least 5 s
    short = AgentTiming(min_green=5, max_green=8, yellow=3)
    w = committed_windows("conflict_green", since=0.0, now=0.0, timing=short)
    assert w.certain == [(11.0, 13.0)]      # starts in [8, 11], lasts at least to 8 + 5
    assert w.likely == [(11.0, 16.0)]


def test_conflicting_yellow_means_our_green_comes_next():
    w = committed_windows("conflict_yellow", since=9.0, now=10.0, timing=T)
    assert w.certain == [(2.0, 7.0)]        # green at 12, at least to 17
    assert w.likely == [(2.0, 62.0)]


def test_our_yellow_waits_for_the_other_green():
    a = committed_windows("yellow", since=10.0, now=11.0, timing=T)
    b = committed_windows("conflict_green", since=13.0, now=11.0, timing=T)
    assert a == b


def test_an_agent_without_rules_commits_to_almost_nothing():
    raw = AgentTiming(min_green=0, max_green=None, yellow=3, decision_interval=1)
    w = committed_windows("green", since=50.0, now=60.2, timing=raw)
    assert w.certain == [(0.0, 0.8)]        # only until the next decision
    assert w.likely == [(0.0, 180.0)]       # it may hold it for ever: open-ended, never certain
    assert committed_windows("conflict_green", since=50.0, now=60.2, timing=raw).certain == []


def test_windows_stay_within_the_horizon():
    w = committed_windows("green", since=0.0, now=0.0, timing=T, horizon=30)
    assert w.likely == [(0.0, 30.0)]


def test_inconsistent_rules_are_refused():
    with pytest.raises(ValueError):
        AgentTiming(min_green=10, max_green=5)
    with pytest.raises(ValueError):
        AgentTiming(decision_interval=0)
    with pytest.raises(ValueError):
        committed_windows("purple", 0.0, 0.0, T)


# ---------------------------------------------------------------- state read from the colours (punto 59)
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from drivenow.committed import CommittedSignalSource  # noqa: E402

NET = str(Path(__file__).resolve().parents[1] / "data/sumo/1_1_intersections.net.xml")
NS = "GGgsrrGGgsrr"      # north-south green (phase 0 of the XML)
EW = "srrGGgsrrGGg"      # east-west green (phase 2)
NS_Y = "yyysrryyysrr"
EW_Y = "srryyysrryyy"
N_IN, E_IN = "north___intersectionCenter", "east___intersectionCenter"


class Lights:
    """A fake TraCI trafficlight that only shows colours, like a LibSignal world (its own
    program, phase indices that do not match the XML): getPhase must never be used."""

    def __init__(self, state):
        self.state = state

    def getRedYellowGreenState(self, tl):
        return self.state

    def getPhase(self, tl):
        raise AssertionError("getPhase must not be read: the phase index belongs to another program")

    getPhaseDuration = getNextSwitch = getPhase


def colour_source(state, timing, mode="committed", record=False):
    lights = Lights(state)
    src = CommittedSignalSource(SimpleNamespace(trafficlight=lights), NET, timing, mode=mode,
                                state_from="colors", record=record)
    return lights, src


def test_colours_abstain_until_a_change_is_seen():
    lights, src = colour_source(NS, T)
    for t in (0.0, 1.0, 2.0):
        src.observe(t)
        assert src(N_IN, None, t) is None and src(E_IN, None, t) is None


T0 = AgentTiming(min_green=5, max_green=60, yellow=0, decision_interval=1)   # straight from green to green


def test_colours_give_windows_from_the_change_both_ends_of_its_interval():
    lights, src = colour_source(EW, T0, mode="certain")
    src.observe(10.0)
    lights.state = NS
    src.observe(11.0)                # NS turned green somewhere in (10, 11]
    out = src(N_IN, None, 11.0)
    lo = committed_windows("green", since=10.0, now=11.0, timing=T0).certain
    hi = committed_windows("green", since=11.0, now=11.0, timing=T0).certain
    want = [(max(a[0], b[0]), min(a[1], b[1])) for a in lo for b in hi if min(a[1], b[1]) > max(a[0], b[0])]
    assert out is not None and out[0] == want and out[2] is True
    assert want == [(0.0, 4.0)]      # the earlier start bounds how long the green is sure
    assert src(E_IN, None, 11.0) is None   # waiting: only likely windows, none certain


def test_colours_refuse_time_that_does_not_advance():
    lights, src = colour_source(NS, T)
    src.observe(5.0)
    with pytest.raises(ValueError):
        src.observe(5.0)


def test_default_reads_colours_and_program_must_be_asked_for():
    with pytest.raises(ValueError):
        CommittedSignalSource(SimpleNamespace(trafficlight=Lights(NS)), NET, T, state_from="phase")
    default = CommittedSignalSource(SimpleNamespace(trafficlight=Lights(NS)), NET, T)
    assert default.state_from == "colors"      # getPhase is never read by default
    src = CommittedSignalSource(SimpleNamespace(trafficlight=Lights(NS)), NET, T, state_from="program")
    assert src.state_from == "program"
    src.observe(1.0)                 # a no-op: the program mode reads phases when asked


class RuleLights(Lights):
    """An agent that keeps its rules: min/max green, switches either directly or through a yellow."""

    def __init__(self, min_green, max_green, yellow, seed, mid="y"):
        import random
        super().__init__(NS)
        self.rng, self.min_green, self.max_green, self.yellow = random.Random(seed), min_green, max_green, yellow
        self.green, self.since, self.in_yellow = "NS", 0, None
        # mid="y": a yellow as in the network files; mid="r": LibSignal's «yellow» phases,
        # where the links that lose their green show 'r'
        self.mid = (NS_Y, EW_Y) if mid == "y" else ("rrrsrrrrrsrr", "srrrrrsrrrrr")

    def tick(self, t):
        if self.in_yellow is not None:
            if t - self.in_yellow >= self.yellow:
                self.green = "EW" if self.green == "NS" else "NS"
                self.since, self.in_yellow = t, None
        else:
            held = t - self.since
            if held >= self.max_green or (held >= self.min_green and self.rng.random() < 0.15):
                if self.yellow:
                    self.in_yellow = t
                else:
                    self.green = "EW" if self.green == "NS" else "NS"
                    self.since = t
        if self.in_yellow is not None:
            self.state = self.mid[0] if self.green == "NS" else self.mid[1]
        else:
            self.state = NS if self.green == "NS" else EW


@pytest.mark.parametrize("yellow", [0, 3])
@pytest.mark.parametrize("mode", ["certain", "committed"])
def test_colours_never_promise_a_false_green_to_a_rule_keeping_agent(yellow, mode):
    timing = AgentTiming(min_green=5, max_green=30, yellow=yellow, decision_interval=1)
    for seed in (1, 2, 3):
        lights = RuleLights(5, 30, yellow, seed)
        src = CommittedSignalSource(SimpleNamespace(trafficlight=lights), NET, timing, mode=mode,
                                    state_from="colors", record=True)
        for t in range(600):
            lights.tick(t)
            src.observe(float(t))
            for key in list(src.movements):
                src(key[0], key[1], float(t))
            assert src.check(float(t), tolerance=0.5) == [], (seed, t)
        assert src.inconsistent == set()
        if mode == "certain":
            assert src.certain_given > 0 and src.likely_given == 0
        else:   # certain windows only when they tell all; otherwise the likely ones, flagged not certain
            assert src.likely_given > 0


def test_wrong_rules_are_caught_by_the_check():
    # The source believes in a 20 s minimum green, the agent switches after 5 s.
    timing = AgentTiming(min_green=20, max_green=30, yellow=0, decision_interval=1)
    lights = RuleLights(5, 30, 0, 1)
    lights.rng.random = lambda: 0.0          # switch as soon as allowed
    src = CommittedSignalSource(SimpleNamespace(trafficlight=lights), NET, timing, mode="certain",
                                state_from="colors", record=True)
    wrong = 0
    for t in range(200):
        lights.tick(t)
        src.observe(float(t))
        for key in list(src.movements):
            src(key[0], key[1], float(t))
        wrong += bool(src.check(float(t), tolerance=0.5))
    assert wrong > 0


def _run_rules(lights, timing, ticks=600, mode="certain"):
    src = CommittedSignalSource(SimpleNamespace(trafficlight=lights), NET, timing, mode=mode,
                                state_from="colors", record=True)
    false = 0
    for t in range(ticks):
        lights.tick(t)
        src.observe(float(t))
        for key in list(src.movements):
            src(key[0], key[1], float(t))
        false += bool(src.check(float(t), tolerance=0.5))
    return src, false


@pytest.mark.parametrize("max_green", [8, 30])
@pytest.mark.parametrize("mid", ["y", "r"])
@pytest.mark.parametrize("true_yellow,assumed", [(3, 0), (0, 3)])
def test_a_wrong_yellow_makes_the_light_abstain(true_yellow, assumed, mid, max_green):
    """Rules with the wrong yellow promise greens that are not there; the transitions seen
    in the colours show the mistake, and from then on that light gets no window."""
    timing = AgentTiming(min_green=5, max_green=max_green, yellow=assumed, decision_interval=1)
    for seed in (1, 2, 3):
        src, false = _run_rules(RuleLights(5, max_green, true_yellow, seed, mid=mid), timing)
        assert false == 0, (seed, false)
        assert src.inconsistent == {"intersectionCenter"}
        assert src(N_IN, None, 599.0) is None and src(E_IN, None, 599.0) is None


@pytest.mark.parametrize("mid", ["y", "r"])
def test_the_right_yellow_is_not_mistaken_for_a_wrong_one(mid):
    timing = AgentTiming(min_green=5, max_green=8, yellow=3, decision_interval=1)
    src, false = _run_rules(RuleLights(5, 8, 3, 1, mid=mid), timing)
    assert false == 0 and src.inconsistent == set() and src.certain_given > 0


def test_old_observations_give_no_windows():
    lights, src = colour_source(EW, T0, mode="certain")
    src.observe(10.0)
    lights.state = NS
    src.observe(11.0)
    assert src(N_IN, None, 11.0) is not None
    assert src.windows(N_IN, None, 11.4) is not None      # within the tolerance
    assert src.windows(N_IN, None, 13.0) is None          # colours not read for 2 s: abstain
    assert src(N_IN, None, 13.0) is None


# ---------------------------------------------------------------- a yellow wrong by one second
@pytest.mark.parametrize("mid", ["y", "r"])
@pytest.mark.parametrize("true_yellow,assumed", [(3, 2), (4, 3), (2, 3), (3, 4), (3, 1)])
def test_a_yellow_wrong_by_a_second_is_caught_before_any_certain_window(true_yellow, assumed, mid):
    """Observed every second, a yellow wrong by 1 s must still be caught, and no certain window
    may be given before the light has shown one whole change that keeps the rules."""
    for max_green in (8, 30):
        timing = AgentTiming(min_green=5, max_green=max_green, yellow=assumed, decision_interval=1)
        for seed in (1, 2, 3):
            src, false = _run_rules(RuleLights(5, max_green, true_yellow, seed, mid=mid), timing)
            assert false == 0, (max_green, seed, false)
            assert src.inconsistent == {"intersectionCenter"}
            assert src.verified == set()
            assert src.certain_given == 0


@pytest.mark.parametrize("yellow", [0, 2, 3, 4])
@pytest.mark.parametrize("offset", [0.0, 0.3, 0.5, 0.9])
def test_the_right_yellow_with_shifted_observations_raises_no_alarm(yellow, offset):
    timing = AgentTiming(min_green=5, max_green=8, yellow=yellow, decision_interval=1)
    lights = RuleLights(5, 8, yellow, 2, mid="r")
    src = CommittedSignalSource(SimpleNamespace(trafficlight=lights), NET, timing, mode="certain",
                                state_from="colors", record=True)
    false = 0
    for t in range(400):
        lights.tick(t)                       # decisions at whole seconds…
        now = t + offset                     # …colours read later
        src.observe(now)
        for key in list(src.movements):
            src(key[0], key[1], now)
        false += bool(src.check(now, tolerance=0.5))
    assert src.inconsistent == set()
    assert src.verified == {"intersectionCenter"}
    assert false == 0 and src.certain_given > 0


def _run_sampled(lights, timing, times, mode="certain"):
    """Decisions at whole seconds, colours read at ``times`` (any spacing)."""
    src = CommittedSignalSource(SimpleNamespace(trafficlight=lights), NET, timing, mode=mode,
                                state_from="colors", record=True)
    false, k = 0, 0
    for now in times:
        while k <= now + 1e-9:
            lights.tick(k)
            k += 1
        src.observe(now)
        for key in list(src.movements):
            src(key[0], key[1], now)
        false += bool(src.check(now, tolerance=0.5))
    return src, false


def _irregular(seed, lo=0.2, hi=1.5, until=600.0):
    import random
    rng, t, out = random.Random(seed), 0.0, []
    while t < until:
        out.append(round(t, 3))
        t += rng.uniform(lo, hi)
    return out


SAMPLINGS = {
    "regular_2s": lambda seed: [2.0 * i for i in range(300)],
    "regular_1.5s": lambda seed: [1.5 * i for i in range(400)],
    "irregular_0.2-1.5s": _irregular,
    "irregular_0.2-1s": lambda seed: _irregular(seed, 0.2, 1.0),
}


@pytest.mark.parametrize("sampling", list(SAMPLINGS))
@pytest.mark.parametrize("mid", ["y", "r"])
@pytest.mark.parametrize("true_yellow,assumed", [(3, 2), (4, 3), (2, 3), (3, 4)])
def test_sparse_observations_never_verify_a_yellow_wrong_by_a_second(true_yellow, assumed, mid,
                                                                    sampling):
    """A change measured too coarsely to tell a 1 s error apart is no proof: with observations
    every 2 s or irregular ones a yellow wrong by 1 s must give no false certain green."""
    for max_green in (8, 30):
        timing = AgentTiming(min_green=5, max_green=max_green, yellow=assumed, decision_interval=1)
        for seed in (1, 2, 3):
            src, false = _run_sampled(RuleLights(5, max_green, true_yellow, seed, mid=mid), timing,
                                      SAMPLINGS[sampling](seed))
            assert false == 0, (max_green, seed, false)
            if sampling == "regular_2s":     # no change is ever measured finely enough
                assert src.verified == set() and src.certain_given == 0


@pytest.mark.parametrize("yellow", [0, 3])
def test_coarse_steps_with_the_right_yellow_raise_no_alarm_and_give_no_false_green(yellow):
    timing = AgentTiming(min_green=5, max_green=8, yellow=yellow, decision_interval=1)
    for seed in (1, 2, 3):
        src, false = _run_sampled(RuleLights(5, 8, yellow, seed, mid="r"), timing,
                                  SAMPLINGS["regular_2s"](seed))
        assert false == 0 and src.inconsistent == set()
        assert src.verified == set() and src.certain_given == 0   # too coarse to verify


@pytest.mark.parametrize("yellow", [0, 3])
def test_irregular_steps_with_the_right_yellow_still_verify(yellow):
    """Some changes of an irregular stream are measured finely enough: the right rules are
    verified and certain windows given, none of them false."""
    timing = AgentTiming(min_green=5, max_green=30, yellow=yellow, decision_interval=1)
    for seed in (1, 2, 3):
        src, false = _run_sampled(RuleLights(5, 30, yellow, seed, mid="r"), timing,
                                  SAMPLINGS["irregular_0.2-1.5s"](seed))
        assert false == 0 and src.inconsistent == set()
        assert src.verified == {"intersectionCenter"} and src.certain_given > 0


def test_no_certain_window_before_a_whole_change_is_seen():
    timing = AgentTiming(min_green=5, max_green=30, yellow=3, decision_interval=1)
    lights = RuleLights(5, 30, 3, 1)
    src = CommittedSignalSource(SimpleNamespace(trafficlight=lights), NET, timing, mode="certain",
                                state_from="colors", record=True)
    t = 0
    while not src.verified:
        lights.tick(t)
        src.observe(float(t))
        for key in list(src.movements):
            src(key[0], key[1], float(t))
        if not src.verified:
            assert src.certain_given == 0, t
        t += 1
    assert t < 60 and lights.green == "EW"   # verified at the first green after a yellow


# ---------------------------------------------------------------- voce 61: more than two greens
import math  # noqa: E402
import random  # noqa: E402

from drivenow.committed import EPS, phase_kind, yellow_after  # noqa: E402


def _reference(state, since, now, t, horizon=180.0):
    """The committed_windows of revision 46 (two greens), kept here to pin ``between=0``."""
    from drivenow.committed import Committed, _clip
    change = t.yellow + t.all_red
    if state == "yellow":
        return _reference("conflict_green", since + change, now, t, horizon)
    if state == "green":
        end, latest = t.earliest_end(since, now), t.latest_end(since)
        likely = [(now, latest)] if latest is not None else [(now, now + horizon)]
        return Committed(_clip([(now, end)], now, horizon), _clip(likely, now, horizon))
    if state == "conflict_yellow":
        start = since + change
        end, latest = t.earliest_end(start, max(now, start)), t.latest_end(start)
        return Committed(_clip([(start, end)], now, horizon),
                         _clip([(start, latest if latest is not None else start + horizon)], now, horizon))
    first = t.earliest_end(since, now) + change
    other_latest = t.latest_end(since)
    certain = []
    if other_latest is not None:
        last = other_latest + change
        hold = t.earliest_end(first, max(now, first))
        if last < hold:
            certain.append((last, hold))
        likely = [(last, last + t.min_green)]
    else:
        likely = [(first, first + t.min_green)]
    return Committed(_clip(certain, now, horizon), _clip(likely, now, horizon))


@pytest.mark.parametrize("timing", [
    T, AgentTiming(min_green=5, max_green=8, yellow=3), AgentTiming(min_green=0, max_green=None, yellow=3),
    AgentTiming(min_green=10, max_green=60, yellow=3, all_red=2, decision_interval=5),
])
@pytest.mark.parametrize("state", ["green", "yellow", "conflict_green", "conflict_yellow"])
def test_between_zero_is_the_result_of_revision_46(state, timing):
    for since, now in [(0.0, 0.0), (0.0, 3.7), (80.2, 100.2), (41.0, 100.5), (50.0, 60.2), (9.0, 10.0)]:
        assert committed_windows(state, since, now, timing) == _reference(state, since, now, timing)
        assert committed_windows(state, since, now, timing, between=0) == _reference(state, since, now, timing)


@pytest.mark.parametrize("state, kind", [
    ("GGrr", "green"), ("yyrr", "yellow"), ("YYrr", "yellow"), ("rrrr", "red"), ("GGyy", "yellow"),
    ("GgrsrG", "green"), ("", "red"),
])
def test_phase_kind_reads_the_colours_not_the_index(state, kind):
    assert phase_kind(state) == kind


T6 = AgentTiming(min_green=5, max_green=6, yellow=3, decision_interval=1)


def test_fixed_order_adds_minimum_and_maximum_of_each_phase_in_between():
    # Hand calculation, other green since = now = 100, one green in between, ours after it:
    #   soonest: other ends 105 (min 5), yellow, in-between green from 108, ends 113 (min 5), yellow:
    #            ours from 116 at the earliest.
    #   latest : other ends 106 (max 6), in-between green from 109, ends 115, ours from 118 at the latest.
    #   a green that began at 116 lasts at least to 121: sure from 118 to 121 (18..21 after now).
    w = committed_windows("conflict_green", since=100.0, now=100.0, timing=T6, between=1)
    assert w.certain == [(18.0, 21.0)]
    assert w.likely == [(18.0, 23.0)]
    # With no green in between: from 106 + 3 = 109 .. min(105+3+5) = 113 -> sure 9..13? 109 < 113: yes
    w0 = committed_windows("conflict_green", since=100.0, now=100.0, timing=T6, between=0)
    assert w0.certain == [(9.0, 13.0)]
    # Two greens in between: latest start 118 + 6 + 3 = 127, earliest start 116 + 5 + 3 = 124 -> sure 127..129
    w2 = committed_windows("conflict_green", since=100.0, now=100.0, timing=T6, between=2)
    assert w2.certain == [(27.0, 29.0)]


def test_fixed_order_without_a_maximum_has_no_certain_window():
    raw = AgentTiming(min_green=5, max_green=None, yellow=3)
    w = committed_windows("conflict_green", since=100.0, now=100.0, timing=raw, between=2)
    assert w.certain == []
    assert w.likely == [(124.0 - 100.0, 129.0 - 100.0)]    # 105+3, 113+3, 121+3 = 124 at the earliest


def test_free_choice_has_no_certain_window_while_red_or_yellow():
    w = committed_windows("conflict_green", since=100.0, now=100.0, timing=T6, between=None)
    assert w.certain == [] and w.likely == [(8.0, 13.0)]
    y = committed_windows("yellow", since=100.0, now=101.0, timing=T6, between=None)
    assert y.certain == [] and y.likely == [(10.0, 15.0)]
    # whatever the maximum: a free agent may pick any other phase
    short = AgentTiming(min_green=5, max_green=8, yellow=3)
    assert committed_windows("conflict_green", 0.0, 0.0, short, between=None).certain == []


def test_free_choice_keeps_the_green_in_progress_certain():
    free = committed_windows("green", since=100.0, now=100.0, timing=T, between=None)
    assert free == committed_windows("green", since=100.0, now=100.0, timing=T)
    assert free.certain == [(0.0, 5.0)]


def test_conflict_yellow_means_next_whatever_between():
    base = committed_windows("conflict_yellow", since=9.0, now=10.0, timing=T)
    for b in (0, 2, None):
        assert committed_windows("conflict_yellow", since=9.0, now=10.0, timing=T, between=b) == base


class FourGreens:
    """An agent with four greens under the rules of ``timing``: it changes when it wants to
    (a random draw at each decision) and must by ``max_green``. Fixed: 0, 1, 2, 3, 0...;
    free: any other phase. Keeps the exact timeline to judge the promises against."""

    N = 4

    def __init__(self, timing, order, seed, until=1500.0):
        rng = random.Random(seed)
        self.timing, self.segments = timing, []     # (kind, phase, start, end); kind 'g' or 'y'
        t, cur, start = 0.0, 0, 0.0
        while t < until:
            t += timing.decision_interval
            held = t - start
            if held + EPS >= timing.min_green and (held + EPS >= timing.max_green or rng.random() < 0.3):
                nxt = (cur + 1) % self.N if order == "fixed" else rng.choice([p for p in range(self.N) if p != cur])
                change = timing.yellow + timing.all_red
                self.segments.append(("g", cur, start, t))
                self.segments.append(("y", cur, t, t + change, nxt))
                cur, start = nxt, t + change
                t = start
        self.segments.append(("g", cur, start, until + 100))

    def green_phase(self, t):
        for seg in self.segments:
            if seg[0] == "g" and seg[2] <= t < seg[3]:
                return seg[1]
        return None

    def situation(self, me, now, order):
        """(state, since, between) of the movement that is green in phase ``me`` at ``now``."""
        change = self.timing.yellow + self.timing.all_red
        for seg in self.segments:
            if not seg[2] <= now < seg[3]:
                continue
            if seg[0] == "g":
                if seg[1] == me:
                    return "green", seg[2], 0
                return "conflict_green", seg[2], (me - seg[1]) % self.N - 1 if order == "fixed" else None
            nxt = seg[4]
            if seg[1] == me:
                return "yellow", seg[2], (self.N - 2) if order == "fixed" else None
            if nxt == me:
                return "conflict_yellow", seg[2], 0
            return "conflict_green", seg[2] + change, (me - nxt) % self.N - 1 if order == "fixed" else None
        raise AssertionError("no segment")


@pytest.mark.parametrize("order", ["fixed", "free"])
@pytest.mark.parametrize("seed", [1, 2, 3, 4])
def test_four_green_program_gives_no_false_certain_window(order, seed):
    rules = AgentTiming(min_green=5, max_green=12, yellow=3, decision_interval=1)
    agent = FourGreens(rules, order, seed)
    checked = given = 0
    for me in range(4):
        now = 0.0
        while now < 1400:
            state, since, between = agent.situation(me, now, order)
            if state == "green" and since > now:
                raise AssertionError("green in the future")
            w = committed_windows(state, since, now, rules, horizon=60.0, between=between)
            for s, e in w.certain:
                given += 1
                x = now + s + 0.05
                while x < now + e - 0.05:
                    checked += 1
                    assert agent.green_phase(x) == me, (order, seed, me, now, state, w.certain, x)
                    x += 0.25
            now += 0.5
    assert checked > 0 and given > 0      # the test has teeth: certain windows do occur


# ---------------------------------------------------------------- _movements with N greens (voce 61)
from drivenow.committed import _movements  # noqa: E402

# Three greens a, b, c; the yellows are NOT at the odd indices: phase 0 is the yellow of c.
THREE = ["rrrryy", "GGrrrr", "yyrrrr", "rrGGrr", "rryyrr", "rrrrGG"]


def _net(tmp_path, programs, links):
    """A minimal network file: ``programs`` light -> list of states, ``links`` light -> [(from, to)]."""
    parts = ["<net>"]
    for tl, states in programs.items():
        parts.append(f'<tlLogic id="{tl}" type="static" programID="0" offset="0">')
        parts += [f'<phase duration="30" state="{s}"/>' for s in states]
        parts.append("</tlLogic>")
    for tl, lst in links.items():
        for i, (frm, to) in enumerate(lst):
            parts.append(f'<connection from="{frm}" to="{to}" fromLane="0" toLane="0" tl="{tl}" linkIndex="{i}"/>')
    parts.append("</net>")
    path = tmp_path / "x.net.xml"
    path.write_text("".join(parts))
    return str(path)


THREE_LINKS = [("a", "x"), ("a", "y"), ("b", "x"), ("b", "y"), ("c", "x"), ("c", "y")]


def test_movements_read_three_greens_and_yellows_from_the_states(tmp_path):
    out = _movements(_net(tmp_path, {"J": THREE}, {"J": THREE_LINKS}))
    assert {k for k in out} == {(f, t) for f, t in THREE_LINKS} | {(f, None) for f in "abc"}
    a, b, c = out[("a", None)], out[("b", None)], out[("c", None)]
    assert (a.green, a.yellow, b.green, b.yellow, c.green, c.yellow) == (1, 2, 3, 4, 5, 0)
    assert a.order == b.order == c.order == (1, 3, 5)
    assert a.links == (0, 1) and c.links == (4, 5)


def test_movements_skip_a_light_with_fewer_than_two_greens_without_an_error(tmp_path):
    one = ["GGrr", "yyrr"]
    links = {"J": THREE_LINKS, "K": [("p", "q"), ("p", "r")]}
    out = _movements(_net(tmp_path, {"J": THREE, "K": one}, links))
    assert ("p", None) not in out and ("a", None) in out


def test_movements_skip_a_movement_green_in_two_phases(tmp_path):
    # links 0 and 1 are green in two phases each (a protected and a shared green): left out;
    # the movement of link 2 is green in one phase only: kept
    prog = ["Grr", "yrr", "rGr", "ryr", "GGr", "yyr", "rrG", "rry"]
    out = _movements(_net(tmp_path, {"J": prog}, {"J": [("a", "x"), ("b", "x"), ("c", "x")]}))
    assert ("a", None) not in out and ("b", None) not in out and ("c", None) in out


class Program:
    """A fake TraCI trafficlight in program mode: the phase, how long it lasts, when it ends."""

    def __init__(self, phase, elapsed, now, duration=30.0):
        self.phase, self.dur, self.end = phase, duration, now + duration - elapsed

    def getPhase(self, tl):
        return self.phase

    def getPhaseDuration(self, tl):
        return self.dur

    def getNextSwitch(self, tl):
        return self.end


def _src(tmp_path, program, order="fixed", **kw):
    net = _net(tmp_path, {"J": THREE}, {"J": THREE_LINKS})
    return CommittedSignalSource(SimpleNamespace(trafficlight=program), net, T, state_from="program",
                                 order=order, **kw)


@pytest.mark.parametrize("phase, expect", [
    (1, {"a": ("green", 0), "b": ("conflict_green", 0), "c": ("conflict_green", 1)}),
    (2, {"a": ("yellow", 1), "b": ("conflict_yellow", 0), "c": ("conflict_green", 0)}),
    (3, {"a": ("conflict_green", 1), "b": ("green", 0), "c": ("conflict_green", 0)}),
    (0, {"a": ("conflict_yellow", 0), "b": ("conflict_green", 0), "c": ("yellow", 1)}),
])
def test_program_state_with_three_greens_in_a_fixed_order(tmp_path, phase, expect):
    src = _src(tmp_path, Program(phase, elapsed=2.0, now=50.0))
    for edge, (kind, between) in expect.items():
        got_kind, since, got_between = src.state(src.movements[(edge, None)], 50.0)
        assert (got_kind, got_between) == (kind, between), edge
        if got_kind in ("green", "yellow", "conflict_yellow") or (phase in (1, 3) and got_kind == "conflict_green"):
            assert since == 48.0
        else:                       # the green that follows the yellow begins one change later
            assert since == 48.0 + T.yellow


def test_free_order_has_no_between_with_three_greens(tmp_path):
    src = _src(tmp_path, Program(1, 2.0, 50.0), order="free")
    assert src.state(src.movements[("b", None)], 50.0)[2] is None
    w = src.windows("b", None, 50.0)
    assert w.certain == []                 # a free agent may pick c first: nothing sure for b
    assert src.windows("a", None, 50.0).certain == [(0.0, 3.0)]    # the green in progress is sure


def test_fixed_order_gives_windows_for_three_greens_without_false_certainty(tmp_path):
    short = AgentTiming(min_green=5, max_green=8, yellow=3)
    net = _net(tmp_path, {"J": THREE}, {"J": THREE_LINKS})
    src = CommittedSignalSource(SimpleNamespace(trafficlight=Program(1, 0.0, 50.0)), net, short,
                                state_from="program", order="fixed")
    # c is two greens away: between = 1; sure from the latest start to the earliest end, hand check:
    # a ends 55 (min) .. 58 (max); b from 58..61, ends 63..69; c from 66 earliest, 72 latest; hold 71
    w = src.windows("c", None, 50.0)
    assert w.certain == []                          # latest start 72 is after the soonest end 71
    assert w.likely == [(22.0, 27.0)]


def test_order_must_be_known(tmp_path):
    with pytest.raises(ValueError):
        _src(tmp_path, Program(1, 0.0, 0.0), order="random")


class Show:
    """A fake light that shows the colours of the moment (colours mode, getPhase never read)."""

    def __init__(self):
        self.state = "GGrrrr"

    def getRedYellowGreenState(self, tl):
        return self.state


def _watch_three_greens(tmp_path, mode="certain", timing=T):
    """Observe a light of three greens each second: a green to t=9, its yellow 10-12, b green from 13."""
    net = _net(tmp_path, {"J": THREE}, {"J": THREE_LINKS})
    show = Show()
    src = CommittedSignalSource(SimpleNamespace(trafficlight=show), net, timing, mode=mode, state_from="colors")
    shows = {t: "GGrrrr" for t in range(0, 10)}
    shows.update({10: "yyrrrr", 11: "yyrrrr", 12: "yyrrrr"})
    shows.update({t: "rrGGrr" for t in range(13, 20)})
    return show, src, shows


def test_colours_with_three_greens_keep_the_green_in_progress_certain_and_nothing_else(tmp_path):
    show, src, shows = _watch_three_greens(tmp_path)
    for t in range(0, 14):
        show.state = shows[t]
        src.observe(float(t))
    out = src("b", None, 13.0)
    # b turned green in (12, 13]; the earlier start bounds the sure part: to the decision at 17, 4 s
    assert out is not None and out[0] == [(0.0, 4.0)] and out[2] is True
    assert src("a", None, 13.0) is None and src("c", None, 13.0) is None     # red: no certain window, no guess
    assert "J" in src.verified


def test_colours_with_three_greens_give_nothing_before_the_rules_are_seen(tmp_path):
    show, src, shows = _watch_three_greens(tmp_path)
    for t in range(0, 10):
        show.state = shows[t]
        src.observe(float(t))
    assert src("a", None, 9.0) is None and src("b", None, 9.0) is None and src("c", None, 9.0) is None


def test_colours_with_three_greens_refuse_wrong_rules(tmp_path):
    show, bad, shows = _watch_three_greens(
        tmp_path, timing=AgentTiming(min_green=5, max_green=60, yellow=0, decision_interval=1))
    for t in range(0, 14):
        show.state = shows[t]
        bad.observe(float(t))
    assert "J" in bad.inconsistent and bad("b", None, 13.0) is None      # a 3 s yellow is not 0 s


def test_fixed_order_is_wrong_for_an_agent_that_skips_a_phase_use_free():
    """Documented limit (voce 61): order="fixed" assumes that every phase between the green on and ours
    is shown. An agent that skips one makes the sum of the minimums too late: the certain window
    below is FALSE for that agent. Use order="free" (between=None) for agents that skip phases."""
    # a green since 100, b in between, c ours: the fixed order says c is green sure in 118..121
    w = committed_windows("conflict_green", since=100.0, now=100.0, timing=T6, between=1)
    assert w.certain == [(18.0, 21.0)]
    # The agent skips b: a ends at 105, yellow, c green 108..113 (its minimum), yellow, a again from 116.
    def truth_is_c(t):
        return 108.0 <= t < 113.0
    assert not truth_is_c(119.0)                      # at 119 c is NOT green, yet 119 is inside the sure window
    # free choice: no certain window at all, the promise cannot be wrong
    free = committed_windows("conflict_green", since=100.0, now=100.0, timing=T6, between=None)
    assert free.certain == []


def test_yellow_after_is_the_first_yellow_after_the_green_read_from_the_program():
    assert yellow_after(["GGrr", "yyrr", "rrGG", "rryy"], 0) == 1       # the classic program
    assert yellow_after(THREE, 3) == 4                                   # a green at an odd index
    assert yellow_after(THREE, 5) == 0                                   # the yellow wraps round
    assert yellow_after(["GGrr", "rrrr", "yyrr", "rrGG", "rryy"], 0) == 2   # an all-red first: no phase + 1
    assert yellow_after(THREE, 2) is None                                # not a green phase
    assert yellow_after(["GGrr", "rrGG"], 0) is None                    # no yellow at all


# --- Regression found by QA (bug fixed in 2d7c590) ---

def test_qa_free_order_during_another_yellow_promises_no_certain_green(tmp_path):
    """Free choice with three greens: while a's yellow is on, who follows is not known to this
    source (the program order is only an assumption), so b, which is next IN THE PROGRAM, must
    have no certain window. Regression found by QA: state() returns CONFLICT_YELLOW with between=0."""
    short = AgentTiming(min_green=5, max_green=8, yellow=3)
    net = _net(tmp_path, {"J": THREE}, {"J": THREE_LINKS})
    src = CommittedSignalSource(SimpleNamespace(trafficlight=Program(2, 1.0, 50.0)), net, short,
                                state_from="program", order="free")
    w = src.windows("b", None, 50.0)
    assert w.certain == [], w
