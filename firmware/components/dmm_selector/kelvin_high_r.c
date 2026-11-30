#include "kelvin_high_r.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

/* SBAS501D §8.6: gain 1/PGA bypass, turbo single shot, AVDD reference,
 * PSW/BCS/IDAC off, both IDAC routes disconnected. */
enum {
    DUT_MUX = 0x51, FORCE_MUX = 0x91, RETURN_MUX = 0xb1, ZERO_MUX = 0xe1, TURBO = 0xd0, AVDD_REF = 0xc0,
    IDACS_DISCONNECTED = 0x00, DOUT_READY = 0x02, SETTLE_US = 40000, LEGACY_CONVERT_US = 560,
    MAX_LOAD_AGE_US = 500000, MAX_FRAME_US = 250000,
    MAX_CAL_AGE_US = 60000000, MAX_CHECK_AGE_US = 15000000,
    FULL_SCALE = 8388608
};

static bool selected(kelvin_high_r_t *s)
{
    dmm_selector_t *d = s->selector;
    return d && d->recovered && d->target == DMM_EXPANSION && d->coil_requested &&
           d->ready_epoch == s->ready_epoch && d->coil_epoch == s->coil_epoch &&
           d->io.ready(d->io.context);
}

static uint64_t time_us(kelvin_high_r_t *s)
{
    return s->now_us(s->selector->io.context);
}

static bool readback(dmm_selector_t *d, const uint8_t expected[4])
{
    const uint8_t command[] = {0x23, 0, 0, 0, 0};
    uint8_t rx[sizeof command];
    return dmm_selector_transfer(d, command, rx, sizeof command) &&
           memcmp(rx + 1, expected, 4) == 0;
}

static bool configure(kelvin_high_r_t *s, uint8_t mux, uint8_t expected[4])
{
    /* SBAS501D Table 8-14: bit 1 enables ready indication on shared DOUT.
     * Both IDAC route fields stay zero in either acquisition mode. */
    const uint8_t command[] = {0x43, mux, TURBO, AVDD_REF,
                               s->miso_high ? DOUT_READY : IDACS_DISCONNECTED};
    memcpy(expected, command + 1, 4);
    return dmm_selector_transfer(s->selector, command, NULL, sizeof command) &&
           readback(s->selector, expected);
}

static bool begin(kelvin_high_r_t *s, dmm_selector_t *d,
                  kelvin_clock_us_t clock, bool (*miso_high)(void *))
{
    if (!s) return false;
    *s = (kelvin_high_r_t){.selector = d, .now_us = clock, .miso_high = miso_high};
    if (!d || !clock)
        return false;
    s->ready_epoch = d->ready_epoch;
    s->coil_epoch = d->coil_epoch;
    uint8_t expected[4];
    s->running = selected(s) && configure(s, DUT_MUX, expected) && selected(s);
    return s->running;
}

bool kelvin_high_r_begin(kelvin_high_r_t *s, dmm_selector_t *d, kelvin_clock_us_t clock)
{
    return begin(s, d, clock, NULL);
}

bool kelvin_high_r_begin_with_drdy(kelvin_high_r_t *s, dmm_selector_t *d,
                                  kelvin_clock_us_t clock, bool (*miso_high)(void *))
{
    if (!miso_high) {
        if (s) *s = (kelvin_high_r_t){.selector = d};
        return false;
    }
    return begin(s, d, clock, miso_high);
}

static bool read_conversion(kelvin_high_r_t *s, const uint8_t expected[4], uint8_t data[3])
{
    dmm_selector_t *d = s->selector;
    const uint8_t start = 0x08, idle_dout[] = {0x10, 0, 0, 0, 0};
    uint8_t rx[4];
    if (s->miso_high) {
        if (!readback(d, expected) ||
            !dmm_selector_transfer(d, idle_dout, NULL, sizeof idle_dout) ||
            !dmm_selector_transfer(d, &start, NULL, 1) ||
            !dmm_selector_read_ads1220(d, s->miso_high, rx))
            return false;
        memcpy(data, rx, 3);
        return true;
    }

    const uint8_t read_data[] = {0x10, 0, 0, 0};
    if (!dmm_selector_transfer(d, &start, NULL, 1))
        return false;
    uint64_t conversion_start = time_us(s);
    d->io.wait_us(d->io.context, LEGACY_CONVERT_US);
    if (time_us(s) - conversion_start < LEGACY_CONVERT_US ||
        !readback(d, expected) ||
        !dmm_selector_transfer(d, read_data, rx, sizeof read_data))
        return false;
    memcpy(data, rx + 1, 3);
    return true;
}

static bool sample(kelvin_high_r_t *s, uint8_t mux, int32_t *code)
{
    dmm_selector_t *d = s->selector;
    uint8_t expected[4];
    uint8_t data[3];
    if (!configure(s, mux, expected))
        return false;
    uint64_t settle_start = time_us(s);
    d->io.wait_us(d->io.context, SETTLE_US);
    if (time_us(s) - settle_start < SETTLE_US || !selected(s) ||
        !read_conversion(s, expected, data))
        return false;
    *code = ((int32_t)data[0] << 16) | ((int32_t)data[1] << 8) | data[2];
    /* Positive finite loads only. Exclude codes close to open or rail clip. */
    if (*code & FULL_SCALE)
        *code -= 2 * FULL_SCALE;
    if (mux == ZERO_MUX)
        return abs(*code) < FULL_SCALE / 100;
    if (mux == RETURN_MUX)
        return abs(*code) < FULL_SCALE / 50;
    return *code > 0 && *code < FULL_SCALE * 99 / 100;
}

typedef struct {
    double inverse;
    double spread;
} frame_t;

static bool acquire(kelvin_high_r_t *s, uint64_t confirmed_us, frame_t *frame)
{
    if (!s->running || !selected(s)) {
        s->running = false;
        s->checked = false;
        return false;
    }
    uint64_t start = time_us(s);
    if (start - confirmed_us > MAX_LOAD_AGE_US)
        return false;
    int32_t first, zero, force, return_code, last;
    /* Interleave the internally shorted channel so an unchanged ADC data register
     * cannot satisfy the sample validation under both input selections. */
    if (!sample(s, DUT_MUX, &first) || !sample(s, ZERO_MUX, &zero) ||
        !sample(s, FORCE_MUX, &force) || !sample(s, RETURN_MUX, &return_code) ||
        !sample(s, DUT_MUX, &last) || !selected(s)) {
        s->running = false;
        s->checked = false;
        return false;
    }
    if (time_us(s) - start > MAX_FRAME_US ||
        time_us(s) - confirmed_us > MAX_LOAD_AGE_US ||
        first <= zero || last <= zero || force <= zero + 1 ||
        abs(first - last) > FULL_SCALE / 1000 ||
        /* AIN3 is connected to the grounded FORCE_N return through the DUT
         * fixture. Reject an elevated SENSE_N even when FORCE and DUT agree
         * within their broader cross-channel window. */
        abs(return_code - zero) > FULL_SCALE / 1000 ||
        abs(force - last - (return_code - zero)) > FULL_SCALE / 100) {
        s->checked = false;
        return false;
    }
    frame->inverse = (2.0 * FULL_SCALE) / (first + last - 2 * zero);
    /* Include observed settling and FORCE versus SENSE disagreement, plus
     * one differential code for the two quantized readings (signal, zero). */
    int32_t min_code = first < last ? first : last;
    int32_t max_code = first > last ? first : last;
    if (force < min_code) min_code = force;
    if (force > max_code) max_code = force;
    if (min_code <= zero + 1)
        return false;
    double above = (double)FULL_SCALE / (min_code - zero - 1) - frame->inverse;
    double below = frame->inverse - (double)FULL_SCALE / (max_code - zero + 1);
    frame->spread = above > below ? above : below;
    return true;
}

static bool calibration_fresh(kelvin_high_r_t *s)
{
    if (!s->have_low || time_us(s) - s->calibrated_us > MAX_CAL_AGE_US) {
        s->have_low = false;
        s->calibrated = false;
        s->checked = false;
        return false;
    }
    return true;
}

static bool check_fresh(kelvin_high_r_t *s)
{
    if (!calibration_fresh(s) || time_us(s) - s->checked_us > MAX_CHECK_AGE_US)
        s->checked = false;
    return s->checked;
}

static bool estimate(kelvin_high_r_t *s, frame_t frame, double *ohms, double *reference_ns)
{
    double span = s->low_inverse_code - s->high_inverse_code;
    double min_span = span - s->low_spread - s->high_spread;
    if (min_span <= 0.0)
        return false;
    double weight = (frame.inverse - s->high_inverse_code) / span;
    if (weight < 0.0 || weight > 1.0)
        return false;
    double low_g = 1.0 / s->low_ohms, high_g = 1.0 / s->high_ohms;
    double conductance = weight * low_g + (1.0 - weight) * high_g;
    *ohms = 1.0 / conductance;
    double low_error = low_g * s->low_uncertainty / (1.0 - s->low_uncertainty);
    double high_error = high_g * s->high_uncertainty / (1.0 - s->high_uncertainty);
    /* For w=(x-h)/(l-h), numerator error in w is dx-w*dl-(1-w)*dh.
     * The true difference between the standard conductances can also vary. */
    double weight_error = (frame.spread + weight * s->low_spread +
                           (1.0 - weight) * s->high_spread) / min_span;
    *reference_ns = 1e9 * (weight * low_error + (1.0 - weight) * high_error +
                           weight_error * (low_g - high_g + low_error + high_error));
    return true;
}

bool kelvin_high_r_standard(kelvin_high_r_t *s, kelvin_high_r_load_t load,
                            uint64_t confirmed_us, double ohms, double uncertainty)
{
    s->checked = false;
    bool low = load == KELVIN_HIGH_R_STANDARD_LOW;
    bool high = load == KELVIN_HIGH_R_STANDARD_HIGH;
    if (low) {
        s->have_low = false;
        s->calibrated = false;
    }
    if (high)
        s->calibrated = false;
    if (!(uncertainty >= 0.0 && uncertainty <= 0.005) ||
        (low && !(ohms >= 8e6 && ohms <= 12e6)) ||
        (high && !(ohms >= 21e6 && ohms <= 24e6)) ||
        (!low && !high && (load != KELVIN_HIGH_R_CHECK || !(ohms >= 19e6 && ohms <= 20.5e6))) ||
        !s->running || (!low && !calibration_fresh(s)))
        return false;
    frame_t frame;
    if (!acquire(s, confirmed_us, &frame) || (!low && !calibration_fresh(s)))
        return false;
    if (low) {
        /* An 8 MΩ standard and the 4.7 MΩ bias should give ~0.63 AVDD.
         * Below 0.25 AVDD even 8 MΩ looks like less than 1.57 MΩ. A
         * low-ohm parallel path or wrong fixture must not train this range. */
        if (frame.inverse > 4.0)
            return false;
        s->low_inverse_code = frame.inverse;
        s->low_spread = frame.spread;
        s->low_ohms = ohms;
        s->low_uncertainty = uncertainty;
        s->calibrated_us = time_us(s);
        s->have_low = true;
        return true;
    }
    if (high) {
        if (s->low_inverse_code - s->low_spread - frame.inverse - frame.spread < 0.05)
            return false;
        s->high_inverse_code = frame.inverse;
        s->high_spread = frame.spread;
        s->high_ohms = ohms;
        s->high_uncertainty = uncertainty;
        s->calibrated = true;
        return true;
    }
    double predicted, reference_ns;
    if (!s->calibrated || !estimate(s, frame, &predicted, &reference_ns))
        return false;
    double checked_g = 1e9 / ohms;
    double residual = fabs(1e9 / predicted - checked_g);
    double check_bound = residual + checked_g * uncertainty / (1.0 - uncertainty);
    if (check_bound + reference_ns > checked_g * 0.01 / 1.01)
        return false;
    /* Calibration-reference uncertainty is also budgeted on the DUT. Keep the
     * independent frame's code disagreement after the check completes. */
    double min_span = s->low_inverse_code - s->high_inverse_code - s->low_spread - s->high_spread;
    double max_slope_ns = 1e9 * (1.0 / (s->low_ohms * (1.0 - s->low_uncertainty)) -
                                 1.0 / (s->high_ohms * (1.0 + s->high_uncertainty))) / min_span;
    s->check_bound_ns = check_bound + frame.spread * max_slope_ns;
    s->checked_us = time_us(s);
    s->checked = true;
    return true;
}

bool kelvin_high_r_read(kelvin_high_r_t *s, uint64_t confirmed_us, double residual_ns,
                        kelvin_high_r_result_t *result)
{
    *result = (kelvin_high_r_result_t){0};
    if (!s->running || !check_fresh(s))
        return false;
    frame_t frame;
    double ohms, reference_ns;
    if (!acquire(s, confirmed_us, &frame) ||
        !check_fresh(s) ||
        !estimate(s, frame, &ohms, &reference_ns))
        return false;
    result->ohms = ohms;
    result->relative_error_bound = NAN;
    double estimate_ns = 1e9 / ohms;
    double bound = s->check_bound_ns + residual_ns + reference_ns;
    if (s->miso_high && residual_ns >= 0.0 && bound < estimate_ns) {
        result->relative_error_bound = bound / (estimate_ns - bound);
        result->qualified = result->relative_error_bound <= 0.01;
    }
    return true;
}

bool kelvin_high_r_end(kelvin_high_r_t *s)
{
    dmm_selector_t *d = s->selector;
    s->running = false;
    s->checked = false;
    return d && d->ready_epoch == s->ready_epoch && d->coil_epoch == s->coil_epoch &&
           d->target == DMM_EXPANSION && d->recovered && dmm_selector_request_coil(d, false);
}
