"""Advice for a real driver: one request, one answer (voce 78), apart from the live demo.

``Guida.rispondi`` takes what a phone sends, ``{"p": pseudonym, "edge": ..., "pos": m, "v": m/s}``
(edge and position already matched to the road, as for ``/api/report``), and answers with the advice
of the advisor (``advisor.py``, ``glosa.py``): ``consiglio`` (kind, target in km/h), ``fascia`` (low,
high in km/h), ``semaforo`` (node, distance in m), ``secondi`` and ``affidabilita``.

- ``tempi_fn`` is the advisor's ``windows_fn`` (green windows of a movement). Without it (None) no
  light has data: the answer says so (``affidabilita`` "nessuna") and never promises a green. Missing
  data is never a safe green.
- The advisor has its own lock: the answer never waits for the demo's simulation.
- Two forms of the body. A: the position already matched, ``{"p", "edge", "pos", "v"}``. B (from the phone, voce 79):
  ``{"p", "lat", "lon", "v", "dir", "prec", "stato"?}``: ``matching.py`` finds the road and the place on it and runs a Kalman
  step; the answer adds ``abbinamento`` ("certo" or "incerto") and the new filter ``stato``, which the phone sends back
  with its next request. When the matching is uncertain there is *no advice* (``kind`` "nessuno"): a wrong light is
  worse than none.
- Outside the base network (the corridor of Hamburg on the VM, or any network with coordinates) the cells of voce 76 serve
  the form B (``celle.py``): the base network is asked first, and only when it finds no road (``nessuna_strada``,
  ``senza_mappa``) the cell of the point, which is never built while the request waits. A cell not ready answers
  ``"mappa": "in preparazione"`` (no advice, uncertain matching); the field exists in that answer only.
- The position (lat, lon, edge, pos, v) and the filter state are used for the answer and not kept at all: only the
  instant of the last request of each pseudonym is remembered, for 10 s, to apply the limits.
"""

from __future__ import annotations

import math
import os
import threading
import time
from collections import deque
from typing import Callable, Dict, Optional, Tuple

from .advisor import Advisor
from .cells import Celle, MondoCella
from .matching import Abbinatore
from .network import Network

KMH = 3.6
GUIDA_MAX_DEFAULT = 50
TTL = 10.0         # s: a driver counts as active (only the instant of its last request is kept) for this long after its last request
INTERVALLO_MIN = 0.8   # s: least time between two requests of a pseudonym (a phone sending every 1.0 s with jitter passes)
CAMPIONI_MAX = 200  # answer times kept for /api/status (apart from GUIDA_MAX)
PASSAGGI_MAX = 10  # passages a request may carry
PASSAGGIO_ETA = 600.0  # s: older passages (or in the future) are not counted


def guida_max_da_env(environ=None) -> int:
    """DRIVENOW_GUIDA_MAX: most drivers at the same time (default 50)."""
    raw = (os.environ if environ is None else environ).get("DRIVENOW_GUIDA_MAX", "").strip()
    try:
        n = int(raw)
    except ValueError:
        return GUIDA_MAX_DEFAULT
    return n if n > 0 else GUIDA_MAX_DEFAULT


def affidabilita(notes) -> str:
    """'nessuna' when a light without data is in the way, 'bassa' for a guessed timing, else 'certa'."""
    if any(n.startswith("unknown:") for n in notes):
        return "nessuna"
    if any(n.startswith(("uncertain:", "probable:")) for n in notes):
        return "bassa"
    return "certa"


def _kmh(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(x * KMH, 1)


def _numero(x) -> Optional[float]:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        return None
    return float(x)


class Guida:
    def __init__(self, net: Network, tempi_fn=None, guida_max: int = GUIDA_MAX_DEFAULT,
                 now: Callable[[], float] = time.time, celle: Optional[Celle] = None) -> None:
        self.net = net
        self.celle = celle
        self.guida_max = guida_max
        self.now = now
        # An advisor of its own: with no windows source the nodes' fixed plans are not used either
        # (a plan is not what the light does on the road): every light is unknown.
        self.advisor = Advisor(net, windows_fn=tempi_fn or (lambda *_: None))
        self.advisor.turns = "straight"
        # lat/lon -> road (voce 79). Only static data (the segment index of the network): nothing of the requests.
        self.abbinatore = Abbinatore(net)
        self.lock = threading.Lock()
        # pseudonym -> time of its last accepted request: the active drivers. Never the position, edge or
        # speed. Never more than ``guida_max`` entries; the expired ones (older than TTL) are dropped at every
        # access (request, status) and no cleaning thread exists. Not the fleet's database.
        # Towards the learner of the cars (not the archive of the lights): only counts per light, approach and second,
        # {"semaforo", "accesso", "secondo", "conteggio"}; no pseudonym or position. Born empty, never above
        # ``guida_max``: beyond that the oldest aggregates are lost (deque ``maxlen``). The ``archivio`` thread empties it
        # every 10 s (``signal_store.consuma_coda``).
        self.coda: deque = deque(maxlen=guida_max)
        # s of the advice computation only (not body reading, not the lock wait): for /api/status
        self.durate: deque = deque(maxlen=CAMPIONI_MAX)
        self.attivi: Dict[str, float] = {}

    def _scadenze(self, t: float) -> None:
        for p in [p for p, ts in self.attivi.items() if t - ts > TTL]:
            del self.attivi[p]

    def n_attivi(self) -> int:
        with self.lock:
            self._scadenze(self.now())
            return len(self.attivi)

    def rispondi(self, body) -> Tuple[int, Optional[Dict]]:
        """(HTTP status, answer): 400 for anything that is not a valid position (form A or B)."""
        if not isinstance(body, dict):
            return 400, None
        p = body.get("p")
        if not isinstance(p, str) or not 0 < len(p) <= 64:
            return 400, None
        passaggi = body.get("passaggi", [])
        if not isinstance(passaggi, list) or len(passaggi) > PASSAGGI_MAX:
            return 400, None
        if "lat" in body:
            dati = self._leggi_gps(body)
            if dati is None:
                return 400, None
            lavoro = lambda t: self._da_gps(*dati, t)
        else:
            edge = body.get("edge")
            pos, v = _numero(body.get("pos")), _numero(body.get("v"))
            if not isinstance(edge, str):
                return 400, None
            e = self.net.edges.get(edge)
            if e is None or pos is None or v is None or not 0 <= v < 70 or not 0.0 <= pos <= e.length:
                return 400, None
            lavoro = lambda t: self._consiglio(edge, pos, v, t)
        with self.lock:
            t = self.now()
            self._scadenze(t)
            last = self.attivi.get(p)
            if last is not None and t - last < INTERVALLO_MIN:
                return 429, None
            if last is None and len(self.attivi) >= self.guida_max:
                return 429, None
            self.attivi[p] = t
            inizio = time.perf_counter()
            risposta = lavoro(t)
            self.durate.append(time.perf_counter() - inizio)
            self._in_coda(passaggi, t, _numero(body.get("ora_invio")))      # only once the advice exists: a failed request counts nothing
            return 200, risposta

    @staticmethod
    def _leggi_gps(body):
        """(lat, lon, v, dir, prec, stato) of form B, or None when lat, lon, accuracy, speed or heading are not valid."""
        if "edge" in body or "pos" in body:
            return None                      # one form only
        lat, lon, prec = _numero(body.get("lat")), _numero(body.get("lon")), _numero(body.get("prec"))
        if lat is None or lon is None or prec is None or not (-90 <= lat <= 90 and -180 <= lon <= 180 and prec > 0):
            return None
        v, dir_ = body.get("v"), body.get("dir")
        if v is not None:
            v = _numero(v)
            if v is None or not 0 <= v < 70:
                return None
        if dir_ is not None:
            dir_ = _numero(dir_)
            if dir_ is None or not 0 <= dir_ < 360:
                return None
        # the phone sends back a state the server wrote: a malformed one is ignored (the filter restarts from the GPS),
        # never a 400; ``matching`` checks the rest
        stato = body.get("stato")
        return lat, lon, v, dir_, prec, stato

    def _da_gps(self, lat, lon, v, dir_, prec, stato, t: float) -> Dict:
        a = self.abbinatore.abbina(lat, lon, v, dir_, prec, stato, t)           # the base network first
        mondo: Optional[MondoCella] = None
        if not a.certo and a.motivo in ("nessuna_strada", "senza_mappa") and self.celle is not None:
            mondo = self.celle.mondo_per(lat, lon)
            if mondo is None:
                return {"consiglio": {"kind": "nessuno", "target": None}, "fascia": {"low": None, "high": None},
                        "semaforo": None, "secondi": None, "affidabilita": "nessuna",
                        "abbinamento": "incerto", "stato": None, "mappa": "in preparazione"}
            a = mondo.abbinatore.abbina(lat, lon, v, dir_, prec, stato, t)
        if not a.certo:
            return {"consiglio": {"kind": "nessuno", "target": None}, "fascia": {"low": None, "high": None},
                    "semaforo": None, "secondi": None, "affidabilita": "nessuna",
                    "abbinamento": "incerto", "stato": None}
        risposta = self._consiglio(a.edge, a.pos, a.v, t, mondo)
        risposta["abbinamento"] = "certo"
        risposta["stato"] = a.stato
        return risposta

    def stato(self) -> Dict:
        """For /api/status: active drivers, cells ready in memory (voce 76), answer times in ms."""
        with self.lock:
            self._scadenze(self.now())
            d = sorted(self.durate)
            n = len(d)
            ms = (lambda q: round(d[min(int(q * n), n - 1)] * 1000, 3)) if n else (lambda q: None)
            return {"guidatori": len(self.attivi), "celle": self.celle.n_pronte() if self.celle is not None else 0,
                    "risposta_ms": {"p50": ms(0.50), "p95": ms(0.95), "n": n}}

    def _in_coda(self, passaggi, t: float, ora_invio: Optional[float] = None) -> None:
        """Count the passages at lights (``{"nodo", "accesso", "t"}``, ``accesso`` the road that reaches the light); anything
        else is dropped. A queue entry is ``{"semaforo", "accesso", "secondo" (server clock), "conteggio"}``.

        ``t`` of a passage is the phone's clock. With ``ora_invio`` (the phone's clock at the moment of sending) the
        passage is moved to the server's clock: ``ts + (t - ora_invio)``; what remains is the network delay (at
        most 1.5 s, the phone's timeout). Without it the phone's clock is trusted as it is."""
        correzione = 0.0 if ora_invio is None else t - ora_invio
        for x in passaggi:
            if not isinstance(x, dict):
                continue
            nodo, accesso, ts = x.get("nodo"), x.get("accesso"), _numero(x.get("t"))
            node = self.net.nodes.get(nodo) if isinstance(nodo, str) else None
            strada = self.net.edges.get(accesso) if isinstance(accesso, str) else None
            if (node is None or strada is None) and self.celle is not None and isinstance(nodo, str) \
                    and isinstance(accesso, str):
                node, strada = self.celle.trova(nodo, accesso)         # a cell that left the memory: dropped
            if node is None or node.kind != "signal" or ts is None or strada is None or strada.to_node != nodo:
                continue                     # not a light, or an approach that does not reach it: dropped
            ts += correzione
            if not t - PASSAGGIO_ETA <= ts <= t + 1.0:
                continue
            secondo = int(ts)
            for a in self.coda:
                if a["semaforo"] == nodo and a["accesso"] == accesso and a["secondo"] == secondo:
                    a["conteggio"] += 1
                    break
            else:
                self.coda.append({"semaforo": nodo, "accesso": accesso, "secondo": secondo, "conteggio": 1})

    def _consiglio(self, edge: str, pos: float, v: float, t: float, mondo: Optional[MondoCella] = None) -> Dict:
        advisor, net = (self.advisor, self.net) if mondo is None else (mondo.advisor, mondo.rete)
        adv, first = advisor.advise([edge], 0, pos, v, t, {})
        ok = affidabilita(adv.notes)
        kind, target = adv.kind, _kmh(adv.target)
        fascia = {"low": _kmh(adv.low), "high": _kmh(adv.high)}
        if ok == "nessuna":
            # a light without data: the speed limit is a cap, not an advice (neither target nor band)
            kind, target, fascia = "unknown", None, {"low": None, "high": None}
        semaforo = None
        if first is not None and first.kind in ("signal", "unknown"):
            semaforo = {"nodo": first.node, "distanza": round(first.distance, 1)}
            # the road that reaches the light (the route is this edge alone): the phone sends it back with the passage
            if first.node == net.edges[edge].to_node:
                semaforo["accesso"] = edge
        return {"consiglio": {"kind": kind, "target": target},
                "fascia": fascia,
                "semaforo": semaforo,
                "secondi": None if adv.eta is None else round(adv.eta, 1),
                "affidabilita": ok}
