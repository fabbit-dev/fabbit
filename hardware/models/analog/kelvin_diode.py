"""ADS1220 diode measurement on the native Kelvin card; settled passive DUT only."""
import argparse
from itertools import product
import json
from pathlib import Path
from xml.etree import ElementTree

if __package__:
    from .resistance_ranges import HELD_PULL_N, HELD_SENSE_N, has_derived_sense_bias, has_held_sense, sense_bias_corners, verify_kelvin, verify_xml
else:
    from resistance_ranges import HELD_PULL_N, HELD_SENSE_N, has_derived_sense_bias, has_held_sense, sense_bias_corners, verify_kelvin, verify_xml


# ADS1220, TI SBAS501D tables 8-10 to 8-14. Single-shot, normal mode, 20 SPS.
# REG3.DRDYM is set because the card reads completion via DOUT on its selected CS.
REGISTERS = {
    'idle_supply_monitor': (0xd1, 0x00, 0x00, 0x02),  # AVDD/4, internal reference
    'bias_unrouted': (0x51, 0x00, 0xc6, 0x02),       # AIN2-AIN3, supply ref, 1 mA
    'diode': (0x51, 0x00, 0xc6, 0x42),              # IDAC1 -> AIN1 after R1
    'force_monitor': (0x91, 0x00, 0xc6, 0x42),       # AIN1-AVSS, actual drive voltage
}


def check_card(path):
    refs = {c.get("ref") for c in ElementTree.parse(path).findall("./components/comp")}
    split = "K4" in refs
    relay = "109-1-A-5L/2D" if split else "117-2-A-5/2D"
    coils = ("K1", "K2", "K4", "K5") if split else ("K1", "K2")
    if verify_kelvin(path) != "4.7M":
        raise ValueError(f"{path}: diode model expects 4.7 MΩ Kelvin sense pulls")
    verify_xml(path, {}, dict.fromkeys(coils, relay))
    return has_derived_sense_bias(path, refs)



def evaluate(derived=False, held=False):
    limits = []
    errors = []
    rails = [(avdd, *bias) for avdd in (4.75, 5., 5.25)
             for bias in sense_bias_corners(avdd, derived, held)]
    sense_n = HELD_SENSE_N if held else 100
    pull_n = HELD_PULL_N if held else 4.7e6
    for (avdd, negative_bias, bias_series), idac, rlead, bias_tolerance in product(
            rails, (.00094, .00106), (0., 10.), (-.01, .01)):
        # Each force leg has rlead ohms, including its contact. Both sense wires are separate.
        rp = 100 + 4.7e6 * (1 + bias_tolerance)
        rn = sense_n + pull_n * (1 - bias_tolerance) + bias_series

        def at(vf):
            # Kirchhoff at the grounded end of the DUT, including both sense-bias currents.
            vlo = rlead * (idac + (avdd - vf) / rp + negative_bias / rn) / (1 + rlead/rp + rlead/rn)
            vhi = vlo + vf
            adc_diff = vhi + 100 * (avdd - vhi)/rp - (vlo + sense_n * (negative_bias - vlo)/rn)
            return vhi + idac*rlead, adc_diff
        drive0, _ = at(0.)
        drive1, _ = at(1.)
        ceiling = (avdd - .9 - drive0) / (drive1 - drive0)
        limits.append((avdd, ceiling))
        for vf in (.2, .7, 3.2, 4.):
            drive, sensed = at(vf)
            if drive <= avdd - .9:
                errors.append(abs(sensed - vf))
    return dict(corners=len(limits), min_settled_vf_by_avdd={
        str(v): min(limit for rail, limit in limits if rail == v) for v in (4.75, 5., 5.25)},
        largest_resistive_sense_error_uv=max(errors)*1e6,
        excitation_ma_within_compliance=[.94, 1.06], maximum_combined_force_ohm=20,
        register_bytes={mode: bytes(reg).hex(' ') for mode, reg in REGISTERS.items()},
        sequence=['Select the card with both relays open. Disconnect IDAC routes and turn current off.',
                  'Measure AVDD/4 with the internal reference and a fresh conversion.',
                  'Close contacts on a passive DUT, wait for relay operation and bounce to finish.',
                  'Program bias_unrouted; allow at least 200 us IDAC startup, then select diode.',
                  'Start fresh conversions after each MUX change. Verify AIN1 against AVDD - 0.9 V with measurement uncertainty before reporting Vf.',
                  'Clear REG3 IDAC routing and turn off REG2 excitation before releasing contacts.'],
        limits='DC compliance only. Individual AVDD calibration is needed for absolute volts. '
               'Accuracy of the ADC, contacts in motion, IDAC recovery and open-lead detection are separate.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('daughter', type=Path)
    args = parser.parse_args()
    refs = {comp.get("ref") for comp in ElementTree.parse(args.daughter).findall("./components/comp")}
    result = evaluate(check_card(args.daughter), has_held_sense(args.daughter, refs))
    if not (result['min_settled_vf_by_avdd']['4.75'] > 3.82 and
            result['min_settled_vf_by_avdd']['5.0'] > 4.07):
        raise ValueError('Diode compliance regression')
    print(json.dumps(result, indent=2))
