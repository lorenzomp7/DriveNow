"""Road events in SUMO: in force only between their real start and end, closed lanes,
closed edges with the cars sent another way, and advice that does not know them.
Skipped when SUMO is not installed."""

import os

import pytest

pytest.importorskip("traci")

from drivenow.road_events import RoadEvent  # noqa: E402

NET = os.path.join(os.path.dirname(__file__), "..", "data", "sumo", "2_2_intersections.net.xml")
INNER = "intersectionNW___intersectionNE"
T0 = 1_800_000_000.0   # the events' clock at simulation time 0


def world(label, **kw):
    try:
        from drivenow.sumo_world import SumoWorld
        return SumoWorld(NET, demand=400, penetration=0.5, seed=5, label=label, **kw)
    except RuntimeError as exc:
        pytest.skip(str(exc))


def run_to(w, t):
    while w.t < t:
        w.step()


def test_a_dated_limit_applies_only_while_in_force_in_sumo_and_in_the_advice():
    w = world("ev_clock")
    try:
        w.clock0 = T0
        w.load_road_events([RoadEvent("wz", "roadworks", "test", [], start=T0 + 30, end=T0 + 90,
                                      speed_limit=5.0, edges=[INNER])])
        lane = INNER + "_0"
        before = w.conn.lane.getMaxSpeed(lane)
        assert before > 5.0
        run_to(w, 20)
        assert w.conn.lane.getMaxSpeed(lane) == pytest.approx(before)
        assert w.advisor.limit_fn(INNER, 20) is None
        run_to(w, 40)
        assert w.conn.lane.getMaxSpeed(lane) == pytest.approx(5.0)
        assert w.advisor.limit_fn(INNER, 40) == pytest.approx(5.0)
        run_to(w, 100)
        assert w.conn.lane.getMaxSpeed(lane) == pytest.approx(before)     # put back after the end
    finally:
        w.close()


def test_advice_that_does_not_know_the_roadworks_while_sumo_has_them():
    w = world("ev_unaware")
    try:
        w.road_events_advice = False
        w.load_road_events([RoadEvent("wz", "roadworks", "test", [], speed_limit=5.0, edges=[INNER])])
        assert w.advisor.limit_fn is None
        assert w.conn.lane.getMaxSpeed(INNER + "_0") == pytest.approx(5.0)
    finally:
        w.close()


def test_a_closed_edge_sends_the_cars_another_way():
    w = world("ev_closed")
    try:
        run_to(w, 60)
        w.load_road_events([RoadEvent("cl", "closure", "test", [], blocked=True, edges=[INNER])])
        run_to(w, 400)
        assert w.rerouted > 0
        for vid, veh in w.vehicles.items():
            assert INNER not in veh.route[veh.idx + 1:], vid
            assert veh.route == list(w.conn.vehicle.getRoute(vid))
        assert w.conn.lane.getDisallowed(INNER + "_0")
    finally:
        w.close()


def test_which_sumo_lanes_an_event_closes():
    from drivenow.sumo_world import SumoWorld
    idx = SumoWorld._closed_lane_indices
    assert idx(None, RoadEvent("a", "roadworks", "t", [], closed_lanes=[1], lane_count=2, lanes_closed=1), 2) == [1]
    assert idx(None, RoadEvent("b", "roadworks", "t", [], closed_lanes=[1], lane_count=3, lanes_closed=1), 2) == [0]
    assert idx(None, RoadEvent("c", "roadworks", "t", [], lanes_closed=3), 2) == [0]          # one stays open
    # "linker Fahrstreifen": the leftmost lane, whatever the number of lanes
    assert idx(None, RoadEvent("e", "restriction", "t", [], closed_lanes=[1], lanes_closed=1), 3) == [2]
    assert idx(None, RoadEvent("d", "closure", "t", [], blocked=True), 2) == [0, 1]


class _FakeVehicleApi:
    def __init__(self):
        self.removed = []

    def remove(self, vid):
        self.removed.append(vid)

    def unsubscribe(self, vid):
        pass


class _FakeConn:
    def __init__(self):
        self.vehicle = _FakeVehicleApi()


def _stub_world(t, generate_until, departs, waiting):
    """A SumoWorld without SUMO, enough for ``_reroute`` of cars waiting to enter."""
    from drivenow.simulation import GroupStats
    from drivenow.sumo_world import SumoWorld

    w = SumoWorld.__new__(SumoWorld)
    w.conn = _FakeConn()
    w.t, w.generate_until, w.departs = t, generate_until, dict(departs)
    w._waiting = set(waiting)
    w.vehicles, w._xy, w._internal, w.fleet = {}, {}, set(), None
    w.routes = {vid: ["closed", "b"] for vid in departs}
    w._closed_edges, w._lanes_shut = {"closed"}, set()
    w._closed, w.baseline, w.penetration, w.seed = False, None, 0.0, 1
    w.stats = {True: GroupStats(), False: GroupStats()}
    w.no_way_round = w.rerouted = 0
    w.old_count = False
    return w


def test_closure_counts_a_waiting_car_taken_out_from_its_scheduled_departure():
    w = _stub_world(t=100.0, generate_until=None, departs={"a": 60.0}, waiting=["a"])
    w._reroute(["a"], waiting=True)
    g = w.stats[False]
    assert w.conn.vehicle.removed == ["a"] and g.unfinished == 1 and g.unfinished_waiting == 1
    assert g.unfinished_time == 40.0   # from the scheduled departure, not from now


def test_closure_skips_cars_no_longer_waiting():
    # Cut by _cut_generation (or already on the road) in the same step: not counted twice.
    w = _stub_world(t=100.0, generate_until=50.0, departs={"a": 60.0}, waiting=[])
    w._reroute(["a"], waiting=True)
    assert w.conn.vehicle.removed == [] and w.stats[False].unfinished == 0 and w.no_way_round == 0


def test_closure_does_not_count_cars_scheduled_after_the_cut():
    w = _stub_world(t=100.0, generate_until=50.0, departs={"a": 40.0, "b": 70.0}, waiting=["a", "b"])
    w._reroute(["a", "b"], waiting=True)
    g = w.stats[False]
    assert sorted(w.conn.vehicle.removed) == ["a", "b"]
    assert g.unfinished == 1 and g.unfinished_time == 60.0


def test_closure_counts_a_car_loaded_before_its_departure_with_no_negative_time():
    # SUMO loads cars ahead of their departure: taken out before it, the car still counts, with 0 s.
    w = _stub_world(t=100.0, generate_until=None, departs={"a": 130.0}, waiting=["a"])
    w._reroute(["a"], waiting=True)
    g = w.stats[False]
    assert g.unfinished == 1 and g.unfinished_time == 0.0


def test_closure_with_the_old_count_counts_nobody_taken_out():
    w = _stub_world(t=100.0, generate_until=None, departs={"a": 60.0}, waiting=["a"])
    w.old_count = True
    w._reroute(["a"], waiting=True)
    assert w.conn.vehicle.removed == ["a"] and w.stats[False].unfinished == 0
