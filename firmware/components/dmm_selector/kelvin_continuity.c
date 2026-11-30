#include "kelvin_continuity.h"
#include <string.h>

/* TI ADS1220 SBAS501D tables 8-4, 8-10..8-14. Internal reference, gain 4,
 * PGA bypass, 1 mA, turbo single-shot. Table 8-4 gives 2130 clocks plus oscillator wakeup.
 * A new physical DOUT/DRDY edge confirms conversion completion. */
enum { SHUNT = 0x05, DUT = 0x55, AIN0_AVSS = 0x81, TURBO = 0xd0, CURRENT = 6,
       VREF_AVDD = 0xc0, IDAC1_AIN0 = 0x20, IDAC2_REFP0 = 0x14, DRDYM = 2,
       MAX_FRAME_US = 2100, BALLAST_SETTLE_US = 1500,
       SHUNT_MIN_LEGACY = 4423680, SHUNT_MIN_LOADED = 4030464, SHUNT_MAX = 5406720,
       SHUNT_OPEN_MAX = 49152, OPEN_AIN0_MIN = 4529848, OPEN_AIN0_MAX = 6375342,
       UNLOADED_AIN0_MIN = 6878659, MAX_STARTUP_PROBES = 24 };

static bool card_selected(const dmm_selector_t *d)
{
    return d->recovered && d->target == DMM_EXPANSION && d->coil_requested &&
           d->io.ready(d->io.context);
}

static bool session_valid(const kelvin_continuity_t *s, const dmm_selector_t *d)
{
    return s->epoch == d->ready_epoch && s->coil_epoch == d->coil_epoch && card_selected(d);
}

static bool configure(dmm_selector_t *d, uint8_t mux, uint8_t current, uint8_t route)
{
    const uint8_t cfg[] = {0x43, mux, TURBO, current, route};
    const uint8_t read[] = {0x23, 0, 0, 0, 0};
    uint8_t rx[sizeof read];
    return dmm_selector_transfer(d, cfg, NULL, sizeof cfg) &&
           dmm_selector_transfer(d, read, rx, sizeof rx) &&
           memcmp(cfg + 1, rx + 1, 4) == 0;
}

static uint8_t active_route(const kelvin_continuity_t *s)
{
    return IDAC1_AIN0 | DRDYM | (s->loaded ? IDAC2_REFP0 : 0);
}

static bool begin(kelvin_continuity_t *s, dmm_selector_t *d, bool (*miso_high)(void *), bool loaded)
{
    if (!s) return false;
    *s = (kelvin_continuity_t){.selector = d, .miso_high = miso_high, .loaded = loaded};
    if (!d) return false;
    s->epoch = d->ready_epoch;
    s->coil_epoch = d->coil_epoch;
    if (!miso_high || !card_selected(d) || !configure(d, SHUNT, CURRENT, DRDYM))
        return false;
    d->io.wait_us(d->io.context, 200);
    if (loaded) {
        /* Close K3 before routing IDAC1 so an open DUT cannot drive it
         * out of compliance while the contacts are still travelling. */
        if (!configure(d, SHUNT, CURRENT, IDAC2_REFP0 | DRDYM))
            return false;
        d->io.wait_us(d->io.context, BALLAST_SETTLE_US);
        if (!session_valid(s, d))
            return false;
    }
    s->running = configure(d, SHUNT, CURRENT, active_route(s)) &&
                 session_valid(s, d);
    return s->running;
}

static bool sample(kelvin_continuity_t *s, uint8_t mux, uint8_t reference,
                   uint8_t route, int32_t *value)
{
    dmm_selector_t *d = s->selector;
    const uint8_t select[] = {0x40, mux}, start = 0x08;
    const uint8_t read_cfg[] = {0x23, 0, 0, 0, 0}, idle_dout[] = {0x10, 0, 0, 0, 0};
    uint8_t config[5], rx[4];
    if (!dmm_selector_transfer(d, select, NULL, sizeof select) ||
        !dmm_selector_transfer(d, read_cfg, config, sizeof config) ||
        config[1] != mux || config[2] != TURBO ||
        config[3] != (reference | CURRENT) || config[4] != route)
        return false;
    if (!dmm_selector_transfer(d, idle_dout, NULL, sizeof idle_dout) ||
        !dmm_selector_transfer(d, &start, NULL, 1) ||
        !dmm_selector_read_ads1220(d, s->miso_high, rx))
        return false;
    int32_t raw = (int32_t)rx[0] << 16 | (int32_t)rx[1] << 8 | rx[2];
    *value = raw & 0x800000 ? raw - 0x1000000 : raw;
    return true;
}

bool kelvin_continuity_begin(kelvin_continuity_t *s, dmm_selector_t *d, bool (*miso_high)(void *))
{
    return begin(s, d, miso_high, false);
}

static bool current_in_range(const kelvin_continuity_t *s, int32_t shunt)
{
    /* 0.82..1.10 mA with the 3.16 k ballast. Legacy uses 0.90..1.10 mA. */
    return shunt >= (s->loaded ? SHUNT_MIN_LOADED : SHUNT_MIN_LEGACY) && shunt <= SHUNT_MAX;
}

static bool agrees(int32_t before, int32_t after)
{
    return 1000LL * (before > after ? before - after : after - before) <= before + after;
}

static bool shunt_open(int32_t shunt)
{
    return shunt >= -SHUNT_OPEN_MAX && shunt <= SHUNT_OPEN_MAX;
}

static bool ain0_in_loaded_window(int32_t ain0)
{
    return ain0 >= OPEN_AIN0_MIN && ain0 <= OPEN_AIN0_MAX;
}

static bool verify_ballast_switching(kelvin_continuity_t *s, dmm_selector_t *d)
{
    const uint8_t loaded = active_route(s);
    const uint8_t open = IDAC1_AIN0 | DRDYM;
    const uint8_t coil_only = IDAC2_REFP0 | DRDYM;
    const uint8_t current = VREF_AVDD | CURRENT;
    int32_t ain0, previous = 0, shunt;
    if (!configure(d, AIN0_AVSS, current, loaded) ||
        !sample(s, AIN0_AVSS, VREF_AVDD, loaded, &ain0) ||
        !ain0_in_loaded_window(ain0) ||
        !configure(d, AIN0_AVSS, current, open))
        return false;
    d->io.wait_us(d->io.context, BALLAST_SETTLE_US);
    /* Open Force and de-energized K3 put AIN0 near AVDD. If it stays
     * in the loaded window, the ballast did not disconnect. */
    if (!sample(s, AIN0_AVSS, VREF_AVDD, open, &ain0) ||
        ain0 < UNLOADED_AIN0_MIN ||
        !configure(d, AIN0_AVSS, current, coil_only))
        return false;
    d->io.wait_us(d->io.context, BALLAST_SETTLE_US);
    if (!session_valid(s, d) ||
        !configure(d, AIN0_AVSS, current, loaded))
        return false;
    /* The OFF probe can push IDAC1 into compliance limit. Before declaring
     * the mode ready, wait for two stable readings in the ON window. */
    for (unsigned i = 0; i < MAX_STARTUP_PROBES; i++) {
        if (!sample(s, AIN0_AVSS, VREF_AVDD, loaded, &ain0))
            return false;
        if (ain0_in_loaded_window(previous) && ain0_in_loaded_window(ain0) &&
            agrees(previous, ain0)) {
            if (!configure(d, SHUNT, CURRENT, loaded))
                return false;
            d->io.wait_us(d->io.context, 25);
            return sample(s, SHUNT, 0, loaded, &shunt) && shunt_open(shunt);
        }
        previous = ain0;
    }
    return false;
}

static bool qualify_ballast(kelvin_continuity_t *s, dmm_selector_t *d)
{
    int32_t shunt;
    if (!sample(s, SHUNT, 0, active_route(s), &shunt))
        return false;
    if (current_in_range(s, shunt)) {
        /* A DUT is already conducting. Switch to legacy and let K3 release.
         * Re-enter with Force open to qualify the ballast. */
        s->loaded = false;
        if (!configure(d, SHUNT, CURRENT, active_route(s)))
            return false;
        d->io.wait_us(d->io.context, BALLAST_SETTLE_US);
    } else {
        /* Healthy open Force gives |Ishunt| <= 10 uA and
         * 0.54..0.76 AVDD before R1. Missing ballast tends to AVDD. */
        if (!shunt_open(shunt) || !verify_ballast_switching(s, d))
            return false;
    }
    return session_valid(s, d);
}

bool kelvin_continuity_begin_loaded(kelvin_continuity_t *s, dmm_selector_t *d, bool (*miso_high)(void *))
{
    if (begin(s, d, miso_high, true) && qualify_ballast(s, d))
        return true;
    if (s && d && card_selected(d))
        kelvin_continuity_end(s);
    if (s) s->running = false;
    return false;
}

kelvin_decision_t kelvin_continuity_read(kelvin_continuity_t *s, kelvin_clock_us_t now_us)
{
    if (!s) return KELVIN_INVALID;
    dmm_selector_t *d = s->selector;
    if (!s->running)
        return KELVIN_INVALID;
    if (!now_us || !session_valid(s, d))
        goto invalid;
    uint64_t start = now_us(d->io.context);
    uint8_t route = active_route(s);
    int32_t before = s->previous_shunt, dut, after;
    if (!current_in_range(s, before) || start - s->previous_us > 200) {
        if (!sample(s, SHUNT, 0, route, &before))
            goto invalid;
        if (!current_in_range(s, before)) {
            /* No DUT sample can qualify in this frame. Leave the IDAC on
             * and let the next poll check the current again. */
            if (now_us(d->io.context) - start > MAX_FRAME_US ||
                !session_valid(s, d))
                goto invalid;
            s->previous_shunt = before;
            return KELVIN_INVALID;
        }
    } else {
        /* Include the older shunt's acquisition interval in the freshness budget. */
        start = s->previous_begin_us;
    }
    if (!sample(s, DUT, 0, route, &dut))
        goto invalid;
    uint64_t last_shunt_begin = now_us(d->io.context);
    if (!sample(s, SHUNT, 0, route, &after))
        goto invalid;
    uint64_t end = now_us(d->io.context);
    if (end - start > MAX_FRAME_US || !session_valid(s, d))
        goto invalid;
    s->previous_begin_us = last_shunt_begin;
    s->previous_us = end;
    s->previous_shunt = after;
    /* Reject reverse voltages below -0.5 mV and bracketing currents differing by >0.2%. */
    if (!current_in_range(s, after) || !agrees(before, after) ||
        dut < -8192 || dut == 8388607)
        return KELVIN_INVALID;
    /* Require both sampled current estimates to give the same decision.
     * Agreement alone cannot bound a transient between conversions. */
    int32_t lower = before < after ? before : after;
    int32_t upper = before > after ? before : after;
    int32_t threshold = 10 * dut; /* 300 ohms / 30 ohms. */
    if (threshold < lower)
        return KELVIN_CLOSED;
    return threshold >= upper ? KELVIN_OPEN : KELVIN_INVALID;
invalid:
    if (s->loaded && session_valid(s, d))
        kelvin_continuity_end(s);
    s->running = false;
    return KELVIN_INVALID;
}

bool kelvin_continuity_end(kelvin_continuity_t *s)
{
    if (!s) return false;
    dmm_selector_t *d = s->selector;
    s->running = false;
    if (!d || d->ready_epoch != s->epoch || !d->recovered || d->target != DMM_EXPANSION)
        return false;
    if (!d->coil_requested && d->coil_epoch == s->coil_epoch + 1u)
        return true;
    if (!session_valid(s, d))
        return false;
    bool off = configure(d, SHUNT, 0, 0);
    bool released = dmm_selector_request_coil(d, false);
    if (s->loaded && released)
        d->io.wait_us(d->io.context, BALLAST_SETTLE_US);
    return off && released;
}
