"""Linear LA input network and ngspice transient integration."""

import cmath
import math
import subprocess
import tempfile
from itertools import product
from pathlib import Path


def transfer(path, hz, parasitic_pf=9.5, source_ohm=22.0, loop_nh=20.0):
    """Small-signal transfer at a grounded R2 bus, below clamp conduction."""
    s = 2j * math.pi * hz
    c_pin = 4e-12
    c_node = path["c_lower"] + parasitic_pf * 1e-12 - c_pin
    r_guard = path["r_guard"]
    y_in = 1 / path["r_upper"] + s * path["c_upper"] / (1 + s * path["c_upper"] * path["r_damp"])
    y_ground = 1 / path["r_lower"] + s * c_node + s * c_pin / (1 + s * c_pin * r_guard)
    y_connector = s * 5.5e-12 + y_in * y_ground / (y_in + y_ground)
    v_connector = 1 / (1 + (source_ohm + s * loop_nh * 1e-9) * y_connector)
    return v_connector * y_in / (y_in + y_ground) / (1 + s * c_pin * r_guard)


def capture_fraction(intervals, rate=50e6, shrink_s=5e-9, trials=1000):
    """Sweep uniformly spaced sample clock phases after a chosen window reserve."""
    period = 1 / rate
    hits = 0
    for i in range(trials):
        phase = period * (i + 0.5) / trials
        for begin, end in intervals:
            begin += shrink_s
            cycle = math.ceil((begin - phase) / period)
            if phase + cycle * period < end:
                hits += 1
                break
    return hits / trials


def intervals(rows, threshold):
    result, begin = [], None
    for (t0, v0), (t1, v1) in zip(rows, rows[1:]):
        if (v0 < threshold) == (v1 < threshold):
            continue
        crossing = t0 + (t1 - t0) * (threshold - v0) / (v1 - v0)
        if v0 < threshold:
            begin = crossing
        elif begin is not None:
            result.append((begin, crossing))
            begin = None
    return result


def transient(path, width_ns, parasitic_pf, source_ohm, loop_nh, pin_pf=4):
    with tempfile.TemporaryDirectory(prefix="fabbit-la-") as temp:
        temp = Path(temp)
        c_node = path["c_lower"] + (parasitic_pf - pin_pf) * 1e-12
        deck = temp / "input.cir"
        deck.write_text(f"""Fabbit LA A linear electrical path. R2 bus grounded.
Vstim src 0 PULSE(0 3.3 10n 1n 1n {width_ns}n 500n)
Rs src wire {source_ohm}
Lwire wire conn {loop_nh}n
Cconn conn 0 5.5p
Rupper conn div {path['r_upper']}
Cupper conn damp {path['c_upper']}
Rdamp damp div {path['r_damp']}
Rlower div 0 {path['r_lower']}
Cnode div 0 {c_node}
Rguard div pin {path['r_guard']}
Cpin pin 0 {pin_pf}p
.control
set wr_singlescale
tran .05n 120n
wrdata trace.txt v(pin)
quit
.endc
.end
""")
        process = subprocess.run(["ngspice", "-b", str(deck)], cwd=temp, text=True,
                                 capture_output=True, timeout=20)
        trace = temp / "trace.txt"
        if process.returncode or not trace.is_file():
            raise RuntimeError("ngspice transient failed\n" + process.stdout + process.stderr)
        rows = [tuple(map(float, row.split())) for row in trace.read_text().splitlines()]
    return rows


def analyze_la_a(board, paths, spice):
    # Channel A0 is used for transient sweeps if all 18 have identical values.
    sample = paths[0]
    keys = ("r_upper", "r_lower", "r_damp", "r_guard", "c_upper", "c_lower")
    if any(p[key] != sample[key] for p in paths for key in keys):
        raise ValueError("LA A channels have distinct compensation; model each population separately")
    rtop, rbot = sample["r_upper"], sample["r_lower"]
    dc_gain = rbot / (rtop + rbot)
    threshold = 3.0 * dc_gain
    board.check("3V3_LA_IO", "U2403.5", "R2409.1", "R2411.1", "R1674.1")
    board.check("3V3_AON", "U2403.6", "U2404.5", "U2405.5")
    board.check("LA_SHDN_CMD", "U2404.1", "R2406.2", "U902.6")
    board.same("U2403.1", "Q2401.1", "Q2402.1", "U2401.6", "U2402.6", "U2405.1")
    board.check("LA_TEST_OK", "U2405.4", "U1620.6")
    board.check("LA_SHDN", "Q2402.3", "R1674.2")
    board.check("EN_3V3_LA_IO", "U2403.3", "U901.18")
    th_gain = board.value("R2401") / (board.value("R2412") + board.value("R2401"))
    off_bank_ohm = board.value("R1675") + 1 / (1 / board.value("R2401") + 1 / board.value("R2402"))
    shunt_peak = 3.465 / min(board.value("R2409"), board.value("R2411"))
    freqs = (0, 1e6, 12.5e6, 25e6, 50e6, 100e6)
    result = {
        "channels": paths, "divider_DC_gain": dc_gain,
        "example_connector_threshold_V": threshold / dc_gain,
        "example_comparator_threshold_V": threshold,
        "threshold_DAC_gain_without_load": th_gain,
        "threshold_DAC_needed_V": threshold / th_gain,
        "frequency_response": [{"frequency_Hz": hz, "magnitude_V_per_V": abs(transfer(sample, hz)),
                                "phase_deg": math.degrees(cmath.phase(transfer(sample, hz)))}
                               for hz in freqs],
        "guard": {"sense_threshold_V": [2.748, 2.832], "ready_delay_ms": [12, 28],
                  "off_threshold_tau_us_at_190nF": off_bank_ohm * 190e-9 * 1e6,
                  "closed_shunt_source_budget_mA_two_branches": 2e3 * shunt_peak,
                  "compare_enabled": "LA_OK AND NOT LA_SHDN_CMD",
                  "self_test_connected": "LA_OK AND LA_TEST"},
    }
    if spice:
        result["spice_cases"] = []
        for width in (20, 40, 50):
            for cap in (9.0, 9.5, 10.0):
                for source, loop in ((22, 20), (50, 100)):
                    rows = transient(sample, width, cap, source, loop)
                    above = intervals(rows, threshold + 6.5e-3 + 15e-3)
                    result["spice_cases"].append({
                        "pulse_ns": width, "parasitic_pF": cap, "source_ohm": source, "loop_nH": loop,
                        "peak_pin_V": max(v for _, v in rows),
                        "longest_qualified_window_ns": max((1e9 * (e - s) for s, e in above), default=0),
                        "fraction_50MSps_after_5ns_reserve": capture_fraction(above),
                    })
        result["spice_independent_corner_cases"] = la_a_corners(sample)
    return result


def la_a_corners(sample):
    """Extremes of both resistive ratios, capacitor tolerances, and guard split."""
    corners = []
    rtol = 0.0165
    high_threshold = (3 * (sample["r_lower"] * (1 + rtol)) /
                      (sample["r_lower"] * (1 + rtol) + sample["r_upper"] * (1 - rtol)))
    high_threshold += 6.5e-3 + 15e-3
    for width, cap, pin_cap, cup, cdown, r_ratio in product(
            (40, 50), (9.0, 10.0), (2.0, 6.0), (-1, 1), (-1, 1), (-1, 1)):
        p = dict(sample)
        p["r_upper"] *= 1 + r_ratio * rtol
        p["r_lower"] *= 1 - r_ratio * rtol
        p["c_upper"] += cup * (0.1e-12 + 0.00195 * p["c_upper"])
        p["c_lower"] += cdown * (0.1e-12 + 0.00195 * p["c_lower"])
        rows = transient(p, width, cap, 50, 100, pin_pf=pin_cap)
        above = intervals(rows, high_threshold)
        corners.append({"pulse_ns": width, "parasitic_pF": cap, "behind_guard_pF": pin_cap,
                        "C_upper_F": p["c_upper"], "C_lower_F": p["c_lower"],
                        "divider_DC_gain": p["r_lower"] / (p["r_upper"] + p["r_lower"]),
                        "comparator_threshold_with_reserve_V": high_threshold,
                        "longest_qualified_window_ns": max((1e9 * (e - t) for t, e in above), default=0),
                        "fraction_50MSps_after_5ns_reserve": capture_fraction(above)})
    return corners
