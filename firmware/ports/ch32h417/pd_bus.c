#include "pd_bus.h"

enum {
    EXPANDER_ADDRESS = 0x39,
    TPS_ADDRESS = 0x23,
    INPUT = 0,
    OUTPUT = 1,
    POLARITY = 2,
    CONFIG = 3,
    REQUEST = 1u << 0,
    GRANTED_N = 1u << 1,
    EXPANDER_TIMEOUT_US = 450,
    REQUEST_TIMEOUT_US = 8000,
    MAX_GRANT_AGE_US = 850,
    TPS_TIMEOUT_US = 800,
    MUX_ENABLE_SETTLE_US = 40,
    MUX_DISABLE_SETTLE_US = 2,
    REQUEST_LOW_HOLD_US = 7000,
    GRANT_OFF_TIMEOUT_US = 2500,
};

void pd_bus_init(pd_bus_t *bus, pd_bus_io_t io)
{
    *bus = (pd_bus_t){.io = io};
}

static uint32_t now(const pd_bus_t *bus)
{
    return bus->io.now_us(bus->io.context);
}

static bool write_expander(const pd_bus_t *bus, uint8_t reg, uint8_t value)
{
    uint8_t bytes[] = {reg, value};
    return bus->io.exchange(bus->io.context, EXPANDER_ADDRESS, bytes, sizeof bytes,
                            NULL, 0, EXPANDER_TIMEOUT_US);
}

static bool read_pins(const pd_bus_t *bus, uint8_t *pins)
{
    const uint8_t reg = INPUT;
    return bus->io.exchange(bus->io.context, EXPANDER_ADDRESS, &reg, 1,
                            pins, 1, EXPANDER_TIMEOUT_US);
}

static bool configured(const pd_bus_t *bus)
{
    return bus->io.now_us && bus->io.wait_us && bus->io.exchange && bus->io.kelvin_active;
}

bool pd_bus_is_idle(const pd_bus_t *bus)
{
    return bus->idle;
}

bool pd_bus_quiesce(pd_bus_t *bus)
{
    if (!configured(bus) || bus->io.kelvin_active(bus->io.context))
        return false;
    bus->idle = false;
    if (!write_expander(bus, OUTPUT, 0)) {
        bus->initialized = false;
        /* A stretching target can block SYS until the hardware grant ends. */
        bus->io.wait_us(bus->io.context, GRANT_OFF_TIMEOUT_US);
        if (!write_expander(bus, OUTPUT, 0))
            return false;
    }
    if (!bus->initialized) {
        /* POR makes P0 an input. Its output latch is already LOW. */
        if (!write_expander(bus, POLARITY, 0)
            || !write_expander(bus, CONFIG, (uint8_t)~REQUEST))
            return false;
        bus->initialized = true;
    }
    const uint32_t released = now(bus);
    while (now(bus) - released < GRANT_OFF_TIMEOUT_US) {
        uint8_t pins;
        if (read_pins(bus, &pins) && (pins & (REQUEST | GRANTED_N)) == GRANTED_N) {
            bus->io.wait_us(bus->io.context, MUX_DISABLE_SETTLE_US);
            bus->released_us = released;
            bus->idle = true;
            return true;
        }
    }
    return false;
}

bool pd_bus_exchange(pd_bus_t *bus, const uint8_t *write, size_t write_size,
                     uint8_t *read, size_t read_size)
{
    if (!configured(bus) || bus->io.kelvin_active(bus->io.context)
        || !write || write_size != 1u || !read || !read_size || read_size > 5u)
        return false;
    if (!bus->idle && !pd_bus_quiesce(bus))
        return false;

    uint32_t held = now(bus) - bus->released_us;
    if (held < REQUEST_LOW_HOLD_US)
        bus->io.wait_us(bus->io.context, REQUEST_LOW_HOLD_US - held);
    if (bus->io.kelvin_active(bus->io.context))
        return false;
    bus->idle = false;
    uint32_t first = now(bus);
    uint32_t age_anchor = first;
    bool ok = false;
    if (write_expander(bus, OUTPUT, REQUEST)) {
        while (now(bus) - first < REQUEST_TIMEOUT_US
               && !bus->io.kelvin_active(bus->io.context)) {
            const uint32_t sample_start = now(bus);
            uint8_t pins;
            if (!read_pins(bus, &pins) || !(pins & REQUEST))
                break;
            if (!(pins & GRANTED_N)) {
                /* Grant could have gone active any time after the previous
                   poll began. Reserve enough of the hardware timer for TPS. */
                bus->io.wait_us(bus->io.context, MUX_ENABLE_SETTLE_US);
                if (now(bus) - age_anchor <= MAX_GRANT_AGE_US
                    && !bus->io.kelvin_active(bus->io.context))
                    ok = bus->io.exchange(bus->io.context, TPS_ADDRESS, write, write_size,
                                          read, read_size, TPS_TIMEOUT_US);
                break;
            }
            age_anchor = sample_start;
        }
    }
    return pd_bus_quiesce(bus) && ok;
}
