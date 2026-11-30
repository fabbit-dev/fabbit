#!/usr/bin/env python3
"""Check the UHSIF Rev. A schematic and FPGA ball map against the diagnostic XDC."""
import argparse
from pathlib import Path
import re

if __package__:
    from .uhsif_18v import verify_link_map, vio18_pins
else:
    from uhsif_18v import verify_link_map, vio18_pins


ROOT = Path(__file__).resolve().parents[3]
MAIN = ROOT / "hardware/mainboard/output/bom/bom.xml"
MAP = ROOT / "build/fpga-gen/map.md"
XDC = ROOT / "gateware/constraints/uhsif_rev_a_selftest.xdc"


def port(net):
    name = net.removeprefix("UHSIF_").lower()
    bus = re.fullmatch(r"(data|sel)(\d+)", name)
    return f"{bus[1]}[{bus[2]}]" if bus else name


def pin_lines(main, ball_map):
    mapping = verify_link_map(main, vio18_pins(main), ball_map)
    if not mapping["checked_module_ball_map"]:
        raise ValueError("FPGA ball map is required")
    return [
        f"set_property -dict {{PACKAGE_PIN {row['FPGA_ball']} IOSTANDARD LVCMOS33}} [get_ports {{{port(row['net'])}}}]"
        for group in mapping["package_routes"].values() for row in group
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--main", type=Path, default=MAIN)
    parser.add_argument("--ball-map", type=Path, default=MAP)
    parser.add_argument("--xdc", type=Path, default=XDC)
    args = parser.parse_args()
    expected = pin_lines(args.main, args.ball_map)
    xdc = args.xdc.read_text().splitlines()
    actual = [line for line in xdc if line.startswith("set_property -dict {PACKAGE_PIN ")]
    if expected != actual:
        parser.error("Diagnostic XDC package pins differ from the native schematic and module map")
    clocks = [line for line in xdc if line.startswith("create_clock ")]
    expected_clock = "create_clock -name uhsif_pclk -period 12.500 -waveform {0 6.250} [get_ports pclk]"
    if clocks != [expected_clock] or any("set_false_path " in line for line in xdc):
        parser.error("Diagnostic XDC must define the 80 MHz PCLK with no false-path exceptions")
    print(f"Confirmed {len(actual)} native XDC pins and the 12.500 ns PCLK constraint")


if __name__ == "__main__":
    main()
