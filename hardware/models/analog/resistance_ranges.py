#!/usr/bin/env python3
"""ADS1220 Kelvin range and calibrated passive-divider overlap from native XML."""
import argparse
from itertools import product
import json
import math
from pathlib import Path
from xml.etree import ElementTree

if __package__:
    from .model import dmm_dc
else:
    from model import dmm_dc

ROOT = Path(__file__).resolve().parents[3]
KELVIN_ROOT = ROOT / "hardware/analog-module/dmm-kelvin"
KELVIN = KELVIN_ROOT / "dmm-low-r-candidate/output/bom/bom.xml"
KELVIN_SPI = KELVIN_ROOT / "dmm-low-r-spi/output/bom/bom.xml"
PASSIVE = ROOT / "hardware/analog-module/fabbit_analog/output/bom/bom.xml"
CURRENT_UA = (1000, 500, 250, 100, 50, 10)
GAINS = (4, 2, 1)
SHUNT = 300.0
PULL = 4.7e6
PULL_VALUES = {"2.2M": 2.2e6, "4.7M": PULL, "10M": 10e6}
SENSE = 100.0
SENSE_BIAS_TOP = 33_200
SENSE_BIAS_BOTTOM = 64_900
SENSE_BIAS_DRIFT = 0.0035
HELD_AVDD = "KELVIN_HELD_AVDD"
HELD_BIAS_TOP = 95_300
HELD_BIAS_BOTTOM = 4_020
HELD_PULL_N = 22_100
HELD_SENSE_N = 13.0
HELD_ADC_SERIES = 200.0
HELD_CAP_P = 470e-12
HELD_CAP_N = 15e-9
VREF_MIN = 2.045
PASSIVE_R = 9_989_000.0
PASSIVE_SPAN_V = dmm_dc(2.5)["differential_v"] - dmm_dc(0)["differential_v"]
# TI SBAS501D tables 7-1 and 7-3, 20 SPS, AVDD = 3.3 V. Typical only.
BYPASS_NOISE_RMS_UV = {1: 3.89, 2: 1.85, 4: 1.26}
PASSIVE_NOISE_RMS_UV = 0.35


def verify_xml(path, nets, components):
    xml = ElementTree.parse(path)
    actual_nets = {net.get("name"): {f"{n.get('ref')}.{n.get('pin')}" for n in net.findall("node")}
                   for net in xml.findall("./nets/net")}
    for name, endpoints in nets.items():
        if not set(endpoints) <= actual_nets.get(name, set()):
            raise ValueError(f"{path.name}: incorrect pin connectivity at {name}")
    values = {c.get("ref"): c.findtext("value") for c in xml.findall("./components/comp")}
    for ref, expected in components.items():
        if (values.get(ref) or "").split()[:1] != [expected]:
            raise ValueError(f"{path.name}: {ref} value differs from {expected}")


def sense_bias(avdd, dvdd, derived=False, top=1., bottom=1., held=False):
    """Return negative sense-bias voltage and added Thévenin resistance."""
    if not derived:
        return dvdd, 0.
    upper = (HELD_BIAS_TOP if held else SENSE_BIAS_TOP) * top
    lower = (HELD_BIAS_BOTTOM if held else SENSE_BIAS_BOTTOM) * bottom
    return avdd * lower / (upper + lower), upper * lower / (upper + lower)


def sense_bias_corners(avdd, derived, held=False):
    if derived:
        scales = (1 - SENSE_BIAS_DRIFT, 1 + SENSE_BIAS_DRIFT)
        return [sense_bias(avdd, 0., True, top, bottom, held) for top, bottom in product(scales, repeat=2)]
    return [sense_bias(avdd, dvdd) for dvdd in (3.135, 3.465)]


def kelvin(dut, current, shunt=SHUNT, v5=5.0, v33=3.3, pull_p=PULL, pull_n=PULL,
           force_p=0, force_n=0, *, sense_n=SENSE):
    """Closed K1/K2, four separate wires that meet at the two terminals of the DUT."""
    low_return = 1 / (1 + force_n / (pull_n + sense_n))
    end_n_offset = low_return * force_n * v33 / (pull_n + sense_n)
    end_n_r = low_return * force_n
    dut_current = (current * (pull_p + SENSE) + v5 - end_n_offset) / (
        pull_p + SENSE + dut + end_n_r)
    lo = end_n_offset + end_n_r * dut_current
    hi = lo + dut * dut_current
    p = hi + SENSE * (v5 - hi) / (pull_p + SENSE)
    n = lo + sense_n * (v33 - lo) / (pull_n + sense_n)
    return {"AIN2": p, "AIN3": n, "dut_diff": p - n, "shunt_diff": current * shunt,
            "idac_pin_v": hi + current * (force_p + shunt), "dut_current_a": dut_current}


def corrected_resistance(m, v5=5.0, v33=3.3, pull_p=PULL, pull_n=PULL, shunt=SHUNT, *,
                         sense_n=SENSE):
    """Use absolute AIN2/AIN3 reads and calibrated pull/rail impedances."""
    ip = (v5 - m["AIN2"]) / pull_p
    in_ = (v33 - m["AIN3"]) / pull_n
    return (m["dut_diff"] - SENSE * ip + sense_n * in_) / (m["shunt_diff"] / shunt + ip)


def near_zero_corrected_resistance(diff, current, pull, v5=5.0, v33=3.3, *, pull_n=None,
                                   sense_n=SENSE):
    """Fast low-R estimator with cached rails and FORCE_N≈0 V."""
    pull_n = pull if pull_n is None else pull_n
    pull_plus_sense = pull + SENSE
    differential_offset = v5 * SENSE / pull_plus_sense - v33 * sense_n / (pull_n + sense_n)
    dut_v = (diff - differential_offset) * pull_plus_sense / pull
    return dut_v / (current + (v5 - dut_v) / pull_plus_sense)


def continuity_bias(pull, derived=False, held=False):
    """Keep pull-network errors separate from gain, shunt and conversion errors."""
    errors = {"uncorrected_ohm": [], "nominal_pull_and_cached_rails_corrected_ohm": [],
              "nominal_pull_and_actual_rails_corrected_ohm": []}
    diffs = []
    rails = [(avdd, *bias) for avdd in (4.75, 5.25)
             for bias in sense_bias_corners(avdd, derived, held)]
    sense_n = HELD_SENSE_N if held else SENSE
    pull_n = HELD_PULL_N if held else pull
    nominal_bias, nominal_series = sense_bias(5., 3.3, derived, held=held)
    cached_bias = nominal_bias if held else 3.3
    nominal_pull_n = pull_n + nominal_series if held else pull
    for r, scale, (v5, v33, series), rp, rn, f in product(
            (29.4, 30.6), (0.94, 1.06), rails,
            (0.99 * pull, 1.01 * pull), (0.99 * pull_n, 1.01 * pull_n), (0, 10)):
        current = scale * 1e-3
        m = kelvin(r, current, v5=v5, v33=v33, pull_p=rp, pull_n=rn + series,
                   force_n=f, sense_n=sense_n)
        diff = m["dut_diff"]
        diffs.append(diff)
        errors["uncorrected_ohm"].append(diff / current - r)
        errors["nominal_pull_and_cached_rails_corrected_ohm"].append(
            near_zero_corrected_resistance(diff, current, pull, 5., cached_bias,
                                           pull_n=nominal_pull_n, sense_n=sense_n) - r)
        errors["nominal_pull_and_actual_rails_corrected_ohm"].append(
            near_zero_corrected_resistance(diff, current, pull, v5, v33,
                                           pull_n=nominal_pull_n,
                                           sense_n=sense_n) - r)
    return {"maximum_differential_at_29p4_or_30p6_V": max(diffs),
            **{name: [min(values), max(values)] for name, values in errors.items()}}


def search(predicate, low, high, increasing=False):
    """Find the pass/fail boundary for a monotonic predicate on this interval."""
    for _ in range(58):
        mid = (low + high) / 2
        if predicate(mid) != increasing:
            low = mid
        else:
            high = mid
    return high if increasing else low


def max_kelvin(current_ua, dut_gain, shunt_gain, reference, compliance_margin=0, pull=PULL,
               derived=False, held=False):
    rails = [(avdd, *bias) for avdd in (4.75, 5.25)
             for bias in sense_bias_corners(avdd, derived, held)]
    pull_n = HELD_PULL_N if held else pull
    sense_n = HELD_SENSE_N if held else SENSE
    corners = list(product((0.94, 1.06), (299.7, 300.3), rails,
                           (0.99 * pull, 1.01 * pull),
                           (0.99 * pull_n, 1.01 * pull_n), (0, 10), (0, 10)))
    def fits(r):
        for scale, shunt, (v5, v33, series), rp, rn, rfp, rfn in corners:
            result = kelvin(r, current_ua * 1e-6 * scale, shunt, v5, v33, rp, rn + series,
                            rfp, rfn, sense_n=sense_n)
            usable_fs = 0.9 * (v5 if reference == "avdd" else VREF_MIN)
            if (abs(result["dut_diff"]) > usable_fs / dut_gain
                    or result["shunt_diff"] > usable_fs / shunt_gain
                    or result["idac_pin_v"] > v5 - 0.9 - compliance_margin
                    or min(result["AIN2"], result["AIN3"]) < -0.1):
                return False
        return True

    return search(fits, 0, 1e6)


def passive_dv(dut):
    """ADC voltage movement relative to a calibrated short."""
    return PASSIVE_SPAN_V * dut / (PASSIVE_R + dut)


def passive_min(error_v, tolerance):
    """Minimum resistance with enough incremental ADC swing for requested relative error."""
    peak = PASSIVE_R / math.sqrt(1 + tolerance)
    def fits(r):
        return passive_dv(r * (1 + tolerance)) - passive_dv(r) >= error_v
    return search(fits, 0, peak, increasing=True) if fits(peak) else None


def kelvin_at(dut, current_ua, gd, gs, reference="internal", pull=PULL, derived=False, held=False):
    current = current_ua * 1e-6
    bias, series = sense_bias(5., 3.3, derived, held=held)
    pull_n = (HELD_PULL_N if held else pull) + series
    sense_n = HELD_SENSE_N if held else SENSE
    read = kelvin(dut, current, v33=bias, pull_p=pull, pull_n=pull_n, sense_n=sense_n)
    ratio = SHUNT * read["dut_diff"] / read["shunt_diff"]
    # First-order propagation. ADC input currents, calibration and timing are external budgets.
    rms_rel = math.hypot(BYPASS_NOISE_RMS_UV[gd] * 1e-6 / read["dut_diff"],
                         BYPASS_NOISE_RMS_UV[gs] * 1e-6 / read["shunt_diff"])
    offset_coeff = 1 / read["dut_diff"] + 1 / read["shunt_diff"]
    result = {"dut_ohm": dut, "current_ua": current_ua, "dut_gain": gd, "shunt_gain": gs,
            "reference": reference,
            "nominal_dut_diff_v": read["dut_diff"], "nominal_shunt_diff_v": read["shunt_diff"],
            "uncorrected_pull_bias_percent": 100 * (ratio / dut - 1),
            "corrected_ideal_ohm": corrected_resistance(read, v33=bias, pull_p=pull, pull_n=pull_n,
                                                       sense_n=sense_n),
            "typical_adc_noise_rms_percent": rms_rel * 100,
            "uncalibrated_25uV_per_read_worst_percent": 25e-6 * offset_coeff * 100,
            "calibrated_5uV_per_read_worst_percent": 5e-6 * offset_coeff * 100,
            "equivalent_10nA_residual_current_percent": 100 * 10e-9 / current}
    if reference == "avdd":
        result["adc_quantization_step_uV"] = {"dut": 5e6 / gd / 2**23, "shunt": 5e6 / gs / 2**23}
        result["hypothetical_noise_rms_percent_if_code_noise_is_constant"] = rms_rel * 100 * 5 / 2.048
        result["rail_change_mV_for_0p1pct_ratio_error_at_AVDDmin"] = 4.75
    return result


def sense_diagnostics(pull, derived=False, held=False):
    """Nominal DC illustration only. Use absolute codes as well as DUT differential."""
    bias, series = sense_bias(5., 3.3, derived, held=held)
    good = kelvin(100_000, 10e-6, v33=bias, pull_p=pull,
                  pull_n=(HELD_PULL_N if held else pull) + series,
                  sense_n=HELD_SENSE_N if held else SENSE)
    result = {}
    for state, p, n in (
        ("both_closed", good["AIN2"], good["AIN3"]),
        ("positive_open", 5.0, good["AIN3"]),
        ("negative_open", good["AIN2"], bias),
        ("both_open", 5.0, bias),
    ):
        diff = p - n
        result[state] = {"AIN2_V": p, "AIN3_V": n, "diff_V": diff,
                         "differential_only_inside_positive_gain1_range": 0 <= diff < VREF_MIN,
                         "both_absolute_codes_inside_gain1_range": max(p, n) < VREF_MIN,
                         "avdd_absolute_guard_pass_nominal": p <= 5.0 - 0.8 and n <= 0.020}
    return result


def held_open_delay(pull, leak_a, cutoff, initial):
    """Approximate the open cable capacitance at the filter nodes and solve the two poles."""
    rp = 1.01 * pull
    corners = sense_bias_corners(4.75, True, held=True)
    rn = 1.01 * HELD_PULL_N + max(series for _, series in corners)
    cp, cn, cm = HELD_CAP_P * 1.05 + 100e-12, HELD_CAP_N * 1.05 + 100e-12, 760e-12
    target_p = 4.75 - rp * leak_a
    target_n = max(bias for bias, _ in corners) + rn * leak_a
    target = target_p - target_n
    if target <= cutoff:
        return None
    determinant = cp * cn + (cp + cn) * cm
    trace = ((cn + cm) / rp + (cp + cm) / rn) / determinant
    poles_product = 1 / (determinant * rp * rn)
    fast = (trace + math.sqrt(trace**2 - 4 * poles_product)) / 2
    slow = poles_product / fast
    gradient = (cn * target_p / rp - cp * (initial + target_n) / rn) / determinant
    slow_weight = (gradient + fast * (initial - target)) / (fast - slow)
    fast_weight = initial - target - slow_weight

    def crosses(seconds):
        return (target + slow_weight * math.exp(-slow * seconds) +
                fast_weight * math.exp(-fast * seconds)) >= cutoff

    return search(crosses, 0., 100. / slow, increasing=True)


def continuity_timing(pull, derived=False, held=False):
    """Conditional bound for alternating conversion slots after physical settling."""
    min_clock = 4.096e6 * 0.98
    # TI gives 2072 clocks between settled DRDY edges and 114 clocks first
    # start delay for START/SYNC. WREG also restarts the filter, but its maximum
    # restart delay is not specified. Treat 2187 as a provisional allocation.
    conversion = (2072 + 114 + 1) / min_clock
    dispatch = 100e-6
    max_cap_f = 1.05e-9
    if held:
        # Bound the closed-path passive time constant using the sum of the
        # endpoint resistances and trace of the two-node capacitance matrix.
        closed_rc = (30.6 + 2 * 10 + SENSE + HELD_SENSE_N) * (
            1.05 * (HELD_CAP_P + HELD_CAP_N) + 200e-12 + 2 * 760e-12)
    else:
        closed_rc = (30.6 + 2 * 10 + 2 * SENSE) * max_cap_f
    recovery_tau = 250e-6
    idac_settle = recovery_tau * math.log(2000)
    # Conservative series addition of the modeled current settling and ADC
    # differential capacitor settling from a full supply step.
    closed_loss_of_compliance_settle = idac_settle + closed_rc * math.log(5.25 / 0.0003)
    minimum_current = 0.94e-3
    adc_noise = 8.77e-6  # Typical, gain 4 / bypass, turbo 2000 SPS, table 7-7.
    resistance_noise = math.hypot(adc_noise / minimum_current,
                                  30.6 * adc_noise / (minimum_current * 299.7 * math.sqrt(2)))
    decision_error = (0.3e-3 / minimum_current + 30.6 * 0.002) / 0.998 + 30.6 * 0.005
    rows = []
    for spi_mhz, host_us in product((4, 6), (10, 20)):
        slot = conversion + 48 / (spi_mhz * 1e6) + host_us * 1e-6
        digital = 5 * slot + dispatch
        available = 0.005 - digital
        # Both disconnected: worst low rail difference, worst opposing input /
        # surface leakage, largest assumed C and pulls. Nominal pull-only RC.
        cutoff = 0.0335
        initial = -0.0005
        pull_max = 1.01 * pull
        if held:
            def misses(leak_a):
                delay = held_open_delay(pull, leak_a, cutoff, initial)
                return delay is None or delay > available

            leak_limit = None if misses(0.) else search(misses, 0., 1e-6, increasing=True)
            open_delays = {leak_na: None if delay is None else digital + delay
                           for leak_na in (0, 10, 25, 50, 100)
                           for delay in (held_open_delay(pull, leak_na * 1e-9, cutoff, initial),)}
        else:
            bias_corners = sense_bias_corners(4.75, derived)
            maximum_resistance = 2 * pull_max + max(series for _, series in bias_corners)
            min_rail_delta = 4.75 - max(bias for bias, _ in bias_corners)
            tau_open = maximum_resistance * max_cap_f
            target_required = cutoff + (cutoff - initial) / math.expm1(available / tau_open)
            leak_limit = (min_rail_delta - target_required) / maximum_resistance
            open_delays = {}
            for leak_na in (0, 10, 25, 50, 100):
                target = min_rail_delta - maximum_resistance * leak_na * 1e-9
                open_delays[leak_na] = (digital + tau_open * math.log((target - initial) / (target - cutoff))
                                       if target > cutoff else None)
        rows.append({"spi_MHz": spi_mhz, "host_budget_us": host_us, "slot_s": slot,
                     "five_slots_and_dispatch_s": digital,
                     "open_to_29p4_with_250us_recovery_tau_s": digital + closed_loss_of_compliance_settle,
                     "max_modeled_IDAC_recovery_tau_us_for_5ms": (
                         available - closed_rc * math.log(5.25 / 0.0003)) * 1e6 / math.log(2000),
                     "double_sense_open_delay_s_by_adverse_leak_nA_per_input": open_delays,
                     "double_sense_open_leak_nA_per_input_limit_for_5ms": (
                         None if leak_limit is None else leak_limit * 1e9)})
    return {"mode": "continuous alternating SHUNT DUT SHUNT, fixed VREF and IDAC",
            "conversion_allocation_s": conversion, "native_closed_RC_s": closed_rc,
            "assumed_IDAC_recovery_tau_s": recovery_tau,
            "remaining_margin_ohm_before_noise": 0.6 - decision_error,
            "typical_3sigma_bracket_noise_ohm": 3 * resistance_noise,
            "budget_scenarios": rows,
            "qualification": ("Held filter timing lumps probe capacitance at the sense nodes. " if held else "") +
                             "No published bounds for IDAC recovery, WREG restart or host latency."}


def kelvin_signal_nets(split, derived=False, held=False):
    """The two DPST and four SPST revisions expose the same J1 signals."""
    nets = {
        "/SHUNT_H": ("R1.1", "U1.11"), "/SHUNT_L": ("R1.2", "U1.10", "K1.1" if split else "K1.3"),
        "/AIN2_P": ("R2.2", "R4.1", "C3.1", "U1.7"), "/AIN3_N": ("R3.2", "R5.1", "C3.2", "U1.6"),
        "/KELVIN_P": ("K2.1" if split else "K2.3", "R2.1"), "/KELVIN_N": ("K5.1" if split else "K2.5", "R3.1"),
        "/FORCE_P": ("J1.1", "K1.4"), "/FORCE_N": ("J1.4", "K4.1" if split else "K1.5"),
        "/SENSE_P": ("J1.2", "K2.4"), "/SENSE_N": ("J1.3", "K5.4" if split else "K2.6"),
        "+5V": ("U1.12", "R4.2"), "+3V3": ("U1.13", "R5.2"), "GND": ("U1.5", "K4.4" if split else "K1.6"),
    }
    if derived:
        nets["+3V3"] = ("U1.13",)
        nets["+5V"] += ("R13.1",)
        nets["GND"] += ("R14.2",)
        nets["/SENSE_N_BIAS"] = ("R5.2", "R13.2", "R14.1")
    if held:
        nets[HELD_AVDD] = nets.pop("+5V") + ("C1.1", "R101.1")
        nets["+5V"] = ("J2.2", "R133.1")
        nets["/AIN2_P"] = ("R2.2", "R4.1", "C3.1", "R156.1")
        nets["/AIN3_N"] = ("R3.2", "R5.1", "C124.1", "R157.1")
        nets["KELVIN_ADC_AIN2"] = ("R156.2", "U1.7")
        nets["KELVIN_ADC_AIN3"] = ("R157.2", "U1.6")
        nets["GND"] += ("C3.2", "C124.2")
    return nets


def has_derived_sense_bias(path, refs):
    present = {"R13", "R14"}.intersection(refs)
    if len(present) == 1:
        raise ValueError(f"{path}: incomplete analog-derived Kelvin sense bias")
    return bool(present)


def has_held_sense(path, refs):
    required = {"C124", "R156", "R157"}
    present = required.intersection(refs)
    if present and present != required:
        raise ValueError(f"{path}: incomplete split Kelvin sense filter")
    return bool(present)


def kelvin_tap_nets(nets, fast):
    """Account for the six Kelvin signals exported from the root to the fast analog leaf."""
    taps = {"/SHUNT_H", "/SHUNT_L", "/AIN2_P", "/AIN3_N", "/COIL_ALLOW", "/IDAC2_COIL_GATE"}
    return {name[1:] if fast and name in taps else name: pins for name, pins in nets.items()}


def verify_kelvin(path):
    components = ElementTree.parse(path).findall("./components/comp")
    native_parts = {c.get("ref"): c.findtext("value").split()[0] for c in components}
    native_pull = native_parts.get("R4")
    split = "K4" in native_parts
    fast = "Q102" in native_parts
    derived = has_derived_sense_bias(path, native_parts)
    held = has_held_sense(path, native_parts)
    if native_pull not in PULL_VALUES or native_parts.get("R5") != ("22.1k" if held else native_pull):
        raise ValueError(f"{path}: unsupported native R4/R5 network")
    if held and not (split and fast and derived):
        raise ValueError(f"{path}: held Kelvin sense filter requires fast continuity and derived bias")
    dividers = ({"R13": "95.3k", "R14": "4.02k"} if held else
                {"R13": "33.2k", "R14": "64.9k"} if derived else {})
    filters = {"C124": "15nF", "R156": "200R", "R157": "200R"} if held else {}
    for c in components:
        if c.get("ref") in dividers.keys() | filters.keys() and c.find("property[@name='dnp']") is not None:
            raise ValueError(f"{path}: {c.get('ref')} is required for the Kelvin sense network")
    verify_xml(path, kelvin_tap_nets(kelvin_signal_nets(split, derived, held), fast), {
        "R1": "300R", "R2": "100R", "R3": "13.0R" if held else "100R",
        "R4": native_pull, "R5": "22.1k" if held else native_pull,
        "C3": "470pF" if fast else "1nF", "U1": "ADS1220IPWR", **dividers, **filters})
    return native_pull


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kelvin", type=Path, default=KELVIN)
    parser.add_argument("--kelvin-spi", type=Path, default=KELVIN_SPI)
    parser.add_argument("--passive", type=Path, default=PASSIVE)
    parser.add_argument("--pull", choices=PULL_VALUES,
                        help="model this R4 value independently of the checked native values; "
                             "legacy symmetric filters also set R5")
    args = parser.parse_args()
    native = {str(path): verify_kelvin(path) for path in (args.kelvin, args.kelvin_spi)}
    if len(set(native.values())) != 1:
        raise ValueError(f"Kelvin exports disagree on native R4/R5: {native}")
    native_pull = native[str(args.kelvin)]
    pull = PULL_VALUES[args.pull or native_pull]
    references = {path: {c.get("ref") for c in ElementTree.parse(path).findall("./components/comp")}
                  for path in (args.kelvin, args.kelvin_spi)}
    derived = has_derived_sense_bias(args.kelvin, references[args.kelvin])
    held = has_held_sense(args.kelvin, references[args.kelvin])
    if held != has_held_sense(args.kelvin_spi, references[args.kelvin_spi]):
        raise ValueError("Kelvin exports disagree on the split sense filter")
    sense = {"pull": pull, "derived": derived, "held": held}
    passive_path = "/Multimeter voltage and high R/"
    verify_xml(args.passive, {
        "DMM_INPUT_RAW": ("K606.4", "R1001.1"),
        passive_path + "DMM_AIN0": ("U1001.11", "R1003.2", "R1010.1", "R1012.1"),
        passive_path + "DMM_AIN1": ("U1001.10", "R1004.2", "R1011.1", "R1013.1"),
    }, {"R1001": "4.87M", "R1014": "4.87M", "R1002": "249k", "R1003": "39.2k",
        "R1004": "39.2k", "R1010": "2.00k", "R1011": "2.00k", "R1012": "2.10k",
        "R1013": "2.10k", "U1001": "ADS1220IPWR"})
    rows = {reference: [{"current_ua": i, "dut_gain": gd, "shunt_gain": gs,
                        "max_ohm": max_kelvin(i, gd, gs, reference, **sense)}
                       for i, gd, gs in product(CURRENT_UA, GAINS, GAINS)]
            for reference in ("internal", "avdd")}
    maxima = {reference: max(r["max_ohm"] for r in estimates) for reference, estimates in rows.items()}
    derated_avdd = max_kelvin(10, 1, 4, "avdd", compliance_margin=0.2, **sense)
    residuals = {reference: passive_dv(last * 1.01) - passive_dv(last)
                 for reference, last in maxima.items()}
    result = {
        **({"native_R4": native_pull, "native_R5": "22.1k",
            "modeled_R4_ohm": pull, "modeled_R5_ohm": HELD_PULL_N} if held else
           {"native_R4_R5": native_pull, "modeled_R4_R5_ohm": pull}),
        "native_kelvin_exports": [str(path.relative_to(ROOT) if path.is_relative_to(ROOT) else path)
                                  for path in (args.kelvin, args.kelvin_spi)],
        "sense_negative_bias_source": ("held AVDD divider" if held else
                                       "AVDD divider" if derived else "DVDD"),
        "kelvin_90pct_adc_deck": rows,
        "kelvin_avdd_10uA_200mV_compliance_reserve_ohm": derated_avdd,
        "passive_residual_uV_at_1pct_for_derated_kelvin_limit": (
            passive_dv(derated_avdd * 1.01) - passive_dv(derated_avdd)) * 1e6,
        "kelvin_examples": [kelvin_at(*settings, **sense) for settings in (
            (400, 1000, 4, 4), (1600, 1000, 1, 4), (10_000, 100, 1, 4),
            (30_000, 50, 1, 4), (100_000, 10, 1, 4), (maxima["internal"], 10, 1, 4),
            (250_000, 10, 1, 4, "avdd"), (maxima["avdd"], 10, 1, 4, "avdd"))],
        "sense_open_diagnostics": sense_diagnostics(**sense),
        "continuity_timing": continuity_timing(**sense),
        "continuity_pull_bias": continuity_bias(**sense),
        "passive_signal_movement_uV": {r: passive_dv(r) * 1e6 for r in (400, 1e3, 1e4, 1e5, 2e7)},
        "lowest_passive_ohm_by_relative_tolerance_and_total_ADC_residual_uV": {
            tolerance: {e: passive_min(e * 1e-6, tolerance)
                        for e in (0.10, 0.25, 0.35, 0.45, 0.50, 1.0, 3.53)}
            for tolerance in (0.005, 0.01, 0.02, 0.05)},
        "kelvin_to_passive_overlap_requires_ADC_residual_uV_at_1pct": {
            reference: value * 1e6 for reference, value in residuals.items()},
        "passive_typical_noise_rms_uV_at_20SPS": PASSIVE_NOISE_RMS_UV,
        "passive_independent_reads_for_3sigma_white_noise_only": {
            reference: math.ceil((3 * PASSIVE_NOISE_RMS_UV * 1e-6 / value) ** 2)
            for reference, value in residuals.items()},
        "passive_3sigma_white_uV_with_64_reads_each_short_and_DUT": (
            3 * PASSIVE_NOISE_RMS_UV * math.sqrt(2 / 64)),
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
