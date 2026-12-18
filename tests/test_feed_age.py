"""N°12: the age and the delay of the Hamburg feed (thresholds, the delayed view, gaps, the world's forecast)."""
from collections import Counter

import pytest

from drivenow.hamburg.signals import (AGE_MAX_S, AGE_SHIFT_S, CyclePredictor, SignalHistory, age_adjust,
                                      dropout_gaps, observed_at)


def synthetic(cycles=40):
    rows = []
    for k in range(cycles):
        t0 = 1000 + k * 60
        rows += [(t0, 0, 2), (t0 + 10, 3, 1), (t0 + 35, 2, 1), (t0 + 38, 1, 1)]
    return SignalHistory(rows)


WINDOWS = [(10.0, 35.0), (70.0, 95.0)]


def test_thresholds_are_the_documented_ones():
    assert (AGE_SHIFT_S, AGE_MAX_S) == (5.0, 30.0)


def test_age_zero_and_up_to_five_seconds_change_nothing():
    assert age_adjust(WINDOWS, 0) == (WINDOWS, True)
    assert age_adjust(WINDOWS, 5) == (WINDOWS, True)


def test_older_than_five_seconds_shifts_the_windows_and_makes_them_uncertain():
    w, ok = age_adjust(WINDOWS, 8)
    assert ok is False
    assert w == [(2.0, 27.0), (62.0, 87.0)]


def test_shifted_windows_are_cut_at_now_and_the_gone_ones_dropped():
    w, ok = age_adjust([(0.0, 6.0), (7.0, 20.0)], 8)
    assert ok is False
    assert w == [(0.0, 12.0)]   # (7, 20) -> (-1, 12) -> (0, 12); (0, 6) is gone
    assert age_adjust([(0.0, 6.0)], 8) == ([], False)


def test_thirty_seconds_still_shifts_and_beyond_gives_no_forecast():
    w, ok = age_adjust(WINDOWS, 30)
    assert ok is False and w[1] == (40.0, 65.0)
    assert age_adjust(WINDOWS, 30.1) == (None, False)


def test_observed_at_follows_the_delay_and_freezes_during_a_gap():
    gaps = [(100.0, 130.0)]
    assert observed_at(50, 2, gaps) == 48
    assert observed_at(110, 2, gaps) == 98     # the feed stopped at 100
    assert observed_at(129, 2, gaps) == 98
    assert observed_at(140, 2, gaps) == 138
    assert observed_at(50, 0, []) == 50


def test_dropout_gaps_are_deterministic_and_none_when_zero():
    assert dropout_gaps(1, 0, 3600) == []
    a = dropout_gaps(3, 12, 3600)
    assert a == dropout_gaps(3, 12, 3600)
    assert a != dropout_gaps(4, 12, 3600)
    assert a and all(5 <= b - s <= 60 for s, b in a)
    assert all(a[i][1] <= a[i + 1][0] for i in range(len(a) - 1))   # they do not overlap
    assert a[-1][0] < 3600


# -- the world's forecast, without SUMO ---------------------------------------------------

def make_world(delay=0.0, gaps=()):
    from drivenow.hamburg.world import HamburgWorld
    w = HamburgWorld.__new__(HamburgWorld)
    w.history = synthetic()
    w.predictor = CyclePredictor(w.history, {1: 2}, lookback_cycles=10)
    w.forecast, w.classes, w.quality_monitor = "predict", False, None
    w.T0 = 1000 + 25 * 60
    w._wcache, w.forecast_calls = {}, Counter()
    w.feed_delay, w.feed_gaps = delay, list(gaps)
    return w


def test_world_without_delay_is_the_old_forecast():
    w = make_world()
    wins, q, status, sure, obs, age = w._forecast(1, 5.0)
    assert wins[0] == pytest.approx((5, 30))
    assert (q, status, sure, age) == (None, "certain", None, 0.0)
    assert obs == w.T0 + 5.0


def test_world_with_small_delay_keeps_certain():
    w = make_world(delay=4.0)
    wins, _, status, _, obs, age = w._forecast(1, 5.0)
    assert age == pytest.approx(4.0) and obs == pytest.approx(w.T0 + 1.0)
    # Up to 5 s nothing is shifted (as agreed): the forecast made at the datum is read as of now.
    assert status == "certain" and wins[0] == pytest.approx((9, 34))


def test_world_with_delay_over_five_seconds_is_uncertain_and_shifted():
    w = make_world(delay=8.0)
    wins, _, status, _, obs, age = w._forecast(1, 5.0)
    assert status == "uncertain" and age == pytest.approx(8.0)
    assert obs == pytest.approx(w.T0 - 3.0)
    assert wins[0] == pytest.approx((5, 30), abs=1)    # a fixed cycle: the shift lands on the same green


def test_world_with_delay_over_thirty_seconds_gives_no_forecast():
    w = make_world(delay=31.0)
    assert w._forecast(1, 5.0)[0] is None
    w.move_ds, w.edge_ds, w.learn_lights = {}, {"e": 1}, False
    assert w._windows("e", None, 5.0) is None
    assert w.forecast_calls["too_old"] == 1


def test_world_advice_gets_uncertain_windows_when_the_data_is_old():
    w = make_world(delay=8.0)
    w.move_ds, w.edge_ds, w.learn_lights = {}, {"e": 1}, False
    sig = w._windows("e", None, 5.0)
    assert sig[2] is False and sig[5] is True     # not certain, but a forecast
    assert w.forecast_calls["uncertain"] == 1


def test_world_oracle_ignores_the_delay():
    w = make_world(delay=20.0)
    w.forecast = "oracle"
    wins, _, status, _, obs, age = w._forecast(1, 5.0)
    assert age == 0.0 and status == "certain" and obs == w.T0 + 5.0


# -- tools/forecast_accuracy.py: the offline measure follows the same rules as the world ----------

def _load_forecast_accuracy():
    import importlib.util
    import os
    path = os.path.join(os.path.dirname(__file__), "..", "tools", "forecast_accuracy.py")
    spec = importlib.util.spec_from_file_location("forecast_accuracy", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _ClassedStub:
    def classed_windows(self, ds, t, horizon):
        return [(10.0, 20.0, "certain"), (20.0, 35.0, "probable")]


def test_offline_forecast_with_small_delay_keeps_the_certain_windows():
    fa = _load_forecast_accuracy()
    w, sure = fa.forecast(_ClassedStub(), True, 1, 100.0, 120.0, 2.0)
    assert w == [(10.0, 35.0)]
    assert sure == [(10.0, 20.0)]      # not "all": the probable stretch stays out of certain_only
    w0, sure0 = fa.forecast(_ClassedStub(), True, 1, 100.0, 120.0, 0.0)
    assert (w, sure) == (w0, sure0)


def test_offline_forecast_over_five_seconds_has_no_certain_windows():
    fa = _load_forecast_accuracy()
    w, sure = fa.forecast(_ClassedStub(), True, 1, 100.0, 120.0, 8.0)
    assert w == [(2.0, 27.0)]
    assert sure == []


def test_world_over_five_seconds_has_no_certain_windows_with_classes():
    w = make_world(delay=8.0)
    w._predict_full = lambda ds, real, horizon: ([(10.0, 35.0)], [(10.0, 20.0)])
    wins, _, status, sure, _, _ = w._forecast(1, 5.0)
    assert status == "uncertain" and wins == [(2.0, 27.0)]
    assert sure == []                 # beyond 5 s nothing is certain any more, as in forecast_accuracy
    w = make_world(delay=4.0)
    w._predict_full = lambda ds, real, horizon: ([(10.0, 35.0)], [(10.0, 20.0)])
    assert w._forecast(1, 5.0)[3] == [(10.0, 20.0)]   # up to 5 s they stay


def test_world_feed_gaps_go_on_beyond_the_first_four_hours():
    w = make_world()
    w.feed_dropout, w.feed_seed, w._gaps_until, w.feed_gaps = 12.0, 3, 0.0, []
    w._extend_gaps(0.0)
    early = list(w.feed_gaps)
    assert early and max(b for _, b in early) - w.T0 <= 4 * 3600 + 60
    w._extend_gaps(6 * 3600.0)                 # six hours into the run
    assert any(a - w.T0 > 5 * 3600 for a, _ in w.feed_gaps)
    assert w.feed_gaps[:len(early)] == early   # the early gaps do not change
    flat = [x - w.T0 for g in w.feed_gaps for x in g]
    assert flat == pytest.approx([x for g in dropout_gaps(3, 12.0, w._gaps_until) for x in g])
    w.feed_delay = 0.0
    a, _ = w.feed_gaps[-1]
    t = a - w.T0 + 1.0                         # inside the last gap: the datum is the one from before it
    assert w._forecast(1, t)[5] == pytest.approx(1.0, abs=0.01)
