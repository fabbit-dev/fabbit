"""Deterministic voltage, timer and source checks for the MEZZ eFuse and latch."""
from itertools import product
from math import exp, log

SCOPE_WATTS = (.295 * 6.46 / .80 + .183 * 6.44 / .75 + .710 + .344)
RES_TOL = .0165           # 1% initial plus 100 ppm/°C from 25 to -40°C
PRE_MIN, PRE_MAX = 4.0026, 4.1432
JEDEC_THETA_EFUSE = 74.5
JEDEC_THETA_PRE = 81.0
C_LOAD_UF = 40.0         # 31.6 uF direct nominal plus tolerance and layout budget
C_ARM = (2.7e-6, 6.0e-6)
AON = (3.135, 3.465)
IB = 400e-9              # LMV331 Rev. V 5 V table across -40...125 C
OFFSET = .009
ENABLE_OFF = .20        # U2801 VOL at light load


def edges(v):
    return v * (1 - RES_TOL), v * (1 + RES_TOL)


def parallel(*r):
    return 1 / sum(1 / a for a in r)


def span(numbers):
    return min(numbers), max(numbers)


def arm_corners(slew_v_per_ms, start_delay_s):
    trips, delay, rearm, margin = [], [], [], []
    combinations = product(AON, (False, True), edges(100e3), edges(100e3), edges(100e3),
                           edges(200e3), edges(75e3), (-IB, IB), (-IB, IB), (-OFFSET, OFFSET))
    rail_steady = PRE_MIN - .065
    for aon, low_voh, arm_in, arm_gnd, rail_r, bias, sense_gnd, ib_p, ib_n, off in combinations:
        # Use the 3.0 V, 12 mA table floor even while U2501 PG sinks its pull-up.
        en = 2.4 if low_voh else aon
        eq_ref = parallel(arm_in, arm_gnd)
        ref = en * eq_ref / arm_in + ib_n * eq_ref
        eq_sense = parallel(rail_r, bias, sense_gnd)
        bias_voltage = (aon / bias + ib_p) * eq_sense
        trip_v = (ref + off - bias_voltage) / (eq_sense / rail_r)
        ref_initial = ENABLE_OFF * arm_gnd / (arm_in + arm_gnd) + ib_n * eq_ref
        trips.append(trip_v)
        for cap in C_ARM:
            tau_on = eq_ref * cap
            # At startup use the off-state voltage plus one second of residual charge.
            rearm_reference = ref_initial + (ref-ref_initial) * exp(-1/tau_on)
            voltages = [rail_steady*i/10 for i in range(11)]
            minimum = min((bias_voltage + (eq_sense / rail_r) * rail
                           - (ref + (rearm_reference-ref) * exp(-(start_delay_s+rail/(1000*slew_v_per_ms))/tau_on)) - off)
                          for rail in voltages)
            margin.append(minimum)
            delay.append(-tau_on * log((ref - (bias_voltage - off)) / (ref - ref_initial)))
            # Worst command-low voltage and circulating charge after fault, rail at 0 V.
            # Wait for the bias to exceed the reference by at least 50 mV.
            rearm.append(-tau_on * log((bias_voltage - off - .05 - ref_initial) / (ref - ref_initial)))
    return dict(trip_v=span(trips), startup_margin_v=min(margin),
                startup_hard_short_delay_ms=tuple(t*1000 for t in span(delay)),
                maximum_reset_ms=max(rearm)*1000)


def screen(extra_positive_a=0.):
    """Return electrical and thermal bounds for the assembled mainboard topology."""
    # Table current limits at RILM=1.65k are 1.8 to 2.2 A. Apply the datasheet's
    # inverse-R law with explicit resistor temperature tolerance; verify in hardware.
    current = (1.80 * 1650 / edges(1870)[1], 2.20 * 1650 / edges(1870)[0])
    ovr = []
    ovf = []
    for r1, r2, leakage in product(edges(30100), edges(10000), (-.1e-6, .1e-6)):
        ovr.extend(v * (1 + r1/r2) + leakage*r1 for v in (1.183, 1.223))
        ovf.extend(v * (1 + r1/r2) + leakage*r1 for v in (1.076, 1.116))
    # Match SLVSFC9B Fig. 8.3.5.1 nominal relation and EC min/max charging currents.
    slew = (2000 / (4700*1.05) * (.81/2.21) * .80,
            2000 / (4700*.95) * (3.82/2.21) * 1.20)
    start_delay_s = .015  # engineering allowance for U2501 PG and U805 charge-pump startup
    worst_ramp_s = PRE_MAX / (1000*slew[0]) + start_delay_s
    monitor = arm_corners(slew[0], start_delay_s)
    scope_watts = SCOPE_WATTS + extra_positive_a * 6.46 / .8
    steady_scope_at_3v5 = scope_watts / 3.5
    inrush_max_a = C_LOAD_UF * slew[1] / 1000
    assert steady_scope_at_3v5 + inrush_max_a < current[0]
    assert min(ovf) > PRE_MAX and max(ovr) < 5.5
    assert monitor['startup_margin_v'] > .05
    assert monitor['trip_v'][1] < PRE_MIN - .065 - .2
    assert monitor['trip_v'][0] > 1.0
    assert monitor['maximum_reset_ms'] < 1000
    up_eff = .85
    # Model the conservative operating envelope. U2501 may need board-specific
    # heat spreading for the project's 85°C junction-ambient qualification.
    efuse_loss = (steady_scope_at_3v5 + inrush_max_a)**2 * .045
    pre_power_out = scope_watts + efuse_loss
    pre_loss = pre_power_out * (1/up_eff - 1)
    duty = 1 - 3.0 / PRE_MAX
    boost_peak = pre_power_out / up_eff / 3.0 + (3.0*duty / (1.4e6*.376e-6))/2
    assert boost_peak < 4.0
    return dict(scope_watts=scope_watts, scope_3v5_a=steady_scope_at_3v5, ilim_a=current,
                ovlo_rising_v=span(ovr), ovlo_falling_v=span(ovf), max_inrush_a=inrush_max_a,
                slow_ramp_ms=worst_ramp_s*1e3, monitor=monitor, efuse_loss_w=efuse_loss,
                efuse_temperature_rise_c=efuse_loss*JEDEC_THETA_EFUSE,
                preregulator_boost_peak_a=boost_peak, preregulator_loss_w=pre_loss,
                preregulator_reference_thermal_rise_c=pre_loss*JEDEC_THETA_PRE,
                preregulator_max_theta_ja_at_85_c=(125-85)/pre_loss,
                preregulator_ambient_ceiling_on_reference_board_c=125-pre_loss*JEDEC_THETA_PRE,
                preregulator_efficiency_needed_on_reference_board_at_85_c=(
                    pre_power_out / (pre_power_out + (125-85)/JEDEC_THETA_PRE)),
                rearm_off_minimum_s=1.0,
                assumptions={
                    'preregulator_efficiency': up_eff,
                    'max_command_to_ramp_s': start_delay_s,
                    'direct_output_capacitance_uF': C_LOAD_UF,
                    'arm_capacitance_uF': [cap*1e6 for cap in C_ARM],
                    'u805': 'TI TPS25947 SLVSFC9C, active-limit 470A: table values used as a corner screen',
                    'u807': 'TI LMV331 SLOS260V, Table 5.7 bias envelope carried down to 3.3 V',
                    'u2501': 'TI TPS63802 SLVSEU9D boost current and JEDEC thermal table',
                })
