"""Numerical acceptance screens for an isolated ADC ECO and staged GEN supply."""
from argparse import ArgumentParser
from dataclasses import dataclass
from itertools import product
import json
from math import log, sqrt
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from power.power_model import PROFILES, startup_mezz

PRE_MIN, PRE_MAX = 4.0026, 4.1432
ADC_THRESHOLDS = ((3.173721, 3.031126), (3.484260, 3.206444))
SCALE = 1.20
RESERVE_W = .25
BASE_START_W = 2.754
BOOT_MEZZ_W = 6.799
BOOT_AUX_W = 6.216
MEZZ_PARKED_W = 5.809026
GEN_W = PROFILES['gen_square'] * SCALE
PACK_MAX_A = 2.65
VSYS_MIN = 3.30


def limits(resistor_k, tolerance=.015):
    return (25.230 / (resistor_k * (1 + tolerance)) ** 1.016,
            22.980 / (resistor_k * (1 - tolerance)) ** .94)


def adc_sweep(resistor_k, pre_min, max_loop, scale):
    low, high = limits(resistor_k)
    cases = [startup_mezz(pre, .135 + loop, low, capacitance, start, thresholds,
                          delay, ramp, standby, scale)
             for pre, loop, capacitance, start, thresholds, delay, ramp, standby in product(
                 (pre_min, PRE_MAX), (0, max_loop), (18e-6, 37.68e-6),
                 (0., 2., 3.5, PRE_MAX), ADC_THRESHOLDS, (.012, .028),
                 (.0007, .0015), (.01, .08))]
    stable = [row for row in cases if row[0]]
    return dict(cases=len(cases), stable=len(stable), current_limit_A=[low, high],
                min_running_V=min((row[2] for row in stable), default=None),
                max_continuous_clip_ms=max(row[3] for row in cases) * 1000)


def adc_limits():
    current_floor = SCALE * (3.08 / 3.5 + .101)
    low, high = limits(20.)
    pre_floor = 3.5 + current_floor * .335
    return dict(load_at_3p5_A=current_floor, current_limit_margin_A=low - current_floor,
                minimum_PRE_at_3p5_V=pre_floor, max_dc_PRE_droop_V=PRE_MIN - pre_floor,
                max_dc_external_loop_ohm=(PRE_MIN - 3.5) / current_floor - .135,
                peak_linear_short_W=PRE_MAX * high,
                short_energy_J_at_11ms=PRE_MAX * high * .011,
                DBV_steady_P_W_at_1p2A=.135 * 1.2 ** 2,
                DBV_reference_ambient_limit_C_at_1p2A=125 - 182.6 * .135 * 1.2 ** 2,
                DBV_reference_ambient_limit_C_at_1p395A=105 - 182.6 * .135 * high ** 2,
                optional_1k_bleed_1pct_ms_to_0p5V=1.01e3 * 37.68e-6 * log(PRE_MAX/.5) * 1000)


def pack_capacity(v, resistance):
    current = min(PACK_MAX_A, max(0., (v - VSYS_MIN) / resistance))
    return current * (v - resistance * current)


def slow_negative_peak_a(ramp_ms):
    # Charge nested rails from their absolute slew, including motion of local ground.
    raw_slew = 10.96 / (ramp_ms * .001)
    negative_raw = ((78e-6 + 4.7e-6) * raw_slew + 42e-6 * (raw_slew + 1120.) + .004)
    negative_input = 10.96 * negative_raw / (.75 * 10.55)
    return (negative_input + 40e-6 * 300 + 4.7e-6 * raw_slew
            + 42e-6 * 9 / .020 + .004 + 12.4 / (2490 * .99))


def stage_budget(available):
    port_w_per_a = 12.4 / .78
    demands = {
        'shared_en_excluding_raw': BASE_START_W + BOOT_MEZZ_W + BOOT_AUX_W,
        'aux_first_rails': BASE_START_W + BOOT_AUX_W,
        'aux_first_then_mezz_55mA': BASE_START_W + BOOT_MEZZ_W + port_w_per_a * .055,
        'aux_first_then_mezz_10mA': BASE_START_W + BOOT_MEZZ_W + port_w_per_a * .010,
        'mezz_first': BASE_START_W + BOOT_MEZZ_W,
        'mezz_first_then_aux_original_peak': MEZZ_PARKED_W + port_w_per_a * .391,
        'mezz_first_then_aux_20ms_peak': MEZZ_PARKED_W + port_w_per_a * slow_negative_peak_a(20),
        'gen_square': GEN_W,
        'scope_and_gen': PROFILES['scope_gen'] * SCALE,
    }
    return dict(capacity_W=available, reserve_W=RESERVE_W, demands_W=demands,
                headroom_above_reserve_W={name: available - watts - RESERVE_W
                                          for name, watts in demands.items()},
                raw_boost_allowed_W_with_mezz_off=available - BASE_START_W - RESERVE_W,
                raw_boost_allowed_W_with_mezz_parked=available - MEZZ_PARKED_W - RESERVE_W,
                AUX_idle_max_A_when_mezz_starts=(available - BASE_START_W - BOOT_MEZZ_W
                                                 - RESERVE_W) / port_w_per_a,
                AUX_peak_max_A_when_mezz_parked=(available - MEZZ_PARKED_W
                                                  - RESERVE_W) / port_w_per_a)


def pd_budget(voltage, current, efficiency, iindpm):
    """Worst lower BQ admission plus upper BQ setting allocation for parallel LAB."""
    loaded_v = voltage * .95
    port_a = .9 * current - .05
    input_w = min(20., loaded_v * min(port_a, .9 * iindpm))
    iindpm_upper_a = 1.05 * iindpm
    # For deterministic sharing, reserve the upper BQ screen even if charge demand is zero.
    lab_w = .85 * loaded_v * max(0., port_a - iindpm_upper_a) if voltage >= 9 else 0.
    return dict(PDO_V=voltage, PDO_A=current, IINDPM_setting_A=iindpm,
                eta=efficiency, loaded_VBUS_V=loaded_v, port_cap_A=port_a,
                BQ_upper_within_port_cap=iindpm_upper_a <= port_a,
                guaranteed_model_VSYS_W=efficiency * input_w,
                max_charge_output_W_during_scope_gen=max(0., efficiency * input_w - RESERVE_W
                                                         - PROFILES['scope_gen'] * SCALE),
                disjoint_LAB_output_W=lab_w, **stage_budget(efficiency * input_w))


@dataclass
class Guard:
    """D flip-flops with shared asynchronous clear. Commands must be isolated from clocks."""
    previous_clock: tuple = (False, False, False)
    output: tuple = (False, False, False)

    def step(self, clear_ok, clock, data, ready):
        if clear_ok:
            self.output = tuple(d if c and not p else q
                                for c, p, d, q in zip(clock, self.previous_clock, data, self.output))
        else:
            self.output = (False, False, False)
        self.previous_clock = clock
        return self.output, bool(clear_ok and all(self.output) and ready)


def guard_test():
    bits = tuple(product((False, True), repeat=3))
    zero, all_on = bits[0], bits[-1]
    cases = 0
    for held, data, initial in product(bits, repeat=3):
        for lost in ('reset', 'fault', 'source_epoch', 'VSYS_UV'):
            guard = Guard(held, initial)
            assert guard.step(False, held, data, True) == (zero, False), lost
            assert guard.step(True, held, data, True) == (zero, False), lost
            guard.step(True, zero, all_on, False)
            assert guard.step(True, all_on, all_on, False) == (all_on, False)
            assert guard.step(True, all_on, zero, True) == (all_on, True)
            cases += 1
    return cases


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    adc = dict(candidate=adc_sweep(20., PRE_MIN, .20, SCALE),
               legacy=adc_sweep(23.7, PRE_MIN, .20, SCALE),
               pre_droop_100mV=adc_sweep(20., PRE_MIN - .1, .20, SCALE),
               pre_droop_150mV=adc_sweep(20., PRE_MIN - .15, .20, SCALE),
               limits=adc_limits())
    packs = {f'{v:.2f}V_{r*1000:.0f}mohm': stage_budget(pack_capacity(v, r))
             for v, r in product((3.5, 4.10, 4.16, 4.20), (.125, .150))}
    pd = [pd_budget(v, a, eta, setting) for (v, a), eta, setting in product(
        ((5., 3.), (9., 2.), (9., 3.), (15., 1.5), (15., 2.), (20., 1.5)),
        (.8, .85), (1.23, 1.5, 1.66, 2., 2.5, 3.3))]
    for voltage, current, setting in ((9., 3., 2.5), (15., 2., 1.5)):
        profile = pd_budget(voltage, current, .8, setting)
        headroom = profile['headroom_above_reserve_W']
        assert profile['BQ_upper_within_port_cap'] and headroom['scope_and_gen'] > 0
        assert headroom['shared_en_excluding_raw'] < 0
    gen_terminal_min = (GEN_W + RESERVE_W) / PACK_MAX_A
    loaded_cell_v = gen_terminal_min + PACK_MAX_A * .150
    expected_gen_a = (4.16 - sqrt(4.16 ** 2 - 4 * .150 * GEN_W)) / (.30)
    assert adc['candidate']['stable'] == adc['candidate']['cases']
    assert adc['candidate']['min_running_V'] > 3.5
    assert adc['candidate']['max_continuous_clip_ms'] < 1.
    assert adc['legacy']['stable'] == 0
    assert adc['pre_droop_100mV']['min_running_V'] > 3.5
    assert adc['pre_droop_150mV']['stable'] < adc['pre_droop_150mV']['cases']
    assert packs['4.20V_125mohm']['headroom_above_reserve_W']['aux_first_then_mezz_55mA'] < 0
    assert packs['4.10V_150mohm']['headroom_above_reserve_W']['gen_square'] < 0
    assert packs['4.16V_150mohm']['headroom_above_reserve_W']['gen_square'] > 0
    assert packs['4.16V_150mohm']['headroom_above_reserve_W']['mezz_first_then_aux_20ms_peak'] > 0
    report = dict(adc=adc, battery=packs, power_delivery=pd,
                  generator_square=dict(vsys_min_at_budget_V=gen_terminal_min,
                                        pack_pre_loss_min_150mohm_V=loaded_cell_v,
                                        modeled_current_at_4p16V_150mohm_A=expected_gen_a),
                  guard_model_cases=guard_test())
    rendered = json.dumps(report, indent=2) + '\n'
    if args.output:
        args.output.write_text(rendered)
    else:
        print(rendered, end='')


if __name__ == '__main__':
    main()
