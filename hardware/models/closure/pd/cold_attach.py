"""Assess simulated cold attach with zero initial VBUS and a charge metric."""
import re
import subprocess

THRESHOLD_A = 0.100
REGION_GAP_S = 100e-6


def nominal_capacitance_uf(main, net):
    refs = {pin.rsplit(".", 1)[0] for pin in main.nets[net] if pin.startswith("C")}
    total = 0.0
    for ref in sorted(refs):
        part = main.parts[ref]
        if part.dnp:
            continue
        match = re.match(r"(\d+(?:\.\d+)?)([un])F(?:\s|$)", part.value, re.I)
        if match is None:
            raise ValueError(f"{ref}: capacitance is not defined for the {net} screen")
        magnitude, unit = match.groups()
        total += float(magnitude) * (1 if unit.lower() == "u" else .001)
    return total


def local_bypass(main):
    """Screen the working TPS25751D local VIN and 3.3 V LDO capacitors."""
    rated = ("CL31B106KBHNNNE", "10uF 50V X7R 1206")
    fitted = [(main.parts[ref].mpn, main.parts[ref].value) for ref in ("C602", "C603")]
    if all(mpn == "CL10A106KP8NNNC" for mpn, _ in fitted):
        return None  # Historical snapshots retain the original fitted capacitors.
    if fitted != [rated, rated] or any(main.parts[ref].dnp for ref in ("C602", "C603")):
        raise ValueError("TPS25751D local 3.3 V bypass screen requires both C602 and C603")
    for pins, net in (
        (("C602.1", "U601.38"), "3V3_AON"),
        (("C603.1", "U601.1"), "PD_LDO_3V3"),
        (("C602.2", "C603.2"), "GND"),
    ):
        for pin in pins:
            main.require_pin(pin, net)
    # Manufacturer curves are typical, measured separately for DC and AC.
    # Apply screen factors for bias up to 3.6 V, small-signal drive and aging.
    lower = 10 * .90 * .85 * .90 * .82 * .90
    nominal_total = nominal_capacitance_uf(main, "PD_LDO_3V3")
    # Bound the inrush-side total before negative DC derating. Ignore
    # negative aging and reserve +3% for the positive part of the bias curve.
    upper = nominal_total * 1.10 * 1.15 * 1.03
    return {
        "local_low_screen_uf": lower,
        "ldo_nominal_total_uf": nominal_total,
        "ldo_high_screen_uf": upper,
        "meets_screen": lower >= 5 and upper <= 25,
        "scope": "Typical-curve engineering screen; actual low corner, combined excitation and layout remain unverified.",
    }


def cc_protection(main):
    """Audit the TPD6S300A CC-only path and its receiver capacitance budget."""
    if "U607" not in main.parts:
        if not all(ref in main.parts and main.parts[ref].mpn == "ESD751DYAR"
                   for ref in ("D601", "D602")):
            raise ValueError("USB-C CC protector or recognized historical shunts are missing")
        return None  # Historical native exports predate the series protector.
    parts = {
        "U607": ("TPD6S300ARUKR", "TPD6S300ARUKR"),
        "C613": ("CL10B105KA8NNNC", "1uF 25V X7R 0603"),
        "C614": ("GRM188R71H104KA93D", "100nF 50V X7R 0603"),
        "C605": ("GRM1555C1H221JA01D", "220pF 50V C0G 0402"),
        "C606": ("GRM1555C1H221JA01D", "220pF 50V C0G 0402"),
    }
    for ref, (mpn, value) in parts.items():
        part = main.parts[ref]
        if (part.mpn, part.value, part.dnp) != (mpn, value, False):
            raise ValueError(f"{ref}: CC protection requires fitted {mpn} with value {value}")
    local = "/USB-C PD/"
    for net, exact_pins in {
        "USB_CC1": ("J601.A5", "U607.4", "U607.7"),
        "USB_CC2": ("J601.B5", "U607.5", "U607.6"),
        "PD_CC1_PROT": ("U607.12", "U601.28", "C605.1"),
        "PD_CC2_PROT": ("U607.11", "U601.29", "C606.1"),
        "PD_CC_VBIAS": ("U607.3", "C614.1"),
    }.items():
        if set(main.nets.get(local + net, ())) != set(exact_pins):
            raise ValueError(f"{net}: incorrect connector, protector or TPS25751 pin set")
    for pin in ("U607.10", "U601.1", "C613.1"):
        main.require_pin(pin, "PD_LDO_3V3")
    for pin in (8, 13, 16, 17, 18, 19, 20, 21):
        main.require_pin(f"U607.{pin}", "GND")
    for ref in ("C605", "C606", "C613", "C614"):
        main.require_pin(ref + ".2", "GND")
    for pin in (1, 2, 9, 14, 15):
        net = main.pins.get(f"U607.{pin}")
        if net is not None and (not net.startswith("unconnected-") or len(main.nets[net]) != 1):
            raise ValueError(f"U607.{pin}: expected unused SBU or fault output")
    # SLVSEL8 §7.6: protector 60–120 pF powered. SLVSH93A §6.14:
    # controller adds up to 120 pF. C0G tolerance ±5%, ±30 ppm/°C.
    minimum_external_pf = 220 * .95 * .997 + 60
    maximum_external_pf = 220 * 1.05 * 1.003 + 120
    maximum_total_pf = maximum_external_pf + 120
    # TPS25751 §6.4 specifies 200–480 pF external, including the trace.
    # The USB-PD receiver limit includes the controller's own capacitance.
    remaining_pf = min(480 - maximum_external_pf, 600 - maximum_total_pf)
    assert minimum_external_pf >= 200 and remaining_pf > 0
    # Samsung typical dC/dV at 3.6 V, then tolerance, temperature, AC and age.
    vpwr_low_uf = .8996 * .90 * .85 * .82 * .90
    return {
        "powered_external_capacitance_without_layout_pf": [minimum_external_pf, maximum_external_pf],
        "powered_rx_capacitance_without_layout_pf": [minimum_external_pf, maximum_total_pf],
        "layout_capacitance_budget_pf": remaining_pf,
        "protector_max_steady_supply_ma": .135,
        "protector_local_vpwr_nominal_uf": 1,
        "protector_local_vpwr_minimum_uf": .3,
        "protector_local_vpwr_low_screen_uf": vpwr_low_uf,
        "dead_battery_handoff_and_vconn": "OPEN: confirm on both connector orientations",
    }


def receptacle_bypasses(main):
    """Validate the four VBUS bypasses and calculate their static capacitance."""
    contacts = {"C615": "A4", "C616": "A9", "C617": "B4", "C618": "B9"}
    if not contacts.keys() & main.parts.keys():
        return None  # Historical sheets used C601 alone on raw VBUS.
    for ref, contact in contacts.items():
        part = main.parts.get(ref)
        if part is None or (part.mpn, part.value, part.dnp) != (
            "GRM1885C1H103JA01D", "10nF 50V C0G 0603", False
        ):
            raise ValueError(f"{ref}: VBUS bypass population must match the native model")
        main.require_pin(f"{ref}.1", "USB_VBUS_RAW")
        main.require_pin(f"{ref}.2", "GND")
        main.require_pin(f"J601.{contact}", "USB_VBUS_RAW")
    # Murata C0G, ±5% and ±30 ppm/°C across the catalog temperature range.
    low = .040 * .95 * .997
    high = .040 * 1.05 * 1.003
    return {"target_contacts": contacts, "nominal_uf": .040,
            "screen_low_uf": low, "screen_high_uf": high,
            "requires_local_receptacle_layout": True}


def verify_native_assumptions(main):
    low_profile = main.parts["C3416"].mpn == "CL31A226KAHNNNE"
    moved_capacitor = low_profile and main.pins.get("C3424.1") == "PD_SINK"
    bulk_parts = (
        ("C3416", "CL31A226KAHNNNE", "22uF "),
        ("C3423", "CL31A226KAHNNNE", "22uF "),
        ("C3424", "CL31B475KBHNNNE", "4.7uF "),
    ) if low_profile else (("C3416", "TMK325ABJ476MM-P", "47uF "),)
    for ref, mpn, value in (
        ("C601", "1206B475K500NT", "4.7uF "),
        ("C3409", "CC0603KRX7R9BB104", "100nF "),
        ("R3422", "RC1206FR-073K3L", "3.3k 1% "),
        *bulk_parts,
    ):
        part = main.parts[ref]
        if part.dnp or part.mpn != mpn or not part.value.startswith(value):
            raise ValueError(f"{ref}: cold attach model requires fitted {mpn} with value {value.strip()}")
        main.require_pin(f"{ref}.2", "GND")
    for pins, net in (
        (("C601.1", "J601.A4", "J601.A9", "J601.B4", "J601.B9", "U601.23", "U601.32"), "USB_VBUS_RAW"),
        (("C3409.1", "C3416.1", "R3422.1", "U601.20", "U3403.5"), "PD_PPHV"),
        (("U3403.6",), "PD_SINK"),
    ):
        for pin in pins:
            main.require_pin(pin, net)
    for ref, _, _ in bulk_parts:
        main.require_pin(f"{ref}.1", "PD_SINK" if moved_capacitor and ref == "C3424" else "PD_PPHV")
    if moved_capacitor:
        bleed = main.parts["R820"]
        if bleed.dnp or bleed.mpn != "RC0402FR-0775KL" or bleed.value != "75k 1% 0402":
            raise ValueError("The relocated C3424 requires fitted 75 kΩ R820")
        main.require_pin("R820.1", "PD_SINK")
        main.require_pin("R820.2", "GND")
    if not low_profile and any(ref in main.parts for ref in ("C3423", "C3424")):
        raise ValueError("Mixed old and revised PPHV capacitor bank")
    return low_profile, moved_capacitor


def excess_regions(samples):
    """Return above-threshold charge per region using linear interpolation."""
    charges = []
    last_above = None
    for (t0, i0), (t1, i1) in zip(samples, samples[1:]):
        y0, y1 = i0 - THRESHOLD_A, i1 - THRESHOLD_A
        if max(y0, y1) <= 0:
            continue
        start, end = t0, t1
        if y0 < 0:
            start = t0 + (t1 - t0) * (-y0) / (y1 - y0)
        if y1 < 0:
            end = t0 + (t1 - t0) * y0 / (y0 - y1)
        if last_above is None or start - last_above >= REGION_GAP_S:
            charges.append(0.0)
        charges[-1] += (max(y0, 0) + max(y1, 0)) * (end - start) / 2
        last_above = end
    return charges


def run(executable, output, name, rise_ms, pphv_slew, pphv_cap_uf, bias_curve=None, *, direct_uf=5.17):
    rise = rise_ms / 1000
    finish = 0.003 + (4.8 / (pphv_slew * 1000) if pphv_slew else 0.001)
    final = 4.8 if pphv_slew else 0
    if bias_curve is None:
        bulk = f"Clocal pphv 0 {pphv_cap_uf}u"
    else:
        points = ", ".join(f"{voltage}, {capacitance}" for voltage, capacitance in bias_curve)
        # The curve is small-signal capacitance dQ/dV. Multiply it by
        # the imposed slew, rather than differentiating C(V) times V.
        bulk = (f"Blocal pphv 0 I={{time > 0.003 && time < {finish} ? "
                f"{pphv_slew * 0.001} * pwl(v(pphv), {points}) : 0}}")
    deck = f"""* {name}: conditional source and load, no vendor controller model
Vpartner partner 0 PWL(0 0 {rise} 4.8 120m 4.8)
Rpartner partner raw 0.30
Cdirect raw 0 {direct_uf}u
Bisland raw 0 I=0.025*max(0,min(1,v(raw)/2.7))
Vlocal pphv 0 PWL(0 0 3m 0 {finish} {final} 120m {final})
{bulk}
Rbleed pphv 0 3333
Binput raw 0 I=max(0,-i(Vlocal))
Bmeasure total 0 V=-i(Vpartner)
.control
set wr_singlescale
tran 1u 102m
wrdata {name}.dat v(total) v(raw)
quit
.endc
.end
"""
    (output / f"{name}.cir").write_text(deck)
    run_result = subprocess.run([executable, "-b", f"{name}.cir"], cwd=output,
                                capture_output=True, text=True, check=True, timeout=30)
    (output / f"{name}.log").write_text(run_result.stdout + run_result.stderr)
    rows = [tuple(map(float, row.split())) for row in (output / f"{name}.dat").read_text().splitlines()]
    assert len(rows) >= 100000 and rows[0][2] == 0 and rows[-1][0] >= 0.1
    regions = excess_regions([(t, current) for t, current, _ in rows if t <= 0.1])
    return {
        "peak_ma": 1000 * max(row[1] for row in rows),
        "steady_ma": rows[-1][1] * 1000,
        "region_charges_uc": [q * 1e6 for q in regions],
        "minimum_raw_after_ramp_v": min(v for t, _, v in rows if t > rise + 20e-6),
    }


def screen(main, executable, output):
    low_profile, moved_capacitor = verify_native_assumptions(main)
    bypasses = receptacle_bypasses(main)
    direct_uf = 5.17 + (bypasses['screen_high_uf'] if bypasses else 0)
    output.mkdir(parents=True, exist_ok=True)
    # The pulse is triangular above threshold, with 5 µC of excess charge.
    pulse = [(0, .10), (50e-6, .20), (100e-6, .10)]
    assert abs(excess_regions(pulse)[0] - 5e-6) < 1e-12
    joined = pulse + [(t + 150e-6, i) for t, i in pulse]
    separated = pulse + [(t + 250e-6, i) for t, i in pulse]
    assert len(excess_regions(joined)) == 1 and len(excess_regions(separated)) == 2

    nominal = 48.8 if low_profile else 47.1
    if moved_capacitor:
        nominal = 44.1
    cases = {name: run(executable, output, name, rise_ms, slew, cap, direct_uf=direct_uf)
             for name, rise_ms, slew, cap in (
        ("gated_slow_source", 1.0, 0, nominal),
        ("gated_fast_source", 0.1, 0, nominal),
        ("unqualified_native_nominal", 0.1, 2.0, nominal),
        ("unqualified_pphv_candidate", 0.1, 2.0, 85),
    )}
    assert not cases["gated_slow_source"]["region_charges_uc"]
    assert cases["gated_fast_source"]["peak_ma"] > 100
    assert abs(cases["gated_fast_source"]["peak_ma"] - cases["unqualified_pphv_candidate"]["peak_ma"]) < .01
    assert len(cases["gated_fast_source"]["region_charges_uc"]) == 1
    assert len(cases["unqualified_native_nominal"]["region_charges_uc"]) == 2
    assert len(cases["unqualified_pphv_candidate"]["region_charges_uc"]) == 2
    assert (max(cases["unqualified_pphv_candidate"]["region_charges_uc"])
            > max(cases["unqualified_native_nominal"]["region_charges_uc"]))
    # Initial tolerance for the fitted PPHV bank, before bias and temperature.
    initial_low_uf = nominal * .90 if low_profile else 47 * .80 + .1 * .90
    total_high_uf = None
    if low_profile and not moved_capacitor:
        # Samsung CL31A226KAHNNNE and CL31B475KBHNNNE DCBias charts,
        # interpolated at 25 °C, with C3409 approximated as 0.1 µF.
        bias_curve = tuple((v, c + .1) for v, c in (
            (0, 48.700000), (1, 48.913824), (2, 45.764202),
            (3, 41.113530), (4, 36.286976), (4.8, 32.672195), (5, 31.842440)))
        cases["unqualified_native_typical_bias"] = run(
            executable, output, "unqualified_native_typical_bias", .1, 2.0, nominal, bias_curve, direct_uf=direct_uf)
    if low_profile:
        # Include raw VBUS and downstream capacitors, even when U3403 or
        # other switches would isolate them. +3% covers the fitted bank's
        # modeled positive DC-bias peak before its capacitance falls.
        total_high_uf = 1.10 * 1.15 * (
            (nominal - .1) * 1.03 + .1
            + nominal_capacitance_uf(main, "USB_VBUS_RAW")
            + nominal_capacitance_uf(main, "PD_SINK")
            + (4.7 * .03 if moved_capacitor else 0))
        if total_high_uf > 100:
            raise ValueError(f"Modeled total USB bulk {total_high_uf:.2f} µF exceeds 100 µF")
    # TI SLVSH93A §6.4 lists 47 µF in NOM and leaves MIN blank.
    # Footnote 5 applies the 100 µF bus bulk limit after a contract.
    effective_target_uf = 47
    return {
        "status": "OPEN",
        "reason": "Cold island consumption and internal PPHV turn-on are scenario inputs without guaranteed bounds",
        "local_3v3_bypass": local_bypass(main),
        "cc_protection": cc_protection(main),
        "receptacle_bypasses": bypasses,
        "direct_vbus_test_capacitance_uf": direct_uf,
        "pphv_capacitance": {
            "initial_low_uf": initial_low_uf,
            "effective_nominal_target_uf": effective_target_uf,
            "datasheet_figure_9_26_nominal_uf": 44.1,
            "datasheet_minimum_uf": None,
            "post_contract_bulk_limit_uf": 100,
            "initial_low_reaches_nominal_target": initial_low_uf >= effective_target_uf,
            "fitted_nominal_uf": nominal,
            "low_profile_bank": low_profile,
            "c3424_on_pd_sink": moved_capacitor,
            "post_contract_total_high_screen_uf": total_high_uf,
        },
        "cases": cases,
    }
