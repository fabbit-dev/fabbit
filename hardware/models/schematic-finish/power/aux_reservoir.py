#!/usr/bin/env python3
"""Screen a resistor-fed reservoir for the unloaded TPS61376 RAW startup."""

from math import log, sqrt

from aux_startup import BATTERY_MAX_A, RESERVE_W, RON_OHM, RUN_AUX_W, RUN_POWER_W


def loaded_voltage(source_voltage, resistance, power):
    """High-voltage root for a constant-power load behind a resistance."""
    return (source_voltage + sqrt(source_voltage**2 - 4 * resistance * power)) / 2


def precharge_target(battery_v, loop_ohm, base_w, leakage_a, precharge_max):
    # The lumped RC screen includes contact resistance and a small allowance
    # for the incremental battery impedance behind the constant-power load.
    path_ohm = precharge_max + 1.0625 * loop_ohm + .050
    return path_ohm, loaded_voltage(battery_v, loop_ohm, base_w) - leakage_a * path_ohm


def main():
    battery_v = 4.20
    loop_ohm = 0.080
    base_w = 2.754 + RESERVE_W
    precharge_ohm = 3.3
    precharge_min = precharge_ohm * 0.99
    precharge_max = precharge_ohm * 1.01
    reservoir_f = 6800e-6
    input_ceramics_f = 22e-6
    initial_v = 4.08
    final_internal_v = 3.55
    raw_c_max = 90e-6
    raw_v_max = 12.4
    efficiency = 0.78
    bypass_ohm = 0.180
    bypass_delta_v = 0.125

    branch_bound_a = battery_v / precharge_min
    min_vsys = loaded_voltage(battery_v - loop_ohm * branch_bound_a, loop_ohm, base_w)
    max_battery_a = (battery_v - min_vsys) / loop_ohm
    reservoir_energy = 0.5 * reservoir_f * 0.80 * (initial_v**2 - final_internal_v**2)
    output_energy = 0.5 * raw_c_max * raw_v_max**2 / efficiency

    # Allow for the battery series resistance and the base load's incremental response.
    charge_c_max = (reservoir_f + input_ceramics_f) * 1.20
    precharge_leakage_a = 0.005
    precharge_path_max, precharge_final_v = precharge_target(
        battery_v, loop_ohm, base_w, precharge_leakage_a, precharge_max)
    settle_s = precharge_path_max * charge_c_max * log(
        precharge_final_v / (precharge_final_v - initial_v)
    )
    max_charge_energy = 0.5 * charge_c_max * battery_v**2
    initial_resistor_w = battery_v**2 / precharge_min
    bypass_initial_a = bypass_delta_v / (bypass_ohm * 0.99)
    combined_initial_a = bypass_initial_a + bypass_delta_v / precharge_min

    full_vsys = battery_v - loop_ohm * BATTERY_MAX_A
    bypass_path_max = bypass_ohm * 1.01 + RON_OHM
    stage_power_w = raw_v_max * 0.148 / efficiency
    stage_v = loaded_voltage(full_vsys, bypass_path_max, stage_power_w)
    full_local_v = loaded_voltage(full_vsys, bypass_path_max, RUN_AUX_W)
    full_raw_a = RUN_AUX_W / full_local_v
    remaining_full_profile_w = (full_vsys * BATTERY_MAX_A - RUN_POWER_W - RESERVE_W
                                - bypass_path_max * full_raw_a**2)
    assert remaining_full_profile_w > 0

    print(f"Precharge/open bypass: AUX ≤ {branch_bound_a:.3f} A, BAT ≤ {max_battery_a:.3f} A")
    print(f"Precharge/open bypass: VSYS ≥ {min_vsys:.3f} V")
    print(f"Room-temperature charge model: reach {initial_v:.2f} V in {settle_s * 1000:.1f} ms")
    print(f"Precharge resistor: initial ≤ {initial_resistor_w:.2f} W, nominal-bank charge ≤ {max_charge_energy * 1000:.1f} mJ")
    print(f"Reservoir/RAW energy: {reservoir_energy * 1000:.2f}/{output_energy * 1000:.2f} mJ")
    print(f"Just after bypass turns on: bypass ≤ {bypass_initial_a:.3f} A, both paths ≤ {combined_initial_a:.3f} A")
    print(f"Stand-alone protected stage at 148 mA: RAW input {stage_v:.3f} V at {stage_power_w/stage_v:.3f} A")
    print(f"Full system profile: RAW input {full_local_v:.3f} V at {full_raw_a:.3f} A")
    print(f"Full profile: estimated margin beyond reserve with added ballast {remaining_full_profile_w:.3f} W")
    for battery, loop in ((4.20, .080), (4.16, .080), (4.20, .150)):
        _, final_v = precharge_target(battery, loop, base_w, precharge_leakage_a, precharge_max)
        print(f"Precharge at {battery:.2f} V / {loop*1000:.0f} mΩ: asymptote {final_v:.4f} V; "
              f"headroom over {initial_v:.2f} V = {(final_v-initial_v)*1000:+.1f} mV")


if __name__ == "__main__":
    main()
