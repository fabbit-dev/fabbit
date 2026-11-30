"""Estimate the fitted CH1/CH2 x1 lower capacitor from two measured gain sweeps.

CSV columns: channel,cap_pf,hz,gain. Use DC coupling, a fixed low-impedance
source, the same scope gain and a linear input level for both sweeps.
gain is ADC amplitude / monitored source amplitude (linear, positive).
The two passes use independently known total installed capacitances at C1117
or C1127. A final sweep with the chosen part must verify the assembled input.
"""
import argparse
import csv
from itertools import product
import json
from math import hypot, isfinite, pi
from pathlib import Path
from statistics import median

if __package__:
    from .scope_divider_candidate import SMALL_PF
else:
    from scope_divider_candidate import SMALL_PF


def calculate(rows):
    channels = {}
    for row in rows:
        channel = row['channel']
        if channel not in ('CH1', 'CH2'):
            raise ValueError(f'Unexpected channel {channel}')
        cap, hz, gain = (float(row[key]) for key in ('cap_pf', 'hz', 'gain'))
        if not all(map(isfinite, (cap, hz, gain))) or min(cap, hz, gain) <= 0:
            raise ValueError('Capacitance, frequency and measured gain must be finite and positive')
        channels.setdefault(channel, {}).setdefault(cap, {}).setdefault(hz, []).append(gain)
    if not channels:
        raise ValueError('Two measured sweeps are required')
    result = {}
    for channel, caps in channels.items():
        if len(caps) != 2:
            raise ValueError(f'{channel} requires two known capacitors')
        a, b = sorted(caps)
        if b - a < 4:
            raise ValueError('Probe capacitors must be separated by at least 4 pF')
        af, bf = caps[a], caps[b]
        if af.keys() != bf.keys():
            raise ValueError('Both sweeps must use the same frequencies')
        low = [f for f in af if f <= 500]
        high = [f for f in af if 3e5 <= f <= 2e6]
        if not low or len(high) < 3 or max(high) / min(high) < 2:
            raise ValueError('Need a DC plateau at <=500 Hz and 3 matched HF points spanning an octave')
        dc = [median(median(sweep[f]) for f in low) for sweep in (af, bf)]
        if abs(dc[0] / dc[1] - 1) > .005:
            raise ValueError('DC gain changed by more than 0.5% between sweeps')
        estimates = []
        for f in high:
            inv_a, inv_b = dc[0] / median(af[f]), dc[1] / median(bf[f])
            slope = (inv_b - inv_a) / (b - a)
            if slope <= 0 or inv_b - inv_a < .05:
                raise ValueError('Measured change in compensation is unresolved or reversed')
            # On the HF plateau the inverse normalized gain is linear in Cbottom.
            # The verified 70 MHz simulation selects 1 pF below the flat divider.
            estimates.append(a + (1 - inv_a) / slope - 1)
        if max(estimates) - min(estimates) > .5:
            raise ValueError('Plateau frequencies disagree by more than 0.5 pF')
        target = median(estimates)
        if target < -1.0 or target > max(SMALL_PF) + .5:
            raise ValueError('Required capacitor is outside the characterized selection range')
        result[channel] = {'position': 'C1117' if channel == 'CH1' else 'C1127',
                           'target_pf': target, 'selected_pf': min(SMALL_PF, key=lambda x: abs(x-target)),
                           'plateau_spread_pf': max(estimates) - min(estimates)}
    return result


def self_test():
    maximum = 0.
    for top, stray in product((13.3, 14., 14.7), (12.4, 20., 26.4)):
        rows = []
        for cap, f in product((4.7, 15.), (200, 300e3, 700e3, 1.2e6)):
            rt, rb = 665e3, 332e3
            w = 2*pi*f*1e-12
            gain = rb/(rt+rb)*hypot(1,w*rt*top)/hypot(1,w*(rt*rb/(rt+rb))*(top+stray+cap))
            rows.append(dict(channel='CH1', cap_pf=cap, hz=f, gain=gain))
        truth = top*rt/rb - stray - 1
        error = abs(calculate(rows)['CH1']['target_pf']-truth)
        maximum = max(error, maximum)
        assert error < .1
    print(json.dumps({'ideal_RC_sweeps': 9, 'maximum_estimation_error_pf': maximum}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--csv', type=Path)
    source.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    if args.self_test:
        self_test()
    else:
        with args.csv.open(newline='') as f:
            print(json.dumps(calculate(csv.DictReader(f)), indent=2))
