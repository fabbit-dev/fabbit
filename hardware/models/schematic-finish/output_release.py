#!/usr/bin/env python3
"""Bound output release delay from a sampled physical event and current."""
import argparse
import csv
import json
import math


def measure(rows, *, event_threshold_v, event_error_v, event_edge, off_current_a,
            current_error_a, time_error_s, post_s, max_gap_s):
    settings = (event_threshold_v, event_error_v, off_current_a, current_error_a,
                time_error_s, post_s, max_gap_s)
    if not all(math.isfinite(value) for value in settings):
        raise ValueError("measurement settings must be finite")
    if (min(event_error_v, current_error_a, time_error_s) < 0 or
            off_current_a <= current_error_a or post_s <= 0 or max_gap_s <= 0):
        raise ValueError("invalid uncertainty, current threshold, post-window or sample gap")
    if event_edge not in ("rising", "falling"):
        raise ValueError("event edge must be rising or falling")
    if len(rows) < 3 or any(not all(map(math.isfinite, row)) for row in rows):
        raise ValueError("capture requires at least three finite samples")
    times, event_volts, currents = zip(*rows)
    if any(not 0 < end - start <= max_gap_s for start, end in zip(times, times[1:])):
        raise ValueError("timestamps must increase and respect the maximum sample gap")

    polarity = 1 if event_edge == "rising" else -1
    event = [polarity * (volts - event_threshold_v) for volts in event_volts]
    if event[0] >= -event_error_v:
        raise ValueError("capture must start with the event definitely inactive")
    maybe_event = next((i for i, value in enumerate(event) if value >= -event_error_v), None)
    if maybe_event is None or event[-1] <= event_error_v:
        raise ValueError("capture does not show a completed physical event")
    last_uncertain_event = max(i for i, value in enumerate(event) if value <= event_error_v)
    event_stable_at = last_uncertain_event + 1

    if not any(abs(current) - current_error_a > off_current_a
               for current in currents[:maybe_event]):
        raise ValueError("capture must show actual current before the possible event")
    last_not_proven_off = max(i for i, current in enumerate(currents)
                             if abs(current) + current_error_a > off_current_a)
    off_at = last_not_proven_off + 1
    if off_at == len(rows):
        raise ValueError("capture ends with current above or overlapping the off threshold")

    # Use the end of the recording so a late bounce restarts the post-window.
    stable_at = max(off_at, event_stable_at)
    stable_s = times[-1] - times[stable_at] - 2 * time_error_s
    if stable_s < post_s:
        raise ValueError("capture lacks a complete post-window after the last bounce")

    earliest_event = times[maybe_event - 1] - time_error_s
    latest_off = times[off_at] + time_error_s
    # These channels share each sampled row. At an earlier row the current
    # cannot be evidence of a response to an event still definitely inactive.
    if off_at < maybe_event:
        raise ValueError("current release predates the physical event")
    return {
        "event_earliest_s": earliest_event,
        "current_off_latest_s": latest_off,
        "release_delay_upper_s": latest_off - earliest_event,
        "verified_post_window_s": stable_s,
    }


def read_rows(path):
    with open(path, newline="", encoding="utf-8-sig") as capture:
        reader = csv.DictReader(capture)
        columns = ("time_s", "event_v", "current_a")
        if any((reader.fieldnames or []).count(name) != 1 for name in columns):
            raise ValueError("CSV requires exactly one time_s, event_v and current_a column")
        rows = []
        for row in reader:
            try:
                rows.append(tuple(float(row[name]) for name in columns))
            except (ValueError, TypeError) as error:
                raise ValueError(f"invalid capture sample at CSV line {reader.line_num}") from error
        return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture")
    parser.add_argument("--event-edge", choices=("rising", "falling"), required=True)
    for name in ("event-threshold-v", "event-error-v", "off-current-a", "current-error-a",
                 "time-error-s", "post-s", "max-gap-s"):
        parser.add_argument("--" + name, type=float, required=True)
    options = vars(parser.parse_args())
    path = options.pop("capture")
    try:
        result = measure(read_rows(path), **options)
    except (OSError, ValueError, csv.Error) as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
