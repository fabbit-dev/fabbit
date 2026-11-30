#!/usr/bin/env python3
"""Run the native-pin CH32-master/FPGA-slave UHSIF packet simulation."""
import argparse
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

if __package__:
    from .uhsif_18v import verify_link_map, vio18_pins
else:
    from uhsif_18v import verify_link_map, vio18_pins

ROOT = Path(__file__).resolve().parents[3]
BENCH = ROOT / "gateware/sim/tb_uhsif_wch_master.sv"
ENDPOINT = ROOT / "gateware/common/uhsif_fpga_slave.sv"
TOP = BENCH.stem


def simulation(build_path, gap_cycles, expected_to_pass, period_ns=12.5, packet_words=1024):
    output = build_path / "model.vvp"
    subprocess.run(["iverilog", "-g2012", "-s", TOP, f"-P{TOP}.GapCycles={gap_cycles}",
                    f"-P{TOP}.PclkNs={period_ns}", f"-P{TOP}.PacketWords={packet_words}",
                    "-o", str(output), str(ENDPOINT), str(BENCH)], check=True)
    result = subprocess.run(["vvp", str(output)], text=True, capture_output=True)
    rates = {}
    for label, words, clocks, goodput in re.findall(
            r"^GOODPUT (\w+) words=(\d+) cycles=(\d+) MBps=([\d.]+)$", result.stdout, re.M):
        rates[label] = {"payload_words": int(words), "pclk_cycles": int(clocks),
                        "payload_MBps": float(goodput)}
    if expected_to_pass:
        if result.returncode or "PASS UHSIF " not in result.stdout or len(rates) != 3:
            raise RuntimeError(result.stdout + result.stderr)
    elif not result.returncode or "digital goodput below target in FPGA_to_WCH" not in result.stdout:
        raise RuntimeError("Expected failure specifically from read goodput: " + result.stdout + result.stderr)
    return {"pclk_period_ns": period_ns, "packet_words": packet_words,
            "service_pause_cycles_per_packet": gap_cycles,
            "met_100_MBps_target": expected_to_pass, "rates": rates}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--main", type=Path, default=ROOT / "hardware/mainboard/output/bom/bom.xml")
    parser.add_argument("--ball-map", type=Path)
    args = parser.parse_args()
    links = verify_link_map(args.main, vio18_pins(args.main), args.ball_map)
    pins = [pin for package in links["package_routes"].values() for pin in package]
    reverse = {"FPGA to MCU": "CH32 to FPGA", "MCU to FPGA": "FPGA to CH32",
               "bidirectional": "bidirectional"}
    for pin in pins:
        pin["direction"] = reverse[pin["direction"]]
        # Do not suggest inserting the separate 1.8 V candidate translators.
        del pin["A_FPGA_pin"], pin["B_CH32_pin"]
    with TemporaryDirectory(prefix="fabbit-uhsif-master-") as folder:
        work = Path(folder)
        runs = [simulation(work, 200, True), simulation(work, 607, True),
                simulation(work, 608, False), simulation(work, 200, True, 15.0),
                simulation(work, 1600, True, packet_words=8192)]
    print(json.dumps({"status": "digital packet contract only",
                      "master": "CH32H417", "clock_driver": "CH32H417 PF11",
                      "module_ball_map_checked": links["checked_module_ball_map"],
                      "pins": pins, "simulations": runs}, indent=2))


if __name__ == "__main__":
    main()
