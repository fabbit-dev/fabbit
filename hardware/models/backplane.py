"""Electrical models for power and signals spanning the 80-way BergStak."""

from dataclasses import dataclass
from itertools import product
from math import log

from spice import measure


@dataclass(frozen=True)
class PowerRail:
    voltage: float
    source_r: float
    capacitance_uf: float
    initial_a: float
    peak_a: float
    minimum_v: float


RAILS = {
    'MEZZ_VSYS': PowerRail(4.003, 0.135, 82, 0.090, 1.177, 3.50),
    'MEZZ_3V3': PowerRail(3.135, 0.135, 33, 0.030, 0.400, 3.00),
    'GEN_12V_AUX': PowerRail(11.652, 0.091, 39, 0.035, 0.395, 11.30),
}


def power_contacts(executable, directory, contacts, *, extra_logic_a=0.):
    result = []
    for name, resistance, opens, shared_r in (
        ('nominal', 0.030, set(), 0.012),
        ('one_vsys_open', 0.030, {1}, 0.012),
        ('one_logic_open', 0.030, {79}, 0.012),
        ('one_vsys_contact_left', 0.030, {1, 2, 3}, 0.012),
        ('aux_open', 0.030, {70}, 0.012),
        ('shared_return_80mohm', 0.030, set(), 0.080),
    ):
        cards = ['BergStak supply and shared return (piecewise load approximation)',
                 f'Rreturn return_bus ret {shared_r}', 'Lreturn ret 0 3n', 'Rleak local_gnd 0 1meg']
        for contact in contacts:
            if contact['group'] == 'return':
                pin = contact['number']
                cards.append(f'Rret{pin} local_gnd return_bus {1e7 if pin in opens else resistance}')
        measured = set()
        rails = list(RAILS)
        for i, (rail, p) in enumerate(RAILS.items()):
            screen_load = extra_logic_a if rail == 'MEZZ_3V3' else 0.
            cards.extend([f'Vsrc{i} src{i} 0 {p.voltage}', f'Rsrc{i} src{i} main{i} {p.source_r}',
                          f'Clocal{i} load{i} local_gnd {p.capacitance_uf}u',
                          f'Bload{i} load{i} local_gnd I=max(0,min(1,V(load{i},local_gnd)))'
                          f'*({p.initial_a + screen_load}+{p.peak_a - p.initial_a}*V(step))',
                          f'Bmeasure{i} mon{i} 0 V=V(load{i},local_gnd)'])
            cards.append(f'.meas tran minimum{i} MIN V(mon{i}) FROM=0.6m TO=1.6m')
            measured.add(f'minimum{i}')
            for contact in contacts:
                if contact['main'] != rail:
                    continue
                pin = contact['number']
                contact_r = 1e7 if pin in opens else resistance
                cards.extend([f'Vcontact{pin} main{i} pre{pin} 0', f'Rc{pin} pre{pin} lead{pin} {contact_r}',
                              f'Lc{pin} lead{pin} load{i} 1n',
                              f'.meas tran current{pin} MAX I(Vcontact{pin}) FROM=0.6m TO=1.6m'])
                measured.add(f'current{pin}')
        cards.extend(['Vcontrol step 0 PWL(0 0 0.5m 0 0.55m 1 1.7m 1 1.75m 0)',
                      '.meas tran return_peak MAX V(local_gnd) FROM=0.5m TO=1.7m',
                      '.tran 500n 2m', '.end'])
        evidence = measure(executable, directory, f'power_{name}', '\n'.join(cards) + '\n',
                           measured | {'return_peak'})
        failures = [rail for i, rail in enumerate(rails) if evidence[f'minimum{i}'] < RAILS[rail].minimum_v]
        failures.extend(key for key, value in evidence.items() if key.startswith('current') and value > 0.8)
        result.append({'case': name, 'open_contacts': sorted(opens), 'measurements': evidence,
                       'violations': failures, 'accepted_by_model': not failures})
    by_name = {row['case']: row['violations'] for row in result}
    if (by_name['nominal'] or 'GEN_12V_AUX' not in by_name['aux_open']
            or 'current4' not in by_name['one_vsys_contact_left']):
        raise AssertionError('Backplane fault controls did not separate nominal and broken contacts')
    return result


def i2c(executable, directory, main, analog):
    main.require_pin('R501.2', 'I2C_SYS_SCL')
    main.require_pin('R502.2', 'I2C_SYS_SDA')
    for pin, network in [('U201.2', 'I2C_SYS_SCL'), ('U201.3', 'I2C_SYS_SDA'),
                         ('U201.7', 'ANA_I2C_SCL'), ('U201.6', 'ANA_I2C_SDA')]:
        analog.require_pin(pin, network)
    r_pull = max(main.resistor('R501'), main.resistor('R502')) * 1.01
    cases = []
    for cap_sys, cap_ana, pull_b_ma, sink_ohm in product((70, 180, 220, 400), (100, 180), (1.6, 2.2, 3.0), (60, 150)):
        name = f'i2c_{cap_sys}p_{cap_ana}p_{pull_b_ma:g}ma_{sink_ohm}r'
        deck = f'''I2C A-side resistor and B-side current-source pull-up, separate sinks
Vcc vcc 0 3.3
Rpu vcc a {r_pull}
Ca a 0 {cap_sys}p
Cb b 0 {cap_ana}p
Bpu vcc b I={pull_b_ma}m*min(1,max(0,V(vcc,b)/0.2))
Vlow sw 0 PULSE(1 0 2u 1n 1n 10u 20u)
Sa a 0 sw 0 sat
Sb b 0 sw 0 sbt
.model sat SW(Ron=60 Roff=1G Vt=0.5 Vh=0.05)
.model sbt SW(Ron={sink_ohm} Roff=1G Vt=0.5 Vh=0.05)
.meas tran a_vol FIND V(a) AT=1u
.meas tran b_vol FIND V(b) AT=1u
.meas tran a_rise TRIG V(a) VAL=0.99 RISE=1 TARG V(a) VAL=2.31 RISE=1
.meas tran b_rise TRIG V(b) VAL=0.99 RISE=1 TARG V(b) VAL=2.31 RISE=1
.tran 1n 6u
.end
'''
        v = measure(executable, directory, name, deck, {'a_rise', 'b_rise', 'a_vol', 'b_vol'})
        analytical_a = log(0.7 / 0.3) * r_pull * cap_sys * 1e-12
        analytical_b = 0.4 * 3.3 * cap_ana * 1e-12 / (pull_b_ma * 1e-3)
        if abs(v['a_rise'] - analytical_a) > 2e-9 or abs(v['b_rise'] - analytical_b) > 2e-9:
            raise AssertionError(f'Electrical and mathematical I2C model disagree for {name}')
        low_ok = max(v['a_vol'], v['b_vol']) <= 0.4
        cases.append({'case': name, 'sys_pf': cap_sys, 'ana_pf': cap_ana, 'measurements': v,
                      'formula_rise_s': [analytical_a, analytical_b], 'low_screen_v': 0.4,
                      'standard_screen': low_ok and max(v['a_rise'], v['b_rise']) <= 1e-6,
                      'fast_screen': low_ok and max(v['a_rise'], v['b_rise']) <= 300e-9})
    return cases


def i2c_standard_envelope(main, analog):
    """Bound the installed Standard-mode B-side path using device test limits."""
    if analog.parts['U201'].mpn != 'TCA9802DGKR' or analog.parts['U201'].dnp:
        raise ValueError('Recalculate I2C bounds for the selected U201')
    for ref in ('R501', 'R502'):
        if main.parts[ref].dnp:
            raise ValueError(f'{ref} must be fitted')
    pullup = [main.resistor(ref) for ref in ('R501', 'R502')]
    fitted_branch = any(not analog.parts[ref].dnp for ref in ('R1406', 'R1407'))
    # SCPS266B §7.5 and §9.4.1. Only apply the 3 mA guarantee to targets
    # with a documented VOL ≤ 0.4 V at the B-side supply.
    native_b_side = {pin.rsplit('.', 1)[0] for pin in analog.nets['ANA_I2C_SDA']
                     if not analog.parts[pin.rsplit('.', 1)[0]].dnp}
    base_mpn = {'U201': 'TCA9802DGKR', 'U1012': 'TCA9554PWR',
                'U301': 'TCA9555PWR', 'U202': 'CAT24C256WI-GT3'}
    kelvin_receiver = 'U1019' in native_b_side and analog.parts['U1019'].mpn == 'ADC121C021CIMM/NOPB'
    if kelvin_receiver:
        # SNAS415F pp. 5–6, 2.7–5.5 V. Its ≤1 µA leakage fits the
        # collective B-side allocation. Its pin capacitance uses that side's existing budget.
        analog.require_pin('U1019.1', 'ANA_I2C_SCL')
        analog.require_pin('U1019.8', 'ANA_I2C_SDA')
        analog.require_pin('U1019.5', 'MEZZ_3V3')
        base_mpn['U1019'] = 'ADC121C021CIMM/NOPB'
    base_only = native_b_side == base_mpn.keys() and not fitted_branch
    if base_only and any(analog.parts[ref].mpn != mpn for ref, mpn in base_mpn.items()):
        raise ValueError('Recalculate I2C bounds for the substituted targets')

    # One-percent resistors with another 1% for temperature/age. Budget 62 µA
    # at SYS and the buffer's full allowed 200 µA of opposing leakage at ANA.
    cap = 400e-12
    r_min, r_max = min(pullup) * .98, max(pullup) * 1.02
    sys_leak, ana_leak = 62e-6, 200e-6
    rail_fall, rail_rise = 3.0, 3.6
    sys_high = rail_fall - r_max * sys_leak
    sys_rise = r_max * cap * log((sys_high - .3 * rail_fall) / (sys_high - .7 * rail_fall))
    ana_rise = .4 * rail_rise * cap / (2.2e-3 * .75 - ana_leak)
    ana_sink = 2.2e-3 * 1.25 + ana_leak
    sys_sink = (rail_rise - .4) / r_min + sys_leak
    return {'bounded_speed_hz': 100_000, 'capacitance_budget_pf_each_segment': 400,
            'sys_rise_ns': sys_rise * 1e9, 'ana_rise_ns': ana_rise * 1e9,
            'sys_sink_demand_ma_at_0p4v': sys_sink * 1e3,
            'ana_sink_demand_ma_at_0p4v': ana_sink * 1e3,
            'ana_target_guarantee_ma_at_0p4v': 3.0, 'ana_target_rilc_screen_ohm': .4 / .003,
            'kelvin_adc121c021_on_ana': kelvin_receiver,
            'ana_targets_covered': base_only,
            'fronts_within_standard_mode': max(sys_rise, ana_rise) <= 1000e-9,
            'fronts_within_fast_mode': max(sys_rise, ana_rise) <= 300e-9,
            'ana_target_sink_within_datasheet': base_only and ana_sink <= 3e-3 and .4/.003 <= 150,
            'scope': 'Calculated RC and B-side DC envelope for the stated loading; PCB capacitance and SYS target sink guarantees are separate constraints'}


def lvds(executable, directory, main, contacts):
    pairs = {}
    for entry in contacts:
        if entry['group'] != 'lvds':
            continue
        name, polarity = entry['main'].rsplit('_', 1)
        pairs.setdefault(name, {})[polarity] = entry
    result = []
    for name, pair in sorted(pairs.items()):
        term = {pin.split('.')[0] for pin in pair['P']['main_pins'] if pin.startswith('R')}
        term &= {pin.split('.')[0] for pin in pair['N']['main_pins'] if pin.startswith('R')}
        if len(term) != 1:
            raise ValueError(f'{name} has an ambiguous termination {term}')
        reference, = term
        resistance = main.resistor(reference)
        if main.parts[reference].dnp or resistance != 100:
            raise ValueError(f'{name} termination {reference} is not fitted 100 ohm')
        for bitrate, skew, impedance in product((625, 800), (0.08, 0.46, 0.85), (50, 60)):
            period = 1000 / bitrate
            # The launch reference is a fixed fixture, with receiver sampling at ideal half-UI.
            sample = 2.0 + 0.45 + period / 2
            deck = f'''{name} differential pair, lossless per-leg transmission lines
Vp p 0 PULSE(0.85 1.55 2n 140p 140p {period}n {2*period}n)
Vn n 0 PULSE(1.55 0.85 2n 140p 140p {period}n {2*period}n)
Rp p p0 50
Rn n n0 50
Tp p0 0 outp 0 Z0={impedance} TD=0.45n
Tn n0 0 outn 0 Z0={impedance} TD={0.45 + skew}n
Rt outp outn {resistance}
Cp outp 0 1.8p
Cn outn 0 1.8p
Bd diff 0 V=V(outp,outn)
Bcm cm 0 V=(V(outp)+V(outn))*0.5
.meas tran diff_sample FIND V(diff) AT={sample}n
.meas tran cm_min MIN V(cm) FROM=2.1n TO=10n
.meas tran cm_max MAX V(cm) FROM=2.1n TO=10n
.tran 2p 12n
.end
'''
            suffix = f'{name}_{bitrate}m_{skew:g}ns_{impedance}ohm'
            values = measure(executable, directory, suffix, deck, {'diff_sample', 'cm_min', 'cm_max'})
            result.append({'pair': name, 'termination': reference, 'mbps': bitrate,
                           'skew_ns': skew, 'leg_impedance_ohm': impedance, 'measurements': values,
                           'sample_screen': values['diff_sample'] >= 0.10})
    if (not all(row['sample_screen'] for row in result if row['skew_ns'] == 0.08)
            or not any(not row['sample_screen'] for row in result if row['skew_ns'] == 0.85)):
        raise AssertionError('LVDS stress sweep did not separate the baseline and high skew')
    return result


def logic_contacts(executable, directory, main, analog, contacts):
    """Verify each DAC bit through the buffer and check representative CMOS edges."""
    buffer_pins = dict(zip((47, 46, 44, 43, 41, 40, 38, 37, 36, 35, 33, 32, 30, 29, 27),
                           (2, 3, 5, 6, 8, 9, 11, 12, 13, 14, 16, 17, 19, 20, 22)))
    map_to_dac = {}
    for contact in contacts:
        if contact['group'] != 'dac':
            continue
        name = contact['main']
        series, = [pin for pin in contact['main_pins'] if pin.startswith('R')]
        reference, end = series.split('.')
        driven_net = main.pins[f'{reference}.{3-int(end)}']
        source, = [pin for pin in main.nets[driven_net] if pin.startswith('J1001.')]
        if main.parts[reference].dnp or main.resistor(reference) != 33:
            raise ValueError(f'{reference} should be a fitted 33 ohm DAC series resistor')
        buffer_in, = [int(pin.split('.')[1]) for pin in contact['analog_pins'] if pin.startswith('U802.')]
        buffer_out = buffer_pins[buffer_in]
        dest, = [p for p in analog.nets[analog.pins[f'U802.{buffer_out}']] if p.startswith('U801.')]
        map_to_dac[name] = {'main_source': source, 'series': reference, 'contact': contact['number'],
                            'buffer_in': buffer_in, 'buffer_out': buffer_out, 'dac': dest}
    if map_to_dac['DAC_CLK']['dac'] != 'U801.28':
        raise ValueError('The DAC data clock must reach U801.28')
    mapping = [14 - int(map_to_dac[f'DAC_D{bit}']['dac'].split('.')[1]) for bit in range(14)]
    if sorted(mapping) != list(range(14)):
        raise ValueError(f'Unexpected DAC input positions {mapping}')
    bad = sum(sum((code >> bit & 1) << dest for bit, dest in enumerate(mapping)) != code
              for code in range(1 << 14))
    if bad:
        raise ValueError(f'{bad} DAC words changed through the connector')

    cases = []
    for signal, frequency, series_r in (
            ('DAC_CLK', 100e6, main.resistor('R1035')),
            ('REF_25M_MEZZ', 25e6, main.resistor('R1004')),
            ('ANA_SPI_example', 12.5e6, 33.0)):
        for load_pf, driver_r in product((8, 25, 60), (15, 35)):
            name = f'{signal}_{load_pf}p_{driver_r}r'
            resistance = series_r + driver_r
            deck = f'''{signal} lumped pin-load fixture (SI sweep)
Vgpio up 0 PULSE(0 3.3 5n 200p 200p 100n 200n)
Rs up load {resistance}
Cpin load 0 {load_pf}p
Rin load 0 1meg
.meas tran high_delay TRIG V(up) VAL=1.65 RISE=1 TARG V(load) VAL=2.0 RISE=1
.meas tran low_delay TRIG V(up) VAL=1.65 FALL=1 TARG V(load) VAL=0.8 FALL=1
.tran 5p 180n
.end
'''
            v = measure(executable, directory, name, deck, {'high_delay', 'low_delay'})
            rc_s = resistance * load_pf * 1e-12
            limit_s = 0.25 / frequency
            cases.append({'signal': signal, 'frequency_hz': frequency, 'cap_pf': load_pf,
                          'driver_r_ohm': driver_r, 'tau_s': rc_s, 'timing_screen_s': limit_s,
                          'measurements': v, 'matches_timing_screen': max(v.values()) <= limit_s})
    pulldown = main.resistor('R920')
    main.require_pin('R920.2', '3V3_AON')
    main.require_pin('U904.13', 'MEZZ_PRESENT_N')
    low = 3.60 * 0.05 / (pulldown + 0.05)
    return {'dac_words': 1 << 14, 'dac_paths': map_to_dac, 'cmos_edges': cases,
            'presence_assumption': {'pull_up_ohm': pulldown, 'contact_ohm': 0.05,
                                    'low_v_excluding_ground_shift': low},
            'spi_contacts': [c['number'] for c in contacts if c['group'] == 'spi']}
