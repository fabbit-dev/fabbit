"""Audit fitted direct SYS/ANA I2C targets for address conflicts on the DMM control bus."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from netlist import Netlist


def verify(main, analog):
    targets = {}
    devices = {}

    def add(board, bus, ref, address, source, scl, sda, *, connection=None):
        connection = connection or ref
        board.require_pin(f'{connection}.{scl}', bus + '_SCL')
        board.require_pin(f'{connection}.{sda}', bus + '_SDA')
        if board.parts[ref].dnp:
            raise ValueError(f'{ref} is not fitted')
        key = f'0x{address:02x}'
        if key in targets:
            raise ValueError(f'{ref} and {targets[key]["ref"]} can both acknowledge {key}')
        devices.setdefault((board, bus), set()).add(connection)
        targets[key] = dict(ref=ref, mpn=board.parts[ref].mpn, basis=source)

    def strapped(board, ref, pins, supply):
        value = 0
        for bit, pin in enumerate(pins):
            net = board.pins[f'{ref}.{pin}']
            if net not in ('GND', supply):
                raise ValueError(f'{ref}.{pin} address strap on {net}')
            value |= (net == supply) << bit
        return value

    sys_bus, ana_bus = 'I2C_SYS', 'ANA_I2C'
    for ref, board, bus, rail in (
            ('U901', main, sys_bus, '3V3_AON'), ('U902', main, sys_bus, '3V3_AON'),
            ('U904', main, sys_bus, '3V3_AON'), ('U301', analog, ana_bus, 'MEZZ_3V3')):
        addr = 0x20 + strapped(board, ref, (21, 2, 3), rail)
        add(board, bus, ref, addr, 'A0/A1/A2', 22, 23)
    if 'U1012' in analog.parts:
        addr = 0x20 + strapped(analog, 'U1012', (1, 2, 3), 'MEZZ_3V3')
        add(analog, ana_bus, 'U1012', addr, 'A0/A1/A2', 14, 15)
        if addr != 0x22:
            raise ValueError(f'DMM selector moved from 0x22 to {addr:#04x}')
    if 'U1019' in analog.parts and analog.parts['U1019'].mpn == 'ADC121C021CIMM/NOPB':
        # SNAS415F Table 1. Ground both tri-level address pins for 0x55.
        analog.require_pin('U1019.3', 'GND')
        analog.require_pin('U1019.6', 'GND')
        analog.require_pin('U1019.5', 'MEZZ_3V3')
        add(analog, ana_bus, 'U1019', 0x55, 'ADR0=ADR1=GND', 1, 8)
    addr = 0x50 + strapped(analog, 'U202', (1, 2, 3), 'MEZZ_3V3')
    add(analog, ana_bus, 'U202', addr, 'A0/A1/A2', 6, 5)
    main.require_pin('U502.12', '3V3_AON')
    add(main, sys_bus, 'U502', 0x6a + strapped(main, 'U502', (1,), '3V3_AON'), 'SA0', 13, 14)
    for pin in ('U1901.1','U1901.2','U501.5','U501.6','U501.7'):
        main.require_pin(pin, 'GND')
    main.require_pin('U601.3', main.pins['U601.1'])
    for pin, net in [('R601.1', main.pins['U601.1']), ('R601.2', main.pins['U601.2']),
                     ('R602.1', main.pins['U601.2']), ('R602.2', 'GND')]:
        main.require_pin(pin, net)
    top, bottom = main.resistor('R601'), main.resistor('R602')
    isolated = 'U3408' in main.parts
    strap_min, strap_max = (.3672, .7064) if isolated else (.0229, .0722)
    for corner in (-.01, .01):
        lo, hi = bottom * (1 + corner), top * (1 - corner)
        if not strap_min <= lo / (hi + lo) <= strap_max:
            raise ValueError('PD ADCIN1 out of address-strap window')
    if isolated:
        bridge = {
            'U601.9': 'PD_I2CT_LOCAL_SCL', 'U3408.5': 'PD_I2CT_LOCAL_SCL',
            'U601.8': 'PD_I2CT_LOCAL_SDA', 'U3408.2': 'PD_I2CT_LOCAL_SDA',
            'U601.10': 'PD_I2CT_LOCAL_IRQ_N', 'U3408.1': 'GND', 'U3408.16': '3V3_AON',
        }
        if 'U3414' in main.parts:
            irq_input = ('/USB-C Sink admission/PD_IRQ_BUFFERED'
                         if 'U3415' in main.parts else 'PD_I2CT_LOCAL_IRQ_N')
            bridge.update({'U3414.2': irq_input, 'U3414.4': 'PD_INT_N',
                           'U3414.5': 'PD_LDO_3V3', 'R3403.1': 'PD_LDO_3V3',
                           'R3403.2': 'PD_I2CT_LOCAL_IRQ_N', 'U1.103': 'PD_INT_N'})
            if 'U3415' in main.parts:
                bridge.update({'U3415.2': 'PD_I2CT_LOCAL_IRQ_N', 'U3415.4': irq_input,
                               'U3415.5': 'PD_LDO_3V3'})
        else:
            bridge.update({'U3408.11': 'PD_I2CT_LOCAL_IRQ_N', 'U3408.9': 'PD_INT_N'})
        for pin, net in bridge.items():
            main.require_pin(pin, net)
        add(main, sys_bus, 'U601', 0x23, 'ADCIN1/2 codes 5/7 via enabled U3408', 7, 4,
            connection='U3408')
    else:
        add(main, sys_bus, 'U601', 0x23, 'ADCIN1/2 codes 1/7', 9, 8)
    if 'U2906' in main.parts:
        add(main, sys_bus, 'U2906', 0x41, 'TCA9536 fixed address', 6, 7)
    if 'U3412' in main.parts:
        if main.parts['U3412'].mpn != "TCA9534APWR":
            raise ValueError('Uncharacterized PD bus-grant expander')
        addr = 0x38 + strapped(main, 'U3412', (1, 2, 3), '3V3_AON')
        if addr != 0x39:
            raise ValueError(f'PD bus-grant address differs from firmware: {addr:#04x}')
        add(main, sys_bus, 'U3412', addr, 'TCA9534A A0/A1/A2', 14, 15)
    for ref, addr, basis, scl, sda in (
            ('U1901', 0x40, 'A1=A0=GND', 5, 4), ('U501', 0x48, 'A2=A1=A0=GND', 2, 1),
            ('U701', 0x6b, 'fixed', 14, 15), ('U1203', 0x5a, 'fixed', 2, 3),
            ('U1619', 0x60, 'assumed EEPROM address bits 000', 2, 3),
            ('U903', 0x30, 'reserved by firmware contract', 12, 11)):
        add(main, sys_bus, ref, addr, basis, scl, sda)
    buses = [(main, sys_bus, {'U1'}), (analog, ana_bus, {'U201'})]
    links = ('R1406', 'R1407')
    fitted_links = [ref in analog.parts and not analog.parts[ref].dnp for ref in links]
    if any(fitted_links) and not all(fitted_links):
        raise ValueError('Only one of the scope I2C links is populated')
    if all(fitted_links):
        control_bus = '/Scope input buffers, EVT/CH_CTL'
        for ref, line in zip(links, ('_SCL', '_SDA')):
            analog.require_pin(ref + '.1', ana_bus + line)
            analog.require_pin(ref + '.2', control_bus + line)
            if analog.resistor(ref) != 0:
                raise ValueError(f'{ref} must be a fitted link')
        addr = 0x38 + strapped(analog, 'U1403', (1, 2, 3), 'CH_CTL_3V3')
        add(analog, control_bus, 'U1403', addr, 'TCA9534A A0/A1/A2', 14, 15)
        analog.require_pin('U1405.5', 'CH_CTL_3V3')
        addr = 0x48 + strapped(analog, 'U1405', (7,), 'CH_CTL_3V3')
        add(analog, control_bus, 'U1405', addr, 'DAC60502 A0 strap', 6, 8)
        buses.append((analog, control_bus, set()))
    for board, bus, non_targets in buses:
        for suffix in ('_SCL', '_SDA'):
            fitted = {pin.split('.')[0] for pin in board.nets[bus + suffix]
                      if pin.startswith('U') and not board.parts[pin.split('.')[0]].dnp}
            if fitted != devices[board, bus] | non_targets:
                raise ValueError(f'Unexpected device set on {bus}{suffix}: {fitted ^ (devices[board, bus] | non_targets)}')
    return dict(addresses=dict(sorted(targets.items())), count=len(targets),
                scope='Direct fitted ICs on SYS plus the buffered ANA segment. '
                      'Programmed addresses require readback on the assembled device.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('main', type=Path)
    parser.add_argument('analog', type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(Netlist(args.main), Netlist(args.analog)), indent=2))
