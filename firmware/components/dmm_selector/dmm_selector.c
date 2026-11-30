#include "dmm_selector.h"

enum { TCA_ADDRESS = 0x22, TCA_OUTPUT = 1, TCA_CONFIG = 3, DMM_SETTLE_US = 1,
       KELVIN_RELAY_SETTLE_US = 1500 };

void dmm_selector_init(dmm_selector_t *dmm, dmm_selector_io_t io, bool has_coil)
{
    *dmm = (dmm_selector_t){.io = io, .has_coil = has_coil, .target = DMM_ONBOARD};
}

static bool ready(const dmm_selector_t *dmm)
{
    return dmm->io.ready(dmm->io.context);
}

void dmm_selector_invalidate(dmm_selector_t *dmm)
{
    dmm->ready_epoch++;
    dmm->recovered = false;
    dmm->coil_requested = false;
}

static bool fail_closed(dmm_selector_t *dmm)
{
    if (dmm->io.isolate) {
        dmm->io.isolate(dmm->io.context);
    } else if (dmm->busy) {
        dmm->io.drive_cs_n(dmm->io.context, true);
        dmm->io.wait_us(dmm->io.context, DMM_SETTLE_US);
    }
    dmm->busy = false;
    dmm_selector_invalidate(dmm);
    return false;
}

static bool idle(const dmm_selector_t *dmm)
{
    return ready(dmm) && dmm->io.cs_n_high(dmm->io.context);
}

static bool write(dmm_selector_t *dmm, uint8_t reg, uint8_t value)
{
    uint32_t epoch = dmm->ready_epoch;
    return idle(dmm) && dmm->io.write_reg(dmm->io.context, TCA_ADDRESS, reg, value)
        && epoch == dmm->ready_epoch;
}

static uint8_t inputs(const dmm_selector_t *dmm)
{
    return dmm->has_coil ? 0xf8 : 0xfc;
}

static bool latch(dmm_selector_t *dmm, dmm_target_t target, bool coil)
{
    uint32_t epoch = dmm->ready_epoch;
    uint8_t data = inputs(dmm) | (uint8_t)target | (coil ? 4u : 0u);
    // I2C transactions are individually acknowledged. DATA is stable across
    // the rising clock edge and a following write restores low clock.
    if (!write(dmm, TCA_OUTPUT, data)
        || !write(dmm, TCA_OUTPUT, data | 2u)
        || !write(dmm, TCA_OUTPUT, data))
        return fail_closed(dmm);
    /* The selector logic settles in microseconds. The four independent
     * contacts can still be moving after the common coil command changes.
     * Recovery can follow a host reset with the previous coil state unknown. */
    bool relay_transition = dmm->has_coil && (!dmm->recovered || coil != dmm->coil_requested);
    dmm->io.wait_us(dmm->io.context, relay_transition ? KELVIN_RELAY_SETTLE_US : DMM_SETTLE_US);
    if (!idle(dmm) || epoch != dmm->ready_epoch ||
        (coil && !dmm->io.daughter_ready(dmm->io.context)))
        return fail_closed(dmm);
    if (coil != dmm->coil_requested)
        dmm->coil_epoch++;
    dmm->target = target;
    dmm->coil_requested = coil;
    return true;
}

bool dmm_selector_recover(dmm_selector_t *dmm)
{
    if (dmm->busy) {
        return false;
    }
    dmm_selector_invalidate(dmm);
    uint32_t epoch = dmm->ready_epoch;
    if (!dmm->io.drive_cs_n(dmm->io.context, true)) {
        return fail_closed(dmm);
    }
    dmm->io.wait_us(dmm->io.context, DMM_SETTLE_US);
    // TCA9554 initializes its output register high and may retain both registers
    // through a host-only reset. Preload low data/clock before changing direction.
    if (epoch != dmm->ready_epoch || !write(dmm, TCA_OUTPUT, inputs(dmm))
        || !write(dmm, TCA_CONFIG, inputs(dmm))) {
        return fail_closed(dmm);
    }
    if (!latch(dmm, DMM_ONBOARD, false))
        return false;
    dmm->recovered = true;
    return true;
}

bool dmm_selector_select(dmm_selector_t *dmm, dmm_target_t target)
{
    if (!dmm->recovered || dmm->busy
        || (target != DMM_ONBOARD && target != DMM_EXPANSION)) {
        return false;
    }
    // Each new selection clears the old actuator request. A fresh request is
    // required after selecting the expansion, after recovery or after READY loss.
    return latch(dmm, target, false);
}

bool dmm_selector_request_coil(dmm_selector_t *dmm, bool enable)
{
    if (!dmm->has_coil || !dmm->recovered || dmm->busy) {
        return false;
    }
    if (!idle(dmm))
        return fail_closed(dmm);
    if (enable && (dmm->target != DMM_EXPANSION || !dmm->io.daughter_ready
                   || !dmm->io.daughter_ready(dmm->io.context))) {
        return dmm->coil_requested ? fail_closed(dmm) : false;
    }
    return latch(dmm, dmm->target, enable);
}

static bool transaction(dmm_selector_t *dmm, const uint8_t *tx, uint8_t *rx, size_t size,
                        bool (*miso_high)(void *))
{
    if (!dmm->recovered || dmm->busy || !size || (!tx && !rx)) {
        return false;
    }
    if (!idle(dmm))
        return fail_closed(dmm);
    dmm->busy = true;
    bool started = dmm->io.drive_cs_n(dmm->io.context, false);
    bool transferred = false;
    if (started && !dmm->io.cs_n_high(dmm->io.context) && ready(dmm)) {
        dmm->io.wait_us(dmm->io.context, DMM_SETTLE_US);
        bool fresh = !miso_high;
        if (miso_high && miso_high(dmm->io.context)) {
            /* Observe a new falling edge without providing clocks. A stuck or
             * already low DOUT cannot validate a conversion for the new MUX. */
            for (unsigned poll = 0; poll < 160 && ready(dmm) && dmm->recovered; poll++) {
                dmm->io.wait_us(dmm->io.context, 4);
                if (!miso_high(dmm->io.context)) {
                    fresh = true;
                    break;
                }
            }
        }
        transferred = fresh && ready(dmm) && dmm->recovered &&
                      dmm->io.transfer(dmm->io.context, tx, rx, size);
    }
    if (!transferred)
        return fail_closed(dmm);
    bool ended = dmm->io.drive_cs_n(dmm->io.context, true);
    dmm->io.wait_us(dmm->io.context, DMM_SETTLE_US);
    dmm->busy = false;
    if (!ended || !idle(dmm) || !dmm->recovered)
        return fail_closed(dmm);
    return true;
}

bool dmm_selector_transfer(dmm_selector_t *dmm, const uint8_t *tx, uint8_t *rx, size_t size)
{
    return transaction(dmm, tx, rx, size, NULL);
}

bool dmm_selector_read_ads1220(dmm_selector_t *dmm, bool (*miso_high)(void *), uint8_t data[4])
{
    /* ADS1220 §8.5.5: three data bytes, followed by eight clocks with DIN low
     * so that shared DOUT/DRDY ends high for the next polling interval. */
    const uint8_t zeros[4] = {0};
    return miso_high && data && transaction(dmm, zeros, data, sizeof zeros, miso_high);
}
