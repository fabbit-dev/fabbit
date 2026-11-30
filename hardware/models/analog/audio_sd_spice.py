"""Cross-check the Rev. A SD_MODE corner model with an independent ngspice circuit."""

import argparse
from itertools import product
import json
from pathlib import Path
from shutil import which
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from analog.audio_sd import evaluate
from netlist import Netlist
from spice import measure


def screen(main, executable, out):
    analytical = evaluate(main)
    if analytical['external_pull'] is None:
        raise ValueError('This circuit requires the fitted Rev. A SD_MODE pull-down')
    allowance = analytical['external_resistance_allowance_percent'] / 100
    scales = (1 - allowance, 1 + allowance)
    limits = {'mono_low': .355, 'mono_high': .650, 'shutdown': .080, 'high_z': .080}
    scenarios = {'mono_low': (2.6, -1e-6), 'mono_high': (3.6, 1e-6),
                 'shutdown': (.5, 1e-6), 'high_z': (None, 2e-6)}
    rows = []
    for index, (series_scale, pull_scale, internal) in enumerate(product(scales, scales, (92e3, 108e3))):
        series = analytical['series_ohm'] * series_scale
        pull = analytical['external_pull_ohm'] * pull_scale
        # Separate linear networks run at once, including an open GPIO in high-Z.
        deck = ['Rev. A MAX98357A SD_MODE DC corner']
        for name, (drive, leakage) in scenarios.items():
            deck += [f'Rext_{name} {name} 0 {pull:.12g}', f'Rint_{name} {name} 0 {internal:.12g}',
                     f'Ileak_{name} 0 {name} {leakage:.12g}']
            if drive is not None:
                deck += [f'V_{name} src_{name} 0 {drive}', f'Rs_{name} src_{name} {name} {series:.12g}']
        # Sweep an independent dummy source so .measure can sample the DC solution.
        deck += ['Vprobe probe 0 0', '.dc Vprobe 0 1 1']
        deck += [f'.measure dc {name} find v({name}) at=0' for name in scenarios]
        deck += ['.end']
        values = measure(executable, out, f'audio-sd-{index:02}', '\n'.join(deck) + '\n', set(scenarios))
        rb = 1 / (1 / pull + 1 / internal)
        # Additional positive injection required to enter the lowest unsafe state.
        shutdown_headroom_a = (.080 - .5 * rb / (series + rb)) / (1 / (1 / series + 1 / rb))
        rows.append({'series_ohm': series, 'pull_ohm': pull, 'internal_ohm': internal,
                     'voltage_v': values, 'shutdown_positive_leakage_limit_a': shutdown_headroom_a})
    extremes = {name: (min if name == 'mono_low' else max)(r['voltage_v'][name] for r in rows)
                for name in scenarios}
    expected = dict(zip(scenarios, (analytical['mono_min_v'], analytical['mono_max_v'],
                                    analytical['shutdown_max_v'], analytical['hiz_max_v_at_2uA'])))
    residual = max(abs(extremes[name] - expected[name]) for name in scenarios)
    margins = {name: (extremes[name] - limit if name == 'mono_low' else limit - extremes[name])
               for name, limit in limits.items()}
    return {'analytical': analytical, 'spice_extremes_v': extremes, 'margins_v': margins,
            'maximum_solver_disagreement_v': residual,
            'minimum_shutdown_positive_leakage_limit_a': min(r['shutdown_positive_leakage_limit_a'] for r in rows),
            'passed': residual < 1e-6 and min(margins.values()) > 0, 'corners': rows,
            'scope': 'Static linear model at datasheet test windows with bounded GPIO drive and leakage'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('native', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    ngspice = which('ngspice')
    if not ngspice:
        parser.error('ngspice is required')
    result = screen(Netlist(args.native), ngspice, args.out.resolve())
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result['passed'] else 1)
