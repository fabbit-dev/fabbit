#!/usr/bin/env python3
"""Run OFF-current envelopes and ON source-step screens with ngspice."""

import itertools
import json
import re
import subprocess
import tempfile
from pathlib import Path


HERE = Path(__file__).resolve().parent
Q_MAX = 150e-9
ABS_MIN = -0.3
LOCAL_ALLOWANCE = 0.025


def simulate(template, **parameters):
    deck = (HERE / template).read_text().format(**parameters)
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "case.cir"
        path.write_text(deck)
        result = subprocess.run(["ngspice", "-b", str(path)], text=True,
                                check=True, capture_output=True)
    return {
        name: float(value)
        for name, value in re.findall(
            r"^(\w+_min)\s*=\s*([+\-\d.eE]+)", result.stdout, re.M
        )
    }


def run_off():
    limits = {
        "x_a_y": -(2 * 500e-6 * 153.3 + 500e-6 * (101.3 + 0.0101) + 2 * Q_MAX / 4.7e-6),
        "vout_isn": -(500e-6 * (398.63 + 0.0202) + Q_MAX / 2.2e-6),
    }
    cases = []
    for leakage, charge, width, skew, r_range in itertools.product(
        (0, 500e-6), (54e-9, Q_MAX), (10e-9, 1e-6, 100e-6),
        (-1, 0, 1), (0.0101, 1.313, 101.3)
    ):
        dy = width * skew
        minimum = simulate("off.cir", leakage=leakage, charge=charge, width=width,
                           x_at=110e-6, y_at=110e-6 + dy, r_range=r_range)
        assert set(minimum) == {"x_min", "a_min", "y_min", "vout_min", "isn_min"}
        assert min(minimum[key] for key in ("x_min", "a_min", "y_min")) >= limits["x_a_y"] - 1e-6
        assert min(minimum[key] for key in ("vout_min", "isn_min")) >= limits["vout_isn"] - 1e-6
        cases.append(dict(leakage_A=leakage, charge_per_node_C=charge, flat_s=width,
                          y_minus_x_s=dy, range_ohm=r_range, minimum_V=minimum))
    assert min(limits.values()) - LOCAL_ALLOWANCE > ABS_MIN
    return {"analytic_lower_bound_V": limits, "local_allowance_V": LOCAL_ALLOWANCE,
            "cases": cases}


def run_on():
    cases = []
    for external, initial, r_loop, c_out, turn_off in itertools.product(
        (-15, -24.4), (0, 0.8, 15), (1, 5, 10), (10e-6, 27e-6),
        (0.5e-6, 2e-6, 20e-6)
    ):
        minimum = simulate("on.cir", external=external, initial=initial,
                           r_loop=r_loop, c_out=c_out, turn_off=turn_off)
        assert set(minimum) == {"isn_min", "vout_min"}
        cases.append(dict(external_V=external, initial_V=initial, loop_ohm=r_loop,
                          c_out_F=c_out, off_s=turn_off, minimum_V=minimum,
                          abs_max_crossed=min(minimum.values()) < ABS_MIN))
    assert any(case["abs_max_crossed"] for case in cases)
    assert any(not case["abs_max_crossed"] for case in cases)
    return cases


if __name__ == "__main__":
    print(json.dumps({"off": run_off(), "on": run_on()}, indent=2))
