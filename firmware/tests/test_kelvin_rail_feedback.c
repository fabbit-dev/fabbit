#include <assert.h>
#include <stdio.h>

#include "kelvin_rail_feedback.h"

typedef struct {
    uint16_t low, high, minimum, maximum, sample, second_sample;
    uint8_t config, alert;
    unsigned reads, writes, minimum_reads, alert_clears;
    unsigned scans_after_minimum_reset;
    unsigned observations, last_changing_observation;
    bool carrier, nack, stall, ignore_alert_clear, reset_during_check, observe_timeout;
} fixture_t;

static void scan(fixture_t *f, uint16_t sample)
{
    if (sample < f->minimum)
        f->minimum = sample;
    if (sample > f->maximum)
        f->maximum = sample;
    if (sample < f->low)
        f->alert |= 1;
    if (sample > f->high)
        f->alert |= 2;
}

static bool observe_us(void *context, uint32_t minimum_us)
{
    fixture_t *f = context;
    assert(minimum_us == 1400 && f->minimum == 0x0fff && f->maximum == 0);
    ++f->observations;
    if (f->observe_timeout)
        return false;
    if (!f->stall) {
        scan(f, f->sample);
        if (!f->last_changing_observation || f->observations <= f->last_changing_observation)
            scan(f, f->second_sample);
    }
    return true;
}

static bool read_reg(void *context, uint8_t address, uint8_t reg, uint8_t *out, size_t size)
{
    fixture_t *f = context;
    assert(address == 0x55);
    ++f->reads;
    if (f->nack)
        return false;
    if (reg == 1 || reg == 2) {
        assert(size == 1);
        *out = reg == 1 ? f->alert : f->config;
        return true;
    }
    assert(size == 2);
    uint16_t value;
    switch (reg) {
    case 0:
        value = f->sample | (f->alert ? 0x8000 : 0);
        if (f->reset_during_check)
            f->config = 0;
        break;
    case 3: value = f->low; break;
    case 4: value = f->high; break;
    case 6:
        ++f->minimum_reads;
        if (!f->stall && f->config == 0x38 && f->scans_after_minimum_reset++ > 0)
            scan(f, f->sample);
        value = f->minimum;
        break;
    case 7: value = f->maximum; break;
    default: assert(false); return false;
    }
    out[0] = (uint8_t)(value >> 8);
    out[1] = (uint8_t)value;
    return true;
}

static bool write_reg(void *context, uint8_t address, uint8_t reg, const uint8_t *data, size_t size)
{
    fixture_t *f = context;
    assert(address == 0x55);
    ++f->writes;
    if (f->nack)
        return false;
    if (reg == 1 || reg == 2) {
        assert(size == 1);
        if (reg == 1) {
            assert(*data == 0x03 && f->config == 0);
            ++f->alert_clears;
            if (!f->ignore_alert_clear)
                f->alert &= (uint8_t)~*data;
        } else {
            assert(*data == 0 || *data == 0x38);
            f->config = *data;
        }
        return true;
    }
    assert(size == 2);
    const uint16_t value = (uint16_t)((uint16_t)data[0] << 8 | data[1]);
    switch (reg) {
    case 3: f->low = value; return true;
    case 4: f->high = value; return true;
    case 6:
        assert(f->config == 0x38 && value == 0x0fff);
        f->minimum = value;
        f->scans_after_minimum_reset = 0;
        return true;
    case 7:
        assert(f->config == 0x38 && value == 0);
        f->maximum = value;
        return true;
    default: assert(false); return false;
    }
}

static bool carrier_qualified(void *context)
{
    return ((fixture_t *)context)->carrier;
}

static void test_fixed_window(void)
{
    fixture_t f = {.carrier = true, .sample = 1310};
    kelvin_rail_feedback_t state;
    kelvin_rail_feedback_init(&state, (kelvin_rail_feedback_io_t){
        .context = &f, .read = read_reg, .write = write_reg, .carrier_qualified = carrier_qualified,
    });
    assert(!kelvin_rail_feedback_candidate_check(&state) && f.reads == 0 && f.writes == 0);

    assert(kelvin_rail_feedback_arm_candidate(&state, 1));
    assert(f.config == 0x38 && f.low == 1024 && f.high == 1792);
    assert(f.minimum_reads == 2 && kelvin_rail_feedback_candidate_check(&state));
    assert(f.minimum_reads == 4 && f.alert_clears == 1);

    f.stall = true; /* Cached result still looks healthy, but VMIN never moves. */
    assert(!kelvin_rail_feedback_candidate_check(&state) && !state.armed);
    assert(f.minimum_reads == 7 && f.alert_clears == 1);
    f.stall = false;
    assert(!kelvin_rail_feedback_candidate_check(&state));
    assert(!kelvin_rail_feedback_arm_candidate(&state, 1));
    assert(kelvin_rail_feedback_arm_candidate(&state, 2));

    f.alert = 2; /* A past sampled fault remains latched after the line recovers. */
    assert(!kelvin_rail_feedback_candidate_check(&state) && f.alert == 2);
    f.ignore_alert_clear = true;
    assert(!kelvin_rail_feedback_arm_candidate(&state, 3));
    f.ignore_alert_clear = false;
    assert(kelvin_rail_feedback_arm_candidate(&state, 4));
    assert(f.alert == 0);

    f.nack = true;
    assert(!kelvin_rail_feedback_candidate_check(&state));
    f.nack = false;
    assert(!kelvin_rail_feedback_candidate_check(&state));
    assert(kelvin_rail_feedback_arm_candidate(&state, 5));
    f.reset_during_check = true;
    assert(!kelvin_rail_feedback_candidate_check(&state) && f.config == 0);
    f.reset_during_check = false;
    assert(kelvin_rail_feedback_arm_candidate(&state, 6));

    f.carrier = false;
    const unsigned reads = f.reads;
    assert(!kelvin_rail_feedback_candidate_check(&state) && f.reads == reads);
    f.carrier = true;
    assert(!kelvin_rail_feedback_candidate_check(&state));
    assert(kelvin_rail_feedback_arm_candidate(&state, 7));

    f.sample = 300;
    assert(!kelvin_rail_feedback_candidate_check(&state) && (f.alert & 1));
    f.sample = 3900;
    assert(!kelvin_rail_feedback_arm_candidate(&state, 8) && (f.alert & 2));
    f.sample = 1310;
    assert(!kelvin_rail_feedback_candidate_check(&state));
    assert(kelvin_rail_feedback_arm_candidate(&state, 9));
    /* Retained CONFIG and a plausible ADC code cannot validate reset limits. */
    f.high = 0x0fff;
    assert(!kelvin_rail_feedback_candidate_check(&state) && f.config == 0x38);
    assert(kelvin_rail_feedback_arm_candidate(&state, 10));
    f.low = 0;
    assert(!kelvin_rail_feedback_candidate_check(&state));
}

static void test_heartbeat(void)
{
    fixture_t f = {.carrier = true, .sample = 880, .second_sample = 2220};
    kelvin_rail_feedback_t state;
    kelvin_rail_feedback_io_t io = {
        .context = &f, .read = read_reg, .write = write_reg, .carrier_qualified = carrier_qualified,
        .observe_us = observe_us,
    };
    kelvin_rail_feedback_init_heartbeat_candidate(&state, io);
    assert(kelvin_rail_feedback_arm_candidate(&state, 1));
    assert(f.low == 680 && f.high == 2500 && kelvin_rail_feedback_candidate_check(&state));
    assert(f.observations == 4);

    f.last_changing_observation = 5;
    assert(!kelvin_rail_feedback_candidate_check(&state) && f.observations == 6);
    f.last_changing_observation = 0;
    assert(kelvin_rail_feedback_arm_candidate(&state, 2));

    /* The stale register pair from the previous good window cannot requalify. */
    f.second_sample = f.sample;
    assert(!kelvin_rail_feedback_candidate_check(&state) && f.alert == 0);
    f.sample = f.second_sample = 2220;
    assert(!kelvin_rail_feedback_arm_candidate(&state, 3) && f.alert == 0);
    f.sample = 880;
    assert(kelvin_rail_feedback_arm_candidate(&state, 4));

    f.alert = 2; /* One sampled interruption before a subsequent good heartbeat. */
    assert(!kelvin_rail_feedback_candidate_check(&state) && f.alert == 2);
    f.stall = true;
    assert(!kelvin_rail_feedback_arm_candidate(&state, 5));
    f.stall = false;
    f.observe_timeout = true;
    assert(!kelvin_rail_feedback_arm_candidate(&state, 6));
    f.observe_timeout = false;
    assert(kelvin_rail_feedback_arm_candidate(&state, 7));
    f.sample = 410;
    assert(!kelvin_rail_feedback_candidate_check(&state) && (f.alert & 1));
    f.sample = 880;
    f.second_sample = 3500;
    assert(!kelvin_rail_feedback_arm_candidate(&state, 8) && (f.alert & 2));
    f.second_sample = 2220;
    assert(kelvin_rail_feedback_arm_candidate(&state, 9));
    f.nack = true;
    assert(!kelvin_rail_feedback_candidate_check(&state));
    f.nack = false;
    assert(!kelvin_rail_feedback_candidate_check(&state));

    for (uint16_t code = 0; code < 4096; ++code) {
        f.sample = f.second_sample = code;
        assert(!kelvin_rail_feedback_arm_candidate(&state, 10 + code));
        assert(!state.armed);
    }

    io.observe_us = NULL;
    kelvin_rail_feedback_init_heartbeat_candidate(&state, io);
    assert(!kelvin_rail_feedback_arm_candidate(&state, 1));
}

int main(void)
{
    test_fixed_window();
    test_heartbeat();
    puts("PASS Kelvin ADC121 fixed and heartbeat candidates: stale extrema, fixed faults, sticky alerts, timeout and NACK");
}
