"""Hamburg's automatic traffic volume recording (AVME): counts from the cameras at the traffic lights.

Around 1,100 thermal cameras at about 220 signalised junctions (second phase: 205 more) count the
vehicles inside the camera: only anonymous counts leave it, no people or number plates. The counts are on
the city's Urban Data Platform, a SensorThings (OGC v1.1) service, as datastreams of 15 minutes, 1 hour,
1 day and 1 week, and also over MQTT (iot.hamburg.de, topic ``v1.1/Datastreams(<id>)/Observations``).

Licence: Datenlizenz Deutschland Namensnennung 2.0 (https://www.govdata.de/dl-de/by-2-0), "Freie und
Hansestadt Hamburg, Behörde für Verkehr und Mobilitätswende" (the name of the provider is to be checked
on the metadata of the service).

NOT checked against the live service: from the development environment iot.hamburg.de is not reachable.
Every name below marked "da verificare dal vivo" (service, layer, properties, the position of a station)
is written to the SensorThings standard and to the description of the project, not read from an answer.
``LAYER_15MIN`` is None on purpose: with no layer, only the service is filtered and ``layers(rows)`` lists
the layer names found, so the exact name of the 15-minute layer can be read from the first answer.

Optional source: the server does not import this module. It is used by the Hamburg experiments
(``tools/hamburg_build.py --demand avme``, ``drivenow/hamburg/world.py``). Standard library only; the HTTP
call is injectable (``fetch``) as in ``drivenow/traffic_sources.py``.
"""

from __future__ import annotations

import base64
import copy
import datetime as _dt
import gzip
import json
import math
import random
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from collections import Counter
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from ..hamburg.live import LiveFeed, _epoch, parse_observation
from ..traffic_sources import Points, _dist_to_segment, _http_json, _xy

# da verificare dal vivo: all of this
STA = "https://iot.hamburg.de/v1.1/"
MQTT_HOST = "iot.hamburg.de"
MQTT_PATH = "/mqtt"
SERVICE_NAME = "HH_STA_Automated Traffic Volume Recording"
LAYER_15MIN: Optional[str] = None      # da verificare dal vivo: the exact name of the 15-minute layer
LICENSE = ("Datenlizenz Deutschland Namensnennung 2.0 (dl-de/by-2-0, https://www.govdata.de/dl-de/by-2-0), "
           "Freie und Hansestadt Hamburg, Behörde für Verkehr und Mobilitätswende")
MAX_PAGES = 50
Count = Tuple[float, float, int]       # start, end (Unix s), vehicles


# -- the datastreams and where their stations are ----------------------------------------------------------------------

def _quote(s: str) -> str:
    return urllib.parse.quote(s, safe="/(),'$=;:")


def datastreams_url(service: str = SERVICE_NAME, layer: Optional[str] = LAYER_15MIN, top: int = 1000) -> str:
    """The datastreams of ``service`` (and ``layer`` if given), with the position of their station.

    ``Thing/Locations`` carries it; the first observation's ``FeatureOfInterest`` is the second place to
    look (da verificare dal vivo which one the service fills in).
    """
    flt = f"properties/serviceName eq '{service}'"
    if layer:
        flt += f" and properties/layerName eq '{layer}'"
    return (STA + "Datastreams?" + "&".join(f"{k}={_quote(v)}" for k, v in (
        ("$filter", flt), ("$expand", "Thing/Locations,Observations($top=1;$expand=FeatureOfInterest)"),
        ("$top", str(top)))))


def _point(geo) -> Optional[Tuple[float, float]]:
    """(lon, lat) of a GeoJSON Point, a Feature holding one, or None."""
    if not isinstance(geo, dict):
        return None
    if geo.get("type") == "Feature":
        geo = geo.get("geometry")
        if not isinstance(geo, dict):
            return None
    c = geo.get("coordinates")
    if geo.get("type") == "Point" and isinstance(c, list) and len(c) >= 2 \
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in c[:2]):
        return float(c[0]), float(c[1])
    return None


def _position(ds: dict) -> Optional[Tuple[float, float]]:
    for loc in (ds.get("Thing") or {}).get("Locations") or []:
        p = _point(loc.get("location"))
        if p:
            return p
    for ob in ds.get("Observations") or []:
        p = _point(((ob or {}).get("FeatureOfInterest") or {}).get("feature"))
        if p:
            return p
    return None


def _rows(data) -> List[dict]:
    """The rows (dicts) of ``value`` of one answer page; a page or a row of another type is left out."""
    value = data.get("value") if isinstance(data, dict) else None
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def parse_datastreams(data: dict, service: str = SERVICE_NAME, layer: Optional[str] = LAYER_15MIN) -> List[dict]:
    """The datastreams of one answer page that belong to ``service`` (and ``layer`` if given)."""
    out = []
    for d in _rows(data):
        props = d.get("properties")
        props = props if isinstance(props, dict) else {}
        if props.get("serviceName") != service or (layer and props.get("layerName") != layer):
            continue
        pos = _position(d)
        out.append({"id": d.get("@iot.id"), "name": d.get("name"), "service": props.get("serviceName"),
                    "layer": props.get("layerName"), "lon": pos[0] if pos else None, "lat": pos[1] if pos else None})
    return out


def _next_link(page) -> Optional[str]:
    """``@iot.nextLink`` of a page, only if it points at the service (``STA``): any other link (another host,
    ``file:``, plain http) stops the paging with a warning, no exception."""
    link = page.get("@iot.nextLink") if isinstance(page, dict) else None
    if not link:
        return None
    if not isinstance(link, str) or not link.startswith(STA):
        print("[hamburg_avme] @iot.nextLink fuori dal servizio, non lo seguo:", repr(link)[:80], file=sys.stderr)
        return None
    return link


def read_datastreams(service: str = SERVICE_NAME, layer: Optional[str] = LAYER_15MIN,
                     bbox: Optional[Tuple[float, float, float, float]] = None,
                     fetch: Callable[[str], dict] = _http_json, max_pages: int = MAX_PAGES) -> List[dict]:
    """All the datastreams, following ``@iot.nextLink`` (at most ``max_pages`` pages). ``bbox`` =
    (lon_min, lat_min, lon_max, lat_max) keeps the stations inside it (filtered here, not by the server)."""
    rows: List[dict] = []
    url: Optional[str] = datastreams_url(service, layer)
    for _ in range(max_pages):
        if not url:
            break
        page = fetch(url)
        rows += parse_datastreams(page, service, layer)
        url = _next_link(page)
    if bbox:
        lo1, la1, lo2, la2 = bbox
        rows = [r for r in rows if r["lon"] is not None and lo1 <= r["lon"] <= lo2 and la1 <= r["lat"] <= la2]
    return rows


def layers(rows: Iterable[dict]) -> List[str]:
    """The layer names found: to read the exact name of the 15-minute layer."""
    return sorted({r["layer"] for r in rows if r.get("layer")})


def stations(rows: Iterable[dict]) -> List[dict]:
    """(id, lon, lat) of the datastreams whose station position is known."""
    return [{"id": r["id"], "lon": r["lon"], "lat": r["lat"]} for r in rows
            if r.get("lon") is not None and r.get("lat") is not None]


# -- the counts, over REST and MQTT ------------------------------------------------------------------------------------

def _iso(t: float) -> str:
    return _dt.datetime.fromtimestamp(t, _dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def counts_url(ds: int, t0: float, t1: float, top: int = 1000) -> str:
    flt = f"phenomenonTime ge {_iso(t0)} and phenomenonTime lt {_iso(t1)}"
    return (STA + f"Datastreams({ds})/Observations?" + "&".join(f"{k}={_quote(v)}" for k, v in (
        ("$filter", flt), ("$orderby", "phenomenonTime asc"), ("$top", str(top)))))


def _span(phenomenon_time) -> Optional[Tuple[float, float]]:
    try:
        a, _, b = str(phenomenon_time).partition("/")
        s, e = _epoch(a), _epoch(b)
    except ValueError:
        return None
    return (s, e) if s is not None and e is not None and e > s else None


def _vehicles(result) -> Optional[int]:
    if isinstance(result, bool) or not isinstance(result, (int, float)) or not math.isfinite(result) or result < 0:
        return None
    return int(round(result))


def parse_counts(data: dict) -> List[Count]:
    """[(start, end, vehicles)] of one answer; an observation without an interval or a numeric result is left out."""
    out = []
    for o in _rows(data):
        span, n = _span(o.get("phenomenonTime")), _vehicles(o.get("result"))
        if span is not None and n is not None:
            out.append((span[0], span[1], n))
    return out


def read_counts_raw(ds: int, t0: float, t1: float, fetch: Callable[[str], dict] = _http_json,
                    max_pages: int = MAX_PAGES) -> List[dict]:
    pages: List[dict] = []
    url: Optional[str] = counts_url(ds, t0, t1)
    for _ in range(max_pages):
        if not url:
            break
        page = fetch(url)
        pages.append(page)
        url = _next_link(page)
    return pages


def read_counts(ds: int, t0: float, t1: float, fetch: Callable[[str], dict] = _http_json,
                max_pages: int = MAX_PAGES) -> List[Count]:
    return [c for p in read_counts_raw(ds, t0, t1, fetch, max_pages) for c in parse_counts(p)]


def topics(ds_ids: Iterable[int]) -> List[str]:
    return [f"v1.1/Datastreams({i})/Observations" for i in ds_ids]


def mqtt_count(topic: str, payload: bytes) -> Optional[Tuple[int, float, float, int]]:
    """(datastream, start, end, vehicles) of an MQTT message, or None (other topic, no interval, no count)."""
    parsed = parse_observation(topic, payload)       # the reader of the lights' feed: datastream, start, result
    if parsed is None:
        return None
    try:
        span = _span(json.loads(payload).get("phenomenonTime"))
    except (ValueError, AttributeError):
        return None
    n = _vehicles(parsed[2])
    if span is None or n is None:
        return None
    return parsed[0], span[0], span[1], n


def listen(ds_ids: Sequence[int], seconds: float, feed_factory=LiveFeed) -> Iterator[Tuple[int, float, float, int]]:
    """The counts published over MQTT for ``seconds`` (the websocket client of ``hamburg/live.py``)."""
    feed = feed_factory(topics(ds_ids), host=MQTT_HOST, path=MQTT_PATH)
    feed.connect()
    try:
        for topic, payload, _ in feed.observations(seconds):
            c = mqtt_count(topic, payload)
            if c is not None:
                yield c
    finally:
        feed.close()


# -- stations and the network ------------------------------------------------------------------------------------------

def edge_end_distance(lon: float, lat: float, point: Sequence[float]) -> float:
    """Metres from (lon, lat) to where an edge ends: its midpoint plus half its length along its heading
    (``tools/edge_points.py`` keeps midpoint, heading and length; an edge that bends ends a little elsewhere)."""
    p = _xy(lon, lat, lat)
    m = _xy(point[0], point[1], lat)
    h, half = math.radians(point[2]), point[3] / 2.0
    return math.dist(p, (m[0] + half * math.sin(h), m[1] + half * math.cos(h)))


def station_edges(lon: float, lat: float, points: Points, within: float = 30.0) -> List[str]:
    """The edges that end within ``within`` m of the station: the camera counts what arrives at the line."""
    return [e for e, p in points.items() if edge_end_distance(lon, lat, p) <= within]


def lights_with_station(stations_: Iterable[dict], lanes: Sequence[dict], within: float = 60.0) -> List[str]:
    """The ``trafficLightsID`` of the lights with a station within ``within`` m of one of their lane geometries
    (``lanes.json``): decided offline, from the recorded geometry."""
    found = set()
    for s in stations_:
        for lane in lanes:
            tls = (lane.get("properties") or {}).get("trafficLightsID")
            if tls is None or tls in found:
                continue
            geo = lane.get("geometry") or {}
            lines = geo.get("coordinates") or []
            if geo.get("type") == "LineString":
                lines = [lines]
            for line in lines:
                pts = [_xy(c[0], c[1], s["lat"]) for c in line]
                p = _xy(s["lon"], s["lat"], s["lat"])
                segs = list(zip(pts, pts[1:])) or [(q, q) for q in pts]
                if any(_dist_to_segment(p, a, b) <= within for a, b in segs):
                    found.add(tls)
                    break
    return sorted(found)


# -- the hour of the counts --------------------------------------------------------------------------------------------

def berlin(tz: str = "Europe/Berlin"):
    """The time zone, or a RuntimeError that says to install ``tzdata``: Windows has no zone database of its own.
    ``tzdata`` is a requirement of the tools only, never of the server."""
    import zoneinfo
    try:
        return zoneinfo.ZoneInfo(tz)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError) as e:
        raise RuntimeError(f"fuso orario {tz} non disponibile ({e}): installa il pacchetto tzdata "
                           "(pip install tzdata), serve solo agli strumenti, non al server") from e


def latest_same_slot(reference: float, now: float, tz: str = "Europe/Berlin") -> float:
    """Start (Unix) of the most recent hour, already over at ``now``, that falls on the same weekday and
    local hour as ``reference`` (the recorded hour of the lights: Thursday 17:00 in Hamburg)."""
    z = berlin(tz)
    ref = _dt.datetime.fromtimestamp(reference, z)
    day = _dt.datetime.fromtimestamp(now, z).date()
    day -= _dt.timedelta(days=(day.weekday() - ref.weekday()) % 7)
    while True:
        t = _dt.datetime.combine(day, ref.time(), tzinfo=z).timestamp()
        if t + 3600 <= now:
            return t
        day -= _dt.timedelta(days=7)


# -- the demand: scale a route file to the counts ------------------------------------------------------------------------

def _vehicle_edges(root) -> Dict[int, List[str]]:
    named = {r.attrib["id"]: r.attrib["edges"].split() for r in root.findall("route") if "id" in r.attrib}
    out = {}
    for i, v in enumerate(root.findall("vehicle")):
        inline = v.find("route")
        if inline is not None:
            out[i] = inline.attrib.get("edges", "").split()
        else:
            out[i] = named.get(v.attrib.get("route"), [])
    return out


def route_counts(path: str) -> Counter:
    """Vehicles per edge: each vehicle counts once on every edge of its route."""
    root = ET.parse(path).getroot()
    out: Counter = Counter()
    for edges in _vehicle_edges(root).values():
        out.update(set(edges))
    return out


def edge_factors(volume_by_edge: Dict[str, float], base: Dict[str, float]) -> Dict[str, float]:
    """Counted vehicles/hour over the vehicles of the route file, for the edges where both exist."""
    return {e: round(v / base[e], 4) for e, v in volume_by_edge.items() if base.get(e, 0) > 0}


def scale_routes(src: str, dst: str, factor_by_edge: Dict[str, float], seed: int = 7) -> Dict[str, int]:
    """Write ``dst``: ``src`` with each vehicle kept, dropped or duplicated by the mean factor of the edges
    of its route that have one (no such edge: kept as it is). A factor of 2.5 gives two copies and a
    third with probability 0.5; 0.5 keeps the vehicle with probability 0.5. The generator is seeded: the
    same input gives the same file. Copies leave a second later each; the vehicles stay sorted by departure."""
    tree = ET.parse(src)
    root = tree.getroot()
    rng = random.Random(seed)
    vehicles = root.findall("vehicle")
    edges_of = _vehicle_edges(root)
    ids = {v.attrib["id"] for v in vehicles}
    new: List[Tuple[float, int, ET.Element]] = []
    for i, v in enumerate(vehicles):
        fs = [factor_by_edge[e] for e in edges_of[i] if e in factor_by_edge]
        f = sum(fs) / len(fs) if fs else 1.0
        n = int(f)
        if f - n > 0 and rng.random() < f - n:
            n += 1
        depart = float(v.attrib["depart"])
        for k in range(n):
            c = copy.deepcopy(v)
            if k:
                vid = f"{v.attrib['id']}x{k}"
                while vid in ids:
                    vid += "x"
                ids.add(vid)
                c.attrib["id"] = vid
                c.attrib["depart"] = "%.2f" % (depart + k)
            new.append((depart + k, len(new), c))
    for v in vehicles:
        root.remove(v)
    for _, _, c in sorted(new, key=lambda x: (x[0], x[1])):
        root.append(c)
    ET.indent(tree, space="    ")
    tree.write(dst, encoding="UTF-8", xml_declaration=True)
    return {"vehicles_in": len(vehicles), "vehicles_out": len(new)}


# -- the raw answers, small enough to commit ----------------------------------------------------------------------------

def pack(obj) -> str:
    """JSON, gzip, base64: the raw answers of the service in a text file."""
    return base64.b64encode(gzip.compress(json.dumps(obj, separators=(",", ":"), sort_keys=True).encode(), mtime=0)).decode()


def unpack(text: str):
    return json.loads(gzip.decompress(base64.b64decode(text)))
