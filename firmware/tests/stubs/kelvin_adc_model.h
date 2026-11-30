#pragma once
#include "kelvin_continuity.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

typedef struct {
    uint64_t now, started;
    uint8_t cfg[4];
    int32_t dut, shunt, ain0_loaded, ain0_unloaded, next_dut, next_shunt;
    uint64_t change_at;
    int32_t (*analog_sample)(void *ctx, uint8_t mux, uint64_t started);
    void *analog_context;
    bool cs, ready, corrupt, stuck_high, stuck_low;
    bool require_ballast_settle;
    uint64_t ballast_enabled_at;
    unsigned launches, slow_us;
} adc_t;

static bool ready(void *ctx) { return ((adc_t *)ctx)->ready; }
static bool miso_high(void *ctx)
{
    adc_t *a = ctx;
    assert(!a->cs);
    return !a->stuck_low && (a->stuck_high || a->now - a->started < 555);
}
static bool cs(void *ctx) { return ((adc_t *)ctx)->cs; }
static bool drive(void *ctx, bool high) { ((adc_t *)ctx)->cs = high; return true; }
static void wait_us(void *ctx, unsigned us) { ((adc_t *)ctx)->now += us; }
static uint64_t now_us(void *ctx) { return ((adc_t *)ctx)->now; }
static bool reg(void *ctx, uint8_t addr, uint8_t r, uint8_t v)
{
    (void)v;
    return cs(ctx) && addr == 0x22 && r == 1;
}
static bool transfer(void *ctx, const uint8_t *tx, uint8_t *rx, size_t n)
{
    adc_t *a = ctx;
    assert(!a->cs);
    a->now += n * 2 + a->slow_us;
    switch (tx[0]) {
    case 0x43:
        assert(n == 5);
        if (a->require_ballast_settle) {
            if (tx[4] == 0x16)
                a->ballast_enabled_at = a->now;
            if (tx[4] == 0x36)
                assert((a->cfg[3] == 0x16 || a->cfg[3] == 0x36) &&
                       a->now - a->ballast_enabled_at >= 1500);
        }
        memcpy(a->cfg, tx + 1, 4);
        break;
    case 0x23: assert(n == 5); memcpy(rx + 1, a->cfg, 4); if (a->corrupt) rx[4] ^= 1; break;
    case 0x40: assert(n == 2); a->cfg[0] = tx[1]; break;
    case 0x08: assert(n == 1); a->launches++; a->started = a->now; break;
    case 0x10: assert(n == 5 && rx == NULL); break;
    case 0x00: {
        assert(n == 4 && a->now - a->started >= 556);
        uint8_t mux = a->cfg[0];
        bool read_shunt = mux == 5;
        int32_t value = read_shunt ? a->shunt : a->dut;
        if (mux == 0x81)
            value = a->cfg[3] & 0x1c ? a->ain0_loaded : a->ain0_unloaded;
        /* A conversion that started before the analog input settled can still
         * report its previous value. The next complete conversion sees the step. */
        if (a->analog_sample)
            value = a->analog_sample(a->analog_context, mux, a->started);
        else if (a->change_at && a->started >= a->change_at)
            value = read_shunt ? a->next_shunt : a->next_dut;
        rx[0] = (uint32_t)value >> 16;
        rx[1] = (uint32_t)value >> 8;
        rx[2] = value;
        rx[3] = 0xff;
        break;
    }
    default: assert(false);
    }
    return true;
}
