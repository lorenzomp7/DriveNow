"""The forecast flag ([5] of the windows_fn contract) of the lights learned from the cars."""

from types import SimpleNamespace

import pytest

pytest.importorskip("traci")

from drivenow.hamburg.world import HamburgWorld  # noqa: E402
from drivenow.wzdx_world import WzdxWorld  # noqa: E402


def _probe(windows, level="confirmed"):
    return SimpleNamespace(green_windows=lambda e, t, h: windows,
                           timing=lambda e, t: SimpleNamespace(level=level))


def test_hamburg_lights_learned_from_the_cars_are_a_forecast():
    me = SimpleNamespace(move_ds={}, edge_ds={}, learn_lights=True, _probe_edges={"e"},
                         probe=_probe([(5.0, 30.0)]))
    sig = HamburgWorld._windows(me, "e", None, 0.0)
    assert len(sig) == 6 and sig[5] is True and sig[2] is True
    me.probe = _probe([(5.0, 30.0)], level="suspected")
    assert HamburgWorld._windows(me, "e", None, 0.0)[2] is False
    me.probe = _probe(None)
    assert HamburgWorld._windows(me, "e", None, 0.0) is None


def test_wzdx_lights_learned_from_the_cars_are_a_forecast():
    me = SimpleNamespace(_probe_edges={"e"}, probe=_probe([(5.0, 30.0)]))
    sig = WzdxWorld._learned_windows(me, "e", None, 0.0)
    assert len(sig) == 6 and sig[5] is True
    me.probe = _probe(None)
    assert WzdxWorld._learned_windows(me, "e", None, 0.0) is None
    assert WzdxWorld._learned_windows(me, "x", None, 0.0) is None
