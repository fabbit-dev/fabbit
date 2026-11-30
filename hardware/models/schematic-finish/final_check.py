"""Check the latest Fabbit schematic delta and independent ADG rail thresholds."""
from argparse import ArgumentParser
from itertools import product
from pathlib import Path
import json

from check import CAPTURED as PREVIOUS, ROOT, read

FINAL = ROOT / "build/schematic-final-20261125/native"
SMA_OFFSET = {"R1735", "R1744", "R1753", "R1762"}
MAIN_MOVED = {"U2802.1": "AUX_OUT_CLR_N", "U2803.11": "AUX_OUT_CLR_BASE_N",
              "R817.1": "EN_PP5V_SAFE"}
ANALOG_MOVED = {
    "U1614.4": "GEN_THS_PG",
    **dict.fromkeys(("U1704.11", "C1713.1"), "GEN_ADG_P"),
    **dict.fromkeys(("U1704.2", "U1704.17", "C1714.1"), "GEN_ADG_N"),
}


def equal_nodes(pins, name, members):
    for pin in members.split():
        assert pins[pin] == name, (pin, pins[pin], name)


def captured_delta(previous, final):
    summary = {}
    for board in ("main", "analog"):
        old_pins, old_parts, old_sheets = read(previous / f"{board}.xml")
        pins, parts, sheets = read(final / f"{board}.xml")
        expected = dict(MAIN_MOVED if board == "main" else ANALOG_MOVED)
        exposed = ("A_RAW_12V",) if board == "main" else ("GEN_P_LDO_IN", "GEN_RAW_N10V7")
        for net in exposed:
            expected.update({pin: net for pin, old_name in old_pins.items() if old_name.endswith("/" + net)})
        actual = {pin: pins.get(pin) for pin, net in old_pins.items() if pins.get(pin) != net}
        assert actual == expected, (board, actual.keys() ^ expected.keys(), actual)
        assert old_parts.keys() <= parts.keys()
        expected_edit = set() if board == "main" else SMA_OFFSET
        assert {ref for ref in old_parts if old_parts[ref] != parts[ref]} == expected_edit
        assert all((old_parts[ref][1], old_parts[ref][4]) == (parts[ref][1], parts[ref][4])
                   for ref in old_parts)
        assert sheets == old_sheets + (2 if board == "main" else 1)
        if board == "main":
            equal_nodes(pins, "PP5V_READY", "U2702.1 U2702.7 U904.18 U2901.2")
            equal_nodes(pins, "PP5V", "U802.6 U601.34 R2901.1")
            equal_nodes(pins, "/Power supervision/PP5V_BAD_CLK", "U2901.4 U2902.3")
            equal_nodes(pins, "EN_PP5V_GUARDED", "U2806.4 U2902.1 U2903.1")
            equal_nodes(pins, "/Power supervision/PP5V_FAULT_N", "U2902.6 U2903.2")
            equal_nodes(pins, "EN_PP5V_SAFE", "U2903.4 R817.1")
            equal_nodes(pins, "EN_GEN_AUX_RAW", "U2801.9 U2601.7 U2904.3")
            equal_nodes(pins, "A_RAW_12V", "U2601.6 U2602.1 R2902.1")
            equal_nodes(pins, "/Power supervision/AUX_RAW_SENSE", "R2902.2 R2903.1 C2906.1 U2904.5")
            equal_nodes(pins, "/Power supervision/AUX_RAW_PG", "U2904.1 R2904.2 U2905.3")
            equal_nodes(pins, "AUX_OUT_CLR_BASE_N", "U2803.11 U2905.6")
            equal_nodes(pins, "AUX_OUT_CLR_N", "U2905.4 U2802.1")
            equal_nodes(pins, "EN_GEN_AUX_OUT", "U2802.5 U2602.6 R2905.1")
            equal_nodes(pins, "PD_SINK", "U601.20 R3001.1")
            equal_nodes(pins, "/PD Sink loss/PD_SENSE", "R3001.2 R3002.1 C3006.1 U3001.5")
            equal_nodes(pins, "/PD Sink loss/PD_PRESENT", "U3001.1 R3003.2 U3002.2")
            equal_nodes(pins, "/PD Sink loss/PD_ABSENT", "U3002.4 U3003.3 U3005.1")
            equal_nodes(pins, "/PD Sink loss/PD_ABSENCE_PG", "U3003.1 R3004.2 U3004.2")
            equal_nodes(pins, "/PD Sink loss/PD_PRIOR", "U3004.4 U3005.2")
            equal_nodes(pins, "MEZZ_VSYS_FLT_N", "U805.4 U2805.1 U904.11 U3005.4")
            assert parts["U2902"][2] == "SN74HCS74PWR"
            assert parts["R2901"][2] == "CRCW2512100RFKEG"
        else:
            equal_nodes(pins, "GEN_P_LDO_IN", "U1603.7 U1603.8 R3101.2")
            equal_nodes(pins, "GEN_RAW_N10V7", "U1602.1 U1604.6 U1604.7 R3102.2")
            equal_nodes(pins, "GEN_ADG_P", "U1704.11 R3101.1 R3103.1 C1713.1 C3101.1 C3102.1")
            equal_nodes(pins, "GEN_ADG_N", "U1704.2 U1704.17 R3102.1 R3106.1 C1714.1 C3103.1 C3104.1")
            equal_nodes(pins, "GEN_THS_PG", "U1614.4 U3104.6")
            equal_nodes(pins, "/Generator switch supply/ADG_PG", "U3102.1 U3102.7 U3103.1 R3112.2 U3104.3")
            equal_nodes(pins, "GEN_DRV_PG", "U3104.4 R1624.1 U1707.6 U1710.1 U1716.6")
            assert all(parts[f"C310{i}"][2] == "GRM31CR71E106KA12L" for i in (1, 2, 3, 4))
            assert parts["R3108"][2] == "RT0603BRD0746K4L"
        summary[board] = dict(pins=len(pins), components=len(parts), sheets=sheets,
                             new_pins=len(pins.keys()-old_pins.keys()),
                             new_components=len(parts.keys()-old_parts.keys()),
                             moved_pins=actual, old_part_nominal_changes=sorted(expected_edit))
    return summary


def adg_rail_limits():
    tolerance = (1 - .0035, 1 + .0035)  # ±0.1%, ±25 ppm/K over 100 K
    ref_limits = (1.2475, 1.2525)
    positive, negative, reference = [], [], []
    for a, b, c, d, ref, offset in product(*([tolerance] * 4), ref_limits, (-.005, .005)):
        positive.append((ref + offset) * (1 + 70_590*a / (10_000*b)))
        factor = 100_000*a / (10_000*b)
        threshold = ref*10_000*d / (46_400*c + 10_000*d) + offset
        negative.append(ref*factor - (1 + factor)*threshold)
    for a, b, threshold, leakage in product(tolerance, tolerance, (.3969, .4131), (-25e-9, 25e-9)):
        reference.append(threshold * (1 + 19_100*a/(10_000*b)) + 19_100*a*leakage)
    local_min = 10.38 - 47*1.02*.0022
    release_max = max(reference) * 1.03
    assert min(positive + negative) > 9.900
    assert local_min - max(positive + negative) > .050
    assert release_max < ref_limits[0]
    return dict(positive_threshold_v=[min(positive), max(positive)],
                negative_magnitude_threshold_v=[min(negative), max(negative)],
                minimum_local_supply_v=local_min,
                static_supply_margin_v=local_min - max(positive + negative),
                reference_release_upper_v=release_max, assumed_reference_min_v=ref_limits[0])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, default=PREVIOUS)
    parser.add_argument("--final", type=Path, default=FINAL)
    args = parser.parse_args()
    print(json.dumps({"native_delta": captured_delta(args.previous, args.final),
                      "adg_monitor": adg_rail_limits()}, indent=2))
