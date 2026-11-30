"""Analytical limits and CCM loop sweep for the staged 12 V generator boost."""

from cmath import phase
from dataclasses import asdict, dataclass
from itertools import product
from math import degrees, log10, pi, sqrt
import json

if __package__:
    from .generator_negative import screen as negative_screen
else:
    from generator_negative import screen as negative_screen


LOAD_LIMIT_A = 0.39
RAW_CAP_MAX_F = 97e-6
SWITCHED_INPUT_CAP_MAX_F = 30e-6
BOOST_SS_MIN_F = .32e-6
BOOST_SS_MAX_F = .60e-6
SENSE_OHMS = .033
SLOPE_OHMS = 680
BOOST_NOMINAL_V = 12.0
BOOST_CONVERSION_EFFICIENCY = .82
EFUSE_ON_RESISTANCE = .045
BATTERY_EMF_V = 4.10
BATTERY_PATH_OHMS = .150
BATTERY_MAX_A = 2.65
BATTERY_POWER_RESERVE_W = .25
RAW_START_INCREMENT_BUDGET_W = 3.445590589891167 - BATTERY_POWER_RESERVE_W

# Prior branch loads include the analog generator, D/A electronics, FPGA/UI,
# LCD and idle MEZZ, with ADC and PLL in power-down.
BATTERY_SINE_AUX_W = 2.2021227434992494
BATTERY_SQUARE_AUX_W = 2.5255227434992493
BATTERY_OTHER_W = 4.840855186701595


@dataclass(frozen=True)
class Loop:
    crossover_hz: float
    phase_margin_deg: float
    gain_margin_db: float
    right_half_plane_zero_hz: float
    crossover_to_zero: float


def loop(vin, vout, io, l, c, esr, fsw, gm, rs, isl, rc, cc, ch):
    """SNVA824 equations 44–60, with a conduction-drop allowance."""
    d_off = (vin - .10) / (vout + .56)
    load = vout / io
    gain = .142 * load * d_off / (2 * rs)
    whalf = pi * fsw
    wrhp = load * d_off**2 / l
    inverse_quality = pi * (d_off * (1 + (.04 + isl * SLOPE_OHMS) * fsw * l / (vin * rs)) - .5)
    assert inverse_quality > 0
    crossover = None
    for n in range(70, 660):
        f = 10**(n / 100)
        s = 2j * pi * f
        mod = gain * (1 + s*c*esr) * (1 - s/wrhp)
        mod /= (1 + s*c*load/2) * (1 + s*inverse_quality/whalf + (s/whalf)**2)
        amp = gm / (vout * (1/(rc + 1/(s*cc)) + s*ch + 1e-7))
        value = mod * amp
        angle = degrees(phase(value))
        if abs(value) < 1 and crossover is None:
            crossover = (f, 180 + angle)
        if crossover is not None and angle > 0:
            return Loop(*crossover, -20*log10(abs(value)), wrhp/(2*pi), crossover[0]*2*pi/wrhp)
    raise ValueError("Crossover or phase crossing outside sweep range")


def rail_power(vsys, output_w):
    """VSYS power required by the boost plus the upstream eFuse loss."""
    needed_w = output_w / BOOST_CONVERSION_EFFICIENCY
    i = 2 * needed_w / (vsys + sqrt(vsys**2 - 4 * EFUSE_ON_RESISTANCE * needed_w))
    return needed_w + EFUSE_ON_RESISTANCE * i*i, i


def screen():
    # Scale the electrical table at 6.65 kΩ to 6.49 kΩ using Eq. 5.
    # Widen for resistor drift and MOSFET leakage. The high setting is the
    # parallel 6.49 kΩ and 2.21 kΩ path (1.649 kΩ nominal).
    ilim_low_a = (.430, .596)
    ilim_high_a = (1.77, 2.25)
    vsys_at_max_a = BATTERY_EMF_V - BATTERY_PATH_OHMS * BATTERY_MAX_A
    admissible_w = vsys_at_max_a * BATTERY_MAX_A - BATTERY_POWER_RESERVE_W

    # dVdt Equation 4, charge-current ratio and C0G tolerance screen. The
    # specified eFuse current limit is separate from the programmed slew rate.
    precharge_slew = (2000/6460) * (3.82/2.21)
    precharge_a = (RAW_CAP_MAX_F + SWITCHED_INPUT_CAP_MAX_F) * precharge_slew * 1000 + .005
    ss_v_per_ms = (1 + 11 * 1.0035/.9965) * 11e-6 / BOOST_SS_MIN_F * 1e-3
    raw_max_v = 1.01 * (1 + 11 * 1.0035/.9965)
    raw_min_v = .99 * (1 + 11 * .9965/1.0035)
    raw_output_a = RAW_CAP_MAX_F * ss_v_per_ms * 1000 + .002
    raw_input_a = rail_power(vsys_at_max_a, raw_max_v * raw_output_a)[1]
    precharge_current_power_w = 4.55 * ilim_low_a[1]
    assert precharge_a < ilim_low_a[0]
    assert raw_input_a < ilim_low_a[0]
    assert precharge_current_power_w < RAW_START_INCREMENT_BUDGET_W
    assert raw_min_v - LOAD_LIMIT_A * (.091 * 1.01 + 2*.032) > 11.6

    # Load switch opens on excessive current, so run mode must be established
    # before the load can approach the connector rating. Input ceiling is
    # preserved at nominal 3.55 V or higher if the source can furnish it.
    _, full_input_a = rail_power(3.55, raw_max_v * LOAD_LIMIT_A)
    assert full_input_a < ilim_high_a[0]
    full_duty = 1 - (3.55 - full_input_a * EFUSE_ON_RESISTANCE - .10) / (raw_max_v + .56)
    full_peak = full_input_a + 3.55 * full_duty /(2 * 12e-6 * .42e6)
    switch_lower = (.093 - full_duty * 37.5e-6 * SLOPE_OHMS * 1.01)/(SENSE_OHMS * 1.02)
    switch_upper = .107/(SENSE_OHMS * .98)
    assert full_peak < switch_lower
    assert switch_upper < 3.7  # Coilcraft 30% typical saturation point

    run = {}
    aux_input_power_available = admissible_w - BATTERY_OTHER_W * 1.2
    maximum_aux_input_current = aux_input_power_available / vsys_at_max_a
    converter_power_available = aux_input_power_available - EFUSE_ON_RESISTANCE * maximum_aux_input_current**2
    for waveform, aux_w in (("sine", BATTERY_SINE_AUX_W), ("square", BATTERY_SQUARE_AUX_W)):
        watts, amps = rail_power(vsys_at_max_a, aux_w * 1.2)
        total = BATTERY_OTHER_W * 1.2 + watts
        assert total < admissible_w
        run[waveform] = {
            "total_guarded_w": total,
            "aux_input_a": amps,
            "remaining_w": admissible_w - total,
            "minimum_raw_efficiency": aux_w * 1.2 / converter_power_available,
        }
    minimum_slew_v_per_ms = (2000 / 7140) * (.81 / 2.21)
    precharge_upper_ms = 4.55 / minimum_slew_v_per_ms
    ss_upper_ms = BOOST_SS_MAX_F / 9e-6 * 1.01 * 1e3
    protected_w = negative_screen()["bounds"]["battery_increment_w"][1]
    assert protected_w < RAW_START_INCREMENT_BUDGET_W

    loops = [loop(*corner) for corner in product(
        (3.2, 4.5), (raw_min_v, raw_max_v), (.08, .39), (12e-6, 18e-6),
        (35e-6, 97e-6), (.001, .01), (.42e6, .58e6), (.0016, .0024),
        (.03234, .03366), (22.5e-6, 37.5e-6), (4653, 4747), (.19e-6, .25e-6), (.95e-9, 1.05e-9),
    )]
    loop_bounds = {key: [min(values), max(values)]
                   for key, values in zip(asdict(loops[0]), zip(*(asdict(result).values() for result in loops)))}
    assert loop_bounds["phase_margin_deg"][0] > 55
    assert loop_bounds["gain_margin_db"][0] > 8

    return {
        "conditions": [
            "Three stages MEZZ, RAW, protected AUX, with no LAB output or charge.",
            "4.10 V open-circuit battery source, 150 mΩ series path, 2.65 A screen, 0.25 W reserve.",
            "82% RAW converter efficiency is an engineering screen before added eFuse loss.",
            "Published eFuse DC limits plus assumed resistor/MOSFET envelope; dynamic peak requires qualification.",
            "The CCM model uses 35–97 µF effective capacitance and 1.6–2.4 mA/V amplifier gain. Light-load pulse-skipping and layout parasitics require measurement.",
        ],
        "native_values": {
            "U2601": "LM51561HPWPR", "U2603": "TPS259474LRPWR",
            "L2601": "15uH 20%", "R2602": "33m 1%",
            "R2622": "6.49k 0.1%", "R2623": "2.21k 0.1%",
            "C2614": "470nF 25V X7R", "C2615": "6.8nF 50V C0G",
        },
        "native_pins": {
            "U2601.14": "/Generator AUX supply/A_IN_PG",
            "U2603.1": "EN_GEN_AUX_RAW",
            "U2603.3": "/Generator AUX supply/A_IN_PG",
            "U2603.5": "VSYS",
            "U2603.6": "/Generator AUX supply/A_IN",
            "Q2604.1": "EN_GEN_AUX_OUT",
            "D2601.1": "A_RAW_12V",
            "U2602.6": "EN_GEN_AUX_OUT",
        },
        "raw_voltage_v": [raw_min_v, raw_max_v],
        "raw_start_dc_cutoff_a": ilim_low_a,
        "run_dc_cutoff_a": ilim_high_a,
        "switched_precharge_v_per_ms": precharge_slew,
        "precharge_current_a": precharge_a,
        "raw_ss_max_v_per_ms": ss_v_per_ms,
        "raw_boost_ss_upper_ms": ss_upper_ms,
        "precharge_slew_upper_time_ms": precharge_upper_ms,
        "raw_voltage_ready_target_ms_before_supervisor": precharge_upper_ms + ss_upper_ms,
        "raw_voltage_ready_target_ms_with_supervisor": precharge_upper_ms + ss_upper_ms + 28,
        "recommended_timeout_raw_ms": 250,
        "recommended_timeout_protected_ms": 500,
        "raw_boost_start_current_a": raw_input_a,
        "upper_raw_start_dc_input_w": precharge_current_power_w,
        "protected_increment_w": protected_w,
        "start_increment_budget_w": RAW_START_INCREMENT_BUDGET_W,
        "connector_budget_at_3p55v_a": LOAD_LIMIT_A,
        "branch_current_at_connector_budget_a": full_input_a,
        "boost_switch_current_at_connector_budget_a": full_peak,
        "boost_switch_limit_lower_a": switch_lower,
        "battery_run": run,
        "loop_corner_count": len(loops),
        "loop": loop_bounds,
    }


if __name__ == "__main__":
    print(json.dumps(screen(), indent=2))
