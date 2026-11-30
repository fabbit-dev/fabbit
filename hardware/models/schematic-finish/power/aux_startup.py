#!/usr/bin/env python3
"""Corner screen for a two-setting TPS2553-1 feeding the RAW 12 V boost."""

from itertools import product
from math import sqrt

from check import falling_window

RAW_MAX_V = 12.4
START_POWER_W = 3.912
BATTERY_MAX_A = 2.65
RUN_POWER_W = 9.696
RUN_AUX_W = 3.887
RESERVE_W = 0.25
RON_OHM = 0.135
EFFICIENCY = 0.78
AUX_IDLE_A = 0.001
CIN_MIN_F = 10e-6
RESISTOR_TOL = 0.015
ILIM_SWITCH_LEAK_SCREEN_A = 1e-9
ILIM_PIN_V = 1.2


def current_window(r_min_kohm, r_max_kohm):
    return 25.230 / r_max_kohm**1.016, 22.980 / r_min_kohm**0.94


def parallel(a, b):
    return a * b / (a + b)


def branch_current(vsys):
    return 2 * RUN_AUX_W / (vsys + sqrt(vsys**2 - 4 * RON_OHM * RUN_AUX_W))


def surplus(vsys):
    return (vsys * BATTERY_MAX_A - RUN_POWER_W - RESERVE_W
            - RON_OHM * branch_current(vsys)**2)


def sweep(vsys, capacitance, ramp_ms, limit, pg_fall, start_voltage):
    """Ideal tracked linear boost command and a static input current source.

    If the commanded power starves VIN, stop at PG fall. Silicon can deviate
    from the command, reduce output slew, or overshoot the current limit.
    """
    dt = 50e-9
    slope = (RAW_MAX_V - start_voltage) / (ramp_ms * 1e-3)
    vin = vsys
    peak = 0.0
    for n in range(1, round(ramp_ms * 1e-3 / dt) + 1):
        vout = min(RAW_MAX_V, start_voltage + n * dt * slope)
        source_current = min(limit, max(0.0, (vsys - vin) / RON_OHM))
        peak = max(peak, source_current)
        pin = vout * (capacitance * slope + AUX_IDLE_A) / EFFICIENCY
        vin += dt * (source_current - pin / vin) / CIN_MIN_F
        if vin < pg_fall:
            return False, (n * dt * 1e3), peak
    return True, ramp_ms, peak


def raw_first(pg_fall):
    """RAW first, protected 12 V held off until MEZZ settles."""
    vsys = 4.2 - 0.080 * BATTERY_MAX_A
    raw_budget = vsys * BATTERY_MAX_A - 2.754 - RESERVE_W
    mezz_cold_idle_budget = vsys * BATTERY_MAX_A - 9.553 - RESERVE_W
    fixed_min, fixed_max = current_window(20.0 * 0.985, 20.0 * 1.015)
    print(f"RAW first at 4.20V/80mΩ: VSYS {vsys:.3f} V, RAW budget {raw_budget:.3f} W")
    print(f"RAW idle budget during MEZZ cold start: {mezz_cold_idle_budget:.3f} W")
    print(f"fixed 20k range {fixed_min:.3f}..{fixed_max:.3f} A")
    assert 4.2 * fixed_max + .001 < raw_budget
    for c_uf in (40.81, 47.0, 96.91):
        passes, time, peak = sweep(vsys, c_uf * 1e-6, 2, fixed_min, pg_fall, 2.7)
        print(f"RAW first {c_uf:g} µF, 2 ms: {'passes' if passes else 'IN_PG lost'}"
              f" at {time:.3f} ms, peak {peak:.3f} A")
        assert passes == (c_uf <= 47.0)


def main():
    low_r = 32.4 * (1 - RESISTOR_TOL)
    high_r = 32.4 * (1 + RESISTOR_TOL)
    # Treat off-state leakage as an additional parallel conductance.
    leakage_r = ILIM_PIN_V / ILIM_SWITCH_LEAK_SCREEN_A / 1000
    start_min, start_max = current_window(parallel(low_r, leakage_r), high_r)
    run_min, run_max = current_window(
        parallel(low_r, 56.0 * (1 - RESISTOR_TOL)),
        parallel(high_r, 56.0 * (1 + RESISTOR_TOL) + 0.010),
    )
    pg_fall = falling_window(66_500)[1]
    print(f"regulated startup {start_min:.3f}..{start_max:.3f} A")
    print(f"regulated run {run_min:.3f}..{run_max:.3f} A")
    print(f"regulated startup power at 4.20 V + 1 mW: {4.20 * start_max + .001:.3f} W")
    assert 4.20 * start_max + .001 < START_POWER_W
    assert run_min > 1.07

    low, high = 3.5, 4.2
    for _ in range(32):
        mid = (high + low) / 2
        if surplus(mid) > 0:
            high = mid
        else:
            low = mid
    print(f"steady minimum VSYS: {high:.4f} V, run {branch_current(high):.3f} A")
    print(f"with 4.16 V open circuit, max loop {1000 * (4.16 - high) / BATTERY_MAX_A:.1f} mΩ")
    print(f"with 150 mΩ loop, min open circuit {high + .150 * BATTERY_MAX_A:.4f} V")
    print(f"residual beyond 250 mW reserve at 4.20 V / 80 mΩ: {surplus(4.20 - .080 * BATTERY_MAX_A):.3f} W")
    assert surplus(4.16 - 0.150 * BATTERY_MAX_A) < 0
    assert surplus(4.20 - 0.080 * BATTERY_MAX_A) > 0

    pin_allowed = pg_fall * start_min
    max_slew = (pin_allowed * EFFICIENCY / RAW_MAX_V - AUX_IDLE_A) / 96.91e-6
    print(f"commanded maximum slope at IN_PG guard: {max_slew * 1e-3:.3f} V/ms")
    print(f"linear ramp from 2.7 V requires {(RAW_MAX_V - 2.7) / max_slew * 1e3:.3f} ms")
    assert max_slew > 0
    for c_uf, time_ms in product((47, 96.91), (2, 4, 6, 8)):
        passes, time, peak = sweep(high, c_uf * 1e-6, time_ms, start_min, pg_fall, 2.7)
        print(f"{c_uf:g} µF, {time_ms} ms: {'passes' if passes else 'IN_PG lost'}"
              f" at {time:.3f} ms, peak {peak:.3f} A")
        if c_uf == 47 and time_ms == 2:
            assert not passes
        if time_ms == 8:
            assert passes
    raw_first(pg_fall)


if __name__ == "__main__":
    main()
