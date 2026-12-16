import math

import pytest

from drivenow.glosa import (
    Control,
    DriverProfile,
    Margins,
    advise,
    arrival_time,
    band_for_window,
    coast_cap,
    constant_speed_band,
    effective_windows,
)

P = DriverProfile()
KMH = 1 / 3.6


def test_constant_speed_arrival():
    assert arrival_time(100, 10, 10, P) == pytest.approx(10)


def test_arrival_time_never_increases_with_speed():
    for d in (20, 80, 250, 600):
        for v0 in (0, 5, 10, 14):
            last = math.inf
            for i in range(1, 200):
                v = i * 0.1
                t = arrival_time(d, v0, v, P)
                assert t <= last + 1e-9, (d, v0, v)
                last = t


def test_coasting_transition_is_counted():
    # 14 -> 8 m/s at 0.7 m/s^2 takes 8.57 s over 94.3 m, then 105.7 m at 8 m/s.
    t = arrival_time(200, 14, 8, P)
    t1 = 6 / 0.7
    d1 = 11 * t1
    assert t == pytest.approx(t1 + (200 - d1) / 8)


def test_band_edges_hit_window_edges():
    d, v0, window = 300.0, 13.9, (25.0, 45.0)
    band = band_for_window(lambda v: arrival_time(d, v0, v, P), window, 2.0, 13.9)
    assert band is not None
    assert arrival_time(d, v0, band.low, P) == pytest.approx(window[1], abs=0.05)
    assert arrival_time(d, v0, band.high, P) == pytest.approx(window[0], abs=0.05)
    # Just outside the band lands outside the window.
    assert arrival_time(d, v0, band.high + 0.3, P) < window[0]
    assert arrival_time(d, v0, band.low - 0.3, P) > window[1]


def test_band_none_when_window_unreachable():
    # 100 m in less than 3 s would need more than 33 m/s.
    assert band_for_window(lambda v: arrival_time(100, 13.9, v, P), (0, 3), 2, 13.9) is None


def test_constant_speed_band_closed_form():
    b = constant_speed_band(300, (20, 30), 1, 20)
    assert b.low == pytest.approx(10)
    assert b.high == pytest.approx(15)


def test_queue_delays_green():
    m = Margins()
    raw = [(10.0, 40.0)]
    assert effective_windows(raw, m)[0][0] == pytest.approx(10 + m.after_green_start)
    queued = effective_windows(raw, m, queue_len=4)
    assert queued[0][0] == pytest.approx(10 + m.startup_lost_time + 4 * m.queue_headway)
    assert queued[0][1] == pytest.approx(40 - m.before_green_end)


def test_advise_green_reachable_at_limit():
    limit = 50 * KMH
    adv = advise([Control("signal", 200, "J", windows=[(-5, 40)])], limit, limit)
    assert adv.kind == "go"
    assert adv.high == pytest.approx(limit)
    assert adv.target == pytest.approx(limit)


def test_advise_slow_down_for_next_green():
    limit = 50 * KMH
    adv = advise([Control("signal", 300, "J", windows=[(30, 60)])], limit, limit)
    assert adv.kind == "slow"
    assert adv.low < adv.target < adv.high < limit
    eta = arrival_time(300, limit, adv.target, P)
    assert 30 + Margins().after_green_start <= eta <= 60 - Margins().before_green_end


def test_advise_red_unavoidable():
    limit = 50 * KMH
    # Green ends in 5 s, next green in 3 minutes: neither is reachable from 150 m.
    adv = advise([Control("signal", 150, "J", windows=[(-20, 5), (180, 210)])], limit, limit)
    assert adv.kind == "stop"
    assert adv.low is None and adv.high is None


def test_roundabout_caps_speed_by_coasting():
    limit = 50 * KMH
    entry = 25 * KMH
    adv = advise([Control("yield", 100, "R", entry_speed=entry)], limit, limit)
    assert adv.kind == "cap"
    assert adv.high == pytest.approx(min(limit, coast_cap(100, entry, P)))
    near = advise([Control("yield", 30, "R", entry_speed=entry)], limit, limit)
    assert near.high == pytest.approx(math.sqrt(entry ** 2 + 2 * P.coast_decel * 30))


def test_chained_signals_narrow_the_band():
    limit = 50 * KMH
    one = advise([Control("signal", 250, "A", windows=[(0, 60)])], limit, limit)
    two = advise(
        [Control("signal", 250, "A", windows=[(0, 60)]), Control("signal", 510, "B", windows=[(50, 70)])],
        limit, limit, max_signals=2,
    )
    assert one.kind == "go"
    assert two.controls_used == 2
    assert two.high < one.high


def test_gap_clear_keeps_the_usual_cap():
    # Main road empty: same advice as a plain give-way line.
    c = Control("gap", 80.0, "J", windows=[(0.0, 1e9)], entry_speed=20 * KMH)
    a = advise([c], 50 * KMH, 50 * KMH, P)
    assert a.kind == "cap"
    assert a.high == pytest.approx(coast_cap(80.0, 20 * KMH, P))


def test_gap_slows_to_arrive_after_the_main_road_car():
    # A main-road car blocks the junction for the next 12 s: arrive just after it.
    c = Control("gap", 120.0, "J", windows=[(12.0, 1e9)], entry_speed=20 * KMH)
    a = advise([c], 50 * KMH, 50 * KMH, P)
    assert a.kind == "slow"
    assert 12.0 <= a.eta <= 12.0 + Margins().target_buffer + 0.5
    assert a.target < 50 * KMH


def test_gap_unreachable_rolls_to_the_line():
    c = Control("gap", 40.0, "J", windows=[(60.0, 1e9)], entry_speed=20 * KMH)
    a = advise([c], 30 * KMH, 50 * KMH, P)
    assert a.kind == "stop"


def test_main_road_gaps_from_traffic():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    adv = Advisor(net)
    node = net.nodes["J02"]
    major = sorted(node.major)[0]
    length = net.edges[major].length
    # One car 50 m away at 10 m/s: arrives in 5 s, so the junction is busy from 1.5 s to 6.5 s.
    occ = {major: [(length - 50.0, 10.0)]}
    gaps = adv.main_road_gaps("J02", occ)
    assert gaps[0] == pytest.approx((0.0, 5.0 - adv.gap_before))
    assert gaps[1][0] == pytest.approx(5.0 + adv.gap_after)
    assert adv.main_road_gaps("J02", {}) == [(0.0, 1e9)]


def test_advisor_waits_for_the_gap_at_a_give_way_line():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    adv = Advisor(net)
    route = ["W2>J02", "J02>J12"]  # minor road, straight across the main road
    pos = net.edges["W2>J02"].length - 120.0
    # A queue-free main road: the usual cap.
    a, nc = adv.advise(route, 0, pos, 50 * KMH, 0.0, {})
    assert nc.kind == "yield" and a.kind in ("cap", "free")
    # A main-road car 80 m away at 10 m/s reaches the junction in 8 s, just when we would:
    # slow down and arrive after it.
    occ = {"N0>J02": [(net.edges["N0>J02"].length - 80.0, 10.0)]}
    a, _ = adv.advise(route, 0, pos, 50 * KMH, 0.0, occ)
    assert a.kind == "slow"
    assert a.eta >= 8.0 + adv.gap_after
    # The old behaviour is still available.
    adv.gap_aware = False
    a, _ = adv.advise(route, 0, pos, 50 * KMH, 0.0, occ)
    assert a.kind in ("cap", "free")


def test_right_turn_only_yields_to_traffic_heading_the_same_way():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    adv = Advisor(net)
    route = ["W2>J02", "J02>J01"]  # minor road, turning right
    pos = net.edges["W2>J02"].length - 120.0
    # Traffic from J01 drives away from J01: it does not feed the lane we turn into.
    far_side = {"J01>J02": [(net.edges["J01>J02"].length - 80.0, 10.0)]}
    assert "J02>J01" not in net.edges["J01>J02"].next_edges
    a, _ = adv.advise(route, 0, pos, 50 * KMH, 0.0, far_side)
    assert a.kind in ("cap", "free")
    same_way = {"N0>J02": [(net.edges["N0>J02"].length - 80.0, 10.0)]}
    a, _ = adv.advise(route, 0, pos, 50 * KMH, 0.0, same_way)
    assert a.kind == "slow"


def test_no_early_slowing_with_a_car_close_behind():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    adv = Advisor(net)
    route = ["W2>J02", "J02>J12"]
    pos = net.edges["W2>J02"].length - 120.0
    occ = {"N0>J02": [(net.edges["N0>J02"].length - 80.0, 10.0)],
           "W2>J02": [(pos - 15.0, 13.0), (pos, 13.9)]}  # a follower 15 m behind
    a, _ = adv.advise(route, 0, pos, 50 * KMH, 0.0, occ)
    assert a.kind in ("cap", "free")  # just the usual cap: do not hold the follower up
    adv.considerate = False
    a, _ = adv.advise(route, 0, pos, 50 * KMH, 0.0, occ)
    assert a.kind == "slow"


def test_coast_up_to_a_standing_queue():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    adv = Advisor(net)
    route = ["N0>J02"]  # main road towards a give-way junction, no light ahead
    pos = 0.0
    tail = 90.0
    occ = {"N0>J02": [(tail, 0.0)]}  # a car standing 90 m ahead
    a, _ = adv.advise(route, 0, pos, 50 * KMH, 0.0, occ)
    assert a.kind == "cap"
    assert a.high == pytest.approx(coast_cap(tail - 2.0, 0.0, P))
    adv.queue_aware = False
    a, _ = adv.advise(route, 0, pos, 50 * KMH, 0.0, occ)
    assert a.kind == "free"


def test_right_before_left_gives_way_to_the_right():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    node = net.nodes["J02"]
    node.right_before_left, node.major = True, set()
    adv = Advisor(net)
    route = ["W2>J02", "J02>J12"]  # heading east
    pos = net.edges["W2>J02"].length - 120.0
    from_right = [f for f in net.in_edges["J02"] if f != "W2>J02" and net.turn(f, "W2>J02") == "r"]
    from_left = [f for f in net.in_edges["J02"] if f != "W2>J02" and net.turn(f, "W2>J02") == "l"]
    assert from_right and from_left
    near = lambda e: {e: [(net.edges[e].length - 80.0, 10.0)]}
    a, _ = adv.advise(route, 0, pos, 50 * KMH, 0.0, near(from_right[0]))
    assert a.kind == "slow"
    a, _ = adv.advise(route, 0, pos, 50 * KMH, 0.0, near(from_left[0]))
    assert a.kind in ("cap", "free")


def test_queue_behind_a_light_counts_over_several_edges():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    adv = Advisor(net)
    route = ["N0>J02", "J02>J12"]  # through the give-way junction, then a light
    occ = {"J02>J12": [(net.edges["J02>J12"].length - 5.0 * k, 0.0) for k in range(1, 4)],
           "N0>J02": [(net.edges["N0>J02"].length - 3.0, 0.0)]}  # the queue spills back over J02
    controls, _ = adv.controls_ahead(route, 0, 0.0, 0.0, occ)
    sig = [c for c in controls if c.kind == "signal"][0]
    assert sig.queue_len == 4


def _light(windows, certain):
    return [Control("signal", 300.0, "L", windows=windows, certain=certain)]


def test_suspected_light_still_gives_a_small_slowdown():
    sure = advise(_light([(23, 60)], True), 50 * KMH, 50 * KMH)
    unsure = advise(_light([(23, 60)], False), 50 * KMH, 50 * KMH)
    assert sure.kind == "slow" and sure.target > 40 * KMH
    assert unsure.kind == "slow" and unsure.target == pytest.approx(sure.target)
    assert "uncertain:L" in unsure.notes


def test_suspected_light_never_asks_for_a_big_slowdown():
    sure = advise(_light([(40, 80)], True), 50 * KMH, 50 * KMH)
    unsure = advise(_light([(40, 80)], False), 50 * KMH, 50 * KMH)
    assert sure.kind == "slow" and sure.target < 30 * KMH
    assert unsure.kind == "free" and unsure.target == pytest.approx(50 * KMH)
    assert "uncertain-skipped:L" in unsure.notes


def test_suspected_light_never_makes_a_car_coast_to_its_line():
    assert advise(_light([(100, 120)], True), 50 * KMH, 50 * KMH).kind == "stop"
    assert advise(_light([(100, 120)], False), 50 * KMH, 50 * KMH).kind == "free"


def test_suspected_light_keeps_a_cap_from_a_roundabout_beyond():
    controls = _light([(100, 120)], False) + [Control("yield", 320.0, "R", entry_speed=25 * KMH)]
    a = advise(controls, 50 * KMH, 50 * KMH)
    assert a.kind == "free"  # the roundabout is 320 m away: nothing to cap yet
    near = _light([(100, 120)], False) + [Control("yield", 330.0, "R", entry_speed=25 * KMH)]
    near[0].distance, near[1].distance = 60.0, 90.0
    a = advise(near, 50 * KMH, 50 * KMH)
    assert a.kind == "cap" and a.target == pytest.approx(coast_cap(90.0, 25 * KMH, P))


def test_lift_off_early_for_slow_traffic_ahead():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    adv = Advisor(net)
    adv.slow_traffic = True
    route = ["N0>J02"]  # main road, no light ahead
    occ = {"N0>J02": [(60.0, 4.0)]}  # a car 60 m ahead at 14 km/h
    a, nc = adv.advise(route, 0, 0.0, 50 * KMH, 0.0, occ)
    gap = 60.0 - 2.0
    # Coasting from 50 to 14 km/h behind a moving car: v <= v_slow + sqrt(2 b gap).
    assert a.kind == "cap" and a.high == pytest.approx(4.0 + math.sqrt(2 * P.coast_decel * gap))
    assert nc.kind == "queue" and nc.distance == pytest.approx(gap) and nc.group == "14"
    # By default only a standing queue counts.
    adv.slow_traffic = False
    a, nc = adv.advise(route, 0, 0.0, 50 * KMH, 0.0, occ)
    assert a.kind == "free" and nc is None  # the main road has nothing else ahead


def test_traffic_only_a_little_slower_is_not_slow_traffic():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    adv = Advisor(demo_city())
    adv.slow_traffic = True
    a, _ = adv.advise(["N0>J02"], 0, 0.0, 50 * KMH, 0.0, {"N0>J02": [(60.0, 10.0)]})
    assert a.kind == "free"


def test_cars_before_the_slow_ones_count_too():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    adv = Advisor(demo_city())
    adv.slow_traffic = True
    occ = {"N0>J02": [(40.0, 12.0), (100.0, 0.0)]}  # a moving car, then a standing one
    a, nc = adv.advise(["N0>J02"], 0, 0.0, 50 * KMH, 0.0, occ)
    assert nc.kind == "queue" and nc.distance == pytest.approx(100.0 - adv.car_space - 2.0)


def test_the_queue_of_a_known_light_is_left_to_the_green_advice():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    adv = Advisor(net)
    adv.slow_traffic = True
    route = ["N0>J02", "J02>J12"]  # then a light with a known plan
    L = net.edges["J02>J12"].length
    at_light = {"J02>J12": [(L - 5.0 - 7.5 * k, 0.0) for k in range(3)]}
    controls, _ = adv.controls_ahead(route, 0, 0.0, 0.0, at_light, 50 * KMH)
    assert not any(c.node == "queue" for c in controls)
    # A car standing far before the light is not its queue: coast up to it.
    far = {"J02>J12": [(50.0, 0.0)]}
    controls, _ = adv.controls_ahead(route, 0, 0.0, 0.0, far, 50 * KMH)
    q = [c for c in controls if c.node == "queue"]
    assert q and q[0].shown_distance == pytest.approx(net.edges["N0>J02"].length + 50.0 - 2.0)
    # The default rule: any known light ahead switches the queue rule off.
    adv.slow_traffic = False
    controls, _ = adv.controls_ahead(route, 0, 0.0, 0.0, far, 50 * KMH)
    assert not any(c.node == "queue" for c in controls)


def test_the_panel_hears_about_a_standing_queue_with_the_default_rule():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    adv = Advisor(demo_city())
    a, nc = adv.advise(["N0>J02"], 0, 0.0, 50 * KMH, 0.0, {"N0>J02": [(90.0, 0.0)]})
    assert a.kind == "cap" and nc.kind == "queue" and nc.distance == pytest.approx(88.0) and nc.group == "0"


def test_intersect_windows():
    from drivenow.glosa import intersect_windows

    assert intersect_windows([(0, 10), (30, 40)], [(5, 35)]) == [(5, 10), (30, 35)]
    assert intersect_windows([(0, 10)], [(20, 30)]) == []


def _turn_advisor():
    """Demo city, with a light at J00 that is green at different times for each way out."""
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    ways = [n for n in net.edges["W0>J00"].next_edges if net.turn("W0>J00", n) != "t"]
    straight = next(n for n in ways if net.turn("W0>J00", n) == "s")
    turn = next(n for n in ways if n != straight)
    greens = {straight: [(0.0, 30.0)], turn: [(40.0, 70.0)]}

    def windows(edge, nxt, t):
        if edge != "W0>J00":
            return None
        return greens.get(nxt, [(0.0, 100.0)]), "g"

    return net, Advisor(net, windows_fn=windows), straight, turn


def test_without_a_route_the_car_is_assumed_to_go_straight_until_its_lane_tells():
    net, adv, straight, turn = _turn_advisor()
    route = ["W0>J00", turn]
    L = net.edges["W0>J00"].length
    adv.turns = "straight"
    guess, known = adv.guessed_route(route, 0, 0.0)
    assert guess[1] == straight and known == 1
    guess, known = adv.guessed_route(route, 0, L - 30.0)   # in the turning lane now
    assert guess[1] == turn and known == 2
    # Far from the line the advice follows the straight-on green, close to it the real one.
    c, _ = adv.controls_ahead(*_args(adv, route, 0.0))
    assert c[0].windows == [(0.0, 30.0)]


def _args(adv, route, pos):
    guess, _ = adv.guessed_route(route, 0, pos)
    return guess, 0, pos, 0.0, {}, 50 / 3.6


def test_common_green_is_the_green_every_way_out_shares():
    net, adv, straight, turn = _turn_advisor()
    adv.turns = "common"
    ways = [n for n in net.edges["W0>J00"].next_edges if net.turn("W0>J00", n) != "t"]
    c, _ = adv.controls_ahead(["W0>J00", straight], 0, 0.0, 0.0, {}, 0.0, ways)
    assert c[0].windows == []          # straight and turn are never green together here
    a, _ = adv.advise(["W0>J00", turn], 0, 0.0, 50 / 3.6, 0.0, {})
    assert a.kind == "stop"            # so far away, no speed is sure to get a green
    # In its lane the turn is known: only its own green counts, and no other way out.
    L = net.edges["W0>J00"].length
    guess, known = adv.guessed_route(["W0>J00", turn], 0, L - 30.0)
    assert known == 2
    c, _ = adv.controls_ahead(guess, 0, L - 30.0, 0.0, {}, 0.0, None)
    assert c[0].windows == [(40.0, 70.0)]


def test_common_green_reaches_a_light_beyond_the_current_edge():
    """The lanes split before the light: the light is one edge further on."""
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    before, first = "W2>J02", "J02>J12"   # a give-way junction, straight on, then the light J12 ...
    assert net.nodes[net.edges[before].to_node].kind != "signal" and net.turn(before, first) == "s"
    ways = [n for n in net.edges[first].next_edges if net.turn(first, n) != "t"]
    greens = {ways[0]: [(0.0, 30.0)], ways[1]: [(40.0, 70.0)]}

    def windows(edge, nxt, t):
        return (greens.get(nxt, [(0.0, 100.0)]), "g") if edge == first else None

    adv = Advisor(net, windows_fn=windows)
    adv.turns = "common"
    seen = {}
    orig = adv.controls_ahead

    def spy(*a, **k):
        seen["options"] = a[6] if len(a) > 6 else k.get("turn_options")
        return orig(*a, **k)

    adv.controls_ahead = spy
    adv.advise([before, first, ways[1]], 0, 0.0, 50 / 3.6, 0.0, {})
    assert sorted(seen["options"]) == sorted(ways)   # ... still two edges away


def test_main_road_gaps_are_not_trusted_when_cars_may_be_unseen():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    adv = Advisor(net)
    route = ["W2>J02", "J02>J12"]
    pos = net.edges["W2>J02"].length - 120.0
    occ = {"N0>J02": [(net.edges["N0>J02"].length - 80.0, 10.0)]}
    a, _ = adv.advise(route, 0, pos, 50 * KMH, 0.0, occ)
    assert a.kind == "slow"
    # Only some cars are seen: no slowing for a gap that may not be one, give way as usual.
    adv.gap_trust_fn = lambda node, t: False
    a, nc = adv.advise(route, 0, pos, 50 * KMH, 0.0, occ)
    assert nc.kind == "yield" and a.kind in ("cap", "free")


def test_slow_aggregated_traffic_delays_the_arrival():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    adv = Advisor(net)
    edge = next(e for e in net.edges.values() if net.nodes[e.to_node].kind == "signal")
    assert adv._traffic_ahead(edge.id, 0.0, {}, 0.0) == (0, 0.0)
    adv.segment_speed_fn = lambda e, t: 2.5 if e == edge.id else None
    queue, earliest = adv._traffic_ahead(edge.id, 0.0, {}, 0.0)
    assert queue == 0 and earliest == pytest.approx(edge.length / 2.5)
    # A seen leader that is slower still bounds it further.
    occ = {edge.id: [(edge.length - 10.0, 0.1 + 2.0)]}
    _, e2 = adv._traffic_ahead(edge.id, 0.0, occ, 0.0)
    assert e2 >= earliest


def _two_edges():
    from drivenow.network import demo_city
    net = demo_city()
    a = next(e for e in net.edges.values() if e.length > 150 and e.next_edges)
    b = net.edges[a.next_edges[0]]
    return net, a, b


def test_roadworks_ahead_cap_the_speed_without_hiding_what_follows():
    from drivenow.advisor import Advisor
    net, a, b = _two_edges()
    adv = Advisor(net)
    base_ctrl, _ = adv.controls_ahead([a.id, b.id], 0, 0.0, 0.0, {})
    adv.limit_fn = lambda e, t: 30 * KMH if e == b.id else None
    ctrl, first = adv.controls_ahead([a.id, b.id], 0, 0.0, 0.0, {})
    works = [c for c in ctrl if c.kind == "limit"]
    assert len(works) == 1 and works[0].distance == pytest.approx(a.length) and works[0].entry_speed == pytest.approx(30 * KMH)
    assert len(ctrl) == len(base_ctrl) + 1                     # the other controls are still there
    advice, nc = adv.advise([a.id, b.id], 0, a.length - 60.0, 50 * KMH, 0.0, {})
    assert advice.high <= coast_cap(60.0, 30 * KMH, P) + 1e-6
    # On the roadworks edge itself the temporary limit is the limit.
    advice, _ = adv.advise([b.id], 0, 0.0, 20 * KMH, 0.0, {})
    assert advice.high <= 30 * KMH + 1e-6


def test_a_closed_road_ahead_means_stopping_before_it():
    from drivenow.advisor import Advisor
    net, a, b = _two_edges()
    adv = Advisor(net)
    adv.blocked_fn = lambda e, t: e == b.id
    advice, nc = adv.advise([a.id, b.id], 0, a.length - 40.0, 50 * KMH, 0.0, {})
    assert nc.kind == "closure" and nc.distance == pytest.approx(40.0)
    assert advice.high <= coast_cap(38.0, 0.0, P) + 1e-6


def test_no_road_events_no_change():
    from drivenow.advisor import Advisor
    net, a, b = _two_edges()
    one, two = Advisor(net), Advisor(net)
    two.limit_fn = lambda e, t: None
    two.blocked_fn = lambda e, t: None
    for pos in (0.0, 50.0, a.length - 30.0):
        assert one.advise([a.id, b.id], 0, pos, 45 * KMH, 0.0, {}) == two.advise([a.id, b.id], 0, pos, 45 * KMH, 0.0, {})


def test_knowing_road_events_does_not_change_the_advice_at_an_ordinary_limit_drop():
    # Found running the US work zones: with road events known, an ordinary drop of the posted
    # limit (100 -> 56 km/h between two map edges) was treated as roadworks ahead. Only a
    # temporary limit lower than the street's own makes a "works" control.
    from drivenow.advisor import Advisor
    net, a, b = _two_edges()
    a.speed, b.speed = 100 * KMH, 56 * KMH
    one, two = Advisor(net), Advisor(net)
    two.limit_fn = lambda e, t: None
    two.blocked_fn = lambda e, t: None
    for pos in (0.0, 50.0, a.length - 80.0, a.length - 30.0):
        assert one.advise([a.id, b.id], 0, pos, 90 * KMH, 0.0, {}) == two.advise([a.id, b.id], 0, pos, 90 * KMH, 0.0, {})
    # A works limit equal to the street's own is no works ahead either.
    two.limit_fn = lambda e, t: 56 * KMH if e == b.id else None
    assert one.advise([a.id, b.id], 0, a.length - 80.0, 90 * KMH, 0.0, {}) == \
        two.advise([a.id, b.id], 0, a.length - 80.0, 90 * KMH, 0.0, {})


def test_no_speeding_up_just_before_a_zebra_crossing():
    # Hamburg's zebra crossings (open data): within 30 m before one the advice does not ask to
    # speed up, someone may step out; it does not lower the limit otherwise.
    from drivenow.advisor import Advisor
    net, a, b = _two_edges()
    plain, zebra = Advisor(net), Advisor(net)
    zebra.crossings_fn = lambda e: [20.0] if e == b.id else []
    far = (a.length - 200.0, 20 * KMH)
    assert plain.advise([a.id, b.id], 0, far[0], far[1], 0.0, {}) == zebra.advise([a.id, b.id], 0, far[0], far[1], 0.0, {})
    base, _ = plain.advise([a.id, b.id], 0, a.length - 5.0, 20 * KMH, 0.0, {})
    adv, nc = zebra.advise([a.id, b.id], 0, a.length - 5.0, 20 * KMH, 0.0, {})   # 25 m before it
    assert base.target > 20 * KMH                                  # it would speed up here
    assert adv.target == pytest.approx(20 * KMH) and nc.kind == "crossing" and nc.distance == pytest.approx(25.0)
    assert "hold:crossing" in adv.notes
    nocross = Advisor(net)
    nocross.crossings_fn = lambda e: []
    assert nocross.advise([a.id, b.id], 0, a.length - 5.0, 20 * KMH, 0.0, {})[0] == base


# -- N°1: a light without data hides the lights beyond it ---------------------------------

def test_unknown_light_hides_the_lights_beyond():
    v = 50 * KMH
    controls = [Control("unknown", 100.0, "U"), Control("signal", 400.0, "S", windows=[(0.0, 60.0)])]
    for n in (1, 2):
        a = advise(controls, v, v, P, Margins(), max_signals=n)
        assert a.kind == "cap"
        assert a.target == pytest.approx(coast_cap(100.0, 0.0, P))
        assert a.window is None and a.eta is None and a.controls_used == 0
        assert "unknown:U" in a.notes


def test_unknown_light_without_cap_leaves_the_speed_free():
    v = 50 * KMH
    beyond = Control("signal", 400.0, "S", windows=[(200.0, 230.0)])
    alone = advise([beyond], v, v, P)
    assert alone.kind in ("slow", "stop")
    a = advise([Control("unknown", 100.0, "U", entry_speed=math.inf), beyond], v, v, P)
    assert a.kind == "free" and a.target == pytest.approx(v)
    assert "unknown:U" in a.notes


def test_light_before_an_unknown_one_is_still_advised():
    v = 50 * KMH
    controls = [Control("signal", 200.0, "S", windows=[(20.0, 60.0)]),
                Control("unknown", 400.0, "U", entry_speed=math.inf)]
    a = advise(controls, v, v, P, max_signals=2)
    assert a.kind == "slow" and a.controls_used == 1
    assert "unknown:U" in a.notes


def test_suspected_light_beyond_an_unknown_one_is_not_used():
    v = 50 * KMH
    controls = [Control("unknown", 100.0, "U", entry_speed=math.inf),
                Control("signal", 300.0, "S", windows=[(100.0, 120.0)], certain=False)]
    a = advise(controls, v, v, P)
    assert a.kind in ("cap", "free")
    assert not any(n.startswith("uncertain") for n in a.notes)


def _route_windows(known):
    """Demo city route W0>J00 (210 m), J00>J10, J10>J20: windows only for the edges in ``known``."""
    def windows(edge, nxt, t):
        return known.get(edge)
    return windows


def test_advisor_blocks_lights_beyond_a_light_without_data():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    route = ["W0>J00", "J00>J10", "J10>J20"]
    adv = Advisor(net, windows_fn=_route_windows({"J00>J10": ([(0.0, 60.0)], "g")}))
    c, nc = adv.controls_ahead(route, 0, 110.0, 0.0, {}, 50 * KMH)
    assert [x.kind for x in c] == ["unknown"]
    assert nc.kind == "unknown" and nc.distance == pytest.approx(100.0) and nc.lights == []
    a, nc = adv.advise(route, 0, 110.0, 50 * KMH, 0.0, {})
    assert a.kind in ("free", "cap") and "unknown:J00" in a.notes
    assert nc.kind == "unknown"
    # The old behaviour, for experiments: the light without data is skipped.
    adv.unknown_lights = "ignore"
    c, _ = adv.controls_ahead(route, 0, 110.0, 0.0, {}, 50 * KMH)
    assert [x.kind for x in c][0] == "signal" and c[0].distance == pytest.approx(340.0)
    a, _ = adv.advise(route, 0, 110.0, 50 * KMH, 0.0, {})
    assert a.kind == "go"
    # With a cap at the light without data.
    adv.unknown_lights = "block"
    adv.unknown_entry = 10 * KMH
    a, _ = adv.advise(route, 0, 110.0, 50 * KMH, 0.0, {})
    assert a.kind == "cap" and a.high == pytest.approx(coast_cap(100.0, 10 * KMH, P))


def test_a_light_out_of_order_counts_as_without_data():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    route = ["W0>J00", "J00>J10", "J10>J20"]
    adv = Advisor(net)   # the demo plans: every light has data
    adv.signal_fault_fn = lambda e, t: e == "W0>J00"
    c, nc = adv.controls_ahead(route, 0, 110.0, 0.0, {}, 50 * KMH)
    assert [x.kind for x in c] == ["unknown"] and nc.kind == "unknown"
    a, _ = adv.advise(route, 0, 110.0, 50 * KMH, 0.0, {})
    assert a.kind in ("free", "cap") and "unknown:J00" in a.notes


def test_standing_queue_before_a_light_without_data_is_coasted_to():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    route = ["W0>J00", "J00>J10", "J10>J20"]
    adv = Advisor(net, windows_fn=_route_windows({"J00>J10": ([(0.0, 60.0)], "g")}))
    occ = {"W0>J00": [(100.0, 0.0)]}   # a car standing 100 m ahead, 110 m before the light J00
    a, nc = adv.advise(route, 0, 0.0, 50 * KMH, 0.0, occ)
    assert "yield:queue" in a.notes and nc.kind == "queue"
    adv.unknown_lights = "ignore"
    a, _ = adv.advise(route, 0, 0.0, 50 * KMH, 0.0, occ)
    assert "yield:queue" not in a.notes   # the known light beyond used to switch the queue rule off


def test_lights_without_data_everywhere_keep_the_old_free_advice():
    """A world without timings (no plans, no source): only notes and the panel change."""
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    route = ["W0>J00", "J00>J10", "J10>J20"]
    adv = Advisor(net, windows_fn=lambda e, n, t: None)
    a, nc = adv.advise(route, 0, 0.0, 50 * KMH, 0.0, {})
    assert a.kind == "free" and a.target == pytest.approx(50 * KMH)
    assert nc.kind == "unknown"


# -- N°4: distance from which the advice is active ------------------------------------

def test_far_light_ends_the_chain():
    v = 50 * KMH
    controls = [Control("signal", 200.0, "S", windows=[(20.0, 60.0)]), Control("far", 450.0, "F")]
    a = advise(controls, v, v, P, max_signals=2)
    assert a.controls_used == 1 and "far:F" in a.notes
    a = advise([Control("far", 600.0, "F")], v, v, P)
    assert a.kind == "free" and a.notes == ["far:F"] and a.target == pytest.approx(v)


def test_far_light_is_not_advised_until_within_activation():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    route = ["W0>J00", "J00>J10", "J10>J20"]
    adv = Advisor(net)
    adv.activation = 150.0
    c, nc = adv.controls_ahead(route, 0, 0.0, 0.0, {}, 50 * KMH)   # J00 at 210 m
    assert [x.kind for x in c] == ["far"] and nc.kind == "far" and nc.lights == []
    a, nc = adv.advise(route, 0, 0.0, 50 * KMH, 0.0, {})
    assert a.kind == "free" and "far:J00" in a.notes and nc.kind == "far"
    c, nc = adv.controls_ahead(route, 0, 100.0, 0.0, {}, 50 * KMH)   # J00 at 110 m
    assert c[0].kind == "signal" and nc.kind == "signal"
    a, _ = adv.advise(route, 0, 100.0, 50 * KMH, 0.0, {})
    assert a.kind in ("go", "slow", "stop")


def test_chain_stops_at_the_activation_distance():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    route = ["W0>J00", "J00>J10", "J10>J20"]
    adv = Advisor(net, max_signals=2)
    adv.activation = 300.0
    c, nc = adv.controls_ahead(route, 0, 0.0, 0.0, {}, 50 * KMH)    # J00 210 m, J10 450 m
    assert [x.kind for x in c] == ["signal", "far"]
    assert [l[0] for l in nc.lights] == ["J00"]
    a, _ = adv.advise(route, 0, 0.0, 50 * KMH, 0.0, {})
    assert a.controls_used <= 1


def test_no_activation_means_no_far_controls():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    route = ["W0>J00", "J00>J10", "J10>J20"]
    adv = Advisor(net, max_signals=3)
    for pos in (0.0, 50.0, 150.0, 200.0):
        c, _ = adv.controls_ahead(route, 0, pos, 0.0, {}, 50 * KMH)
        assert all(x.kind != "far" for x in c)


def test_far_comes_before_unknown():
    """A light without data beyond the activation distance is 'far', not 'unknown'."""
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    route = ["W0>J00", "J00>J10", "J10>J20"]
    adv = Advisor(net, windows_fn=lambda e, n, t: None)
    adv.activation = 150.0
    c, nc = adv.controls_ahead(route, 0, 0.0, 0.0, {}, 50 * KMH)
    assert [x.kind for x in c] == ["far"] and nc.kind == "far"


def test_speed_field_only_within_activation():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    full = Advisor(net).speed_field(0.0, {})
    adv = Advisor(net)
    adv.activation = 100.0
    field = adv.speed_field(0.0, {})
    assert set(field) == set(full)              # every controlled approach is still drawn ...
    for e, samples in field.items():
        assert samples                          # ... with at least the sample next to its line
        L = net.edges[e].length
        assert all(L - s[0] <= 100.0 for s in samples) or len(samples) == 1


# -- N°37: margin from the edges of the green, by source of the data ----------------------

def test_margin_7s_rejects_an_arrival_5s_before_the_green_ends():
    v = 50 * KMH
    d = v * 20.0                       # at the limit, the car arrives in 20 s
    plain = advise([Control("signal", d, "S", windows=[(-10.0, 25.0)])], v, v, P)
    assert plain.kind == "go"          # 1 s margin: 20 s is inside (-10, 24)
    wide = advise([Control("signal", d, "S", windows=[(-10.0, 25.0)], margin=7.0)], v, v, P)
    assert wide.kind == "stop"         # 7 s margin: only up to 18 s, out of reach at the limit
    assert wide.eta is None or not (18.0 < wide.eta < 25.0)


def test_margin_also_applies_after_the_green_starts():
    assert effective_windows([(5.0, 60.0)], Margins(), margin=7.0) == [(12.0, 53.0)]
    v = 50 * KMH
    a = advise([Control("signal", v * 10.0, "S", windows=[(5.0, 60.0)], margin=7.0)], v, v, P)
    assert a.eta is None or a.eta >= 12.0 - 1e-6     # an arrival at 10 s is not accepted


def test_queue_and_margin_take_the_larger():
    m = Margins()
    assert effective_windows([(10.0, 60.0)], m, queue_len=1, margin=7.0)[0][0] == pytest.approx(17.0)
    assert effective_windows([(10.0, 60.0)], m, queue_len=3, margin=7.0)[0][0] == pytest.approx(18.0)
    assert effective_windows([(10.0, 60.0)], m, queue_len=1)[0][0] == pytest.approx(14.0)   # as before
    assert effective_windows([(10.0, 60.0)], m)[0] == (11.0, 59.0)                          # as before


def test_forecast_windows_get_the_forecast_margin():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    route = ["W0>J00", "J00>J10"]
    w = [(0.0, 60.0)]
    cases = [
        ((w, "g"), (None, None)),                                # a plan or SPaT: 1 s as always
        ((w, "g", True, None, None, True), (5.0, 5.0)),          # a forecast
        ((w, "g", False), (None, 7.0)),                          # a suspected timing
        ((w, "g", False, None, None, True), (5.0, 7.0)),         # a suspected forecast: the wider
        ((w, "g", True, 0.93, None, False), (None, None)),       # quality alone is no forecast flag
    ]
    for sig, (only_forecast, both) in cases:
        adv = Advisor(net, windows_fn=lambda e, n, t, sig=sig: sig if e == "W0>J00" else None)
        c, _ = adv.controls_ahead(route, 0, 0.0, 0.0, {}, 50 * KMH)
        assert c[0].margin is None, sig                      # defaults: no change at all
        adv.forecast_margin = 5.0
        c, _ = adv.controls_ahead(route, 0, 0.0, 0.0, {}, 50 * KMH)
        assert c[0].margin == only_forecast, sig
        adv.likely_margin = 7.0
        c, _ = adv.controls_ahead(route, 0, 0.0, 0.0, {}, 50 * KMH)
        assert c[0].margin == both, sig


def test_common_green_keeps_the_forecast_flag():
    net, adv, straight, turn = _turn_advisor()
    greens = {straight: [(0.0, 30.0)], turn: [(0.0, 70.0)]}
    adv.windows_fn = lambda e, n, t: ((greens.get(n, [(0.0, 100.0)]), "g", True, None, None, True)
                                      if e == "W0>J00" else None)
    adv.forecast_margin = 5.0
    ways = [n for n in net.edges["W0>J00"].next_edges if net.turn("W0>J00", n) != "t"]
    c, _ = adv.controls_ahead(["W0>J00", straight], 0, 0.0, 0.0, {}, 0.0, ways)
    assert c[0].windows == [(0.0, 30.0)] and c[0].margin == 5.0


# -- Correzioni della revisione: tetti oltre un semaforo senza dati, uscite senza dati -------

def test_caps_beyond_an_unknown_light_still_apply_but_never_greens():
    v = 50 * KMH
    unknown = Control("unknown", 100.0, "U", entry_speed=math.inf)
    # A standing queue just beyond the light without data: coast up to it.
    a = advise([unknown, Control("yield", 130.0, "queue", entry_speed=0.0)], v, v, P)
    assert a.kind == "cap" and a.high == pytest.approx(coast_cap(130.0, 0.0, P))
    assert "unknown:U" in a.notes and "yield:queue" in a.notes
    # A roundabout beyond a light (known or not) beyond the unknown one: only its cap counts.
    near = Control("unknown", 40.0, "U", entry_speed=math.inf)
    sig = Control("signal", 60.0, "S", windows=[(200.0, 230.0)])
    a = advise([near, sig, Control("yield", 90.0, "R", entry_speed=25 * KMH)], v, v, P)
    assert a.kind == "cap" and a.controls_used == 0
    assert a.high == pytest.approx(coast_cap(90.0, 25 * KMH, P))
    # A give-way line with known gaps beyond it: its cap only, never its gaps as windows.
    gap = Control("gap", 60.0, "G", windows=[(30.0, 40.0)], entry_speed=20 * KMH)
    a = advise([near, gap], v, v, P)
    assert a.kind == "cap" and a.window is None and a.eta is None
    assert a.high == pytest.approx(coast_cap(60.0, 20 * KMH, P))
    # Nothing that caps beyond it: free, as before.
    a = advise([unknown, sig], v, v, P)
    assert a.kind == "free" and a.target == pytest.approx(v)


def test_nothing_after_a_far_light_is_used():
    v = 50 * KMH
    beyond = Control("signal", 300.0, "S", windows=[(200.0, 230.0)])
    assert advise([beyond], v, v, P).kind in ("slow", "stop")
    a = advise([Control("far", 100.0, "F"), beyond], v, v, P, max_signals=2)
    assert a.kind == "free" and a.controls_used == 0 and a.notes == ["far:F"]


def test_standing_queue_just_beyond_a_light_without_data_is_coasted_to():
    """Review: with 'block' a queue beyond the light without data used to be ignored."""
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    route = ["W0>J00", "J00>J10", "J10>J20"]
    adv = Advisor(net, windows_fn=lambda e, n, t: None)
    occ = {"J00>J10": [(30.0, 0.0), (37.0, 0.0)]}
    adv.unknown_lights = "ignore"
    old, _ = adv.advise(route, 0, 150.0, 50 * KMH, 0.0, occ)
    assert old.kind == "cap" and "yield:queue" in old.notes
    adv.unknown_lights = "block"
    a, nc = adv.advise(route, 0, 150.0, 50 * KMH, 0.0, occ)
    assert a.kind == "cap" and a.high == pytest.approx(old.high)
    assert "yield:queue" in a.notes and "unknown:J00" in a.notes and nc.kind == "queue"


def test_common_green_with_a_way_out_without_data_is_a_light_without_data():
    """Review: with turns='common' a way out without data must not be skipped."""
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    route = ["W0>J00", "J00>J10"]
    adv = Advisor(net, windows_fn=lambda e, n, t: ([(0.0, 60.0)], "g")
                  if e == "W0>J00" and n == "J00>J10" else None)
    adv.turns = "common"
    a, nc = adv.advise(route, 0, 0.0, 50 * KMH, 0.0, {})
    assert a.kind not in ("go", "slow", "stop") and "unknown:J00" in a.notes
    assert nc.kind == "unknown"
    adv.unknown_lights = "ignore"     # the old behaviour: only the ways out with data count
    a, _ = adv.advise(route, 0, 0.0, 50 * KMH, 0.0, {})
    assert a.kind == "go"


def test_speed_field_uses_the_forecast_margin():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    sig = ([(0.0, 30.0)], "g", True, None, None, True)
    adv = Advisor(net, windows_fn=lambda e, n, t: sig if e == "W0>J00" else None)
    plain = adv.speed_field(0.0, {})["W0>J00"]
    adv.forecast_margin = 7.0
    wide = adv.speed_field(0.0, {})["W0>J00"]
    assert plain != wide
    # Green until 30 s: with 7 s from the end, the band starting at the far end is narrower or gone.
    for (s, lo, hi), (_, lo2, hi2) in zip(plain, wide):
        if hi2 is not None:
            assert hi is not None and lo2 >= lo


# -- N°36: windows with probable stretches ---------------------------------------

def _probable(windows, sure, certain=True):
    return [Control("signal", 300.0, "L", windows=windows, certain=certain, sure_windows=sure)]


def test_sure_windows_none_is_old_behaviour():
    for w in ([(23, 60)], [(40, 80)], [(100, 120)]):
        assert advise(_probable(w, None), 50 * KMH, 50 * KMH) == advise(_light(w, True), 50 * KMH, 50 * KMH)


def test_probable_window_kept_for_a_small_change():
    full = advise(_probable([(23, 80)], [(26, 80)]), 50 * KMH, 50 * KMH)
    only_full = advise(_light([(23, 80)], True), 50 * KMH, 50 * KMH)
    only_sure = advise(_light([(26, 80)], True), 50 * KMH, 50 * KMH)
    assert full.kind == "slow" and full.target == pytest.approx(only_full.target)
    assert abs(full.target - only_sure.target) < 10 * KMH
    assert "probable:L" in full.notes


def test_probable_window_dropped_when_it_would_make_the_car_coast():
    # Even the probable green cannot be caught: the advice falls back to the certain
    # windows alone (here: no green at all), never "free" as for an unknown light.
    got = advise(_probable([(100, 120)], []), 50 * KMH, 50 * KMH)
    ref = advise(_light([], True), 50 * KMH, 50 * KMH)
    assert got.kind == ref.kind and got.target == pytest.approx(ref.target)
    assert got.kind == "stop"   # both are a stop: nothing to drop


def test_probable_window_cannot_raise_the_advice_much():
    # A probable green early in the window would let the car keep the limit; the
    # certain green alone asks for a much slower speed. The probable stretch may
    # change the advice by at most uncertain_drop, upwards as well as downwards.
    got = advise(_probable([(20, 80)], [(40, 80)]), 50 * KMH, 50 * KMH)
    full = advise(_light([(20, 80)], True), 50 * KMH, 50 * KMH)
    sure = advise(_light([(40, 80)], True), 50 * KMH, 50 * KMH)
    assert full.target - sure.target > 10 * KMH          # a large step upwards
    assert got.kind == sure.kind and got.target == pytest.approx(sure.target)
    assert "probable-dropped:L" in got.notes


def test_probable_green_cannot_turn_a_stop_into_a_slow():
    got = advise(_probable([(40, 80)], []), 50 * KMH, 50 * KMH)
    assert advise(_light([(40, 80)], True), 50 * KMH, 50 * KMH).kind == "slow"
    assert got.kind == "stop" and "probable-dropped:L" in got.notes


def test_probable_window_kept_when_both_reach_the_same_green_now():
    # Same advice with or without the probable stretch: it stays, whatever the kind.
    got = advise(_probable([(0, 80)], [(0, 60)]), 50 * KMH, 50 * KMH)
    assert got.kind == advise(_light([(0, 80)], True), 50 * KMH, 50 * KMH).kind
    assert "probable:L" in got.notes and "probable-dropped:L" not in got.notes


def test_probable_and_uncertain_light_still_can_be_left_out():
    # Probable stretches on a light whose forecast is also only "uncertain" (quality
    # between 0.5 and 0.9): the certain part decides, then the light may still be skipped.
    got = advise(_probable([(100, 120)], [(100, 120)], certain=False), 50 * KMH, 50 * KMH)
    assert got.kind == "free"


def test_common_green_keeps_sure_windows():
    from drivenow.advisor import Advisor
    from drivenow.network import demo_city

    net = demo_city()
    ways = [n for n in net.edges["W0>J00"].next_edges if net.turn("W0>J00", n) != "t"]
    straight = next(n for n in ways if net.turn("W0>J00", n) == "s")
    turn = next(n for n in ways if n != straight)
    greens = {straight: ([(0.0, 50.0)], [(0.0, 30.0)], 0.95), turn: ([(10.0, 70.0)], None, 0.8)}

    def windows(edge, nxt, t):
        if edge != "W0>J00":
            return None
        w, sure, q = greens.get(nxt, ([(0.0, 100.0)], None, None))
        return w, "g", q is None or q >= 0.9, q, sure

    adv = Advisor(net, windows_fn=windows)
    adv.turns = "common"
    c, _ = adv.controls_ahead(["W0>J00", straight], 0, 0.0, 0.0, {}, 0.0, ways)
    assert c[0].windows == [(10.0, 50.0)]
    assert c[0].sure_windows == [(10.0, 30.0)]   # the certain part of one way, all of the other
    assert c[0].certain is False                 # one way's forecast is only uncertain
    # Without any probable stretch the sure windows stay None.
    c, _ = adv.controls_ahead(["W0>J00", turn], 0, net.edges["W0>J00"].length - 30.0, 0.0, {}, 0.0, None)
    assert c[0].sure_windows is None and c[0].windows == [(10.0, 70.0)]
