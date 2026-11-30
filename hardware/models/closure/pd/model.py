"""USB input power and PP5V readiness screens against Fabbit's native netlist."""
from argparse import ArgumentParser
from dataclasses import asdict, dataclass
from itertools import product
from pathlib import Path
import json
import math
import re
import subprocess
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[4]
DEFAULT_XML = ROOT / "build/fix-20261125-models/native/main.xml"
DEFAULT_OUTPUT = ROOT / "build/hardware-models/closure/pd"
PD_BQ_LIMIT_W = 20.0
SOURCE_TOLERANCE = 0.05
BASELINE_SYSTEM_W = 1.80
PATH_EFFICIENCY = 0.85
IINDPM_LOW_FACTOR = 0.90
IINDPM_HIGH_FACTOR = 1.05
PORT_OVERHEAD_A = 0.05

NATIVE_PINS = {
    "R702.1": "/Charger and battery/BQ_REGN",
    "R702.2": "/Charger and battery/BQ_ILIM",
    "R703.1": "/Charger and battery/BQ_ILIM",
    "R703.2": "GND",
    "U701.5": "/Charger and battery/BQ_REGN",
    "U701.17": "/Charger and battery/BQ_ILIM",
    "U701.2": "PD_SINK",
    "U802.1": "/Power rails/FB_PP5V",
    "U802.2": "/Power rails/PP5V_EN",
    "U802.6": "PP5V",
    "Q801.3": "/Power rails/PP5V_EN",
    "R804.1": "PP5V",
    "R805.2": "GND",
    "U601.20": "PD_SINK",
    "U601.34": "PP5V",
    "R925.1": "/UI input/TCA3_P15_SPARE",
    "R925.2": "GND",
    "U904.18": "/UI input/TCA3_P15_SPARE",
}
NATIVE_VALUES = {"R702": "26.7k", "R703": "10k", "R804": "82.5k", "R805": "10.7k", "R925": "10k"}


def native_contract(path):
    root = ElementTree.parse(path)
    pins = {f"{node.get('ref')}.{node.get('pin')}": net.get("name")
            for net in root.findall("./nets/net") for node in net}
    values = {comp.get("ref"): comp.findtext("value", "").partition(" ")[0]
              for comp in root.findall("./components/comp")}
    for expected, actual in ((NATIVE_PINS, pins), (NATIVE_VALUES, values)):
        for key, value in expected.items():
            if actual.get(key) != value:
                raise ValueError(f"{key}: expected {value}, exported {actual.get(key)}")
    return len(NATIVE_PINS) + len(NATIVE_VALUES)


def limits(samples):
    return [min(samples), max(samples)]


def threshold(v, upper_ohm, lower_ohm, sink_a):
    return v * (1 + upper_ohm / lower_ohm) + sink_a * upper_ohm


def endpoints(value, tolerance):
    return value * (1 - tolerance), value * (1 + tolerance)


def divider_threshold(vs, upper, lower, tolerance, currents):
    return limits([threshold(v, r1, r2, current)
                   for v, r1, r2, current in product(vs, endpoints(upper, tolerance),
                                                     endpoints(lower, tolerance), currents)])


def ilim_screen(upper, lower_ohms=10_000):
    regulated = {}
    for label, rails in (("5V_table_20mA", (4.6, 5.0)),
                         ("15V_table_20mA", (4.8, 5.2)),
                         ("5V_conservative_REGN_envelope", (4.6, 5.2))):
        # Current here is a sensitivity assumption, not a guaranteed BQ ILIM input spec.
        corners = product(rails, endpoints(upper, .01), endpoints(lower_ohms, .01), (-1.5e-6, 1.5e-6))
        pins = [regn * lower / (upper_now + lower) - bias * upper_now * lower / (upper_now + lower)
                for regn, upper_now, lower, bias in corners]
        amps = [max(.1, (v - 1.0) / .8) for v in pins]
        regulated[label] = {
            "cases": len(pins),
            "ILIM_HIZ_V": limits(pins),
            "programming_model_A": limits(amps),
            "5V_system_budget_W_at_min_limit": min(amps) * 4.75 * PATH_EFFICIENCY,
            "A_remaining_for_other_loads_at_0p50": .5 - max(amps),
        }
    return regulated


def window_screen():
    # 0.10% initial plus 25 ppm/K to 125 C from 25 C, opposing corners.
    resistors = .0035
    pwm = divider_threshold((.580, .610), 82_500, 10_700, resistors, (-20e-9, 20e-9))
    tps3700 = {
        "uv_assert": divider_threshold((.387, .400), 118_000, 10_000, .0025, (-25e-9, 25e-9)),
        "uv_release": divider_threshold((.396, .404), 118_000, 10_000, .0025, (-25e-9, 25e-9)),
        "ov_release": divider_threshold((.387, .400), 125_000, 10_000, .0025, (-15e-9, 15e-9)),
        "ov_assert": divider_threshold((.396, .404), 125_000, 10_000, .0025, (-15e-9, 15e-9)),
    }
    # Treat hysteresis as a percentage of the nominal 5 V threshold center, per Fig. 7-1.
    uv = endpoints(4.75, .007)
    ov = endpoints(5.25, .007)
    upper, lower, tolerance, biases = 393., 10_000., resistors, (0., 1.5e-6)
    tps3703 = {
        "uv_assert": divider_threshold(uv, upper, lower, tolerance, biases),
        "uv_release": divider_threshold((uv[0] + .015, uv[1] + .040), upper, lower, tolerance, biases),
        "ov_release": divider_threshold((ov[0] - .040, ov[1] - .015), upper, lower, tolerance, biases),
        "ov_assert": divider_threshold(ov, upper, lower, tolerance, biases),
    }
    for window in (tps3700, tps3703):
        window["pwm_corner_margins_V"] = [
            pwm[0] - window["uv_release"][1], window["ov_release"][0] - pwm[1],
        ]
        window["steady_monitor_limits_V"] = [window["uv_assert"][0], window["ov_assert"][1]]
    assert tps3700["pwm_corner_margins_V"][0] < 0
    assert min(tps3703["pwm_corner_margins_V"]) > 0
    assert tps3703["uv_assert"][0] > 4.90 and tps3703["ov_assert"][1] < 5.50
    return {"boost_pwm_V": pwm, "tps3700": tps3700, "tps3703_393R_10k": tps3703,
            "tps25751_own_enable_threshold_rise_V": [3.9, 4.3],
            "tps25751_own_disable_threshold_fall_V": [3.8, 4.2],
            "tps61023_pfm_max_specified": False,
            "tps61023_ovp_at_max_V": 6.0,
            "tps3703_sense_at_6V_nominal": 6.0 / (1 + upper / lower),
            "tps3703_sense_recommended_max_V": 5.5}


def sink_envelope():
    outputs = []
    for voltage, cap_a in ((5, 3.0), (9, 3.0), (15, 3.0), (20, 3.0)):
        minimum = voltage * (1 - SOURCE_TOLERANCE)
        maximum = voltage * (1 + SOURCE_TOLERANCE)
        # Reserve 50 mA on the shared input for control and unmodeled loads.
        total_cap = min(cap_a, PD_BQ_LIMIT_W / maximum)
        setting = math.floor((total_cap - PORT_OVERHEAD_A) / IINDPM_HIGH_FACTOR * 100) / 100
        available = minimum * setting * IINDPM_LOW_FACTOR * PATH_EFFICIENCY
        outputs.append({"voltage_nom_V": voltage, "offer_cap_A": cap_a,
                        "IINDPM_cap_with_high_VBUS_A": setting,
                        "derated_BQ_output_W": available,
                        "input_budget_bound_W": maximum * (setting * IINDPM_HIGH_FACTOR + PORT_OVERHEAD_A),
                        "covers_8p08W_generator_only": available >= 8.08})
    assert all(d["input_budget_bound_W"] <= PD_BQ_LIMIT_W + 1e-12 for d in outputs)
    return {"BQ_alone_with_port_overhead": outputs,
            "LAB_and_charge_competition": "separate budget; shed loads before changing contract",
            "IINDPM_model_fraction": [IINDPM_LOW_FACTOR, IINDPM_HIGH_FACTOR]}


@dataclass
class SourceGuard:
    seen_request_low: bool = False
    boost: bool = False
    output: bool = False
    ready_low_seen: bool = False

    def advance(self, *, request, ready, controls_good, sink):
        """Reference policy for a future independent permissive, time delays excluded."""
        if not controls_good or sink:
            self.seen_request_low = self.boost = self.output = self.ready_low_seen = False
        elif not request:
            self.seen_request_low = True
            self.boost = self.output = self.ready_low_seen = False
        elif self.seen_request_low and not self.boost:
            self.seen_request_low = False
            self.boost = True
            self.ready_low_seen = not ready
        elif self.output and not ready:
            self.boost = self.output = self.ready_low_seen = False
        elif self.boost:
            self.ready_low_seen |= not ready
            self.output |= self.ready_low_seen and ready
        return self.output


def guard_cases():
    outputs = {}
    for name in ("ready_loss", "warm_reset", "timeout", "unconfirmed_contract", "sink"):
        g = SourceGuard()
        advance = g.advance
        def step(request, ready, controls_good=True, sink=False):
            return advance(request=request, ready=ready, controls_good=controls_good, sink=sink)

        sequence = [step(True, True), step(False, True), step(True, True),
                    step(True, False), step(True, True)]
        if name == "ready_loss":
            sequence.append(step(True, False))
        elif name == "sink":
            sequence.append(step(True, True, sink=True))
        else:
            sequence.append(step(True, True, controls_good=False))
        sequence += [step(True, True), step(False, False), step(True, False), step(True, True)]
        assert sequence == [False, False, False, False, True, False, False, False, False, True], (name, sequence)
        outputs[name] = sequence
    return outputs


def run_spice(out):
    deck = out / "pp5v-window.cir"
    log = out / "pp5v-window.log"
    deck.write_text("""Fabbit PP5V observation window -- nominal comparator behavior
Vrail pp5v 0 PWL(0 0 2m 5.18 12m 5.18 13m 5.65 14m 5.65 15m 5.18 20m 5.18 21m 4.7 22m 4.7)
Vdd aon 0 3.3
Rtop pp5v sense 393
Rbottom sense 0 10k
Isense sense 0 1u
Rpull aon ready 10k
Cnode ready 0 25p
Bfault fault 0 V=3.3*((v(sense)<4.75)+(v(sense)>5.25))
Sreset ready 0 fault 0 OD
.model OD SW(Ron=10 Roff=1e11 Vt=1.65 Vh=0.01)
.tran 1u 22m
.measure tran cold_v find v(ready) at=0.5m
.measure tran pwm_v find v(ready) at=10m
.measure tran over_v find v(ready) at=13.8m
.measure tran recovered_v find v(ready) at=17m
.measure tran under_v find v(ready) at=21.8m
.end
""")
    result = subprocess.run(["ngspice", "-b", str(deck)], text=True, capture_output=True,
                            check=True, cwd=out, timeout=30)
    log.write_text(result.stdout + result.stderr)
    values = {key: float(value) for key, value in re.findall(
        r"^([a-z_]+_v)\s+=\s+([-+0-9.eE]+)", result.stdout, re.M)}
    assert set(values) == {"cold_v", "pwm_v", "over_v", "recovered_v", "under_v"}
    assert values["pwm_v"] > 3.2 and values["recovered_v"] > 3.2
    assert all(values[key] < .25 for key in ("cold_v", "over_v", "under_v"))
    return values


def run(main, out):
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    report = {"native_checks": native_contract(main),
              "precontract_26p7k": ilim_screen(26_700),
              "precontract_28p7k": ilim_screen(28_700),
              "precontract_baseline_system_W": BASELINE_SYSTEM_W, "window": window_screen(),
              "candidate_sink_input_envelope": sink_envelope(),
              "source_guard_traces": guard_cases(), "nominal_divider_spice": run_spice(out)}
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--main", type=Path, default=DEFAULT_XML)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    run(args.main, args.out)
    print((args.out / "report.json").resolve())
