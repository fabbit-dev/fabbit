#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "../ports/ch32h417/bq_input_budget.h"

typedef struct {
    uint8_t regs[64];
    bq_input_source source;
    unsigned samples, epoch_change_at, calls, nak_at;
    unsigned watchdog_expires_at_sample, power_good_lost_at_sample, detection_started_at_sample;
    uint8_t final_input_status, final_thermal_status;
    bool stuck, dropped_limit_write, was_unclamped;
    bool detach_on_resume, epoch_change_on_resume, nak_rollback;
} model;

static model initial(void)
{
    return (model){
        .regs = {[5] = 136, [6] = 0, [7] = 45, [0x0f] = 0xa2,
                 [0x11] = 0x40, [0x14] = 0x96, [0x15] = 0xaa, [0x1b] = 9, [0x1c] = 1},
        .source = {.epoch = 10, .pdo_mv = 15000, .contract_ma = 1500,
                   .fresh_sink = true, .ramp_done = true, .lab_off = true,
                   .vsys_hold_up = true, .detection_idle = true, .restricted_input_safe = true},
    };
}

static bool source(void *ctx, bq_input_source *out)
{
    model *m = ctx;
    if (++m->samples == m->epoch_change_at)
        m->source.epoch++;
    if (m->samples == m->watchdog_expires_at_sample) {
        m->regs[0x0f] |= 0x20;
        m->regs[0x11] |= 0x40;
        m->regs[0x1b] |= 0x20;
    }
    if (m->samples == m->power_good_lost_at_sample)
        m->regs[0x1b] &= (uint8_t)~8u;
    if (m->samples == m->detection_started_at_sample)
        m->regs[0x1d] |= 2;
    if (m->samples == 3) {
        m->regs[0x1b] |= m->final_input_status;
        m->regs[0x1d] |= m->final_thermal_status;
    }
    *out = m->source;
    return true;
}

static bool exchange(void *ctx, uint8_t addr, const uint8_t *tx, size_t tx_size,
                     uint8_t *rx, size_t rx_size)
{
    model *m = ctx;
    assert(addr == 0x6b && tx_size >= 1 && tx_size <= 3);
    if (++m->calls == m->nak_at || m->stuck)
        return false;
    if (rx_size) {
        assert(tx_size == 1);
        memcpy(rx, &m->regs[tx[0]], rx_size);
        return true;
    }
    if (tx[0] == 6) {
        assert(tx_size == 3 && tx[1] == 0);
        if (tx[2] != 10 && m->dropped_limit_write)
            return true;
    }
    if (tx[0] == 0x14 && !(tx[1] & 2)) {
        assert((m->regs[0x0f] & 0x24) == 4 && !(m->regs[0x11] & 0xf8));
        m->was_unclamped = true;
    }
    if (tx[0] == 0x0f && (m->regs[0x0f] & 4) && !(tx[1] & 4)) {
        if (m->detach_on_resume)
            m->source.fresh_sink = false;
        if (m->epoch_change_on_resume)
            m->source.epoch++;
    }
    if (tx[0] == 0x0f && (tx[1] & 4) && !m->source.fresh_sink && m->nak_rollback)
        return false;
    memcpy(&m->regs[tx[0]], tx + 1, tx_size - 1);
    return true;
}

static void assert_restricted(const model *m)
{
    assert((m->regs[0x14] & 6) == 6 && !(m->regs[0x0f] & 0x35));
    assert(m->regs[6] == 0 && m->regs[7] == 10);
}

int main(void)
{
    model m = initial();
    const bq_input_io io = {&m, source, exchange};
    bq_input_envelope limits = {
        .setting_ma = 830, .current_min_ma = 825, .current_max_ma = 840,
        .bq_vbus_min_mv = 14250, .vindpm_setting_mv = 13600, .vindpm_max_mv = 14000,
        .efficiency_min_permille = 830,
        .overhead_max_ma = 250, .system_mw = 9405, .reserve_mw = 250,
    };
    assert(bq_input_commission(&io, &limits) == BQ_INPUT_COMMISSIONED);
    assert(m.was_unclamped && m.regs[0x14] == 0x94 && m.regs[0x0f] == 0x82);
    assert(m.regs[6] == 0 && m.regs[7] == 83);
    const unsigned success_calls = m.calls;
    assert(bq_input_restrict(&io) == BQ_INPUT_RESTRICTED);
    assert_restricted(&m);
    m.regs[0x1c] = 0;
    assert(bq_input_commission(&io, &limits) == BQ_INPUT_COMMISSIONED);

    for (unsigned scenario = 0; scenario < 3; scenario++) {
        m = initial();
        m.detach_on_resume = scenario != 0;
        m.epoch_change_on_resume = scenario == 0;
        m.nak_rollback = scenario == 2;
        bq_input_state expected = m.nak_rollback ? BQ_INPUT_STATE_UNKNOWN : BQ_INPUT_INHIBITED;
        assert(bq_input_restrict(&io) == expected);
        assert((m.regs[0x0f] & 4) == (m.nak_rollback ? 0 : 4));
        assert((m.regs[0x14] & 6) == 6 && m.regs[7] == 10);
    }
    m = initial();
    m.watchdog_expires_at_sample = 2;
    assert(bq_input_restrict(&io) == BQ_INPUT_INHIBITED);
    assert((m.regs[0x0f] & 0x35) == 4 && !(m.regs[0x11] & 0xf8));
    assert((m.regs[0x14] & 6) == 6 && m.regs[7] == 10);
    m = initial();
    m.power_good_lost_at_sample = 2;
    assert(bq_input_restrict(&io) == BQ_INPUT_INHIBITED && (m.regs[0x0f] & 4));
    m = initial();
    m.detection_started_at_sample = 3;
    assert(bq_input_commission(&io, &limits) == BQ_INPUT_STATE_UNKNOWN && (m.regs[0x0f] & 4));
    for (unsigned fault = 0; fault < 3; ++fault) {
        m = initial();
        m.final_input_status = fault == 0 ? 0x80 : fault == 1 ? 0x40 : 0;
        m.final_thermal_status = fault == 2 ? 4 : 0;
        assert(bq_input_commission(&io, &limits) == BQ_INPUT_RESTRICTED);
        assert_restricted(&m);
    }
    m = initial();
    m.watchdog_expires_at_sample = 3;
    assert(bq_input_commission(&io, &limits) == BQ_INPUT_INHIBITED);
    assert((m.regs[0x0f] & 0x35) == 4 && !(m.regs[0x11] & 0xf8));
    assert((m.regs[0x14] & 6) == 6 && m.regs[7] == 10);
    m = initial();
    m.source.detection_idle = false;
    assert(bq_input_restrict(&io) == BQ_INPUT_INHIBITED && (m.regs[0x0f] & 4));
    m.source.detection_idle = true;
    m.regs[0x1d] = 2;
    assert(bq_input_restrict(&io) == BQ_INPUT_STATE_UNKNOWN && (m.regs[0x0f] & 4));
    assert(bq_input_commission(&io, &limits) == BQ_INPUT_STATE_UNKNOWN && !m.was_unclamped);

    for (unsigned i = 1; i <= success_calls; ++i) {
        m = initial();
        m.nak_at = i;
        assert(bq_input_commission(&io, &limits) == BQ_INPUT_RESTRICTED);
        assert_restricted(&m);
    }
    for (unsigned at = 2; at <= 3; ++at) {
        m = initial();
        m.epoch_change_at = at;
        assert(bq_input_commission(&io, &limits) == BQ_INPUT_RESTRICTED);
        assert_restricted(&m);
    }
    m = initial();
    m.dropped_limit_write = true;
    assert(bq_input_commission(&io, &limits) == BQ_INPUT_RESTRICTED);
    assert_restricted(&m);
    m = initial();
    m.stuck = true;
    assert(bq_input_commission(&io, &limits) == BQ_INPUT_STATE_UNKNOWN);

    m = initial();
    limits.current_min_ma = 720;
    assert(bq_input_commission(&io, &limits) == BQ_INPUT_RESTRICTED && !m.was_unclamped);
    limits.current_min_ma = 825;
    limits.current_max_ma = 850;
    assert(bq_input_commission(&io, &limits) == BQ_INPUT_RESTRICTED && !m.was_unclamped);
    limits.current_max_ma = 840;
    m.source.pdo_mv = 9000;
    assert(bq_input_commission(&io, &limits) == BQ_INPUT_RESTRICTED && !m.was_unclamped);
    m.source.pdo_mv = 15000;
    m.source.lab_off = false;
    assert(bq_input_commission(&io, &limits) == BQ_INPUT_INHIBITED && !m.was_unclamped);
    assert(m.regs[0x0f] & 4);
    m.source.lab_off = true;
    m.source.vsys_hold_up = false;
    assert(bq_input_commission(&io, &limits) == BQ_INPUT_RESTRICTED && !m.was_unclamped);
    assert(bq_input_commission(&io, NULL) == BQ_INPUT_RESTRICTED && !m.was_unclamped);
    m = initial();
    m.source.fresh_sink = false;
    assert(bq_input_commission(&io, &limits) == BQ_INPUT_INHIBITED && !m.was_unclamped);
    assert(m.regs[0x0f] & 4);
    m = initial();
    m.source.fresh_sink = false;
    m.regs[0x12] = 0x40;
    assert(bq_input_commission(&io, &limits) == BQ_INPUT_STATE_UNKNOWN);
    assert(m.calls == 1 && m.regs[0x12] == 0x40 && m.regs[0x0f] == 0xa2);
    m = initial();
    m.regs[0x1c] = 0;
    assert(bq_input_commission(&io, &limits) == BQ_INPUT_RESTRICTED && !m.was_unclamped);
    puts("BQ input commissioning bounds, readback and fail-off passed");
}
