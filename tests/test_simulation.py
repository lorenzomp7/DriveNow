from drivenow.network import BORDER, SIGNAL, Edge, Network, Node
from drivenow.signals import Phase, SignalPlan
from drivenow.simulation import SimConfig, Simulation, Vehicle, static_network
from drivenow.network import demo_city


def one_light(red_for: float) -> Network:
    """W --400 m--> J --200 m--> E, with J red for ``red_for`` seconds, then green."""
    nodes = {
        "W": Node("W", -400, 0, BORDER, radius=0),
        "J": Node("J", 0, 0, SIGNAL, radius=0),
        "E": Node("E", 200, 0, BORDER, radius=0),
    }
    edges = {
        "a": Edge("a", "W", "J", 400, 50 / 3.6, [(-400, 0), (0, 0)], next_edges=["b"]),
        "b": Edge("b", "J", "E", 200, 50 / 3.6, [(0, 0), (200, 0)]),
    }
    nodes["J"].plan = SignalPlan([Phase(red_for, {"EW": "r"}), Phase(600, {"EW": "G"})])
    nodes["J"].group_of = {"a": "EW"}
    return Network(nodes, edges)


def drive(equipped: bool, red_for: float) -> Vehicle:
    net = one_light(red_for)
    sim = Simulation(net, SimConfig(demand=0))
    veh = Vehicle(0, ["a", "b"], equipped, 0.0, v=50 / 3.6)
    sim.vehicles.append(veh)
    sim.run(120)
    assert not sim.vehicles, "vehicle should have finished"
    return veh


def test_drivenow_driver_does_not_stop_when_a_band_exists():
    # 400 m at 50 km/h takes 29 s; red for 40 s. A slower cruise reaches the green.
    normal = drive(False, red_for=40)
    guided = drive(True, red_for=40)
    assert normal.stops == 1
    assert guided.stops == 0
    assert guided.brake_events == 0
    assert guided.brake_energy < normal.brake_energy / 5


def test_no_change_when_green_is_already_reachable():
    guided = drive(True, red_for=1)
    assert guided.stops == 0 and guided.brake_events == 0


def test_demo_city_runs_and_drivenow_brakes_less():
    totals = {}
    for pen in (0.0, 1.0):
        sim = Simulation(demo_city(), SimConfig(penetration=pen, seed=5))
        sim.run(1200)
        totals[pen] = sim.stats[pen > 0.5].summary()
        snap = sim.snapshot()
        assert snap["vehicles"] and snap["signals"]
    assert totals[1.0]["trips"] > 200 and totals[0.0]["trips"] > 200
    assert totals[1.0]["stops"] < totals[0.0]["stops"] * 0.7
    assert totals[1.0]["brake_energy_kj"] < totals[0.0]["brake_energy_kj"] * 0.6


def test_cars_turning_into_the_same_street_take_turns():
    """W->J and S->J both lead into J->E, green for both: the cars must not end up on top of each other."""
    nodes = {
        "W": Node("W", -300, 0, BORDER, radius=0),
        "S": Node("S", 0, -300, BORDER, radius=0),
        "J": Node("J", 0, 0, SIGNAL, radius=0),
        "E": Node("E", 300, 0, BORDER, radius=0),
    }
    edges = {
        "w": Edge("w", "W", "J", 300, 50 / 3.6, [(-300, 0), (0, 0)], next_edges=["e"]),
        "s": Edge("s", "S", "J", 300, 50 / 3.6, [(0, -300), (0, 0)], next_edges=["e"]),
        "e": Edge("e", "J", "E", 300, 50 / 3.6, [(0, 0), (300, 0)]),
    }
    nodes["J"].plan = SignalPlan([Phase(600, {"A": "G"})])
    nodes["J"].group_of = {"w": "A", "s": "A"}
    sim = Simulation(Network(nodes, edges), SimConfig(demand=0))
    a = Vehicle(0, ["w", "e"], False, 0.0, v=50 / 3.6)
    b = Vehicle(1, ["s", "e"], False, 0.0, pos=1.0, v=50 / 3.6)
    sim.vehicles += [a, b]
    closest = float("inf")
    for _ in range(400):
        sim.step()
        on_e = sorted((v for v in sim.vehicles if v.edge == "e"), key=lambda v: v.pos)
        if len(on_e) == 2:
            closest = min(closest, on_e[1].pos - on_e[0].pos - 4.5)
    assert closest > 1.5


# -- Piano N°6: contare tutte le auto -------------------------------------------------------

def _queued(sim) -> int:
    return sum(len(q) for q in sim.queues.values())


def _counted(sim) -> int:
    return sum(g.trips + g.unfinished for g in sim.stats.values())


def test_entry_queue_keeps_every_generated_car():
    # Red for 600 s, 1500 cars/h on the single entry: the 400 m street fills up and the
    # cars that cannot get in wait at the entry instead of disappearing.
    sim = Simulation(one_light(600), SimConfig(demand=1500, seed=1, penetration=0.0))
    sim.run(300)
    assert 80 < sim.generated < 170          # 1500/h for 300 s = 125 expected
    assert sim.generated == len(sim.vehicles) + _queued(sim) + _counted(sim)
    assert _queued(sim) >= 50
    head = sim.queues["a"][0]
    assert head.t_request is not None and sim.t - head.t_request > 100   # it has been waiting


def test_old_count_drops_cars():
    sim = Simulation(one_light(600), SimConfig(demand=1500, seed=1, penetration=0.0, entry_queue=False))
    sim.run(300)
    assert len(sim.vehicles) + _counted(sim) < 100     # the street holds ~60; the rest were dropped
    assert _queued(sim) == 0


def test_group_stats_counts_request_time():
    from drivenow.simulation import GroupStats

    g = GroupStats()
    g.add(Vehicle(0, ["a"], False, 10.0, t_request=4.0), 50.0)
    s = g.summary()
    assert s["travel_time"] == 46.0 and s["travel_time_on_road"] == 40.0 and s["insertion_delay"] == 6.0
    g2 = GroupStats()
    g2.add(Vehicle(1, ["a"], False, 10.0), 50.0)            # no request time: as before
    assert g2.summary()["travel_time"] == 40.0 and g2.summary()["insertion_delay"] == 0.0
    g.add_unfinished(Vehicle(2, ["a"], False, 20.0, t_request=20.0), 60.0, entered=False)
    s = g.summary()
    assert s["vehicles_total"] == 2 and s["unfinished"] == 1 and s["unfinished_waiting"] == 1
    assert s["trips"] == 1 and s["unfinished_time"] == 40.0
    assert s["travel_time_all"] == round((46.0 + 40.0) / 2, 1)


def test_finish_counts_cars_on_the_road_and_waiting():
    sim = Simulation(one_light(600), SimConfig(demand=1500, seed=1, penetration=0.0))
    sim.run(300)
    on_road, waiting = len(sim.vehicles), _queued(sim)
    sim.finish()
    sim.finish()   # idempotent
    g = sim.stats[False]
    assert g.unfinished == on_road + waiting and g.unfinished_waiting == waiting
    assert g.summary()["vehicles_total"] == sim.generated


def test_run_until_empty_counts_everyone():
    sim = Simulation(demo_city(), SimConfig(seed=5))
    sim.run(300)
    sim.run_until_empty(1800)
    assert not sim.vehicles and _queued(sim) == 0
    total = sum(g.summary()["vehicles_total"] for g in sim.stats.values())
    assert total == sim.generated
    assert all(g.unfinished == 0 for g in sim.stats.values())
    t_end = sim.t
    sim.run(60)                 # generation stays stopped
    assert sim.generated == total and sim.t > t_end


def test_entry_queue_cap_for_live_server():
    sim = Simulation(one_light(600), SimConfig(demand=3000, seed=2, entry_queue_max=5))
    sim.run(300)
    assert _queued(sim) <= 5 and sim.rejected > 0
    assert sim.snapshot()["stats"]["queued"] == _queued(sim)


# ---------------------------------------------------------------- controllers (voce 23)
import pytest  # noqa: E402

from drivenow.signals import AdaptivePlan, two_group_plan  # noqa: E402


def _signal_nodes(net):
    return [n for n in net.nodes.values() if n.kind == SIGNAL and n.plan is not None]


def test_default_control_is_fixed_and_the_demo_plans_stay_signal_plans():
    assert SimConfig().control == "fixed"
    sim = Simulation(demo_city(), SimConfig(seed=1))
    nodes = _signal_nodes(sim.net)
    assert nodes and all(type(n.plan) is SignalPlan for n in nodes)


@pytest.mark.parametrize("control", ["maxpressure", "longest"])
def test_adaptive_control_replaces_the_plans_without_touching_the_network_given(control):
    net = demo_city()
    sim = Simulation(net, SimConfig(seed=1, control=control))
    assert all(isinstance(n.plan, AdaptivePlan) for n in _signal_nodes(sim.net))
    assert all(type(n.plan) is SignalPlan for n in _signal_nodes(net))      # the caller's network is unchanged
    assert sim.advisor.net is sim.net


def test_unknown_control_is_refused():
    with pytest.raises(ValueError):
        Simulation(demo_city(), SimConfig(control="roundrobin"))


def _two_roads(bs_stopped):
    """Approaches a (group A) and b (group B) into J, one exit e; ``bs_stopped`` cars queue on b."""
    nodes = {
        "A": Node("A", -400, 0, BORDER, radius=0),
        "B": Node("B", 0, -400, BORDER, radius=0),
        "J": Node("J", 0, 0, SIGNAL, radius=0),
        "E": Node("E", 200, 0, BORDER, radius=0),
    }
    edges = {
        "a": Edge("a", "A", "J", 400, 50 / 3.6, [(-400, 0), (0, 0)], next_edges=["e"]),
        "b": Edge("b", "B", "J", 400, 50 / 3.6, [(0, -400), (0, 0)], next_edges=["e"]),
        "e": Edge("e", "J", "E", 200, 50 / 3.6, [(0, 0), (200, 0)]),
    }
    nodes["J"].plan = two_group_plan(40, 40, groups=("A", "B"))
    nodes["J"].group_of = {"a": "A", "b": "B"}
    return Network(nodes, edges)


def test_the_controller_reads_the_stopped_cars_on_the_approaches():
    # Group B starts red with three cars standing at the line, A has none: at the first decision
    # allowed (10 s) Max Pressure gives B the green: yellow for A at 10 s, all red, green for B from 15 s.
    sim = Simulation(_two_roads(3), SimConfig(demand=0, control="maxpressure"))
    for i, pos in enumerate((395.0, 385.0, 375.0)):
        sim.vehicles.append(Vehicle(i, ["b", "e"], False, 0.0, pos=pos, v=0.0))
    plan = sim.net.nodes["J"].plan
    sim.run(9.8)
    assert plan.state(sim.t, "A") == "G" and plan.state(sim.t, "B") == "r"
    sim.run(0.6)
    assert plan.state(sim.t, "A") == "y"
    sim.run(3.0)
    assert plan.state(sim.t, "B") == "r"           # the plan's 2 s of all red (t = 13.4)
    sim.run(2.0)
    assert plan.state(sim.t, "B") == "G"           # green from 15 s


@pytest.mark.parametrize("control", ["maxpressure", "longest"])
def test_demo_runs_300_seconds_with_trips_and_is_deterministic(control):
    outs = []
    for _ in range(2):
        sim = Simulation(demo_city(), SimConfig(penetration=0.5, seed=3, control=control))
        sim.run(300)
        outs.append((sim.stats[True].summary(), sim.stats[False].summary(), sim.snapshot()["signals"]))
    assert outs[0] == outs[1]
    assert outs[0][0]["trips"] + outs[0][1]["trips"] > 0
    snap = Simulation(demo_city(), SimConfig(control=control))
    assert all(n["cycle"] is None for n in static_network(snap.net)["nodes"] if n["kind"] == SIGNAL)


def test_fixed_control_is_what_it_was():
    a = Simulation(demo_city(), SimConfig(seed=4))
    b = Simulation(demo_city(), SimConfig(seed=4, control="fixed"))
    a.run(120)
    b.run(120)
    assert a.stats[False].summary() == b.stats[False].summary() and a.snapshot() == b.snapshot()


@pytest.mark.parametrize("control", ["maxpressure", "longest"])
@pytest.mark.parametrize("seed", [1, 2])
def test_adaptive_lights_promise_no_false_green_to_the_advice(control, seed):
    """Voce 7, parte 2: in the internal simulator the advice gets the certain windows of the adaptive
    plans (the same committed_windows as for an agent). Every window handed to the advice is checked
    against what the light really shows when the car gets there: 0 s of false green."""
    sim = Simulation(demo_city(), SimConfig(penetration=1.0, seed=seed, control=control))
    promised = {}
    handed = [0]
    for node in _signal_nodes(sim.net):
        plan = node.plan

        def rec(t, group, horizon=240.0, _orig=plan.green_windows, _key=node.id):
            w = _orig(t, group, horizon)
            handed[0] += len(w)
            promised.setdefault((_key, group), []).extend((t + s, t + e) for s, e in w)
            return w

        plan.green_windows = rec
    false_s = 0.0
    for _ in range(int(600 / sim.cfg.dt)):
        sim.step()
        for (nid, group), wins in promised.items():
            wins[:] = [w for w in wins if w[1] > sim.t - 1.0]
            plan = sim.net.nodes[nid].plan
            if any(s + 0.05 < sim.t < e - 0.05 for s, e in wins) and plan.state(sim.t, group) != "G":
                false_s += sim.cfg.dt
    assert handed[0] > 0
    assert false_s == 0.0
    done = sim.stats[True].summary()["trips"]
    assert done > 0


def test_the_controller_reads_each_movement_with_its_own_downstream_queue():
    # Two approaches, two different exits: a -> e1 and b -> e2. Four cars stand on e1 (the exit of a),
    # none on e2; two stand on a and three on b. Pressure: a 2 - 4 = -2, b 3 - 0 = 3.
    nodes = {"A": Node("A", -400, 0, BORDER, radius=0), "B": Node("B", 0, -400, BORDER, radius=0),
             "J": Node("J", 0, 0, SIGNAL, radius=0), "E1": Node("E1", 400, 0, BORDER, radius=0),
             "E2": Node("E2", 0, 400, BORDER, radius=0)}
    edges = {"a": Edge("a", "A", "J", 400, 14.0, [(-400, 0), (0, 0)], next_edges=["e1"]),
             "b": Edge("b", "B", "J", 400, 14.0, [(0, -400), (0, 0)], next_edges=["e2"]),
             "e1": Edge("e1", "J", "E1", 400, 14.0, [(0, 0), (400, 0)]),
             "e2": Edge("e2", "J", "E2", 400, 14.0, [(0, 0), (0, 400)])}
    nodes["J"].plan = two_group_plan(40, 40, groups=("A", "B"))
    nodes["J"].group_of = {"a": "A", "b": "B"}
    sim = Simulation(Network(nodes, edges), SimConfig(demand=0, control="maxpressure"))
    n = 0
    for edge, route, count in (("a", ["a", "e1"], 2), ("b", ["b", "e2"], 3), ("e1", ["e1"], 4)):
        for k in range(count):
            sim.vehicles.append(Vehicle(n, route, False, 0.0, idx=route.index(edge), pos=50.0 + 10 * k, v=0.0))
            n += 1
    seen = {}
    plan = sim.net.nodes["J"].plan
    real = plan.update
    plan.update = lambda t, q, movements=None: (seen.update(q=q, m=movements), real(t, q, movements))
    sim._control(sim._by_edge())
    assert seen["q"]["A"][0] == 2.0 and seen["q"]["B"][0] == 3.0
    assert seen["m"]["A"] == [(2.0, 4.0)] and seen["m"]["B"] == [(3.0, 0.0)]


# -- voce 9: the same cars and the same DriveNow cars in every case compared ----------------

def test_equipped_hash_is_stable_and_nested():
    from drivenow.simulation import equipped

    assert equipped(3, 17, 0.4) == equipped(3, 17, 0.4)
    assert not any(equipped(1, i, 0.0) for i in range(500))
    assert all(equipped(1, i, 1.0) for i in range(500))
    low = {i for i in range(2000) if equipped(5, i, 0.3)}
    high = {i for i in range(2000) if equipped(5, i, 0.6)}
    assert low <= high and low != high
    share = sum(equipped(7, i, 0.5) for i in range(10000)) / 10000
    assert 0.48 <= share <= 0.52
    # Another seed picks other cars.
    assert {i for i in range(200) if equipped(1, i, 0.5)} != {i for i in range(200) if equipped(2, i, 0.5)}


def _collect(sim, seconds):
    """(id, time asked, entry, equipped) of every car generated, whatever the advice did."""
    seen = {}
    for _ in range(int(seconds / sim.cfg.dt)):
        sim.step()
        for v in list(sim.vehicles) + [x for q in sim.queues.values() for x in q]:
            if v.id >= 0:
                seen.setdefault(v.id, (v.id, v.t_request, v.route[0], v.equipped))
    return sorted(seen.values())


def _cars_seen(light_timing: bool, seconds: float = 300.0):
    sim = Simulation(demo_city(), SimConfig(seed=3, penetration=0.5, demand=220, pedestrians=200,
                                            double_parking=30, light_timing=light_timing))
    return _collect(sim, seconds), sim


def test_same_arrivals_and_equipped_ids_whatever_the_advice():
    a, sim_a = _cars_seen(True)
    b, sim_b = _cars_seen(False)
    assert len(a) > 50 and a == b
    assert any(x[3] for x in a) and not all(x[3] for x in a)
    assert sim_a.generated == sim_b.generated


def test_arrivals_do_not_depend_on_penetration():
    runs = [_collect(Simulation(demo_city(), SimConfig(seed=2, penetration=pen, demand=300)), 120)
            for pen in (0.0, 0.5, 1.0)]
    assert [x[:3] for x in runs[0]] == [x[:3] for x in runs[1]] == [x[:3] for x in runs[2]]
    assert not any(x[3] for x in runs[0]) and all(x[3] for x in runs[2])
    assert {x[0] for x in runs[1] if x[3]} <= {x[0] for x in runs[2] if x[3]}


def test_demand_change_still_applies():
    sim = Simulation(demo_city(), SimConfig(seed=4, demand=600))
    sim.run(60)
    before = sim.generated
    assert before > 0
    sim.cfg.demand = 0
    sim.run(120)
    assert sim.generated == before        # no new car enters after the change
    sim.cfg.demand = 600
    sim.run(120)
    assert sim.generated > before          # and the new demand applies again


def test_generate_arrivals_is_the_same_whatever_the_chunks():
    from drivenow.simulation import arrivals_sha256, generate_arrivals

    net = demo_city()
    whole = generate_arrivals(net, 220.0, 0.2, 9, 0.0, 1200.0, 0)
    first = generate_arrivals(net, 220.0, 0.2, 9, 0.0, 600.0, 0)
    second = generate_arrivals(net, 220.0, 0.2, 9, 600.0, 1200.0, len(first))
    assert first + second == whole
    assert [a.vid for a in whole] == list(range(len(whole)))
    assert all(whole[i].t <= whole[i + 1].t for i in range(len(whole) - 1))
    assert all(net.nodes[net.edges[a.route[-1]].to_node].kind == BORDER for a in whole)
    assert arrivals_sha256(whole) == arrivals_sha256(list(whole))
    assert arrivals_sha256(whole) != arrivals_sha256(generate_arrivals(net, 220.0, 0.2, 10, 0.0, 1200.0, 0))


def test_double_parked_cars_have_negative_ids_outside_the_trips():
    sim = Simulation(demo_city(), SimConfig(seed=1, demand=220, double_parking=3600))
    ids = set()
    for _ in range(int(240 / sim.cfg.dt)):
        sim.step()
        ids.update(v.id for v in sim.vehicles)
    parked = {i for i in ids if i < 0}
    trips = {i for i in ids if i >= 0}
    assert parked and trips
    assert len(parked) == len(set(parked))


def test_released_arrivals_are_dropped_but_ids_and_times_stay_the_same(monkeypatch):
    import drivenow.simulation as simmod
    monkeypatch.setattr(simmod, "ARRIVAL_TRIM", 20)

    def make(keep):
        s = Simulation(demo_city(), SimConfig(seed=5, demand=240, dt=1.0))
        s.keep_arrivals = keep
        return s

    kept, trimmed = make(True), make(False)
    for _ in range(3):                      # 30 simulated minutes, in pieces (the real demo runs for hours)
        kept.run(600)
        trimmed.run(600)
    assert kept.generated == trimmed.generated and kept.generated > 100
    assert trimmed._arrivals_dropped > 100
    assert len(trimmed._arrivals) < 0.5 * len(kept._arrivals)   # bounded: a block ahead plus a few released
    off = trimmed._arrivals_dropped
    assert off + len(trimmed._arrivals) == len(kept._arrivals)
    assert kept._arrivals[off:off + len(trimmed._arrivals)] == trimmed._arrivals   # same ids, same instants
    assert [a.vid for a in kept._arrivals] == list(range(kept._arrivals[0].vid, kept._arrivals[0].vid + len(kept._arrivals)))
