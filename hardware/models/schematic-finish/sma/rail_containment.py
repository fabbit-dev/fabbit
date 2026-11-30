"""Check the 121-ohm SMA EVT network with independently held ADG supplies."""

import itertools
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "closure" / "generator"))
import rail_split


def main():
    executable = shutil.which("ngspice")
    if executable is None:
        sys.exit("ngspice must be on PATH")
    base_deck = rail_split.deck
    try:
        with tempfile.TemporaryDirectory() as temp:
            run_all(executable, Path(temp) / "rail_containment.cir", base_deck)
    finally:
        rail_split.deck = base_deck


def run_all(executable, netlist, base_deck):
    def evt_deck(**corner):
        deck = base_deck(**corner)
        return deck.replace("136.863", "120.682375").replace(
            "10.38", "10.10"
        )

    rail_split.deck = evt_deck
    for topology in ("upstream", "upstream-loss"):
        rows = [
            rail_split.run_spice(
                executable, netlist, topology=topology, sign=sign, skew_ns=skew,
                ramp_ns=ramp, ron=ron, drive=drive, vf=vf, int_vf=internal_vf, rail_v=rail,
            )
            for sign, skew, ramp, ron, drive, vf, internal_vf, rail in itertools.product(
                (-1, 1), (-400, 0, 400), (1, 100), (.01, 23),
                ("rail-limited", "opposing", "high-z", "stale"),
                (.38, 1.), (.45, .70), (8.095, 9.27),
            )
        ]
        show(topology, rows)

    def raw_loss_deck(**corner):
        shorted_rail = "p" if corner["sign"] > 0 else "n"
        switch_line = f"Sshort {shorted_rail} 0 fail 0 short"
        return evt_deck(**corner).replace(switch_line, "* THS supply held for raw-only loss")

    rail_split.deck = raw_loss_deck
    rows = [
        rail_split.run_spice(
            executable, netlist, topology="upstream-loss", sign=sign, skew_ns=skew,
            ramp_ns=ramp, ron=ron, drive="high-z", vf=1., int_vf=internal_vf, rail_v=9.27,
        )
        for sign, skew, ramp, ron, internal_vf in itertools.product(
            (-1, 1), (-400, 0, 400, 1400), (1, 100), (.01, 23), (.45, .70),
        )
    ]
    show("raw loss only, THS rails held", rows)


def show(label, rows):
    d_overrail = max(row["d_excess"] for row in rows)
    internal_diode = max(row["clamp_a"] for row in rows)
    external_diode = max(row["schottky_a"] for row in rows)
    branch = max(row["branch_a"] for row in rows)
    ths = max(row["ths_a"] for row in rows)
    local_rail = min(row["rail_min"] for row in rows)
    print(f"{label}, {len(rows)} cases: D overrail {d_overrail:.3f} V, "
          f"D diode {internal_diode * 1000:.1f} mA, external diode {external_diode * 1000:.1f} mA, "
          f"ADG path {branch * 1000:.1f} mA, THS path {ths * 1000:.1f} mA, "
          f"local rail signed minimum {local_rail:.3f} V", flush=True)
    assert d_overrail <= .7
    assert internal_diode <= .030
    assert branch <= .288


if __name__ == "__main__":
    main()
