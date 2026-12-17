"""From the phone's coordinates to the road (voce 79): projection, map matching, a Kalman step.

``Abbinatore.abbina`` takes what a phone knows (latitude, longitude, speed, compass heading, accuracy) and the
filter state that the phone sent back from the previous answer, and says on which edge the car is, how far along it,
and how fast it goes (filtered), or that it does not know: "incerto". An uncertain answer is a *no advice*, never a
guess: a wrong light is worse than none.

- ``Proiezione`` turns lon/lat into the network's metres (UTM, the formulas of Snyder, "Map Projections: A Working
  Manual", 1987; the network's ``<location>`` gives the offset) and back.
- Candidates: for every edge with a segment within a radius of the point, the nearest projection. Cost: distance over
  the accuracy, heading mismatch, continuity with the previous state. The plausible candidates (cost within a margin of
  the best) must all lead to the same next light, otherwise the answer is uncertain.
- The Kalman filter (``positioning.py``) runs *after* the choice, in metres along the chosen edge. Its state travels
  with the phone: nothing is kept here.

Standard library only.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from .advisor import Advisor
from .network import SIGNAL, Network
from .positioning import KalmanStato, kalman_correggi, kalman_inizia, kalman_predici

PRECISIONE_MAX = 30.0    # m: a worse GPS accuracy is uncertain
RAGGIO_MIN, RAGGIO_MAX = 20.0, 50.0   # m: search radius = clamp(3 * accuracy, ...)
DIREZIONE_MAX = 60.0     # degrees: candidates more crooked than this are dropped (only when moving and heading known)
V_DIREZIONE = 2.0        # m/s: below this the GPS heading is not used
MARGINE = 3.0            # cost: candidates within best + MARGINE are plausible
PENALITA_STRADA = 8.0    # cost: an edge the previous state cannot lead to (continuity)
SIGMA_KALMAN_MAX = 20.0  # m: a filter less sure than this is uncertain
STATO_ETA_MAX = 5.0      # s: an older filter state is ignored
STATO_FUTURO = 0.05      # s: a state stamped later than now is a forgery (the server's own stamp is rounded to 1 ms)
V_MAX = 70.0             # m/s: as the request's own speed limit
# Variances a filter state may carry. The minimum is half of the least the server's own filter produces (measured:
# P00 about 0.47 m^2 with accuracy 1 m, P11 about 0.47; ``sigma_pos`` is never below 1 m), so every state the server
# wrote is accepted while an invented, too-confident one is not.
P00_MIN, P00_MAX = 0.25, 1e4   # m^2: variance of the position
P11_MIN, P11_MAX = 0.25, 1e3   # (m/s)^2: variance of the speed
SIGMA_MIN = 5.0          # m: smallest accuracy trusted
SIGMA_V = 1.0            # m/s: error of the GPS speed
ACCEL = 1.5              # m/s^2: unseen change of speed (as the simulated phone)
CELLA = 50.0             # m: side of a cell of the segment index
PASSI_MAX = 2            # edges the car may have crossed since the previous state
TOLLERANZA_ATTESA = 20.0   # m: a reachable edge is the expected one only if the filter puts the car this close to it
MARGINE_STRADA = 50.0    # m: slack when checking that a candidate edge is reachable from the previous state

# WGS84
_A = 6378137.0
_F = 1 / 298.257223563
_E2 = _F * (2 - _F)
_K0 = 0.9996


class Proiezione:
    """lon/lat <-> the network's x/y (metres), for a network whose ``geo`` says UTM."""

    def __init__(self, geo: dict) -> None:
        self.dx, self.dy = geo["offset"]
        self.zona = int(geo["zona"])
        self.nord = bool(geo.get("nord", True))
        self.lon0 = (self.zona - 1) * 6 - 180 + 3

    def xy(self, lon: float, lat: float) -> Tuple[float, float]:
        ep2 = _E2 / (1 - _E2)
        phi, lam = math.radians(lat), math.radians(lon - self.lon0)
        s, c, tn = math.sin(phi), math.cos(phi), math.tan(phi)
        n = _A / math.sqrt(1 - _E2 * s * s)
        t, cc, a = tn * tn, ep2 * c * c, lam * c
        m = _A * ((1 - _E2 / 4 - 3 * _E2 ** 2 / 64 - 5 * _E2 ** 3 / 256) * phi
                  - (3 * _E2 / 8 + 3 * _E2 ** 2 / 32 + 45 * _E2 ** 3 / 1024) * math.sin(2 * phi)
                  + (15 * _E2 ** 2 / 256 + 45 * _E2 ** 3 / 1024) * math.sin(4 * phi)
                  - (35 * _E2 ** 3 / 3072) * math.sin(6 * phi))
        e = _K0 * n * (a + (1 - t + cc) * a ** 3 / 6 + (5 - 18 * t + t * t + 72 * cc - 58 * ep2) * a ** 5 / 120)
        nn = _K0 * (m + n * tn * (a * a / 2 + (5 - t + 9 * cc + 4 * cc * cc) * a ** 4 / 24
                                  + (61 - 58 * t + t * t + 600 * cc - 330 * ep2) * a ** 6 / 720))
        if not self.nord:
            nn += 10000000.0
        return e + 500000.0 + self.dx, nn + self.dy

    def lonlat(self, x: float, y: float) -> Tuple[float, float]:
        e, n = x - self.dx - 500000.0, y - self.dy
        if not self.nord:
            n -= 10000000.0
        ep2 = _E2 / (1 - _E2)
        mu = (n / _K0) / (_A * (1 - _E2 / 4 - 3 * _E2 ** 2 / 64 - 5 * _E2 ** 3 / 256))
        e1 = (1 - math.sqrt(1 - _E2)) / (1 + math.sqrt(1 - _E2))
        phi1 = (mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu)
                + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * math.sin(4 * mu)
                + (151 * e1 ** 3 / 96) * math.sin(6 * mu) + (1097 * e1 ** 4 / 512) * math.sin(8 * mu))
        s, c, tn = math.sin(phi1), math.cos(phi1), math.tan(phi1)
        n1 = _A / math.sqrt(1 - _E2 * s * s)
        t1, c1 = tn * tn, ep2 * c * c
        r1 = _A * (1 - _E2) / (1 - _E2 * s * s) ** 1.5
        d = e / (n1 * _K0)
        lat = phi1 - (n1 * tn / r1) * (d * d / 2 - (5 + 3 * t1 + 10 * c1 - 4 * c1 * c1 - 9 * ep2) * d ** 4 / 24
                                        + (61 + 90 * t1 + 298 * c1 + 45 * t1 * t1 - 252 * ep2 - 3 * c1 * c1) * d ** 6 / 720)
        lon = (d - (1 + 2 * t1 + c1) * d ** 3 / 6
               + (5 - 2 * c1 + 28 * t1 - 3 * c1 * c1 + 8 * ep2 + 24 * t1 * t1) * d ** 5 / 120) / c
        return math.degrees(lon) + self.lon0, math.degrees(lat)


@dataclass(frozen=True)
class Candidato:
    edge: str
    pos: float        # m along the edge
    distanza: float   # m from the point to the edge
    rotta: float      # compass heading of the road at that point, degrees
    costo: float


@dataclass(frozen=True)
class Abbinamento:
    certo: bool
    edge: Optional[str]
    pos: Optional[float]
    v: Optional[float]
    stato: Optional[dict]     # to send back to the phone
    motivo: str               # "ok" | "precisione" | "nessuna_strada" | "ambiguo" | "filtro" | "senza_mappa"


def _incerto(motivo: str) -> Abbinamento:
    return Abbinamento(False, None, None, None, None, motivo)


def _delta(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _finito(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


class Abbinatore:
    def __init__(self, net: Network) -> None:
        self.net = net
        self.proiezione = Proiezione(net.geo) if net.geo else None
        self.advisor = Advisor(net)
        self.advisor.turns = "straight"
        self._celle: Dict[Tuple[int, int], List[tuple]] = {}
        if self.proiezione is not None:
            self._indicizza()

    # -- index ---------------------------------------------------------------------------------

    def _indicizza(self) -> None:
        for e in self.net.edges.values():
            segs = self.net._segments(e.id)
            geo_len = segs[-1][2] + segs[-1][3] if segs else 0.0
            scala = e.length / geo_len if geo_len > 0 else 0.0
            for (ax, ay), (bx, by), acc, L in segs:
                if L <= 0:
                    continue
                rotta = math.degrees(math.atan2(bx - ax, by - ay)) % 360.0
                seg = (e.id, ax, ay, bx, by, acc, L, scala, rotta)
                i0, i1 = int(math.floor(min(ax, bx) / CELLA)), int(math.floor(max(ax, bx) / CELLA))
                j0, j1 = int(math.floor(min(ay, by) / CELLA)), int(math.floor(max(ay, by) / CELLA))
                for i in range(i0, i1 + 1):
                    for j in range(j0, j1 + 1):
                        self._celle.setdefault((i, j), []).append(seg)

    # -- the next light --------------------------------------------------------------------------

    def prossimo_semaforo(self, edge: str, pos: float) -> Tuple[Optional[str], Optional[float]]:
        """(node, distance in m) of the next light on the straight-on route from (edge, pos), or (None, None).

        The same route guess as the advice (``Advisor.guessed_route``, turns "straight"). Nothing is cached: a cache
        keyed by road and place would be a memory of where the drivers were."""
        route, _ = self.advisor.guessed_route([edge], 0, pos)
        dist, out = -pos, (None, None)
        for eid in route:
            e = self.net.edges[eid]
            dist += e.length
            if dist > self.advisor.lookahead:
                break
            if self.net.nodes[e.to_node].kind == SIGNAL:
                out = (e.to_node, dist)
                break
        return out

    def _proietta(self, eid: str, x: float, y: float) -> tuple:
        """(distance, position along the edge, heading) of the point on the nearest part of one edge."""
        e = self.net.edges[eid]
        segs = self.net._segments(eid)
        geo_len = segs[-1][2] + segs[-1][3] if segs else 0.0
        scala = e.length / geo_len if geo_len > 0 else 0.0
        best = (float("inf"), 0.0, 0.0)
        for (ax, ay), (bx, by), acc, L in segs:
            if L <= 0:
                continue
            f = min(max(((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / (L * L), 0.0), 1.0)
            d = math.hypot(x - (ax + f * (bx - ax)), y - (ay + f * (by - ay)))
            if d < best[0]:
                best = (d, (acc + f * L) * scala, math.degrees(math.atan2(bx - ax, by - ay)) % 360.0)
        return best

    # -- candidates ------------------------------------------------------------------------------

    def candidati(self, x: float, y: float, prec: float, v: Optional[float], dir: Optional[float],
                  continuita: Optional[Callable[[str], bool]] = None,
                  raggio: Optional[float] = None,
                  attesa: Optional[Dict[str, Tuple[float, float]]] = None) -> List[Candidato]:
        """The edges within the search radius of (x, y), best first. ``continuita(edge)`` says whether an edge
        follows from the previous state (None: there is no previous state, no continuity term)."""
        if raggio is None:
            raggio = min(max(3.0 * prec, RAGGIO_MIN), RAGGIO_MAX)
        sigma = max(prec, SIGMA_MIN)
        usa_dir = dir is not None and v is not None and v >= V_DIREZIONE
        i0, i1 = int(math.floor((x - raggio) / CELLA)), int(math.floor((x + raggio) / CELLA))
        j0, j1 = int(math.floor((y - raggio) / CELLA)), int(math.floor((y + raggio) / CELLA))
        migliori: Dict[str, tuple] = {}
        visti = set()
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                for seg in self._celle.get((i, j), ()):
                    sid = id(seg)
                    if sid in visti:
                        continue
                    visti.add(sid)
                    eid, ax, ay, bx, by, acc, L, scala, rotta = seg
                    dx, dy = bx - ax, by - ay
                    f = min(max(((x - ax) * dx + (y - ay) * dy) / (L * L), 0.0), 1.0)
                    d = math.hypot(x - (ax + f * dx), y - (ay + f * dy))
                    if d > raggio:
                        continue
                    cur = migliori.get(eid)
                    if cur is None or d < cur[0]:
                        migliori[eid] = (d, (acc + f * L) * scala, rotta)
        out = []
        # edges the previous state leads to: judged where the filter says the car is (the place on that edge at the
        # predicted distance), not where the noisy point happens to project. Across the road the point must fit within
        # the accuracy; along it the doubt is the accuracy plus the filter's own.
        for eid, (loc, var) in (attesa or {}).items():
            qx, qy, h = self.net.point_at(eid, loc)
            ex, ey = x - qx, y - qy
            lungo = ex * math.cos(h) + ey * math.sin(h)
            traverso = -ex * math.sin(h) + ey * math.cos(h)
            d = math.hypot(ex, ey)
            proiez = migliori.get(eid) or self._proietta(eid, x, y)
            migliori[eid] = (d, proiez[1], math.degrees(-h + math.pi / 2) % 360,
                             (traverso / sigma) ** 2 + lungo ** 2 / (sigma ** 2 + var))
        for eid, dati in migliori.items():
            d, pos, rotta = dati[:3]
            costo = dati[3] if len(dati) > 3 else (d / sigma) ** 2
            if usa_dir:
                delta = _delta(dir, rotta)
                if delta > DIREZIONE_MAX:
                    continue
                costo += (delta / 30.0) ** 2
            if continuita is not None and not continuita(eid):
                costo += PENALITA_STRADA
            out.append(Candidato(eid, pos, d, rotta, costo))
        out.sort(key=lambda c: (c.costo, c.edge))
        return out

    # -- previous state ----------------------------------------------------------------------------

    def _stato_valido(self, stato, t: float) -> Optional[KalmanStato]:
        """The phone's filter state as a ``KalmanStato``, or None when it cannot be used (unknown edge, too old,
        not a covariance)."""
        if not isinstance(stato, dict):
            return None
        e, s, v, P, ts = stato.get("edge"), stato.get("s"), stato.get("v"), stato.get("P"), stato.get("t")
        if not isinstance(e, str) or e not in self.net.edges:
            return None
        if not (_finito(s) and _finito(v) and _finito(ts)):
            return None
        if not (isinstance(P, (list, tuple)) and len(P) == 3 and all(_finito(p) for p in P)):
            return None
        # a state is the server's own earlier answer: anything outside what the filter can produce is a forgery or a
        # bug, and the filter restarts from the GPS (never a 400, never a number that overrides the GPS)
        if not -STATO_FUTURO <= t - ts <= STATO_ETA_MAX:
            return None
        if not 0.0 <= v < V_MAX or not 0.0 <= s <= self.net.edges[e].length:
            return None
        p00, p01, p11 = P
        if not (P00_MIN <= p00 <= P00_MAX and P11_MIN <= p11 <= P11_MAX):
            return None
        if p01 * p01 > p00 * p11 * (1 + 1e-2):
            return None
        return KalmanStato(float(ts), float(s), float(v), [[float(p00), float(p01)], [float(p01), float(p11)]])

    def _raggiungibili(self, edge: str, s: float, limite: float) -> Dict[str, float]:
        """edge -> metres from the previous state to the START of that edge (0 for the edge itself), for the edges
        the car can reach crossing at most ``PASSI_MAX`` junctions within ``limite`` m."""
        out = {edge: 0.0}
        fronte = [(edge, self.net.edges[edge].length - s)]
        for _ in range(PASSI_MAX):
            nuovo = []
            for eid, fine in fronte:
                x0, y0 = self.net.edges[eid].shape[-1]
                for n in self.net.edges[eid].next_edges:
                    if fine <= limite and n not in out:
                        # the junction between two edges has no edge of its own: the car crosses it all the same
                        x1, y1 = self.net.edges[n].shape[0]
                        inizio = fine + math.hypot(x1 - x0, y1 - y0)
                        out[n] = inizio
                        nuovo.append((n, inizio + self.net.edges[n].length))
            fronte = nuovo
        return out

    # -- the answer --------------------------------------------------------------------------------

    def abbina(self, lat: float, lon: float, v: Optional[float], dir: Optional[float], prec: float,
               stato, t: float) -> Abbinamento:
        if self.proiezione is None:
            return _incerto("senza_mappa")
        if prec > PRECISIONE_MAX:
            return _incerto("precisione")
        x, y = self.proiezione.xy(lon, lat)
        prev = self._stato_valido(stato, t)
        raggiungibili: Optional[Dict[str, float]] = None
        if prev is not None:
            e0 = stato["edge"]
            dt = max(0.0, t - prev.t)
            raggiungibili = self._raggiungibili(e0, prev.s, max(prev.v, v or 0.0) * dt + MARGINE_STRADA)
        attesa = None
        if prev is not None:
            s_pred, _, P_pred = kalman_predici(prev, t, ACCEL)
            attesa = {}
            for eid, off in raggiungibili.items():
                L = self.net.edges[eid].length
                loc = (prev.s if eid == e0 else -off) + (s_pred - prev.s)   # where the filter puts the car on this edge
                if -TOLLERANZA_ATTESA <= loc <= L + TOLLERANZA_ATTESA:
                    attesa[eid] = (min(max(loc, 0.0), L), P_pred[0][0])
        cands = self.candidati(x, y, prec, v, dir,
                               None if attesa is None else (lambda eid: eid in attesa),
                               attesa=attesa)
        if not cands:
            return _incerto("nessuna_strada")
        migliore = cands[0]
        plausibili = [c for c in cands if c.costo <= migliore.costo + MARGINE]
        if len({self.prossimo_semaforo(c.edge, c.pos)[0] for c in plausibili}) > 1:
            return _incerto("ambiguo")
        # Kalman, after the choice, in metres along the chosen edge
        sigma_pos = max(prec, 1.0)
        edge = self.net.edges[migliore.edge]
        if prev is not None and migliore.edge in raggiungibili:
            # the previous position on the chosen edge's axis: as it was, or behind its start by the road in between
            s0 = prev.s if migliore.edge == stato["edge"] else -raggiungibili[migliore.edge]
            st = kalman_correggi(KalmanStato(prev.t, s0, prev.v, prev.P), t, migliore.pos, v,
                                 sigma_pos, SIGMA_V, ACCEL)
        else:
            v0 = 0.0 if v is None else v
            st = kalman_inizia(t, migliore.pos, v0, sigma_pos, SIGMA_V if v is not None else 5.0)
        if math.sqrt(max(st.P[0][0], 0.0)) > SIGMA_KALMAN_MAX:
            return _incerto("filtro")
        if not all(math.isfinite(x) for x in (st.s, st.v, st.P[0][0], st.P[0][1], st.P[1][1])):
            return _incerto("filtro")
        s = min(max(st.s, 0.0), edge.length)
        vf = min(max(0.0, st.v), V_MAX)
        nuovo = {"edge": edge.id, "s": round(s, 2), "v": round(vf, 2),
                 "P": [round(st.P[0][0], 3), round(st.P[0][1], 3), round(st.P[1][1], 3)], "t": round(t, 3)}
        return Abbinamento(True, edge.id, s, vf, nuovo, "ok")
