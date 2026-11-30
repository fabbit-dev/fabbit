"""Bound the documented and assumed portions of the SMA fault response."""

from itertools import product
from math import log, pi


def screen():
    """Return the partial timing budget and steady-state fault checks."""
    tolerance = .002625
    # Native R1739/R1748, R1742/R1751, R1743/R1752 and R1744/R1753.
    # All four comparator inputs have a 33 pF circuit capacitor.
    divider = (49.9e3, 1820, 1820, 42.2e3)
    cases = []
    for signs in product((-1, 1), repeat=len(divider)):
        r_port, r_hi, r_lo, r_shift = (
            nominal * (1 + tolerance*sign) for nominal, sign in zip(divider, signs)
        )
        thevenin = 1 / sum(1/r for r in (r_port, r_hi, r_lo, r_shift))
        attenuation = thevenin/r_port
        cases.append((thevenin, attenuation))
    attenuation_min = min(a for _, a in cases)
    attenuation_max = max(a for _, a in cases)
    largest_idle_rail = 5.39
    port_trip_max = 4.75
    port_fault = 25.0
    # Worst initial difference runs opposite to the incoming event. Reference line
    # and command are stable; all resistors and the capacitor are linear.
    room_for_overdrive = (port_fault-largest_idle_rail-port_trip_max)*attenuation_min
    required_overdrive = .10
    input_cap_f = 33e-12*1.10 + 15e-12  # explicit 33 pF plus comparator and layout allowance
    tau_sec = max(r for r, _ in cases)*input_cap_f
    # After a bounded source ramp is complete, apply the entire initial-to-final
    # difference as a step. This is later than an actual linear step/ramp response.
    initial_to_final = port_fault*attenuation_max
    after_edge_s = tau_sec*log(initial_to_final/(room_for_overdrive-required_overdrive))
    signal_edge_s = 100e-9
    comparator_s = 55e-9  # TLV3201 §6.6/6.8; 2.7/5 V, OD ≥100 mV, output load 15 pF
    gates_s = 3*4.9e-9  # SN74LVC1G11 §5.7; 3.3 V ±0.3, max 50 pF, −40…85°C
    early_s = signal_edge_s + after_edge_s + comparator_s + gates_s
    modeled_open_s = 1.5e-6
    # Compare the source-path worst corner with the normal-quadrant data-sheet
    # measurement. The data sheet does not give a forced-output pulse SOA.
    path_r_min = (121 + 20)*(1-tolerance)
    branch_a = (port_fault + largest_idle_rail)/path_r_min
    port_off_bias = port_fault*attenuation_max
    # The schematic holds both ends of the port sense divider near ground
    # when off. This tests its unfettered DC input level before the input ESD
    # diode starts to conduct. A clamped node can still inject into the rail.
    assert port_off_bias < .5
    assert room_for_overdrive > required_overdrive
    return {
        'attenuation_v_per_v': (attenuation_min, attenuation_max),
        'input_rc_time_constant_ns': tau_sec*1e9,
        'comparator_overdrive_floor_v': room_for_overdrive,
        'edge_to_logic_off_screen_ns': early_s*1e9,
        'remaining_switch_allowance_ns': (modeled_open_s-early_s)*1e9,
        'off_comparator_input_v_before_clamp': port_off_bias,
        'opposing_drive_branch_current_a': branch_a,
        'ths_sine_slew_at_100khz_v_per_us': 2*pi*100e3*largest_idle_rail/1e6,
        'model_acceptance': {
            'source_edge_max_ns': signal_edge_s*1e9,
            'analogue_input_load_pf': input_cap_f*1e12,
            'tlv3201_output_load_max_pf': 15,
            'lvc_output_load_max_pf': 50,
            'tlv3201_max_characterized_at_actual_vcc_and_output_load': False,
            'actual_switch_turnoff_max_characterized': False,
            'forced_ths_pulse_soa_characterized': False,
            'direct_ths_rail_short_slew_within_1v_per_us': False,
        },
    }
