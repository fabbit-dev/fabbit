"""Check the captured P2 isolation, independent coil veto and pre-applied −15 V model."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
from xml.etree import ElementTree


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / "hardware/models"))
from power.power_model import verify_netlist


def check(native):
    summary = verify_netlist(native)
    assert summary["p2_relay_isolation"]
    root = ElementTree.parse(native)
    groups = {element.get("name"): {f"{p.get('ref')}.{p.get('pin')}" for p in element}
              for element in root.findall("nets/net")}
    assert groups["LAB_P2_ISO"] == {"K3201.8", "R3205.1", *(f"Q1409.{p}" for p in range(5, 9))}
    assert groups["LAB_P2"] == {"J1401.2", "K3201.5", "D1407.1", "R1943.1", "R1947.1",
                               "R3201.1", "R3208.1", *(f"R{n}.2" for n in range(1458, 1462))}

    assert groups["/P2 isolation/P2_COIL_HIGH"] == {"U3206.3", "K3201.1", "D3203.1"}
    assert groups["/P2 isolation/P2_COIL_LOW"] == {"Q3201.3", "K3201.2", "D3203.2"}

    values = {c.get("ref"): c.findtext("value").split() for c in root.findall("components/comp")}
    deck = HERE / "preapplied-relay.cir"
    deck_resistors = {name: float(ohms) for name, ohms in re.findall(
        r"^(R\w+) \w+ \w+ (\d+(?:\.\d+)?)$", deck.read_text(), re.M)}
    sense_filters = (("R1954", "LAB_X", "INP", "10", "Rinp"),
                     ("R1955", "LAB_A", "INN", "9", "Rinn"),
                     ("R1956", "LAB_X", "VBUS", "8", "Rvbus"))
    for ref, source, sense, pin, deck_ref in sense_filters:
        assert f"{ref}.1" in groups[source]
        assert groups[f"/Lab measurement/LAB_INA228_{sense}"] == {f"{ref}.2", f"U1901.{pin}"}
        value, tolerance = values[ref][:2]
        nominal_ohms = float(value[:-1]) * {"R": 1, "k": 1000}[value[-1]]
        max_ohms = nominal_ohms * (1 + float(tolerance.removesuffix("%")) / 100)
        assert abs(deck_resistors[deck_ref] - max_ohms) < 1e-6, f"{deck_ref} diverges from {ref} upper limit"

    # Open U3206 limits current even if Q3201 is forced on. The data sheet
    # specifies 1 µA at 25 °C. Qualify 100 µA separately across temperature.
    coil_min_ohm, coil_max_ohm = 1309 * .90, 1309 * 1.10
    hot_r_factor = 1 + .00393 * (85 - 23)
    cold_r_factor = 1 + .00393 * (-40 - 23)
    hot_coil_max_v = .0001 * coil_max_ohm * hot_r_factor
    cold_coil_max_a = 12.37 / (coil_min_ohm * cold_r_factor)
    assert hot_coil_max_v < .180 and cold_coil_max_a < .100
    # 16 Ω CPC on-resistance applies at 25 °C within one second. With a
    # measured continuous-hot cap of 20 Ω, estimate the remaining pickup margin.
    series_hot_ohm = 20 + .25
    pickup_at_23_v = .72 * 12  # Omron's stricter check for sideways mounting.
    estimated_hot_pickup_v = pickup_at_23_v * hot_r_factor + pickup_at_23_v / coil_min_ohm * series_hot_ohm
    coil_supply_margin_v = 11.53 - estimated_hot_pickup_v
    assert coil_supply_margin_v > 0
    drive_gate_v = (3.15 - .1) * 9800 / (4700 * 1.02 + 9800)
    assert drive_gate_v > 1.8
    forward_drop_budget_v = 15 - .005 * 2000 * 1.02
    power_at_clamp_w = 24.4**2 / (2000 * .98)
    assert forward_drop_budget_v >= 4.75 and power_at_clamp_w < .4

    def spice(deck):
        return subprocess.run(["ngspice", "-b", str(HERE / deck)], check=True, text=True,
                              capture_output=True, timeout=30).stdout

    coil = {key: float(value) for key, value in re.findall(
        r"^([a-z_]+)\s*=\s*([-+.\deE]+)", spice("coil-cutout.cir"), re.M)}
    assert coil["preapplied_max_a"] < .000105 and coil["final_current_a"] < .000105
    assert .0067 < coil["energized_a"] < .0071
    assert 12.37 < coil["opening_opt_peak_v"] < 13
    assert -.6 < coil["opening_coil_min_v"] < -.2

    matches = re.findall(r"v\((\w+)\)\s*=\s*([-+.\deE]+)", spice("preapplied-relay.cir"))
    assert len(matches) == 16
    open_s1, closed_s1 = (dict((name, float(voltage)) for name, voltage in matches[start:start + 8])
                          for start in (0, 8))
    worst_v = min(*open_s1.values(), *closed_s1.values()) - .025
    assert worst_v > -.3
    return {"pin_assignments": summary["pin_assignments"], "open_s1_v": open_s1, "closed_s1_v": closed_s1,
            "absolute_limit_margin_v": .3 + worst_v, "coil_v_when_forced_on_at_hot_leakage_bound": hot_coil_max_v,
            "coil_cold_current_upper_a": cold_coil_max_a, "estimated_hot_pickup_margin_v": coil_supply_margin_v,
            "normal_gate_v_min": drive_gate_v, "forward_drop_budget_v": forward_drop_budget_v,
            "r3208_max_w_at_modeled_tvs_clamp": power_at_clamp_w, "coil_ngspice": coil}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    print(json.dumps(check(parser.parse_args().native), indent=2))
