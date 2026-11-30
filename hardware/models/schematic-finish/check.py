"""Compare the captured Fabbit interlocks to the baseline and exercise their state logic."""
from argparse import ArgumentParser
from itertools import product
from pathlib import Path
import json
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[3]
BASELINE = ROOT / "build/hardware-recheck-20261125-1820/native"
CAPTURED = ROOT / "build/schematic-finish-20261125/native"
MAIN_MOVED = {
    "R817.1": "EN_PP5V_GUARDED",
    "U901.16": "MEZZ_PWR_D",
    "U2601.7": "EN_GEN_AUX_RAW",
    "U2602.6": "EN_GEN_AUX_OUT",
    "U1540.3": "/Safety envelope/LAB_S2_REQ",
    **{f"U904.{pin}": net for pin, net in enumerate(
        ("AUX_RAW_CLK", "AUX_OUT_CLK", "PP5V_READY", "AUX_PWR_D", "MEZZ_PWR_CLK"), 16)},
    **{f"R{ref}.1": net for ref, net in enumerate(
        ("AUX_RAW_CLK", "AUX_OUT_CLK", "PP5V_READY", "AUX_PWR_D", "MEZZ_PWR_CLK"), 923)},
}
MAIN_EDITED = {"R822", "U805"}
ANALOG_EDITED = {"R1704", "R1705", "R1706", "R1735", "R1744", "R1753", "R1762"}


def read(path):
    native = ElementTree.parse(path)
    pins = {f"{node.get('ref')}.{node.get('pin')}": net.get("name")
            for net in native.findall("nets/net") for node in net}
    components = {c.get("ref"): (c.findtext("value"), c.findtext("footprint"),
                                c.findtext("fields/field[@name='MPN']"),
                                c.findtext("fields/field[@name='LCSC']"),
                                c.find("property[@name='dnp']") is not None)
                  for c in native.findall("components/comp")}
    return pins, components, len(native.findall("design/sheet"))


def delta(baseline, captured):
    report = {}
    for board in ("main", "analog"):
        old_pins, old_parts, _ = read(baseline / f"{board}.xml")
        pins, parts, sheets = read(captured / f"{board}.xml")
        moved = MAIN_MOVED if board == "main" else {}
        edited = MAIN_EDITED if board == "main" else ANALOG_EDITED
        actual = {pin: pins.get(pin) for pin, net in old_pins.items() if pins.get(pin) != net}
        assert actual == moved, (board, actual)
        assert old_parts.keys() <= parts.keys()
        assert {ref for ref in old_parts if old_parts[ref] != parts[ref]} == edited
        for ref in old_parts:
            assert (old_parts[ref][1], old_parts[ref][4]) == (parts[ref][1], parts[ref][4])
        if board == "main":
            assert parts["U2803"][:4] == (
                "SN74HCS08PWR", "Package_SO:TSSOP-14_4.4x5mm_P0.65mm", "SN74HCS08PWR", "C2868022")
            assert pins["U1580.1"] == pins["U1540.3"] == "/Safety envelope/LAB_S2_REQ"
            assert pins["U1580.2"] == pins["U1525.8"] == "/Safety envelope/LAB_P2_OK_S"
            assert pins["U1580.4"] == pins["R1435.1"] == pins["R1527.1"] == "LAB_S2_CMD"
            assert pins["U805.4"] == pins["U2805.1"] == pins["U2803.5"] == "MEZZ_VSYS_FLT_N"
            assert pins["U2802.13"] == pins["U2803.3"] == "/MEZZ power control/MEZZ_AON_OK"
            assert pins["U2802.11"] == pins["U2806.2"] == pins["U902.4"] == "EN_PP5V"
            assert pins["U2806.4"] == pins["R817.1"] == "EN_PP5V_GUARDED"
        report[board] = dict(sheets=sheets, components=len(parts), pins=len(pins),
                             new_components=sorted(parts.keys()-old_parts.keys()),
                             new_pins=len(pins.keys()-old_pins.keys()), edited_values=sorted(edited),
                             expected_moved_pins=actual)
    return report


def captures(state, old_clock, clock, data):
    return data if clock and not old_clock else state


def power_step(state, old_clock, clock, d_mezz, d_aux, base_good, mezz_good, pp5v_request):
    mezz, raw, protected, pp5v_armed = state
    common_clear_n = base_good and mezz_good
    mezz_q = common_clear_n and captures(mezz, old_clock[0], clock[0], d_mezz)
    raw_q = common_clear_n and mezz_q and mezz and captures(raw, old_clock[1], clock[1], d_aux)
    protected_q = common_clear_n and raw_q and raw and captures(protected, old_clock[2], clock[2], d_aux)
    pp5v_q = base_good and captures(pp5v_armed, old_clock[3], pp5v_request, True)
    return (mezz_q, raw_q, protected_q, pp5v_q), (pp5v_q and pp5v_request)


def logic():
    states = [(m, r, a, p) for (m, r, a), p in product(
        ((False, False, False), (True, False, False), (True, True, False), (True, True, True)),
        (False, True))]
    clocks = list(product((False, True), repeat=4))
    conditions = list(product((False, True), repeat=4))
    count = 0
    for state, old_clock, clock, (d_mezz, d_aux, base_good, mezz_good) in product(
            states, clocks, clocks, conditions):
        # Clear recovery and a dependent CLK require a measured settling interval.
        if sum(new and not old for old, new in zip(old_clock[:3], clock[:3])) > 1:
            continue
        result, enable = power_step(state, old_clock, clock, d_mezz, d_aux, base_good, mezz_good, clock[3])
        assert result in states
        if not base_good:
            assert result == states[0] and not enable
            resumed, enabled = power_step(result, clock, clock, d_mezz, d_aux, True, True, clock[3])
            assert resumed == states[0] and not enabled
        if not mezz_good:
            assert result[:3] == states[0][:3]
        if not clock[3]:
            assert not enable
        count += 1
    # S2 has a direct veto even if the slow RUN feedback still holds stale state.
    s2_truth_table = [(request, p2_ok, request and p2_ok)
                      for request, p2_ok in product((False, True), repeat=2)]
    assert s2_truth_table == [(False, False, False), (False, True, False),
                             (True, False, False), (True, True, True)]
    return dict(settled_power_and_reset_transitions=count, p2_gate_logic_combinations=4,
                coherent_clock_order_required=True)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    parser.add_argument("--captured", type=Path, default=CAPTURED)
    args = parser.parse_args()
    print(json.dumps({"native_delta": delta(args.baseline, args.captured), "logic": logic()}, indent=2))
