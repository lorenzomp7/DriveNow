"""POST /api/viaggi (voce 85): server vero su 127.0.0.1, token Firebase finti firmati con una chiave giocattolo, nessuna rete."""
import gzip
import http.client
import itertools
import json
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import jwt_finto as J
from drivenow.firebase_token import VerificaFirebase
from drivenow.network import demo_city, load_sumo_net
from drivenow.probe import ProbeLearner
from drivenow.server import Runner, make_handler
from drivenow.signal_store import SignalStore
from drivenow.simulation import SimConfig, Simulation
from drivenow.trip_store import (LOTTO_MAX_BYTE, LOTTI_MINUTO, ArchivioViaggi, Elaboratore, LimiteMinuto, ProbeBloccato,
                                 Ricezione)

ORIGINE = "https://esempio.invalid"
EMAIL = "persona.finta@esempio.invalid"
V1 = "a" * 32
CONTATORE = itertools.count()


class Mondo:
    pass


@pytest.fixture
def mondo(tmp_path):
    m = Mondo()
    m.ora = time.time()
    m.chiamate = []

    def scarica():
        m.chiamate.append(1)
        return json.dumps({"keys": [J.jwk("k1")]}).encode(), 3600

    m.cartella = tmp_path
    m.sem = SignalStore.apri(tmp_path, environ={"DRIVENOW_TZ": "Europe/Berlin"})
    m.arch = ArchivioViaggi.apri(tmp_path, m.sem.tz)
    m.verifica = VerificaFirebase(J.PROGETTO, scarica=scarica)
    m.ric = Ricezione(m.arch, m.verifica, LimiteMinuto(LOTTI_MINUTO))
    m.sim = Simulation(demo_city(), SimConfig(seed=2))
    runner = Runner(m.sim, speed=1)
    m.srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runner, allowed_origins=(ORIGINE,), viaggi=m.ric))
    m.srv.daemon_threads = True
    threading.Thread(target=m.srv.serve_forever, daemon=True).start()
    m.base = f"http://127.0.0.1:{m.srv.server_address[1]}"
    yield m
    m.srv.shutdown()
    m.arch.chiudi()
    m.sem.chiudi()


def lotto(viaggio=V1, n=3, t0=None, **extra):
    t0 = time.time() - 100 if t0 is None else t0
    return {"v": 1, "id": viaggio, "punti": [[t0 + i, 53.55, 10.0, 5.0, 90.0, 5.0] for i in range(n)], **extra}


def invia(m, corpo=None, token="buono", raw=None, headers=None):
    dati = raw if raw is not None else gzip.compress(json.dumps(corpo if corpo is not None else lotto()).encode())
    h = {"Content-Type": "application/json", "Content-Encoding": "gzip"}
    if token == "buono":
        token = J.token(time.time(), sub=f"utente-{next(CONTATORE)}")           # un utente diverso a ogni richiesta
    if token:
        h["Authorization"] = "Bearer " + token
    h.update(headers or {})
    req = urllib.request.Request(m.base + "/api/viaggi", data=dati, headers=h, method="POST")
    try:
        r = urllib.request.urlopen(req, timeout=5)
        return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


def lotti_nel_db(m):
    return m.arch.conn.execute("SELECT count(*) FROM lotti").fetchone()[0]


def test_lotto_senza_token_o_con_token_scaduto_rifiutato(mondo):
    m = mondo
    code, _, h = invia(m, token=None)
    assert code == 401 and h["WWW-Authenticate"] == "Bearer"
    assert invia(m, headers={"Authorization": "Basic abc"})[0] == 401
    assert invia(m, token=J.token(time.time() - 7200))[0] == 401                  # scaduto
    assert invia(m, token=J.token(time.time(), progetto=J.ALTRO_PROGETTO))[0] == 401
    assert invia(m, token="x" * 5000)[0] == 401
    assert lotti_nel_db(m) == 0


def test_lotto_buono_accettato_e_duplicato(mondo):
    m = mondo
    code, body, _ = invia(m)
    assert code == 202 and json.loads(body) == {"ricevuto": 3}
    assert lotti_nel_db(m) == 1 and m.arch.conn.execute("SELECT count(*) FROM punti").fetchone()[0] == 3
    corpo = lotto(viaggio="b" * 32)
    assert invia(m, corpo)[0] == 202
    code, body, _ = invia(m, corpo)
    assert code == 200 and json.loads(body) == {"duplicato": True}
    assert lotti_nel_db(m) == 2


def test_senza_progetto_o_senza_archivio_503_non_configurato(mondo):
    m = mondo
    for ric in (Ricezione(m.arch, None), Ricezione(None, m.verifica)):       # niente progetto, niente archivio
        runner = Runner(m.sim, speed=1)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runner, viaggi=ric))
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        m2 = Mondo()
        m2.base = f"http://127.0.0.1:{srv.server_address[1]}"
        code, body, _ = invia(m2)
        assert code == 503 and b"non configurato" in body
        srv.shutdown()
    runner = Runner(m.sim, speed=1)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runner))                     # nessun archivio dei viaggi
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    m3 = Mondo()
    m3.base = f"http://127.0.0.1:{srv.server_address[1]}"
    assert invia(m3)[0] == 503
    srv.shutdown()
    assert lotti_nel_db(m) == 0


def test_chiavi_di_google_non_disponibili_503_mai_accettato(mondo):
    m = mondo

    def rotto():
        raise OSError("rete")
    m.ric.verifica = VerificaFirebase(J.PROGETTO, scarica=rotto)
    code, _, h = invia(m)
    assert code == 503 and h["Retry-After"] == "60"
    assert lotti_nel_db(m) == 0


def test_limiti_di_dimensione_e_formato(mondo):
    m = mondo
    # 413 oltre il tetto del corpo compresso, senza leggere il corpo (Content-Length dichiarato e mai inviato)
    c = http.client.HTTPConnection("127.0.0.1", m.srv.server_address[1], timeout=5)
    c.putrequest("POST", "/api/viaggi")
    for k, v in {"Authorization": "Bearer " + J.token(time.time()), "Content-Encoding": "gzip",
                 "Content-Length": str(LOTTO_MAX_BYTE + 1)}.items():
        c.putheader(k, v)
    c.endheaders()
    assert c.getresponse().status == 413
    c.close()
    # bomba gzip: piccola compressa, oltre 2 MB in chiaro
    assert invia(m, raw=gzip.compress(b"0" * (3 * 1024 * 1024)))[0] == 413
    for raw in (b"non e' gzip", gzip.compress(b"{rotto"), gzip.compress(b"[1,2]")):
        assert invia(m, raw=raw)[0] == 400
    assert invia(m, raw=gzip.compress(json.dumps(lotto()).encode()), headers={"Content-Encoding": "identity"})[0] == 400
    assert invia(m, {**lotto(), "id": "no"})[0] == 400
    cattivo = lotto(n=3)
    cattivo["punti"][1][0] = cattivo["punti"][0][0]                                       # t non crescente
    assert invia(m, cattivo)[0] == 400
    assert invia(m, lotto(n=3601))[0] == 400
    c = http.client.HTTPConnection("127.0.0.1", m.srv.server_address[1], timeout=5)       # senza Content-Length
    c.putrequest("POST", "/api/viaggi")
    c.putheader("Authorization", "Bearer " + J.token(time.time()))
    c.endheaders()
    assert c.getresponse().status == 400
    c.close()
    assert lotti_nel_db(m) == 0                                                           # niente di parziale


def test_429_al_settimo_lotto_nel_minuto_e_un_altro_token_passa(mondo):
    m = mondo
    tok = J.token(time.time(), sub="utente-uno")
    for i in range(LOTTI_MINUTO):
        assert invia(m, lotto(viaggio=f"{i:032x}"), token=tok)[0] == 202
    code, _, h = invia(m, lotto(viaggio="9" * 32), token=tok)
    assert code == 429 and int(h["Retry-After"]) >= 1
    assert invia(m, lotto(viaggio="8" * 32), token=J.token(time.time(), sub="utente-due"))[0] == 202


def test_il_token_non_compare_mai_nel_database(mondo):
    m = mondo
    ora = time.time()
    token = J.token(ora, sub="utente-segreto-xyz")
    firma = token.rsplit(".", 1)[1]
    for i in range(3):
        assert invia(m, lotto(viaggio=f"{i:032x}"), token=token)[0] == 202
    el = Elaboratore(m.arch, load_sumo_net("data/hamburg/willy-brandt/corridor.net.xml"), m.sem, ProbeBloccato(ProbeLearner()))
    el.elabora_pendenti()
    m.arch.backup_se_serve()
    m.arch.conn.commit()
    m.sem.scrivi()
    cercati = [token.encode(), firma.encode(), b"utente-segreto-xyz", EMAIL.encode(), token.split(".")[1].encode()]
    visti = 0
    for f in sorted(m.cartella.rglob("*")):
        if f.is_file():
            dati = f.read_bytes()
            visti += 1
            for s in cercati:
                assert s not in dati, f.name
    assert visti >= 4 and (m.cartella / "viaggi.db-wal").exists()
    # nemmeno la memoria di processo del limite tiene l'utente in chiaro
    assert "utente-segreto-xyz" not in repr(vars(m.ric.limite)) and token not in repr(vars(m.ric))


def test_cors_preflight_con_authorization(mondo):
    m = mondo
    req = urllib.request.Request(m.base + "/api/viaggi", method="OPTIONS", headers={
        "Origin": ORIGINE, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type"})
    r = urllib.request.urlopen(req, timeout=5)
    assert r.status == 204 and r.headers["Access-Control-Allow-Origin"] == ORIGINE
    assert "Authorization" in r.headers["Access-Control-Allow-Headers"]


def test_status_con_i_numeri_dei_viaggi(mondo):
    m = mondo
    s = json.load(urllib.request.urlopen(m.base + "/api/status"))
    assert {"guidatori", "celle", "risposta_ms"} <= set(s)
    assert s["viaggi"] == {"lotti_ricevuti": 0, "lotti_in_coda": 0, "punti_in_archivio": 0, "spazio_mb": s["viaggi"]["spazio_mb"]}
    invia(m)
    invia(m, lotto(viaggio="b" * 32, n=5))
    s = json.load(urllib.request.urlopen(m.base + "/api/status"))["viaggi"]
    assert (s["lotti_ricevuti"], s["lotti_in_coda"], s["punti_in_archivio"]) == (2, 2, 8) and s["spazio_mb"] > 0
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Runner(m.sim, speed=1)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    assert json.load(urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/api/status"))["viaggi"] is None
    srv.shutdown()
