#include "dmm_selector.h"

#include <assert.h>
#include <stdio.h>

typedef struct {
    dmm_selector_t *driver;
    bool cs_n, ready, daughter, retrigger, fail_next_write, lose_ready_in_spi, lose_ready_in_i2c;
    uint8_t port, config;
    dmm_target_t target;
    bool coil;
    unsigned writes, clocks, transfers, relay_waits;
} fixture_t;

static bool reg_write(void *ctx, uint8_t address, uint8_t reg, uint8_t value)
{
    fixture_t *f = ctx;
    assert(f->cs_n && f->ready && address == 0x22);
    f->writes++;
    if (f->fail_next_write) {
        f->fail_next_write = false;
        return false;
    }
    bool old_clock = (f->port & 2u) && !(f->config & 2u);
    uint8_t old_port = f->port;
    if (reg == 1) {
        f->port = value;
    } else {
        assert(reg == 3 && value == (f->driver->has_coil ? 0xf8 : 0xfc));
        assert(!(f->port & (f->driver->has_coil ? 7u : 3u)));
        f->config = value;
    }
    if ((f->port & 2u) && !(f->config & 2u) && !old_clock) {
        assert(reg == 1 && ((old_port ^ value) & (f->driver->has_coil ? 5u : 1u)) == 0);
        f->target = (dmm_target_t)(f->port & 1u);
        f->coil = f->driver->has_coil && (f->port & 4u);
        f->clocks++;
    }
    if (f->lose_ready_in_i2c) {
        f->lose_ready_in_i2c = false;
        dmm_selector_invalidate(f->driver);
        f->target = DMM_ONBOARD;
        f->coil = false;
    }
    return true;
}

static bool drive_cs(void *ctx, bool high)
{
    ((fixture_t *)ctx)->cs_n = high;
    return true;
}

static bool cs_high(void *ctx)
{
    return ((fixture_t *)ctx)->cs_n;
}

static bool ready(void *ctx)
{
    return ((fixture_t *)ctx)->ready;
}

static bool daughter(void *ctx)
{
    return ((fixture_t *)ctx)->daughter;
}

static void wait_us(void *ctx, unsigned us)
{
    fixture_t *f = ctx;
    assert(us >= 1);
    if (us >= 1500) f->relay_waits++;
}

static bool transfer(void *ctx, const uint8_t *tx, uint8_t *rx, size_t size)
{
    fixture_t *f = ctx;
    assert(!f->cs_n && f->ready && size && tx);
    f->transfers++;
    if (f->retrigger) {
        unsigned before = f->writes;
        assert(!dmm_selector_select(f->driver, DMM_ONBOARD));
        assert(!dmm_selector_request_coil(f->driver, true));
        assert(!dmm_selector_recover(f->driver));
        assert(f->writes == before);
    }
    if (f->lose_ready_in_spi) {
        // Verify that a READY pulse can invalidate a transfer even if it has
        // returned HIGH by the time the platform finishes the SPI callback.
        dmm_selector_invalidate(f->driver);
        f->target = DMM_ONBOARD;
        f->coil = false;
    }
    if (rx) {
        rx[0] = f->target == DMM_EXPANSION ? 0xb6 : 0x3e;
    }
    return true;
}

static void check_revision(bool has_coil)
{
    dmm_selector_t d;
    fixture_t f = {.driver = &d, .cs_n = true, .config = 0xff, .port = 0xff, .retrigger = true};
    dmm_selector_io_t io = {&f, reg_write, drive_cs, cs_high, ready, daughter, transfer, wait_us, NULL};
    dmm_selector_init(&d, io, has_coil);
    assert(!dmm_selector_recover(&d) && f.writes == 0);
    f.ready = true;
    assert(dmm_selector_recover(&d) && f.target == DMM_ONBOARD && f.clocks == 1);
    unsigned before = f.writes;
    assert(!dmm_selector_select(&d, (dmm_target_t)2));
    assert(f.writes == before);
    assert(dmm_selector_select(&d, DMM_EXPANSION) && f.target == DMM_EXPANSION && !f.coil);
    assert(!dmm_selector_request_coil(&d, true));
    f.daughter = true;
    assert(dmm_selector_request_coil(&d, true) == has_coil && f.coil == has_coil);
    assert(f.relay_waits == (has_coil ? 2u : 0u)); /* recovery and first make */
    uint8_t tx = 0x20, rx = 0;
    assert(dmm_selector_transfer(&d, &tx, &rx, 1) && rx == 0xb6 && f.cs_n);
    f.cs_n = false;
    assert(!dmm_selector_select(&d, DMM_ONBOARD));
    // Host reset leaves the expander powered. Reinitialization must first drive
    // CS high and then overwrite its retained port before another transaction.
    dmm_selector_init(&d, io, has_coil);
    assert(f.target == DMM_EXPANSION && f.coil == has_coil);
    assert(!dmm_selector_transfer(&d, &tx, &rx, 1));
    assert(dmm_selector_recover(&d) && f.cs_n && f.target == DMM_ONBOARD && !f.coil);
    assert(dmm_selector_transfer(&d, &tx, &rx, 1) && rx == 0x3e);
    f.lose_ready_in_i2c = true;
    assert(!dmm_selector_select(&d, DMM_EXPANSION) && !d.recovered && f.target == DMM_ONBOARD);
    f.lose_ready_in_i2c = true;
    assert(!dmm_selector_recover(&d) && !d.recovered);
    assert(dmm_selector_recover(&d));
    f.fail_next_write = true;
    assert(!dmm_selector_select(&d, DMM_EXPANSION) && !d.recovered);
    assert(!dmm_selector_transfer(&d, &tx, &rx, 1));
    assert(dmm_selector_recover(&d));
    f.lose_ready_in_spi = true;
    assert(!dmm_selector_transfer(&d, &tx, &rx, 1) && f.cs_n && !d.recovered);
    assert(!dmm_selector_select(&d, DMM_EXPANSION));
    f.lose_ready_in_spi = false;
    assert(dmm_selector_recover(&d) && f.transfers == 3);
    f.ready = false;
    assert(!dmm_selector_select(&d, DMM_EXPANSION) && !d.recovered);
}

int main(void)
{
    check_revision(false);
    check_revision(true);
    puts("PASS DMM native selector protocol, READY, warm recovery and explicit daughter request");
    return 0;
}
