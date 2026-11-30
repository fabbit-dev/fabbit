#!/usr/bin/env python3
"""Static and settled-event checks for RAW-ready and PD loss."""

from argparse import ArgumentParser
from itertools import product
from math import log
from pathlib import Path
from xml.etree import ElementTree as ET

from check import State, transition


PD_DIVIDERS = (270_000, 187_000, 78_700)


def voltage_window(upper, drift=0.0035):
    """TPS3808G01 thresholds with independent divider and comparator corners."""
    falling = [
        ref * (1 + upper * top / (10000 * bottom)) + current * upper * top
        for ref, top, bottom, current in product(
            (0.405 * .98, 0.405 * 1.02),
            (1 - drift, 1 + drift),
            (1 - drift, 1 + drift),
            (-25e-9, 25e-9),
        )
    ]
    return min(falling), max(falling), 1.03 * max(falling)


def raw_q(previous_q, previous_clk, clk, power_good, raw_request, raw_pg, data):
    """U2802A asynchronously clears when its previous clear or RAW PG is low."""
    clear_n = power_good and raw_request and raw_pg
    sample = clk and not previous_clk
    return clear_n and (data if sample else previous_q)


def check_ready():
    for q, before_clk, clk, power_good, raw_request, raw_pg, data in product(
        (False, True), repeat=7
    ):
        new_q = raw_q(q, before_clk, clk, power_good, raw_request, raw_pg, data)
        if not (power_good and raw_request and raw_pg):
            assert not new_q
            assert not raw_q(new_q, clk, clk, True, True, True, True)
        if new_q and not q:
            assert clk and not before_clk and data

def pd_clear_n(pd_absent, elapsed_ms, hold_ms):
    # The second supervisor remains asserted until its qualified delay expires.
    pulse_end_n = pd_absent and elapsed_ms >= hold_ms
    return not (pd_absent and not pulse_end_n)


def check_source_loss():
    """Check all three open drains against the asynchronous stage clear."""
    thresholds = tuple(voltage_window(resistance) for resistance in PD_DIVIDERS)
    clock = State(True, True, True)
    armed = State(True, True, True)
    disarmed = State()
    cases = 0
    for holds in product((12, 28), repeat=len(thresholds)):

        def clear_n(voltage, absent_since, elapsed):
            return all(
                pd_clear_n(voltage < threshold[0], elapsed - since, hold)
                for threshold, since, hold in zip(thresholds, absent_since, holds)
            )

        levels = (0, 5, 9, 15)
        for prior, voltage in product(levels, repeat=2):
            assert all(prior < low or prior >= rise for low, _, rise in thresholds)
            absent_since = tuple(0 if prior >= rise else -100 for _, _, rise in thresholds)
            if voltage >= prior:
                assert clear_n(voltage, absent_since, 0)
            else:
                assert not clear_n(voltage, absent_since, 0)
                assert transition(armed, clock, clock, True,
                                  clear_n(voltage, absent_since, 0), False, True) == disarmed
                end = max(hold + since for threshold, since, hold
                          in zip(thresholds, absent_since, holds) if voltage < threshold[0])
                assert not clear_n(voltage, absent_since, end - 0.001)
                assert clear_n(voltage, absent_since, end)
                assert transition(disarmed, clock, clock, True,
                                  clear_n(voltage, absent_since, end), False, True) == disarmed
                assert transition(disarmed, disarmed, State(True), True,
                                  clear_n(voltage, absent_since, end), False, True) == State(True)
            cases += 1
    return cases


def step_rc_latency_us(start_v, stop_v, threshold_v, upper_ohms):
    """One pole SENSE RC lag additional to device propagation delay."""
    tau = (upper_ohms * 10000 / (upper_ohms + 10000)) * 1e-9
    return tau * log((start_v - stop_v) / (threshold_v - stop_v)) * 1e6


def check_native_15v_monitor(path):
    xml = ET.parse(path)
    parts = {part.get('ref'): part for part in xml.findall('components/comp')}
    pins = {f"{node.get('ref')}.{node.get('pin')}": net.get('name')
            for net in xml.findall('nets/net') for node in net.findall('node')}
    expected = {
        'PD_SINK': ['R3009.1'], 'MEZZ_VSYS_FLT_N': ['U3015.4'],
        '3V3_AON': ['U3011.3', 'U3011.6', 'U3012.5', 'U3013.5', 'U3013.6',
                    'U3014.5', 'U3015.5', 'R3011.1', 'R3012.1'],
        'GND': ['U3011.2', 'U3012.3', 'U3013.2', 'U3014.3', 'U3015.3', 'R3010.2', 'C3018.2'],
        '/PD Sink loss/PD_15V_SENSE': ['R3009.2', 'R3010.1', 'U3011.5', 'C3018.1'],
        '/PD Sink loss/PD_15V_PRESENT': ['U3011.1', 'U3012.2', 'R3011.2'],
        '/PD Sink loss/PD_15V_ABSENT': ['U3012.4', 'U3013.3', 'U3015.1'],
        '/PD Sink loss/PD_15V_ABSENCE_PG': ['U3013.1', 'U3014.2', 'R3012.2'],
        '/PD Sink loss/PD_15V_PRIOR': ['U3014.4', 'U3015.2'],
    }
    for net, connected in expected.items():
        for pin in connected:
            if pins.get(pin) != net:
                raise ValueError(f'{pin}: expected {net!r}, found {pins.get(pin)!r}')
    for ref, mpn in {'U3011': 'TPS3808G01DBVT', 'U3012': 'SN74LVC1G14DBVR',
                     'U3013': 'TPS3808G01DBVT', 'U3014': 'SN74LVC1G14DBVR',
                     'U3015': 'SN74LVC1G38DBVR', 'R3009': 'RT0603BRB07270KL',
                     'R3010': 'RT0603BRD0710KL', 'C3018': 'CL05C102JB5NNNC'}.items():
        part = parts[ref]
        if part.findtext("fields/field[@name='MPN']") != mpn or part.find("property[@name='dnp']") is not None:
            raise ValueError(f'{ref}: expected fitted {mpn}')
    for ref in ('U3011', 'U3013'):
        if pins.get(f'{ref}.4') != f'unconnected-({ref}-CT-Pad4)':
            raise ValueError(f'{ref}.4: CT must be open for the modeled qualification delay')
    for ref, value in {'R3009': '270k 0.1%', 'R3010': '10.0k 0.1%', 'C3018': '1nF'}.items():
        if parts[ref].findtext('value') != value:
            raise ValueError(f'{ref}: expected nominal {value}')
    return sum(map(len, expected.values())) + 2


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--native', type=Path, help='check the 15 V loss detector against native KiCad XML')
    args = parser.parse_args()
    if args.native:
        print(f"{check_native_15v_monitor(args.native)} pin assignments verified in native XML")
    check_ready()
    loss_cases = check_source_loss()
    raw_low, raw_high, raw_rise = voltage_window(255_000)
    (pd15_low, pd15_high, pd15_rise), (pd_low, pd_high, pd_rise), (pd5_low, pd5_high, pd5_rise) = (
        voltage_window(resistance) for resistance in PD_DIVIDERS)
    assert 4.6 < raw_low < raw_high < raw_rise < 11.6
    assert 5.25 < pd_low < pd_high < pd_rise < 8.55
    assert 3.4 < pd5_low < pd5_high < pd5_rise < 4.00
    assert 9.45 < pd15_low < pd15_high < pd15_rise < 13.17
    print(f"RAW falling {raw_low:.6f}–{raw_high:.6f} V, release <= {raw_rise:.6f} V")
    print(f"PD high range falling {pd_low:.6f}–{pd_high:.6f} V, release <= {pd_rise:.6f} V")
    print(f"PD 5 V range falling {pd5_low:.6f}–{pd5_high:.6f} V, release <= {pd5_rise:.6f} V")
    print(f"PD 15 V range falling {pd15_low:.6f}–{pd15_high:.6f} V, release <= {pd15_rise:.6f} V")
    print(f"RAW nominal 12.4-to-0 V SENSE RC lag {step_rc_latency_us(12.4, 0, raw_low, 255_000):.2f} us")
    print(f"PD nominal 9.0-to-0 V SENSE RC lag {step_rc_latency_us(9.0, 0, pd_low, 187_000):.2f} us")
    print(f"PD nominal 5.0-to-0 V SENSE RC lag {step_rc_latency_us(5.0, 0, pd5_low, 78_700):.2f} us")
    print(f"PD nominal 15.0-to-9.0 V SENSE RC lag {step_rc_latency_us(15.0, 9.0, pd15_low, 270_000):.2f} us")
    print(f"128 RAW latch events and {loss_cases} PD loss scenarios passed")
