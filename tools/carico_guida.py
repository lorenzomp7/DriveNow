#!/usr/bin/env python3
"""Prova di carico di POST /api/guida (voce 83): quanti guidatori contemporanei regge il server.

    python tools/carico_guida.py [--url URL] [--guidatori 25,50,100,200] [--durata 30] [--seme 1]
                                 [--una-cpu] [--scenario willy-brandt]

Ogni guidatore simulato e' un thread: ha uno pseudonimo dal seme, percorre un percorso di
``data/hamburg/<scenario>/routes.rou.xml`` scelto col seme, e manda la forma B del corpo (lat, lon, v, dir, prec, stato)
circa una volta al secondo (1,00-1,15 s, dal seme), con un rumore GPS di 5-15 m (dal seme) e l'eco dello ``stato``,
come la pagina Guida. Gli istanti di invio sono decisi dal seme, quindi il numero di richieste e' lo stesso a ogni giro.

Senza ``--url`` il server parte nello stesso processo (``make_handler`` su 127.0.0.1, porta libera, senza SUMO) con
``Guida(guida_max = guidatori piu' alti + 10)``: il tetto di 429 non falsa la misura. ``--una-cpu`` fissa il processo a un
solo core, come ``cpus: 1`` del container sulla VM. Il generatore di carico sta nello stesso processo: la misura e'
prudente, i tempi includono il suo lavoro.

Una riga per livello, chiave=valore:
    data=... commit=... seme=... scenario=... cpu=... guidatori=... durata_s=... richieste=... ok=... r429=... r4xx=...
    r5xx=... timeout=... p50_ms=... p95_ms=... max_ms=...
e in fondo ``guida_max_suggerito=N``: il livello piu' alto con p95 < 100 ms e nessun 5xx, timeout ne' 429 (0 se nessuno).
Codice d'uscita 0 se il giro finisce, anche con errori misurati (sono dati); diverso da 0 solo per un errore dello strumento.

Solo libreria standard (piu' ``drivenow``). Nessuna chiave, nessun costo.
"""
from __future__ import annotations

import argparse
import datetime
import http.client
import json
import math
import os
import random
import subprocess
import sys
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from http.server import ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from drivenow.guida import Guida                          # noqa: E402
from drivenow.matching import Proiezione                  # noqa: E402
from drivenow.network import load_sumo_net                # noqa: E402
from drivenow.server import Runner, make_handler          # noqa: E402
from drivenow.simulation import SimConfig, Simulation    # noqa: E402

TIMEOUT_S = 2.0       # oltre, la richiesta conta come timeout
P95_MAX_MS = 100.0    # il livello e' «sano» sotto questo p95 (e senza 5xx ne' timeout)
INTERVALLO = (1.00, 1.15)   # s fra due invii di un guidatore: sopra lo 0,8 s del server, quindi mai 429 di frequenza


def commit_corto() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT, timeout=10)
        c = out.stdout.strip()
        return c if out.returncode == 0 and c else "sconosciuto"
    except (OSError, subprocess.SubprocessError):
        return "sconosciuto"


def percorsi(scenario: str, net, quanti: int = 400):
    """I primi percorsi di routes.rou.xml le cui strade stanno tutte nella rete."""
    out = []
    for veh in ET.parse(os.path.join(ROOT, "data", "hamburg", scenario, "routes.rou.xml")).getroot().iter("vehicle"):
        r = veh.find("route")
        edges = r.attrib["edges"].split() if r is not None else []
        if edges and all(e in net.edges for e in edges):
            out.append(edges)
        if len(out) >= quanti:
            break
    if not out:
        raise SystemExit("nessun percorso utilizzabile in routes.rou.xml")
    return out


def tracciato(net, proj, percorso, v: float, sigma: float, n: int, rng: random.Random):
    """``n`` posizioni (lat, lon, v, dir) al secondo lungo il percorso (si riparte dall'inizio se finisce), col rumore GPS."""
    punti, resto = [], rng.uniform(0, 5)
    while len(punti) < n:
        for eid in percorso:
            L = net.edges[eid].length
            pos = resto
            while pos < L and len(punti) < n:
                x, y, h = net.point_at(eid, pos)
                lon, lat = proj.lonlat(x + rng.gauss(0, sigma), y + rng.gauss(0, sigma))
                rotta = (math.degrees(-h + math.pi / 2) + rng.uniform(-10, 10)) % 360
                punti.append((lat, lon, max(0.0, v + rng.gauss(0, 0.5)), rotta))
                pos += v
            resto = pos - L if pos >= L else 0.0
            if len(punti) >= n:
                break
    return punti


def guidatore(i, base, tutti, net, proj, durata, seme, inizio, risultati, sigla_lock):
    """Un guidatore simulato: invia agli istanti decisi dal seme e registra (stato HTTP o None, millisecondi)."""
    rng = random.Random(f"{seme}:{i}")
    p = "".join(rng.choice("0123456789abcdef") for _ in range(32))
    v, sigma = rng.uniform(7.0, 13.0), rng.uniform(5.0, 15.0)
    istanti, t = [], rng.uniform(0.0, 1.0)
    while t < durata:
        istanti.append(t)
        t += rng.uniform(*INTERVALLO)
    punti = tracciato(net, proj, rng.choice(tutti), v, sigma, len(istanti), rng)
    host, porta = base
    stato, mio = None, []
    for t, (lat, lon, vv, rotta) in zip(istanti, punti):
        attesa = inizio + t - time.monotonic()
        if attesa > 0:
            time.sleep(attesa)
        corpo = {"p": p, "lat": lat, "lon": lon, "v": vv, "dir": rotta, "prec": round(max(sigma, 5.0), 1)}
        if stato is not None:
            corpo["stato"] = stato
        dati = json.dumps(corpo).encode()
        t0 = time.perf_counter()
        codice, risposta = None, None
        try:
            c = http.client.HTTPConnection(host, porta, timeout=TIMEOUT_S)
            try:
                c.request("POST", "/api/guida", body=dati, headers={"Content-Type": "application/json"})
                r = c.getresponse()
                grezzo = r.read()
                codice = r.status
                if codice == 200:
                    risposta = json.loads(grezzo)
            finally:
                c.close()
        except (OSError, http.client.HTTPException, ValueError):
            codice = None                       # timeout, connessione rifiutata o risposta rotta
        ms = (time.perf_counter() - t0) * 1000
        mio.append((codice, ms))
        stato = prossimo_stato(codice, risposta, stato)
    with sigla_lock:
        risultati.extend(mio)


def prossimo_stato(codice, risposta, stato):
    """Lo stato da rimandare, come la pagina Guida: su 200 con uno stato nuovo quello; su 200 senza (abbinamento
    «incerto») si tiene quello di prima; su ogni altro esito (429, errore, timeout) si azzera."""
    if codice == 200 and risposta is not None:
        return risposta.get("stato") or stato
    return None


def suggerito(righe):
    """Il livello piu' alto sano: p95 sotto il limite e nessun 5xx, timeout ne' 429 (0 se nessuno). Qui un 429 vuol dire
    «core saturo»: il tetto e' alzato sopra i guidatori simulati e ognuno invia ogni 1,00-1,15 s."""
    sani = [r["guidatori"] for r in righe
            if float(r["p95_ms"]) < P95_MAX_MS and r["r5xx"] == 0 and r["timeout"] == 0 and r["r429"] == 0]
    return max(sani) if sani else 0


def percentile(ordinati, q):
    return ordinati[min(int(q * len(ordinati)), len(ordinati) - 1)] if ordinati else 0.0


def livello(n, args, base, net, proj, tutti, commit, cpu):
    risultati, lock = [], threading.Lock()
    inizio = time.monotonic() + 0.3
    fili = [threading.Thread(target=guidatore, args=(i, base, tutti, net, proj, args.durata, args.seme, inizio,
                                                       risultati, lock), daemon=True) for i in range(n)]
    for f in fili:
        f.start()
    for f in fili:
        f.join()
    ok = sum(1 for c, _ in risultati if c == 200)
    r429 = sum(1 for c, _ in risultati if c == 429)
    r5xx = sum(1 for c, _ in risultati if c is not None and c >= 500)
    r4xx = sum(1 for c, _ in risultati if c is not None and 400 <= c < 500 and c != 429)
    timeout = sum(1 for c, _ in risultati if c is None)
    ms = sorted(m for c, m in risultati if c is not None)
    riga = {"data": datetime.date.today().isoformat(), "commit": commit, "seme": args.seme, "scenario": args.scenario,
            "cpu": cpu, "guidatori": n, "durata_s": args.durata, "richieste": len(risultati), "ok": ok, "r429": r429,
            "r4xx": r4xx, "r5xx": r5xx, "timeout": timeout, "p50_ms": f"{percentile(ms, 0.50):.2f}",
            "p95_ms": f"{percentile(ms, 0.95):.2f}", "max_ms": f"{(ms[-1] if ms else 0.0):.2f}"}
    print(" ".join(f"{k}={v}" for k, v in riga.items()), flush=True)
    return riga


def avvia_server(net, guida_max):
    guida = Guida(net, None, guida_max)
    runner = Runner(Simulation(net, SimConfig(seed=1)), speed=1)       # non avviato: la guida non lo usa
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runner, guida=guida))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--url", help="server gia' acceso (es. http://127.0.0.1:8000); senza, parte nello stesso processo")
    ap.add_argument("--guidatori", default="25,50,100,200", help="livelli, separati da virgole")
    ap.add_argument("--durata", type=int, default=30, help="secondi per livello")
    ap.add_argument("--seme", type=int, default=1)
    ap.add_argument("--una-cpu", action="store_true", help="fissa il processo a un solo core (come cpus: 1 della VM)")
    ap.add_argument("--scenario", default="willy-brandt")
    args = ap.parse_args(argv)
    try:
        livelli = sorted({int(x) for x in args.guidatori.split(",") if x.strip()})
    except ValueError:
        ap.error("--guidatori: numeri interi separati da virgole")
    if not livelli or livelli[0] < 1 or args.durata < 1:
        ap.error("--guidatori e --durata devono essere positivi")

    cpu = os.cpu_count() or 1
    if args.una_cpu:
        try:
            os.sched_setaffinity(0, {sorted(os.sched_getaffinity(0))[0]})
            cpu = 1
        except (AttributeError, OSError) as e:
            print(f"avviso: non riesco a fissare un solo core ({e})", file=sys.stderr)
    net = load_sumo_net(os.path.join(ROOT, "data", "hamburg", args.scenario, "corridor.net.xml"))
    if net.geo is None:
        print("errore: la rete non ha coordinate", file=sys.stderr)
        return 2
    proj = Proiezione(net.geo)
    tutti = percorsi(args.scenario, net)
    commit = commit_corto()

    righe = []
    for n in livelli:
        srv = None
        if args.url:
            u = urllib.parse.urlparse(args.url)
            base = (u.hostname, u.port or 80)
        else:
            srv = avvia_server(net, max(livelli) + 10)
            base = ("127.0.0.1", srv.server_address[1])
        try:
            righe.append(livello(n, args, base, net, proj, tutti, commit, cpu))
        finally:
            if srv is not None:
                srv.shutdown()
                srv.server_close()
    print(f"guida_max_suggerito={suggerito(righe)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
