"""Check a disconnected PD supply with local source capacitance and discharge."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
import math
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

DISCHARGE_OHM = (47, 220, 1467, 5500)
CORNERS = tuple(product((5, 9, 15.75), (1.0, 2.5, 5.17),
                        (.05, .3, 1.), (.1, .9, 2.), (0, .1, 3.),
                        (1., 10., 100.)))

def deck(corner, discharge, max_step):
    voltage, sink_cap, resistance, inductance, load, source_cap = corner
    return f"""Fabbit VBUS, adapter switch opens and shunt discharge enables
Vrail rail 0 {voltage}
Venable g 0 PWL(0 1 9.98u 1 10u 0)
Vshunt gd 0 PWL(0 0 19.98u 0 20u 1)
Sreg rail src g 0 series
Sd src rd gd 0 discharge
Rdis rd 0 {discharge}
.model series sw ron=.015 roff=1e12 vt=.5 vh=.1
.model discharge sw ron=.01 roff=1e12 vt=.5 vh=.1
Rsource src sc .04
Csource sc 0 {source_cap}u
Rwire src lead {resistance}
Lwire lead conn {inductance}u
Bcl 0 conn I=max(0,(-v(conn)-.65)/.10875)
Bcp conn 0 I=max(0,(v(conn)-20.4)/.123)
Cby conn 0 40n
Rlead conn lead2 .025
Llead lead2 pin 10n
Rbulk pin bulk .015
Cbulk bulk 0 {sink_cap}u
Rref pin 0 1Meg
Bload pin 0 I={load}*max(0,min(1,(v(pin)-.6)/1.4))
.tran 100n 3m 0 {max_step}n
.meas tran src_min min v(src) from=9.98u
.meas tran conn_min min v(conn) from=9.98u
.meas tran pin_min min v(pin) from=9.98u
.meas tran time_safe when v(src)=.8 fall=1 td=9.98u
.end
"""

def run_deck(path, circuit):
    path.write_text(circuit)
    proc = subprocess.run(['ngspice', '-b', path], capture_output=True,
                          text=True, check=True, timeout=20)
    stats = {key: float(value) for key, value in re.findall(
        r'^(src_min|conn_min|pin_min|time_safe)\s*=\s*([-+\d.eE]+)', proc.stdout, re.M)}
    output = proc.stdout + proc.stderr
    minima = {'src_min', 'conn_min', 'pin_min'}
    if 'aborted' in output.lower() or not minima <= stats.keys() or not all(
        math.isfinite(value) for value in stats.values()
    ):
        raise RuntimeError(output)
    return stats

def simulate(job):
    case, discharge, step, path = job
    stats = run_deck(path, deck(case, discharge, step))
    return dict(case=case, discharge_ohm=discharge, **stats)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as folder, ThreadPoolExecutor(max_workers=12) as pool:
        folder = Path(folder)
        cases = product(CORNERS, DISCHARGE_OHM)
        rows = list(pool.map(simulate, ((case, r, 250, folder / f'{i}.cir')
                        for i, (case, r) in enumerate(cases))))
        worst_pin = min(rows, key=lambda row: row['pin_min'])
        worst_src = min(rows, key=lambda row: row['src_min'])
        refined = [simulate((row['case'], row['discharge_ohm'], 10, folder / 'refine.cir'))
                   for row in (worst_pin, worst_src)]
    summary = dict(cases=len(rows), pin_negative_violations=sum(row['pin_min'] < -.3 for row in rows),
                   source_negative_violations=sum(row['src_min'] < -.3 for row in rows),
                   worst_pin=worst_pin, worst_src=worst_src, refined=refined)
    output = dict(fields=('initial_v', 'sink_uf', 'wire_ohm', 'wire_uh', 'load_a', 'source_uf'),
                  summary=summary, rows=rows)
    (args.out / 'switched_source.json').write_text(json.dumps(output, indent=2) + '\n')
    print(json.dumps(summary, indent=2))

if __name__ == '__main__':
    main()
