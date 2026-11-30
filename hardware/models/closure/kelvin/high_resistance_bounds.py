#!/usr/bin/env python3
"""Current limits and indistinguishable loads for the 20 MΩ Kelvin range."""

import json
import math
from itertools import product

DUT_OHM = 20e6
R4_OHM = 4.7e6
ERROR = 0.01
CAPACITANCE_PF = 470.0
MAX_PROBE_CAPACITANCE_PF = 750.0

# Values and tolerances of fitted parts used by the 25 °C passive DC screen.
PASSIVES = {
    "R2": (100.0, 0.001, "RT0603BRD07100RL", "100R 0.1%"),
    "R3": (100.0, 0.001, "RT0603BRD07100RL", "100R 0.1%"),
    "R4": (R4_OHM, 0.001, "MCU0805MD4704BP500", "4.7M 0.1%"),
    "R5": (4.7e6, 0.01, "0603WAF4704T5E", "4.7M 1%"),
    "R13": (33.2e3, 0.001, "RT0603BRD0733K2L", "33.2k 0.1%"),
    "R14": (64.9e3, 0.001, "RT0603BRD0764K9L", "64.9k 0.1%"),
}
CAPACITOR = "C0603C471J5GACTU"
RETURN_CAPACITOR = "C0805C153J5GACTU"
C3_MAX_CONDUCTANCE_S = 1e-11  # KEMET 100 GΩ at 25 °C.
C124_MAX_CONDUCTANCE_S = 15e-12  # KEMET 66.6667 GΩ at 25 °C.
HELD_PASSIVES = {
    **PASSIVES,
    "R3": (13.0, 0.001, "TNPW060313R0BEEN", "13.0R 0.1%"),
    "R5": (22.1e3, 0.001, "RT0603BRD0722K1L", "22.1k 0.1%"),
    "R13": (95.3e3, 0.001, "RT0603BRD0795K3L", "95.3k 0.1%"),
    "R14": (4.02e3, 0.001, "RT0603BRD074K02L", "4.02k 0.1%"),
}


def validate_native(netlist):
    held = "U120" in netlist.parts
    passives = HELD_PASSIVES if held else PASSIVES
    for ref, (resistance, _, mpn, value) in passives.items():
        part = netlist.parts[ref]
        if (part.dnp or (part.mpn, part.value) != (mpn, value)
                or not math.isclose(netlist.resistor(ref), resistance)):
            raise ValueError(f"{ref}: Kelvin passive DC model requires {value}, {mpn}, fitted")
    fitted = [(('C3',), CAPACITOR), (('U1',), 'ADS1220IPWR'),
              (('K1', 'K2', 'K4', 'K5'), '109-1-A-5L/2D')]
    if held:
        fitted.append((('C124',), RETURN_CAPACITOR))
    for refs, mpn in fitted:
        for ref in refs:
            if netlist.parts[ref].mpn != mpn or netlist.parts[ref].dnp:
                raise ValueError(f"{ref}: Kelvin passive DC model requires {mpn} fitted")
    groups = {
        'GND': ('K4.4', 'R14.2'), '+5V': ('U1.12', 'R4.2', 'R13.1'),
        'AIN2_P': ('R2.2', 'R4.1', 'C3.1', 'U1.7'),
        'AIN3_N': ('R3.2', 'R5.1', 'C3.2', 'U1.6'),
        '/SENSE_N_BIAS': ('R5.2', 'R13.2', 'R14.1'),
        '/KELVIN_P': ('K2.1', 'R2.1'), '/KELVIN_N': ('K5.1', 'R3.1'),
        '/SENSE_P': ('J1.2', 'K2.4'), '/SENSE_N': ('J1.3', 'K5.4'),
        '/FORCE_N': ('J1.4', 'K4.1'), '/FORCE_P': ('J1.1', 'K1.4'),
        'SHUNT_L': ('K1.1', 'R1.2', 'U1.10'), 'SHUNT_H': ('R1.1', 'U1.11'),
    }
    if held:
        groups.update({
            'KELVIN_HELD_AVDD': groups.pop('+5V'),
            'GND': groups['GND'] + ('C3.2', 'C124.2'),
            'AIN2_P': ('R2.2', 'R4.1', 'C3.1', 'R156.1'),
            'AIN3_N': ('R3.2', 'R5.1', 'C124.1', 'R157.1'),
            'KELVIN_ADC_AIN2': ('U1.7', 'R156.2'),
            'KELVIN_ADC_AIN3': ('U1.6', 'R157.2'),
        })
    for network, pins in groups.items():
        for pin in pins:
            netlist.require_pin(pin, network)


def dc_divider(r2, r3, r4, r5, r13, r14, contact_p, contact_n, force_return, cap_s,
               *, leakage_to_ground=False, return_cap_s=0):
    """Return normalized AIN2−AIN3 for the fitted passive network with a 20 MΩ DUT."""
    positive = DUT_OHM + r2 + contact_p
    negative = r3 + contact_n
    product_r = positive * negative + force_return * (positive + negative)
    p_ground = negative / product_r
    n_ground = positive / product_r
    between = force_return / product_r
    if leakage_to_ground:
        p_ground += cap_s
        n_ground += return_cap_s
    else:
        between += cap_s
    p_source = 1 / r4
    n_source = 1 / (r5 + r13 * r14 / (r13 + r14))
    bias = r14 / (r13 + r14)
    p_diag = p_source + p_ground
    n_diag = n_source + n_ground
    return (n_diag * p_source - p_diag * bias * n_source) / (
        p_diag * n_diag + between * (p_diag + n_diag))


def passive_dc_screen(held=False):
    """Screen the 25 °C DC divider contribution separately from ADC and fixture leakage."""
    values = [(nominal * (1 - tolerance), nominal * (1 + tolerance))
              for nominal, tolerance, _, _ in (HELD_PASSIVES if held else PASSIVES).values()]
    upper_contact_ohm = 0.12
    return_leakages = (0, C124_MAX_CONDUCTANCE_S) if held else (0,)
    errors = []
    for corner in product(*values, *[(0, upper_contact_ohm)] * 3, (0, C3_MAX_CONDUCTANCE_S)):
        for return_cap_s in return_leakages:
            ratio = dc_divider(*corner, leakage_to_ground=held, return_cap_s=return_cap_s)
            indicated = R4_OHM * ratio / (1 - ratio)
            errors.append((indicated / DUT_OHM - 1) * 100)
    return {
        "corner_count": len(errors),
        "uncalibrated_passive_error_pct_min_max": [min(errors), max(errors)],
        "allocates_0p25_pct_to_passives": max(map(abs, errors)) <= 0.25,
        "maximum_assumed_contact_ohm": upper_contact_ohm,
        "maximum_assumed_c3_conductance_ns_at_25c": C3_MAX_CONDUCTANCE_S * 1e9,
        "maximum_assumed_c124_conductance_ns_at_25c": C124_MAX_CONDUCTANCE_S * 1e9 if held else None,
        "scope": "Passive only at 25 °C. ADC, cable, board and relay leakage are outside this screen.",
    }


def resistance_from_leakage(rail_v, leakage_a):
    """Infer a resistance with the nominal divider, ignoring the sink current."""
    voltage = (rail_v - leakage_a * R4_OHM) / (1.0 + R4_OHM / DUT_OHM)
    return R4_OHM * voltage / (rail_v - voltage)


def apparent_error_percent(shunt_g_ns):
    return 100.0 * (1.0 / ((1.0 / DUT_OHM + shunt_g_ns * 1e-9) * DUT_OHM) - 1.0)


def divider_settle_ms(cap_pf, dut_ohm):
    parallel_r = 1.0 / (1.0 / R4_OHM + 1.0 / dut_ohm)
    return parallel_r * cap_pf * 1e-12 * math.log(1000.0) * 1000.0


def open_dut_avdd_loss():
    """Bound the C3 transient with both divider sources on the falling AVDD."""
    # Open relays leave no DUT load. R5 sees the Thevenin resistance of R13/R14.
    # At the end of a linear fall, C3 retains its largest differential lag
    # relative to the divider. Input clamps and ADC pin capacitance are omitted.
    def corners(fall_ms):
        maximum_excursion = 0.0
        for r4, r5, r13, r14, cap in product(
            *(tuple(PASSIVES[ref][0] * (1 + sign * PASSIVES[ref][1]) for sign in (-1, 1))
              for ref in ('R4', 'R5', 'R13', 'R14')),
            (0.95 * CAPACITANCE_PF, 1.05 * CAPACITANCE_PF),
        ):
            r_low = r5 + r13 * r14 / (r13 + r14)
            differential = 5.25 * r13 / (r13 + r14)
            tau_ms = (r4 + r_low) * cap * 1e-9
            lag = 1.0 if not fall_ms else -math.expm1(-fall_ms / tau_ms) * tau_ms / fall_ms
            worst_weight = max(r4, r_low) / (r4 + r_low)
            maximum_excursion = max(maximum_excursion, differential * worst_weight * lag)
        return maximum_excursion

    examples = {str(t): corners(t) for t in (0, 1, 5, 10, 15, 20)}
    return {
        "status": "OPEN",
        "worst_rail_relative_input_excursion_v": examples,
        "ads1220_absolute_rail_margin_v": 0.3,
        "bias_sources_follow_avdd": True,
        "qualification": "Open relays, fitted C3 only, 5.25 V start. Real rail shape, input clamps, cable and pin capacitance excluded.",
    }


def screen(held=False):
    dut_g_ns = 1e9 / DUT_OHM
    # B/(G-B)<=1%, valid for a symmetric bound of unknown sign.
    total_budget_ns = dut_g_ns * ERROR / (1.0 + ERROR)
    half_budget_ns = dut_g_ns * 0.005 / 1.005
    node_volts = {str(v): v * DUT_OHM / (R4_OHM + DUT_OHM) for v in (4.75, 5.0, 5.25)}

    # The second world changes the passive DUT and the parallel leakage.
    # Equality holds at every applied voltage and in either polarity.
    fixtures_g_ns = (1.3, 0.0)
    duts_g_ns = (50.0, 51.3)
    dut_values = [1e9 / g for g in duts_g_ns]
    assert dut_values[1] * (1 + ERROR) < dut_values[0] * (1 - ERROR)
    for stimulus_v in (-1.0, -.5, 0.5, 1.0, *node_volts.values()):
        first, other = [stimulus_v * (d + f) for d, f in zip(duts_g_ns, fixtures_g_ns)]
        assert first == other

    old_cap_ns = 1e9 / 10e9
    fitted_cap_ns = 1e9 / 100e9
    assert old_cap_ns == 10 * fitted_cap_ns
    low_v = node_volts["4.75"]
    v_5 = node_volts["5.0"]
    guard_residual_v = 1e-3
    example_surface_r_ohm = 1e9
    guard_pA = guard_residual_v / example_surface_r_ohm * 1e12

    return {
        "passive_dc_at_25c": passive_dc_screen(held),
        "open_dut_avdd_loss": ({
            "status": "OPEN",
            "qualification": "Split filters and reverse isolation require the held-rail transient screen and measured switch cutoff.",
        } if held else open_dut_avdd_loss()),
        "total_20M_conductance_budget_for_1pct_ns": total_budget_ns,
        "half_percent_allocation_ns": half_budget_ns,
        "max_total_unknown_leakage_na_at_4p75v": total_budget_ns * low_v,
        "half_percent_leakage_allocation_na_at_4p75v": half_budget_ns * low_v,
        "unguarded_sense_voltage": node_volts,
        "one_na_sink_example_error_pct_at_5v":
            (resistance_from_leakage(5.0, 1e-9) / DUT_OHM - 1.0) * 100.0,
        "guaranteed_assembled_range_error": None,
        "c3_25c_insulation_tests": {
            "previous_10G_raw_error_pct": apparent_error_percent(old_cap_ns),
            "fitted_100G_raw_error_pct": apparent_error_percent(fitted_cap_ns),
            "previous_10G_corresponding_current_na_at_5v": old_cap_ns * v_5,
            "fitted_100G_corresponding_current_na_at_5v": fitted_cap_ns * v_5,
        },
        "r4_drift_for_10K_at_nominal_50nS_ns": {
            "previous_100ppm": dut_g_ns * 100e-6 * 10,
            "fitted_25ppm": dut_g_ns * 25e-6 * 10,
        },
        "r4_uncalibrated_error_at_65K_pct": {
            "previous": 100.0 * (1 / (1 - 0.01 - 65 * 100e-6) - 1),
            "fitted": 100.0 * (1 / (1 - 0.001 - 65 * 25e-6) - 1),
        },
        "divider_only_settle_to_0p1pct_ms": {
            "fitted_470pf_20M": divider_settle_ms(CAPACITANCE_PF, DUT_OHM),
            "750pf_total_20M": divider_settle_ms(MAX_PROBE_CAPACITANCE_PF, DUT_OHM),
            "750pf_total_open": divider_settle_ms(MAX_PROBE_CAPACITANCE_PF, math.inf),
        },
        "hypothetical_guard_example": {
            "board_path_ohm": example_surface_r_ohm,
            "unguarded_current_na": v_5 / example_surface_r_ohm * 1e9,
            "current_pa_with_guard_error_max_1mV": guard_pA,
        },
        "parallel_leakage_counterexample": {
            "true_dut_ohm": dut_values,
            "fixture_leakage_ns": fixtures_g_ns,
            "same_seen_conductance_ns": sum((duts_g_ns[0], fixtures_g_ns[0])),
        },
    }


if __name__ == "__main__":
    print(json.dumps(screen(), indent=2))
