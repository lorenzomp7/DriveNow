"""Read HERE Traffic live on the two Hamburg corridors and set it beside the Verkehrslage.

    HERE_API_KEY=... python tools/here_live_check.py --out here-live

Punto 22 della lista: ``drivenow/sources/here.py`` was written to HERE's published format
without ever seeing a live answer. This reads, once per corridor (willy-brandt,
gaertnerstrasse), HERE flow and incidents for a circle around the corridor (2 requests
each, 4 in all, of the 5,000 free a month) and the city's Verkehrslage for the same box.

Both are matched onto the corridor's edges as the app does (``edges_along``). HERE's speed
over its free-flow speed is put in the Verkehrslage class whose share in
``hamburg_traffic.SPEED_SHARE`` is nearest (those shares are assumptions), and the two
classes are counted edge by edge.

The key is read from the environment only and never printed: errors show the HTTP status,
not the URL. --out saves the raw answers (they hold no key) and a summary, so a live answer
can become a test fixture.
"""
import argparse
import datetime as dt
import gzip
import json
import math
import os
import sys
import urllib.error
import urllib.request
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from drivenow.road_events import bbox_of  # noqa: E402
from drivenow.sources import hamburg_traffic, here  # noqa: E402
from drivenow.traffic_sources import edges_along  # noqa: E402

CLASSES = ["fliessend", "dicht", "zäh", "stockend"]
SCENARIOS = ("willy-brandt", "gaertnerstrasse")


def klass(share: float) -> str:
    return min(CLASSES, key=lambda c: abs(hamburg_traffic.SPEED_SHARE[c] - share))


def circle(points):
    """(lon, lat) centre and radius in m (100 m margin, at most 2 km) around the corridor."""
    lo1, la1, lo2, la2 = bbox_of(points)
    lon, lat = (lo1 + lo2) / 2, (la1 + la2) / 2
    dx = (lo2 - lo1) / 2 * 111320 * math.cos(math.radians(lat))
    dy = (la2 - la1) / 2 * 110540
    return (lon, lat), min(2000.0, math.hypot(dx, dy) + 100)


def get(url: str, what: str) -> bytes:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "DriveNow/dev"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()
    except urllib.error.HTTPError as e:   # the URL holds the key: show the status and the body only
        body = e.read()[:300].decode(errors="replace")
        raise SystemExit(f"{what}: HTTP {e.code} {e.reason} - {body}") from None
    except urllib.error.URLError as e:
        raise SystemExit(f"{what}: {e.reason}") from None


def compare(sc: str, key: str, out: str):
    points = json.load(open(os.path.join(ROOT, "data", "hamburg", sc, "edge_points.json")))
    centre, radius = circle(points)
    h = here.HereTraffic(key, center=centre, radius=radius)
    raw_flow = get(h.url("flow"), f"{sc} HERE flow")
    raw_inc = get(h.url("incidents"), f"{sc} HERE incidents")
    raw_vl = get(hamburg_traffic.url(bbox_of(points)), f"{sc} Verkehrslage")
    flow = here.parse_flow(json.loads(raw_flow))
    incidents = here.parse_incidents(json.loads(raw_inc))
    stretches = hamburg_traffic.parse(raw_vl)

    here_cls = {}
    for row in flow:
        if row["confidence"] < h.min_confidence or len(row["line"]) < 2:
            continue
        share = 0.0 if row["closed"] else (row["speed"] / row["free_speed"] if row["free_speed"] > 0 else 1.0)
        for e in edges_along(row["line"], points):
            here_cls[e] = klass(share)
    vl_cls = {}
    for r in stretches:
        if r["state"] in hamburg_traffic.SPEED_SHARE and len(r["line"]) >= 2:
            for e in edges_along(r["line"], points):
                vl_cls[e] = "zäh" if r["state"] == "zaeh" else r["state"]
    both = [e for e in here_cls if e in vl_cls]
    agree = sum(here_cls[e] == vl_cls[e] for e in both)
    slower = sum(CLASSES.index(here_cls[e]) > CLASSES.index(vl_cls[e]) for e in both)
    res = {
        "centre": centre, "radius_m": round(radius),
        "here_flow_stretches": len(flow), "here_low_confidence": sum(r["confidence"] < h.min_confidence for r in flow),
        "here_incidents": dict(Counter(ev.kind for ev in incidents)),
        "verkehrslage_stretches": len(stretches),
        "edges": len(points), "edges_here": len(here_cls), "edges_verkehrslage": len(vl_cls), "edges_both": len(both),
        "same_class": agree, "here_slower": slower, "here_faster": len(both) - agree - slower,
        "here_classes": dict(Counter(here_cls[e] for e in both)),
        "verkehrslage_classes": dict(Counter(vl_cls[e] for e in both)),
    }
    if out:
        d = os.path.join(out, sc)
        os.makedirs(d, exist_ok=True)
        for name, data in (("here-flow.json.gz", raw_flow), ("here-incidents.json.gz", raw_inc),
                           ("verkehrslage.xml.gz", raw_vl)):
            with gzip.open(os.path.join(d, name), "wb") as f:
                f.write(data)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    key = os.environ.get("HERE_API_KEY", "").strip()
    if not key:
        raise SystemExit("HERE_API_KEY is not set")
    try:
        from zoneinfo import ZoneInfo
        local = dt.datetime.now(ZoneInfo("Europe/Berlin")).strftime("%a %Y-%m-%d %H:%M")
    except Exception:
        local = None
    summary = {"hamburg_time": local}
    print(f"Read at {local} (Hamburg time)")
    for sc in SCENARIOS:
        r = summary[sc] = compare(sc, key, a.out)
        n = r["edges_both"]
        pct = (lambda k: f"{r[k] / n:.0%}") if n else (lambda k: "-")
        print(f"\n{sc}: HERE {r['here_flow_stretches']} flow stretches ({r['here_low_confidence']} low confidence), "
              f"incidents {r['here_incidents'] or 'none'}; Verkehrslage {r['verkehrslage_stretches']} stretches")
        print(f"  edges {r['edges']}: with HERE {r['edges_here']}, with Verkehrslage {r['edges_verkehrslage']}, "
              f"both {n}; same class {pct('same_class')}, HERE slower {pct('here_slower')}, "
              f"HERE faster {pct('here_faster')}")
        print(f"  classes HERE {r['here_classes']} / Verkehrslage {r['verkehrslage_classes']}")
    if a.out:
        os.makedirs(a.out, exist_ok=True)
        json.dump(summary, open(os.path.join(a.out, "summary.json"), "w"), ensure_ascii=False, indent=1)
    print("\n" + json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
