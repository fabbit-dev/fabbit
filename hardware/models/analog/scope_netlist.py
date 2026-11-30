"""Check the modeled scope and DMM paths against the native working-population XML."""

from hashlib import sha256
from itertools import product
from xml.etree import ElementTree
if __package__:
    from .dmm_selector import topology as dmm_topology
    from .model import SCOPE_X10_CAPS
else:
    from dmm_selector import topology as dmm_topology
    from model import SCOPE_X10_CAPS


def detect_scope_revision(components):
    markers = ("R1114", "R1124", "C1116", "C1126", "C1117", "C1127")
    if not any(ref in components for ref in markers):
        return "legacy"
    capacitor_refs = ("C1113", "C1114", "C1115", "C1123", "C1124", "C1125")
    observed = tuple(
        components[ref].findtext("value", "").split()[0]
        if ref in components and components[ref].findtext("value", "").strip() else None
        for ref in capacitor_refs
    )
    for revision, values in SCOPE_X10_CAPS.items():
        if observed == tuple(f"{value:g}pF" for value in values) * 2:
            return revision
    actual = dict(zip(capacitor_refs, observed))
    raise ValueError(f"Unrecognized or mixed two-channel Scope capacitor set: {actual}")


EVT_LINKS = (
    "R1301", "R1302", "R1307", "R1322", "R1331", "R1335", "R1342", "R1351", "R1355",
    "R1401", "R1402", "R1403", "R1404", "R1405", "R1406", "R1407",
    "R1420", "R1427", "R1440", "R1447",
)


def adc_open_conditions(sensed_rails, reset_rails):
    required = {"1V8_AVDD", "1V8_DVDD"}
    conditions = []
    if not required.issubset(reset_rails):
        conditions.append("SPI RESETN release is not qualified by both ADC rails.")
    if not required.issubset(sensed_rails):
        conditions.append("The hardware PD path does not monitor both ADC rails.")
    conditions.append("Hardware PD assertion timing remains unverified.")
    return conditions


def adc_rail_thresholds():
    """Check the divider trade-off against the HMCAD1511 and DBV regulator limits."""
    adc_min = 1.7
    dvdd_min = 1.8 - .040  # TPS7A20 Rev. H §5.5, DBV below 2.8 V.
    # 0.1% initial tolerance plus a 40 °C excursion at 25 ppm/°C.
    resistor_factors = (.998, 1.002)
    options = {}
    for nominal_top in (4990, 5000, 5020, 5050, 5110):
        falling, rising = [], []
        for top_factor, bottom_factor, reference, hysteresis, sense_current in product(
            resistor_factors, resistor_factors, (1.15 * .99, 1.15 * 1.01),
            (.00325, .00825), (-100e-9, 100e-9),
        ):
            top = nominal_top * top_factor
            ratio = 1 + top / (10000 * bottom_factor)
            falling.append(reference * ratio + top * sense_current)
            rising.append(reference * (1 + hysteresis) * ratio + top * sense_current)
        options[nominal_top] = {
            "falling_v": [min(falling), max(falling)],
            "rising_v": [min(rising), max(rising)],
            "warning_margin_above_adc_min_mv": (min(falling) - adc_min) * 1000,
            "startup_margin_below_dvdd_floor_mv": (dvdd_min - max(rising)) * 1000,
        }
    return {
        "r1507_r1509_options_ohm": options,
        "fixed_tps389018_min_falling_v": 1.73 * .99,
        "fixed_tps389018_max_rising_v": 1.740 * 1.01,
        "dvdd_regulated_floor_v": dvdd_min,
        "dvdd_floor_requires_ldo_input_at_least_v": 2.1,
        "adc_recommended_floor_v": adc_min,
        "dividers_use_independent_temperature_factors": True,
        "supervisor_sense_current_screen_na": 100,
    }


def adc_upstream_fall_screen(*, feedback_fitted=False):
    """Evaluate U1501 with all open-drain outputs released before the dip."""
    def bounds(value, tolerance):
        return (value * (1 - tolerance), value * (1 + tolerance))

    trips = []
    feedback_loads = bounds(1_100_000, .0035) if feedback_fitted else (float("inf"),)
    for top, bottom, fb, pullup, pulldown, schmitt_load, feedback_load, threshold, sense_i, boot_i in product(
        bounds(82500, .0035), bounds(11700, .0035), bounds(1e6, .0035),
        bounds(12000, .0035), bounds(22000, .02), bounds(55200, .0035), feedback_loads,
        bounds(.405, .02), (-25e-9, 25e-9), (-6e-6, 6e-6),
    ):
        # The fitted witness adds a path through R1590 and R1591 to ground.
        boot_g = 1 / pullup + 1 / pulldown + 1 / schmitt_load + 1 / feedback_load + 1 / fb

        def port_for_sense(v):
            boot = (v / fb - boot_i) / boot_g
            return (v * (1 / top + 1 / bottom + 1 / fb) + sense_i - boot / fb) / (
                1 / top + 1 / (pullup * boot_g * fb))

        trips.append((port_for_sense(threshold), port_for_sense(.95 * threshold)))

    falling, overdrive = (tuple(values) for values in zip(*trips))
    buck_min = 2.5
    headroom = min(overdrive) - buck_min
    return {
        "corner_count": len(trips),
        "scope_feedback_load_included": feedback_fitted,
        "mezz_vsys_at_sense_trip_v": [min(falling), max(falling)],
        "mezz_vsys_at_5_percent_sense_overdrive_v": [min(overdrive), max(overdrive)],
        "buck_recommended_input_floor_v": buck_min,
        "maximum_total_delay_us_at_mezz_slopes_v_per_ms": {
            str(slope): 1000 * headroom / slope for slope in (1, 5, 10, 20, 50)
        },
        "qualification": "Linear MEZZ_VSYS fall with U504 regulating above its input floor. "
        "Timing budget starts at 5% SENSE overdrive and includes the receiver and ADC. "
        "Supervisor delay and local rail collapse are not bounded by this calculation.",
    }


def adc_feedback_active_levels(*, reset_buffer_fitted=False):
    """Apply published AXC output limits at the fitted readback loads."""
    bias_min = 3300 * .99
    low_input_a, high_input_a = 100e-6, 1e-6  # TCA9554 §6.5, endpoint tests.
    logic_input_a = 5e-6
    series_max = 1000 * 1.01
    pd_low_load_a = 3.6 / bias_min + low_input_a + logic_input_a
    reset_high_load_a = 3.6 / bias_min + high_input_a + logic_input_a
    pd_low_upper_v = .45 + low_input_a * series_max
    reset_high_lower_v = (2.9 if reset_buffer_fitted else 2.3) - high_input_a * series_max
    return {
        "mezz_3v3_v": [3., 3.6],
        "pd_low_current_ma": 1000 * pd_low_load_a,
        "resetn_high_current_ma": 1000 * reset_high_load_a,
        "pd_low_upper_v": pd_low_upper_v,
        "pd_low_screen_margin_v": .2 * 3. - pd_low_upper_v,
        "resetn_high_lower_v_from_loaded_table": reset_high_lower_v,
        "resetn_high_margin_at_u1012_v": (.2 * 3. - .1 - high_input_a * series_max
                                        if reset_buffer_fitted else reset_high_lower_v - .8 * 3.6),
        "resetn_high_margin_to_u1593_threshold_v": 2.3 - 2.,
        "resetn_readback_buffer_fitted": reset_buffer_fitted,
        "qualification": "AXC §5.5 loaded limits, using the 1.65 V VOL and 3 V VOH rows. "
        "TCA9554 input currents are endpoint screens. A negative margin means the table "
        "does not prove a valid level; it does not predict the actual output voltage.",
    }


def check_working_netlist(path, *, scope_revision=None):
    """Check nominal values, selected signal connections and base DNP isolation."""
    content = path.read_bytes()
    root = ElementTree.fromstring(content)
    components = {row.attrib["ref"]: row for row in root.findall("./components/comp")}
    pin_nets = {(node.attrib["ref"], node.attrib["pin"]): net.attrib["name"]
                for net in root.findall("./nets/net") for node in net.findall("node")}
    pin_types = {(node.attrib["ref"], node.attrib["pin"]): node.attrib.get("pintype")
                 for net in root.findall("./nets/net") for node in net.findall("node")}
    errors = []
    count = 0

    def expect(label, observed, expected):
        nonlocal count
        count += 1
        if observed != expected:
            errors.append(f"{label}: expected {expected!r}, observed {observed!r}")

    def part(ref, value, *pins):
        row = components.get(ref)
        text = row.findtext("value", "") if row is not None else ""
        expect(ref + " value", text.split()[0] if text else None, value)
        for pin, net in pins:
            expect(f"{ref}.{pin}", pin_nets.get((ref, str(pin))), net)

    def property_row(ref, name):
        row = components.get(ref)
        return row.find(f"property[@name='{name}']") if row is not None else None

    def dnp(ref):
        return property_row(ref, "dnp") is not None

    try:
        detected = detect_scope_revision(components)
    except ValueError as error:
        return {"sha256": sha256(content).hexdigest(), "scope_revision": scope_revision,
                "dmm_revision": None, "checks": 1, "errors": [str(error)]}
    revision = detected if scope_revision is None else scope_revision
    expect("Scope divider revision", detected, revision)
    compensated = revision in SCOPE_X10_CAPS

    def fitted(ref, value, footprint, *pins):
        part(ref, value, *pins)
        expect(ref + " DNP", dnp(ref), False)
        row = components.get(ref)
        expect(ref + " footprint", row.findtext("footprint") if row is not None else None, footprint)

    r1206 = "Resistor_SMD:R_1206_3216Metric"
    r0805 = "Resistor_SMD:R_0805_2012Metric"
    r0603 = "Resistor_SMD:R_0603_1608Metric"
    c0603 = "Capacitor_SMD:C_0603_1608Metric"
    front_sheet = "/Scope input buffers, EVT/"
    fda_sheet = "/Scope FDA and ADC isolation EVT/"
    gain_monitor = "U1413" in components or "U1414" in components
    if gain_monitor:
        raw = front_sheet + "CH_ARM_READY_RAW"
        ready = "CH_ARM_READY"
        fitted("U1414", "TPS3808G50DBVR", "Package_TO_SOT_SMD:SOT-23-6",
               (1, ready), (2, "GND"), (3, "CH_CTL_3V3"),
               (5, front_sheet + "CH_GAIN_VP"), (6, "CH_CTL_3V3"))
        expect("U1414 open CT", pin_nets.get(("U1414", "4"), "").startswith("unconnected-"), True)
        fitted("C1430", "100nF", c0603, (1, "CH_CTL_3V3"), (2, "GND"))
        fitted("R1475", "10k", "Resistor_SMD:R_0402_1005Metric", (1, raw), (2, ready))
        part("U1404", "SN74LVC1G11DBVR", (4, raw))
        part("U1412", "SN74LVC1G11DBVR", (1, ready), (4, "/Scope input and clock support/CH_ARM_CLR_N"))
        expect("scope latch asynchronous clear", pin_nets.get(("U1411", "6")),
               "/Scope input and clock support/CH_ARM_CLR_N")
    missing_links = [ref for ref in EVT_LINKS if ref not in components]
    expect("scope link symbols missing", missing_links, [])
    fitted_links = sum(ref in components and not dnp(ref) for ref in EVT_LINKS)
    scope_assembly = {0: "isolated-base", len(EVT_LINKS): "Scope_EVT"}.get(fitted_links, "mixed")
    expect("recognized scope link population", scope_assembly != "mixed", True)
    for ref in EVT_LINKS:
        expect(ref + " DNP", dnp(ref), scope_assembly == "isolated-base")
    part("K606", "HFD4/3-LSR", (3, "CH1_SMA_SIGNAL"), (4, "DMM_INPUT_RAW"), (6, "CH1_SCOPE_IN"))
    for ch, front, fda, adc_p, adc_n in ((1, 1420, 1329, 47, 46), (2, 1440, 1349, 44, 43)):
        prefix = f"CH{ch}"
        divider = 1100 + ch * 10
        relay = 599 + 2 * ch
        source_net = "CH1_SCOPE_IN" if ch == 1 else "CH2_SMA_SIGNAL"
        part(f"J{1100 + ch}", "Molex", (1, prefix + "_SMA_SIGNAL"), (2, "GND"))
        part(f"K{relay}", "HFD4/3-LSR",
             (2, prefix + "_AC_DISCH"), (3, prefix + "_AC_CAP_IN"), (4, source_net),
             (6, prefix + "_AC_CAP_OUT"), (7, source_net))
        tap = prefix + ("_DIRECT_TAP" if compensated else "_DIRECT")
        part(f"K{relay + 1}", "HFD4/3-LSR",
             (2, prefix + "_ATTEN_IN"), (3, prefix + "_AC_CAP_OUT"), (4, prefix + "_DIRECT"),
             (5, tap), (6, prefix + "_DIV_OUT"), (7, prefix + "_ATTEN_OUT"))
        for suffix in (1, 2):
            part(f"C{divider + suffix}", "10nF",
                 (1, prefix + "_AC_CAP_IN"), (2, prefix + "_AC_CAP_OUT"))
        atten_in, atten_out = prefix + "_ATTEN_IN", prefix + "_ATTEN_OUT"
        top_r, bottom_r, direct_r = ("976k", "32.4k", "332k") if compensated else ("900k", "100k", "1M")
        top_c, bottom_c, fine_c = (
            tuple(f"{value:g}pF" for value in SCOPE_X10_CAPS[revision])
            if compensated else ("8.2pF", "91pF", "2.2pF")
        )
        fitted(f"R{divider + 1}", top_r, r1206, (1, atten_in), (2, atten_out))
        fitted(f"R{divider + 2}", bottom_r, r0603, (1, atten_out), (2, "GND"))
        fitted(f"R{divider + 3}", direct_r, r0805, (1, tap), (2, "GND"))
        fitted(f"C{divider + 3}", top_c, c0603, (1, atten_in), (2, atten_out))
        fitted(f"C{divider + 4}", bottom_c, c0603, (1, atten_out), (2, "GND"))
        if compensated:
            fitted(f"R{divider + 4}", "665k", r1206, (1, prefix + "_DIRECT"), (2, tap))
            fitted(f"C{divider + 5}", fine_c, c0603, (1, atten_out), (2, "GND"))
            fitted(f"C{divider + 6}", "14pF", c0603, (1, prefix + "_DIRECT"), (2, tap))
            fitted(f"C{divider + 7}", "7.5pF", c0603, (1, tap), (2, "GND"))
        else:
            evt = property_row(f"C{divider + 4}", "EVT Value")
            expect(f"C{divider + 4} EVT Value", evt.get("value") if evt is not None else None,
                   "56pF 50V C0G 1%")
            part(f"C{divider + 5}", "2.2pF", (1, atten_in), (2, atten_out))
            expect(f"C{divider + 5} DNP", dnp(f"C{divider + 5}"), True)
        part(f"R{front}", "0R", (1, prefix + "_DIV_OUT"), (2, front_sheet + prefix + "_GUARD_S"))
        part(f"R{front + 1}", "270R", (1, front_sheet + prefix + "_GUARD_D"), (2, front_sheet + prefix + "_BUF_IN"))
        part(f"R{front + 3}", "715R", (1, front_sheet + prefix + "_LO_R"), (2, front_sheet + prefix + "_SUM"))
        part(f"R{front + 5}", "499R", (1, front_sheet + prefix + "_AMP_OUT"), (2, front_sheet + prefix + "_SUM"))
        part(f"R{front + 7}", "0R", (1, front_sheet + prefix + "_AMP_OUT"), (2, prefix + "_FDA_IN"))
        for offset, input_net, other_net in (
            (-4, prefix + "_FDA_IN", f"{fda_sheet}FDA_{prefix}_INP"),
            (-3, "GND", f"{fda_sheet}FDA_{prefix}_INN"),
            (-2, f"{fda_sheet}FDA_{prefix}_FBN", f"{fda_sheet}FDA_{prefix}_INP"),
            (-1, f"{fda_sheet}FDA_{prefix}_FBP", f"{fda_sheet}FDA_{prefix}_INN"),
        ):
            value = "178R" if compensated and offset <= -3 else "402R"
            fitted(f"R{fda + offset}", value, r0603, (1, input_net), (2, other_net))
        for leg, offset, pin in (("P", 0, adc_p), ("N", 4, adc_n)):
            ref = fda + offset
            pad = f"{fda_sheet}FDA_PRE_SW_{prefix}_{leg}"
            adc = f"SCOPE_{prefix}_ADC_{leg}"
            part(f"R{ref}", "40.2R", (1, f"{fda_sheet}FDA_{prefix}_OUT{leg}"), (2, pad))
            part(f"R{ref + 1}", "53.6R", (1, pad), (2, "GND"))
            part(f"R{ref + 2}", "0R", (1, f"{fda_sheet}FDA_SW_{prefix}_{leg}"), (2, adc))
            part(f"R{ref + 3}", "2.2k", (1, adc), (2, "GND"))
            expect(f"U701.{pin}", pin_nets.get(("U701", str(pin))), adc)
    relay_mid = "/Analog signal relays/DMM_SCOPE_MID"
    expect("K606.2", pin_nets.get(("K606", "2")), relay_mid)
    expect("K606.7", pin_nets.get(("K606", "7")), relay_mid)
    dmm_sheet = "/Multimeter voltage and high R/"
    mid, sense, ref, buffered, ain0, ain1 = (
        dmm_sheet + name for name in (
            "DMM_DIV_TOP_MID", "DMM_SENSE", "DMM_REF_2V5", "DMM_BUFFERED", "DMM_AIN0", "DMM_AIN1",
        )
    )
    part("R1001", "4.87M", (1, "DMM_INPUT_RAW"), (2, mid))
    part("R1014", "4.87M", (1, mid), (2, sense))
    part("R1002", "249k", (1, sense), (2, ref))
    part("U1002", "REF5025AIDR", (6, ref))
    part("U1003", "OPA197IDBVR", (1, buffered), (3, sense), (4, buffered))
    part("R1003", "39.2k", (1, buffered), (2, ain0))
    part("R1004", "39.2k", (1, ref), (2, ain1))
    for offset, ain in enumerate((ain0, ain1)):
        part(f"R{1010 + offset}", "2.00k", (1, ain), (2, "+5V_A"))
        part(f"R{1012 + offset}", "2.10k", (1, ain), (2, "GND"))
    part("U1001", "ADS1220IPWR", (10, ain1), (11, ain0))
    dmm_revision = dmm_topology(components, pin_nets, expect)

    adc_powerdown = None
    if "U1501" in components:
        boot, pd = "MEZZ_ADC_BOOT_OK", "SCOPE_ADC_PD"
        reset_pin = pin_nets.get(("U701", "5"))
        reset = "ADC_RESET_N" if reset_pin == "ADC_RESET_N" else "/Oscilloscope ADC/ADC_RESET_N"
        expect("U701.5", reset_pin, reset)
        reset_follows_pd = "U1506" in components
        reset_hold = pin_nets.get(("U1506", "1")) == "SCOPE_RESET_HOLD"
        if reset_follows_pd:
            expect("SPI reset global net", reset, "ADC_RESET_N")
            part("R705", "220k", (1, "GND"), (2, reset))
            part("U1506", "SN74LVC1G02DBVT" if reset_hold else "SN74AUP1G04DBVR",
                 (2, pd), (3, "GND"), (4, reset), (5, "1V8_DVDD"))
            if reset_hold:
                hold_net = "SCOPE_RESET_HOLD"
                part("U1403", "TCA9534APWR", (11, hold_net), (16, "CH_CTL_3V3"))
                part("R1415", "10k", (1, hold_net), (2, "GND"))
                expect("Reset hold default fitted pull-down", dnp("R1415"), False)
                hold_pins = {("R1415", "1"), ("U1403", "11"), ("U1506", "1")}
                if "U1598" in components:
                    hold_pins.add(("U1598", "2"))
                expect("Reset hold participants", {pin for pin, net in pin_nets.items() if net == hold_net},
                       hold_pins)
            part("C1509", "100nF", (1, "1V8_DVDD"), (2, "GND"))
            for ref in ("R705", "U1506", "C1509"):
                expect(ref + " DNP", dnp(ref), False)
        else:
            part("R705", "10k", (1, "1V8_DVDD"), (2, reset))
        csn, sdi, sck = (f"/Oscilloscope ADC/ADC_{signal}" for signal in ("CSN", "SDI", "SCK"))
        iso, disable = "ANA_SPI_ISO_EN", "/Oscilloscope ADC/ADC_SPI_DISABLE"
        for ref, pin, net in (
            ("U701", 2, csn), ("U701", 3, sdi), ("U701", 4, sck),
            ("U702", 3, sdi), ("U702", 7, sck), ("U704", 4, csn),
            ("U702", 1, "ANA_SCK"), ("U702", 5, "ANA_MOSI"), ("U704", 2, "ANA_CS_ADC_N"),
            ("J101", 61, "ANA_SCK"), ("J101", 63, "ANA_MOSI"), ("J101", 65, "ANA_CS_ADC_N"),
            ("J101", 74, iso), ("U702", 2, iso), ("U702", 6, iso), ("U703", 2, iso),
            ("U703", 4, disable), ("U704", 1, disable),
        ):
            expect(f"{ref}.{pin}", pin_nets.get((ref, str(pin))), net)
        part("U1501", "TPS3808G01DBVR",
             (1, boot), (2, "GND"), (3, "MEZZ_VSYS"), (5, "MEZZ_ADC_SENSE"), (6, "MEZZ_VSYS"))
        schmitt_input = "R1513" in components or "R1514" in components
        receiver = boot
        if schmitt_input:
            receiver = "/ADC startup/ADC_BOOT_SCHMITT"
            part("R1513", "8.20k", (1, boot), (2, receiver))
            part("R1514", "47.0k", (1, receiver), (2, "GND"))
            part("R1506", "33.0k" if reset_hold else "22.0k", (1, "1V8_DVDD"), (2, pd))
            for ref in ("R1513", "R1514", "R1506"):
                expect(ref + " DNP", dnp(ref), False)
        inverter = "SN74LVC1G14DBVR" if schmitt_input else "SN74LVC1G04DBVR"
        part("U1502", inverter, (2, receiver), (3, "GND"), (4, pd), (5, "1V8_DVDD"))
        expect("U1502 DNP", dnp("U1502"), False)
        for pin, net in ((1, "1V8_AVDD"), (6, pd), (33, "1V8_DVDD")):
            expect(f"U701.{pin}", pin_nets.get(("U701", str(pin))), net)
        sensed_rails = ["MEZZ_VSYS"]
        reset_rails = []
        for ref, rail, supply, top, bottom, timer_cap, top_r, stem in (
            ("U1503", "1V8_AVDD", "MEZZ_VSYS", "R1507", "R1508", "C1505", "4.99k", "AVDD"),
            ("U1504", "1V8_DVDD", "MEZZ_VSYS", "R1509", "R1510", "C1506", "4.99k", "DVDD"),
            ("U1505", "MEZZ_VSYS", "1V8_DVDD", "R1511", "R1512", "C1508", "7.50k", "VSYS_LOW"),
        ):
            if ref not in components:
                continue
            sense, timer = (f"/ADC startup/ADC_{stem}_{suffix}" for suffix in ("SENSE", "CT"))
            reset_output = reset == "ADC_RESET_N" and pin_nets.get((ref, "6")) == reset
            output = reset if reset_output else boot
            fixed_threshold = (
                ref in ("U1503", "U1504")
                and components[ref].findtext("fields/field[@name='MPN']") == "TPS389018DSER"
            )
            part(ref, "TPS389018DSER" if fixed_threshold else "TPS389001DSER",
                 (1, sense), (2, "GND"), (3, supply), (4, supply), (5, timer), (6, output))
            part(top, "0R" if fixed_threshold else top_r, (1, rail), (2, sense))
            part(bottom, "10.0k", (1, sense), (2, "GND"))
            part(timer_cap, "10nF", (1, timer), (2, "GND"))
            for name in (ref, top, timer_cap):
                expect(name + " DNP", dnp(name), False)
            expect(bottom + " DNP", dnp(bottom), fixed_threshold)
            if fixed_threshold:
                expect(top + " jumper MPN", components[top].findtext("fields/field[@name='MPN']"),
                       "RC0603JR-070RL")
            rails = reset_rails if reset_output else sensed_rails
            if rail not in rails:
                rails.append(rail)
        if reset_follows_pd:
            expect("direct and buffered reset drives", reset_rails, [])
            reset_rails = sensed_rails.copy()
        conditions = adc_open_conditions(sensed_rails, reset_rails)
        adc_powerdown = {
            "sensed_rails": sensed_rails,
            "pd_inverter": inverter,
            "residual_dvdd_supervisor_present": "U1505" in components,
            "residual_dvdd_supervisor_output": pin_nets.get(("U1505", "6")),
            "spi_reset_net": reset,
            "spi_reset_follows_hardware_pd": reset_follows_pd,
            "spi_reset_hold_control": "U1403.P6" if reset_hold else None,
            "spi_reset_sensed_rails": reset_rails,
            "open_condition": " ".join(conditions),
        }
        fitted_divider_mpns = {
            "R1507": "RT0603BRD074K99L", "R1509": "RT0603BRD074K99L",
            "R1508": "RT0603BRD0710KL", "R1510": "RT0603BRD0710KL",
            "U506": "TPS7A2018PDBVR",
        }
        fixed_population = tuple(
            ref in components and components[ref].findtext("fields/field[@name='MPN']") == "TPS389018DSER"
            for ref in ("U1503", "U1504")
        )
        fixed_pair = all(fixed_population)
        expect("Matched AVDD and DVDD supervisor population", any(fixed_population), fixed_pair)
        original_dividers = all(
            ref in components and not dnp(ref)
            and components[ref].findtext("fields/field[@name='MPN']") == mpn
            for ref, mpn in fitted_divider_mpns.items()
        )
        if original_dividers or fixed_pair:
            part("U506", "TPS7A2018PDBVR", (1, "PWR_2V2"), (5, "1V8_DVDD"))
            expect("U506 DNP", dnp("U506"), False)
            expect("U506 MPN", components["U506"].findtext("fields/field[@name='MPN']"), "TPS7A2018PDBVR")
            adc_powerdown["rail_thresholds"] = adc_rail_thresholds()
            adc_powerdown["rail_thresholds"]["fixed_threshold_pair_fitted"] = fixed_pair
        if fixed_pair and schmitt_input:
            part("R1501", "82.5k", (1, "MEZZ_VSYS"), (2, "MEZZ_ADC_SENSE"))
            part("R1502", "11.7k", (1, "MEZZ_ADC_SENSE"), (2, "GND"))
            part("R1503", "1M", (1, boot), (2, "MEZZ_ADC_SENSE"))
            part("R1504", "12.0k", (1, "MEZZ_VSYS"), (2, boot))
            part("R1505", "22k", (1, boot), (2, "GND"))
            part("U504", "TPS62A01APDDCR", (1, "MEZZ_VSYS"), (4, "MEZZ_VSYS"))
            for ref in ("U1501", "U504", "R1501", "R1502", "R1503", "R1504", "R1505"):
                expect(ref + " DNP", dnp(ref), False)
            adc_powerdown["upstream_fall_screen"] = adc_upstream_fall_screen(
                feedback_fitted="U1591" in components)
        if "U1012" in components:
            for ref, pin, net in (
                ("U201", 5, iso),
                ("U201", 6, "ANA_I2C_SDA"), ("U201", 7, "ANA_I2C_SCL"),
                ("U1012", 14, "ANA_I2C_SCL"), ("U1012", 15, "ANA_I2C_SDA"),
                ("U1012", 16, "MEZZ_3V3"),
            ):
                expect(f"{ref}.{pin}", pin_nets.get((ref, str(pin))), net)
            status_inputs = {pin: pin_nets.get(("U1012", str(pin)), "") for pin in range(9, 13)}
            all_nets = tuple(pin_nets.values())
            translated_readback = "U1590" in components
            arm_owner = None
            if translated_readback:
                feedback = "/Scope ADC feedback/"
                part("U1590", "SN74AXC2T45DCTR",
                     (1, "1V8_DVDD"), (2, pd), (3, reset), (4, "GND"), (5, "1V8_DVDD"),
                     (6, feedback + "RESETN_33"), (7, feedback + "PD_33"), (8, "MEZZ_3V3"))
                part("R1597", "1k", (1, feedback + "PD_33"), (2, "SCOPE_PD_RB"))
                reset_buffer = "U1597" in components
                reset_readback = feedback + ("RESETN_BUFFERED" if reset_buffer else "RESETN_33")
                part("R1598", "1k", (1, reset_readback), (2, "SCOPE_RESET_RB"))
                if reset_buffer:
                    part("U1597", "SN74LVC1G34DBVR", (2, feedback + "RESETN_33"), (3, "GND"),
                         (4, reset_readback), (5, "MEZZ_3V3"))
                    part("C1598", "100nF", (1, "MEZZ_3V3"), (2, "GND"))
                    expect("U1597.1 NC", pin_nets.get(("U1597", "1"), "").startswith("unconnected-("), True)
                    for ref in ("U1597", "C1598"):
                        expect(ref + " DNP", dnp(ref), False)
                for ref, value, connections in (
                    ("U1591", "TLV9031DBVR", ("ADC_RAILS_OK", "GND", "BOOT_SENSE", "BOOT_REF", "MEZZ_3V3")),
                    ("U1593", "SN74LVC1G11DBVR", ("PD_OK", "GND", "RESETN_33", "RUN_CLR_N", "MEZZ_3V3", "ADC_RAILS_OK")),
                    ("U1594", "74LVC1G74DP-Q100H", ("SCOPE_ARM", "MEZZ_3V3", "RUN_WITNESS_N", "GND",
                                                     "RUN_WITNESS_Q", "RUN_CLR_N", "MEZZ_3V3", "MEZZ_3V3")),
                    ("U1596", "SN74LVC1G38DBVR", ("SCOPE_ARM", "RUN_WITNESS_N", "GND", "MEZZ_IRQ_N", "MEZZ_3V3")),
                ):
                    global_nets = {"SCOPE_ARM", "GND", "MEZZ_3V3", "MEZZ_IRQ_N"}
                    part(ref, value, *((pin, net if net in global_nets else feedback + net)
                                       for pin, net in enumerate(connections, 1)))
                part("U1592", "SN74LVC1G04DBVR", (2, feedback + "PD_33"), (3, "GND"),
                     (4, feedback + "PD_OK"), (5, "MEZZ_3V3"))
                rail_gate = "U1598" in components
                rail_arm = feedback + "RAIL_ARM" if rail_gate else "SCOPE_ARM"
                if rail_gate:
                    part("U1598", "SN74LVC1G08DBVR", (1, "SCOPE_ARM"), (2, "SCOPE_RESET_HOLD"),
                         (3, "GND"), (4, rail_arm), (5, "MEZZ_3V3"))
                    part("C1599", "100nF", (1, "MEZZ_3V3"), (2, "GND"))
                    for ref in ("U1598", "C1599"):
                        expect(ref + " DNP", dnp(ref), False)
                    expect("RAIL_ARM participants", {pin for pin, net in pin_nets.items() if net == rail_arm},
                           {("U1598", "4"), ("U1595", "1")})
                part("U1595", "74LVC1G74DP-Q100H", (1, rail_arm), (2, "MEZZ_3V3"), (4, "GND"),
                     (5, feedback + "RAIL_WITNESS_Q"), (6, feedback + "ADC_RAILS_OK"),
                     (7, "MEZZ_3V3"), (8, "MEZZ_3V3"))
                for ref, pin in (("U1592", "1"), ("U1595", "3")):
                    expect(f"{ref}.{pin} NC", pin_nets.get((ref, pin), "").startswith("unconnected-("), True)
                bias_population = tuple(
                    components[ref].findtext("value", "").split()[0] for ref in ("R1595", "R1596"))
                expect("PD and RESETN bias population", bias_population in (("47k", "47k"), ("3.3k", "3.3k")), True)
                strong_bias = bias_population == ("3.3k", "3.3k")
                if strong_bias:
                    for ref in ("R1595", "R1596"):
                        expect(ref + " MPN", components[ref].findtext("fields/field[@name='MPN']"),
                               "RC0603FR-073K3L")
                    adc_powerdown["active_feedback_levels"] = adc_feedback_active_levels(
                        reset_buffer_fitted=reset_buffer)
                for ref, value, top, bottom in (
                    ("R1590", "100k", boot, feedback + "BOOT_SENSE"),
                    ("R1591", "1M", feedback + "BOOT_SENSE", "GND"),
                    ("R1592", "200k", "MEZZ_3V3", feedback + "BOOT_REF"),
                    ("R1593", "100k", feedback + "BOOT_REF", "GND"),
                    ("R1594", "100k", feedback + "ADC_RAILS_OK", "GND"),
                    ("R1595", "3.3k" if strong_bias else "47k", "MEZZ_3V3", feedback + "PD_33"),
                    ("R1596", "3.3k" if strong_bias else "47k", feedback + "RESETN_33", "GND"),
                    ("R1599", "1k", feedback + "RUN_WITNESS_Q", "SCOPE_RUN_RB"),
                    ("R1600", "100k", "SCOPE_RUN_RB", "GND"),
                    ("R1601", "10k", "SCOPE_ARM", "GND"),
                ):
                    part(ref, value, (1, top), (2, bottom))
                for index in range(1590, 1598):
                    part(f"C{index}", "100nF", (1, "1V8_DVDD" if index == 1590 else "MEZZ_3V3"), (2, "GND"))
                for prefix, start, end in (("U", 1590, 1597), ("R", 1590, 1603), ("C", 1590, 1598)):
                    for index in range(start, end):
                        name = f"{prefix}{index}"
                        expect(name + " DNP", dnp(name), False)
                expect("U1596 IRQ open-drain", pin_types.get(("U1596", "4")), "open_collector")
                expect("U302 IRQ open-drain", pin_types.get(("U302", "4")), "open_collector")
                expect("U1012 translated PD readback", status_inputs[9], "SCOPE_PD_RB")
                expect("U1012 translated RESETN readback", status_inputs[10], "SCOPE_RESET_RB")
                expect("U1012 RUN readback", status_inputs[11], "SCOPE_RUN_RB")
                arm_owner = "U1012.P7" if status_inputs[12] == "SCOPE_ARM" else "U1403.P7"
                if arm_owner == "U1403.P7":
                    expect("U1012 rail readback", status_inputs[12], "SCOPE_RAIL_RB")
                    part("R1602", "1k", (1, feedback + "RAIL_WITNESS_Q"), (2, "SCOPE_RAIL_RB"))
                    part("R1416", "100k", (1, "SCOPE_ARM"), (2, "GND"))
                    expect("SCOPE_ARM participants",
                           {pin for pin, net in pin_nets.items() if net == "SCOPE_ARM"},
                           {("U1403", "12"), ("R1416", "1"), ("R1601", "1"),
                            ("U1594", "1"), ("U1598" if rail_gate else "U1595", "1"), ("U1596", "1")})
                adc_powerdown["rail_arm_requires_reset_hold"] = rail_gate
            adc_powerdown["local_status_expander"] = {
                "i2c_path_enable": iso,
                "unconnected_expander_pins": [
                    pin for pin, net in status_inputs.items()
                    if net.startswith("unconnected-(") and all_nets.count(net) == 1
                ],
                "spi_reset_directly_observable": reset in status_inputs.values(),
                "powerdown_directly_observable": pd in status_inputs.values(),
                "adc_pins_observable_via_level_translator": translated_readback,
                "scope_arm_owner": arm_owner,
            }
    return {"sha256": sha256(content).hexdigest(), "scope_revision": detected,
            "gain_monitor": gain_monitor, "scope_assembly": scope_assembly, "dmm_revision": dmm_revision,
            "adc_powerdown": adc_powerdown, "checks": count, "errors": errors}
