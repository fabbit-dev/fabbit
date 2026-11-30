"""Calculate the LF comparator margin and illustrative cold DAC code interval."""

import itertools
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from analog.model import generator_ac


AGGREGATE_TOLERANCE = .002625
DRIVE_CEILING = 5.39
SUPPLY_MIN = 3.3 * .98
COMP_OFFSET_MAX = .004


def node_voltage(resistances, voltages, signs):
    conductances = [1 / (resistance * (1 + AGGREGATE_TOLERANCE * sign))
                    for resistance, sign in zip(resistances, signs)]
    return sum(voltage * conductance for voltage, conductance
               in zip(voltages, conductances)) / sum(conductances)


def threshold_bounds(shift_ohm):
    """Solve the differential trip voltage for both offsets and all DC corners."""
    thresholds = []
    for rail, amp, avg_corner, port_corner in itertools.product(
        (SUPPLY_MIN, 3.3 * 1.02), (-DRIVE_CEILING, DRIVE_CEILING),
        itertools.product((-1, 1), repeat=6), itertools.product((-1, 1), repeat=4)
    ):
        amp_node = node_voltage([1820, 1820, shift_ohm] + [150e3] * 3,
                                [rail, 0, rail] + [amp] * 3, avg_corner)
        port_r = [1820, 1820, shift_ohm, 49.9e3]
        port_zero = node_voltage(port_r, [rail, 0, 0, 0], port_corner)
        port_slope = node_voltage(port_r, [0, 0, 0, 1], port_corner)
        thresholds.extend((amp_node + offset - port_zero) / port_slope - amp
                          for offset in (-COMP_OFFSET_MAX, COMP_OFFSET_MAX))
    return min(thresholds), max(thresholds)


def threshold_floor(shift_ohm):
    return threshold_bounds(shift_ohm)[0]


def code_interval(forward, fullscale_v, floor_v):
    nominal_step = fullscale_v / 8191
    maximum_amp_step = 1.01 * nominal_step
    minimum_port_step = .99 * nominal_step * forward
    maximum_delta_step = maximum_amp_step * (1 - forward)
    minimum = math.ceil(2.4 / minimum_port_step)
    maximum = min(8191, math.floor((DRIVE_CEILING - .030) / maximum_amp_step),
                  math.floor((floor_v - .020 - .100) / maximum_delta_step))
    return (minimum, maximum) if minimum <= maximum else None


def main():
    # ±10% full scale, typical 120 ppm/C sensitivity over 65°C, then an
    # additional hypothetical ±2.5% for the residual static gain chain.
    low_scale = (1 - .10 - .0078) * .975
    for evt, ballast, shift, ron in (
        (False, 121, 49.9e3, 30), (True, 121, 45.3e3, 23),
        (True, 121, 45.3e3, 24), (True, 137, 44.2e3, 12),
        (True, 137, 44.2e3, 13), (True, 137, 44.2e3, 14),
    ):
        floor = threshold_floor(shift)
        forward = 50 / (50 + .1 + (ballast * (1 + AGGREGATE_TOLERANCE) + 20.4 + ron) / 3)
        response = generator_ac(100e3, evt=evt, ron_ohm=ron, cap_pf=35, dac_scale=low_scale)
        # Ballast in the shared AC model is fixed at 121Ω; 100kHz is treated
        # as LF here and uses the explicit worst-case static output divider.
        vpp = 2 * response["ths_peak_v"] * forward
        amp_needed = 2.4 / forward
        supported = code_interval(forward, 5.4, floor)
        print(f"EVT {evt}, ballast {ballast} Ω, RON {ron} Ω: "
              f"{vpp:.3f} Vpp full code at worst gain, THS needs {amp_needed:.3f} Vpk, "
              f"window ≥{floor:.3f} V, illustrative cold code interval {supported}")
        if evt:
            assert vpp > 4.8
        else:
            assert vpp < 4.8
        has_guarded_interval = evt and ron <= (23 if ballast == 121 else 13)
        assert (supported is not None) == has_guarded_interval

    high_frequency = generator_ac(
        40e6, evt=True, ron_ohm=30, cap_pf=35, dac_scale=low_scale, clock_hz=125e6
    )
    print(f"Shared linear 40 MHz model, 121 Ω EVT/125 MSPS: {high_frequency['sma_vpp']:.3f} Vpp")
    assert high_frequency["sma_vpp"] < 4.8


if __name__ == "__main__":
    main()
