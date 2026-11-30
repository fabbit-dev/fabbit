"""Run analog-mezzanine functional, circuit and operating-envelope cases."""

import argparse
from dataclasses import replace
from itertools import product
import json
from math import log10, pi, sin
from pathlib import Path
from shutil import which

if __package__:
    from . import circuits, scope_netlist
    from .adc_startup import screen as adc_startup_screen
    from .model import Analog, Inputs, SCOPE_REVISIONS, SCOPE_FIXED_X10, SCOPE_X10_CAPS, scope_channel, dac_fraction, dmm_dc, dmm_high_r, generator_ac, i2c_bus, parallel
else:
    import circuits
    import scope_netlist
    from adc_startup import screen as adc_startup_screen
    from model import Analog, Inputs, SCOPE_REVISIONS, SCOPE_FIXED_X10, SCOPE_X10_CAPS, scope_channel, dac_fraction, dmm_dc, dmm_high_r, generator_ac, i2c_bus, parallel


class Report:
    def __init__(self, *, scope_revision="legacy", gain_monitor=False, sma_clamp_pf=12.0):
        self.cases = {}
        self.scope_revision = scope_revision
        self.gain_monitor = gain_monitor
        self.sma_clamp_pf = sma_clamp_pf
        self.adc_powerdown = None

    def add(self, name, passed, values, *, known_open=False):
        self.cases[name] = {"status": "PASS" if passed else ("OPEN" if known_open else "FAIL"),
                            "observed": values}

    def json(self):
        return {"scope_revision": self.scope_revision, "cases": self.cases}

    def add_working_netlist(self, result):
        self.add("scope_and_dmm_working_netlist", not result["errors"], result)
        if not result["errors"] and result.get("adc_powerdown"):
            self.adc_powerdown = result["adc_powerdown"]
            self.add("scope_adc_native_powerdown_timing", False, self.adc_powerdown, known_open=True)
            self.add("scope_adc_startup_and_data_validity", False,
                     adc_startup_screen(self.adc_powerdown), known_open=True)


def hold(module, inputs, milliseconds):
    for _ in range(milliseconds):
        state = module.step(0.001, inputs)
    return state


def relay(module, inputs, number, contact):
    hold(module, inputs, 1)
    hold(module, replace(inputs, relay_wake=True, relay_command=(number, contact)), 4)
    return hold(module, inputs, 34)


def functional(report):
    power = Inputs(mezz_vsys_v=4.04, mezz_3v3_v=3.3)
    all_power = replace(power, gen_12v_aux_v=12)
    for evt in (False, True):
        mezz = Analog(scope_revision=report.scope_revision, gain_monitor=report.gain_monitor)
        config = replace(power, scope_evt=evt, ch1_v=1.5, ch2_v=-0.5)
        start = hold(mezz, config, 125)
        scope = replace(config, scope_enable=True)
        captures = hold(mezz, scope, 5)
        after_route = relay(mezz, scope, 606, True)
        report.add(f"scope_{'evt' if evt else 'base'}_with_aux_off",
                   start["adc_pd"] is False and not start["gen_rails_ok"] and captures["adc_ready"]
                   and (captures["adc_codes"][0] is not None) == evt
                   and after_route["adc_codes"][0] is None and after_route["dmm"] is not None,
                   {"sample_codes": captures["adc_codes"], "after_dmm_route": after_route["adc_codes"],
                    "dmm": after_route["dmm"], "rail_currents_a": after_route["loads"]})
        if evt:
            after_fault = hold(mezz, replace(scope, scope_input_fault=True), 1)
            stale = hold(mezz, scope, 1)
            hold(mezz, replace(scope, scope_arm=False), 1)
            fresh = hold(mezz, replace(scope, scope_arm=True), 1)
            report.add("scope_fault_needs_new_arm",
                       not after_fault["scope_front_active"] and not stale["scope_front_active"]
                       and fresh["scope_front_active"], {"fault": after_fault["adc_codes"],
                       "stale": stale["adc_codes"], "fresh": fresh["adc_codes"]})

            if report.gain_monitor:
                lost = hold(mezz, replace(scope, scope_gain_rail_fault=True), 1)
                hold(mezz, replace(scope, scope_arm=False), 20)
                early = hold(mezz, scope, 1)
                held = hold(mezz, scope, 15)
                hold(mezz, replace(scope, scope_arm=False), 1)
                armed = hold(mezz, scope, 1)
                report.add("scope_gain_drop_requires_new_arm_after_holdoff",
                           not any(row["scope_front_active"] for row in (lost, early, held))
                           and armed["scope_front_active"],
                           {"early_edge_ms": 21, "held_through_ms": 36,
                            "release_corner_ms": 28})

    mezz = Analog(scope_revision=report.scope_revision, gain_monitor=report.gain_monitor)
    low_v = hold(mezz, replace(all_power, mezz_vsys_v=3.05), 120)
    ready = hold(mezz, all_power, 120)
    io_drop = hold(mezz, replace(all_power, mezz_3v3_v=0), 10)
    report.add("independent_analog_port_dependencies",
               low_v["adc_pd"] and not ready["adc_pd"] and ready["gen_rails_ok"]
               and not io_drop["ana_base_rails_ok"] and not io_drop["gen_rails_ok"],
               {"pd_under_3p05v": low_v["adc_pd"], "ready_rails_v": ready["rails_v"],
                "gen_ready_with_3v3_off": io_drop["gen_rails_ok"]})

    mezz = Analog(scope_revision=report.scope_revision, gain_monitor=report.gain_monitor)
    hold(mezz, replace(all_power, scope_evt=True), 120)
    joint = replace(all_power, scope_evt=True, generator_evt=True, scope_enable=True,
                    gen_request=True, gen_arm=True, cal_loopback_fitted=True, i2c_address=0x57)
    mid = hold(mezz, joint, 1)
    relay(mezz, joint, 605, True)
    relay(mezz, joint, 607, True)
    wave = replace(joint, dac_code=0x3000)
    running = hold(mezz, wave, 1)
    off = hold(mezz, replace(wave, gen_12v_aux_v=0), 1)
    stale = hold(mezz, wave, 120)
    release = replace(joint, gen_request=False, gen_arm=False)
    relay(mezz, release, 605, False)
    restart = hold(mezz, joint, 1)
    recovered = relay(mezz, joint, 605, True)
    report.add("joint_loopback_aux_dropout_and_fresh_arm",
               mid["generator_adg_on"] and running["generator_active"] and running["adc_ready"]
               and any(code is not None for code in running["adc_codes"])
               and running["i2c"]["ack"] and not running["i2c"]["eeprom_write_allowed"]
               and not off["generator_active"] and off["relay_contacts"][605]
               and stale["gen_rails_ok"] and not stale["generator_active"]
               and restart["generator_adg_on"] and recovered["generator_active"],
               {"running_sma_v": running["sma_v"], "loopback_codes": running["adc_codes"],
                "running_rail_currents_a": running["loads"], "scope_at_aux_loss": off["adc_ready"],
                "stale_restored_sma_v": stale["sma_v"], "fresh_sma_connected": recovered["generator_active"]})
    fault = hold(mezz, replace(wave, sma_external_v=25.0), 1)
    return_without_arm = hold(mezz, wave, 1)
    report.add("sma_precheck_and_latch", not fault["sma_precheck_ok"] and not fault["generator_active"]
               and not return_without_arm["generator_active"], {"external_port_v": fault["sma_v"],
               "resumed_without_arm": return_without_arm["generator_active"]})

    normal_stop = Analog(scope_revision=report.scope_revision, gain_monitor=report.gain_monitor)
    hold(normal_stop, replace(all_power, scope_evt=True), 125)
    hold(normal_stop, joint, 1)
    relay(normal_stop, joint, 605, True)
    running = hold(normal_stop, wave, 1)
    # Force the conditioned clock to stay high to exercise the independent raw clear.
    after_stop = hold(normal_stop, replace(wave, gen_request=False), 1)
    stale_clock = hold(normal_stop, wave, 1)
    report.add("raw_gen_en_clears_dac_arm_even_with_conditioned_clock_held",
               running["generator_active"] and after_stop["gen_rails_ok"] and after_stop["relay_contacts"][605]
               and not after_stop["gen_armed"] and not after_stop["generator_adg_on"]
               and not stale_clock["gen_armed"] and not stale_clock["generator_active"],
               {"rails_healthy": after_stop["gen_rails_ok"], "sma_relay_still_set": after_stop["relay_contacts"][605],
                "arm_after_raw_low": after_stop["gen_armed"], "switch_after_raw_low": after_stop["generator_adg_on"],
                "output_with_held_conditioned_clock": stale_clock["generator_active"]})

    for rail in ("p", "n"):
        independent = Analog(scope_revision=report.scope_revision, gain_monitor=report.gain_monitor)
        hold(independent, replace(all_power, scope_evt=True), 125)
        armed = hold(independent, joint, 1)
        relay(independent, joint, 605, True)
        running = hold(independent, wave, 1)
        failure = hold(independent, replace(wave, gen_failed_rail=rail), 1)
        report.add(f"generator_single_{rail}9_rail_loss",
                   armed["gen_armed"] and running["generator_active"] and failure["adc_ready"]
                   and failure["relay_contacts"][605] and not failure["gen_rails_ok"]
                   and not failure["generator_active"],
                   {"rails_v": failure["rails_v"], "scope_ready": failure["adc_ready"],
                    "generator_ready": failure["gen_rails_ok"]})

    clock_model = Analog(scope_revision=report.scope_revision, gain_monitor=report.gain_monitor)
    hold(clock_model, replace(power, scope_evt=True), 125)
    in1 = replace(power, scope_evt=True, scope_enable=True, ch1_v=1, ch2_v=-1)
    running = hold(clock_model, in1, 1)
    no_clock = hold(clock_model, replace(in1, ref_25m=False), 1)
    no_fpga = hold(clock_model, replace(in1, fpga_ready=False), 1)
    pd = hold(clock_model, replace(in1, adc_powerdown=True), 1)
    report.add("adc_reference_receiver_and_programmed_pd",
               running["adc_ready"] and not no_clock["lvds_enabled"] and not no_fpga["lvds_enabled"]
               and pd["adc_pd"] and not pd["adc_hardware_pd"]
               and pd["loads"]["mezz_vsys_a"] < running["loads"]["mezz_vsys_a"],
               {"nominal_vsys_a": running["loads"]["mezz_vsys_a"],
                "powerdown_vsys_a": pd["loads"]["mezz_vsys_a"],
                "lvds_without_reference": no_clock["lvds_enabled"], "lvds_without_fpga": no_fpga["lvds_enabled"]})

    for channel, coupling_relay in ((0, 601), (1, 603)):
        ac = relay(clock_model, in1, coupling_relay, True)
        steady = hold(clock_model, in1, 120)
        reversed_input = replace(in1, ch1_v=-1) if channel == 0 else replace(in1, ch2_v=1)
        edge = hold(clock_model, reversed_input, 1)
        dc = relay(clock_model, in1, coupling_relay, False)
        name = "scope_ac_blocks_dc_and_passes_transition" if channel == 0 else "scope_ch2_ac_blocks_dc_and_passes_transition"
        report.add(name, ac["relay_contacts"][coupling_relay]
                   and edge["adc_codes"][channel] != steady["adc_codes"][channel]
                   and not dc["relay_contacts"][coupling_relay] and dc["adc_codes"] == running["adc_codes"],
                   {"ac_settled_code": steady["adc_codes"][channel], "ac_step_code": edge["adc_codes"][channel],
                    "dc_code": dc["adc_codes"][channel]})

    for channel, range_relay in ((0, 602), (1, 604)):
        attenuated = hold(clock_model, in1, 1)
        direct = relay(clock_model, in1, range_relay, True)
        source = in1.ch1_v if channel == 0 else in1.ch2_v
        expected = scope_channel(source, True, revision=report.scope_revision)
        report.add(f"scope_ch{channel + 1}_dc_range_relay",
                   direct["relay_contacts"][range_relay] and
                   direct["adc_codes"][channel] == expected["adc_code"] and
                   direct["adc_codes"][channel] != attenuated["adc_codes"][channel],
                   {"direct_adc_code": direct["adc_codes"][channel],
                    "attenuated_adc_code": attenuated["adc_codes"][channel]})

    if report.scope_revision in SCOPE_X10_CAPS:
        signal = replace(in1, ch1_v=0.2, ch2_v=-0.2)
        low_gain = hold(clock_model, signal, 1)
        high_gain = hold(clock_model, replace(signal, scope_high_gain=(True, True)), 1)
        span = [abs(code - 128) for code in low_gain["adc_codes"]]
        high_span = [abs(code - 128) for code in high_gain["adc_codes"]]
        report.add("scope_evt_gain_selection",
                   all(high > 4 * low > 0 for low, high in zip(span, high_span)),
                   {"low_gain_adc_codes": low_gain["adc_codes"], "high_gain_adc_codes": high_gain["adc_codes"]})

    spi = replace(joint, selected_spi=("PLL", "DMM"))
    contention = hold(mezz, spi, 1)
    selected = hold(mezz, replace(spi, selected_spi=("DMM",)), 1)
    unpowered = hold(mezz, replace(spi, iso_en=False), 1)
    report.add("shared_spi_bus_select_and_isolate",
               contention["spi"]["miso_contention"] and selected["spi"]["miso_driver"] == "DMM"
               and unpowered["spi"]["miso_driver"] is None and not unpowered["dmm_spi_ready"],
               {"two_devices": contention["spi"], "one_device": selected["spi"], "isolation": unpowered["spi"]})

    stuck = replace(joint, relay_wake=True, relay_command=(606, True))
    early = hold(mezz, stuck, 1)
    timed = hold(mezz, stuck, 100)
    moved = hold(mezz, replace(stuck, relay_command=(606, False)), 10)
    report.add("bridge_stuck_high_times_out_and_contact_latches",
               0.03 < early["relay_coil_a"] < 0.045 and not timed["relay_nsleep"]
               and moved["relay_contacts"][606],
               {"coil_peak_model_a": early["relay_coil_a"], "latched_through_timeout": moved["relay_contacts"][606]})

    for evt in (False, True):
        for address in (0x21, 0x38, 0x57):
            population = replace(power, scope_evt=evt, i2c_address=address)
            addressed = hold(mezz, population, 1)
            report.add(f"i2c_ack_{'evt' if evt else 'base'}_{address:02x}",
                       addressed["i2c"]["ack"] == (address != 0x38 or evt), addressed["i2c"])
    high_c = i2c_bus(3.3, cap_a_f=400e-12, cap_b_f=400e-12)
    slow = i2c_bus(3.3, rate_hz=100_000, cap_a_f=400e-12, cap_b_f=400e-12)
    report.add("i2c_load_and_speed", not high_c["timing_ok"] and slow["timing_ok"],
               {"400k_400pf": high_c, "100k_400pf": slow})

    values = [dac_fraction(code) for code in range(16_384)]
    report.add("straight_binary_dac_16384", values[8192] == 0 and values[0] == -1
               and all(b - a == 1 / 8192 for a, b in zip(values, values[1:])),
               {"full_code_count": len(values), "first": values[0], "midscale": values[8192], "last": values[-1]})


def compensated_scope_cases(report, run):
    """Screen fixed BOM and one equivalent calibrated trim per range."""
    revision = report.scope_revision
    active_measures = ("db_lf", "db_10", "db_70m", "bw_hz", "zin_1k", "zin_70m", "cin_pf_1m")
    for direct in (True, False):
        mode = "x1" if direct else "x10"
        high, low = (scope_channel(v, direct, revision=revision) for v in (0.1, -0.1))
        dc_gain = abs((high["p_v"] - high["n_v"]) - (low["p_v"] - low["n_v"])) / 0.2
        expected_lf_db = 20 * log10(dc_gain)
        disconnected = run(f"scope_base_{mode}_ac", circuits.scope_ac(False, direct, revision=revision),
                           "db_lf", "db_40m", "db_70m")
        report.add(f"scope_base_{mode}_ac", max(disconnected.values()) < -100, disconnected)

        for source in (50, 100):
            stem = f"scope_evt_{mode}_{source}ohm"
            args = {"revision": revision, "source_ohm": source}
            dc = run(stem + "_dc", circuits.scope_ac(True, direct, **args), *active_measures)
            ac = run(stem + "_ac", circuits.scope_ac(True, direct, coupling="ac", **args), *active_measures)
            dc_r = 997e3 if direct else 1008.4e3
            expected_ac_db = -10 * log10(1 + (1 / (2 * pi * (dc_r + source) * 20e-9 * 10)) ** 2)
            ac_droop_db = ac["db_10"] - dc["db_10"]
            report.add(stem + "_coupling_and_gain",
                       abs(dc["db_lf"] - expected_lf_db) < 0.05 and
                       abs(ac_droop_db - expected_ac_db) < 0.02 and
                       abs(ac["db_70m"] - dc["db_70m"]) < 0.02,
                       {"dc": dc, "ac": ac, "expected_lf_db": expected_lf_db, "expected_10hz_db": expected_ac_db})
            report.add(stem + "_nominal_input_bandwidth",
                       dc["db_70m"] - dc["db_lf"] >= -3 and dc["bw_hz"] >= 70e6 and
                       0.99e6 <= dc["zin_1k"] <= 1.01e6 and dc["cin_pf_1m"] <= 15, dc)

        if revision == SCOPE_FIXED_X10 and not direct:
            continue

        # This equivalent trim is the populated total low-arm capacitance.
        # The dedicated vendor deck covers other load/gain/trim combinations.
        upper, lower, top_pf = (665e3, 332e3, 14) if direct else (976e3, 32.4e3, 10)
        trim_pf = round(2 * (top_pf * upper / lower - 22 - 4.4 - int(direct))) / 2
        tuned = run(f"scope_evt_{mode}_trim_example", circuits.scope_ac(
            True, direct, revision=revision, source_ohm=100, switch_pf=22, input_pf=4.4, trim_pf=trim_pf,
        ), *active_measures)
        report.add(f"scope_evt_{mode}_trim_example",
                   tuned["db_70m"] - tuned["db_lf"] >= -3 and tuned["bw_hz"] >= 70e6 and tuned["cin_pf_1m"] <= 15,
                   {"trim_pf": trim_pf, **tuned})


def legacy_scope_cases(report, run):
    for evt, direct in product((False, True), repeat=2):
        name = f"scope_{'evt' if evt else 'base'}_{'x1' if direct else 'x10'}_ac"
        data = run(name, circuits.scope_ac(evt, direct), "db_lf", "db_40m", "db_70m")
        if evt:
            target_lf = -8.27 if direct else -28.27
            passed = abs(data["db_lf"] - target_lf) < 0.2 and data["db_70m"] - data["db_lf"] > -3
        else:
            passed = max(data.values()) < -100
        report.add(name, passed, data)

    # These capacitance bounds are a sensitivity screen, not a PCB extraction.
    for direct in (True, False):
        mode = "x1" if direct else "x10"
        corners = []
        cap_scales = ((1, 1),) if direct else tuple(product((0.95, 1.05), (0.99, 1.01)))
        for source, switch, pin, (top, bottom) in product(
            (50, 100), (10, 22), (2.4, 4.4), cap_scales,
        ):
            name = f"scope_{mode}_source{source}_shunt{switch}_pin{pin}_ctop{top}_cbot{bottom}"
            deck = circuits.scope_ac(True, direct, source_ohm=source, switch_pf=switch,
                                     input_pf=pin, top_scale=top, bottom_scale=bottom)
            data = run(name, deck, "db_lf", "db_70m", "bw_hz", "zin_1k", "zin_70m", "cin_pf_1m")
            corners.append({
                "source_ohm": source, "shunt_pf": switch, "buffer_input_pf": pin,
                "c_top_scale": top, "c_bottom_scale": bottom,
                "droop_70mhz_db": data["db_70m"] - data["db_lf"], **data,
            })
        for source in (50, 100):
            rows = [row for row in corners if row["source_ohm"] == source]
            worst = min(rows, key=lambda row: row["droop_70mhz_db"])
            report.add(f"scope_{mode}_70mhz_sensitivity_{source}ohm", worst["droop_70mhz_db"] >= -3,
                       {"worst": worst, "corners": rows}, known_open=source == 100)

        measures = ("db_lf", "db_10", "db_70m", "bw_hz", "zin_1k", "zin_70m", "cin_pf_1m")
        dc = run(f"scope_{mode}_dc_nominal", circuits.scope_ac(True, direct), *measures)
        ac = run(f"scope_{mode}_ac_nominal", circuits.scope_ac(True, direct, coupling="ac"), *measures)
        expected_10hz_db = -10 * log10(1 + (1 / (2 * pi * 1e6 * 20e-9 * 10)) ** 2)
        difference_10hz = ac["db_10"] - dc["db_10"]
        report.add(f"scope_{mode}_coupling_and_input_load",
                   abs(difference_10hz - expected_10hz_db) < 0.02
                   and abs(ac["db_70m"] - dc["db_70m"]) < 0.02
                   and 0.98e6 < dc["zin_1k"] < 1.01e6 and dc["zin_70m"] < 1e3,
                   {"ac": ac, "dc": dc, "ac_vs_dc_10hz_db": difference_10hz,
                    "rc_prediction_10hz_db": expected_10hz_db})


def circuit_cases(report, exe, output):
    def run(name, deck, *measures):
        if output is not None:
            (output / f"{name}.cir").write_text(deck)
        return circuits.simulate(exe, deck, measures)

    if report.scope_revision in SCOPE_X10_CAPS:
        compensated_scope_cases(report, run)
    else:
        legacy_scope_cases(report, run)

    data = run("adc_clock", circuits.clock_ac(), "clock_312_vpp", "clock_375_vpp")
    report.add("adc_clock_nominal", min(data.values()) >= 1.5 and max(data.values()) < 2.4, data)
    if report.adc_powerdown is not None:
        local_monitor = {"1V8_AVDD", "1V8_DVDD"}.issubset(report.adc_powerdown["sensed_rails"])
        thresholds = report.adc_powerdown.get("rail_thresholds", {})
        fixed_pair = thresholds.get("fixed_threshold_pair_fitted", False)
        trip_values = (1.7125, 1.7601)
        rail_endpoints = ((1.8, 1.8),)
        avdd_caps_uf = (3.7, 4.7)
        boost_currents_ma = (2.1,)
        if fixed_pair:
            trip_values = (1.740 * .99, thresholds["fixed_tps389018_max_rising_v"])
            # TPS7A94: ±1% current, ±0.2% R513 incl. drift, ±2 mV offset.
            avdd_floor = 1.8 * .99 * .998 - .002
            rail_endpoints += ((avdd_floor, thresholds["dvdd_regulated_floor_v"]),)
            # At fitted VIN below 2.5 V, 2.1 mA is outside its specified test
            # condition and the data sheet provides no lower boost limit.
            boost_currents_ma = (0., 1.5, 2.1)
            avdd_caps_uf += (4.7 * 1.10,)
        cases = [
            (boost, run(f"scope_adc_cold_{index}", circuits.adc_cold_start(
                cap, ramp, trip, ct, upstream, avdd_final=rails[0], dvdd_final=rails[1],
                boost_ma=boost),
                "legacy_release", "revised_release", "avdd_trip", "dvdd_trip",
                "legacy_avdd", "revised_avdd", "revised_dvdd"))
            for index, (cap, ramp, trip, ct, upstream, rails, boost) in enumerate(
                product(avdd_caps_uf, (1, 40), trip_values, (8.207, 15.093), (12, 28),
                        rail_endpoints, boost_currents_ma))
        ]
        releases_by_boost = {
            str(boost): [1000 * edge(case["revised_release"] for current, case in cases if current == boost)
                         for edge in (min, max)]
            for boost in boost_currents_ma
        }
        cases = [case for _, case in cases]
        valid = all(c["revised_avdd"] >= 1.7 and c["revised_dvdd"] >= 1.7 for c in cases)
        minimum_hold_ms = 1000 * min(
            c["revised_release"] - max(c["avdd_trip"], c["dvdd_trip"]) for c in cases)
        legacy_violations = sum(c["legacy_avdd"] < 1.7 for c in cases)
        report.add("scope_adc_cold_release_local_rail_screen",
                   local_monitor and valid and minimum_hold_ms >= 8.20, {
            "cases": len(cases), "legacy_cases_with_avdd_below_1p7": legacy_violations,
            "fixed_threshold_pair_fitted": fixed_pair,
            "modeled_trip_v": trip_values,
            "modeled_avdd_dvdd_final_v": rail_endpoints,
            "modeled_c523_uf": avdd_caps_uf,
            "revised_release_by_nr_boost_ma_ms": releases_by_boost,
            "legacy_min_avdd_v": min(c["legacy_avdd"] for c in cases),
            "revised_min_avdd_v": min(c["revised_avdd"] for c in cases),
            "revised_min_dvdd_v": min(c["revised_dvdd"] for c in cases),
            "minimum_hold_after_both_rail_thresholds_ms": minimum_hold_ms,
            "revised_release_ms": [1000 * edge(c["revised_release"] for c in cases) for edge in (min, max)],
            "limits": "Illustrative cold ramps with ideal threshold/CT. Actual reset recognition and brownout timing are not modeled.",
        }, known_open=not local_monitor)
    data = run("relay_dmm", circuits.relay_dmm(), "coil_peak_a", "coil_late_a", "discharge_v", "dmm_v")
    dmm = dmm_high_r(20e6)
    # This acquisition uses U1001 on the mezzanine. The daughterboard
    # fast-continuity comparator has its own native timing case.
    continuity = {r: dmm_high_r(r) for r in (0, 29, 30, 31, 200)}
    report.add("dmm_fitted_continuity_single_sample_discrimination",
               continuity[29]["raw_code"] != continuity[31]["raw_code"],
               {"resistance_ohm_to_ideal_sample": {str(r): measurement for r, measurement in continuity.items()},
                "threshold_ohm": 30, "latency_target_ms": 5,
                "measurement_path": "Onboard U1001 high-resistance divider, without Kelvin daughterboard",
                "scope": "Necessary static discrimination only; excludes ADC noise, filter latency and audio."},
               known_open=True)
    report.add("relay_dmm_dc_discharge_and_leakage", 0.032 < data["coil_peak_a"] < 0.043
               and abs(data["coil_late_a"]) < 1e-6 and data["discharge_v"] < 0.08
               and abs(data["dmm_v"] - dmm["differential_v"]) < 1e-8,
               {**data, **dmm, "contact_open_paths": 2})
    # Two open relay contacts in series leave almost no budget for a parallel PCB path.
    contact_path = 2e9 + 1e6
    voltage_gain = dmm_dc(1)["differential_v"] - dmm_dc(0)["differential_v"]
    for dut in (2e6, 20e6):
        required_total_shunt = dut * 99  # 1% maximum downward error
        required_pcb_shunt = 1 / (1 / required_total_shunt - 1 / contact_path)
        for label, pcb_leak in (("isolated", 1e15), ("10gig", 10e9), ("1gig", 1e9)):
            name = f"dmm_{dut / 1e6:g}meg_pcb_{label}"
            data = run(name, circuits.dmm_leakage_acquisition(dut, pcb_leak),
                       "differential_v", "excitation_a")
            shunt = parallel(contact_path, pcb_leak)
            predicted = parallel(dut, shunt)
            inferred_v = 2.5 + data["differential_v"] / voltage_gain
            inferred_ohm = 9.989e6 * inferred_v / (2.5 - inferred_v)
            predicted_a = 2.5 / (9.989e6 + predicted)
            agreement = (abs(inferred_ohm / predicted - 1) < 5e-6
                         and abs(data["excitation_a"] - predicted_a) < 2e-12)
            report.add(name + "_solver_agreement", agreement,
                       {"inferred_ohm": inferred_ohm, "predicted_ohm": predicted,
                        "measured_excitation_a": data["excitation_a"], "predicted_excitation_a": predicted_a})
            error = (inferred_ohm / dut - 1) * 100
            report.add(name + "_accuracy", abs(error) <= 1,
                       {**data, "dut_ohm": dut, "pcb_shunt_ohm": pcb_leak,
                        "estimated_ohm": inferred_ohm, "error_percent": error,
                        "required_pcb_shunt_ohm_for_1pct": required_pcb_shunt},
                       known_open=dut == 20e6 and pcb_leak < required_pcb_shunt)
    # Calibrate the parallel conductance with the same relay route and fixture.
    def measured_conductance(name, dut, pcb_leak):
        data = run(name, circuits.dmm_leakage_acquisition(dut, pcb_leak), "differential_v")
        node_v = 2.5 + data["differential_v"] / voltage_gain
        return (2.5 / node_v - 1) / 9.989e6

    dut = 20e6
    for label, pcb_leak in (("10gig", 10e9), ("1gig", 1e9)):
        name = f"dmm_20meg_open_cal_{label}"
        open_g = measured_conductance(name + "_open", 1e15, pcb_leak)
        # The 1 GOhm case allows negative as well as positive conductance drifts.
        deltas_ns = (0,) if label == "10gig" else (-0.6, -0.4, 0, 0.4, 0.6)
        for delta_ns in deltas_ns:
            delta_s = delta_ns * 1e-9
            loaded_pcb = 1 / (1 / pcb_leak + delta_s)
            case = f"{name}_drift_{delta_ns:+g}nS"
            load_g = measured_conductance(case, dut, loaded_pcb)
            calibrated_ohm = 1 / (load_g - open_g)
            expected_ohm = 1 / (1 / dut + delta_s)
            error_pct = (calibrated_ohm / dut - 1) * 100
            report.add(case + "_solver_agreement",
                       abs(calibrated_ohm / expected_ohm - 1) < 1e-5,
                       {"calibrated_ohm": calibrated_ohm, "predicted_ohm": expected_ohm})
            report.add(case + "_accuracy", abs(error_pct) <= 1,
                       {"open_conductance_s": open_g, "loaded_conductance_s": load_g,
                        "pcb_drift_ns": delta_ns, "error_percent": error_pct},
                       known_open=abs(delta_ns) > 0.5)
    data = run("control_bus", circuits.control_bus(), "rise_a_s", "rise_b_s")
    report.add("i2c_180pf_fast_mode", max(data.values()) <= 300e-9, data)
    data = run("port_power", circuits.port_power(), "adc_release_s", "pll_start_s", "gen_ok_s", "gen_loss_s", "base_after_v")
    report.add("port_rails_joint_startup_and_aux_loss",
               data["pll_start_s"] < data["adc_release_s"] < data["gen_ok_s"] < data["gen_loss_s"]
               and data["base_after_v"] > 3.0,
               {**data, "modeled_adc_release_requires_avdd_and_dvdd": True})

    low_scale = (1 - 0.10 - 0.0078) * 0.975
    for evt in (False, True):
        for corner, ron, scale in (("nominal", 10, 1), ("low_gain", 30, low_scale)):
            name = f"sma_{'evt' if evt else 'base'}_{corner}"
            data = run(name, circuits.generator_ac_deck(evt, ron, scale, clamp_pf=report.sma_clamp_pf),
                       "sma_lf_vpp", "sma_40_raw_vpp", "amp_lf_vpp")
            angle = pi * 40e6 / 100e6
            data["sma_40_with_zoh_vpp"] = data["sma_40_raw_vpp"] * sin(angle) / angle
            math = generator_ac(100e3, evt=evt, ron_ohm=ron, dac_scale=scale,
                                clamp_pf=report.sma_clamp_pf)
            report.add(name + "_solver_agreement", abs(math["sma_vpp"] - data["sma_lf_vpp"]) < 0.02,
                       {**data, "mathematical_lf_vpp": math["sma_vpp"]})
            report.add(name + "_lf_target", data["sma_lf_vpp"] >= 4.8,
                       {"sma_lf_vpp": data["sma_lf_vpp"], "target_vpp": 4.8}, known_open=not evt)
            report.add(name + "_40mhz_target", data["sma_40_with_zoh_vpp"] >= 4.8,
                       {"sma_vpp": data["sma_40_with_zoh_vpp"], "target_vpp": 4.8}, known_open=True)
    oc = run("sma_open_circuit", circuits.generator_ac_deck(False, load=1e9, clamp_pf=report.sma_clamp_pf),
             "sma_lf_vpp", "sma_40_raw_vpp", "amp_lf_vpp")
    loaded = generator_ac(100e3, clamp_pf=report.sma_clamp_pf)
    calibrated = oc["sma_lf_vpp"] * 4.8 / loaded["sma_vpp"]
    report.add("sma_open_and_loaded_calibration", 9.4 < calibrated < 10.5,
               {"uncalibrated_open_vpp": oc["sma_lf_vpp"], "calibrated_open_vpp": calibrated,
                "calibrated_loaded_vpp": 4.8, "zout_ohm": loaded["zout_lf_ohm"]})
    for sign, hard in product((-1, 1), (False, True)):
        name = f"sma_fault_{'negative' if sign < 0 else 'positive'}_{'rail_short' if hard else 'powered'}"
        data = run(name, circuits.generator_fault(sign, hard), "release_s", "branch_a", "rail_excess_v", "post_a")
        latency = data["release_s"] - 1e-6
        internal = max(0, (data["rail_excess_v"] - 0.39) / 2)
        report.add(name, latency <= 1.5e-6 and data["branch_a"] <= 0.288 and internal <= 0.030
                   and data["post_a"] <= 1e-6,
                   {**data, "isolation_latency_s": latency, "estimated_internal_clamp_a": internal},
                   known_open=hard)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ngspice", default=which("ngspice"), help="path to ngspice")
    parser.add_argument("--deck-dir", type=Path, help="write the exact simulated decks here")
    parser.add_argument("--json", type=Path, help="write results to this path instead of standard output")
    parser.add_argument("--working-netlist", type=Path, help="check base scope and DMM connectivity against native KiCad XML")
    parser.add_argument("--scope-revision", choices=SCOPE_REVISIONS,
                        help="scope layout; defaults to XML detection, or legacy without XML")
    args = parser.parse_args()
    if not args.ngspice:
        parser.error("ngspice is required on PATH or via --ngspice")
    if args.deck_dir:
        args.deck_dir.mkdir(parents=True, exist_ok=True)
    result = (scope_netlist.check_working_netlist(args.working_netlist, scope_revision=args.scope_revision)
              if args.working_netlist else None)
    revision = args.scope_revision or (result["scope_revision"] if result else None) or "legacy"
    report = Report(scope_revision=revision)
    if result:
        report.add_working_netlist(result)
    if not result or not result["errors"]:
        functional(report)
        circuit_cases(report, args.ngspice, args.deck_dir)
    payload = json.dumps(report.json(), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.json:
        args.json.write_text(payload)
    else:
        print(payload, end="")
    return int(any(row["status"] == "FAIL" for row in report.cases.values()))


if __name__ == "__main__":
    raise SystemExit(main())
