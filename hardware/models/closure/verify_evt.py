"""Audit the intended changes in both KiCad EVT exports and review native ERC JSON."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree
import json

from run import ROOT, DEFAULT_NATIVE


EXPECTED = {
    "main": {
        "folder": "adc-evt",
        "leaf": "power-rails.kicad_sch",
        "parts": {
            "R822": ("20.0k 0.1% 25ppm 0402", "RT0402BRD0720KL", "C705630"),
            "U805": ("TPS2553DBVR-1", "TPS2553DBVR-1", "C111738"),
        },
    },
    "analog": {
        "folder": "gen-evt",
        "leaf": "generator-driver.kicad_sch",
        "parts": {
            **dict.fromkeys(("R1704", "R1705", "R1706"), ("133", "RT0603BRD07133RL", "C861112")),
            **dict.fromkeys(("R1735", "R1744", "R1753", "R1762"), ("45.3k", "RT0603BRD0745K3L", "C861415")),
        },
    },
}


def read_netlist(path):
    tree = ElementTree.parse(path)
    components = {c.get("ref"): c for c in tree.findall("./components/comp")}
    connectivity = {(n.get("ref"), n.get("pin")): (net.get("name"), n.get("pinfunction"), n.get("pintype"))
                    for net in tree.findall("./nets/net") for n in net}
    return components, connectivity


def significant_fields(comp):
    libsource = comp.find("libsource")
    return (comp.findtext("value"), comp.findtext("footprint"), comp.findtext("datasheet"),
            tuple(sorted(libsource.attrib.items())) if libsource is not None else (),
            tuple((f.get("name"), f.text) for f in comp.findall("fields/field")),
            comp.find("property[@name='dnp']") is not None)


def read_erc(path):
    data = json.loads(path.read_text())
    violations = [v for sheet in data["sheets"] for v in sheet["violations"]]
    active = [v for v in violations if not v.get("excluded")]
    assert not active, active
    return {"active": 0, "excluded": dict(Counter(v["type"] for v in violations))}


def verify(base, evt):
    result = {}
    originals = {"main": ROOT / "hardware/mainboard",
                 "analog": ROOT / "hardware/analog-module/fabbit_analog"}
    for board, spec in EXPECTED.items():
        before, pins_before = read_netlist(base / f"{board}.xml")
        source = originals[board]
        copy = evt / spec["folder"]
        evidence = copy / "evidence"
        after, pins_after = read_netlist(evidence / "bom/bom.xml")
        assert pins_before == pins_after, board
        assert before.keys() == after.keys(), board
        changed = {ref for ref in after if significant_fields(before[ref]) != significant_fields(after[ref])}
        assert changed == spec["parts"].keys(), (board, changed)
        dnp_before = {ref for ref, c in before.items() if c.find("property[@name='dnp']") is not None}
        dnp_after = {ref for ref, c in after.items() if c.find("property[@name='dnp']") is not None}
        assert dnp_after == dnp_before, (board, dnp_after ^ dnp_before)
        for ref, (value, mpn, lcsc) in spec["parts"].items():
            component = after[ref]
            actual = (component.findtext("value"), component.findtext("fields/field[@name='MPN']"),
                      component.findtext("fields/field[@name='LCSC']"))
            assert actual == (value, mpn, lcsc), (ref, actual)
            assert before[ref].findtext("footprint") == component.findtext("footprint"), ref
            assert before[ref].find("libsource").attrib == component.find("libsource").attrib, ref
        unchanged = set()
        mutated = set()
        for original in source.glob("*.kicad_sch"):
            (unchanged if original.read_bytes() == (copy / original.name).read_bytes()
             else mutated).add(original.name)
        assert mutated == {spec["leaf"]}, mutated
        result[board] = {"component_count": len(after), "pins_unchanged": len(pins_after),
                         "unchanged_schematics": len(unchanged), "changed_schematic": spec["leaf"],
                         "altered_refs": sorted(changed), "erc": read_erc(evidence / "erc_report.json"),
                         "dnp_count": len(dnp_after)}
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_NATIVE)
    parser.add_argument("--evt", type=Path, default=ROOT / "build/closure-20261125")
    args = parser.parse_args()
    print(json.dumps(verify(args.baseline, args.evt), indent=2))
