#include "mezz_power.h"

#include <assert.h>
#include <stdio.h>

enum {
    U901 = 0x25, U904 = 0x20, STATUS = 0x41,
    OUT1 = 3, CONFIG1 = 7,
    D_MEZZ = 8, D_AUX = 64, EN_3V3 = 4,
    CLK_MEZZ = 128, CLK_RAW = 8, CLK_AUX = 16,
    RAW = 1, GEN = 2, DMM_N = 4, MEZZ = 8,
};

typedef struct {
    uint8_t regs[3][128];
    mezz_supply_state_t source;
    unsigned clock_count[3];
    uint32_t now, on_at[3];
    bool out[3], usb_fault, missing, mezz_fault;
    bool no_mezz, no_raw, no_gen, stuck_raw, dmm;
    bool fail_on_aux_edge, fail_bus;
    unsigned disarm_count;
} fixture_t;

static unsigned index_of(uint8_t address)
{
    switch (address) {
    case U901: return 0;
    case U904: return 1;
    case STATUS: return 2;
    default: assert(false); return 0;
    }
}

static uint8_t drive(fixture_t *f, unsigned i)
{
    return f->regs[i][OUT1] & ~f->regs[i][CONFIG1];
}

static bool read_reg(void *context, uint8_t addr, uint8_t reg, uint8_t *value)
{
    fixture_t *f = context;
    unsigned i = index_of(addr);
    if (f->fail_bus)
        return false;
    *value = f->regs[i][reg];
    if (addr == U904 && reg == 0)
        *value = (f->usb_fault ? 0 : 128) | (f->mezz_fault ? 0 : 64);
    if ((addr == U901 || addr == U904) && reg == 1)
        *value = drive(f, i) | (f->missing && addr == U904);
    if (addr == STATUS && reg == 0) {
        bool mezz = f->out[0] && (drive(f, 0) & EN_3V3) && !f->no_mezz && f->now - f->on_at[0] >= 20;
        bool raw = f->stuck_raw || (f->out[1] && !f->no_raw && f->now - f->on_at[1] >= 100);
        bool gen = f->out[2] && !f->no_gen && f->now - f->on_at[2] >= 200;
        *value = 0xf0 | (mezz ? MEZZ : 0) | (raw ? RAW : 0) | (gen ? GEN : 0) | (f->dmm ? 0 : DMM_N);
    }
    return true;
}

static bool write_reg(void *context, uint8_t addr, uint8_t reg, uint8_t value)
{
    fixture_t *f = context;
    if (f->fail_bus)
        return false;

    unsigned i = index_of(addr);
    uint8_t clocks_before = drive(f, 1);
    f->regs[i][reg] = value;
    uint8_t rising = drive(f, 1) & ~clocks_before;
    const uint8_t clocks[] = {CLK_MEZZ, CLK_RAW, CLK_AUX};
    for (unsigned n = 0; n < 3; ++n) {
        if (!(rising & clocks[n]))
            continue;
        bool enable = n == 0 ? (drive(f, 0) & D_MEZZ) != 0 : (drive(f, 1) & D_AUX) != 0;
        if (enable) {
            assert(n < 1 || (f->out[0] && f->now - f->on_at[0] >= 23));
            assert(n < 2 || (f->out[1] && f->now - f->on_at[1] >= 103));
            f->clock_count[n]++;
            f->on_at[n] = f->now;
        }
        f->out[n] = enable;
        if (enable && n == 2 && f->fail_on_aux_edge) {
            f->fail_on_aux_edge = false;
            return false;
        }
    }
    return true;
}

static bool read_supply(void *context, mezz_supply_state_t *source)
{
    *source = ((fixture_t *)context)->source;
    return true;
}

static void disarm(void *context)
{
    ++((fixture_t *)context)->disarm_count;
}

static void init(fixture_t *f)
{
    *f = (fixture_t){
        .source = {
            .supply = MEZZ_SUPPLY_BATTERY,
            .generation = 1,
            .vsys_mv = 3702,
            .available_vsys_mw = 9811,
            .battery_emf_lower_mv = 4100,
            .battery_path_upper_mohm = 150,
            .qualified = true, .lab_and_charge_off = true, .adc_and_pll_in_powerdown = true,
        },
    };
    for (unsigned i = 0; i < 2; ++i) {
        f->regs[i][OUT1] = 0xff;
        f->regs[i][6] = 0xff;
        f->regs[i][CONFIG1] = 0xff;
    }
    f->regs[2][3] = 0xff;
}

static mezz_power_state_t service(fixture_t *f, mezz_power_t *p, unsigned steps)
{
    while (steps--)
        (void)mezz_power_step(p, ++f->now);
    return p->state;
}

static void assert_off(fixture_t *f)
{
    assert(!f->out[0] && !f->out[1] && !f->out[2]);
    assert((drive(f, 0) & (EN_3V3 | D_MEZZ)) == 0);
    assert((drive(f, 1) & (CLK_AUX | CLK_RAW | CLK_MEZZ | D_AUX)) == 0);
    assert(f->disarm_count > 0);
}

int main(void)
{
    fixture_t f;
    mezz_power_t power;
    const mezz_power_io_t io = {
        .context = &f, .read_reg = read_reg, .write_reg = write_reg,
        .read_supply = read_supply, .disarm_instrument = disarm,
    };
    init(&f);
    f.out[0] = f.out[1] = f.out[2] = true;
    /* Other clients own the RF, gauge, audio and panel controls. */
    f.regs[0][CONFIG1] = 0xef;
    f.regs[1][CONFIG1] = 0xdf;
    assert(mezz_power_init(&power, &io));
    assert_off(&f);
    assert((f.regs[0][OUT1] & 0xf3) == 0xf3 && (f.regs[0][CONFIG1] & 0xf3) == 0xe3);
    assert((f.regs[1][OUT1] & 0x27) == 0x27 && (f.regs[1][CONFIG1] & 0x27) == 0x07);
    assert(f.regs[2][0x50] == 0x40);

    if (!FABBIT_EXPERIMENTAL_SMA) {
        unsigned disarms = f.disarm_count;
        assert(!mezz_power_start(&power, 10, true, f.now));
        assert(f.disarm_count == disarms && power.state == MEZZ_POWER_OFF);
        assert_off(&f);
        assert(mezz_power_start(&power, 10, false, f.now));
        assert(service(&f, &power, 1080) == MEZZ_POWER_MEZZ_READY);
        assert(!mezz_power_start(&power, 11, true, f.now));
        assert(service(&f, &power, 1) == MEZZ_POWER_MEZZ_READY);
        assert(f.clock_count[0] == 1 && f.clock_count[1] == 0 && f.clock_count[2] == 0);
        assert(mezz_power_stop(&power));
        assert_off(&f);
        puts("PASS standard MEZZ startup rejects SMA without pulsing the generator latches");
        return 0;
    }

    assert(mezz_power_start(&power, 10, true, f.now));
    assert(service(&f, &power, 1000) == MEZZ_POWER_VERIFY_OFF);
    assert(f.clock_count[0] == 0);
    assert(service(&f, &power, 360) == MEZZ_POWER_GENERATOR_READY);
    assert(f.clock_count[0] == 1 && f.clock_count[1] == 1 && f.clock_count[2] == 1);
    f.dmm = true;
    mezz_power_status_t status;
    assert(mezz_power_read_status(&io, &status) && status.dmm_fast_cont_asserted);
    assert(service(&f, &power, 10) == MEZZ_POWER_GENERATOR_READY);
    f.no_gen = true;
    assert(service(&f, &power, 1) == MEZZ_POWER_FAULT);
    assert_off(&f);
    f.no_gen = false;
    assert(!mezz_power_start(&power, 10, true, f.now));

    assert(mezz_power_start(&power, 11, false, f.now));
    assert(service(&f, &power, 1080) == MEZZ_POWER_MEZZ_READY);
    f.source.supply = MEZZ_SUPPLY_PD;
    f.source.generation++;
    assert(service(&f, &power, 1) == MEZZ_POWER_FAULT);
    assert_off(&f);
    assert(!mezz_power_start(&power, 11, true, f.now));

    const uint8_t fail_stage[] = {MEZZ, RAW, GEN};
    const unsigned bound[] = {1160, 1300, 1650};
    for (unsigned i = 0; i < sizeof(fail_stage); ++i) {
        f.no_mezz = fail_stage[i] == MEZZ;
        f.no_raw = fail_stage[i] == RAW;
        f.no_gen = fail_stage[i] == GEN;
        assert(mezz_power_start(&power, 12+i, true, f.now));
        assert(service(&f, &power, bound[i]) == MEZZ_POWER_FAULT);
        assert_off(&f);
    }
    f.no_gen = false;
    f.stuck_raw = true;
    assert(mezz_power_start(&power, 15, true, f.now));
    unsigned starts = f.clock_count[0];
    assert(service(&f, &power, 1510) == MEZZ_POWER_FAULT && f.clock_count[0] == starts);
    assert_off(&f);

    f.stuck_raw = false;
    f.fail_on_aux_edge = true;
    assert(mezz_power_start(&power, 16, true, f.now));
    assert(service(&f, &power, 1170) == MEZZ_POWER_FAULT && !f.fail_on_aux_edge);
    assert_off(&f);

    f.source.charger_supplement_or_dpm = true;
    assert(!mezz_power_start(&power, 17, true, f.now));
    assert_off(&f);
    f.source.charger_supplement_or_dpm = false;
    f.source.supply = MEZZ_SUPPLY_BATTERY;
    f.source.battery_path_upper_mohm = 151;
    assert(!mezz_power_start(&power, 18, true, f.now));
    assert_off(&f);
    f.source.battery_path_upper_mohm = 150;
    f.source.vsys_mv = 3701;
    assert(!mezz_power_start(&power, 19, true, f.now));
    f.source.vsys_mv = 3702;
    f.source.adc_and_pll_in_powerdown = false;
    assert(!mezz_power_start(&power, 20, true, f.now));
    f.source.adc_and_pll_in_powerdown = true;
    assert(mezz_power_start(&power, 21, true, f.now));
    f.now += 11;
    assert(mezz_power_step(&power, f.now) == MEZZ_POWER_FAULT);
    assert_off(&f);

    assert(mezz_power_start(&power, 22, true, f.now));
    assert(service(&f, &power, 1360) == MEZZ_POWER_GENERATOR_READY);
    f.fail_bus = true;
    unsigned disarms = f.disarm_count;
    assert(service(&f, &power, 1) == MEZZ_POWER_FAULT && f.disarm_count == disarms + 1);
    assert(f.out[0] && f.out[1] && f.out[2]); /* A broken bus cannot confirm shutoff. */
    f.fail_bus = false;
    assert(service(&f, &power, 1) == MEZZ_POWER_FAULT);
    assert(mezz_power_stop(&power));
    assert_off(&f);

    assert(mezz_power_start(&power, 23, true, f.now));
    assert(service(&f, &power, 1360) == MEZZ_POWER_GENERATOR_READY);
    f.regs[1][CONFIG1] = 0xff;
    f.regs[1][OUT1] = 0xff;
    assert(service(&f, &power, 1) == MEZZ_POWER_FAULT);
    assert_off(&f);

    init(&f);
    f.now = UINT32_MAX - 10;
    assert(mezz_power_init(&power, &io));
    assert(mezz_power_start(&power, UINT32_MAX, false, f.now));
    assert(service(&f, &power, 1080) == MEZZ_POWER_MEZZ_READY);
    assert(mezz_power_stop(&power));
    assert(mezz_power_start(&power, 0, false, f.now));
    assert(service(&f, &power, 1080) == MEZZ_POWER_MEZZ_READY);
    assert(mezz_power_stop(&power));
    f.mezz_fault = true;
    assert(mezz_power_start(&power, 1, false, f.now));
    assert(service(&f, &power, 1010) == MEZZ_POWER_VERIFY_OFF);
    assert(service(&f, &power, 500) == MEZZ_POWER_FAULT);
    f.mezz_fault = true;
    assert(mezz_power_start(&power, 2, false, f.now));
    assert(service(&f, &power, 500) == MEZZ_POWER_VERIFY_OFF);
    f.mezz_fault = false;
    assert(service(&f, &power, 580) == MEZZ_POWER_MEZZ_READY);
    assert(mezz_power_stop(&power));
    assert_off(&f);

    puts("MEZZ power sequencing, independent feedback and failure paths passed");
}
