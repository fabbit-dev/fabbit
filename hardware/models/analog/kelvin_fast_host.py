"""Electrical and timing screens for the provisional Kelvin PE10 path."""

import argparse
from itertools import product
import json
from math import exp, log
from pathlib import Path
from shutil import which
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backplane import power_contacts
from netlist import Netlist, connector
from spice import measure


def check_receiver(analog):
    sheet = '/Multimeter voltage and high R/'
    power = 'MEZZ_3V3'
    raw = sheet + 'KELVIN_FAST_RAW_N'
    graph = {
        'J1001.9': raw, 'J101.77': 'DMM_FAST_CONT_N',
        'R1031.1': sheet + 'KELVIN_HEALTH_OD', 'R1031.2': sheet + 'KELVIN_FAST_CMP_P',
        'R1032.1': sheet + 'KELVIN_FAST_CMP_P', 'R1032.2': sheet + 'KELVIN_FAST_EDGE',
        'R1033.1': power, 'R1033.2': sheet + 'KELVIN_FAST_CMP_N',
        'R1034.1': sheet + 'KELVIN_FAST_CMP_N', 'R1034.2': 'GND',
        'U1020.1': sheet + 'KELVIN_FAST_EDGE', 'U1020.2': 'GND',
        'U1020.3': sheet + 'KELVIN_FAST_CMP_P', 'U1020.4': sheet + 'KELVIN_FAST_CMP_N', 'U1020.5': power,
        'U1021.1': sheet + 'KELVIN_FAST_EDGE', 'U1021.2': 'GND', 'U1021.5': power,
        'U1021.6': sheet + 'KELVIN_FAST_HOLD',
        'U1023.2': raw, 'U1023.3': 'GND', 'U1023.4': sheet + 'KELVIN_FAST_RAW',
        'U1023.5': power, 'Q1001.1': sheet + 'KELVIN_FAST_RAW', 'Q1001.3': 'DMM_FAST_CONT_N',
        'Q1001.2': sheet + 'KELVIN_FAST_STACK_12', 'Q1002.3': sheet + 'KELVIN_FAST_STACK_12',
        'Q1002.1': sheet + 'KELVIN_FAST_QUAL', 'Q1002.2': sheet + 'KELVIN_FAST_STACK_23',
        'Q1003.3': sheet + 'KELVIN_FAST_STACK_23', 'Q1003.1': sheet + 'DMM_PGOOD', 'Q1003.2': 'GND',
        'R1041.1': power, 'R1042.1': sheet + 'KELVIN_FAST_RAW',
        'R1043.1': sheet + 'KELVIN_FAST_QUAL', 'R1044.1': sheet + 'DMM_PGOOD',
        'R1042.2': 'GND', 'R1043.2': 'GND', 'R1044.2': 'GND',
    }
    if analog.parts['U1022'].mpn == 'LTC6994IS6-1#TRMPBF':
        graph.update({'U1022.1': sheet + 'KELVIN_FAST_HOLD', 'U1022.2': 'GND',
                      'U1022.5': power, 'U1022.6': sheet + 'KELVIN_FAST_QUAL'})
        for ref, setr, high, low, stem in (('U1021', 'R1035', 'R1036', 'R1037', 'HOLD'),
                                          ('U1022', 'R1038', 'R1039', 'R1040', 'DELAY')):
            setting = sheet + f'KELVIN_FAST_{stem}_SET'
            divider = sheet + f'KELVIN_FAST_{stem}_DIV'
            graph.update({f'{ref}.3': setting, f'{ref}.4': divider, f'{setr}.1': setting,
                          f'{setr}.2': 'GND', f'{high}.1': power, f'{high}.2': divider,
                          f'{low}.1': divider, f'{low}.2': 'GND'})
        values = {'R1035': 158000, 'R1036': 365000, 'R1037': 102000, 'R1038': 226000,
                  'R1039': 365000, 'R1040': 102000}
    elif analog.parts['U1022'].mpn == 'SN74LVC74APWR':
        groups = {
            power: 'U1022.2 U1022.4 U1022.10 U1022.14 U1024.5 U1025.5 R1036.1',
            'GND': 'U1022.7 U1024.3 U1025.3 R1037.2 R1045.2 R1047.2 R1049.2 C1034.2 C1035.2',
            sheet + 'KELVIN_FAST_HOLD': 'U1022.1 U1022.13',
            sheet + 'KELVIN_FAST_CLK': 'U1022.3 U1022.11 U1024.4',
            sheet + 'KELVIN_FAST_QUAL': 'U1022.9',
            sheet + 'KELVIN_FAST_EDGE': 'R1038.1',
            sheet + 'KELVIN_FAST_CLK_RC': 'R1038.2 C1034.1 U1024.2',
            sheet + 'KELVIN_FAST_Q1': 'U1022.5 R1039.1',
            sheet + 'KELVIN_FAST_D2_RC': 'R1039.2 C1035.1 U1025.2',
            sheet + 'KELVIN_FAST_D2': 'U1025.4 U1022.12',
            sheet + 'KELVIN_FAST_HOLD_SET': 'U1021.3 R1035.1 R1046.1',
            sheet + 'KELVIN_FAST_SET_A': 'R1035.2 R1045.1',
            sheet + 'KELVIN_FAST_SET_B': 'R1046.2 R1047.1',
            sheet + 'KELVIN_FAST_DIV_TOP_MID': 'R1036.2 R1048.1',
            sheet + 'KELVIN_FAST_HOLD_DIV': 'U1021.4 R1048.2 R1037.1 R1049.1',
        }
        for net, pins in groups.items():
            graph.update({pin: net for pin in pins.split()})
        values = {'R1035': 158000, 'R1036': 182000, 'R1037': 200000, 'R1038': 10000,
                  'R1039': 1000, 'R1045': 158000, 'R1046': 158000, 'R1047': 158000,
                  'R1048': 182000, 'R1049': 200000}
        for ref, mpn in {'U1024': 'SN74LVC1G14DBVR', 'U1025': 'SN74LVC1G17DBVR'}.items():
            if analog.parts[ref].mpn != mpn or analog.parts[ref].dnp:
                raise ValueError(f'{ref}: expected fitted {mpn}')
        for ref, nominal in {'C1034': '10nF', 'C1035': '100pF'}.items():
            part = analog.parts[ref]
            if part.dnp or not part.value.startswith(nominal + ' ') or 'C0G' not in part.value:
                raise ValueError(f'{ref}: expected fitted {nominal} C0G')
        for pin in ('U1022.6', 'U1022.8', 'U1024.1', 'U1025.1'):
            if not analog.pins.get(pin, '').startswith('unconnected-'):
                raise ValueError(f'{pin}: expected no connect')
    else:
        raise ValueError('Unrecognized fast timing circuit')
    values.update(R1031=31600, R1032=150000, R1033=15000, R1034=10000, R1041=10000)
    for ref, value in values.items():
        if analog.resistor(ref) != value or analog.parts[ref].dnp:
            raise ValueError(f'{ref}: unexpected receiver resistor')
    for pin, net in graph.items():
        analog.require_pin(pin, net)
    for net, pins in (('DMM_FAST_CONT_N', {'J101.77', 'Q1001.3'}),
                      (raw, {'J1001.9', 'R1041.2', 'U1023.2'})):
        if set(analog.nets[net]) != pins:
            raise ValueError(f'{net}: fast output gate bypass or extra driver')
    for ref, mpn in {'U1020': 'TLV3201AIDBVR', 'U1021': 'LTC6993IS6-2#TRMPBF',
                     'U1023': 'SN74LVC1G14DBVR', 'Q1001': 'AO3400A',
                     'Q1002': 'AO3400A', 'Q1003': 'AO3400A'}.items():
        if analog.parts[ref].mpn != mpn or analog.parts[ref].dnp:
            raise ValueError(f'{ref}: expected fitted {mpn}')


def check_anchors(main, analog):
    for pin in ('J1801.77', 'R2906.2', 'R2913.1'):
        main.require_pin(pin, 'DMM_FAST_CONT_N')
    for pin in ('R2913.2', 'U2906.3'):
        main.require_pin(pin, '/Power supervision/DMM_FAST_CONT_RD')
    main.require_pin('R2906.1', '3V3_AON')
    main.require_pin('U2906.8', '3V3_AON')
    assert main.parts['U2906'].mpn == 'TCA9536DGKR'
    tap = 1000
    if 'R2915' in main.parts:
        main.require_pin('R2915.1', '/Power supervision/DMM_FAST_CONT_RD')
        main.require_pin('R2915.2', 'KELVIN_FAST_PE10_N')
        main.require_pin('U1.55', 'KELVIN_FAST_PE10_N')
        assert set(main.nets['KELVIN_FAST_PE10_N']) == {'R2915.2', 'U1.55'}
        assert all(main.pins[f'U1.{pin}'] == '3V3_AON' for pin in (63, 81, 105))
        tap = main.resistor('R2915')
        assert tap == 1000 and not main.parts['R2915'].dnp
    else:
        assert main.pins['U1.55'].startswith('unconnected-')
    analog.require_pin('J101.77', 'DMM_FAST_CONT_N')
    analog.require_pin('R1030.1', 'MEZZ_3V3')
    raw = analog.pins['J1001.9']
    if 'U1023' in analog.parts:
        check_receiver(analog)
    else:
        assert raw == 'DMM_FAST_CONT_N'
    return main.resistor('R2906'), main.resistor('R2913'), tap


def comparator(analog):
    rows = []
    for supply, top, bottom, signal, feedback, error in product(
            (3., 3.6), *[(.998, 1.002)] * 4, (-.010, .010)):
        reference = supply * (10000 * bottom) / (15000 * top + 10000 * bottom) + error
        ratio = 31600 * signal / (150000 * feedback)
        # TLV3201: account conservatively for up to 350 mV output error
        # at either rail. Ref/offset/board noise allowance totals ±10mV.
        center = reference * (1 + ratio)
        rows.append(((center - ratio * supply) / supply,
                     (center - ratio * (supply - .35)) / supply,
                     (center - ratio * .35) / supply,
                     center / supply))

    low_range = (min(row[0] for row in rows), max(row[1] for row in rows))
    high_range = (min(row[2] for row in rows), max(row[3] for row in rows))
    # Include movement of the wire from loading by the external feedback
    # network. Its current is bounded by full rail over total resistance.
    loading = analog.resistor('R1030') / ((31600 + 150000) * .998)
    minimum_low_margin = low_range[0] - (1020 / 4096 + loading)
    minimum_high_margin = 2109 / 4096 - loading - high_range[1]
    hysteresis = (high_range[0] - low_range[1]) * 4096
    assert minimum_low_margin > 0 and minimum_high_margin > 0
    assert hysteresis > 470 + 100
    return {'corner_count': len(rows), 'falling_v_fraction': low_range, 'rising_v_fraction': high_range,
            'cross_corner_hysteresis_codes': hysteresis,
            'min_low_margin_v_3v': 3 * minimum_low_margin, 'min_high_margin_v_3v': 3 * minimum_high_margin}


def timer_bounds(set_ohm):
    nominal_us = 512 * set_ohm / 50000
    return nominal_us * .9965 * .97, nominal_us * 1.0035 * 1.03


def high_intervals(edges, width):
    intervals = []
    for t in edges:
        if intervals and t < intervals[-1][1]:
            intervals[-1] = (intervals[-1][0], t + width)
        else:
            intervals.append((t, t + width))
    return intervals


def qualification(heartbeat):
    period = heartbeat['timing']['period_us']
    timeout = timer_bounds(158000)
    delay = timer_bounds(226000)
    # Use 15µs edge uncertainty as an explicit comparator, noise and
    # trigger budget. It is not the specified max across all input slopes.
    edge_budget = 15
    assert timeout[0] > period[1] + 2 * edge_budget
    assert timeout[1] < 2 * period[0] - 2 * edge_budget
    assert delay[0] > timeout[1] + 20 + 2 * edge_budget
    corners = 0
    for cycle, width, startup in product(period, timeout, delay):
        assert not [x for x in high_intervals([0, 20], width) if x[1] - x[0] >= startup]
        continuous = high_intervals([0, cycle, 2 * cycle, 3 * cycle], width)
        assert len(continuous) == 1 and continuous[0][1] > startup
        interrupted = high_intervals([0, cycle, 3 * cycle, 4 * cycle], width)
        assert len(interrupted) == 2
        corners += 1
    # LTC6994-1 Start-Up Time: when it leaves POR, it copies IN without
    # delay. If that instant falls during a single watchdog high pulse,
    # qualification goes high anyway unless DMM_PGOOD is still inhibiting.
    bypass = {'edge_us': 1900, 'qualifier_releases_por_us': 2260,
              'assumed_timeout_us': 1618, 'ungated_high_after_por_us': 1258}
    assert bypass['edge_us'] < bypass['qualifier_releases_por_us'] < (
        bypass['edge_us'] + bypass['assumed_timeout_us'])
    assert bypass['ungated_high_after_por_us'] == (
        bypass['edge_us'] + bypass['assumed_timeout_us'] - bypass['qualifier_releases_por_us'])
    return {'period_us': period, 'watchdog_us': timeout, 'enable_delay_us': delay,
            'min_retrigger_slack_us': timeout[0] - period[1] - 2 * edge_budget,
            'max_post_edge_inhibit_us_with_edge_budget': max(timeout) + edge_budget,
            'timing_corners': corners, 'startup_bypass_counterexample': bypass}


def two_edge_screen(watch):
    # Pin thresholds between published voltages are an allocated envelope.
    # Both comparator output errors are included in the RC clock swing.
    short_high = .117 + (1 - .117) * (1 - exp(-20 / (100 * .99 * .95)))
    assert short_high < .45
    tau = 100 * 1.01 * 1.05
    charge = tau * log(.883 / (.883 - .65))
    discharge = tau * log((1 - .117) / (.22 - .117))
    half_min = .45 * min(watch['period_us']) - 30
    assert max(charge, discharge) < half_min
    # Q1 → RC → noninverting Schmitt → D2. This also includes a low
    # initial driver level of 15% VCC and a 5 ns positive clock skew allocation.
    d_min_ns = 100 * .99 * .95 * log((1 - .15) / (1 - .45))
    hold_margin_ns = 1 + d_min_ns - 5 - 1
    assert hold_margin_ns > 0
    # 2 × (2 × 158k series) in parallel at SET. Two series 182k above DIV,
    # two parallel 200k below DIV. One resistor open/short cannot flip POL.
    set_values = (158000, 316000, 1 / (1 / 158000 + 1 / 316000))
    div_values = []
    for up, down in ((364000, 100000), (364000, 200000), (182000, 100000)):
        limits = []
        for a, b, leakage in product((.9965, 1.0035), (.9965, 1.0035), (-10e-9, 10e-9)):
            top, bottom = up * a, down * b
            limits.append((1 / top + leakage / 3) / (1 / top + 1 / bottom))
        div_values.append((min(limits), max(limits)))
    for (lo, hi), code_center in zip(div_values, (.21875, .34375, .34375)):
        assert code_center - .015 < lo <= hi < code_center + .015
    assert min(set_values) >= 50000
    # Worst terminal cases are separate faults, not combined tolerances.
    div_slow_us = timer_bounds(158000)[1] * 64
    supervisor_hold_min_us = 12000
    assert div_slow_us > supervisor_hold_min_us
    edge_cases = 0
    for period, timeout, tail in product(watch['period_us'], watch['watchdog_us'], (5, 240)):
        for high in (.45 * period, .55 * period):
            falling = high + tail
            assert not qualify_falling_edges([0], [falling], timeout)
            assert qualify_falling_edges([0, period], [falling, period + falling], timeout) == [period + falling]
            skips = [falling, 2 * period + falling]
            assert not qualify_falling_edges([0, 2 * period], skips, timeout)
            assert not qualify_falling_edges([0], [], timeout)
            edge_cases += 4
    return {'status': 'DESIGN_SCREEN', '20us_clock_impulse_max_fraction': short_high,
            'clock_rc_worst_charge_us': charge, 'clock_rc_worst_discharge_us': discharge,
            'healthy_plateau_min_us': half_min, 'shared_clock_hold_margin_ns': hold_margin_ns,
            'set_resistance_ohm_nominal_open_short': set_values,
            'div_ratios_nominal_bottom_open_top_short': div_values,
            'two_edge_logic_cases': edge_cases,
            'max_timeout_set_single_open_us': timer_bounds(316000)[1],
            'max_timeout_div_single_fault_us': div_slow_us,
            'div_fault_timeout_exceeds_minimum_daughter_veto_hold': True,
            'requires': 'WATCH release and CMOS clock requirements across qualified supplies'}


def qualify_falling_edges(watchdog_triggers, filtered_falls, timeout):
    enable_times = []
    for start, end in high_intervals(watchdog_triggers, timeout):
        clocks = [fall for fall in filtered_falls if start < fall < end]
        if len(clocks) >= 2:
            enable_times.append(clocks[1])
    return enable_times


def clock_filter_spice(executable, out):
    rows = []
    for r, c, low, high in product((9900, 10100), (9.5, 10.5), (0., .117), (.883, 1.)):
        deck = f"""Kelvin candidate RC clock before input to the Schmitt inverter
Vedge pulse 0 PWL(0 {low} 10u {low} 10.01u {high} 30.01u {high} 30.02u {low}
+ 600u {low} 600.01u {high} 1030.01u {high} 1030.02u {low})
Rclock pulse filtered {r}
Cclock filtered 0 {c}n
.tran 50n 1.5m
.meas tran short_peak MAX V(filtered) FROM=9u TO=35u
.meas tran rise WHEN v(filtered)=.65 RISE=1 FROM=590u
.meas tran fall WHEN v(filtered)=.22 FALL=1 FROM=1025u
.end
"""
        values = measure(executable, out, f'{r}r-{c}nf-{low}min-{high}max', deck,
                         {'short_peak', 'rise', 'fall'})
        assert values['short_peak'] < .45
        assert values['rise'] < .00103 and values['fall'] < .00146
        rows.append({'r_ohm': r, 'c_nf': c, 'low_fraction': low, 'high_fraction': high,
                     'short_peak_fraction': values['short_peak'],
                     'settled_rise_us': (values['rise'] - 600e-6) * 1e6,
                     'settled_fall_us': (values['fall'] - 1030.01e-6) * 1e6})
    return rows


def sink(executable, out, pullup, r_expander, r_tap):
    rows = []
    for supply, ground, wire, cap, internal in product(
            (3., 3.6), (-.1, .1), (.01, 10), (20, 300), (36000, 1e12)):
        gpio_low = .29 * supply - .07
        gpio_high = .45 * supply + .41
        deck = f"""Kelvin open-drain route and PE10, provisional threshold screen
VDD aon 0 {supply}
Vgnd analog 0 {ground}
Rpull aon pin {pullup}
Rexp pin sense {r_expander}
Rpor aon sense {internal}
Rgpio sense pe {1.01 * r_tap}
Cwire pin 0 {cap}p
Cexp sense 0 12p
Cgpio pe 0 15p
Iexp sense 0 5u
Igpio pe 0 1u
Iout pin analog 5u
Rwire pin drain {wire}
Vgate ctl 0 PULSE(0 3.0 10u 50n 50n 20u 100u)
Sout drain analog ctl 0 active
.model active sw(Ron=.36 Roff=1G Vt=1.5 Vh=.02)
.tran 10n 60u
.meas tran low FIND v(pe) AT=28u
.meas tran high FIND v(pe) AT=55u
.meas tran fall WHEN v(pe)={gpio_low} FALL=1
.meas tran rise WHEN v(pe)={gpio_high} RISE=1
.end
"""
        v = measure(executable, out, f'{supply}v-{ground:+}g-{wire}r-{cap}pf-{internal:g}pull', deck,
                    {'low', 'high', 'fall', 'rise'})
        assert v['low'] >= -.3 and v['low'] < gpio_low and v['high'] > max(gpio_high, .7 * supply)
        rows.append({'supply_v': supply, 'ground_offset_v': ground, 'wire_ohm': wire,
                     'total_cap_pf': cap, 'internal_pullup_ohm': internal,
                     'low_v': v['low'], 'high_v': v['high'],
                     'fall_us': (v['fall'] - 10e-6) * 1e6, 'rise_us': (v['rise'] - 30.05e-6) * 1e6})
    return {'ngspice_corners': len(rows), 'worst_fall_us': max(row['fall_us'] for row in rows),
            'worst_rise_us': max(row['rise_us'] for row in rows), 'rows': rows}


def output_short(executable, out, pullup, r_expander, r_tap):
    rows = []
    for supply, short_ohm, por_ohm in product((3., 3.6), (1, 100), (36000, 1e12)):
        deck = f"""Kelvin PE10 downstream fault with the receiver output released
VDD aon 0 {supply}
Rpull aon pin {pullup}
Rseries pin sense {r_expander}
Rexp aon sense {por_ohm}
Rgpio sense pe {r_tap}
Rfault pin local {short_ohm}
Cline pin 0 300p
Vgate ctl 0 PULSE(0 3.3 10u 50n 50n 20u 100u)
Sshort local 0 ctl 0 switch
.model switch SW(Ron=.01 Roff=1G Vt=1.6 Vh=.02)
.tran 20n 40u
.meas tran before FIND v(pe) AT=9u
.meas tran fault FIND v(pe) AT=25u
.end
"""
        levels = measure(executable, out, f'{supply}v-{short_ohm}r-{por_ohm:g}pull', deck, {'before', 'fault'})
        assert levels['before'] > .45 * supply + .41 and levels['fault'] < .29 * supply - .07
        rows.append({'supply_v': supply, 'short_ohm': short_ohm, 'por_pull_ohm': por_ohm,
                     'pre_short_v': levels['before'], 'short_v': levels['fault']})
    return {'cases': len(rows), 'direct_binary_tap_cannot_distinguish_contact_and_short': True,
            'max_false_low_v': max(row['short_v'] for row in rows), 'rows': rows}


def encoded_output_screen(executable, out):
    # At the conductor before R2913, keep 10k pull-up and put a 2.21k
    # termination in series with the remote sink. An independent window
    # comparator can then reject both an open and a high-current short.
    ranges = {'short': [], 'valid': [], 'released': []}
    for supply, return_v, pull, termination, lead, leakage, short_ohm in product(
            (3., 3.6), (-.1, .1), (.998, 1.002), (.98, 1.02), (0., 10.), (-6e-6, 6e-6), (.01, 100.)):
        pull *= 10000
        for state, down in (('short', short_ohm + lead), ('valid', 2210 * termination + lead + .36),
                            ('released', 1e9)):
            voltage = (supply / pull + return_v / down + leakage) / (1 / pull + 1 / down)
            ranges[state].append(voltage / supply)
    bounds = {state: (min(values), max(values)) for state, values in ranges.items()}
    windows = ((.09, .11), (.29, .31))
    assert bounds['short'][1] < windows[0][0] < windows[0][1] < bounds['valid'][0]
    assert bounds['valid'][1] < windows[1][0] < windows[1][1] < bounds['released'][0]
    excursions = []
    for supply, return_v, cap, short in product((3., 3.6), (-.1, .1), (20, 300), (1, 110)):
        deck = f"""Kelvin encoded output, temporary window crossing during hard fault
Vsource aon 0 {supply}
Vreturn return 0 {return_v}
Rpull aon pin 10k
Cwire pin 0 {cap}p
Vfault ctl 0 PULSE(0 3.3 10u 5n 5n 10u 50u)
Sshort pin return ctl 0 fault
.model fault SW(Ron={short} Roff=1G Vt=1.6 Vh=.02)
.tran 0.2n 25u
.meas tran entry WHEN V(pin)={.31 * supply} FALL=1
.meas tran leave WHEN V(pin)={.09 * supply} FALL=1
.meas tran reentry WHEN V(pin)={.09 * supply} RISE=1
.meas tran exit WHEN V(pin)={.31 * supply} RISE=1
.end
"""
        measure_keys = {'entry', 'leave', 'reentry', 'exit'}
        times = measure(executable, out, f'{supply}v-{return_v:+}g-{cap}pf-{short}r', deck, measure_keys)
        excursion = max(times['leave'] - times['entry'], times['exit'] - times['reentry']) * 1e6
        assert 0 < excursion < 5
        excursions.append(excursion)
    return {'status': 'DESIGN_SCREEN', 'corners': sum(map(len, ranges.values())),
            'fraction_of_aon': bounds, 'threshold_tolerance_envelopes': windows,
            'spice_fault_transitions': len(excursions), 'max_transient_window_us': max(excursions),
            'required_nominal_qualification_us': 5,
            'requires': 'Compare before R2913, budget comparator delay and disable TCA9536 pull-up. '
                        'A matched resistive fault can mimic termination.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('main', type=Path)
    parser.add_argument('analog', type=Path)
    parser.add_argument('heartbeat_summary', type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    executable = which('ngspice')
    if not executable:
        parser.error('ngspice is required')
    main, analog = Netlist(args.main), Netlist(args.analog)
    pullup, expander, tap = check_anchors(main, analog)
    qualified = qualification(json.loads(args.heartbeat_summary.read_text()))
    output = args.out.resolve()
    clock = two_edge_screen(qualified)
    clock['ngspice_corners'] = clock_filter_spice(executable, output / 'clock-rc')
    result = {'status': 'CANDIDATE', 'comparator': comparator(analog),
              'qualification': qualified, 'two_edge_alternative': clock,
              'gpio': sink(executable, output / 'output', pullup, expander, tap),
              'output_short': output_short(executable, output / 'output-short', pullup, expander, tap),
              'encoded_output_alternative': encoded_output_screen(executable, output / 'encoded-output')}
    # Keep the existing 0.4 A logic-rail peak and add a continuous load
    # allocation for the signal pull-up, ADC and candidate receiver blocks.
    result['loaded_backplane'] = {'additional_current_ma': 6,
        'corners': power_contacts(executable, output / 'power', connector(main, analog), extra_logic_a=.006)}
    print(json.dumps(result, indent=2))
