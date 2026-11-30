"""Native XML adapter and explicit pin contracts for the Fabbit digital model."""

import re
import xml.etree.ElementTree as ET
from collections import defaultdict

COVERAGE = {
    "supervisor-mcu.kicad_sch": ("MCU power, reset, oscillator loading, VREFP", "U1 Y401 Y402"),
    "supervisor-memory.kicad_sch": ("NOR startup, SPI, common AON power", "U101"),
    "system-sensors.kicad_sch": ("SYS RC, address straps, IMU interrupt", "U501 U502"),
    "periph.kicad_sch": ("I²S/PDM, speaker, haptics, IR", "U1201 U1202 U1203 U1204 Q1201"),
    "radio-storage.kicad_sch": ("RF-domain buffers, SD discharge/host sequencing, Qwiic", "U1301 U1302 U1304 U1305 U1306 U1307 U1308 U1309 J1301 J1302"),
    "ui-input.kicad_sch": ("Key controller reset, recovery, expander POR, gauge", "U901 U902 U903 U904 SW913 SW914 SW915"),
    "video.kicad_sch": ("HDMI timing and HPD/DDC, LCD RGB565 and PWM", "U1101 U1102 U1103 U1104 U1105 J1101 J1102"),
    "fpga.kicad_sch": ("Clock split, UHSIF, HDMI/LCD, LA and mezzanine endpoints", "J1001 U1001 U1002 U1004 Y1001"),
    "la-a.kicad_sch": ("Eighteen transfer paths and comparator banks", "J1601 U1601 U1618 U1619 U1620"),
    "la-b.kicad_sch": ("Eight bidirectional translators, MIPI20, readback", "J1701 J1702 U1701 U1708 U1713 U1714 U1715 U1716"),
    "adc-monitor.kicad_sch": ("VTref and VSYS in powered/off states", "U2201 U2202"),
    "port-b-regulator.kicad_sch": ("Programmable sink, LDO range", "U2301 Q2301"),
    "la-input-protection.kicad_sch": ("Threshold isolation, shutdown, normally-closed shunts", "U2401 U2402 U2403 U2404 U2405 U2406 U2407"),
    "la-comparator-guards.kicad_sch": ("Eighteen series input resistors with separate comparator-input nets", "R1680 R1697"),
}


def require(condition, what):
    if not condition:
        raise ValueError(what)


class Board:
    def __init__(self, path):
        tree = ET.parse(path)
        self.parts = {c.attrib["ref"]: c for c in tree.findall("components/comp")}
        self.sheets = {s.attrib["name"]: s.findtext("title_block/source")
                       for s in tree.findall("design/sheet")}
        self.pins = {}
        self.nets = defaultdict(list)
        for node in tree.findall("nets/net"):
            net = node.attrib["name"]
            for pin in node.findall("node"):
                ref = pin.attrib["ref"]
                label = f'{ref}.{pin.attrib["pin"]}'
                require(label not in self.pins, f"Duplicate pin: {label}")
                self.pins[label] = net
                self.nets[net].append(label)

    def available(self, ref):
        return ref in self.parts and self.parts[ref].find("property[@name='dnp']") is None

    def value(self, ref):
        require(self.available(ref), f"Missing or DNP: {ref}")
        raw = self.parts[ref].findtext("value")
        found = re.match(r"([0-9.]+)([RkMmunp]?)(?:F|H|Ohm|Hz)?(?:\s|$)", raw)
        require(found, f"Cannot parse component value {ref}: {raw}")
        scale = {"": 1, "R": 1, "k": 1e3, "M": 1e6, "m": 1e-3,
                 "u": 1e-6, "n": 1e-9, "p": 1e-12}
        return float(found[1]) * scale[found[2]]

    def check(self, net, *pins):
        for pin in pins:
            require(self.available(pin.split(".")[0]), f"Missing or DNP: {pin}")
            require(self.pins.get(pin) == net, f"{pin}: expected {net}, found {self.pins.get(pin)}")

    def same(self, *pins):
        net = self.pins[pins[0]]
        require(not net.startswith("unconnected-"), f"Unconnected: {pins[0]}")
        self.check(net, *pins)
        return net

    def bridge(self, ref, net):
        require(self.available(ref), f"Missing or DNP: {ref}")
        a, b = self.pins[ref + ".1"], self.pins[ref + ".2"]
        require(a != b and net in (a, b), f"{ref}: no bridge from {net}")
        return b if a == net else a

    def endpoint(self, net, ref):
        hits = [p for p in self.nets[net] if p.split(".")[0] == ref]
        require(len(hits) == 1 and self.available(ref), f"{net}: found {hits}, expected one {ref} pin")
        return hits[0]

    def inventory(self):
        result = {}
        for name, (model, refs) in COVERAGE.items():
            components = [ref for ref, c in self.parts.items()
                          if self.sheets[c.find("sheetpath").attrib["names"]] == name]
            require(set(refs.split()) <= set(components), f"{name}: model anchors disagree")
            result[name] = {"model": model, "fitted_components": sum(map(self.available, components)),
                            "native_pins": sum(p.split(".")[0] in components for p in self.pins)}
        return result


def logic_analyzer_paths(board):
    paths_a, paths_b = [], []
    names_a = [f"A{idx}" for idx in range(16)] + ["CK", "TRIG"]
    for idx, channel in enumerate(names_a):
        prefix = f"LA_{channel}"
        local = f"/LA port A/{prefix}"
        cmp = f"U{1601+idx}"
        source_net = f"{local}_PIN"
        source = board.endpoint(source_net, "J1601")
        upper, lower, damp, output = (f"R{1601+4*idx+j}" for j in range(4))
        top_cap, bottom_cap = f"C{1601+4*idx}", f"C{1602+4*idx}"
        node = board.bridge(upper, source_net)
        board.check("GND", f"{cmp}.2")
        board.check("3V3_LA_IO", f"{cmp}.4")
        board.check("LA_SHDN", f"{cmp}.6")
        board.check(node, f"{lower}.1")
        require(board.bridge(lower, node) == "/LA port A/LA_R2_BUS", f"{prefix}: lower return bus")
        require(board.bridge(damp, board.bridge(top_cap, source_net)) == node, f"{prefix}: compensation")
        require(board.bridge(bottom_cap, node) == "GND", f"{prefix}: lower compensation")
        guard = f"R{1680+idx}"
        board.check(board.bridge(guard, node), f"{cmp}.3")
        bank = "A" if idx < 8 or channel == "CK" else "B"
        board.check(f"/LA port A/LA_TH_{bank}", f"{cmp}.1")
        fpga_net = board.bridge(output, board.pins[f"{cmp}.5"])
        board.check("LA_EXTCLK" if channel == "CK" else prefix, board.endpoint(fpga_net, "J1001"))
        paths_a.append({"connector": source, "comparator": cmp, "bank": bank,
                        "fpga": board.endpoint(fpga_net, "J1001"), "guard": guard,
                        "r_upper": board.value(upper), "r_lower": board.value(lower),
                        "r_damp": board.value(damp), "r_guard": board.value(guard),
                        "r_output": board.value(output),
                        "c_upper": board.value(top_cap), "c_lower": board.value(bottom_cap)})
    for idx in range(8):
        ref = f"U{1701+idx}"
        connector_net = f"/LA port B and MIPI20/LA_B{idx}_PIN"
        dir_net = f"LA_DIR{min(idx,4)}"
        board.check("3V3_LA_IO", f"{ref}.1")
        board.check("VCCIO_B", f"{ref}.6")
        board.check(dir_net, f"{ref}.5", board.endpoint(dir_net, "J1001" if idx < 4 else "U904"))
        series = (f"R{1757+idx}", f"R{1701+3*idx}")
        board.check(board.bridge(series[1], board.bridge(series[0], connector_net)), f"{ref}.4")
        board.check(f"LA_B{idx}", f"{ref}.3")
        paths_b.append({"connector": board.endpoint(connector_net, "J1701"), "translator": ref,
                        "direction": dir_net, "fpga": board.endpoint(f"LA_B{idx}", "J1001"),
                        "series_ohm": sum(map(board.value, series))})
    return paths_a, paths_b
