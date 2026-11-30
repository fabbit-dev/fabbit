#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "ch32h417_gpio.h"
#include "ch32h417_rcc.h"
#include "supervisor_io.h"

static uint16_t gpio, gpio_b, gpio_f;
static bool clocked, configured;
static unsigned elapsed, en_at, bus_ops, fail_op, rf_calls, rf_fails;
static uint8_t regs[8];
static bool strap_stuck;
static unsigned bad_line;

uint8_t GPIO_ReadInputDataBit(int bank, uint16_t pin)
{
    if (bank == GPIOC && pin == GPIO_Pin_11) return bad_line != 1;
    if (bank == GPIOE && pin == GPIO_Pin_7) return bad_line != 2;
    if (bank == GPIOE && pin == GPIO_Pin_11) return bad_line != 3;
    if (bank == GPIOB && pin == GPIO_Pin_3) return bad_line == 4;
    assert(bank == GPIOB && pin == GPIO_Pin_5);
    return bad_line == 5;
}

void RCC_HB2PeriphClockCmd(unsigned mask, int enable)
{
    assert(mask == (RCC_HB2Periph_GPIOA | RCC_HB2Periph_GPIOB | RCC_HB2Periph_GPIOF) && enable == ENABLE);
    clocked = true;
}

void GPIO_Init(int bank, GPIO_InitTypeDef *init)
{
    assert(clocked);
    if (bank == GPIOA)
        assert(gpio == 0 && init->GPIO_Pin == (GPIO_Pin_9 | GPIO_Pin_10 | GPIO_Pin_11));
    else if (bank == GPIOB)
        assert(gpio_b == 0 && init->GPIO_Pin == GPIO_Pin_15);
    else
        assert(bank == GPIOF && gpio_f == 0 && init->GPIO_Pin == GPIO_Pin_10);
    assert(init->GPIO_Mode == GPIO_Mode_Out_PP);
    configured = true;
}

void GPIO_ResetBits(int bank, uint16_t pins)
{
    assert(clocked);
    if (bank == GPIOA)
        gpio &= ~pins;
    else if (bank == GPIOB)
        gpio_b &= ~pins;
    else {
        assert(bank == GPIOF);
        gpio_f &= ~pins;
    }
}

void GPIO_SetBits(int bank, uint16_t pins)
{
    assert(bank == GPIOA && configured);
    gpio |= pins;
    if (pins == GPIO_Pin_11)
        en_at = elapsed;
}

static bool read_reg(void *ctx, uint8_t addr, uint8_t reg, uint8_t *value)
{
    (void)ctx;
    assert(addr == 0x25 && !(gpio & GPIO_Pin_11) && elapsed >= 10);
    if (++bus_ops == fail_op)
        return false;
    *value = reg == 1 ? ((regs[3] ^ regs[5]) ^ (strap_stuck ? 16 : 0)) : regs[reg];
    return true;
}

static bool write_reg(void *ctx, uint8_t addr, uint8_t reg, uint8_t value)
{
    (void)ctx;
    assert(addr == 0x25 && !(gpio & GPIO_Pin_11) && elapsed >= 10);
    assert(reg == 3 || reg == 7);
    if (++bus_ops == fail_op)
        return false;
    if (reg == 7)
        assert(bus_ops == 4); /* Preload latch before enabling output. */
    regs[reg] = value;
    return true;
}

static void wait_ms(void *ctx, unsigned ms) { (void)ctx; elapsed += ms; }
static bool rf(void *ctx) { (void)ctx; return ++rf_calls != rf_fails; }

typedef struct {
    uint8_t output, config;
    unsigned ops, fault;
    bool enabled;
} audio_fixture_t;

static bool audio_read(void *ctx, uint8_t addr, uint8_t reg, uint8_t *value)
{
    audio_fixture_t *f = ctx;
    assert(addr == 0x25 && (reg == 2 || reg == 6));
    if (++f->ops == f->fault)
        return false;
    *value = reg == 2 ? f->output : f->config;
    if ((f->fault == 7 && f->ops == 5) || (f->fault == 8 && f->ops == 6))
        *value ^= 0x20;
    return true;
}

static bool audio_write(void *ctx, uint8_t addr, uint8_t reg, uint8_t value)
{
    audio_fixture_t *f = ctx;
    assert(addr == 0x25 && (reg == 2 || reg == 6));
    f->ops++;
    if (reg == 2)
        f->output = value;
    else {
        assert(f->ops == 4 && !!(f->output & 0x20) == f->enabled);
        f->config = value;
    }
    /* Model a lost acknowledgement after the write committed. */
    return f->ops != f->fault;
}

static void test_audio(void)
{
    assert(!supervisor_audio_enable(NULL, true));
    for (unsigned enable = 0; enable <= 1; enable++) {
        for (unsigned fault = 0; fault <= 8; fault++) {
            audio_fixture_t f = {.output = 0x95, .config = 0xef, .fault = fault,
                                 .enabled = enable};
            f.output |= enable ? 0 : 0x20;
            supervisor_audio_io_t io = {&f, audio_read, audio_write};
            assert(supervisor_audio_enable(&io, enable) == (fault == 0));
            assert((f.output & ~0x20) == 0x95 && (f.config & ~0x20) == 0xcf);
            if (!fault) {
                assert(f.ops == 6 && !!(f.output & 0x20) == enable && !(f.config & 0x20));
                f.ops = 0;
                f.enabled = !enable;
                assert(supervisor_audio_enable(&io, !enable));
                assert(!!(f.output & 0x20) != enable && !(f.config & 0x20));
            } else if (enable) {
                assert(!(f.output & 0x20));
            }
        }
    }
}

int main(void)
{
    supervisor_radio_io_t io = {NULL, read_reg, write_reg, rf, wait_ms};
    gpio = GPIO_Pin_9 | GPIO_Pin_10 | GPIO_Pin_11;
    gpio_b = GPIO_Pin_15;
    gpio_f = GPIO_Pin_10;
    supervisor_io_reset();
    assert(!(gpio | gpio_b | gpio_f));
    gpio = GPIO_Pin_9 | GPIO_Pin_10;
    gpio_b = GPIO_Pin_15;
    gpio_f = GPIO_Pin_10;
    supervisor_disarm_outputs();
    assert(gpio == GPIO_Pin_10 && !gpio_b && !gpio_f);
    for (bad_line = 1; bad_line <= 5; bad_line++) {
        assert(!supervisor_analog_spi_enable(true));
        assert(!gpio);
    }
    bad_line = 0;
    assert(supervisor_analog_spi_enable(true));
    for (unsigned mode = 0; mode <= 1; mode++) {
        for (unsigned fault = 0; fault <= 10; fault++) {
            regs[3] = 0xa5;
            regs[5] = 0x10;
            regs[7] = 0xdd;
            bus_ops = rf_calls = elapsed = en_at = 0;
            fail_op = fault;
            strap_stuck = fault == 7;
            rf_fails = fault >= 8 ? fault - 7 : 0;
            bool ok = supervisor_radio_start(&io, mode);
            assert(ok == (fault == 0));
            assert((gpio & GPIO_Pin_10) && !!(gpio & GPIO_Pin_11) == ok);
            assert((regs[3] & ~16) == (0xa5 & ~16) && (regs[7] & ~16) == (0xdd & ~16));
            if (ok) {
                assert(en_at >= 10 && elapsed >= en_at + 10);
                assert(!(regs[7] & 16) && !!(regs[3] & 16) == !mode);
            }
        }
    }
    supervisor_analog_spi_enable(false);
    assert(!gpio);
    test_audio();
    puts("PASS supervisor PA10 isolation, PA11 reset, ESP boot straps, audio and I2C faults");
}
