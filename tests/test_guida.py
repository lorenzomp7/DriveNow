"""POST /api/guida (voce 78): una richiesta, una risposta, per i guidatori veri.

I dati mancanti non sono mai un verde sicuro; la posizione resta in memoria al massimo 10 s e non entra nella flotta.
"""
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from drivenow.guida import CAMPIONI_MAX, INTERVALLO_MIN, Guida, affidabilita
from drivenow.matching import Abbinatore, Proiezione
from drivenow.network import demo_city, load_sumo_net
from drivenow.server import Runner, make_handler
from drivenow.simulation import SimConfig, Simulation

KMH = 3.6
WB = "data/hamburg/willy-brandt/corridor.net.xml"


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
    assert r["semaforo"] == {"nodo": _edge(net).to_node, "distanza": 100.0, "accesso": _edge(net).id}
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


def test_lat_lon_e_stato_non_si_conservano():
    """Forma B (dal telefono): coordinate, strada, punto e stato del filtro servono per rispondere e basta."""
    net, proj, e, pos, dir_ = _approccio_wb()
    t = [1000.0]
    g = Guida(net, None, 50, now=lambda: t[0])
    prima = (len(g.abbinatore._celle), repr(vars(g.advisor)), set(vars(g.abbinatore)))
    lon, lat = proj.lonlat(*net.point_at(e.id, pos)[:2])
    stato = {"edge": e.id, "s": pos - 9.87654, "v": 9.5, "P": [4.0, 0.0, 0.5], "t": 999.0}
    code, r = g.rispondi({"p": "zz9", "lat": lat, "lon": lon, "v": 9.87654, "dir": dir_, "prec": 6.0, "stato": stato})
    assert code == 200 and r["abbinamento"] == "certo" and r["stato"]["edge"] == e.id
    conservato = repr(g.__dict__) + repr(dict(g.attivi)) + repr(list(g.durate)) + repr(list(g.coda))
    for traccia in (f"{lat:.4f}", f"{lon:.4f}", e.id, "9.87654", str(round(r["stato"]["s"], 2))):
        assert traccia not in conservato, traccia
    assert g.attivi == {"zz9": 1000.0}                       # resta solo il pseudonimo con l'istante
    # nemmeno nell'abbinatore e nell'advisor: niente cache per strada o punto, nessun campo nuovo
    assert (len(g.abbinatore._celle), repr(vars(g.advisor)), set(vars(g.abbinatore))) == prima
    t[0] += 10.5                                             # scaduto: sparisce anche senza nuove richieste
    assert g.stato()["guidatori"] == 0 and "zz9" not in repr(g.__dict__)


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


def _acc(net, nodo):
    """Una strada che arriva al nodo."""
    return next(e.id for e in net.edges.values() if e.to_node == nodo)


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
    A0, A1 = _acc(net, sig[0]), _acc(net, sig[1])
    passaggi = [{"nodo": sig[0], "accesso": A0, "t": 950.0}, {"nodo": sig[0], "accesso": A0, "t": 950.4},
                {"nodo": sig[1], "accesso": A1, "t": 955.0}, {"nodo": sig[0], "accesso": A0, "t": 899.0}]
    assert g.rispondi(_body(net, passaggi=passaggi))[0] == 200
    assert sorted((a["semaforo"], a["accesso"], a["secondo"], a["conteggio"]) for a in g.coda) == sorted([
        (sig[0], A0, 950, 2), (sig[1], A1, 955, 1), (sig[0], A0, 899, 1)])
    for a in g.coda:
        assert set(a) == {"semaforo", "accesso", "secondo", "conteggio"}
    # niente pseudonimo ne' posizione nella coda (l'accesso e' la strada che arriva al semaforo, non dove sta l'auto)
    assert "a1" not in repr(list(g.coda)) and "pos" not in repr(list(g.coda))


def test_la_coda_scarta_nodi_non_semaforo_tempi_assurdi_e_voci_malformate():
    net = demo_city()
    sig, other = _nodi(net)
    g = Guida(net, None, 50, now=lambda: 1000.0)
    A0 = _acc(net, sig[0])
    brutti = [{"nodo": other, "accesso": _acc(net, other), "t": 990.0}, {"nodo": "nessuno", "accesso": A0, "t": 990.0},
              {"nodo": sig[0], "accesso": A0, "t": 5000.0}, {"nodo": sig[0], "accesso": A0, "t": 1.0},
              {"nodo": sig[0], "accesso": A0, "t": float("nan")}, {"nodo": sig[0], "accesso": A0}, "x", 7,
              {"nodo": 3, "accesso": A0, "t": 990.0}, {"nodo": sig[0], "accesso": A0, "t": "990"},
              {"nodo": sig[0], "t": 990.0},                                       # senza accesso
              {"nodo": sig[0], "accesso": 5, "t": 990.0}, {"nodo": sig[0], "accesso": "nessuna", "t": 990.0},
              {"nodo": sig[0], "accesso": _acc(net, other), "t": 990.0}]         # una strada che non arriva a quel nodo
    assert g.rispondi(_body(net, passaggi=brutti[:10]))[0] == 200
    assert g.rispondi(_body(net, p="a2", passaggi=brutti[10:]))[0] == 200
    assert len(g.coda) == 0
    # passaggi che non e' una lista, o troppi: richiesta sbagliata
    assert g.rispondi(_body(net, p="b", passaggi="x"))[0] == 400
    assert g.rispondi(_body(net, p="c", passaggi=[{"nodo": sig[0], "accesso": A0, "t": 990.0}] * 11))[0] == 400
    assert len(g.coda) == 0


def test_orologio_del_telefono_avanti_corretto_con_ora_invio():
    net = demo_city()
    sig, _ = _nodi(net)
    g = Guida(net, None, 50, now=lambda: 1000.0)
    # il telefono e' avanti di 120 s: il passaggio di 30 s fa e' per lui a 1090, l'invio a 1120
    A0 = _acc(net, sig[0])
    passaggio = [{"nodo": sig[0], "accesso": A0, "t": 1090.0}]
    assert g.rispondi(_body(net, p="senza", passaggi=passaggio))[0] == 200
    assert len(g.coda) == 0                                      # senza ora_invio: scartato come prima
    assert g.rispondi(_body(net, p="con", passaggi=passaggio, ora_invio=1120.0))[0] == 200
    assert [(a["semaforo"], a["secondo"]) for a in g.coda] == [(sig[0], 970)]          # 1000 - 30
    # un ora_invio non numerico vale come assente; un passaggio ancora fuori tempo dopo la correzione e' scartato
    g2 = Guida(net, None, 50, now=lambda: 1000.0)
    assert g2.rispondi(_body(net, p="x", passaggi=passaggio, ora_invio="1120"))[0] == 200
    assert g2.rispondi(_body(net, p="y", passaggi=[{"nodo": sig[0], "accesso": A0, "t": 100.0}], ora_invio=1120.0))[0] == 200
    assert len(g2.coda) == 0


def test_una_richiesta_rifiutata_non_mette_nulla_in_coda():
    net = demo_city()
    sig, _ = _nodi(net)
    g = Guida(net, None, 50, now=lambda: 1000.0)
    p = [{"nodo": sig[0], "accesso": _acc(net, sig[0]), "t": 990.0}]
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
        g.rispondi(_body(net, p="a", passaggi=[{"nodo": sig[0], "accesso": _acc(net, sig[0]), "t": t[0] - 1}]))
    assert len(g.coda) == 4
    assert g.coda.maxlen == 4
    assert [a["secondo"] for a in g.coda] == sorted(a["secondo"] for a in g.coda)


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
        assert set(s) == {"guidatori", "celle", "risposta_ms", "viaggi"} and s["viaggi"] is None   # viaggi: archivio spento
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
        g.rispondi(_body(net, passaggi=[{"nodo": nodo, "accesso": _acc(net, nodo), "t": 990.0}]))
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


# -- forma B: lat/lon dal telefono (voce 79) ----------------------------------------------------------------

def _wb():
    import functools
    import os

    @functools.lru_cache(maxsize=None)
    def carica():
        net = load_sumo_net(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), WB))
        return net, Proiezione(net.geo), Abbinatore(net)
    return carica()


def _bussola(net, edge, pos):
    import math
    return math.degrees(-net.point_at(edge, pos)[2] + math.pi / 2) % 360


def _approcci_wb(quanti=40):
    """Strade che finiscono in un semaforo, con un punto a 50 m dalla linea."""
    net, proj, ab = _wb()
    out = []
    for e in net.edges.values():
        if net.nodes[e.to_node].kind == "signal" and e.length >= 70:
            out.append((e, e.length - 50.0))
        if len(out) == quanti:
            break
    return net, proj, out


def _approccio_wb():
    net, proj, ab = _wb()
    for e, pos in _approcci_wb(200)[2]:
        r = ab.abbina(*_gps(net, proj, e, pos)[:2], 10.0, _bussola(net, e.id, pos), 6.0, None, 1000.0)
        if r.certo and r.edge == e.id:
            return net, proj, e, pos, _bussola(net, e.id, pos)
    raise AssertionError("nessun approccio non ambiguo")


def _gps(net, proj, e, pos):
    lon, lat = proj.lonlat(*net.point_at(e.id, pos)[:2])
    return lat, lon, None


def _gps_body(net, proj, e, punto, **over):
    lat, lon, _ = _gps(net, proj, e, punto)
    b = {"p": "a1", "lat": lat, "lon": lon, "v": 10.0, "dir": _bussola(net, e.id, punto), "prec": 6.0}
    b.update(over)
    return b


def test_lat_lon_abbinati_danno_il_semaforo_vero():
    net, proj, approcci = _approcci_wb(100)
    t = [1000.0]
    g = Guida(net, None, 100, now=lambda: t[0])
    certi = 0
    for i, (e, pos) in enumerate(approcci):
        t[0] += 1.0
        code, r = g.rispondi(_gps_body(net, proj, e, pos, p=f"p{i}"))
        assert code == 200
        if r["abbinamento"] == "certo":
            certi += 1
            assert r["semaforo"]["nodo"] == e.to_node, e.id
            assert abs(r["semaforo"]["distanza"] - 50.0) < 4.0
            assert r["stato"]["edge"] == e.id and r["affidabilita"] == "nessuna"
            assert set(r) == {"consiglio", "fascia", "semaforo", "secondi", "affidabilita", "abbinamento", "stato"}
    assert certi >= 20


INCERTO = {"consiglio": {"kind": "nessuno", "target": None}, "fascia": {"low": None, "high": None},
           "semaforo": None, "secondi": None, "affidabilita": "nessuna", "abbinamento": "incerto", "stato": None}


def test_lat_lon_incerto_nessun_consiglio_200():
    net, proj, e, pos, dir_ = _approccio_wb()
    g = Guida(net, None, 50, now=lambda: 1000.0)
    code, r = g.rispondi(_gps_body(net, proj, e, pos, prec=31.0))          # precisione oltre 30 m
    assert code == 200 and r == INCERTO
    code, r = g.rispondi(_gps_body(net, proj, e, pos, p="a2", lat=-22.9, lon=-43.2))   # fuori mappa
    assert code == 200 and r == INCERTO


def test_lat_lon_su_rete_senza_coordinate_nessun_consiglio():
    net = demo_city()
    g = Guida(net, None, 50, now=lambda: 1000.0)
    code, r = g.rispondi({"p": "a1", "lat": 45.1, "lon": 9.7, "v": 10.0, "dir": 90.0, "prec": 5.0})
    assert code == 200 and r == INCERTO


def test_campi_gps_non_validi_400_stato_malformato_o_scaduto_ignorato():
    net, proj, e, pos, dir_ = _approccio_wb()
    g = Guida(net, None, 50, now=lambda: 1000.0)
    nan, inf = float("nan"), float("inf")
    for over in ({"lat": 91.0}, {"lat": -91.0}, {"lon": -181.0}, {"lon": 181.0}, {"lat": nan}, {"lon": inf}, {"lat": "53"},
                 {"lat": True}, {"prec": 0.0}, {"prec": -1.0}, {"prec": nan}, {"prec": "5"}, {"prec": None},
                 {"dir": 360.0}, {"dir": -1.0}, {"dir": "nord"}, {"dir": nan}, {"v": -1.0}, {"v": 70.0}, {"v": "x"},
                 {"p": ""}, {"p": 5}, {"p": "x" * 65}, {"passaggi": "x"}, {"passaggi": [{}] * 11},
                 {"edge": e.id, "pos": 5.0},                                     # le due forme insieme
                 {"pos": 5.0}):
        code, r = g.rispondi(_gps_body(net, proj, e, pos, **over))
        assert code == 400 and r is None, over
    assert g.attivi == {}
    # v e dir nulli o assenti: ammessi
    for i, over in enumerate(({"v": None}, {"dir": None}, {"v": None, "dir": None})):
        assert g.rispondi(_gps_body(net, proj, e, pos, p=f"n{i}", **over))[0] == 200, over
    senza = _gps_body(net, proj, e, pos, p="n9")
    del senza["v"], senza["dir"]
    assert g.rispondi(senza)[0] == 200
    # stato di tipo sbagliato o incompleto: ignorato come uno scaduto, mai 400 (il telefono rimanda lo stato scritto dal server)
    malformati = [5, "x", [1], {}, {"edge": 5, "s": 1.0, "v": 1.0, "P": [1, 0, 1], "t": 999.0},
                  {"edge": e.id, "s": "x", "v": 1.0, "P": [1, 0, 1], "t": 999.0},
                  {"edge": e.id, "s": 1.0, "v": 1.0, "P": [1, 0], "t": 999.0},
                  {"edge": e.id, "s": 1.0, "v": 1.0, "P": "x", "t": 999.0},
                  {"edge": e.id, "s": nan, "v": 1.0, "P": [1, 0, 1], "t": 999.0}]
    for i, st in enumerate(malformati):
        code, r = g.rispondi(_gps_body(net, proj, e, pos, p=f"m{i}", stato=st))
        assert code == 200 and r["abbinamento"] == "certo" and abs(r["stato"]["P"][0] - 36.0) < 0.5, st
    # stato scaduto, di un'altra rete, non semidefinito: ignorato (200, filtro ripartito da capo con P = prec^2)
    cattivi = [{"edge": e.id, "s": pos, "v": 10.0, "P": [4.0, 0.0, 0.5], "t": 900.0},
               {"edge": "altra-rete", "s": pos, "v": 10.0, "P": [4.0, 0.0, 0.5], "t": 999.0},
               {"edge": e.id, "s": pos, "v": 10.0, "P": [1.0, 5.0, 1.0], "t": 999.0}]
    for i, st in enumerate(cattivi):
        code, r = g.rispondi(_gps_body(net, proj, e, pos, p=f"s{i}", stato=st))
        assert code == 200 and r["abbinamento"] == "certo" and abs(r["stato"]["P"][0] - 36.0) < 0.5, st
    code, r = g.rispondi(_gps_body(net, proj, e, pos, p="s9", stato={"edge": e.id, "s": pos - 9.0, "v": 10.0,
                                                                   "P": [4.0, 0.0, 0.5], "t": 999.0}))
    assert code == 200 and r["stato"]["P"][0] < 20.0                             # lo stato buono e' usato


def test_http_lat_lon_e_passaggi_in_coda_anche_se_incerto():
    net, proj, e, pos, dir_ = _approccio_wb()
    nodo = e.to_node
    guida = Guida(net, None, 50)
    sim, runner, srv, base = _server(guida)
    try:
        code, r = _post(base, _gps_body(net, proj, e, pos, prec=31.0, passaggi=[{"nodo": nodo, "accesso": e.id, "t": guida.now() - 5}]))
        assert code == 200 and r["abbinamento"] == "incerto" and r["stato"] is None
        assert len(guida.coda) == 1 and guida.coda[0]["semaforo"] == nodo
        code, r = _post(base, _gps_body(net, proj, e, pos, p="a2"))
        assert code == 200 and r["abbinamento"] == "certo" and r["semaforo"]["nodo"] == nodo
        assert _post(base, _gps_body(net, proj, e, pos, p="a3", lat=95.0))[0] == 400
        assert runner.fleet.cars == {}
    finally:
        srv.shutdown()


def test_manifest_servito_con_il_suo_tipo(tmp_path):
    from drivenow import server
    web = tmp_path / "web"
    web.mkdir()
    (web / "guida.webmanifest").write_text("{}")
    old = server.WEB_DIR
    server.WEB_DIR = str(web)
    try:
        sim, runner, srv, base = _server()
        try:
            r = urllib.request.urlopen(base + "/guida.webmanifest")
            assert r.headers["Content-Type"].startswith("application/manifest+json")
        finally:
            srv.shutdown()
    finally:
        server.WEB_DIR = old


def test_tempi_di_risposta_p95_sotto_100_ms_forma_b_su_willy_brandt():
    import time
    net, proj, approcci = _approcci_wb(40)
    guida = Guida(net, None, 400)
    sim, runner, srv, base = _server(guida)
    ms = []
    try:
        for i in range(200):
            e, pos = approcci[i % len(approcci)]
            corpo = _gps_body(net, proj, e, pos, p=f"misura-{i}")
            t0 = time.perf_counter()
            code, _ = _post(base, corpo)
            ms.append((time.perf_counter() - t0) * 1000)
            assert code == 200
    finally:
        srv.shutdown()
    ms.sort()
    assert ms[int(0.95 * len(ms))] < 100, (ms[len(ms) // 2], ms[int(0.95 * len(ms))])
    assert guida.stato()["risposta_ms"]["n"] == 200


def test_stato_manomesso_via_guida_200_finito_e_json_senza_nan():
    import math
    net, proj, e, pos, dir_ = _approccio_wb()
    g = Guida(net, None, 100, now=lambda: 1000.0)
    base = {"edge": e.id, "s": 3, "v": 0, "P": [4.0, 0.0, 0.5], "t": 999.0}
    casi = [{**base, "P": [1e308, 1e200, 1e200]}, {**base, "v": 1e308, "P": [0, 0, 0]}, {**base, "s": 1e300},
            {**base, "t": 1e308}, {**base, "v": 1e308}]
    for i, st in enumerate(casi):
        code, r = g.rispondi(_gps_body(net, proj, e, pos, p=f"m{i}", stato=st))
        assert code == 200 and r["abbinamento"] == "certo", st
        json.dumps(r, allow_nan=False)
        assert abs(r["stato"]["s"] - pos) < 15.0 and math.isfinite(r["stato"]["P"][0]), st


def test_http_la_risposta_non_contiene_nan(monkeypatch):
    """Se mai un numero non finito arrivasse alla risposta, il server non manda JSON non valido."""
    net, proj, e, pos, dir_ = _approccio_wb()
    guida = Guida(net, None, 50)
    sim, runner, srv, base = _server(guida)
    try:
        code, r = _post(base, _gps_body(net, proj, e, pos, stato={"edge": e.id, "s": 3, "v": 0, "P": [1e308, 1e200, 1e200], "t": guida.now()}))
        assert code == 200 and r["abbinamento"] == "certo"
        original = guida.rispondi
        monkeypatch.setattr(guida, "rispondi", lambda b: (200, {"x": float("nan")}))
        req = urllib.request.Request(base + "/api/guida", data=b"{}", method="POST")
        try:
            urllib.request.urlopen(req, timeout=5)
            raise AssertionError("risposta con NaN consegnata")
        except urllib.error.HTTPError as err:
            assert err.code == 500
        monkeypatch.setattr(guida, "rispondi", original)
    finally:
        srv.shutdown()


# -- voce 76: le celle ----------------------------------------------------------------------------------------------

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from overpass_finto import ServerFinto  # noqa: E402

from drivenow import cells  # noqa: E402
from drivenow.cells import Celle  # noqa: E402

BS_LAT, BS_LON = 45.5416, 10.2118          # Brescia: lontano dalla rete di Amburgo
TEMPI_VERDI = lambda edge, nxt, t: ([(0.0, 99.0)], "g")


def _gps_cella(**over):
    b = {"p": "c1", "lat": BS_LAT, "lon": BS_LON, "v": 8.0, "dir": 0.0, "prec": 5.0}
    b.update(over)
    return b


def _celle_brescia(tmp_path, **kw):
    s = ServerFinto(centro=(BS_LAT, BS_LON))
    c = Celle(str(tmp_path / "celle"), tempi_fn=kw.pop("tempi_fn", TEMPI_VERDI), url=s.url, **kw)
    c.intervallo = 0.0
    return s, c


def test_mappa_in_preparazione_poi_consiglio_dalla_cella(tmp_path):
    s, c = _celle_brescia(tmp_path)
    try:
        g = Guida(demo_city(), TEMPI_VERDI, 50, now=lambda: 1000.0, celle=c)
        code, r = g.rispondi(_gps_cella())
        assert code == 200 and r["mappa"] == "in preparazione"
        assert r["consiglio"] == {"kind": "nessuno", "target": None} and r["stato"] is None
        assert r["abbinamento"] == "incerto" and r["semaforo"] is None and r["affidabilita"] == "nessuna"
        assert c.lavora_una_volta() is True
        code, r = g.rispondi(_gps_cella(p="c2"))
        assert code == 200 and r["abbinamento"] == "certo" and "mappa" not in r
        assert r["semaforo"]["nodo"] == "103" and r["semaforo"]["accesso"] == "w2000:201:103"
        assert 90 < r["semaforo"]["distanza"] < 110 and r["stato"]["edge"] == "w2000:201:103"
        assert r["affidabilita"] == "certa" and r["consiglio"]["kind"] != "nessuno"
        assert g.stato()["celle"] == 1
    finally:
        s.chiudi()


def test_senza_celle_fuori_rete_nessun_consiglio_senza_il_campo_mappa():
    g = Guida(demo_city(), None, 50, now=lambda: 1000.0)
    code, r = g.rispondi(_gps_cella())
    assert code == 200 and r == INCERTO


def test_la_rete_base_ha_la_precedenza(tmp_path):
    s, c = _celle_brescia(tmp_path)
    try:
        net, proj, e, pos, dir_ = _approccio_wb()
        g = Guida(net, None, 50, now=lambda: 1000.0, celle=c)
        code, r = g.rispondi(_gps_body(net, proj, e, pos))
        assert code == 200 and r["abbinamento"] == "certo" and r["semaforo"]["nodo"] == e.to_node and "mappa" not in r
        assert s.n_richieste == 0 and c.n_pronte() == 0
        # un altro motivo di incertezza della rete base (precisione) non chiama le celle
        code, r = g.rispondi(_gps_body(net, proj, e, pos, p="a2", prec=31.0))
        assert r == INCERTO and "mappa" not in r and s.n_richieste == 0
        # fuori dalla rete base: la cella
        code, r = g.rispondi(_gps_cella(p="a3"))
        assert r["mappa"] == "in preparazione"
    finally:
        s.chiudi()


def test_passaggi_di_una_cella_in_coda_e_quelli_sbagliati_scartati(tmp_path):
    s, c = _celle_brescia(tmp_path)
    try:
        g = Guida(demo_city(), TEMPI_VERDI, 50, now=lambda: 1000.0, celle=c)
        g.rispondi(_gps_cella())
        c.lavora_una_volta()
        buono = {"nodo": "103", "accesso": "w2000:201:103", "t": 995.0}
        sbagliati = [{"nodo": "103", "accesso": "w1000:101:102", "t": 995.0},     # la strada non arriva al semaforo
                     {"nodo": "101", "accesso": "w1000:103:101", "t": 995.0},     # non e' un semaforo
                     {"nodo": "999", "accesso": "w2000:201:103", "t": 995.0},     # nodo sconosciuto
                     {"nodo": "103", "accesso": "w2000:201:103", "t": 100.0}]     # troppo vecchio
        code, _ = g.rispondi(_gps_cella(p="c2", passaggi=[buono] + sbagliati))
        assert code == 200
        assert list(g.coda) == [{"semaforo": "103", "accesso": "w2000:201:103", "secondo": 995, "conteggio": 1}]
        # la cella e' uscita dalla memoria: il suo passaggio si scarta
        g.coda.clear()
        c._memoria.clear()
        g.rispondi(_gps_cella(p="c3", passaggi=[buono]))
        assert list(g.coda) == []
    finally:
        s.chiudi()


def test_status_conta_le_celle_pronte(tmp_path):
    s, c = _celle_brescia(tmp_path)
    try:
        g = Guida(demo_city(), None, 50, celle=c)
        sim, runner, srv, base = _server(g)
        try:
            assert json.load(urllib.request.urlopen(base + "/api/status"))["celle"] == 0
            code, r = _post(base, _gps_cella())
            assert code == 200 and r["mappa"] == "in preparazione"
            c.lavora_una_volta()
            st = json.load(urllib.request.urlopen(base + "/api/status"))
            assert st["celle"] == 1 and isinstance(st["celle"], int)
            code, r = _post(base, _gps_cella(p="c2"))
            assert code == 200 and r["abbinamento"] == "certo"
        finally:
            srv.shutdown()
    finally:
        s.chiudi()
