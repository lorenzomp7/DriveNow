"""QA voce 86: casi limite di /api/dati/* oltre a tests/test_api_dati.py (bbox al limite, IP, cache piena, thread,
archivi vuoti, finestre a cavallo del ciclo, equivalenza di SignalStore.finestre). Solo test: nessun codice di produzione."""
import hashlib
import hmac
import json
import threading
import urllib.parse

import pytest

from drivenow.api_dati import (CACHE_VOCI_MAX, DatiRicavati, BboxNonValido, ip_cliente, leggi_bbox)
from drivenow.network import demo_city
from drivenow.signal_store import SignalStore
from drivenow.trip_store import LimiteMinuto
from test_api_dati import (ACC, ADESSO, GIORNO as GIORNO_MARTEDI, BBOX, MARTEDI, SEM, mondo, rete, risposta, chiavi, CHIAVI_AMMESSE, V1)  # noqa: F401


# -- bbox ---------------------------------------------------------------------------------------------------

def test_bbox_al_limite_di_5_km_e_appena_sopra():
    # nord-sud: 0.0449 gradi = 4,998 km passa, 0.0450 = 5,009 km no
    assert leggi_bbox("bbox=9,53.5,9.05,53.5449")[3] == 53.545
    with pytest.raises(BboxNonValido, match="troppo grande"):
        leggi_bbox("bbox=9,53.5,9.05,53.545")
    # est-ovest a 53.5: la larghezza dipende dal coseno della latitudine
    with pytest.raises(BboxNonValido, match="troppo grande"):
        leggi_bbox("bbox=9,53.5,9.0758,53.5449")


def test_bbox_antimeridiano_e_poli():
    for q in ("bbox=179.9,0,-179.9,1", "bbox=170,0,-170,1"):          # a cavallo dell'antimeridiano: non supportato, 400
        with pytest.raises(BboxNonValido, match="bbox non valido"):
            leggi_bbox(q)
    assert leggi_bbox("bbox=179.99,0,180,0.01") == (179.99, 0.0, 180.0, 0.01)
    # ai poli i gradi di longitudine si restringono: non esce mai un valore fuori campo
    o, s, e, n = leggi_bbox("bbox=-180,89.99,180,90")
    assert (o, e, n) == (-180.0, 180.0, 90.0)
    with pytest.raises(BboxNonValido):
        leggi_bbox("bbox=0,-91,1,0")


@pytest.mark.parametrize("query", ["bbox=9.9995,53.5495,10.0005,53.5505", "bbox=10.0,53.55,10.001,53.551",
                                   "bbox=9.999,53.549,10.0,53.55"])
def test_bbox_sulla_griglia_non_si_restringe_e_contiene_il_richiesto(query):
    o, s, e, n = leggi_bbox(query)
    ro, rs, re_, rn = (float(x) for x in query.split("=")[1].split(","))
    assert o <= ro and s <= rs and e >= re_ and n >= rn
    assert (e - o) - (re_ - ro) < 0.00201 and (n - s) - (rn - rs) < 0.00201      # allarga al massimo di 2 quadrati


def test_bbox_parametri_ripetuti_lunghi_e_strani():
    for q in ("bbox=" + BBOX.replace("9.99", "9.99") + "&bbox=1,2,3,4", "bbox=" + "1," * 40000, "bbox=" + "9" * 100000,
              "bbox=%00,1,2,3", "bbox=1,2,3,4%0a", "bbox=\u0663,2,3,4"):
        try:
            leggi_bbox(q)
        except BboxNonValido as ex:
            assert "bbox" in ex.args[0] or "riquadro" in ex.args[0]


def test_bbox_percent_encoding_e_virgole_codificate(mondo):
    q = "bbox=" + urllib.parse.quote(BBOX, safe="")
    assert risposta(mondo, "semafori", q)[0] == 200


# -- IP -----------------------------------------------------------------------------------------------------

def test_ip_cliente_spoofing_e_varianti():
    assert ip_cliente("203.0.113.5", "10.0.0.1") == "203.0.113.5"
    assert ip_cliente("2001:db8::5", "198.51.100.7") == ip_cliente("2001:db8::5", None)
    assert ip_cliente("::ffff:203.0.113.5", "198.51.100.7") == "203.0.113.5"             # IPv4 mappato su IPv6, pubblico
    assert ip_cliente("::ffff:10.0.0.2", "198.51.100.7") == "198.51.100.7"               # mappato privato: e' il proxy
    assert ip_cliente("::1", "198.51.100.7, 198.51.100.8") == "198.51.100.8"
    assert ip_cliente("172.17.0.1", "1.1.1.1, 198.51.100.9") == "198.51.100.9"           # bridge di Docker
    assert ip_cliente("127.0.0.1", "198.51.100.9,") == "127.0.0.1"                      # ultima voce vuota: ripiega sul client
    assert ip_cliente("127.0.0.1", "  ") == "127.0.0.1"
    assert ip_cliente("127.0.0.1", "2001:db8::1:1:1:1") == ip_cliente("127.0.0.1", "2001:db8::2:2:2:2")
    assert ip_cliente("non-un-ip", "198.51.100.9") == "non-un-ip"
    assert ip_cliente("fe80::1%eth0", None) == ip_cliente("fe80::2", None)


def test_ip_cliente_x_forwarded_for_molto_lungo_non_esplode():
    assert ip_cliente("127.0.0.1", ",".join(["1.2.3.4"] * 5000) + ",198.51.100.9") == "198.51.100.9"


def test_x_forwarded_for_spoofato_da_client_pubblico_non_aggira_il_tetto(mondo):
    # il client reale e' sempre 203.0.113.5: cambiare X-Forwarded-For non da' quote nuove
    for i in range(30):
        ip = ip_cliente("203.0.113.5", f"198.51.100.{i}")
        assert mondo.dati.rispondi("semafori", f"bbox={BBOX}", ip)[0] == 200
    ip = ip_cliente("203.0.113.5", "198.51.100.99")
    assert mondo.dati.rispondi("semafori", f"bbox={BBOX}", ip)[0] == 429


def test_tetto_ipv6_per_64(mondo):
    for i in range(30):
        assert mondo.dati.rispondi("semafori", f"bbox={BBOX}", ip_cliente(f"2001:db8:1:2::{i + 1:x}", None))[0] == 200
    assert mondo.dati.rispondi("semafori", f"bbox={BBOX}", ip_cliente("2001:db8:1:2:ffff::1", None))[0] == 429


# -- cache --------------------------------------------------------------------------------------------------

def test_cache_piena_non_supera_256_voci_e_toglie_le_vecchie(mondo):
    d = DatiRicavati(mondo.net, mondo.sem, mondo.arch, now=lambda: mondo.ora[0], orologio=lambda: mondo.orologio[0],
                     limite=LimiteMinuto(10 ** 6, now=lambda: mondo.ora[0]))
    for i in range(CACHE_VOCI_MAX + 50):
        x = 9.0 + i * 0.002
        assert d.rispondi("semafori", f"bbox={x:.3f},53.5,{x + 0.001:.3f},53.501", "198.51.100.1")[0] == 200
        assert len(d._cache) <= CACHE_VOCI_MAX
    # le piu' vecchie sono state tolte, le ultime ci sono
    assert ("semafori", 9.0, 53.5, 9.001, 53.501) not in d._cache
    ultimo = 9.0 + (CACHE_VOCI_MAX + 49) * 0.002
    assert any(k[0] == "semafori" and abs(k[1] - round(ultimo, 3)) < 1e-9 for k in d._cache)
    # con voci scadute si toglie prima quelle
    mondo.orologio[0] += 61
    d.rispondi("semafori", "bbox=1.000,1.0,1.001,1.001", "198.51.100.1")
    assert len(d._cache) == 1


def test_cambio_di_fascia_durante_la_cache_traffico(mondo):
    """Dentro i 60 s della cache la risposta resta quella della fascia di prima (stessi byte, fascia coerente col corpo);
    dopo i 60 s la fascia nuova e la forma coincide con quella dell'orario nuovo."""
    prima = mondo.dati.rispondi("traffico", f"bbox={BBOX}", "198.51.100.1")[1]
    assert json.loads(prima)["fascia"] == "6-9"
    mondo.ora[0] += 2 * 3600          # ora e' 9:30: altra fascia
    mondo.orologio[0] += 30
    assert mondo.dati.rispondi("traffico", f"bbox={BBOX}", "198.51.100.2")[1] == prima
    mondo.orologio[0] += 31
    j = json.loads(mondo.dati.rispondi("traffico", f"bbox={BBOX}", "198.51.100.3")[1])
    assert j["fascia"] != "6-9" and j["tratti"] == []          # nessun dato nella fascia nuova: assente, mai "libero"


def test_la_cache_distingue_semafori_e_traffico_nello_stesso_riquadro(mondo):
    a = mondo.dati.rispondi("semafori", f"bbox={BBOX}", "198.51.100.1")[1]
    b = mondo.dati.rispondi("traffico", f"bbox={BBOX}", "198.51.100.1")[1]
    assert a != b and "semafori" in json.loads(a) and "tratti" in json.loads(b)


# -- concorrenza --------------------------------------------------------------------------------------------

def test_concorrenza_stessi_byte_e_nessuna_eccezione(mondo):
    d = DatiRicavati(mondo.net, mondo.sem, mondo.arch, now=lambda: mondo.ora[0], orologio=lambda: mondo.orologio[0],
                     limite=LimiteMinuto(10 ** 6, now=lambda: mondo.ora[0]))
    esiti, errori = [], []

    def lavora(n):
        try:
            for i in range(20):
                tipo = "semafori" if (n + i) % 2 else "traffico"
                esiti.append((tipo, d.rispondi(tipo, f"bbox={BBOX}", f"198.51.100.{n}")))
        except Exception as ex:          # pragma: no cover
            errori.append(ex)

    th = [threading.Thread(target=lavora, args=(n,)) for n in range(16)]
    [t.start() for t in th]
    [t.join(30) for t in th]
    assert not errori and len(esiti) == 16 * 20
    for tipo in ("semafori", "traffico"):
        corpi = {c for t, (code, c, _) in esiti if t == tipo and code == 200}
        assert len(corpi) == 1


# -- archivi vuoti, rete senza geo --------------------------------------------------------------------------

def test_archivio_viaggi_presente_ma_vuoto(tmp_path, mondo):
    from drivenow.trip_store import ArchivioViaggi
    vuoto = ArchivioViaggi.apri(tmp_path / "vuoto", mondo.sem.tz, now=lambda: ADESSO)
    try:
        d = DatiRicavati(mondo.net, mondo.sem, vuoto, now=lambda: ADESSO)
        code, j, h, _ = risposta(mondo, "traffico", dati=d)
        assert code == 200 and j["tratti"] == [] and h["Cache-Control"] == "public, max-age=60"
    finally:
        vuoto.chiudi()


def test_archivio_semafori_vuoto(tmp_path, mondo):
    vuoto = SignalStore.apri(tmp_path / "sv", now=lambda: ADESSO, environ={"DRIVENOW_TZ": "Europe/Berlin"})
    try:
        d = DatiRicavati(mondo.net, vuoto, mondo.arch, now=lambda: ADESSO)
        code, j, _, _ = risposta(mondo, "semafori", dati=d)
        assert code == 200 and j["semafori"] == []
    finally:
        vuoto.chiudi()


def test_rete_senza_geo_traffico_503_semafori_200(mondo):
    rete_demo = demo_city()
    assert not getattr(rete_demo, "geo", None)
    d = DatiRicavati(rete_demo, mondo.sem, mondo.arch, now=lambda: ADESSO)
    assert risposta(mondo, "traffico", dati=d)[0] == 503
    assert risposta(mondo, "semafori", dati=d)[0] == 200


def test_errori_senza_dati_riservati(mondo):
    """Nessun messaggio d'errore contiene percorsi, id, coordinate grezze o l'indirizzo del client."""
    d = DatiRicavati(mondo.net, None, None)
    for q in ("", "bbox=x", f"bbox={BBOX}&bbox={BBOX}", "bbox=9.99,53.50,10.05,53.56"):
        for tipo in ("semafori", "traffico"):
            code, corpo, h = d.rispondi(tipo, q, "203.0.113.77")
            testo = corpo.decode()
            for vietato in ("203.0.113.77", V1, "/home", "Traceback", ".db", "53.5512345"):
                assert vietato not in testo
            assert set(json.loads(testo)) == {"errore"}


# -- finestre e verde che attraversa la fine del ciclo ------------------------------------------------------

def _store_con_verde(tmp_path, inizio_verde, fine_verde, ciclo=60, cicli=15, fonte="auto"):
    s = SignalStore.apri(tmp_path, now=lambda: ADESSO, environ={"DRIVENOW_TZ": "Europe/Berlin"})
    s.registra_semaforo(SEM, 53.55, 10.01, "prova")
    for n in range(cicli):
        for sec in range(ciclo):
            verde = (sec >= inizio_verde or sec < fine_verde) if inizio_verde > fine_verde else inizio_verde <= sec < fine_verde
            s.aggiungi(SEM, ACC, "", MARTEDI + ciclo * n + sec, ciclo, fonte, verdi=int(verde), rossi=int(not verde))
    return s


def test_verde_a_cavallo_della_fine_del_ciclo(tmp_path):
    s = _store_con_verde(tmp_path, 45, 15)
    try:
        ((acc,),) = [x["accessi"] for x in s.profili(9.99, 53.54, 10.02, 53.56, ADESSO)]
        classi = acc["classi"]
        # tutte le finestre dentro [0, ciclo) e senza sovrapposizioni
        assert classi and all(0 <= a < b <= 60 for a, b, _ in classi)
        assert classi == sorted(classi) and all(x[1] <= y[0] for x, y in zip(classi, classi[1:]))
        coperti = {k for a, b, _ in classi for k in range(int(a), int(b))}
        assert coperti == set(range(45, 60)) | set(range(0, 15))
    finally:
        s.chiudi()


def test_profili_coerenti_con_finestre(tmp_path):
    """Per ogni secondo del ciclo, `profili` e `finestre` dicono la stessa cosa (stessa estrazione di _probabilita/_classi)."""
    s = _store_con_verde(tmp_path, 10, 40)
    try:
        ((acc,),) = [x["accessi"] for x in s.profili(9.99, 53.54, 10.02, 53.56, ADESSO)]
        verde_profilo = {k for a, b, _ in acc["classi"] for k in range(int(a), int(b))}
        verde_finestre = set()
        s.classifica(ADESSO)
        sem = s._per_accesso.get(ACC)
        assert sem == SEM
        for sec in range(60):
            t = ADESSO - (ADESSO - MARTEDI) % 60 + sec
            r = s.finestre(ACC, "", t, 0.0)
            assert r is not None
            fin = r[0]
            if any(a <= 0.0 < b for a, b in fin):
                verde_finestre.add(int((t - MARTEDI) % 60))
        assert verde_profilo == verde_finestre == set(range(10, 40))
    finally:
        s.chiudi()


def test_semaforo_con_classi_none_non_ha_ciclo_ne_verde(tmp_path, rete):
    s = _store_con_verde(tmp_path, 0, 30, cicli=3, fonte="amburgo")          # meno di cicli_min cicli
    try:
        d = DatiRicavati(rete, s, None, now=lambda: ADESSO)
        code, corpo, _ = d.rispondi("semafori", f"bbox={BBOX}", "198.51.100.1")
        (acc,) = json.loads(corpo)["semafori"][0]["accessi"]
        assert code == 200 and acc["ciclo_s"] is None and acc["verde"] is None and acc["affidabilita"] == "nessuna"
        assert "certo" not in corpo.decode() and "probabile" not in corpo.decode()
    finally:
        s.chiudi()


def test_accesso_con_verso_null_e_con_verso(tmp_path, rete):
    s = SignalStore.apri(tmp_path, now=lambda: ADESSO, environ={"DRIVENOW_TZ": "Europe/Berlin"})
    try:
        s.registra_semaforo(SEM, 53.55, 10.01, "prova")
        for verso in ("", "uscita-9"):
            for n in range(15):
                for sec in range(60):
                    s.aggiungi(SEM, ACC, verso, MARTEDI + 60 * n + sec, 60, "auto", verdi=int(sec < 30), rossi=int(sec >= 30))
        d = DatiRicavati(rete, s, None, now=lambda: ADESSO)
        code, corpo, _ = d.rispondi("semafori", f"bbox={BBOX}", "198.51.100.1")
        assert code == 200
        assert [a["verso"] for a in json.loads(corpo)["semafori"][0]["accessi"]] == [None, "uscita-9"]
    finally:
        s.chiudi()


# -- tratti -------------------------------------------------------------------------------------------------

def test_tratto_a_bordo_riquadro_e_riquadro_che_lo_sfiora(mondo):
    _, j, _, _ = risposta(mondo, "traffico")
    forma = j["tratti"][0]["forma"]
    lons = [p[0] for p in forma]
    lats = [p[1] for p in forma]
    # un riquadro che tocca solo l'angolo del rettangolo del tratto lo include (intersezione chiusa)
    q = f"bbox={max(lons):.3f},{max(lats):.3f},{max(lons) + 0.002:.3f},{max(lats) + 0.002:.3f}"
    _, j2, _, _ = risposta(mondo, "traffico", q)
    assert [t["id"] for t in j2["tratti"]] in ([mondo.a.id], [])       # il quadrato di griglia puo' cadere dentro o fuori
    # un riquadro lontano non lo include mai
    assert risposta(mondo, "traffico", "bbox=11.0,50.0,11.01,50.01")[1]["tratti"] == []


def test_soglia_5_passaggi(mondo):
    mondo.arch.chiudi_lotto(1, 1, [(mondo.b.id, "6-9", "feriale", 50.0, 5.0, 0)] * 3)      # B: 1+3 = 4 passaggi
    _, j, _, _ = risposta(mondo, "traffico")
    assert mondo.b.id not in [t["id"] for t in j["tratti"]]
    mondo.arch.chiudi_lotto(1, 1, [(mondo.b.id, "6-9", "feriale", 50.0, 5.0, 0)])          # 5 passaggi
    mondo.orologio[0] += 61
    mondo.ora[0] += 86400 + 60          # l'istantanea del traffico si rinnova una volta al giorno
    _, j, _, _ = risposta(mondo, "traffico")
    assert mondo.b.id in [t["id"] for t in j["tratti"]]


def test_nessun_campo_riservato_con_dati_misti(mondo):
    for tipo in ("semafori", "traffico"):
        _, j, _, corpo = risposta(mondo, tipo)
        assert set(chiavi(j)) <= CHIAVI_AMMESSE
        assert "ultima_osservazione" not in corpo.decode()


# -- giro 2: una sola lettura del tempo, tetto con sfratto, profili senza righe, intestazioni ---------------

def test_una_sola_lettura_del_tempo_per_risposta_al_cambio_di_fascia(mondo):
    """`now()` si legge una volta: fascia e `calcolato` dell'intestazione sono quelli con cui si calcolano i profili."""
    prima, dopo = MARTEDI + 2 * 3600 - 0.5, MARTEDI + 2 * 3600 + 0.5          # 8:59:59.5 e 9:00:00.5: 6-9 poi 9-16
    chiamate = []

    def now():
        chiamate.append(1)
        return prima if len(chiamate) == 1 else dopo

    d = DatiRicavati(mondo.net, mondo.sem, mondo.arch, now=now, limite=LimiteMinuto(100, now=lambda: ADESSO))
    for tipo in ("semafori", "traffico"):
        chiamate.clear()
        j = json.loads(d.rispondi(tipo, f"bbox={BBOX}", "198.51.100.1")[1])
        assert len(chiamate) == 1
        assert j["fascia"] == "6-9" and j["calcolato"] == int(prima)
        if tipo == "semafori":
            assert [a["accesso"] for a in j["semafori"][0]["accessi"]] == [ACC]        # profilo della stessa fascia
        else:
            assert [t["id"] for t in j["tratti"]] == [mondo.a.id]


def _riempi(lim, n, t, ora0=1000.0):
    for i in range(n):
        t[0] = ora0 + i * 0.001
        assert lim.consenti(f"chiave-{i}") is None


def test_limite_con_10000_chiavi_rifiuta_per_default_e_sfratta_a_richiesta():
    t = [1000.0]
    lim = LimiteMinuto(30, now=lambda: t[0])
    _riempi(lim, 10000, t)
    assert lim.consenti("nuova") == 60                           # comportamento di /api/viaggi: tabella piena, rifiuta
    sfratta = LimiteMinuto(30, now=lambda: t[0], quando_pieno="sfratta")
    t[0] = 1000.0
    for _ in range(30):
        assert sfratta.consenti("chiave-0") is None             # la piu' vecchia, e al tetto
    assert sfratta.consenti("chiave-0") >= 1
    _riempi_dopo = 1000.5
    for i in range(1, 10000):
        t[0] = _riempi_dopo + i * 0.001
        assert sfratta.consenti(f"chiave-{i}") is None
    assert len(sfratta._voci) == 10000
    t[0] = _riempi_dopo + 20
    assert sfratta.consenti("nuova") is None                     # una chiave nuova passa
    assert len(sfratta._voci) == 10000                           # la tabella non cresce
    assert sfratta.consenti("chiave-0") is None                  # quella piu' vecchia e' stata tolta: riparte da zero
    with pytest.raises(ValueError):
        LimiteMinuto(30, quando_pieno="altro")


def test_limite_sfratto_toglie_prima_le_scadute_e_costa_poco():
    import time
    t = [1000.0]
    lim = LimiteMinuto(30, now=lambda: t[0], chiavi_max=10000, quando_pieno="sfratta")
    _riempi(lim, 10000, t)
    t[0] += 100                                                  # tutte scadute
    inizio = time.perf_counter()
    for i in range(2000):
        assert lim.consenti(f"altra-{i}") is None
    assert len(lim._voci) <= 2000
    assert time.perf_counter() - inizio < 5.0                    # non lineare in 10.000 per richiesta


def test_dati_usa_lo_sfratto(mondo):
    assert mondo.dati.limite.quando_pieno == "sfratta"


def test_profili_senza_righe_il_giorno_e_quello_dell_ultima_osservazione(tmp_path):
    s = _store_con_verde(tmp_path, 0, 30, cicli=3, fonte="amburgo")
    try:
        for k in [k for k in s._righe]:
            del s._righe[k]
        ((acc,),) = [x["accessi"] for x in s.profili(9.99, 53.54, 10.02, 53.56, ADESSO)]
        assert acc["giorno"] == s.classifica(MARTEDI + 3 * 60 - 1)[2]          # mai «oggi» se non c'e' un dato di oggi
        assert acc["giorno"] == GIORNO_MARTEDI
    finally:
        s.chiudi()


def test_riquadro_troppo_grande_non_si_arrotonda_a_5_0():
    with pytest.raises(BboxNonValido) as e:
        leggi_bbox("bbox=9,53.5,9.05,53.545")                    # 5,009 km a nord-sud
    assert "5,01" in e.value.args[0] and " 5,0 " not in e.value.args[0]


def test_503_senza_dati_ha_le_stesse_intestazioni_delle_altre_risposte(mondo):
    from drivenow.api_dati import MSG_NO_ARCHIVIO
    from test_api_dati import ORIGINE, prendi
    import threading as th
    from http.server import ThreadingHTTPServer
    from drivenow.server import Runner, make_handler
    from drivenow.simulation import SimConfig, Simulation
    runner = Runner(Simulation(demo_city(), SimConfig(seed=2)), speed=1)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runner, allowed_origins=(ORIGINE,)))
    srv.daemon_threads = True
    th.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        codice, corpo, h = prendi(f"http://127.0.0.1:{srv.server_address[1]}", f"/api/dati/semafori?bbox={BBOX}", Origin=ORIGINE)
        assert codice == 503 and json.loads(corpo) == {"errore": MSG_NO_ARCHIVIO}
        assert h.get_all("Access-Control-Allow-Origin") == ["*"] and h["Content-Type"] == "application/json; charset=utf-8"
        assert h["Cache-Control"] == "no-store" and h.get_all("Vary") is None
    finally:
        srv.shutdown()


def test_una_sola_acao_e_nessun_vary_su_tutte_le_risposte_di_dati(mondo):
    from test_api_dati import ORIGINE, prendi
    import threading as th
    from http.server import ThreadingHTTPServer
    from drivenow.server import Runner, make_handler
    from drivenow.simulation import SimConfig, Simulation
    runner = Runner(Simulation(demo_city(), SimConfig(seed=2)), speed=1)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runner, allowed_origins=(ORIGINE,), dati=mondo.dati))
    srv.daemon_threads = True
    th.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        for _ in range(30):
            prendi(base, f"/api/dati/semafori?bbox={BBOX}")
        for q, atteso in ((f"bbox={BBOX}", 429), ("bbox=1,2,3", 400)):          # anche il 400 va provato con un altro indirizzo
            codice, _, h = prendi(base, f"/api/dati/semafori?{q}", Origin=ORIGINE)
            assert codice in (429, atteso)
            assert h.get_all("Access-Control-Allow-Origin") == ["*"] and h.get_all("Vary") is None
    finally:
        srv.shutdown()


def test_reti_docker_172_16_12_sono_proxy_fidati():
    assert ip_cliente("172.16.0.1", "1.1.1.1, 198.51.100.9") == "198.51.100.9"
    assert ip_cliente("172.31.255.254", "198.51.100.9") == "198.51.100.9"
    assert ip_cliente("172.32.0.1", "198.51.100.9") == "172.32.0.1"                # fuori da 172.16/12: pubblico
    assert ip_cliente("172.15.255.255", "198.51.100.9") == "172.15.255.255"


# -- giro 2 ---------------------------------------------------------------------------------------------------

def test_accessi_misti_amburgo_e_auto_senza_profilo_escono_solo_quelli_amburgo(tmp_path, rete):
    """Un semaforo con un accesso amburgo (senza profilo) e uno auto (senza profilo) e uno auto con profilo."""
    s = SignalStore.apri(tmp_path, now=lambda: ADESSO, environ={"DRIVENOW_TZ": "Europe/Berlin"})
    try:
        s.registra_semaforo(SEM, 53.55, 10.01, "prova")
        for sec in range(60):
            s.aggiungi(SEM, "solo-amburgo", "", MARTEDI + sec, 60, "amburgo", verdi=int(sec < 30), rossi=int(sec >= 30))
            s.aggiungi(SEM, "poco-auto", "", MARTEDI + sec, 60, "auto", verdi=int(sec < 30), rossi=int(sec >= 30))
        for n in range(15):
            for sec in range(60):
                s.aggiungi(SEM, "buono-auto", "", MARTEDI + 60 * n + sec, 60, "auto", verdi=int(sec < 30), rossi=int(sec >= 30))
        corpo = DatiRicavati(rete, s, None, now=lambda: ADESSO).rispondi("semafori", f"bbox={BBOX}", "198.51.100.1")[1]
        (sem,) = json.loads(corpo)["semafori"]
        per_nome = {a["accesso"]: a for a in sem["accessi"]}
        assert "poco-auto" not in per_nome and b"poco-auto" not in corpo
        assert per_nome["buono-auto"]["verde"] == [[0, 30, "certo"]] and per_nome["buono-auto"]["fonte"] == "auto"
        if "solo-amburgo" in per_nome:        # con meno di cicli_min cicli: senza ciclo ne' verde
            assert per_nome["solo-amburgo"]["verde"] is None and per_nome["solo-amburgo"]["cicli_classe"] is None
    finally:
        s.chiudi()


def test_nessun_intero_esatto_oltre_ai_campi_ammessi(mondo):
    """Gli unici interi di una risposta sono versione, calcolato, ciclo_s e i secondi del verde: mai un conteggio."""
    def interi(x, percorso=""):
        if isinstance(x, bool):
            return
        if isinstance(x, int):
            yield percorso
        elif isinstance(x, dict):
            for k, v in x.items():
                yield from interi(v, f"{percorso}/{k}")
        elif isinstance(x, list):
            for v in x:
                yield from interi(v, f"{percorso}[]")
    ammessi = {"/versione", "/calcolato", "/semafori[]/accessi[]/ciclo_s", "/semafori[]/accessi[]/verde[][]"}
    for tipo in ("semafori", "traffico"):
        for p in interi(risposta(mondo, tipo)[1]):
            assert p in ammessi, p


def test_istantanea_al_cambio_di_giorno_la_differenza_non_e_di_un_giorno_intero(mondo):
    """Lettura alle 23:59:30 e seguente alle 00:00:05: il giorno locale e' cambiato ma sono passati 35 s (meno di 20 h), quindi
    l'istantanea non si rinnova e il passaggio in piu' non e' isolabile dalla differenza."""
    riga = (mondo.a.id, "notte", "feriale", 100.0, 50.0, GIORNO_MARTEDI)
    mondo.arch.chiudi_lotto(1, 1, [riga] * 5)
    mondo.ora[0] = MARTEDI + 17 * 3600 - 30                    # 23:59:30 di martedi'
    prima = json.loads(mondo.dati.rispondi("traffico", f"bbox={BBOX}", "198.51.100.1")[1])["tratti"]
    mondo.arch.chiudi_lotto(1, 1, [(mondo.a.id, "notte", "feriale", 100.0, 5.0, GIORNO_MARTEDI)])     # un passaggio lentissimo, 23:59:40
    mondo.ora[0] += 35
    mondo.orologio[0] += 61
    dopo = json.loads(mondo.dati.rispondi("traffico", f"bbox={BBOX}", "198.51.100.1")[1])["tratti"]
    assert prima[0]["velocita_media_kmh"] == dopo[0]["velocita_media_kmh"]


def test_limite_sfratta_concorrenza_e_ordine():
    t = [1000.0]
    lim = LimiteMinuto(30, now=lambda: t[0], chiavi_max=50, quando_pieno="sfratta")
    errori = []

    def lavora(k):
        try:
            for i in range(500):
                lim.consenti(f"{k}-{i % 80}")
        except Exception as e:           # pragma: no cover
            errori.append(e)
    ths = [threading.Thread(target=lavora, args=(k,)) for k in range(8)]
    [x.start() for x in ths]
    [x.join() for x in ths]
    assert not errori and len(lim._voci) <= 50
    # l'ordine e' per ultimo uso: una chiave rifiutata (al tetto) non sposta le altre e la scadenza parte dalla testa
    lim2 = LimiteMinuto(2, now=lambda: t[0], chiavi_max=3, quando_pieno="sfratta")
    t[0] = 0.0; assert lim2.consenti("a") is None
    t[0] = 10.0; assert lim2.consenti("b") is None
    t[0] = 20.0; assert lim2.consenti("a") is None and lim2.consenti("a") >= 1      # al tetto
    t[0] = 75.0; assert lim2.consenti("c") is None                                   # "b" (ultimo uso 10 s) e' scaduta, "a" (20 s) no
    assert len(lim2._voci) == 2 and list(len(d) for d in lim2._voci.values()) == [2, 1]
    assert lim2.consenti("a") is None                                                # la voce a 0 s e' uscita dalla finestra: passa
    t[0] = 200.0; assert lim2.consenti("z") is None and len(lim2._voci) == 1         # tutte scadute


# -- giro 3: istantanea dei semafori `auto`, ordine di LimiteMinuto -----------------------------------------

def _accessi(mondo, ip):
    j = json.loads(mondo.dati.rispondi("semafori", f"bbox={BBOX}", ip)[1])
    return {a["accesso"]: a for a in j["semafori"][0]["accessi"]}


def _passaggi_inversi(store, accesso, fonte, inizio, cicli):
    """`cicli` cicli di 60 s con il verde dove prima era rosso (30-59): cambia il profilo."""
    for n in range(cicli):
        for sec in range(60):
            store.aggiungi(SEM, accesso, "", inizio + 60 * n + sec, 60, fonte, verdi=int(sec >= 30), rossi=int(sec < 30))


def test_accesso_auto_non_cambia_in_giornata_e_amburgo_si(mondo):
    for sec in range(60):
        for n in range(15):
            mondo.sem.aggiungi(SEM, "feed", "", MARTEDI + 60 * n + sec, 60, "amburgo", verdi=int(sec < 30), rossi=int(sec >= 30))
    prima = _accessi(mondo, "198.51.100.1")
    assert prima[ACC]["fonte"] == "auto" and prima["feed"]["fonte"] == "amburgo"
    for acc, fonte in ((ACC, "auto"), ("feed", "amburgo")):
        _passaggi_inversi(mondo.sem, acc, fonte, MARTEDI + 1200, 40)
    mondo.ora[0] += 120
    mondo.orologio[0] += 61
    dopo = _accessi(mondo, "198.51.100.2")
    for k in ("verde", "cicli_classe", "aggiornato"):
        assert dopo[ACC][k] == prima[ACC][k]                                  # la copia del giorno
    assert dopo["feed"]["verde"] != prima["feed"]["verde"] or dopo["feed"]["cicli_classe"] != prima["feed"]["cicli_classe"]
    # dopo il rinnovo (giorno cambiato e piu' di 20 h) l'accesso auto riflette i dati nuovi
    for acc, fonte in ((ACC, "auto"), ("feed", "amburgo")):
        _passaggi_inversi(mondo.sem, acc, fonte, MARTEDI + 86400 + 1200, 40)
    mondo.ora[0] += 86400
    mondo.orologio[0] += 61
    nuovo = _accessi(mondo, "198.51.100.3")
    assert (nuovo[ACC]["verde"], nuovo[ACC]["cicli_classe"], nuovo[ACC]["aggiornato"]) != \
           (prima[ACC]["verde"], prima[ACC]["cicli_classe"], prima[ACC]["aggiornato"])


def test_limite_ordine_per_ultimo_uso_e_sfratto_della_meno_recente():
    t = [0.0]
    lim = LimiteMinuto(5, now=lambda: t[0], chiavi_max=3, quando_pieno="sfratta")
    chiave = lambda s: hmac.new(lim._chiave, s.encode(), hashlib.sha256).hexdigest()
    for i, nome in enumerate(("a", "b", "c")):
        t[0] = float(i); assert lim.consenti(nome) is None
    t[0] = 3.0; assert lim.consenti("a") is None              # la prima creata e' la piu' recente
    assert list(lim._voci)[-1] == chiave("a") and list(lim._voci)[0] == chiave("b")
    t[0] = 4.0; assert lim.consenti("d") is None              # al tetto: esce "b", non "a"
    assert {chiave(x) for x in ("a", "c", "d")} == set(lim._voci)
    t[0] = 63.5          # a: 3 s, c: 2 s, d: 4 s -> scadute a e c (ultimo uso < 60.5 s fa), d no
    assert lim.consenti("e") is None
    assert set(lim._voci) == {chiave("d"), chiave("e")}
