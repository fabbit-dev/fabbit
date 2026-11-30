"""SD_MODE voltage window from the native Rev. A mainboard resistor network.

MAX98357A Rev 16 pp. 7, 17–18; TCA9535 Rev F section 5.5.
Use a total external resistance allowance of 2.7% including tolerance, TCR and load-life drift.
Allow 1 uA of extra SD-node leakage as a design assumption. The MAX comparator specification is tabulated at its stated supply.
"""
from itertools import product


def evaluate(main):
    signal = main.pins['U1201.4']
    for pin, net in [('R1201.1', 'AUDIO_SD_MODE'), ('U901.9', 'AUDIO_SD_MODE'),
                     ('R1201.2', signal), ('U1201.16', 'I2S_BCLK'),
                     ('U1201.14', 'I2S_LRCLK'), ('U1201.1', 'I2S_DIN')]:
        main.require_pin(pin, net)
    if main.parts['R1201'].dnp:
        raise ValueError('R1201 must be fitted')
    pull = None
    for node in set(main.nets[signal]) - {'R1201.2', 'U1201.4'}:
        ref, pin = node.split('.')
        if not ref.startswith('R') or pin not in {'1', '2'} or pull is not None:
            raise ValueError(f'Unexpected audio SD_MODE topology at {node}')
        main.require_pin(f'{ref}.{3-int(pin)}', 'GND')
        if not main.parts[ref].dnp:
            pull = ref
    driven = []
    for ser_tol, pd_tol, internal in product((.973, 1.027), (.973, 1.027), (92000., 108000.)):
        rb = internal if pull is None else 1.0 / (1.0/internal + 1.0/(main.resistor(pull)*pd_tol))
        rs = main.resistor('R1201') * ser_tol
        ratio = rb / (rs + rb)
        leak_v = 1e-6 * rs * ratio
        driven.append((2.6*ratio - leak_v, 3.6*ratio + leak_v,
                       .5*ratio + leak_v, 2e-6*rb))
    on_min = min(x[0] for x in driven)
    on_max, off_max, hiz_max = (max(row[k] for row in driven) for k in (1, 2, 3))
    return {'series_ohm': main.resistor('R1201'), 'external_pull': pull,
            'external_pull_ohm': main.resistor(pull) if pull else None,
            'mono_min_v': on_min, 'mono_max_v': on_max, 'shutdown_max_v': off_max,
            'hiz_max_v_at_2uA': hiz_max, 'corner_count': len(driven), 'external_resistance_allowance_percent': 2.7,
            'within_datasheet_test_windows':
                on_min > .355 and on_max < .650 and max(off_max, hiz_max) < .080,
            'scope': 'DC corners at specified comparator test conditions; actual VSYS range and acoustic path unverified'}
