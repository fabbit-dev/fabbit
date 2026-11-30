"""Analog +5V_A LT3042 design screen using native netlists and averaged ngspice.

The pass element uses a current cap and headroom allowance. The deck exercises
the SET ramp and an abrupt input removal. It does not model loop stability,
switching ripple, output noise, or reverse-current behavior beyond the data
sheet's stated 0 V input and 5 V output test. Layout and bench checks remain
necessary for the actual converter and capacitor operating conditions.
"""
from argparse import ArgumentParser
from itertools import product
import json
from math import log
from pathlib import Path
import re

from closure.kelvin.fast_continuity import fitted_incremental_load_ma, incremental_load_ma
from netlist import Netlist
from spice import measure


# LT3042 Rev. C pp. 3–5: +/-2% SET current, +/-2 mV offset,
# 13 mA max ground current in dropout, and 100 uA nominal SET current.
LOAD_A = 0.151
INPUT_CURRENT_OVERHEAD_A = 0.01311
DROPOUT_SCREEN_V = 0.6
PASS_A = 0.2
SET_RESISTANCE_OHM = 49_900
SET_CAPACITANCE_LIMITS_F = (0.30e-6, 0.60e-6)
# Applies -30% for DC bias as a screen. Murata's GRM32ER71E226KE15 plot
# is near -20% at 5–6 V. Additional factors are initial tol, X7R and aging.
LOCAL_OUTPUT_CAP_MIN_F = 22e-6 * 0.70 * 0.90 * 0.85 * 0.85
DISTRIBUTED_CAP_UPPER_FACTOR = 1.20
SUPPLY_V = (6.2, 6.8)  # design envelope around 6.46 V nominal
SET_ERROR_V = 0.002
GUARD_LEAKAGE_A = 0.10e-6


def nominal_output_capacitance(netlist, net):
    total = 0.0
    for ref in sorted({pin.split(".")[0] for pin, name in netlist.pins.items() if name == net}):
        part = netlist.parts.get(ref)
        if part is None or part.dnp or not ref.startswith("C"):
            continue
        value = re.match(r"(\d+(?:\.\d+)?)([pnu])F\b", part.value)
        if value is None:
            raise ValueError(f"Unknown capacitance for {ref}: {part.value}")
        total += float(value[1]) * {"p": 1e-12, "n": 1e-9, "u": 1e-6}[value[2]]
    return total


def check_pins(mezz):
    part_numbers = {"U502": "LT3042IMSE#TRPBF", "C514": "470nF", "C516": "22uF",
                    "C515": "4.7uF", "U508": "TPS3700DDCR"}
    for ref, value in part_numbers.items():
        if mezz.parts[ref].dnp or not mezz.parts[ref].value.startswith(value):
            raise ValueError(f"{ref} no longer matches the +5V_A model")
    exact_parts = {"U502": "LT3042IMSE#TRPBF", "R506": "RT0603BRD0749K9L",
                   "C514": "GRM188R71E474KA12D", "C515": "CC0805KKX7R8BB475",
                   "C516": "GRM32ER71E226KE15L"}
    for ref, mpn in exact_parts.items():
        if mezz.parts[ref].dnp or mezz.parts[ref].mpn != mpn:
            raise ValueError(f"{ref} requires {mpn} for the electrical bounds")
    groups = {
        "PWR_VPOS": "U502.1 U502.2 U502.3 U502.6 C515.1",
        "/Module power/PWR_5V_A_SET": "U502.7 R506.1 C514.1",
        "GND": "U502.5 U502.8 U502.11 R506.2 R507.2 C514.2 C515.2 C516.2 R520.2",
        "+5V_A": "U502.9 U502.10 C516.1 R507.1 R519.1",
        "PWR_MON_P": "R519.2 R520.1 U508.3",
    }
    for net, pins in groups.items():
        for pin in pins.split():
            mezz.require_pin(pin, net)
    if not mezz.pins["U502.4"].startswith("unconnected-"):
        raise ValueError("U502 PG is used with fast start disabled")
    for ref, resistance in (("R506", SET_RESISTANCE_OHM), ("R507", 10000),
                            ("R519", 105000), ("R520", 10000)):
        if mezz.resistor(ref) != resistance:
            raise ValueError(f"{ref} changed")


def transient_deck(vpos, cset, cout, iset, resistance, offset, load, monitor_v):
    return f"""LT3042 +5V_A startup and source collapse, averaged design model
Vsrc src 0 PWL(0 0 8m {vpos} 199.9m {vpos} 200m 0 1.21 0)
Rsource src pre_in 0.10
Vsense pre_in rail 0
Cin rail 0 3u
Bset 0 set I={{v(rail)>2.0 ? {iset} : 0}}
Rset set 0 {resistance}
Cset set 0 {cset}
Baux rail 0 I={{v(rail)>2.0 ? {INPUT_CURRENT_OVERHEAD_A} : 0}}
Bpass rail out I={{v(rail)>2.0 ? max(0,min({PASS_A},200*(min(v(set)+({offset}),v(rail)-{DROPOUT_SCREEN_V})-v(out)))) : 0}}
Bblock out rail I={{max(0,min(5u,10u*(v(out)-v(rail))))}}
Cout out 0 {cout}
Rbleed out 0 10k
Rmonitor out 0 115k
Bload out 0 I={{{load}*min(1,max(0,(v(out)-0.25)*2))*min(1,max(0,v(rail)-2))}}
.options method=gear
.tran 10u 1.201 0 250u
.measure tran ready_at WHEN v(out)={monitor_v} RISE=1
.measure tran vout FIND v(out) AT=0.195
.measure tran input_peak MAX i(Vsense) FROM=6m TO=199m
.measure tran output_after_1s FIND v(out) AT=1.2
.end
"""


def check_held_startup(daughter):
    parts = {
        "U120": "LTC4376HDHD#TRPBF", "U122": "TPS3808G01DBVR",
        **dict.fromkeys(("C120", "C121", "C122", "C123"), "T55D337M010C0009"),
        **dict.fromkeys(("C127", "C128", "C129"), "CL31B106KBHNNNE"),
    }
    for ref, mpn in parts.items():
        part = daughter.parts[ref]
        if part.mpn != mpn or part.dnp:
            raise ValueError(f"{ref}: held-rail ramp requires fitted {mpn}")
    leaf = "/Kelvin held AVDD/"
    inhibit = "U181" in daughter.parts
    before_ltc = "D180" in daughter.parts
    held = "KELVIN_HELD_AVDD"
    upstream = "KELVIN_AVDD_BEFORE_INHIBIT" if inhibit and not before_ltc else held
    for pin in ("U120.17", "U120.7"):
        daughter.require_pin(pin, upstream)
    if inhibit:
        if daughter.parts["U181"].mpn != "UCC27511ADBVR" or daughter.parts["U181"].dnp:
            raise ValueError("U181: the held-rail ramp requires a fitted UCC27511ADBVR")
        drain = "+5V" if before_ltc else upstream
        source = "KELVIN_RAW_AFTER_INHIBIT" if before_ltc else held
        for pin in ("Q126.4", "Q126.7"):
            daughter.require_pin(pin, drain)
        for pin in ("Q126.1", "Q126.2", "Q126.5", "Q126.6", "Q126.8"):
            daughter.require_pin(pin, source)
        if before_ltc:
            daughter.require_pin("R151.1", source)
            daughter.require_pin("D180.2", "KELVIN_INHIBIT_MR")
            daughter.require_pin("D180.1", "/Kelvin UVLO reverse inhibit/DRIVER_GATE")
    daughter.require_pin("U122.3", "KELVIN_INHIBIT_MR" if before_ltc else "+5V")
    if inhibit:
        daughter.require_pin("R184.1", "+5V")
        driver_vdd = "/Kelvin UVLO reverse inhibit/DRV_VDD"
        for pin in ("R184.2", "C181.1", "C182.1", "U181.1"):
            daughter.require_pin(pin, driver_vdd)
    for network, pins in {
        "+5V": "U122.6 R158.1 R159.1 R160.1",
        "GND": "U122.2 R161.2 C120.2 C121.2 C122.2 C123.2 C127.2 C128.2 C129.2",
        held: "C120.1 C121.1 C122.1 C123.1",
        leaf + "START_CT": "R158.2 U122.4",
        leaf + "KELVIN_HOLD_EN": "U122.1 U120.12 R159.2",
        leaf + "RAW_UV": "R160.2 R161.1 U122.5",
        leaf + "HOLD_GATE": "U120.8 R154.1",
        leaf + "INRUSH_CT": "R154.2 C127.1 C128.1 C129.1",
    }.items():
        for pin in pins.split():
            daughter.require_pin(pin, network)
    for ref, ohm in {"R154": 10000, "R158": 100000, "R159": 10000,
                     "R160": 100000, "R161": 10000}.items():
        if daughter.parts[ref].dnp or daughter.resistor(ref) != ohm:
            raise ValueError(f"{ref}: held-rail ramp requires fitted {ohm} ohms")
    return inhibit


def screen(mezz, daughter, ngspice, output):
    check_pins(mezz)
    inhibit = "U120" in daughter.parts and check_held_startup(daughter)
    load_a = LOAD_A
    if daughter.pins.get("J2.9") == "DMM_FAST_CONT_N":
        moved_ma = fitted_incremental_load_ma(daughter)["5V_A"] - incremental_load_ma["5V_A"]
        load_a += moved_ma / 1000
    mezz_cap = nominal_output_capacitance(mezz, "+5V_A")
    daughter_cap = sum(nominal_output_capacitance(daughter, net)
                       for net in ("+5V", "/Fast continuity/BUF_5V"))
    distributed_cap_max = DISTRIBUTED_CAP_UPPER_FACTOR * (mezz_cap + daughter_cap)
    if inhibit:
        gate_resistance_min = 0.999 * (daughter.resistor("R188") + daughter.resistor("R189"))
        # Driver bias and effective bypass values are engineering screens.
        # Count the gate current throughout startup for a conservative overlap.
        load_a += 5.25 / gate_resistance_min + 0.001 + 0.0009
        distributed_cap_max += 3.3e-6
    # Includes initial 0.1% spread plus 25 ppm/K over a 100 K excursion.
    resistances = tuple(SET_RESISTANCE_OHM * (1 + x) for x in (-0.0035, 0.0035))
    set_currents = (98e-6 - GUARD_LEAKAGE_A, 102e-6 + GUARD_LEAKAGE_A)
    low = set_currents[0] * resistances[0] - SET_ERROR_V
    high = set_currents[1] * resistances[1] + SET_ERROR_V
    # TPS3700 Rev. G p. 6, 404 mV rising maximum; R519/R520 1% and +/−25 nA.
    monitor_v = 0.404 * (1 + 105000 * 1.01 / (10000 * 0.99)) + 25e-9 * 105000 * 1.01
    inrush_a = set_currents[1] * distributed_cap_max / SET_CAPACITANCE_LIMITS_F[0]
    input_peak_bound = load_a + INPUT_CURRENT_OVERHEAD_A + inrush_a + 0.001
    thermal_power = (SUPPLY_V[1] - low) * PASS_A + SUPPLY_V[1] * INPUT_CURRENT_OVERHEAD_A
    # 60 K/W screen versus nominal 33 K/W for MSE on the vendor copper.
    tj_c = 85 + 60 * thermal_power
    assert low > monitor_v and SUPPLY_V[0] > high + DROPOUT_SCREEN_V
    assert LOCAL_OUTPUT_CAP_MIN_F > 4.7e-6 and load_a + inrush_a < PASS_A
    assert tj_c < 125

    results = []
    for i, (vpos, cset, cout, corner, load) in enumerate(product(
            SUPPLY_V, SET_CAPACITANCE_LIMITS_F,
            (LOCAL_OUTPUT_CAP_MIN_F, distributed_cap_max), (0, 1), (0.0, load_a))):
        offset = (2 * corner - 1) * SET_ERROR_V
        deck = transient_deck(vpos, cset, cout, set_currents[corner], resistances[corner],
                              offset, load, monitor_v)
        results.append(measure(ngspice, output, f"module-analog-5v-{i:02d}", deck,
                               {"ready_at", "vout", "input_peak", "output_after_1s"}))
    ready_max = max(r["ready_at"] for r in results)
    input_max = max(r["input_peak"] for r in results)
    after_off_max = max(r["output_after_1s"] for r in results)
    settled_values = [r["vout"] for r in results]
    assert min(settled_values) > max(low - 0.02, monitor_v) and max(settled_values) <= high
    assert ready_max < 0.15
    assert input_max <= input_peak_bound
    assert after_off_max < 0.7
    held_startup = None
    if "U120" in daughter.parts:
        # Capacitor bank is switched after startup. Bound its separate ramp
        # using the LTC4376 gate-source current and effective timing capacitance.
        bank_charge_a = 17e-6 * 2.85e-3 / 4e-6
        simultaneous_a = input_peak_bound + bank_charge_a
        delayed_a = load_a + INPUT_CURRENT_OVERHEAD_A + 0.001 + bank_charge_a
        assert ready_max < .180 and delayed_a < PASS_A
        held_startup = {
            "minimum_enable_delay_ms": 180,
            "bank_effective_cap_upper_uF": 2850,
            "timing_effective_cap_lower_uF": 4,
            "maximum_added_charge_current_mA": 1000 * bank_charge_a,
            "input_current_with_overlapping_ramps_mA": 1000 * simultaneous_a,
            "input_current_with_delayed_charge_mA": 1000 * delayed_a,
        }
    return {
        "corners": len(results),
        **({"uvlo_driver_assumed_bias_max_mA": 1.0,
            "uvlo_driver_effective_bypass_screen_uF": 3.3} if inhibit else {}),
        "dc_setpoint_v": [low, high],
        "minimum_input_screen_v": SUPPLY_V[0],
        "maximum_u508_rising_threshold_v": monitor_v,
        "local_effective_cap_screen_uF": 1e6 * LOCAL_OUTPUT_CAP_MIN_F,
        "distributed_cap_upper_uF": 1e6 * distributed_cap_max,
        "max_set_rc_tau_ms": 1e3 * resistances[1] * SET_CAPACITANCE_LIMITS_F[1],
        "nominal_t90_ms": 1e3 * log(10) * SET_RESISTANCE_OHM * 0.47e-6,
        "max_rail_startup_inrush_bound_mA": 1e3 * inrush_a,
        "maximum_fitted_load_screen_mA": 1e3 * load_a,
        "max_u502_input_bound_mA": 1e3 * input_peak_bound,
        "max_u502_input_simulated_mA": 1e3 * input_max,
        "max_u508_positive_trip_time_ms": 1e3 * ready_max,
        "max_residual_5v_after_1s_off_v": after_off_max,
        "junction_temperature_screen_c": tj_c,
        **({"held_avdd_startup_screen": held_startup} if held_startup else {}),
    }


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("analog_netlist", type=Path)
    parser.add_argument("daughter_netlist", type=Path)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--ngspice", default="ngspice")
    args = parser.parse_args()
    print(json.dumps(screen(Netlist(args.analog_netlist), Netlist(args.daughter_netlist),
                            args.ngspice, args.output_dir), indent=2))
