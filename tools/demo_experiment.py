"""The demo town in the built-in simulator, every car counted (Piano DriveNow, punto 6).

Runs the same seeds with 0 % and 100 % DriveNow cars, generating traffic for ``--minutes``,
then (``--drain``) stops generating and runs until the network is empty, for at most that many
minutes. Cars that could not enter wait at their entry and their wait counts in the travel time;
cars not finished at the end are counted as unfinished. ``--old-count`` repeats the count used
before: cars at a blocked entry dropped, only finished trips, time from entering the network.

    python tools/demo_experiment.py --seeds 1 2 3 --minutes 30 --drain 30 --out docs/benchmarks/demo-conteggio

``--control fixed|maxpressure|longest`` sets the lights (Piano, voce 23; ``fixed``, the plans of the
town, by default). ``--compare-controls`` runs the three controllers on the same seeds and cars, with
the penetrations given (0 % and 100 % by default), and writes both the summary and one line per run
(seed, scenario, demand, penetration, minutes, warm-up, trips completed):

    python tools/demo_experiment.py --compare-controls --seeds 1 2 3 --minutes 10 --drain 10 --out docs/benchmarks/demo-controllori

Every run records its seed, demand, penetration, minutes, warm-up (none) and ``arrivals_sha256``, the hash
of the cars asked for: the same in every case with the same seed and demand, and the DriveNow cars are
chosen from seed and car id (``simulation.equipped``), so the cases compare the same cars.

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
from drivenow.simulation import SimConfig, Simulation, arrivals_sha256  # noqa: E402

KEYS = ("vehicles_total", "trips", "unfinished", "travel_time", "travel_time_on_road", "insertion_delay",
        "stops", "brake_events", "brake_energy_kj")


CONTROLS = ("fixed", "maxpressure", "longest")


def run(seed: int, penetration: float, minutes: float, demand: float, drain: float, old_count: bool,
        control: str = "fixed") -> dict:
    sim = Simulation(demo_city(), SimConfig(demand=demand, penetration=penetration, seed=seed,
                                            entry_queue=not old_count, control=control))
    sim.keep_arrivals = True   # the hash below is of the whole list
    t0 = time.time()
    sim.run(minutes * 60)
    if drain > 0:
        sim.run_until_empty(drain * 60)
    else:
        sim.finish()
    g = sim.stats[penetration > 0.5].summary()
    # The cars asked for (time, entry, route, id): the same for every case with this seed and demand.
    # None with --old-count, which draws them as before (a random stream shared with everything else).
    arrivals = None if old_count else arrivals_sha256(
        [a for a in sim._arrivals[:sim._arrivals_next] if a.t <= minutes * 60 + 1e-6])
    return {"seed": seed, "scenario": "demo_city", "control": control, "penetration": penetration,
            "minutes": minutes, "warmup_s": 0, "demand": demand, "drain_min": drain, "old_count": old_count, "arrivals_sha256": arrivals, "generated": sim.generated, "end_s": round(sim.t, 1),
            **{k: g[k] for k in KEYS}, "wall_s": round(time.time() - t0, 1)}


def summarise(rows):
    out = []
    controls = [c for c in CONTROLS if any(r.get("control") == c for r in rows)] or [None]
    for control in controls:
        out += _summarise([r for r in rows if r.get("control") == control or control is None], control)
    return out


def _summarise(rows, control):
    out = []
    for pen in sorted({r["penetration"] for r in rows}):
        rs = [r for r in rows if r["penetration"] == pen]
        row = {"penetration": pen, "seeds": len(rs)}
        if control is not None:
            row = {"control": control, **row}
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
    ctl = [c for c in meta.get("controls", []) if c != "fixed"]
    lines = [f"Città demo, simulatore interno{', semafori: ' + ctl[0] if ctl else ''}: domanda {meta['demand']:g} auto/h per ingresso per {meta['minutes']:g} min, "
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


def markdown_controls(summary, rows, meta) -> str:
    """The comparison of the controllers: the summary over the seeds, then every run."""
    def pm(r, k):
        return f"{r[k]:g} ± {r[k + '_sd']:g}"

    lines = [f"Città demo, simulatore interno, tre controllori dei semafori: domanda {meta['demand']:g} auto/h per ingresso "
             f"per {meta['minutes']:g} min, svuotamento fino a {meta['drain']:g} min, riscaldamento 0 s (nessuno: si conta "
             f"dall'inizio, con la rete vuota), passo 0,2 s, semi {', '.join(map(str, meta['seeds']))}; ogni auto contata.", "",
             "| Controllore | DriveNow | Viaggi finiti / totali | Tempo (s) | Fermate | Energia freni (kJ) |",
             "|---|---|---|---|---|---|"]
    for r in summary:
        lines.append(f"| {r['control']} | {round(100 * r['penetration'])} % | {round(r['trips'])} / {round(r['vehicles_total'])} | "
                     f"{pm(r, 'travel_time')} | {pm(r, 'stops')} | {pm(r, 'brake_energy_kj')} |")
    lines += ["", "Media ± deviazione standard tra i semi, per auto finita (viaggi: medie arrotondate). "
                  "Ogni controllore è provato sulle stesse auto (stesso seme). Con pochi semi e poco tempo i numeri "
                  "dicono la direzione, non una prova.", "",
              "| Seme | Scenario | Controllore | Domanda (auto/h) | DriveNow | Durata (min) | Riscaldamento (s) | Viaggi finiti | Totali |",
              "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['seed']} | {r['scenario']} | {r['control']} | {r['demand']:g} | {round(100 * r['penetration'])} % | "
                     f"{r['minutes']:g} | {r['warmup_s']} | {r['trips']} | {r['vehicles_total']} |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--minutes", type=float, default=30.0, help="minutes of traffic generated")
    ap.add_argument("--demand", type=float, default=220.0, help="cars/h per entry (SimConfig default)")
    ap.add_argument("--penetrations", type=float, nargs="+", default=[0.0, 1.0])
    ap.add_argument("--drain", type=float, default=30.0, help="minutes at most to empty the network (0: stop at once)")
    ap.add_argument("--old-count", action="store_true", help="the count used before Piano N°6")
    ap.add_argument("--control", choices=CONTROLS, default="fixed", help="who sets the lights (default: the fixed plans)")
    ap.add_argument("--compare-controls", action="store_true",
                    help="run all three controllers on the same seeds and cars, and write the comparison")
    ap.add_argument("--out", help="write OUT.json and OUT.md")
    a = ap.parse_args(argv)
    rows = []
    controls = CONTROLS if a.compare_controls else (a.control,)
    for seed in a.seeds:
        for control in controls:
            for pen in a.penetrations:
                row = run(seed, pen, a.minutes, a.demand, a.drain, a.old_count, control)
                rows.append(row)
                print(json.dumps(row), flush=True)
    summary = summarise(rows)
    meta = {"net": "demo_city", "demand": a.demand, "minutes": a.minutes, "drain": a.drain, "seeds": a.seeds,
            "old_count": a.old_count, "dt": 0.2, "warmup": 0, "controls": list(controls)}
    text = markdown_controls(summary, rows, meta) if a.compare_controls else markdown(summary, meta)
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
