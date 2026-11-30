#!/usr/bin/env python3
"""Budget a translated 16-bit FPGA-master UHSIF link and audit VIO18 pins."""
import argparse
import json
import re
from pathlib import Path
from xml.etree import ElementTree

# CH32H417DS0 v1.9, PDF p.28, §1.4.45. This is the entire shared I/O domain.
VIO18 = {
    "A": range(13, 16),
    "B": (0, 1, *range(10, 15)),
    "C": (*range(4), *range(6, 13)),
    "D": (*range(8), *range(9, 16)),
    "E": (0, 1, *range(7, 16)),
    "F": (*range(6), *range(11, 15)),
}
UHSIF_SLAVE_OUTPUTS = {"UHSIF_WRNF", "UHSIF_RDNE"}
# TI TXV0108 SCES959A §5.9, VCCA = 3.3 V, VCCB = 1.8 V, CL = 15 pF.
# Use the published extrema for independent packages in the timing budget.
FPGA_TO_MCU_NS = (1.2, 3.8)
MCU_TO_FPGA_NS = (1.2, 3.0)
OE_DISABLE_NS = 6.0
OE_ENABLE_NS = 4.5
OE_OR_GATE_NS = 4.4  # Conservative envelope for SN74LVC1G32 at 3.3 V.
DATA_CH32_PINS = (71, 72, 73, 74, 75, 76, 77, 78, 79, 83, 84, 85, 86, 92, 94, 95)
DATA_CONNECTOR_PINS = (112, 114, 116, 118, 120, 122, 124, 126, 128, 129, 130, 132, 133, 134, 136, 137)
DATA_FPGA_BALLS = ("N13", "N14", "P15", "P16", "R16", "N17", "V17", "P17",
                   "U17", "W17", "T18", "R17", "AA18", "U18", "R18", "AB18")
# TXV0108 RGY package, TI SCES959A fig. 4-1 and table 4-1.
A_PINS = tuple(range(3, 11))
B_PINS = tuple(range(21, 13, -1))
FORWARD = (
    ("UHSIF_PCLK", 48, 131, "Y18"),
    ("UHSIF_CS_N", 67, 175, "U20"),
    ("UHSIF_WR_N", 66, 135, "W19"),
    ("UHSIF_RD_N", 62, 153, "AB21"),
    ("UHSIF_OE_N", 65, 155, "Y21"),
    ("UHSIF_EOP_N", 58, 141, "AA19"),
    ("UHSIF_SEL0", 53, 139, "Y19"),
    ("UHSIF_SEL1", 54, 140, "R19"),
)
RETURN = (("UHSIF_WRNF", 59, 144, "N15"), ("UHSIF_RDNE", 61, 147, "AB20"))


def verify_link_map(xml_path, rows, ball_map_path):
    """Match all package endpoints to the native export and optional module map."""
    native = {row["net"]: row for row in rows if row["uhsif_direction"] is not None}
    data = [(f"UHSIF_DATA{i}", *pins) for i, pins in enumerate(
        zip(DATA_CH32_PINS, DATA_CONNECTOR_PINS, DATA_FPGA_BALLS))]
    packages = {"X1": data[:8], "X2": data[8:], "X3": FORWARD, "X4": RETURN}
    xml_nets = {net.get("name"): {(n.get("ref"), n.get("pin")) for n in net.findall("node")}
                for net in ElementTree.parse(xml_path).findall("./nets/net")}
    power_anchors = {
        "MCU_NRST": {("U1", "25")},
        "5V_FPGA": {("U801", "6"), ("J1001", "2")},
        "3V3_CLK": {("U1004", "5")},
        "3V3_AON": {("U1", pin) for pin in ("63", "81", "105")},
        "FPGA_READY": {("U1", "107"), ("J1001", "191")},
    }
    for name, endpoints in power_anchors.items():
        if not endpoints <= xml_nets.get(name, set()):
            raise ValueError(f"Rev. A reference changed: {name}")
    ball_map = None
    if ball_map_path is not None:
        ball_map = {int(contact): (ball, int(bank), name) for contact, ball, bank, name
                    in re.findall(r"(\d+) ([A-Z]+\d+)/(\d+) (\w+)", ball_map_path.read_text())}
    result = {}
    for package, routes in packages.items():
        entries = []
        for index, (name, ch32, connector, ball) in enumerate(routes):
            row = native[name]
            if row["pin"] != ch32 or row["other_endpoints"] != [{"ref": "J1001", "pin": str(connector)}]:
                raise ValueError(f"Rev. A endpoint changed: {name}")
            if ball_map is not None and ball_map.get(connector) != (ball, 14, name):
                raise ValueError(f"Module ball map mismatch at J1001.{connector}")
            entries.append({"net": name, "A_FPGA_pin": A_PINS[index], "B_CH32_pin": B_PINS[index],
                            "J1001_pin": connector, "FPGA_ball": ball, "U1_pin": ch32,
                            "U1_GPIO": row["gpio"], "direction": row["uhsif_direction"]})
        result[package] = entries
    return {
        "package_routes": result,
        "checked_module_ball_map": ball_map is not None,
        "common_TXV0108_pins": {"1": "VCCA_3V3_FROM_FPGA_DOMAIN", "2": "DIR",
                               "11,12,13": "GND", "22": "OE_N", "23,24": "VCCB_VIO18_1V8",
                               "thermal_pad": "GND"},
        "X1_X2_DIR": "FPGA-side UHSIF_OE_N, 1=A-to-B (write), 0=B-to-A (read)",
        "X3_DIR": "VCCA (fixed A to B)",
        "X4_DIR": "GND (fixed B to A), B3..B8 to GND and A3..A8 unconnected",
        "X1_X2_OE_N": "FPGA-side UHSIF_CS_N OR DIGITAL_DISABLE, using SN74LVC1G32",
        "DIGITAL_DISABLE": "NOT (MCU_NRST high & both endpoint rails valid & FPGA READY)",
        "X3_X4_OE_N_assert_condition": "MCU_NRST high & both endpoint rails valid & FPGA READY",
        "OE_reset": "Default high; CS_N and OE_N pulled to VCCA and FPGA starts with DATA Hi-Z",
    }


def vio18_pins(xml_path):
    rows = []
    for net in ElementTree.parse(xml_path).findall("./nets/net"):
        for node in net.findall("node[@ref='U1']"):
            match = re.fullmatch(r"P([A-F])(\d+)_\d+", node.get("pinfunction", ""))
            if match and int(match[2]) in VIO18[match[1]]:
                name = net.get("name")
                linked = [{"ref": n.get("ref"), "pin": n.get("pin")}
                          for n in net.findall("node") if n is not node]
                if name.startswith("UHSIF_DATA"):
                    direction = "bidirectional"
                elif name in UHSIF_SLAVE_OUTPUTS:
                    direction = "MCU to FPGA"
                elif name.startswith("UHSIF_"):
                    direction = "FPGA to MCU"
                else:
                    direction = None
                rows.append({"pin": int(node.get("pin")), "gpio": "P" + match[1] + match[2],
                             "net": name, "uhsif_direction": direction, "other_endpoints": linked})
    expected = {(port, bit) for port, bits in VIO18.items() for bit in bits}
    actual = {(row["gpio"][1], int(row["gpio"][2:])) for row in rows}
    if actual != expected or len(rows) != len(expected):
        raise ValueError(f"Incomplete VIO18 pin inventory: {expected - actual}")
    if sum(row["uhsif_direction"] is not None for row in rows) != 26:
        raise ValueError("Expected 26 physical UHSIF signals")
    return sorted(rows, key=lambda row: row["pin"])


def budget(mhz):
    period = 1000 / mhz
    # These are allocated bounds, not values extracted from PCB or an implemented design.
    launch_imbalance = 0.75
    board_skew = 0.50
    clock_uncertainty = 0.50
    fpga_setup = fpga_hold = 0.75
    # Next-edge slave specs in WCH DevRef v1.0 p.13. Launch forward DATA and
    # synchronous control on the opposite edge from the slave input latch.
    translator_spread = FPGA_TO_MCU_NS[1] - FPGA_TO_MCU_NS[0]
    forward_uncertainty = launch_imbalance + board_skew + clock_uncertainty
    setup_slack = period / 2 - translator_spread - forward_uncertainty - 0.5
    hold_slack = period / 2 - translator_spread - forward_uncertainty - 1.5
    # Return timing is round-trip. Relative to the original FPGA forwarded clock,
    # receive between arrival of the latest current word and earliest next word.
    return_allowance = board_skew + clock_uncertainty
    return_latest = FPGA_TO_MCU_NS[1] + 8 + MCU_TO_FPGA_NS[1] + return_allowance + fpga_setup
    return_earliest_next = (period + FPGA_TO_MCU_NS[0] + 6.2 + MCU_TO_FPGA_NS[0]
                            - return_allowance - fpga_hold)
    return_center = (return_latest + return_earliest_next) / 2
    # First close CS and disable the translator. Then change protocol OE/DIR
    # and allow three quiet cycles for endpoint release before reasserting CS.
    turns_per_1024_words = 2
    release_cycles = 3
    quiet_cycles_per_turn = release_cycles + 3
    quiet = turns_per_1024_words * quiet_cycles_per_turn
    overhead_limit = 0.20
    payload = 2 * mhz * 1024 / (1024 + quiet) * (1 - overhead_limit)
    return {
        "PCLK_MHz": mhz,
        "raw_MBps": 2 * mhz,
        "payload_MBps_at_20pct_other_pauses_and_12_turnaround_cycles_per_1024_words": payload,
        "other_pause_fraction_for_100MBps_with_turnaround": 1 - 100 * (1024 + quiet) / (2 * mhz * 1024),
        "forward_setup_slack_ns": setup_slack,
        "forward_hold_slack_ns": hold_slack,
        "return_next_edge_setup_slack_ns": period - return_latest,
        "return_receive_window_ns_after_original_edge": [return_latest, return_earliest_next],
        "return_receive_center_ns_after_original_edge": return_center,
        "return_center_margin_ns": (return_earliest_next - return_latest) / 2,
        "translator_disable_cycle_slack_ns": period - OE_OR_GATE_NS - OE_DISABLE_NS - forward_uncertainty,
        "enable_cycle_slack_ns": period - OE_OR_GATE_NS - OE_ENABLE_NS - forward_uncertainty,
        "allocated_endpoint_release_ns_max": release_cycles * period - forward_uncertainty,
        "allocated_WCH_OE_to_HiZ_ns_max": (
            release_cycles * period - forward_uncertainty - FPGA_TO_MCU_NS[1]),
        "allocated_disabled_direction_settle_ns_max": period - forward_uncertainty,
        "WCH_required_Cload_pF_max": 10,
        "turnaround_qualification": "WCH output disable and translator DIR settle with OE off need bounds.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--main", type=Path, required=True, help="native mainboard XML")
    parser.add_argument("--ball-map", type=Path, help="optional i9+ project connector-to-ball map")
    args = parser.parse_args()
    rows = vio18_pins(args.main)
    print(json.dumps({
        "translator_candidate": "TI TXV0108",
        "translator_table_delay_ns": {"FPGA_to_MCU": FPGA_TO_MCU_NS, "MCU_to_FPGA": MCU_TO_FPGA_NS},
        "translator_table_OE_ns": {"disable_max": OE_DISABLE_NS, "enable_max": OE_ENABLE_NS},
        "OE_qualifier_allocated_max_ns": OE_OR_GATE_NS,
        "model_status": "engineering budget, not guaranteed end-to-end",
        "VIO18_uhsif_connected": 26,
        "VIO18_non_uhsif_connected": sum(r["uhsif_direction"] is None and r["other_endpoints"] != [] for r in rows),
        "VIO18_inventory": rows,
        "translation_pin_map": verify_link_map(args.main, rows, args.ball_map),
        "timing": [budget(mhz) for mhz in (50, 62.5, 200 / 3, 80, 100)],
    }, indent=2))


if __name__ == "__main__":
    main()
