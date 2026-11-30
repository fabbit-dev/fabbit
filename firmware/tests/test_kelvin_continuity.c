#include "kelvin_adc_model.h"

static void phase_sweep(void)
{
    uint32_t maximum = 0;
    for (unsigned transition = 0; transition < 4; transition++) {
        for (unsigned phase = 0; phase <= 1400; phase++) {
            bool closing = (transition & 1u) == 0;
            bool break_force = transition >= 2;
            adc_t a = {.cs = true, .ready = true, .shunt = 4915200, .next_shunt = 4915200,
                       .dut = closing ? 501350 : 481690, .next_dut = closing ? 481690 : 501350};
            if (break_force) {
                if (closing) a.shunt = 0;
                else a.next_shunt = 0;
            }
            dmm_selector_io_t io = {&a, reg, drive, cs, ready, ready, transfer, wait_us, NULL};
            dmm_selector_t d;
            kelvin_continuity_t s;
            dmm_selector_init(&d, io, true);
            d.target = DMM_EXPANSION;
            d.recovered = d.coil_requested = true;
            assert(kelvin_continuity_begin(&s, &d, miso_high));
            bool active = kelvin_continuity_read(&s, now_us) == KELVIN_CLOSED;
            assert(active != closing);
            a.change_at = a.now + phase;
            unsigned reads = 0;
            while (active != closing && reads++ < 6) {
                wait_us(&a, 20);  /* Assumed host scheduling delay. */
                active = kelvin_continuity_read(&s, now_us) == KELVIN_CLOSED;
            }
            assert(s.running && active == closing && a.now >= a.change_at);
            uint32_t delay = a.now - a.change_at;
            if (delay > maximum) maximum = delay;
        }
    }
    printf("5604 settled-input transitions, maximum software response %u us (modeled SPI/ADC)\n",
           (unsigned)maximum);
    assert(maximum < 5000);
}

typedef struct {
    adc_t *adc;
    bool off_measured;
    unsigned on_probes;
} ballast_startup_t;

static int32_t observe_ballast_startup(void *ctx, uint8_t mux, uint64_t started)
{
    ballast_startup_t *probe = ctx;
    (void)started;
    if (mux != 0x81) return mux == 5 ? probe->adc->shunt : probe->adc->dut;
    if (probe->adc->cfg[3] == 0x22) {
        probe->off_measured = true;
        return 8388607;
    }
    if (!probe->off_measured) return 5301600;
    ++probe->on_probes;
    /* Out of range, then in range with too much change, then steady. */
    if (probe->on_probes == 1) return 4000000;
    if (probe->on_probes == 2) return 4900000;
    return 5301600;
}

static void loaded_qualification(void)
{
    adc_t a = {.cs = true, .ready = true, .ain0_loaded = 5301600,
               .ain0_unloaded = 8388607, .require_ballast_settle = true};
    dmm_selector_io_t io = {&a, reg, drive, cs, ready, ready, transfer, wait_us, NULL};
    dmm_selector_t d;
    kelvin_continuity_t s;
    dmm_selector_init(&d, io, true);
    d.target = DMM_EXPANSION;
    d.recovered = d.coil_requested = true;
    ballast_startup_t probe = {.adc = &a};
    a.analog_context = &probe;
    a.analog_sample = observe_ballast_startup;
    assert(kelvin_continuity_begin_loaded(&s, &d, miso_high) && s.loaded && a.cfg[3] == 0x36);
    assert(probe.off_measured && probe.on_probes == 4);
    a.analog_sample = NULL;
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_INVALID && s.running);
    a.shunt = 4202496; /* 0.855 mA through R1. */
    a.dut = 411845;
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_CLOSED);
    assert(kelvin_continuity_end(&s) && !a.cfg[2] && !a.cfg[3] && !d.coil_requested);

    /* With a conducting DUT at entry, drop IDAC2 and retain legacy mode. */
    d.coil_requested = true;
    assert(kelvin_continuity_begin_loaded(&s, &d, miso_high) && !s.loaded && a.cfg[3] == 0x22);
    a.shunt = 4915200;
    a.dut = 481690;
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_CLOSED);
    assert(kelvin_continuity_end(&s));

    /* An open Force loop with no effective ballast lets AIN0 reach AVDD. */
    d.coil_requested = true;
    a.shunt = 0;
    a.ain0_loaded = 8388607;
    assert(!kelvin_continuity_begin_loaded(&s, &d, miso_high) && !s.running);
    assert(!a.cfg[2] && !a.cfg[3] && !d.coil_requested);

    /* A welded K3 leaves the load in circuit after IDAC2 is disabled. */
    d.coil_requested = true;
    a.ain0_loaded = a.ain0_unloaded = 5301600;
    assert(!kelvin_continuity_begin_loaded(&s, &d, miso_high) && !s.running);
    assert(!a.cfg[2] && !a.cfg[3] && !d.coil_requested);
}

int main(void)
{
    adc_t a = {.now = UINT32_MAX - 1000, .cs = true, .ready = true, .shunt = 4915200};
    dmm_selector_io_t io = {&a, reg, drive, cs, ready, ready, transfer, wait_us, NULL};
    dmm_selector_t d;
    kelvin_continuity_t s;
    dmm_selector_init(&d, io, true);
    d.recovered = true;
    assert(!kelvin_continuity_begin(&s, &d, miso_high));
    d.target = DMM_EXPANSION;
    d.coil_requested = true;
    assert(kelvin_continuity_begin(&s, &d, miso_high));
    a.dut = 481690; /* 29.4 ohm at 1 mA */
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_CLOSED && a.launches == 3);
    a.dut = 501350; /* 30.6 ohm */
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_OPEN && a.launches == 5);
    a.now += UINT64_C(1) << 32;
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_OPEN && a.launches == 8);
    a.dut = -8193;
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_INVALID);
    a.dut = 8388607;
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_INVALID);
    a.dut = 0;
    a.shunt = 0;
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_INVALID);
    unsigned launches = a.launches;
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_INVALID && s.running &&
           a.launches == launches + 1);
    a.shunt = 4915200;
    wait_us(&a, 500);
    launches = a.launches;
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_CLOSED && a.launches == launches + 3);
    a.dut = 491600; /* Below 30 ohms at the mean, but above it at the smaller shunt reading. */
    a.shunt = 4923200;
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_INVALID && s.running);
    a.dut = 492320; /* Exactly 30 ohms at both endpoints. */
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_OPEN);
    a.slow_us = 100;
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_INVALID && !s.running);
    a.slow_us = 0;
    assert(kelvin_continuity_begin(&s, &d, miso_high));
    a.corrupt = true;
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_INVALID);
    a.corrupt = false;
    assert(kelvin_continuity_begin(&s, &d, miso_high));
    a.stuck_high = true;
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_INVALID && !d.recovered);
    a.stuck_high = false;
    d.recovered = d.coil_requested = true;
    assert(kelvin_continuity_begin(&s, &d, miso_high));
    a.stuck_low = true;
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_INVALID && !d.recovered);
    a.stuck_low = false;
    d.recovered = d.coil_requested = true;
    assert(kelvin_continuity_begin(&s, &d, miso_high));
    assert(dmm_selector_request_coil(&d, false));
    assert(dmm_selector_request_coil(&d, true));
    launches = a.launches;
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_INVALID && !s.running);
    assert(a.launches == launches);
    assert(kelvin_continuity_begin(&s, &d, miso_high));
    dmm_selector_invalidate(&d);
    assert(kelvin_continuity_read(&s, now_us) == KELVIN_INVALID);
    d.recovered = d.coil_requested = true;
    assert(!kelvin_continuity_end(&s) && d.coil_requested);
    assert(kelvin_continuity_begin(&s, &d, miso_high));
    assert(kelvin_continuity_end(&s) && !d.coil_requested && !a.cfg[2] && !a.cfg[3]);
    phase_sweep();
    loaded_qualification();
    puts("PASS Kelvin continuity threshold, current window, clock wrap, timeout, readback and reset");
}
