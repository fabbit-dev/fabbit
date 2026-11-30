#include "mezz_power.h"

enum {
    U901 = 0x25, U904 = 0x20, U2906 = 0x41,
    INPUT0 = 0, INPUT1 = 1, OUTPUT1 = 3, POLARITY0 = 4, POLARITY1 = 5,
    CONFIG0 = 6, CONFIG1 = 7,
    STATUS_INPUT = 0, STATUS_POLARITY = 2, STATUS_CONFIG = 3, STATUS_SPECIAL = 0x50,
    STATUS_PU_DISABLED = 1u << 6, STATUS_P3_AS_INT = 1u << 7, STATUS_PORTS = 0x0f,
    EN_MEZZ_3V3 = 1u << 2, MEZZ_D = 1u << 3,
    RAW_CLK = 1u << 3, AUX_CLK = 1u << 4, AUX_D = 1u << 6, MEZZ_CLK = 1u << 7,
    MEZZ_PRESENT_N = 1u << 0, MEZZ_3V3_FLT_N = 1u << 6, MEZZ_VSYS_FLT_N = 1u << 7,
    RAW_PG = 1u << 0, GEN_PG = 1u << 1, FAST_CONT_N = 1u << 2, MEZZ_PG = 1u << 3,
    U901_OWNED = EN_MEZZ_3V3 | MEZZ_D, U904_OWNED = RAW_CLK | AUX_CLK | AUX_D | MEZZ_CLK,
    MIN_MEZZ_OFF_MS = 1000, OFF_TIMEOUT_MS = 1500, MEZZ_TIMEOUT_MS = 150, RAW_TIMEOUT_MS = 250,
    GENERATOR_TIMEOUT_MS = 500, PG_STABLE_MS = 3, MAX_SERVICE_GAP_MS = 10,
    PD_VSYS_MIN_MV = 3550, BAT_VSYS_MIN_MV = 3702, FULL_PROFILE_MIN_MW = 9801,
};

static bool valid_io(const mezz_power_io_t *io)
{
    return io && io->read_reg && io->write_reg && io->read_supply && io->disarm_instrument;
}

static bool read_is(const mezz_power_io_t *io, uint8_t addr, uint8_t reg, uint8_t mask, uint8_t want)
{
    uint8_t value;
    return io->read_reg(io->context, addr, reg, &value) && (value & mask) == want;
}

static bool update(const mezz_power_io_t *io, uint8_t addr, uint8_t reg, uint8_t mask, uint8_t want)
{
    uint8_t before;
    if (!io->read_reg(io->context, addr, reg, &before))
        return false;
    uint8_t after = (before & ~mask) | want;
    return (after == before || io->write_reg(io->context, addr, reg, after))
        && read_is(io, addr, reg, UINT8_MAX, after);
}

static bool output(const mezz_power_io_t *io, uint8_t addr, uint8_t mask, uint8_t want)
{
    return update(io, addr, OUTPUT1, mask, want)
        && read_is(io, addr, CONFIG1, mask, 0)
        && read_is(io, addr, INPUT1, mask, want);
}

static bool prepare_outputs(const mezz_power_io_t *io, uint8_t addr, uint8_t mask)
{
    /* Outputs power up as inputs with all output latches high. */
    return update(io, addr, OUTPUT1, mask, 0)
        && update(io, addr, CONFIG1, mask, 0)
        && read_is(io, addr, INPUT1, mask, 0);
}

static bool commands_idle(const mezz_power_io_t *io, bool mezz_3v3)
{
    return read_is(io, U901, CONFIG1, U901_OWNED, 0)
        && read_is(io, U904, CONFIG1, U904_OWNED, 0)
        && read_is(io, U901, INPUT1, U901_OWNED, mezz_3v3 ? EN_MEZZ_3V3 : 0)
        && read_is(io, U904, INPUT1, U904_OWNED, 0);
}

static bool prepare_status(const mezz_power_io_t *io)
{
    return update(io, U2906, STATUS_CONFIG, STATUS_PORTS, STATUS_PORTS)
        && update(io, U2906, STATUS_SPECIAL, STATUS_P3_AS_INT | STATUS_PU_DISABLED, STATUS_PU_DISABLED)
        && update(io, U2906, STATUS_POLARITY, STATUS_PORTS, 0);
}

static bool pulse(const mezz_power_io_t *io, uint8_t clock)
{
    bool high = output(io, U904, clock, clock);
    /* An I2C error can be reported after the write reached the target. */
    bool low = output(io, U904, clock, 0);
    return high && low;
}

static bool switch_off(const mezz_power_io_t *io)
{
    io->disarm_instrument(io->context);
    bool port904 = prepare_outputs(io, U904, U904_OWNED);
    bool off_aux = port904 && pulse(io, AUX_CLK);
    bool off_raw = port904 && pulse(io, RAW_CLK);
    bool port901 = prepare_outputs(io, U901, U901_OWNED);
    bool off_mezz = port901 && port904 && pulse(io, MEZZ_CLK);
    return off_aux && off_raw && off_mezz;
}

bool mezz_power_read_status(const mezz_power_io_t *io, mezz_power_status_t *status)
{
    uint8_t flags, present, feedback;
    const uint8_t faults = MEZZ_3V3_FLT_N | MEZZ_VSYS_FLT_N;
    if (!io || !io->read_reg || !status
        || !read_is(io, U904, CONFIG0, faults, faults)
        || !read_is(io, U904, CONFIG1, MEZZ_PRESENT_N, MEZZ_PRESENT_N)
        || !read_is(io, U904, POLARITY0, faults, 0)
        || !read_is(io, U904, POLARITY1, MEZZ_PRESENT_N, 0)
        || !read_is(io, U2906, STATUS_CONFIG, STATUS_PORTS, STATUS_PORTS)
        || !read_is(io, U2906, STATUS_POLARITY, STATUS_PORTS, 0)
        || !read_is(io, U2906, STATUS_SPECIAL, STATUS_P3_AS_INT | STATUS_PU_DISABLED, STATUS_PU_DISABLED)
        || !io->read_reg(io->context, U904, INPUT0, &flags)
        || !io->read_reg(io->context, U904, INPUT1, &present)
        || !io->read_reg(io->context, U2906, STATUS_INPUT, &feedback))
        return false;

    *status = (mezz_power_status_t){
        .present = !(present & MEZZ_PRESENT_N),
        .vsys_fault = !(flags & MEZZ_VSYS_FLT_N),
        .rail_3v3_fault = !(flags & MEZZ_3V3_FLT_N),
        .mezz_ready = (feedback & MEZZ_PG) != 0,
        .raw_ready = (feedback & RAW_PG) != 0,
        .generator_ready = (feedback & GEN_PG) != 0,
        .dmm_fast_cont_asserted = !(feedback & FAST_CONT_N),
    };
    return true;
}

bool mezz_power_init(mezz_power_t *p, const mezz_power_io_t *io)
{
    if (!p)
        return false;
    *p = (mezz_power_t){.io = io, .state = MEZZ_POWER_FAULT};
    return mezz_power_stop(p);
}

bool mezz_power_stop(mezz_power_t *p)
{
    if (!p || !valid_io(p->io))
        return false;
    bool off = switch_off(p->io);
    bool configured = prepare_status(p->io);
    p->shutdown_pending = !off;
    p->state = off && configured ? MEZZ_POWER_OFF : MEZZ_POWER_FAULT;
    return p->state == MEZZ_POWER_OFF;
}

static bool supply_allowed(const mezz_power_t *p, const mezz_supply_state_t *source)
{
    if (!source->qualified || source->charger_supplement_or_dpm
        || !source->lab_and_charge_off || source->available_vsys_mw < FULL_PROFILE_MIN_MW)
        return false;
    if (source->supply == MEZZ_SUPPLY_BATTERY) {
        return source->battery_emf_lower_mv >= 4100 && source->battery_path_upper_mohm <= 150
            && source->vsys_mv >= BAT_VSYS_MIN_MV && source->adc_and_pll_in_powerdown;
    }
    return source->supply == MEZZ_SUPPLY_PD && source->vsys_mv >= PD_VSYS_MIN_MV
        && (!p->generator || source->adc_and_pll_in_powerdown);
}

static void transition(mezz_power_t *p, mezz_power_state_t state, uint32_t now)
{
    p->state = state;
    p->since_ms = now;
    p->ready_observed = false;
}

static mezz_power_state_t trip(mezz_power_t *p)
{
    p->shutdown_pending = !switch_off(p->io);
    p->state = MEZZ_POWER_FAULT;
    return p->state;
}

bool mezz_power_start(mezz_power_t *p, uint32_t id, bool generator, uint32_t now)
{
    if ((generator && !FABBIT_EXPERIMENTAL_SMA) || !p || !valid_io(p->io)
        || (p->state != MEZZ_POWER_OFF && p->state != MEZZ_POWER_FAULT)
        || (p->request_seen && (id == p->request_id || id - p->request_id >= UINT32_C(0x80000000))))
        return false;
    p->request_id = id;
    p->request_seen = true;
    p->generator = generator;
    mezz_supply_state_t source;
    if (!mezz_power_stop(p) || !p->io->read_supply(p->io->context, &source) || !supply_allowed(p, &source))
        return false;
    p->supply = source.supply;
    p->generation = source.generation;
    p->last_service_ms = now;
    p->off_clock_started = false;
    transition(p, MEZZ_POWER_VERIFY_OFF, now);
    return true;
}

static bool stable(mezz_power_t *p, bool ready, uint32_t now)
{
    if (!ready || !p->ready_observed) {
        p->ready_since_ms = now;
        p->ready_observed = ready;
    }
    return ready && now - p->ready_since_ms >= PG_STABLE_MS;
}

static bool latch_on(const mezz_power_io_t *io, uint8_t address, uint8_t data, uint8_t clock)
{
    bool captured = output(io, address, data, data) && pulse(io, clock);
    bool idle = output(io, address, data, 0);
    return captured && idle;
}

mezz_power_state_t mezz_power_step(mezz_power_t *p, uint32_t now)
{
    if (!p || !valid_io(p->io))
        return MEZZ_POWER_FAULT;
    if (p->state == MEZZ_POWER_OFF || p->state == MEZZ_POWER_FAULT) {
        /* Complete a failed shutdown once transport returns, with D held low.
         * The software fault remains latched until a new operator request. */
        if (p->shutdown_pending)
            p->shutdown_pending = !switch_off(p->io);
        return p->state;
    }

    if (now - p->last_service_ms > MAX_SERVICE_GAP_MS)
        return trip(p);
    p->last_service_ms = now;

    mezz_power_status_t status;
    mezz_supply_state_t source;
    const mezz_power_io_t *io = p->io;
    bool verifying_off = p->state == MEZZ_POWER_VERIFY_OFF;
    if (!io->read_supply(io->context, &source) || !supply_allowed(p, &source)
        || source.generation != p->generation || source.supply != p->supply
        || !commands_idle(io, !verifying_off)
        || !mezz_power_read_status(io, &status) || !status.present)
        return trip(p);
    bool fault = status.vsys_fault || status.rail_3v3_fault;
    if (!verifying_off && fault)
        return trip(p);
    if (verifying_off && !p->off_clock_started) {
        /* Timestamp a poll after completed low-D latch commands. The request
         * timestamp precedes those I2C transactions. */
        p->since_ms = now;
        p->off_clock_started = true;
    }

    uint32_t elapsed = now - p->since_ms;
    switch (p->state) {
    case MEZZ_POWER_VERIFY_OFF:
        if (elapsed >= OFF_TIMEOUT_MS)
            return trip(p);
        if (stable(p, !fault && !status.mezz_ready && !status.raw_ready && !status.generator_ready, now)
            && elapsed >= MIN_MEZZ_OFF_MS) {
            if (!latch_on(io, U901, MEZZ_D, MEZZ_CLK) || !output(io, U901, EN_MEZZ_3V3, EN_MEZZ_3V3))
                return trip(p);
            transition(p, MEZZ_POWER_WAIT_RAILS, now);
        }
        break;
    case MEZZ_POWER_WAIT_RAILS:
        if (elapsed >= MEZZ_TIMEOUT_MS || status.raw_ready || status.generator_ready)
            return trip(p);
        if (stable(p, status.mezz_ready, now)) {
            if (!p->generator) {
                transition(p, MEZZ_POWER_MEZZ_READY, now);
                break;
            }
            if (!latch_on(io, U904, AUX_D, RAW_CLK))
                return trip(p);
            transition(p, MEZZ_POWER_WAIT_RAW, now);
        }
        break;
    case MEZZ_POWER_WAIT_RAW:
        if (elapsed >= RAW_TIMEOUT_MS || !status.mezz_ready || status.generator_ready)
            return trip(p);
        if (stable(p, status.raw_ready, now)) {
            if (!latch_on(io, U904, AUX_D, AUX_CLK))
                return trip(p);
            transition(p, MEZZ_POWER_WAIT_GENERATOR, now);
        }
        break;
    case MEZZ_POWER_WAIT_GENERATOR:
        if (elapsed >= GENERATOR_TIMEOUT_MS || !status.mezz_ready || !status.raw_ready)
            return trip(p);
        if (stable(p, status.generator_ready, now))
            transition(p, MEZZ_POWER_GENERATOR_READY, now);
        break;
    case MEZZ_POWER_MEZZ_READY:
        if (!status.mezz_ready || status.raw_ready || status.generator_ready)
            return trip(p);
        break;
    case MEZZ_POWER_GENERATOR_READY:
        if (!status.mezz_ready || !status.raw_ready || !status.generator_ready)
            return trip(p);
        break;
    default:
        return trip(p);
    }
    return p->state;
}
