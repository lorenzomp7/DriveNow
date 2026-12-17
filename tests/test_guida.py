"""POST /api/guida (voce 78): una richiesta, una risposta, per i guidatori veri.

I dati mancanti non sono mai un verde sicuro; la posizione resta in memoria al massimo 10 s e non entra nella flotta.
"""
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from drivenow.guida import CAMPIONI_MAX, INTERVALLO_MIN, Guida, affidabilita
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
    assert r["fascia"] == {"low": None, "high": None}        # nemmeno il limite di velocita' come tetto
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
    t = [1000.0]
    g = Guida(net, None, 50, now=lambda: t[0])
    e = _edge(net)
    code, r = g.rispondi(_body(net, lat=45.1, lon=9.7, pos=e.length - 123.456, v=7.654))
    assert code == 200
    stato = repr(g.__dict__)
    assert "45.1" not in stato and "9.7" not in stato
    # la posizione non si conserva affatto: ne' pos, ne' strada, ne' velocita' della richiesta
    assert "123.456" not in stato and str(e.length - 123.456) not in stato and "7.654" not in stato
    assert e.id not in stato and "a1" in stato                  # resta solo il pseudonimo con l'istante
    assert g.attivi == {"a1": 1000.0}
    t[0] += 10.5                                                # scaduto: sparisce anche senza nuove richieste
    assert g.stato()["guidatori"] == 0 and "a1" not in repr(g.__dict__)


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


def test_una_richiesta_al_secondo_per_pseudonimo():
    net = demo_city()
    t = [1000.0]
    g = Guida(net, None, 50, now=lambda: t[0])
    assert g.rispondi(_body(net))[0] == 200
    t[0] += 0.5
    assert g.rispondi(_body(net))[0] == 429               # troppo presto
    assert g.rispondi(_body(net, p="a2"))[0] == 200        # un altro guidatore non ne risente
    t[0] += 0.5
    assert g.rispondi(_body(net))[0] == 200                # un secondo dopo la prima accettata


def test_intervallo_minimo_08_s_con_jitter_di_un_telefono_che_invia_ogni_secondo():
    net = demo_city()
    t = [1000.0]
    g = Guida(net, None, 50, now=lambda: t[0])
    assert INTERVALLO_MIN == 0.8
    assert g.rispondi(_body(net))[0] == 200
    # richieste a +1,0, +1,95, +2,9 s dalla prima: ogni intervallo e' di 0,8 s o piu'
    for dt in (1.0, 0.95, 0.95):
        t[0] += dt
        assert g.rispondi(_body(net))[0] == 200, dt
    t[0] += 0.5
    assert g.rispondi(_body(net))[0] == 429                # sotto 0,8 s resta il 429
    t[0] += 0.4
    assert g.rispondi(_body(net))[0] == 200                # 0,9 s dall'ultima accettata


def test_tetto_dei_guidatori_attivi_entro_dieci_secondi():
    net = demo_city()
    t = [1000.0]
    g = Guida(net, None, 3, now=lambda: t[0])
    for i in range(3):
        assert g.rispondi(_body(net, p=f"a{i}"))[0] == 200
    assert g.rispondi(_body(net, p="nuovo"))[0] == 429
    t[0] += 1.5
    assert g.rispondi(_body(net, p="a0"))[0] == 200        # chi c'e' gia' continua
    assert g.rispondi(_body(net, p="nuovo"))[0] == 429
    t[0] += 9.0                                            # a1 e a2 hanno 10.5 s: dimenticati
    assert g.rispondi(_body(net, p="nuovo"))[0] == 200
    assert len(g.attivi) == 2 and g.n_attivi() == 2


def test_la_memoria_resta_entro_guida_max_e_dopo_dieci_secondi_non_resta_nulla():
    net = demo_city()
    t = [1000.0]
    g = Guida(net, None, 5, now=lambda: t[0])
    for i in range(200):
        g.rispondi(_body(net, p=f"p{i}"))
        t[0] += 0.7
        assert len(g.attivi) <= 5
    t[0] += 10.1
    assert g.n_attivi() == 0 and g.attivi == {}


def test_una_richiesta_sbagliata_non_registra_il_guidatore():
    net = demo_city()
    g = Guida(net, None, 1, now=lambda: 1000.0)
    assert g.rispondi(_body(net, edge="no-such-edge"))[0] == 400
    assert g.rispondi(_body(net, p="b"))[0] == 200


def test_guida_max_dall_ambiente():
    from drivenow.guida import guida_max_da_env
    assert guida_max_da_env({}) == 50
    assert guida_max_da_env({"DRIVENOW_GUIDA_MAX": "7"}) == 7
    assert guida_max_da_env({"DRIVENOW_GUIDA_MAX": "0"}) == 50
    assert guida_max_da_env({"DRIVENOW_GUIDA_MAX": "boh"}) == 50


def test_http_429_per_il_secondo_invio_e_per_troppi_guidatori():
    sim, runner, srv, base = _server(Guida(demo_city(), None, 2))
    try:
        assert _post(base, _body(sim.net, p="x1"))[0] == 200
        assert _post(base, _body(sim.net, p="x1"))[0] == 429
        assert _post(base, _body(sim.net, p="x2"))[0] == 200
        assert _post(base, _body(sim.net, p="x3"))[0] == 429
    finally:
        srv.shutdown()


def _raw(base, head, body=b"", read_after=None):
    import socket
    host, port = base.replace("http://", "").split(":")
    with socket.create_connection((host, int(port)), timeout=5) as s:
        s.sendall(head.encode() + b"\r\n\r\n" + body)
        data = b""
        while True:
            try:
                chunk = s.recv(4096)
            except socket.timeout:
                break
            if not chunk:
                break
            data += chunk
    return int(data.split(b" ", 2)[1]) if data else None


def test_http_corpo_troppo_grande_413_senza_leggerlo_e_lunghezza_falsa_400(monkeypatch):
    import drivenow.server as server_mod
    monkeypatch.setattr(server_mod, "GUIDA_LETTURA_S", 0.3)
    sim, runner, srv, base = _server()
    try:
        head = "POST /api/guida HTTP/1.0\r\nContent-Type: application/json\r\nContent-Length: %s"
        # 1025 byte annunciati e mai inviati: se il server li aspettasse non risponderebbe
        assert _raw(base, head % 1025) == 413
        assert _raw(base, head % 99999) == 413
        good = json.dumps(_body(sim.net)).encode()
        assert _raw(base, head % len(good), good) == 200
        # Content-Length assente, non numerico, negativo
        assert _raw(base, "POST /api/guida HTTP/1.0") == 400
        assert _raw(base, head % "abc") == 400
        assert _raw(base, head % "-5") == 400
        # Content-Length piu' grande del corpo vero: il server non resta in attesa, risponde 400
        assert _raw(base, head % (len(good) + 50), good) == 400
        # Content-Length piu' piccolo: il JSON tagliato non e' valido
        assert _raw(base, head % 10, good) == 400
        # esattamente 1024 byte e' ammesso (qui JSON non valido, ma letto): 400 e non 413
        assert _raw(base, head % 1024, b" " * 1024) == 400
    finally:
        srv.shutdown()


def test_http_client_lento_un_byte_alla_volta_ha_una_scadenza_totale(monkeypatch):
    import socket
    import time
    import drivenow.server as server_mod
    monkeypatch.setattr(server_mod, "GUIDA_LETTURA_S", 1.0)
    sim, runner, srv, base = _server()
    try:
        host, port = base.replace("http://", "").split(":")
        t0 = time.monotonic()
        with socket.create_connection((host, int(port)), timeout=5) as s:
            s.sendall(b"POST /api/guida HTTP/1.0\r\nContent-Length: 100\r\n\r\n")
            data = b""
            while not data and time.monotonic() - t0 < 4:
                try:
                    s.sendall(b" ")                    # un byte ogni 0,4 s: ogni lettura riarma un timeout per byte
                except OSError:
                    pass
                s.settimeout(0.4)
                try:
                    data = s.recv(4096)
                except socket.timeout:
                    pass
        assert data.split(b" ", 2)[1] == b"400"
        assert time.monotonic() - t0 < 2.5             # scadenza totale (1 s), non 100 byte x 0,4 s
    finally:
        srv.shutdown()


def _nodi(net):
    sig = [n.id for n in net.nodes.values() if n.kind == "signal"]
    other = next(n.id for n in net.nodes.values() if n.kind != "signal")
    return sig, other


def test_la_coda_nasce_vuota_e_tiene_solo_aggregati_per_semaforo():
    net = demo_city()
    sig, other = _nodi(net)
    t = [1000.0]
    g = Guida(net, None, 50, now=lambda: t[0])
    assert len(g.coda) == 0
    passaggi = [{"nodo": sig[0], "t": 950.0}, {"nodo": sig[0], "t": 959.9}, {"nodo": sig[1], "t": 955.0},
                {"nodo": sig[0], "t": 899.0}]      # un altro intervallo di 60 s
    assert g.rispondi(_body(net, passaggi=passaggi))[0] == 200
    assert sorted((a["semaforo"], a["intervallo"], a["conteggio"]) for a in g.coda) == sorted([
        (sig[0], 900, 2), (sig[1], 900, 1), (sig[0], 840, 1)])
    for a in g.coda:
        assert set(a) == {"semaforo", "intervallo", "conteggio"}
    # niente pseudonimo, posizione o strada nella coda
    assert "a1" not in repr(list(g.coda)) and _edge(net).id not in repr(list(g.coda))


def test_la_coda_scarta_nodi_non_semaforo_tempi_assurdi_e_voci_malformate():
    net = demo_city()
    sig, other = _nodi(net)
    g = Guida(net, None, 50, now=lambda: 1000.0)
    brutti = [{"nodo": other, "t": 990.0}, {"nodo": "nessuno", "t": 990.0}, {"nodo": sig[0], "t": 5000.0},
              {"nodo": sig[0], "t": 1.0}, {"nodo": sig[0], "t": float("nan")}, {"nodo": sig[0]}, "x", 7,
              {"nodo": 3, "t": 990.0}, {"nodo": sig[0], "t": "990"}]
    assert g.rispondi(_body(net, passaggi=brutti))[0] == 200
    assert len(g.coda) == 0
    # passaggi che non e' una lista, o troppi: richiesta sbagliata
    assert g.rispondi(_body(net, p="b", passaggi="x"))[0] == 400
    assert g.rispondi(_body(net, p="c", passaggi=[{"nodo": sig[0], "t": 990.0}] * 11))[0] == 400
    assert len(g.coda) == 0


def test_una_richiesta_rifiutata_non_mette_nulla_in_coda():
    net = demo_city()
    sig, _ = _nodi(net)
    g = Guida(net, None, 50, now=lambda: 1000.0)
    p = [{"nodo": sig[0], "t": 990.0}]
    assert g.rispondi(_body(net, passaggi=p))[0] == 200
    assert g.rispondi(_body(net, passaggi=p))[0] == 429       # stesso pseudonimo, troppo presto
    assert g.rispondi(_body(net, edge="no-such-edge", p="b", passaggi=p))[0] == 400
    assert [a["conteggio"] for a in g.coda] == [1]


def test_la_coda_ha_un_tetto():
    net = demo_city()
    sig, _ = _nodi(net)
    t = [1000.0]
    g = Guida(net, None, 4, now=lambda: t[0])
    for i in range(30):
        t[0] += 61.0
        g.rispondi(_body(net, p="a", passaggi=[{"nodo": sig[0], "t": t[0] - 1}]))
    assert len(g.coda) == 4
    assert g.coda.maxlen == 4
    assert [a["intervallo"] for a in g.coda] == sorted(a["intervallo"] for a in g.coda)


def test_stato_guidatori_celle_e_tempi_di_risposta():
    net = demo_city()
    t = [1000.0]
    g = Guida(net, None, 5, now=lambda: t[0])
    assert g.stato() == {"guidatori": 0, "celle": 0, "risposta_ms": {"p50": None, "p95": None, "n": 0}}
    for i in range(3):
        g.rispondi(_body(net, p=f"s{i}"))
    g.rispondi(_body(net, p="s0"))       # 429: non conta fra i tempi
    s = g.stato()
    assert s["guidatori"] == 3 and s["celle"] == 0
    r = s["risposta_ms"]
    assert r["n"] == 3 and 0 <= r["p50"] <= r["p95"] < 1000
    for i in range(250):                  # i campioni sono limitati a CAMPIONI_MAX (200), non a guida_max
        t[0] += 11
        g.rispondi(_body(net, p="z"))
    assert g.stato()["risposta_ms"]["n"] == CAMPIONI_MAX == 200
    t[0] += 11
    assert g.stato()["guidatori"] == 0


def test_http_api_status():
    sim, runner, srv, base = _server()
    try:
        assert json.load(urllib.request.urlopen(base + "/api/status"))["guidatori"] == 0
        _post(base, _body(sim.net))
        s = json.load(urllib.request.urlopen(base + "/api/status"))
        assert s["guidatori"] == 1 and s["celle"] == 0 and s["risposta_ms"]["n"] == 1
        assert set(s) == {"guidatori", "celle", "risposta_ms"}
    finally:
        srv.shutdown()


def misura_risposte(n=200):
    """n richieste a /api/guida con pseudonimi diversi e tempi finti: (millisecondi ordinati, n, p50, p95)."""
    import time
    net = demo_city()
    guida = Guida(net, lambda edge, nxt, t: ([(0.0, 30.0), (60.0, 90.0)], "g"), n)
    sim, runner, srv, base = _server(guida)
    ms = []
    try:
        for i in range(n):
            t0 = time.perf_counter()
            code, _ = _post(base, _body(sim.net, p=f"misura-{i}"))
            ms.append((time.perf_counter() - t0) * 1000)
            assert code == 200
    finally:
        srv.shutdown()
    ms.sort()
    return ms, n, ms[int(0.50 * n)], ms[int(0.95 * n)]


def test_tempi_di_risposta_p95_sotto_100_ms():
    ms, n, p50, p95 = misura_risposte(200)
    assert n == 200 and p95 < 100, (p50, p95)


def test_nessuna_coordinata_nei_log(capfd, monkeypatch):
    """Voce 80.5: ne' stdout/stderr ne' log_message/log_error vedono mai lat, lon o il corpo."""
    from http.server import BaseHTTPRequestHandler
    visti = []
    for nome in ("log_message", "log_error", "log_request"):
        monkeypatch.setattr(BaseHTTPRequestHandler, nome,
                            lambda self, *a, _n=nome, **k: visti.append((_n, a)), raising=True)
    sim, runner, srv, base = _server()
    e = _edge(sim.net)
    gps = {"lat": 45.123456, "lon": 9.654321}
    try:
        validi = {"p": "g1", "edge": e.id, "pos": 5.0, "v": 5.0, **gps}
        sbagliati = [{**validi, "edge": "no-such-edge"}, {**validi, "v": "veloce"}, {**validi, "pos": float("nan")},
                     {"p": "g2", "lat": 45.123456, "lon": 9.654321}]
        for i, corpo in enumerate([validi, *sbagliati]):
            _post(base, {**corpo, "p": f"g{i}"} if "p" in corpo else corpo)
            for path in ("/api/guida", "/api/report"):
                data = json.dumps({**corpo, "car": f"c{i}"}).encode()
                req = urllib.request.Request(base + path, data=data, method="POST")
                try:
                    urllib.request.urlopen(req, timeout=5)
                except urllib.error.HTTPError:
                    pass
        for raw in (b'{"lat": 45.123456, "lon": 9.654321',                       # JSON troncato
                    b'{"lat": 45.123456, "lon": 9.654321' + b" " * 2000):        # troppo grande
            try:
                _post(base, None, raw=raw)
            except OSError:   # il server chiude senza leggere un corpo troppo grande
                pass
    finally:
        srv.shutdown()
    out, err = capfd.readouterr()
    for testo in (out, err, repr(visti)):
        for tracce in ("45.1234", "9.6543", "lat", "lon"):
            assert tracce not in testo, tracce


def test_passaggi_in_coda_solo_dopo_il_consiglio():
    """Se il consiglio fallisce la richiesta non e' stata servita: i passaggi non entrano in coda."""
    import pytest
    net = demo_city()
    g = Guida(net, None, 50, now=lambda: 1000.0)
    nodo = _edge(net).to_node

    def rotto(*_a, **_k):
        raise RuntimeError("consiglio rotto")

    g._consiglio = rotto
    with pytest.raises(RuntimeError):
        g.rispondi(_body(net, passaggi=[{"nodo": nodo, "t": 990.0}]))
    assert len(g.coda) == 0


def test_pos_fuori_dalla_strada_400_bordi_ammessi():
    net = demo_city()
    g = Guida(net, None, 50, now=lambda: 1000.0)
    L = _edge(net).length
    for i, pos in enumerate((-0.001, L + 0.001, 1e300, -1e300)):
        assert g.rispondi(_body(net, p=f"x{i}", pos=pos))[0] == 400, pos
    assert g.attivi == {}                          # un 400 non registra il guidatore
    assert g.rispondi(_body(net, p="z0", pos=0.0))[0] == 200
    assert g.rispondi(_body(net, p="z1", pos=L))[0] == 200
