"""Run one simulation around a real US work zone (data/wzdx/<scenario>/) and print the result.

    python tools/wzdx_experiment.py none    --scenario modot-44-66-7th-st-lp-44-mo-66 --seed 1
    python tools/wzdx_experiment.py predict --scenario ... --lights learned --events unaware --seed 1

mode     none: nobody has DriveNow; predict: a share of the cars (--penetration) has it.
--lights known: the advice knows SUMO's fixed-time programme (as with SPaT);
         learned: it learns the timings from the DriveNow cars (probe.ProbeLearner).
--events aware: the advice knows the work zones; unaware: only the road has them;
         none: no work zones at all (the street as it would be without them).

Only cars that ask to enter after --warmup minutes are counted. Every car counts (Piano N°6):
travel time from the scheduled departure, and at the end the cars still on the road or waiting
to enter are counted as unfinished; with --drain MIN no car enters after --minutes and the run
goes on until the network is empty, for at most MIN minutes. --old-count repeats the count of
the WZDx tables in the README: only finished trips, time from entering the network, warm-up by
entry. The result has the
seed, scenario, assumed volume, penetration, duration, warm-up and completed
trips, and for the work zones: seconds the DriveNow advice asked for more than
a zone's limit (zone_speeding_s, of zone_time_s on such edges), cars sent
another way (rerouted) and cars taken out with no way round (no_way_round).
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from drivenow.wzdx_world import WzdxWorld, scenarios  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("mode", choices=["none", "predict"])
ap.add_argument("--scenario", choices=scenarios(), required=True)
ap.add_argument("--lights", choices=["known", "learned"], default="known")
ap.add_argument("--events", choices=["aware", "unaware", "none"], default="aware")
ap.add_argument("--penetration", type=float, default=0.5)
ap.add_argument("--minutes", type=float, default=60)
ap.add_argument("--warmup", type=float, default=10, help="minutes not counted at the start")
ap.add_argument("--seed", type=int, default=1)
ap.add_argument("--scale", type=float, default=1.0)
ap.add_argument("--drain", type=float, default=0.0,
                help="minutes at most to empty the network after --minutes, with no new cars (0: stop at once)")
ap.add_argument("--old-count", action="store_true", help="the count used before Piano N°6 (README tables)")
ap.add_argument("--out", default=None)
ap.add_argument("--unknown-lights", choices=["block", "ignore"], default="block",
                help="a light without data: block the advice for the lights beyond it (default) "
                     "or skip it (the rule before, as in the older tables)")
a = ap.parse_args()
if a.old_count and a.drain:
    ap.error("--drain counts every car: not with --old-count")

w = WzdxWorld(a.scenario, penetration=0.0 if a.mode == "none" else a.penetration, lights=a.lights,
              events=a.events, seed=a.seed, scale=a.scale, warmup=a.warmup * 60, old_count=a.old_count,
              label=f"wzdx_{a.scenario}_{a.mode}_{a.lights}_{a.events}_{a.seed}_{a.penetration}_{a.unknown_lights}_{a.drain}_{a.old_count}")
w.advisor.unknown_lights = a.unknown_lights
t0 = time.time()
for i in range(int(a.minutes * 60 / w.dt)):
    w.step()
    if i % 3000 == 0:
        print(a.mode, round(w.t), "s, vehicles", len(w.vehicles), "wall", round(time.time() - t0), flush=True)
in_network_at_minutes = len(w.vehicles)
if not a.old_count:
    if a.drain > 0:
        w.generate_until = a.minutes * 60
        w.run_until_empty(a.drain * 60)
    else:
        w.finish()
eq = a.mode != "none"
res = {"scenario": a.scenario, "mode": a.mode, "lights": a.lights, "events": a.events, "seed": a.seed,
       "unknown_lights": a.unknown_lights,
       "penetration": a.penetration if eq else 0.0, "minutes": a.minutes, "warmup_min": a.warmup, "scale": a.scale,
       "veh_per_hour_assumed": w.info.get("veh_per_hour"), "work_zone": w.info.get("event"),
       "events_on_network": len(w.road_events), "events_in_force_at_start": sum(w._applied.values()),
       "all_trips": w.measured[True].trips + w.measured[False].trips,
       "drivenow": w.measured[True].summary() if eq else None, "others": w.measured[False].summary(),
       "through_zone": {"drivenow": w.through_zone[True].summary() if eq else None,
                        "others": w.through_zone[False].summary()},
       "zone_speeding_s": round(w.zone_speeding, 1), "zone_time_s": round(w.zone_time, 1),
       "rerouted": w.rerouted, "no_way_round": w.no_way_round, "still_in_network": len(w.vehicles),
       "in_network_at_minutes": in_network_at_minutes, "drain_min": a.drain, "end_s": round(w.t, 1),
       "count": ("previous (finished trips only, time from entering the network)" if a.old_count else
                 "every car (time from the scheduled departure; unfinished counted)"),
       "wall_s": round(time.time() - t0)}
print(json.dumps(res))
if a.out:
    json.dump(res, open(a.out, "w"))
w.close()
