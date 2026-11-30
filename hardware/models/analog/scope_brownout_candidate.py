"""Evaluate the timing budget of a fast Scope undervoltage interlock candidate."""

import argparse
from itertools import product
import json
from pathlib import Path
from shutil import which
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from netlist import Netlist
from spice import measure


ADC_FLOOR = 1.700
OVERDRIVE = .050
LOGIC_BUDGET = 100e-9  # Includes a 20 ns high pulse at the ADC PD pin.


def thresholds():
    # REF3425 initial, full-temperature drift, line/load and aging screen.
    # TLV3602 uses a shared reference; count both ±5 µA input bias terms.
    # ±6 mV additional input bound is a board/noise/common-mode allocation.
    tolerances = (.9965, 1.0035)
    trips = []
    for ref, top, bottom, bias, offset, hysteresis, extra in product(
            (2.495, 2.505), tolerances, tolerances, (-10e-6, 10e-6),
            (-.005, .005), (.00075, .0025), (-.006, .006)):
        rt, rb = 392 * top, 1000 * bottom
        center = (ref / rt - bias) / (1 / rt + 1 / rb) + offset + extra
        trips.append((center - hysteresis, center + hysteresis))
    return min(fall for fall, _ in trips), max(rise for _, rise in trips), len(trips)


def check_present_path(analog):
    for ref, pin, net in (
            ('U505', '9', '1V8_AVDD'), ('U506', '5', '1V8_DVDD'),
            ('U1501', '1', 'MEZZ_ADC_BOOT_OK'), ('U1503', '6', 'MEZZ_ADC_BOOT_OK'),
            ('U1504', '6', 'MEZZ_ADC_BOOT_OK'), ('U1505', '6', 'MEZZ_ADC_BOOT_OK'),
            ('U1502', '4', 'SCOPE_ADC_PD'), ('U701', '6', 'SCOPE_ADC_PD'),
            ('U1506', '4', 'ADC_RESET_N'), ('U701', '5', 'ADC_RESET_N')):
        analog.require_pin(f'{ref}.{pin}', net)


def sweep(analog, executable, out):
    check_present_path(analog)
    fall, rise, corners = thresholds()
    # Two TPS7A94 rails at 12.7 kΩ. Include a resistor allowance greater than
    # initial tolerance and a separate ±2 mV output offset.
    steady_min = 12_700 * .9965 * 148.5e-6 - .002
    steady_max = 12_700 * 1.0035 * 151.5e-6 + .002
    driven_trip = fall - OVERDRIVE
    assert 1.7 < driven_trip < rise + OVERDRIVE < steady_min < steady_max < 2.0
    rows = []
    for rail, cap_uf, esr, added_a in product(
            ('AVDD', 'DVDD'), (3.3, 4.7, 6.8), (.010, .030), (0, .25, 1, 3)):
        # Load budget is a design input, 1.5×-rounded-up from typical ADC
        # currents. Upstream reverse discharge is an independent sweep.
        load = {'AVDD': .405, 'DVDD': .190}[rail] + added_a
        hold = cap_uf * 1e-6 * (driven_trip - ADC_FLOOR) / load
        # A step can consume part of the threshold window through ESR before
        # the capacitor starts its linear decline. Allow only post-step time.
        after_esr = steady_min - esr * load
        conservative = max(0., min(hold, cap_uf * 1e-6 * (after_esr - ADC_FLOOR) / load))
        deck = f"""Scope {rail} open-feed / reverse-current stress
Cout stored 0 {cap_uf}u IC={steady_min}
Resr stored rail {esr}
Iload rail 0 PWL(0 0 1n 0 2n {load} 10u {load})
.tran 0.5n 8u uic
.meas tran tdrive WHEN v(rail)={driven_trip} FALL=1
.meas tran tfloor WHEN v(rail)={ADC_FLOOR} FALL=1
.end
"""
        name = f'{rail.lower()}-{cap_uf:g}u-{esr:g}r-{added_a:g}a'
        values = measure(executable, out, name, deck, {'tdrive', 'tfloor'})
        elapsed = values['tfloor'] - values['tdrive']
        if abs(elapsed - conservative) > 2e-9:
            raise ArithmeticError(f'{name}: ngspice differs from hold-up equation by >2 ns')
        rows.append({'rail': rail, 'cap_uf': cap_uf, 'esr_ohm': esr, 'extra_discharge_a': added_a,
                     'available_ns': elapsed * 1e9, 'inside_budget': elapsed >= LOGIC_BUDGET})
    proposed = [r for r in rows if r['cap_uf'] >= 4.7 and r['extra_discharge_a'] <= .25]
    assert all(r['inside_budget'] for r in proposed)
    assert any(not r['inside_budget'] for r in rows if r['extra_discharge_a'] >= 1)
    return {'status': 'CANDIDATE', 'threshold_corners': corners,
            'minimum_falling_trip_v': fall, 'maximum_rising_trip_v': rise,
            'full_overdrive_reached_by_v': driven_trip,
            'proposed_steady_rail_v': [steady_min, steady_max],
            'timing_budget_ns': LOGIC_BUDGET * 1e9,
            'conditional_min_available_ns': min(r['available_ns'] for r in proposed),
            'scope': ['4.7 µF effective per rail, at most 30 mΩ ESR and 250 mA additional discharge',
                      'Comparator maximum applies to datasheet 50 mV overdrive/underdrive, common mode and load conditions',
                      'Input reverse block, monitor supply hold-up, FDA isolation and pad/PCB envelope remain design dependencies'],
            'rows': rows}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('analog', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    executable = which('ngspice')
    if not executable:
        parser.error('ngspice is required')
    print(json.dumps(sweep(Netlist(args.analog), executable, args.out.resolve()), indent=2, ensure_ascii=False))
