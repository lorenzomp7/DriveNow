"""POST /api/guida (voce 78): una richiesta, una risposta, per i guidatori veri.

I dati mancanti non sono mai un verde sicuro; la posizione resta in memoria al massimo 10 s e non entra nella flotta.
"""
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from drivenow.guida import Guida, affidabilita
from drivenow.network import demo_city
from drivenow.server import Runner, make_handler
from drivenow.simulation import SimConfig, Simulation

KMH = 3.6


def _edge(net):
    return next(e for e in net.edges.values() if net.nodes[e.to_node].kind == "signal")


def _body(net, **over):
    e = _edge(net)
    body = {"p": "a1", "edge": e.id, "pos": e.length - 100.0, "v": 10.0}
    body.update(over)
    return body


def test_senza_tempi_il_semaforo_e_sconosciuto_mai_verde():
    net = demo_city()
    g = Guida(net, None, 50, now=lambda: 1000.0)
    code, r = g.rispondi(_body(net))
    assert code == 200
    assert r["affidabilita"] == "nessuna"
    assert r["consiglio"]["kind"] not in ("go", "slow", "stop")
    assert r["consiglio"]["target"] is None
    assert r["semaforo"] == {"nodo": _edge(net).to_node, "distanza": 100.0}
    assert r["secondi"] is None
    assert set(r) == {"consiglio", "fascia", "semaforo", "secondi", "affidabilita"}


def test_con_i_tempi_il_consiglio_e_in_kmh_con_fascia_e_secondi():
    net = demo_city()
    g = Guida(net, lambda edge, nxt, t: ([(0.0, 99.0)], "g"), 50, now=lambda: 1000.0)
    code, r = g.rispondi(_body(net))
    assert code == 200 and r["affidabilita"] == "certa"
    assert r["consiglio"]["kind"] == "go"
    assert abs(r["consiglio"]["target"] - 50.0) < 0.5          # limite 50 km/h = 13.9 m/s
    assert r["fascia"]["low"] < r["fascia"]["high"] <= 50.5
    assert r["secondi"] > 0 and r["semaforo"]["distanza"] == 100.0


def test_affidabilita_dalle_note():
    assert affidabilita(["unknown:J1"]) == "nessuna"
    assert affidabilita(["uncertain:J1"]) == "bassa"
    assert affidabilita(["probable:J1"]) == "bassa"
    assert affidabilita(["unknown:J1", "uncertain:J2"]) == "nessuna"
    assert affidabilita([]) == "certa"


def test_dati_sbagliati_sono_400():
    net = demo_city()
    g = Guida(net, None, 50, now=lambda: 1000.0)
    for over in ({"edge": "no-such-edge"}, {"pos": float("nan")}, {"v": float("inf")}, {"v": -1.0}, {"v": 70.0},
                 {"pos": "x"}, {"p": ""}, {"p": 7}, {"p": "x" * 65}, {"edge": 5}):
        assert g.rispondi(_body(net, **over))[0] == 400, over
    for k in ("p", "edge", "pos", "v"):
        body = _body(net)
        del body[k]
        assert g.rispondi(body)[0] == 400, k
    assert g.rispondi([1, 2])[0] == 400 and g.rispondi(None)[0] == 400


def test_lat_e_lon_sono_ignorati_e_non_si_conservano():
    net = demo_city()
    g = Guida(net, None, 50, now=lambda: 1000.0)
    code, r = g.rispondi(_body(net, lat=45.1, lon=9.7))
    assert code == 200
    assert "45.1" not in repr(g.__dict__) and "9.7" not in repr(g.__dict__)


def _server(guida=None):
    sim = Simulation(demo_city(), SimConfig(seed=2))
    runner = Runner(sim, speed=1)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runner, guida=guida))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return sim, runner, srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _post(base, body, raw=None):
    data = raw if raw is not None else json.dumps(body).encode()
    req = urllib.request.Request(base + "/api/guida", data=data, headers={"Content-Type": "application/json"},
                                 method="POST")
    try:
        r = urllib.request.urlopen(req, timeout=5)
        return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_http_guida_risponde_senza_il_blocco_del_simulatore_e_non_tocca_la_flotta():
    sim, runner, srv, base = _server()
    try:
        with runner.lock:   # la simulazione sta girando: la guida ha il suo lock
            code, r = _post(base, _body(sim.net))
        assert code == 200 and r["affidabilita"] == "nessuna"
        assert runner.fleet.cars == {}
        assert _post(base, _body(sim.net, edge="no-such-edge"))[0] == 400
        assert _post(base, None, raw=b"not json")[0] == 400
    finally:
        srv.shutdown()
