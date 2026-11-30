#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#include "../ports/ch32h417/pd_bus.h"

typedef struct {
    uint32_t now, raised_at;
    unsigned transactions, calls, reset_writes;
    bool kelvin, request, configured, stretched, no_grant, no_release;
} model;

static uint32_t time_us(void *context)
{
    return ((model *)context)->now;
}

static void wait_us(void *context, unsigned delay)
{
    ((model *)context)->now += delay;
}

static bool kelvin_active(void *context)
{
    return ((model *)context)->kelvin;
}

static bool grant(const model *m)
{
    const uint32_t age = m->now - m->raised_at;
    return !m->no_grant && m->request && age >= 500 && age < 2200;
}

static bool exchange(void *context, uint8_t address, const uint8_t *write,
                     size_t write_size, uint8_t *read, size_t read_size,
                     unsigned timeout)
{
    model *m = context;
    m->calls++;
    if (address == 0x23) {
        assert(grant(m) && !m->kelvin && timeout == 800);
        assert(write_size == 1 && write[0] == 3 && read_size == 5);
        m->transactions++;
        if (!m->stretched) {
            read[0] = 4;
            m->now += 720;
            return true;
        }
        m->now += timeout;
        return false;
    }
    assert(address == 0x39 && timeout == 450);
    if (m->stretched && m->transactions && grant(m)) {
        m->now += timeout;
        return false;
    }
    m->now += 100;
    if (write_size == 1) {
        assert(write[0] == 0 && read_size == 1);
        read[0] = (m->request ? 1u : 0u) | (grant(m) ? 0u : 2u);
        return true;
    }
    assert(write_size == 2 && !read_size);
    if (write[0] == 1) {
        if (write[1]) {
            assert(m->configured && !m->request);
            m->raised_at = m->now;
        } else {
            m->reset_writes++;
            if (m->no_release && m->request)
                return false;
        }
        m->request = write[1] != 0;
    } else if (write[0] == 2) {
        assert(write[1] == 0 && !m->request);
    } else {
        assert(write[0] == 3 && write[1] == 0xfe && !m->request && m->reset_writes);
        m->configured = true;
    }
    return true;
}

int main(void)
{
    pd_bus_t bus;
    model m = {.now = UINT32_MAX - 2000u};
    pd_bus_init(&bus, (pd_bus_io_t){&m, time_us, wait_us, kelvin_active, exchange});
    const uint8_t reg = 3;
    uint8_t rx[5];
    assert(!pd_bus_is_idle(&bus));
    assert(pd_bus_quiesce(&bus));
    assert(pd_bus_is_idle(&bus));
    assert(pd_bus_exchange(&bus, &reg, 1, rx, sizeof rx));
    assert(rx[0] == 4 && m.transactions == 1 && pd_bus_is_idle(&bus));
    unsigned calls = m.calls;
    const uint8_t srdy[] = {0x08, 4, 'S', 'R', 'D', 'Y'};
    assert(!pd_bus_exchange(&bus, srdy, sizeof srdy, NULL, 0));
    assert(!pd_bus_exchange(&bus, srdy, 2, rx, 1));
    assert(!pd_bus_exchange(&bus, &reg, 1, NULL, 0));
    assert(pd_bus_is_idle(&bus) && m.calls == calls);
    m.kelvin = true;
    assert(!pd_bus_exchange(&bus, &reg, 1, rx, sizeof rx));
    assert(!pd_bus_quiesce(&bus));
    assert(pd_bus_is_idle(&bus) && m.calls == calls);
    m.kelvin = false;
    assert(!pd_bus_exchange(&bus, &reg, 1, rx, 6));
    assert(m.calls == calls);
    m.no_grant = true;
    assert(!pd_bus_exchange(&bus, &reg, 1, rx, sizeof rx));
    assert(m.transactions == 1 && pd_bus_is_idle(&bus) && !m.request);
    m.no_grant = false;
    m.stretched = true;
    assert(!pd_bus_exchange(&bus, &reg, 1, rx, sizeof rx));
    assert(m.transactions == 2 && pd_bus_is_idle(&bus) && !grant(&m));
    m.stretched = false;
    m.no_release = true;
    assert(!pd_bus_exchange(&bus, &reg, 1, rx, sizeof rx));
    assert(m.transactions == 3 && !pd_bus_is_idle(&bus) && !grant(&m));
    m.no_release = false;
    assert(pd_bus_quiesce(&bus));
    assert(pd_bus_exchange(&bus, &reg, 1, rx, sizeof rx));
    assert(m.transactions == 4 && pd_bus_is_idle(&bus));
    puts("PD request/grant admission, timeout, recovery and Kelvin exclusion passed");
}
