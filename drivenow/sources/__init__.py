"""Adapters for public and commercial traffic data, one per format.

Each turns a source's answer into what the fleet database (fleet.py) keeps:
speeds per edge, travel times, and road events (road_events.py). The catalogue
of the sources found, and which adapter reads each, is data/traffic_sources.json.

    datex2.py           DATEX II v2/v3: most European road authorities
    autobahn.py         Germany's motorways (Autobahn GmbH API)
    hamburg_traffic.py  Hamburg's traffic state on every road (WFS)
    digitraffic.py      Finland (Fintraffic Digitraffic)
    torino.py           Turin, Italy (5T)
    wzdx.py             US work zones (WZDx) and USDOT's feed registry
    here.py             HERE Traffic API v7 (key)
    osm.py              OpenStreetMap via Overpass: lights, limits, roadworks
    ../traffic_sources  TomTom Traffic Flow (key) and Waze for Cities jams (partners)
    ../hamburg/live.py  Hamburg's traffic lights and loop detectors, live (MQTT)

REGISTRO: which sources the server reads by itself, for which zone (voce 81, docs/fonti.md).
"""

from dataclasses import dataclass
from typing import List, Tuple

from ..traffic_sources import TomTomFlow, WazeJams, edges_along  # noqa: F401


@dataclass(frozen=True)
class Fonte:
    nome: str                                    # stable name, used as the ``source`` of the events
    modulo: str                                  # module in drivenow.sources
    riquadro: Tuple[float, float, float, float]  # (south, west, north, east), degrees
    licenza: str
    attribuzione: str                            # text shown in the Guida page
    ritmo: float                                 # s between two readings
    automatica: bool = True                      # False: never chosen by ``fonti_per_riquadro``


_HAMBURG = (53.39, 9.73, 53.74, 10.33)
_DL_DE = "Datenlizenz Deutschland – Namensnennung – 2.0"
_BVM = "Freie und Hansestadt Hamburg, Behörde für Verkehr und Mobilitätswende"

# Free sources without a key only. TomTom and Waze (key or partner agreement) and Mobilithek (certificate) are not here; HERE
# (key, commercial) is listed to say it is out: ``automatica=False``. Licences marked "licenza da verificare" could not be
# read on the provider's page when this was written: the attribution is shown all the same.
REGISTRO: Tuple[Fonte, ...] = (
    Fonte("torino", "torino", (44.85, 7.35, 45.30, 8.00), "licenza da verificare (open data 5T)",
          "5T S.r.l., Torino — opendata.5t.torino.it", 300),
    Fonte("digitraffic", "digitraffic", (59.45, 19.00, 70.10, 31.60), "CC BY 4.0",
          "Fintraffic / digitraffic.fi, CC BY 4.0", 300),
    Fonte("autobahn", "autobahn", (47.27, 5.87, 55.06, 15.04), "licenza da verificare",
          "Die Autobahn GmbH des Bundes — verkehr.autobahn.de", 600),
    Fonte("hamburg-polizei", "hamburg_police", _HAMBURG, _DL_DE,
          "Freie und Hansestadt Hamburg, Polizei Hamburg", 300),
    Fonte("hamburg-baustellen", "hamburg_roadworks", _HAMBURG, _DL_DE, _BVM, 3600),
    Fonte("hamburg-verkehrslage", "hamburg_traffic", _HAMBURG, _DL_DE + " (licenza da verificare)", _BVM, 300),
    Fonte("ndw", "datex2", (50.75, 3.35, 53.56, 7.23), "licenza da verificare",
          "Nationaal Dataportaal Wegverkeer (NDW)", 300),
    Fonte("here", "here", (-90.0, -180.0, 90.0, 180.0), "commerciale, serve una chiave", "HERE", 300, automatica=False),
)


def fonti_per_riquadro(riquadro) -> List[Fonte]:
    """The automatic sources whose box meets ``riquadro`` (south, west, north, east), in the order of ``REGISTRO``."""
    s, o, n, e = riquadro
    return [f for f in REGISTRO if f.automatica and f.riquadro[0] <= n and s <= f.riquadro[2]
            and f.riquadro[1] <= e and o <= f.riquadro[3]]
