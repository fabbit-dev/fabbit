"""Candidate internal low-voltage resistance and continuity channel."""

import argparse
from itertools import product
import json
from math import log
from pathlib import Path
from shutil import which

if __package__:
    from .circuits import simulate
    from .resistance_ranges import KELVIN, KELVIN_SPI, PULL_VALUES, continuity_bias, continuity_timing, verify_kelvin
else:
    from circuits import simulate
    from resistance_ranges import KELVIN, KELVIN_SPI, PULL_VALUES, continuity_bias, continuity_timing, verify_kelvin


R_SHUNT = 300
ADC_FS = 2.048 / 4
CURRENT = (0.94e-3, 1.06e-3)
SHUNT_VALUES = (299.7, 300.3)
COMPARATOR_ERROR_V = 500e-6
THRESHOLD_RATIO = (0.0999, 0.1001)


def timing_deck(dut_ohm, current_a, shunt_ohm, ratio, offset, tau_s, dut_filter_s, shunt_filter_s):
    """An internal fixture closing into grounded small-signal current drive."""
    return f"""Candidate continuity, low-voltage internal fixture
Venable en 0 PULSE(0 1 100u 1u 1u 8m 20m)
Rstart en soft 1k
Cstart soft 0 {tau_s / 1000}
Gexc 0 src soft 0 {current_a}
Rshunt src dut {shunt_ohm}
Rdut dut 0 {dut_ohm}
Edut vdut 0 dut 0 1
Eshunt vshunt 0 src dut 1
Rf1 vdut vf1 1k
Rf2 vshunt vf2 1k
Cf1 vf1 0 {dut_filter_s / 1000}
Cf2 vf2 0 {shunt_filter_s / 1000}
Bactive active 0 V=V(vf2)>0.24 && V(vf2)<0.36 && V(vf1)-{ratio}*V(vf2)+{offset}<0
.control
tran 1u 3m
meas tran active_min min v(active) from=2m to=3m
meas tran active_max max v(active) from=2m to=3m
meas tran active_early find v(active) at=200u
meas tran shunt_2ms find v(vf2) at=2m
quit
.endc
.end
"""


def candidate_cases(exe):
    for resistance in (200, 400):
        rows = []
        for current, shunt, current_skew, g_dut, g_shunt, z_dut, z_shunt in product(
            CURRENT, SHUNT_VALUES, (-0.002, 0.002), (0.9995, 1.0005), (0.9995, 1.0005),
            (-25e-6, 25e-6), (-25e-6, 25e-6),
        ):
            dut_v = current * (1 + current_skew) * resistance
            shunt_v = current * shunt
            recovered = R_SHUNT * (dut_v * g_dut + z_dut) / (shunt_v * g_shunt + z_shunt)
            rows.append((recovered / resistance - 1, dut_v, shunt_v, dut_v + shunt_v))
        lo, hi = min(row[0] for row in rows), max(row[0] for row in rows)
        largest_diff = max(max(row[1:3]) for row in rows)
        max_drive_v = max(row[3] for row in rows)
        assert max(abs(lo), abs(hi)) < 0.005 and largest_diff < ADC_FS and max_drive_v < 4.75 - 0.9
        yield f"range_{resistance}_ohm", {
            "worst_error_percent": [100 * lo, 100 * hi],
            "largest_adc_differential_v": largest_diff, "max_current_source_output_v": max_drive_v,
        }

    corners = [ratio * shunt - offset / current for current, shunt, ratio, offset in product(
        CURRENT, SHUNT_VALUES, THRESHOLD_RATIO, (-COMPARATOR_ERROR_V, COMPARATOR_ERROR_V),
    )]
    assert min(corners) > 29.4 and max(corners) < 30.6
    yield "threshold_guard_band", {"threshold_ohm": [min(corners), max(corners)]}

    # Buffered H and L feed a gain-six subtraction stage centred on the same reference as the comparator.
    physical_thresholds = []
    resistor_scales = (0.9999, 1.0001)
    amp_offsets = (-5e-6, 5e-6)
    for r_h, r_ref, r_gnd, r_in, r_fb, e_amp, e_h, e_l, e_cmp, current, shunt in product(
        *([resistor_scales] * 5), amp_offsets, amp_offsets, amp_offsets, (-2e-3, 2e-3),
        CURRENT, SHUNT_VALUES,
    ):
        g_h, g_ref, g_gnd = 1 / (110e3 * r_h), 1 / (60e3 * r_ref), 1 / (11e3 * r_gnd)
        g_total = g_h + g_ref + g_gnd
        w_h, w_ref = g_h / g_total, g_ref / g_total
        gain = 6 * r_fb / r_in
        reference = 2.5
        offset = (1 + gain) * (reference * w_ref + e_amp + w_h * e_h) - gain * e_l - reference + e_cmp
        high_gain = (1 + gain) * w_h
        physical_thresholds.append((offset / current + high_gain * shunt) / (gain - high_gain))
    assert min(physical_thresholds) > 29.4 and max(physical_thresholds) < 30.6
    min_slope = 6 * 10 / 11 * min(CURRENT)
    output_at_400 = 2.5 + 6 * max(CURRENT) * ((400 + R_SHUNT) / 11 - 400)
    min_overdrive = min(min(physical_thresholds) - 29.4, 30.6 - max(physical_thresholds)) * min_slope
    yield "gain_six_threshold", {
        "threshold_ohm": [min(physical_thresholds), max(physical_thresholds)],
        "corners": len(physical_thresholds), "status": "OPEN",
        "output_at_400ohm_v": output_at_400, "lmp7300_min_recommended_input_v": 1.0,
        "guard_edge_overdrive_v": min_overdrive, "datasheet_timing_overdrive_v": 10e-3,
        "threshold_shift_ohm_per_1mv_hysteresis": 1e-3 / min_slope,
    }

    corners = product((29.4, 30.6, 200), CURRENT, SHUNT_VALUES, THRESHOLD_RATIO,
                      (-COMPARATOR_ERROR_V, COMPARATOR_ERROR_V), (50e-6, 250e-6),
                      (25e-6, 75e-6), (25e-6, 75e-6))
    timing_corners = 0
    measures = ("active_min", "active_max", "active_early", "shunt_2ms")
    for dut, *corner in corners:
        data = simulate(exe, timing_deck(dut, *corner), measures)
        expected = int(dut < 30)
        assert data["active_min"] == data["active_max"] == expected and data["active_early"] == 0
        assert 0.24 < data["shunt_2ms"] < 0.36
        timing_corners += 1
    # A saturated or disabled source must not enable the tone with a zero DUT voltage.
    for invalid_current in (0, 0.6e-3, 1.4e-3):
        deck = timing_deck(1e-3, invalid_current, R_SHUNT, 0.1, 0, 250e-6, 75e-6, 75e-6)
        data = simulate(exe, deck, measures)
        assert data["active_max"] == 0
    # Input and qualification allowances after the 2 ms analog blanking period.
    bounded_delay = 2e-3 + 100e-6 + 1e-3 + 1e-3
    assert bounded_delay <= 5e-3
    yield "ideal_comparator_startup_budget", {"analog_blanking_s": 2e-3,
                               "system_delay_budget_s": bounded_delay,
                               "timing_corners": timing_corners,
                               "invalid_current_corners": 3}


def ads1220_event_cases():
    """Timing budget measured from a settled mode's DUT change, including arbitrary ADC phase."""
    clock_hz = 4.096e6 * 0.98
    conversion_s = 2130 / clock_hz + 25e-6
    slot_s = conversion_s + 48 / 1e6 + 100e-6
    pair_budget_s = 6 * slot_s  # Discard up to one partial pair, then require two full pairs.
    dispatch_s = 100e-6
    settle_budget_s = 5e-3 - pair_budget_s - dispatch_s
    # For decisions at 29.4 and 30.6 ohm, the analog residual and the DC error
    # budget must stay below the 0.6 ohm distance to the nominal threshold.
    decision_error_ohm = (0.3e-3 / min(CURRENT) + 30.6 * 0.002) / 0.998 + 30.6 * 0.005
    assert decision_error_ohm < 0.6
    for change, dut_delta_v, shunt_initial_error in (
        ("400_to_29p4", 0.4, 0.0), ("short_to_30p6", 0.033, 0.0),
        ("open_to_29p4", 5.25, 1.0),
    ):
        for cap_tau_us, idac_tau_us in ((25, 50), (50, 50), (75, 50), (25, 250)):
            # Bound DUT residual to 0.3 mV. To leave 0.2% for sample skew,
            # allocate half of the shunt error to the source and half to its filter.
            dut_settle_s = cap_tau_us * 1e-6 * log(dut_delta_v / 0.3e-3)
            shunt_settle_s = ((cap_tau_us + idac_tau_us) * 1e-6 * log(2000)
                              if shunt_initial_error else 0.0)
            settle_s = max(dut_settle_s, shunt_settle_s)
            yield {
                "dut_change": change, "filter_tau_us": cap_tau_us, "idac_recovery_tau_us": idac_tau_us,
                "max_conversion_s": conversion_s, "worst_phase_pair_budget_s": pair_budget_s,
                "analog_settling_budget_s": settle_budget_s, "estimated_analog_settle_s": settle_s,
                "classification_error_bound_ohm": decision_error_ohm,
                "bounded_delay_s": settle_s + pair_budget_s + dispatch_s, "within_5ms": settle_s <= settle_budget_s,
            }


def kelvin_open_bias_cases(pull):
    """Legacy six-slot screen for the selected pulls, without added leakage."""
    max_cap_f = 1.05e-9
    max_bias_ohm = pull * 1.01
    # The measured ratio can't distinguish disconnected sense wires by itself.
    # Check the voltage after a fault with valid force current retained.
    positive_cutoff = 30.6 * max(CURRENT)
    negative_cutoff = -0.5e-3
    conversion_s = 2130 / (4.096e6 * 0.98) + 25e-6
    digital_budget_s = 6 * (conversion_s + 48e-6 + 100e-6) + 100e-6
    for name, target, start, cutoff, resistance in (
        ("sense_p_open", 4.75, 0, positive_cutoff, max_bias_ohm),
        ("sense_n_open", -3.135 + positive_cutoff, positive_cutoff, negative_cutoff, max_bias_ohm),
        ("both_sense_open", 4.75 - 3.465, 0, positive_cutoff, 2 * max_bias_ohm),
    ):
        settling_s = resistance * max_cap_f * log(abs((target - start) / (target - cutoff)))
        yield {"fault": name, "target_differential_v": target, "analog_detection_s": settling_s,
               "bounded_delay_s": settling_s + digital_budget_s}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ngspice", default=which("ngspice"))
    parser.add_argument("--json", type=Path)
    parser.add_argument("--kelvin", type=Path, default=KELVIN)
    parser.add_argument("--kelvin-spi", type=Path, default=KELVIN_SPI)
    parser.add_argument("--pull", choices=PULL_VALUES,
                        help="model this R4/R5 value independently of the checked native values")
    options = parser.parse_args()
    if not options.ngspice:
        parser.error("ngspice is required")
    native_pull = verify_kelvin(options.kelvin)
    if verify_kelvin(options.kelvin_spi) != native_pull:
        raise ValueError("Kelvin exports disagree on native R4/R5")
    pull = PULL_VALUES[options.pull or native_pull]
    cases = dict(candidate_cases(options.ngspice))
    events = list(ads1220_event_cases())
    assert all(row["within_5ms"] for row in events if row["dut_change"] != "open_to_29p4")
    assert {row["within_5ms"] for row in events if row["dut_change"] == "open_to_29p4"} == {True, False}
    kelvin_open = list(kelvin_open_bias_cases(pull))
    assert all(row["bounded_delay_s"] < 5e-3 for row in kelvin_open)
    payload = json.dumps({
        "native_R4_R5": native_pull, "modeled_R4_R5_ohm": pull,
        "candidate": cases, "historical_ads1220_six_slot_dut_change": events,
        "legacy_six_slot_kelvin_open_bias_no_added_leakage": kelvin_open,
        "kelvin_alternating_timing": continuity_timing(pull),
        "kelvin_continuity_pull_bias": continuity_bias(pull),
    }, indent=2) + "\n"
    if options.json:
        options.json.write_text(payload)
    else:
        print(payload, end="")


if __name__ == "__main__":
    main()
