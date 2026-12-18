"""SUMO bridge tests. Skipped when SUMO is not installed."""

import os
import xml.etree.ElementTree as ET

import pytest

pytest.importorskip("traci")
pytest.importorskip("sumolib")

from drivenow.network import SIGNAL  # noqa: E402

HERE = os.path.dirname(__file__)
NET = os.path.join(HERE, "..", "data", "sumo", "2_2_intersections.net.xml")


@pytest.fixture(scope="module")
def world():
    try:
        from drivenow.sumo_world import SumoWorld

        w = SumoWorld(NET, demand=300, penetration=0.5, seed=3, label="drivenow_test")
    except RuntimeError as exc:
        pytest.skip(str(exc))
    yield w
    w.close()


def _links(node_id):
    root = ET.parse(NET).getroot()
    return {int(c.attrib["linkIndex"]): c.attrib["from"] for c in root.iter("connection") if c.attrib.get("tl") == node_id}


def test_sumo_lights_match_the_forecast(world):
    signals = [n for n in world.net.nodes.values() if n.kind == SIGNAL]
    links = {n.id: _links(n.id) for n in signals}
    checked = 0
    for _ in range(int(240 / world.dt)):
        world.step()
        for n in signals:
            state = world.sumo_state(n.id)
            # Skip the instant of a switch: SUMO and the plan may sit on either side.
            _, left = n.plan.locate(world.t)
            if left < world.dt * 1.5 or left > n.plan.phases[n.plan.locate(world.t)[0]].duration - world.dt * 1.5:
                continue
            for idx, frm in links[n.id].items():
                expected = n.plan.state(world.t, n.group_of[frm])
                got = {"G": "G", "g": "G", "y": "y"}.get(state[idx], "r")
                assert got == expected, (n.id, world.t, idx)
                checked += 1
    assert checked > 1000


def test_sumo_vehicles_get_advice(world):
    for _ in range(int(120 / world.dt)):
        world.step()
    snap = world.snapshot()
    assert snap["vehicles"]
    kinds = {row[7] for row in snap["vehicles"]}
    assert kinds - {0}, "some vehicle should be approaching a light"


# -- Piano N°6: contare tutte le auto; N°8: il GLOSA di SUMO come riferimento ------------------

def _sumo(label, **kw):
    from drivenow.sumo_world import SumoWorld

    try:
        return SumoWorld(NET, label=label, **kw)
    except RuntimeError as exc:
        pytest.skip(str(exc))


def _run(w, until):
    while w.t < until - 1e-9:
        w.step()


def test_sumo_travel_time_includes_depart_delay():
    # 1500 cars/h per entry, at least 2 s apart: the entries fill up and SUMO delays departures.
    w = _sumo("n6_delay", demand=1500, penetration=0.0, seed=2, duration=400)
    try:
        _run(w, 300)
        g = w.stats[False]
        assert g.trips > 20 and g.insertion_delay > 0
        assert abs(g.travel_time - (g.travel_time_on_road + g.insertion_delay)) < 1e-6
    finally:
        w.close()


def test_sumo_old_count_times_from_entering():
    # The count used before Piano N°6: travel time from entering the network, no entry wait.
    w = _sumo("n6_old", demand=1500, penetration=0.0, seed=2, duration=400, old_count=True)
    try:
        _run(w, 300)
        g = w.stats[False]
        assert g.trips > 20 and g.insertion_delay == 0
        assert g.travel_time == g.travel_time_on_road
    finally:
        w.close()


def test_sumo_finish_counts_pending_and_in_network():
    w = _sumo("n6_finish", demand=1500, penetration=1.0, seed=2, duration=400)
    try:
        _run(w, 200)
        on_road = len(w.vehicles)
        pending = len(w.conn.simulation.getPendingVehicles())
        assert on_road > 0 and pending > 0
        w.finish()
        w.finish()  # idempotent
        g = w.stats[True]
        assert g.unfinished == on_road + pending and g.unfinished_waiting == pending
        assert g.summary()["vehicles_total"] == g.trips + on_road + pending
        assert w.stats[False].unfinished == 0
    finally:
        w.close()


def test_sumo_run_until_empty_stops_generating_and_counts_everyone():
    w = _sumo("n6_empty", demand=600, penetration=0.5, seed=4, duration=900)
    try:
        _run(w, 120)
        t_cut = w.t
        w.run_until_empty(900)
        assert w.conn.simulation.getMinExpectedNumber() == 0
        assert not w.vehicles and w.t > t_cut
        total = sum(g.trips + g.unfinished for g in w.stats.values())
        # Every car due by the cut is counted, finished or not; none after it was let in.
        assert total == sum(1 for t in w.departs.values() if t <= t_cut + 1e-9)
        assert all(g.unfinished == 0 for g in w.stats.values())
    finally:
        w.close()


def test_glosa_args():
    from drivenow.sumo_world import glosa_args

    assert glosa_args(1.0, {"range": 300.0, "min-speed": 5.0, "max-speedfactor": 1.0}) == [
        "--device.glosa.probability", "1.0", "--device.glosa.deterministic", "true",
        "--device.glosa.range", "300.0", "--device.glosa.min-speed", "5.0",
        "--device.glosa.max-speedfactor", "1.0"]


def test_glosa_in_tripinfo():
    from drivenow.sumo_world import glosa_in_tripinfo

    xml = ('<tripinfos><tripinfo id="a" devices="tripinfo_a glosa_a"/>'
           '<tripinfo id="b" devices="tripinfo_b"/><tripinfo id="c" devices="glosa_c tripinfo_c"/></tripinfos>')
    assert glosa_in_tripinfo(xml) == (2, 3)


def test_sumo_glosa_baseline_equips_and_does_not_steer():
    w = _sumo("n8_glosa", demand=300, penetration=1.0, seed=3, duration=300, baseline="sumo-glosa")
    calls = []
    real = w.conn.vehicle.setSpeed
    w.conn.vehicle.setSpeed = lambda *a: calls.append(a) or real(*a)
    try:
        _run(w, 120)
        assert w.departed > 0 and w.glosa_equipped == w.departed
        for vid in list(w.vehicles)[:5]:
            assert float(w.conn.vehicle.getParameter(vid, "device.glosa.minSpeed")) == 5.0
        assert not calls
        assert all(v.advice is None for v in w.vehicles.values())
    finally:
        w.close()


def test_sumo_glosa_baseline_rejects_unknown_names():
    with pytest.raises(ValueError):
        _sumo("n8_bad", demand=300, penetration=1.0, seed=3, duration=60, baseline="glosa")


def test_sumo_glosa_long_range_reduces_stops():
    stops = {}
    for case, kw in (("none", {"penetration": 0.0}),
                     ("glosa", {"penetration": 1.0, "baseline": "sumo-glosa",
                                "glosa": {"range": 300.0, "min-speed": 5.0, "max-speedfactor": 1.0}})):
        w = _sumo(f"n8_stops_{case}", demand=300, seed=1, duration=300, **kw)
        try:
            _run(w, 300)
            w.run_until_empty(600)
            g = w.stats[case == "glosa"]
            stops[case] = g.stops / max(g.trips, 1)
        finally:
            w.close()
    assert stops["glosa"] < 0.6 * stops["none"]


def test_sumo_equipped_ids_same_across_cases():
    """The DriveNow cars depend on seed and id only: with 30 % they are among those of 60 %."""
    from drivenow.sumo_world import SumoWorld

    marked = {}
    for pen in (0.3, 0.6):
        try:
            w = SumoWorld(NET, demand=300, penetration=pen, seed=3, label=f"drivenow_equipped_{pen}")
        except RuntimeError as exc:
            pytest.skip(str(exc))
        try:
            for _ in range(int(120 / w.dt)):
                w.step()
            marked[pen] = {vid for vid, v in w.vehicles.items() if v.equipped}
            marked[(pen, "all")] = set(w.vehicles)
        finally:
            w.close()
    common = marked[(0.3, "all")] & marked[(0.6, "all")]
    assert common and marked[0.3] & common <= marked[0.6]
    assert all((vid in marked[0.3]) <= (vid in marked[0.6]) for vid in common)
