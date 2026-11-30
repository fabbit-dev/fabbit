#!/usr/bin/env python3
"""Check externally bounded UHSIF pin timing on the direct 3.3 V Rev. A route."""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path

if __package__:
    from .uhsif_18v import verify_link_map, vio18_pins
else:
    from uhsif_18v import verify_link_map, vio18_pins

MAIN = Path(__file__).resolve().parents[3] / "hardware/mainboard/output/bom/bom.xml"
MODE = "CH32_MASTER_FPGA_SLAVE_3V3_16BIT_PORT_RM0_CLK_RM0"
PATHS = ("WCH_DATA_to_FPGA", "WCH_CTRL_to_FPGA", "FPGA_DATA_to_WCH", "FPGA_FLAGS_to_WCH")
TURNS = ("WCH_to_FPGA_drive", "FPGA_to_WCH_drive")
VENDORS = (
    "https://www.wch.cn/downloads/CH32H417DS0_PDF.html",
    "https://github.com/openwch/ch32h417/tree/main/EVT/EXAM/UHSIF",
)


def score(evidence, main_sha, mhz, packet_words, gap, board_map_checked):
    """Margin uses endpoints relative to the same launch reference per path."""
    period = 1000.0 / mhz
    minimum_mhz = max(100 * (packet_words + overhead + gap) / (2 * packet_words)
                      for overhead in (5, 7))
    goodput = {label: 2 * packet_words * mhz / (packet_words + overhead + gap)
               for label, overhead in (("WCH_to_FPGA", 5), ("FPGA_to_WCH", 7))}
    checks = {}
    missing = []

    if not board_map_checked:
        missing.append("Native FPGA module Ball map; pass --ball-map")
    for key, expected in {"mode": MODE, "main_sha256": main_sha, "pclk_mhz": mhz,
                          "packet_words": packet_words, "gap_cycles": gap}.items():
        if evidence.get(key) != expected:
            missing.append("evidence." + key)
    for key in ("wch_datasheet", "fpga_postroute_sta", "board_bounds", "service_gap_bound",
                "corner_coverage"):
        refs = evidence.get("sources", {})
        if not isinstance(refs, dict) or not isinstance(refs.get(key), str) or not refs[key].strip():
            missing.append("sources." + key)

    def row(name, keys):
        item = evidence.get(name)
        if not isinstance(item, dict):
            missing.append(name)
            return None
        numbers = []
        for key in keys:
            val = item.get(key)
            if type(val) not in (int, float) or not math.isfinite(val):
                missing.append(name + "." + key)
                continue
            numbers.append(val)
        return numbers if len(numbers) == len(keys) else None

    for name in PATHS:
        values = row(name, ("valid_latest_ns", "capture_earliest_ns", "capture_latest_ns",
                            "next_change_earliest_ns", "rx_setup_ns", "rx_hold_ns",
                            "guard_ns"))
        if values is None:
            continue
        latest, sample_min, sample_max, next_min, setup, hold, guard = values
        if sample_max < sample_min or min(setup, hold, guard) < 0 or latest > next_min:
            missing.append(name + " inconsistent timing bounds")
            continue
        checks[name + ".setup_ns"] = sample_min - latest - setup - guard
        checks[name + ".hold_ns"] = next_min - sample_max - hold - guard

    for name in TURNS:
        values = row(name, ("old_release_latest_ns", "new_enable_earliest_ns", "guard_ns"))
        if values is not None:
            release, enable, guard = values
            if guard < 0:
                missing.append(name + " negative guard")
            else:
                checks[name + ".ownership_ns"] = enable - release - guard

    clock = row("clock", ("qualified_max_mhz", "high_min_ns", "low_min_ns",
                         "required_high_ns", "required_low_ns"))
    if clock is not None:
        max_mhz, high, low, high_req, low_req = clock
        if min(clock) <= 0 or high + low > period + 1e-9:
            missing.append("clock inconsistent timing bounds")
        else:
            checks.update({"clock.frequency_MHz": max_mhz - mhz, "clock.high_ns": high - high_req,
                           "clock.low_ns": low - low_req})
    checks["packet_budget_MHz"] = mhz - minimum_mhz
    return {"status": "PASS_SUPPLIED_BOUNDS" if not missing and min(checks.values()) >= 0 else "BLOCKED",
            "mode": MODE, "main_sha256": main_sha, "pclk_MHz": mhz, "period_ns": period,
            "epochs": "active sample and valid windows in the same clock reference; no implicit half-cycle",
            "minimum_pclk_MHz_for_requested_packet_budget": minimum_mhz,
            "modeled_link_goodput_MBps": goodput, "additional_service_gap_cycles": gap,
            "packet_words": packet_words, "margins": checks, "missing_or_invalid": missing,
            "published_scope": {"max_MHz": 125, "VDD18_V": 1.8, "maximum_load_pF": 10,
                                "role_with_published_ac_table": "WCH slave", "tIS_min_ns": 0.5,
                                "tIH_min_ns": 1.5, "tOD_min_max_ns": [6.2, 8.0],
                                "applies_to_check": False, "sources": VENDORS}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--main", type=Path, default=MAIN)
    parser.add_argument("--ball-map", type=Path)
    parser.add_argument("--evidence", type=Path, help="JSON corner bounds; see UHSIF-WCH-MASTER.md")
    parser.add_argument("--pclk-mhz", type=float, default=80)
    parser.add_argument("--packet-words", type=int, default=1024)
    parser.add_argument("--gap-cycles", type=int, default=200)
    args = parser.parse_args()
    if not math.isfinite(args.pclk_mhz) or args.pclk_mhz < 1 or args.packet_words < 1 or args.gap_cycles < 0:
        parser.error("require PCLK at least 1 MHz, at least one packet word and a nonnegative gap")
    pins = verify_link_map(args.main, vio18_pins(args.main), args.ball_map)
    envelope = json.loads(args.evidence.read_text()) if args.evidence else {}
    if not isinstance(envelope, dict):
        parser.error("evidence must be a JSON object")
    result = score(envelope, sha256(args.main.read_bytes()).hexdigest(), args.pclk_mhz,
                   args.packet_words, args.gap_cycles, pins["checked_module_ball_map"])
    result["pins_verified"] = sum(map(len, pins["package_routes"].values()))
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["status"] == "PASS_SUPPLIED_BOUNDS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
