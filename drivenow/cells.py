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
import time
from typing import Dict, List, Optional, Tuple

from .matching import Proiezione
from .network import BORDER, PRIORITY, ROUNDABOUT, SIGNAL, Edge, Network, Node, _link_turns
from .sources import osm

LAT_PASSO_U = 18_000        # micro-degrees of latitude of a row (0.018 degrees, about 2.00 km)
MARGINE_M = 300.0           # m: the data of a cell reach this far beyond its edges, so that roads stay whole
_MU = 1_000_000
_RIGHE = 10_000             # rows from -90 to 90 (the last one is a little taller)
_CODICE = re.compile(r"^(\d{1,4})_(\d{1,9})$")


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
    m = _CODICE.match(codice) if isinstance(codice, str) else None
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
    """The box of the cell widened by ``margine_m`` on every side."""
    sud, ovest, nord, est = riquadro(codice)
    dlat = margine_m / 111320.0
    dlon = margine_m / (111320.0 * math.cos(math.radians((sud + nord) / 2)))
    return sud - dlat, ovest - dlon, nord + dlat, est + dlon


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
                r = r.replace(" ", "")
                if r:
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
            "nodi": elenco, "strade": strade, "autostrade": sorted(autostrade)}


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
    except (OSError, EOFError, ValueError, KeyError, TypeError, AttributeError, UnicodeDecodeError):
        try:
            os.remove(percorso)
        except OSError:
            pass
        raise ValueError("file di cella non valido") from None
    return dati
