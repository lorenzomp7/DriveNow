"""How often the Hamburg signal forecast gets the state right, offline (no SUMO).

For every recorded signal used on the corridor (the datastreams of ``links.json``
that are in the recording) and every ``--stride`` seconds of the test hour, the
forecast made with the data up to that moment is compared with the state recorded
5, 15, 30, 60 and 90 s later. Seconds whose recorded state is unknown (dark,
flashing, code 9) or without any forecast are not counted.

Variants: ``--predictor`` profile (all recent cycles) or cluster (group of similar
cycles, N°3), ``--cluster-later`` for the cluster method, ``--classes`` off/on
(N°36: with classes, "certain" counts only the certain windows, "all" also the
probable ones). For every variant the live quality (N°2) of the forecast the advice
uses is measured too: the same table split by quality band, and the share of
moments with a forecast that is not hidden (quality >= 0.5). Moments at which the
whole feed has been silent for more than 10 minutes are left out and counted as
``stale_moments``: there the world withdraws every forecast, and the recording only
holds the last state seen.

Deterministic, standard library only.

    python tools/forecast_accuracy.py --scenario willy-brandt --out acc.json
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
from itertools import product
from typing import Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from drivenow.hamburg.signals import (GREEN, KNOWN, CyclePredictor, QualityMonitor, SignalHistory, age_adjust,  # noqa: E402
                                      merge_classes)
from drivenow.hamburg.world import scenario_dir  # noqa: E402

HORIZONS = (5, 15, 30, 60, 90)


def is_green(windows, h: float) -> bool:
    return any(a <= h < b for a, b in windows)


def new_counts() -> Dict[int, List[int]]:
    return {h: [0, 0, 0, 0] for h in HORIZONS}   # n, correct, promised green but red, green not forecast


def add(counts, windows, actual: Dict[int, bool]) -> None:
    for h in HORIZONS:
        if h not in actual:
            continue
        p, a = is_green(windows, h), actual[h]
        c = counts[h]
        c[0] += 1
        c[1] += p == a
        c[2] += p and not a
        c[3] += a and not p


def table(counts) -> Dict[str, dict]:
    out = {}
    for h, (n, ok, fg, ng) in counts.items():
        out[str(h)] = {"n": n, "correct": round(100 * ok / n, 1) if n else None,
                       "promised_green_was_red": round(100 * fg / n, 1) if n else None,
                       "green_not_forecast": round(100 * ng / n, 1) if n else None}
    return out


def make_predictor(history, cycle_ds, predictor, later, threshold, validate=True):
    return CyclePredictor(history, cycle_ds, threshold=threshold, method=predictor, cluster_later=later,
                          validate_cycles=validate)


def forecast(p: CyclePredictor, classes: bool, ds: int, t: float, horizon: float, delay: float = 0.0):
    """(windows the advice uses, certain windows alone) or (None, None).

    With ``delay`` (N°12) the datum is that old: the forecast is made at ``t - delay``, then
    shifted and uncertain beyond 5 s (no certain windows), absent beyond 30 s."""
    if delay > 0:
        w, sure = forecast(p, classes, ds, t - delay, horizon + math.ceil(delay))
        if w is None:
            return None, None
        w, ok = age_adjust(w, delay)
        if w is None:
            return None, None
        sure, _ = age_adjust(sure, delay)
        return w, (sure if ok else [])   # beyond 5 s nothing is certain any more
    if not classes:
        w = p.green_windows(ds, t, horizon)
        return w, w
    cls = p.classed_windows(ds, t, horizon)
    if cls is None:
        return None, None
    w, sure = merge_classes(cls)
    return w, (w if sure is None else sure)


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--scenario", default="willy-brandt")
    ap.add_argument("--minutes", type=float, default=60.0)
    ap.add_argument("--stride", type=float, default=5.0)
    ap.add_argument("--predictor", nargs="+", choices=["profile", "cluster"], default=["profile", "cluster"])
    ap.add_argument("--cluster-later", nargs="+", choices=["largest", "profile"], default=["largest", "profile"])
    ap.add_argument("--classes", nargs="+", choices=["off", "on"], default=["off", "on"])
    ap.add_argument("--threshold", type=float, default=0.8)
    ap.add_argument("--no-validate", action="store_true",
                    help="keep the cycles with impossible colour sequences (N°11: they are left out by default)")
    ap.add_argument("--feed-delay", type=float, default=0.0,
                    help="s: the feed is this late (N°12): the forecast is made from data this old, shifted and uncertain above 5 s, absent above 30 s")
    ap.add_argument("--check-past", type=int, default=0, help="origins at which the forecast is redone on the truncated history")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)

    data = scenario_dir(a.scenario)
    scen = json.load(open(os.path.join(data, "scenario.json")))
    T0 = scen["start"]
    history = SignalHistory.load(os.path.join(data, "signals.csv.gz"))
    lanes = json.load(open(os.path.join(data, "lanes.json")))
    cycle_ds = {t["datastreams"]["primary_signal"]: t["datastreams"]["cycle_second"]
                for t in lanes if "primary_signal" in t["datastreams"] and "cycle_second" in t["datastreams"]}
    links = json.load(open(os.path.join(data, "links.json")))
    signals = sorted({rec["ds"] for rec in links.values() if rec.get("ds") and rec["ds"] in history})
    origins = [T0 + i * a.stride for i in range(int(a.minutes * 60 / a.stride))]

    variants = []
    for pred, classes in product(a.predictor, a.classes):
        for later in (a.cluster_later if pred == "cluster" else ["profile"]):
            variants.append((pred, later, classes == "on"))

    res = {"scenario": a.scenario, "start": T0, "minutes": a.minutes, "stride": a.stride, "threshold": a.threshold,
           "validate_cycles": not a.no_validate, "feed_delay": a.feed_delay, "signals": signals, "horizons": list(HORIZONS), "variants": []}
    for pred, later, classes in variants:
        p = make_predictor(history, cycle_ds, pred, later, a.threshold, not a.no_validate)
        qm = QualityMonitor(history, lambda ds, s, hz, p=p, c=classes: forecast(p, c, ds, s, hz)[0])
        d = a.feed_delay
        all_c, sure_c = new_counts(), new_counts()
        bands = {b: new_counts() for b in ("certain", "uncertain", "hidden", "unknown")}
        moments, shown, stale = 0, 0, 0
        for t in origins:
            if qm.stale(t - d):
                # The whole feed has been silent for more than 10 min: the world withdraws
                # every forecast, and the recorded "state" is only the last one held.
                stale += sum(1 for ds in signals if forecast(p, classes, ds, t, max(HORIZONS) + 1, d)[0] is not None)
                continue
            for ds in signals:
                w, sure = forecast(p, classes, ds, t, max(HORIZONS) + 1, d)
                if w is None:
                    continue
                actual = {}
                for h in HORIZONS:
                    code = history.code_at(ds, t + h)
                    if code in KNOWN:
                        actual[h] = code in GREEN
                add(all_c, w, actual)
                add(sure_c, sure, actual)
                q = qm.quality(ds, t - d)
                st = qm.status(q)
                band = "unknown" if q is None else st
                add(bands[band], w, actual)
                moments += 1
                shown += st != "hidden"
        v = {"predictor": pred, "cluster_later": later if pred == "cluster" else None, "classes": classes,
             "all": table(all_c), "by_quality": {b: table(c) for b, c in bands.items()},
             "coverage": round(100 * shown / moments, 1) if moments else None, "moments": moments,
             "stale_moments": stale,
             "discarded_cycles": {str(ds): p.discarded_cycles(ds) for ds in signals if p.discarded_cycles(ds)},
             "discarded_cycles_total": sum(p.discarded_cycles(ds) for ds in signals)}
        if classes:
            v["certain_only"] = table(sure_c)
        if a.check_past:
            rng = random.Random(1)
            checked = 0
            for t in rng.sample(origins, min(a.check_past, len(origins))):
                ds = rng.choice(signals)
                past = SignalHistory([(tt, c, d) for d in history.times
                                      for tt, c in zip(history.times[d], history.codes[d]) if tt <= t])
                q = make_predictor(past, cycle_ds, pred, later, a.threshold, not a.no_validate)
                assert forecast(p, classes, ds, t, 91, d) == forecast(q, classes, ds, t, 91, d), (pred, later, classes, ds, t)
                checked += 1
            v["checked_past_only"] = checked
        res["variants"].append(v)
        name = f"{pred}{'/' + later if pred == 'cluster' else ''}{' +classi' if classes else ''}"
        row = " · ".join(f"{h}s {v['all'][str(h)]['correct']}/{v['all'][str(h)]['promised_green_was_red']}/"
                         f"{v['all'][str(h)]['green_not_forecast']}" for h in HORIZONS)
        print(f"{name:28s} {row}  copertura {v['coverage']}%  cicli scartati {v['discarded_cycles_total']}", flush=True)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        json.dump(res, open(a.out, "w"), indent=1)
    return res


if __name__ == "__main__":
    main()
