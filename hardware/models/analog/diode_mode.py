#!/usr/bin/env python3
"""DC corners and transient sensitivity for a passive 4 V / 1 mA diode tester.

Run with python3 and ngspice. Behavioral INA190/OPA391/PMV65XP/TMUX1574
approximations expose model assumptions explicitly; they are not vendor models.
The optional output directory retains the decks and simulator logs.
"""

import argparse
import itertools
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path


def dc_corners():
    currents = []
    headroom = []
    for supply, reference, gain, sense_r, offset, amp_offset, ballast, path in itertools.product(
        (4.75, 5.25), (2.4975, 2.5025), (24.925, 25.075), (99.9, 100.1),
        (-25e-6, 25e-6), (-120e-6, 120e-6), (465.3, 474.7), (0, 20),
    ):
        current = ((reference - amp_offset) / gain - offset) / sense_r
        currents.append(current)
        headroom.append(supply - 4.0 - current * (sense_r + ballast + path))
    return {
        "corners": len(currents),
        "min_current_ma": min(currents) * 1000,
        "max_current_ma": max(currents) * 1000,
        "min_4v_pass_headroom_mv": min(headroom) * 1000,
        "fully_on_short_ceiling_ma": 5250 / (99.9 + 465.3),
    }


def pulse(initial, events):
    value_before = initial
    points = [(0, initial)]
    for time, value in events:
        points.extend(((time - 0.000001, value_before), (time, value)))
        value_before = value
    return "PWL(" + " ".join(f"{t:.8f} {value}" for t, value in points) + ")"


def deck(load_events, enable_events, supply, sensor_tau, gate_tau, control_tau, load_cap):
    load = pulse(1, load_events)
    enable = pulse(0, enable_events)
    # Idealized DUT has 4 V at 1 mA and 20 ohms incremental resistance.
    # Switch command 0 = open, 1 = diode, 2 = short.
    return f"""Fabbit diode mode sensitivity
Vdd avdd 0 {supply}
Vref ref 0 2.5
Ven en 0 {enable}
Vload mode 0 {load}
Vrs avdd sensehi 0
Rs sensehi source 100
Rball drain selector 470
Sforce selector dut en 0 force_sw
.model force_sw sw(ron=4.5 roff=50meg vt=0.5 vh=0.02)
Cdut dut 0 {load_cap}
Rdutleak dut 0 50meg
Vdut dut cathode 0
Bload cathode 0 I={{min(max(v(mode)-1,0),1)*v(cathode)
+ + max(1-abs(v(mode)-1),0)*max((v(cathode)-3.98)/20,0)}}
* Gate command polarity is inverted: rising command models increasing |Vgs|.
* Saturated actuator conductance is illustrative at the small-current bias.
Bpass source drain I={{max(v(source,drain),0)*min(max((v(gate)-0.7)*0.04,0),5)}}
Rgate state gate 1k
Cgate gate 0 {gate_tau / 1000}
Bina raw 0 V={{min(max(25*v(sensehi,source),0),v(avdd))}}
Rina raw sensed 1k
Cina sensed 0 {sensor_tau / 1000}
* Integrator with finite output and reset when force is disabled.
Bctrl 0 state I={{(v(en)<0.5) ? -v(state)/10 : max(min((v(ref)-v(sensed))/1000,(v(avdd)-v(state))/10),-v(state)/10)}}
Cctrl state 0 {control_tau / 1000}
.options reltol=0.0001 method=gear
.tran 1u 45m 0 1u
.meas tran idle FIND i(Vdut) AT=1m
.meas tran initial MAX i(Vdut) FROM=2m TO=9m
.meas tran settled FIND i(Vdut) AT=11m
.meas tran settled_v FIND v(dut) AT=11m
.meas tran during_event MAX i(Vdut) FROM=12m TO=24m
.meas tran final_peak MAX i(Vdut) FROM=25m TO=40m
.meas tran final_current FIND i(Vdut) AT=43m
.meas tran final_voltage FIND v(dut) AT=43m
.meas tran source_peak MAX i(Vrs) FROM=0 TO=45m
.end
"""


SELECTOR = {
    "mpn": "TMUX1574PWR",
    "power": {"16": "+5V_A", "8": "GND"},
    "control": {
        "1": "SEL, pulled low; low Kelvin, high diode",
        "15": "EN_N, 10 kΩ pull-up to +5V_A, open-drain SN74LVC1G06DBVR",
        "permit": "100 kΩ pull-down; assert only with rails and selected source valid",
    },
    "signals": {
        "D1.4": "FORCE_P",
        "S1A.2": "Kelvin IDAC through 300 Ω shunt",
        "S1B.3": "Diode current source after 470 Ω ballast",
        "D2.7": "ADS1220 AIN0",
        "S2A.5": "Kelvin SHUNT_H",
        "S2B.6": "Diode INA190A1 output",
        "D3.9": "ADS1220 AIN1",
        "S3A.11": "Kelvin SHUNT_L",
        "S3B.10": "2.500 V reference",
    },
    "current_checks": {
        "kelvin": "Read SHUNT_H minus SHUNT_L through the existing ADC path",
        "diode": "Read INA190A1 output against AVSS; separately read 2.500 V reference",
        "disabled": "Force and current-read switches open; reject stale ADC samples",
    },
    "sequence": "Disable both sources and assert EN_N before changing SEL; qualify rails and settle before re-enabling.",
    "limits": {"ron_max_ohm": 4.5, "break_before_make_typ_ns": 0.5},
}


MEASURES = ("idle", "initial", "settled", "settled_v", "during_event", "final_peak",
            "final_current", "final_voltage", "source_peak")
SCENARIOS = {
    "diode_at_enable": ((), ((0.002, 1),)),
    "open_before_settle": (((0.003, 0), (0.025, 1)), ((0.002, 1),)),
    "short_before_settle": (((0.003, 2), (0.025, 1)), ((0.002, 1),)),
    "open_after_settle": (((0.012, 0), (0.025, 1)), ((0.002, 1),)),
    "short_after_settle": (((0.012, 2), (0.025, 1)), ((0.002, 1),)),
    "short_after_open": (((0.012, 0), (0.025, 2)), ((0.002, 1),)),
    "open_and_inhibit": (
        ((0.012, 0), (0.025, 2)), ((0.002, 1), (0.0122, 0), (0.026, 1)),
    ),
}
ASSUMPTIONS = {
    "fast": (4.75, 5e-6, 1e-6, 1e-3, 100e-12),
    "slow": (5.25, 50e-6, 10e-6, 1e-3, 1000e-12),
    "slower_controller": (5.25, 50e-6, 10e-6, 3e-3, 1000e-12),
}


def run_spice(directory, executable):
    directory.mkdir(parents=True, exist_ok=True)
    results = []
    for scenario, events in SCENARIOS.items():
        for assumption, parameters in ASSUMPTIONS.items():
            circuit = directory / f"{scenario}-{assumption}.cir"
            circuit.write_text(deck(*events, *parameters), encoding="utf-8")
            process = subprocess.run(
                [executable, "-b", str(circuit)],
                check=False, capture_output=True, text=True, timeout=30,
            )
            output = process.stdout + process.stderr
            circuit.with_suffix(".log").write_text(output, encoding="utf-8")
            values = {
                name: float(value)
                for name, value in re.findall(r"(?m)^([a-z_]+)\s*=\s*([\deE.+-]+)", output)
                if name in MEASURES
            }
            if process.returncode or values.keys() != set(MEASURES):
                raise RuntimeError(f"Failed measurements for {scenario}/{assumption}:\n{output}")
            results.append({
                "scenario": scenario,
                "assumption": assumption,
                "current_ma": {
                    name: values[name] * 1000 for name in MEASURES
                    if name not in ("settled_v", "final_voltage")
                },
                "settled_voltage_v": values["settled_v"],
                "final_voltage_v": values["final_voltage"],
            })
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ngspice", default="ngspice")
    parser.add_argument("--keep-decks", type=Path)
    args = parser.parse_args()
    executable = shutil.which(args.ngspice)
    if executable is None:
        parser.error("ngspice executable not found")
    with tempfile.TemporaryDirectory(prefix="fabbit-diode-") as directory:
        results = run_spice(args.keep_decks or Path(directory), executable)
    dc = dc_corners()
    for run in results:
        currents = run["current_ma"]
        if abs(currents["idle"]) >= 0.001:
            raise RuntimeError(f"Startup inhibit model failed: {run}")
        if currents["source_peak"] > dc["fully_on_short_ceiling_ma"]:
            raise RuntimeError(f"Behavioral source exceeds the resistor bound: {run}")
        if run["scenario"] == "diode_at_enable" and not (
            0.99 <= currents["final_current"] <= 1.01
            and 3.999 <= run["final_voltage_v"] <= 4.001
        ):
            raise RuntimeError(f"Nominal diode failed to settle: {run}")
    print(json.dumps({
        "dc": dc,
        "selector": SELECTOR,
        "transient_source_1ma_envelope": {
            "upper_ma": 1.05,
            "status": "PASS" if all(
                run["current_ma"]["source_peak"] <= 1.05 for run in results
            ) else "FAIL",
        },
        "behavioral_only": True,
        "notes": [
            "DUT peak includes discharge of modeled capacitance at the connector.",
            "The 1-ohm short with a 1-us transition does not bound real discharge peaks.",
            "Only source current is bounded by the supply and ballast resistances.",
            "No production timing or 1 mA transient current guarantee.",
        ],
        "vendor_models": {
            "INA190A1": "TI SBOMB97, download denied (HTTP 403)",
            "OPA391": "TI SBOMBK1, download denied (HTTP 403)",
            "PMV65XP": "No verified vendor file used",
            "TMUX1574": "Resistive switch approximation",
        },
        "parameters_supply_sensor_gate_controller_cap": ASSUMPTIONS,
        "transients": results,
    }, indent=2))


if __name__ == "__main__":
    main()
