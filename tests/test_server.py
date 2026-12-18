import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from drivenow.network import demo_city
from drivenow.server import Runner, make_handler
from drivenow.simulation import SimConfig, Simulation


def test_server_serves_network_page_and_stream():
    sim = Simulation(demo_city(), SimConfig(seed=2))
    runner = Runner(sim, speed=10)
    runner.start()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runner))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        net = json.load(urllib.request.urlopen(base + "/api/network"))
        assert net["nodes"] and net["edges"]
        page = urllib.request.urlopen(base + "/").read().decode()
        assert "DriveNow" in page

        time.sleep(1.5)
        resp = urllib.request.urlopen(base + "/api/stream", timeout=5)
        events = set()
        deadline = time.time() + 5
        while time.time() < deadline and not {"frame", "field"} <= events:
            line = resp.readline().decode().strip()
            if line.startswith("event:"):
                events.add(line.split(":", 1)[1].strip())
        assert {"frame", "field"} <= events

        req = urllib.request.Request(base + "/api/settings", data=b'{"penetration": 0.8, "speed": 2}',
                                     headers={"Content-Type": "application/json"}, method="POST")
        assert urllib.request.urlopen(req).status == 204
        assert sim.cfg.penetration == 0.8 and runner.speed == 2
    finally:
        srv.shutdown()


def test_speed_field_covers_every_controlled_approach():
    sim = Simulation(demo_city(), SimConfig(seed=2))
    sim.run(60)
    field = sim.advisor.speed_field(sim.t, sim.occupancy())
    for edge in sim.net.edges.values():
        node = sim.net.nodes[edge.to_node]
        if node.kind == "signal" or node.kind == "roundabout":
            assert edge.id in field
    for rows in field.values():
        for s, lo, hi in rows:
            if lo is not None:
                assert lo <= hi


def test_phones_report_into_the_fleet_database():
    sim = Simulation(demo_city(), SimConfig(seed=2))
    runner = Runner(sim, speed=1)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runner))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def post(body):
        req = urllib.request.Request(base + "/api/report", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            return urllib.request.urlopen(req).status
        except urllib.error.HTTPError as e:
            return e.code

    edge = next(iter(sim.net.edges))
    try:
        assert post({"car": "a1", "edge": edge, "pos": 10.0, "v": 8.0}) == 204
        assert post({"car": "a2", "edge": "no-such-edge", "pos": 1, "v": 1}) == 400
        assert post({"car": "a3", "edge": edge, "pos": 1}) == 400
        assert post({"car": "a4", "edge": edge, "pos": 1, "v": float("nan")}) == 400
        assert json.load(urllib.request.urlopen(base + "/api/fleet")) == {"cars": 1, "edges": 1}
        assert runner.fleet.cars["a1"][1:] == (edge, 10.0, 8.0)
    finally:
        srv.shutdown()


def _admin_server(token):
    sim = Simulation(demo_city(), SimConfig(seed=2, penetration=0.5))
    runner = Runner(sim, speed=1)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runner, admin_token=token))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return sim, runner, srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _post_settings(base, body, token=None):
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["X-Admin-Token"] = token
    req = urllib.request.Request(base + "/api/settings", data=body, headers=headers, method="POST")
    try:
        return urllib.request.urlopen(req).status
    except urllib.error.HTTPError as e:
        return e.code


def test_only_the_administrator_changes_the_settings():
    sim, runner, srv, base = _admin_server("segreto-di-prova-123456")
    try:
        assert json.load(urllib.request.urlopen(base + "/api/admin")) == {"locked": True}
        assert _post_settings(base, b'{"penetration": 0.9, "speed": 5}') == 401
        assert _post_settings(base, b'{"penetration": 0.9, "speed": 5}', "sbagliato") == 401
        assert sim.cfg.penetration == 0.5 and runner.speed == 1
        # {} only checks the token: the page uses it to verify a token before saving it
        assert _post_settings(base, b"{}", "segreto-di-prova-123456") == 204
        assert _post_settings(base, b'{"penetration": 0.9, "speed": 5}', "segreto-di-prova-123456") == 204
        assert sim.cfg.penetration == 0.9 and runner.speed == 5
    finally:
        srv.shutdown()


def test_without_a_token_the_local_demo_stays_open():
    sim, runner, srv, base = _admin_server(None)
    try:
        assert json.load(urllib.request.urlopen(base + "/api/admin")) == {"locked": False}
        assert _post_settings(base, b'{"speed": 3}') == 204 and runner.speed == 3
    finally:
        srv.shutdown()


def test_main_reads_the_token_from_the_environment(monkeypatch):
    import drivenow.server as server_mod
    seen = {}

    class FakeServer:
        def __init__(self, addr, handler):
            seen["handler"] = handler

        def serve_forever(self):
            pass

    monkeypatch.setattr(server_mod, "ThreadingHTTPServer", FakeServer)
    runners = []
    monkeypatch.setattr(server_mod.Runner, "start", lambda self: runners.append(self))
    monkeypatch.setenv("DRIVENOW_ADMIN_TOKEN", "  dal-ambiente-123456  ")
    server_mod.main([])
    assert seen["handler"].admin_token == "dal-ambiente-123456"
    monkeypatch.setenv("DRIVENOW_ADMIN_TOKEN", "")
    server_mod.main([])
    assert seen["handler"].admin_token is None


def test_runner_restarts_a_scenario_that_ends():
    # a recorded scenario (Hamburg: one hour) starts again from the beginning, keeping the settings
    made, closed = [], []

    def factory(penetration):
        sim = Simulation(demo_city(), SimConfig(seed=2, penetration=penetration))
        sim.close = lambda: closed.append(sim)
        made.append(sim)
        return sim

    runner = Runner(factory(0.5), speed=50, restart_every=3.0, factory=factory)
    runner.apply({"penetration": 0.8})
    first = runner.world
    runner.start()
    try:
        deadline = time.time() + 10
        while len(made) < 2 and time.time() < deadline:
            time.sleep(0.05)
    finally:
        runner._stop = True
    time.sleep(0.1)
    assert len(made) >= 2 and closed[0] is first
    assert made[1].cfg.penetration == 0.8 and runner.speed == 50
    assert runner.world is not first and runner.restarts >= 1


def test_main_restart_every_builds_the_same_world_again(monkeypatch):
    import drivenow.server as server_mod
    runners = []

    class FakeServer:
        def __init__(self, addr, handler):
            pass

        def serve_forever(self):
            pass

    monkeypatch.setattr(server_mod, "ThreadingHTTPServer", FakeServer)
    monkeypatch.setattr(server_mod.Runner, "start", lambda self: runners.append(self))
    server_mod.main(["--restart-every", "3600", "--penetration", "0.3"])
    r = runners[-1]
    assert r.restart_every == 3600 and r.factory is not None
    again = r.factory(0.7)
    assert again.cfg.penetration == 0.7 and again is not r.world
    server_mod.main([])
    assert runners[-1].factory is None


def _cors_server(origins):
    sim = Simulation(demo_city(), SimConfig(seed=2))
    runner = Runner(sim, speed=1)
    runner.start()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runner, admin_token="codice-di-prova-123456",
                                                             allowed_origins=origins))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return runner, srv, f"http://127.0.0.1:{srv.server_address[1]}"


def test_page_on_github_pages_reaches_the_server():
    pages = "https://lorenzomp7.github.io"
    runner, srv, base = _cors_server([pages])
    try:
        for path in ("/api/network", "/api/admin", "/api/fleet"):
            r = urllib.request.urlopen(urllib.request.Request(base + path, headers={"Origin": pages}))
            assert r.headers["Access-Control-Allow-Origin"] == pages and "Origin" in r.headers["Vary"]
        # the stream too (EventSource from another origin)
        time.sleep(0.5)
        r = urllib.request.urlopen(urllib.request.Request(base + "/api/stream", headers={"Origin": pages}), timeout=5)
        assert r.headers["Access-Control-Allow-Origin"] == pages
        r.close()
        # the administrator's code travels in a header: the browser asks first (preflight)
        pre = urllib.request.Request(base + "/api/settings", method="OPTIONS", headers={
            "Origin": pages, "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-admin-token"})
        r = urllib.request.urlopen(pre)
        assert r.status == 204 and r.headers["Access-Control-Allow-Origin"] == pages
        assert "POST" in r.headers["Access-Control-Allow-Methods"]
        assert "X-Admin-Token" in r.headers["Access-Control-Allow-Headers"]
        req = urllib.request.Request(base + "/api/settings", data=b'{"speed": 3}', method="POST", headers={
            "Origin": pages, "Content-Type": "application/json", "X-Admin-Token": "codice-di-prova-123456"})
        r = urllib.request.urlopen(req)
        assert r.status == 204 and r.headers["Access-Control-Allow-Origin"] == pages and runner.speed == 3
        # other sites get no permission
        r = urllib.request.urlopen(urllib.request.Request(base + "/api/admin", headers={"Origin": "https://evil.example"}))
        assert r.headers["Access-Control-Allow-Origin"] is None
        pre.headers["Origin"] = "https://evil.example"
        pre = urllib.request.Request(base + "/api/settings", method="OPTIONS", headers={
            "Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
        r = urllib.request.urlopen(pre)
        assert r.headers["Access-Control-Allow-Origin"] is None
    finally:
        runner._stop = True
        srv.shutdown()


def test_main_reads_the_allowed_origins(monkeypatch):
    import drivenow.server as server_mod
    seen = {}

    class FakeServer:
        def __init__(self, addr, handler):
            seen["handler"] = handler

        def serve_forever(self):
            pass

    monkeypatch.setattr(server_mod, "ThreadingHTTPServer", FakeServer)
    monkeypatch.setattr(server_mod.Runner, "start", lambda self: None)
    monkeypatch.setenv("DRIVENOW_ALLOWED_ORIGINS", "https://lorenzomp7.github.io/, http://localhost:8080")
    server_mod.main([])
    assert seen["handler"].allowed_origins == ("https://lorenzomp7.github.io", "http://localhost:8080")
    monkeypatch.delenv("DRIVENOW_ALLOWED_ORIGINS")
    server_mod.main([])
    assert seen["handler"].allowed_origins == ()


def test_fleet_and_reports_do_not_wait_for_the_simulation():
    # Render's health check calls /api/fleet: with a tenth of a CPU the simulation can hold its lock for
    # seconds, the check gave up and the server then wrote into a closed connection («Broken pipe»).
    sim = Simulation(demo_city(), SimConfig(seed=2))
    runner = Runner(sim, speed=1)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runner))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    edge = next(iter(sim.net.edges))
    report = urllib.request.Request(base + "/api/report", method="POST",
                                    data=json.dumps({"car": "b1", "edge": edge, "pos": 5.0, "v": 6.0}).encode(),
                                    headers={"Content-Type": "application/json"})
    try:
        with runner.lock:  # the simulation is busy stepping
            assert urllib.request.urlopen(report, timeout=2).status == 204
            assert json.load(urllib.request.urlopen(base + "/api/fleet", timeout=2)) == {"cars": 1, "edges": 1}
    finally:
        srv.shutdown()


def test_a_client_that_leaves_is_not_logged_as_an_error():
    import pytest

    handler = make_handler(Runner(Simulation(demo_city(), SimConfig(seed=2)), speed=1))
    h = object.__new__(handler)
    h.close_connection = True

    def leaves(self):
        raise BrokenPipeError(32, "Broken pipe")

    handler.handle_one_request = leaves
    h.handle()  # no traceback: the client is simply gone

    def bug(self):
        raise ValueError("a real bug")

    handler.handle_one_request = bug
    with pytest.raises(ValueError):
        h.handle()  # real errors still reach the server's error report


def test_paused_world_still_sends_a_heartbeat_frame():
    """Punto 50: the panel greys out the advice when frames stop, so a paused world
    (speed 0) must still send a frame about once a second."""
    sim = Simulation(demo_city(), SimConfig(seed=2))
    runner = Runner(sim, speed=0)
    runner.start()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runner))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        resp = urllib.request.urlopen(base + "/api/stream", timeout=5)
        frames = 0
        deadline = time.time() + 2.6
        while time.time() < deadline and frames < 2:
            line = resp.readline().decode().strip()
            if line == "event: frame":
                frames += 1
        assert frames >= 2
        assert sim.t == 0
    finally:
        runner._stop = True
        srv.shutdown()


def test_live_server_caps_the_entry_queues():
    # The server runs without end: the cars waiting at a blocked entry must not grow without bound.
    import argparse

    from drivenow.server import ENTRY_QUEUE_MAX, build_world

    args = argparse.Namespace(hamburg=None, sumo=False, net=None, demand=600.0, penetration=0.5, seed=1,
                              autopilot=False, sensors="camera+radar", weather="clear", no_light_timing=False,
                              double_parking=0.0, pedestrians=0.0)
    sim = build_world(args)
    assert sim.cfg.entry_queue and sim.cfg.entry_queue_max == ENTRY_QUEUE_MAX


_DEMO_FERMA = """
import sys, time
from drivenow.network import demo_city
from drivenow.server import Runner
from drivenow.simulation import SimConfig, Simulation
runner = Runner(Simulation(demo_city(), SimConfig(seed=2)), speed=100, ferma_senza_spettatori=True)
runner.start()
time.sleep(0.5)  # the loop notices that nobody is watching
print("pronto", flush=True)
time.sleep(30)
"""


def _cpu_del_processo(pid):
    """CPU seconds (user + system) of a process, from /proc (Linux)."""
    with open(f"/proc/{pid}/stat") as f:
        campi = f.read().rsplit(")", 1)[1].split()
    return (int(campi[11]) + int(campi[12])) / os.sysconf("SC_CLK_TCK")


def test_demo_stands_still_without_viewers():
    # Punto 78.4: nobody watching, nothing to compute: the CPU of the whole demo process stays near zero.
    # (speed 100: the same demo, not paused, would use about 0.4 s of CPU per second, so the check can fail)
    if not os.path.exists("/proc/self/stat"):
        pytest.skip("la CPU di un altro processo si legge da /proc: solo Linux")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    proc = subprocess.Popen([sys.executable, "-c", _DEMO_FERMA], cwd=root, stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == "pronto"
        cpu0 = _cpu_del_processo(proc.pid)
        time.sleep(1.0)
        assert _cpu_del_processo(proc.pid) - cpu0 < 0.05
    finally:
        proc.kill()
        proc.wait(10)


def test_demo_runs_with_a_viewer_and_stops_when_it_leaves():
    sim = Simulation(demo_city(), SimConfig(seed=2))
    runner = Runner(sim, speed=5, ferma_senza_spettatori=True)
    runner.start()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runner))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        time.sleep(0.3)
        assert sim.t == 0
        resp = urllib.request.urlopen(base + "/api/stream", timeout=5)
        deadline = time.time() + 1.0
        frames = 0
        while time.time() < deadline and frames < 2:
            if resp.readline().decode().strip() == "event: frame":
                frames += 1
        assert frames >= 2 and sim.t > 0 and runner.spettatori == 1
        resp.close()
        deadline = time.time() + 5
        while runner.spettatori and time.time() < deadline:
            time.sleep(0.05)
        assert runner.spettatori == 0
        time.sleep(0.3)
        t0 = sim.t
        time.sleep(1.0)
        assert sim.t == t0
    finally:
        runner._stop = True
        srv.shutdown()


def test_main_stops_the_demo_without_viewers(monkeypatch):
    import drivenow.server as server_mod
    runners = []

    class FakeServer:
        def __init__(self, addr, handler):
            pass

        def serve_forever(self):
            pass

    monkeypatch.setattr(server_mod, "ThreadingHTTPServer", FakeServer)
    monkeypatch.setattr(server_mod.Runner, "start", lambda self: runners.append(self))
    server_mod.main([])
    assert runners[-1].ferma_senza_spettatori is True
    assert Runner(Simulation(demo_city(), SimConfig(seed=2))).ferma_senza_spettatori is False


def _world_args(**kw):
    import argparse
    base = dict(hamburg=None, sumo=False, net=None, demand=600.0, penetration=0.5, seed=1, autopilot=False,
                sensors="camera+radar", weather="clear", no_light_timing=False, double_parking=0.0,
                pedestrians=0.0)
    base.update(kw)
    return argparse.Namespace(**base)


def test_control_defaults_to_fixed_and_the_demo_plans_stay_fixed():
    from drivenow.server import build_world
    from drivenow.signals import SignalPlan
    sim = build_world(_world_args())                     # no ``control`` attribute: the old arguments still work
    assert sim.cfg.control == "fixed"
    assert all(type(n.plan) is SignalPlan for n in sim.net.nodes.values() if n.plan is not None)


def test_control_option_reaches_the_simulation():
    import drivenow.server as server_mod
    from drivenow.signals import AdaptivePlan
    sim = server_mod.build_world(_world_args(control="longest"))
    assert sim.cfg.control == "longest"
    assert any(isinstance(n.plan, AdaptivePlan) for n in sim.net.nodes.values())


@pytest.mark.parametrize("argv", [
    ["--control", "roundrobin"],
    ["--control", "maxpressure", "--sumo", "--net", "x.net.xml"],
    ["--control", "longest", "--hamburg"],
])
def test_control_is_refused_when_invalid_or_with_another_world(argv, monkeypatch):
    import drivenow.server as server_mod
    monkeypatch.setattr(server_mod.Runner, "start", lambda self: None)
    with pytest.raises(SystemExit) as exc:
        server_mod.main(argv)
    assert exc.value.code == 2


def test_control_fixed_is_accepted_and_is_the_default(monkeypatch):
    import drivenow.server as server_mod

    class Stop(Exception):
        pass

    seen = []

    def fake(args):
        seen.append(args.control)
        raise Stop

    monkeypatch.setattr(server_mod, "build_world", fake)
    for argv in (["--control", "fixed"], []):
        with pytest.raises(Stop):
            server_mod.main(argv)
    assert seen == ["fixed", "fixed"]
