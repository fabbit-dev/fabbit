"""Check the Kelvin two-level feedback candidate against DC and RC faults."""

import argparse
from itertools import product
import json
from math import ceil, floor
from pathlib import Path
import re
from shutil import which
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from netlist import Netlist
from spice import measure


LOW = (680, 1110)
HIGH = (1980, 2500)
VDD = (3.0, 3.6)
COUNT = 4096
ADC_ERROR = 16
LEAKAGE = 6e-6
R_TOLERANCE = (.98, 1.02)
OBSERVE_US = 1400


def check_native(analog, daughter):
    adc_net = analog.pins['U1019.4']
    for pin, net in {
        'R1030.2': adc_net, 'TP1001.1': adc_net, 'R1030.1': 'MEZZ_3V3',
        'U1019.5': 'MEZZ_3V3', 'U1019.8': 'ANA_I2C_SDA', 'U1019.1': 'ANA_I2C_SCL',
        'U1012.9': 'SCOPE_PD_RB',
    }.items():
        analog.require_pin(pin, net)
    for pin in ('U127.1', 'U128.1', 'U129.1', 'Q122.1'):
        daughter.require_pin(pin, '/Kelvin SPI AXC/KELVIN_RAILS_OK')
    for pin in ('Q122.3', 'R174.1'):
        daughter.require_pin(pin, '/Kelvin SPI AXC/KELVIN_HEALTH_DRAIN')
    daughter.require_pin('Q122.2', 'GND')
    daughter.require_pin('R174.2', daughter.pins['TP104.1'])
    ground_sink = daughter.pins['Q122.3']
    signal = daughter.pins['TP104.1']
    gate = daughter.pins['Q123.1']
    branch = '/Kelvin SPI AXC/'
    guarded = 'U133' in daughter.parts
    reset_net = branch + 'KELVIN_HEARTBEAT_RST' if guarded else 'GND'
    for pin, net in {
        'Q123.2': ground_sink, 'R175.1': signal, 'R175.2': daughter.pins['Q123.3'],
        'R176.2': gate, 'R177.1': gate, 'R177.2': ground_sink, 'R176.1': branch + 'KELVIN_HEARTBEAT_CLK',
        'U132.1': reset_net, 'U132.2': 'GND', 'U132.3': branch + 'KELVIN_HEARTBEAT_SET',
        'U132.4': 'GND', 'U132.5': branch + 'HOST_SPI_3V3', 'U132.6': branch + 'KELVIN_HEARTBEAT_CLK',
        'R178.1': branch + 'KELVIN_HEARTBEAT_SET', 'R178.2': 'GND',
        'C141.1': branch + 'HOST_SPI_3V3', 'C141.2': 'GND',
    }.items():
        daughter.require_pin(pin, net)
    for net, expected in {
        signal: {'R174.2', 'R175.1', 'TP104.1'},
        ground_sink: {'Q122.3', 'Q123.2', 'R174.1', 'R177.2'},
        gate: {'Q123.1', 'R176.2', 'R177.1'},
        daughter.pins['Q123.3']: {'Q123.3', 'R175.2'},
        branch + 'KELVIN_HEARTBEAT_CLK': {'U132.6', 'R176.1'},
        branch + 'KELVIN_HEARTBEAT_SET': {'U132.3', 'R178.1'},
    }.items():
        if set(daughter.nets[net]) != expected:
            raise ValueError(f'{net}: unexpected endpoints')
    for ref, expected in {'R174': 1200, 'R175': 330, 'R176': 1000, 'R177': 100000,
                          'R178': 51100}.items():
        if daughter.resistor(ref) != expected or daughter.parts[ref].dnp:
            raise ValueError(f'{ref}: expected {expected} ohms')
    for parts, ref, mpn in ((analog.parts, 'U1019', 'ADC121C021CIMM/NOPB'),
                            (daughter.parts, 'U132', 'LTC6991IS6#TRMPBF'),
                            (daughter.parts, 'Q122', 'AO3400A'),
                            (daughter.parts, 'Q123', 'AO3400A')):
        if parts[ref].mpn != mpn or parts[ref].dnp:
            raise ValueError(f'{ref}: expected fitted {mpn}')
    if not daughter.parts['R178'].value.endswith('0.1%') or daughter.parts['C141'].dnp:
        raise ValueError('Heartbeat requires 0.1% RSET and a fitted bypass capacitor')
    if guarded:
        for pin, net in {'U133.1': 'unconnected', 'U133.2': branch + 'KELVIN_RAILS_OK',
                         'U133.3': 'GND', 'U133.4': reset_net, 'U133.5': branch + 'HOST_SPI_3V3',
                         'C142.1': branch + 'HOST_SPI_3V3', 'C142.2': 'GND'}.items():
            if net == 'unconnected':
                if not daughter.pins.get(pin, '').startswith('unconnected-'):
                    raise ValueError(f'{pin}: must be NC')
            else:
                daughter.require_pin(pin, net)
        if daughter.parts['U133'].mpn != 'SN74LVC1G14DBVR' or daughter.parts['U133'].dnp:
            raise ValueError('Heartbeat reset requires a fitted SN74LVC1G14DBVR')
        if set(daughter.nets[reset_net]) != {'U132.1', 'U133.4'}:
            raise ValueError(f'{reset_net}: unexpected endpoints')
    return analog.resistor('R1030'), guarded


def dc(up_nominal):
    rows = []
    for supply, up, base, pulse, ground, wire, switch, leakage in product(
            VDD, R_TOLERANCE, R_TOLERANCE, R_TOLERANCE, (-.1, .1), (0., 10.),
            (.02, .12), (-LEAKAGE, LEAKAGE)):
        up *= up_nominal
        base *= 1200
        pulse = pulse * 330 + switch
        pair = 1 / (1 / base + 1 / pulse)
        for band, resistance in (('low', pair), ('high', base)):
            down = resistance + wire + switch
            voltage = (supply / up + ground / down + leakage) / (1 / up + 1 / down)
            rows.append((band, voltage / supply * COUNT, (supply - voltage) / up))

    bounds = {}
    for name, window in (('low', LOW), ('high', HIGH)):
        codes = [code for band, code, _ in rows if band == name]
        bounds[name] = [floor(min(codes) - ADC_ERROR), ceil(max(codes) + ADC_ERROR)]
        assert window[0] <= bounds[name][0] <= bounds[name][1] <= window[1]
    return {'corners': len(rows), 'code_bounds': bounds,
            'max_signal_current_ma': max(i for _, _, i in rows) * 1000}


def fixed_fault(up_nominal):
    # A fixed passive resistor network to fixed rails gives a ratiometric code
    # a + b/Vdd, with a >= 0. If Vdd moves, positive b can remove at most
    # 1 - Vdd_min/Vdd_max of a reading in the upper band. For negative b,
    # bound source offset to -100 mV and Q122's off-state current to 250 µA.
    # Extremes allow independent ADC and input leakage error at both samples.
    upset = ADC_ERROR + LEAKAGE * up_nominal * max(R_TOLERANCE) * COUNT / min(VDD)
    positive = (HIGH[1] + upset) * (1 - min(VDD) / max(VDD))
    negative = (.1 + 250e-6 * up_nominal * max(R_TOLERANCE)) * COUNT * (
        1 / min(VDD) - 1 / max(VDD))
    max_span = max(positive, negative) + 2 * upset
    assert max_span < HIGH[0] - LOW[1]
    old_nominal_code = COUNT * 470 / (470 + up_nominal)
    assert 1024 <= old_nominal_code <= 1792
    return {'max_possible_code_span': max_span, 'required_code_span': HIGH[0] - LOW[1],
            'nominal_470_ohm_fault_old_code': old_nominal_code,
            'model': 'fixed resistor network to static voltages or a fixed fraction of Vdd'}


def reset_dc(daughter):
    # TPS3808 x3 at 0.3 µA, G14 and U130 allowances of 5 µA each,
    # and two AO3400A gates at 0.1 µA. Conservative interpolation as in
    # TI G14 Fig. 7-2, not a separate published intermediate limit.
    leak = 3 * .3e-6 + 2 * 5e-6 + 2 * .1e-6
    up = daughter.resistor('R163') * max(R_TOLERANCE)
    down = daughter.resistor('R164') * min(R_TOLERANCE)
    rows = []
    for supply in VDD:
        high = (supply / up - leak) / (1 / up + 1 / down)
        input_trip = 1.87 + (2.74 - 1.87) * (supply - 3) / (4.5 - 3)
        assert high > input_trip
        rows.append({'local_supply_v': supply, 'pg_high_min_v': high,
                     'model_schmitt_rising_max_v': input_trip,
                     'release_margin_v': high - input_trip,
                     'ltc_reset_high_margin_v': supply - .1 - .7 * supply,
                     'ltc_reset_low_margin_v': .3 * supply - .1})
    return rows


def fixed_fault_spice(executable, out, rup, bound):
    # Include the 470Ω failure that previously qualified and faults which
    # individually match either new band. Step carrier power, hold the
    # erroneously conducting path to its static rail, and allow RC settling.
    rows = []
    for fault, source, phase in product((10, 270, 470, 1200, 1e6), (-.1, 0, 5.25), (0, 1)):
        idle, active = VDD if phase == 0 else VDD[::-1]
        deck = f"""Fixed Kelvin shunt of {fault} ohms to {source} V
VDD vdd 0 PWL(0 {idle} 10u {idle} 11u {active})
Vsrc source 0 {source}
Rup vdd health {rup}
Rshort health source {fault}
Cwire health 0 1n
Bcode rawcode 0 V=4096*V(health)/V(vdd)
.tran 10n 50u
.meas tran a FIND v(rawcode) AT=5u
.meas tran b FIND v(rawcode) AT=45u
.end
"""
        values = measure(executable, out, f'{fault:g}r-{source:+g}v-{phase}', deck, {'a', 'b'})
        low, high = sorted((values['a'], values['b']))
        low_could_match = low + ADC_ERROR >= LOW[0] and low - ADC_ERROR <= LOW[1]
        high_could_match = high + ADC_ERROR >= HIGH[0] and high - ADC_ERROR <= HIGH[1]
        assert not (low_could_match and high_could_match)
        if high <= HIGH[1] + ADC_ERROR:
            assert high - low <= bound['max_possible_code_span']
        rows.append({'fault_ohm': fault, 'fault_source_v': source,
                     'first_code': values['a'], 'second_code': values['b']})
    return rows


def output_stage(ground, supply, cap, lead, parasitic_scale=2, *, waveform=None):
    # Capacitances are typical at stated biases. Sweep deliberately larger
    # values as a design stress, not as a vendor guaranteed ceiling.
    return f"""VDD vdd 0 {supply}
Vref daughter 0 {ground}
Cwire health 0 {cap}p
Rwire health pin {lead}
Rbase pin common 1200
Rmod pin switched 330
Vosc driver daughter {waveform or 'PULSE(0 3 10u 100n 100n 500u 1m)'}
Rgate driver gate 1060
Rbias gate common 100k
Cgs gate common {580 * parasitic_scale}p
Cgd gate switched {50 * parasitic_scale}p
Cds common switched {25 * parasitic_scale}p
Smod switched common gate common modulator
Dmod common switched body
Dcut daughter common body
.model modulator sw(Ron=.12 Roff=1G Vt=1.4 Vh=.02)
.model body D(Is=1n)
"""


def transient(executable, out, rup):
    result = []
    for supply, ground, cap, lead in product(VDD, (-.1, .1), (50, 1000), (.02, 10)):
        low = supply * (LOW[1] - ADC_ERROR) / COUNT
        high = supply * (HIGH[0] + ADC_ERROR) / COUNT
        deck = f"""Kelvin heartbeat signal, {cap} pF cable
{output_stage(ground, supply, cap, lead)}
Rup vdd health {rup}
Rcut common daughter .12
.tran 10n 530u
.meas tran falling WHEN v(health)={low} FALL=1
.meas tran rising WHEN v(health)={high} RISE=1
.end
"""
        values = measure(executable, out, f'{supply}v-{ground:+}g-{cap}pf-{lead}r', deck,
                         {'falling', 'rising'})
        result.append({'supply_v': supply, 'ground_offset_v': ground, 'cable_pf': cap,
                       'lead_ohm': lead, 'falling_us': (values['falling'] - 10e-6) * 1e6,
                       'rising_us': (values['rising'] - 510.1e-6) * 1e6})
    return result


def disabled_feedthrough(executable, out, rup, guarded):
    rows = []
    waveform = ('PWL(0 3.6 10u 3.6 10.1u 0)' if guarded
                else 'PULSE(0 3.6 10u 100n 100n 500u 1m)')
    for supply, cap, shunt, scale in product(
            VDD, (50, 1000), (270, 470, 650, 800, 950, 1200, 1e6), (1, 3)):
        deck = f"""Kelvin gate feedthrough with Q122 off, {shunt} ohms fixed fault
{output_stage(.1, supply, cap, .02, scale, waveform=waveform)}
Rup vdd health {rup}
Rfault health daughter {shunt}
Icut common daughter 250u
Ccut common daughter {75 * scale}p
Bcode code 0 V=4096*V(health)/V(vdd)
.tran 20n 1.5m
.meas tran vmin MIN v(code) FROM=5u TO=1.5m
.meas tran vmax MAX v(code) FROM=5u TO=1.5m
.meas tran settled_min MIN v(code) FROM=30u TO=1.5m
.meas tran settled_max MAX v(code) FROM=30u TO=1.5m
.end
"""
        keys = {'vmin', 'vmax', 'settled_min', 'settled_max'}
        values = measure(executable, out, f'{supply}v-{cap}pf-{shunt:g}r-{scale}x', deck, keys)
        span = values['vmax'] - values['vmin'] + 2 * ADC_ERROR
        settled_span = values['settled_max'] - values['settled_min'] + 2 * ADC_ERROR
        if guarded:
            assert settled_span < HIGH[0] - LOW[1]
        overlaps_both = values['vmin'] - ADC_ERROR <= LOW[1] and values['vmax'] + ADC_ERROR >= HIGH[0]
        rows.append({'supply_v': supply, 'cable_pf': cap, 'fault_ohm': shunt,
                     'fet_capacitance_scale': scale, 'max_code_span': span, 'settled_span': settled_span,
                     'potentially_crosses_both_bands': overlaps_both})
    return {'cases': len(rows), 'max_code_span': max(r['max_code_span'] for r in rows),
            'cases_potentially_crossing_both_bands': sum(r['potentially_crosses_both_bands'] for r in rows),
            'max_settled_code_span': max(r['settled_span'] for r in rows), 'rows': rows}


def timing(rows):
    # RSET +/-0.1% and oscillator frequency accuracy +/-2.2% (LTC6991 Rev D
    # pp. 3, 9–10). Allocate 5 percentage points of additional duty-cycle error
    # as a screen; the published 50% waveform alone is not a corner bound.
    nominal = 1024 * 51.1 / 50
    period = (nominal * .999 / 1.022, nominal * 1.001 / .978)
    max_edge = max(max(row['falling_us'], row['rising_us']) for row in rows)
    # To see the second band from any phase, a window must last longer than
    # one slow period plus the conversion spacing, and each plateau must be
    # longer than the conversion spacing. ADC121C021's auto cadence is typical.
    spacing = min(.45 * period[0] - max_edge, OBSERVE_US - period[1])
    assert spacing > 1e6 / 27000
    phase_corners = 0
    for cycle, duty, sample_gap, phase_tick, first_tick in product(
            period, (.45, .55), (1e6 / 27000, spacing), range(64), range(16)):
        seen = observed_bands(cycle, duty, max_edge, sample_gap,
                              cycle * phase_tick / 64, sample_gap * first_tick / 16)
        assert seen == {'low', 'high'}
        phase_corners += 1
    # A conversion cadence locked to the clock period hits one band forever.
    assert observed_bands(period[1], .5, max_edge, period[1], period[1] / 4, 0) == {'low'}
    return {'period_us': period, 'max_rc_threshold_us': max_edge,
            'observation_window_us': OBSERVE_US, 'conditional_max_sample_spacing_us': spacing,
            'independent_phase_corners': phase_corners, 'aliased_adc_cadence_rejected': True,
            'i2c_and_two_observations_minimum_us_at_100k': (441 + 162) * 10 + 2 * OBSERVE_US}


def observed_bands(cycle, duty, settle, sample_gap, phase, first):
    band_edge = cycle * duty
    bands = set()
    for index in range(floor((OBSERVE_US - first) / sample_gap) + 1):
        elapsed = (first + index * sample_gap + phase) % cycle
        if settle <= elapsed < band_edge:
            bands.add('low')
        elif band_edge + settle <= elapsed:
            bands.add('high')
    return bands


def check_firmware(source):
    constants = {'HEARTBEAT_LOW': LOW[0], 'HEARTBEAT_LOW_MAX': LOW[1],
                 'HEARTBEAT_HIGH_MIN': HIGH[0], 'HEARTBEAT_HIGH': HIGH[1],
                 'HEARTBEAT_OBSERVE_US': OBSERVE_US}
    body = source.read_text()
    for name, value in constants.items():
        if not re.search(r'\b' + name + r'\s*=\s*' + str(value) + r'\s*,', body):
            raise ValueError(f'{name}: firmware/model mismatch')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('analog', type=Path)
    parser.add_argument('daughter', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    simulator = which('ngspice')
    if not simulator:
        parser.error('ngspice is required')
    check_firmware(Path(__file__).resolve().parents[3] / 'firmware/ports/ch32h417/kelvin_rail_feedback.c')
    daughter = Netlist(args.daughter)
    up, guarded = check_native(Netlist(args.analog), daughter)
    output = args.out.resolve()
    transitions = transient(simulator, output / 'signal', up)
    fault = fixed_fault(up)
    fault['spice_cases'] = fixed_fault_spice(simulator, output / 'fixed-fault', up, fault)
    feedthrough = disabled_feedthrough(simulator, output / 'disabled', up, guarded)
    status = 'CANDIDATE' if guarded else 'UNGUARDED_SCREEN'
    print(json.dumps({'status': status, 'dc': dc(up), 'fixed_fault': fault,
                      'transitions': transitions, 'disabled_feedthrough': feedthrough,
                      'reset_dc_screen': reset_dc(daughter) if guarded else None,
                      'timing': timing(transitions)}, indent=2))
