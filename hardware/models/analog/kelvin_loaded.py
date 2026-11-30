"""Transient Kelvin J1 model with a closed preload relay and a passive four-wire DUT."""
from itertools import product

from analog.resistance_ranges import (
    HELD_AVDD, has_derived_sense_bias, has_held_sense, kelvin_tap_nets, verify_kelvin, verify_xml,
)
from closure.kelvin.fast_continuity import fitted_incremental_load_ma
from closure.power.module_analog_5v import check_pins as check_lt3042_pins
from netlist import Netlist
from spice import measure


def supply_screen(mezz, daughter):
    """Cold-coil load scenario, separately for the fitted mezzanine variant."""
    base_parts = {"U801": "DAC904", "U805": "OPA695", "U1001": "ADS1220",
                  "U1002": "REF5025", "U1003": "OPA197"}
    for ref, mpn in base_parts.items():
        if mezz.parts[ref].dnp or not mezz.parts[ref].value.startswith(mpn):
            raise ValueError(f"Uncharacterized +5V_A population at {ref}")
    for pin in ("U801.24", "U805.6", "U1001.12", "U1002.2",
                "U1003.5", "J1001.2"):
        mezz.require_pin(pin, "+5V_A")
    regulator = positive_regulator(mezz)
    relay_resistances = {"117-2-A-5/2D": 250, "109-1-A-5L/2D": 1000}
    coils = {ref: relay_resistances[part.value] for ref, part in daughter.parts.items()
             if ref.startswith("K") and not part.dnp}
    # Design scenario, not a supplier tolerance guarantee.
    cold_factor = 0.90 * (1 + 0.004 * (-20 - 25))
    coils_ma = sum(5220 / (r * cold_factor) for r in coils.values())
    # U805, U1001..3 and their load, static dividers and active Kelvin ADC.
    fixed_ma = 18 + 1 + 1.2 + 1.5 + 0.30 + 5.23 + 0.225 + 2.67 + regulator["incremental_output_ma"]
    if has_derived_sense_bias("Kelvin daughter", daughter.parts):
        fixed_ma += 0.054  # Divider at 5.22 V, including resistor drift.
    fast_load = None
    if daughter.pins.get("J2.9") == "DMM_FAST_CONT_N":
        fast_load = fitted_incremental_load_ma(daughter)
        fixed_ma += fast_load["5V_A"]
    scope_ma = 0
    if not mezz.parts["R1403"].dnp:
        mezz.require_pin("R1471.2", "GND")
        scope_supply = mezz.pins["R1403.2"]
        for pin in ("U1406.8", "U1409.6", "U1410.6", "R1471.1"):
            mezz.require_pin(pin, scope_supply)
        # Two enabled OPA695s, two OPA197 channels, R1471 to ground allowance.
        scope_ma = 2 * 18 + 2 * 1.5 + 5220 / mezz.resistor("R1471")
    split_supply = "U1413" in mezz.parts
    if split_supply:
        for ref in ("U1413", "R1473", "R1474", "C1417", "C1418", "C1419", "C1429"):
            if mezz.parts[ref].dnp:
                raise ValueError(f"{ref} missing from dedicated scope supply")
        if not mezz.parts["U1413"].value.startswith("TPS7A4901"):
            raise ValueError("Scope regulator has not been characterized")
        out = "/Scope input buffers, EVT/SCOPE_GAIN_5V"
        fb = mezz.pins["U1413.2"]
        # Distinct output, feedback and NR nodes. Equality-only pin checks
        # would otherwise pass a short that collapsed two of these nets.
        nodes = (out, fb, mezz.pins["U1413.6"], "PWR_VPOS", "+5V_A", "GND")
        if len(set(nodes)) != len(nodes):
            raise ValueError("Scope regulator signal or supply nodes shorted")
        for pin in ("U1413.3", "U1413.7"):
            if not mezz.pins[pin].startswith("unconnected-"):
                raise ValueError(f"{pin} must remain unconnected")
        for pin in ("U1413.1", "R1403.1", "C1418.1", "R1473.1", "C1419.1"):
            mezz.require_pin(pin, out)
        for pin in ("U1413.5", "U1413.8", "C1417.1"):
            mezz.require_pin(pin, "PWR_VPOS")
        for pin in ("U1413.4", "U1413.9", "C1417.2", "C1418.2", "R1474.2", "C1429.2"):
            mezz.require_pin(pin, "GND")
        for pin in ("R1473.2", "R1474.1", "C1419.2"):
            mezz.require_pin(pin, fb)
        mezz.require_pin("C1429.1", mezz.pins["U1413.6"])
        if (mezz.resistor("R1473"), mezz.resistor("R1474")) != (32400, 10000):
            raise ValueError("Scope regulator feedback network changed")
    else:
        mezz.require_pin("R1403.1", "+5V_A")
    shared_scope_ma = 0 if split_supply else scope_ma
    demand = coils_ma + fixed_ma + shared_scope_ma + 30 + 45
    legacy_budget = {"headroom_to_150ma": 150 - demand} if regulator["rated_output_ma"] == 150 else {}
    return {"coil_resistances_ohm": coils, "cold_coils_ma": coils_ma, "fast_continuity_ma": fast_load,
            "positive_regulator": regulator, "headroom_ma": regulator["rated_output_ma"] - demand,
            "scope_quiescent_and_bias_allowance_ma": scope_ma,
            "scope_powered_by": "U1413" if split_supply else "U502",
            "active_dac_45ma_output_scenario_ma": demand,
            **legacy_budget,
            "dac_powerdown_9ma_no_output_drive_ma": coils_ma + fixed_ma + shared_scope_ma + 9,
            "qualification": "Engineering screen; scope signal current, supply transients, "
                             "PCB thermal resistance and device-specific maxima are unverified."}


def positive_regulator(mezz):
    regulator = mezz.parts["U502"]
    if regulator.dnp:
        raise ValueError("Missing +5V_A regulator U502")
    if regulator.mpn == "LT3042IMSE#TRPBF":
        check_lt3042_pins(mezz)
        if mezz.parts["C516"].mpn != "GRM32ER71E226KE15L":
            raise ValueError("Uncharacterized LT3042 output capacitor")
        return {"mpn": regulator.mpn, "rated_output_ma": 200,
                "incremental_output_ma": .4, "preregulator_ground_and_set_ma": 13.11,
                "base_positive_target_v": 4.86611, "base_positive_tau_s": .030045}
    if regulator.mpn != "TPS7A4901DGNR":
        raise ValueError(f"Uncharacterized +5V_A regulator {regulator.mpn}")
    mezz.require_pin("U502.1", "+5V_A")
    return {"mpn": regulator.mpn, "rated_output_ma": 150,
            "incremental_output_ma": 0., "preregulator_ground_and_set_ma": 0.}


def simulate(path, executable, out):
    """Sweep component and cable corners after the instrument has entered continuity mode."""
    if verify_kelvin(path) != "4.7M":
        raise ValueError(f"{path}: continuity model expects a 4.7 MΩ positive sense pull")
    daughter = Netlist(path)
    fast = daughter.pins.get("J2.9") == "DMM_FAST_CONT_N"
    held = has_held_sense(path, daughter.parts)
    derived = has_derived_sense_bias(path, daughter.parts)
    avdd = HELD_AVDD if held else "+5V"
    diff_cap = "470pF" if fast else "1nF"
    for ref in ("K1", "K2", "K3", "K4", "K5", "Q1", "Q2", "R1", "R2", "R3", "R4", "R5", "R11", "R12", "C3", "U1", "U2"):
        if daughter.parts[ref].dnp:
            raise ValueError(f"{ref} is required for continuity mode")
    verify_xml(path, kelvin_tap_nets({
        "/SHUNT_H": ("K3.1", "R1.1", "U1.11"),
        "+5V": ("K1.2", "K2.2", "K3.2", "K4.2", "K5.2"),
        "Net-(K3-COIL_NEG)": ("K3.3", "Q2.3"),
        "Net-(K3-NO_TO)": ("K3.4", "R12.1"),
        "/IDAC2_COIL_GATE": ("R11.1", "Q2.1", "U1.9"),
        "/COIL_RETURN": ("Q2.2", "Q1.3", "K1.3", "K2.3", "K4.3", "K5.3"),
        "GND": ("Q1.2", "R11.2", "R12.2"),
        "/ADC_DRDY_N": ("U1.14", "TP1.1"),
    }, fast), {**dict.fromkeys(("K1", "K2", "K3", "K4", "K5"), "109-1-A-5L/2D"),
               "C3": diff_cap, "Q1": "AO3400A", "Q2": "AO3400A",
               "R11": "3.00k", "R12": "3.16k"})
    daughter.require_pin("U1.12", avdd)
    cases = []
    negative_bias = (
        f"RbiasTop v5 v3 {daughter.resistor('R13')}\nRbiasBottom v3 0 {daughter.resistor('R14')}"
        if derived else "Vdv v3 0 3.3"
    )
    r2, r3, r4, r5 = [daughter.resistor(ref) for ref in ("R2", "R3", "R4", "R5")]
    if held:
        # Filter caps sit on the probe side of the ADS1220 series resistors.
        # Ten pF represents residual input-to-input coupling in the model.
        filters = f"""Cpos ps 0 470p
Cneg ns 0 15n
RposADC ps ap {daughter.resistor('R156')}
RnegADC ns an {daughter.resistor('R157')}
Cdiff ap an 10p"""
        pos_filter, neg_filter = "ps", "ns"
        cable_node_a, cable_node_b = "p", "n"
        cable_values_pf = (50, 750)
    else:
        filters = "Cdiff ap an " + ("1n" if diff_cap == "1nF" else "470p")
        pos_filter, neg_filter = "ap", "an"
        cable_node_a, cable_node_b = "h", "0"
        cable_values_pf = (50, 1050)
    # R12 ±1% and 0–1 Ω relay contact, R1 ±0.1%, IDAC ±6%.
    for number, (idac, ballast, shunt, lead, rdut, cable_pf) in enumerate(product(
            (0.00094, 0.00106), (3128.4, 3192.6), (299.7, 300.3),
            (0.05, 10), (0.001, 29.4, 30.6), cable_values_pf)):
        deck = f"""Kelvin J1 contact closure, linear regulated IDAC, no acoustic or ADC model
Iadc 0 h {idac}
Rload h 0 {ballast}
Rsh h l {shunt}
RforceP l p {lead}
RforceN n 0 {lead}
RsenP p {pos_filter} {r2}
RsenN n {neg_filter} {r3}
Vav v5 0 4.75
{negative_bias}
RbiasP {pos_filter} v5 {r4}
RbiasN {neg_filter} v3 {r5}
{filters}
Ccable {cable_node_a} {cable_node_b} {cable_pf}p
Vs ctrl 0 pulse(0 1 50u 1n 1n 1m 2m)
Scontact p r ctrl 0 contact
.model contact sw(ron=0.001 roff=1e12 vt=0.5 vh=0.05)
Rdut r n {rdut}
Esh measured_sh 0 h l 1
Esense measured_dut 0 ap an 1
.tran 0.05u 150u
.meas tran vopen find v(h) at=49u
.meas tran vclosed find v(h) at=149u
.meas tran vsh find v(measured_sh) at=149u
.meas tran vsense find v(measured_dut) at=149u
.meas tran vearly find v(h) at=55u
.end
"""
        v = measure(executable, out, f'case-{number:03}', deck,
                    {'vopen', 'vclosed', 'vsh', 'vsense', 'vearly'})
        ohms = 300 * v['vsense'] / v['vsh']
        if not (v['vopen'] < 4.75 - 0.9 and abs(v['vearly'] - v['vclosed']) < 0.005
                and (ohms < 30) == (rdut < 30)):
            raise ValueError(f"Kelvin contact case {number} failed: DUT {rdut} Ω, estimate {ohms} Ω, {v}")
        cases.append(dict(idac_A=idac, ballast_ohm=ballast, shunt_ohm=shunt, lead_ohm=lead,
                          dut_ohm=rdut, cable_pF=cable_pf, estimated_ohm=ohms, **v))
    return {
        "cases": len(cases),
        "open_V": [min(c["vopen"] for c in cases), max(c["vopen"] for c in cases)],
        "max_residual_at_5us_V": max(abs(c["vearly"] - c["vclosed"]) for c in cases),
        "sense_filter": "split to ground, isolated ADC inputs" if held else "differential capacitor",
        "qualification": "Preloaded ADC current assumed regulated. Passive four-wire switch, "
                         "specified lead and capacitance corners. No relay bounce, ADC dynamics or audio.",
    }
