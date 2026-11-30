"""Prepare and check a TPS25751 profile using an official TI ACT Advanced export.

Binary firmware is exported by TI ACT after importing the resulting JSON.
"""

import argparse
import json
from pathlib import Path
from xml.etree import ElementTree

PROFILE_LENGTHS = {0x16: 11, 0x27: 14, 0x28: 17, 0x29: 4, 0x32: 63, 0x33: 53,
                   0x37: 24, 0x5C: 49, 0x77: 15, 0x78: 8}


def registers(document):
    if document['questionnaire']['device'] != 'TPS25751':
        raise ValueError('Expected an Advanced export for TPS25751')
    entries = document['configuration']['data']['selected_ace']
    result = {entry['register']: entry['data'] for entry in entries}
    if len(result) != len(entries) or any(len(result.get(k, [])) != n for k, n in PROFILE_LENGTHS.items()):
        raise ValueError('Unexpected or duplicate TPS25751 register layout')
    return result


def set_bits(data, lo, width, value):
    mask = ((1 << width) - 1) << lo
    if value < 0 or value >= 1 << width or mask.bit_length() > 8 * len(data):
        raise ValueError((lo, width, value))
    whole = int.from_bytes(data, 'little')
    data[:] = (whole & ~mask | value << lo).to_bytes(len(data), 'little')


def policy(reg, with_admission):
    # TRM SLVUCR8B register map. Voltage steps in PDOs are 50 mV, current 10 mA.
    def field(address, lo, width, value):
        set_bits(reg[address], lo, width, value)

    field(0x27, 8, 3, 1)    # PP1: source using the 5 V boost.
    field(0x27, 16, 3, 2)   # PP3: sink only.
    field(0x28, 0, 2, 0)    # Sink-only at boot, source after an explicit host transition.
    field(0x28, 10, 5, 0b01010)  # PD enabled, USB comm, no debug accessory, USB3 Gen1.
    field(0x29, 0, 2, 0)    # Default Rp, only one 1 A fixed source PDO.
    field(0x29, 5, 3, 0)    # No automatic power-role request or incoming swap to Source.
    field(0x29, 25, 7, 0)   # Disable BC1.2 legacy modes.

    field(0x32, 0, 3, 1)
    field(0x32, 8, 2, 0)    # Source PDO1 uses PP1, not PP3.
    field(0x32, 24, 20, (100 << 10) | 100)
    for slot in range(1, 7):
        field(0x32, 24 + slot * 32, 32, 0)

    sink = [(100, 300), (180, 222), (300, 150)] if with_admission else [
        (100, 300), (180, 222), (300, 133), (400, 100)]
    field(0x33, 0, 3, len(sink))
    for slot, (voltage, current) in enumerate(sink):
        field(0x33, 8 + slot * 32, 20, voltage << 10 | current)
    for slot in range(len(sink), 7):
        field(0x33, 8 + slot * 32, 32, 0)

    field(0x37, 1, 6, 0)    # Allow USB suspend, manual voltage/power, allow fallback.
    field(0x37, 12, 10, 300)
    field(0x37, 22, 10, 2)  # 0.50 W minimum, not the 60 W template requirement.
    field(0x37, 32, 10, 300 if with_admission else 400)
    field(0x37, 42, 10, 95)
    field(0x37, 52, 10, 2)
    field(0x37, 64, 1, 0)   # Disable PPS Sink.
    field(0x77, 104, 7, 5)  # Source PDP must match the only 5 V / 1 A PDO.
    field(0x78, 0, 24, 0x050505)  # Reported, present and maximum Source PDP once in Source.
    field(0x78, 31, 10, 0)       # Managed port with no guaranteed PDP independent of supplies.

    reg[0x5C][:] = [0] * len(reg[0x5C])
    field(0x5C, 0, 13, 15 if with_admission else 3)
    field(0x5C, 64, 13, 3)
    field(0x5C, 96, 13, 3)  # Open-drain SEL and OEn use the external pull-ups.
    field(0x5C, 256, 13, 2)
    field(0x5C, 288, 8, 3)  # Cable orientation, then inverted attach for OEn.
    field(0x5C, 296, 8, 1)
    if with_admission:
        # GPIO2/3 drive the asynchronous hardware authority clear.
        field(0x5C, 304, 8, 75)
        field(0x5C, 312, 8, 76)

    for irq in (1, 3, 12, 13, 23, 24):
        field(0x16, irq, 1, 1)


def verify_binary(reg, low_region, full_flash):
    low = low_region.read_bytes()
    if len(low) != 0x3800 or low[:4] != bytes.fromhex('0100e0ac'):
        raise ValueError('Unexpected TI ACT F809.11.66 Low Region format')
    for address in PROFILE_LENGTHS:
        record = bytes((0x0F, address, 0, len(reg[address]) - 1)) + bytes(reg[address])
        if low.count(record) != 1:
            raise ValueError(f'Low Region does not uniquely contain register {address:#04x}')
    if full_flash is not None:
        full = full_flash.read_bytes()
        pointers = [int.from_bytes(full[offset:offset + 4], 'little') for offset in (0x000, 0x400)]
        if (len(full) > 65536 or pointers != [0x800, 0x4400]
                or any(full[start:start + len(low)] != low for start in pointers)):
            raise ValueError('Full Flash must fit 64 KiB and reference both copies of the Low Region')


def verify_netlist(path, fixture, admission=False):
    tree = ElementTree.parse(path)
    nets = {(node.get('ref'), node.get('pin')): net.get('name')
            for net in tree.findall('nets/net') for node in net}
    values = {comp.get('ref'): comp.findtext('value') for comp in tree.findall('components/comp')}
    if not fixture and not admission and values.get('U605') == 'TVS1800DRVR':
        raise ValueError('The archived 20 V profile is incompatible with U605 TVS1800DRVR')
    if fixture:
        # The stand-alone fixture connects to a separate TPS25751D.
        # Its ADCIN straps and the external wiring are outside this netlist.
        expected_nets = {
            'PD_I2CT_LOCAL_SDA': 'J3404.1',
            'PD_I2CT_LOCAL_SCL': 'J3404.2',
            'PD_I2CT_LOCAL_IRQ_N': 'J3404.3',
            'PD_I2CC_SDA': 'J3404.4 U3402.5',
            'PD_I2CC_SCL': 'J3404.5 U3402.6',
            'PD_ATTACHED_AS_SINK': 'J3404.6 U3406.3',
            'PD_NEGOTIATING': 'J3404.7 U3405.2',
            '/PD_NOT_NEGOTIATING': 'U3405.4 U3406.6',
            '/PD_SINK_WATCHDOG': 'U3406.1',
            '/PD_EFUSE_EN': 'U3406.4 U3403.1',
            'PD_PPHV': 'J3403.1 U3403.5',
            'PD_LDO_3V3': 'J3403.2 U3402.8',
            'PD_SINK': 'U3403.6 J3405.1',
            'GND': 'U3402.1 U3402.2 U3402.3 U3402.4',
        }
        expected_values = {
            'U3402': 'CAT24C512WI-GT3', 'U3403': 'TPS259470LRPWR',
            'U3405': 'SN74LVC1G14DBVR', 'U3406': 'SN74LVC1G11DBVR',
        }
    else:
        # Event 3 is LOW for CC1 and HIGH for CC2 (TRM table 5-6).
        # HD3SS3212 selects B for LOW, C for HIGH. Event 1 is inverted
        # for active-low OEn. The pullups hold the mux off before APP.
        expected_nets = {
            '/USB-C PD/PD_SS_SEL': 'U601.5 U602.9 R607.2',
            '/USB-C PD/PD_SS_OEN': 'U601.6 U602.2 R608.2',
            '/USB-C PD/USB_CC1': 'J601.A5 U601.28',
            '/USB-C PD/USB_CC2': 'J601.B5 U601.29',
            '/USB-C PD/USB_SSTX1_P': 'J601.A2 U602.19',
            '/USB-C PD/USB_SSTX1_N': 'J601.A3 U602.18',
            '/USB-C PD/USB_SSRX1_P': 'J601.B11 U602.17',
            '/USB-C PD/USB_SSRX1_N': 'J601.B10 U602.16',
            '/USB-C PD/USB_SSTX2_P': 'J601.B2 U602.15',
            '/USB-C PD/USB_SSTX2_N': 'J601.B3 U602.14',
            '/USB-C PD/USB_SSRX2_P': 'J601.A11 U602.13',
            '/USB-C PD/USB_SSRX2_N': 'J601.A10 U602.12',
            '/USB-C PD/PD_LDO_3V3': 'U601.1 U601.3 R601.1',
            '/USB-C PD/PD_ADCIN1': 'U601.2 R601.2 R602.1',
            'USB2_P': 'J601.A6 J601.B6 U1.120',
            'USB2_N': 'J601.A7 J601.B7 U1.121',
            'USB3_RX_P': 'U602.7 U1.127',
            'USB3_RX_N': 'U602.8 U1.126',
            '/USB-C PD/SS_A0_P': 'U602.3 C609.2',
            '/USB-C PD/SS_A0_N': 'U602.4 C610.2',
            'USB3_TX_P': 'C609.1 U1.124',
            'USB3_TX_N': 'C610.1 U1.123',
            '3V3_AON': 'R607.1 R608.1 U602.6',
            'GND': 'R602.2 U601.7 U601.19 U601.13 U601.26 U601.27 U601.36 U601.37',
        }
        expected_values = {
            'U601': 'TPS25751DREFR', 'U602': 'HD3SS3212IRKSR',
            'R601': '20k 1% 0402', 'R602': '1k 1% 0402',
            'R607': '20k 1% 0402', 'R608': '20k 1% 0402',
        }
        if admission:
            if 'U607' in values:
                expected_nets.update({
                    '/USB-C PD/USB_CC1': 'J601.A5 U607.4 U607.7',
                    '/USB-C PD/USB_CC2': 'J601.B5 U607.5 U607.6',
                    '/USB-C PD/PD_CC1_PROT': 'U607.12 U601.28 C605.1',
                    '/USB-C PD/PD_CC2_PROT': 'U607.11 U601.29 C606.1',
                    '/USB-C PD/PD_CC_VBIAS': 'U607.3 C614.1',
                })
                expected_values['U607'] = 'TPD6S300ARUKR'
            del expected_nets['/USB-C PD/PD_LDO_3V3']
            expected_nets.update({
                'GND': 'R602.2 U601.13 U601.26 U601.27 U601.36 U601.37 '
                       'U3402.1 U3402.2 U3402.3 U3402.4 U3408.1',
                'PD_LDO_3V3': 'U601.1 U601.3 R601.1 U3401.4 U3402.8',
                'PD_I2CC_SDA': 'U601.16 R603.2 U3402.5',
                'PD_I2CC_SCL': 'U601.17 R604.2 U3402.6',
                'PD_I2CT_LOCAL_SDA': 'U601.8 U3401.1 U3408.2',
                'PD_I2CT_LOCAL_SCL': 'U601.9 U3401.20 U3408.5',
                'PD_I2CT_LOCAL_IRQ_N': 'U601.10 U3401.7 U3408.11',
                'I2C_SYS_SDA': 'U1.119 U3408.4',
                'I2C_SYS_SCL': 'U1.118 U3408.7',
                'PD_INT_N': 'U1.103 U3408.9',
                'PD_ATTACHED_AS_SINK': 'U601.7 U3401.13 U3406.3',
                'PD_NEGOTIATING': 'U601.19 U3401.14 U3405.2',
                'USB_VBUS_RAW': 'U601.23 U601.32 U605.4 U605.5 U605.6',
                'PD_PPHV': 'U601.20 U3403.5 C3416.1 R3422.1 R818.1',
                'PD_SINK': 'U3403.6 U701.2 U1401.6 R820.1',
                'BQ_ILIM': 'Q3401.3 U701.17',
                '/USB-C Sink admission/PD_NOT_NEGOTIATING': 'U3405.4 U3406.6',
                '/USB-C Sink admission/WATCHDOG_CLEAR_N': 'U3406.4 U3404.3',
                '/USB-C Sink admission/PD_SINK_QUALIFIED': 'U3401.9 U3406.1',
                '/USB-C Sink admission/PD_SINK_HEARTBEAT': 'U3401.8 U3404.2',
                '/USB-C Sink admission/EFUSE_REQUEST': 'U3404.5 R3419.1',
                '/USB-C Sink admission/PD_EFUSE_EN': 'R3419.2 U3403.1 U3409.1 U3410.1',
                '/USB-C Sink admission/BQ_ILIM_CLAMP': 'U3410.4 Q3401.1',
            })
            expected_values.update({
                'R601': '8.66k 0.1% 0603', 'R602': '10k 1% 0402',
                'U3401': 'STM32C011F4P6', 'U3402': 'CAT24C512WI-GT3',
                'U3403': 'TPS259470LRPWR', 'U3404': 'SN74LVC1G123DCTR',
                'U3408': 'TMUX1574PWR',
                'U605': 'TVS1800DRVR',
            })
            expected_nets['GND'] += ' U605.1 U605.2 U605.3 U605.7'
            if 'U3416' in values:
                expected_nets['/USB-C Sink admission/PD_EFUSE_EN'] = 'R3419.2 U3403.1 U3409.1 U3416.2'
                expected_nets['/USB-C Sink admission/PD_EFUSE_EN_BUF'] = 'U3416.4 U3410.1'
                expected_nets['PD_LDO_3V3'] += ' U3416.5 C3425.1'
                expected_nets['GND'] += ' U3416.3 C3425.2'
                expected_values.update(R3419='10.2k 1%', U3416='SN74LVC1G17DBVR')
            if 'U607' in values:
                expected_nets['PD_LDO_3V3'] += ' U607.10 C613.1'
                expected_nets['GND'] += ' U607.8 U607.13 U607.16 U607.17 U607.18 U607.19 U607.20 U607.21'
            if 'U3414' in values:
                expected_nets['PD_I2CT_LOCAL_IRQ_N'] = 'U601.10 U3401.7 R3403.2 U3414.2'
                expected_nets['PD_INT_N'] = 'U1.103 R606.2 U3414.4'
                expected_nets['PD_LDO_3V3'] += ' R3403.1 U3414.5'
                expected_values['U3414'] = 'SN74LVC1G07DBVR'
            if 'U3415' in values:
                expected_nets['PD_I2CT_LOCAL_IRQ_N'] = 'U601.10 U3401.7 R3403.2 U3415.2'
                expected_nets['/USB-C Sink admission/PD_IRQ_BUFFERED'] = 'U3415.4 U3414.2'
                expected_nets['PD_LDO_3V3'] += ' U3415.5'
                expected_values['U3415'] = 'SN74LVC1G17DBVR'
    for net, pins in expected_nets.items():
        for node in pins.split():
            ref, pin = node.split('.')
            actual = nets.get((ref, pin))
            if actual != net:
                raise ValueError(f'{node}: expected net {net}, found {actual}')
    for ref, value in expected_values.items():
        if values.get(ref) != value:
            raise ValueError(f'{ref}: expected value {value}, found {values.get(ref)}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('output', type=Path, nargs='?')
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument('--fixture', action='store_true', help='Separate USB-C sink fixture')
    profile.add_argument('--admission', action='store_true', help='Mainboard with sink admission')
    profile.add_argument('--legacy-20v', action='store_true',
                         help='Inspect the archived 20 V profile for older hardware')
    parser.add_argument('--low-region', type=Path)
    parser.add_argument('--full-flash', type=Path)
    parser.add_argument('--netlist', type=Path, help='Native KiCad XML with component values and nets')
    args = parser.parse_args()
    if args.output and args.netlist:
        parser.error('--netlist validates an ACT export without an output argument')
    document = json.loads(args.input.read_text())
    reg = registers(document)
    previous = {key: value.copy() for key, value in reg.items()}
    admission = not (args.fixture or args.legacy_20v)
    policy(reg, args.fixture or admission)
    if args.output is None:
        if reg != previous:
            raise SystemExit('Export differs from the requested policy at ' +
                             ', '.join(hex(key) for key in reg if reg[key] != previous[key]))
        if args.full_flash and not args.low_region:
            parser.error('--full-flash requires --low-region')
        if args.low_region:
            verify_binary(reg, args.low_region, args.full_flash)
        if args.netlist:
            verify_netlist(args.netlist, args.fixture, admission)
            print('Native KiCad connectivity confirmed for the requested profile')
        print('TI ACT JSON policy and supplied BIN artifacts confirmed')
    else:
        args.output.write_text(json.dumps(document, indent=2) + '\n')


if __name__ == '__main__':
    main()
