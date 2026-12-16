"""Prove di rottura per voci 78 e 80 (QA): concorrenza, corpi ostili, spettatori che vanno e vengono."""
import json
import socket
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer

from drivenow.guida import Guida
from drivenow.network import demo_city
from drivenow.server import Runner, make_handler
from drivenow.simulation import SimConfig, Simulation


def _edge(net):
    return next(e for e in net.edges.values() if net.nodes[e.to_node].kind == "signal")


def _body(net, **over):
    e = _edge(net)
    b = {"p": "a1", "edge": e.id, "pos": e.length - 100.0, "v": 10.0}
    b.update(over)
    return b


def _srv(runner, guida=None):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runner, guida=guida))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def _raw(port, payload, body=b""):
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    try:
        s.sendall(payload + body)
        data = s.recv(100)
        return int(data.split(b" ", 2)[1]) if data else None
    finally:
        s.close()


def _post_raw(port, body):
    return _raw(port, b"POST /api/guida HTTP/1.0\r\nContent-Length: %d\r\n\r\n" % len(body), body)


def test_richieste_concorrenti_stesso_pseudonimo_una_sola_accettata():
    net = demo_city()
    g = Guida(net, None, 50)   # orologio vero: tutte nello stesso istante
    codes, barrier = [], threading.Barrier(16)

    def go():
        barrier.wait()
        codes.append(g.rispondi(_body(net))[0])

    ts = [threading.Thread(target=go) for _ in range(16)]
    [t.start() for t in ts]
    [t.join(5) for t in ts]
    assert not any(t.is_alive() for t in ts)
    assert sorted(codes) == [200] + [429] * 15
    assert len(g.attivi) == 1


def test_concorrenza_su_molti_pseudonimi_non_supera_il_tetto():
    net = demo_city()
    g = Guida(net, None, 5)
    codes, barrier = [], threading.Barrier(30)

    def go(i):
        barrier.wait()
        codes.append(g.rispondi(_body(net, p=f"p{i}"))[0])

    ts = [threading.Thread(target=go, args=(i,)) for i in range(30)]
    [t.start() for t in ts]
    [t.join(5) for t in ts]
    assert codes.count(200) == 5 and codes.count(429) == 25
    assert len(g.attivi) <= 5 and len(g.coda) <= 5


def test_valori_ostili_sono_400_o_ignorati_mai_un_errore_del_server():
    net = demo_city()
    g = Guida(net, None, 50, now=lambda: 1000.0)
    for over in ({"pos": 1e999}, {"pos": -1e999}, {"v": True}, {"pos": None}, {"p": "é" * 65}, {"p": ["a"]},
                 {"edge": ["x"]}, {"passaggi": "x"}, {"passaggi": [{}] * 11}, {"passaggi": {"a": 1}}):
        code, _ = g.rispondi(_body(net, **over))
        assert code == 400, over
    # un pseudonimo di 64 caratteri non ASCII e passaggi malformati: 200, senza eccezioni, nulla in coda
    code, _ = g.rispondi(_body(net, p="é" * 64, passaggi=[{"nodo": ["x"], "t": 1}, {"nodo": {"a": 1}, "t": "x"},
                                                          5, None, {"nodo": "n", "t": float("nan")}]))
    assert code == 200 and list(g.coda) == []
    # una posizione enorme ma finita viene portata alla lunghezza della strada
    e = _edge(net)
    code, r = g.rispondi(_body(net, p="b", pos=1e300))
    assert code == 200 and r["semaforo"]["distanza"] == 0.0


def test_http_corpi_ostili_rispondono_400_e_il_server_resta_vivo():
    sim = Simulation(demo_city(), SimConfig(seed=2))
    runner = Runner(sim, speed=1)
    srv, port = _srv(runner)
    try:
        for body in (b"", b"\xff\xfe\x00", b"[" * 1000, b"[" * 512 + b"]" * 512, b'{"p":"a","edge":"x","pos":NaN,"v":Infinity}',
                     b"null", b"1", b'"x"', b"{" * 100, b'{"p":"' + b"a" * 900 + b'"}'):
            assert _post_raw(port, body) == 400, body[:20]
        good = json.dumps(_body(sim.net)).encode()
        assert _post_raw(port, good) == 200   # ancora vivo
    finally:
        srv.shutdown()


def test_http_lunghezza_falsa_non_tiene_appeso_il_thread(monkeypatch):
    import drivenow.server as server_mod
    monkeypatch.setattr(server_mod, "GUIDA_LETTURA_S", 0.3)
    sim = Simulation(demo_city(), SimConfig(seed=2))
    srv, port = _srv(Runner(sim, speed=1))
    base_threads = threading.active_count()
    try:
        socks = []
        for _ in range(8):   # 8 client che annunciano 500 byte e ne mandano 5
            s = socket.create_connection(("127.0.0.1", port), timeout=5)
            s.sendall(b"POST /api/guida HTTP/1.0\r\nContent-Length: 500\r\n\r\n{\"p\":")
            socks.append(s)
        t0 = time.time()
        for s in socks:
            assert s.recv(50).startswith(b"HTTP/1.0 400")
        assert time.time() - t0 < 3
        for s in socks:
            s.close()
        deadline = time.time() + 3
        while threading.active_count() > base_threads and time.time() < deadline:
            time.sleep(0.05)
        assert threading.active_count() <= base_threads
    finally:
        srv.shutdown()


def test_spettatori_che_vanno_e_vengono_il_contatore_non_scende_sotto_zero_e_la_simulazione_riparte():
    sim = Simulation(demo_city(), SimConfig(seed=2))
    runner = Runner(sim, speed=5, ferma_senza_spettatori=True)
    runner.start()
    srv, port = _srv(runner)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(4):
            resp = urllib.request.urlopen(base + "/api/stream", timeout=5)
            t_before = sim.t
            deadline = time.time() + 3
            while sim.t == t_before and time.time() < deadline:
                resp.readline()
            assert sim.t > t_before, "la simulazione non riparte"
            resp.close()
            deadline = time.time() + 5
            while runner.spettatori and time.time() < deadline:
                time.sleep(0.05)
            assert runner.spettatori == 0
        runner.spettatore(-1)
        runner.spettatore(-1)
        assert runner.spettatori == 0
        runner.spettatore(+1)       # dopo i -1 di troppo il conteggio e' ancora giusto
        assert runner.spettatori == 1 and runner._acceso.is_set()
        runner.spettatore(-1)
        assert not runner._acceso.is_set()
    finally:
        runner._stop = True
        srv.shutdown()


def test_guida_non_prende_runner_lock_nemmeno_per_status():
    sim = Simulation(demo_city(), SimConfig(seed=2))
    runner = Runner(sim, speed=1)
    srv, port = _srv(runner)
    try:
        done = []

        def go():
            _post_raw(port, json.dumps(_body(sim.net)).encode())
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=3) as r:
                done.append(r.status)

        with runner.lock, runner.fleet_lock:
            t = threading.Thread(target=go)
            t.start()
            t.join(4)
            assert done == [200], "/api/guida o /api/status aspettano i lock della demo"
    finally:
        srv.shutdown()


def test_secondo_giro_attivi_contiene_solo_l_istante_anche_via_http():
    from drivenow.guida import Guida
    from drivenow.network import demo_city
    net = demo_city()
    g = Guida(net, None, 5)
    e = next(e for e in net.edges.values() if net.nodes[e.to_node].kind == "signal")
    assert g.rispondi({"p": "zz", "edge": e.id, "pos": 123.456, "v": 7.891})[0] == 200
    assert all(isinstance(v, float) for v in g.attivi.values())
    r = repr(g.__dict__)
    for s in (e.id, "123.456", "7.891"):
        assert s not in r


def test_secondo_giro_intervallo_minimo_ai_bordi():
    from drivenow.guida import Guida, INTERVALLO_MIN
    from drivenow.network import demo_city
    net = demo_city()
    t = [100.0]
    g = Guida(net, None, 5)
    g.now = lambda: t[0]
    e = next(e for e in net.edges.values() if net.nodes[e.to_node].kind == "signal")
    b = {"p": "bb", "edge": e.id, "pos": 50.0, "v": 8.0}
    assert g.rispondi(dict(b))[0] == 200
    t[0] += INTERVALLO_MIN - 0.01
    assert g.rispondi(dict(b))[0] == 429
    t[0] += 0.01                       # il rifiuto non sposta l'istante: ora sono passati 0,8 s dall'ultimo accettato
    assert g.rispondi(dict(b))[0] == 200


def test_secondo_giro_i_campioni_di_risposta_arrivano_a_campioni_max_oltre_guida_max():
    from drivenow.guida import CAMPIONI_MAX, Guida
    from drivenow.network import demo_city
    net = demo_city()
    g = Guida(net, None, 3)
    e = next(e for e in net.edges.values() if net.nodes[e.to_node].kind == "signal")
    n = CAMPIONI_MAX + 20
    t = [0.0]
    g.now = lambda: t[0]
    for i in range(n):
        t[0] += 11.0                   # ogni volta il guidatore precedente e' scaduto
        assert g.rispondi({"p": "c%d" % i, "edge": e.id, "pos": 50.0, "v": 8.0})[0] == 200
    assert len(g.durate) == CAMPIONI_MAX and CAMPIONI_MAX > 3
