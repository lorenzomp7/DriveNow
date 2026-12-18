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
