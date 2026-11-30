#!/usr/bin/env python3
"""TPS61376 RAW-first static and averaged CCM screens."""

from cmath import phase
from itertools import product
from math import degrees, log10, pi
from typing import NamedTuple

from aux_startup import current_window

COUT_MAX_F = 90e-6
BATTERY_OPEN_V = 4.20
BATTERY_LOOP_OHM = 0.080
BATTERY_MAX_A = 2.65
SWITCH_OHM = 0.135
EFFICIENCY = 0.78
RAW_LOAD_IDLE_A = 0.010


def ccm_margins(rc, cc, cp, cout, inductance, esr, vin, load, vout, gain_scale):
    """TI voltage loop with ESR zero and boost RHP zero in PWM voltage regulation."""
    duty_factor = vin * EFFICIENCY / vout
    ro = vout / load
    gain = 6.5 * ro * duty_factor / 2
    crossover = None
    gain_margin = float("inf")
    for n in range(579):
        frequency = 10 ** (n / 100)
        s = 2j * pi * frequency
        gps = (gain * (1 + s * esr * cout) * (1 - s * 2 * inductance / (ro * duty_factor**2))
               / (1 + s * ro * cout / 2))
        gc = (240e-6 / vout) / (1 / 100e6 + s * cp + 1 / (rc + 1 / (s * cc)))
        loop = gain_scale * gps * gc
        angle = degrees(phase(loop))
        if crossover is None and abs(loop) < 1:
            crossover = (frequency, 180 + angle)
        if crossover is not None and angle > 0:
            gain_margin = -20 * log10(abs(loop))
            break
    assert crossover is not None
    return crossover[0], crossover[1], gain_margin


class Stages(NamedTuple):
    raw: bool = False
    vin_seen: bool = False
    raw_seen: bool = False
    mezz: bool = False
    protected: bool = False


def settle(state, previous, inputs, common_good):
    """Settled edge logic. Simultaneous clear release and clock need timing proof."""
    raw_clk, vin_pg, raw_pg, mezz_clk, out_clk = inputs
    old_raw_clk, old_vin_pg, old_raw_pg, old_mezz_clk, old_out_clk = previous
    raw = (
        common_good
        and (not state.vin_seen or vin_pg)
        and (not state.raw_seen or raw_pg)
        and (state.raw or (raw_clk and not old_raw_clk))
    )
    if not raw:
        return Stages()
    vin_seen = state.vin_seen or (state.raw and vin_pg and not old_vin_pg)
    raw_valid = vin_pg and raw_pg
    raw_seen = state.raw_seen or (state.raw and vin_seen and raw_valid and not old_raw_pg)
    mezz = raw_valid and (
        state.mezz or (state.raw and old_vin_pg and old_raw_pg and mezz_clk and not old_mezz_clk)
    )
    out = mezz and (state.protected or (state.mezz and out_clk and not old_out_clk))
    return Stages(raw, vin_seen, raw_seen, mezz, out)


def check_sequence():
    values = tuple(product((False, True), repeat=5))
    states = (
        Stages(), Stages(True), Stages(True, True), Stages(True, True, True),
        Stages(True, True, True, True), Stages(True, True, True, True, True),
    )
    count = 0
    for state, before, after, common_good in product(states, values, values, (False, True)):
        result = settle(state, before, after, common_good)
        if not common_good or state.vin_seen and not after[1] or state.raw_seen and not after[2]:
            assert result == Stages()
            assert settle(result, after, after, True) == Stages()
        if not before[4] and after[4] and not state.mezz:
            assert not result.protected
        if not state.protected and before[4] == after[4]:
            assert not result.protected
        if not after[1] or not after[2]:
            assert not result.mezz and not result.protected
        count += 1
    return count


def main():
    switch_min, switch_max = current_window(18.7 * .985, 18.7 * 1.015)
    boost_min = 43.2 / (36.5 * 1.0035) * .95
    boost_max = 43.2 / (36.5 * .9965) * 1.05
    vsys = BATTERY_OPEN_V - BATTERY_LOOP_OHM * BATTERY_MAX_A
    boost_input_min = vsys - switch_max * SWITCH_OHM
    pack_power = vsys * BATTERY_MAX_A
    base_start = 2.754
    reserve = .25
    mezz_start = 9.553
    print(f"RILIM switch DC {switch_min:.3f}..{switch_max:.3f} A")
    print(f"TPS61376 average DC limit {boost_min:.3f}..{boost_max:.3f} A")
    print(f"loaded VSYS {vsys:.3f} V, estimated min VIN {boost_input_min:.3f} V")
    print(f"RAW-first modeled startup margin: {pack_power - base_start - reserve - 4.2 * switch_max - .001:.3f} W")
    print(f"RAW idle limit during MEZZ: {pack_power - mezz_start - reserve:.3f} W")
    assert 1.07 < boost_min < boost_max < switch_min < switch_max < 1.50
    assert pack_power - base_start - reserve > 4.2 * switch_max

    vout = 12.4
    protected_stage_current = .148 * vout / EFFICIENCY / boost_input_min
    assert protected_stage_current < boost_min
    print(f"protected stage input at 148 mA AUX: {protected_stage_current:.3f} A")
    delta_energy = .5 * COUT_MAX_F * (vout**2 - 4.5**2)
    charge_power = EFFICIENCY * boost_input_min * boost_min - vout * RAW_LOAD_IDLE_A
    print(f"ideal tracking time in average limit, 4.5V to 12.4V: {1000 * delta_energy / charge_power:.3f} ms")
    print("This ideal tracking time excludes the undocumented pre-boost ISO ramp,")
    print("soft-start control, current-loop settling, and raw voltage PG delay.")

    # Bounds at 85°C use the shutdown feedback leakage datum as a sensitivity.
    # Powered FB leakage, switching ripple, and load regulation require separate checks.
    rtop, rbot = 1_000_000, 90_900
    vmin = .985 * (1 + rtop * .9965 / (rbot * 1.0035)) - 16e-9 * rtop * 1.0035
    vmax = 1.015 * (1 + rtop * 1.0035 / (rbot * .9965)) + 16e-9 * rtop * 1.0035
    print(f"FB tolerance screen ±16 nA: {vmin:.3f}..{vmax:.3f} V")
    assert vmin > 11.6 and vmax < 12.4

    results = [ccm_margins(*corner) for corner in product(
        (49_900 * .985, 49_900 * 1.015), (22e-9 * .94, 22e-9 * 1.06),
        (15e-12 * .9, 15e-12 * 1.1), (35e-6, COUT_MAX_F),
        (3.76e-6, 5.64e-6), (.003, .09), (3.3, 4.35), (.10, .25), (vmin, vmax), (.75, 1.25),
    )]
    crossovers, pms, gms = zip(*results)
    print(f"CCM voltage loop {len(results)} corners: {min(crossovers) / 1000:.2f}..{max(crossovers) / 1000:.2f} kHz,"
          f" PM≥{min(pms):.1f}°, GM≥{min(gms):.1f} dB")
    assert min(pms) > 45 and min(gms) > 10
    print(f"RAW-first settled event cases: {check_sequence()}")


if __name__ == "__main__":
    main()
