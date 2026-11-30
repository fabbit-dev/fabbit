"""Run the four targeted Fabbit schematic closure models."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DEFAULT_NATIVE = ROOT / "build/fix-20261125-models/native"
DEFAULT_OUTPUT = ROOT / "build/hardware-models/closure"


def run_case(out, name, source, flags):
    log = out / name
    process = subprocess.run([sys.executable, str(HERE / source), *map(str, flags)],
                             cwd=ROOT, text=True, capture_output=True, check=False, timeout=300)
    log.write_text(process.stdout + process.stderr)
    if process.returncode:
        raise RuntimeError(f"{source} failed: see {log}")
    return log


def run(main, out):
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    cases = [
        ("p2.json", "p2/run.py", ()),
        ("power.json", "power/check.py", ()),
        ("generator-lf.txt", "generator/lf_envelope.py", ()),
        ("generator-rail.txt", "generator/rail_split.py", ("--out", out / "generator")),
        ("pd.log", "pd/model.py", ("--main", main.resolve(), "--out", out / "pd")),
    ]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for output in pool.map(lambda case: run_case(out, *case), cases):
            print(output)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--main", type=Path, default=DEFAULT_NATIVE / "main.xml")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    run(args.main, args.out)
