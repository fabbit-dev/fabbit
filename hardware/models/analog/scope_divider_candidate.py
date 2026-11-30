"""AC, full-scale DC and 70 MHz transient screens for the compensated scope.

The 512-case matrix spans 50/100 Ω source impedance, 10/22 pF switch load,
2.4/4.4 pF buffer input, 0.5/3 pF connector capacitance and 0.3/1 pF per
open relay pole. Capacitor tolerance signs are independent for the selected
top and bottom arms and complementary for the unselected arm. The matrix
samples these endpoints and does not qualify parasitics outside them.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
MODELS = HERE.parents[2] / "build/review-20261124/analog-analysis/ac"
MEAS = ("input_c_pf", "input_r_ohm", "base", "at70", "bandwidth_hz", "peak", "dip",
        "v(adcp)", "v(adcn)", "max_diff", "min_diff", "max_nonlin", "vmax", "vmin",
        "amp_source_peak_a", "amp_sink_peak_a", "amp_source_dc_a", "amp_sink_dc_a")
SMALL_PF = (0, .5, 1, 1.5, 2.2, 2.7, 3.3, 3.9, 4.7, 5.6, 6.8, 7.5, 8.2, 9.1,
            10, 11, 12, 13, 15, 16, 18)
FINE_PF = SMALL_PF + (20, 22, 24, 27, 30, 33, 36, 39, 43, 47, 51, 56, 62, 68)


def select_cap(range_name, target, polarity):
    if range_name == "x1":
        value = min(SMALL_PF, key=lambda cap: abs(target - cap))
        return value + polarity * (max(.1, value * .02) if value else 0)
    # Both parallel positions can be selected. A fixed 270 pF coarse capacitor
    # alone cannot reach the smallest target with a positive parallel trim.
    coarse, fine = min(product((270, 240), FINE_PF),
                       key=lambda pair: abs(sum(pair) - target))
    return coarse * (1 + polarity * .01) + fine + polarity * (max(.1, fine * .02) if fine else 0)


def run_case(models, case, trim_mode="selected", assembly="fixed-x10", gain_switch=False,
             *, fixed_x1=(665e3, 332e3, 14, 7.5, .1)):
    mode, gain, source, switch_pf, buffer_pf, port_pf, polarity, off_pf, ct_scale = case
    top_sign = -1 if ct_scale < 1 else 1
    assembly_top = 6.8 if assembly == "fixed-x10" else 10
    arms = {"x1": fixed_x1[:3], "x10": (976e3, 32.4e3, assembly_top)}

    def arm(range_name, top_polarity, bottom_polarity):
        top_r, bottom_r, top_pf = arms[range_name]
        if range_name == "x10" and assembly == "fixed-x10":
            top_pf += top_polarity * .1
            bottom_pf = 180 * (1 + bottom_polarity * .01) + 2.2 + bottom_polarity * .1
        else:
            top_pf *= 1 + top_polarity * .05
            if trim_mode == "nominal":
                bottom_pf = (fixed_x1[3] + bottom_polarity * fixed_x1[4] if range_name == "x1"
                             else 282 * (1 + bottom_polarity * .01))
            else:
                correction_pf = 1 if range_name == "x1" else 0
                target_pf = top_pf * top_r / bottom_r - switch_pf - buffer_pf - correction_pf
                bottom_pf = select_cap(range_name, target_pf, bottom_polarity)
        return top_r, bottom_r, top_pf, bottom_pf

    other_mode = "x10" if mode == "x1" else "x1"
    rt, rb, ct_pf, trim_pf = arm(mode, top_sign, polarity)
    ru, rlu, cu_pf, unused_pf = arm(other_mode, -top_sign, -polarity)
    rsel = 715 if gain == "low" else 147
    # Nominal bias nulls the OPA695 output in the linear BUF802 model.
    bias = 0.65 * 499 / (499 + rsel + 15)
    span = (.5 if gain == "high" else 2.5) * (1 if mode == "x1" else 10)
    params = dict(rsrc=source, cs=switch_pf*1e-12, ci=buffer_pf*1e-12,
                  cport=port_pf*1e-12, rt=rt, rb=rb, ct=ct_pf*1e-12, cb=trim_pf*1e-12,
                  vbias=bias, rsel=rsel, ru=ru, rlu=rlu, cu=cu_pf*1e-12,
                  cbu=unused_pf*1e-12,
                  coff=off_pf*1e-12, vspan=span)
    with tempfile.TemporaryDirectory() as work:
        path = Path(work)
        for lib in ("THS4541.lib", "OPA695.lib"):
            (path / lib).symlink_to(models / lib)
        (path / ".spiceinit").write_text("set ngbehavior=ps\n")
        (path / "candidate-params.inc").write_text(".param " + " ".join(f"{p}={x}" for p,x in params.items())+"\n")
        deck = (HERE / "scope_divider_candidate.cir").read_text()
        if gain_switch:
            # TMUX7413F: split the 14 pF on-state measurement across its two ports.
            # The inactive resistor remains connected to the OPA695 summing node.
            inactive_r = 147 if gain == "low" else 715
            deck = deck.replace("Rselection bo bw 15", "\n".join((
                "Rbufout bo muxin 1.2", "Cmuxin muxin 0 17p", "Rselection muxin bw 15",
                "Conout bw 0 7p", "Coffout inactive 0 12p", f"Rinactive inactive sum {inactive_r}")))
        (path / "case.cir").write_text(deck)
        result = subprocess.run(["ngspice", "-b", "case.cir"],
                                cwd=path, text=True, capture_output=True, timeout=30)
    log = result.stdout + result.stderr
    if result.returncode or re.search(r"aborted|failed to converge|timestep too small|^error:", log, re.I | re.M):
        raise RuntimeError(f"{case}: ngspice failed\n{log[-1800:]}")
    measured = {}
    for key in MEAS:
        found = re.search(r"^" + re.escape(key) + r"\s*=\s*([-+.\deE]+)", log, re.M)
        if not found:
            raise RuntimeError(f"{case}: missing {key}")
        measured[key] = float(found[1])
    swing_ratio = ((measured["vmax"] - measured["vmin"]) /
                   (measured["max_diff"] - measured["min_diff"]))
    passed = (min(measured["at70"], measured["dip"]) >= -3 and measured["peak"] <= 1
              and measured["input_c_pf"] <= 15 and 0.99e6 <= measured["input_r_ohm"] <= 1.01e6
              and abs(measured["v(adcp)"]-measured["v(adcn)"]) < .1
              and max(measured["max_diff"], -measured["min_diff"]) <= 1
              and measured["max_nonlin"] < .01 and 2 ** -.5 <= swing_ratio <= 1.12)
    return dict(range=mode, gain=gain, source_ohm=source, switch_pf=switch_pf, buffer_pf=buffer_pf,
                top_cap_scale=ct_pf / arms[mode][2], top_cap_pf=ct_pf,
                port_pf=port_pf, trim_pf=trim_pf, unused_top_cap_pf=cu_pf,
                unused_bottom_cap_pf=unused_pf, tolerance_polarity=polarity, off_pf=off_pf,
                full_scale_swing_ratio_70mhz=swing_ratio, passed=passed, **measured)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", type=Path, default=MODELS, help="TI OPA695.lib and THS4541.lib directory")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--trim", choices=("selected", "nominal"), default="selected")
    parser.add_argument("--assembly", choices=("legacy", "fixed-x10"), default="fixed-x10",
                        help="legacy 10 pF / selectable bottom or fixed 6.8 pF / (180 + 2.2) pF")
    parser.add_argument("--gain-switch", action="store_true", help="include typical U1402 capacitance and both gain resistors")
    args = parser.parse_args()
    models = args.models.resolve()
    if not shutil.which("ngspice") or any(not (models/f).is_file() for f in ("OPA695.lib","THS4541.lib")):
        parser.error("ngspice and both TI model files are required")
    cases = product(("x1","x10"), ("low","high"), (50,100), (10,22), (2.4,4.4), (.5,3), (-1,1), (.3,1), (.95,1.05))
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(lambda case: run_case(models, case, args.trim, args.assembly, args.gain_switch), cases))
    summary = {}
    for mode in ("x1","x10"):
        selected = [r for r in rows if r["range"] == mode]
        summary[mode] = dict(max_amp_source_ma=1000 * max(r["amp_source_peak_a"] for r in selected),
                             max_amp_sink_ma=-1000 * min(r["amp_sink_peak_a"] for r in selected),
                             max_amp_source_dc_ma=1000 * max(r["amp_source_dc_a"] for r in selected),
                             max_amp_sink_dc_ma=-1000 * min(r["amp_sink_dc_a"] for r in selected),
                             cases=len(selected), passed=sum(r["passed"] for r in selected),
                             max_cap_pf=max(r["input_c_pf"] for r in selected),
                             min_bandwidth_mhz=min(r["bandwidth_hz"] for r in selected)/1e6,
                             worst_70mhz_db=min(r["at70"] for r in selected),
                             max_peak_db=max(r["peak"] for r in selected),
                             min_full_scale_swing_ratio_70mhz=min(r["full_scale_swing_ratio_70mhz"] for r in selected))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(dict(assembly=args.assembly, gain_switch=args.gain_switch, trim=args.trim, summary=summary, cases=rows), indent=2)+"\n")
    print(json.dumps(summary, indent=2))
    raise SystemExit(0 if all(r["passed"] for r in rows) else 1)
