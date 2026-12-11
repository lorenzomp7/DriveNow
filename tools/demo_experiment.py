"""The demo town in the built-in simulator, every car counted (Piano DriveNow, punto 6).

Runs the same seeds with 0 % and 100 % DriveNow cars, generating traffic for ``--minutes``,
then (``--drain``) stops generating and runs until the network is empty, for at most that many
minutes. Cars that could not enter wait at their entry and their wait counts in the travel time;
cars not finished at the end are counted as unfinished. ``--old-count`` repeats the count used
before: cars at a blocked entry dropped, only finished trips, time from entering the network.

    python tools/demo_experiment.py --seeds 1 2 3 --minutes 30 --drain 30 --out docs/benchmarks/demo-conteggio

Prints JSON lines per run and a Markdown table (mean ± standard deviation over the seeds).
Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics as st
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from drivenow.network import demo_city  # noqa: E402
from drivenow.simulation import SimConfig, Simulation  # noqa: E402

KEYS = ("vehicles_total", "trips", "unfinished", "travel_time", "travel_time_on_road", "insertion_delay",
        "stops", "brake_events", "brake_energy_kj")


def run(seed: int, penetration: float, minutes: float, demand: float, drain: float, old_count: bool) -> dict:
    sim = Simulation(demo_city(), SimConfig(demand=demand, penetration=penetration, seed=seed,
                                            entry_queue=not old_count))
    t0 = time.time()
    sim.run(minutes * 60)
    if drain > 0:
        sim.run_until_empty(drain * 60)
    else:
        sim.finish()
    g = sim.stats[penetration > 0.5].summary()
    return {"seed": seed, "penetration": penetration, "minutes": minutes, "demand": demand, "drain_min": drain,
            "old_count": old_count, "generated": sim.generated, "end_s": round(sim.t, 1),
            **{k: g[k] for k in KEYS}, "wall_s": round(time.time() - t0, 1)}


def summarise(rows):
    out = []
    for pen in sorted({r["penetration"] for r in rows}):
        rs = [r for r in rows if r["penetration"] == pen]
        row = {"penetration": pen, "seeds": len(rs)}
        for k in KEYS:
            vals = [float(r[k]) for r in rs]
            row[k] = round(st.mean(vals), 2)
            row[k + "_sd"] = round(st.stdev(vals), 2) if len(vals) > 1 else 0.0
        out.append(row)
    return out


def markdown(summary, meta) -> str:
    def pm(r, k):
        return f"{r[k]:g} ± {r[k + '_sd']:g}"

    count = ("conteggio precedente: auto a un ingresso bloccato scartate, solo viaggi finiti, tempo dall'ingresso in rete"
             if meta["old_count"] else
             "ogni auto contata: attesa all'ingresso nel tempo, fine della generazione e svuotamento della rete")
    lines = [f"Città demo, simulatore interno: domanda {meta['demand']:g} auto/h per ingresso per {meta['minutes']:g} min, "
             f"svuotamento fino a {meta['drain']:g} min, riscaldamento 0, passo 0,2 s, semi "
             f"{', '.join(map(str, meta['seeds']))}; {count}.", "",
             "| DriveNow | Auto (finite / totali) | Tempo (s) | Di cui attesa all'ingresso (s) | Fermate | Frenate | Energia freni (kJ) |",
             "|---|---|---|---|---|---|---|"]
    for r in summary:
        lines.append(f"| {round(100 * r['penetration'])} % | {round(r['trips'])} / {round(r['vehicles_total'])} | "
                     f"{pm(r, 'travel_time')} | {pm(r, 'insertion_delay')} | {pm(r, 'stops')} | "
                     f"{pm(r, 'brake_events')} | {pm(r, 'brake_energy_kj')} |")
    lines += ["", "Media ± deviazione standard tra i semi, per auto finita (auto finite e totali: medie arrotondate); "
                  "le auto non finite sono contate a parte."]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--minutes", type=float, default=30.0, help="minutes of traffic generated")
    ap.add_argument("--demand", type=float, default=220.0, help="cars/h per entry (SimConfig default)")
    ap.add_argument("--penetrations", type=float, nargs="+", default=[0.0, 1.0])
    ap.add_argument("--drain", type=float, default=30.0, help="minutes at most to empty the network (0: stop at once)")
    ap.add_argument("--old-count", action="store_true", help="the count used before Piano N°6")
    ap.add_argument("--out", help="write OUT.json and OUT.md")
    a = ap.parse_args(argv)
    rows = []
    for seed in a.seeds:
        for pen in a.penetrations:
            row = run(seed, pen, a.minutes, a.demand, a.drain, a.old_count)
            rows.append(row)
            print(json.dumps(row), flush=True)
    summary = summarise(rows)
    meta = {"net": "demo_city", "demand": a.demand, "minutes": a.minutes, "drain": a.drain, "seeds": a.seeds,
            "old_count": a.old_count, "dt": 0.2, "warmup": 0}
    text = markdown(summary, meta)
    print(text)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out + ".json", "w") as f:
            json.dump({"meta": meta, "summary": summary, "runs": rows}, f, indent=2)
        with open(a.out + ".md", "w") as f:
            f.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
