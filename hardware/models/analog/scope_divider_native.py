"""Verify the two-channel divider update against the previous native KiCad XML."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from xml.etree import ElementTree

if __package__:
    from .model import SCOPE_X10_CAPS
    from .scope_netlist import detect_scope_revision
else:
    from model import SCOPE_X10_CAPS
    from scope_netlist import detect_scope_revision


def read_netlist(path):
    root = ElementTree.parse(path)
    parts = {comp.get("ref"): comp for comp in root.findall("./components/comp")}
    pins = {(pin.get("ref"), pin.get("pin")): net.get("name")
            for net in root.findall("./nets/net") for pin in net.findall("node")}
    return parts, pins


def verify(baseline, candidate):
    old_parts, expected = read_netlist(baseline)
    parts, actual = read_netlist(candidate)
    revision = detect_scope_revision(parts)
    if revision not in SCOPE_X10_CAPS:
        raise ValueError("Expected a compensated Scope assembly")
    top, coarse, fine = (f"{value:g}pF" for value in SCOPE_X10_CAPS[revision])
    new_refs = set()
    for ch in (1, 2):
        index = 1100 + 10 * ch
        name = f"CH{ch}_"
        direct, tap = name + "DIRECT", name + "DIRECT_TAP"
        atten_in, atten_out = name + "ATTEN_IN", name + "ATTEN_OUT"
        # K602/K604 .3 and .6 are the commons on the two range-select poles.
        relay = f"K{600 + ch * 2}"
        expected[relay, "5"] = tap
        for kind, offset, value, net1, net2 in (
            ("R", 1, "976k", atten_in, atten_out), ("R", 2, "32.4k", atten_out, "GND"),
            ("R", 3, "332k", tap, "GND"), ("R", 4, "665k", direct, tap),
            ("C", 3, top, atten_in, atten_out), ("C", 4, coarse, atten_out, "GND"),
            ("C", 5, fine, atten_out, "GND"), ("C", 6, "14pF", direct, tap),
            ("C", 7, "7.5pF", tap, "GND"),
        ):
            ref = f"{kind}{index + offset}"
            if parts[ref].findtext("value").split()[0] != value or parts[ref].find("property[@name='dnp']") is not None:
                raise ValueError(f"{ref} must be fitted at {value}")
            expected[ref, "1"], expected[ref, "2"] = net1, net2
            if ref not in old_parts:
                new_refs.add(ref)
        fda = 1325 + 20 * (ch - 1)
        for offset, value in ((0, "178R"), (1, "178R"), (2, "402R"), (3, "402R")):
            ref = f"R{fda + offset}"
            if parts[ref].findtext("value").split()[0] != value:
                raise ValueError(f"{ref} must be {value}")
    if set(parts) != set(old_parts) | new_refs or len(new_refs) not in (0, 6):
        raise ValueError("Unexpected change to the set of schematic components")
    differences = {pin: (expected.get(pin), actual.get(pin))
                   for pin in expected.keys() | actual.keys() if expected.get(pin) != actual.get(pin)}
    if differences:
        raise ValueError(f"Pin changes outside modeled circuit: {differences}")
    return {"scope_revision": revision, "components": len(parts), "pins": len(actual), "added": sorted(new_refs),
            "baseline_sha256": sha256(baseline.read_bytes()).hexdigest(),
            "candidate_sha256": sha256(candidate.read_bytes()).hexdigest()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.baseline, args.candidate), indent=2))
