"""Fabbit A power-tree and interlock screens. All public quantities use SI."""
from argparse import ArgumentParser
from dataclasses import asdict, dataclass
from itertools import product
import json
from math import exp, isfinite, log, sqrt
from pathlib import Path
import re
from subprocess import run
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

if __package__:
    from .mezz_efuse import screen as mezz_efuse_screen
else:
    from mezz_efuse import screen as mezz_efuse_screen

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PD_EFF = LAB_EFF = .85
PROFILES = dict(mainboard=1.80, scope=6.51, gen_sine=7.66,
                gen_square=8.08, scope_gen=11.00, common_enable=15.77)


@dataclass(frozen=True)
class Source:
    pd_v: float = 0.
    pd_a: float = 0.
    pack_v: float = 0.
    pack_r: float = .15
    pack_limit_a: float = 2.65
    iindpm_a: float = 3.3
    sink_path_a: float | None = None


@dataclass(frozen=True)
class Demand:
    system_w: float
    lab_w: float = 0.
    charge_w: float = 0.


@dataclass(frozen=True)
class Budget:
    source: str
    vsys_v: float
    system_ok: bool
    lab_w: float
    charge_w: float
    source_a: float


def allocate(source: Source, demand: Demand) -> Budget:
    """Prioritize VSYS, then LAB, then charging under derated source limits."""
    for value in (*asdict(source).values(), *asdict(demand).values()):
        if value is None:
            continue
        if not isfinite(value) or value < 0:
            raise ValueError("source and demand values must be finite and nonnegative")
    if source.pd_v and source.pd_a:
        vbus = .95 * source.pd_v
        contract_w = vbus * max(0., .90 * source.pd_a - .05)
        if source.sink_path_a is not None:
            contract_w = min(contract_w, vbus * source.sink_path_a)
        bq_input_w = min(20., .90 * min(3.3, source.iindpm_a) * vbus)
        system_input = demand.system_w / PD_EFF
        if system_input <= min(contract_w, bq_input_w):
            lab_w = min(20., demand.lab_w, (contract_w - system_input) * LAB_EFF)
            if source.pd_v < 9.:
                lab_w = 0.
            remaining = contract_w - lab_w / LAB_EFF
            charge_w = min(demand.charge_w, max(0., min(bq_input_w, remaining)
                                              - system_input) * PD_EFF)
            current = (system_input + lab_w / LAB_EFF + charge_w / PD_EFF) / vbus
            return Budget("pd", 3.60, True, lab_w, charge_w, current)
        # A valid but overloaded PD contract is a shed-load condition. Battery
        # supplemental mode requires regulator control data and is left out.
        return Budget("pd", 0., False, 0., 0., 0.)
    if source.pack_v < 3.30:
        return Budget("off", 0., False, 0., 0., 0.)
    available = pack_power(source)
    if demand.system_w > available:
        return Budget("battery", 0., False, 0., 0., 0.)
    lab_w = min(5., demand.lab_w, (available - demand.system_w) * LAB_EFF)
    watts = demand.system_w + lab_w / LAB_EFF
    current = 2 * watts / (source.pack_v + sqrt(source.pack_v**2 - 4 * source.pack_r * watts))
    return Budget("battery", source.pack_v - source.pack_r * current, True,
                  lab_w, 0., current)


PIN_MAP = {
    "U201": {"1": "AON_PG", "4": "3V3_AON"},
    "L201": {"2": "MCU_CORE_1V2"},
    "U301": {"5": "AON_PG", "6": "3V3_AON", "10": "VSYS"},
    "U302": {"1": "EN_3V3_RF", "6": "3V3_RF", "10": "VSYS"},
    "U601": {"5": "/USB-C PD/PD_SS_SEL", "6": "/USB-C PD/PD_SS_OEN",
             "20": "PD_SINK", "32": "USB_VBUS_RAW", "34": "PP5V"},
    "U602": {"9": "/USB-C PD/PD_SS_SEL", "2": "/USB-C PD/PD_SS_OEN"},
    "U701": {"2": "PD_SINK", "25": "VSYS", "13": "GND"},
    "U702": {"7": "BAT_SHUNT", "2": "GAUGE_SCL", "1": "GAUGE_SDA"},
    "U801": {"3": "VSYS", "6": "5V_FPGA", "2": "EN_5V_FPGA"},
    "U802": {"3": "VSYS", "6": "PP5V", "2": "/Power rails/PP5V_EN"},
    "U803": {"1": "3V3_AON", "6": "3V3_LA_IO"},
    "U804": {"1": "3V3_AON", "6": "MEZZ_3V3", "4": "MEZZ_3V3_FLT_N"},
    "U805": {"1": "PRE_MEZZ_4V1", "3": "PRE_MEZZ_PG", "6": "MEZZ_VSYS",
             "4": "MEZZ_VSYS_FLT_N", "5": "/Power rails/MEZZ_VSYS_ILIM"},
    "U806": {"1": "BAT_SHUNT", "5": "/Power rails/VBAT_RTC_LDO"},
    "U1401": {"6": "PD_SINK", "4": "VIN_LAB"},
    "U1402": {"1": "VSYS", "6": "VIN_LAB"},
    "U1403": {"7": "VIN_LAB", "11": "/Lab PSU power/LAB_VOUT",
              "13": "/Lab PSU power/V_TPS"},
    "U1410": {"1": "LAB_CROW_DRV_S"},
    "U1901": {"8": "/Lab measurement/LAB_INA228_VBUS",
              "9": "/Lab measurement/LAB_INA228_INN",
              "10": "/Lab measurement/LAB_INA228_INP"},
    "U1902": {"8": "LAB_X", "1": "LAB_A"},
    "U1906": {"6": "RANGE_H", "4": "/Lab measurement/LAB_I_MUX"},
    "U1908": {"1": "LAB_P1_OK", "7": "LAB_P2_OK"},
    "U1912": {"4": "LAB_SOURCE_OK"},
    "U1914": {"8": "AON_PG", "7": "AON_PG", "10": "ADC_P1", "9": "ADC_P2"},
    "U1918": {"1": "LAB_P2_OK", "5": "/Lab measurement/LAB_POK_VCC"},
    "U1501": {"1": "/Safety envelope/TPS_RST_N", "4": "MCU_WDI"},
    "U1558": {"4": "MCU_HV_REQ", "9": "MCU_CROW_REQ", "12": "MCU_GEN_REQ"},
    "U1538": {"5": "SAFE_TRIP", "9": "SAFE_ARM_CROW"},
    "U1540": {"3": "LAB_S2_CMD", "5": "/Safety envelope/RUN", "8": "LAB_TPS_EN"},
    "U1546": {"11": "LAB_CROW_DRV_S"},
    "U1547": {"9": "SAFE_ARM_GEN"},
    "U1564": {"5": "3V3_AON", "6": "VSYS"},
    "U1569": {"1": "LAB_CROW_DRV_S", "4": "/Safety: crowbar and generator/CB_CHARGE"},
    "U1570": {"3": "/Safety: crowbar and generator/CB_RC"},
    "U1571": {"2": "GEN_RAILS_OK"},
    "U1568": {"2": "/Safety: crowbar and generator/MAXON_OK"},
    "U2501": {"1": "EN_MEZ_VSYS", "2": "EN_MEZ_VSYS", "5": "PRE_MEZZ_PG",
              "6": "PRE_MEZZ_4V1", "10": "VSYS"},
    "U2601": {"6": "/Generator AUX supply/A_RAW_12V", "7": "EN_MEZ_VSYS", "9": "VSYS"},
    "U2602": {"1": "/Generator AUX supply/A_RAW_12V", "4": "GND", "6": "EN_MEZ_VSYS",
              "8": "GEN_12V_AUX"},
    "J1801": {**dict.fromkeys("1234", "MEZZ_VSYS"), "70": "GEN_12V_AUX",
              "75": "GEN_EN", "76": "GEN_RAILS_OK", "79": "MEZZ_3V3", "80": "MEZZ_3V3"},
}

VALUES = {"R201": "105k", "R202": "100k", "R304": "196k", "R305": "102k",
          "R822": "23.7k", "R1405": "20mR", "R1415": "10mR", "R1416": "1R",
          "R1417": "100R", "R1532": "270R", "R1533": "22k", "C1555": "2.2uF",
          "R1552": "10.0k", "R1553": "1.50k", "R1907": "6.81k", "R1908": "2.94k",
          "R1940": "1.00M", "R1941": "100k", "R1942": "100k",
          "R1943": "1.00M", "R1944": "100k", "R1945": "100k",
          **dict.fromkeys(("R1458", "R1459", "R1460", "R1461"), "4.02R")}

LAB_SPLIT_BIAS = {
    "upstream_ground": 110_000.,
    "downstream_ground": 1_000_000.,
}

PD5_LOCAL = "/PD Sink loss/PD_5V_"
PD5_PINS = {
    "R3005": {"1": "PD_SINK", "2": PD5_LOCAL + "SENSE"},
    "R3006": {"1": PD5_LOCAL + "SENSE", "2": "GND"},
    "R3007": {"1": "3V3_AON", "2": PD5_LOCAL + "PRESENT"},
    "R3008": {"1": "3V3_AON", "2": PD5_LOCAL + "ABSENCE_PG"},
    "U3006": {"1": PD5_LOCAL + "PRESENT", "2": "GND", "3": "3V3_AON",
              "4": "unconnected-(U3006-CT-Pad4)", "5": PD5_LOCAL + "SENSE", "6": "3V3_AON"},
    "U3007": {"1": "unconnected-(U3007-NC-Pad1)", "2": PD5_LOCAL + "PRESENT",
              "3": "GND", "4": PD5_LOCAL + "ABSENT", "5": "3V3_AON"},
    "U3008": {"1": PD5_LOCAL + "ABSENCE_PG", "2": "GND", "3": PD5_LOCAL + "ABSENT",
              "4": "unconnected-(U3008-CT-Pad4)", "5": "3V3_AON", "6": "3V3_AON"},
    "U3009": {"1": "unconnected-(U3009-NC-Pad1)", "2": PD5_LOCAL + "ABSENCE_PG",
              "3": "GND", "4": PD5_LOCAL + "PRIOR", "5": "3V3_AON"},
    "U3010": {"1": PD5_LOCAL + "ABSENT", "2": PD5_LOCAL + "PRIOR",
              "3": "GND", "4": "MEZZ_VSYS_FLT_N", "5": "3V3_AON"},
    **{f"C{ref}": {"1": "3V3_AON", "2": "GND"} for ref in range(3007, 3012)},
    "C3012": {"1": PD5_LOCAL + "SENSE", "2": "GND"},
}

INDEPENDENT_ENABLE_PINS = {
    "U2601": {"7": "EN_GEN_AUX_RAW"},
    "U2602": {"6": "EN_GEN_AUX_OUT"},
    "U2801": {"2": "MEZZ_PWR_D", "3": "MEZZ_PWR_CLK", "5": "EN_MEZ_VSYS",
              "9": "EN_GEN_AUX_RAW", "11": "AUX_RAW_CLK", "12": "AUX_PWR_D"},
    "U2802": {"2": "AUX_PWR_D", "3": "AUX_OUT_CLK", "5": "EN_GEN_AUX_OUT",
              "9": "/MEZZ power control/PP5V_RESET_ARM", "11": "EN_PP5V"},
    "U2803": {"2": "AON_PG", "5": "MEZZ_VSYS_FLT_N",
              "10": "EN_MEZ_VSYS", "13": "EN_GEN_AUX_RAW"},
    "U2804": {"2": "MCU_NRST"}, "U2805": {"1": "MEZZ_VSYS_FLT_N", "5": "VSYS"},
    "U2806": {"2": "EN_PP5V", "4": "EN_PP5V_GUARDED"}, "R817": {"1": "EN_PP5V_GUARDED"},
    "U901": {"16": "MEZZ_PWR_D"},
    "U904": {"16": "AUX_RAW_CLK", "17": "AUX_OUT_CLK", "18": "PP5V_READY",
             "19": "AUX_PWR_D", "20": "MEZZ_PWR_CLK"},
}

DIRECT_P2_PINS = {
    "U1540": {"3": "/Safety envelope/LAB_S2_REQ"},
    "U1580": {"1": "/Safety envelope/LAB_S2_REQ", "2": "/Safety envelope/LAB_P2_OK_S",
              "3": "GND", "4": "LAB_S2_CMD", "5": "3V3_AON"},
    "R1435": {"1": "LAB_S2_CMD"}, "R1527": {"1": "LAB_S2_CMD"},
}

P2_LOCAL = "/P2 isolation/"
P2_RELAY_PINS = {
    "J1401": {"2": "LAB_P2"},
    "Q1409": dict.fromkeys("5678", "LAB_P2_ISO"),
    "R1435": {"1": "LAB_S2_DRIVE"}, "R1943": {"1": "LAB_P2"}, "R1947": {"1": "LAB_P2"},
    "U1403": dict.fromkeys(("11", "12"), "LAB_VOUT"),
    "U3201": {"1": "GND", "2": P2_LOCAL + "P2_REVERSE_LED",
              "7": P2_LOCAL + "P2_NOT_NEGATIVE", "8": "3V3_AON"},
    "U3202": {"1": "GND", "3": "LAB_LED_RAIL", "4": P2_LOCAL + "P2_RELAY_ALLOWED", "6": "LAB_S2_CMD"},
    "U3203": {"1": P2_LOCAL + "P2_RELAY_ALLOWED", "2": P2_LOCAL + "P2_NOT_NEGATIVE",
              "4": P2_LOCAL + "P2_RELAY_ENABLE"},
    "U3204": {"1": P2_LOCAL + "P2_RELAY_SETTLED", "3": P2_LOCAL + "P2_RELAY_ENABLE",
              "4": "3V3_AON", "5": "3V3_AON", "6": "3V3_AON"},
    "U3205": {"1": "GND", "3": P2_LOCAL + "P2_RELAY_SETTLED", "4": "LAB_S2_DRIVE",
              "6": P2_LOCAL + "P2_RELAY_ENABLE"},
    "D3204": {"1": P2_LOCAL + "P2_GATE_LED", "3": P2_LOCAL + "P2_GATE_RES"},
    "D3205": {"1": P2_LOCAL + "P2_GATE_LED", "3": "GND"},
    "Q3201": {"1": P2_LOCAL + "P2_RELAY_GATE", "2": "GND", "3": P2_LOCAL + "P2_COIL_LOW"},
    "R3202": {"1": P2_LOCAL + "P2_RELAY_ENABLE", "2": P2_LOCAL + "P2_RELAY_GATE"},
    "R3205": {"1": "LAB_P2_ISO", "2": "GND"},
    "R3206": {"1": "LAB_X", "2": "GND"}, "R3207": {"1": "LAB_VOUT", "2": "GND"},
    "R3208": {"1": "LAB_P2", "2": P2_LOCAL + "P2_GATE_RES"},
}


def verify_netlist(path: Path) -> dict:
    xml = ElementTree.parse(path)
    nets = {(n.get("ref"), n.get("pin")): net.get("name")
            for net in xml.findall("./nets/net") for n in net}
    values = {c.get("ref"): c.findtext("value", "").split()
              for c in xml.findall("./components/comp")}
    pin_map = {ref: pins.copy() for ref, pins in PIN_MAP.items()}
    parts = VALUES.copy()
    independent_enable = "U2801" in values
    if independent_enable:
        for ref, pins in INDEPENDENT_ENABLE_PINS.items():
            pin_map.setdefault(ref, {}).update(pins)
        parts.update(R822="20.0k", U805="TPS2553DBVR-1")
    mezz_efuse = values.get("U805", [])[:1] == ["TPS259470ARPWR"]
    if mezz_efuse:
        local = "/Power rails/MEZZ_VSYS_"
        pin_map["U805"] = {"1": "PRE_MEZZ_PG", "2": local + "OVLO", "4": "MEZZ_VSYS_FLT_N",
                           "5": "PRE_MEZZ_4V1", "6": "MEZZ_VSYS", "7": local + "DVDT",
                           "8": "GND", "9": local + "ILIM"}
        pin_map["U807"] = {"1": local + "SNS", "2": "GND", "3": local + "ARM",
                           "4": "MEZZ_VSYS_FLT_N", "5": "3V3_AON"}
        pin_map["R823"] = {"1": "PRE_MEZZ_4V1", "2": local + "OVLO"}
        pin_map["R824"] = {"1": local + "OVLO", "2": "GND"}
        pin_map["R825"] = {"1": "EN_MEZ_VSYS", "2": local + "ARM"}
        pin_map["R826"] = {"1": local + "ARM", "2": "GND"}
        pin_map["R827"] = {"1": "MEZZ_VSYS", "2": local + "SNS"}
        pin_map["R828"] = {"1": "3V3_AON", "2": local + "SNS"}
        pin_map["R829"] = {"1": local + "SNS", "2": "GND"}
        pin_map["C823"] = {"1": local + "DVDT", "2": "GND"}
        pin_map["C824"] = {"1": local + "ARM", "2": "GND"}
        parts.update(U805="TPS259470ARPWR", R822="1.87k", U807="LMV331IDBVR", R823="30.1k",
                     R824="10k", R825="100k", R826="100k", R827="100k", R828="200k",
                     R829="75k", C823="4.7nF", C824="4.7uF", C825="100nF")
        for pin in ("3", "10"):
            if not nets.get(("U805", pin), "").startswith("unconnected-"):
                raise ValueError(f"U805.{pin} must be explicitly NC on the mezzanine eFuse")
    sink_admission = "U3403" in values
    if sink_admission:
        sink_local = "/USB-C Sink admission/"
        pin_map["U601"]["20"] = "PD_PPHV"
        pin_map["U3403"] = {"1": sink_local + "PD_EFUSE_EN", "3": sink_local + "RAMP_DONE",
                           "5": "PD_PPHV", "6": "PD_SINK"}
        pin_map["U701"]["17"] = "BQ_ILIM"
        pin_map["R702"] = {"2": "BQ_ILIM"}
        pin_map["R703"] = {"1": "BQ_ILIM"}
        pin_map["Q3401"] = {"1": sink_local + "BQ_ILIM_CLAMP", "2": "GND", "3": "BQ_ILIM"}
        pin_map["R3422"] = {"1": "PD_PPHV", "2": "GND"}
        parts.update(U3403="TPS259470LRPWR", R3408="3.32k", R3422="3.3k")
        if "U3412" in values:
            pin_map["U3412"] = {"1": "3V3_AON", "2": "GND", "3": "GND",
                               "4": sink_local + "PD_BUS_REQUEST", "5": sink_local + "PD_I2C_ISO_N",
                               "14": "I2C_SYS_SCL", "15": "I2C_SYS_SDA", "16": "3V3_AON"}
            pin_map["U3408"] = {"15": sink_local + "PD_I2C_ISO_N"}
            pin_map["U3411"] = {"1": "AON_PG", "2": sink_local + "PD_BUS_GRANT",
                               "4": sink_local + "PD_I2C_ISO_N", "5": "3V3_AON"}
            pin_map["U3413"] = {"2": sink_local + "PD_BUS_REQUEST",
                               "4": sink_local + "PD_BUS_REQUEST_LOCAL", "5": "PD_LDO_3V3"}
            pin_map["U3401"] = {"15": sink_local + "PD_BUS_GRANT", "16": sink_local + "PD_BUS_REQUEST_LOCAL"}
            parts.update(U3412="TCA9534APWR", R3401="4.7k", R3402="4.7k")
        if "U3414" in values:
            pin_map["U3414"] = {"2": "PD_I2CT_LOCAL_IRQ_N", "3": "GND",
                               "4": "PD_INT_N", "5": "PD_LDO_3V3"}
            parts.update(U3414="SN74LVC1G07DBVR")
        if "U3415" in values:
            buffered_irq = sink_local + "PD_IRQ_BUFFERED"
            pin_map["U3414"]["2"] = buffered_irq
            pin_map["U3415"] = {"2": "PD_I2CT_LOCAL_IRQ_N", "3": "GND",
                               "4": buffered_irq, "5": "PD_LDO_3V3"}
            pin_map["U3408"].update(dict.fromkeys(("3", "6", "9", "10", "11"), "GND"))
            parts.update(U3415="SN74LVC1G17DBVR")
    if "U2904" in values:
        pin_map["U2601"]["6"] = "A_RAW_12V"
        pin_map["U2602"]["1"] = "A_RAW_12V"
        pin_map["R817"]["1"] = "EN_PP5V_SAFE"
        pin_map["U2802"]["1"] = "AUX_OUT_CLR_N"
        pin_map["U2903"] = {"4": "EN_PP5V_SAFE"}
        pin_map["U2905"] = {"4": "AUX_OUT_CLR_N"}
    raw_boost = values.get("U2601", [])[:1] == ["LM51561HPWPR"]
    if raw_boost:
        aux_local = "/Generator AUX supply/"
        pin_map["U2601"] = {"14": aux_local + "A_IN_PG"}
        pin_map["U2603"] = {"1": "EN_GEN_AUX_RAW", "3": aux_local + "A_IN_PG",
                           "5": "VSYS", "6": aux_local + "A_IN"}
        pin_map["D2601"] = {"1": "A_RAW_12V"}
        pin_map["Q2604"] = {"1": "EN_GEN_AUX_OUT"}
        parts.update(U2601="LM51561HPWPR", U2603="TPS259474LRPWR")
    mezz_readback = "U2906" in values
    if mezz_readback:
        status = "/Power supervision/"
        pin_map["U2906"] = {"1": status + "AUX_RAW_RD", "2": status + "GEN_RAILS_RD",
                           "3": status + "DMM_FAST_CONT_RD", "4": "GND", "5": status + "MEZZ_RAILS_RD",
                           "6": "I2C_SYS_SCL", "7": "I2C_SYS_SDA", "8": "3V3_AON"}
        pin_map["U2907"] = {"2": "GEN_RAILS_OK", "4": status + "GEN_RAILS_AON", "5": "3V3_AON"}
        pin_map["U2908"] = {"1": status + "MEZZ_RAILS_PG", "3": "MEZZ_3V3", "5": status + "MEZZ_MON",
                           "6": "3V3_AON"}
        pin_map["R2908"] = {"1": "MEZZ_VSYS", "2": status + "MEZZ_MON"}
        pin_map["R2909"] = {"1": status + "MEZZ_MON", "2": "GND"}
        pin_map["R2911"] = {"1": status + "AUX_RAW_PG", "2": status + "AUX_RAW_RD"}
        pin_map["R2912"] = {"1": status + "GEN_RAILS_AON", "2": status + "GEN_RAILS_RD"}
        parts.update(U2906="TCA9536DGKR", U2907="SN74LVC1G17DBVR", U2908="TPS3808G01DBVT",
                     R2908="73.2k", R2909="10.0k")
    if "U3005" in values:
        pin_map["U3005"] = {"4": "MEZZ_VSYS_FLT_N"}
    pd_5v_loss = any(ref in values for ref in PD5_PINS)
    if pd_5v_loss:
        pin_map.update(PD5_PINS)
        parts.update(R3005="78.7k", R3006="10.0k", R3007="10.2k", R3008="10.2k", C3012="1nF")
    split_lab_bias = any(ref in values for ref in ("R1966", "R1967"))
    if split_lab_bias:
        parts.update(R1942="1.00M", R1945="1.00M", R1966="110k", R1967="110k",
                     C1912="10nF", C1913="10nF")
        for channel, raw_pin, down, top, aon, upstream, cap in (
                (1, "1", "R1942", "R1940", "R1941", "R1966", "C1912"),
                (2, "2", "R1945", "R1943", "R1944", "R1967", "C1913")):
            raw_net = f"/Lab measurement/ADC_P{channel}_RAW"
            pin_map["U1914"][raw_pin] = raw_net
            pin_map[top] = {"1": f"LAB_P{channel}", "2": raw_net}
            pin_map[aon] = {"1": "3V3_AON", "2": raw_net}
            pin_map[upstream] = pin_map[cap] = {"1": raw_net, "2": "GND"}
            pin_map[down] = {"1": f"ADC_P{channel}", "2": "GND"}
    if "U1580" in values:
        for ref, pins in DIRECT_P2_PINS.items():
            pin_map.setdefault(ref, {}).update(pins)
    if "K3201" in values:
        for ref, pins in P2_RELAY_PINS.items():
            pin_map.setdefault(ref, {}).update(pins)
        parts.update(R3201="4.32k", R3205="100k", R3206="10k", R3207="10k")
        if values["K3201"][:1] == ["G5Q-1A4"]:
            pin_map["K3201"] = {"1": "LAB_12V", "2": "LAB_P2", "3": "LAB_P2_ISO",
                               "5": P2_LOCAL + "P2_COIL_LOW"}
            pin_map["U3206"] = {"1": "GND", "2": P2_LOCAL + "P2_GATE_LED", "3": "GND",
                               "4": P2_LOCAL + "P2_RELAY_GATE"}
            parts.update(U3206="CPC1017NTR", R3202="4.70k", R3208="2.00k")
        else:
            coil_high = P2_LOCAL + "P2_COIL_HIGH"
            coil_low = P2_LOCAL + "P2_COIL_LOW"
            pin_map["K3201"] = {"1": coil_high, "2": coil_low, "5": "LAB_P2", "8": "LAB_P2_ISO"}
            pin_map["D3203"] = {"1": coil_high, "2": coil_low}
            pin_map["U3206"] = {"1": "GND", "2": P2_LOCAL + "P2_GATE_LED", "3": coil_high, "4": "LAB_12V"}
            parts.update(K3201="G6DN-1A-SL", U3206="CPC1117NTR", R3202="4.70k", R3208="2.00k")
    errors = []
    for ref, pins in pin_map.items():
        for pin, expected in pins.items():
            actual = nets.get((ref, pin))
            if actual != expected:
                errors.append(f"{ref}.{pin}: {actual!r} != {expected!r}")
    for ref, expected in parts.items():
        actual = values.get(ref, ["<missing>"])
        if actual[:1] != [expected]:
            errors.append(f"{ref}: {actual!r} != {expected!r}")
    if errors:
        raise ValueError("\n".join(errors))
    return {"pin_assignments": sum(map(len, pin_map.values())), "values": len(parts),
            "independent_enable": independent_enable, "direct_p2_gate": "U1580" in values,
            "p2_relay_isolation": "K3201" in values, "pd_5v_loss": pd_5v_loss,
            "lab_split_bias": split_lab_bias, "mezz_efuse": mezz_efuse,
            "sink_admission": sink_admission, "raw_boost": raw_boost, "mezz_readback": mezz_readback}


def startup_mezz(pre_v, resistance, ilim, cap, initial, process, delay, ramp, standby, scale):
    """Lumped charge balance with hypothetical ADC UVLO and delayed release."""
    dt = 5e-6
    voltage = initial
    ready_t = None
    active = False
    transitions = 0
    running_min = float("inf")
    clip = clip_max = 0.
    for step in range(round(.054 / dt)):
        t = dt * step
        drive = pre_v * min(1., .8 * t / ramp)
        if active and voltage < process[1]:
            ready_t = None
            active = False
            transitions += 1
        if not active:
            if voltage < process[0]:
                ready_t = None
            elif ready_t is None:
                ready_t = t
            elif t - ready_t >= delay:
                active = True
                transitions += 1
        uvlo = min(1., max(0., (voltage - 2.45) / .10))
        power = 3.08 if active else 2.10 + standby
        load = scale * (power * uvlo / max(voltage, .15) + .101 * min(1., voltage / 2.))
        current = min(ilim, max(0., (drive - voltage + dt * load / cap)
                                / (resistance + dt / cap)))
        voltage = max(0., voltage + dt * (current - load) / cap)
        if current == ilim:
            clip += dt
            clip_max = max(clip, clip_max)
        else:
            clip = 0.
        if active:
            running_min = min(running_min, voltage)
    return active and transitions == 1, voltage, running_min, clip_max


def mezz_matrix() -> dict:
    cases = [
        ("production_nominal", 1.0018, (.135, .512), 1., (0.,)),
        ("production_load_plus10", 1.0018, (.135, .512), 1.1, (0.,)),
        ("evt_20k_load_plus20", 25.230 / (20 * 1.015)**1.016, (.135, .335),
         1.2, (0., 2., 3.5, 4.1432)),
    ]
    result = {}
    for name, ilim, resistances, scale, initial in cases:
        outcomes = [startup_mezz(pre, r, ilim, cap, start, process, delay, ramp, standby, scale)
                    for pre, r, cap, start, process, delay, ramp, standby in product(
                        (4.0026, 4.1432), resistances, (18e-6, 37.68e-6), initial,
                        ((3.17372056585, 3.03112555704), (3.48425929325, 3.20644325528)), (.012, .028), (.0007, .0015), (.01, .08))]
        result[name] = dict(cases=len(outcomes), stable=sum(o[0] for o in outcomes),
                            min_final_v=min(o[1] for o in outcomes),
                            min_running_v=min((o[2] for o in outcomes if o[0]), default=None),
                            max_limited_s=max(o[3] for o in outcomes))
    return result


def lab_voltage_division(split_bias):
    if split_bias:
        return 1 + 10 + sum(1e6 / resistance for resistance in LAB_SPLIT_BIAS.values())
    return 21


def pin_measurement(current_a, p1_v, p2_v, range_name, aon_v=3.3, split_bias=False):
    """Loaded voltage bias dividers and nominal analog current channels."""
    shunt = {"H": .01, "M": 1., "L": 101.}[range_name]
    drop = current_a * shunt
    sense_exit = .152 + (50 if range_name == "H" else 100) * drop
    # Output swing is a parameter of the reduced model, including saturation.
    sense_limited = min(max(sense_exit, .02), max(.02, aon_v - .2))
    divisor = lab_voltage_division(split_bias)
    return dict(current_a=current_a, p1_v=p1_v, p2_v=p2_v, range=range_name,
                shunt_drop_v=drop, shunt_power_w=current_a**2 * shunt,
                ina228_differential_v=.01 * current_a,
                current_adc_v=sense_limited * 2940. / (6810. + 2940.),
                current_adc_clipped=sense_exit != sense_limited,
                p1_adc_v=(p1_v + 10 * aon_v) / divisor if aon_v else 0.,
                p2_adc_v=(p2_v + 10 * aon_v) / divisor if aon_v else 0.)


def lab_input_corners():
    """Settled S/D voltages with external P1/P2 applied before AON_PG."""
    rows = []
    drift = (0.9965, 1.0035)
    for terminal, aon, ron, scales in product(
            (-24.4, 24.4), (3.15, 3.45), (0., 23.), product(drift, repeat=4)):
        top, bias, upper, lower = (nominal * scale for nominal, scale in zip(
            (1e6, 1e5, LAB_SPLIT_BIAS["upstream_ground"], LAB_SPLIT_BIAS["downstream_ground"]),
            scales))
        source_current = terminal / top + aon / bias
        off_raw = source_current / (1 / top + 1 / bias + 1 / upper)
        source_z = 1 / (1 / top + 1 / bias + 1 / upper)
        on_raw = source_current / (1 / source_z + 1 / (lower + ron))
        on_adc = on_raw * lower / (lower + ron)
        on_z = 1 / (1 / lower + 1 / (source_z + ron))
        rows.append((off_raw, on_raw, on_adc, on_z, aon - .25))
    off_margin = min(ceiling - raw for raw, _, _, _, ceiling in rows)
    on_margin = min(ceiling - raw for _, raw, _, _, ceiling in rows)
    assert min(raw for raw, *_ in rows) > 0 and off_margin > .1 and on_margin > .2
    assert max(impedance for _, _, _, impedance, _ in rows) < 50e3
    return {"cases": len(rows), "off_raw_v": [min(row[0] for row in rows), max(row[0] for row in rows)],
            "on_adc_v": [min(row[2] for row in rows), max(row[2] for row in rows)],
            "off_vdd_margin_v": off_margin, "on_vdd_margin_v": on_margin,
            "on_impedance_max_ohm": max(row[3] for row in rows),
            "legacy_raw_at_15v_before_aon_pg_v": (15 + 10 * 3.3) / 11,
            "new_nominal_divisor": lab_voltage_division(True),
            "qualification": "Settled resistor corners with AON present, excluding leakage, ADC charge and power collapse."}


def scope_supply_screen(split_start, mezz_efuse=False, extra_5v_a=0.):
    """Compare the existing U805 threshold with documented Scope_EVT loads."""
    if mezz_efuse:
        r_kohm = 1.87
        corners = mezz_efuse_screen(extra_5v_a)
        minimum_a, maximum_a = corners["ilim_a"]
    else:
        corners = None
        r_kohm = 20.0 if split_start else 23.7
        drift = .0035 if split_start else .0135
        # TPS2553 SLVS841G, §8.3.4. Limits include the ILIM resistor corners.
        minimum_a = 25.230 / (r_kohm * (1 + drift)) ** 1.016
        maximum_a = 22.980 / (r_kohm * (1 - drift)) ** .94
    currents = {}
    for port_v in (3.5, 4.0):
        currents[str(port_v)] = {
            mode: ((positive_a + extra_5v_a) * 6.46 / .8 + negative_a * 6.44 / .75 + .710 + .344) / port_v
            for mode, positive_a, negative_a in (
                ("no_dac_signal_load", .295, .138),
                ("positive_dac_load", .340, .138),
                ("negative_dac_load", .295, .183))
        }
    return {"r822_kohm": r_kohm, "current_limit_a": [minimum_a, maximum_a],
            "limiter": "TPS259470A" if mezz_efuse else "TPS2553",
            "demand_by_port_v": currents,
            "all_demand_cases_below_minimum_limit": all(
                current < minimum_a for cases in currents.values() for current in cases.values()),
            "switch_start_and_protection": corners,
            "qualification": "U501 corner loads with assumed conversion efficiencies, typical ADC watts "
                             "without converter losses and a PLL allowance."}


@dataclass
class Safety:
    """Post-qualification command semantics. Timing inputs are external."""
    armed: bool = False
    tripped: bool = False
    last_req: bool = False
    last_out: bool = False
    run_since: float | None = None
    route: tuple[bool, bool] = (False, False)

    def step(self, t, *, req, out, permit, source_ok, p1_ok, p2_ok,
             drive_ok, r1=True, r3=False, switch_delay=.3):
        if not permit or not req:
            self.armed = False
        elif req and not self.last_req:
            self.armed = True
        if not out:
            self.tripped = False
        live = permit and req and self.armed and out and not self.tripped
        if live and self.run_since is None and not self.last_out:
            self.route = (r1, r3)
            if source_ok and p2_ok and (p1_ok or not r3):
                self.run_since = t
        r1, r3 = self.route
        if self.run_since is not None and (not live or not source_ok or not p2_ok
                                           or (r3 and not p1_ok)):
            self.run_since = None
            self.tripped = out
        self.last_req, self.last_out = req, out
        running = self.run_since is not None
        delayed = running and t - self.run_since >= switch_delay
        return dict(run=running, trip=self.tripped, s1=running and r1 and drive_ok,
                    s2=delayed and (not r1 or not r3) and drive_ok and p2_ok,
                    s3=delayed and r3 and drive_ok)


def interlock_scenarios():
    cases = {}
    for branch, delay in product(("source_ok", "p2_ok", "drive_ok", "permit"),
                                 (.180, .300, .420)):
        ctl = Safety()
        kwargs = dict(req=False, out=False, permit=True, source_ok=True,
                      p1_ok=True, p2_ok=True, drive_ok=True, switch_delay=delay)
        ctl.step(0, **kwargs)
        kwargs.update(req=True)
        ctl.step(.11, **kwargs)
        kwargs.update(out=True)
        s1 = ctl.step(.12, **kwargs)
        s2 = ctl.step(.121 + delay, **kwargs)
        assert s1["s1"] and not s1["s2"] and s2["s2"]
        kwargs[branch] = False
        fault = ctl.step(.9, **kwargs)
        assert not any(fault[s] for s in ("s1", "s2", "s3"))
        kwargs[branch] = True
        retained = ctl.step(1.2, **kwargs)
        if branch != "drive_ok":
            assert not retained["run"]
        else:
            # Driver rail gates final S1/2/3 separately. Model exposes the
            # consequence of final gate recovery with RUN still retained.
            assert retained["s2"]
        kwargs.update(req=False, out=False)
        ctl.step(1.4, **kwargs)
        kwargs.update(req=True)
        ctl.step(1.65, **kwargs)
        kwargs.update(out=True, r1=False, r3=True)
        ctl.step(1.66, **kwargs)
        recovered = ctl.step(2.2, **kwargs)
        assert recovered["s2"] and recovered["s3"] and not recovered["s1"]
        cases[f"{branch}_{delay}"] = dict(initial=s1, delayed=s2, fault=fault,
                                         retained=retained, fresh=recovered)
    ctl = Safety()
    kwargs = dict(req=True, out=False, permit=True, source_ok=True, p1_ok=True,
                  p2_ok=False, drive_ok=True)
    ctl.step(.12, **kwargs)
    assert not ctl.step(.13, **dict(kwargs, out=True))["run"]
    assert not ctl.step(.30, **dict(kwargs, p2_ok=True, out=True))["run"]
    return dict(fault_cases=cases, negative_p2_preexisting_blocks_start=True)


def usb_policy(app, attached, cc2, source_intent, pp5v_v, ready_fresh,
               pd_sink, bus_ok, aon_ok):
    """PP5V READY contract candidate. The assembled sheet lacks this monitor."""
    mux_enabled = app and attached and aon_ok
    source_allowed = (app and source_intent and ready_fresh and bus_ok and aon_ok
                      and not pd_sink and 5.20 <= pp5v_v <= 5.31)
    return dict(ss_oen=not mux_enabled, ss_sel=bool(cc2) if mux_enabled else None,
                pp1=source_allowed, pp3=bool(pd_sink))


def usb_scenarios():
    reports = [
        usb_policy(app, attached, cc2, intent, v, ready, sink, bus, aon)
        for app, attached, cc2, intent, v, ready, sink, bus, aon in product(
            (False, True), (False, True), (False, True), (False, True),
            (0., 4.95, 5.25, 5.48), (False, True), (False, True),
            (False, True), (False, True))
    ]
    assert all(not (r["pp1"] and r["pp3"]) for r in reports)
    assert usb_policy(True, True, True, True, 5.25, True, False, True, True)["ss_sel"]
    assert not usb_policy(True, True, False, True, 5.25, True, False, True, True)["ss_sel"]
    return dict(cases=len(reports), source_admitted=sum(r["pp1"] for r in reports))


def spice(deck, expected, parameters=None):
    with TemporaryDirectory(prefix="fabbit-power-") as work:
        source = HERE / deck
        if parameters:
            content = source.read_text()
            for name, value in parameters.items():
                content, count = re.subn(rf"(?m)^\.param {re.escape(name)}=\S+$",
                                         f".param {name}={value}", content)
                if count != 1:
                    raise ValueError(f"{deck}: expected one default for {name}")
            source = Path(work) / deck
            source.write_text(content)
        process = run(["ngspice", "-b", str(source)], cwd=work,
                      text=True, capture_output=True, check=False, timeout=30)
    values = {key: float(value) for key, value in re.findall(
        r"^([a-z][a-z_0-9]*)\s+=\s+([-+0-9.eE]+)", process.stdout, re.M)}
    if process.returncode or set(expected) - values.keys():
        raise RuntimeError(f"{deck}: {process.stdout}\n{process.stderr}")
    return {key: values[key] for key in expected}


def negative_p2_screen():
    """Bounds with external source explicitly parameterized. No positive qualification."""
    rows = []
    for supply_v, resistance, delay, effective_c, initial in product(
            (-15., -24.4), (1., 5.04, 10.), (.25e-6, 1.e-6, 5.e-6),
            (10e-6, 44e-6), (0., .8, 15.)):
        current = (initial - supply_v) / resistance
        isn = initial - current * (.0202 + delay / effective_c)
        rows.append(dict(source_v=supply_v, source_r_ohm=resistance,
                         assumed_electrical_off_s=delay, cout_f=effective_c,
                         cout_initial_v=initial, injected_a=current, isn_screen_v=isn,
                         exceeds_negative_limit=isn < -.3))
    assert any(row["exceeds_negative_limit"] for row in rows)
    return rows


def relative_energy(pulses, voltage, fet_ohm=.030):
    """Ideal fixed terminal voltage. Return one resistor's energy and final RC voltage."""
    resistance = 4.02 / 4 + 2 * fet_ohm
    current = voltage / resistance
    energy = bucket_v = 0.
    full_v = 3.3 * 22000 / (22000 + 270)
    tau_on = (270 * 22000 / (270 + 22000)) * 2.2e-6
    tau_off = 22000 * 2.2e-6
    for on_s, off_s in pulses:
        bucket_v = full_v + (bucket_v - full_v) * exp(-on_s / tau_on)
        energy += (current / 4)**2 * 4.02 * on_s
        bucket_v *= exp(-off_s / tau_off)
    return dict(current_a=current, resistor_energy_j=energy, final_bucket_v=bucket_v)


def crowbar_pulses(num_requested, pulse_s, gap_s, *, cap_limit=True,
                    count_limit=True, max_on_s=53.3e-6):
    """One qualified burst before the 105.6 ms nominal counter reset window."""
    threshold = 3.3 * 1.5 / 11.5
    full = 3.3 * 22000 / (22000 + 270)
    charging = 2.2e-6 * 270 * 22000 / (270 + 22000)
    cooling = 2.2e-6 * 22000
    bucket = 0.
    actual = []
    reason = None
    for index in range(num_requested):
        if (index + 1) * (pulse_s + gap_s) > .1056:
            raise ValueError("case spans multiple crowbar counter windows")
        bucket_stop = (-charging * log((full - threshold) / (full - bucket))
                       if cap_limit else float("inf"))
        on = min(pulse_s, max_on_s, bucket_stop)
        actual.append((on, gap_s))
        bucket = (full + (bucket - full) * exp(-on / charging)) * exp(-gap_s / cooling)
        if on < pulse_s:
            reason = "rc_bucket" if on == bucket_stop else "max_on"
        elif count_limit and len(actual) == 64:
            reason = "64_falling_edges"
        if reason:
            break
    return dict(delivered=len(actual), max_pulse_s=max(t[0] for t in actual),
                total_on_s=sum(t[0] for t in actual), stop_reason=reason,
                **relative_energy(actual, 15.))


def crowbar_scenarios():
    normal = crowbar_pulses(1, 6e-6, .002)
    bucket = crowbar_pulses(80, 6e-6, 8e-6)
    counter = crowbar_pulses(80, 6e-6, 8e-6, cap_limit=False)
    sustained = crowbar_pulses(1, 150e-6, 0., cap_limit=False)
    assert normal["stop_reason"] is None
    assert bucket["stop_reason"] == "rc_bucket" and bucket["delivered"] < 64
    assert counter["stop_reason"] == "64_falling_edges"
    assert sustained["stop_reason"] == "max_on"
    return dict(single=normal, dense_burst=bucket, injected_bucket_disabled=counter,
                injected_primary_limiter_stuck_high=sustained)


def generator_permission_sequence():
    """System permission contract for J1801.75/.76 after token qualification."""
    last_req = active = False
    sequence = {}
    for name, req, token, power_ok, rails_ok in [
        ("cold_start", False, False, False, False),
        ("rails_starting", True, True, True, False),
        ("rails_ready_old_request", True, True, True, True),
        ("release_old_request", False, False, True, True),
        ("request_with_ready", True, True, True, True),
        ("gen_rails_drop", True, True, True, False),
        ("gen_rails_return", True, True, True, True),
        ("request_low", False, False, True, True),
        ("fresh_request", True, True, True, True),
        ("brownout", True, True, False, True),
        ("recovery_held_request", True, True, True, True),
    ]:
        qualified = req and token and power_ok and rails_ok
        active = qualified and (active or not last_req)
        sequence[name] = dict(gen_en=active, gen_rails_ok=rails_ok, vsys_aon_ok=power_ok)
        last_req = req
    assert sequence["request_with_ready"]["gen_en"]
    assert sequence["fresh_request"]["gen_en"]
    assert not any(row["gen_en"] for name, row in sequence.items()
                   if name not in ("request_with_ready", "fresh_request"))
    return sequence


def pack_power(source):
    """Available terminal power at the floor and current protection limits."""
    if source.pack_v < 3.30:
        return 0.
    current_cap = min(source.pack_limit_a, 2.8)
    if source.pack_r:
        current_cap = min(current_cap, (source.pack_v - 3.30) / source.pack_r,
                          source.pack_v / (2 * source.pack_r))
    return current_cap * (source.pack_v - current_cap * source.pack_r)


def startup_crossing():
    """Averaged event trace for simultaneous loads and source handover."""
    pd = Source(pd_v=15, pd_a=2, pack_v=4.1)
    battery = Source(pack_v=4.1)
    combined = Demand(11.00 * 1.2, lab_w=15., charge_w=4.2)
    generator = Demand(8.08 * 1.2)
    ctl = Safety()
    steps = [
        ("reset", 0., pd, Demand(1.80 * 1.2), False, False, False),
        ("operator_requests_lab", .20, pd, combined, True, False, True),
        ("scope_gen_charge_lab", .21, pd, combined, True, True, True),
        ("lab_terminal_connect", .52, pd, combined, True, True, True),
        ("unplug_pd", .65, battery, combined, True, True, True),
        ("shed_scope_gen_only", .66, battery, generator, True, True, True),
        ("restore_pd_requests_retained", .8, pd, combined, True, True, True),
        ("release_requests", .9, pd, combined, False, False, True),
        ("explicit_rearm", 1.12, pd, combined, True, False, True),
        ("restore_lab_run", 1.13, pd, combined, True, True, True),
        ("restore_lab_terminal", 1.44, pd, combined, True, True, True),
    ]
    trace = {}
    for label, time, src, load, req, out, permit in steps:
        budget = allocate(src, load)
        vin_lab = .95 * src.pd_v if budget.source == "pd" else budget.vsys_v
        # Upper rising corners of the near-DC source supervisors. Fast
        # handover, hold-up and propagation times remain outside this model.
        source_ok = budget.lab_w > 0 and vin_lab >= (4.74 if src.pd_v else 3.93)
        terminals = ctl.step(time, req=req, out=out, permit=permit,
                             source_ok=source_ok, p1_ok=True, p2_ok=True,
                             drive_ok=budget.system_ok)
        trace[label] = dict(t_s=time, vin_lab_v=vin_lab, lab_budget_ok=source_ok,
                            **asdict(budget), **terminals)
    assert trace["lab_terminal_connect"]["s2"]
    assert not trace["unplug_pd"]["system_ok"] and trace["unplug_pd"]["trip"]
    assert trace["shed_scope_gen_only"]["system_ok"]
    assert not trace["restore_pd_requests_retained"]["s2"]
    assert trace["restore_lab_terminal"]["s2"]
    return trace


def aux_screen():
    """AUX capacitor energy, steady pass window and fault-latch abstraction."""
    rows = []
    for raw_v, rise_s, capacitance in product((11.64, 12.4), (.001, .002, .004),
                                              (35e-6, 106e-6)):
        energy = .5 * capacitance * (raw_v**2 - 3.7**2)
        power = energy / (.78 * rise_s)
        budget = allocate(Source(pack_v=4.1), Demand(2.754 + power))
        rows.append(dict(raw_v=raw_v, cap_f=capacitance, ramp_s=rise_s,
                         capacitor_energy_j=energy, average_cap_power_vsys_w=power,
                         battery_admission=budget.system_ok))
    armed = False
    fault = False
    sequence = {}
    for name, enable, raw_v, amps in [
        ("off_diode_precharge", False, 3.7, 0.),
        ("enabled_under_uv", True, 9.9, 0.),
        ("aux_qualified", True, 12.4, .391),
        ("forward_overcurrent", True, 12.4, .7),
        ("load_clears_with_enable_held", True, 12.4, .1),
        ("user_releases_enable", False, 12.4, 0.),
        ("fresh_enable", True, 12.4, .1),
    ]:
        if not enable:
            fault = armed = False
        elif armed and amps > .431:
            fault = True
        armed = (enable and not fault and raw_v < 13.0
                 and raw_v >= (10.68 if armed else 11.35))
        sequence[name] = dict(raw_v=raw_v, load_a=amps, output_on=armed,
                              latched_overcurrent=fault,
                              aux_port_v=raw_v - amps * (.091 + .08) if armed else 0.)
    assert sequence["forward_overcurrent"]["latched_overcurrent"]
    assert not sequence["load_clears_with_enable_held"]["output_on"]
    assert sequence["fresh_enable"]["output_on"]
    return dict(raw_capacitor_sweep=rows, pass_window_and_latch=sequence)


def build_report(netlist, *, mezz_extra_5v_a=0.):
    topology = verify_netlist(netlist)
    scenarios = {}
    sources = {
        # Bus-powered, no explicit PD contract. Keep usb_default as the
        # conservative pre-configuration HS budget for existing report readers.
        "usb_default": Source(pd_v=5, pd_a=.100),
        "usb_default_superspeed_unconfigured": Source(pd_v=5, pd_a=.150),
        "usb_superspeed_configured_900ma": Source(pd_v=5, pd_a=.900),
        "pd_9v3a": Source(pd_v=9, pd_a=3),
        "pd_15v1p5a": Source(pd_v=15, pd_a=1.5),
        "pd_15v2a": Source(pd_v=15, pd_a=2),
        "pack_near_empty": Source(pack_v=3.5),
        "pack_full_budget": Source(pack_v=4.1),
        "power_lost": Source(),
    }
    for key, src in sources.items():
        scenarios[key] = {name: asdict(allocate(src, Demand(w * 1.2, 20., 4.2)))
                          for name, w in PROFILES.items() if name != "common_enable"}
        scenarios[key]["common_enable"] = asdict(allocate(src, Demand(15.77)))
    for name in ("usb_default", "usb_default_superspeed_unconfigured"):
        assert not any(state["system_ok"] for state in scenarios[name].values())
    assert scenarios["usb_superspeed_configured_900ma"]["mainboard"]["system_ok"]
    assert scenarios["pd_15v2a"]["common_enable"]["system_ok"]
    assert not scenarios["pd_15v1p5a"]["common_enable"]["system_ok"]
    assert scenarios["pack_full_budget"]["gen_square"]["system_ok"]
    assert not scenarios["pack_full_budget"]["scope_gen"]["system_ok"]
    assert not scenarios["pack_near_empty"]["gen_square"]["system_ok"]
    stage_w = {"raw_aux_charge_example": 7.00, "aux_turn_on": 8.97 - 2.754,
               "mezz_r822_evt": 4.1432 * 1.395 / .85}
    staged = {name: asdict(allocate(sources["pack_full_budget"], Demand(2.754 + w)))
              for name, w in stage_w.items()}
    startup = mezz_matrix()
    assert startup["production_nominal"]["stable"] == startup["production_nominal"]["cases"]
    assert startup["production_load_plus10"]["stable"] == 0
    assert startup["evt_20k_load_plus20"]["stable"] == startup["evt_20k_load_plus20"]["cases"]
    rails = spice("rail_start.cir",
                  ("aon_rise", "core_rise", "fpga_rise", "pp_disconnected", "pp_rise",
                   "core_brown", "rf_brown", "la_brown", "m33_brown", "rtc_brown"))
    assert rails["aon_rise"] < rails["core_rise"] < rails["fpga_rise"]
    assert rails["pp_disconnected"] < .1 and rails["pp_rise"] > .043
    assert max(rails[k] for k in ("core_brown", "rf_brown", "la_brown", "m33_brown")) < .1
    assert rails["rtc_brown"] == 3.
    split_lab_bias = topology["lab_split_bias"]
    parameters = {"r_gain_lower": 1e6 / (lab_voltage_division(split_lab_bias) - 11)}
    lab = spice("lab_electrical.cir", ("p2_cv", "p2_short", "p2_recover", "p2_peak",
                                      "adc_v", "adc_i", "cb_pulse", "cb_ref", "cb_trip"), parameters)
    assert 14.5 < lab["p2_cv"] <= lab["p2_peak"] <= 15.
    assert lab["p2_short"] < .1 and abs(lab["p2_recover"] - lab["p2_cv"]) < .01
    assert lab["cb_pulse"] < lab["cb_ref"] and .003 < lab["cb_trip"] < .0032
    shunt_a = lab["p2_cv"] / 15. + (lab["p2_cv"] - lab["adc_v"]) / 1e6
    model = pin_measurement(shunt_a, 0., lab["p2_cv"], "H", split_bias=split_lab_bias)
    assert abs(model["current_adc_v"] - lab["adc_i"]) < 1e-6
    assert abs(model["p2_adc_v"] - lab["adc_v"]) < 1e-5
    return dict(topology=topology, source_budgets=scenarios, staged_candidate=staged,
                mezz_start=startup, rail_ngspice=rails, usb_ready_candidate=usb_scenarios(),
                coincident_load_handover=startup_crossing(), generator_aux=aux_screen(),
                scope_evt_input=scope_supply_screen(topology["independent_enable"], topology["mezz_efuse"],
                                                   mezz_extra_5v_a),
                safety=interlock_scenarios(), lab_ngspice=lab,
                lab_input_corners=lab_input_corners() if split_lab_bias else None,
                lab_terminal_adc=[pin_measurement(i, p, p, mode, split_bias=split_lab_bias) for i, mode, p in product(
                    (0., .0003, .03, 2.7, -.03), ("H", "M", "L"), (-15., 0., 15.))],
                negative_p2=negative_p2_screen(),
                crowbar_bursts=crowbar_scenarios(),
                generator_permission=generator_permission_sequence())


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--netlist", type=Path,
                        default=ROOT / "build/fix-20261125-models/native/main.xml")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = build_report(args.netlist)
    result = json.dumps(report, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.write_text(result)
    else:
        print(result, end="")


if __name__ == "__main__":
    main()
