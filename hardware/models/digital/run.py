#!/usr/bin/env python3
"""Executable mainboard digital electrical contracts. Run with --help."""
import argparse
import json
import math
from itertools import product
from pathlib import Path

if __package__:
    from .frontend import analyze_la_a
    from .topology import Board, logic_analyzer_paths, require
else:
    from frontend import analyze_la_a
    from topology import Board, logic_analyzer_paths, require

ROOT = Path(__file__).resolve().parents[3]
EXPORT = ROOT / "build/fix-20261125-models/native"


def parallel(a, b):
    return a * b / (a + b)


def digital_permissions(rails, *, mcu_reset=False, expander_configured=False,
                        fpga_configured=False, la_ready=False):
    """Firmware policy thresholds. External interlocks remain separate."""
    aon = rails.get("3V3_AON", 0)
    core = rails.get("MCU_CORE_1V2", 0)
    fpga_5v = rails.get("5V_FPGA", 0)
    supervisor = 3.0 <= aon <= 3.6 and 1.17 <= core <= 1.27 and not mcu_reset
    fpga_clock = 4.75 <= fpga_5v <= 5.25
    fpga_link = fpga_clock and fpga_configured and supervisor
    expander_controls = supervisor and expander_configured
    return {
        "supervisor": supervisor,
        "fpga_clock": fpga_clock,
        "fpga_link": fpga_link,
        "expander_controls": expander_controls,
        "analog_commands": expander_controls,
        "generator_commands": expander_controls and fpga_link,
        "lab_commands": expander_controls,
        "la_a_capture": expander_controls and fpga_link and la_ready
        and rails.get("3V3_LA_IO", 0) >= 2.832,
    }


TARGETS = {
    "U601": (0x23, 9, 8), "U701": (0x6B, 14, 15), "U501": (0x48, 2, 1),
    "U502": (0x6A, 13, 14), "U1203": (0x5A, 2, 3), "U1619": (0x60, 2, 3),
    "U1901": (0x40, 5, 4), "U901": (0x25, 22, 23), "U902": (0x26, 22, 23),
    "U903": (0x30, 12, 11), "U904": (0x20, 22, 23),
}


def rc_bus(r, capacitances_pf, leakage_uA=0):
    # Fractional endpoints of the final voltage for first-order RC.
    k = math.log(0.7 / 0.3)
    v_supply = 3.035
    v_final = v_supply - r * leakage_uA * 1e-6
    fixed_rail_k = math.log((v_final - 0.3 * v_supply) / (v_final - 0.7 * v_supply))
    return {"r_ohm": r, "sink_leakage_uA": leakage_uA,
            "rise_ns": {c: k * r * c * 1e-3 for c in capacitances_pf},
            "fixed_rail_low_supply_rise_ns": {c: fixed_rail_k * r * c * 1e-3 for c in capacitances_pf},
            "fixed_rail_low_supply_max_400k_pF": min(400, 300e3 / (fixed_rail_k * r)),
            "max_C_pF": {"100k": min(400, 1e6 / (k * r)),
                         "400k": min(400, 300e3 / (k * r))},
            "sink_mA_at_0p4V": (3.465 - 0.4) / r * 1e3}


def buses(b, analog):
    targets = {ref: {"address": hex(addr), "value": b.parts[ref].findtext("value")}
               for ref, (addr, _, _) in TARGETS.items()}
    board_address = [addr for addr, _, _ in TARGETS.values()]
    sink_island = b.available("U3408")
    sys_pins = {ref: spec[1:] for ref, spec in TARGETS.items()}
    if sink_island:
        del sys_pins["U601"]
        sys_pins["U3408"] = (7, 4)
        b.check("PD_I2CT_LOCAL_SCL", "U601.9", "U3408.5", "R3402.2")
        b.check("PD_I2CT_LOCAL_SDA", "U601.8", "U3408.2", "R3401.2")
        b.check("PD_LDO_3V3", "R3401.1", "R3402.1")
        targets["U601"]["connection"] = ("U3408 only during a bounded grant"
                                          if b.available("U3412") else "U3408 while AON is valid")
    if b.available("U2906"):
        board_address.append(0x41)
        sys_pins["U2906"] = (6, 7)
        targets["U2906"] = {"address": "0x41", "value": b.parts["U2906"].findtext("value")}
    if b.available("U3412"):
        b.check("3V3_AON", "U3412.1", "U3412.16")
        b.check("GND", "U3412.2", "U3412.3", "U3412.8")
        board_address.append(0x39)
        sys_pins["U3412"] = (14, 15)
        targets["U3412"] = {"address": "0x39", "value": b.parts["U3412"].findtext("value")}
    for index, (net, pull, mcu, mezz) in enumerate((
            ("I2C_SYS_SCL", "R501", "U1.118", "J1801.71"),
            ("I2C_SYS_SDA", "R502", "U1.119", "J1801.72"))):
        target_pins = [f"{ref}.{spec[index]}" for ref, spec in sys_pins.items()]
        b.check(net, *target_pins, mcu, mezz)
        actual_pulls = [p for p in b.nets[net] if p.split(".")[0].startswith("R")
                        and b.available(p.split(".")[0])]
        require(actual_pulls == [f"{pull}.2"] and b.bridge(pull, net) == "3V3_AON",
                f"{net} pullup topology: {actual_pulls}")
        if analog:
            analog.check(net, mezz.replace("J1801", "J101"),
                         analog.endpoint(net, "U201"))
    for ref in ("U901", "U902", "U904"):
        straps = [b.pins[f"{ref}.{pin}"] for pin in [21, 2, 3]]
        require(set(straps) <= {"GND", "3V3_AON"}, f"{ref} floating address")
        require(TARGETS[ref][0] == 0x20 + sum((net == "3V3_AON") << bit for bit, net in enumerate(straps)),
                f"{ref} address strap mismatch")
    b.check("GND", "U501.5", "U501.6", "U501.7", "U502.1", "U1901.1", "U1901.2")
    b.check("3V3_AON", "U501.8", "U502.5", "U502.8", "U502.12")
    b.check("IMU_INT", "U502.4", "U1.113")
    b.check("GAUGE_SCL", "R921.1", "U904.14", "U702.2")
    b.check("GAUGE_SDA", "R922.1", "U904.15", "U702.1")
    mezz_targets = {}
    if analog:
        # Same numeric address is visible on SYS while the isolated segment is enabled.
        for ref, bits, supply in (("U202", (1, 2, 3), "MEZZ_3V3"), ("U301", (21, 2, 3), "MEZZ_3V3")):
            base = 0x50 if ref == "U202" else 0x20
            straps = [analog.pins[f"{ref}.{pin}"] for pin in bits]
            require(set(straps) <= {"GND", supply}, f"Analog {ref}: invalid address strap")
            mezz_targets[ref] = hex(base + sum((n == supply) << i for i, n in enumerate(straps)))
    addresses = board_address + [int(a, 16) for a in mezz_targets.values()]
    require(len(set(addresses)) == len(addresses), "I2C address collision including enabled mezzanine")
    worst_sys = max(b.value("R501"), b.value("R502"))
    best_sys = min(b.value("R501"), b.value("R502")) * (1 - 0.0165)
    worst_sys *= 1.0165
    local_pullup_a = ((3.6 - .4) / (min(b.value("R3401"), b.value("R3402")) * .9835)
                      if sink_island else 0.)
    max_pullup_ma = (3.465 - .4) * 1e3 / best_sys + 1e3 * local_pullup_a
    require(max_pullup_ma < 3., "I2C bus pullups exceed a 3 mA sink budget")
    return {"SYS_targets": targets, "MEZZ_base_targets": mezz_targets,
            "conditional_targets": ["0x30 depends on keys firmware", "0x60 depends on DAC EEPROM",
                                    "MEZZ ACK depends on separately powered and enabled TCA9802"],
            "SYS_worst_R": rc_bus(worst_sys, (50, 100, 180, 200, 220, 400), leakage_uA=62),
            "QWIIC_nominal": rc_bus(b.value("R1313"), (50, 100, 180, 400)),
            "SYS_max_pullup_current_mA_at_0p4V": max_pullup_ma,
            "gauge_nominal": rc_bus(b.value("R921"), (20, 50, 100, 180)),
            "gauge_contract": {"address": "0x55", "stretch_us": 4000, "stop_to_start_us": 66,
                               "driver": "release via direction=input, output latch low"},
            "ANA_current_source_rise_ns": {c: 0.4 * 3.465 * c / 1.63 for c in (50, 180, 400)},
            "addresses_without_collisions": len(addresses)}


def startup(b):
    b.check("MCU_NRST", "U1.25", "C429.1", "SW914.1")
    b.check("MCU_CORE_1V2", "U1.11", "U1.80", "U1.125")
    b.check("3V3_AON", *(f"U1.{p}" for p in (16, 33, 63, 64, 93, 128)), "U101.8")
    b.check("VBAT_RTC", "U1.7")
    b.same("U1.23", "Y401.1", "C425.1")
    b.same("U1.24", "Y401.3", "C426.1")
    b.same("U1.9", "Y402.1", "C427.1")
    b.same("U1.10", "Y402.2", "C428.1")
    b.same("U1.32", "R403.2", "C430.1")
    for name, mcu, flash in (("CS_N", 17, 1), ("SCK", 18, 6), ("MOSI", 19, 5), ("MISO", 20, 2)):
        b.check(f"NOR_{name}", f"U1.{mcu}", f"U101.{flash}")
    require(b.bridge("R101", "NOR_CS_N") == "3V3_AON", "NOR CS not biased to local power")
    rails = {"3V3_AON": 3.315, "MCU_CORE_1V2": 1.23, "5V_FPGA": 5.0, "3V3_LA_IO": 3.315}
    policy = []
    for aon_ok, core_ok, io_ok, reset, configured in product((False, True), repeat=5):
        scenario = dict(rails)
        if not aon_ok:
            scenario["3V3_AON"] = 0
        if not core_ok:
            scenario["MCU_CORE_1V2"] = 0
        if not io_ok:
            scenario.update({"5V_FPGA": 0, "3V3_LA_IO": 0})
        permissions = digital_permissions(scenario, mcu_reset=reset, expander_configured=configured,
                                          fpga_configured=configured, la_ready=True)
        if permissions["generator_commands"]:
            require(aon_ok and core_ok and io_ok and not reset and configured, "Illegal generator permission")
        policy.append({"AON": aon_ok, "core": core_ok, "FPGA_LA_power": io_ok,
                       "MCU_reset": reset, "configured": configured, **permissions})
    return {"nor_read_delay_us": 20, "nor_write_delay_ms": 5,
            "HSE_load_pF_assuming_2_to_5pF_stray": [parallel(b.value("C425"), b.value("C426")) * 1e12 + extra
                                                   for extra in (2, 5)],
            "LSE_load_pF_assuming_2_to_5pF_stray": [parallel(b.value("C427"), b.value("C428")) * 1e12 + extra
                                                   for extra in (2, 5)],
            "recovery_pressed_V": 3.315 * b.value("R402") / (b.value("R401") + b.value("R402")),
            "vrefp_tau_us": b.value("R403") * b.value("C430") * 1e6, "policy": policy,
            "reset_latch_hazard": {
                "condition": "MCU NRST while AON, 3V3_LA_IO and the TCA9535 latches remain powered",
                "comparator_example": "LA_OK=1 with retained LA_SHDN_CMD=0 can keep TLV3501 enabled",
                "policy_effect": "LA capture command denied by MCU reset; pins follow their hardware until reconfigured",
            }}


def adc_monitor(b):
    out = {}
    for key, r_top, r_bot, c, chip, new_refs, feedback, pin, full_scale in (
            ("VTREF", "R1746", "R1747", "C1733", "U2201", (2201, 2202, 2203, 2206),
             ("R2204", "R2205"), "34", 5.5),
            ("VSYS", "R815", "R816", "C822", "U2202", (2211, 2212, 2213, 2216),
             ("R2214",), "42", 4.55)):
        in_top, in_bot, gain_bot, out_r = [f"R{ref}" for ref in new_refs]
        divider = f"ADC_{key}"
        source = "VSYS" if key == "VSYS" else "/LA port B and MIPI20/MIPI_VTREF"
        b.check(divider, f"{c}.1")
        require(b.bridge(r_top, divider) == source and b.bridge(r_bot, divider) == "GND",
                f"{key} source divider")
        op_in = b.bridge(in_top, divider)
        b.check(op_in, f"{chip}.1")
        b.check("3V3_AON", chip + ".5")
        require(b.bridge(in_bot, op_in) == "GND", f"{key} input divider")
        prev = b.pins[chip + ".3"]
        require(b.bridge(gain_bot, prev) == "GND", f"{key} amplifier feedback ground")
        for ref in feedback:
            prev = b.bridge(ref, prev)
        b.check(prev, f"{chip}.4")
        b.check(f"ADC_{key}_BUF", f"U1.{pin}", b.endpoint(b.bridge(out_r, prev), "U1"))
        input_leg = b.value(in_top) + b.value(in_bot)
        first = parallel(b.value(r_bot), input_leg)
        division = first / (b.value(r_top) + first) * b.value(in_bot) / input_leg
        tau = parallel(b.value(r_top), first) * b.value(c)
        gain = division * (1 + sum(map(b.value, feedback)) / b.value(gain_bot))
        out[key] = {"gain_V_per_V": gain, "full_scale_ADC_V": full_scale * gain,
                    "off_ideal_IN_plus_V": full_scale * division, "tau_ms": tau * 1e3,
                    "source_mV_per_code": 3.315e3 / (4095 * gain)}
    out["VBUS"] = {"gain_V_per_V": b.value("R610") / (b.value("R609") + b.value("R610"))}
    return out


def adc_step_readback(channels):
    """Nominal first-order monitor response and ideal 12-bit readback."""
    vref = 3.315
    max_code = 4095
    max_error = 0.010
    report = {}
    for name, low, high in (("VTREF", 0.0, 5.5), ("VSYS", 3.0, 4.55)):
        channel = channels[name]
        tau = channel["tau_ms"]
        gain = channel["gain_V_per_V"]
        source_lsb = vref / (max_code * gain)
        # Budget half an LSB for quantization before computing the RC settling bound.
        settle_ms = tau * math.log((high - low) / (max_error - source_lsb / 2))
        sweeps = {}
        for direction, start, target in (("rising", low, high), ("falling", high, low)):
            samples = []
            for time_ms in sorted({0, 1, 5, 10, 25, 50, settle_ms}):
                source = target + (start - target) * math.exp(-time_ms / tau)
                adc_v = source * gain
                require(0 <= adc_v <= vref, f"{name} monitor exceeds ideal ADC range")
                code = math.floor(adc_v / vref * max_code + 0.5)
                readback = code * source_lsb
                require(abs(readback - source) <= source_lsb / 2 + 1e-12,
                        f"{name} monitor quantization exceeds half an LSB")
                samples.append({"time_ms": time_ms, "adc_V": adc_v, "code": code,
                                "readback_V": readback, "error_to_target_mV": (readback - target) * 1e3})
            codes = [sample["code"] for sample in samples]
            require(codes == sorted(codes, reverse=direction == "falling"),
                    f"{name} {direction} monitor codes not monotonic")
            require(all(abs(s["error_to_target_mV"]) <= max_error * 1e3 + 1e-9
                        for s in samples if s["time_ms"] >= settle_ms),
                    f"{name} {direction} monitor missed settling budget")
            sweeps[direction] = {"from_V": start, "to_V": target, "samples": samples}
        report[name] = {"settle_to_10mV_ms": settle_ms, **sweeps}
    return {"ideal_vref_V": vref, "max_code": max_code, "monitors": report}


def port_b(b, paths):
    b.check("5V_FPGA", "U1714.1")
    b.check("EN_VCCIO_B", "U1714.3", "U901.19")
    b.check("VCCIO_B", "U1714.5", "R1734.1", "U1715.1", "R1748.1")
    b.same("R1734.2", "R1735.1", "R1736.1", "U1714.4")
    b.check("VCCIO_B_SINK", "R1736.2", "Q2301.3")
    b.check("VCCIO_B_DAC", "U1619.8", "R2301.1")
    b.same("Q2301.2", "R2303.1")
    b.same("U2301.1", "R2301.2", "R2302.1", "C2302.1")
    b.check("ADC_VREF_B", "U1.36", "R1748.2", "R1749.1", "C1734.1")
    b.check("MIPI_EN", "U902.5", "U1716.3")
    b.same("U1716.1", "J1702.1")
    b.same("U1716.6", *(f"U{p}.6" for p in range(1709, 1713)), "U1713.23", "U1713.24")
    b.check("GND", "U1713.2", "U1713.22")
    mipi = {}
    for net, connector in [("MIPI_TRACECLK", 12)] + [(f"MIPI_TRACED{i}", 14+2*i) for i in range(4)]:
        mipi[net] = {"target": f"J1702.{connector}", "fpga": b.endpoint(net, "J1001")}
        b.endpoint(b.pins[f"J1702.{connector}"], "U1713")
    rtop, rbottom, rf, rs = map(b.value, ("R1734", "R1735", "R1736", "R2303"))
    set_gain = b.value("R2302") / (b.value("R2301") + b.value("R2302"))
    nominal_fb = 0.55
    base_v = nominal_fb * (1 + rtop / rbottom)
    limit_v = base_v + rtop * nominal_fb / (rf + rs)

    def voltage(code):
        requested_i = 2.048 * code / 4096 * set_gain / rs
        actual_i = min(nominal_fb / (rf + rs), requested_i)
        return base_v + rtop * actual_i

    outputs = [voltage(code) for code in range(4096)]
    ranges = {}
    for temperature, fb_tolerance in ((85, 0.01), (125, 0.015)):
        r_tolerance = 0.001 + (temperature - 25) * 25e-6
        samples = []
        for f, a, c, d, e, line, leak in product((-1, 1), repeat=7):
            fb = nominal_fb * (1 + f * fb_tolerance)
            top, bot, drain, sense = (r * (1 + sign * r_tolerance) for r, sign in
                                     zip((rtop, rbottom, rf, rs), (a, c, d, e)))
            low = fb * (1 + top / bot) + line * 0.0075 + leak * 1.1e-6 * top
            # Limits at zero current and zero VDS model feedback authority.
            samples.append((low, low + top * fb / (drain + sense)))
        ranges[temperature] = {"cases": len(samples),
                               "min_possible_V": min(low for low, _ in samples),
                               "max_ideal_ceiling_V": max(high for _, high in samples)}
    require(all(a <= c for a, c in zip(outputs, outputs[1:])), "VCCIO B DAC must be monotonic")
    readback_top, readback_bottom = map(b.value, ("R1748", "R1749"))
    def example(target):
        code = min(range(4096), key=lambda n: abs(outputs[n] - target))
        return {"nearest_DAC_code": code, "VCCIO_V": outputs[code]}

    return {"channels": paths, "MIPI_trace_channels": mipi,
            "nominal_range_V": [min(outputs), max(outputs)], "codes_evaluated": len(outputs),
            "setpoint_v_per_Vdac_in_regulation": rtop * set_gain / rs,
            "ideal_zero_vds_limit_V": limit_v,
            "feedback_authority_corners_C": ranges,
            "examples": {target: example(target) for target in (1.2, 1.8, 2.5, 3.3, 4.5)},
            "readback_gain_V_per_V": readback_bottom / (readback_top + readback_bottom),
            "readback_tau_ms": parallel(readback_top, readback_bottom) * b.value("C1734") * 1e3,
            "arming_policy": "outputs and pullups disabled until configured voltage is measured",
            "translator_states": {"either_supply_below_0p1V": "Hi-Z per VCC isolation",
                                  "either_supply_0p1_to_1p1V": "undefined in model",
                                  "DIR_low": "target to FPGA", "DIR_high": "FPGA to target"},
            "port_B_series_ohm": b.value("R1757") + b.value("R1701")}


def video_fpga(b, analog):
    b.check("5V_FPGA", "U1004.1", "U1004.3", "U1101.11")
    b.check("3V3_CLK", "U1004.5", "U1001.5", "U1002.5", "U1105.1")
    b.same("Y1001.3", "C1003.1")
    b.same("C1003.2", "R1002.1", "U1001.2")
    b.same("R1002.2", "U1001.4", "U1002.1", "U1002.3")
    fpga_clk = b.bridge("R1003", b.pins["U1002.6"])
    b.check(fpga_clk, "J1001.58")
    mezzo_clk = b.bridge("R1004", b.pins["U1002.4"])
    b.check("REF_25M_MEZZ", "J1801.60")
    require(mezzo_clk == "REF_25M_MEZZ", "REF_25M_MEZZ clock source")
    if analog:
        analog.check(mezzo_clk, "J101.60", "U1206.2")
    umap = {}
    for name in [f"DATA{i}" for i in range(16)] + [
            "PCLK", "CS_N", "EOP_N", "OE_N", "RDNE", "RD_N", "SEL0", "SEL1", "WRNF", "WR_N"]:
        net = f"UHSIF_{name}"
        umap[net] = [b.endpoint(net, ref) for ref in ("U1", "J1001")]
    lcd = {}
    for name, width in (("R", 5), ("G", 6), ("B", 5)):
        for pin in range(width):
            net = f"LCD_{name}{pin}"
            lcd[net] = [b.endpoint(net, ref) for ref in ("J1001", "J1102")]
    for net in ("LCD_PCLK", "LCD_DE"):
        lcd[net] = [b.endpoint(net, ref) for ref in ("J1001", "J1102")]
    tmds = {}
    for lane in ("CLK", "D0", "D1", "D2"):
        for sign in "PN":
            net = f"TMDS_{lane}_{sign}"
            edge = f"/Video/{net}_HDMI"
            tmds[net] = [b.endpoint(net, "J1001"), b.endpoint(net, "U1105"),
                         b.endpoint(edge, "U1105"), b.endpoint(edge, "J1101")]
            b.endpoint(edge, "U1101")  # parallel ESD tap on the connector-side lane
    b.check("HDMI_LS_OE", "U1101.5", "U1102.1", "U901.11")
    b.check("HDMI_CT_HPD", "U1101.12", "U901.10")
    b.check("EXT_MUX_EN_N", "U1102.15", "U1559.2")
    b.check("EN_PANEL", "U1103.3", "U901.14")
    b.check("BL_PWM", "U1.2", "U1104.4")
    b.check("GND", "R1104.2")
    b.same("R1104.1", "J1102.8", "U901.4")
    b.same("R1105.2", "J1102.9", "U901.5")
    b.same("U1103.6", "J1102.36", "J1102.37", "J1102.41", "J1102.42")
    b.same("U1104.3", "R1106.1", "J1102.1", "J1102.2")
    modes = {}
    for name, dots, lines, hz in (("640x480", 800, 525, 25.175e6), ("1280x720", 1650, 750, 74.25e6)):
        modes[name] = {"frames_per_s": hz / dots / lines, "pixel_Hz": hz, "lane_bit_s": 10 * hz,
                       "UI_ns": 1e9 / (10 * hz), "serializer_DDR_MHz": 5 * hz / 1e6}
    fpga = {"REF_Hz": 25e6, "clock_ac_bias_RC_ms": b.value("R1002") * b.value("C1003") * 1e3,
            "clock_split_series_ohms": [b.value("R1003"), b.value("R1004")],
            "UHSIF_pin_pairs": umap,
            "ideal_UHSIF_capacity_MB_s_at_assumed_PCLK_MHz": {pclk: 2 * pclk for pclk in (25, 50, 100)}}
    video = {"rails_and_routes": {"EXT_MUX_EN_N=1": "isolated", "selected_LS_OE=0": "Qwiic",
                                   "selected_LS_OE=1": "HDMI DDC"},
             "HDMI_modes": modes, "TMDS_endpoints": tmds, "LCD_RGB565_endpoints": lcd}
    return video, fpga


def peripherals_radio_ui(b):
    fpga_audio = {}
    for net, pin in (("I2S_BCLK", "U1201.16"), ("I2S_DIN", "U1201.1"), ("I2S_LRCLK", "U1201.14"),
                     ("PDM_CLK", "U1202.4"), ("PDM_DAT", "U1202.1"), ("VIB_TRIG", "U1203.4")):
        dest = b.endpoint(net, "J1001")
        b.check(net, pin, dest)
        fpga_audio[net] = [dest, pin]
    b.check("VSYS", "U1201.2", "U1201.7", "U1201.8", "U1203.6", "U1203.10", "R1205.1")
    b.check("3V3_AON", "U1202.5", "R1204.1")
    b.check("IR_TX", "U1.45", "R1206.1")
    b.check("IR_RX", "U1.104", "U1204.3")
    b.check("DRV2605_EN", "U1203.5", "U901.8")
    b.check("EN_SD", "U1302.3", "U901.13")
    b.same("U1302.5", "U1302.6", "J1301.4", "C1306.1", "C1307.1")
    b.check("SD_CLK", "U1.98", "R1312.1")
    b.same("R1312.2", "J1301.5")
    for net in ("SD_CMD", "SD_D0", "SD_D1", "SD_D2", "SD_D3"):
        b.check(net, b.endpoint(net, "J1301"), b.endpoint(net, "U1"))
    for ref in range(1304, 1310):
        b.check("3V3_RF", f"U{ref}.5")
        b.check("GND", f"U{ref}.1")
    b.check("3V3_RF", "U1301.3", "U302.6")
    iso_host_reset = b.pins.get("U1.89") == "ANA_SPI_ISO_EN"
    esp_boot_pin = "U901.17" if iso_host_reset else "U1.89"
    b.check("ESP_BOOT_N", esp_boot_pin, "U1305.2")
    if iso_host_reset:
        b.check("ANA_SPI_ISO_EN", "U1.89", "J1801.74", "R1805.1")
        b.check("GND", "R1805.2", "R1315.2")
        b.check("ESP_EN", "R1315.1")
        b.check("ESP_BOOT_N", "R1316.1")
        b.check("3V3_AON", "R1316.2")
        require(b.value("R1315") == 47000 and b.value("R1316") == 100000, "ESP reset and strap resistor values")
    for ref, net, supervisor_pin in ((1304, "ESP_EN", 90),
                                     (1306, "ESP_UART_TX", 109), (1307, "ESP_UART_RTS_N", 111),
                                     (1308, "ESP_UART_RX", 108), (1309, "ESP_UART_CTS_N", 112)):
        b.check(net, f"U1.{supervisor_pin}", f"U{ref}.{2 if ref < 1308 else 4}")
    b.same("R1301.2", "R1302.1", "C1303.1", "U1301.45")
    b.same("R1301.1", "U1304.4")
    b.check("EN_3V3_RF", "U904.4", "U302.1")
    b.check("INT_SYS_N", "U1.29", "U901.1", "U902.1", "U904.1")
    b.check("INT_KEYS_N", "U1.47", "U903.8")
    b.same("U903.4", "C904.1")
    r_up, r_dn = map(b.value, ("R1301", "R1302"))
    rc_s = parallel(r_up, r_dn) * b.value("C1303")
    peripherals = {"FPGA_audio_pin_pairs": fpga_audio,
                   "example_I2S_BCLK_Hz_48k_stereo_32bit": 48000 * 2 * 32,
                   "example_PDM_64x_Hz_at_16k_48k": [16000 * 64, 48000 * 64],
                   "IR_mA_at_VSYS_3p0_and_4p55_assuming_Vf_1p2_and_Vds_0p06":
                       [(v - 1.2 - 0.06) * 1e3 / b.value("R1205") for v in (3.0, 4.55)],
                   "speaker_sine_power_W_at_ideal_full_bridge_8ohm":
                       {v: v*v/16 for v in (3.0, 4.55)}}
    storage = {"ESP_BOOT_N_source": esp_boot_pin,
               "ANA_SPI_ISO_EN_source": "U1.89" if iso_host_reset else "U901.17",
               "RF_enable_asymptote_V_at_3p315": 3.315 * r_dn / (r_up + r_dn),
               "RF_enable_RC_ms": rc_s * 1e3,
               "RF_enable_10_to_90_ms": math.log(9) * rc_s * 1e3,
               "SD_nominal_bulk_uF": (b.value("C1306") + b.value("C1307")) * 1e6,
               "SD_C_inrush_mA_at_assumed_1_ms_linear_ramp":
                   3.315 * (b.value("C1306") + b.value("C1307")) * 1e6,
               "keys_reset_RC_ms_using_35_to_55k": [r * b.value("C904") * 1e3 for r in (35000, 55000)],
               "TCA_reset": "POR inputs Hi-Z. MCU-only reset with AON alive preserves expander latches.",
               "off_domains": "RF buffers controlled by RF supply. SD host pins must enter Hi-Z before SD off."}
    return peripherals, storage


def evaluate(main_path, analog_path=None, spice=False):
    b = Board(main_path)
    analog = Board(analog_path) if analog_path else None

    la_a, la_b = logic_analyzer_paths(b)
    video, fpga = video_fpga(b, analog)
    peripherals, storage_radio_ui = peripherals_radio_ui(b)
    adc = adc_monitor(b)
    return {
        "coverage": b.inventory(), "i2c": buses(b, analog), "startup": startup(b),
        "adc": adc, "adc_step_readback": adc_step_readback(adc),
        "la_a": analyze_la_a(b, la_a, spice),
        "la_b": port_b(b, la_b), "video": video, "fpga": fpga,
        "peripherals": peripherals, "storage_radio_ui": storage_radio_ui,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--main", default=EXPORT / "main.xml", type=Path)
    parser.add_argument("--analog", default=EXPORT / "analog.xml", type=Path)
    parser.add_argument("--main-only", action="store_true", help="skip mezzanine checks")
    parser.add_argument("--json", type=Path, help="save JSON report instead of printing it")
    parser.add_argument("--ngspice", action="store_true", help="also run LA pulse simulations")
    args = parser.parse_args()
    report = evaluate(args.main, None if args.main_only else args.analog, args.ngspice)
    data = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.json:
        args.json.write_text(data)
    else:
        print(data, end="")


if __name__ == "__main__":
    main()
