"""The experiment tools count every car (Piano N°6), or as before with ``--old-count``."""

import argparse
import importlib.util
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _tool(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "tools", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _perception_args(**kw):
    a = dict(minutes=2.0, demand=900.0, double_parking=0.0, pedestrians=0.0, careless=0.0,
             drain=0.0, old_count=False)
    a.update(kw)
    return argparse.Namespace(**a)


def test_perception_experiment_counts_unfinished_cars():
    pe = _tool("perception_experiment")
    _, _, _, s, _ = pe.run(("demo", "x", {"penetration": 0.0}, _perception_args(), 1))
    assert s["unfinished"] > 0 and s["vehicles_total"] == s["trips"] + s["unfinished"]


def test_perception_experiment_drain_empties_the_network():
    pe = _tool("perception_experiment")
    _, _, _, s, _ = pe.run(("demo", "x", {"penetration": 0.0}, _perception_args(drain=10.0), 1))
    _, _, _, cut, _ = pe.run(("demo", "x", {"penetration": 0.0}, _perception_args(), 1))
    assert s["unfinished"] == 0 and s["trips"] == s["vehicles_total"] == cut["vehicles_total"] > cut["trips"]


def test_perception_experiment_old_count():
    pe = _tool("perception_experiment")
    _, _, _, s, _ = pe.run(("demo", "x", {"penetration": 0.0}, _perception_args(old_count=True), 1))
    assert s["unfinished"] == 0 and s["insertion_delay"] == 0 and s["trips"] > 0


def test_record_replay_old_count(monkeypatch):
    rr = _tool("record_replay")
    seen = []
    real = rr.Simulation

    def capture(net, cfg):
        seen.append(cfg)
        return real(net, cfg)

    monkeypatch.setattr(rr, "Simulation", capture)
    rr.record(0.02, 0.5, 0.0, 1, old_count=True)
    rr.record(0.02, 0.5, 0.0, 1)
    assert [c.entry_queue for c in seen] == [False, True]


def _wzdx(tmp_path, *extra):
    pytest.importorskip("traci")
    out = tmp_path / "r.json"
    cmd = [sys.executable, os.path.join(ROOT, "tools", "wzdx_experiment.py"), "none",
           "--scenario", "modot-44-66-7th-st-lp-44-mo-66", "--minutes", "1.5", "--warmup", "0",
           "--out", str(out), *extra]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if p.returncode and "SUMO" in (p.stderr + p.stdout):
        pytest.skip("SUMO not available")
    assert p.returncode == 0, p.stderr[-2000:]
    return json.loads(out.read_text())


def test_wzdx_experiment_counts_every_car_and_drains(tmp_path):
    r = _wzdx(tmp_path, "--drain", "10")
    o = r["others"]
    assert r["count"].startswith("every car") and r["still_in_network"] == 0
    assert o["unfinished"] == 0 and o["trips"] == o["vehicles_total"] > 0


def test_wzdx_experiment_old_count(tmp_path):
    r = _wzdx(tmp_path, "--old-count")
    o = r["others"]
    assert r["count"].startswith("previous") and o["unfinished"] == 0 and o["insertion_delay"] == 0
    assert r["still_in_network"] > 0   # the cars on the road at the end are simply not counted


def test_demo_experiment_rounds_the_mean_car_counts():
    de = _tool("demo_experiment")
    row = {"penetration": 0.0, "seeds": 3, "trips": 1178.33, "vehicles_total": 1257.67}
    for k in ("travel_time", "insertion_delay", "stops", "brake_events", "brake_energy_kj"):
        row[k], row[k + "_sd"] = 1.0, 0.1
    meta = {"demand": 220, "minutes": 30, "drain": 0, "seeds": [1, 2, 3], "old_count": True}
    text = de.markdown([row], meta)
    assert "| 1178 / 1258 |" in text and "1178.33" not in text


# ---------------------------------------------------------------- voce 23: three controllers on the demo town
def test_demo_experiment_runs_one_controller_and_records_everything():
    de = _tool("demo_experiment")
    row = de.run(2, 1.0, minutes=2, demand=220.0, drain=0, old_count=False, control="maxpressure")
    assert row["control"] == "maxpressure" and row["seed"] == 2 and row["penetration"] == 1.0
    assert row["minutes"] == 2 and row["demand"] == 220.0 and row["warmup_s"] == 0
    assert row["trips"] > 0 and row["scenario"] == "demo_city"
    assert de.run(2, 0.0, 2, 220.0, 0, False)["control"] == "fixed"        # the default is the fixed plan


def test_demo_experiment_summary_keeps_controllers_apart():
    de = _tool("demo_experiment")
    rows = []
    for control, base in (("fixed", 10.0), ("longest", 20.0)):
        for seed, extra in ((1, 0.0), (2, 2.0)):
            r = {"control": control, "penetration": 1.0, "seed": seed}
            r.update({k: base + extra for k in de.KEYS})
            rows.append(r)
    out = de.summarise(rows)
    assert [(r["control"], r["penetration"], r["seeds"]) for r in out] == [("fixed", 1.0, 2), ("longest", 1.0, 2)]
    assert out[0]["stops"] == 11.0 and out[1]["stops"] == 21.0


def test_demo_experiment_compares_the_three_controllers(tmp_path):
    de = _tool("demo_experiment")
    out = tmp_path / "confronto"
    assert de.main(["--compare-controls", "--seeds", "1", "2", "--minutes", "1", "--drain", "0",
                    "--out", str(out)]) == 0
    data = json.loads((tmp_path / "confronto.json").read_text())
    rows = data["runs"]
    assert len(rows) == 3 * 2 * 2                                 # 3 controllers x (0 %, 100 %) x 2 seeds
    assert {r["control"] for r in rows} == {"fixed", "maxpressure", "longest"}
    assert {(r["seed"], r["penetration"]) for r in rows} == {(1, 0.0), (1, 1.0), (2, 0.0), (2, 1.0)}
    assert all(r["warmup_s"] == 0 and r["minutes"] == 1 and r["demand"] == 220.0 for r in rows)
    assert data["meta"]["seeds"] == [1, 2] and len(data["summary"]) == 6
    text = (tmp_path / "confronto.md").read_text()
    for word in ("maxpressure", "longest", "fixed", "riscaldamento", "Viaggi"):
        assert word in text


def test_demo_experiment_single_control_option(tmp_path):
    de = _tool("demo_experiment")
    assert de.main(["--control", "longest", "--seeds", "1", "--minutes", "1", "--drain", "0", "--penetrations", "0",
                    "--out", str(tmp_path / "x")]) == 0
    rows = json.loads((tmp_path / "x.json").read_text())["runs"]
    assert [r["control"] for r in rows] == ["longest"]


# ---------------------------------------------------------------- voce 9: the same cars in every case
def test_demo_experiment_records_the_hash_of_the_arrivals():
    de = _tool("demo_experiment")
    rows = [de.run(4, pen, minutes=1, demand=300.0, drain=0, old_count=False) for pen in (0.0, 1.0)]
    assert all(len(r["arrivals_sha256"]) == 64 for r in rows)
    assert rows[0]["arrivals_sha256"] == rows[1]["arrivals_sha256"]
    assert rows[0]["demand"] == 300.0 and rows[0]["seed"] == 4 and rows[0]["warmup_s"] == 0
    other = de.run(5, 0.0, minutes=1, demand=300.0, drain=0, old_count=False)
    assert other["arrivals_sha256"] != rows[0]["arrivals_sha256"]
