"""Native Rev. A DMM mux checks and executable cold/warm SPI-selection contract."""

from dataclasses import dataclass
from itertools import product
from math import log
from xml.etree import ElementTree

if __package__:
    from .kelvin_heartbeat import check_native as check_native_heartbeat
else:
    from kelvin_heartbeat import check_native as check_native_heartbeat

from netlist import Netlist

DMM_SHEET = "/Multimeter voltage and high R/"
ADDRESS = 0x22
OUTPUT = 0x01
CONFIG = 0x03
DEFAULT_PORT = 0xFF
UNUSED_INPUTS = 0xFC
DMM_HEADER = {
    1: "MEZZ_3V3", 2: "+5V_A", 3: "GND", 4: "DMM_SCK", 5: "DMM_DIN",
    6: "DMM_EXP_CS_N", 7: "DMM_EXP_DOUT", 8: "DMM_SPI_READY", 9: "GND", 10: "NC",
}
BOOT_SENSE_FALLING_V = tuple(2.79 * ratio for ratio in (0.98, 1.02))
# A chosen qualification margin above the upper threshold corner; not an IC limit.
BOOT_QUALIFY_V = 2.90
BOOT_READY_DELAY_MS = (12, 28)
AXC_SHEET = "/Kelvin SPI AXC/"
REVERSE_INHIBIT_SHEET = "/Kelvin UVLO reverse inhibit/"
FEEDBACK_TERMINATIONS = {"4.7k": (4700, "RC0603FR-074K7L"),
                         "470R": (470, "RC0603FR-07470RL"),
                         "1.2k": (1200, "RC0603FR-071K2L")}


def check_axc_daughter(components, pin_nets, header_ref):
    """Verify the native AXC power, SPI and coil interlock graph."""
    raw, dvdd, held, gnd = "+5V", "+3V3", "KELVIN_HELD_AVDD", "GND"
    host_supply = AXC_SHEET + "HOST_SPI_3V3"
    power_good = AXC_SHEET + "KELVIN_RAILS_OK"
    output_enable = AXC_SHEET + "SPI_OE_N"
    coil_clear = AXC_SHEET + "COIL_CLR_N"
    coil_request = "DMM_COIL_REQ"
    host_ready = "DMM_SPI_READY"
    coil_ready = "KELVIN_COIL_READY"
    adc_sck, adc_din, adc_cs, adc_dout = (
        "ADC_SPI_SCK", "ADC_SPI_DIN", "ADC_SPI_CS_N", "ADC_SPI_DOUT",
    )
    host_sck, host_din, host_cs, host_dout = (
        "DMM_SCK", "DMM_DIN", "DMM_EXP_CS_N", "DMM_EXP_DOUT",
    )
    buffered_cs = AXC_SHEET + "HOST_CS_BUFFERED"
    buffered_dout = AXC_SHEET + "DOUT_BUFFERED"
    senses = [AXC_SHEET + name for name in ("DV_SNS", "RAW_SNS", "HELD_SNS")]
    parts = {
        "U1": "ADS1220IPWR", "U2": "SN74LVC1G08DBVR", "U109": "SN74LVC1G11DBVR",
        "U123": "TPS7A2033PDBVR", "U124": "SN74AXC4T774PWR",
        "U125": "SN74LVC1G17DBVR", "U126": "SN74LVC1G17DBVR",
        "U127": "TPS3808G01DBVR", "U128": "TPS3808G01DBVR", "U129": "TPS3808G01DBVR",
        "U130": "SN74LVC1G08DBVR", "U131": "SN74LVC1G74DCUR", "Q121": "AO3400A",
        "R6": "RC0603FR-074K7L", "R166": "RT0603BRD0761K9L",
        "R168": "RT0603BRD07100KL", "R170": "RT0603BRD07100KL",
    }
    parts.update((f"R{index}", "RT0603BRD0710KL") for index in (167, 169, 171))
    pins = {
        header_ref: [dvdd, raw, gnd, host_sck, host_din, host_cs, host_dout,
                     host_ready, "DMM_FAST_CONT_N", coil_request],
        "U1": [adc_sck, adc_cs, gnd, gnd, gnd, "KELVIN_ADC_AIN3", "KELVIN_ADC_AIN2",
               "NC", "IDAC2_COIL_GATE", "SHUNT_L", "SHUNT_H", held, dvdd,
               "/ADC_DRDY_N", adc_dout, adc_din],
        "TP1": ["/ADC_DRDY_N"],
        "C1": [held, gnd],
        "C2": [dvdd, gnd],
        "U2": [coil_ready, coil_request, gnd, "COIL_ALLOW", dvdd],
        "U109": ["/Fast continuity/WINDOW_OK", gnd, "COIL_ALLOW",
                 "/Fast continuity/RAW_CONT_OK", dvdd, "IDAC2_COIL_GATE"],
        "U123": [raw, gnd, raw, "NC", host_supply],
        "U124": [gnd, gnd, adc_sck, adc_din, adc_cs, buffered_dout, gnd, dvdd,
                 output_enable, gnd, host_dout, buffered_cs, host_din, host_sck,
                 host_supply, dvdd],
        "U125": ["NC", adc_dout, gnd, buffered_dout, dvdd],
        "U126": ["NC", host_cs, gnd, buffered_cs, host_supply],
        "U130": [power_good, host_ready, gnd, coil_clear, dvdd],
        "U131": [coil_request, dvdd, "NC", gnd, coil_ready, coil_clear, dvdd, dvdd],
        "Q121": [power_good, gnd, output_enable],
        "Q1": ["/COIL_GATE", gnd, "/COIL_RETURN"],
        "Q2": ["IDAC2_COIL_GATE", "/COIL_RETURN", "Net-(K3-COIL_NEG)"],
        "R6": [dvdd, adc_cs],
        "R7": ["COIL_ALLOW", "/COIL_GATE"],
        "R8": ["/COIL_GATE", gnd],
        "R9": [host_ready, gnd],
        "R10": [coil_request, gnd],
        "R11": ["IDAC2_COIL_GATE", gnd],
        "R162": [dvdd, output_enable],
        "R163": [host_supply, power_good],
        "R164": [power_good, gnd],
        "R165": [dvdd, adc_dout],
        "R172": [adc_sck, gnd],
        "R173": [adc_din, gnd],
    }
    for i, sense in enumerate(senses):
        pins[f"U{127 + i}"] = [power_good, gnd, host_supply, "NC", sense, host_supply]
        pins[f"R{166 + 2 * i}"] = [(dvdd, raw, held)[i], sense]
        pins[f"R{167 + 2 * i}"] = [sense, gnd]
    bypass_supplies = (raw, host_supply, dvdd, host_supply, dvdd, host_supply, dvdd,
                       host_supply, host_supply, host_supply, dvdd)
    for index, supply in enumerate(bypass_supplies, 130):
        pins[f"C{index}"] = [supply, gnd]

    values = {
        "R6": "4.7k", "R7": "100R", "R8": "100k", "R9": "100k", "R10": "100k",
        "R162": "10k", "R163": "10k", "R164": "100k", "R165": "10k",
        "R166": "61.9k", "R167": "10k", "R168": "100k", "R169": "10k",
        "R170": "100k", "R171": "10k", "R172": "10k", "R173": "10k",
        "C130": "2.2uF", "C131": "2.2uF",
    }
    values.update((f"C{index}", "100nF") for index in range(132, 141))
    inhibit_refs = {
        "U180", "U181", "Q126", "Q127", *(f"R{i}" for i in range(180, 190)),
        "C180", "C181", "C182", "D180",
    }
    reverse_inhibit = bool(inhibit_refs & components.keys())
    comparator = components.get("U180")
    before_ltc = "D180" in components or (
        comparator is not None and comparator.findtext("value") == "TLV9031DBVR"
    )
    upstream = "KELVIN_AVDD_BEFORE_INHIBIT" if reverse_inhibit and not before_ltc else held
    inhibit_nets = set()
    if reverse_inhibit:
        enable, raw_sense, held_sense, driver_vdd, drive_high, drive_low, drive_gate, gate, pull_low = (
            REVERSE_INHIBIT_SHEET + name
            for name in ("PATH_ENABLE", "RAW_HALF", "HELD_SENSE", "DRV_VDD",
                         "DRV_H", "DRV_L", "DRIVER_GATE", "PFET_GATE", "PULL_LOW")
        )
        pins.update({
            "U180": [enable, gnd, raw_sense, held_sense, held],
            "U181": [driver_vdd, drive_high, drive_low, gnd, gnd, enable],
            "Q126": [held, held, gate, upstream, held, held, upstream, held],
            "Q127": [drive_gate, gnd, pull_low],
            "R180": [raw, raw_sense], "R181": [raw_sense, gnd],
            "R182": [held, held_sense], "R183": [held_sense, gnd],
            "R184": [raw, driver_vdd], "R185": [drive_high, drive_gate],
            "R186": [drive_low, drive_gate], "R187": [drive_gate, gnd],
            "R188": [held, gate], "R189": [gate, pull_low],
            "C180": [held, gnd], "C181": [driver_vdd, gnd], "C182": [driver_vdd, gnd],
        })
        parts.update({
            "U180": "TLV3201AIDBVR", "U181": "UCC27511ADBVR",
            "Q126": "CSD25310Q2", "Q127": "2N7002",
        })
        values.update({
            "R180": "10k", "R181": "10k", "R182": "10.6k", "R183": "10k",
            "R184": "22R", "R185": "10R", "R186": "10R", "R187": "100k",
            "R188": "1k", "R189": "470R", "C180": "100nF", "C181": "100nF", "C182": "2.2uF",
        })
        inhibit_nets = {
            upstream, enable, raw_sense, held_sense, driver_vdd, drive_high,
            drive_low, drive_gate, gate, pull_low,
        }
        if before_ltc:
            after_inhibit, inhibit_mr = "KELVIN_RAW_AFTER_INHIBIT", "KELVIN_INHIBIT_MR"
            pins.update({
                "U180": [enable, gnd, raw_sense, held_sense, driver_vdd],
                "Q126": [after_inhibit, after_inhibit, gate, raw,
                         after_inhibit, after_inhibit, raw, after_inhibit],
                "R188": [after_inhibit, gate], "C180": [driver_vdd, gnd],
                "D180": [drive_gate, inhibit_mr],
            })
            parts.update({"U180": "TLV9031DBVR", "D180": "BAS16H,115"})
            inhibit_nets.update({after_inhibit, inhibit_mr})
    checks = {
        f"{ref} MPN": components[ref].findtext("./fields/field[@name='MPN']") == mpn
        if ref in components else False
        for ref, mpn in parts.items()
    }
    if reverse_inhibit:
        pfet = components.get("Q126")
        checks["Q126 DQK footprint"] = pfet is not None and (
            pfet.findtext("footprint") == "Package_SON:Texas_DQK"
        )
    for ref, value in values.items():
        actual = components[ref].findtext("value", "").split() if ref in components else []
        checks[f"{ref} value"] = actual[:1] == [value]
    expected_nets = {
        f"{ref}.{number}": net
        for ref, nets in pins.items()
        for number, net in enumerate(nets, 1)
    }
    for ref in ("K1", "K2", "K3", "K4", "K5"):
        expected_nets[f"{ref}.2"] = raw
        expected_nets[f"{ref}.3"] = "Net-(K3-COIL_NEG)" if ref == "K3" else "/COIL_RETURN"
    expected_nets.update({
        "R101.1": held, "R13.1": held, "R155.1": held, "R4.2": held,
        "U120.7": upstream, "U120.17": upstream, "D122.1": held,
        "U106.8": raw, "U107.8": raw, "R133.1": raw,
    })
    if before_ltc:
        expected_nets.update({"R151.1": after_inhibit, "U122.3": inhibit_mr})
    for ref in ("C120", "C121", "C122", "C123", "C125"):
        expected_nets[f"{ref}.1"] = held
        expected_nets[f"{ref}.2"] = gnd
    if "Q122" in components or "TP104" in components:
        health = AXC_SHEET + "KELVIN_HEALTH_OD"
        drain = AXC_SHEET + "KELVIN_HEALTH_DRAIN"
        windowed = "R174" in components
        heartbeat = any(ref in components for ref in ("Q123", "U132"))
        expected_nets.update({"Q122.1": power_good, "Q122.2": gnd,
                              "Q122.3": drain if windowed else health, "TP104.1": health})
        feedback_refs = ["Q122", "TP104"]
        if windowed:
            feedback_refs.append("R174")
            expected_nets.update({"R174.1": drain, "R174.2": health})
            resistor = components["R174"]
            value = resistor.findtext("value", "").partition(" ")[0]
            mpn = resistor.findtext("fields/field[@name='MPN']")
            checks["feedback end resistor value"] = value in FEEDBACK_TERMINATIONS and (
                mpn == FEEDBACK_TERMINATIONS[value][1] and (value == "1.2k") == heartbeat)
            if heartbeat:
                expected_nets.update({"U132.5": host_supply, "C141.1": host_supply})
            if "U133" in components:
                expected_nets.update({"U133.2": power_good, "U133.5": host_supply, "C142.1": host_supply})
            checks["feedback drain exact endpoints"] = {
                pin for pin, name in pin_nets.items() if name == drain
            } == ({"Q122.3", "R174.1", "Q123.2", "R177.2"} if heartbeat else {"Q122.3", "R174.1"})
        checks["feedback open drain and pad fitted"] = all(
            ref in components and components[ref].find("property[@name='dnp']") is None
            for ref in feedback_refs)
        checks["feedback MOSFET MPN"] = (
            "Q122" in components and components["Q122"].findtext("fields/field[@name='MPN']") == "AO3400A")
        health_endpoints = {"R174.2", "TP104.1"} if windowed else {"Q122.3", "TP104.1"}
        if heartbeat:
            health_endpoints.add("R175.1")
        checks["feedback exact endpoints"] = {
            pin for pin, name in pin_nets.items() if name == health
        } == health_endpoints
    for pin, net in expected_nets.items():
        actual = pin_nets.get(pin, "")
        checks[pin] = actual.startswith("unconnected-") if net == "NC" else actual == net
    for ref in pins.keys() | {"C120", "C121", "C122", "C123", "C125", "U120"}:
        checks[f"{ref} fitted"] = (
            ref in components and components[ref].find("property[@name='dnp']") is None
        )

    # A bypass or an extra driver is a regression even when each listed pin is correct.
    exclusive_nets = {
        coil_clear, coil_request, coil_ready, host_ready, power_good, output_enable,
        host_supply, buffered_cs, buffered_dout, *senses, "/ADC_DRDY_N",
        host_sck, host_din, host_cs, host_dout, adc_sck, adc_din, adc_cs, adc_dout,
        "COIL_ALLOW", "/COIL_GATE", "/COIL_RETURN", "Net-(K3-COIL_NEG)",
        "IDAC2_COIL_GATE", held, *inhibit_nets,
    }
    for net in sorted(exclusive_nets):
        checks[f"{net} exact endpoints"] = (
            {pin for pin, name in pin_nets.items() if name == net}
            == {pin for pin, name in expected_nets.items() if name == net}
        )
    return checks


def topology(components, pins, expect):
    """Identify legacy vs selector sheets and verify switch connectivity/rails."""
    new_refs = ("J1001", "U1012", "U1013", "U1014", "U1015", "U1016", "U1017", "U1018")
    if not any(ref in components for ref in new_refs):
        expect("legacy DMM CS qualification", pins.get(("U1004", "9")), DMM_SHEET + "DMM_CS_N")
        expect("legacy DMM return", pins.get(("U1004", "12")), DMM_SHEET + "DMM_DOUT")
        return "legacy"
    names = {
        "J1001": "DMM expansion", "U1004": "TMUX1574PWR", "U1005": "TPS3808G30DBVR",
        "U1006": "SN74LVC1G17DBVR", "U1007": "SN74LVC1G11DBVR",
        "U1012": "TCA9554PWR", "U1013": "TMUX1574PWR", "U1014": "74LVC1G74DP-Q100H",
        "U1015": "SN74LVC1G04DBVR", "U1016": "SN74LVC1G32DBVR",
        "R1008": "47k", "R1020": "47k", "R1021": "47k", "R1022": "2.2k",
        "R1023": "2.2k", "R1024": "10k",
    }
    for ref, name in names.items():
        row = components.get(ref)
        value = row.findtext("value", "") if row is not None else ""
        expect(f"{ref} selector component", value if ref == "J1001" else value.split()[0] if value else "", name)

    def check(ref, **pins_by_name):
        for name, pin_numbers in pins_by_name.items():
            if name.startswith("d_"):
                net = DMM_SHEET + name[2:]
            else:
                net = name
            for pin in pin_numbers.split():
                expect(f"{ref}.{pin}", pins.get((ref, pin)), net)

    check("U1004", d_DMM_SPI_READY="1", GND="2 5 8 15", MEZZ_3V3="11 16",
          ANA_SCK="3", ANA_MOSI="6", ANA_CS_DMM_N="10", ANA_MISO="13",
          d_DMM_SCK="4", d_DMM_DIN="7", d_DMM_CS_QUAL_N="9", d_DMM_DOUT_QUAL="12")
    check("U1005", d_DMM_PGOOD_OD="1", MEZZ_3V3="5 6", GND="2")
    expect("U1005.3 MR source", pins.get(("U1005", "3")) in
           {"MEZZ_3V3", "ANA_BASE_RAILS_OK"}, True)
    expect("TPS3808 CT open", pins.get(("U1005", "4"), "").startswith("unconnected-"), True)
    check("U1006", d_DMM_PGOOD_OD="2", d_DMM_PGOOD="4", GND="3", MEZZ_3V3="5")
    check("U1007", d_DMM_SPI_READY="4", d_DMM_PGOOD="6", ANA_SPI_ISO_EN="1",
          ANA_BASE_RAILS_OK="3", MEZZ_3V3="5", GND="2")
    check("U1012", GND="1 3 8", MEZZ_3V3="2 16", ANA_I2C_SCL="14", ANA_I2C_SDA="15",
          d_DMM_SELECT_DATA="4", d_DMM_SELECT_CLOCK="5")
    check("U1013", d_DMM_SELECT="1", d_DMM_CS_QUAL_N="2 6", d_DMM_CS_N="4",
          d_DMM_EXP_CS_N="7", d_DMM_DOUT_QUAL="9", d_DMM_EXP_DOUT="10", d_DMM_DOUT="11",
          MEZZ_3V3="3 5 16", GND="8 12 13 14 15")
    check("U1014", d_DMM_SELECT_CLOCK="1", d_DMM_SELECT="5",
          d_DMM_SELECT_CLR_N="6", GND="4", MEZZ_3V3="7 8")
    check("U1015", d_DMM_CS_QUAL_N="2", d_DMM_CS_ACTIVE="4", GND="3", MEZZ_3V3="5")
    check("U1016", d_DMM_SPI_READY="1", d_DMM_CS_ACTIVE="2", d_DMM_SELECT_CLR_N="4", GND="3", MEZZ_3V3="5")
    check("U1001", d_DMM_SCK="1", d_DMM_CS_N="2", d_DMM_DOUT="15", d_DMM_DIN="16")
    check("R1008", MEZZ_3V3="1", d_DMM_CS_QUAL_N="2")
    check("R1020", MEZZ_3V3="1", d_DMM_CS_N="2")
    check("R1021", MEZZ_3V3="1", d_DMM_EXP_CS_N="2")
    check("R1022", d_DMM_SELECT_DATA="1", GND="2")
    check("R1023", d_DMM_SELECT_CLOCK="1", GND="2")
    check("R1024", MEZZ_3V3="1", d_DMM_EXP_DOUT="2")
    has_coil = "U1017" in components
    interlock = "U1018" in components
    if interlock:
        expect("U1018 hold mux", components["U1018"].findtext("value").split()[0], "SN74LV157APWR")
        bypass = components.get("C1026")
        expect("C1026 hold mux bypass", (bypass.findtext("value") or "").split()[0] if bypass is not None else "", "100nF")
        check("C1026", MEZZ_3V3="1", GND="2")
        check("U1018", d_DMM_CS_QUAL_N="1", d_DMM_SELECT="2", d_DMM_SELECT_DATA="3",
              d_DMM_COIL_REQ="5", d_DMM_COIL_DATA="6", MEZZ_3V3="16", GND="8 10 11 13 14 15")
        check("U1018", d_DMM_ROUTE_D="4", d_DMM_COIL_D="7")
        check("U1014", d_DMM_ROUTE_D="2")
        check("U1017", d_DMM_COIL_D="2")
        for pin in ("9", "12"):
            expect(f"U1018.{pin} NC", pins.get(("U1018", pin), "").startswith("unconnected-"), True)
    else:
        check("U1014", d_DMM_SELECT_DATA="2")
    if has_coil:
        expect("U1017 coil latch", components["U1017"].findtext("value").split()[0], "74LVC1G74DP-Q100H")
        check("U1017", d_DMM_SELECT_CLOCK="1", d_DMM_COIL_REQ="5",
              d_DMM_SELECT_CLR_N="6", GND="4", MEZZ_3V3="7 8")
        if not interlock:
            check("U1017", d_DMM_COIL_DATA="2")
        check("U1012", d_DMM_COIL_DATA="6")
        check("R1025", d_DMM_COIL_DATA="1", GND="2")
    fast_contact = pins.get(("J101", "77")) == "DMM_FAST_CONT_N"
    for pin, name in header_pins(has_coil, fast_contact).items():
        actual = pins.get(("J1001", str(pin)), "").removeprefix(DMM_SHEET)
        if pin == 9 and fast_contact and "U1023" in components:
            name = "KELVIN_FAST_RAW_N"
        if name == "NC" and actual.startswith("unconnected-"):
            actual = "NC"
        expect(f"J1001 DMM expansion pin {pin}", actual, name)
    if interlock:
        return "latched_tca9554_with_coil_interlock"
    return "latched_tca9554_with_coil" if has_coil else "latched_tca9554"


def run_dmm_selector(netlist, main, analog, expansion=None, expansion_header="J2"):
    if netlist["dmm_revision"] == "legacy":
        return {"revision": "legacy", "checks": {}, "open": {}, "events": []}
    iso_host_reset = main.pins.get("U1.89") == "ANA_SPI_ISO_EN"
    source = "U1.89" if iso_host_reset else "U901.17"
    for pin, expected in {
        "U1.97": "ANA_CS_DMM_N", "J1801.67": "ANA_CS_DMM_N",
        "J1801.74": "ANA_SPI_ISO_EN", "U1.25": "MCU_NRST",
        source: "ANA_SPI_ISO_EN",
    }.items():
        main.require_pin(pin, expected)
    if iso_host_reset:
        main.require_pin("U901.17", "ESP_BOOT_N")
        main.require_pin("R1805.1", "ANA_SPI_ISO_EN")
        main.require_pin("R1805.2", "GND")
        analog.require_pin("J101.74", "ANA_SPI_ISO_EN")
        analog.require_pin("R201.1", "ANA_SPI_ISO_EN")
        analog.require_pin("R201.2", "GND")
        if (main.resistor("R1805"), analog.resistor("R201")) != (10000, 4700):
            raise ValueError("Unexpected ANA_SPI_ISO_EN reset pull-down values")
    result = exercise("with_coil" in netlist["dmm_revision"], netlist["dmm_revision"].endswith("_interlock"),
                      iso_host_reset)
    if "R1027" in analog.parts:
        feedback = "Net-(U1012-P3)"
        analog.require_pin("U1005.3", "ANA_BASE_RAILS_OK")
        analog.require_pin("U1012.7", feedback)
        analog.require_pin("R1027.1", feedback)
        analog.require_pin("R1027.2", DMM_SHEET + "DMM_SPI_READY")
        main.require_pin("U1.116", "ANA_MISO")
        resistor = analog.parts["R1027"]
        if resistor.dnp or resistor.mpn != "0603WAF1001T5E" or analog.resistor("R1027") != 1000:
            raise ValueError("R1027 host READY readback does not match the characterized part")
        r_max = 1010
        # Same 3.3 V supply. TCA9554 input limits 0.7/0.3 × VCC.
        # U1007 output at light load: rail offset ≤0.1 V.
        edge_allowance_v = 0.3 * 3.0 - 0.1 - r_max * 1e-6
        result["checks"]["CH32_readback_route_and_logic_margin"] = edge_allowance_v > 0.75
        result["open"]["portable_selector_requires_CH32_HAL_binding"] = False
        result["host_ready"] = {
            "address": 0x22, "input_register": 0, "mask": 8,
            "dc_margin_v": edge_allowance_v,
            "contention_current_bound_ma": 3.6 / 990 * 1000,
            "ideal_rc_to_logic_ns_at_50pf": -log(0.3) * r_max * 50e-3,
            "qualification": "DC and nominal RC screen. CH32 port samples before and after each "
                             "SPI transaction and drops PA10 on transport error.",
        }
    if analog.pins.get("U1005.3") == "ANA_BASE_RAILS_OK":
        analog.require_pin("U509.4", "ANA_BASE_RAILS_OK")
        result.setdefault("host_ready", {})["base_rail_loss_requalifies_for_ms"] = list(BOOT_READY_DELAY_MS)
        recoveries = []
        for delay in BOOT_READY_DELAY_MS:
            part = Selector()
            part.power(3.3, 100, delay_ms=delay)
            was_ready = part.ready
            part.power(3.3, 0, base=False, delay_ms=delay)
            fell = not part.ready
            part.power(3.3, delay - 0.001, delay_ms=delay)
            stayed_low = not part.ready
            part.power(3.3, delay, delay_ms=delay)
            recoveries.append(was_ready and fell and stayed_low and part.ready)
        result["checks"]["base_rail_loss_holds_ready_low_across_host_transaction"] = all(recoveries)
    result["iso_control"] = {
        "source": source, "reset_releases_gpio": iso_host_reset,
        "iso_pulldowns_ohm": [10000, 4700] if iso_host_reset else None,
        "installed_equiv_iso_pulldown_ohm": 10000 * 4700 / (10000 + 4700) if iso_host_reset else None,
        "reset_scope": "CH32H417 RM §§3.2.2 and 9.3.1.2; excludes core-only resets and measured propagation",
        "assumption": ("reset must reset GPIOA; PA10 returns to floating input" if iso_host_reset
                       else "U901 remains powered and retains its output"),
        "re_enable_sequence": ("CS high; SCK and MOSI idle; set ISO high; qualify READY; recover selector"
                               if iso_host_reset else None),
    }
    result["revision"] = netlist["dmm_revision"]
    result["native_sha256"] = netlist["sha256"]
    result["warm_reset_idle_bias_ohm"] = {"qualified_cs": 47000, "onboard_cs": 47000, "expansion_cs": 47000}
    if "U1023" in analog.parts:
        result["open"]["kelvin_fast_supervisor_startup_and_fault_response"] = True
    if expansion:
        fast_contact = analog.pins.get("J101.77") == "DMM_FAST_CONT_N"
        result["mating"] = check_mating(expansion, expansion_header, "with_coil" in result["revision"],
                                         fast_contact=fast_contact)
        result["checks"]["expansion_mating_all_10_contacts"] = result["mating"]["pinout_ok"]
        if result["mating"]["daughter_checks"]:
            result["checks"]["expansion_ready_and_coil_wiring"] = all(result["mating"]["daughter_checks"].values())
        daughter_has_feedback = "feedback open drain and pad fitted" in result["mating"]["daughter_checks"]
        host_has_feedback = any(ref in analog.parts for ref in ("U1019", "TP1001", "R1030", "R1031"))
        if host_has_feedback or daughter_has_feedback:
            result["checks"]["kelvin_power_feedback_both_ends"] = host_has_feedback and daughter_has_feedback
        if host_has_feedback:
            heartbeat = result["mating"]["feedback_end_ohm"] == 1200
            expected_termination = validate_host_power_feedback(analog, heartbeat=heartbeat)
            result["checks"]["kelvin_power_feedback_termination_matches_receiver"] = (
                expected_termination == result["mating"]["feedback_end_ohm"])
            if expected_termination == 470:
                result["open"]["kelvin_power_feedback_subsample_and_resistive_short"] = True
            if expected_termination == 1200:
                _, guarded = check_native_heartbeat(analog, Netlist(expansion))
                result["open"]["kelvin_power_feedback_subsample_and_response_time"] = True
                if not guarded:
                    result["open"]["kelvin_power_feedback_uninhibited_clock_feedthrough"] = True
    else:
        result["open"]["expansion_mating_unverified"] = True
    return result


def validate_host_power_feedback(analog, *, heartbeat=False):
    receiver = analog.parts.get("U1019")
    if receiver and receiver.mpn == "ADC121C021CIMM/NOPB":
        health = DMM_SHEET + "KELVIN_HEALTH_OD"
        groups = {
            "ANA_I2C_SCL": "U1019.1", "ANA_I2C_SDA": "U1019.8",
            "GND": "U1019.3 U1019.6 U1019.7 C1027.2",
            "MEZZ_3V3": "U1019.5 C1027.1 R1030.1",
            health: "U1019.4 TP1001.1 R1030.2" + (" R1031.1" if "U1023" in analog.parts else ""),
            "SCOPE_PD_RB": "U1012.9",
        }
        for net, pins in groups.items():
            for pin in pins.split():
                analog.require_pin(pin, net)
        if (set(analog.nets[health]) != set(groups[health].split())
                or any(analog.parts[r].dnp for r in ("U1019", "TP1001", "R1030", "C1027"))
                or analog.resistor("R1030") != 1000
                or analog.parts["C1027"].value.split()[0] != "100nF"
                or not analog.pins.get("U1019.2", "").startswith("unconnected-")):
            raise ValueError("Unexpected ADC121C021 Kelvin feedback receiver population")
        return 1200 if heartbeat else 470
    windowed = any(ref in analog.parts for ref in ("R1032", "R1033", "R1034", "R1035", "R1036"))
    groups = {
        "MEZZ_3V3": "R1030.1 U1019.5 C1027.1",
        "GND": "U1019.3 C1027.2",
        DMM_SHEET + "KELVIN_HEALTH_OD": "TP1001.1 R1030.2 U1019.2",
        DMM_SHEET + "KELVIN_VALID_DRV": "U1019.4 R1031.1",
        DMM_SHEET + "KELVIN_VALID": "R1031.2 U1012.9",
    }
    resistors = {"R1030": 10000, "R1031": 1000}
    receiver = "SN74LVC1G14DBVR"
    if windowed:
        groups.update({
            "MEZZ_3V3": "R1030.1 U1019.8 C1027.1 R1032.1 R1034.1 R1036.1",
            "GND": "U1019.4 C1027.2 R1033.2 R1035.2",
            DMM_SHEET + "KELVIN_HEALTH_OD": "TP1001.1 R1030.2 U1019.3 U1019.6",
            DMM_SHEET + "KELVIN_VALID_DRV": "U1019.1 U1019.7 R1031.1 R1036.2",
            DMM_SHEET + "KELVIN_VLOW": "U1019.2 R1032.2 R1033.1",
            DMM_SHEET + "KELVIN_VHIGH": "U1019.5 R1034.2 R1035.1",
        })
        resistors.update(R1032=56200, R1033=10000, R1034=10000, R1035=15000, R1036=4700)
        receiver = "TLV9022DR"
    for net, pins in groups.items():
        for pin in pins.split():
            analog.require_pin(pin, net)
        if net.startswith(DMM_SHEET) and set(analog.nets[net]) != set(pins.split()):
            raise ValueError(f"{net}: unexpected feedback endpoints")
    if (analog.parts['U1019'].mpn != receiver
            or any(analog.parts[ref].dnp for ref in (*resistors, 'TP1001', 'U1019', 'C1027'))
            or any(analog.resistor(ref) != value for ref, value in resistors.items())
            or (not windowed and not analog.pins.get('U1019.1', '').startswith('unconnected-'))):
        raise ValueError('Unexpected Kelvin feedback receiver population')
    return 4700 if windowed else None


def header_pins(has_coil, fast_contact):
    pins = dict(DMM_HEADER)
    if has_coil:
        pins[10] = "DMM_COIL_REQ"
    if fast_contact:
        pins[9] = "DMM_FAST_CONT_N"
    return pins


def check_mating(path, ref, has_coil=False, *, fast_contact=False):
    """Pair exact pins, using the functional names of equivalent endpoint signals."""
    root = ElementTree.parse(path)
    aliases = {"+3V3": "MEZZ_3V3", "+5V": "+5V_A", "LOWR_SCLK": "DMM_SCK",
               "LOWR_DIN": "DMM_DIN", "LOWR_CS_N": "DMM_EXP_CS_N", "LOWR_DOUT": "DMM_EXP_DOUT"}
    actual = {}
    pin_nets = {}
    native_nets = {}
    duplicate_pin = False
    for net in root.findall("./nets/net"):
        native_name = net.get("name")
        name = native_name.rsplit("/", 1)[-1]
        name = "NC" if name.startswith("unconnected-") else aliases.get(name, name)
        for pin in net.findall("node"):
            key = f'{pin.get("ref")}.{pin.get("pin")}'
            duplicate_pin |= key in native_nets
            native_nets[key] = native_name
            pin_nets[key] = name
            if pin.get("ref") == ref:
                actual[int(pin.get("pin"))] = name
    expected_pins = header_pins(has_coil, fast_contact)
    contacts = [{"pin": number, "mezz": expected, "daughter": actual.get(number),
                 "match": actual.get(number) == expected} for number, expected in expected_pins.items()]
    components = {comp.get("ref"): comp for comp in root.findall("./components/comp")}
    axc = any(f"U{number}" in components for number in range(123, 132)) or (
        "KELVIN_COIL_READY" in pin_nets.values()
    )
    if axc:
        daughter_checks = check_axc_daughter(components, native_nets, ref)
        daughter_checks["native pins are unique"] = not duplicate_pin
    elif has_coil:
        internal_nets = {
            "U1.1": "DMM_SCK", "U1.2": "DMM_EXP_CS_N", "U1.15": "DMM_EXP_DOUT",
            "U1.16": "DMM_DIN", "R6.1": "MEZZ_3V3", "R6.2": "DMM_EXP_CS_N",
            "U2.1": "DMM_SPI_READY", "U2.2": "DMM_COIL_REQ", "U2.3": "GND",
            "U2.4": "COIL_ALLOW", "U2.5": "MEZZ_3V3", "R9.1": "DMM_SPI_READY",
            "R9.2": "GND", "R10.1": "DMM_COIL_REQ", "R10.2": "GND",
        }
        daughter_checks = {pin: pin_nets.get(pin) == name for pin, name in internal_nets.items()}
        daughter_checks["U2 AND gate"] = (
            root.findtext("./components/comp[@ref='U2']/value") == "SN74LVC1G08DBVR"
        )
    else:
        daughter_checks = {}
    feedback_end = None
    if "R174" in components:
        value = components["R174"].findtext("value", "").partition(" ")[0]
        feedback_end = FEEDBACK_TERMINATIONS.get(value, (0, ""))[0]
    pinout_ok = set(actual) == set(expected_pins) and all(row["match"] for row in contacts)
    return {"path": str(path), "ref": ref, "contacts": contacts, "daughter_checks": daughter_checks,
            "feedback_end_ohm": feedback_end, "pinout_ok": pinout_ok,
            "ok": pinout_ok and all(daughter_checks.values())}


@dataclass
class Selector:
    """Settled logic model. POR of the TCA is independent from MCU reset."""
    powered: bool = False
    pgood: bool = False
    base_rails: bool = False
    iso_request: bool = False
    cs_n: bool = True
    q: int = 0
    has_coil: bool = False
    interlock: bool = False
    coil_q: bool = False
    config: int = DEFAULT_PORT
    port: int = DEFAULT_PORT
    recovery_required: bool = True
    transaction: bool = False

    @property
    def ready(self):
        return self.powered and self.pgood and self.base_rails and self.iso_request

    @property
    def clear_n(self):
        qualified_cs_n = self.cs_n if self.ready else True
        return self.ready or not qualified_cs_n

    @property
    def input_mask(self):
        return 0xF8 if self.has_coil else UNUSED_INPUTS

    def dmm_cs(self):
        active = self.ready and not self.cs_n
        return {"onboard": not (active and self.q == 0), "expansion": not (active and self.q == 1)}

    def settled_dout(self, onboard_drives, expansion_drives, switching=False):
        # TMUX1574 has a separate DOUT pole. CS dynamics can leave both devices
        # driving locally, but a single throw (or the BBM open interval) sees MISO.
        drivers = (onboard_drives, expansion_drives)
        return [] if not self.ready or switching or not drivers[self.q] else [self.q]

    def drive(self, bit):
        return bool(self.port & (1 << bit)) and not self.config & (1 << bit)

    def power(self, v, valid_duration_ms, base=True, iso=True, delay_ms=28):
        self.powered = v >= 1.65
        self.pgood = v >= BOOT_QUALIFY_V and valid_duration_ms >= delay_ms
        self.base_rails, self.iso_request = base, iso
        if v == 0:
            self.config = self.port = DEFAULT_PORT
        self.apply_clear()

    def apply_clear(self):
        if not self.clear_n:
            self.q = 0
            self.coil_q = False
            self.recovery_required = True
            self.transaction = False

    def set_iso(self, enabled):
        self.iso_request = enabled
        self.apply_clear()

    def raw_write(self, reg, value):
        previous_clock = self.drive(1)
        if reg == OUTPUT:
            self.port = value
        else:
            self.config = value
        if not self.clear_n:
            self.q = 0
            self.coil_q = False
        elif self.drive(1) and not previous_clock:
            # CP still toggles. With qualified CS low, the mux presents each Q
            # to its own D, so a valid rising edge samples the previous state.
            hold = self.interlock and not self.cs_n
            self.q = self.q if hold else int(self.drive(0))
            self.coil_q = self.coil_q if hold else self.has_coil and self.drive(2)

    def write(self, address, reg, value):
        if (address != ADDRESS or not self.ready or not self.cs_n or self.transaction
                or reg not in (OUTPUT, CONFIG) or not 0 <= value <= 0xFF):
            return False
        used = 0xFF ^ self.input_mask
        if reg == CONFIG and (value != self.input_mask or self.port & used):
            return False
        if reg == OUTPUT and (value & self.input_mask != self.input_mask
                              or value & 2 and (self.config != self.input_mask
                                                or (self.port ^ value) & (used ^ 2)
                                                or not self.drive(1) and self.port & 2)):
            return False
        self.raw_write(reg, value)
        return True

    def select(self, target):
        if type(target) is not int or target not in (0, 1):
            return False
        if self.recovery_required:
            if not (self.write(ADDRESS, OUTPUT, self.input_mask)
                    and self.write(ADDRESS, CONFIG, self.input_mask)):
                return False
        if not self.latch(self.input_mask | target):
            return False
        self.recovery_required = False
        return self.q == target

    def latch(self, data):
        return all(self.write(ADDRESS, OUTPUT, value) for value in (data, data | 2, data))

    def request_coil(self, enable, daughter_ready):
        if (not self.has_coil or self.recovery_required
                or enable and (self.q != 1 or not daughter_ready)):
            return False
        return self.latch(self.input_mask | self.q | (4 if enable else 0))

    def start(self):
        if self.recovery_required or not self.ready or not self.cs_n or self.transaction:
            return False
        self.cs_n = False
        self.transaction = True
        return True

    def end(self):
        self.cs_n = True
        self.transaction = False

    def mcu_reset(self, iso_host_reset=False, iso_falls_first=False):
        # Model both orderings of isolating SPI and releasing the GPIO drive
        # on CS. U901 and TCA9554 remain powered through an MCU-only reset.
        if iso_host_reset and iso_falls_first:
            self.set_iso(False)
        self.cs_n = True
        if iso_host_reset and not iso_falls_first:
            self.set_iso(False)
        self.transaction = False
        self.recovery_required = True


def exercise(has_coil=False, interlock=False, iso_host_reset=False):
    checks = {}
    events = []
    for delay in BOOT_READY_DELAY_MS:
        part = Selector()
        part.power(2.70, 100, delay_ms=delay)
        checks[f"below_cutoff_at_{delay}ms"] = not part.ready and not part.start()
        part.power(3.3, delay - 0.001, delay_ms=delay)
        checks[f"release_delay_{delay}ms"] = not part.ready and not part.select(1)
        part.power(3.3, delay, delay_ms=delay)
        checks[f"qualified_{delay}ms"] = part.ready
    for base, iso in product((False, True), repeat=2):
        part = Selector()
        part.power(3.3, 28, base, iso)
        checks[f"ready_base_{int(base)}_iso_{int(iso)}"] = part.ready == (base and iso)

    part = Selector(has_coil=has_coil, interlock=interlock)
    part.power(3.3, 28)
    checks["cold_POR_latches_high_and_ports_input"] = (
        part.config == 0xFF and part.port == 0xFF and part.q == 0 and not part.drive(1))
    mask = part.input_mask
    checks["reject_config_before_preload"] = not part.write(ADDRESS, CONFIG, mask)
    checks["reject_nonnumeric_or_invalid_selection"] = not any(part.select(x) for x in (2, -1, True, "1"))
    checks["reject_wrong_address_and_readonly_register"] = (
        not part.write(ADDRESS ^ 1, OUTPUT, mask) and not part.write(ADDRESS, 0, 0))
    checks["cold_select_expansion_with_CS_high"] = part.select(1) and all(part.dmm_cs().values())
    checks["reject_combined_data_change_and_clock_edge"] = not part.write(ADDRESS, OUTPUT, mask | 2)
    coil_retained = False
    if has_coil:
        checks["reject_coil_without_daughter_ready"] = not part.request_coil(True, False) and not part.coil_q
        checks["fresh_coil_request_is_latched"] = part.request_coil(True, True) and part.coil_q
    checks["expansion_CS_only"] = part.start() and part.dmm_cs() == {"onboard": True, "expansion": False}
    checks["no_mid_transfer_protocol_selection"] = not part.select(0) and part.q == 1
    events.append({"case": "expansion active", "ready": part.ready, "cs": part.dmm_cs(),
                   "selection": part.q, "MISO_when_both_local_DOUT_drive": part.settled_dout(True, True)})
    for initial_cs_low, iso_falls_first in product((False, True), repeat=2):
        reset_case = Selector(has_coil=has_coil, interlock=interlock)
        reset_case.power(3.3, 28)
        assert reset_case.select(1)
        if has_coil:
            assert reset_case.request_coil(True, True)
        if initial_cs_low:
            assert reset_case.start()
        before = (reset_case.config, reset_case.port)
        reset_case.mcu_reset(iso_host_reset, iso_falls_first)
        coil_retained |= reset_case.coil_q
        suffix = f"_cs_{'low' if initial_cs_low else 'high'}_iso_first_{int(iso_falls_first)}"
        checks["warm_reset_retains_TCA_port" + suffix] = before == (reset_case.config, reset_case.port)
        checks["warm_reset_settles_SPI_idle" + suffix] = (
            all(reset_case.dmm_cs().values()) and not reset_case.start())
        if iso_host_reset:
            checks["warm_reset_drops_READY_and_clears" + suffix] = (
                not reset_case.ready and reset_case.clear_n is False and reset_case.q == 0
                and not reset_case.coil_q and not reset_case.settled_dout(True, True))
        else:
            checks["legacy_reset_retains_selection" + suffix] = (
                reset_case.ready and reset_case.q == 1 and reset_case.coil_q == has_coil)

    part.mcu_reset(iso_host_reset)
    if iso_host_reset:
        checks["reset_leaves_supervisor_qualified"] = part.pgood and part.base_rails
        checks["NRST_release_does_not_enable_SPI"] = not part.ready and not part.select(0)
        checks["reject_coil_request_with_ISO_low"] = not part.request_coil(True, True)
        # Record the independent hardware ordering dependency at re-enable.
        part.cs_n = False
        part.set_iso(True)
        checks["premature_ISO_exposes_already_low_CS"] = (
            part.ready and part.dmm_cs() == {"onboard": False, "expansion": True})
        events.append({"case": "premature ISO enable with raw CS still low", "ready": part.ready,
                       "cs": part.dmm_cs(), "selection": part.q})
        part.set_iso(False)
        part.end()
        part.set_iso(True)
        checks["preload_CS_high_before_ISO_ready"] = (
            part.ready and all(part.dmm_cs().values()) and not part.start())
    if has_coil:
        checks["reject_coil_request_before_warm_recovery"] = not part.request_coil(True, True)
    part.cs_n = False
    checks["no_recovery_if_host_still_observes_CS_low"] = not part.select(0)
    part.end()
    checks["known_selection_after_warm_reset"] = part.select(0) and part.q == 0 and not part.coil_q
    checks["onboard_CS_only"] = part.start() and part.dmm_cs() == {"onboard": False, "expansion": True}
    # Send a complete raw 0/1/0 clock while CS is steadily LOW.
    requested = mask | 1 | (4 if has_coil else 0)
    for data in (requested, requested | 2, requested):
        part.raw_write(OUTPUT, data)
    mid_transfer_possible = part.q != 0 or part.coil_q
    if interlock:
        checks["hardware_raw_clock_holds_selection_and_coil"] = not mid_transfer_possible
        part.end()
        for data in (requested, requested | 2, requested):
            part.raw_write(OUTPUT, data)
        checks["hardware_raw_clock_latches_both_with_CS_high"] = part.q == 1 and part.coil_q == has_coil
        checks["hardware_reverse_hold_starts_SPI"] = part.start()
        for data in (mask, mask | 2, mask):
            part.raw_write(OUTPUT, data)
        checks["hardware_raw_clock_cannot_clear_asserted_bits"] = part.q == 1 and part.coil_q == has_coil
    events.append({"case": "raw I2C write during CS low", "ready": part.ready, "cs": part.dmm_cs(),
                   "selection": part.q, "coil": part.coil_q,
                   "MISO_when_both_local_DOUT_drive": part.settled_dout(True, True),
                   "MISO_during_break_before_make": part.settled_dout(True, True, switching=True)})
    part.power(3.3, 28, base=False)
    checks["ready_loss_during_active_CS_disconnects_return_and_clears"] = (
        not part.ready and part.q == 0 and all(part.dmm_cs().values()) and not part.settled_dout(True, True))
    checks["ready_loss_requires_recovery"] = part.recovery_required and not part.start()
    part.power(0, 0)
    checks["power_loss_restores_TCA_latches"] = part.port == DEFAULT_PORT and part.config == DEFAULT_PORT

    ownership_cases = 0
    for ready, selected, onboard, expansion, switching in product((False, True), repeat=5):
        part = Selector(powered=True, pgood=ready, base_rails=True, iso_request=True, q=int(selected))
        routed = part.settled_dout(onboard, expansion, switching)
        expected = [int(selected)] if ready and not switching and (expansion if selected else onboard) else []
        if routed != expected:
            raise AssertionError("DMM selector DOUT ownership differs from the physical throw")
        ownership_cases += 1
    checks["single_DOUT_throw_with_both_drivers_present"] = ownership_cases == 32
    return {
        "checks": checks, "events": events, "dout_ownership_cases": ownership_cases,
        "open": {"hardware_mid_transfer_write_possible": mid_transfer_possible,
                 "warm_host_reset_can_retain_latched_coil_request": coil_retained,
                 "portable_selector_requires_CH32_HAL_binding": True},
        "qualification": {"TPS3808_falling_threshold_V": BOOT_SENSE_FALLING_V,
                          "modeled_release_rail_V": BOOT_QUALIFY_V, "CT_open_delay_ms": BOOT_READY_DELAY_MS,
                          "scope": "settled logic, no pin propagation/skew or partial-supply simulation",
                          "selector_feedback_mux": interlock,
                          "feedback_timing_at_3p0_to_3p6V_ns": ({
                              "mux_select_to_output_max_at_15pF": 15.5,
                              "mux_select_to_output_max_at_50pF": 19.0,
                              "DFF_setup_min": 1.3,
                              "DFF_hold_min": 1.0,
                              "minimum_settling_before_CP_at_15pF_excluding_board_skew": 16.8,
                              "minimum_settling_before_CP_at_50pF_excluding_board_skew": 20.3,
                              "mux_datasheet": "https://www.ti.com/lit/ds/symlink/sn74lv157a.pdf",
                              "DFF_datasheet": "https://assets.nexperia.com/documents/data-sheet/74LVC1G74_Q100.pdf",
                          } if interlock else None),
                          "exclusions": ("CS transition within mux delay plus latch setup/hold aperture"
                                         if interlock else None)},
    }
