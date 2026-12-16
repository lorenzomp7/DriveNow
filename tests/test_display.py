import pytest

from drivenow.display import AdviceDisplay
from drivenow.glosa import Advice

KMH = 1 / 3.6


def slow(target, low=20, high=40):
    return Advice("slow", low * KMH, high * KMH, target * KMH)


def test_small_wobbles_are_not_shown():
    d = AdviceDisplay()
    assert d.update(0.0, slow(31), "L").target == pytest.approx(31 * KMH)
    for i, v in enumerate((32, 30, 32.5, 29.5)):
        assert d.update(0.6 * (i + 1), slow(v), "L").target == pytest.approx(31 * KMH)
    assert d.update(4.0, slow(35), "L").target == pytest.approx(35 * KMH)
    assert d.changes == 2 and d.announcements == 1


def test_a_shown_speed_out_of_the_new_band_changes_at_once():
    d = AdviceDisplay()
    d.update(0.0, slow(31, 20, 40), "L")
    # The band shrinks: 31 km/h would now arrive on red.
    shown = d.update(0.6, slow(29, 20, 28), "L")
    assert shown.target == pytest.approx(29 * KMH)


def test_a_new_kind_must_last_before_it_is_shown():
    d = AdviceDisplay()
    d.update(0.0, Advice("go", None, 50 * KMH, 50 * KMH), "L")
    flicker = Advice("slow", 30 * KMH, 49 * KMH, 49 * KMH)
    assert d.update(0.6, flicker, "L").kind == "go"
    assert d.update(1.2, Advice("go", None, 50 * KMH, 50 * KMH), "L").kind == "go"
    assert d.update(1.8, flicker, "L").kind == "go"       # the 2 s start again
    assert d.update(3.0, flicker, "L").kind == "go"
    assert d.update(4.0, flicker, "L").kind == "slow"


def test_stop_and_a_new_control_are_shown_at_once():
    d = AdviceDisplay()
    d.update(0.0, slow(31), "L")
    assert d.update(0.6, Advice("stop", None, None, 20 * KMH), "L").kind == "stop"
    assert d.announce
    assert d.update(1.2, Advice("cap", None, 25 * KMH, 25 * KMH), "R").kind == "cap"


def test_announcements_keep_a_minimum_gap_unless_urgent():
    d = AdviceDisplay()
    d.update(0.0, slow(31), "L1")
    d.update(1.0, slow(31), "L2")                         # new control, but just announced
    assert not d.announce
    d.update(2.0, Advice("stop", None, None, 20 * KMH), "L2")
    assert d.announce                                      # urgent: announced anyway
    d.update(12.0, slow(25), "L3")
    assert d.announce
    assert d.announcements == 3


def test_rises_can_be_shown_sooner_than_drops():
    d = AdviceDisplay(deadband_up=1 * KMH, quick_up=True)
    d.update(0.0, slow(31), "L")
    assert d.update(0.6, slow(32.5), "L").target == pytest.approx(32.5 * KMH)   # up 1.5: shown
    assert d.update(1.2, slow(30.5), "L").target == pytest.approx(32.5 * KMH)   # down 2: not yet
    # A faster kind of advice shows at once.
    assert d.update(1.8, Advice("go", None, 50 * KMH, 50 * KMH), "L").kind == "go"


# ---------------------------------------------------------------- direction (punto 5)
from drivenow.display import advice_direction  # noqa: E402


def _adv(kind, low, high, target):
    return Advice(kind, None if low is None else low * KMH, None if high is None else high * KMH,
                  None if target is None else target * KMH)


@pytest.mark.parametrize("v,want", [
    (15, "accelera"), (26, "accelera"), (27.5, "mantieni"), (38, "mantieni"),
    (45.5, "mantieni"), (47, "rallenta"), (49, "rallenta"),
])
def test_direction_against_a_slow_band(v, want):
    assert advice_direction(v * KMH, _adv("slow", 30, 45, 38)) == want


def test_direction_go_band_and_stop():
    go = _adv("go", 20, 50, 50)
    assert advice_direction(10 * KMH, go) == "accelera"
    assert advice_direction(55 * KMH, go) == "rallenta"
    stop = _adv("stop", None, None, None)
    assert advice_direction(0.0, stop) == "aspetta"
    assert advice_direction(60 * KMH, stop) == "aspetta"


def test_direction_never_accelerate_without_a_lower_bound():
    free = _adv("free", None, 50, 50)
    assert advice_direction(30 * KMH, free) == "mantieni"
    assert advice_direction(60 * KMH, free) == "rallenta"
    assert advice_direction(40 * KMH, _adv("cap", None, 25, 25)) == "rallenta"


def test_direction_none_and_tolerance():
    assert advice_direction(10 * KMH, None) is None
    assert advice_direction(None, _adv("slow", 30, 45, 38)) is None
    assert advice_direction(29.9 * KMH, _adv("slow", 30, 45, 38), tolerance=0) == "accelera"


def test_direction_standing_car_restarts_calmly():
    # Standing in a queue: «accelera» would push the driver into the car ahead, and the old
    # «scendi a circa X km/h» made no sense either. 'riparti': when the queue moves, rise calmly.
    for kind, low in (("slow", 30), ("go", 0)):
        adv = _adv(kind, low, 45, 38)
        assert advice_direction(0.0, adv) == "riparti"
        assert advice_direction(0.9, adv) == "riparti"
    assert advice_direction(0.0, _adv("stop", None, None, None)) == "aspetta"
    assert advice_direction(0.0, _adv("free", None, 50, 50)) == "mantieni"


def test_direction_never_promises_a_green_from_probable_windows():
    # The advice rests on windows that are only probable (note uncertain:<node>): never
    # «Accelera … arrivi col verde».
    adv = _adv("slow", 30, 45, 38)
    adv.notes.append("uncertain:J00")
    assert advice_direction(15 * KMH, adv) == "incerto"
    assert advice_direction(38 * KMH, adv) == "mantieni"
    assert advice_direction(50 * KMH, adv) == "rallenta"
    skipped = _adv("slow", 30, 45, 38)
    skipped.notes.append("uncertain-skipped:J00")   # the probable windows were NOT used
    assert advice_direction(15 * KMH, skipped) == "accelera"


def test_direction_never_accelerate_towards_a_crossing_or_closure():
    adv = _adv("slow", 30, 45, 38)
    assert advice_direction(15 * KMH, adv, control="crossing") == "mantieni"
    assert advice_direction(15 * KMH, adv, control="closure") == "mantieni"
    assert advice_direction(15 * KMH, adv, control="signal") == "accelera"
    assert advice_direction(50 * KMH, adv, control="crossing") == "rallenta"


def test_vehicle_row_carries_the_direction_and_snapshot_moves_seen():
    from drivenow.advisor import NextControl
    from drivenow.network import demo_city
    from drivenow.simulation import Simulation, vehicle_row
    net = demo_city()
    edge = next(iter(net.edges))
    row = vehicle_row(net, "x", edge, 10.0, 15 * KMH, True, _adv("slow", 30, 45, 38),
                      NextControl("signal", "J00", 120.0, "a"))
    assert len(row) == 18 and row[17] == "accelera"
    assert vehicle_row(net, "y", edge, 10.0, 15 * KMH, False, None, None)[17] is None
    sim = Simulation(demo_city())
    for _ in range(50):
        sim.step()
    snap = sim.snapshot()
    assert snap["vehicles"], "nessun veicolo dopo 50 passi"
    for r in snap["vehicles"]:
        assert len(r) == 19
        assert r[17] in (None, "accelera", "mantieni", "rallenta", "aspetta")
        assert r[18] is None or isinstance(r[18], list)
