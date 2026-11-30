#include "kelvin_rail_feedback.h"

enum {
    ADDRESS = 0x55,
    REG_CONVERSION = 0x00,
    REG_ALERT = 0x01,
    REG_CONFIG = 0x02,
    REG_LOW = 0x03,
    REG_HIGH = 0x04,
    REG_MINIMUM = 0x06,
    REG_MAXIMUM = 0x07,
    CONFIG_WATCH = 0x38, /* Automatic conversion, Alert Hold and Alert Flag Enable. */
    ALERT_CLEAR = 0x03,
    MINIMUM_RESET = 0x0fff,
    HEALTH_LOW = 1024,
    HEALTH_HIGH = 1792,
    HEARTBEAT_LOW = 680,
    HEARTBEAT_LOW_MAX = 1110,
    HEARTBEAT_HIGH_MIN = 1980,
    HEARTBEAT_HIGH = 2500,
    HEARTBEAT_OBSERVE_US = 1400,
    FRESH_READS = 3,
};

static bool read16(kelvin_rail_feedback_t *state, uint8_t reg, uint16_t *value)
{
    uint8_t bytes[2];
    if (!state->io.read(state->io.context, ADDRESS, reg, bytes, sizeof bytes))
        return false;
    *value = (uint16_t)((uint16_t)bytes[0] << 8 | bytes[1]);
    return true;
}

static bool write16(kelvin_rail_feedback_t *state, uint8_t reg, uint16_t value)
{
    const uint8_t bytes[] = {(uint8_t)(value >> 8), (uint8_t)value};
    return state->io.write(state->io.context, ADDRESS, reg, bytes, sizeof bytes);
}

static bool read8_is(kelvin_rail_feedback_t *state, uint8_t reg, uint8_t wanted)
{
    uint8_t value;
    return state->io.read(state->io.context, ADDRESS, reg, &value, 1) && value == wanted;
}

static bool write8(kelvin_rail_feedback_t *state, uint8_t reg, uint8_t value)
{
    return state->io.write(state->io.context, ADDRESS, reg, &value, 1);
}

static uint16_t low_limit(const kelvin_rail_feedback_t *state)
{
    return state->heartbeat ? HEARTBEAT_LOW : HEALTH_LOW;
}

static uint16_t high_limit(const kelvin_rail_feedback_t *state)
{
    return state->heartbeat ? HEARTBEAT_HIGH : HEALTH_HIGH;
}

static bool within_window(const kelvin_rail_feedback_t *state, uint16_t code)
{
    /* Includes rejection of D15 Alert Flag or any nonzero reserved bits. */
    return code >= low_limit(state) && code <= high_limit(state);
}

static bool limits_match(kelvin_rail_feedback_t *state)
{
    uint16_t low, high;
    return read16(state, REG_LOW, &low) && low == low_limit(state)
        && read16(state, REG_HIGH, &high) && high == high_limit(state);
}

static bool fresh_minimum(kelvin_rail_feedback_t *state)
{
    /* In auto mode VMIN can move away from this sentinel only on a new
     * conversion. This does not clear the independently retained alert. */
    if (!write16(state, REG_MINIMUM, MINIMUM_RESET))
        return false;
    for (unsigned attempt = 0; attempt < FRESH_READS; ++attempt) {
        uint16_t code;
        if (!read16(state, REG_MINIMUM, &code))
            return false;
        if (code != MINIMUM_RESET)
            return within_window(state, code);
    }
    return false;
}

static bool fresh_heartbeat(kelvin_rail_feedback_t *state)
{
    uint16_t minimum, maximum;
    /* Static faults can reach one of the two bands. Require both on freshly
     * accumulated extrema, while leaving the out-of-range alert latched. */
    return write16(state, REG_MINIMUM, MINIMUM_RESET)
        && write16(state, REG_MAXIMUM, 0)
        && state->io.observe_us(state->io.context, HEARTBEAT_OBSERVE_US)
        && read16(state, REG_MINIMUM, &minimum)
        && minimum >= HEARTBEAT_LOW && minimum <= HEARTBEAT_LOW_MAX
        && read16(state, REG_MAXIMUM, &maximum)
        && maximum >= HEARTBEAT_HIGH_MIN && maximum <= HEARTBEAT_HIGH;
}

void kelvin_rail_feedback_init(kelvin_rail_feedback_t *state, kelvin_rail_feedback_io_t io)
{
    *state = (kelvin_rail_feedback_t){.io = io};
}

void kelvin_rail_feedback_init_heartbeat_candidate(kelvin_rail_feedback_t *state,
                                                   kelvin_rail_feedback_io_t io)
{
    *state = (kelvin_rail_feedback_t){.io = io, .heartbeat = true};
}

bool kelvin_rail_feedback_candidate_check(kelvin_rail_feedback_t *state)
{
    if (!state || !state->armed)
        return false;

    uint16_t code;
    state->armed = state->io.carrier_qualified(state->io.context)
        && read8_is(state, REG_CONFIG, CONFIG_WATCH)
        && limits_match(state)
        && read8_is(state, REG_ALERT, 0)
        && (state->heartbeat ? (fresh_heartbeat(state) && fresh_heartbeat(state))
                             : fresh_minimum(state))
        && read16(state, REG_CONVERSION, &code) && within_window(state, code)
        && read8_is(state, REG_ALERT, 0)
        && read8_is(state, REG_CONFIG, CONFIG_WATCH)
        && state->io.carrier_qualified(state->io.context);
    return state->armed;
}

bool kelvin_rail_feedback_arm_candidate(kelvin_rail_feedback_t *state, uint32_t epoch)
{
    if (!state)
        return false;
    state->armed = false;
    const uint32_t delta = epoch - state->attempted_epoch;
    if (state->attempted && (delta == 0 || delta > UINT32_MAX / 2))
        return false;
    state->attempted = true;
    state->attempted_epoch = epoch;

    if (!state->io.read || !state->io.write || !state->io.carrier_qualified
        || (state->heartbeat && !state->io.observe_us)
        || !state->io.carrier_qualified(state->io.context)
        || !write8(state, REG_CONFIG, 0) || !read8_is(state, REG_CONFIG, 0)
        || !write16(state, REG_LOW, low_limit(state))
        || !write16(state, REG_HIGH, high_limit(state))
        || !limits_match(state)
        || !write8(state, REG_ALERT, ALERT_CLEAR) || !read8_is(state, REG_ALERT, 0)
        || !write8(state, REG_CONFIG, CONFIG_WATCH))
        return false;
    state->armed = true;
    return kelvin_rail_feedback_candidate_check(state);
}
