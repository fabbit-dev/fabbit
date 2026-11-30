"""Corner and ngspice checks for the REF3425/TLV9022 PP5V window monitor."""
from argparse import ArgumentParser
from itertools import product
from pathlib import Path
import json
import re
import subprocess
from xml.etree import ElementTree

WINDOW_V = (4.90, 5.50)
STATIC_PWM_V = (5.019123834455456, 5.347965335095848)
ROOT = Path(__file__).resolve().parents[4]
SHEET = "/PP5V monitor/"

EXPECTED = {
    "U2701": {"1": "GND", "2": "GND", "3": "3V3_AON", "4": "3V3_AON",
              "5": SHEET + "PP5V_REF2V5", "6": SHEET + "PP5V_REF2V5"},
    "U2702": {"1": "PP5V_READY", "2": SHEET + "PP5V_REF2V5",
              "3": SHEET + "PP5V_UV_SENSE", "4": "GND",
              "5": SHEET + "PP5V_REF2V5", "6": SHEET + "PP5V_OV_SENSE",
              "7": "PP5V_READY", "8": "3V3_AON"},
    "R2701": {"1": "PP5V", "2": SHEET + "PP5V_UV_SENSE"},
    "R2702": {"1": SHEET + "PP5V_UV_SENSE", "2": "GND"},
    "R2703": {"1": "PP5V", "2": SHEET + "PP5V_OV_SENSE"},
    "R2704": {"1": SHEET + "PP5V_OV_SENSE", "2": "GND"},
    "R2705": {"1": "3V3_AON", "2": "PP5V_READY"},
    "R925": {"1": "PP5V_READY", "2": "GND"},
    "U904": {"18": "PP5V_READY"},
    "C2701": {"1": "3V3_AON", "2": "GND"},
    "C2702": {"1": SHEET + "PP5V_REF2V5", "2": "GND"},
    "C2703": {"1": "3V3_AON", "2": "GND"},
    "C2704": {"1": SHEET + "PP5V_UV_SENSE", "2": "GND"},
    "C2705": {"1": SHEET + "PP5V_OV_SENSE", "2": "GND"},
}
VALUES = {"U2701": "REF3425IDBVR", "U2702": "TLV9022DR", "R2701": "10.0k", "R2702": "10.2k",
          "R2703": "11.8k", "R2704": "10.0k", "R2705": "2.2k", "R925": "10k",
          "C2701": "1uF", "C2702": "1uF", "C2703": "100nF", "C2704": "1nF", "C2705": "1nF"}


def native_contract(path):
    tree = ElementTree.parse(path)
    nets = {(node.get("ref"), node.get("pin")): net.get("name")
            for net in tree.findall("nets/net") for node in net}
    values = {c.get("ref"): c.findtext("value").split()[0] for c in tree.findall("components/comp")}
    for ref, pins in EXPECTED.items():
        for pin, expected in pins.items():
            assert nets.get((ref, pin)) == expected, (ref, pin, expected)
    for ref, expected in VALUES.items():
        assert values.get(ref) == expected, (ref, values.get(ref), expected)
    return sum(map(len, EXPECTED.values())) + len(VALUES)


def corners(top, bottom):
    # Engineering envelopes include long-term reference margin, input offset,
    # condition-dependent comparator error, and board leakage.
    samples = [
        (ref + offset) * (1 + top * rt / (bottom * rb)) + bias * top * rt
        for rt, rb, ref, offset, bias in product(
            (.9965, 1.0035), (.9965, 1.0035), (2.496, 2.504), (-.005, .005), (-.5e-6, .5e-6))
    ]
    return [min(samples), max(samples)]


def model(out):
    uv = corners(10_000, 10_200)
    ov = corners(11_800, 10_000)
    assert WINDOW_V[0] < uv[0] < uv[1] < STATIC_PWM_V[0]
    assert STATIC_PWM_V[1] < ov[0] < ov[1] < WINDOW_V[1]
    # Both open-drain comparators off, including 2x1 µA leakage.
    source_r, pulldown_r = 2222, 9900
    high_fraction = pulldown_r / (source_r + pulldown_r)
    high_over_vih = 3.035 * (high_fraction - .7) - 2e-6 * (source_r * high_fraction)
    assert high_over_vih > .34
    out.mkdir(parents=True, exist_ok=True)
    deck = out / "pp5v-monitor.cir"
    deck.write_text("""Fabbit PP5V monitor with filters and TCA9535 input load
Vsrc pp5v 0 PWL(0 0 2m 5.18 5m 5.18 6m 6 7m 6 8m 5.18 10m 5.18 11m 4.8 12m 4.8)
Vaon aon 0 3.3
Vref ref 0 2.5
R2701 pp5v uv 10k
R2702 uv 0 10.2k
R2703 pp5v ov 11.8k
R2704 ov 0 10k
C2704 uv 0 1n
C2705 ov 0 1n
R2705 aon ready 2.2k
R925 ready 0 10k
Cload ready 0 25p
Buv off_uv 0 V=3.3*(v(uv)<v(ref))
Bov off_ov 0 V=3.3*(v(ov)>v(ref))
Suv ready 0 off_uv 0 OD
Sov ready 0 off_ov 0 OD
.model OD SW(Ron=40 Roff=1e10 Vt=1.65 Vh=0.01)
.tran 1u 12m
.measure tran off_v find v(ready) at=0.5m
.measure tran on_v find v(ready) at=4m
.measure tran ov_v find v(ready) at=6.5m
.measure tran recovery_v find v(ready) at=9m
.measure tran uv_v find v(ready) at=11.5m
.end
""")
    result = subprocess.run(["ngspice", "-b", str(deck)], check=True, timeout=30,
                            capture_output=True, text=True)
    (out / "pp5v-monitor.log").write_text(result.stdout + result.stderr)
    values = {key: float(value) for key, value in re.findall(
        r"^([a-z_]+_v)\s+=\s+([-+0-9.eE]+)", result.stdout, re.M)}
    assert len(values) == 5
    assert all(values[key] > .7 * 3.3 for key in ("on_v", "recovery_v"))
    assert all(values[key] < .3 * 3.3 for key in ("off_v", "ov_v", "uv_v"))
    return {"UV_V": uv, "OV_V": ov, "static_PWM_V": STATIC_PWM_V,
            "static_PWM_margin_V": [STATIC_PWM_V[0] - uv[1], ov[0] - STATIC_PWM_V[1]],
            "logic_high_margin_at_TCA_V": high_over_vih, "ngspice": values}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--main", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=ROOT / "build/schematic-finish/pd")
    args = parser.parse_args()
    report = {"native_checks": native_contract(args.main), **model(args.out.resolve())}
    (args.out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
