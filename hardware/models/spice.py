"""Retain ngspice decks and logs and read their .measure values."""

import re
import subprocess


def measure(executable, directory, name, deck, expected):
    directory.mkdir(parents=True, exist_ok=True)
    circuit = directory / f'{name}.cir'
    log = directory / f'{name}.log'
    circuit.write_text(deck, encoding='ascii')
    with log.open('w') as output:
        result = subprocess.run([executable, '-b', str(circuit)], stdout=output,
                                stderr=subprocess.STDOUT, timeout=90, check=False)
    report = log.read_text(errors='replace')
    values = {key: float(value) for key, value in re.findall(
        r'^\s*(\w+)\s*=\s*([\d.eE+-]+)(?:\s|$)', report, re.M) if key in expected}
    if result.returncode or expected - values.keys() or re.search(r'^(?:Fatal )?Error:', report, re.M | re.I):
        raise RuntimeError(f'ngspice failed for {circuit}: see {log}, missing {expected - values.keys()}')
    return values
