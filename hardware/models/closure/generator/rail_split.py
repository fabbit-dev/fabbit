"""Simulate the sink path at ADG5412F D during a hard THS rail short."""

import argparse
import csv
import itertools
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
METRICS = ("d_excess", "clamp_a", "schottky_a", "branch_a", "ths_a", "rail_min")


def deck(topology, sign, skew_ns, ramp_ns, ron, drive, vf, int_vf, rail_v):
    rail = "p" if sign > 0 else "n"
    switch_rail = "vp" if sign > 0 else "vn"
    guard_r = 47 if topology != "shared" else "1u"
    guard_c = "2.2u" if topology != "shared" else "1p"
    ballast = 136.863 if topology != "shared" else 121
    upstream = topology in ("upstream", "upstream-loss")
    hold_p = "holdp" if upstream else "p"
    hold_n = "holdn" if upstream else "n"
    raw_level = ("PWL(0 {voltage} 500n {voltage} 501n 0)"
                 if topology == "upstream-loss" else "{voltage}")
    # The local switch opens 1.5 us after the earliest event, including when the
    # cable is already faulted. No autonomous overvoltage trip is credited.
    cable_ns = 501 + skew_ns
    open_ns = 1500 + min(501, cable_ns)
    command = {
        "rail-limited": "max(v(n)+min(1.7,abs(v(n))),min(v(p)-min(1.7,abs(v(p))),v(cmd)))",
        "high-z": "0",
        "opposing": "max(v(n)+min(1.7,abs(v(n))),min(v(p)-min(1.7,abs(v(p))),-v(cmd)))",
        "stale": "v(cmd)",
    }[drive]
    output_resistance = "10Meg" if drive == "high-z" else ".2"
    return f"""ADG D clamp with separate RC hold-up and driver reference
Vpr rawp 0 {rail_v}
Vnr rawn 0 {-rail_v}
Vhp holdp 0 {raw_level.format(voltage=10.38)}
Vhn holdn 0 {raw_level.format(voltage=-10.38)}
Rpr rawp p 1
Rnr rawn n 1
Cp p 0 20u
Cn n 0 20u
Sshort {rail} 0 fail 0 short
.model short SW(Ron=.02 Roff=1e12 Vt=1.5)
Vfail fail 0 PWL(0 0 500n 0 501n 3.3)
Rholdp {hold_p} vp {guard_r}
Rholdn {hold_n} vn {guard_r}
Resrp vp cap_p .1
Resrn vn cap_n .1
Cvp cap_p 0 {guard_c}
Cvn cap_n 0 {guard_c}
Ivp vp 0 2m
Ivn 0 vn 2m
Vcmd cmd 0 {sign * 5.39}
Bamp thsideal 0 V={command}
Rout thsideal amp {output_resistance}
Riso amp d 20.4
Rfb amp 0 939
Vport port 0 PWL(0 0 {cable_ns}n 0 {cable_ns + ramp_ns}n {25 * sign})
Rball port s {ballast}
Sic s d sw 0 swc
Vsw sw 0 PWL(0 3.3 {open_ns}n 3.3 {open_ns+1}n 0)
.model swc SW(Ron={ron} Roff=500Meg Vt=1.5)
Cs s 0 24p
Cd d 0 24p
Cxp d p 10p
Cxn n d 10p
Vxp dxp p 0
Vxn n dxn 0
Bxp d dxp I=max(v(d,p)-{vf-.1},0)
Bxn dxn d I=max(v(n,d)-{vf-.1},0)
Vip dip vp 0
Vin vn din 0
Bip d dip I=max(v(d,vp)-{int_vf-.06},0)/2
Bin din d I=max(v(vn,d)-{int_vf-.06},0)/2
.control
tran 2n 3u 0 1n
let dex = max(v(d)-v(vp),v(vn)-v(d))
let ix = max(i(Vip),i(Vin))
let ex = max(i(Vxp),i(Vxn))
let br = abs((v(port)-v(s))/{ballast})
let tx = abs((v(d)-v(amp))/20.4)
let vkeep = {sign}*v({switch_rail})
meas tran d_excess MAX dex
meas tran clamp_a MAX ix
meas tran schottky_a MAX ex
meas tran branch_a MAX br
meas tran ths_a MAX tx
meas tran rail_min MIN vkeep TO={open_ns+1}n
quit
.endc
.end
"""


def run_spice(executable, netlist, **corner):
    netlist.write_text(deck(**corner))
    result = subprocess.run(
        [executable, "-b", str(netlist)], text=True, capture_output=True, check=True
    )
    values = {}
    for line in result.stdout.splitlines():
        key, separator, value = line.partition("=")
        if separator and key.strip() in METRICS:
            values[key.strip()] = float(value.split()[0])
    if len(values) != len(METRICS):
        raise RuntimeError(result.stdout + result.stderr)
    return corner | values


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path,
        default=HERE.parents[3] / "build" / "hardware-models" / "closure" / "generator",
        help="directory for the generated corner CSV",
    )
    arguments = parser.parse_args()
    executable = shutil.which("ngspice")
    if executable is None:
        sys.exit("ngspice must be on PATH")
    rows = []
    topologies = ("shared", "local", "upstream", "upstream-loss")
    with tempfile.TemporaryDirectory() as temp:
        netlist = Path(temp) / "rail_split.cir"
        for topology, sign, skew, ramp, ron, drive, vf, int_vf, rail_v in itertools.product(
            topologies, (-1, 1), (-400, 0, 400), (1, 100), (.01, 15),
            ("rail-limited", "opposing", "high-z", "stale"), (.38, 1.0), (.45, .7), (8.095, 9.27)
        ):
            rows.append(run_spice(executable, netlist, topology=topology, sign=sign, skew_ns=skew,
                                  ramp_ns=ramp, ron=ron, drive=drive, vf=vf, int_vf=int_vf,
                                  rail_v=rail_v))
    arguments.out.mkdir(parents=True, exist_ok=True)
    with (arguments.out / "rail_split.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    for topology in topologies:
        group = [row for row in rows if row["topology"] == topology]
        bad = [row for row in group if row["clamp_a"] > .030 or row["d_excess"] > .7]
        print(f"{topology}: {len(bad)}/{len(group)} failed ADG D limits")
        assert bool(bad) == (topology in ("shared", "local"))
        for metric in METRICS:
            limit = min if metric == "rail_min" else max
            print(f"  {metric}: {limit(row[metric] for row in group):.6g}")


if __name__ == "__main__":
    main()
