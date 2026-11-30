#include "kelvin_high_r.h"

#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

typedef struct {
    uint64_t now, started;
    uint8_t regs[4];
    double load, fixture_leak_ns;
    int32_t return_code;
    bool high, ready, corrupt, stalled, force_fault, stale_adc;
    bool adc_active, drdy_stuck_high, drdy_stuck_low, ready_loss_on_poll;
    unsigned drdy_reads;
    unsigned conversions;
} fixture_t;

static bool ready(void *ctx) { return ((fixture_t *)ctx)->ready; }
static bool cs(void *ctx) { return ((fixture_t *)ctx)->high; }
static bool drive_cs(void *ctx, bool high) { ((fixture_t *)ctx)->high = high; return true; }
static uint64_t now(void *ctx) { return ((fixture_t *)ctx)->now; }
static bool miso_high(void *ctx)
{
    fixture_t *f = ctx;
    assert(!cs(ctx) && f->adc_active);
    if (f->ready_loss_on_poll)
        f->ready = false;
    return !f->drdy_stuck_low &&
           (f->drdy_stuck_high || !(f->regs[3] & 0x02) || f->now - f->started < 600);
}

static void wait(void *ctx, unsigned us)
{
    fixture_t *f = ctx;
    if (!f->stalled)
        f->now += us;
}

static bool write_reg(void *ctx, uint8_t address, uint8_t reg, uint8_t value)
{
    (void)value;
    return cs(ctx) && address == 0x22 && reg == 1;
}

static bool transfer(void *ctx, const uint8_t *tx, uint8_t *rx, size_t size)
{
    fixture_t *f = ctx;
    assert(!cs(ctx) && tx);
    switch (tx[0]) {
    case 0x43:
        assert(size == 5 && (tx[1] == 0x51 || tx[1] == 0x91 || tx[1] == 0xb1 || tx[1] == 0xe1));
        assert(tx[2] == 0xd0 && tx[3] == 0xc0 && (tx[4] == 0x00 || tx[4] == 0x02));
        memcpy(f->regs, tx + 1, sizeof f->regs);
        break;
    case 0x23:
        assert(size == 5);
        memcpy(rx + 1, f->regs, sizeof f->regs);
        if (f->corrupt)
            rx[3] ^= 1;
        break;
    case 0x08:
        assert(size == 1);
        assert(!f->adc_active);
        f->adc_active = true;
        f->started = f->now;
        f->conversions++;
        break;
    case 0x10:
        if (size == 5) {
            assert(!rx);
            f->adc_active = false;
            break;
        }
        assert(size == 4 && f->now - f->started >= 560);
        /* A legacy RDATA command can precede physical DRDY. */
        /* fall through */
    case 0x00: {
        assert(size == 4 && rx && f->adc_active);
        unsigned offset = tx[0] == 0x00 ? 0 : 1;
        if (offset == 0) {
            assert(tx[1] == 0 && tx[2] == 0 && tx[3] == 0);
            assert(f->now - f->started >= 600 && !miso_high(ctx));
            f->drdy_reads++;
        }
        f->adc_active = false;
        double load = f->load;
        if (f->force_fault && f->regs[0] == 0x91)
            load *= 0.5;
        double conductance = load > 0 ? 1.0 / load : 0.0;
        conductance += f->fixture_leak_ns * 1e-9;
        uint32_t code = conductance > 0.0
            ? (uint32_t)(8388608.0 / (1 + 4.7e6 * conductance))
            : 8388607;
        if (f->regs[0] == 0xb1 && !f->stale_adc)
            code = (uint32_t)f->return_code;
        if (f->regs[0] == 0x51)
            code -= f->return_code;
        if (f->regs[0] == 0xe1 && !f->stale_adc)
            code = 0;
        rx[offset] = code >> 16;
        rx[offset + 1] = code >> 8;
        rx[offset + 2] = code;
        break;
    }
    default: assert(false);
    }
    return true;
}

static bool standard(kelvin_high_r_t *s, fixture_t *f, kelvin_high_r_load_t kind,
                      double actual, double expected)
{
    f->load = actual;
    return kelvin_high_r_standard(s, kind, f->now, expected, 0.0005);
}

static void calibrate(kelvin_high_r_t *s, fixture_t *f)
{
    assert(standard(s, f, KELVIN_HIGH_R_STANDARD_LOW, 10e6, 10e6));
    assert(standard(s, f, KELVIN_HIGH_R_STANDARD_HIGH, 22e6, 22e6));
    assert(standard(s, f, KELVIN_HIGH_R_CHECK, 20e6, 20e6));
}

static void check_error_envelope(kelvin_high_r_t *s, fixture_t *f)
{
    /* Independent small shifts of both calibration standards and the DUT.
     * Each prequalified DUT must also meet the stated physical error bound. */
    unsigned checked = 0;
    for (int low = -1; low <= 1; ++low) {
        for (int high = -1; high <= 1; ++high) {
            f->return_code = low * 3200;
            assert(standard(s, f, KELVIN_HIGH_R_STANDARD_LOW, 10e6, 10e6));
            f->return_code = high * 3200;
            assert(standard(s, f, KELVIN_HIGH_R_STANDARD_HIGH, 22e6, 22e6));
            f->return_code = 0;
            assert(standard(s, f, KELVIN_HIGH_R_CHECK, 20e6, 20e6));
            for (int lift = -1; lift <= 1; ++lift) {
                for (int leakage = -1; leakage <= 1; ++leakage) {
                    kelvin_high_r_result_t result;
                    f->load = 19.5e6;
                    f->return_code = lift * 7550;
                    f->fixture_leak_ns = leakage * 0.40;
                    assert(kelvin_high_r_read(s, f->now, fabs(f->fixture_leak_ns), &result));
                    double error = fabs(result.ohms / f->load - 1);
                    assert(error <= result.relative_error_bound);
                    if (result.qualified) assert(error <= 0.01);
                    checked++;
                }
            }
            f->fixture_leak_ns = 0;
            f->return_code = 0;
        }
    }
    assert(checked == 81);
}

int main(void)
{
    fixture_t f = {.high = true, .ready = true, .now = UINT32_MAX - 500000};
    dmm_selector_io_t io = {&f, write_reg, drive_cs, cs, ready, ready, transfer, wait, NULL};
    dmm_selector_t d;
    kelvin_high_r_t s;
    kelvin_high_r_result_t result;
    dmm_selector_init(&d, io, true);
    assert(!kelvin_high_r_begin(&s, &d, now));
    d.target = DMM_EXPANSION;
    d.recovered = true;
    d.coil_requested = true;
    assert(!kelvin_high_r_begin_with_drdy(&s, &d, now, NULL));
    assert(kelvin_high_r_begin(&s, &d, now));
    calibrate(&s, &f);
    assert(kelvin_high_r_read(&s, f.now, 0.05, &result));
    assert(fabs(result.ohms - f.load) < 100 && !result.qualified &&
           isnan(result.relative_error_bound) && f.drdy_reads == 0);
    assert(kelvin_high_r_begin_with_drdy(&s, &d, now, miso_high));
    f.fixture_leak_ns = 1e9 / 3460.0;
    assert(!standard(&s, &f, KELVIN_HIGH_R_STANDARD_LOW, 10e6, 10e6) && !s.have_low);
    f.fixture_leak_ns = 0;
    assert(!standard(&s, &f, KELVIN_HIGH_R_STANDARD_HIGH, 22e6, 22e6));
    assert(!standard(&s, &f, KELVIN_HIGH_R_STANDARD_LOW, 10e6, INFINITY));
    assert(!kelvin_high_r_read(&s, f.now, 0.05, &result) && result.ohms == 0);
    unsigned calibration_start = f.drdy_reads;
    calibrate(&s, &f);
    f.load = 19.5e6;
    assert(kelvin_high_r_read(&s, f.now, 0.05, &result));
    assert(fabs(result.ohms - f.load) < 100 && result.qualified && f.drdy_reads - calibration_start == 20);
    assert(kelvin_high_r_read(&s, f.now, 0.45, &result) && result.qualified);
    /* 4.5 mV return lift is below the gross wiring-fault threshold, but the
     * independent FORCE and differential readings no longer justify ±1%. */
    f.fixture_leak_ns = 0.40;
    f.return_code = 7550;
    assert(kelvin_high_r_read(&s, f.now, 0.40, &result) && !result.qualified);
    assert(fabs(result.ohms / f.load - 1) > 0.01);
    f.fixture_leak_ns = 0;
    f.return_code = 0;
    assert(kelvin_high_r_read(&s, f.now, 0.50, &result) && !result.qualified);
    assert(kelvin_high_r_read(&s, f.now, -1, &result) && !result.qualified && isnan(result.relative_error_bound));
    assert(kelvin_high_r_read(&s, f.now, NAN, &result) && !result.qualified);
    assert(kelvin_high_r_read(&s, f.now, 1.0, &result) && !result.qualified);
    /* Emulate a 0.20 nS change in fixture conductance after calibration. */
    f.fixture_leak_ns = 0.20;
    assert(standard(&s, &f, KELVIN_HIGH_R_CHECK, 20e6, 20e6));
    assert(kelvin_high_r_read(&s, f.now, 0.30, &result) && !result.qualified);
    assert(result.relative_error_bound > 0.01);
    f.fixture_leak_ns = 0.0;
    assert(standard(&s, &f, KELVIN_HIGH_R_CHECK, 20e6, 20e6));
    assert(kelvin_high_r_read(&s, f.now, 0.30, &result) && result.qualified);
    assert(!kelvin_high_r_read(&s, f.now - 600000, 0.05, &result));
    f.load = 30e6;
    assert(!kelvin_high_r_read(&s, f.now, 0.05, &result));
    assert(!standard(&s, &f, KELVIN_HIGH_R_CHECK, 17e6, 20e6));
    assert(!kelvin_high_r_read(&s, f.now, 0.05, &result));
    f.load = 20e6;
    assert(standard(&s, &f, KELVIN_HIGH_R_CHECK, 20e6, 20e6));
    f.now += 16000000;
    assert(!kelvin_high_r_read(&s, f.now, 0.05, &result));
    assert(standard(&s, &f, KELVIN_HIGH_R_CHECK, 20e6, 20e6));
    /* 20 mV lift at SENSE_N passed the original 1%-FS FORCE/DUT test. */
    f.return_code = 33554;
    assert(!kelvin_high_r_read(&s, f.now, 0.05, &result) && !result.qualified);
    f.return_code = 0;
    assert(standard(&s, &f, KELVIN_HIGH_R_CHECK, 20e6, 20e6));
    f.force_fault = true;
    assert(!kelvin_high_r_read(&s, f.now, 0.05, &result));
    f.force_fault = false;
    assert(standard(&s, &f, KELVIN_HIGH_R_CHECK, 20e6, 20e6));
    f.load = 0;
    assert(!kelvin_high_r_read(&s, f.now, 0.05, &result));
    assert(kelvin_high_r_begin_with_drdy(&s, &d, now, miso_high));
    calibrate(&s, &f);
    f.stalled = true;
    assert(!kelvin_high_r_read(&s, f.now, 0.05, &result));
    f.stalled = false;
    assert(kelvin_high_r_begin_with_drdy(&s, &d, now, miso_high));
    calibrate(&s, &f);
    f.corrupt = true;
    assert(!kelvin_high_r_read(&s, f.now, 0.05, &result));
    f.corrupt = false;
    assert(kelvin_high_r_begin_with_drdy(&s, &d, now, miso_high));
    calibrate(&s, &f);
    f.stale_adc = true;
    assert(!kelvin_high_r_read(&s, f.now, 0.05, &result));
    f.stale_adc = false;
    assert(kelvin_high_r_begin_with_drdy(&s, &d, now, miso_high));
    calibrate(&s, &f);
    f.now = s.checked_us + 14900000;
    assert(!kelvin_high_r_read(&s, f.now, 0.05, &result) && !s.checked);
    f.now = s.calibrated_us + 59900000;
    assert(!standard(&s, &f, KELVIN_HIGH_R_CHECK, 20e6, 20e6));
    assert(!s.have_low && !s.calibrated);
    assert(standard(&s, &f, KELVIN_HIGH_R_STANDARD_LOW, 10e6, 10e6));
    f.now = s.calibrated_us + 59900000;
    assert(!standard(&s, &f, KELVIN_HIGH_R_STANDARD_HIGH, 22e6, 22e6));
    assert(!s.have_low && !s.calibrated);
    calibrate(&s, &f);
    f.ready = false;
    assert(!kelvin_high_r_read(&s, f.now, 0.05, &result) && !s.running);
    f.ready = true;
    assert(!kelvin_high_r_read(&s, f.now, 0.05, &result));
    for (unsigned fault = 0; fault < 3; fault++) {
        d.recovered = d.coil_requested = f.ready = true;
        f.drdy_stuck_high = f.drdy_stuck_low = f.ready_loss_on_poll = false;
        assert(kelvin_high_r_begin_with_drdy(&s, &d, now, miso_high));
        calibrate(&s, &f);
        f.drdy_stuck_high = fault == 0;
        f.drdy_stuck_low = fault == 1;
        f.ready_loss_on_poll = fault == 2;
        unsigned drdy_reads = f.drdy_reads;
        assert(!kelvin_high_r_read(&s, f.now, 0.05, &result) && !result.qualified);
        assert(!d.recovered && !s.running && !s.checked && f.drdy_reads == drdy_reads);
    }
    d.recovered = d.coil_requested = f.ready = true;
    f.ready_loss_on_poll = false;
    assert(kelvin_high_r_begin_with_drdy(&s, &d, now, miso_high));
    calibrate(&s, &f);
    /* A full 32-bit timer wrap must not make the 15 s reference check and
     * 60 s calibration look current again. No sample may be acquired. */
    f.now += UINT64_C(1) << 32;
    unsigned stale_conversions = f.conversions;
    assert(!kelvin_high_r_read(&s, f.now, 0.05, &result) && !result.qualified);
    assert(!s.have_low && !s.checked && f.conversions == stale_conversions);
    calibrate(&s, &f);
    check_error_envelope(&s, &f);
    assert(dmm_selector_request_coil(&d, false));
    assert(dmm_selector_request_coil(&d, true));
    unsigned prior_session_conversions = f.conversions;
    assert(!kelvin_high_r_read(&s, f.now, 0.05, &result) && !result.qualified);
    assert(!s.running && !s.checked && f.conversions == prior_session_conversions);
    assert(!kelvin_high_r_end(&s) && d.coil_requested);
    assert(kelvin_high_r_begin_with_drdy(&s, &d, now, miso_high));
    calibrate(&s, &f);
    d.ready_epoch++;
    assert(!kelvin_high_r_read(&s, f.now, 0.05, &result));
    assert(!kelvin_high_r_end(&s) && d.coil_requested);
    assert(kelvin_high_r_begin_with_drdy(&s, &d, now, miso_high));
    assert(kelvin_high_r_end(&s) && !d.coil_requested);
    puts("Kelvin high resistance tests passed");
}
