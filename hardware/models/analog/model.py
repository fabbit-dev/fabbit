"""Port-level and time-domain model of Fabbit's analog mezzanine (Rev. A)."""

from dataclasses import dataclass
from math import exp, pi, sin, sqrt

DAC_MID = 0x2000
DAC_FS = 8192
GEN_TARGET_VPP = 4.8
RELAY_PULSE_S = 0.033


def clip(value, lo, hi):
    return min(hi, max(lo, value))


def rc(previous, target, seconds, tau):
    return target + (previous - target) * exp(-seconds / tau)


def parallel(left, right):
    return left * right / (left + right)


def dac_fraction(code):
    if not isinstance(code, int) or not 0 <= code < 2 * DAC_FS:
        raise ValueError("DAC code must be a 14-bit unsigned integer")
    return (code - DAC_MID) / DAC_FS


def generator_ac(frequency_hz, *, evt=False, ron_ohm=10.0, cap_pf=24.0,
                 dac_scale=1.0, load_ohm=50.0, clock_hz=100e6, clamp_pf=12.0):
    """Symmetric four-L ladder, driver switch R/C and DAC zero-order hold."""
    jw = 2j * pi * frequency_hz
    zin = parallel(4990, (220 + 1 / (jw * 1.2e-12)) / 3)
    switch_cap = 1 / (jw * cap_pf * 1e-12)
    drain_in = parallel(zin, switch_cap)
    switch_in = parallel(ron_ohm + drain_in, switch_cap)
    load = parallel(49.9, switch_in)
    last = 270e-9 * jw + load
    transfer = load / last
    for inductance in (470e-9, 470e-9, 270e-9):
        shunted = parallel(last, 1 / (jw * 82e-12))
        last = inductance * jw + shunted
        transfer *= shunted / last
    transfer *= last / (49.9 + last)
    transfer *= drain_in / (ron_ohm + drain_in) / (1 + jw * 220 * 1.2e-12)

    port = parallel(load_ohm, 1 / (jw * 10e-12))
    switch_source = parallel(121 + 3 * port, switch_cap)
    switch_drain = parallel(ron_ohm + switch_source, 1 / (jw * (cap_pf + clamp_pf) * 1e-12))
    transfer_out = (
        switch_drain / (20.2 + switch_drain)
        * switch_source / (ron_ohm + switch_source)
        * (3 * port) / (121 + 3 * port)
        * load_ohm / (load_ohm + 0.1)
    )
    angle = pi * frequency_hz / clock_hz
    gain = 1 + 806 / (133 if evt else 154)
    amp_peak = 1.749 * gain * dac_scale * abs(transfer) * abs(sin(angle) / angle)
    return {"sma_vpp": 2 * amp_peak * abs(transfer_out), "ths_peak_v": amp_peak,
            "zout_lf_ohm": (20.2 + 121 + ron_ohm) / 3 + 0.1}


def dmm_dc(ch1_v, avdd_v=5.0):
    """DC nodal calculation using R1001–04 and R1010–14."""
    conductance = 1 / 39_200 + 1 / 2_000 + 1 / 2_100
    division = 249_000 / 9_989_000
    sense = 2.5 + (ch1_v - 2.5) * division
    ain0 = (sense / 39_200 + avdd_v / 2_000) / conductance
    ain1 = (2.5 / 39_200 + avdd_v / 2_000) / conductance
    diff = ain0 - ain1
    code = clip(round(diff / (2.048 / 16) * (2**23)), -(2**23), 2**23 - 1)
    return {"differential_v": diff, "raw_code": code, "common_mode_v": (ain0 + ain1) / 2}


def dmm_high_r(resistance_ohm, contact_ohm=0.05, isolation_ohm=1e9, open_paths=2):
    """Biased voltage-divider mode, shunt leakage to scope via isolated contacts."""
    effective = parallel(resistance_ohm + contact_ohm, open_paths * isolation_ohm + 1e6)
    voltage = 2.5 * effective / (9_989_000 + effective)
    return {"dut_v": voltage, "excitation_a": (2.5 - voltage) / 9_989_000,
            "estimated_ohm": 9_989_000 * voltage / (2.5 - voltage), **dmm_dc(voltage)}


SCOPE_FIXED_X10 = "compensated-fixed-x10"
SCOPE_REVISIONS = ("legacy", "compensated", SCOPE_FIXED_X10)
SCOPE_X10_CAPS = {"compensated": (10, 270, 12), SCOPE_FIXED_X10: (6.8, 180, 2.2)}


def scope_channel(input_v, direct, avdd_v=1.8, *, revision="legacy", high_gain=False, bias_v=None):
    """Static settled front end; digital clipping uses the HMCAD1511 2 Vpp scale."""
    if revision not in SCOPE_REVISIONS:
        raise ValueError(f"Unknown scope revision: {revision}")
    divider = 1 if direct else 0.1
    fda_gain = 1
    gain_resistor = 147 if high_gain else 715
    if revision in SCOPE_X10_CAPS:
        upper, lower = (665e3, 332e3) if direct else (976e3, 32.4e3)
        divider = lower / (upper + lower)
        gain_resistor += 15  # selected gain-switch path
        fda_gain = 402 / 178
    gain = 499 / gain_resistor
    if bias_v is None:
        bias_v = 0.30 if revision == "legacy" else 0.65 * gain / (1 + gain)
    buf = clip(0.65 + 0.98 * input_v * divider, -5.0, 5.0)
    amp = clip(bias_v + (bias_v - buf) * gain, -3.3, 3.3)
    leg_factor = 1 / (1 + 40.2 / parallel(53.6, 4.5 + 2200)) * 2200 / 2204.5
    vocm = 1.649 * avdd_v / 2
    plus = leg_factor * clip(vocm + fda_gain * amp / 2, 0, 2.8)
    minus = leg_factor * clip(vocm - fda_gain * amp / 2, 0, 2.8)
    code = clip(round(128 + (256 / 2.0) * (plus - minus)), 0, 255)
    return {"adc_code": code, "p_v": plus, "n_v": minus, "buffer_v": buf, "opa_v": amp}


def clock_input(frequency_hz, loss_db=0.8, dvdd_v=1.8, power_dbm=3.5):
    """LMX equal anti-phase 50-ohm arms with the split ADC termination."""
    arm_rms = sqrt(50 * 1e-3 * 10 ** ((power_dbm - loss_db) / 10))
    differential_vpp = 4 * sqrt(2) * arm_rms
    half_swing = differential_vpp / 4
    return {"frequency_hz": frequency_hz, "differential_vpp": differential_vpp,
            "min_pin_v": dvdd_v / 2 - half_swing, "max_pin_v": dvdd_v / 2 + half_swing,
            "amplitude_ok": differential_vpp >= 1.5}


def i2c_bus(rail_v, *, rate_hz=400_000, cap_a_f=180e-12, cap_b_f=180e-12):
    """30–70% rise time on the 1.40k pull-up and TCA9802 current-source side."""
    side_a = 0.8473 * 1400 * cap_a_f
    side_b = 0.4 * rail_v * cap_b_f / 2.2e-3
    limit = 300e-9 if rate_hz == 400_000 else 1000e-9
    return {"side_a_s": side_a, "side_b_s": side_b, "limit_s": limit,
            "timing_ok": max(side_a, side_b) <= limit}


@dataclass
class Inputs:
    # J101.1–4, .70, .79/.80 are separate electrical ports.
    mezz_vsys_v: float = 0.0
    gen_12v_aux_v: float = 0.0
    mezz_3v3_v: float | None = None  # None selects a valid proxy when MEZZ_VSYS is up
    scope_enable: bool = False
    scope_gain_rail_fault: bool = False
    gen_request: bool = False
    gen_arm: bool = False
    chip_reset: bool = False
    dac_code: int = DAC_MID
    dac_clock: bool = True
    ch1_v: float = 0.0
    ch2_v: float = 0.0
    sma_external_v: float | None = None
    sma_source_ohm: float = 0.05
    sma_load_ohm: float = 50.0
    scope_evt: bool = False
    generator_evt: bool = False
    generator_profile: str = "square"
    generator_code_limit: int = 6963  # example bounded signed profile
    cal_loopback_fitted: bool = False
    cal_eeprom_wp_link_fitted: bool = False
    i2c_rate_hz: int = 400_000
    i2c_address: int | None = None
    ref_25m: bool = True
    pll_configured: bool = True
    adc_configured: bool = True
    adc_powerdown: bool = False  # programmed idle/power-down independent of U1502 PD
    fpga_ready: bool = True
    iso_en: bool = True
    scope_arm: bool | None = None  # None ties the model controller's ARM to scope_enable
    selected_spi: tuple[str, ...] = ()
    relay_wake: bool = False
    relay_command: tuple[int, bool] | None = None
    dmm_resistance_ohm: float | None = None
    # Optional calibrated/sensitivity assumption, applied only to powered idle.
    aux_idle_a: float = 0.055
    kelvin_5v_a: float = 0.0
    kelvin_3v3_a: float = 0.0
    base_positive_target_v: float = 5.0
    base_positive_tau_s: float = 0.001
    gen_failed_rail: str | None = None
    gen_negative_slew_v_per_ms: float | None = None
    scope_input_fault: bool = False
    pll_mhz: float = 375.0
    scope_high_gain: tuple[bool, bool] = (False, False)
    scope_bias_v: tuple[float | None, float | None] = (None, None)


def load_estimate(u, *, adc_pd=True, driver_pg=False, generator_active=False, relay_active=False):
    """Port-plane screen from the handoff budget, before mainboard conversion losses."""
    v33 = u.mezz_3v3_v if u.mezz_3v3_v is not None else (3.3 if u.mezz_vsys_v >= 3 else 0)
    vm = u.mezz_vsys_v
    # Inrush of mainboard converter capacitors belongs in the upstream model.
    # +5V_A is regulated from the 6.46 V preregulator with an 80% conversion model.
    active_w = (2.14 if adc_pd else 3.08) + u.kelvin_5v_a * 6.46 / .80
    mezz_w = 0 if vm <= 2.45 else active_w * clip((vm - 2.45) / 0.1, 0, 1)
    overhead_a = 0.101 * clip(vm / 2, 0, 1)
    v33_a = (0.15 + u.kelvin_3v3_a if v33 > 0 else 0) + (v33 / 90.8 if relay_active else 0)
    if u.gen_12v_aux_v < 11.6:
        aux_a = 0.0
    elif not driver_pg:
        aux_a = 0.374
    elif not generator_active:
        aux_a = u.aux_idle_a
    else:
        aux_w = {"sine": 2.2021, "square": 2.5255}[u.generator_profile]
        aux_a = aux_w / u.gen_12v_aux_v
    return {"mezz_vsys_a": mezz_w / vm + overhead_a if vm > 0 else 0.0,
            "gen_12v_aux_a": aux_a, "mezz_3v3_a": v33_a}


class Analog:
    """One module, including latching contacts and separate interlocks."""

    def __init__(self, *, scope_revision="legacy", gain_monitor=False):
        if scope_revision not in SCOPE_REVISIONS:
            raise ValueError(f"Unknown scope revision: {scope_revision}")
        self.scope_revision = scope_revision
        self.gain_monitor = gain_monitor
        self.gain_valid_time = 0.0
        self.vp5 = self.vn5 = self.avdd = self.dvdd = self.vlmx = 0.0
        self.p9 = self.n9 = self.raw_n = 0.0
        self.base_time = self.adc_time = self.pll_time = self.por3v3_time = 0.0
        self.amp_ready_time = self.amp_hold = self.mid_time = 0.0
        self.amp_run = self.arm_latched = self.generator_active = False
        self.scope_latched = self.old_scope_arm = False
        self.old_arm = self.old_request = self.old_wake = False
        self.contacts = [False] * 7
        self.relay_left = 0.0
        self.relay_motion_left = 0.0
        self.relay_pending = None
        self.ac_offset = [0.0, 0.0]
        self.last_code = DAC_MID

    def step(self, dt_s, u):
        """Advance with constant inputs over dt_s. Use smaller steps around edges."""
        if dt_s <= 0:
            raise ValueError("dt_s must be positive")
        if u.relay_command is not None and not 601 <= u.relay_command[0] <= 607:
            raise ValueError("relay number must be 601 through 607")
        dac_fraction(u.dac_code)
        v33 = u.mezz_3v3_v
        if v33 is None:
            v33 = 3.3 if u.mezz_vsys_v >= 3.0 else 0.0
        power = u.mezz_vsys_v >= 2.75
        self.por3v3_time = self.por3v3_time + dt_s if v33 >= 2.79 else 0.0
        self.vp5 = rc(self.vp5, u.base_positive_target_v if power else 0, dt_s,
                      u.base_positive_tau_s if power else .001)
        self.vn5 = rc(self.vn5, 5 if power else 0, dt_s, 0.001)
        self.avdd = rc(self.avdd, 1.8 if power else 0, dt_s, 0.003 if power else 20e-6)
        self.dvdd = rc(self.dvdd, 1.8 if power else 0, dt_s, 0.001)
        self.vlmx = rc(self.vlmx, clip(u.mezz_vsys_v - 0.145, 0, 3.3), dt_s, 0.001)
        base_window = self.vp5 >= 4.735 and self.vn5 >= 4.838 and power
        base_ok = base_window and self.por3v3_time >= 0.020
        adc_threshold = 3.13 if self.adc_time >= 0.020 else 3.34
        adc_window = u.mezz_vsys_v >= adc_threshold and min(self.avdd, self.dvdd) >= 1.70
        self.adc_time = self.adc_time + dt_s if adc_window else 0.0
        adc_hardware_pd = self.adc_time < 0.020
        adc_pd = adc_hardware_pd or u.adc_powerdown
        pll_window = self.vlmx >= (3.12 if self.pll_time >= 0.020 else 3.194)
        self.pll_time = self.pll_time + dt_s if pll_window else 0.0

        aux = 11.6 <= u.gen_12v_aux_v <= 12.4
        if aux and u.gen_negative_slew_v_per_ms is not None:
            self.raw_n = min(10.67, self.raw_n + 1000 * u.gen_negative_slew_v_per_ms * dt_s)
        else:
            self.raw_n = rc(self.raw_n, 10.67 if aux else 0, dt_s, 0.0025)
        n_target = 9.0 if aux and self.raw_n > 9.7 and u.gen_failed_rail != "n" else 0.0
        p_target = 9.0 if aux and self.raw_n > 10.0 and u.gen_failed_rail != "p" else 0.0
        self.n9 = rc(self.n9, n_target, dt_s, 0.001 if n_target else 0.001 / (50 if u.gen_failed_rail == "n" else 1))
        self.p9 = rc(self.p9, p_target, dt_s, 0.0109 if p_target else 0.001 / (50 if u.gen_failed_rail == "p" else 1))
        driver_pg = aux and 8.095 <= min(self.n9, self.p9) and max(self.n9, self.p9) <= 9.5
        if driver_pg:
            self.amp_hold = 20e-6
        else:
            self.amp_hold = max(0, self.amp_hold - dt_s)
        self.amp_run = self.amp_hold > 0
        self.amp_ready_time = self.amp_ready_time + dt_s if self.amp_run else 0.0
        amp_ready = self.amp_ready_time >= 9e-6
        gen_rails = base_ok and driver_pg and amp_ready and power
        self._relay(dt_s, u, v33)
        generator = self._generator(dt_s, u, gen_rails)
        scope = self._scope(dt_s, u, base_ok, adc_pd, generator["protected_output_v"])
        iso_ok = u.iso_en and not u.chip_reset and v33 >= 2.79
        dmm_spi = base_ok and iso_ok
        scope_i2c = u.scope_evt and v33 >= 2.79
        buses = i2c_bus(v33, rate_hz=u.i2c_rate_hz)
        addresses = {0x21, 0x57} if iso_ok and self.por3v3_time >= 350e-6 else set()
        if addresses and scope_i2c:
            addresses.add(0x38)  # TCA9534A base address, all address pins strapped low
        drivers = [name for name in u.selected_spi if (
            (name == "PLL" and scope["pll_ce"] and iso_ok) or (name == "DMM" and dmm_spi)
        )]
        # HMCAD1511 uses a write-only control interface.
        dmm = None
        if dmm_spi and self.contacts[5]:
            dmm = dmm_high_r(u.dmm_resistance_ohm) if u.dmm_resistance_ohm is not None else dmm_dc(u.ch1_v, self.vp5)
        return {
            "mezz_3v3_v": v33, "ana_base_rails_ok": base_ok,
            "rails_v": {"+5V_A": self.vp5, "-5V_A": -self.vn5,
                        "1V8_AVDD": self.avdd, "1V8_DVDD": self.dvdd, "3V3_LMX": self.vlmx,
                        "3V1_DAC": clip(u.mezz_vsys_v - 0.15, 0, 3.1),
                        "GEN_DRV_P9": self.p9, "GEN_DRV_N9": -self.n9},
            "gen_drv_pg": driver_pg, "amp_run": self.amp_run, "amp_ready": amp_ready,
            "gen_rails_ok": gen_rails, "adc_pd": adc_pd, "adc_hardware_pd": adc_hardware_pd,
            "relay_contacts": dict(zip(range(601, 608), self.contacts)),
            "relay_nsleep": self.relay_left > 0,
            "relay_coil_a": v33 / 90.8 if self.relay_left > 0 and self.relay_pending else 0.0,
            "dmm_spi_ready": dmm_spi, "dmm": dmm, "drdy_drive_enabled": dmm_spi,
            "i2c": {**buses, "ack": buses["timing_ok"] and u.i2c_address in addresses,
                    "eeprom_write_allowed": 0x57 in addresses and u.cal_eeprom_wp_link_fitted},
            "spi": {"miso_driver": drivers[0] if len(drivers) == 1 else None, "miso_contention": len(drivers) > 1,
                    "adc_cs_allowed": iso_ok and self.dvdd >= 1.7},
            "loads": load_estimate(u, adc_pd=adc_pd, driver_pg=driver_pg,
                                   generator_active=generator["generator_active"], relay_active=self.relay_left > 0),
            **generator, **scope,
        }

    def _relay(self, dt_s, u, v33):
        if v33 < 2.79:
            self.relay_left = self.relay_motion_left = 0.0
            self.relay_pending = None
        if u.relay_wake and not self.old_wake and self.por3v3_time >= 0.093 and u.iso_en and not u.chip_reset:
            self.relay_left = RELAY_PULSE_S
            self.relay_pending = u.relay_command
            self.relay_motion_left = 0.003
        self.old_wake = u.relay_wake
        active_dt = min(dt_s, self.relay_left)
        if active_dt and self.relay_pending:
            self.relay_motion_left -= active_dt
            if self.relay_motion_left <= 0:
                relay, move = self.relay_pending
                if relay != 607 or u.cal_loopback_fitted:
                    self.contacts[relay - 601] = move
        self.relay_left = max(0.0, self.relay_left - dt_s)
        if self.relay_left == 0:
            self.relay_pending = None

    def _generator(self, dt_s, u, gen_rails):
        fresh_arm = u.gen_arm and not self.old_arm
        fresh_request = u.gen_request and not self.old_request
        self.old_arm, self.old_request = u.gen_arm, u.gen_request
        external = u.sma_external_v
        precheck = external is None or abs(external) < 6.0
        safe = gen_rails and precheck and not u.chip_reset
        # U811 asynchronously clears U810 when raw GEN_EN is low, even
        # if the conditioned clock input stays high through a short pulse.
        if not safe or not u.gen_request:
            self.arm_latched = self.generator_active = False
            self.mid_time = 0.0
            self.last_code = DAC_MID
        if safe and u.gen_request and fresh_arm:
            self.arm_latched = True
        code_clock = self.arm_latched and u.dac_clock and u.gen_request
        # Wake DAC at K605 RESET, clock midscale and wait before connecting SMA.
        if code_clock and (not self.contacts[4] or self.generator_active):
            self.last_code = u.dac_code
        if not self.contacts[4]:
            if code_clock:
                self.mid_time = self.mid_time + dt_s if self.last_code == DAC_MID else 0.0
            if safe and self.arm_latched and fresh_request:
                self.generator_active = True  # ADG closed, SMA contact remains open
        if not self.generator_active and self.contacts[4]:
            self.mid_time = 0.0
        if self.contacts[4] and self.mid_time < 5e-6:
            self.generator_active = False
        fraction = dac_fraction(self.last_code)
        if u.generator_evt:
            limit = clip(u.generator_code_limit, 0, DAC_FS - 1) / DAC_FS
            fraction = clip(fraction, -limit, limit)
        drive = clip(fraction * 1.749 * 0.4975 * (1 + 806 / (133 if u.generator_evt else 154)),
                     -max(self.n9 - 1.7, 0), max(self.p9 - 1.7, 0))
        zout = (20.2 + 121 + 10) / 3 + 0.10
        rout = u.sma_load_ohm
        protected = drive if self.generator_active else None
        port = None
        if self.contacts[4] and protected is not None:
            port = drive * rout / (rout + zout)
            if external is not None:
                port = (drive / zout + external / u.sma_source_ohm) / (1 / zout + 1 / rout + 1 / u.sma_source_ohm)
                if abs(port - drive) > (3.15 if u.generator_evt else 2.95):
                    self.arm_latched = self.generator_active = False
                    protected, port = None, None
        if port is None:
            port = 0.0 if external is None else external * rout / (rout + u.sma_source_ohm)
        return {"generator_active": self.generator_active and self.contacts[4], "generator_adg_on": self.generator_active,
                "gen_armed": self.arm_latched, "sma_v": port, "protected_output_v": protected,
                "sma_precheck_ok": precheck, "dac_latched_code": self.last_code}

    def _scope(self, dt_s, u, base_ok, adc_pd, calibration_v):
        iso_ok = u.iso_en and not u.chip_reset
        pll_ce = self.pll_time >= 0.020
        active_clock = pll_ce and u.scope_enable and u.ref_25m and u.pll_configured
        clock = clock_input(u.pll_mhz * 1e6, dvdd_v=self.dvdd) if active_clock else None
        adc_ready = not adc_pd and clock is not None and clock["amplitude_ok"] and u.adc_configured and u.fpga_ready and iso_ok
        fda_connected = u.scope_evt and self.avdd >= 1.76 and base_ok
        arm = u.scope_enable if u.scope_arm is None else u.scope_arm
        front_safe = u.scope_enable and fda_connected and iso_ok and not u.scope_input_fault
        if self.gain_monitor:
            # Valid-SENSE interval, using the slow CT-open release corner.
            # The normal supply ramp is represented by the rail model. A local
            # dropout or DNP link is injected independently of the common rail.
            valid = u.scope_evt and self.vp5 >= 4.75 and not u.scope_gain_rail_fault
            self.gain_valid_time = self.gain_valid_time + dt_s if valid else 0.0
            front_safe = front_safe and self.gain_valid_time >= 0.028
        if not front_safe:
            self.scope_latched = False
        if front_safe and arm and not self.old_scope_arm:
            self.scope_latched = True
        self.old_scope_arm = arm
        channels = []
        for i, raw in enumerate((u.ch1_v, u.ch2_v)):
            cal_enabled = u.cal_loopback_fitted and self.contacts[6] and calibration_v is not None
            if cal_enabled:
                raw = calibration_v * 1e6 / (1e6 + 4990)
            ac = self.contacts[2 * i]
            direct = self.contacts[2 * i + 1]
            ac_tau = 0.020
            if self.scope_revision in SCOPE_X10_CAPS:
                ac_tau = 20e-9 * (997e3 if direct else 1008.4e3)
            self.ac_offset[i] = rc(self.ac_offset[i], raw if ac else 0.0, dt_s, ac_tau if ac else 0.002)
            selected = raw - self.ac_offset[i] if ac else raw
            scope_present = adc_ready and self.scope_latched and (i != 0 or not self.contacts[5])
            channels.append(scope_channel(
                selected, direct, self.avdd, revision=self.scope_revision,
                high_gain=u.scope_high_gain[i], bias_v=u.scope_bias_v[i],
            ) if scope_present else None)
        return {"adc_ready": adc_ready, "fda_connected": fda_connected, "scope_front_active": self.scope_latched,
                "adc_codes": [row["adc_code"] if row else None for row in channels], "channels": channels,
                "pll_ce": pll_ce, "clock": clock, "lvds_enabled": adc_ready}
