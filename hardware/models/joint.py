"""Co-simulate the regulator budget, supervisor permissions and analog endpoint."""

import csv
from dataclasses import asdict, dataclass, replace
from math import ceil, isfinite

from analog.model import Analog, Inputs
from digital.run import digital_permissions
from power.power_model import Demand, Source, allocate, pack_power

# Scenario assumption inherited from the original cold-start model (1 ms ticks).
CONFIG_DELAY_MS = 8
PROTECTED_AUX_COLD_ENVELOPE_W = 6.216


@dataclass(frozen=True)
class ProtectedStartup:
    input_w: float
    negative_slew_v_per_ms: float
    port_ramp_ms: int
    qualification_ms: int


@dataclass(frozen=True)
class RawStartup:
    input_w: float
    qualification_ms: int


@dataclass(frozen=True)
class Request:
    source: Source = Source(pd_v=9, pd_a=3)
    rails: str = 'off'
    attached: bool = True
    staged: bool = False
    aux_start_stage: str | None = None
    protected_startup: ProtectedStartup | None = None
    raw_startup: RawStartup | None = None
    aux_idle_a: float | None = None
    lab_w: float = 0.0
    charge_w: float = 0.0
    gen: bool = False
    arm: bool = False
    scope: bool = False
    scope_evt: bool = False
    gen_evt: bool = False
    generator_profile: str = "square"
    reset: bool = False
    aux_failure: bool = False
    dac_code: int = 0x2000
    relay: tuple[int, bool] | None = None
    spi: tuple[str, ...] = ()
    external_v: float | None = None


def port_step(request, previous_load, mode_ms):
    has_mezz = request.rails in {'mezz', 'both'} and request.attached
    has_aux = request.rails in {'aux', 'both'} and request.attached
    aux_i = previous_load.get('gen_12v_aux_a', 0.055)
    mezz_i = previous_load.get('mezz_vsys_a', 0.60)
    logic_i = previous_load.get('mezz_3v3_a', 0.15)
    aux_w = 12.0 * aux_i / 0.78 if has_aux else 0.0
    mezz_w = 4.05 * mezz_i / 0.85 if has_mezz else 0.0
    logic_w = 3.3 * logic_i / 0.90 if has_mezz else 0.0
    cold = 0.0
    startup = request.protected_startup if request.aux_start_stage == 'protected' else None
    raw = request.raw_startup if request.aux_start_stage == 'raw' else None
    if raw and mode_ms < raw.qualification_ms:
        cold = mezz_w + logic_w + raw.input_w
    elif startup and mode_ms < startup.qualification_ms:
        cold = mezz_w + logic_w + startup.input_w
    elif not startup and not raw and mode_ms < 8:
        if request.aux_start_stage == 'raw':
            cold = mezz_w + logic_w + 0.00815 / 0.008 / 0.78
        elif request.aux_start_stage == 'protected':
            # Reuse the conservative 8 ms AUX enable envelope with MEZZ already running.
            cold = mezz_w + logic_w + PROTECTED_AUX_COLD_ENVELOPE_W
        elif request.rails == 'aux_raw':
            cold = 0.00815 / 0.008 / 0.78
        elif has_mezz and has_aux and not request.staged:
            cold = 6.799 + PROTECTED_AUX_COLD_ENVELOPE_W
        elif has_mezz:
            cold = 6.799 + aux_w
        elif has_aux:
            cold = PROTECTED_AUX_COLD_ENVELOPE_W
    # A cold envelope and measured-state loads are competing estimates of the same power.
    base = 2.754 if cold else 1.80
    system_need_w = base + max(cold, aux_w + mezz_w + logic_w)
    state = allocate(request.source, Demand(system_need_w, request.lab_w, request.charge_w))
    return state, system_need_w, aux_i if has_aux else 0.0


def simulate(directory, name, profile, duration_ms, *, scope_revision="legacy", gain_monitor=False,
             kelvin_load_ma=None, positive_regulator=None):
    analog = Analog(scope_revision=scope_revision, gain_monitor=gain_monitor)
    rows = []
    load = {}
    old_mode = None
    stage_ticks = 0
    kelvin_5v_a, kelvin_3v3_a = (0.0, 0.0) if kelvin_load_ma is None else (
        kelvin_load_ma['5V_A'] / 1000, kelvin_load_ma['3V3'] / 1000)
    regulator = positive_regulator or {}
    fpga_power_ms = supervisor_run_ms = 0
    for t in range(duration_ms):
        request = profile(t)
        mode = request.rails, request.aux_start_stage
        if mode != old_mode:
            stage_ticks = 0
            old_mode = mode
        budget, system_w, aux_budget_a = port_step(request, load, stage_ticks)
        stage_ticks = stage_ticks + 1 if budget.system_ok else 0
        rail = lambda v: v if budget.system_ok else 0.0
        logic_rails = {'3V3_AON': rail(3.3), 'MCU_CORE_1V2': rail(1.23), '5V_FPGA': rail(5.0)}
        if not budget.system_ok:
            fpga_power_ms = 0
        if not budget.system_ok or request.reset:
            supervisor_run_ms = 0
        permits = digital_permissions(logic_rails, mcu_reset=request.reset,
                                      expander_configured=supervisor_run_ms >= CONFIG_DELAY_MS,
                                      fpga_configured=fpga_power_ms >= CONFIG_DELAY_MS)
        fpga_power_ms += int(budget.system_ok)
        supervisor_run_ms += int(budget.system_ok and not request.reset)
        on_mezz = budget.system_ok and request.attached and request.rails in {'mezz', 'both'}
        on_aux = budget.system_ok and request.attached and request.rails in {'aux', 'both'}
        vm = max(0.0, 4.073 - 0.19 * load.get('mezz_vsys_a', 0)) if on_mezz else 0.0
        v33 = max(0.0, 3.30 - 0.12 * load.get('mezz_3v3_a', 0)) if on_mezz else 0.0
        v12 = max(0.0, 12.02 - 0.10 * load.get('gen_12v_aux_a', 0)) if on_aux and not request.aux_failure else 0.0
        if request.protected_startup and request.protected_startup.port_ramp_ms:
            v12 *= min(1., stage_ticks / request.protected_startup.port_ramp_ms)
        # Requests held on GEN_EN stay held in this fault injection, even though
        # digital_permissions disallows *new* commands. The analog latch must clear itself.
        idle = 0.055 if request.aux_idle_a is None else request.aux_idle_a
        if not isfinite(idle) or idle < 0:
            raise ValueError('Idle-current assumption must be finite and nonnegative')
        u = Inputs(aux_idle_a=idle, mezz_vsys_v=vm, gen_12v_aux_v=v12, mezz_3v3_v=v33,
                   kelvin_5v_a=kelvin_5v_a, kelvin_3v3_a=kelvin_3v3_a,
                   base_positive_target_v=regulator.get('base_positive_target_v', 5.0),
                   base_positive_tau_s=regulator.get('base_positive_tau_s', .001),
                   gen_negative_slew_v_per_ms=(request.protected_startup.negative_slew_v_per_ms
                                              if request.protected_startup else None),
                   gen_request=request.gen, gen_arm=request.arm and permits['generator_commands'],
                   generator_profile=request.generator_profile,
                   scope_enable=request.scope and permits['analog_commands'],
                   scope_evt=request.scope_evt, generator_evt=request.gen_evt,
                   adc_powerdown=not request.scope,
                   dac_code=request.dac_code, ch1_v=1.0, ch2_v=-0.5,
                   fpga_ready=permits['fpga_link'], iso_en=permits['analog_commands'],
                   i2c_address=0x57, i2c_rate_hz=100_000,
                   relay_wake=request.relay is not None, relay_command=request.relay,
                   selected_spi=request.spi, sma_external_v=request.external_v)
        sample = analog.step(0.001, u)
        measured_load = sample['loads']
        if on_aux and request.protected_startup and stage_ticks <= request.protected_startup.qualification_ms:
            # The per-corner total already includes converter and rail charging.
            measured_load['gen_12v_aux_a'] = request.protected_startup.input_w * .78 / 12.0
        # After a failed power admission, retain the requested load estimate.
        # Using the now-unpowered module's 0 A as a new demand would invent retry oscillation.
        if budget.system_ok:
            load = measured_load
        rows.append({'ms': t, 'mode': request.rails, 'source': budget.source,
                     'aux_start_stage': request.aux_start_stage,
                     'budget_ok': budget.system_ok, 'source_a': budget.source_a,
                     'vsys_v': budget.vsys_v, 'system_w': system_w, 'lab_w': budget.lab_w,
                     'charge_w': budget.charge_w, 'command_permission': permits['analog_commands'],
                     'fpga_link': permits['fpga_link'],
                     'mezz_vsys': vm, 'mezz_3v3': v33, 'aux_v': v12,
                     'analog_aux_a': measured_load['gen_12v_aux_a'], 'budget_aux_a': aux_budget_a,
                     'gen_rails_ok': sample['gen_rails_ok'],
                     'generator': sample['generator_active'], 'sma_v': sample['sma_v'],
                     'adc_ready': sample['adc_ready'], 'ch1': sample['adc_codes'][0], 'ch2': sample['adc_codes'][1],
                     'i2c_ack': sample['i2c']['ack'], 'spi_conflict': sample['spi']['miso_contention']})
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / f'{name}.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    return rows


def generator_events(t):
    # Explicit held-command injection across AUX/PD loss; a new operator ARM follows K605 reset.
    relay = (605, True) if 120 <= t < 126 or 350 <= t < 356 else None
    if 310 <= t < 316:
        relay = (605, False)
    return Request(source=Source() if 170 <= t < 210 else Source(pd_v=9, pd_a=3),
                   rails='both', gen_evt=True, gen=110 <= t < 270 or t >= 330,
                   arm=110 <= t < 270 or t >= 330, relay=relay,
                   dac_code=15000 if 150 <= t < 170 or t >= 365 else 0x2000)


def scope_events(t, evt):
    return Request(rails='mezz', scope_evt=evt, scope=t >= 70, reset=125 <= t < 130,
                   relay=(606, True) if 155 <= t < 161 else None,
                   spi=('PLL', 'DMM') if 175 <= t < 185 else ('DMM',))


def battery_staged(t, ideal_idle=None):
    """Historical AUX-first sensitivity case, unavailable on the current latch chain."""
    stages = 'aux_raw' if t < 15 else 'aux' if t < 55 else 'both'
    return Request(source=Source(pack_v=4.10), rails=stages, staged=True, aux_idle_a=ideal_idle)


def battery_mezz_first(t, protected_startup=None, raw_startup=None, *, raw_ms=35, protected_ms=75):
    """Screen the wired stage order with ADC/PLL and the generator held idle."""
    stage = None if t < raw_ms else 'raw' if t < protected_ms else 'protected'
    return Request(source=Source(pack_v=4.10), rails='mezz' if t < protected_ms else 'both',
                   staged=True, aux_start_stage=stage,
                   protected_startup=protected_startup, raw_startup=raw_startup)


def staged_idle_window():
    """Boundary of the modeled 8 ms MEZZ cold interval with AUX already idle."""
    rows = []
    for emf in (3.5, 3.9, 4.1, 4.2):
        for resistance in (.08, .15):
            source = Source(pack_v=emf, pack_r=resistance)
            request = Request(source=source, rails='both', staged=True)
            stable_state = {'gen_12v_aux_a': 0., 'mezz_vsys_a': 0., 'mezz_3v3_a': 0.}
            _, cold_w, _ = port_step(request, stable_state, 0)
            available_w = pack_power(source)
            idle_w_per_amp = (port_step(request, dict(stable_state, gen_12v_aux_a=1.), 0)[1]
                              - cold_w)
            limit = (available_w - cold_w) / idle_w_per_amp
            # A negative margin already fails with zero AUX idle current.
            maximum = limit if limit >= 0 else None
            if maximum is not None:
                for delta, expected in ((-1e-6, True), (1e-6, False)):
                    load = dict(stable_state, gen_12v_aux_a=max(0., maximum + delta))
                    assert port_step(request, load, 0)[0].system_ok == expected
            rows.append({'pack_emf_v': emf, 'assumed_loop_ohm': resistance,
                         'available_w': available_w, 'zero_idle_demand_w': cold_w,
                         'zero_idle_margin_w': available_w - cold_w,
                         'maximum_aux_idle_ma': maximum * 1000 if maximum is not None else None})
    return rows


def handover(t):
    source = Source(pd_v=9, pd_a=3, pack_v=3.50) if t < 170 else Source(pack_v=3.50)
    return replace(generator_events(t), source=source, rails='both' if t < 185 else 'off')


def run(directory, *, scope_revision="legacy", gain_monitor=False, negative_converter=None,
        raw_converter=None, mezz_switch=None, kelvin_load_ma=None, positive_regulator=None,
        sink_path_a=None):
    raw_ms = max(35, ceil(mezz_switch['slow_ramp_ms']) + 28) if mezz_switch else 35
    raw_startup = None
    if raw_converter:
        raw_startup = RawStartup(raw_converter['upper_raw_start_dc_input_w'],
                                 ceil(raw_converter['raw_voltage_ready_target_ms_before_supervisor']) + 28)
    protected_ms = raw_ms + raw_startup.qualification_ms if raw_startup else max(75, raw_ms + 40)
    protected_startup = None
    if negative_converter:
        bounds = negative_converter['bounds']
        # Include the modeled settling time of the positive driver rail.
        port_ramp_ms = ceil(12.4 / .051) if raw_converter else 0
        protected_startup = ProtectedStartup(bounds['battery_increment_w'][1],
                                             bounds['commanded_slew_v_per_ms'][0],
                                             port_ramp_ms,
                                             port_ramp_ms + ceil(bounds['soft_start_ms'][1]) + 30)
    protected_screen_w = protected_startup.input_w if protected_startup else PROTECTED_AUX_COLD_ENVELOPE_W
    wired_duration = (protected_ms + 50 if protected_startup is None
                      else protected_ms + protected_startup.qualification_ms + 20)
    def wired_profile(t):
        return battery_mezz_first(t, protected_startup, raw_startup, raw_ms=raw_ms, protected_ms=protected_ms)

    def sine_profile(t, source):
        relay = (605, True) if wired_duration + 10 <= t < wired_duration + 16 else None
        return replace(wired_profile(t), source=source, gen_evt=True, generator_profile="sine",
                       relay=relay, gen=t >= wired_duration, arm=t >= wired_duration,
                       dac_code=13500 if t >= wired_duration + 25 else 0x2000)

    situations = {
        'pd_gen_loss_and_manual_restart': (generator_events, 375),
        'pd_handover_to_low_battery_load_shed': (handover, 230),
        'gen_external_25v_conflict_and_held_request': (lambda t: replace(
            generator_events(t), external_v=25 if 155 <= t < 163 else None), 170),
        'scope_base': (lambda t: scope_events(t, False), 195),
        'scope_evt_power_cycle': (lambda t: Request(
            rails='mezz', scope_evt=True, scope=70 <= t < 210 or t >= 215,
            source=Source() if 110 <= t < 130 else Source(pd_v=9, pd_a=3)), 250),
        'scope_evt_and_dmm_spi_collision': (lambda t: scope_events(t, True), 195),
        'battery_shared_en': (lambda t: Request(source=Source(pack_v=4.10), rails='both'), 90),
        'battery_staged_measured_idle_required': (battery_staged, 125),
        'battery_staged_sensitivity_10ma': (lambda t: battery_staged(t, 0.01), 125),
        'battery_wired_mezz_first': (wired_profile, wired_duration),
        'pd_15v_combined_lab_charge_competition': (lambda t: Request(
            source=Source(pd_v=15, pd_a=2), rails='both', scope_evt=True, gen_evt=True,
            gen=t >= 110, arm=t >= 110, scope=t >= 70, lab_w=20, charge_w=4,
            relay=(605, True) if 140 <= t < 146 else None, dac_code=15500 if t >= 160 else 0x2000), 190),
        'mezz_unplugged_i2c': (lambda t: Request(rails='both', attached=False), 85),
    }
    if raw_startup and protected_startup:
        situations['battery_wired_sine'] = (
            lambda t: sine_profile(t, Source(pack_v=4.10)), wired_duration + 35)
        pd_source = (Source(pd_v=15, pd_a=1.5, sink_path_a=sink_path_a)
                     if sink_path_a is not None else Source(pd_v=9, pd_a=3))
        situations['pd_wired_sine'] = (lambda t: sine_profile(t, pd_source), wired_duration + 35)
    traces = {
        name: simulate(directory, name, profile, duration, scope_revision=scope_revision,
                       gain_monitor=gain_monitor,
                       kelvin_load_ma=None if name.startswith(('battery_staged_', 'battery_shared_')) else kelvin_load_ma,
                       positive_regulator=positive_regulator if '_wired_' in name else None)
        for name, (profile, duration) in situations.items()
    }
    gen = traces['pd_gen_loss_and_manual_restart']
    hand = traces['pd_handover_to_low_battery_load_shed']
    conflict = traces['gen_external_25v_conflict_and_held_request']
    base, evt = traces['scope_base'], traces['scope_evt_and_dmm_spi_collision']
    cycle = traces['scope_evt_power_cycle']
    shared = traces['battery_shared_en']
    staged = traces['battery_staged_measured_idle_required']
    reduced = traces['battery_staged_sensitivity_10ma']
    wired = traces['battery_wired_mezz_first']
    wired_budget = pack_power(wired_profile(protected_ms).source)
    protected_row = wired[protected_ms]
    protected_aux_headroom = wired_budget - (protected_row['system_w'] - protected_screen_w)
    combined = traces['pd_15v_combined_lab_charge_competition']
    unplugged = traces['mezz_unplugged_i2c']
    checks = {
        'generator_output_starts_after_contact_and_midscale': gen[160]['generator'] and gen[160]['sma_v'] > 0,
        'lost_pd_opens_generator_and_held_request_does_not_restart': not any(row['generator'] for row in gen[170:350]),
        'only_fresh_arm_and_reset_contact_restore_output': gen[-1]['generator'],
        'low_pack_cannot_carry_generator_and_main_recovers_after_shedding': (
            hand[169]['generator'] and not hand[170]['budget_ok'] and not hand[170]['generator']
            and hand[185]['source'] == 'battery' and hand[185]['budget_ok']),
        'sma_external_conflict_isolates_and_does_not_resume_on_removal': (
            conflict[154]['generator'] and not conflict[155]['generator'] and conflict[155]['sma_v'] > 24
            and not conflict[-1]['generator']),
        'base_scope_remains_isolated': all(row['ch1'] is None and row['ch2'] is None for row in base),
        'evt_scope_feeds_both_channels_and_dmm_select_blocks_ch1_only': (evt[100]['ch1'] is not None
            and evt[100]['ch2'] is not None and evt[170]['ch1'] is None and evt[170]['ch2'] is not None),
        'warm_reset_blocks_new_analog_commands': all(not row['command_permission'] for row in evt[125:130]),
        'warm_reset_requalifies_supervisor': (not any(row['command_permission'] for row in evt[130:138])
                                            and evt[138]['command_permission']),
        'power_cycle_requalifies_link_before_scope_data': (
            all(row['adc_ready'] for row in cycle[100:110])
            and all(row['source'] == 'off' for row in cycle[110:130])
            and all(row['budget_ok'] for row in cycle[130:138])
            and all(not row['fpga_link'] and not row['command_permission']
                    and row['ch1'] is None and row['ch2'] is None for row in cycle[110:138])
            and cycle[138]['fpga_link']
            and cycle[209]['adc_ready']
            and all(row['ch1'] is None and row['ch2'] is None for row in cycle[138:215])
            and cycle[-1]['ch1'] is not None and cycle[-1]['ch2'] is not None),
        'two_concurrent_spi_miso_drivers_detected': evt[180]['spi_conflict'] and not evt[190]['spi_conflict'],
        'battery_shared_cold_start_overload_detected': all(not row['budget_ok'] for row in shared),
        'staged_55ma_idle_overload_detected': staged[54]['budget_ok'] and not staged[55]['budget_ok'],
        'staged_10ma_sensitivity_passes_cold_screen': (all(row['budget_ok'] for row in reduced[55:])
                                                       and reduced[-1]['gen_rails_ok']),
        'wired_order_checks_aux_with_mezz_already_powered': (
            all(row['budget_ok'] and row['mezz_vsys'] > 3.5 and row['aux_v'] == 0
                for row in wired[:protected_ms])
            and wired[raw_ms]['aux_start_stage'] == 'raw'
            and protected_row['aux_start_stage'] == 'protected'
            and protected_row['system_w'] > 2.754 + protected_screen_w
            and protected_row['budget_ok'] == (protected_row['system_w'] <= wired_budget)),
        'pd_joint_case_sheds_lab_or_charge': combined[-1]['budget_ok'] and combined[-1]['lab_w'] < 20
            and combined[-1]['charge_w'] < 4 and combined[-1]['generator'],
        'unplugged_analog_target_never_acks': not any(row['i2c_ack'] for row in unplugged) and gen[150]['i2c_ack'],
    }
    # Startup current is unaffected by an idle-current assumption. After
    # startup the upstream budget must use the endpoint's previous sample.
    checks['aux_idle_assumption_matches_endpoint'] = (
        reduced[16]['analog_aux_a'] == staged[16]['analog_aux_a'] > 0.055
        and reduced[54]['analog_aux_a'] == reduced[55]['budget_aux_a'] == 0.010
        and staged[54]['analog_aux_a'] == staged[55]['budget_aux_a'] == 0.055)
    if protected_startup:
        first_possible_driver_ms = protected_ms + ceil(10.0 / protected_startup.negative_slew_v_per_ms) - 1
        checks['protected_aux_start_retains_mezz_and_qualifies_driver'] = (
            all(row['budget_ok'] for row in wired)
            and not any(row['gen_rails_ok'] for row in wired[:first_possible_driver_ms])
            and wired[-1]['gen_rails_ok'])
    if raw_startup and protected_startup:
        for name in ('battery_wired_sine', 'pd_wired_sine'):
            rows = traces[name]
            checks[name + '_permits_fresh_arm_after_qualification'] = (
                all(row['budget_ok'] for row in rows)
                and not any(row['generator'] for row in rows[:wired_duration + 10])
                and rows[-1]['generator'] and rows[-1]['sma_v'] > 0)
    return {'checks': checks, 'staged_mezz_start_with_aux_idle': staged_idle_window(),
            'battery_startup_assumptions': {
                'staged_mezz_start_with_aux_idle': 'Historical AUX-first sensitivity, not the native latch order.',
                'battery_wired_mezz_first': 'MEZZ-first order with a separate budget for each rail.',
                'raw_case': 'Component corner envelope' if raw_startup else 'Historical lumped 8 ms screen',
                'protected_case': ('Converter corner envelope with linear voltage slew'
                                   if protected_startup else 'Historical lumped 8 ms screen'),
                'available_vsys_w': wired_budget,
                'protected_aux_headroom_w': protected_aux_headroom,
                'protected_aux_screen_w': protected_screen_w,
                'raw_command_ms': raw_ms,
                'protected_command_ms': protected_ms,
                'wired_pd_source': asdict(pd_source) if raw_startup and protected_startup else None,
            },
            'scope_revision': scope_revision, 'step_ms': 1, 'scenarios': {
        name: {'duration_ms': len(rows), 'max_demand_w': max(row['system_w'] for row in rows),
               'source_overload_steps': sum(not row['budget_ok'] and row['source'] != 'off' for row in rows),
               'source_off_steps': sum(row['source'] == 'off' for row in rows),
               'last': rows[-1], 'trace': f'{name}.csv'} for name, rows in traces.items()}}
