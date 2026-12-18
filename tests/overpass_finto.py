"""Aiuto per i test delle celle (voce 76): una risposta Overpass finta (formato ``out body``), senza rete.

Un incrocio a croce a circa 100 m a nord del punto (lat0, lon0):

- via principale est-ovest, ``primary``, doppio senso, ``maxspeed=50``, nodi A(-200 m) B(-100 m) C(0) D(+200 m);
  C e' un semaforo; B e' un semaforo ``traffic_signals:direction=forward`` (vale solo per chi va verso est);
- via laterale nord-sud, ``residential``, senso unico verso nord, senza ``maxspeed``, nodi S(-200 m) C N(+200 m);
- una via ``oneway=reversible`` (scartata);
- con ``autostrada=True``: una ``motorway`` con ``ref="A 7"`` staccata dall'incrocio.
"""
import math

NODI = {"A": 101, "B": 102, "C": 103, "D": 104, "S": 201, "N": 202}
VIA_PRINCIPALE, VIA_LATERALE, VIA_AUTOSTRADA, VIA_REVERSIBILE = 1000, 2000, 3000, 4000


def risposta_overpass(lat0, lon0, autostrada=False):
    dlat = lambda m: m / 111320.0
    dlon = lambda m: m / (111320.0 * math.cos(math.radians(lat0)))
    c_lat, c_lon = lat0 + dlat(100), lon0
    nodi = [
        (101, c_lat, c_lon + dlon(-200), {}),
        (102, c_lat, c_lon + dlon(-100), {"highway": "traffic_signals", "traffic_signals:direction": "forward"}),
        (103, c_lat, c_lon, {"highway": "traffic_signals"}),
        (104, c_lat, c_lon + dlon(200), {}),
        (201, c_lat + dlat(-200), c_lon, {}),
        (202, c_lat + dlat(200), c_lon, {}),
        (401, c_lat + dlat(50), c_lon + dlon(50), {}),
        (402, c_lat + dlat(80), c_lon + dlon(80), {}),
    ]
    vie = [
        (1000, [101, 102, 103, 104], {"highway": "primary", "maxspeed": "50", "name": "Hauptstrasse"}),
        (2000, [201, 103, 202], {"highway": "residential", "oneway": "yes", "name": "Nebenweg"}),
        (4000, [401, 402], {"highway": "residential", "oneway": "reversible"}),
    ]
    if autostrada:
        nodi += [(301, c_lat + dlat(800), c_lon + dlon(800), {}), (302, c_lat + dlat(900), c_lon + dlon(900), {})]
        vie.append((3000, [301, 302], {"highway": "motorway", "ref": "A 7", "maxspeed": "none"}))
    elementi = [{"type": "node", "id": i, "lat": la, "lon": lo, **({"tags": t} if t else {})} for i, la, lo, t in nodi]
    elementi += [{"type": "way", "id": i, "nodes": n, "tags": t} for i, n, t in vie]
    return {"version": 0.6, "generator": "finto", "elements": elementi}


# -- il server finto -------------------------------------------------------------------------------------------

import json
import re
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class ServerFinto:
    """Overpass finto su 127.0.0.1: conta richieste, richieste contemporanee massime, metodo, intestazioni e corpo.

    ``copione``: una lista di istruzioni, una per richiesta, poi risponde sempre bene con una cella costruita intorno
    al riquadro chiesto: ``("429", "120")`` (Retry-After; ``None`` = senza), ``("remark",)`` (errore di runtime),
    ``("dorme", secondi)`` (si interrompe con ``chiudi``), ``("blocca", Event)`` (aspetta l'evento), ``("ok",)``."""

    def __init__(self, copione=None, autostrada=False, centro=None):
        self.centro = centro               # (lat0, lon0): la croce intorno a questo punto, non al riquadro chiesto
        self.copione = list(copione or [])
        self.autostrada = autostrada
        self.richieste = []
        self.attive = 0
        self.max_attive = 0
        self.fine = threading.Event()
        self._m = threading.Lock()
        finto = self

        class Gestore(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                finto._gestisci(self)

            do_GET = do_POST

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Gestore)
        self.httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/api/interpreter"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def n_richieste(self):
        return len(self.richieste)

    def _gestisci(self, h):
        n = int(h.headers.get("Content-Length") or 0)
        corpo = h.rfile.read(n).decode("utf-8") if n else ""
        with self._m:
            self.richieste.append({"metodo": h.command, "intestazioni": dict(h.headers), "corpo": corpo, "path": h.path})
            self.attive += 1
            self.max_attive = max(self.max_attive, self.attive)
            istruzione = self.copione.pop(0) if self.copione else ("ok",)
        try:
            if istruzione[0] == "429":
                h.send_response(429)
                if istruzione[1] is not None:
                    h.send_header("Retry-After", istruzione[1])
                h.send_header("Content-Length", "0")
                h.end_headers()
                return
            if istruzione[0] == "dorme":
                self.fine.wait(istruzione[1])
            elif istruzione[0] == "blocca":
                istruzione[1].wait(30)
            if istruzione[0] == "remark":
                risposta = {"version": 0.6, "remark": "runtime error: Query timed out", "elements": []}
            else:
                risposta = self._risposta(corpo)
            dati = json.dumps(risposta).encode("utf-8")
            try:
                h.send_response(200)
                h.send_header("Content-Type", "application/json")
                h.send_header("Content-Length", str(len(dati)))
                h.end_headers()
                h.wfile.write(dati)
            except OSError:
                pass
        finally:
            with self._m:
                self.attive -= 1

    def _risposta(self, corpo):
        if self.centro is not None:
            return risposta_overpass(*self.centro, self.autostrada)
        query = urllib.parse.parse_qs(corpo).get("data", [""])[0]
        m = re.search(r"\(([-\d.]+),([-\d.]+),([-\d.]+),([-\d.]+)\);\n\(\._;", query)
        if m is None:
            return {"elements": []}
        s, o, n, e = (float(x) for x in m.groups())
        return risposta_overpass((s + n) / 2 - 0.0009 / 2, (o + e) / 2, self.autostrada)

    def chiudi(self):
        self.fine.set()
        self.httpd.shutdown()
        self.httpd.server_close()
