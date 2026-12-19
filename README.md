# DriveNow

🇬🇧 English · 🇮🇹 [Italiano](README.it.md)

**Try the live demo: <https://lorenzomp7.github.io/DriveNow/>** (Hamburg, Willy-Brandt-Straße).

**The right speed, so you never have to brake.** DriveNow computes, in real
time, for every stretch of road and every car, the speed band (minimum and
maximum) that gets you to the next traffic light **when it is green**, without
ever having to brake. For roundabouts and priority junctions it instead
computes the maximum speed from which simply lifting your foot is enough to
arrive at the right speed.

Example: the light turns green in one minute. Instead of driving at 50 km/h,
stopping and starting again, DriveNow tells you to slow down to, say, 31 km/h
(band 24–36): if you hold it, you reach the stop line just as the light turns
green. In the literature this technique is called GLOSA (*Green Light Optimal
Speed Advisory*).

Why it pays off, with the numbers (accelerating or braking, clutch or gear):
[fuel and energy consumption](docs/consumi.md) (in Italian).

> Note: the detailed technical documents in `docs/` are written in Italian.
> This README is a full English translation of [README.it.md](README.it.md).

![DriveNow map](docs/screenshot.png)

## How to use it

All you need is Python 3.9+, with no external dependencies:

```bash
python -m drivenow.server
```

Then open <http://localhost:8000>. The map updates 5 times a second:

- **the roads are coloured** with the speed band valid from that point on:
  green means that at the speed limit you arrive on green, orange that you
  have to slow down (the label, for example `18–35`, says by how much), red
  that a red light is unavoidable, purple that there is a roundabout or a
  priority junction;
- **the traffic lights** show their colour and the seconds to the next change.
  When you follow a car, only the next two on its route stay highlighted (the
  first with a white ring); the others fade and lose their seconds. The
  "Only its route" button shows them all again;
- **the "Your vehicle" panel** follows a car and gives it advice the way a
  driver would see it: recommended speed, band, next junction, countdown of the
  traffic light and, under "Then", the light after that. In front of a traffic
  light (or a priority junction) it says what to do with the pedal, comparing
  the car's speed with the band: «↑ Accelerate to 38 km/h: you arrive on
  green», «= Right speed», «↓ Lift your foot until 31 km/h» or «⏱ The green
  cannot be caught: let the car roll». To a car stopped in a queue it says
  «In a queue: set off calmly» (neither «Accelerate» nor «slow down»); with a
  green that is only probable, «Green estimate uncertain», never «you arrive on
  green»; near zebra crossings or a closed road their own texts remain
  («Zebra crossing in N m: do not accelerate»). The switch to «Accelerate» or
  «Right speed» is shown after 1 s, so the headline does not flicker at the edge
  of the band; the caution messages («In a queue», «Green estimate uncertain»,
  «Lift your foot», «The green cannot be caught») appear immediately.
  If the data from the server stops, after 2 s the panel turns grey
  («Connection lost») and after 5 s the advice disappears, also from the map,
  until the connection returns (thresholds adjustable with
  `?stale_grey=2&stale_hide=5`, the grey never below 1.5 s). The server sends a
  frame at least every second, even with the simulation paused, so a pause does
  not look like a lost connection;
- **the comparison** measures stops, braking, energy wasted in the brakes and
  travel time of the cars that follow the advice versus those that do not.
  Every car counts: a car that cannot enter a full road waits at the entrance
  and that wait is part of its travel time (see
  [How cars are counted](#how-cars-are-counted-every-car-counts)).

Click a car to follow it, mouse wheel to zoom, drag to move around.

### Online on the VM

The demo (page and API together) runs on the Oracle Cloud VM shared with the
other projects, with Hamburg, Willy-Brandt-Straße live: real map and real
traffic lights from the recorded hour of 14/09/2023 (see "Real data: Hamburg"),
simulated with SUMO (`--hamburg willy-brandt`) and restarted from scratch every
hour (`--restart-every 3600`), with the same speed and share of DriveNow cars.
Every hour it restarts with empty roads and the traffic fills up in the first
few minutes. Address: `https://drivenow.<VM IP with dashes>.sslip.io`. The IP is
not written in the repo, which is public: it lives only in the `VM_HOST` secret
(checked by `tests/test_vm_host.py`).

| Where | Name | Content |
|---|---|---|
| Secret | `VM_HOST` | IP of the VM (a secret and not a variable: GitHub hides it in the logs) |
| Secret | `VM_SSH_KEY` | DriveNow's private deploy key (`drivenow_deploy`) |
| Secret | `DRIVENOW_ADMIN_TOKEN` | administrator code (at least 16 characters: letters, digits, `-`, `_`) |

- `deploy/Dockerfile` and `deploy/compose.yml`: `drivenow` container (port 8000)
  with SUMO (`deploy/requirements.txt`) on the VM's `web` network, at most
  512 MB and one CPU (measured: about 160 MB and a third of a CPU in the busiest
  hour); no volume, the state stays in memory.
- `.github/workflows/deploy-backend.yml`: on every push to `main` that touches
  `drivenow/`, `web/` or `deploy/` (or by hand from Actions) it runs the tests,
  sends the package to the VM's gate ([GateVM](https://github.com/lorenzomp7/GateVM),
  project `drivenow`) and checks `/api/fleet` and the page.
- **Website on GitHub Pages** (`.github/workflows/pages.yml`): the `web/` page
  is published at <https://lorenzomp7.github.io/DriveNow/> and takes the map,
  the live simulation and the administrator code from the demo on the VM.
  `tools/config_pages.py` writes `config.js` with the VM's address (built from
  the `VM_HOST` secret, never written in the repo) and, as a fallback, the
  Render one.
- **Fallback on Render** (`render.yaml`): same image as the VM
  (`deploy/Dockerfile`), Free plan (0.1 CPU, 512 MB), service `DriveNow` in
  Frankfurt with its own address (`RENDER_HOST`, default
  `drivenow-lx2v.onrender.com`). It goes to sleep after 15 minutes without
  requests and when it wakes up the simulation restarts from scratch, and with
  so little CPU it may stutter. The page switches to Render by itself when the
  VM does not answer and goes back to the VM as soon as it answers again; the
  «Sentinella VM» (`sentinella.yml`) keeps Render awake while the VM is down.
  The administrator code on Render is set by the «Chiavi su Render» workflow
  (`chiavi-render.yml`) from the `DRIVENOW_ADMIN_TOKEN` secret, the same as on
  the VM. Both servers accept requests from the website
  (`DRIVENOW_ALLOWED_ORIGINS`).
- The public key of `drivenow_deploy` is bound to the VM for this project only
  with `sudo deploy-gate-add-key drivenow`.
- Only the administrator changes speed, share of DriveNow cars and traffic: in
  the page, under the sliders, «Administrator code» with the value of the
  `DRIVENOW_ADMIN_TOKEN` secret (the browser remembers it until you press
  «Log out of administrator»). Everybody else sees the sliders locked, following
  the values chosen by the administrator. The server checks the code on every
  change (`X-Admin-Token`, otherwise 401); locally, without the
  `DRIVENOW_ADMIN_TOKEN` variable, the sliders stay free as before. Every
  restart of the container starts from scratch.

### With the Traffc_light_control networks

DriveNow was born from the Traffc_light_control repository (now retired): it
uses its 1×1, 2×2, 3×3 and 4×4 grid SUMO networks (`.net.xml`, copied into
`data/sumo/`) and can run the traffic directly in SUMO through TraCI.

```bash
python -m drivenow.server --net data/sumo/3_3_intersections.net.xml          # built-in simulator
```

```bash
pip install eclipse-sumo traci
python -m drivenow.server --sumo --net data/sumo/3_3_intersections.net.xml   # traffic in SUMO
```

With `--sumo --gui` `sumo-gui` opens as well.

In the base repository the traffic lights are controlled by an agent (PPO or
rules) that decides step by step: that is why in the network file the phases
last 100000 seconds, and future times cannot be known. DriveNow therefore
installs in SUMO the fixed cycle of the repository's `CycleRuleSet` (20 s of
green per direction plus 3 s of yellow), so that the forecast and what SUMO does
are the same thing. A test checks it by comparing every step.

### Traffic lights controlled by the PPO agent

With `tools/ppo_bench.py` the traffic lights of the 2×2 grid are really
controlled by the PPO agent of the repository Traffc_light_control comes from
(trained with `tools/ppo_train.py`, weights kept outside the repo), and the
advice receives only the windows the agent is committed to
(`drivenow/committed.py`: minimum green, next decision, yellow, maximum green).
On the same vehicles, three seeds: no false promised green; with the plan known
the advice removes 90 % of the stops, with the agent the stops do not go down
but the energy in the brakes does (12–31 %); using only the certain windows with
an agent that has a minimum green costs 9 % of time, certain + probable does
not. These numbers predate the rule on the light without data (point 8 of "How
the calculation works"), which changes the «certain only» cases: to redo them
identical use `--unknown-lights ignore`. Details, commands and limits in
[docs/ppo-semafori.md](docs/ppo-semafori.md) (in Italian).

### Integrated repositories (`third_party/`)

Three repositories of the Plan are inside DriveNow as git submodules, pinned to
a commit:

| Folder | Repository | Licence | Used by |
|---|---|---|---|
| `third_party/ppo-traffic-light` | [MagMueller/Multi-Agent-Distributed-PPO-Traffc-light-control](https://github.com/MagMueller/Multi-Agent-Distributed-PPO-Traffc-light-control) | none declared: only linked, not copied | `tools/ppo_train.py`, `tools/ppo_bench.py` (weights in `data/ppo/`) |
| `third_party/flameox` | [morluto/flameox](https://github.com/morluto/flameox) | MIT | profiling, `tools/sim_profile.py` |
| `third_party/rea` | [morluto/REA](https://github.com/morluto/REA) | MIT | app profiles from the APK, `tools/app_scan.py` |

```bash
git submodule update --init --depth 1          # download the three repos
python tools/devtools.py setup ppo flameox rea # environments and tools in .tools/
python tools/devtools.py run ppo               # PPO comparison (docs/ppo-semafori.md)
python tools/devtools.py run flameox           # simulator profile (docs/operational.md)
```

The server (`python -m drivenow.server`) does not need them.

### Options

| Option | Default | What it does |
|---|---|---|
| `--net FILE` | demo town | SUMO network to load |
| `--sumo` | no | runs the traffic in SUMO |
| `--gui` | no | with `--sumo`, also opens `sumo-gui` |
| `--hamburg [SCENARIO]` | no | real Hamburg corridor: `gaertnerstrasse` (default) or `willy-brandt` (needs SUMO) |
| `--forecast predict\|oracle` | `predict` | with `--hamburg`: forecast the lights from the past, or use the recorded future (oracle, experiments only) |
| `--predictor profile\|cluster` | `profile` | with `--hamburg`: forecast from all recent cycles, or from the group of similar cycles |
| `--restart-every S` | 0 (never) | start again from the beginning when the scenario clock reaches S seconds (`--hamburg` covers one recorded hour: 3600), keeping speed and share of DriveNow cars |
| `--speed N` | 1 | simulation speed (1 = real time) |
| `--penetration P` | 0.5 | share of cars that follow DriveNow (0–1) |
| `--demand N` | 240 | cars/hour for each entry road |
| `--duration S` | 7200 | with `--sumo`, seconds of traffic to generate |
| `--seed N` | 1 | traffic seed |
| `--host H` | `127.0.0.1` | address the server listens on |
| `--port N` | 8000 | server port |
| `--autopilot` | no | DriveNow cars drive themselves with their own sensors (built-in simulator) |
| `--sensors S` | camera+radar | `perfect`, `radar`, `camera`, `camera+radar`, `camera+radar+lidar` |
| `--weather W` | clear | `clear`, `night`, `rain`, `fog` |
| `--no-light-timing` | no | with `--autopilot`: traffic light timings unknown, only the camera reads them |
| `--control C` | fixed | built-in simulator: `fixed` (the town's plans), `maxpressure` or `longest` (each light with two or more greens decides every 5 s: green 10–60 s, yellow 3 s plus the plan's all red); not with `--sumo` or `--hamburg`. Its advice uses only the certain green windows (no probable ones: a red without a certain window means "stop") |
| `--double-parking N` | 0 | N cars an hour stop in the lane for 15–40 s |
| `--pedestrians N` | 0 | N pedestrians an hour per crossing (mid-street on the roads longer than 150 m) |

Speed, DriveNow share and traffic can also be changed from the panel.

## How the calculation works

All the calculation lives in `drivenow/glosa.py`, separate from the map and
the simulation.

1. **Green windows.** From the traffic-light plan (`drivenow/signals.py`) the
   future green intervals for the car's lane are derived.
2. **Margins and traffic.** Every window is narrowed: you arrive at least 1 s
   after the green starts and at least 1 s before the yellow. If there is a
   queue, the "useful" green starts 2 s later plus 2 s for every car in the
   queue. If a moving car is ahead, you cannot arrive before it plus 1.5 s.
   Yellow never counts as green: DriveNow never advises going through yellow.
3. **Model without braking.** To change speed the driver does not brake: if
   they have to slow down they lift their foot and the car decelerates by
   itself (about 0.7 m/s²); if they have to speed up they do so at 1.3 m/s².
   The arrival time at the line takes this transition into account.
4. **Band.** All the speeds between 15 km/h and the limit that bring the car to
   the line inside a green window are searched. The ends of the band are found
   by bisection, because the arrival time always drops as the speed grows.
5. **Recommended speed.** Inside the band the aim is to arrive 1.5 s after the
   start of the useful green. Aiming at a time, and not at a point of the band,
   makes the advice stable: whoever follows it receives the same number at the
   next update.
6. **Roundabouts and priority junctions.** The maximum speed is the one from
   which, lifting the foot, you reach the entrance at 25 km/h (20 km/h for a
   priority junction): `v = √(v_entry² + 2·0.7·d)`.
7. **Gaps in the main road.** At a priority junction DriveNow looks at the cars
   on the main road, up to 150 m per side, and computes when the junction is
   free: from 3.5 s before to 1.5 s after each car passes, it is occupied. If at
   the usual speed you arrive in a gap, the advice stays the cap of point 6.
   Otherwise it is the speed band that brings you to the junction in the next
   gap, as for a green; if no reasonable speed gets there, the car is left to
   roll to the line. Whoever turns right gives way only to those going in the
   same direction; whoever turns left leaving the main road gives way to the
   traffic coming from the opposite side. If a car follows closer than 30 m,
   there is no early slowing down: it would force the follower to brake. It is
   necessary to know where the cars on the main road are: a sensor at the
   junction or the cars themselves sharing their position.

8. **Traffic light without data ahead.** A traffic light about which nothing is
   known (no data, no forecast, reported as faulty) may be red. DriveNow uses no
   traffic light beyond it: the advice stays «drive normally» (or the cap of a
   roundabout, a queue or a roadwork before it) and the panel says «Traffic
   light without data in X m: drive according to the light»
   (`Advisor.unknown_lights = "block"`, default; `"ignore"` is the previous
   behaviour, which skipped it). Beyond that light only the caps that lower the
   speed count (a stopped queue, a roundabout, a priority junction), never a
   green. A stopped queue in front of that traffic light or just beyond it makes
   the car roll up to the queue, even if further on there is a light with data.
   With `turns="common"` one exit without data is enough for the light to be
   without data.
9. **How far away the advice starts.** `Advisor.activation` (metres, default no
   limit beyond the 700 m of `lookahead`): beyond that distance the traffic
   light is not advised, the panel only says «Traffic light in X m» and the map
   colours the approach only from there. Measurements in «Traffic light without
   data, activation distance and margins».
10. **Margin depending on the source.** The margins of point 2 can be wider for
    the windows that are a statistical or learned forecast
    (`Advisor.forecast_margin`) and for those that are only probable, not certain
    (`Advisor.likely_margin`). By default they stay 1 s: measurements in
    «Traffic light without data, activation distance and margins».

If no speed catches the green, the advice is to let the car roll to the line, so
you arrive slowly and without sudden braking.

The map (`Advisor.speed_field`) uses the same calculation for a car already
travelling at constant speed, every 20 m of every stretch that leads to a
traffic light, a roundabout or a priority junction.

## Results in simulation

Simulated traffic with 100% of the cars on DriveNow versus 0%, mean values per
finished car, **every car counted** (see
[How cars are counted](#how-cars-are-counted-every-car-counts)):

| Network | Stops | Brakings | Energy in the brakes | Travel time | Cars finished / total |
|---|---|---|---|---|---|
| Demo town (built-in simulator) | 1.34 → 0.59 | 2.73 → 1.55 | 98 → 25 kJ | 108 → 113 s (+5%) | 1,306 / 1,306 |
| 2×2 grid of the base repo (SUMO) | 1.43 → 0.23 | – | 152 → 20 kJ | 95 → 99 s (+4%) | 1,177 / 1,177 |
| 3×3 grid of the base repo (SUMO) | 2.26 → 0.30 | – | 232 → 30 kJ | 134 → 138 s (+3%) | 1,776 / 1,776 |

Common parameters: seeds 1–3 (mean of the three; the standard deviations between
seeds are in `docs/benchmarks/`), no warm-up, step 0.2 s, traffic generated for
30 minutes and then no new cars until the network is empty (at most another 30
minutes; in all runs it emptied, so no unfinished car). Demo town: 220
cars/hour per entry (`tools/demo_experiment.py`, results in
`docs/benchmarks/demo-conteggio.*`). Grids: 300 cars/hour per entry, known fixed
cycle, «100%» = DriveNow with the known plan (`tools/ppo_bench.py --cases
fixed::none fixed::plan`, results in `docs/benchmarks/glosa-2x2.*` and
`glosa-3x3.*`); `ppo_bench` does not count brakings, hence the dash. In every
case the same cars (same seeds and same routes file) in the two groups.

With the previous counting the demo town gave 1.34 → 0.59 stops, 99 → 25 kJ and
108 → 112 s: the same conclusions, but on fewer cars. With the old counting the cars in front of
an occupied entrance were never generated (about 3%: 1,265 cars entered per seed against 1,306 with the
new counting) and, without draining, 77 cars per seed (about 6%) were still on the road at the end
(1,188 finished trips). Means of the three seeds without DriveNow cars, see `docs/benchmarks/demo-conteggio-vecchio.*`.

Demo-town cars (Piano item 9): the cars that ask to enter (time, entry, route) are now made in
advance from seed and demand, with a random stream per entry and 10-minute block, and whether a car
follows DriveNow depends only on seed and car number (`simulation.equipped`, the same rule as in SUMO).
So the cases compared get the same cars, and with a share between 0% and 100% the cars at 30% are among
those at 60%. Each run records seed, demand, share, minutes, warm-up and `arrivals_sha256` (the same for
0% and 100%). The numbers moved because the random draws changed: before, 1.38 → 0.63 stops,
2.81 → 1.65 brakings, 99 → 27 kJ, 110 → 115 s, 1,357 cars per seed (kept in
`docs/benchmarks/demo-conteggio-prima-arrivi.*`); after, those of the table above. Same conclusions.
The three-controller comparison (`docs/benchmarks/demo-controllori.*`) was redone the same way (the
previous one is in `demo-controllori-prima-arrivi.*`).

The small increase in travel time has two causes. Whoever follows DriveNow
slows down before roundabouts instead of braking at the last moment. And never
takes advantage of the yellow, whereas in the simulation normal drivers do.

In the demo town more stops remain than in SUMO because there are a roundabout
and a priority junction with real traffic, where stopping is sometimes
unavoidable.

By default only the next traffic light is considered. The calculation can chain
more than one (`max_signals`) to look for a green wave. In simulation, however,
it cost about 3 s per trip without removing stops, because the queues at the
following lights are not predictable.

### How cars are counted: every car counts

As in GreenWave, in the comparisons no car disappears and the wait to enter
counts (Plan N°6):

- **Travel time from the entry request.** In the built-in simulator a car
  generated when its entrance is occupied waits in a queue outside the network
  instead of disappearing; in SUMO the time starts at the departure scheduled in
  the routes file (`departDelay` included). The time from entering the network
  only stays in `travel_time_on_road`, the wait in `insertion_delay`.
- **End of generation and draining.** The comparison tools stop generating cars
  at the stated duration and carry on until the network is empty, with a cap
  (`--drain` in `tools/hamburg_experiment.py`, `--until` in
  `tools/ppo_bench.py`, `--drain` in `tools/demo_experiment.py`).
- **Unfinished cars counted.** At the cap, the cars still in the network and
  those still waiting to enter are reported as `unfinished` (of which
  `unfinished_waiting` never entered), with `vehicles_total` = finished +
  unfinished. Cars removed by SUMO because of a closure without alternatives
  are counted too. `travel_time_all` is the mean over all cars, with the
  unfinished ones counted only up to the end: a lower bound.
- **Warm-up.** In the Hamburg and WZDx worlds a car is «measured» if it asked to
  enter after the warm-up, not if it entered after.
- **Live server.** The server runs endlessly: there the entry queue is limited
  to 50 cars per entry (beyond that they are discarded and counted in
  `rejected`).

`SimConfig(entry_queue=False)` and `tools/sim_profile.py sim --old-count` redo
the previous counting (same fingerprint of the earlier results); in the SUMO
worlds `SumoWorld(old_count=True)` does it. `demo_experiment.py`,
`perception_experiment.py`, `wzdx_experiment.py` and `record_replay.py` (demo
town) also have `--old-count`; without it, the tools close the counting with
`finish()` or, with `--drain MIN`, empty the network first. `probe_accuracy.py`
does not count trips and does not change. **The tables of the other sections
(Hamburg, WZDx, self-driving cars, `docs/ppo-semafori.md`) were measured with the
previous counting** (finished trips only, time from entering the network) and
have not been redone, except where indicated.

### Comparison with SUMO's GLOSA

SUMO has its own GLOSA device (`device.glosa`): to the cars that have it, it
gives a speed to reach the traffic light on green, reading the traffic light
programme in SUMO, starting from a distance `range` (100 m by default). It is a
ready-made, documented GLOSA, hence a reference to understand how much of the
benefit comes from DriveNow's choices (lifting the foot instead of braking,
margins, queues, gaps) and how much from GLOSA itself (Plan N°8).

Base-repo grids, fixed cycle (both SUMO and DriveNow know the programme: a
like-for-like comparison), 300 cars/hour per entry for 30 minutes then draining,
seeds 1–3, every car counted (all finished in every run), 100% of the cars with
the stated advice:

| Network | Advice | Stops | Energy in the brakes | Time |
|---|---|---|---|---|
| 2×2 | none | 1.43 ± 0.03 | 152 ± 2 kJ | 95.0 ± 0.9 s |
| | SUMO GLOSA, 100 m | 1.33 ± 0.03 | 153 ± 2 kJ | 94.8 ± 0.8 s |
| | SUMO GLOSA, 300 m (sensitivity) | 0.17 ± 0.02 | 120 ± 3 kJ | 93.7 ± 1.0 s |
| | DriveNow (known plan) | 0.23 ± 0.04 | 20 ± 1 kJ | 99.1 ± 1.8 s |
| 3×3 | none | 2.26 ± 0.02 | 232 ± 1 kJ | 134.2 ± 0.7 s |
| | SUMO GLOSA, 100 m | 2.15 ± 0.03 | 234 ± 1 kJ | 134.2 ± 0.7 s |
| | SUMO GLOSA, 300 m (sensitivity) | 0.30 ± 0.02 | 175 ± 1 kJ | 132.9 ± 0.7 s |
| | DriveNow (known plan) | 0.30 ± 0.03 | 30 ± 1 kJ | 138.5 ± 1.2 s |

Mean ± standard deviation across seeds. The device was active on every car (cars
with the device = cars that entered, in every run: 1,128, 1,179 and 1,225 on the
2×2, 1,832, 1,747 and 1,750 on the 3×3). GLOSA parameters: minimum speed 5 m/s,
`max-speedfactor` 1.0 (never above the limit; SUMO's default is 1.1),
`use-queue` off (it requires traffic lights with detectors). The 300 m row is a
declared sensitivity test, not SUMO's default.

- With the default range (100 m) SUMO's GLOSA hardly acts: −5/−7% of stops,
  energy in the brakes unchanged. At 100 m from the line there is little to do.
- With 300 m it removes almost all stops, like DriveNow, and is also a bit
  faster (−1%); but the energy in the brakes drops only by 21–25%, against
  DriveNow's 87%. SUMO's GLOSA reaches the recommended speed with SUMO's driving
  model, that is by braking; DriveNow lifts the foot and lets the speed drop by
  itself. The energy calculation (`record_motion`) is the same for all.
- DriveNow costs 3–4% of time: it does not use the yellow and slows down
  earlier.

Commands (about 10 minutes of computation per network):

```bash
python tools/ppo_bench.py --agent random --net data/sumo/2_2_intersections.net.xml --demand 300 \
    --duration 1800 --until 3600 --warmup 0 --seeds 1 2 3 \
    --cases fixed::none fixed::sumo-glosa fixed::plan --out docs/benchmarks/glosa-2x2
python tools/ppo_bench.py ... --cases fixed::sumo-glosa --glosa-range 300   # sensitivity row
```

(`--agent random` is only there so the PPO is not loaded: with only `fixed`
cases no agent controls the traffic lights.)

## Real data: Hamburg

> The tables in this section were measured with the previous counting (finished trips only, time from entering the network; see [How cars are counted](#how-cars-are-counted-every-car-counts)), except where «every car counted» is stated.

To try DriveNow on real data there are two real scenarios in Hamburg, both in the
rush hour of Thursday 14 September 2023, from 17:00 to 18:00:

- **Gärtnerstraße** (default): Osterstraße → Gärtnerstraße → Breitenfelder
  Straße, about 1.8 km. Almost all the traffic lights on the stretch have real
  data.
- **Willy-Brandt-Straße / Ludwig-Erhard-Straße**, in the centre (about 1.9 km,
  9 signalised junctions with data, many others without).

```bash
pip install eclipse-sumo traci sumolib
python -m drivenow.server --hamburg                 # Gärtnerstraße
python -m drivenow.server --hamburg willy-brandt
```

Where the data comes from:

- **Traffic lights: real.** They are the states recorded second by second by the
  city of Hamburg, in the collection published by TU Dresden. At every step,
  SUMO shows the state recorded at that moment.
- **Map: real.** It comes from OpenStreetMap, converted into a SUMO network. The
  traffic lights are where Hamburg has them; where Hamburg provides no data,
  those from OpenStreetMap remain, with a fixed programme estimated by SUMO.
- **Traffic: partly real.** Where they exist, the volumes are calibrated on the
  counts of Hamburg's detectors in that hour. Where detectors are missing (the
  main axis of Willy-Brandt-Straße, some stretches of Gärtnerstraße) the volume
  is an assumption, written in `scenario.json`. That assumption is low: on the
  main axis it is about 6.6 times (Willy-Brandt-Straße) and 7 times
  (Gärtnerstraße) below the official 2019 volumes (DTV × 9% ÷ 2 per direction).
  There is therefore also a calibrated variant, see "Other open data from
  Hamburg" further below.

Details, sources and licences are in [`data/hamburg/README.md`](data/hamburg/README.md).
Everything can be rebuilt with
`python tools/hamburg_build.py --scenario gaertnerstrasse --cache FOLDER`
(or `--scenario willy-brandt`).

### Traffic light forecast

These traffic lights have a fixed cycle (45–90 s depending on the installation
and the time), but the length of the green varies with the traffic. DriveNow
does not look at the recorded future. For every signal it learns from the last
20 cycles the probability of green at every second of the cycle, and considers a
future second green only if that probability reaches 80%
(`drivenow/hamburg/signals.py`).

The cycle comes from the "second of the cycle" datum that every installation
publishes. That datum, however, has long gaps in the recording: at Gärtnerstraße
it is missing for almost the whole test hour. In that case the cycle is derived
from the green starts of the traffic light itself. If there is no regular cycle
(a main road that turns red only on request), the forecast is the share of time
the light was green in the last half hour. If nothing at all is known, DriveNow
gives no advice for that traffic light nor for those beyond it (point 8 of «How
the calculation works»), instead of treating it as always red.

**Quality measured in real time (point 2 of the Plan).** Like PrioBike's
forecaster, for every signal DriveNow checks every second whether the forecast
made one second earlier was right, using only data that is already past. The
share of correct seconds in the last 120 s is the quality of the moment
(`QualityMonitor` in `drivenow/hamburg/signals.py`):

- from 0.9 up the forecast is considered certain;
- between 0.5 and 0.9 it is «uncertain»: the advice uses it only for small
  changes of speed, as for the still-suspect timings learned from the cars;
- below 0.5 the traffic light is treated as a traffic light without data: no
  advice, no countdown, and on the map a grey circle with «?». In the panel,
  after the merge with change 1, «Traffic light without data» will appear; for
  the traffic lights shown the panel writes «forecast reliable at 93%».

With fewer than 60 comparable seconds (state unknown, no forecast) the quality
is unknown: never certain, but not enough by itself to hide the traffic light.
The thresholds are changed with `--quality-certain` and `--quality-min` of
`tools/hamburg_experiment.py`; `--no-quality` goes back to the previous
behaviour. The oracle has no quality measure, because it is the true data.

**Stale data.** As in PrioBike (quality -1 if the datum is more than 10 minutes
old), if the whole data stream of the scenario records no change for more than
10 minutes, all the forecasts are removed, as below 0.5, until the stream
restarts; the seconds of stale data do not enter the quality. The judgement is
on the whole stream and not on the single signal, because a signal can stay red
for a long time (at Gärtnerstraße the ds 9901 for 3328 s). At
Willy-Brandt-Straße the stream is never silent for more than 7 s; at
Gärtnerstraße the recording has no row from 314 s to 1550 s after the start, so
the forecasts are removed from 914 s to 1550 s. Limit: with a single signal in
the history a stalled stream and a long red cannot be told apart.

**Three classes instead of one threshold (point 36).** With `--classes`
(`HamburgWorld(classes=True)`) the probability of each second is no longer
reduced to yes/no with the 80% threshold, as trafficpilot does: a second is
«certain» green from 95% up, «probable» from 50% up, and never counts as green
if the probability is between 0.3 and 0.7, not even to lengthen a green that is
already on (thresholds `--p-certain`, `--p-probable`, `--unsure`). With the
default values the probable seconds are therefore those from 70% up. The
«probable» windows can change the advice only slightly, in both directions: if
the advice with the probable windows differs by more than 10 km/h from the one
computed with the certain windows alone, or if one of the two is a «stop» and
the other is not, only the certain windows count (`glosa.advise`, field
`Control.sure_windows`, note `probable-dropped:`). By default it is off: see the
measurements below, taken when the limit applied only to slowing down.

**Groups of similar cycles (point 3).** With `--predictor cluster` (also in the
server: `python -m drivenow.server --hamburg willy-brandt --predictor cluster`)
the past cycles are grouped as PrioBike's forecaster does: two cycles belong
together if their green differs by less than 20 seconds. The seconds already
elapsed of the current cycle choose the closest group (the most numerous one on
a tie), and the share of green of that group predicts the rest of the cycle. For
the following cycles the profile of all cycles is used (`--cluster-later
profile`, default) or the most numerous group (`largest`). The default method
stays `profile`. A traffic light that has no recorded data yet has no forecast
(before, it came out as «never green», in effect using the knowledge that the
data would arrive later).

Here is how well the forecast guesses the real state in the test hour
(Willy-Brandt-Straße). Measurement of `tools/forecast_accuracy.py`: the 44
signals of `links.json` present in the recording, one origin every 5 s for 60
minutes from the start of the scenario, only the seconds with a known state. The
table that used to be here (93.4% at 5 s) cannot be reproduced with any
documented set of signals, and has been replaced by this measurement:

| In | 5 s | 15 s | 30 s | 60 s | 90 s |
|---|---|---|---|---|---|
| Correct state | 89.8% | 88.3% | 88.1% | 88.1% | 88.0% |
| Predicted green, was red | 1.3% | 1.5% | 0.5% | 0.5% | 0.5% |
| Real green not predicted | 8.9% | 10.3% | 11.4% | 11.4% | 11.4% |

The dangerous error, promising a green that does not arrive, is rare. The more
frequent one is cautious: a real green that the model does not give as certain.

**Variants (points 2, 36 and 3), same measurement.** Values «correct state /
false promised green / green not predicted», in %:

| Willy-Brandt-Straße | 5 s | 30 s | 90 s |
|---|---|---|---|
| Profile (default) | 89.8 / 1.3 / 8.9 | 88.1 / 0.5 / 11.4 | 88.0 / 0.5 / 11.4 |
| Profile, three classes (certain + probable) | 88.7 / 1.0 / 10.3 | 88.6 / 1.0 / 10.4 | 88.4 / 1.1 / 10.5 |
| Profile, three classes, certain only | 86.5 / 0.2 / 13.3 | 86.5 / 0.2 / 13.3 | 86.6 / 0.2 / 13.3 |
| Groups of cycles, then profile | 90.8 / 2.7 / 6.4 | 88.3 / 1.7 / 10.0 | 88.0 / 0.5 / 11.4 |
| Groups of cycles, then most numerous group | 90.7 / 2.9 / 6.4 | 88.1 / 3.0 / 8.9 | 87.2 / 3.4 / 9.4 |

| Gärtnerstraße | 5 s | 30 s | 90 s |
|---|---|---|---|
| Profile (default) | 96.0 / 1.9 / 2.1 | 95.6 / 2.2 / 2.2 | 95.2 / 2.3 / 2.5 |
| Profile, three classes (certain + probable) | 95.1 / 2.4 / 2.5 | 95.1 / 2.5 / 2.4 | 94.6 / 2.8 / 2.6 |
| Groups of cycles, then profile | 97.1 / 1.6 / 1.3 | 95.4 / 2.4 / 2.2 | 95.2 / 2.3 / 2.5 |
| Groups of cycles, then most numerous group | 97.1 / 1.6 / 1.3 | 95.3 / 2.5 / 2.1 | 94.5 / 3.2 / 2.3 |

At Gärtnerstraße the recording has no row from 314 s to 1550 s: from the moments
when the stream has been silent for more than 10 minutes (from 914 s) the
forecast is removed, and the measurement leaves them out (4826 moments out of
27360; `stale_moments` in the JSON), instead of comparing them with the last
state recorded before the gap.

- The groups of cycles guess the green of the next few seconds more often, but
  at Willy-Brandt-Straße they double the false promised greens at 5–30 s. Using
  the most numerous group for the following cycles as well worsens the long
  horizons; that is why the default of the groups is «then profile», and the
  default method stays the profile.
- The «certain» windows alone almost eliminate the false promised green, but
  lose many true greens: on their own they would be too cautious.

**The real-time quality separates good forecasts from bad ones well** (profile,
correct state and false promised green at 5 s per quality band, with the share
of moments):

| Quality band | Willy-Brandt-Straße | Gärtnerstraße |
|---|---|---|
| From 0.9: certain | 95.3% / 1.0% (74% of moments) | 99.1% / 0.3% (86%) |
| 0.5–0.9: uncertain | 74.4% / 2.0% (26%) | 77.4% / 9.9% (10%) |
| Below 0.5: hidden | no moment | 52.9% / 34.6% (1.8%) |

The rest of the moments have a still unknown quality (fewer than 60 comparable
seconds): 0.1% at Willy-Brandt-Straße, 2% at Gärtnerstraße, right after the
stream resumes.

At Gärtnerstraße, in the moments below 0.5, one time in three the forecast
promises a green that does not arrive: those are the moments that are no longer
shown. The tool's `--check-past` check redoes the forecast on 30 instants with
the recording cut at the instant itself and always gets the same result (only
past data).

### Effect in simulation

The comparison is between 0% and 100% of DriveNow cars. The "oracle" uses the
recorded future in place of the forecast on the 9 installations with data and
indicates the maximum obtainable with a perfect forecast. As a reference there is
also SUMO's GLOSA (see [Comparison with SUMO's GLOSA](#comparison-with-sumos-glosa)).
These measurements, like the other Hamburg ones, predate the rule on the traffic
light without data (point 8): its effect is in «Traffic light without data,
activation distance and margins».

**Rush hour, every car counted (reduced version).** Willy-Brandt-Straße, assumed
traffic (`--demand assumed`, 9% share of the rush hour, `--scale 1`): 30 minutes
of generated traffic (1,999 cars) and then at most 30 minutes of draining with no
new cars; no warm-up; seeds 1–3; penetration 100% (0% for «none»). It is a
reduced version of the plan (one hour of traffic): **the numbers are not to be
compared with the one-hour table further below**.

| Advice | Stops | Brakings | Energy in the brakes | Time from request | Entry delay | Cars finished / total | Teleports |
|---|---|---|---|---|---|---|---|
| none | 3.88 ± 0.01 | 13.34 ± 0.16 | 409 ± 1 kJ | 392 ± 5 s | 15 ± 1 s | 1,990 / 1,999 | 27 |
| SUMO GLOSA, 100 m | 3.82 ± 0.01 | 13.50 ± 0.13 | 409 ± 2 kJ | 418 ± 45 s | 27 ± 21 s | 1,987 / 1,999 | 32 |
| forecast | 3.89 ± 0.04 | 11.69 ± 0.12 | 259 ± 1 kJ | 468 ± 8 s | 25 ± 1 s | 1,997 / 1,999 | 26 |
| oracle | 3.92 ± 0.03 | 11.80 ± 0.09 | 261 ± 3 kJ | 480 ± 14 s | 22 ± 2 s | 1,992 / 1,999 | 28 |

Mean ± standard deviation across the 3 seeds; finished cars and teleports are
rounded means. The unfinished cars are those still in the network at the
draining cap (none was left waiting to enter): in 11 runs out of 12 the draining
reaches the 30-minute cap with 2–18 cars in the network. They are real cars, not
a counting error: in a check run («none», seed 1) at the end DriveNow's list and
SUMO (`vehicle.getIDCount`) both have 10 cars, none waiting to enter, and
`getMinExpectedNumber` is 10. They are queued on a few side roads (for example
the edges `-1055775015` and `164239555#1`) and every now and then advance a few
metres, so SUMO's teleport (after 300 s standing) does not trigger. Values per
seed (seed 1 / 2 / 3):

| Advice | Stops | Energy in the brakes (kJ) | Time (s) | Cars finished | Teleports |
|---|---|---|---|---|---|
| none | 3.87 / 3.88 / 3.88 | 409 / 408 / 409 | 386 / 392 / 397 | 1,989 / 1,991 / 1,991 | 27 / 27 / 26 |
| SUMO GLOSA, 100 m | 3.83 / 3.81 / 3.83 | 411 / 407 / 408 | 470 / 392 / 392 | 1,981 / 1,991 / 1,989 | 46 / 28 / 22 |
| forecast | 3.92 / 3.85 / 3.89 | 260 / 260 / 258 | 474 / 459 / 470 | 1,994 / 1,999 / 1,997 | 26 / 25 / 28 |
| oracle | 3.94 / 3.93 / 3.89 | 265 / 259 / 261 | 484 / 491 / 464 | 1,991 / 1,991 / 1,995 | 30 / 28 / 27 |

- **Forecast and oracle** remove 36–37% of the energy in the brakes and 11–12% of
  the brakings; stops do not change (differences within the noise). The time
  from the request, instead, goes up by 19% (forecast) and 23% (oracle). It is
  not a counting error: in every run all 1,999 cars depart and none is left
  waiting to enter. The slowdown is on the road (ranges across seeds,
  percentages on the means, from the run JSONs):
  - time from entering the network: 373–381 s without advice, 434–448 s with the
    forecast (+17%), 439–470 s with the oracle (+21%);
  - entry delay: 13–15 s, 24–26 s with the forecast, 21–24 s with the oracle:
    it explains only 8–11 s of the 76–88 s extra;
  - cars in the network at minute 30: 432–442, 524–538 with the forecast (+22%),
    513–561 with the oracle (+25%);
  - trips along the whole corridor (59 per run): 299–313 s, 428–451 s with the
    forecast (+43%), 420–510 s with the oracle (+56%).

  The +2% of time in the one-hour table with the previous counting was probably
  favoured by a survivor bias: it counted only the trips finished within the
  hour, and with DriveNow more cars, the slowest ones, remained in the network.
  **Why the advice slows the corridor down is still to be analysed.** Between
  forecast and oracle the differences are within the noise.
- **SUMO GLOSA (range 100 m, minimum speed 5 m/s, `max-speedfactor` 1.0):**
  stops −1.5%, energy and brakings within the noise. The higher mean time comes
  from a single seed (seed 1, with more teleports and more entry wait); with
  seeds 2 and 3 it equals «none». The device was active on every car: cars with
  the device = cars departed (1,999 in every run) and, in the tripinfo, every
  finished trip has `glosa` among its devices.
- **The comparison with SUMO's GLOSA is not like-for-like.** GLOSA reads the
  traffic light programme in SUMO. On the 9 installations with real data the
  scenario sets the state second by second (programme `online`, with one phase
  of 86,400 s): GLOSA believes the current state lasts 24 hours, so it does not
  know its future and there it practically does not act. On the 26 installations
  without data, which in SUMO run on the static programme, it knows instead the
  exact future, like an oracle; DriveNow has to learn those from the cars and at
  the start knows nothing about them.

Commands (for each seed `s` and mode `m`; about 3 min for «none» and for GLOSA,
7–12 min for forecast and oracle, one run at a time):

```bash
python tools/hamburg_experiment.py $m --scenario willy-brandt --minutes 30 --drain 30 --seed $s \
    --out wbs_${m}_${s}.json      # m = none | sumo-glosa | predict | oracle
# for sumo-glosa also: --tripinfo wbs_sumo-glosa_${s}.trip.xml (device check)
```

The values per seed and the means are in `docs/benchmarks/wbs-conteggio.json`.

**Previous counting, one hour** (finished trips only, time from entering the
network; not redone, except for the «Rush hour» rows above in reduced version):

The one-hour tables on Hamburg, in this section and in those that follow
(Gärtnerstraße included), were measured before two changes to the forecast: the
real-time quality (point 2), which was not there then (as today with
`--no-quality`), and the correction of the profile for signals with no recorded
data yet, which then came out as «never green» (at Willy-Brandt-Straße 3 signals
in the first 894 s). With the current code the values change: the effect of the
quality is measured at 30 minutes in «Quality, classes and groups of cycles»
below.

| Traffic | Advice | Stops | Brakings | Energy in the brakes | Time |
|---|---|---|---|---|---|
| Rush hour | none | 3.44 | 12.15 | 387 kJ | 329 s |
| | forecast | 3.21 | 10.63 | 308 kJ | 336 s |
| | oracle | 3.15 | 10.78 | 317 kJ | 327 s |
| Half traffic | none | 2.93 | 10.54 | 398 kJ | 254 s |
| | forecast | 2.90 | 10.13 | 326 kJ | 259 s |
| | oracle | 2.89 | 10.13 | 328 kJ | 259 s |

With the previous counting the energy wasted in the brakes dropped by 18–20% and
the brakings by 4 to 13%. Stops, instead, barely change. Counting where the cars
stop (half traffic, first 25 minutes, previous counting), the reason shows:

| Where the stop happens | Share |
|---|---|
| Traffic lights taken from OpenStreetMap, without real data and therefore without advice | 53% |
| Priority junctions | 24% |
| The 9 installations with real Hamburg data | 23% |

The stops at priority junctions are almost all unavoidable: the main axis has so
much traffic that gaps of 5 seconds almost never open, and the right advice
remains to let the car roll to the line. The advice on gaps (point 7) helps
instead whoever turns left leaving the axis. Mean of two simulations, rush hour,
forecast:

| Priority junctions | Stops | Brakings | Energy in the brakes | Time |
|---|---|---|---|---|
| Speed cap only | 3.21 | 10.67 | 309 kJ | 331 s |
| Gaps | 3.23 | 10.48 | 283 kJ | 340 s |
| Gaps, but not with a car close behind (default) | 3.22 | 10.59 | 288 kJ | 333 s |

Aiming at the gaps removes 7–8% of the energy in the brakes. Without the rule on
the following car, however, it costs 2.6% of time, because whoever slows down to
turn left also slows down whoever is behind; with the rule the cost drops to
0.7%. In the demo town, where the priority junction has less traffic, the gaps
remove 8% of the energy in the brakes (27.0 → 24.8 kJ, seeds 1–3, 30 min) with
0.4% less time.

On the 9 installations with real data, with the oracle, stops drop by 10%. The
bottleneck is therefore not the forecast, which is almost as good as the oracle,
but the **coverage**: of the 35 signalised installations of the simulated area,
only 9 have real data. That is why there is a second scenario.

#### Quality, classes and groups of cycles (points 2, 36, 3)

**Reduced grid: 30 minutes, not one hour.** These numbers must not be compared
with the one-hour tables above. Parameters:
`tools/hamburg_experiment.py predict --minutes 30 --warmup 5`, demand
`assumed`, penetration 100%, seeds 1 and 2. Willy-Brandt-Straße at full traffic
(4103 trips loaded), Gärtnerstraße with `--scale 0.5` (1507 trips loaded).
"Trips finished" are the trips completed after the 5 minutes of warm-up, on which
the per-trip means are computed; "still in the network" are the cars that did not
arrive by the end. In all runs: no collision and no red light run.

The Gärtnerstraße rows with quality active were measured with the stale-data rule
(see «Traffic light forecast»): from 914 s to 1550 s, that is for about 10.6 of
the 25 minutes measured, all the Gärtnerstraße forecasts are removed.
Willy-Brandt-Straße is not touched by it: its stream is never silent for more
than 7 s. The three classes of Willy-Brandt-Straße were measured before the limit
on the probable windows also applied upwards; those of Gärtnerstraße with the
current rule.

Willy-Brandt-Straße:

| Variant | Seed | Trips finished | Stops | Brakings | Energy in the brakes | Time | Still in the network |
|---|---|---|---|---|---|---|---|
| No quality (`--no-quality`) | 1 | 1072 | 2.69 | 8.93 | 207.3 kJ | 260.9 s | 540 |
| | 2 | 1072 | 2.69 | 8.98 | 206.2 kJ | 254.3 s | 537 |
| | **mean** | 1072 | 2.69 | 8.96 | 206.8 kJ | 257.6 s | 538.5 |
| Only «hidden» below 0.5 (`--quality-certain 0.5`) | 1 | 1072 | 2.65 | 8.83 | 205.7 kJ | 257.8 s | 534 |
| | 2 | 1014 | 2.63 | 9.01 | 209.4 kJ | 250.4 s | 566 |
| | **mean** | 1043 | 2.64 | 8.92 | 207.6 kJ | 254.1 s | 550 |
| Quality (default) | 1 | 1046 | 2.64 | 8.98 | 217.1 kJ | 251.3 s | 522 |
| | 2 | 1062 | 2.82 | 9.29 | 216.4 kJ | 263.0 s | 526 |
| | **mean** | 1054 | 2.73 | 9.13 | 216.8 kJ | 257.1 s | 524 |
| Quality + three classes (`--classes`) | 1 | 1077 | 2.78 | 9.15 | 217.2 kJ | 260.0 s | 495 |
| | 2 | 1088 | 2.77 | 9.19 | 213.6 kJ | 259.9 s | 514 |
| | **mean** | 1082.5 | 2.77 | 9.17 | 215.4 kJ | 259.9 s | 504.5 |
| Quality + groups of cycles (`--predictor cluster`) | 1 | 1095 | 2.86 | 9.29 | 220.7 kJ | 265.5 s | 503 |
| | 2 | 1066 | 2.76 | 9.06 | 211.4 kJ | 262.4 s | 535 |
| | **mean** | 1080.5 | 2.81 | 9.18 | 216.1 kJ | 263.9 s | 519 |

Gärtnerstraße (half traffic):

| Variant | Seed | Trips finished | Stops | Brakings | Energy in the brakes | Time | Still in the network |
|---|---|---|---|---|---|---|---|
| No quality (`--no-quality`) | 1 | 243 | 0.75 | 2.64 | 101.1 kJ | 147.9 s | 70 |
| | 2 | 242 | 0.76 | 2.64 | 100.8 kJ | 145.5 s | 71 |
| | **mean** | 242.5 | 0.76 | 2.64 | 100.9 kJ | 146.7 s | 70.5 |
| Only «hidden» below 0.5 (`--quality-certain 0.5`) | 1 | 243 | 0.73 | 2.70 | 105.4 kJ | 152.4 s | 70 |
| | 2 | 242 | 0.74 | 2.72 | 105.2 kJ | 144.2 s | 71 |
| | **mean** | 242.5 | 0.73 | 2.71 | 105.3 kJ | 148.3 s | 70.5 |
| Quality (default) | 1 | 243 | 0.72 | 2.72 | 105.6 kJ | 150.1 s | 70 |
| | 2 | 243 | 0.71 | 2.71 | 106.4 kJ | 143.5 s | 70 |
| | **mean** | 243 | 0.71 | 2.71 | 106.0 kJ | 146.8 s | 70 |
| Quality + three classes (`--classes`) | 1 | 244 | 0.74 | 2.72 | 104.2 kJ | 149.3 s | 69 |
| | 2 | 242 | 0.70 | 2.70 | 105.2 kJ | 135.5 s | 71 |
| | **mean** | 243 | 0.72 | 2.71 | 104.7 kJ | 142.4 s | 70 |
| Quality + groups of cycles (`--predictor cluster`) | 1 | 243 | 0.72 | 2.72 | 106.4 kJ | 145.7 s | 70 |
| | 2 | 244 | 0.74 | 2.73 | 106.6 kJ | 141.7 s | 69 |
| | **mean** | 243.5 | 0.73 | 2.73 | 106.5 kJ | 143.7 s | 69.5 |

A difference between means is «within the noise» if it is smaller than the
difference between the two seeds of one of the two variants compared. What can
be seen:

- **Quality (point 2) versus no quality.** At Willy-Brandt-Straße the energy in
  the brakes goes up by 4.8% (+10.0 kJ per trip, with 1.1 kJ of difference
  between the seeds): **it is a worsening beyond the variability of the two
  seeds**. Stops, brakings and time are within the noise. There no traffic light
  falls below 0.5, but 24% of the forecasts are «uncertain» (between 0.5 and
  0.9); an uncertain forecast can ask only for small slowdowns, so more cars
  arrive at the red and brake.
- **Quality at Gärtnerstraße.** 52% of the forecast requests fall in the data gap
  and are removed (36% certain, 12% uncertain). Compared with no quality the
  energy in the brakes goes up by 5.0% (+5.1 kJ, 0.8 kJ between the seeds) and
  the brakings by 2.8%, while stops drop by 5.3%: all beyond the variability of
  the two seeds; time and finished trips within the noise. The cost comes from
  the stale data: in simulation the traffic lights follow the recording, so in
  the gap they really stay stuck on the last state, and the old «stop» given as
  certain was right. On the road an installation keeps cycling even if its
  stream is silent, and that forecast would be wrong: the rule stays. Before the
  rule, with the same runs, the quality at Gärtnerstraße was entirely within the
  noise.
- **Only «hidden» below 0.5** (`--quality-certain 0.5`: the forecasts from 0.5
  up stay certain). At Willy-Brandt-Straße everything within the noise; the
  second seed loses 58 finished trips with a minimal difference in the options:
  it is the measure of how much finished trips fluctuate in this grid. At
  Gärtnerstraße almost the same effect as the full quality (+4.3% of energy in
  the brakes, +2.7% of brakings, −2.6% of stops), because there the cost comes
  from the stale data, which removes the forecast even with this option.
- **Three classes (point 36) versus quality.** At Willy-Brandt-Straße within the
  noise (runs with the old rule). At Gärtnerstraße, with the current rule, the
  energy in the brakes drops by 1.2% (1.0 kJ between the seeds, just beyond) and
  the rest is within the noise. No clear advantage: `classes=False` stays the
  default.
- **Groups of cycles (point 3) versus quality.** Everything within the noise,
  except the brakings at Gärtnerstraße (+0.4%, minimal). No advantage in
  driving, and offline the false promised greens double at Willy-Brandt-Straße:
  `predictor="profile"` stays the default.

**Default.** The quality stays on with the thresholds 0.9 and 0.5 of the
specification: it hides the forecasts below 0.5, which at Gärtnerstraße promise a
false green one time in three, and the panel shows how reliable each traffic
light is. The measured price is the +4.8% of energy in the brakes at
Willy-Brandt-Straße, due to the «uncertain» forecasts; whoever wants only the
part that hides, which costs nothing there, uses `--quality-certain 0.5`. The
+5.0% at Gärtnerstraße comes instead from the stale data, and is an effect of the
recording frozen in simulation. Two 30-minute seeds are not enough to choose
between the two thresholds; more seeds and one-hour runs would be needed.

A hidden traffic light does not become the panel's «next traffic light»: the
advisor skips signals without windows. After the merge with point 1 it will
become a «Traffic light without data» check that blocks the advice for the
traffic lights beyond.

### Traffic lights without data: learned from the cars

Many traffic lights publish nothing. DriveNow cars, however, see them every day,
and from what they do their timing can be derived (`drivenow/probe.py`):

- a car stopped at the line that sets off again: the green has just started;
- a car that passes the line: it is green;
- a car stopped at the line: it is red.

From the green starts the cycle length is found (the one for which they all fall
at the same point of the cycle); the end of the green lies between the last
passages and the first cars stopped at red. If the observations do not fit a
fixed cycle, the traffic light stays without forecast.

Willy-Brandt-Straße, after 40 minutes of rush hour with 100% of the cars on
DriveNow: 48 of the 98 signalised approaches without data in Hamburg were
learned (the others saw too few cars). On these the forecast is right 93.5% of
the time, from 0 to 60 s ahead: a promised green that does not arrive in 2.7% of
cases, a real green not predicted in 3.8%. That is as much as the forecast built
on the official data.

Effect in simulation, one hour, forecast and advice on priority junctions active
in both cases:

| Scenario | Traffic lights without data | Stops | Brakings | Energy in the brakes | Time |
|---|---|---|---|---|---|
| Willy-Brandt-Straße (mean of 2 seeds) | no advice | 3.22 | 10.59 | 288 kJ | 333 s |
| | learned from the cars | 3.15 | 10.11 | 249 kJ | 349 s |
| Gärtnerstraße (half traffic) | no advice | 1.03 | 2.87 | 118 kJ | 184 s |
| | learned from the cars | 0.97 | 2.80 | 107 kJ | 184 s |

The energy wasted in the brakes drops by 14% at Willy-Brandt-Straße (−21% for
those travelling the axis) and by 9% at Gärtnerstraße; stops by 2–6%. At
Willy-Brandt-Straße the travel time goes up by 5%: the forecast is cautious and
whoever follows it sometimes slows down for a green that would have lasted. The
measurement is also pessimistic: the cars start knowing nothing and in the first
10–15 minutes no traffic light is learned yet, whereas in a real service the
learned timing stays from one day to the next.
To measure that, the experiments can keep the learned timings: `--orari-salva FILE` saves them at the end
(JSON, by time band and kind of day), `--orari-carica FILE` starts the next run from those of its own band
and day, as suspected timings that the first cars confirm or drop (`tools/probe_accuracy.py`,
`tools/hamburg_experiment.py`; with `--learner levels` they act before being confirmed). It is for experiments
only: the server does not save them. If FILE already holds a different `versione`, saving stops with an
error and leaves the file as it was (use another file); a missing or damaged file is started again. One pair of
runs on SUMO 1.29.0 (Willy-Brandt-Straße, assumed demand, 100%, 30 min, warm-up 5, seed 1, same routes; save, then
load the 44 saved timings; `docs/benchmarks/orari-ricordati-30min.json`) shows that the mechanism works but not a
gain: stops 2.82 → 2.80, energy in the brakes 233 → 232 kJ, travel time 316 → 323 s, finished trips 1,435 → 1,389,
all inside the spread of one seed. More seeds are needed before saying anything about the benefit.

Accuracy of the Hamburg signal forecast with the feed delayed and with the impossible cycles left out
(`tools/forecast_accuracy.py`, no SUMO, 60 recorded minutes, one origin every 5 s, deterministic; results in
`docs/benchmarks/forecast-accuracy.*`): the default now discards 177 cycles at Willy-Brandt-Straße (26 at
Gärtnerstraße) and the 30 s table moves very little (profile 88.1/0.5/11.4 → 88.1/0.6/11.3 correct/promised
green but red/green not forecast). With the feed late by 0, 2, 5, 10 s the profile is right 88.1, 84.4, 80.8,
88.1 % of the time at 30 s: up to 5 s the windows are not shifted, beyond they are (and are uncertain, so
`certain_only` has no windows). The SUMO experiment with remembered timings has NOT been run; the late feed and the dropouts were run on SUMO 1.29.0
(Willy-Brandt-Straße, assumed demand, 100%, 30 min, warm-up 5, seeds 1 and 2, same routes; two seeds are not proof;
`docs/benchmarks/feed-eta-30min.json`): delay 0 → 5 s: stops 2.82 → 2.91 and 2.89 → 2.87, energy in the brakes
233 → 236 and 236 → 233 kJ (inside the spread); delay 10 s: every forecast is uncertain and the advice has no
sure windows: stops 3.08 and 3.11, energy 256 and 255 kJ (about +9%), but 4% more finished trips and 4–5% less
travel time; dropouts of 6 s: no clear change (stops 2.86 and 2.86, energy 237 and 233 kJ).

Compared with no advice (table further above), at Willy-Brandt-Straße DriveNow
now removes 8% of stops and 36% of the energy in the brakes, for 6% more time.

### Traffic light without data, activation distance and margins

Three rules of the advice (points 8–10 of «How the calculation works»), measured
at Willy-Brandt-Straße with the statistical forecast, the traffic lights learned
from the cars (`--learner check`), demand `assumed`, scale 1.0 and 100% of the
cars on DriveNow. Two seeds per row (1 and 2): two seeds are not proof, but they
show how much the result fluctuates.

**Code of the runs.** The `block` row of the table on the traffic light without
data and the redone base of the reduced grid were measured with correction
`5cfc072` of `block`: a stopped queue just beyond the traffic light without data
makes the car roll to the queue, as with `ignore` (before, it was ignored); with
`turns="common"` (not used here) an exit without data makes the traffic light
without data. **The `activation` and `forecast_margin` rows of the reduced grid
predate this correction** and must be compared only with the old base, measured
with the same code.

**Traffic light without data (`unknown_lights`).** One hour, no warm-up,
measurement on all finished trips:

| Willy-Brandt-Straße, 60 min, seeds 1–2 | Stops | Brakings | Energy in the brakes | Time | Trips finished |
|---|---|---|---|---|---|
| `ignore`: traffic light without data skipped (previous behaviour) | 3.03 | 9.52 | 222 kJ | 334 s | 2,856 |
| `block`: no advice beyond that traffic light (default) | 2.96 | 9.51 | 228 kJ | 346 s | 2,737 |

Per seed (1 / 2):

| Willy-Brandt-Straße, 60 min | Stops | Brakings | Energy in the brakes | Time | Trips finished |
|---|---|---|---|---|---|
| `ignore` | 3.05 / 3.01 | 9.61 / 9.43 | 222.6 / 220.9 kJ | 339 / 329 s | 2,850 / 2,863 |
| `block` | 2.93 / 2.99 | 9.44 / 9.58 | 227.3 / 229.1 kJ | 337 / 354 s | 2,771 / 2,702 |

The `ignore` row was made with the code of N°1 alone (commit `ca01435`): with
`ignore` correction `5cfc072` changes nothing, and the defaults are the same (no
activation threshold, margin of 1 s). It reproduces exactly the numbers of the
previous tables (3.03 stops, 222 kJ, 334 s, 2,856 trips). The `block` row was
redone with `5cfc072`. With `block`, compared with `ignore`:

- energy in the brakes +2.9% (+6.5 kJ; seed 1 +2.1%, seed 2 +3.7%), more than the
  spread between the seeds (1.7 and 1.8 kJ);
- finished trips −4.2% (−120; seed 1 −2.8%, seed 2 −5.6%), more than the spread
  between the seeds (13 and 69): the time is therefore measured on partly
  different trips;
- stops −2.3% (seed 1 −4%, seed 2 −1%), just above the spread between the seeds
  (0.04 and 0.06): a weak signal;
- time +3.5% (+12 s), **within the noise**: between the two seeds of `block` 18 s
  fluctuate (seed 1 −2 s, seed 2 +25 s compared with `ignore`);
- brakings **within the noise** (−0.01 against a spread between the seeds of
  0.14–0.18).

The advice no longer recommends slowing down for a green beyond a traffic light
that may be red. Compared with the old `block` run (before `5cfc072`: 2.93
stops, 228 kJ, 339 s, 2,797 trips) the differences are within the noise (time +6
s and trips −60, against spreads between the seeds of 18 s and 69 trips). In
about one advice update in ten there is a traffic light without data ahead.
`block` stays the default because the advice must never count on a traffic light
about which nothing is known. No speed cap in front of that traffic light
(`unknown_entry=None`, `--unknown-kmh` in the tools): the cap was not measured,
and that it would make cars slow down at every uncovered traffic light is an
assumption. Beyond the traffic light without data only the caps that lower the
speed still count: a stopped queue, a roundabout, a priority junction (never its
gaps as windows).

**The other Hamburg tables in this README were measured before this rule**, that
is as `--unknown-lights ignore`: to compare them with new runs use that option,
or redo the base too with the default.

**Activation distance and margins: reduced grid.** To stay within the
computation time these runs last **30 minutes in all, of which the first 5 are
warm-up** (the trips that started during the warm-up are not measured), so the
numbers **are not comparable with the one-hour tables**: the base is redone with
the same parameters, with the default `block`. Only 250 and 400 m were tried for
the activation and 3 and 7 s for the margin of the forecasts. The `activation`
and `forecast_margin` rows were measured with the code preceding correction
`5cfc072` and compared with the old base (same code); the base was then redone
with `5cfc072` (last row), but the variants were not.

| Willy-Brandt-Straße, 30 min (5 of warm-up), seeds 1–2 | Stops | Brakings | Energy in the brakes | Time | Trips finished | Spread between seeds (energy / time) |
|---|---|---|---|---|---|---|
| Old base (before `5cfc072`): no threshold, margin 1 s (default) | 2.69 | 8.94 | 216.9 kJ | 254 s | 1,068 | 4.6 kJ / 1.1 s |
| `activation` 250 m | 2.68 | 8.91 | 219.8 kJ | 246 s | 1,033 | 2.4 kJ / 2.3 s |
| `activation` 400 m | 2.84 | 9.38 | 224.2 kJ | 268 s | 1,101 | 17.8 kJ / 18.9 s |
| `forecast_margin` 3 s | 2.66 | 8.89 | 214.6 kJ | 252 s | 1,048 | 0.1 kJ / 9.0 s |
| `forecast_margin` 7 s | 2.69 | 8.81 | 210.9 kJ | 255 s | 1,055 | 1.0 kJ / 2.5 s |
| Base redone with `5cfc072` (same parameters as the old base) | 2.68 | 8.87 | 212.7 kJ | 254 s | 1,057 | 1.9 kJ / 3.0 s |

No collision and no red light run in all the runs.

The redone base (seeds 1 / 2: 211.7 / 213.6 kJ, 255 / 252 s, 1,073 / 1,040 trips)
differs from the old one **within the noise**: −4.3 kJ (−2%) of energy in the
brakes against a spread between the seeds of the old base of 4.6 kJ, −1 s of
time, −12 finished trips (spread between the seeds 12 and 33), stops and brakings
almost equal. The `activation` and `forecast_margin` rows **must not be compared
with the redone base** (different code); the conclusions below on N°4 and N°37
remain those obtained with the old base, to be confirmed with the current code.

- **Activation.** With 250 m the mean time drops by 3%, but 3% fewer trips
  finish, so the time is measured on partly different trips; the energy in the
  brakes goes up by 1%. With 400 m the two seeds diverge more than the effect
  (one seed is like the base, the other much worse). No clear winner:
  `Advisor.activation` stays `None` (no threshold beyond the 700 m of
  `lookahead`).
- **Margin of the forecasts.** With 7 s the energy in the brakes drops by 2–4% in
  each seed (seed 1 −3.6%, seed 2 −2.0%), at equal time, with 1% fewer finished
  trips; with 3 s by 1%. It is little more than the spread between the seeds of
  the old base (4.6 kJ) and measured on short runs: a candidate to confirm with
  one-hour runs, not yet a clear gain. `forecast_margin` and `likely_margin`
  therefore stay `None` (margin of 1 s as for fixed plans).
  **One-hour runs (item 37):** Willy-Brandt-Straße, assumed demand, penetration
  100%, 60 min, warm-up 5 min, seeds 1–4, margin 7 s against the default, SUMO
  1.29.0 (PyPI), same routes in every run (`routes_sha256` in the file). Energy
  in the brakes −1.2% on average (per seed −0.0, −2.7, −0.7, −1.4; spread between
  seeds 1.0%), stops +1.4%, travel time of all cars +3.9%, finished trips −2.2%.
  The gain is inside the spread, so the margin is **not** activated. About 1,300
  of 4,103 cars are still on the road after 60 min (the assumed demand saturates
  the corridor; unfinished cars are counted from their scheduled departure).
  Numbers: `docs/benchmarks/margine-37-60min.json`. Only the margin of 7 s was
  run, not 3 and 5 s, and only the corridor at 100% penetration.

```bash
python tools/hamburg_experiment.py predict --scenario willy-brandt --seed 1 --unknown-lights ignore   # or block
python tools/hamburg_experiment.py predict --scenario willy-brandt --seed 1 --minutes 30 --warmup 5 --activation 250
python tools/hamburg_experiment.py predict --scenario willy-brandt --seed 1 --minutes 30 --warmup 5 --forecast-margin 7
```

### Queues and "priority to the right" junctions

Two causes of stops at priority junctions, on the main axis:

- **The queue of the next traffic light reaching back to the junction.** The
  queue is now counted along the whole route up to the traffic light, not only on
  its access stretch. And if ahead there is a stopped queue with no known traffic
  light behind it (a traffic light without data, a jammed junction), the car is
  left to roll to the end of the queue instead of braking there.
- **Junctions with no main road.** OpenStreetMap marks them as "priority to the
  right" (35 at Willy-Brandt-Straße); before, they were treated as if nobody had
  to give way. Now every approach gives way to whoever comes from the right, with
  the same advice on gaps.

| Willy-Brandt-Straße | Stops | Brakings | Energy in the brakes | Time | Trips finished |
|---|---|---|---|---|---|
| Before (mean of 2 seeds) | 3.15 | 10.11 | 249 kJ | 349 s | 2,931 |
| With queues and priority to the right | 3.04 | 9.54 | 221 kJ | 337 s | 2,877 |

The energy in the brakes drops by another 11%, stops by 4% and the travel time
also falls by 4%. The two parts count differently: priority to the right alone
shortens times (−2.5%) without changing the energy; the counting of the queues
removes 12% of the energy. A limit: the cars finished within the hour are 2%
fewer, so some more slow cars remain in the network at the end and the mean time
is a bit optimistic. At Gärtnerstraße, which has few queues of this kind, the
energy drops by 5% and the rest does not change.

The model does not know the lanes: a car stopped in the turning lane can make
someone going straight slow down. Despite this the balance stays positive.

Summary, Willy-Brandt-Straße in the rush hour, 0% versus 100% of the cars on
DriveNow, with every car counted (reduced version: 30 minutes of traffic and then
draining; table in [Effect in simulation](#effect-in-simulation)): stops
unchanged, energy in the brakes 409 → 259 kJ (−37%), time from the request
392 → 468 s (+19%; from entering the network +17%, along the whole corridor
+43%). **This result contradicts the old conclusions «stops −12%» and «time
+2%»** of the previous counting (one hour, finished trips only): stops do not
drop and the time goes up a lot. The two measurements have different durations
and counting, so the numbers cannot be compared one to one; in both the drop in
energy in the brakes remains. Why the corridor slows down is an analysis still
open.

### When a traffic light changes timing

Cities change the traffic light plan at fixed times (peak, off-peak, night), and
a traffic light can break. A timing learned from the cars, however, stays valid
for half an hour of observations, and a change moves the overall fit little. That
is why, at every recomputation, DriveNow also compares the timing with only the
last 5 minutes (`drivenow/probe.py`):

- **cars stopped at the line when the timing says green**: this is the error
  that matters, a promised green that is not there (the first seconds of the
  green are excluded, when the first car is still pulling away);
- **cars that set off far from the predicted start of the green**: a green start
  out of place by more than 5 s.

If at least 30% of the stopped cars are in the predicted green, or if two thirds
of the green starts are out of place, the timing is wrong: the traffic light
loses its forecast and the observations older than 5 minutes are thrown away, so
that it is relearned only from the new behaviour.

The first idea was simpler: check the share of observations that the timing
explains in the last few minutes, as for the overall fit. It does not work: an
outdated timing still explained, in median, 91% of them. Where the green takes up
a large part of the cycle, a timing that almost always says "green" guesses by
chance.

To test it, `HamburgWorld.replan` changes the plan of all the traffic lights
without data in Hamburg: the green lasts from 20% less to 25% more and the cycle
restarts from a random point. `tools/probe_accuracy.py` compares the learned
forecasts with the true state in SUMO, for the movement each car is about to
make. Willy-Brandt-Straße, one hour, 100% of the cars on DriveNow:

| Forecasts learned from the cars | Right at 5 s | Promised green, was red (5 s) | (60 s) |
|---|---|---|---|
| Fixed timings, before | 94.0% | 3.8% | 5.4% |
| Fixed timings, with the check | 94.2% | 3.8% | 5.3% |
| 15 minutes after the change, before | 63.0% | 26.2% | 18.5% |
| 15 minutes after the change, with the check | 68.1% | 22.0% | 16.2% |

With fixed timings the check does no harm: in one hour it removes the forecast
from about 10 approaches, with no effect on accuracy. After a change it improves
it, but stays far from the normal one, because a few minutes of observations are
needed to notice and a few cycles to relearn.

On driving the effect is not visible (mean of 2 seeds, 100% of the cars on
DriveNow):

| Willy-Brandt-Straße | Stops | Brakings | Energy in the brakes | Time |
|---|---|---|---|---|
| Fixed timings, before | 3.04 | 9.54 | 221 kJ | 337 s |
| Fixed timings, with the check | 3.03 | 9.52 | 222 kJ | 334 s |
| Change at minute 30, before | 3.04 | 9.63 | 228 kJ | 344 s |
| Change at minute 30, with the check | 3.02 | 9.59 | 228 kJ | 341 s |

The plan change costs little (+3% of energy in the brakes) and the differences
are within the noise between one seed and the other. The check stays as a safety
net: it costs nothing and on the road it prevents an outdated timing from being
used for half an hour.

**"Uncertain" timings: tried and left off.** A forecast can also be given with
fewer observations (3 green starts instead of 5, fit of 75% instead of 85%), or a
timing with a few recent errors can be downgraded, marking it as uncertain: the
advice uses it only to slow down by at most 10 km/h, never to let the car roll to
the line, and the map draws that traffic light as an empty circle with the
countdown preceded by "~". The uncertain forecasts are right only 82% of the time
(promised green that does not arrive in 13–15% of cases), while the confirmed ones
promise a false green a bit less often (2.6% instead of 3.8%). On driving,
however, it is not worth it:

| Willy-Brandt-Straße, mean of 2 seeds | Stops | Energy in the brakes | Time | Trips finished |
|---|---|---|---|---|
| Confirmed timings only (default) | 3.03 | 222 kJ | 334 s | 2,856 |
| Uncertain, and confirmed only after 8 cycles | 3.04 | 233 kJ | 337 s | 2,844 |
| Uncertain, confirmed as before | 2.98 | 226 kJ | 347 s | 2,778 |
| Only new forecasts with fewer observations | 2.98 | 226 kJ | 343 s | 2,760 |

Asking for 8 cycles to confirm removes, for the first 10–12 minutes, the advice
to let the car roll towards the red, which is the one that saves energy. Without
that rule stops drop by 2%, but the energy in the brakes goes up by 2%, the time
by 2–3% and the trips finished in the hour are 3–4% fewer: cars slow down for
greens that are not there. The uncertain level stays in the code
(`ProbeLearner(levels=True, confirm_cycles=8, confirm_clean=True)`, or
`--learner levels` in the tools), but is off.

```bash
python tools/probe_accuracy.py --scenario willy-brandt --replan 30 --learner old    # or check, levels
```

```bash
python tools/hamburg_experiment.py predict --scenario willy-brandt --replan 30 --learner check --seed 1
```

### Slow traffic ahead: tried and left off

When there is a stopped queue ahead and no known traffic light behind it,
DriveNow lets the car roll to the end of the queue. The driver's panel now says
so explicitly: "Stopped queue in 120 m".

We tried to go further, with the idea of the slowdown warnings of navigation
apps. Traffic that moves but is at least 15 km/h slower than us is also
considered, and the foot is lifted in time to reach it at its speed: behind a car
that keeps moving `v ≤ v_slow + √(2·0.7·d)` is enough. The aim is behind the cars
that precede it, and nothing is done if it is the queue of a traffic light with a
sure forecast, that is if it ends within the queue length plus 50 m from the line,
because there the advice on the green already counts the queue.

| Mean of 2 seeds | Stops | Brakings | Energy in the brakes | Time | Trips finished |
|---|---|---|---|---|---|
| Willy-Brandt-Straße, previous rule | 3.03 | 9.52 | 222 kJ | 334 s | 2,856 |
| Slow traffic and stopped queues | 2.98 | 9.53 | 229 kJ | 350 s | 2,710 |
| Stopped queues only, even with a known traffic light further ahead | 2.93 | 9.34 | 219 kJ | 340 s | 2,742 |
| Slow traffic only beyond 40 m and above 30 km/h | 2.97 | 9.57 | 231 kJ | 349 s | 2,687 |
| Gärtnerstraße (half traffic), previous rule | 0.99 | 2.86 | 102 kJ | 187 s | 606 |
| Slow traffic and stopped queues | 0.99 | 2.81 | 102 kJ | 180 s | 606 |

In the dense rush-hour traffic of Willy-Brandt-Straße, slowing down early behind
slow cars widens the gaps: fewer cars pass, the queue grows, and the trips
finished in the hour drop by 5–6%. Only the rule on stopped queues counts, which
removes 3% of stops, but even there the finished trips are 4% fewer and the time
goes up by 2%. At Gärtnerstraße, with less traffic, the travel time falls by 3.5%
and the rest does not change. Overall it is not worth it: the rule stays in the
code (`Advisor.slow_traffic`, `--slow-traffic` in the experiment) but is off.

### A number that does not jump around

The advice is recomputed several times a second, and the number can change by 1–2
km/h from one update to the next: at Willy-Brandt-Straße it changes on average 86
times per trip, once every 4 seconds. The driver's panel therefore shows a
filtered version (`drivenow/display.py`):

- the number changes only if it moves by at least 3 km/h, or if it leaves the
  band (too fast would mean arriving on red);
- a new type of advice (for example "slow down" after "green coming") must last
  2 s before replacing the old one, except when it is urgent: unavoidable red, or
  the speed shown too high for the new band;
- the next traffic light, roundabout or priority junction is shown immediately;
- the announcements (for a future voice; today the box flashes) only for a new
  type of advice or a new junction, at most one every 8 s except for urgencies.

| Per trip | Willy-Brandt-Straße | Gärtnerstraße |
|---|---|---|
| Changes of the computed advice | 86 | 32 |
| Changes of the displayed advice | 45 | 15 |
| Announcements | 12 | 4 |

In the simulations the DriveNow cars follow the computed advice, like a perfect
driver. If they follow the displayed one:

| Mean | Stops | Brakings | Energy in the brakes | Time | Trips finished |
|---|---|---|---|---|---|
| Willy-Brandt-Straße (2 seeds), computed advice | 3.03 | 9.52 | 222 kJ | 334 s | 2,856 |
| Displayed advice | 2.95 | 9.37 | 227 kJ | 337 s | 2,720 |
| Displayed, but speed increases immediately | 3.03 | 9.58 | 231 kJ | 350 s | 2,760 |
| Gärtnerstraße (1 seed, half traffic), computed | 0.98 | 2.79 | 102 kJ | 183 s | 606 |
| Displayed advice | 0.99 | 2.79 | 103 kJ | 185 s | 606 |

Following the filtered number brings no measurable advantages: at Gärtnerstraße
nothing changes, at Willy-Brandt-Straße stops drop by 3% but the energy in the
brakes goes up by 2% and the trips finished in the hour are 5% fewer. The variant
that shows every speed increase immediately does worse. The filter stays on the
panel, because no real driver follows a number that changes every 4 seconds, but
the simulations keep using the computed advice (`follow_shown`, `--follow-shown`
in the experiment, to try the other).

### Cars that slow down differently

The advice assumes that, lifting the foot, every car loses 0.7 m/s². Real cars
are different: an electric car that recovers energy slows down much more, a car
that goes into neutral much less. `drivenow/profile_learner.py` makes every car
learn its own value: once a second, in the seconds when the driver is lifting the
foot to follow the advice, it compares the speed with that of the second before
(with the ±0.2 m/s error of a phone) and keeps the median, after at least 8 good
seconds.

To test it, `--vehicle-mix` gives the DriveNow cars three plausible (not
measured) behaviours: 25% coast (0.35 m/s² with the foot off, 1.2 when
accelerating), 50% are a normal combustion car (0.7 and 1.4), 25% are an electric
car with recovery (1.3 and 2.0). Brakings and energy in the brakes are counted
beyond each car's deceleration with the foot off: the recovery of an electric car
is not a braking.

| Mean of 2 seeds | Stops | Brakings | Energy in the brakes | Time | Trips finished |
|---|---|---|---|---|---|
| Willy-Brandt-Straße, all cars equal | 3.03 | 9.52 | 222 kJ | 334 s | 2,856 |
| Different cars, the advice uses 0.7 for all | 3.01 | 9.69 | 227 kJ | 352 s | 2,700 |
| Different cars, learned value | 2.94 | 9.52 | 227 kJ | 347 s | 2,623 |
| Different cars, true value | 3.07 | 9.59 | 226 kJ | 359 s | 2,680 |
| Gärtnerstraße (half traffic), all cars equal | 0.99 | 2.86 | 102 kJ | 187 s | 606 |
| Different cars, 0.7 for all | 1.00 | 2.88 | 102 kJ | 185 s | 606 |
| Different cars, learned value | 1.00 | 2.87 | 103 kJ | 184 s | 606 |
| Different cars, true value | 1.00 | 2.92 | 103 kJ | 187 s | 608 |

The learning works: the learned value is wrong on average by 0.07–0.09 m/s². But
it takes time: at Willy-Brandt-Straße half of the cars learn it by the end of the
trip, at Gärtnerstraße, where trips are short, a little more than one in five.
Above all, knowing the right value does not change the results: not even the true
one does better than 0.7 for all. The advice aims to arrive 1.5 s after the start
of the green inside a wide band, and the stretch where the car changes speed is
short, so being wrong about the deceleration by a few tenths moves the arrival
only a little. At Willy-Brandt-Straße time and finished trips get worse with the
different cars in all three variants, but the difference is within the
variability this scenario shows at every change.

The acceleration could also be learned in the same way, but in city traffic a car
rarely has room to accelerate as much as it can: the electric cars, which
accelerate at 2.0 m/s², were measured between 0.3 (median) and 0.9 (80th
percentile). That is why only the foot-off value is learned. The default stays
0.7 for all (`--profiles fixed`); `--profiles learned` and `--profiles true` try
the other two.

### Without knowing where the car turns

In simulation every DriveNow car knows its route, so it knows whether at the next
traffic light it will go straight or turn. It matters: at Willy-Brandt-Straße 19
approaches out of 48 with data have different traffic lights depending on the
direction, at Gärtnerstraße 15 out of 27. On the road, without a destination set,
the turn is not known. `Advisor.turns` tries two ways of doing without:

- `straight`: beyond the stretch it is on, the car goes straight;
- `common`: at the first traffic light ahead only the green common to all the
  directions counts, until the car has taken its own.

In both, at 50 m from the line the lane the car is in reveals the turn
(`commit_distance`, `--commit`).

| Mean of 2 seeds | Stops | Brakings | Energy in the brakes | Time | Trips finished |
|---|---|---|---|---|---|
| Willy-Brandt-Straße, turn known | 3.03 | 9.52 | 222 kJ | 334 s | 2,856 |
| Straight, lane known at 50 m | 2.98 | 9.59 | 231 kJ | 356 s | 2,801 |
| Straight, turn never known | 2.90 | 9.39 | 229 kJ | 338 s | 2,664 |
| Gärtnerstraße (half traffic), turn known | 0.99 | 2.86 | 102 kJ | 187 s | 606 |
| Straight, lane known at 50 m | 0.99 | 2.82 | 101 kJ | 180 s | 606 |
| Straight, turn never known | 0.99 | 2.76 | 99 kJ | 177 s | 606 |

Not knowing the turn costs little: at Willy-Brandt-Straße 3–4% more energy in the
brakes, at Gärtnerstraße nothing (there time and energy go down a little,
probably because whoever turns follows the green of the main axis and slows down
less). The common green changes nothing compared with going straight: counting
over 10 minutes of both scenarios it never changed the forecast used. Where the
directions have different traffic lights, the forecast almost always gives the
same green to all, and where it does not the stretch is short (Hamburg's network
splits the road where the lanes divide, often less than 50 m from the line) and
the lane has already revealed the turn. In simulation the turn stays known; on
the road with no destination `straight` is enough.

### With a phone's GPS

In simulation every car knows exactly where it is. A phone does not:
`positioning.Phone` turns the true position into what an ordinary phone would
report:

- **Error along the road:** about ±5 m for the position and ±0.5 m/s for the
  speed.
- **Frequency and delay:** one reading per second, which arrives with 1 s of
  delay.
- **Signal gaps:** on average one every 5 minutes, lasting 5 to 20 s (underpasses,
  tall buildings).

The car is assumed to be on its road (map matching), so the uncertainty concerns
only how far ahead it is along the route. The advice can use this data in three
ways (`--gps`):

- `raw`: the last reading as it is, 1–2 s old.
- `filtered`: a Kalman filter on position and speed along the road. It averages
  the noise, brings the estimate to "now" beyond the delay and during a gap keeps
  estimating, with a growing uncertainty.
- `filtered` with suspension: when the uncertainty exceeds 15 m
  (`--gps-max-sigma`) the advice stops and the car drives as without DriveNow.

| Mean of 2 seeds | Stops | Brakings | Energy in the brakes | Time | Trips finished |
|---|---|---|---|---|---|
| Willy-Brandt-Straße, exact position | 3.03 | 9.52 | 222 kJ | 334 s | 2,857 |
| Raw GPS | 3.23 | 9.38 | 232 kJ | 372 s | 2,676 |
| Filtered GPS | 3.20 | 9.58 | 226 kJ | 355 s | 2,858 |
| Filtered, suspended beyond 15 m | 3.17 | 9.51 | 228 kJ | 353 s | 2,777 |
| Gärtnerstraße (half traffic), exact position | 0.99 | 2.86 | 102 kJ | 187 s | 606 |
| Raw GPS | 1.02 | 2.34 | 77 kJ | 190 s | 604 |
| Filtered GPS | 1.00 | 2.75 | 94 kJ | 178 s | 607 |
| Filtered, suspended beyond 15 m | 1.00 | 2.77 | 97 kJ | 185 s | 607 |

The error of the position used by the advice, measured at every update:

| Mode | Median error | 90th percentile | Mean error |
|---|---|---|---|
| Raw | 4.1–4.4 m | 12–14 m | 2.5–3.6 m behind |
| Filtered | 1.9–2.0 m | 4.0 m | 1.5–1.8 m ahead |

- **Raw:** using the readings as they are costs a lot at Willy-Brandt-Straße:
  - travel time +11%;
  - energy in the brakes +5%;
  - 6% fewer finished trips.

  At Gärtnerstraße, instead, the energy in the brakes goes down; I have not
  verified the reason.
- **Filtered:** the filter sets almost everything right:
  - **Willy-Brandt-Straße:** energy +2% and the same finished trips, but about
    +6% remain both in time and in stops. It is the cost that remains to be
    understood, probably the small lead of the estimate when the car slows down.
  - **Gärtnerstraße:** the filtered one does even a little better than the exact
    position. It is a difference within the variability the advice already has,
    so not an advantage.
- **Suspension:** adds nothing. It stops in 3% of the updates, that is during the
  gaps, and there the filter's estimate was already enough. It stays as a safety
  net for gaps longer than the simulated ones.

On the road the filtered position should therefore be used, never the last raw
reading.

A detail of the simulation: the SUMO network does not count the length of the
junctions, so to the phone I pass the distance actually travelled, junctions
included. Before I fixed it, while a car crossed a junction the phone saw a
stationary position and a non-zero speed, and the filter seemed to be wrong much
more: 90th percentile of 16 m instead of 4.

In this test the position of the other cars (queues, vehicle ahead) and the
passages from which the traffic lights without data are learned remain exact:
here the simulated phone concerns only the position of the car that receives the
advice.

### Where the other cars are

The advice looks at the cars around at three moments:
- **the queue ahead:** how many cars are stopped before the line;
- **who follows closely:** with a car right behind, you do not slow down early;
- **the gaps on the main road:** at a priority junction.

So far the simulation knew all of them, including those without DriveNow. On the
road this is not so.

**What can really be known.** No data provider gives the individual moving cars:
they are personal data.
- **TomTom Traffic Flow:** for a point it gives the current speed and the
  free-flow speed of the road stretch, with a few minutes of delay.
- **Waze for Cities:** gives the queues (line, speed, length, level), but only to
  public bodies.
- **DriveNow cars:** are the only ones that can be known one by one, and only
  because their phone says so.

The "database of moving cars" (`drivenow/fleet.py`, `FleetDB`) therefore has two
layers:
- **The DriveNow cars one by one.** Each phone sends its position once a second,
  under a convenience name, and after 3 s without news the car is forgotten. A
  DriveNow car stopped in a queue also reveals the cars that cannot be seen: up to
  the line (or up to the first seen car that sets off again) the road is
  stationary, so that stretch is filled with stopped cars every 7.5 m. With a file
  path, every position also ends up in a SQLite archive for analysis and replays.
- **The aggregate traffic per stretch.** If a stretch flows below half of its
  free-flow speed, the arrival at the line cannot be faster than that speed.

In addition there is a safety rule. A gap on the main road in which nobody is seen
is not a free gap if the cars without DriveNow are not seen, just as an unknown
traffic light is not a green. With less than 90% of cars on DriveNow the advice no
longer slows down to take a gap: it gives the usual priority advice.

For the real road:
- `TomTomFlow` (`drivenow/traffic_sources.py`) queries Flow Segment Data for the
  midpoint of each stretch. It spreads the requests according to the quota budget
  and one response updates all the stretches along the returned segment.
- `WazeJams` reads the queues of the partner feed.
- `POST /api/report` of the server receives the position of a phone.
- `tools/edge_points.py` computes lon/lat and direction of each stretch of the
  network, already saved in `data/hamburg/*/edge_points.json`.

The adapters are tested only on responses I wrote myself following the published
formats: a live test requires the TomTom key and access to `api.tomtom.com`,
which is blocked from the development environment.

**How I measured it.** In simulation `--occupancy` chooses what the advice sees:
- `truth`: all the cars, as so far;
- `fleet`: only the DriveNow cars;
- `fleet+flow`: the DriveNow cars plus the mean speed of each stretch.

In `fleet+flow` the speed is computed on the cars present, averaged over 60 s and
delivered with 60–120 s of delay: it is an assumption about what TomTom-type data
looks like, not the TomTom data. Results for the DriveNow cars only, mean of 2
seeds, 60 min:

| | Stops | Brakings | Energy in the brakes | Time | Trips finished |
|---|---|---|---|---|---|
| Willy-Brandt-Straße, 25% DriveNow, all cars | 3.16 | 9.77 | 245 kJ | 334 s | 739 |
| DriveNow cars only | 3.33 | 10.48 | 269 kJ | 343 s | 719 |
| Plus aggregate traffic | 3.25 | 10.29 | 264 kJ | 340 s | 726 |
| Willy-Brandt-Straße, 50% DriveNow, all cars | 3.04 | 9.64 | 234 kJ | 349 s | 1,348 |
| DriveNow cars only | 3.10 | 10.08 | 249 kJ | 336 s | 1,474 |
| Plus aggregate traffic | 3.09 | 9.75 | 239 kJ | 338 s | 1,422 |
| Gärtnerstraße (half traffic), 25% DriveNow, all cars | 1.02 | 2.81 | 110 kJ | 186 s | 148 |
| DriveNow cars only | 1.01 | 2.87 | 115 kJ | 187 s | 148 |
| Plus aggregate traffic | 1.07 | 2.82 | 110 kJ | 198 s | 148 |
| Gärtnerstraße (half traffic), 50% DriveNow, all cars | 0.95 | 2.73 | 102 kJ | 175 s | 293 |
| DriveNow cars only | 0.97 | 2.77 | 106 kJ | 176 s | 293 |
| Plus aggregate traffic | 0.98 | 2.72 | 101 kJ | 183 s | 292 |

- **Seeing only the DriveNow cars costs.** The energy in the brakes goes up by
  3–10%: more with fewer DriveNow cars and on the busiest road
  (Willy-Brandt-Straße at 25%: +10%, with 7% more brakings). It is the price,
  hidden so far, of the move from simulation to the road.
- **The aggregate traffic recovers much of it.** At Willy-Brandt-Straße at 50% it
  comes back to +2%, at Gärtnerstraße to the same level as when all cars were
  seen. At 25% on Willy-Brandt-Straße it recovers only one fifth.
- **But at Gärtnerstraße it costs time:** +5–6%, in both seeds. The most likely
  cause is that the mean speed of a stretch in front of a traffic light is low
  even just because of the red, and the advice reads it as slow traffic, delaying
  the arrival. The next step is to use it only where the slow stretch is not
  explained by a known traffic light.
- **The time at Willy-Brandt-Straße cannot be compared well across rows.** There
  the number of finished trips changes a lot from one test to the other (at 50%:
  1,348 against 1,474), so the congestion is not the same.
- **The other cars, without DriveNow, do not change appreciably.**

I did not separate how much the rule on gaps weighs compared with the unseen
queues: both are active in `fleet` and `fleet+flow`. In simulation the default
stays `truth`, to compare with the previous results; the numbers to expect on the
road are those of `fleet+flow`.

### Cars estimated from three sources: phones, loops, speed per stretch

Nobody has all the cars one by one, but three sources together give a good
estimate of how many are stopped at each traffic light:
- **the DriveNow phones:** our cars one by one (`fleet.py`);
- **the loops at the traffic lights of Hamburg:** for some lanes the city
  publishes live whether the loop in front of the line is occupied. Each passage
  from free to occupied is a car;
- **the TomTom-type speed per stretch:** emulated in simulation, as in the
  previous section.

**The queue estimator** (`drivenow/estimator.py`) always starts from the colour of
the traffic light; the loops provide the two numbers that the colour leaves open.
- **On red:** every car that arrives joins the queue. The queue starts when the
  first car stops on the loop in front of the line, and then grows at the rate of
  the arrivals, that is the passages of the last 5 minutes, frozen when the red
  starts, because on red nobody passes. If on red the loop is free, there is no
  queue. What was left at the end of the green is carried into the red.
- **On green:** the queue sets off, and each passage on the loop is a car leaving.
  It ends when the count reaches zero or when nobody passes on the loop for 3 s.
- **Yellow counts as red**, as in the advice.
- **A lane has the green if any of the directions that start from there has it**
  (straight, right…). A first version looked at a single direction, and some lanes
  came out red for minutes while cars were passing.

Only where the colour is not known are the loops used alone:
- a car stopped on the loop for more than 3 s is the head of a queue, which grows
  at the rate of the arrivals;
- when the loop frees up, the queue empties one passage at a time.

In simulation the colours come from the recording that controls SUMO's traffic
lights; live from the city's stream.

The estimated queue is added to the one shown by the phones, from the line
backwards, also on the preceding stretches. Hamburg's network splits the
approaches where the lanes divide, and many loops sit on 8 m stretches. On these
approaches the speed per stretch is no longer used: the queue is already counted
by the loops, and the mean speed lowered by the red is no longer mistaken for slow
traffic.

**Where the loops are.** `drivenow/hamburg/detectors.py` puts each loop on the
SUMO lane it watches: it derives it from `links.json` and from the network's
connections. Matched to a SUMO lane remain:
- 15 lanes on 12 approaches at Willy-Brandt-Straße;
- 11 lanes on 6 approaches at Gärtnerstraße.

They are almost all on side roads: the main axis of Willy-Brandt-Straße has none.
The distance from the line is not in the data: I set it to 2 m (`--det-offset`).

In the simulated hour the emulated loops count a total different from that of the
recording:

| Scenario | Emulated loops | Recording |
|---|---|---|
| Willy-Brandt-Straße | 945–985 cars | 1,118 |
| Gärtnerstraße (half traffic) | 200–213 cars | 123 |

At Gärtnerstraße some real loops count little or nothing.

**Results** for the DriveNow cars only, mean of 2 seeds, 60 min, `--occupancy fused`, compared with the previous section. The column "Loops without traffic light" is the first version of the estimator:

| | All cars | DriveNow only | Plus speed per stretch | Loops without traffic light | Loops with traffic light |
|---|---|---|---|---|---|
| Willy-Brandt-Straße 25%: energy in the brakes | 245 kJ | 269 kJ | 264 kJ | 258 kJ | 265 kJ |
| time | 334 s | 343 s | 340 s | 335 s | 344 s |
| Willy-Brandt-Straße 50%: energy in the brakes | 234 kJ | 249 kJ | 239 kJ | 239 kJ | 238 kJ |
| time | 349 s | 336 s | 338 s | 347 s | 333 s |
| Gärtnerstraße 25%: energy in the brakes | 110 kJ | 115 kJ | 110 kJ | 110 kJ | 109 kJ |
| time | 186 s | 187 s | 198 s | 181 s | 175 s |
| Gärtnerstraße 50%: energy in the brakes | 102 kJ | 106 kJ | 101 kJ | 100 kJ | 100 kJ |
| time | 175 s | 176 s | 183 s | 178 s | 172 s |

**Error on the queues.** Every 5 s, for every approach with a loop, I compare the
real stopped cars with the estimated ones. Mean absolute error, mean of the two
seeds; in brackets the mean bias:

| Approaches with a loop | Stopped cars on average | DriveNow only | Loops without traffic light | Loops with traffic light |
|---|---|---|---|---|
| Willy-Brandt-Straße 25% | 2.3–2.4 | 1.2 (−1.1) | 1.06 (−0.7) | 0.96 (−0.7) |
| Willy-Brandt-Straße 50% | 2.6–2.9 | 0.7–0.8 (−0.6) | 0.81 (−0.4) | 0.61 (−0.3) |
| Gärtnerstraße 25% | 1.1–1.2 | 0.8 (−0.8) | 0.62 (+0.5) | 0.42 (+0.1) |
| Gärtnerstraße 50% | 1.2–1.3 | 0.6 (−0.6) | 0.61 (+0.5) | 0.36 (+0.1) |

- **With the traffic light the queue estimate is the best in all four cases.** At
  Gärtnerstraße the error is 40–50% lower than with the phones alone and the bias
  disappears. At Willy-Brandt-Straße the error drops by 10–20% compared with the
  phones alone.
- **On the advice:**
  - at Gärtnerstraße the energy stays at the level of when all the cars were seen,
    and the time cost of the speed per stretch (+5–6%) disappears entirely;
  - at Willy-Brandt-Straße at 50% the energy is +2% from that level;
  - at Willy-Brandt-Straße at 25% it does not improve over the speed per stretch
    (265 kJ against 264): the time of the two seeds is very different (357 s and
    331 s), and there the loops cover only side roads.
- **On the approaches without a loop nothing changes**, and they are the majority:
  on the total of the approaches the error stays almost the same. The limit is the
  coverage of the loops, not the method.

**The real data.** `drivenow/hamburg/live.py` connects to
`wss://tld.iot.hamburg.de/mqtt` with the standard library alone: MQTT over
websocket, through the proxy if there is one. The broker closes the connection if
the subscription arrives before its acknowledgement. `tools/hamburg_live.py`
listens to the loops and the traffic lights of a scenario and passes the loops to
the estimator. Outcome: a 10-minute listen on 23 November 2026, from 5:08
Hamburg time (Monday at dawn, little traffic):

| Scenario | Messages from the loops | Loops that spoke | Median delay | Messages from the traffic lights |
|---|---|---|---|---|
| Willy-Brandt-Straße | 210 | 19 of 38 | 1.1 s | 2,768 |
| Gärtnerstraße | 478 | 22 of 38 | 1.7 s | 3,023 |

Every car makes two messages (occupied and then free), so these are about 100 and
240 cars. At the end of the listen the estimator showed one stopped car at an
approach of Gärtnerstraße and none elsewhere. The live stream is therefore there,
and is almost immediate. Whether the silent loops were idle because of the little
traffic or because of a fault must be seen with a listen in the rush hours.

### Public data on traffic, travel times, traffic lights, queues and roadworks

There is no single source: there are hundreds of portals, but they use few formats.
DriveNow therefore has an adapter per format (`drivenow/sources/`), and each one
writes into the car database (`fleet.py`) three things:
- the speed per stretch;
- the travel times;
- the obstructions (`drivenow/road_events.py`): roadworks, closures, restrictions,
  temporary limits, incidents, obstacles, queues with their length, weather,
  movable bridges, traffic lights out of service. Each has its own line or point in
  lon/lat, start and end, and is matched to the stretches of the network.

| Adapter | Source and format | What it gives | Access |
|---|---|---|---|
| `datex2.py` | DATEX II v2 and v3, the European standard: Netherlands (NDW), Germany (Mobilithek), France, Belgium, Luxembourg, Finland, Latvia, Porto, United Kingdom, Scandinavia | situations, speeds and flows per site, travel times | open or registration |
| `autobahn.py` | Autobahn GmbH API | roadworks (with limit), warnings, closures on German motorways | open, no key |
| `hamburg_traffic.py` | "Verkehrslage Hamburg" (WFS) | traffic state on every road, every 5 minutes | open |
| `hamburg_police.py` | Hamburg police messages (WFS) | roadworks, closures, queues, incidents, traffic lights out of service | open (DL-DE BY 2.0) |
| `hamburg/live.py` | Hamburg traffic lights and loops (MQTT) | colours, seconds of cycle, passages on the loops | open |
| `digitraffic.py` | Fintraffic (Finland) | roadworks with limit and dates, warnings, weight limits | open |
| `torino.py` | 5T Torino | flow and speed per point, every 5 minutes | open |
| `wzdx.py` | Work Zone Data Exchange (USA) and the USDOT registry of feeds | roadworks with limit and closed lanes | open or key |
| `here.py` | HERE Traffic API v7 | speed, queue intensity, incidents, closures | key |
| `traffic_sources.py` | TomTom Traffic Flow; Waze for Cities | speed per stretch; queues | key; public bodies only |
| `osm.py` | OpenStreetMap via Overpass | where the traffic lights are, limits, roads under works | open |

**DATEX II:** only the positions given in coordinates are read. Those given only in
Alert-C codes need each country's tables: they are counted and discarded, without
guessing them. Belgium, for example, today has 221 out of 221.

**WZDx:** a "detour" event is the route of the diversion, that is the open road on
which traffic is sent. It is kept as "other" and not as a closure: otherwise the
very road used to bypass the roadwork would be closed.

**What is derived:**
- **Travel time of each stretch** (`FleetDB.travel_time`), with its source and its
  age. The most direct available is taken:
  1. the measured one (DATEX II, NDW);
  2. that of the DriveNow cars that have crossed it;
  3. the length divided by the speed per stretch (TomTom, HERE, Verkehrslage, DATEX);
  4. the limit.
- **Queues:** a reported queue with its length (Waze, DATEX II, HERE, Autobahn)
  becomes stopped cars at the end of its stretches. On approaches with a known
  traffic light the loop estimator stays.
- **In the advice:**
  - a roadwork ahead with a lower limit makes the car slow down in time, without
    hiding the traffic lights after it (new `limit` check in the engine);
  - a closure makes the car arrive stopped earlier, even right after a traffic
    light;
  - a traffic light reported out of service is not used: it is never a green;
  - "Roadwork" and "Road closed" appear on the panel.
- **In simulation:** `SumoWorld.load_road_events` gives the obstructions to the
  advice and, if requested, also to the SUMO lanes, so that all the simulated cars
  comply with them.

**The catalogue:** `data/traffic_sources.json` collects 159 sources in 25
countries, built with `tools/build_sources_catalog.py`:
- from the links of `graphhopper/open-traffic-collection`;
- from the USDOT registry of roadworks (43 feeds);
- from the manually verified sources.

For each one there are:
- country or area;
- data types;
- format;
- access (open, registration, key, bodies only);
- the adapter that reads it (81 sources);
- the outcome of the check from this environment.

`tools/sources_catalog.py` lists them by country, type, access or adapter, and with
`--check` tries to reach them. Outcome of the check of 23 November 2026, after
opening the catalogue's hosts in the development environment:

| Outcome | Sources |
|---|---|
| Reached | 87 |
| No answer (the site does not respond, interrupts or times out) | 49 |
| Error (HTTP 404: the page is gone) | 8 |
| Blocked by this environment's network | 6 |
| Moved to a home page (the data is no longer there) | 2 |
| Not checked (Hamburg MQTT, not HTTP; read by `hamburg/live.py`) | 1 |

Before opening the hosts the sources reached were 19. After the check 2 Hamburg
sources were added: the WFS of the city's roadworks (reached) and the DATEX II
offer of the LSBG on Mobilithek (subscription only). The environment accepts at
most 128 hosts, so:
- 12 moved sources are in the catalogue with the new address (`moved_from` keeps
  the old one);
- the 4 documentation pages of Google, HERE, TomTom and Waze remain blocked, where
  there is no data anyway (the environment's service does not accept them);
- also blocked remain the second redirect of National Highways (England) and the
  Illinois feed, which asks for a key.

**Live readings** (`tools/public_data_check.py`, 23 November 2026, 12:14 UTC; full
outcome in `data/public_data_check_2026-11-23.json`):

| Source | Received | On the Hamburg networks |
|---|---|---|
| Hamburg police | 243 active reports out of 245: 156 closures, 62 roadworks, 19 restrictions, 7 queues, 1 traffic light out of service | Willy-Brandt-Straße: 2 closures, 2 roadworks, 3 restrictions; Gärtnerstraße: none |
| Verkehrslage Hamburg | 645 + 356 stretches, data from 4.5 minutes before | speed on 617 of the 867 stretches of Willy-Brandt-Straße and on 92 of the 105 of Gärtnerstraße |
| Motorways around Hamburg (A1, A7, A23, A24, A25, A255) | 604 obstructions: 528 roadworks, 67 closures, 5 queues, 3 hazards, 1 incident (251 with limit) | none: the two networks are city streets |
| NDW (Netherlands) | 1,294 situations (1,287 with coordinates), 102 temporary limits, 1,634 scheduled bridge openings, 20,619 sites (17,715 with speed), 67,795 stretches (65,927 with travel time) | — |
| Finland | 824 roadworks (614 with limit), 19 warnings, 20 weight limits | — |
| Torino | 112 points, mean speed 63.6 km/h | — |
| Belgium | 221 situations, all Alert-C only | — |
| Porto (DATEX II v3) | valid publication, no disruption in progress | — |
| US roadworks (WZDx, 25 open feeds of the 28 active without key) | 42,167 events: 14,969 roadworks, 1,110 closures, 26,088 detours ("other"); 8,946 active now, 1,368 with limit | — |

**Limits:**
- **HERE and TomTom:** are tested only on responses written following the published
  format, because the key is missing. The same holds for Overpass: the host is
  open, but interrupts the connection from here. These test files end up in
  `_written.json`.
- **WZDx:** of the 28 active feeds without key, New York (empty response), St.
  Charles (connection interrupted) and Kansas (timeout) cannot be read.
- **Direction:** the Hamburg police messages are points without direction. A
  closure in one direction only is matched to both.
- **Speed from the Verkehrslage:** it is estimated from a class (flowing 100%,
  dense 70%, slow 40%, stop-and-go 15% of the free-flow speed). They are my
  assumptions, not numbers from the city.
- **Google Maps, Waze and Apple Maps** have the traffic, but do not give it as
  data: see "Where the other cars are".

### Roadworks and closures of Hamburg in the simulations

**DATEX II for Hamburg: subscription only.** The only DATEX II feed with the
roadworks of Hamburg's streets is the LSBG's "Traffic Disturbance Roadworks" on
Mobilithek (offer 110000000003540000):
- DATEX II v2, updated every hour, open licence;
- to receive it you need a Mobilithek account, the provider's approval and a
  machine certificate issued by Mobilithek.

The client is ready, in `drivenow/sources/mobilithek.py`. It reads the data as
Mobilithek's technical specification (§7.1.2.2.1) provides:
- GET on `https://mobilithek.info:8443/…/subscription/<id>/clientPullService?subscriptionID=<id>`;
- mutual TLS with the certificate, gzip, `If-Modified-Since`;
- 204/304 = nothing new, 403 = subscription not authorised.

It is tested only on a response written following the format
(`tests/data/lsbg_written_v2.xml`): without a subscription I have no real data. **It
does not work from the cloud development sessions**: their proxy intercepts TLS and lets
neither the client certificate nor port 8443 through. It is used from a computer with a
direct connection:

```bash
openssl pkcs12 -in machine.p12 -out machine.pem -nodes
python tools/hamburg_road_events.py --scenario willy-brandt --mobilithek-subscription ID --cert machine.pem
```

**Open sources used now** (`tools/hamburg_road_events.py`; the raw responses are saved in
`data/hamburg/<scenario>/road_events.json`, so the tests can be repeated):
- **Police messages** (`hamburg_police.py`). "rechter/linker Fahrstreifen gesperrt" closes
  that lane. A message valid only at certain hours ("Mo - Fr zwischen 10:00 Uhr und 16:00
  Uhr") is excluded outside those hours.
- **City roadworks** (`hamburg_roadworks.py`, WFS "Bauweiser"): 135 roadworks, read as
  points with start and end date.
  - It is a closure only if the text says "Vollsperrung" and nothing limits it to a
    stretch, an hour or a phase: 2 out of 135.
  - The speed limit exists only if the text writes it explicitly: 1 out of 135.
  - The feed does not say which lanes are closed.
- **Streets cited:** the messages are points without direction, and a point near a junction
  is near several streets. Only the stretches of the cited street are therefore kept
  ("Hamburg, Repsoldstraße zwischen …"). Before this fix the closure of Repsoldstraße also
  closed the Nordkanalbrücke.

**The dates: a "what if".** The simulations reproduce 14 September 2023 from 17:00. Of the
roadworks published today, 14 were in force that day but none on the two networks. The
obstructions read on 23 November 2026 (16:44 in Hamburg) are therefore applied, as they were
at that moment, to the recorded hour: the traffic lights remain those of 2023.

| Willy-Brandt-Straße | What happens in the simulation |
|---|---|
| Repsoldstraße, Hahntrapp: closed (police) | closed stretches, cars diverted |
| Ludwig-Erhard-Straße, Willy-Brandt-Straße: right lane closed (police) | one lane closed out of 3 on each stretch, in both directions (the messages do not say which) |
| Kirchenallee (one lane), Raboisen (one-way), Steinstraße (city roadwork) | no effect: lane not indicated, one-way not represented |
| Spaldingstraße, right lane | excluded: Mon–Fri 10–16 only |

On Gärtnerstraße nothing applicable remains. The city's roadwork is "abschnittsweise
Vollsperrung", that is closed in sections without saying which, and the police report
nothing. That is why I did not run simulations on it.

**Tests on Willy-Brandt-Straße:**
- 25 simulations: 5 seeds × 5 conditions;
- 60 minutes each, of which 10 of warm-up not counted;
- traffic light forecast from the recording ("predict");
- half of the cars with DriveNow, in the tests with DriveNow;
- trips counted: from 2,052 to 2,463 per run.

The seeds change the imprecision of the drivers and which cars have DriveNow; the traffic is
the one reconstructed for that hour. The columns report, per trip, time, stops and braking
energy, with mean ± standard deviation over the 5 seeds. With DriveNow they are those of the
DriveNow cars; without DriveNow, of all the cars.

| Condition | Time (s) | Stops | Braking (kJ) | Cars still in the network at the end |
|---|---|---|---|---|
| without DriveNow, without obstructions | 331.9 ± 7.3 | 3.43 | 376 ± 4 | 753 |
| without DriveNow, with the obstructions | 368.0 ± 36.5 | 3.25 | 381 ± 9 | 722 |
| DriveNow, without obstructions | 345.8 ± 15.9 | 3.01 | 222 ± 2 | 900 |
| DriveNow, with the obstructions (whether it knows them or not) | 385.2 ± 38.9 | 3.04 | 232 ± 4 | 770 |

With the obstructions, in every run 533 cars were diverted and 8 were removed because they
had no other road.

**What can be seen:**
- **Today's obstructions weigh:** +36 s per trip without DriveNow (+11%), with a lot of
  variability between the seeds (± 37 s), due to the diversions and the closed lanes on the
  main axis.
- **DriveNow helps even with the obstructions:**
  - its cars brake 39% less than all the cars without DriveNow (232 against 381 kJ), almost
    as without obstructions (−41%);
  - the price is 14–17 s more per trip (+4–5%).
- **Knowing the obstructions changes nothing here.** "Knows" and "does not know" give the
  same numbers, because:
  - these obstructions have no speed limits;
  - the diverted cars never enter the closed stretches;
  - the advice does not use the closed lanes: it sees them only through the queues.

  The roadwork limits would be needed, which the LSBG DATEX II feed should have and the open
  sources do not.
- **To note, even without obstructions:** with half of the cars on DriveNow at the end of the
  hour more cars remain in the network (900 against 753) and the completed trips are 8% fewer.
  It must be understood separately.

**Limits:**
- **Points without direction:** a lane closed in one direction only is closed in both.
- **Interpreted texts:** closures and lanes are derived from the text with cautious rules,
  which close nothing when in doubt.
- **No real timetables:** the obstructions are today's, the traffic lights and the traffic
  those of 2023.

Results per condition: `data/hamburg/willy-brandt/road_events_results_2026-11-23.json`.

### Other open data from Hamburg: volumes, official limits, zebra crossings, traffic state

Four datasets of the city (Behörde für Verkehr und Mobilitätswende, WFS services on
`geodienste.hamburg.de`, licence [DL-DE BY 2.0](https://www.govdata.de/dl-de/by-2-0)):

| Dataset | What it contains | Use here | Reader |
|---|---|---|---|
| Verkehrsmengen 2019 (DTV) | vehicles per day per stretch of main road, both directions together | calibrated traffic (`routes_dtv.rou.xml`) | `drivenow/sources/hamburg_volumes.py` |
| Zulässige Höchstgeschwindigkeiten | limit per stretch and direction, with time-based rules ("Mo-Fr 6-19 h, otherwise 50") | official limits in simulation | `drivenow/sources/hamburg_speed_limits.py` |
| Fußgängerüberwege | zebra crossings (points) | cautious rule in the advice | `drivenow/sources/hamburg_crossings.py` |
| Verkehrslage | flow class every 5 minutes, live only | check of the simulated speeds | `drivenow/sources/hamburg_traffic.py` |

The first three are read with `python tools/hamburg_public_data.py` and saved in
`data/hamburg/<scenario>/public_data.json` (raw responses plus the reading time). The
calibrated traffic is built with `python tools/hamburg_build.py --scenario ... --demand dtv`.

**What changes in the simulations** (options of `tools/hamburg_experiment.py`; without
options everything stays as before):

- **`--demand dtv`, calibrated traffic.**
  - On the main axis every stretch with an official volume receives DTV × 9% ÷ 2 cars in the
    hour, per direction. The 9% as the share of the rush hour and the split in half between
    the directions are assumptions, written in `scenario.json`.
  - The volumes are from 2019, the traffic lights from 2023.
  - The side streets keep the traffic of before, because they have no open counts.
  - Willy-Brandt-Straße: 372 stretches with volume, 49,037 trips loaded in the hour (before
    4,103). Gärtnerstraße: 48 stretches, 9,780 trips (before 1,507).
  - The flow obtained compared with the target, per stretch: median 0.92 at
    Willy-Brandt-Straße, 0.98 at Gärtnerstraße.
- **`--official-limits`, official limits.** At the recorded time (Thursday, from 17:00) the
  city's limit replaces the OpenStreetMap one, both for the advice and for the cars in SUMO.
  - 38 stretches out of 830 differ at Willy-Brandt-Straße: 16 from 50 to 30, 15 from 50 to 20
    and 2 from 100 to 50.
  - At Gärtnerstraße 4 out of 105 differ.
- **`--crossings`, zebra crossings.**
  - In the 30 m before the crossings the advice never asks to accelerate: "accelerate"
    becomes "hold" (`hold:crossing`). The panel shows them as the next check.
  - The speed limit does not change.
  - The SUMO networks have no pedestrians, so only the advice changes, not the measured
    safety.
  - The crossings fall on 42 stretches at Willy-Brandt-Straße and on 5 at Gärtnerstraße.

**Results.**
- **Setup:**
  - 36 runs: 2 networks, 6 conditions, 3 seeds (1, 2, 3).
  - Each run lasts 60 minutes, with 10 of warm-up.
  - Recorded traffic lights, "predict" forecast, DriveNow penetration 0.5.
- **What the columns count:**
  - "Trips counted" are the trips completed after the warm-up, the minimum and the maximum
    across the seeds. With DriveNow only the DriveNow cars count.
  - Time and braking are per-trip means, ± the standard deviation across the seeds.
  - "Speed on the main roads" is the median, across the main stretches, of the mean speed
    divided by the limit.

Gärtnerstraße:

| Condition | Seeds | Trips counted | Time (s) | Stops | Braking (kJ) | Other cars: time (s) / braking (kJ) | In the network at the end | Speed on the main roads (median, % of the limit) |
|---|---|---|---|---|---|---|---|---|
| without DriveNow, assumed traffic | 3 | 927–951 | 175.6 ± 4.0 | 1.08 | 146 ± 2 | — | 293 | 76% |
| DriveNow, assumed traffic | 3 | 430–482 | 181.6 ± 14.1 | 1.02 | 88 ± 1 | 177.6 ± 12.9 / 145 | 300 | 78% |
| without DriveNow, calibrated traffic | 3 | 4,569–4,623 | 121.6 ± 4.2 | 1.20 | 117 ± 2 | — | 556 | 55% |
| DriveNow, calibrated traffic | 3 | 2,187–2,236 | 156.8 ± 0.9 | 1.48 | 51 ± 0 | 147.6 ± 1.9 / 100 | 657 | 51% |
| without DriveNow, calibrated + limits + crossings | 3 | 4,448–4,628 | 123.6 ± 2.4 | 1.19 | 116 ± 1 | — | 587 | 51% |
| DriveNow, calibrated + limits + crossings | 3 | 2,142–2,195 | 160.6 ± 12.8 | 1.45 | 50 ± 3 | 154.3 ± 6.1 / 98 | 637 | 54% |

Willy-Brandt-Straße:

| Condition | Seeds | Trips counted | Time (s) | Stops | Braking (kJ) | Other cars: time (s) / braking (kJ) | In the network at the end | Speed on the main roads (median, % of the limit) |
|---|---|---|---|---|---|---|---|---|
| without DriveNow, assumed traffic | 3 | 2,395–2,442 | 328.2 ± 7.3 | 3.43 | 376 ± 5 | — | 739 | 87% |
| DriveNow, assumed traffic | 3 | 1,014–1,092 | 356.1 ± 10.2 | 2.97 | 222 ± 3 | 339.3 ± 15.6 / 338 | 930 | 73% |
| without DriveNow, calibrated traffic | 3 | 19,752–19,876 | 142.8 ± 6.3 | 0.85 | 50 ± 1 | — | 4,343 | 11% |
| DriveNow, calibrated traffic | 3 | 8,477–8,683 | 135.5 ± 9.8 | 0.72 | 25 ± 0 | 133.8 ± 13.0 / 38 | 4,571 | 8% |
| without DriveNow, calibrated + limits + crossings | 3 | 19,100–19,648 | 133.6 ± 6.9 | 0.77 | 48 ± 1 | — | 4,367 | 10% |
| DriveNow, calibrated + limits + crossings | 3 | 8,487–8,849 | 127.8 ± 11.4 | 0.70 | 25 ± 1 | 129.5 ± 9.9 / 40 | 4,601 | 8% |

**What they show** (mean ± standard deviation over 3 seeds; it is not a definitive proof):
- **DriveNow brakes much less**, in every condition. At Gärtnerstraße 88 kJ per trip against
  146 without DriveNow (assumed traffic) and 51 against 117 (calibrated traffic). At
  Willy-Brandt-Straße 222 against 376 and 25 against 50. It also brakes less than the other
  cars in the same run.
- **DriveNow's time is a bit longer** than that of the other cars in the same run: +5% at
  Willy-Brandt-Straße with assumed traffic (356.1 against 339.3 s) and +6% at Gärtnerstraße
  with calibrated traffic (156.8 against 147.6 s). In the other cases the difference is
  within the dispersion between the seeds.
- **In dense traffic DriveNow slows down the others too.** At Gärtnerstraße with calibrated
  traffic, when half of the cars use DriveNow, the others take 147.6 s against 121.6 s
  without DriveNow (+21%), and at the end 657 cars remain in the network instead of 556. With
  assumed traffic this effect is not seen.
- **Willy-Brandt-Straße with calibrated traffic gets stuck**: on the main roads the median
  speed is 8–11% of the limit and at the end about 4,300–4,600 cars remain in the network.
  The times count only the trips that manage to finish, so in that condition the numbers say
  little.
- **Official limits and zebra crossings** change the results less than the dispersion between
  the seeds (for example at Gärtnerstraße without DriveNow 121.6 ± 4.2 s against
  123.6 ± 2.4 s).
- **The two traffic variants cannot be compared on time**: the trips are different (with the
  calibrated one there are many more and on different routes). Comparison is made only within
  the same variant.

**Comparison with the traffic state (Verkehrslage).**
- **How it works:** `python tools/hamburg_verkehrslage_check.py --read` reads the live state.
  Then `--compare FILE` puts every main stretch into a class in two ways and counts how often
  they coincide:
  - according to the reading;
  - according to the simulation, that is the mean speed over the limit, assigned to the
    closest class of `SPEED_SHARE`. Those shares (fliessend 1.0, dicht 0.7, zäh 0.4,
    stockend 0.15) are assumptions.
- **Reading used:** Tuesday 24 November 2026, 17:07 Hamburg time, a working day at the hour
  of the recording. Classes observed on the stretches of the network:
  - Willy-Brandt-Straße: 393 flowing, 203 dense and 12 slowed (zäh), out of 608.
  - Gärtnerstraße: 42 flowing and 50 dense, out of 92.
- **How often the simulated class coincides** with the one read, on 61 main stretches at
  Willy-Brandt-Straße and 40 at Gärtnerstraße:

  | Condition | Willy-Brandt-Straße | Gärtnerstraße |
  |---|---|---|
  | without DriveNow, assumed traffic | 49% | 35% |
  | DriveNow, assumed traffic | 39% | 38% |
  | without DriveNow, calibrated traffic | 5% | 32% |
  | DriveNow, calibrated traffic | 8% | 32% |
  | without DriveNow, calibrated + limits + crossings | 3% | 32% |
  | DriveNow, calibrated + limits + crossings | 5% | 30% |

- **What it says:**
  - At Willy-Brandt-Straße the calibrated traffic is much slower than reality: the
    simulation is slower than the reading on 90–93% of the stretches. It is consistent with
    the blockage described above, so there the 9% share for the rush hour is probably too
    high for this simulated network.
  - The assumed traffic is closer: it coincides on 39–49% of the stretches, and is slower on
    46–56%.
  - At Gärtnerstraße the two variants coincide in a similar way (30–38%). With the assumed
    traffic the simulation is faster than the reading on 28–30% of the stretches, with the
    calibrated one on 5–12%.
- **Cautions:**
  - A single 5-minute reading, from another day and another year with respect to the traffic
    lights (2023) and the volumes (2019).
  - The `SPEED_SHARE` shares that translate speed into class are assumptions: with different
    shares the percentages change.
  - The night reading of 00:19 of the same day, used earlier as a test of the check, was
    replaced. The saved reading is in `data/hamburg/<scenario>/verkehrslage.json`.

**Limits:**
- **Different years:** volumes from 2019, traffic lights and side traffic from 2023, limits
  and crossings of today.
- **Assumed rush hour:** the 9% share is an assumption. With this share Willy-Brandt-Straße
  gets stuck in the simulation; in reality perhaps not, because the simulated network has
  fewer alternatives and no gradual entry before 17:00.
- **No pedestrians:** the crossings rule cannot be evaluated for safety.

Results per condition: `data/hamburg/open_data_results_2026-11-24.json` (with the setup of
the runs).

### AVME: live counts of the cameras at the lights (optional, `--demand avme`)

Hamburg's automatic traffic volume recording (AVME): about 1,100 thermal cameras at about 220 lights
count the vehicles inside the camera (anonymous counts, no people or number plates). Service
`HH_STA_Automated Traffic Volume Recording` on the Urban Data Platform (SensorThings, also MQTT at
`iot.hamburg.de`). Source: Freie und Hansestadt Hamburg, Behörde für Verkehr und Mobilitätswende
(name to be checked on the service metadata), licence
[DL-DE BY 2.0](https://www.govdata.de/dl-de/by-2-0). Reader: `drivenow/sources/hamburg_avme.py`
(optional: the server does not import it and it is not in the source registry).

- **Demand.** `python tools/hamburg_build.py --scenario willy-brandt --cache /tmp/hh --demand avme`
  scales `routes_dtv.rou.xml` to the counts of the hour of the four quarters of an hour (a vehicle is
  kept or duplicated, with a fixed seed, by the mean factor of the edges with a station on its route).
  The hour is the most recent one on the same weekday and local hour as the recorded lights (Thursday
  17:00); `--avme-start` (Unix time) picks another. **The counts are of another day than the lights
  (14 September 2023)**: `scenario.json` (`demand_avme`) and the experiment's results say so.
- **Files.** Only the raw answers, small, are committed: `data/hamburg/<scenario>/avme.json`
  (gzip + base64). `routes_avme.rou.xml` (about 8 MB) is in `.gitignore` and `.dockerignore`, so it is
  not in the image of the VM; the same command rebuilds it from `avme.json` and `routes_dtv.rou.xml`
  without the network, byte for byte.
- **No fall-back.** Without the network and without `avme.json` the command stops with an error; it does
  not use DTV in its place. A broken `avme.json` (not JSON, missing keys, bad base64 or gzip, another
  version) stops it too, with "avme.json illeggibile o di un'altra versione": delete it or rebuild it
  with `--demand avme`. With several layers and no `LAYER_15MIN` it stops and lists them. The tools need
  the `tzdata` package where the system has no time zone database (Windows); the server does not.
  Without `avme.json` everything else works as before.
- **Assumptions to check live.** The factor of an edge is the MEAN of the hourly vehicles of the
  datastreams with a station within 30 m of its end: if the service has one datastream per camera or
  lane the mean under-estimates the edge, if it has one per junction it over-estimates it.
  `scenario.json` (`demand_avme.datastreams_per_edge`) says how many datastreams each edge had. A
  station with an hourly count of 0 gives factor 0 and every vehicle that only crosses that edge is
  dropped (a stopped camera is not a real zero): `demand_avme.edges_with_zero_count` lists those edges.
  The paging follows `@iot.nextLink` only if it starts with `https://iot.hamburg.de/v1.1/`.
- **Which edges.** A station counts for the edges that end within 30 m of it. If a station is within 60 m
  of a light of the scenario (`lights_with_station`, decided offline from `lanes.json`) the demand is
  scaled at the junctions; if none is, only the stations at the border of the network are used
  (`scenario.json`, `avme.used_for`: `incroci` or `bordi`). The service does not say which approach a
  camera counts, so a station scales every edge that ends near it. In the synthetic case
  `lights_with_station` is `["467", "78", "79"]`, not only `["79"]`: the lanes of neighbouring lights are
  within 60 m of each other (the radius is unchanged).
- **Queue estimate.** `estimator.CountLane`: where a lane has a camera station but no loop, the arrival
  rate comes from the count of the last quarter of an hour, once it is over (never a datum of the
  future: the first 15 minutes have no rate, use `--warmup 15` or more); on red the queue grows at that
  rate, on green it drains at 0.5 vehicles/s per lane (an assumption). `queue_errors` gets an `avme`
  column (next to `fleet` and `fused`) only if `avme.json` exists and some lane has a station (with
  `used_for` = `bordi` there is none and no column). Colour codes 0 and 9 (missing data) change nothing:
  an earlier green keeps draining the queue. In the simulation the "camera" counts
  the simulated cars (as the emulated loops do), so this column measures the estimate, not the real
  cameras.
- **Not checked live.** From the development environment `iot.hamburg.de` is not reachable: the name of
  the 15-minute layer (`LAYER_15MIN` is `None` until it is read with `layers()` from the first answer),
  the property names and the position of a station are to be checked live. The recorded answers in
  `tests/data/hh_avme_*_sintetico.json` are SYNTHETIC, written to the SensorThings standard, not
  responses of the server. To run, with the network and SUMO (**not run so far**):

```bash
python tools/hamburg_build.py --scenario willy-brandt --cache /tmp/hh --demand avme
for d in dtv avme; do for s in 1 2; do
  python tools/hamburg_experiment.py --scenario willy-brandt --minutes 60 --warmup 15 \
    --occupancy fused --demand $d --seed $s --out /tmp/wb_${d}_${s}.json
done; done
```

Report for each run: seed, scenario, demand, penetration, duration, warm-up, completed trips,
`routes_sha256` and the `queue_error` of `fleet`, `fused` and `avme`; two seeds are not a proof.

### US roadworks (WZDx) in simulation

The roadworks in the WZDx feeds are in the United States, so the tests run on American
networks built around real roadworks, active on 23 November 2026.

**How a scenario is built.** `tools/wzdx_build.py` reads the open WZDx feeds and picks the
roadworks:
- in force for the next hour;
- with a reduced limit or closed lanes;
- from 300 to 2,000 m long.

It then downloads the OpenStreetMap map of the area and turns it into a SUMO network with the
same options used for Hamburg. It keeps the roadwork only if at least 3 nearby traffic lights
remain in the network. In `data/wzdx/<name>/` it saves:
- the network;
- the traffic;
- the coordinates of the stretches;
- `events.json`, that is the feed entries read at that moment: it is a recording, so the
  tests can be repeated.

```bash
python tools/wzdx_build.py --pick 2 --cache /tmp/wzdx
python tools/wzdx_experiment.py predict --scenario modot-44-66-7th-st-lp-44-mo-66 --lights learned --events aware --seed 1 \
    --old-count     # the tables below (previous counting); without it: every car counted, with --drain MIN
python tools/wzdx_summary.py RESULTS_FOLDER
```

The tables in this section were measured with the previous counting (finished trips only, time
from entering the network, warm-up per entry; see
[How cars are counted](#how-cars-are-counted-every-car-counts)): they are redone with
`--old-count`. Without it, the tool counts every car (time from the scheduled departure,
unfinished cars counted separately; with `--drain MIN` it empties the network).

| Scenario | Roadwork (from the feed) | Traffic lights in the network (near the roadwork) |
|---|---|---|
| `idot-ia-12`, Sioux City (Iowa) | Gordon Drive (IA-12) closed in both directions, with detour | 12 (5) |
| `kytc-ky-864`, Louisville (Kentucky) | Logan Street (KY-864), one lane closed northbound for 1.6 km | 31 (14) |
| `modot-44-66-7th-st-lp-44-mo-66`, Joplin (Missouri) | East 7th Street (Route 66), limit of 56 km/h for 1.6 km | 7 (4) |

**What the simulation does** (`drivenow/sumo_world.py`, `drivenow/wzdx_world.py`):
- **Timetable:** the simulation clock starts from the time the feed was read. Each roadwork
  applies between its start and its end, and at the end the lanes go back as before.
- **Limits and lanes:** the limit applies to the lanes in SUMO. The closed lanes are those
  indicated by the feed (counted from the left) when their number coincides with that of
  SUMO; otherwise they are closed from the right. One lane always stays open, unless the road
  is closed.
- **Closed road:** the cars whose route crosses it are diverted. The same holds for the cars
  whose route is no longer passable after a lane closure. A car with no alternative is removed
  and counted ("no way").
- **The advice:** it may know the roadworks ("knows") or not ("does not know"; the road has
  them anyway).
- **Safety measure:** it measures for how long the advice indicates more than the roadwork's
  limit + 2 km/h.

**The traffic lights:** OpenStreetMap says where they are, but for these roads no open timings
exist. SUMO therefore assigns an estimated fixed plan. There are two cases:
- **known timings:** the advice knows that plan, as if the city transmitted it (SPaT);
- **learned timings:** the advice learns each approach from the DriveNow cars
  (`probe.ProbeLearner`), as for the traffic lights without data in Hamburg. A traffic light
  not yet learned gives no advice: it never counts as green, and with the default
  `unknown_lights="block"` neither do the traffic lights beyond it.

**The tests** (measured before the rule on the traffic light without data, point 8 of «How
the calculation works»: a traffic light not yet learned used to be skipped, today it blocks
the advice for the traffic lights beyond; to compare them with new runs use
`--unknown-lights ignore`):
- 105 simulations: 3 scenarios × 7 conditions × 5 seeds;
- 60 minutes each, of which 10 of warm-up not counted;
- assumed traffic of 900 entering cars/h (for these roads there are no open counts);
- half of the cars with DriveNow in the tests with DriveNow.

Trips completed and counted, after the warm-up: from 665 to 701 per run, of which about half
DriveNow.

The traffic file is one per scenario. The seeds therefore change the imprecision of the
drivers in SUMO and which cars have DriveNow, not the demand: the spread (±, standard
deviation over the 5 seeds) measures only that variability.

The columns report, per trip: time, stops and energy dissipated in braking. With DriveNow they
are those of the DriveNow cars; without DriveNow, of all the cars. "Over the limit" is the
share of the time spent in the roadwork in which the advice indicated more than its limit.

| Scenario | Condition | Time (s) | Stops | Braking (kJ) | Over the limit |
|---|---|---|---|---|---|
| Sioux City | without DriveNow, without roadwork | 193.0 ± 0.6 | 1.6 | 533 ± 2 | — |
| | without DriveNow, with the roadwork | 211.4 ± 0.7 | 2.1 | 557 ± 4 | — |
| | DriveNow, known timings | 227.4 ± 7.4 | 1.3 | 242 ± 8 | — |
| | DriveNow, learned timings | 224.2 ± 7.6 | 1.5 | 288 ± 10 | — |
| Louisville | without DriveNow, without roadwork | 186.2 ± 0.2 | 1.9 | 915 ± 5 | — |
| | without DriveNow, with the roadwork | 186.9 ± 0.5 | 1.9 | 917 ± 4 | — |
| | DriveNow, known timings | 196.4 ± 4.8 | 1.2 | 481 ± 16 | — |
| | DriveNow, learned timings | 193.0 ± 3.3 | 1.5 | 538 ± 15 | — |
| Joplin | without DriveNow, without roadwork | 167.0 ± 0.6 | 1.0 | 403 ± 3 | — |
| | without DriveNow, with the roadwork | 167.4 ± 0.5 | 1.0 | 390 ± 3 | — |
| | DriveNow, known timings, knows the roadwork | 176.0 ± 1.5 | 0.5 | 184 ± 3 | 0.0% |
| | DriveNow, known timings, does not know it | 176.1 ± 1.6 | 0.6 | 187 ± 3 | 2.0 ± 0.2% |
| | DriveNow, learned timings, knows the roadwork | 175.0 ± 1.1 | 0.7 | 219 ± 6 | 0.0% |
| | DriveNow, learned timings, does not know it | 175.1 ± 1.6 | 0.8 | 224 ± 7 | 2.1 ± 0.3% |

In all the DriveNow tests there is also the "does not know the roadwork" version. At Sioux
City and Louisville it gives numbers identical to "knows": there the roadwork has no limit,
and the diverted cars never enter the closed stretch. All the numbers are in
`data/wzdx/results_2026-11-23.json`.

**What can be seen:**
- **With the roadwork, DriveNow still helps.** The DriveNow cars brake about half (−48% to
  −57% with known timings, −41% to −48% with learned timings) and stop less.
  - **Price:** 6–16 s more per trip, that is 3–8%.
  - **The closed roadwork (Sioux City)** lengthens everyone's trips: +18 s without DriveNow,
    +25 s for the DriveNow cars.
  - **37 cars out of about 900** had no other road and were removed: their trips are not
    counted.
- **Knowing the roadwork matters where there is a limit (Joplin).** The advice that does not
  know it indicates more than 56 km/h for 2% of the time spent in the roadwork; the one that
  knows it, never.
  - Braking drops slightly, about 2%, within the variability between the seeds.
  - The effect is small because the roadwork's limit coincides with the road's (35 mph) over
    almost its whole length. It exceeds the road limit only on 4 stretches where OSM has no
    `maxspeed` and SUMO puts 100 km/h.
- **A closed lane (Louisville)** changes times little: +0.7 s without DriveNow.
  - It did, however, force the diversion of 204 cars, whose turn started from the closed
    lane.
  - 24 cars were removed because they had no other road.
- **Learned timings versus known timings:** 6–9 points less braking advantage, but always
  above 40%.

**Errors found while doing these tests (fixed, with tests):**
- **Roadworks and road limits.** With the obstructions loaded, the advice treated every
  normal drop of the limit along the route as a roadwork. Now a "roadwork" check arises only
  from a temporary limit lower than the road's.
- **Estimated and merged traffic lights.** When SUMO gave the traffic light a name different
  from the junction's ("GS_…" for the estimated ones, merged installations),
  `load_sumo_net` left the junction without its programme: at Sioux City it was 10 out of 12.
- **WZDx:**
  - a `NaN` limit (Indiana feed) now means "no limit";
  - two or more lanes per car all closed are a closure even if the shoulder stays open
    (Iowa);
  - a single lane listed as closed is not (Kentucky).

**Limits:**
- The traffic lights and the traffic are not the real ones: the plan is estimated by SUMO
  and the volume is assumed.
- **Lane closures:** which lane to close is deduced from the feed's order only when the
  number of lanes coincides.
- **Diversions:** SUMO's fastest route is used, not the alternative route indicated by the
  feed ("detour").
- The cars removed for lack of a road do not enter the means.
### Gärtnerstraße: a covered corridor

Here 9 of the 11 signalised installations in the area have real data, and so do 53% of
SUMO's traffic-light links (the others are mostly turning lanes and side streets without
data). The network includes only a strip of 80 m around the corridor, so the side streets are
short.

The forecast, measured on the signals used by the simulation:

| In | 5 s | 15 s | 30 s | 60 s | 90 s |
|---|---|---|---|---|---|
| Correct state | 96.0% | 95.8% | 95.6% | 95.3% | 95.2% |
| Predicted green, was red | 1.9% | 2.0% | 2.2% | 2.4% | 2.3% |
| Real green not predicted | 2.1% | 2.2% | 2.2% | 2.3% | 2.5% |

(Remeasured with `tools/forecast_accuracy.py`: the 38 signals of `links.json` present in the
recording, every 5 s for 60 minutes, without the instants when the data stream has been silent
for more than 10 minutes, from 914 s to 1550 s. Before, those instants were compared with the
last state recorded before the gap, and the table gave 96.8% at 5 s.)

Half of the estimated traffic (at full traffic the cut-out network jams), one hour, 0% versus
100% of the cars on DriveNow. "Axis" are the trips that travel the corridor for at least 60% of
the road (about 360 trips); "all" are all the trips (about 610):

| Trips | Advice | Stops | Brakings | Energy in the brakes | Time |
|---|---|---|---|---|---|
| Axis | none | 0.98 | 2.71 | 136 kJ | 160 s |
| | forecast | 0.94 | 2.48 | 100 kJ | 169 s |
| | oracle | 0.91 | 2.46 | 101 kJ | 164 s |
| All | none | 1.06 | 3.15 | 159 kJ | 189 s |
| | forecast | 1.02 | 2.86 | 118 kJ | 178 s |
| | oracle | 1.02 | 2.83 | 117 kJ | 180 s |

With almost complete coverage the energy wasted in the brakes drops by a quarter (−26%),
brakings by 8–9% and stops by 4–7%. On the axis the forecast costs 9 s per trip (+5.5%)
against the oracle's 3.5 s: these are the greens that the model does not give as certain, so
the car slows down for nothing. On all the trips the time instead drops, because fewer queues
form.

It is a single simulation per case, with a single random seed: the small differences (stops,
time) should be taken as indications, not as precise measurements.

## Self-driving cars: cameras, radar, lidar

So far the advice was for a driver, and the car ahead, the queue and the colour of the traffic
light came from the simulation (on the road: from connected cars and the published traffic
light timings). With `--autopilot` the DriveNow cars drive themselves and see the road with
their **own sensors**, like a Tesla. Unlike Tesla, which uses cameras only, DriveNow can add
radar, lidar and the traffic light timings transmitted by the road (V2I).

```bash
python -m drivenow.server --autopilot                                  # camera + radar, clear
python -m drivenow.server --autopilot --sensors camera --weather fog   # camera only, fog
python -m drivenow.server --autopilot --double-parking 30 --pedestrians 60
```

Following a self-driving car, the panel says what it sees ("car at 22 m (camera + radar) ·
red light · pedestrian waiting"), and the map draws, dashed, the object where the sensors
place it, plus the zebra crossings and whoever is using them.

### The sensors (`drivenow/perception.py`)

The roads of the simulator have one lane, so the scene lies along the route: the first car
ahead (the sensors cannot see through it), the next traffic light, the zebra crossings, the
cars on the main road when it is necessary to give way, and the objects that a radar mistakes
for obstacles. The camera is not simulated pixel by pixel: what is simulated is what comes
out of an image recogniser (a neural network that finds cars and pedestrians and reads the
traffic lights), that is whether it finds the object, at what distance it places it and how
often it is wrong. A real recogniser plugs in at the same point.

| Sensor | Car ahead (clear) | Pedestrians | Main road (from the side) | What it cannot do |
|---|---|---|---|---|
| Camera | 150 m; error ~2.5 m at 50 m, ~7 m at 100 m | 80 m | 80 m | measures distances and speeds badly; night, rain and above all fog shorten it; the only one that reads the traffic light (120 m) |
| Radar | 160 m; error 0.3 m and 0.15 m/s | poorly: half of the time, within 60 m | 80 m, moving cars only | every now and then sees a stationary obstacle that is not there ("ghost", 2 per km); does not read colours |
| Lidar | 120 m; a few centimetres | 60 m | 80 m | does not read colours; rain and fog shorten it a lot |

| Weather | Camera: cars | Camera: pedestrians | Traffic lights | Radar | Lidar |
|---|---|---|---|---|---|
| Night | 60% | 50% (they are not lit) | 100% (they are lights) | 100% | 100% |
| Rain | 70% | 70% | 80% | 90% | 60% |
| Fog | 30% | 30% | 40% | 95% | 35% |

These numbers are plausible but not measured on real sensors: they are changed at the top of
`perception.py`.

**Fusion.** Every object ahead has a Kalman filter on distance and closing speed; every
detection updates the closest object by distance *and* speed, or creates a new one, which is
used after two detections; two tracks of the same object are merged. One rule comes from real
cars: a **stationary** object that only the radar sees is ignored, unless the camera or the
lidar have seen it twice in the last second or it has been seen moving (a car that has
stopped). That removes the radar's ghosts, but it is also the reason why a radar alone does
not find a car that is already stopped: with the radar alone the cars do not even set off,
because they cannot trust any stationary obstacle. In the same way a pedestrian is there if
the camera or the lidar have seen it twice in the last second, or once together with the
radar. The colour of the traffic light changes only when two of the last three readings
agree. The cars on the main road are remembered for one second, carried forward at their
speed.

### How it drives (`drivenow/autopilot.py`)

Pedals only: with a single lane there is nothing to steer. At every step the car takes the
lowest of these accelerations:

- **the car ahead**, as the sensors see it, with 1.5 s of gap (a driver of the simulator keeps
  1.2). It uses the measured distance minus twice its uncertainty: a car seen badly keeps
  further away;
- **a car turning into the same street** from another direction and arriving first at the
  junction: it is followed (it holds for everyone, see below);
- **the stop line**, if it has to stop: red or yellow read by the camera or given by the
  traffic light timings (either is enough). If the timings say that on arrival it will be
  green, it keeps coasting like a DriveNow driver. At priority junctions it stops if a car on
  the main road arrives within 4 s, counting the measurement's uncertainty twice;
- **a pedestrian on the crossing** that the sensors find: it stops beforehand; for one waiting
  on the pavement, if it can stop without braking hard;
- **the DriveNow advice**, slowing down only by lifting the foot;
- **what it does not see yet**: never faster than is needed to stop comfortably (2 m/s²)
  within the distance at which it would see a stopped car (in fog about 36 m, hence 42 km/h);
  the same in front of zebra crossings still out of sight and, without timings, a traffic
  light that it does not yet see green;
- **emergency braking** (6 m/s²) if the impact would arrive within 1.5 s, counting the lowest
  closing speed compatible with the measurement, because a noisy estimate must not slam the
  car's brakes on.

### The simulator for this test

Three things added to the built-in simulator, which also hold for human drivers:

- **taking turns to enter**: two cars turning into the same street from different directions
  no longer overlap, the one that arrives first goes first;
- **double parking** (`--double-parking N`): N cars an hour stop in the lane for 15–40 s,
  stationary obstacles never seen moving;
- **pedestrians** (`--pedestrians N`): crossings in the middle of every street longer than
  150 m, N people an hour per crossing. They wait 1.5 s on the pavement and cross (4 s in the
  lane) when no moving car is too close to stop; 5% instead cross without looking. Whoever is
  hit by a car that could not stop even braking at the maximum (8 m/s²) is counted separately.

The simulator's people see everything without errors and react immediately: the comparison
with them is in their favour.

### Results

> The tables in this section were measured with the previous counting (finished trips only, time from entering the network; see [How cars are counted](#how-cars-are-counted-every-car-counts)), except where «every car counted» is stated.

`tools/perception_experiment.py --old-count` (the previous counting; without `--old-count`
the tool counts every car and adds the `unfinished` column, with `--drain MIN` it empties the
network): seeds 1, 2 and 3, 30 minutes each, no warm-up (the finished trips count from the
start), 220 cars per hour per entry, all DriveNow self-driving (except the first two rows),
30 cars an hour double-parked, 60 pedestrians an hour per crossing. Demo town: about 3,450
finished trips, 3,000 km and 4,000 pedestrians per case (sum of the three seeds). Values per
trip: mean of the three seeds, in brackets the best and the worst seed. "Not seen" is the
share of instants in which there really was a car within 40 m and the sensors did not report
it. The counts on the right are totals of the three seeds.

| Demo town | Brakings | Energy in the brakes | Time | Distance error | Not seen | Pedestrians hit | Missed priorities | Ghost brakings |
|---|---|---|---|---|---|---|---|---|
| People, without DriveNow | 3.03 (2.99–3.06) | 113.7 kJ | 108 s | | | 0 | 0 | |
| People with the DriveNow advice | 1.97 (1.91–2.03) | 39.3 kJ | 114 s | | | 0 | 0 | |
| Perfect sensors (reference) | 2.17 (2.14–2.20) | 37.9 kJ | 116 s | 0 | 0 | 2 | 0 | 0 |
| Clear, camera | 3.60 (3.53–3.66) | 41.4 kJ | 118 s | 0.55 m | 1.5% | 4 | 0 | 0 |
| Clear, camera + radar | 2.52 (2.48–2.55) | 40.6 kJ | 118 s | 0.19 m | 0.8% | 0 | 0 | 5 |
| Clear, + lidar | 2.48 (2.42–2.56) | 39.3 kJ | 115 s | 0.16 m | 1.2% | 4 | 0 | 8 |
| Night, camera | 3.99 (3.76–4.14) | 48.6 kJ | 119 s | 0.88 m | 1.5% | 3 | 0 | 5 |
| Night, camera + radar | 2.46 (2.25–2.71) | 43.2 kJ | 117 s | 0.25 m | 1.1% | 3 | 0 | 15 |
| Night, + lidar | 2.59 (2.53–2.63) | 42.7 kJ | 117 s | 0.24 m | 1.1% | 3 | 0 | 18 |
| Rain, camera | 3.59 (3.41–3.92) | 42.4 kJ | 116 s | 0.75 m | 1.3% | 10 | 0 | 5 |
| Rain, camera + radar | 2.55 (2.52–2.60) | 41.8 kJ | 117 s | 0.23 m | 1.2% | 2 | 0 | 12 |
| Rain, + lidar | 2.50 (2.43–2.64) | 42.2 kJ | 116 s | 0.21 m | 1.0% | 2 | 0 | 25 |
| Fog, camera | 5.31 (4.97–5.79) | 49.2 kJ | 131 s | 1.24 m | 1.8% | 11 | 9 | 8 |
| Fog, camera + radar | 2.95 (2.84–3.04) | 40.7 kJ | 129 s | 0.27 m | 1.5% | 3 | 0 | 12 |
| Fog, + lidar | 3.53 (3.51–3.57) | 44.0 kJ | 127 s | 0.28 m | 1.3% | 4 | 0 | 34 |

Whoever was hit with no possibility of stopping is counted separately and does not appear
here: from 2 to 9 per case, 9 also for the people without DriveNow.

**Safety.** In no self-driving case, neither here nor in the 3×3 grid (about 4,000 km per
case), were there rear-end collisions or traffic lights run on red; the people without
DriveNow, in the demo town, one rear-end collision and one red light. The avoidable
pedestrians hit are all pedestrians who cross without looking: even with perfect sensors 2
remain, because the car brakes at 6 m/s² while the calculation uses 8 m/s²; with the camera
alone they rise to 10–11 with rain and fog, with camera and radar they stay at 0–3. The missed
priorities (entering the junction less than 2 s before a car on the main road) occur only with
the camera alone in fog: 9 in about 3,000 km, because from the side it sees only 24 m.

**Driving.** The camera alone measures distances with an error three times larger and the car
corrects more: +66% of brakings in clear weather, +145% in fog, compared with perfect sensors.
With the radar the brakings stay at +13–36%. Fog costs everyone 9–13% of time, because no
sensor makes it safe to go faster than what the camera or the lidar see.

**Lidar.** In the city it adds little: the radar already gives the distance to the decimetre.
In this model it even does worse on two points, which I have not explained: with fog more
brakings (3.53 against 2.95, a difference larger than that between the seeds) and more ghost
brakings (8–34 against 5–15). It must be investigated before drawing conclusions about the
real lidar.

In the 3×3 grid the picture is the same: brakings 0.75 per trip with perfect sensors, 1.16
with the camera alone, 0.90 with camera and radar (clear); 2.40 and 1.38 with fog. Avoidable
pedestrians hit: 16 with the camera alone in fog, 0–6 in the other cases.

**The traffic light timings cannot be seen with a camera.** A camera reads the colour of now,
not when it will change. Removing the timings (`--no-light-timing`) the car sees the red and
stops like a person, and much of DriveNow's saving disappears:

| Demo town, clear | Stops | Brakings | Energy in the brakes | Time |
|---|---|---|---|---|
| People, without DriveNow | 1.33 | 3.03 | 113.7 kJ | 108 s |
| Camera + radar, with the traffic light timings | 0.72 | 2.52 | 40.6 kJ | 118 s |
| Camera + radar, without timings | 1.34 | 3.54 | 80.5 kJ | 114 s |
| Camera alone, without timings | 1.36 | 6.01 | 83.0 kJ | 114 s |

In the 3×3 grid the energy in the brakes goes from 18 kJ with the timings to 96–98 kJ without,
against 115 for the people. Without the timings some saving remains because the car, seeing
the red from afar, lifts its foot earlier than a person. But the traffic light timings are
worth more than any sensor: it is the resource that DriveNow adds to what the car sees by
itself.

**Limits.** One lane: no steering, overtaking, lane changes or cyclists, and to have them a
simulator with more lanes is needed (for example SUMO with the sublane model), not an addition
to this one. The roundabouts still use the simulator's rule without sensor errors. The queues
and the distant cars, used by the advice, still come from connected cars and not from the
sensors. The cars turning into the same street are seen without errors. The parameters of the
sensors and of the pedestrians are estimates, not measurements; three seeds are enough for
brakings and times, not for counting rare events like accidents.

## From the simulator to the real road

The calculation engine does not know where the data comes from. The built-in simulation and
the SUMO bridge pass it the same thing: traffic light plans, positions and speeds of the
vehicles. To use it on real roads these two sources must be replaced:

- **Traffic light timings.** The standard is the SPaT/MAP message (ETSI SPATEM/MAPEM in
  Europe, SAE J2735 in the USA). It is transmitted by the roadside C-ITS units and by some
  city traffic control centres. Where it does not exist, the timings can be estimated from
  the observed passages, and the estimate must be shown with its uncertainty. With adaptive
  traffic lights (like the PPO agent of the base repository) the control centre's forecast or
  a predictive model is needed.
- **Position and traffic.** The smartphone's or the car's GPS for its own position, always
  filtered along the road (see "With a phone's GPS"); for the other cars the positions of the
  DriveNow phones and the aggregate traffic per stretch (TomTom, Waze for Cities, see "Where
  the other cars are"). A car with its own sensors sees by itself the vehicle ahead and the
  colour of the traffic light: in place of the `perception.py` model go the outputs of the
  car's image recogniser and radar.
- **Map.** The geometry must be taken from OpenStreetMap or from the MAPEMs, in place of the
  SUMO network.

## Structure

```
drivenow/
  glosa.py        calculation: arrival times, bands, advice (no dependencies)
  signals.py      fixed-time traffic light plans and green windows
  committed.py    certain and probable green windows of a traffic light controlled by an agent
  libsignal.py    bridge to LibSignal's SUMO world (LibSignalAdvisor), experimental only
  darts_benchmark.py  offline comparison of the forecasts with Darts (does not change the advice model)
  network.py      network: demo town and SUMO .net.xml loader
  advisor.py      joins network, traffic and calculation: advice per vehicle and field for the map
  simulation.py   built-in simulator (IDM, traffic lights, roundabout, priority junction)
  sumo_world.py   TraCI bridge with SUMO
  probe.py        timings of traffic lights without data, learned from the cars and rechecked
  probe_reports.py  what the DriveNow cars say about traffic lights without data (for probe.py)
  wzdx_world.py   SUMO world around a real US roadwork, with the roadworks of its WZDx feed
  display.py      what the driver sees: stable number, spaced-out announcements
  profile_learner.py  how much each car slows down with the foot off, learned from its driving
  positioning.py  a phone's GPS (noise, delay, gaps) and the Kalman filter along the road
  fleet.py        the database of moving cars: DriveNow cars one by one and traffic per stretch
  traffic_sources.py  aggregate traffic from TomTom Traffic Flow and from Waze for Cities queues
  road_events.py  obstructions common to all sources: roadworks, closures, queues, traffic lights out of service
  sources/        adapters per format: DATEX II (also the Mobilithek subscription), Autobahn, Hamburg
                  (police, city roadworks, Verkehrslage), Finland, Torino, WZDx, HERE, OSM
  estimator.py    queues at the traffic lights from loops and phones
  perception.py   the car's sensors (camera, radar, lidar, weather) and their fusion
  autopilot.py    self-driving on the pedals, from what the sensors see
  hamburg/        real Hamburg data: history and forecast of the traffic lights, SUMO world,
                  emulated loops (detectors.py), live MQTT stream (live.py)
  server.py       map server (HTTP + Server-Sent Events, standard library only)
web/              map: index.html, style.css, app.js
deploy/           Dockerfile and compose of the demo on the Oracle VM (and image of the Render fallback)
render.yaml       fallback of the demo on Render (Free plan)
data/sumo/        1×1–4×4 grid networks (from the old Traffc_light_control)
data/hamburg/     real Hamburg scenario (network, recorded traffic lights, traffic, lon/lat of the stretches)
data/wzdx/        three scenarios around real US roadworks (OSM network, assumed traffic, roadworks read from the feed)
data/traffic_sources.json  catalogue of the traffic data sources found (159 in 25 countries)
tools/            construction of the Hamburg scenarios and of the US roadworks (wzdx_build.py), experiments (also sensors and weather:
                  perception_experiment.py), accuracy of the forecasts learned from the
                  cars, page recording, PPO agent (ppo_train.py, ppo_bench.py),
                  fixed loads to measure times (sim_profile.py), app profiles
                  from the APK with REA (app_scan.py)
docs/app-analizzate/  profiles of the reference apps (sources of traffic light data, announcements, Android Auto)
tests/            pytest (the SUMO tests are skipped if SUMO is not installed)
```

Tests:

```bash
pip install pytest
python -m pytest
```

## Interface tests

The automatic browser checks verify the demo on desktop and phone, on top of the Python tests
of the engine. Commands and the optional procedure with
[vibetest-use](https://github.com/browser-use/vibetest-use) are in the
[browser testing guide](docs/browser-testing.md).

## Instructions for the development agents

The repo includes the development procedures of **agent-skills**, linked from
[`AGENTS.md`](AGENTS.md) and adapted to the DriveNow workflow through the project's rules. See
the [guide](docs/agent-skills.md).

## Experiments with LibSignal

The [SUMO bridge for LibSignal](docs/libsignal.md) reads the vehicles from its simulated
world and can apply the DriveNow advice while LibSignal controls the traffic lights. It
includes an executable check with the real upstream source; the green windows can be supplied
by the controller, estimated from the states already observed with `learn_signals=True` or,
for an agent that respects known rules (minimum and maximum green, decisions, yellow),
derived from those rules with `timing=AgentTiming(...)`: by default certain plus probable
windows, with the state read from the colours because LibSignal uses its own traffic light
programme; the yellow of the rules must be the true one, and a traffic light that contradicts
them no longer receives windows. The test with a rule-based agent
(`tools/libsignal_smoke.py --committed certain`) found no false certain greens (40 certain
windows in 600 steps); in «certain + probable» mode that run gave no certain windows to check.

## Forecast comparison with Darts

The [offline Darts experiment](docs/darts.md) compares NaiveSeasonal with the DriveNow
forecaster on the Hamburg data, using only the past to predict. It includes a reproducible
report and does not automatically change the model used for the advice to cars.

## Development in isolated containers

[Container-use](docs/container-use.md) has a Python configuration for DriveNow, a verified
installer, MCP startup and an automatic test that runs tests and the HTTP demo inside the
container. It requires an available Docker engine.

## Browser checks with Playwriter

The [Playwriter integration](docs/playwriter.md) runs desktop/mobile checks through the real
MCP server, saves screenshots and generates the configuration to connect your own client to
the browser.

## Installing and starting all the tools

```bash
python tools/devtools.py setup
python tools/devtools.py status
```

A single start command for each tool, for example `python tools/devtools.py run playwriter`.
The project's MCP configuration is in `.mcp.optional.json` (Playwriter, container-use and
Vibetest, to be loaded locally on request); [commands, activation and
prerequisites](docs/operational.md).
