"""Public derived data (voce 86): ``GET /api/dati/semafori`` and ``GET /api/dati/traffico``. Standard library only.

Anyone can read them, no key (decision of 18/12/2026): only a cache of 60 s, a ceiling per address and a limit on the size of the
box. They answer with what the server has *derived* and nothing else: the green windows of the lights (``signal_store``) and
the average speed per road (table ``traffico`` of ``trip_store``). Never a raw point, a trip id, a user or a pseudonym; dates are
days only, coordinates are those of the infrastructure (light nodes, road shapes) with 5 decimals. Unknown stays unknown: a light
without a profile has ``verde: null`` (a light learned from trips with no profile is left out) and a road with fewer than 5 passages is not in the answer. Format: docs/api-dati.md.
"""

from __future__ import annotations

import datetime
import ipaddress
import json
import math
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs

from .matching import Proiezione
from .signal_store import EPOCA_GIORNO
from .trip_store import LimiteMinuto

BBOX_LATO_MAX_KM = 5.0
CACHE_S = 60.0
CACHE_VOCI_MAX = 256
RICHIESTE_MINUTO = 30
PASSAGGI_MIN = 5
DECIMALI = 5
GRIGLIA = 0.001
KM_PER_GRADO = 111.32
VERSIONE = 1
ATTRIBUZIONE_MAPPA = "Mappa: © OpenStreetMap, ODbL"
ATTRIBUZIONE_SEMAFORI = "Semafori: Freie und Hansestadt Hamburg, LSBG, dl-de/by-2-0"

MSG_MANCA = "manca il parametro bbox=ovest,sud,est,nord (gradi decimali, WGS84)"
MSG_MALFORMATO = "bbox non valido: servono 4 numeri ovest,sud,est,nord con ovest < est e sud < nord"
MSG_NO_ARCHIVIO = "dati non disponibili su questo server: manca l'archivio"


class BboxNonValido(ValueError):
    """``args[0]`` is the message for the user."""


def _km(x: float) -> str:
    """One decimal; more only when it would round a box that is too large to «5,0» (the limit itself)."""
    for d in range(1, 7):
        testo = f"{x:.{d}f}"
        if x <= BBOX_LATO_MAX_KM or float(testo) > BBOX_LATO_MAX_KM:
            return testo.replace(".", ",")
    return testo.replace(".", ",")


def leggi_bbox(query: str) -> Tuple[float, float, float, float]:
    """(west, south, east, north) from ``bbox=...`` snapped outwards to the 0.001 degree grid (the box can only grow).
    ``BboxNonValido`` when it is missing, repeated, malformed or larger than 5 km a side (measured on the box asked for)."""
    try:
        campi = parse_qs(query, max_num_fields=5)
    except ValueError:
        raise BboxNonValido(MSG_MALFORMATO)
    valori = campi.get("bbox", [])
    if len(valori) != 1:
        raise BboxNonValido(MSG_MANCA)
    parti = valori[0].split(",")
    try:
        if len(parti) != 4:
            raise ValueError
        ovest, sud, est, nord = (float(p) for p in parti)
    except ValueError:
        raise BboxNonValido(MSG_MALFORMATO)
    if not all(math.isfinite(x) for x in (ovest, sud, est, nord)):
        raise BboxNonValido(MSG_MALFORMATO)
    if not (-180 <= ovest < est <= 180 and -90 <= sud < nord <= 90):
        raise BboxNonValido(MSG_MALFORMATO)
    ns = (nord - sud) * KM_PER_GRADO
    eo = (est - ovest) * KM_PER_GRADO * math.cos(math.radians((sud + nord) / 2))
    if ns > BBOX_LATO_MAX_KM or eo > BBOX_LATO_MAX_KM:
        raise BboxNonValido(f"riquadro troppo grande: {_km(eo)} x {_km(ns)} km, al massimo {BBOX_LATO_MAX_KM:g} km per lato")

    def giu(x: float) -> float:
        return round(math.floor(round(x / GRIGLIA, 6)) * GRIGLIA, 3)

    def su(x: float) -> float:
        return round(math.ceil(round(x / GRIGLIA, 6)) * GRIGLIA, 3)

    return giu(ovest), giu(sud), su(est), su(nord)


_PROXY = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
                                                 "fc00::/7", "fe80::/10"))      # (loopback is tested apart)


def ip_cliente(indirizzo: str, inoltrato: Optional[str]) -> str:
    """The address the ceiling is counted on. The last entry of X-Forwarded-For counts only when the connection comes from a
    private or loopback address (our own proxy): from a public client the header is not trusted. IPv6 is grouped by /64."""
    def normale(testo: str):
        ip = ipaddress.ip_address(testo.strip())
        return ip.ipv4_mapped if getattr(ip, "ipv4_mapped", None) else ip

    try:
        diretto = normale(indirizzo)
    except ValueError:
        return str(indirizzo)
    scelto = diretto
    if inoltrato and (diretto.is_loopback or any(diretto in n for n in _PROXY if n.version == diretto.version)):
        try:
            scelto = normale(inoltrato.split(",")[-1])
        except ValueError:
            pass
    if scelto.version == 6:
        return str(ipaddress.ip_network((scelto, 64), strict=False))
    return str(scelto)


def affidabilita_semaforo(classi, cicli: int, cicli_min: int) -> str:
    """nessuna (no profile), bassa (a profile but no second "certain"), media (some second certain, fewer than
    ``3 * cicli_min`` cycles), alta (some second certain and at least ``3 * cicli_min`` cycles: 30 with the default 10)."""
    if classi is None:
        return "nessuna"
    if not any(c == "certain" for _, _, c in classi):
        return "bassa"
    return "alta" if cicli >= 3 * cicli_min else "media"


def classe_cicli(cicli: int, cicli_min: int) -> str:
    """The number of cycles is never published exactly: «10-29» (``cicli_min`` to ``3 * cicli_min - 1``) or «30+»."""
    return f"{3 * cicli_min}+" if cicli >= 3 * cicli_min else f"{cicli_min}-{3 * cicli_min - 1}"


def classe_passaggi(n: int) -> str:
    """The number of passages is never published exactly: «5-9», «10-29» or «30+»."""
    return "30+" if n >= 30 else "10-29" if n >= 10 else f"{PASSAGGI_MIN}-9"


def affidabilita_tratto(n: int, giorni_fa: int, eta_max: int) -> str:
    """bassa below 10 passages, media below 30, alta from 30; always bassa when the last update is older than ``eta_max`` days."""
    if giorni_fa > eta_max or n < 10:
        return "bassa"
    return "media" if n < 30 else "alta"


def _data(giorno: int) -> str:
    return datetime.date.fromordinal(giorno + EPOCA_GIORNO).isoformat()


def _json(oggetto) -> bytes:
    return json.dumps(oggetto, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


class DatiRicavati:
    def __init__(self, net, semafori, viaggi, now: Callable[[], float] = time.time,
                 orologio: Callable[[], float] = time.monotonic, limite: Optional[LimiteMinuto] = None) -> None:
        """``semafori``: SignalStore or None; ``viaggi``: ArchivioViaggi or None (only its derived table is read).
        ``now``: the wall clock (bands, dates); ``orologio``: monotonic, for the cache."""
        self.net, self.semafori, self.viaggi, self.now, self.orologio = net, semafori, viaggi, now, orologio
        self.limite = limite or LimiteMinuto(RICHIESTE_MINUTO, now=now, quando_pieno="sfratta")
        self._lock = threading.Lock()                       # only for the dictionaries below: never held while calling an archive
        self._cache: Dict[tuple, Tuple[float, bytes]] = {}
        self._istantanee: Dict[tuple, tuple] = {}           # (fascia, tipo_giorno) -> (giorno locale, t della lettura, righe)
        self._forme_lock = threading.Lock()
        self._forme: Optional[Dict[str, tuple]] = None

    # -- the answer ------------------------------------------------------------------------------------

    def rispondi(self, tipo: str, query: str, ip: str) -> Tuple[int, bytes, Dict[str, str]]:
        """(status, body, headers) for ``semafori`` or ``traffico``. Order: ceiling, box, availability, cache."""
        attesa = self.limite.consenti(ip)
        if attesa is not None:
            return self._errore(429, f"troppe richieste: al massimo {RICHIESTE_MINUTO} al minuto per indirizzo, "
                                     f"riprova tra {attesa} s", {"Retry-After": str(attesa)})
        try:
            bbox = leggi_bbox(query)
        except BboxNonValido as e:
            return self._errore(400, e.args[0])
        if (self.semafori is None or (tipo == "traffico" and (self.viaggi is None or not getattr(self.net, "geo", None)))
                or tipo not in ("semafori", "traffico")):
            return self._errore(503, MSG_NO_ARCHIVIO)
        chiave = (tipo,) + bbox
        adesso = self.orologio()
        with self._lock:
            voce = self._cache.get(chiave)
        if voce is not None and adesso < voce[0]:
            return 200, voce[1], self._intestazioni_200()
        t = self.now()                                       # read once: header and profiles share band and ``calcolato``
        corpo = self._semafori(bbox, t) if tipo == "semafori" else self._traffico(bbox, t)
        with self._lock:
            if len(self._cache) >= CACHE_VOCI_MAX:
                for k in [k for k, (scade, _) in self._cache.items() if scade <= adesso]:
                    del self._cache[k]
                while len(self._cache) >= CACHE_VOCI_MAX:
                    del self._cache[next(iter(self._cache))]          # the oldest
            self._cache.pop(chiave, None)
            self._cache[chiave] = (adesso + CACHE_S, corpo)
        return 200, corpo, self._intestazioni_200()

    @staticmethod
    def _intestazioni_200() -> Dict[str, str]:
        return {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "public, max-age=60",
                "Access-Control-Allow-Origin": "*"}

    @staticmethod
    def _errore(codice: int, messaggio: str, extra: Optional[Dict[str, str]] = None):
        h = {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store",
             "Access-Control-Allow-Origin": "*"}
        h.update(extra or {})
        return codice, _json({"errore": messaggio}), h

    def _testa(self, bbox, attribuzione: List[str], t: float) -> dict:
        fascia, tipo_giorno, _, _ = self.semafori.classifica(t)
        return {"versione": VERSIONE, "bbox": list(bbox), "calcolato": int(t),
                "fuso": getattr(self.semafori.tz, "key", str(self.semafori.tz)), "fascia": fascia,
                "tipo_giorno": tipo_giorno, "attribuzione": attribuzione}

    # -- lights ----------------------------------------------------------------------------------------

    def _semafori(self, bbox, t: float) -> bytes:
        ovest, sud, est, nord = bbox
        corpo = self._testa(bbox, [ATTRIBUZIONE_SEMAFORI, ATTRIBUZIONE_MAPPA], t)
        semafori = []
        for s in self.semafori.profili(ovest, sud, est, nord, t):
            accessi = []
            for a in sorted(s["accessi"], key=lambda a: (a["accesso"], a["verso"])):
                classi = a["classi"]
                if classi is None and a["fonte"] == "auto":
                    continue          # learned from a few trips: it could be one person's drive, so nothing is published
                accessi.append({
                    "accesso": a["accesso"], "verso": a["verso"] or None,
                    "ciclo_s": None if classi is None else a["ciclo"],
                    "verde": None if classi is None else [[int(i), int(f), "certo" if c == "certain" else "probabile"]
                                                           for i, f, c in classi],
                    "cicli_classe": None if classi is None else classe_cicli(a["cicli"], self.semafori.cicli_min),
                    "fonte": a["fonte"], "aggiornato": _data(a["giorno"]),
                    "affidabilita": affidabilita_semaforo(classi, a["cicli"], self.semafori.cicli_min)})
            semafori.append({"id": s["id"], "lat": round(s["lat"], DECIMALI), "lon": round(s["lon"], DECIMALI),
                             "accessi": accessi})
        corpo["semafori"] = semafori
        return _json(corpo)

    # -- roads -----------------------------------------------------------------------------------------

    def _forme_rete(self) -> Dict[str, tuple]:
        """Shapes of the network in lon/lat (5 decimals) with their rectangle, computed once."""
        with self._forme_lock:
            if self._forme is None:
                proj = Proiezione(self.net.geo)
                forme = {}
                for e in self.net.edges.values():
                    forma = [[round(lon, DECIMALI), round(lat, DECIMALI)] for lon, lat in (proj.lonlat(x, y) for x, y in e.shape)]
                    lons, lats = [p[0] for p in forma], [p[1] for p in forma]
                    forme[e.id] = (min(lons), min(lats), max(lons), max(lats), forma)
                self._forme = forme
            return self._forme

    def _righe_traffico(self, fascia: str, tipo_giorno: str, giorno: int, t: float) -> list:
        """The derived rows, a copy renewed at most once a local day (the day changes, or 24 h since the last reading): the
        difference between two readings is then a whole day of passages, never a single one."""
        k = (fascia, tipo_giorno)
        with self._lock:
            i = self._istantanee.get(k)
        if i is not None and i[0] == giorno and 0 <= t - i[1] < 86400.0:
            return i[2]
        righe = self.viaggi.traffico_ricavato(fascia, tipo_giorno, PASSAGGI_MIN)
        with self._lock:
            self._istantanee[k] = (giorno, t, righe)
        return righe

    def _traffico(self, bbox, t: float) -> bytes:
        ovest, sud, est, nord = bbox
        corpo = self._testa(bbox, [ATTRIBUZIONE_MAPPA], t)
        forme = self._forme_rete()
        oggi = self.semafori.classifica(t)[2]
        tratti = []
        for tratto, n, somma_m, somma_s, aggiornato in self._righe_traffico(corpo["fascia"], corpo["tipo_giorno"], oggi, t):
            f = forme.get(tratto)
            if f is None or somma_s <= 0 or n < PASSAGGI_MIN:
                continue
            if f[2] < ovest or f[0] > est or f[3] < sud or f[1] > nord:
                continue
            tratti.append({"id": tratto, "forma": f[4], "velocita_media_kmh": round(somma_m / somma_s * 3.6, 1),
                           "passaggi_classe": classe_passaggi(n), "aggiornato": _data(aggiornato),
                           "affidabilita": affidabilita_tratto(n, oggi - aggiornato, self.semafori.eta_max_giorni)})
        tratti.sort(key=lambda t: t["id"])
        corpo["tratti"] = tratti
        return _json(corpo)
