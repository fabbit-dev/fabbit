"""Screen single SMA ±25 V injection with no short at a THS supply pin."""

import itertools
from pathlib import Path
import shutil
import tempfile

import rail_containment


def run():
    model = rail_containment.rail_split
    base_deck = model.deck
    executable = shutil.which("ngspice")
    if executable is None:
        raise RuntimeError("ngspice must be on PATH")

    ordinary_shutdown = False

    def port_deck(**corner):
        deck = base_deck(**corner)
        sign = corner["sign"]
        shorted_rail = "p" if sign > 0 else "n"
        deck = deck.replace(f"Sshort {shorted_rail} 0 fail 0 short",
                            "* no direct short at THS supply")
        # Delay from a 4.75 V static port/amp deviation, using the latest
        # possible departure for either THS command polarity.
        trip_ns = (5.39 + 4.75) / 25 * corner["ramp_ns"]
        nominal_open_ns = 2001
        guarded_open_ns = nominal_open_ns + trip_ns
        deck = deck.replace(f"{nominal_open_ns}n 3.3 {nominal_open_ns+1}n 0",
                            f"{guarded_open_ns}n 3.3 {guarded_open_ns+1}n 0")
        if ordinary_shutdown:
            rail_v = corner["rail_v"]
            for source, value in (("Vpr rawp 0", rail_v), ("Vnr rawn 0", -rail_v)):
                stop_ns = 500 + 1000 * rail_v
                ramp = f"PWL(0 {value} 500n {value} {stop_ns}n 0)"
                deck = deck.replace(f"{source} {value}", f"{source} {ramp}")
        deck = deck.replace("136.863", "120.682375").replace(" 121\n", " 120.682375\n")
        # Initial ADG magnitude 9.900 V, rounded below the low monitor trip, before a
        # worst-case collapse on the feed. The two MLCCs provide ≥4.4 µF.
        deck = deck.replace("10.38", "9.994").replace(" 2.2u", " 4.4u")
        # Three identical branches see the same port fault. The original
        # branch remains explicit, so its diode and S/D currents are measured
        # individually. Reflect the other two clamps and all three amplifier
        # output currents into their common supply rails.
        output_r = "10Meg" if corner["drive"] == "high-z" else ".2"
        shared_load = f"""
Bmorep 0 p I=2*i(Vxp)
Bmoren n 0 I=2*i(Vxn)
Bmorevp 0 vp I=2*i(Vip)
Bmorevn vn 0 I=2*i(Vin)
Bampp p 0 I=3*max(v(thsideal,amp)/{output_r},0)
Bampn 0 n I=3*max(v(amp,thsideal)/{output_r},0)
"""
        return deck.replace(".control", shared_load + ".control")

    try:
        model.deck = port_deck
        with tempfile.TemporaryDirectory() as temp:
            netlist = Path(temp) / "port_fault.cir"
            for case in ("shared", "upstream", "upstream-loss", "ordinary-shutdown"):
                ordinary_shutdown = case == "ordinary-shutdown"
                topology = "upstream-loss" if ordinary_shutdown else case
                for drive in ("stale", "opposing", "high-z"):
                    rows = [model.run_spice(
                        executable, netlist, topology=topology, sign=sign, skew_ns=0,
                        ramp_ns=ramp, ron=ron, drive=drive, vf=vf, int_vf=internal_vf,
                        rail_v=rail,
                    ) for sign, ramp, ron, vf, internal_vf, rail in itertools.product(
                        (-1, 1), (1, 100), (.01, 23, 35), (.38, 1.), (.45, .70), (8.095, 9.27)
                    )]
                    d_excess = max(row["d_excess"] for row in rows)
                    currents_ma = [max(row[key] for row in rows) * 1000
                                   for key in ("clamp_a", "schottky_a", "branch_a", "ths_a")]
                    print(f"{case:17} {drive:8} {len(rows):3} cases "
                          f"D excess {d_excess:.3f} V, "
                          + "/".join(f"{value:.1f}" for value in currents_ma)
                          + " mA (D/Schottky/S/THS)", flush=True)
                    if topology != "shared":
                        assert d_excess <= .7 and currents_ma[0] <= 30
                        assert currents_ma[1] <= 300 and currents_ma[2] <= 288
    finally:
        model.deck = base_deck


if __name__ == "__main__":
    run()
