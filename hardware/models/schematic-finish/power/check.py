#!/usr/bin/env python3
"""Check stage clear/restart invariants and TPS3808 divider corners."""

from itertools import product
from typing import NamedTuple


class State(NamedTuple):
    mezz: bool = False
    raw: bool = False
    aux: bool = False


def transition(state, previous_clock, clock, base_good, mezz_good, aux_fault_armed, aux_good):
    """Evaluate one settled event. Hardware timing requires separate verification."""
    clear_mezz_n = base_good and mezz_good and (not aux_fault_armed or aux_good)
    mezz = clear_mezz_n and (state.mezz or (clock.mezz and not previous_clock.mezz))
    # Ready gates only permit an edge after the predecessor was already on.
    clear_raw_n = clear_mezz_n and mezz
    raw = clear_raw_n and (
        state.raw or (state.mezz and clock.raw and not previous_clock.raw)
    )
    clear_aux_n = clear_raw_n and raw
    aux = clear_aux_n and (
        state.aux or (state.raw and clock.aux and not previous_clock.aux)
    )
    return State(mezz, raw, aux)


def verify_latches():
    reachable = [State(), State(True), State(True, True), State(True, True, True)]
    clocks = [State(*bits) for bits in product((False, True), repeat=3)]
    count = 0
    for state, old_clock, clock, conditions in product(
        reachable, clocks, clocks, product((False, True), repeat=4)
    ):
        base_good, mezz_good, aux_fault_armed, aux_good = conditions
        new = transition(state, old_clock, clock, *conditions)
        assert new in reachable
        if not base_good or not mezz_good or (aux_fault_armed and not aux_good):
            assert new == State()
            assert transition(new, clock, clock, True, True, False, True) == State()
        elif not aux_fault_armed:
            assert new == transition(state, old_clock, clock, base_good, mezz_good, False, True)
        count += 1
    return count


def falling_window(top_ohms):
    def input_threshold(upper_tolerance, lower_tolerance, sense_current, vref):
        upper = top_ohms * upper_tolerance
        lower = 10_000 * lower_tolerance
        return vref * (1 + upper / lower) + sense_current * upper

    values = [
        input_threshold(*corner)
        for corner in product(
            (0.999, 1.001), (0.999, 1.001), (-25e-9, 25e-9), (0.405 * 0.98, 0.405 * 1.02)
        )
    ]
    return min(values), max(values)


if __name__ == "__main__":
    print(f"{verify_latches()} settled latch transitions passed")
    for rail, upper_ohms in (("VSYS", 66_500), ("PD_SINK", 187_000), ("BAT profile VSYS", 85_600)):
        low, high = falling_window(upper_ohms)
        print(f"{rail}: falling {low:.6f}–{high:.6f} V, rising upper bound {high * 1.03:.6f} V")
