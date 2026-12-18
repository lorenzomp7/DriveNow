"""Cells of about 2 x 2 km (voce 76): the road network around a driver outside the base network, built from OpenStreetMap.

The cell code is computed with whole micro-degrees, so the edges are exact: rows of 0.018 degrees of latitude (about
2.0 km) counted from -90, columns of ``0.018 / cos(latitude of the row centre)`` degrees of longitude counted from
-180. The south and west edges belong to the cell, the north and east ones to the neighbour. Standard library only.

A code is a position to 2 km: it never goes in a log (privacy, voce 80).
"""

from __future__ import annotations

import gzip
import json
import math
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import timezone
from email.utils import parsedate_to_datetime
from typing import Dict, List, Optional, Tuple

from .advisor import Advisor
from .fleet import FleetDB
from .matching import Abbinatore, Proiezione
from .network import BORDER, PRIORITY, ROUNDABOUT, SIGNAL, Edge, Network, Node, _link_turns
from .sources import osm

LAT_PASSO_U = 18_000        # micro-degrees of latitude of a row (0.018 degrees, about 2.00 km)
MARGINE_M = 300.0           # m: the data of a cell reach this far beyond its edges, so that roads stay whole
_MU = 1_000_000
_RIGHE = 10_000             # rows from -90 to 90 (the last one is a little taller)
AUTOSTRADE_MAX = 8          # motorways kept for a cell: each one costs 3 requests to the Autobahn API per reading
_REF_AUTOSTRADA = re.compile(r"A[0-9]{1,3}")
_CODICE = re.compile(r"(\d{1,4})_(\d{1,9})")


def autostrade_valide(refs) -> List[str]:
    """The motorway refs that can go in an Autobahn URL: only ``A`` and 1-3 digits (after removing spaces and upper-casing),
    no duplicates, at most ``AUTOSTRADE_MAX`` (the first in sorted order)."""
    buone = set()
    for r in refs if isinstance(refs, (list, tuple, set)) else ():
        r = "".join(str(r).split()).upper()
        if _REF_AUTOSTRADA.fullmatch(r):
            buone.add(r)
    return sorted(buone)[:AUTOSTRADE_MAX]


def _riga(j: int) -> Tuple[int, int]:
    """(width of a column in micro-degrees of longitude, number of columns) of row ``j``."""
    phi_c = -90 + (j + 0.5) * 0.018
    passo = min(360 * _MU, round(LAT_PASSO_U / math.cos(math.radians(phi_c))))
    return passo, math.ceil(360 * _MU / passo)


def codice_cella(lat: float, lon: float) -> str:
    """The code ``"j_i"`` of the cell that holds (lat, lon): row ``j`` from the south pole, column ``i`` from -180."""
    la_u, lo_u = round(lat * _MU), round(lon * _MU)
    j = min(max((la_u + 90 * _MU) // LAT_PASSO_U, 0), _RIGHE - 1)
    passo, n = _riga(j)
    i = min(max((lo_u + 180 * _MU) // passo, 0), n - 1)
    return f"{j}_{i}"


def _indici(codice: str) -> Tuple[int, int, int]:
    m = _CODICE.fullmatch(codice) if isinstance(codice, str) else None
    if m is None:
        raise ValueError("codice di cella non valido")
    j, i = int(m.group(1)), int(m.group(2))
    if j >= _RIGHE:
        raise ValueError("codice di cella non valido")
    passo, n = _riga(j)
    if i >= n:
        raise ValueError("codice di cella non valido")
    return j, i, passo


def riquadro(codice: str) -> Tuple[float, float, float, float]:
    """(south, west, north, east) in degrees of the cell."""
    j, i, passo = _indici(codice)
    sud = (-90 * _MU + j * LAT_PASSO_U) / _MU
    ovest = (-180 * _MU + i * passo) / _MU
    est = min(180 * _MU, -180 * _MU + (i + 1) * passo) / _MU
    return sud, ovest, sud + LAT_PASSO_U / _MU, est


def riquadro_dati(codice: str, margine_m: float = MARGINE_M) -> Tuple[float, float, float, float]:
    """The box of the cell widened by ``margine_m`` on every side, cut at the poles (latitude +-90) and at the antimeridian
    (longitude +-180): it is not split in two, so near the antimeridian the margin is missing on the far side."""
    sud, ovest, nord, est = riquadro(codice)
    dlat = margine_m / 111320.0
    dlon = margine_m / (111320.0 * math.cos(math.radians((sud + nord) / 2)))
    return max(sud - dlat, -90.0), max(ovest - dlon, -180.0), min(nord + dlat, 90.0), min(est + dlon, 180.0)


def celle_intorno(lat: float, lon: float, raggio_m: float = 200.0) -> List[str]:
    """The code of the point and the codes of the points ``raggio_m`` away in the 8 directions, without repeats, own first."""
    dlat = raggio_m / 111320.0
    dlon = raggio_m / (111320.0 * max(math.cos(math.radians(lat)), 1e-6))
    out = [codice_cella(lat, lon)]
    for a in (-1, 0, 1):
        for b in (-1, 0, 1):
            if a or b:
                c = codice_cella(min(max(lat + a * dlat, -90.0), 90.0), min(max(lon + b * dlon, -180.0), 180.0))
                if c not in out:
                    out.append(c)
    return out


# -- from the Overpass answer to the network ---------------------------------------------------------------------

FONTE = "© OpenStreetMap contributors, ODbL 1.0"
VERSIONE = 1
# speeds when a way has no usable ``maxspeed``, km/h: cautious on purpose (a limit guessed too high could advise too much)
VELOCITA_PREDEFINITA = {"motorway": 90.0, "trunk": 70.0, "primary": 50.0, "secondary": 50.0, "tertiary": 50.0,
                        "residential": 30.0, "unclassified": 30.0}
VELOCITA_LINK = 40.0
_SENSO_UNICO = {"yes", "true", "1"}
_SENSO_CONTRARIO = {"-1", "reverse"}
_ROTONDA = {"roundabout", "circular"}


def _e_semaforo(tags: dict) -> bool:
    return tags.get("highway") == "traffic_signals" or tags.get("crossing") == "traffic_signals"


def _velocita(tags: dict, verso: str, tipo: str) -> float:
    """m/s of a way in one direction: ``maxspeed:forward|backward`` or ``maxspeed``, else the cautious default."""
    for chiave in ("maxspeed:" + ("forward" if verso == "f" else "backward"), "maxspeed"):
        v = osm._maxspeed(tags.get(chiave, ""))
        if v:
            return v
    if tipo.endswith("_link"):
        return VELOCITA_LINK / 3.6
    return VELOCITA_PREDEFINITA[tipo] / 3.6


def _versi(tags: dict) -> Optional[List[str]]:
    """The directions a way can be driven: ["f", "b"], ["f"], ["b"]; None when it must be dropped (reversible)."""
    oneway = str(tags.get("oneway", "")).strip().lower()
    if oneway == "reversible":
        return None
    if oneway in _SENSO_CONTRARIO:
        return ["b"]
    if oneway == "no":
        return ["f", "b"]
    if (oneway in _SENSO_UNICO or tags.get("junction") in _ROTONDA
            or tags.get("highway") in ("motorway", "motorway_link")):
        return ["f"]
    return ["f", "b"]


def _vale_per(tags_nodo: dict, verso: str) -> bool:
    """Does the light of this node count for traffic that runs the way in direction ``verso``?"""
    d = str(tags_nodo.get("traffic_signals:direction") or tags_nodo.get("direction") or "").strip().lower()
    if d == "forward":
        return verso == "f"
    if d == "backward":
        return verso == "b"
    return True


def costruisci(codice: str, risposta: dict, adesso: float) -> dict:
    """The content of the cell file from an Overpass answer (pure function). ``ValueError`` when the answer is an error:
    a cell with no roads is only an answer with no elements and no ``remark``."""
    elementi = risposta.get("elements") if isinstance(risposta, dict) else None
    if not isinstance(elementi, list) or "runtime error" in str(risposta.get("remark", "")):
        raise ValueError("risposta di Overpass non valida")
    sud, ovest, nord, est = riquadro_dati(codice)
    lat_c, lon_c = (sud + nord) / 2, (ovest + est) / 2
    zona = int((lon_c + 180) // 6) + 1
    emisfero_nord = lat_c >= 0
    x0, y0 = Proiezione({"offset": (0, 0), "zona": zona, "nord": emisfero_nord}).xy(ovest, sud)
    geo = {"offset": [-round(x0), -round(y0)], "zona": zona, "nord": emisfero_nord}
    proiezione = Proiezione(geo)

    nodi: Dict[int, tuple] = {}
    vie: List[tuple] = []
    for el in elementi:
        if not isinstance(el, dict):
            continue
        if el.get("type") == "node" and isinstance(el.get("lat"), (int, float)) and isinstance(el.get("lon"), (int, float)):
            nodi[el["id"]] = (el["lat"], el["lon"], el.get("tags") or {})
        elif el.get("type") == "way" and isinstance(el.get("nodes"), list):
            vie.append((el["id"], el["nodes"], el.get("tags") or {}))
    vie.sort(key=lambda v: v[0])
    xy: Dict[int, Tuple[float, float]] = {}

    def punto(n: int) -> Tuple[float, float]:
        if n not in xy:
            x, y = proiezione.xy(nodi[n][1], nodi[n][0])
            xy[n] = (round(x, 1), round(y, 1))
        return xy[n]

    buone = []
    for wid, nds, tags in vie:
        tipo = tags.get("highway")
        if tipo not in osm.STRADE or len(nds) < 2 or any(n not in nodi for n in nds):
            continue
        versi = _versi(tags)
        if versi is None:
            continue
        buone.append((wid, nds, tags, tipo, versi))
    uso: Dict[int, int] = {}
    for _, nds, _, _, _ in buone:
        for n in nds:
            uso[n] = uso.get(n, 0) + 1

    strade: List[list] = []
    visti: Dict[str, int] = {}
    in_ingresso: Dict[int, List[tuple]] = {}      # node -> (edge id, rank)
    in_uscita: Dict[int, int] = {}
    vicini: set = set()
    semafori = {n for n, (_, _, t) in nodi.items() if _e_semaforo(t)}
    rotonde: set = set()
    autostrade = set()
    for k, (wid, nds, tags, tipo, versi) in enumerate(buone):
        if k % 200 == 199:
            time.sleep(0)                          # leaves the CPU to /api/guida
        base = tipo[:-5] if tipo.endswith("_link") else tipo
        rango = osm.STRADE.index(base)
        nome = tags.get("name") or tags.get("ref") or ""
        if tipo == "motorway":
            for r in str(tags.get("ref", "")).split(";"):
                autostrade.add(r)
        if tags.get("junction") in _ROTONDA:
            rotonde.update(nds)
        for verso in versi:
            seq = nds if verso == "f" else nds[::-1]
            tagli = [0]
            for i in range(1, len(seq) - 1):
                n = seq[i]
                if uso[n] >= 2 or (n in semafori and _vale_per(nodi[n][2], verso)):
                    tagli.append(i)
            tagli.append(len(seq) - 1)
            for a, b in zip(tagli, tagli[1:]):
                pezzo = [punto(n) for n in seq[a:b + 1]]
                lung = sum(math.dist(p, q) for p, q in zip(pezzo, pezzo[1:]))
                if lung <= 0:
                    continue
                eid = f"w{wid}:{seq[a]}:{seq[b]}"
                visti[eid] = visti.get(eid, 0) + 1
                if visti[eid] > 1:
                    eid += f"#{visti[eid]}"
                strade.append([eid, str(seq[a]), str(seq[b]), round(lung, 1), round(_velocita(tags, verso, tipo), 2),
                               nome, [list(p) for p in pezzo]])
                in_ingresso.setdefault(seq[b], []).append((eid, rango, nome))
                in_uscita[seq[a]] = in_uscita.get(seq[a], 0) + 1
                vicini.update((seq[a], seq[b]))

    elenco = []
    for n in sorted(vicini):
        ingressi = in_ingresso.get(n, [])
        if n in semafori:
            tipo_n = "signal"
        elif not ingressi or n not in in_uscita or uso.get(n, 0) < 2:
            tipo_n = "border"                       # one-way end, cut at the edge of the box, dead end
        elif n in rotonde and uso.get(n, 0) >= 2:
            tipo_n = "roundabout"
        else:
            tipo_n = "priority"
        major: List[str] = []
        if tipo_n == "priority" and ingressi:
            migliore = min(r for _, r, _ in ingressi)
            major = [e for e, r, _ in ingressi if r == migliore]
        nomi = sorted({nm for _, _, nm in ingressi if nm})
        x, y = punto(n)
        elenco.append([str(n), x, y, tipo_n, " / ".join(nomi[:2]) or str(n), major])
    return {"versione": VERSIONE, "cella": codice,
            "riquadro_dati": [round(v, 6) for v in (sud, ovest, nord, est)],
            "giorno": int(adesso // 86400), "fonte": FONTE, "geo": geo,
            "nodi": elenco, "strade": strade, "autostrade": autostrade_valide(autostrade)}


def rete_da_dati(dati: dict) -> Network:
    """The ``Network`` (with ``geo``) of the content of a cell file."""
    nodi: Dict[str, Node] = {}
    for nid, x, y, tipo, nome, major in dati["nodi"]:
        nodi[nid] = Node(nid, float(x), float(y), tipo, radius=0.0, major=set(major), name=nome)
    strade: Dict[str, Edge] = {}
    for eid, da, a, lung, vel, nome, forma in dati["strade"]:
        strade[eid] = Edge(eid, da, a, float(lung), float(vel), [(float(px), float(py)) for px, py in forma], name=nome)
    _link_turns(nodi, strade)
    rete = Network(nodi, strade, name="cella")
    for e in strade.values():
        # a road cut at a light that counts for one direction only: the node of the opposite road is not the same, so a
        # turn around is also found by the heading (as in a SUMO net, ``no-turnarounds``)
        e.next_edges = [n for n in e.next_edges if rete.turn(e.id, n) != "t"]
    geo = dati["geo"]
    rete.geo = {"offset": tuple(geo["offset"]), "zona": int(geo["zona"]), "nord": bool(geo["nord"])}
    return rete


def punti(rete: Network) -> Dict[str, list]:
    """edge -> [lon, lat, heading in degrees, length in m] of its midpoint (``road_events.Points``)."""
    proiezione = Proiezione(rete.geo)
    out = {}
    for e in rete.edges.values():
        pezzi = [(a, b, math.dist(a, b)) for a, b in zip(e.shape, e.shape[1:])]
        tot = sum(d for _, _, d in pezzi) or 1.0
        meta = tot / 2
        p, rotta = e.shape[0], 0.0
        for a, b, d in pezzi:
            if meta <= d or (a, b, d) == pezzi[-1]:
                f = 0.0 if d == 0 else min(meta / d, 1.0)
                p = (a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1]))
                rotta = math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) % 360
                break
            meta -= d
        lon, lat = proiezione.lonlat(*p)
        out[e.id] = [round(lon, 7), round(lat, 7), round(rotta, 1), round(e.length, 1)]
    return out


# -- the file ---------------------------------------------------------------------------------------------------

def scrivi_file(percorso: str, dati: dict) -> int:
    """Write ``percorso`` (gzip of compact UTF-8 JSON) through a ``.tmp`` and ``os.replace``; the size in bytes."""
    tmp = percorso + ".tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(gzip.compress(json.dumps(dati, separators=(",", ":"), ensure_ascii=False).encode("utf-8"), 6))
        os.replace(tmp, percorso)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return os.stat(percorso).st_size


def leggi_file(percorso: str) -> dict:
    """The content of a cell file. A file that does not open, is not gzip/JSON, has another version or another cell than
    its name is deleted and ``ValueError`` is raised (the cell is to be built again)."""
    nome = os.path.basename(percorso)
    try:
        with open(percorso, "rb") as f:
            dati = json.loads(gzip.decompress(f.read()).decode("utf-8"))
        if (not isinstance(dati, dict) or dati.get("versione") != VERSIONE
                or nome != f"{dati.get('cella')}.json.gz"):
            raise ValueError("file di cella non valido")
        rete_da_dati(dati)                        # the shape too must be usable
    except (OSError, EOFError, zlib.error, ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError):
        try:                                      # UnicodeDecodeError and gzip.BadGzipFile are subclasses of these
            os.remove(percorso)
        except OSError:
            pass
        raise ValueError("file di cella non valido") from None
    return dati


# -- the cells in use ---------------------------------------------------------------------------------------------

OVERPASS_TIMEOUT_S = 90         # 60 s of the query plus a margin
RISPOSTA_MAX = 32 << 20         # bytes
USER_AGENT = "DriveNow/1 (+https://github.com/lorenzomp7/DriveNow)"
INTERVALLO_OVERPASS_S = 10.0    # s between two requests to Overpass
COSTRUZIONI_ORA = 30            # most requests to Overpass in the last hour
CODA_MAX = 16                   # most cells waiting, for each queue
ERRORI_PER_CELLA = 3            # errors of the same cell, then it is not tried again for an hour
IN_MEMORIA_DEFAULT = 6
MAX_MB_DEFAULT = 500
_FILE = re.compile(r"^(\d{1,4}_\d{1,9})\.json\.gz$")


def _log(testo: str) -> None:
    """Fixed texts and numbers only: never a cell code, a coordinate, an URL or an answer (a code is a position to 2 km)."""
    print("celle: " + testo, file=sys.stderr, flush=True)


def _intero_da_env(environ, nome: str, default: int) -> int:
    try:
        n = int(str(environ.get(nome, "")).strip())
    except ValueError:
        return default
    return n if n > 0 else default


class Sovraccarico(Exception):
    """Overpass (or a source) says to come back later: 429, 503, 504."""

    def __init__(self, attesa: float) -> None:
        super().__init__("sovraccarico")
        self.attesa = attesa


def attesa_da(valore: Optional[str], adesso: float) -> float:
    """Seconds from a ``Retry-After`` (whole seconds or an HTTP date); 60 when missing or not valid; between 1 and 3600."""
    try:
        if valore is None or not str(valore).strip():
            raise ValueError
        testo = str(valore).strip()
        if testo.isdigit():
            secondi = float(int(testo))
        else:
            quando = parsedate_to_datetime(testo)
            if quando.tzinfo is None:                       # a date without a zone is UTC, not the local time
                quando = quando.replace(tzinfo=timezone.utc)
            secondi = quando.timestamp() - adesso
    except (ValueError, TypeError, OverflowError, IndexError):
        secondi = 60.0
    return min(max(secondi, 1.0), 3600.0)


def scarica_http(url: str, dati: Optional[bytes] = None, headers=None, timeout: float = 10.0,
                 max_byte: int = 32 << 20) -> bytes:
    """GET, or POST when ``dati`` is given. 429, 503 and 504 raise ``Sovraccarico``; anything else wrong raises
    ``OSError`` or ``ValueError`` (also an answer above ``max_byte``)."""
    richiesta = urllib.request.Request(url, data=dati, headers=dict(headers or {}))
    try:
        with urllib.request.urlopen(richiesta, timeout=timeout) as r:
            corpo = r.read(max_byte + 1)
    except urllib.error.HTTPError as e:
        if e.code in (429, 503, 504):
            raise Sovraccarico(attesa_da(e.headers.get("Retry-After") if e.headers else None, time.time())) from None
        raise
    if len(corpo) > max_byte:
        raise ValueError("risposta troppo grande")
    return corpo


@dataclass
class MondoCella:
    codice: str
    rete: Network
    abbinatore: Abbinatore
    advisor: Advisor                 # its own, with the windows of the archive and the hooks of the sources (voce 81)
    flotta: FleetDB                  # events and speeds of the sources (voce 81)
    punti: Dict[str, list]           # ``punti(rete)``, to match the events to the roads
    riquadro_dati: Tuple[float, float, float, float]
    autostrade: List[str]
    lock: threading.Lock             # protects ``flotta``: readers are the advisor's hooks, the writer is ``LettoreFonti``


def mondo_da_dati(dati: dict, tempi_fn=None) -> MondoCella:
    """Everything a request needs about a cell, from the content of its file."""
    rete = rete_da_dati(dati)
    advisor = Advisor(rete, windows_fn=tempi_fn or (lambda *_: None))
    advisor.turns = "straight"
    flotta = FleetDB({e.id: e.length for e in rete.edges.values()}, ttl=10.0)
    lock = threading.Lock()

    def con_lock(f):
        def g(*a):
            with lock:
                return f(*a)
        return g

    # the sources' hooks of the advisor, as in sumo_world: events and speeds of ``LettoreFonti`` (voce 81). With no source
    # the flotta is empty and the hooks answer None/False: the advice comes from the lights' windows alone.
    advisor.limit_fn = con_lock(flotta.speed_limit)
    advisor.blocked_fn = con_lock(flotta.blocked)
    advisor.signal_fault_fn = con_lock(flotta.signal_fault)
    advisor.segment_speed_fn = con_lock(flotta.segment_speed)
    return MondoCella(dati["cella"], rete, Abbinatore(rete), advisor, flotta, punti(rete),
                      tuple(dati["riquadro_dati"]), autostrade_valide(dati.get("autostrade", [])), lock)


class Celle:
    """The cells in memory and on disk, and the single worker that builds them (docs/celle.md).

    Requests never wait: ``mondo_per`` reads memory and puts the cell in a queue. One thread (``celle``) does all the
    reading of files and all the requests to Overpass, one at a time. Lock order: ``Guida.lock`` -> ``Celle._lock``;
    neither the network nor the disk is touched while a lock is held."""

    def __init__(self, cartella: Optional[str], tempi_fn=None, max_byte: int = MAX_MB_DEFAULT << 20,
                 in_memoria: int = IN_MEMORIA_DEFAULT, url: str = osm.URL, scarica=scarica_http,
                 orologio=time.monotonic, adesso=time.time) -> None:
        self.cartella, self.tempi_fn = cartella, tempi_fn
        self.max_byte, self.in_memoria = max_byte, in_memoria
        self.url, self.scarica, self.orologio, self.adesso = url, scarica, orologio, adesso
        self.intervallo = INTERVALLO_OVERPASS_S
        self._lock = threading.Lock()
        self._memoria: "OrderedDict[str, MondoCella]" = OrderedDict()
        self._uso_sessione: Dict[str, float] = {}
        self._disco: Dict[str, list] = {}                # code -> [bytes, day of last use, session use]
        self._da_caricare: deque = deque()
        self._da_costruire: deque = deque()
        self._in_coda: set = set()
        self._in_costruzione: set = set()                # cells being built right now: not queued again
        self._da_toccare: set = set()
        self._non_prima: Dict[str, float] = {}
        self._errori_cella: Dict[str, int] = {}
        self._errori_di_fila = 0
        self._pausa_fino = -math.inf
        self._prossima_richiesta = -math.inf
        self._richieste: deque = deque()                 # clock of the requests of the last hour
        self._sveglia = threading.Event()
        self._fermo = threading.Event()
        self._thread: Optional[threading.Thread] = None
        if self.cartella is not None:
            self._avvia_disco()

    @classmethod
    def da_env(cls, data_dir: Optional[str], tempi_fn, environ=None) -> Optional["Celle"]:
        """``None`` unless ``DRIVENOW_CELLE=1``. The folder is ``<data_dir>/celle``; when it cannot be made the cells
        live in memory only."""
        environ = os.environ if environ is None else environ
        if str(environ.get("DRIVENOW_CELLE", "")).strip() != "1":
            return None
        cartella = None
        if data_dir:
            try:
                cartella = os.path.join(os.fspath(data_dir), "celle")
                os.makedirs(cartella, exist_ok=True)
            except OSError:
                cartella = None
        if cartella is None:
            _log("celle solo in memoria")
        return cls(cartella, tempi_fn,
                   max_byte=_intero_da_env(environ, "DRIVENOW_CELLE_MAX_MB", MAX_MB_DEFAULT) << 20,
                   in_memoria=_intero_da_env(environ, "DRIVENOW_CELLE_MEMORIA", IN_MEMORIA_DEFAULT))

    # -- disk ----------------------------------------------------------------------------------------------------

    def _percorso(self, codice: str) -> str:
        return os.path.join(self.cartella, codice + ".json.gz")

    def _avvia_disco(self) -> None:
        try:
            os.makedirs(self.cartella, exist_ok=True)
            voci = list(os.scandir(self.cartella))
        except OSError:
            self.cartella = None
            _log("celle solo in memoria")
            return
        for v in voci:
            try:
                if v.name.endswith(".tmp"):
                    os.remove(v.path)
                    continue
                m = _FILE.match(v.name)
                if m and v.is_file():
                    st = v.stat()
                    self._disco[m.group(1)] = [st.st_size, int(st.st_mtime // 86400), None]
            except OSError:
                continue
        for codice in self._da_togliere(None):
            self._cancella(codice)

    def spazio_byte(self) -> int:
        with self._lock:
            return sum(v[0] for v in self._disco.values())

    def _da_togliere(self, esclusa: Optional[str]) -> List[str]:
        """The cells to delete from the disk to come back under the cap, least used first; they are already out of
        ``_disco``. Never the one just written, never the last file (a single file larger than the cap stays)."""
        scelte = []
        with self._lock:
            while sum(v[0] for v in self._disco.values()) > self.max_byte and len(self._disco) >= 2:
                candidate = [c for c in self._disco if c != esclusa]
                if not candidate:
                    break
                c = min(candidate, key=lambda k: (self._disco[k][1], self._disco[k][2] if self._disco[k][2] is not None
                                                  else -math.inf, k))
                del self._disco[c]
                scelte.append(c)
        return scelte

    def _cancella(self, codice: str) -> None:
        try:
            os.remove(self._percorso(codice))
        except OSError:
            pass

    def _oggi(self) -> int:
        return int(self.adesso() // 86400)

    # -- what a request does -------------------------------------------------------------------------------------

    def _accoda(self, codice: str) -> None:
        """Under ``_lock``."""
        if codice in self._in_coda or codice in self._in_costruzione or self._non_prima.get(codice, -math.inf) > self.orologio():
            return
        coda = self._da_caricare if codice in self._disco else self._da_costruire
        if len(coda) >= CODA_MAX:
            self._in_coda.discard(coda.popleft())      # the oldest request is lost: whoever drives asks again
        coda.append(codice)
        self._in_coda.add(codice)
        self._sveglia.set()

    def mondo_per(self, lat: float, lon: float) -> Optional[MondoCella]:
        """The cell of the point if it is ready, else ``None`` (and the cell is queued). Memory only: never waits."""
        c = codice_cella(lat, lon)
        with self._lock:
            m = self._memoria.get(c)
            if m is not None:
                self._usa(c)
                return m
            self._accoda(c)
            for c2 in celle_intorno(lat, lon, 200.0)[1:]:
                m2 = self._memoria.get(c2)
                if m2 is None:
                    continue
                s, o, n, e = riquadro_dati(c2, 100.0)
                if s <= lat <= n and o <= lon <= e:
                    self._usa(c2)
                    return m2
            return None

    def _usa(self, codice: str) -> None:
        """Under ``_lock``."""
        self._memoria.move_to_end(codice)
        self._uso_sessione[codice] = self.orologio()
        voce = self._disco.get(codice)
        if voce is not None:
            voce[2] = self._uso_sessione[codice]
            if voce[1] < self._oggi():
                self._da_toccare.add(codice)

    def trova(self, nodo: str, accesso: str) -> Tuple[Optional[Node], Optional[Edge]]:
        """The node and the road with these ids in the cells in memory (the most recently used first)."""
        with self._lock:
            mondi = list(reversed(self._memoria.values()))
        for m in mondi:
            n, e = m.rete.nodes.get(nodo), m.rete.edges.get(accesso)
            if n is not None and e is not None:
                return n, e
        return None, None

    def pronte(self) -> List[MondoCella]:
        with self._lock:
            return list(self._memoria.values())

    def n_pronte(self) -> int:
        with self._lock:
            return len(self._memoria)

    # -- the worker ----------------------------------------------------------------------------------------------

    def lavora_una_volta(self) -> bool:
        """One item of the queue (a file to read before a cell to build). True when it did something."""
        lavoro = self._tocca_file()
        with self._lock:
            ora = self.orologio()
            for c in [c for c, t in self._non_prima.items() if t <= ora]:
                del self._non_prima[c]                  # the ban is over: the dictionary does not grow for ever
            codice, da_costruire = None, False
            if self._da_caricare:
                codice = self._da_caricare.popleft()
            elif self._da_costruire and ora >= self._pausa_fino and ora >= self._prossima_richiesta:
                while self._richieste and ora - self._richieste[0] >= 3600.0:
                    self._richieste.popleft()
                if len(self._richieste) < COSTRUZIONI_ORA:
                    codice, da_costruire = self._da_costruire.popleft(), True
                    self._richieste.append(ora)
            if codice is None:
                return lavoro
            self._in_coda.discard(codice)
            if da_costruire:
                self._in_costruzione.add(codice)
        if da_costruire:
            try:
                self._costruisci(codice)
            finally:
                with self._lock:
                    self._in_costruzione.discard(codice)
        else:
            self._carica(codice)
        return True

    def _tocca_file(self) -> bool:
        """Mark the day of use of the files used today (once a day for each cell)."""
        with self._lock:
            codici, self._da_toccare = list(self._da_toccare), set()
        oggi = self._oggi()
        for c in codici:
            try:
                os.utime(self._percorso(c), (oggi * 86400.0, oggi * 86400.0))
                with self._lock:
                    if c in self._disco:
                        self._disco[c][1] = oggi
            except OSError:
                pass
        return bool(codici)

    def _carica(self, codice: str) -> None:
        try:
            dati = leggi_file(self._percorso(codice))
            mondo = mondo_da_dati(dati, self.tempi_fn)
        except ValueError:
            _log("file di cella non valido, sara' ricostruita")
            with self._lock:
                self._disco.pop(codice, None)
                self._accoda(codice)
            return
        with self._lock:
            self._metti_in_memoria(mondo)

    def _metti_in_memoria(self, mondo: MondoCella) -> None:
        """Under ``_lock``."""
        self._memoria[mondo.codice] = mondo
        self._memoria.move_to_end(mondo.codice)
        self._uso_sessione[mondo.codice] = self.orologio()
        voce = self._disco.get(mondo.codice)
        if voce is not None:
            voce[2] = self._uso_sessione[mondo.codice]
            if voce[1] < self._oggi():
                self._da_toccare.add(mondo.codice)
        while len(self._memoria) > self.in_memoria:
            vecchia, _ = self._memoria.popitem(last=False)
            self._uso_sessione.pop(vecchia, None)

    def _costruisci(self, codice: str) -> None:
        corpo = urllib.parse.urlencode({"data": osm.query_rete(riquadro_dati(codice))}).encode("ascii")
        intestazioni = {"Content-Type": "application/x-www-form-urlencoded", "User-Agent": USER_AGENT,
                        "Accept-Encoding": "identity"}
        try:
            try:
                grezzo = self.scarica(self.url, dati=corpo, headers=intestazioni, timeout=OVERPASS_TIMEOUT_S,
                                      max_byte=RISPOSTA_MAX)
            finally:
                with self._lock:
                    self._prossima_richiesta = self.orologio() + self.intervallo
            dati = costruisci(codice, json.loads(grezzo.decode("utf-8")), self.adesso())
            mondo = mondo_da_dati(dati, self.tempi_fn)
        except Sovraccarico as e:
            _log(f"Overpass occupato, attesa {int(e.attesa)} s")
            with self._lock:
                self._pausa_fino = self.orologio() + e.attesa
                if codice not in self._in_coda:
                    self._da_costruire.appendleft(codice)
                    self._in_coda.add(codice)
            return
        except (OSError, ValueError, UnicodeDecodeError, KeyError, TypeError, AttributeError):
            self._errore(codice)
            return
        except Exception:                         # HTTPException/IncompleteRead, RecursionError of json: same as any error
            self._errore(codice)
            return
        byte = None
        if self.cartella is not None:
            try:
                byte = scrivi_file(self._percorso(codice), dati)
                oggi = self._oggi()
                os.utime(self._percorso(codice), (oggi * 86400.0, oggi * 86400.0))
            except OSError:
                _log("cella non scritta su disco")
                byte = None
        with self._lock:
            self._errori_di_fila = 0
            self._errori_cella.pop(codice, None)
            if byte is not None:
                self._disco[codice] = [byte, self._oggi(), None]
            self._metti_in_memoria(mondo)
        _log(f"costruita ({len(dati['strade'])} strade, {sum(1 for n in dati['nodi'] if n[3] == 'signal')} semafori)")
        for vecchia in self._da_togliere(codice):
            self._cancella(vecchia)

    def _errore(self, codice: str) -> None:
        _log("errore di Overpass")
        with self._lock:
            self._errori_di_fila += 1
            self._pausa_fino = self.orologio() + min(60.0 * 2 ** (self._errori_di_fila - 1), 3600.0)
            self._errori_cella[codice] = self._errori_cella.get(codice, 0) + 1
            if self._errori_cella[codice] >= ERRORI_PER_CELLA:
                self._errori_cella.pop(codice, None)
                self._non_prima[codice] = self.orologio() + 3600.0
            elif codice not in self._in_coda:
                if len(self._da_costruire) >= CODA_MAX:
                    self._in_coda.discard(self._da_costruire.popleft())
                self._da_costruire.append(codice)
                self._in_coda.add(codice)

    # -- the thread ----------------------------------------------------------------------------------------------

    def avvia_thread(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._ciclo, name="celle", daemon=True)
        self._thread.start()

    def _ciclo(self) -> None:
        while not self._fermo.is_set():
            try:
                lavorato = self.lavora_una_volta()
            except Exception:                     # the thread never dies
                _log("errore inatteso")
                lavorato = False
            if not lavorato:
                self._sveglia.wait(1.0)
                self._sveglia.clear()

    def ferma(self) -> None:
        self._fermo.set()
        self._sveglia.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None
