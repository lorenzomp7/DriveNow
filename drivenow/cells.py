"""Cells of about 2 x 2 km (voce 76): the road network around a driver outside the base network, built from OpenStreetMap.

The cell code is computed with whole micro-degrees, so the edges are exact: rows of 0.018 degrees of latitude (about
2.0 km) counted from -90, columns of ``0.018 / cos(latitude of the row centre)`` degrees of longitude counted from
-180. The south and west edges belong to the cell, the north and east ones to the neighbour. Standard library only.

A code is a position to 2 km: it never goes in a log (privacy, voce 80).
"""

from __future__ import annotations

import math
import re
from typing import List, Tuple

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
