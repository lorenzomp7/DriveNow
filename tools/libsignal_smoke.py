"""Exercise the bridge against the real pinned LibSignal SUMO World, without RL.

    --learn-signals          the experimental forecast learnt from the observed colours
    --committed MODE         a rule-keeping agent (RuleAgent: green between --min-green and
                             --max-green, switching when the red approaches queue more) and
                             LibSignalAdvisor(timing=...): windows the rules commit it to,
                             read from the colours; every second of a certain window that is
                             not green is counted as a false promise (must stay 0)

A compatibility check, not a traffic benchmark.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from drivenow.committed import AgentTiming
from drivenow.libsignal import LibSignalAdvisor
from drivenow.network import load_sumo_net

REVISION = '127af9f93902778e556de2eedb2b606c4c9447e6'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--libsignal-root', type=Path, required=True)
    parser.add_argument('--steps', type=int, default=90)
    parser.add_argument('--learn-signals', action='store_true')
    parser.add_argument('--committed', choices=['certain', 'committed'],
                        help='rule-keeping agent and committed windows read from the colours')
    parser.add_argument('--min-green', type=float, default=5.0)
    parser.add_argument('--max-green', type=float, default=30.0)
    parser.add_argument('--yellow', type=float, default=0.0,
                        help='s of yellow the windows assume; LibSignal 127af9f switches without one')
    args = parser.parse_args()
    if not 1 <= args.steps <= 3600:
        parser.error('steps must be between 1 and 3600')
    if args.committed and args.learn_signals:
        parser.error('--committed and --learn-signals are alternatives')
    source = args.libsignal_root.resolve()
    revision = subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip()
    if revision != REVISION:
        parser.error(f'Use the verified LibSignal revision {REVISION}')
    import sumo
    os.environ.setdefault('SUMO_HOME', sumo.SUMO_HOME)
    sys.path.insert(0, str(source))
    # Load only the actual SUMO module: upstream world/__init__.py also imports
    # CityFlow, which is unnecessary for this SUMO-only compatibility check.
    spec = importlib.util.spec_from_file_location('libsignal_sumo', source / 'world/world_sumo.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from common.registry import Registry

    net_file = ROOT / 'data/sumo/1_1_intersections.net.xml'
    net = load_sumo_net(str(net_file))
    route = [net.entry_edges()[0]]
    straight = next((edge for edge in net.edges[route[0]].next_edges if net.turn(route[0], edge) == 's'), None)
    if straight:
        route.append(straight)
        route += net.path_to_border(straight)
    else:
        route += net.path_to_border(route[0])
    with tempfile.TemporaryDirectory(prefix='drivenow_libsignal_') as directory:
        temp = Path(directory)
        # The source grid uses 100000s phases for externally controlled lights.
        # Let LibSignal discover both green phases during its 500-step startup,
        # using a temporary fixture only; never change the repository network.
        tree = ET.parse(net_file)
        for phase in tree.getroot().iter('phase'):
            phase.set('duration', '3' if 'y' in phase.get('state','') else '20')
        net_file = temp / 'fixture.net.xml'
        tree.write(net_file)
        routes = temp / 'routes.rou.xml'
        routes.write_text('<routes><vType id="car" speedFactor="1"/>' + ''.join(
            f'<vehicle id="car{i}" type="car" depart="{2*i}"><route edges="{" ".join(route)}"/></vehicle>'
            for i in range(max(40, args.steps // 4))) + '</routes>')
        config = temp / 'sumo.json'
        config.write_text(json.dumps({'dir': str(temp), 'roadnetFile': str(net_file),
                                     'flowFile': str(routes), 'no_warning': True,
                                     'name': 'drivenow_libsignal', 'interval': 1, 'gui': False}))
        Registry.mapping['logger_mapping']['path'] = SimpleNamespace(path=str(temp))
        world = module.World(str(config), interface='traci')
        world.reset()
        interval = float(getattr(world, 'interval', 1))
        agent = None
        if args.committed:
            timing = AgentTiming(min_green=args.min_green, max_green=args.max_green, yellow=args.yellow,
                                 decision_interval=interval)
            bridge = LibSignalAdvisor(world, penetration=1, seed=1, timing=timing, mode=args.committed,
                                      net_path=str(net_file), record=True)
            agent = RuleAgent(world, args.min_green, args.max_green, interval)
        else:
            bridge = LibSignalAdvisor(world, penetration=1, seed=1, learn_signals=args.learn_signals)
        observed = 0
        false_green = 0.0
        light_advice = 0
        colours = {tls: [] for tls in world.intersection_ids}   # each change of colours: (t, state)
        try:
            for tick in range(args.steps):
                if agent is not None:
                    actions = agent.actions()
                else:
                    actions = [(tick // 20) % len(inter.phases) for inter in world.intersections]
                world.step(actions)
                before = {tls: world.eng.trafficlight.getRedYellowGreenState(tls)
                          for tls in world.intersection_ids}
                report = bridge.step(apply=True)
                observed += len(report)
                light_advice += sum(1 for a in report.values()
                                    if a.kind in ('go', 'slow', 'stop') and a.controls_used >= 1)
                after = {tls: world.eng.trafficlight.getRedYellowGreenState(tls)
                         for tls in world.intersection_ids}
                assert before == after, 'The adapter changed signal states'
                now = world.eng.simulation.getTime()
                for tls, st in after.items():
                    if not colours[tls] or colours[tls][-1][1] != st:
                        colours[tls].append((now, st))
                if agent is not None and bridge.signal_source.check(now, tolerance=interval / 2):
                    false_green += interval
            assert observed > 0, 'No live vehicles were observed'
            source = bridge.signal_source
            if args.learn_signals and args.steps >= 900:
                assert source.nonempty_forecasts > 0, 'The live predictor did not produce green windows'
            out = {'status': 'passed', 'libsignal_revision': revision, 'ticks': args.steps,
                   'vehicle_advice_samples': observed, 'benchmark': False}
            if agent is not None:
                # LibSignal's «yellows» show 'r' on the links that lose their green: count every
                # colour state that is not one of the greens of its own program
                greens = {inter.id: {p.state for p in inter.green_phases} for inter in world.intersections}
                between = sum(1 for tls, rows in colours.items() for t, st in rows if st not in greens[tls])
                out.update({'signal_forecast': f'committed windows of a rule-keeping agent ({args.committed}), '
                                               'read from the colours',
                            'min_green': args.min_green, 'max_green': args.max_green, 'yellow_assumed': args.yellow,
                            'switches': agent.switches, 'states_between_greens_seen': between,
                            'lights_breaking_the_rules': sorted(source.inconsistent),
                            'lights_verified': sorted(source.verified),
                            'certain_given': source.certain_given, 'likely_given': source.likely_given,
                            'advice_with_a_light': light_advice,
                            # only certain windows are recorded and checked: with none given
                            # there is nothing to verify
                            'false_green_s': false_green if source.certain_given else None})
                assert false_green == 0, f'{false_green} s of promised green were not green'
                if not source.inconsistent:
                    assert source.certain_given + source.likely_given > 0, 'No green windows were given'
            else:
                out.update({'learned_forecasts': source.forecasts if source else 0,
                            'nonempty_green_forecasts': source.nonempty_forecasts if source else 0,
                            'signal_forecast': 'learned from past observations' if source
                            else 'unknown; no fabricated green windows'})
            print(json.dumps(out, indent=2))
        finally:
            bridge.release()
            world.eng.close()


class RuleAgent:
    """A controller that keeps its rules: each green lasts between min_green and max_green;
    once the minimum is over it switches when the approaches waiting at red hold more
    stopped cars than those at green. Actions are LibSignal's green phase indices."""

    def __init__(self, world, min_green, max_green, interval):
        self.world, self.min_green, self.max_green, self.interval = world, min_green, max_green, interval
        self.phase = {inter.id: 0 for inter in world.intersections}
        self.held = {inter.id: 0.0 for inter in world.intersections}
        self.switches = 0
        self.lanes = {}
        for inter in world.intersections:
            links = world.eng.trafficlight.getControlledLinks(inter.id)
            per_phase = []
            for p in inter.green_phases:
                lanes = {links[i][0][0] for i, c in enumerate(p.state) if c in 'Gg' and i < len(links) and links[i]}
                per_phase.append(lanes)
            self.lanes[inter.id] = per_phase

    def _halting(self, lanes):
        lane = self.world.eng.lane
        return sum(lane.getLastStepHaltingNumber(x) for x in lanes)

    def actions(self):
        out = []
        for inter in self.world.intersections:
            i = inter.id
            n = len(inter.phases)
            cur = self.phase[i]
            held = self.held[i]
            switch = False
            if held >= self.max_green:
                switch = True
            elif held >= self.min_green:
                green = self._halting(self.lanes[i][cur])
                red = max(self._halting(self.lanes[i][k]) for k in range(n) if k != cur) if n > 1 else 0
                switch = red > green
            if switch and n > 1:
                self.phase[i] = (cur + 1) % n
                self.held[i] = 0.0
                self.switches += 1
            out.append(self.phase[i])
            self.held[i] += self.interval
        return out


if __name__ == '__main__':
    main()
