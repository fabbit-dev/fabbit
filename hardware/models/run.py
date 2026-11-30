"""Run and archive the electrical, mathematical and joint Fabbit Rev. A models."""

import argparse
import csv
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from shutil import which
from subprocess import run as run_process
from sys import executable as python

from analog.audio_sd import evaluate as audio_sd_window
from analog.kelvin_loaded import positive_regulator, simulate as simulate_kelvin_load, supply_screen
from analog.run import Report, circuit_cases, functional
from analog.scope_netlist import check_working_netlist
from analog.dmm_selector import run_dmm_selector
from backplane import i2c, i2c_standard_envelope, logic_contacts, lvds, power_contacts
from closure.generator.fault_timing import screen as sma_fault_timing_screen
from closure.kelvin import fast_continuity, high_resistance_bounds
from closure.pd.cold_attach import screen as usb_cold_attach_screen
from closure.pd.model import ilim_screen
from closure.power.generator_negative import screen as generator_negative_screen
from closure.power.generator_raw import screen as generator_raw_screen
from closure.power.module_analog_5v import screen as module_analog_5v_screen
from digital.dmm_i2c import verify as verify_i2c_addresses
from digital.run import evaluate
import joint
from netlist import Netlist, connector
from power.power_model import Demand, Source, allocate, build_report
from power.mezz_efuse import screen as mezz_efuse_screen

ROOT = Path(__file__).resolve().parents[2]
WORKING_MAIN = ROOT / 'hardware/mainboard/output/bom/bom.xml'
WORKING_ANALOG = ROOT / 'hardware/analog-module/fabbit_analog/output/bom/bom.xml'
WORKING_KELVIN = ROOT / 'hardware/analog-module/dmm-kelvin/output/bom/bom.xml'
INTEGRATION = {'/', '/Mezzanine/'}
POWER = {'/AON converter draft/', '/Charger and battery/', '/Core converter draft/',
         '/Generator AUX supply/', '/Lab PSU power/', '/Lab measurement/', '/MEZZ preregulator/',
         '/Power rails/', '/Safety envelope/', '/Safety: crowbar and generator/', '/USB-C PD/'}
POWER_INTERLOCKS = {'/MEZZ power control/', '/PP5V monitor/'}
POWER_SUPERVISION = {'U2902': '/Power supervision/', 'U3005': '/PD Sink loss/',
                     'K3201': '/P2 isolation/', 'U3403': '/USB-C Sink admission/'}
DIGITAL = {'/ADC monitor/', '/FPGA module/', '/LA comparator guards/', '/LA input protection/',
           '/LA port A/', '/LA port B and MIPI20/', '/Peripherals/', '/Port B regulator/',
           '/Radio and storage/', '/Sensors/', '/Supervisor MCU/', '/Supervisor memory/', '/UI input/', '/Video/'}
ANALOG = {'/', '/ADC startup/', '/Analog signal relays/', '/Generator +/-9 V/', '/Generator DAC/',
          '/Generator SMA precheck and DAC interlock/', '/Generator driver/', '/Generator output interface/',
          '/Generator reconstruction/', '/Mainboard interface/', '/Module control/', '/Module power/',
          '/Multimeter voltage and high R/', '/Oscilloscope ADC/', '/Oscilloscope passive inputs/',
          '/Oscilloscope sample clock/', '/Relay bridge drivers/', '/Relay control/',
          '/Scope FDA and ADC isolation EVT/', '/Scope input and clock support/', '/Scope input buffers, EVT/'}


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n')


def combine_topology(main, analog, contacts, directory):
    power_interlocks = POWER_INTERLOCKS if 'U2801' in main.parts else set()
    power_supervision = {sheet for ref, sheet in POWER_SUPERVISION.items() if ref in main.parts}
    analog_model = ANALOG | ({'/Generator switch supply/'} if 'U3104' in analog.parts else set())
    if 'U1590' in analog.parts:
        analog_model.add('/Scope ADC feedback/')
    package = {name: owner for group, owner in ((POWER | power_interlocks | power_supervision, 'power'), (DIGITAL, 'digital'),
                                                (INTEGRATION, 'integration')) for name in group}
    if set(main.sheets) != package.keys() or set(analog.sheets) != analog_model:
        raise ValueError('Schematic hierarchy changed; update the explicit coverage map')
    inventory = []
    counts = {}
    with (directory / 'sheet-links.csv').open('w', newline='') as stream:
        edges = csv.writer(stream)
        edges.writerow(('board', 'net', 'sheet', 'fitted_pins', 'dnp_pins'))
        for name, board in (('main', main), ('analog', analog)):
            parts = Counter(part.sheet for part in board.parts.values())
            incident = Counter()
            intersheet = 0
            for network, links in board.links():
                intersheet += len(links) > 1
                for sheet, pins in links.items():
                    incident[sheet] += 1
                    edges.writerow((name, network, sheet,
                                    ' '.join(p['pin'] for p in pins if not p['dnp']),
                                    ' '.join(p['pin'] for p in pins if p['dnp'])))
            for sheet in board.sheets:
                inventory.append({'board': name, 'sheet': sheet, 'parts': parts[sheet],
                                  'incident_nets': incident[sheet],
                                  'model': package[sheet] if name == 'main' else 'analog'})
            counts[name] = {'sheets': len(board.sheets), 'parts': len(board.parts), 'nets': len(board.nets),
                            'pins': len(board.pins), 'intersheet_nets': intersheet,
                            'dnp': sum(part.dnp for part in board.parts.values())}
    write_json(directory / 'coverage.json', inventory)
    write_json(directory / 'contacts.json', contacts)
    # Only connector contacts join schematic networks across boards. In
    # particular the seated presence line joins GND without collapsing rails.
    links = defaultdict(set)
    for contact in contacts:
        left, right = ('main', contact['main']), ('analog', contact['analog'])
        links[left].add(right)
        links[right].add(left)
    pending = {('main', n) for n in main.nets} | {('analog', n) for n in analog.nets}
    groups = []
    for start in sorted(pending):
        if start not in pending:
            continue
        stack, members = [start], []
        while stack:
            item = stack.pop()
            if item in pending:
                pending.remove(item)
                members.append(item)
                stack.extend(links[item])
        groups.append(sorted(members))
    joined = [group for group in groups if len(group) > 1]
    if any(len({network for _, network in group}) > 1 and
           {network for _, network in group} != {'GND', 'MEZZ_PRESENT_N'} for group in joined):
        raise AssertionError('Unexpected distinct net names joined through physical contacts')
    write_json(directory / 'assembled-nets.json', groups)
    counts['assembled'] = {'nets': len(groups), 'cross_board_groups': len(joined)}
    return counts


def analog_suite(executable, directory, analog_path, measurement_paths=None, selector=None, kelvin_fast=None,
                 generator_calibration=None, clamp_population=None):
    if measurement_paths is None:
        measurement_paths = check_working_netlist(analog_path)
    report = Report(scope_revision=measurement_paths['scope_revision'],
                    gain_monitor=measurement_paths.get('gain_monitor', False),
                    sma_clamp_pf=clamp_population['screen_pf'] if clamp_population else 12.)
    report.add_working_netlist(measurement_paths)
    if selector and selector['revision'] != 'legacy':
        for label, passed in selector['checks'].items():
            report.add('dmm_selector_' + label, passed, {})
        for label, unresolved in selector['open'].items():
            if unresolved:
                report.add('dmm_selector_' + label, False, {}, known_open=True)
    if kelvin_fast:
        report.add('kelvin_fast_analog_bounce_and_host_budget',
                   kelvin_fast['margin_from_first_contact_to_5_ms_with_450_us_host'] > 0, kelvin_fast)
    if generator_calibration:
        report.add('sma_100khz_native_calibration_window',
                   generator_calibration['calibration_corners_passed'] == 24, generator_calibration)
        report.add('sma_100khz_switch_ron_and_calibration_measurement', False,
                   generator_calibration, known_open=True)
    if not measurement_paths['errors']:
        decks = directory / 'analog-spice'
        decks.mkdir(exist_ok=True)
        functional(report)
        circuit_cases(report, executable, decks)
    return report.json()


def connector_mutations(main, analog):
    injected = [
        (main, 'J1801.70', 'MEZZ_VSYS'), (analog, 'J101.76', 'GEN_EN'),
        (analog, 'J101.9', 'HM_D1A_P'), (main, 'J1801.71', 'I2C_SYS_SDA'),
        (analog, 'J101.69', 'MEZZ_3V3'), (main, 'J1801.37', 'DAC_D1'),
    ]
    rejected = []
    for board, pin, incorrect in injected:
        original = board.pins[pin]
        try:
            board.pins[pin] = incorrect
            connector(main, analog)
        except ValueError as error:
            if not str(error).startswith(pin + ':'):
                raise
            rejected.append(pin)
        finally:
            board.pins[pin] = original
    if len(rejected) != len(injected):
        raise AssertionError(f'Missed connector mutations: {rejected}')
    return rejected


def verify_revised_sma_reset(netlist):
    clear = '/Generator SMA precheck and DAC interlock/DAC_ARM_CLEAR_N'
    expected = {'U811.1': 'GEN_SMA_PRECHECK_OK', 'U811.2': 'GND', 'U811.3': 'GEN_RAILS_OK',
                'U811.4': clear, 'U811.5': '3V1_DAC', 'U811.6': 'GEN_EN', 'U810.6': clear,
                'U803.1': 'GEN_EN', 'U1709.6': 'GEN_DAC_ARM_OK'}
    if netlist.parts['U811'].mpn != 'SN74LVC1G11DBVR':
        raise ValueError('SMA reset gate must be the three-input SN74LVC1G11DBVR')
    for pin, net in expected.items():
        netlist.require_pin(pin, net)
    return len(expected)


def generator_population(netlist):
    gain = {netlist.resistor(ref) for ref in ('R1704', 'R1705', 'R1706')}
    window = {netlist.resistor(ref) for ref in ('R1735', 'R1744', 'R1753', 'R1762')}
    if (gain, window) == ({133.}, {42_200.}):
        return '133_ohm_42p2k'
    if (gain, window) == ({133.}, {45_300.}):
        return '133_ohm_45p3k'
    if (gain, window) == ({154.}, {49_900.}):
        return '154_ohm_49p9k'
    raise ValueError(f'Unrecognized generator gain/window population: {gain}, {window}')


def sma_clamp_population(analog):
    if 'D1701' not in analog.parts:
        return None
    upper = ('D1701', 'D1702', 'D1703')
    lower = ('D1705', 'D1706', 'D1707')
    mpn = analog.parts[upper[0]].mpn
    if mpn == 'BAT54SWF':
        refs = upper
        screen_pf = 12.
    elif mpn == 'BAT165A-QX':
        refs = upper + lower
        screen_pf = 31.7
    else:
        raise ValueError(f'Uncharacterized SMA clamp population {mpn}')
    if any(ref not in analog.parts or analog.parts[ref].mpn != mpn or analog.parts[ref].dnp for ref in refs):
        raise ValueError('SMA clamp population is incomplete or mixed')
    for index, (high, low) in enumerate(zip(upper, lower), 1):
        drain = f'/Generator driver/SW_D{index}'
        if mpn == 'BAT54SWF':
            expected = {f'{high}.1': 'GEN_DRV_N9', f'{high}.2': 'GEN_DRV_P9', f'{high}.3': drain}
        else:
            expected = {f'{high}.1': 'GEN_DRV_P9', f'{high}.2': drain,
                        f'{low}.1': drain, f'{low}.2': 'GEN_DRV_N9'}
        for pin, net in expected.items():
            analog.require_pin(pin, net)
    return {'mpn': mpn, 'screen_pf': screen_pf, 'refs': refs,
            'scope': 'Small-signal diode pair and board capacitance estimate per branch'}


def generator_acceptance(analog_path, population, out):
    if population != '133_ohm_42p2k':
        return None
    script = ROOT / 'hardware/models/schematic-finish/lf.py'
    result = run_process([python, str(script), '--native', str(analog_path)],
                         capture_output=True, text=True, check=True, timeout=30)
    calibration = json.loads(result.stdout)
    write_json(out / 'sma-calibration.json', calibration)
    rows = calibration['sine_100khz_50ohm_cases']
    accepted = [row for resistance, cases in rows.items() if float(resistance) <= 35 for row in cases]
    assert len(accepted) == 24 and all(row['offset_42k2_interval'] for row in accepted)
    return {'voltage_vpp': 4.8, 'frequency_hz': 100_000, 'load_ohm': 50,
            'max_modeled_switch_ron_ohm': 35, 'calibration_corners_passed': len(accepted),
            'native_gain_window_population': population,
            'differential_trip_window_v': calibration['new_differential_trip_v'],
            'requires_per_unit_calibration': calibration['required_per_unit_calibration'],
            'physical_power_sources': 'pending_measurement'}


def captured_sma_fault_timing(analog, population):
    if population != '133_ohm_42p2k':
        return None
    parts = {
        'U1704': 'ADG5412FBCPZ-RL7', 'U1705': 'TLV3201AIDBVR', 'U1706': 'TLV3201AIDBVR',
        **dict.fromkeys(('U1707', 'U1708', 'U1709'), 'SN74LVC1G11DBVR'),
        **dict.fromkeys(('C1720', 'C1721', 'C1722', 'C1723'), 'CL10C330JB8NNNC'),
    }
    for ref, mpn in parts.items():
        if analog.parts[ref].mpn != mpn or analog.parts[ref].dnp:
            raise ValueError(f'{ref}: SMA fault timing screen requires {mpn} fitted')
    local = '/Generator driver/'
    for pin, net in {
        'U1705.1': 'UPPER_OK', 'U1706.1': 'LOWER_OK',
        'U1707.1': 'UPPER_OK', 'U1707.3': 'LOWER_OK', 'U1707.4': 'WINDOW_PG_OK',
        'U1708.1': 'WINDOW_PG_OK', 'U1708.4': 'ILK_CLR_N',
        'U1709.1': 'ILK_CLR_N', 'U1709.4': 'SW_ENABLE',
        'U1704.7': 'SW_ENABLE', 'U1704.14': 'SW_ENABLE', 'U1704.15': 'SW_ENABLE',
        'C1720.1': 'AVG_HI', 'C1721.1': 'PORT_LO', 'C1722.1': 'PORT_HI', 'C1723.1': 'AVG_LO',
    }.items():
        analog.require_pin(pin, local + net)
    return sma_fault_timing_screen()


def usb_preconfiguration(main):
    # The current-setting resistor network constrains the BQ branch, whereas
    # USB-IF TD 4.10.1 V.18/19 apply at the connector before configuration.
    isolated = 'U3403' in main.parts
    ilim = 'BQ_ILIM' if isolated else '/Charger and battery/BQ_ILIM'
    pd_ldo = 'PD_LDO_3V3' if isolated else '/USB-C PD/PD_LDO_3V3'
    for ref, pins in {
        'R702': ('/Charger and battery/BQ_REGN', ilim),
        'R703': (ilim, 'GND'),
        'R601': (pd_ldo, '/USB-C PD/PD_ADCIN1'),
        'R602': ('/USB-C PD/PD_ADCIN1', 'GND'),
    }.items():
        if main.parts[ref].dnp:
            raise ValueError(f'Cold Sink screen requires fitted {ref}')
        for pin, net in enumerate(pins, 1):
            main.require_pin(f'{ref}.{pin}', net)
    for pin, net in [('U601.2', '/USB-C PD/PD_ADCIN1'), ('U601.3', pd_ldo),
                     ('U601.20', 'PD_PPHV' if isolated else 'PD_SINK'), ('U701.2', 'PD_SINK'),
                     ('U701.17', ilim)]:
        main.require_pin(pin, net)
    if isolated:
        local = '/USB-C Sink admission/'
        for pin, net in [('U3403.1', local + 'PD_EFUSE_EN'), ('U3403.3', local + 'RAMP_DONE'),
                         ('U3403.5', 'PD_PPHV'), ('U3403.6', 'PD_SINK'), ('Q3401.3', ilim),
                         ('R3422.1', 'PD_PPHV'), ('R3422.2', 'GND'), ('U1401.6', 'PD_SINK')]:
            main.require_pin(pin, net)
        if main.resistor('R3408') != 3320:
            raise ValueError('Uncharacterized USB eFuse current limit resistor')
    hi, lo = (main.resistor(ref) for ref in ('R601', 'R602'))
    strap = [1 / (1 + hi * a / (lo * b)) for a, b in ((1.01, .99), (.99, 1.01))]
    # TPS25751 SLVSH93A tables 8-2 and 8-6. ADCIN2 is tied to LDO_3V3
    # above (code 7). Use ±1% for both resistors as a conservative screen.
    adc1_code, adc1_window = (5, (.3672, .7064)) if isolated else (1, (.0229, .0722))
    if strap[0] < adc1_window[0] or strap[1] > adc1_window[1]:
        raise ValueError(f'R601/R602 range {strap} leaves TPS25751 ADCIN1 code {adc1_code}')
    window = ilim_screen(main.resistor('R702'), main.resistor('R703'))['5V_table_20mA']
    return {'adc1_fraction_of_ldo': strap, 'adc1_code': adc1_code, 'adc2_code': 7,
            'dead_battery_mode': 'SafeMode' if isolated else 'AlwaysEnableSink',
            'hardware_sink_isolation': isolated,
            'modeled_bq_input_limit_a': window['programming_model_A'],
            'unconfigured_usb2_limit_a': .100, 'unconfigured_superspeed_limit_a': .150,
            'bq_setting_alone_bounds_total_usb2_current':
                False,  # TPS25751 and other loads draw current outside U701.
            'hardware_port_current_a': None,
            'sink_efuse_dc_limit_a_at_datasheet_12v_test_condition': [.85, 1.15] if isolated else None,
            'status': ('Downstream BQ and LAB isolated before admission; connector budget is separate'
                       if isolated else 'OPEN: BQ startup is connected before USB admission')}


def captured_negative_startup(analog):
    if analog.parts['U1602'].mpn != 'TPS62933DRLR':
        return None
    for ref, mpn in {'C1606': 'GRM188R71E474KA12D', 'R1603': 'RT0603BRD0712K4L'}.items():
        if analog.parts[ref].mpn != mpn or analog.parts[ref].dnp:
            raise ValueError(f'{ref}: generator negative startup screen requires {mpn} fitted')
    for pin, net in {
        'U1602.3': 'GEN_12V_AUX', 'U1602.4': 'GEN_RAW_N10V7',
        'U1602.7': '/Generator +/-9 V/GEN_N_SW_SS', 'U1602.8': '/Generator +/-9 V/GEN_N_SW_FB',
        'C1606.1': '/Generator +/-9 V/GEN_N_SW_SS', 'C1606.2': 'GEN_RAW_N10V7',
        'R1603.1': 'GND', 'R1603.2': '/Generator +/-9 V/GEN_N_SW_FB',
    }.items():
        analog.require_pin(pin, net)
    return generator_negative_screen()


def captured_raw_startup(main):
    if main.parts['U2601'].mpn != 'LM51561HPWPR':
        return None
    results = generator_raw_screen()
    for ref, value in results['native_values'].items():
        if main.parts[ref].value != value or main.parts[ref].dnp:
            raise ValueError(f'{ref}: RAW converter screen requires {value} fitted')
    for pin, net in results['native_pins'].items():
        main.require_pin(pin, net)
    return results


def captured_fast_continuity(main, daughter, executable, output):
    if main.pins.get('J1801.77') != 'DMM_FAST_CONT_N':
        return None
    held = 'U120' in daughter.parts
    values = fast_continuity.native_values.copy()
    pins = fast_continuity.native_pins.copy()
    if daughter.parts['Q102'].mpn == 'BSS138BK,215':
        values.update(Q102='BSS138BK,215')
        if daughter.parts['R141'].value == '4.7k 1%':
            values.update(R141='4.7k 1%', R142='100k 1%')
        else:
            values.update(R141='10.2k 1%', R142='220k 1%')
        pins.update({'R141.1': '/Fast continuity/CONT_DELAY_OK',
                     'R141.2': '/Fast continuity/CONT_DRIVE',
                     'R142.1': '/Fast continuity/CONT_DRIVE', 'R142.2': 'GND', 'Q102.2': 'GND'})
    if held:
        values.update(R156='200R 0.1%', R157='200R 0.1%', C124='15nF 50V C0G')
        pins.update({'U1.7': 'KELVIN_ADC_AIN2', 'U1.6': 'KELVIN_ADC_AIN3', 'C3.2': 'GND',
                     'R156.1': 'AIN2_P', 'R156.2': 'KELVIN_ADC_AIN2',
                     'R157.1': 'AIN3_N', 'R157.2': 'KELVIN_ADC_AIN3',
                     'C124.1': 'AIN3_N', 'C124.2': 'GND'})
    for ref, value in values.items():
        if daughter.parts[ref].value != value or daughter.parts[ref].dnp:
            raise ValueError(f'{ref}: fast Kelvin screen requires {value} fitted')
    for pin, net in pins.items():
        daughter.require_pin(pin, net)
    result = fast_continuity.screen(daughter, executable=executable, output=output)
    if values.get('R141') == '10.2k 1%':
        result['reset_drive'] = fast_continuity.reset_drive_screen(daughter)
    return result


def population_battery_budget(raw, added_load):
    if not raw:
        return None
    extra_w = 0. if not added_load else (
        added_load['5V_A'] / 1000 * 6.46 / (.8 * .85) +
        added_load['3V3'] / 1000 * 3.3 / .90)
    extra_guarded_w = extra_w * 1.2
    return {
        'increment_w_with_20pct_margin': extra_guarded_w,
        'minimum_available_vsys_w_including_250mw_reserve': {
            waveform: values['total_guarded_w'] + extra_guarded_w + .25
            for waveform, values in raw['battery_run'].items()},
        'remaining_w_after_250mw_reserve': {
            waveform: values['remaining_w'] - extra_guarded_w
            for waveform, values in raw['battery_run'].items()},
    }


def run(main_path, analog_path, out, dmm_expansion=None, expansion_header="J2"):
    executable = which('ngspice')
    if not executable:
        raise RuntimeError('Install ngspice and put it on PATH before running the electrical models.')
    out.mkdir(parents=True, exist_ok=True)
    paths = {'main': main_path, 'analog': analog_path}
    if dmm_expansion:
        paths['daughter'] = Path(dmm_expansion)
    inputs = {name: {'path': str(path), 'sha256': sha256(path.read_bytes()).hexdigest()}
              for name, path in paths.items()}
    main, analog = Netlist(main_path), Netlist(analog_path)
    usb = usb_preconfiguration(main)
    usb_cold_attach = None
    if usb['hardware_sink_isolation']:
        usb_cold_attach = usb_cold_attach_screen(main, executable, out / 'usb-cold-attach-spice')
        write_json(out / 'usb-cold-attach.json', usb_cold_attach)
    sink_path_a = .85 if usb['hardware_sink_isolation'] else None
    contacts = connector(main, analog)
    rejected = connector_mutations(main, analog)
    count = combine_topology(main, analog, contacts, out)
    reset_pin_checks = verify_revised_sma_reset(analog)
    captured_generator = generator_population(analog)
    clamp_population = sma_clamp_population(analog)
    negative_startup = captured_negative_startup(analog)
    raw_startup = captured_raw_startup(main)
    mezz_switch = mezz_efuse_screen() if main.parts['U805'].mpn == 'TPS259470ARPWR' else None
    captured_generator_acceptance = generator_acceptance(analog_path, captured_generator, out)
    measurement_paths = check_working_netlist(analog_path)
    if measurement_paths['errors']:
        raise ValueError(f"Invalid native scope/DMM topology: {measurement_paths['errors']}")
    addresses = verify_i2c_addresses(main, analog)
    selector = run_dmm_selector(measurement_paths, main, analog, dmm_expansion, expansion_header)
    kelvin_load = None
    kelvin_fast = None
    kelvin_high_resistance = None
    positive_transient = None
    regulator = positive_regulator(analog)
    if dmm_expansion:
        daughter = Netlist(dmm_expansion)
        kelvin_fast = captured_fast_continuity(main, daughter, executable, out / 'kelvin-fast-spice')
        has_precision_series_resistors = any(
            ref in daughter.parts and daughter.parts[ref].mpn == high_resistance_bounds.PASSIVES[ref][2]
            for ref in ('R2', 'R3'))
        if Path(dmm_expansion).resolve() == WORKING_KELVIN or has_precision_series_resistors:
            high_resistance_bounds.validate_native(daughter)
            kelvin_high_resistance = high_resistance_bounds.screen(held='U120' in daughter.parts)
            write_json(out / 'kelvin-high-resistance.json', kelvin_high_resistance)
        if Path(dmm_expansion).resolve() == WORKING_KELVIN or 'K3' in daughter.parts:
            kelvin_load = simulate_kelvin_load(dmm_expansion, executable, out / 'kelvin-load-spice')
            kelvin_load['supply'] = supply_screen(analog, daughter)
            if regulator['mpn'] == 'LT3042IMSE#TRPBF':
                positive_transient = module_analog_5v_screen(analog, daughter, executable, out / '5v-analog-spice')
    kelvin_increment = kelvin_fast['incremental_load_ma'] if kelvin_fast else None
    at_positive_ma = regulator['preregulator_ground_and_set_ma'] + regulator['incremental_output_ma']
    if kelvin_increment or at_positive_ma:
        kelvin_increment = {
            '5V_A': at_positive_ma + (kelvin_increment or {}).get('5V_A', 0.),
            '3V3': (kelvin_increment or {}).get('3V3', 0.),
        }
    battery_budget = population_battery_budget(raw_startup, kelvin_increment)
    if battery_budget and sink_path_a is not None:
        sine_w = battery_budget['minimum_available_vsys_w_including_250mw_reserve']['sine']
        usb['guarded_generator_sine_source_screen'] = {
            f'{volts}V': allocate(Source(pd_v=volts, pd_a=amps, sink_path_a=sink_path_a), Demand(sine_w)).system_ok
            for volts, amps in ((5, 3.), (9, 2.22), (15, 1.5))}
    with ThreadPoolExecutor(max_workers=3) as pool:
        power_job = pool.submit(build_report, main_path,
                                mezz_extra_5v_a=kelvin_increment['5V_A'] / 1000 if kelvin_increment else 0.)
        digital_job = pool.submit(evaluate, main_path, analog_path, True)
        analog_job = pool.submit(analog_suite, executable, out, analog_path, measurement_paths, selector, kelvin_fast,
                                 captured_generator_acceptance, clamp_population)
        deck_path = out / 'backplane-spice'
        power_link = power_contacts(executable, deck_path, contacts)
        bus_link = i2c(executable, deck_path, main, analog)
        lvds_link = lvds(executable, deck_path, main, contacts)
        digital_link = logic_contacts(executable, deck_path, main, analog, contacts)
        joined = joint.run(out / 'traces', scope_revision=measurement_paths['scope_revision'],
                           gain_monitor=measurement_paths.get('gain_monitor', False),
                           negative_converter=negative_startup, raw_converter=raw_startup,
                           mezz_switch=mezz_switch, kelvin_load_ma=kelvin_increment,
                           positive_regulator=regulator, sink_path_a=sink_path_a)
        power, digital, mezz = power_job.result(), digital_job.result(), analog_job.result()

    write_json(out / 'power.json', power)
    write_json(out / 'digital.json', digital)
    write_json(out / 'analog.json', mezz)
    write_json(out / 'joint.json', joined)
    write_json(out / 'dmm-selector.json', selector)
    write_json(out / 'backplane.json', {'power': power_link, 'i2c': bus_link, 'lvds': lvds_link,
                                      'logic': digital_link, 'i2c_addresses': addresses,
                                      'i2c_standard_envelope': i2c_standard_envelope(main, analog)})
    summary = {
        'inputs': inputs,
        'topology': count, 'connector_contacts': len(contacts), 'connector_mutations_rejected': rejected,
        'usb_preconfiguration': usb, 'usb_cold_attach': usb_cold_attach, 'kelvin_load': kelvin_load,
        'captured_fast_continuity': kelvin_fast,
        'captured_kelvin_high_resistance': kelvin_high_resistance,
        'analog_positive_regulator': regulator,
        'analog_positive_regulator_transient': positive_transient,
        'sma_reset_pin_checks': reset_pin_checks, 'audio_sd_mode': audio_sd_window(main),
        'captured_generator_gain_window': captured_generator,
        'captured_generator_100khz_acceptance': captured_generator_acceptance,
        'captured_sma_fault_timing': captured_sma_fault_timing(analog, captured_generator),
        'captured_sma_clamp_population': clamp_population,
        'captured_generator_negative_startup': negative_startup,
        'captured_generator_raw_startup': raw_startup,
        'fitted_population_battery_budget': battery_budget,
        'backplane_cases': {'power': len(power_link), 'i2c': len(bus_link), 'lvds': len(lvds_link),
                            'cmos': len(digital_link['cmos_edges'])},
        'i2c_100k_pass': sum(case['standard_screen'] for case in bus_link),
        'i2c_400k_pass': sum(case['fast_screen'] for case in bus_link),
        'lvds_sample_pass': sum(case['sample_screen'] for case in lvds_link),
        'dac_codes': digital_link['dac_words'],
        'analog_cases': dict(Counter(v['status'] for v in mezz['cases'].values())),
        'scope_revision': measurement_paths['scope_revision'], 'scope_assembly': measurement_paths['scope_assembly'],
        'dmm_revision': measurement_paths['dmm_revision'], 'direct_i2c_targets': addresses['count'],
        'joint_scenarios': len(joined['scenarios']), 'joint_checks': joined['checks'],
    }
    if any(sha256(path.read_bytes()).hexdigest() != inputs[name]['sha256']
           for name, path in paths.items()):
        raise RuntimeError('A native XML export changed during this run. Repeat with stable exports.')
    write_json(out / 'summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    sd = summary['audio_sd_mode']
    legacy_audio = (Path(main_path).resolve() != WORKING_MAIN.resolve()
                    and sd['external_pull'] is None and sd['series_ohm'] == 634000)
    return ('FAIL' not in summary['analog_cases'] and all(joined['checks'].values())
            and (kelvin_high_resistance is None or
                 kelvin_high_resistance['passive_dc_at_25c']['allocates_0p25_pct_to_passives'])
            and (legacy_audio or sd['within_datasheet_test_windows']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--main', type=Path, default=WORKING_MAIN)
    parser.add_argument('--analog', type=Path, default=WORKING_ANALOG)
    parser.add_argument('--out', type=Path, default=ROOT / 'build/hardware-models')
    parser.add_argument('--dmm-expansion', type=Path, help='native daughterboard XML to check against J1001')
    parser.add_argument('--dmm-expansion-header', default='J2')
    options = parser.parse_args()
    if options.dmm_expansion is None and options.analog.resolve() == WORKING_ANALOG:
        options.dmm_expansion = WORKING_KELVIN
    if not run(options.main.resolve(), options.analog.resolve(), options.out.resolve(),
               options.dmm_expansion, options.dmm_expansion_header):
        raise SystemExit(1)
