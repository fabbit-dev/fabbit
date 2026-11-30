"""Verify the native SMA calibration window and its detection trade-off at 100 kHz."""
from argparse import ArgumentParser
from itertools import product
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "closure" / "generator"))
from lf_envelope import AGGREGATE_TOLERANCE, code_interval, generator_ac, threshold_bounds

from check import CAPTURED, read


def native_shift(path):
    pins, parts, _ = read(path)
    sheet = "/Generator driver/"
    for ref, net1, net2 in (
        ("R1735", sheet + "3V3_GEN_PROTECT", sheet + "AVG_HI"),
        ("R1744", "GND", sheet + "PORT_LO"),
        ("R1753", sheet + "3V3_GEN_PROTECT", sheet + "PORT_HI"),
        ("R1762", "GND", sheet + "AVG_LO"),
    ):
        assert (pins[ref + ".1"], pins[ref + ".2"]) == (net1, net2)
        assert parts[ref][:4] == ("42.2k", "Resistor_SMD:R_0603_1608Metric",
                                  "RT0603BRD0742K2L", "C861398"), (ref, parts[ref])
    for ref in ("R1713", "R1714", "R1715"):
        assert parts[ref][0] == "121"
    for ref in ("R1704", "R1705", "R1706"):
        assert parts[ref][0] == "133"


def evaluate():
    baseline = threshold_bounds(45_300)
    current = threshold_bounds(42_200)
    candidates = {}
    # Allow independent values for the input switch and three output switches.
    # The upper three resistances give the worst loaded transfer.
    dac_scales = ((1 - .10 - .0078) * .975, (1 + .10 + .0078) * 1.025)
    for ron_out in (23, 30, 35, 36, 37):
        transfer = 50 / (50 + .1 + (121 * (1 + AGGREGATE_TOLERANCE) + 20.4 + ron_out) / 3)
        rows = []
        for ron_in, cap, scale in product((0, 35), (16, 35), dac_scales):
            peak = generator_ac(100e3, evt=True, ron_ohm=ron_in,
                                cap_pf=cap, dac_scale=scale)["ths_peak_v"]
            rows.append({
                "input_ron_ohm": ron_in, "switch_cap_pf": cap, "dac_scale": scale,
                "modeled_full_code_amp_peak_v": peak,
                "previous_interval": code_interval(transfer, peak, baseline[0]),
                "offset_42k2_interval": code_interval(transfer, peak, current[0]),
            })
        candidates[ron_out] = rows
    assert 3.08 < current[0] < current[1] < 4.75
    assert all(row["offset_42k2_interval"] for ron, rows in candidates.items() if ron <= 35 for row in rows)
    assert all(row["previous_interval"] is None for row in candidates[35])
    assert all(row["offset_42k2_interval"] is None for row in candidates[37])
    return {"old_differential_trip_v": baseline, "new_differential_trip_v": current,
            "unclamped_25v_fault_trip_overdrive_v": 25 - 5.39 - current[1],
            "required_per_unit_calibration": True, "sine_100khz_50ohm_cases": candidates}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--native", type=Path, default=CAPTURED / "analog.xml")
    parser.add_argument("--evaluate-only", action="store_true")
    args = parser.parse_args()
    if not args.evaluate_only:
        native_shift(args.native)
    print(json.dumps(evaluate(), indent=2))
