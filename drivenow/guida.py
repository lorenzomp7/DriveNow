"""Advice for a real driver: one request, one answer (voce 78), apart from the live demo.

``Guida.rispondi`` takes what a phone sends, ``{"p": pseudonym, "edge": ..., "pos": m, "v": m/s}``
(edge and position already matched to the road, as for ``/api/report``), and answers with the advice
of the advisor (``advisor.py``, ``glosa.py``): ``consiglio`` (kind, target in km/h), ``fascia`` (low,
high in km/h), ``semaforo`` (node, distance in m), ``secondi`` and ``affidabilita``.

- ``tempi_fn`` is the advisor's ``windows_fn`` (green windows of a movement). Without it (None) no
  light has data: the answer says so (``affidabilita`` "nessuna") and never promises a green. Missing
  data is never a safe green.
- The advisor has its own lock: the answer never waits for the demo's simulation.
- lat and lon are not read. The position (edge, pos, v) is used for the answer and not kept at all: only the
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
from .network import Network

KMH = 3.6
GUIDA_MAX_DEFAULT = 50
TTL = 10.0         # s: a driver counts as active (only the instant of its last request is kept) for this long after its last request
INTERVALLO_MIN = 0.8   # s: least time between two requests of a pseudonym (a phone sending every 1.0 s with jitter passes)
CAMPIONI_MAX = 200  # answer times kept for /api/status (apart from GUIDA_MAX)
PASSAGGI_MAX = 10  # passages a request may carry
BUCKET = 60        # s: aggregation interval of the passages sent towards the archive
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
                 now: Callable[[], float] = time.time) -> None:
        self.net = net
        self.guida_max = guida_max
        self.now = now
        # An advisor of its own: with no windows source the nodes' fixed plans are not used either
        # (a plan is not what the light does on the road): every light is unknown.
        self.advisor = Advisor(net, windows_fn=tempi_fn or (lambda *_: None))
        self.advisor.turns = "straight"
        self.lock = threading.Lock()
        # pseudonym -> time of its last accepted request: the active drivers. Never the position, edge or
        # speed. Never more than ``guida_max`` entries; the expired ones (older than TTL) are dropped at every
        # access (request, status) and no cleaning thread exists. Not the fleet's database.
        # Towards the archive of the lights (voce 77): only counts per light and minute, {"semaforo",
        # "intervallo", "conteggio"}; no pseudonym, position or edge. Born empty, never above ``guida_max``: beyond
        # that the oldest aggregates are lost (deque ``maxlen``).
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
        """(HTTP status, answer): 400 for anything that is not a valid matched position."""
        if not isinstance(body, dict):
            return 400, None
        p, edge = body.get("p"), body.get("edge")
        pos, v = _numero(body.get("pos")), _numero(body.get("v"))
        if not isinstance(p, str) or not 0 < len(p) <= 64 or not isinstance(edge, str):
            return 400, None
        e = self.net.edges.get(edge)
        if e is None or pos is None or v is None or not 0 <= v < 70:
            return 400, None
        pos = min(max(pos, 0.0), e.length)
        passaggi = body.get("passaggi", [])
        if not isinstance(passaggi, list) or len(passaggi) > PASSAGGI_MAX:
            return 400, None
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
            risposta = self._consiglio(edge, pos, v, t)
            self.durate.append(time.perf_counter() - inizio)
            self._in_coda(passaggi, t)      # only once the advice exists: a failed request counts nothing
            return 200, risposta

    def stato(self) -> Dict:
        """For /api/status: active drivers, cells in memory (none yet: voce 76), answer times in ms."""
        with self.lock:
            self._scadenze(self.now())
            d = sorted(self.durate)
            n = len(d)
            ms = (lambda q: round(d[min(int(q * n), n - 1)] * 1000, 3)) if n else (lambda q: None)
            return {"guidatori": len(self.attivi), "celle": 0,
                    "risposta_ms": {"p50": ms(0.50), "p95": ms(0.95), "n": n}}

    def _in_coda(self, passaggi, t: float) -> None:
        """Count the passages at lights (``{"nodo", "t"}``); anything else is dropped."""
        for x in passaggi:
            if not isinstance(x, dict):
                continue
            nodo, ts = x.get("nodo"), _numero(x.get("t"))
            node = self.net.nodes.get(nodo) if isinstance(nodo, str) else None
            if node is None or node.kind != "signal" or ts is None or not t - PASSAGGIO_ETA <= ts <= t + 1.0:
                continue
            intervallo = int(ts // BUCKET) * BUCKET
            for a in self.coda:
                if a["semaforo"] == nodo and a["intervallo"] == intervallo:
                    a["conteggio"] += 1
                    break
            else:
                self.coda.append({"semaforo": nodo, "intervallo": intervallo, "conteggio": 1})

    def _consiglio(self, edge: str, pos: float, v: float, t: float) -> Dict:
        adv, first = self.advisor.advise([edge], 0, pos, v, t, {})
        ok = affidabilita(adv.notes)
        kind, target = adv.kind, _kmh(adv.target)
        fascia = {"low": _kmh(adv.low), "high": _kmh(adv.high)}
        if ok == "nessuna":
            # a light without data: the speed limit is a cap, not an advice (neither target nor band)
            kind, target, fascia = "unknown", None, {"low": None, "high": None}
        semaforo = None
        if first is not None and first.kind in ("signal", "unknown"):
            semaforo = {"nodo": first.node, "distanza": round(first.distance, 1)}
        return {"consiglio": {"kind": kind, "target": target},
                "fascia": fascia,
                "semaforo": semaforo,
                "secondi": None if adv.eta is None else round(adv.eta, 1),
                "affidabilita": ok}
