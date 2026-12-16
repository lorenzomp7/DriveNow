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
