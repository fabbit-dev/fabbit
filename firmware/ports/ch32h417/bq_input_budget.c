#include "bq_input_budget.h"

/* BQ25798 SLUSDV2C §7.3.14, §7.5.1.4–5 and §7.5.1.12–18. */
enum {
    BQ_ADDRESS = 0x6b,
    VINDPM = 0x05, IINDPM = 0x06,
    CONTROL0 = 0x0f, CONTROL2 = 0x11, CONTROL3 = 0x12, CONTROL5 = 0x14, MPPT = 0x15,
    STATUS0 = 0x1b, STATUS2 = 0x1d,
    EN_CHG = 0x20, EN_ICO = 0x10, FORCE_ICO = 8, EN_HIZ = 4, EN_BACKUP = 1,
    DETECTION = 0xf8, ACTIVE_DETECTION = 0xc0, SDRV_CONTROL = 6, EN_OTG = 0x40, EN_MPPT = 1,
    EN_IINDPM = 4, EN_EXTILIM = 2,
    INPUT_DPM = 0xc0, WD_EXPIRED = 0x20, POWER_GOOD = 8, VBUS_PRESENT = 1,
    BC12_DONE = 1, DPDM_ACTIVE = 2, THERMAL_REGULATION = 4,
    EFUSE_MIN_MA = 849, EFUSE_MAX_MA = 1152,
    RESTRICTED_SETTING_MA = 100,
    CONTROL0_INHIBITS = EN_CHG | EN_ICO | FORCE_ICO | EN_HIZ | EN_BACKUP,
};

static bool read_reg(const bq_input_io *io, uint8_t reg, uint8_t *buf, size_t len)
{
    return io->exchange(io->context, BQ_ADDRESS, &reg, 1, buf, len);
}

static bool write_mask(const bq_input_io *io, uint8_t reg, uint8_t mask, uint8_t bits)
{
    uint8_t old, actual;
    if (!read_reg(io, reg, &old, 1))
        return false;
    const uint8_t target = (old & (uint8_t)~mask) | bits;
    const uint8_t bytes[] = {reg, target};
    return ((target == old) || io->exchange(io->context, BQ_ADDRESS, bytes, sizeof bytes, NULL, 0))
        && read_reg(io, reg, &actual, 1) && actual == target;
}

static bool limit_is(const bq_input_io *io, uint16_t ma)
{
    uint8_t actual[2];
    const uint16_t code = ma / 10u;
    return read_reg(io, IINDPM, actual, sizeof actual)
        && actual[0] == (code >> 8) && actual[1] == (code & 0xffu);
}

static bool write_limit(const bq_input_io *io, uint16_t ma)
{
    const uint16_t code = ma / 10u;
    const uint8_t bytes[] = {IINDPM, code >> 8, code & 0xffu};
    return io->exchange(io->context, BQ_ADDRESS, bytes, sizeof bytes, NULL, 0)
        && limit_is(io, ma);
}

static bool restricted_source_ready(const bq_input_source *s)
{
    return s->fresh_sink && s->ramp_done && s->lab_off && s->restricted_input_safe && s->detection_idle;
}

static bool detection_stopped(const bq_input_io *io)
{
    uint8_t status;
    return read_reg(io, STATUS2, &status, 1) && !(status & DPDM_ACTIVE);
}

static bool read_input_ready(const bq_input_io *io, uint8_t exclude)
{
    uint8_t status;
    return read_reg(io, STATUS0, &status, 1)
        && (status & (exclude | WD_EXPIRED | POWER_GOOD | VBUS_PRESENT)) == (POWER_GOOD | VBUS_PRESENT);
}

static bool full_input_ready(const bq_input_io *io)
{
    uint8_t status;
    return read_reg(io, STATUS2, &status, 1) && !(status & (DPDM_ACTIVE | THERMAL_REGULATION))
        && read_input_ready(io, INPUT_DPM);
}

static bool inhibit_restricted(const bq_input_io *io)
{
    /* Independent attempts let us restore the external clamp even if control
       or current-register traffic fails. Leave Hi-Z in place on uncertainty. */
    const bool hi = write_mask(io, CONTROL0, CONTROL0_INHIBITS, EN_HIZ);
    const bool detector_off = write_mask(io, CONTROL2, DETECTION, 0);
    const bool clamped = write_mask(io, CONTROL5, EN_IINDPM | EN_EXTILIM, EN_IINDPM | EN_EXTILIM);
    const bool low = write_limit(io, RESTRICTED_SETTING_MA);
    return hi && detector_off && clamped && low;
}

static bool restricted_readback(const bq_input_io *io)
{
    uint8_t control;
    return read_reg(io, CONTROL0, &control, 1) && !(control & CONTROL0_INHIBITS)
        && read_reg(io, CONTROL2, &control, 1) && !(control & (DETECTION | SDRV_CONTROL))
        && read_reg(io, CONTROL5, &control, 1) && (control & (EN_IINDPM | EN_EXTILIM)) == (EN_IINDPM | EN_EXTILIM)
        && detection_stopped(io) && limit_is(io, RESTRICTED_SETTING_MA)
        && read_input_ready(io, 0);
}

bq_input_state bq_input_restrict(const bq_input_io *io)
{
    if (!io || !io->exchange)
        return BQ_INPUT_STATE_UNKNOWN;
    uint8_t control;
    if (!read_reg(io, CONTROL3, &control, 1) || (control & EN_OTG)
        || !read_reg(io, CONTROL2, &control, 1) || (control & SDRV_CONTROL)
        || !inhibit_restricted(io))
        return BQ_INPUT_STATE_UNKNOWN;
    bq_input_source start, current;
    if (!io->source || !io->source(io->context, &start) || !restricted_source_ready(&start))
        return BQ_INPUT_INHIBITED;
    if (!detection_stopped(io))
        return BQ_INPUT_STATE_UNKNOWN;
    if (!write_mask(io, CONTROL0, CONTROL0_INHIBITS, 0)) {
        (void)inhibit_restricted(io);
        return BQ_INPUT_STATE_UNKNOWN;
    }
    /* Exiting Hi-Z and its register readback span multiple bus operations.
       Require the same valid Sink epoch afterward, even at the 100 mA setting. */
    if (!io->source(io->context, &current) || current.epoch != start.epoch
        || !restricted_source_ready(&current) || !restricted_readback(io))
        return inhibit_restricted(io)
            ? BQ_INPUT_INHIBITED : BQ_INPUT_STATE_UNKNOWN;
    return BQ_INPUT_RESTRICTED;
}

static bool source_matches(const bq_input_source *s, const bq_input_envelope *e)
{
    return s->fresh_sink && s->pdo_mv == 15000 && s->contract_ma >= 1500
        && s->ramp_done && s->lab_off && s->vsys_hold_up && s->detection_idle
        && EFUSE_MAX_MA + e->overhead_max_ma <= s->contract_ma;
}

static bool envelope_fits(const bq_input_envelope *e)
{
    /* A register read confirms the programmed code, not its actual regulation
       window. No 15 V current accuracy is assumed without supplied bounds. */
    if (!e || e->setting_ma < 100 || e->setting_ma > 3300 || e->setting_ma % 10
        || !e->current_min_ma || e->current_min_ma > e->current_max_ma
        || e->current_max_ma > EFUSE_MIN_MA || !e->overhead_max_ma
        || !e->bq_vbus_min_mv || e->bq_vbus_min_mv > 14250
        || e->vindpm_setting_mv < 3600 || e->vindpm_setting_mv % 100
        || e->vindpm_setting_mv > e->vindpm_max_mv || e->vindpm_max_mv >= e->bq_vbus_min_mv
        || !e->efficiency_min_permille || e->efficiency_min_permille > 1000
        || !e->system_mw || e->reserve_mw < 250)
        return false;
    uint32_t input_mw = ((uint32_t)e->bq_vbus_min_mv * e->current_min_ma) / 1000u;
    uint32_t available_mw = input_mw * e->efficiency_min_permille / 1000u;
    return e->system_mw <= available_mw && e->reserve_mw <= available_mw - e->system_mw;
}

bq_input_state bq_input_commission(const bq_input_io *io, const bq_input_envelope *e)
{
    bq_input_source start, current;
    uint8_t status[2], control, voltage;
    if (!io || !io->exchange)
        return BQ_INPUT_STATE_UNKNOWN;
    if (!io->source || !envelope_fits(e) || !io->source(io->context, &start)
        || !source_matches(&start, e))
        return bq_input_restrict(io);

    /* Require completed input detection before taking ownership of REG06.
       Refuse non-Sink modes rather than writing to a live OTG/ship state. */
    if (!read_reg(io, STATUS0, status, sizeof status)
        || (status[0] & (POWER_GOOD | VBUS_PRESENT)) != (POWER_GOOD | VBUS_PRESENT)
        || !read_reg(io, CONTROL2, &control, 1) || (control & SDRV_CONTROL)
        || ((control & ACTIVE_DETECTION) && !(status[1] & BC12_DONE))
        || !detection_stopped(io)
        || !read_reg(io, CONTROL3, &control, 1) || (control & EN_OTG)
        || !read_reg(io, MPPT, &control, 1) || (control & EN_MPPT)
        || !read_reg(io, VINDPM, &voltage, 1) || voltage * 100u != e->vindpm_setting_mv
        || !write_mask(io, CONTROL0, CONTROL0_INHIBITS, EN_HIZ)
        || !write_mask(io, CONTROL2, DETECTION, 0)
        || !write_mask(io, CONTROL5, EN_IINDPM | EN_EXTILIM, EN_IINDPM)
        || !write_limit(io, e->setting_ma)
        || !io->source(io->context, &current) || current.epoch != start.epoch
        || !source_matches(&current, e)
        || !write_mask(io, CONTROL0, CONTROL0_INHIBITS, 0)
        || !read_reg(io, STATUS0, status, 1) || (status[0] & WD_EXPIRED)
        || (status[0] & (POWER_GOOD | VBUS_PRESENT)) != (POWER_GOOD | VBUS_PRESENT)
        || !limit_is(io, e->setting_ma)
        || !read_reg(io, CONTROL5, &control, 1) || (control & (EN_IINDPM | EN_EXTILIM)) != EN_IINDPM
        || !read_reg(io, CONTROL2, &control, 1) || (control & (DETECTION | SDRV_CONTROL))
        || !read_reg(io, CONTROL0, &control, 1) || (control & CONTROL0_INHIBITS)
        || !read_reg(io, VINDPM, &voltage, 1) || voltage * 100u != e->vindpm_setting_mv
        || !io->source(io->context, &current) || current.epoch != start.epoch
        || !source_matches(&current, e)
        || !full_input_ready(io))
        return bq_input_restrict(io);
    return BQ_INPUT_COMMISSIONED;
}
