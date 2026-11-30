"""Compare fixed ×1 dividers using the original acceptance criteria."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from itertools import product
import json
from pathlib import Path

from scope_divider_candidate import MODELS, run_case


# Upper/lower R in ohms, upper/lower C in pF, absolute lower C tolerance in pF.
VARIANTS = {
    "baseline": (665e3, 332e3, 14, 7.5, .1),
    "825_174": (825e3, 174e3, 12, 38.3, .383),
    "806_196": (806e3, 196e3, 14, 39, .39),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", type=Path, default=MODELS)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    cases = list(product(("x1", "x10"), ("low", "high"), (50, 100), (10, 22),
                         (2.4, 4.4), (.5, 3), (-1, 1), (.3, 1), (.95, 1.05)))
    rows = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for name, arm in VARIANTS.items():
            evaluate = partial(run_case, args.models.resolve(), trim_mode="nominal",
                               assembly="fixed-x10", fixed_x1=arm)
            rows[name] = list(pool.map(evaluate, cases))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    main()
