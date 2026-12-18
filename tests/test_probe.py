import datetime
import json
import os
import random
from zoneinfo import ZoneInfo

import pytest

from drivenow.probe import ProbeLearner


def drive(learner, cycle=90, green=40, anchor=1000.0, minutes=30, gap=6.0, seed=1, start=None, ask=False):
    """Cars arriving at a fixed-time light, as DriveNow cars would report them.

    With ``ask`` the timing is asked for every 10 s, as the advisor does while cars approach.
    """
    rng = random.Random(seed)
    t = anchor if start is None else start
    n = int(t)
    end = t + minutes * 60
    asked = t
    while t < end:
        n += 1
        vid = f"car{n}"
        if ask and t - asked >= 10:
            learner.timing("A", t)
            asked = t
        phase = (t - anchor) % cycle
        if phase < green - 2:
            learner.report(t, vid, "A", 0.0, 12.0, crossed=True)
        else:
            go = t + (cycle - phase)  # waits for the next green
            s = t
            while s < go:
                learner.report(s, vid, "A", 2.0, 0.0, crossed=False)
                s += 1.0
            learner.report(go + 1.0, vid, "A", 1.0, 3.0, crossed=False)  # drives off
            learner.report(go + 2.0, vid, "A", 0.0, 4.0, crossed=True)
        t += rng.expovariate(1 / gap)
    return end


def test_learns_a_fixed_cycle():
    p = ProbeLearner()
    end = drive(p)
    tm = p.timing("A", end)
    assert tm is not None and tm.level == "confirmed"
    assert tm.cycle == pytest.approx(90)
    assert tm.green == pytest.approx(40, abs=4)
    w = p.green_windows("A", end, 200)
    starts = [s for s, _ in w if s > 0]
    # The next green starts at the cycle boundary (within a couple of seconds).
    true_next = 90 - ((end - 1000.0) % 90)
    assert starts[0] == pytest.approx(true_next, abs=2.5)


def test_no_forecast_without_enough_reports():
    p = ProbeLearner()
    end = drive(p, minutes=2)
    assert p.green_windows("A", end, 120) is None
    assert p.green_windows("unknown", end, 120) is None


def levels_learner():
    return ProbeLearner(levels=True, confirm_cycles=8.0, confirm_clean=True)


def test_a_few_cycles_give_a_suspected_timing():
    p = levels_learner()
    end = drive(p, minutes=6)
    tm = p.timing("A", end)
    assert tm is not None and tm.level == "suspected"
    assert p.green_windows("A", end, 120) is not None
    # Without levels (the default) a few cycles give nothing yet.
    q = ProbeLearner()
    end = drive(q, minutes=6)
    assert q.timing("A", end) is None
    # Many cycles later the timing is confirmed.
    end = drive(p, minutes=20, start=end, seed=2)
    assert p.timing("A", end).level == "confirmed"


def test_no_forecast_for_an_irregular_light():
    p = ProbeLearner()
    rng = random.Random(3)
    t = 1000.0
    for i in range(400):
        # Green starts at random times: no fixed cycle to find.
        p.report(t, f"w{i}", "A", 2.0, 0.0, crossed=False)
        p.report(t + 1, f"w{i}", "A", 1.0, 3.0, crossed=False)
        p.report(t + 2, f"w{i}", "A", 0.0, 4.0, crossed=True)
        t += rng.uniform(15, 140)
    assert p.timing("A", t) is None


def test_steady_light_is_never_dropped():
    p = ProbeLearner()
    end = drive(p, minutes=60, ask=True)
    assert p.drops == []
    assert p.timing("A", end).cycle == pytest.approx(90)


def test_change_of_plan_is_noticed_and_learnt_again():
    p = ProbeLearner()
    change = drive(p, minutes=30, ask=True)
    assert p.timing("A", change).cycle == pytest.approx(90)
    # The city switches to a shorter cycle that starts elsewhere.
    end = drive(p, cycle=70, green=30, anchor=change + 25.0, start=change, minutes=20, seed=2, ask=True)
    assert len(p.drops) == 1
    assert change < p.drops[0][0] < change + 8 * 60   # noticed within a few minutes
    tm = p.timing("A", end)
    assert tm is not None and tm.cycle == pytest.approx(70)
    assert tm.green == pytest.approx(30, abs=4)


def _stand_in_green(p, tm, t, count):
    """``count`` seconds of a car standing at the line while ``tm`` says green, just before ``t``."""
    added, x = 0, t - 1
    while added < count:
        ph = (x - tm.anchor) % tm.cycle
        if 5 <= ph < tm.green - 3 and x not in p.red["A"]:
            p.red["A"].append(x)
            added += 1
        x -= 1
    p.red["A"].sort()
    p._fits.clear()


def test_some_cars_standing_in_the_forecast_green_make_it_suspected():
    p = levels_learner()
    end = drive(p, minutes=30)
    tm = p.timing("A", end)
    assert tm.level == "confirmed"
    reds = sum(1 for x in p.red["A"] if x >= end - p.recent)
    _stand_in_green(p, tm, end, int(0.25 * reds) + 1)   # about a fifth of the recent stops
    tm = p.timing("A", end)
    assert tm is not None and tm.level == "suspected" and p.drops == []


def test_many_cars_standing_in_the_forecast_green_drop_it():
    p = ProbeLearner()
    end = drive(p, minutes=30)
    tm = p.timing("A", end)
    reds = sum(1 for x in p.red["A"] if x >= end - p.recent)
    _stand_in_green(p, tm, end, reds)   # half of the recent stops
    p.timing("A", end)
    assert len(p.drops) == 1


def test_add_ordinato_report_in_disordine_come_quelli_in_ordine():
    # lotti arrivati in ritardo (passaggi di altri guidatori) non vengono buttati: stesse serie dell'ordine giusto
    rng = random.Random(5)
    tempi = [100.0 + 30.0 * i + rng.uniform(0, 3) for i in range(40)]
    ordinato, disordine = ProbeLearner(), ProbeLearner()
    for t in tempi:
        ordinato.attraversamento("e", t)
    mescolati = tempi[:]
    rng.shuffle(mescolati)
    for t in mescolati:
        disordine.attraversamento("e", t)
    assert disordine.green["e"] == ordinato.green["e"] == sorted(disordine.green["e"])
    assert len(ordinato.green["e"]) > 30
    # un solo rapporto per secondo anche tra vicini
    p = ProbeLearner()
    for t in (100.0, 100.4, 99.7, 101.5):
        p.attraversamento("e", t)
    assert p.green["e"] == [100.0, 101.5]         # 100.4 e 99.7 sono a meno di 1 s da 100.0: scartati


# -- voce 10: timings kept for the band and the kind of day --------------------------------------

TZ = ZoneInfo("Europe/Berlin")
NO_HOLIDAYS = (set(), set())


def local(y, m, d, h, mi=0):
    return datetime.datetime(y, m, d, h, mi, tzinfo=TZ).timestamp()


WED = local(2026, 12, 16, 16, 30)       # Wednesday, band 16-19, a working day


def learned(path, minutes=30):
    """A learner that has seen the light at 16:30-17:00 on a Wednesday, and its timing saved to ``path``."""
    from drivenow.probe_memory import salva_orari

    p = ProbeLearner()
    end = drive(p, anchor=WED, start=WED, minutes=minutes)
    assert p.timing("A", end).level == "confirmed"
    salva_orari(p, str(path), lambda t: t, end, TZ, NO_HOLIDAYS)
    return p, end


def test_saved_timing_starts_suspected_and_is_confirmed(tmp_path):
    from drivenow.probe_memory import carica_orari

    path = tmp_path / "orari.json"
    _, end = learned(path)
    now = end + 60
    priors = carica_orari(str(path), now, TZ, NO_HOLIDAYS, lambda u: u)
    assert set(priors) == {"A"} and priors["A"].level == "suspected"
    assert priors["A"].cycle == pytest.approx(90) and priors["A"].green == pytest.approx(40, abs=4)
    # With the suspected level on, it is used at once, for small changes, and it is right.
    q = levels_learner()
    q.seed_timing("A", priors["A"])
    tm = q.timing("A", now)
    assert tm is not None and tm.level == "suspected"
    w = q.green_windows("A", now, 200)
    true_next = 90 - ((now - WED) % 90)
    assert [s for s, _ in w if s > 0][0] == pytest.approx(true_next, abs=3)
    # The default learner (suspected levels off) does not use it before the cars confirm it.
    d = ProbeLearner()
    d.seed_timing("A", priors["A"])
    assert d.green_windows("A", now, 120) is None
    # Five minutes of cars that agree with it: confirmed, the default learner uses it too.
    later = drive(q, anchor=WED, start=now, minutes=6, seed=5, ask=True)
    assert q.timing("A", later).level == "confirmed" and q.drops == []
    drive(d, anchor=WED, start=now, minutes=6, seed=5, ask=True)
    assert d.green_windows("A", later, 120) is not None


def test_saved_timing_dropped_when_contradicted(tmp_path):
    from drivenow.probe_memory import carica_orari

    path = tmp_path / "orari.json"
    _, end = learned(path)
    now = end + 60
    q = ProbeLearner()
    q.seed_timing("A", carica_orari(str(path), now, TZ, NO_HOLIDAYS, lambda u: u)["A"])
    assert "A" in q.priors
    # The light now runs a 60 s cycle, not the saved 90 s.
    later = drive(q, cycle=60, green=30, anchor=WED + 17.0, start=now, minutes=8, seed=2, ask=True)
    assert "A" not in q.priors
    assert [e for _, e in q.drops].count("A") >= 1
    tm = q.timing("A", later)
    assert tm is not None and tm.cycle == pytest.approx(60)    # learnt again from the cars


def test_saved_by_band_and_day(tmp_path):
    from drivenow.probe_memory import carica_orari

    path = tmp_path / "orari.json"
    learned(path)
    load = lambda when: carica_orari(str(path), when, TZ, NO_HOLIDAYS, lambda u: u)
    assert set(load(local(2026, 12, 17, 17, 0))) == {"A"}      # Thursday, 17:00: same band, same kind of day
    assert load(local(2026, 12, 19, 17, 0)) == {}              # Saturday
    assert load(local(2026, 12, 20, 17, 0)) == {}              # Sunday
    assert load(local(2026, 12, 17, 10, 0)) == {}              # band 9-16
    assert load(local(2026, 12, 25, 17, 0)) == {}              # a holiday counts as a day off
    assert carica_orari(str(tmp_path / "nothing.json"), WED, TZ, NO_HOLIDAYS, lambda u: u) == {}


def test_json_roundtrip_atomic(tmp_path):
    from drivenow.probe_memory import salva_orari

    path = tmp_path / "orari.json"
    path.write_text(json.dumps({"altro": [1, 2], "versione": 1,
                                "orari": {"X": {"6-9": {"feriale": {"ciclo": 80, "fase": 3, "verde": 30,
                                                                   "livello": "confirmed", "osservazioni": 9,
                                                                   "giorno": 20000}}}}}))
    p = ProbeLearner()
    end = drive(p, anchor=WED, start=WED, minutes=30)
    salva_orari(p, str(path), lambda t: t, end, TZ, NO_HOLIDAYS)
    data = json.loads(path.read_text())
    assert data["altro"] == [1, 2] and data["versione"] == 1
    assert data["orari"]["X"]["6-9"]["feriale"]["ciclo"] == 80          # the other light is intact
    e = data["orari"]["A"]["16-19"]["feriale"]
    assert e["ciclo"] == 90 and 0 <= e["fase"] < 90 and 36 <= e["verde"] <= 44
    assert e["livello"] == "confirmed" and e["osservazioni"] >= 5 and isinstance(e["giorno"], int)
    assert os.listdir(tmp_path) == ["orari.json"]                       # no temporary file left behind


def test_time_zone_and_holidays_are_read_as_the_archive_does():
    from drivenow.probe_memory import fuso_e_festivi

    tz, festivi = fuso_e_festivi({})
    assert str(tz) == "Europe/Berlin" and festivi == (set(), set())
    tz, festivi = fuso_e_festivi({"DRIVENOW_TZ": "Europe/Rome", "DRIVENOW_FESTIVI": "10-03,2026-12-24"})
    assert str(tz) == "Europe/Rome" and (10, 3) in festivi[0] and datetime.date(2026, 12, 24) in festivi[1]
