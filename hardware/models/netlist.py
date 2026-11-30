"""Read the native KiCad XML BOM/netlist and audit connections between sheets."""

import csv
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET


@dataclass(frozen=True)
class Part:
    ref: str
    sheet: str
    value: str
    mpn: str
    dnp: bool


class Netlist:
    def __init__(self, path):
        xml = ET.parse(path)
        self.sheets = tuple(sheet.attrib['name'] for sheet in xml.findall('design/sheet'))
        self.parts = {
            part.attrib['ref']: Part(part.attrib['ref'], part.find('sheetpath').attrib['names'],
                                     part.findtext('value', ''), part.findtext("fields/field[@name='MPN']", ''),
                                     part.find("property[@name='dnp']") is not None)
            for part in xml.findall('components/comp')
        }
        self.nets = {
            network.attrib['name']: tuple(
                f"{node.attrib['ref']}.{node.attrib['pin']}" for node in network.findall('node'))
            for network in xml.findall('nets/net')
        }
        self.pins = {pin: network for network, nodes in self.nets.items() for pin in nodes}
        if not self.parts or not self.sheets or len(self.pins) != sum(map(len, self.nets.values())):
            raise ValueError(f'Invalid, empty or duplicated native netlist {path}')

    def require_pin(self, pin, network):
        if self.pins.get(pin) != network:
            raise ValueError(f'{pin}: expected {network!r}, found {self.pins.get(pin)!r}')

    def resistor(self, reference):
        """Return ohms from a Fabbit value field (e.g. 1.74k or 33R)."""
        token = self.parts[reference].value.split()[0]
        match = re.fullmatch(r'(\d+(?:\.\d+)?)([RrKkMmGg]?)(\d*)', token)
        if not match:
            raise ValueError(f'{reference}: unsupported resistance token {token!r}')
        number, scale, fraction = match.groups()
        magnitude = float(number + ('.' + fraction if fraction else ''))
        factor = {'': 1, 'R': 1, 'r': 1, 'K': 1e3, 'k': 1e3,
                  'M': 1e6, 'm': 1e-3, 'G': 1e9, 'g': 1e9}
        return magnitude * factor[scale]

    def links(self):
        for network, pins in self.nets.items():
            grouped = defaultdict(list)
            for pin in pins:
                part = self.parts[pin.rsplit('.', 1)[0]]
                grouped[part.sheet].append({'pin': pin, 'dnp': part.dnp})
            yield network, dict(grouped)


def contact_group(network):
    if network == 'GND':
        return 'return'
    if network in {'MEZZ_VSYS', 'MEZZ_3V3', 'GEN_12V_AUX'}:
        return 'supply'
    if network.startswith('HM_'):
        return 'lvds'
    if network.startswith('DAC_'):
        return 'dac'
    if network.startswith('I2C_'):
        return 'i2c'
    if network.startswith('ANA_') or network == 'ADS1220_DRDY_N':
        return 'spi'
    if network == 'REF_25M_MEZZ':
        return 'reference_clock'
    return 'status_and_enable'


def connector(main, analog):
    """Validate the physical contact map against the reviewed cross-board contract."""
    result = []
    table = Path(__file__).with_name('connector.csv')
    fast_contact = main.pins.get('J1801.77') == 'DMM_FAST_CONT_N'
    with table.open(newline='') as source:
        for row in csv.DictReader(source):
            number = int(row['pin'])
            main_pin, analog_pin = f'J1801.{number}', f'J101.{number}'
            if fast_contact and number == 77:
                row['J1801'] = row['J101'] = 'DMM_FAST_CONT_N'
            main.require_pin(main_pin, row['J1801'])
            analog.require_pin(analog_pin, row['J101'])
            result.append({'number': number, 'group': contact_group(row['J1801']),
                           'main': row['J1801'], 'analog': row['J101'],
                           'main_pins': main.nets[row['J1801']], 'analog_pins': analog.nets[row['J101']]})
    if [contact['number'] for contact in result] != list(range(1, 81)):
        raise ValueError('The connector contract must list exactly contacts 1–80 in order')
    differential = defaultdict(list)
    for contact in result:
        if contact['group'] == 'lvds':
            signal, polarity = contact['main'].rsplit('_', 1)
            differential[signal].append(polarity)
    if len(differential) != 10 or any(sorted(p) != ['N', 'P'] for p in differential.values()):
        raise ValueError('Unexpected LVDS pair count or polarity')
    if fast_contact:
        main.require_pin('R2906.1', '3V3_AON')
        main.require_pin('R2906.2', 'DMM_FAST_CONT_N')
        main.require_pin('R2913.1', 'DMM_FAST_CONT_N')
        main.require_pin('R2913.2', '/Power supervision/DMM_FAST_CONT_RD')
        main.require_pin('U2906.3', '/Power supervision/DMM_FAST_CONT_RD')
        if (main.resistor('R2906'), main.resistor('R2913')) != (10000, 1000):
            raise ValueError('Fast Kelvin bridge pull-up and series resistance changed')
        if 'U1023' in analog.parts:
            from analog.kelvin_fast_host import check_receiver
            check_receiver(analog)
        else:
            analog.require_pin('J1001.9', 'DMM_FAST_CONT_N')
        for contact in (58, 59, 62, 78):
            main.require_pin(f'J1801.{contact}', 'GND')
            analog.require_pin(f'J101.{contact}', 'GND')
    return result
