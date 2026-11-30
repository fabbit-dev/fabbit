"""Compare an immediate source shutdown and TI's two-stage hard reset."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from switched_source import CORNERS, deck, run_deck

SCENARIOS = ('switch-open', 'regulated-5-then-open')
SOURCE_SCHOTTKY = """Dsource 0 src sourceclamp
.model sourceclamp d(is=1.4u n=1.2 rs=.025)
"""

def evaluate(job, max_step_ns=100):
    index, folder, scenario, cutoff_v, corner = job
    circuit = deck(corner, 120, max_step_ns)
    circuit = circuit.replace('Rsource src sc .04', SOURCE_SCHOTTKY + 'Rsource src sc .04')
    circuit = circuit.replace('19.98u 0 20u 1', '10.03u 0 10.05u 1')
    if cutoff_v:
        circuit = re.sub(r'\(v\(pin\)-\.6\)/1\.4', f'(v(pin)-{cutoff_v})/.1', circuit)
    if scenario == 'regulated-5-then-open':
        voltage = corner[0]
        fall_start = 10
        fall_end = fall_start + (voltage - 5) / .03
        # Resolve the electrical transition around 5 V. Protocol waiting
        # times before the voltage transition are outside this model.
        t_open = fall_end + 50
        circuit = circuit.replace(f'Vrail rail 0 {voltage}',
            f'Vrail rail 0 PWL(0 {voltage} {fall_start}u {voltage} {fall_end + .001}u 5)')
        circuit = circuit.replace('9.98u 1 10u 0', f'{t_open - .02}u 1 {t_open}u 0')
        circuit = circuit.replace('10.03u 0 10.05u 1',
                                  f'{t_open + .03}u 0 {t_open + .05}u 1')
    stats = run_deck(folder / f'{index}.cir', circuit)
    return dict(scenario=scenario, uvlo_v=cutoff_v, case=corner, **stats)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as folder, ThreadPoolExecutor(max_workers=12) as pool:
        cases = product(SCENARIOS, (None, 3.7), CORNERS)
        rows = list(pool.map(evaluate, ((i, Path(folder), *case) for i, case in enumerate(cases))))
    summary = []
    for scenario, cutoff in product(SCENARIOS, (None, 3.7)):
        group = [row for row in rows if row['scenario'] == scenario and row['uvlo_v'] == cutoff]
        summary.append(dict(scenario=scenario, uvlo_v=cutoff, cases=len(group),
                            failures=sum(row['pin_min'] < -.3 for row in group),
                            source_failures=sum(row['src_min'] < -.3 for row in group),
                            sink_failures_at_source_above_limit=sum(row['pin_min'] < -.3 <= row['src_min'] for row in group),
                            worst_pin=min(group, key=lambda row: row['pin_min']),
                            worst_source=min(group, key=lambda row: row['src_min'])))
    report = dict(fields=('initial_v', 'sink_uf', 'wire_ohm', 'wire_uh', 'load_a', 'source_uf'),
                  summary=summary, rows=rows)
    (args.out / 'source_reference.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(summary, indent=2))

if __name__ == '__main__':
    main()
