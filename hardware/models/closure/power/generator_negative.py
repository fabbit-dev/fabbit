"""Corner screen for the TPS62933 generator negative supply and protected AUX startup."""

from dataclasses import asdict, dataclass
from itertools import product
import json


@dataclass(frozen=True)
class Corner:
    negative_magnitude_v: float
    commanded_slew_v_per_ms: float
    soft_start_ms: float
    local_vin_v: float
    enable_from_start_v: float
    enable_at_running_v: float
    inductor_peak_a: float
    protected_aux_current_a: float
    battery_increment_w: float


def corner(v_aux, v_fb, i_fb, r_upper, r_lower, c_ss, i_ss, inductance, frequency):
    gain = 1 + r_upper / r_lower
    magnitude = gain * v_fb + r_upper * i_fb
    slew = gain * i_ss / c_ss
    duty = magnitude / (v_aux + magnitude)
    ripple = v_aux * duty / (inductance * frequency)
    # Retain the generator branch load screen, including both raw and regulated
    # output capacitance and overlapping AUX/positive-rail enable.
    module_negative_current_a = (
        (78e-6 + 4.7e-6) * slew + 42e-6 * (slew + 1120) + 0.004
    )
    negative_input_current_a = magnitude * module_negative_current_a / (0.75 * 10.30)
    aux_current_a = (
        negative_input_current_a + 40e-6 * 300 + 4.7e-6 * slew
        + 42e-6 * 9 / 0.020 + 0.004 + 12.4 / (2490 * 0.99)
    )
    # Nominal resistor tolerance plus a temperature envelope for each divider.
    # Ignore the EN pull-up when checking the lower limit. Allow twice the
    # nominal pull-up plus hysteresis for the upper engineering screen.
    enable_min = v_aux * (10_000 * .9965) / (76_800 * 1.0035 + 10_000 * .9965)
    enable_max = (v_aux + magnitude) * (10_000 * 1.0035) / (76_800 * .9965 + 10_000 * 1.0035)
    enable_max += 10_000 * 1.0035 * 2 * (0.7e-6 + 1.4e-6)
    return Corner(
        negative_magnitude_v=magnitude,
        commanded_slew_v_per_ms=slew * 1e-3,
        soft_start_ms=v_fb * c_ss / i_ss * 1e3,
        local_vin_v=v_aux + magnitude,
        enable_from_start_v=enable_min,
        enable_at_running_v=enable_max,
        inductor_peak_a=0.165 / (1 - duty) + ripple / 2,
        protected_aux_current_a=aux_current_a,
        battery_increment_w=aux_current_a * 12.4 / 0.78,
    )


def screen():
    """Return the calculated corner envelope for the assembled negative supply."""
    # SLUSEA4D §8.5, §9.3.5 and §10.2.2.4. The MLCC envelope includes
    # tolerance, X7R temperature variation and a design allowance for bias and
    # aging. The feedback leakage range is an engineering assumption around
    # the characteristic value. Frequency includes the extra ±6% spread.
    rows = [corner(*p) for p in product(
        (11.6, 12.4), (.784, .816), (-.15e-6, .15e-6),
        (12_400 * .9965, 12_400 * 1.0035), (1000 * .9965, 1000 * 1.0035),
        (.32e-6, .60e-6), (4.5e-6, 6.5e-6),
        (15e-6 * .80, 15e-6 * 1.20), (450e3 * .94, 550e3 * 1.06),
    )]
    bounds = {name: [min(values), max(values)]
              for name, values in zip(asdict(rows[0]), zip(*(asdict(row).values() for row in rows)))}
    assert bounds["negative_magnitude_v"][0] > 10.31  # U1615 enabling threshold
    assert bounds["commanded_slew_v_per_ms"][1] < .548  # retained source design target
    assert bounds["local_vin_v"][1] < 30  # recommended operating rating
    assert bounds["enable_from_start_v"][0] > 1.28  # maximum rising threshold
    assert bounds["enable_at_running_v"][1] < 5.5  # recommended operating rating
    assert bounds["inductor_peak_a"][1] < 4.2  # minimum switch peak limit
    budget_w = 3.445590589891167 - .25
    assert bounds["battery_increment_w"][1] < budget_w
    return {
        "corner_count": len(rows),
        "bounds": bounds,
        "battery_increment_budget_w": budget_w,
        "modeled_increment_margin_w": budget_w - bounds["battery_increment_w"][1],
        "conditions": [
            "MEZZ already operating with ADC and PLL in power-down",
            "4.10 V source with 150 mΩ loop and 2.65 A screen",
            "positive rail commanded rise at least 20 ms, AUX slew at most 0.30 V/ms",
            "negative converter efficiency at least 75%, RAW efficiency at least 78%",
            "average power model excludes converter switching impulses, overshoot and control-loop transient",
        ],
    }


if __name__ == "__main__":
    print(json.dumps(screen(), indent=2))
