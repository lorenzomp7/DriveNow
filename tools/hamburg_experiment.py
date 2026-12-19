"""One hour of Hamburg's evening peak, with and without DriveNow.

    python tools/hamburg_experiment.py none|predict|oracle|sumo-glosa [--minutes 60] [--drain 30]

``sumo-glosa`` gives SUMO's own GLOSA device to the cars instead of DriveNow (Piano N°8), with
``--glosa-range`` etc.; ``--tripinfo FILE`` writes SUMO's trip output, to check the device.
``--drain MIN`` (Piano N°6): after ``--minutes`` no new car enters and the run goes on until the
network is empty, for at most MIN minutes; the cars left (or never let in) count as unfinished.
"""
import argparse, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from drivenow.hamburg.world import HamburgWorld
from drivenow.sumo_world import glosa_in_tripinfo

ap = argparse.ArgumentParser()
ap.add_argument("mode", choices=["none", "predict", "oracle", "sumo-glosa"])
ap.add_argument("--minutes", type=float, default=60)
ap.add_argument("--out", default=None)
ap.add_argument("--scenario", default="gaertnerstrasse")
ap.add_argument("--threshold", type=float, default=0.8, help="green probability a forecast second needs")
ap.add_argument("--no-gaps", action="store_true", help="at give-way lines only cap the speed (old advice)")
ap.add_argument("--no-left-gaps", action="store_true", help="gap advice only on minor roads, not for left turns off the main road")
ap.add_argument("--inconsiderate", action="store_true", help="aim for gaps even with a car close behind")
ap.add_argument("--no-learn", action="store_true", help="do not learn lights without data from the cars")
ap.add_argument("--no-queue", action="store_true", help="old queue handling: only the queue on the car's own edge")
ap.add_argument("--replan", type=float, default=None, help="minute at which the lights without data switch to another plan")
ap.add_argument("--learner", choices=["old", "check", "levels"], default="check",
                help="lights learnt from the cars: as before, + check of recent reports, + suspected level")
ap.add_argument("--confirm-cycles", type=float, default=None, help="cycles a confirmed timing must span (learner default if unset)")
ap.add_argument("--no-confirm-clean", action="store_true", help="recent doubt does not demote a timing to suspected")
ap.add_argument("--slow-traffic", action="store_true", help="slow-traffic rule instead of the standing-queue rule (off by default)")
ap.add_argument("--slow-standing-only", action="store_true", help="slow-traffic rule for standing queues only")
ap.add_argument("--slow-min-gap", type=float, default=None, help="m: moving slow traffic counts only this far ahead")
ap.add_argument("--slow-min-kmh", type=float, default=None, help="km/h: and only when we drive at least this fast")
ap.add_argument("--follow-shown", action="store_true", help="DriveNow drivers act on the shown (steadied) advice, not the raw one")
ap.add_argument("--display-up", type=float, default=None, help="km/h: rises of the shown speed show from this size, and faster kinds at once")
ap.add_argument("--vehicle-mix", action="store_true", help="DriveNow cars differ in how fast they slow down and speed up")
ap.add_argument("--profiles", choices=["fixed", "learned", "true"], default="fixed",
                help="what the advice knows of each car: the default, learnt from its driving, or the truth")
ap.add_argument("--turns", choices=["known", "straight", "common"], default="known",
                help="which way cars turn: known (a route is set), or guessed straight on, or the green all ways share")
ap.add_argument("--commit", type=float, default=50.0, help="m before the line where the lane gives the turn away (0: never)")
ap.add_argument("--gps", choices=["perfect", "raw", "filtered"], default="perfect",
                help="where the advice thinks the car is: the truth, or a phone's fixes as they are or filtered")
ap.add_argument("--gps-max-sigma", type=float, default=15.0, help="m: more uncertain than this, the advice is suspended")
ap.add_argument("--gps-sigma", type=float, default=None, help="m: error of a phone fix (default 5)")
ap.add_argument("--gps-delay", type=float, default=None, help="s: how late a fix arrives (default 1)")
ap.add_argument("--occupancy", choices=["truth", "fleet", "fleet+flow", "fused"], default="truth",
                help="where the advice sees the other cars: all of them, only DriveNow's, also aggregated speed, also loop detectors")
ap.add_argument("--det-offset", type=float, default=2.0, help="m before the stop line where the emulated loops lie")
ap.add_argument("--penetration", type=float, default=1.0, help="share of DriveNow cars (predict/oracle)")
ap.add_argument("--seed", type=int, default=1)
ap.add_argument("--scale", type=float, default=1.0, help="share of the hour's traffic to run (1 = all)")
ap.add_argument("--road-events", choices=["aware", "unaware"], default=None,
                help="apply the road events read for the scenario (road_events.json); the advice knows them or not")
ap.add_argument("--demand", choices=["assumed", "dtv", "avme"], default="assumed",
                help="traffic file: the first one, routes_dtv.rou.xml with the main roads from the 2019 volumes, or "
                     "routes_avme.rou.xml (that one scaled to the live counts of the cameras; counts of another day "
                     "than the lights: see demand_avme)")
ap.add_argument("--official-limits", action="store_true", help="Hamburg's official speed limits at the recorded hour")
ap.add_argument("--crossings", action="store_true", help="the advice does not speed up just before zebra crossings")
ap.add_argument("--warmup", type=float, default=0.0, help="minutes at the start whose trips are not in 'measured'")
ap.add_argument("--unknown-lights", choices=["block", "ignore"], default="block",
                help="a light without data: block the advice for the lights beyond it (default) or skip it (old)")
ap.add_argument("--unknown-kmh", type=float, default=None,
                help="km/h: cap the speed at which a light without data is crossed (default: no cap)")
ap.add_argument("--activation", type=float, default=None,
                help="m: a light is advised only from this distance (default: no limit, the old behaviour)")
ap.add_argument("--forecast-margin", type=float, default=None,
                help="s from both edges of a forecast green (default: the usual 1 s)")
ap.add_argument("--likely-margin", type=float, default=None,
                help="s from both edges of a suspected (not certain) green (default: the usual 1 s)")
ap.add_argument("--no-quality", action="store_true", help="do not measure the forecast's live quality (old behaviour)")
ap.add_argument("--quality-certain", type=float, default=0.9, help="live quality from which a forecast counts as certain")
ap.add_argument("--quality-min", type=float, default=0.5, help="live quality below which a forecast is not used")
ap.add_argument("--classes", action="store_true", help="certain and probable green seconds instead of one threshold (N°36)")
ap.add_argument("--p-certain", type=float, default=0.95, help="green probability from which a second is certain")
ap.add_argument("--p-probable", type=float, default=0.5, help="green probability from which a second is probable")
ap.add_argument("--unsure", type=float, nargs=2, default=(0.3, 0.7), metavar=("LO", "HI"),
                help="probabilities strictly between these are never green")
ap.add_argument("--predictor", choices=["profile", "cluster"], default="profile",
                help="forecast from all recent cycles, or from the group of similar cycles (N°3)")
ap.add_argument("--cluster-later", choices=["profile", "largest"], default="profile",
                help="with --predictor cluster: cycles after the running one from the profile or the largest group")
ap.add_argument("--feed-delay", type=float, default=0.0,
                help="s: Hamburg's feed is this late (N°12): older than 5 s the windows are shifted and uncertain, older than 30 s absent")
ap.add_argument("--feed-dropout", type=float, default=0.0,
                help="gaps of 5-60 s in the feed, about this many an hour (N°12; same gaps for the same seed)")
ap.add_argument("--orari-salva", default=None, metavar="FILE",
                help="at the end save the confirmed timings learnt from the cars to this JSON, by band and kind of day (N°10)")
ap.add_argument("--orari-carica", default=None, metavar="FILE",
                help="start the lights learnt from the cars from the timings saved here, for this band and day (N°10)")
ap.add_argument("--drain", type=float, default=0.0,
                help="minutes at most to empty the network after --minutes, with no new cars (0: stop at once)")
ap.add_argument("--glosa-range", type=float, default=100.0, help="sumo-glosa: m before the line where the device acts")
ap.add_argument("--glosa-min-speed", type=float, default=5.0, help="sumo-glosa: m/s, lowest speed it asks for")
ap.add_argument("--glosa-max-speedfactor", type=float, default=1.0, help="sumo-glosa: highest speed, times the limit")
ap.add_argument("--tripinfo", default=None, help="write SUMO's tripinfo output here")
a = ap.parse_args()
glosa = {"range": a.glosa_range, "min-speed": a.glosa_min_speed, "max-speedfactor": a.glosa_max_speedfactor}
glosa_label = f"_g{a.glosa_range}_{a.glosa_min_speed}_{a.glosa_max_speedfactor}" if a.mode == "sumo-glosa" else ""
w = HamburgWorld(scenario=a.scenario, penetration=0.0 if a.mode == "none" else a.penetration, forecast="oracle" if a.mode == "oracle" else "predict",
                 seed=a.seed, label=f"exp_{a.seed}_{a.mode}_{a.threshold}_{a.scenario}_{a.no_gaps}_{a.no_left_gaps}_{a.inconsiderate}_{a.no_learn}_{a.no_queue}_{a.replan}_{a.learner}_{a.confirm_cycles}_{a.no_confirm_clean}_{a.slow_traffic}_{a.slow_standing_only}_{a.slow_min_gap}_{a.slow_min_kmh}_{a.follow_shown}_{a.display_up}_{a.vehicle_mix}_{a.profiles}_{a.turns}_{a.commit}_{a.gps}_{a.gps_max_sigma}_{a.gps_sigma}_{a.gps_delay}_{a.occupancy}_{a.penetration}_{a.no_quality}_{a.quality_certain}_{a.quality_min}_{a.classes}_{a.p_certain}_{a.p_probable}_{a.unsure[0]}_{a.unsure[1]}_{a.predictor}_{a.cluster_later}_{a.unknown_lights}_{a.unknown_kmh}_{a.activation}_{a.forecast_margin}_{a.likely_margin}_{a.feed_delay}_{a.feed_dropout}_{a.drain}{glosa_label}", scale=a.scale,
                 threshold=a.threshold, road_events=a.road_events, warmup=a.warmup * 60,
                 demand=a.demand, official_limits=a.official_limits, crossings=a.crossings,
                 quality=not a.no_quality, quality_certain=a.quality_certain, quality_min=a.quality_min,
                 classes=a.classes, p_certain=a.p_certain, p_probable=a.p_probable, unsure=tuple(a.unsure),
                 predictor=a.predictor, cluster_later=a.cluster_later,
                 baseline="sumo-glosa" if a.mode == "sumo-glosa" else None, glosa=glosa,
                 feed_delay=a.feed_delay, feed_dropout=a.feed_dropout,
                 extra_args=["--tripinfo-output", os.path.abspath(a.tripinfo)] if a.tripinfo else None)
orari_loaded = 0
if a.orari_carica:
    # The timings saved for the band and the kind of day of the scenario's start, as suspected ones.
    from drivenow.probe_memory import carica_orari, fuso_e_festivi
    tz, festivi = fuso_e_festivi()
    priors = carica_orari(a.orari_carica, w.T0, tz, festivi, lambda u: u - w.T0)
    for edge, tm in priors.items():
        w.probe.seed_timing(edge, tm)
    orari_loaded = len(priors)
w.advisor.gap_aware = not a.no_gaps
w.advisor.unknown_lights = a.unknown_lights
w.advisor.unknown_entry = None if a.unknown_kmh is None else a.unknown_kmh / 3.6
w.advisor.activation = a.activation
w.advisor.forecast_margin, w.advisor.likely_margin = a.forecast_margin, a.likely_margin
# How often the advice stopped at a light without data (N°1) or at the activation distance (N°4).
note_counts = {"advice": 0, "unknown": 0, "far": 0}
_advise = w.advisor.advise


def _counted(*args, **kw):
    adv, nc = _advise(*args, **kw)
    note_counts["advice"] += 1
    for key in ("unknown", "far"):
        if any(n.startswith(key + ":") for n in adv.notes):
            note_counts[key] += 1
    return adv, nc


w.advisor.advise = _counted
w.advisor.gap_left_turns = not a.no_left_gaps
w.advisor.considerate = not a.inconsiderate
w.learn_lights = not a.no_learn
w.advisor.queue_aware = not a.no_queue
w.advisor.slow_traffic = a.slow_traffic
w.follow_shown = a.follow_shown
w.vehicle_mix = a.vehicle_mix
w.advisor.turns = a.turns
w.advisor.commit_distance = a.commit
w.profiles = a.profiles
w.gps, w.gps_max_sigma = a.gps, a.gps_max_sigma
w.occupancy_source = a.occupancy
w.det_offset = a.det_offset
if a.gps_sigma is not None:
    w.gps_options["sigma_pos"] = a.gps_sigma
if a.gps_delay is not None:
    w.gps_options["delay"] = a.gps_delay
if a.display_up is not None:
    w.display_options = {"deadband_up": a.display_up / 3.6, "quick_up": True}
w.advisor.slow_moving = not a.slow_standing_only
if a.slow_min_gap is not None:
    w.advisor.slow_min_gap = a.slow_min_gap
if a.slow_min_kmh is not None:
    w.advisor.slow_min_speed = a.slow_min_kmh / 3.6
if a.learner == "levels":   # also suspected timings, used for small changes only
    w.probe.levels, w.probe.confirm_cycles, w.probe.confirm_clean = True, 8.0, True
if a.learner == "old":      # timings never dropped, as before the check of recent reports
    w.probe.check = False
t0 = time.time()
# Mean speed on the main roads' edges after the warm-up, every 5 s, against their limit: to be
# set beside Hamburg's traffic state (Verkehrslage), see tools/hamburg_verkehrslage_check.py.
main_edges = [e.id for e in w.net.edges.values() if e.name in w.main_roads]
speed_sum = {e: [0.0, 0] for e in main_edges}
for i in range(int(a.minutes * 60 / w.dt)):
    if a.replan is not None and i == int(a.replan * 60 / w.dt):
        w.replan(seed=a.seed)
    w.step()
    if w.t >= a.warmup * 60 and i % 25 == 0:
        for e in main_edges:
            if w.conn.edge.getLastStepVehicleNumber(e):
                acc = speed_sum[e]
                acc[0] += w.conn.edge.getLastStepMeanSpeed(e)
                acc[1] += 1
    if i % 3000 == 0:
        print(a.mode, round(w.t), "s, vehicles", len(w.vehicles), "wall", round(time.time() - t0), flush=True)
pending_at_end = len(w.conn.simulation.getPendingVehicles())
in_network_at_end = len(w.vehicles)
if a.drain > 0:
    w.generate_until = a.minutes * 60
    w.run_until_empty(a.drain * 60)
else:
    w.finish()
grp = w.stats[a.mode != "none"]
res = {"scenario": a.scenario, "mode": a.mode, "seed": a.seed, "gaps": not a.no_gaps, "left_gaps": not a.no_left_gaps, "considerate": not a.inconsiderate, "learn": not a.no_learn, "queue": not a.no_queue, "slow_traffic": a.slow_traffic, "follow_shown": a.follow_shown, "vehicle_mix": a.vehicle_mix, "profiles": a.profiles, "turns": a.turns, "commit": a.commit, "display_up": a.display_up, "slow_moving": w.advisor.slow_moving, "slow_min_gap": w.advisor.slow_min_gap, "slow_min_speed": w.advisor.slow_min_speed, "replan": a.replan, "learner": a.learner, "confirm_cycles": w.probe.confirm_cycles, "confirm_clean": w.probe.confirm_clean, "timings_dropped": len(w.probe.drops), "threshold": a.threshold, "quality": not a.no_quality, "quality_certain": a.quality_certain, "quality_min": a.quality_min, "forecast_calls": dict(w.forecast_calls), "classes": a.classes, "p_certain": a.p_certain, "p_probable": a.p_probable, "unsure": list(a.unsure), "predictor": a.predictor, "cluster_later": a.cluster_later, "minutes": a.minutes, "scale": a.scale, **grp.summary(),
       "still_in_network": len(w.vehicles), "along_corridor": w.corridor_stats[a.mode != "none"].summary()}
if w.learnt:
    def err(i, j):
        e = [abs(x[j] - x[i]) for x in w.learnt if x[j] is not None]
        return {"cars": len(w.learnt), "learnt": len(e), "mean_abs_error": round(sum(e) / len(e), 3) if e else None}
    res["learnt_coast"] = err(0, 1)
    res["learnt_accel"] = err(2, 3)
if w.gps_errors:
    e = sorted(abs(x) for x in w.gps_errors)
    res["gps"] = a.gps
    res["gps_error_m"] = {"median": round(e[len(e) // 2], 1), "p90": round(e[int(0.9 * len(e))], 1),
                          "mean_signed": round(sum(w.gps_errors) / len(w.gps_errors), 1)}
res["occupancy"], res["penetration"] = a.occupancy, a.penetration
# Piano N°6: how the cars were counted.
res.update({"drain_min": a.drain, "end_s": round(w.t, 1), "in_network_at_minutes": in_network_at_end,
            "pending_at_minutes": pending_at_end, "teleports": w.teleports, "departed": w.departed,
            "count": "every car (time from the scheduled departure; unfinished counted)"})
if a.mode == "sumo-glosa":
    res.update({"glosa": glosa, "glosa_equipped": w.glosa_equipped})
if w.queue_errors:
    def qerr(xs):
        n = len(xs)
        return {"samples": n, "true_mean": round(sum(b for _, b in xs) / n, 2),
                "mae": round(sum(abs(e - b) for e, b in xs) / n, 2), "bias": round(sum(e - b for e, b in xs) / n, 2)}
    res["queue_error"] = {g: {k: qerr(v) for k, v in d.items()} for g, d in w.queue_errors.items()}
    if "avme" in {k for d in w.queue_errors.values() for k in d}:
        # the counts of a quarter are used only after it is over: the first 15 minutes have no rate (voce 69)
        res["avme"] = {"count_edges": w.count_edges, "needs_warmup_min": 15, "warmup_ok": a.warmup >= 15}
    res["loops"] = [{"thing": th, "emulated": em, "recorded": rec} for th, em, rec in w.loop_counts()]
res["unequipped"] = w.stats[False].summary() if a.mode != "none" else None
res["warmup_min"] = a.warmup
res["unknown_lights"], res["unknown_kmh"], res["activation"] = a.unknown_lights, a.unknown_kmh, a.activation
res["forecast_margin"], res["likely_margin"] = a.forecast_margin, a.likely_margin
# The cars of the run: the hash of the routes file (the same for every case with this scenario, demand and scale).
import hashlib
res["routes_sha256"] = hashlib.sha256(open(w._route_file, "rb").read()).hexdigest()
orari_saved = 0
if a.orari_salva:
    from drivenow.probe_memory import fuso_e_festivi, salva_orari
    tz, festivi = fuso_e_festivi()
    orari_saved = salva_orari(w.probe, a.orari_salva, lambda t: w.T0 + t, w.T0 + w.t, tz, festivi)
res["orari_loaded"], res["orari_saved"] = orari_loaded, orari_saved
res["feed_delay"], res["feed_dropout"] = a.feed_delay, a.feed_dropout
res["advice_notes"] = note_counts
# N°11: recorded cycles left out of the forecast because of impossible colour sequences.
disc = {str(ds): w.predictor.discarded_cycles(ds) for ds in w.predictor._discarded if w.predictor.discarded_cycles(ds)}
res["discarded_cycles"] = {"total": sum(disc.values()), "per_signal": disc}
res["measured"] = {"drivenow": w.measured[True].summary() if a.mode != "none" else None,
                   "others": w.measured[False].summary()}
res["road_events"] = a.road_events
res["main_edge_speed_share"] = {e: round(sv / n / w.net.edges[e].speed, 3) for e, (sv, n) in speed_sum.items() if n}
if a.demand == "avme":
    from drivenow.hamburg.world import demand_note
    res["demand_avme"] = demand_note(w._data_dir, "avme")   # says the counts are of another day than the lights
res.update({"demand": a.demand, "official_limits": a.official_limits, "crossings": a.crossings,
            "official_limit_edges": len(w.official_limits), "crossing_edges": len(w.crossings),
            "loaded_trips": len(w.routes)})
if a.road_events:
    res["road_events_on_network"] = [{"kind": e.kind, "blocked": e.blocked, "lanes_closed": e.lanes_closed,
                                      "edges": len(e.edges), "text": e.text[:80]} for e in w.road_events]
    res.update({"events_in_force_at_start": sum(w._applied.values()), "zone_speeding_s": round(w.zone_speeding, 1),
                "zone_time_s": round(w.zone_time, 1), "rerouted": w.rerouted, "no_way_round": w.no_way_round})
w.close()
if a.tripinfo:
    with_device, trips = glosa_in_tripinfo(a.tripinfo)
    res["tripinfo"] = {"with_glosa_device": with_device, "trips": trips}
print(json.dumps(res))
if a.out:
    json.dump(res, open(a.out, "w"))
