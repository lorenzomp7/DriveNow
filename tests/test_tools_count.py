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
