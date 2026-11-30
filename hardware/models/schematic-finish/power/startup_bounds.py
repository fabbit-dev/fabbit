#!/usr/bin/env python3
"""Fabbit RAW AUX startup screens and a counterexample to VSYS-only arming."""

import json
from itertools import product
from math import atan2, exp, log, sin, sqrt
from typing import NamedTuple

from check import falling_window

BATTERY_EMF_V = 4.16
BATTERY_LOOP_OHM = 0.150
BATTERY_CAP_A = 2.65
POWER_RESERVE_W = 0.25
RAW_BUDGET_W = 3.912
RAW_VMAX_V = 12.4
RAW_ETA_MIN = 0.78
RAW_CAP_F = (4 * 22e-6 + 0.1e-6) * 1.10
SWITCHED_INPUT_CAP_F = (22e-6 + 0.1e-6) * 1.10
NEGATIVE_VMAX_V = 10.96
NEGATIVE_SLEW_V_PER_MS = 0.548


def rlc_step_peak(volts: float, ohms: float, henries: float, farads: float):
    """Series RLC step, initially discharged, positive current lobe."""
    alpha = ohms / (2 * henries)
    omega_0_sq = 1 / (henries * farads)
    if alpha**2 >= omega_0_sq:
        root_delta = sqrt(alpha**2 - omega_0_sq)
        slow = -alpha + root_delta
        fast = -alpha - root_delta
        if root_delta == 0:
            peak_s = 1 / alpha
            return volts / henries * peak_s * exp(-alpha * peak_s), peak_s
        peak_s = log(fast / slow) / (slow - fast)
        current_a = volts * (exp(slow * peak_s) - exp(fast * peak_s)) / (2 * henries * root_delta)
        return current_a, peak_s
    omega_d = sqrt(omega_0_sq - alpha**2)
    peak_s = atan2(omega_d, alpha) / omega_d
    current_a = volts / (henries * omega_d) * exp(-alpha * peak_s) * sin(omega_d * peak_s)
    return current_a, peak_s


class State(NamedTuple):
    raw: bool = False
    precharge_armed: bool = False
    out: bool = False


def transition(state, old_inputs, inputs, base_ok=True):
    """Settled-event interlock. Simultaneous hardware edges require timing proof."""
    raw_clock, in_pg, raw_pg, out_clock = inputs
    old_raw_clock, old_in_pg, old_raw_pg, old_out_clock = old_inputs
    raw_clear_n = base_ok and (in_pg or not state.precharge_armed)
    raw = raw_clear_n and (state.raw or (raw_clock and not old_raw_clock))
    armed = raw and (state.precharge_armed or (state.raw and in_pg and not old_in_pg))
    boost_enable = raw and in_pg
    out = boost_enable and raw_pg and (
        state.out or (state.raw and old_raw_pg and out_clock and not old_out_clock)
    )
    return State(raw, armed, out)


def check_interlocks():
    inputs = [*product((False, True), repeat=4)]
    reachable = [State(), State(True), State(True, True), State(True, True, True)]
    count = 0
    for state, before, after, base_ok in product(reachable, inputs, inputs, (False, True)):
        new = transition(state, before, after, base_ok)
        if not base_ok or (state.precharge_armed and not after[1]):
            assert new == State()
            assert transition(new, after, after) == State()
        if not (after[1] and after[2]):
            assert not new.out
        if not state.out and before[3] == after[3]:
            assert not new.out
        count += 1
    return count


def main():
    loaded_vsys = BATTERY_EMF_V - BATTERY_CAP_A * BATTERY_LOOP_OHM

    # Diode drop and total series resistance are counterexample assumptions,
    # not guaranteed silicon or source parameters. This branch excludes CIN.
    unguarded_peak_a, unguarded_peak_s = rlc_step_peak(
        BATTERY_EMF_V - 0.7, 0.350, 2.2e-6, 88.1e-6
    )

    switched_cap_f = RAW_CAP_F + SWITCHED_INPUT_CAP_F
    precharge_max_a = RAW_BUDGET_W / 4.20
    max_ramp = precharge_max_a / switched_cap_f
    boost_ramp = RAW_BUDGET_W * RAW_ETA_MIN / (RAW_CAP_F * RAW_VMAX_V)
    min_boost_ramp_s = (RAW_VMAX_V - 2.7) / boost_ramp
    nominal_negative_ramp = NEGATIVE_VMAX_V / 5

    resistor_tol = 0.015
    switch_min_a = 25.230 / (32.4 * (1 + resistor_tol)) ** 1.016
    switch_max_a = 22.980 / (32.4 * (1 - resistor_tol)) ** 0.94
    switch_drop_v = switch_max_a * 0.135
    switched_vsys_min = 3.753 - switch_drop_v
    input_pg = falling_window(66_500)
    raw_pg = falling_window(255_000)

    # TPS62933 uses the smaller of the SS voltage and the FB reference.
    # Allow ±0.1% per feedback resistor and a complete 6% loss in 2 × 220 nF.
    gain_max = 1 + 124_000 * 1.001 / (10_000 * 0.999)
    ss_cap_min_f = 440e-9 * 0.94
    ss_cap_max_f = 440e-9 * 1.06
    neg_v_max = 0.816 * gain_max
    neg_slew_max = gain_max * 6.5e-6 / ss_cap_min_f
    neg_ss_max_s = 0.816 * ss_cap_max_f / 4.5e-6

    # Same nested-rail model as closure/power, now driven by the SS corner.
    # C1609–C1611 dispersion, coupling, efficiency and slopes are model inputs.
    neg_raw_charge_a = (78e-6 + 4.7e-6) * neg_slew_max + 42e-6 * (neg_slew_max + 1120) + 0.004
    neg_input_a = NEGATIVE_VMAX_V * neg_raw_charge_a / (0.75 * 10.55)
    aux_peak_a = neg_input_a + 40e-6 * 300 + 4.7e-6 * neg_slew_max + 42e-6 * 9 / 0.020 + 0.004
    aux_peak_a += RAW_VMAX_V / (2490 * 0.99)
    estimated_switched_current_a = aux_peak_a * RAW_VMAX_V / (RAW_ETA_MIN * switched_vsys_min)

    assert estimated_switched_current_a < switch_min_a
    assert switch_max_a * 4.20 + 0.001 < RAW_BUDGET_W
    assert input_pg[1] * 1.03 < switched_vsys_min
    assert raw_pg[1] * 1.03 < 11.6
    assert neg_slew_max * 1e-3 < NEGATIVE_SLEW_V_PER_MS

    # PD-to-BAT handover while AON and VSYS stay valid. The remaining three
    # latch clears see no event. The original design holds the old commands.
    trace = [
        {"PD_SINK_V": 9.0, "active_source": "PD", "VSYS_V": 4.20,
         "clear_n": True, "stage_q": [1, 1, 1]},
        {"PD_SINK_V": 0.0, "active_source": "battery", "VSYS_V": loaded_vsys,
         "clear_n": True, "stage_q": [1, 1, 1]},
    ]
    assert unguarded_peak_a > BATTERY_CAP_A
    assert nominal_negative_ramp > NEGATIVE_SLEW_V_PER_MS
    assert trace[0]["active_source"] != trace[1]["active_source"]
    assert trace[0]["stage_q"] == trace[1]["stage_q"]
    print(json.dumps({
        "declaration": "Engineering screens and counterexamples. No silicon qualification.",
        "loaded_battery_vsys_V": loaded_vsys,
        "power_after_reserve_W": loaded_vsys * BATTERY_CAP_A - POWER_RESERVE_W,
        "en_low_RLC_example_peak_A": unguarded_peak_a,
        "en_low_RLC_example_peak_us": unguarded_peak_s * 1e6,
        "en_low_precharge_max_A_at_4p2V": precharge_max_a,
        "en_low_precharge_max_slew_V_per_ms_no_other_load": max_ramp * 1e-3,
        "en_high_raw_charge_max_slew_V_per_ms_no_other_load": boost_ramp * 1e-3,
        "en_high_raw_charge_min_linear_ramp_ms_from_2p7V": min_boost_ramp_s * 1e3,
        "negative_rail_equivalent_nominal_slew_V_per_ms": nominal_negative_ramp,
        "negative_rail_required_max_slew_V_per_ms": NEGATIVE_SLEW_V_PER_MS,
        "source_handover_counterexample": trace,
        "proposed_interlock_settled_events": check_interlocks(),
        "TPS2553_regulated_current_A": [switch_min_a, switch_max_a],
        "TPS2553_regulated_input_W_at_4p2V_plus_1mW": switch_max_a * 4.20 + 0.001,
        "TPS2553_precharge_limiting_equivalent_ms": switched_cap_f * 4.2 / switch_min_a * 1e3,
        "min_switched_VSYS_at_3p753V": switched_vsys_min,
        "input_PG_falling_V": input_pg,
        "input_PG_rising_upper_V": input_pg[1] * 1.03,
        "raw12_PG_falling_V": raw_pg,
        "raw12_PG_rising_upper_V": raw_pg[1] * 1.03,
        "TPS62933_commanded_ramp_max_V_per_ms": neg_slew_max * 1e-3,
        "TPS62933_SS_complete_max_ms": neg_ss_max_s * 1e3,
        "TPS62933_modeled_AUX_peak_A": aux_peak_a,
        "TPS62933_modeled_switched_input_peak_A": estimated_switched_current_a,
        "TPS62933_local_VIN_bound_before_overshoot_V": 12.4 + neg_v_max,
    }, indent=2))


if __name__ == "__main__":
    main()
