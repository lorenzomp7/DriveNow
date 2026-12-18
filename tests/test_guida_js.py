"""web/guida.js (voce 75): la logica della pagina del guidatore, senza browser (Node).

Cio' che serve il DOM, la geolocalizzazione e il Wake Lock si prova nel browser vero: tests/browser/check_ui.py
(`check_guida_*`, GitHub Actions o Chrome in locale). Senza Node questi test si saltano.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "web"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node non installato")


def _node(script):
    code = f"require({json.dumps(str(WEB / 'guida.js'))}); const G = globalThis.DriveNowGuida; {script}"
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_movimento_usa_velocita_e_rotta_del_gps_se_ci_sono():
    r = _node("""
      const a = {lat: 53.5, lon: 9.99, t: 1000}, b = {lat: 53.5001, lon: 9.99, t: 2000};
      console.log(JSON.stringify([G.movimento(a, b, 12.5, 84), G.movimento(null, b, 12.5, 84),
                                  G.movimento(null, b, null, null)]));""")
    assert r[0] == {"v": 12.5, "dir": 84} and r[1] == {"v": 12.5, "dir": 84}
    assert r[2] == {"v": None, "dir": None}                   # la prima posizione, senza velocita' del GPS


def test_movimento_senza_gps_si_calcola_dalle_due_ultime_posizioni():
    r = _node("""
      const a = {lat: 53.5, lon: 9.99, t: 1000};
      const nord = {lat: 53.5 + 20 / 111195, lon: 9.99, t: 3000};        // 20 m a nord in 2 s
      const est = {lat: 53.5, lon: 9.99 + 30 / (111195 * Math.cos(53.5 * Math.PI / 180)), t: 2000};  // 30 m a est in 1 s
      const fermo = {lat: 53.5 + 2 / 111195, lon: 9.99, t: 2000};        // 2 m: rumore
      console.log(JSON.stringify([G.movimento(a, nord, null, null), G.movimento(a, est, NaN, NaN),
                                  G.movimento(a, fermo, null, null)]));""")
    assert r[0]["dir"] == pytest.approx(0, abs=0.5) and r[0]["v"] == pytest.approx(10, abs=0.1)
    assert r[1]["dir"] == pytest.approx(90, abs=0.5) and r[1]["v"] == pytest.approx(30, abs=0.1)
    assert r[2] == {"v": 0, "dir": None}                      # fermo: velocita' 0, nessuna direzione


def test_movimento_non_manda_valori_fuori_dai_limiti_del_server():
    r = _node("""
      const a = {lat: 53.5, lon: 9.99, t: 1000}, b = {lat: 53.6, lon: 9.99, t: 1100};   // salto assurdo
      console.log(JSON.stringify([G.movimento(a, b, null, null), G.movimento(a, b, -1, 360), G.movimento(a, b, 99, 12)]));""")
    for m in r:
        assert m["v"] is None or 0 <= m["v"] < 70
        assert m["dir"] is None or 0 <= m["dir"] < 360


def test_pannello_nessun_consiglio_quando_non_c_e_una_risposta_buona():
    r = _node("""
      const cert = {abbinamento: "certo", affidabilita: "certa", consiglio: {kind: "go", target: 40.2},
                    fascia: {low: 35, high: 45}, semaforo: {nodo: "N", distanza: 120.4}, secondi: 10.2, stato: {}};
      const incerto = {abbinamento: "incerto", consiglio: {kind: "nessuno", target: null}, semaforo: null, stato: null};
      console.log(JSON.stringify([G.pannello(null, 0), G.pannello(incerto, 100), G.pannello(cert, 2001),
                                  G.pannello(cert, 2000)]));""")
    nessuno = {"tipo": "nessuno", "messaggio": "Nessun consiglio", "velocita": "—", "fascia": "—", "semaforo": "—",
               "distanza": "—", "secondi": "—"}
    assert r[0] == r[1] == r[2] == nessuno
    assert r[3]["tipo"] == "consiglio"                          # a 2000 ms esatti e' ancora valida


def test_pannello_con_consiglio_semaforo_sconosciuto_e_nessun_semaforo():
    r = _node("""
      const base = {abbinamento: "certo", stato: {}, fascia: {low: null, high: null}};
      const buono = Object.assign({}, base, {affidabilita: "certa", consiglio: {kind: "go", target: 40.2},
                    fascia: {low: 35.4, high: 44.6}, semaforo: {nodo: "N", distanza: 120.4}, secondi: 10.2});
      const senzaTempi = Object.assign({}, base, {affidabilita: "nessuna", consiglio: {kind: "unknown", target: null},
                    semaforo: {nodo: "N", distanza: 143.0}, secondi: null});
      const buonoSenzaSecondi = Object.assign({}, buono, {secondi: null});
      const libero = Object.assign({}, base, {affidabilita: "certa", consiglio: {kind: "go", target: null}, semaforo: null, secondi: null});
      console.log(JSON.stringify([buono, senzaTempi, buonoSenzaSecondi, libero].map((x) => G.pannello(x, 500))));""")
    buono, senza_tempi, senza_secondi, libero = r
    assert buono == {"tipo": "consiglio", "messaggio": "Velocità consigliata", "velocita": "40", "fascia": "35–45",
                     "semaforo": "Semaforo avanti", "distanza": "120 m", "secondi": "10 s"}
    # senza i tempi dei semafori: niente velocita' ne' fascia, il semaforo e' «non conosciuto» (mai un verde)
    assert senza_tempi["tipo"] == "sconosciuto" and senza_tempi["messaggio"] == "Semaforo non conosciuto"
    assert senza_tempi["velocita"] == "—" and senza_tempi["fascia"] == "—"
    assert senza_tempi["distanza"] == "143 m" and senza_tempi["secondi"] == "semaforo non conosciuto"
    assert senza_secondi["secondi"] == "semaforo non conosciuto" and senza_secondi["velocita"] == "40"
    assert libero["tipo"] == "libero" and libero["messaggio"] == "Nessun semaforo davanti" and libero["velocita"] == "—"


def test_passaggio_dal_cambio_di_semaforo():
    r = _node("""
      const R = (nodo, d, ok = true) => ({abbinamento: ok ? "certo" : "incerto", semaforo: nodo ? {nodo, distanza: d, accesso: "via-" + nodo} : null});
      console.log(JSON.stringify([
        G.passaggio(R("A", 20), R("B", 150)),      // passato A (a 20 m), ora si vede B
        G.passaggio(R("A", 20), R(null)),          // passato A, davanti non c'e' piu' nulla
        G.passaggio(R("A", 31), R("B", 150)),      // era a piu' di 30 m: non e' un passaggio
        G.passaggio(R("A", 20), R("A", 5)),        // stesso semaforo
        G.passaggio(R("A", 20), R("B", 9, false)), // risposta nuova incerta
        G.passaggio(R("A", 20, false), R("B", 9)), // risposta precedente incerta
        G.passaggio(null, R("B", 9)),
        G.passaggio(R(null), R("B", 9))]));""")
    A = {"nodo": "A", "accesso": "via-A"}          # il nodo e la strada che ci arriva (serve all'archivio dei tempi)
    assert r == [A, A, None, None, None, None, None, None]


def test_decisione_di_invio_ogni_uno_o_due_secondi():
    r = _node("""
      const d = (o) => G.decidiInvio(Object.assign({ora: 10000, ultimoInvio: 8500, posizioneNuova: true, etaPosizione: 100,
                                                    inVolo: false}, o));
      console.log(JSON.stringify([
        d({}),                                         // 1,5 s dall'ultimo invio, posizione nuova: invia
        d({ultimoInvio: 9200}),                        // 0,8 s: troppo presto
        d({ultimoInvio: 9000}),                        // 1 s esatto: invia
        d({inVolo: true}),                             // mai due richieste in volo
        d({posizioneNuova: false, ultimoInvio: 9500}), // niente di nuovo e solo 0,5 s: aspetta
        d({posizioneNuova: false, ultimoInvio: 8000}), // 2 s senza posizioni nuove, l'ultima ha 100 ms: la ripete
        d({posizioneNuova: false, ultimoInvio: 8000, etaPosizione: 2000}),   // l'ultima e' vecchia: non invia
        d({posizioneNuova: false, ultimoInvio: 8000, etaPosizione: null}),   // nessuna posizione
        d({posizioneNuova: true, etaPosizione: null})]));""")
    assert r == ["invia", "attendi", "invia", "attendi", "attendi", "invia", "attendi", "attendi", "attendi"]


def test_pannello_mappa_in_preparazione():
    r = _node("""
      const prep = {mappa: "in preparazione", abbinamento: "incerto", consiglio: {kind: "nessuno", target: null}, semaforo: null,
                    stato: null};
      console.log(JSON.stringify([G.pannello(prep, 100), G.pannello(prep, 2000), G.pannello(prep, 2001),
                                  G.pannello({abbinamento: "incerto", semaforo: null}, 100)]));""")
    assert r[0] == {"tipo": "preparazione", "messaggio": "Mappa in preparazione", "velocita": "—", "fascia": "—",
                    "semaforo": "—", "distanza": "—", "secondi": "—"}
    assert r[1] == r[0]
    assert r[2]["messaggio"] == r[3]["messaggio"] == "Nessun consiglio"          # vecchia, o senza il campo: come prima
