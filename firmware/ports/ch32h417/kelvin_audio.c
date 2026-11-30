#include "kelvin_audio.h"
#include "ch32h417_gpio.h"
#include "ch32h417_rcc.h"

#define BIT(n) (1u << (n))
enum { PCLK = BIT(11), CS_WR = BIT(14) | BIT(13), RD_OE = BIT(11) | BIT(12),
       SEL0 = BIT(8), SEL1 = BIT(9), EOP = BIT(13), WRNF = BIT(14),
       FPGA_READY = BIT(7),
       AUX_GPIO_ADDRESS = 0x41, GPIO_INPUT_REGISTER = 0, GPIO_POLARITY_REGISTER = 2,
       GPIO_CONFIG_REGISTER = 3, DMM_FAST_CONT_N = BIT(2) };

static void config(GPIO_TypeDef *port, uint16_t mask, bool output)
{
    GPIO_InitTypeDef gpio = {.GPIO_Pin = mask, .GPIO_Speed = GPIO_Speed_Low,
                             .GPIO_Mode = output ? GPIO_Mode_Out_PP : GPIO_Mode_IN_FLOATING};
    GPIO_Init(port, &gpio);
}

static void pads(bool drive)
{
    config(GPIOB, CS_WR | RD_OE, drive);
    config(GPIOE, SEL0 | SEL1 | EOP, drive);
    config(GPIOA, 0xe000, drive);  /* DATA13..15 */
    config(GPIOC, 0x03c0, drive);  /* DATA9..12 */
    config(GPIOD, 0xfc00, drive);  /* DATA0..5 */
    config(GPIOF, 0x0007 | PCLK, drive);  /* DATA6..8, PCLK */
}

static bool disconnect(kelvin_audio_t *a)
{
    pads(false);
    a->active = false;
    a->fast_seen_open = false;
    a->fast_selector = NULL;
    supervisor_audio_enable(&a->amplifier, false);
    return false;
}

static bool link_ready(const kelvin_audio_t *a)
{
    return a->ready(a->context) && GPIO_ReadInputDataBit(GPIOD, FPGA_READY);
}

static bool pulse(kelvin_audio_t *a)
{
    a->wait_us(a->context, 1);
    if (!link_ready(a)) return disconnect(a);
    GPIO_SetBits(GPIOF, PCLK);
    a->wait_us(a->context, 1);
    GPIO_ResetBits(GPIOF, PCLK);
    return true;
}

static bool wait_flag(kelvin_audio_t *a, bool high)
{
    for (unsigned i = 0; i < 32; ++i) {
        if (!link_ready(a)) return disconnect(a);
        if ((GPIO_ReadInputDataBit(GPIOE, WRNF) != 0) == high) return true;
        if (!pulse(a)) return false;
    }
    return disconnect(a);
}

static bool send(kelvin_audio_t *a, bool closed)
{
    if (!a || !a->active || !wait_flag(a, true)) return false;
    /* Only DATA0 differs between the two native 16-bit words. */
    if (closed) GPIO_SetBits(GPIOD, BIT(10));
    else GPIO_ResetBits(GPIOD, BIT(10));
    GPIO_ResetBits(GPIOB, CS_WR);
    if (!pulse(a)) return false;
    GPIO_SetBits(GPIOB, CS_WR);
    return wait_flag(a, false) && wait_flag(a, true);
}

bool kelvin_audio_begin(kelvin_audio_t *a)
{
    if (!a || !a->ready || !a->wait_us || a->active || !a->ready(a->context)) return false;
    if (!supervisor_audio_enable(&a->amplifier, false)) return false;
    RCC_HB2PeriphClockCmd(RCC_HB2Periph_GPIOA | RCC_HB2Periph_GPIOB | RCC_HB2Periph_GPIOC |
                         RCC_HB2Periph_GPIOD | RCC_HB2Periph_GPIOE | RCC_HB2Periph_GPIOF, ENABLE);
    pads(false);
    config(GPIOD, FPGA_READY, false);
    if (!link_ready(a)) return false;
    config(GPIOE, WRNF, false);
    /* Preload idle controls and 0x4b00 before exposing the output drivers. */
    GPIO_SetBits(GPIOB, CS_WR | RD_OE);
    GPIO_SetBits(GPIOE, SEL0 | EOP);
    GPIO_ResetBits(GPIOE, SEL1);
    GPIO_ResetBits(GPIOD, 0xfc00);
    GPIO_ResetBits(GPIOF, PCLK | BIT(0) | BIT(1));
    GPIO_SetBits(GPIOF, BIT(2));
    GPIO_SetBits(GPIOC, BIT(6) | BIT(8));
    GPIO_ResetBits(GPIOC, BIT(7) | BIT(9));
    GPIO_SetBits(GPIOA, BIT(14));
    GPIO_ResetBits(GPIOA, BIT(13) | BIT(15));
    if (!link_ready(a)) return false;
    pads(true);
    a->fast_seen_open = false;
    a->fast_selector = NULL;
    a->active = true;
    if (!send(a, false)) return false;
    /* Flush a previously active stereo frame before enabling the amplifier. */
    a->wait_us(a->context, 50);
    if (!link_ready(a) || !supervisor_audio_enable(&a->amplifier, true))
        return disconnect(a);
    a->wait_us(a->context, 10000);
    if (!link_ready(a)) return disconnect(a);
    return true;
}

bool kelvin_audio_poll(kelvin_audio_t *a, kelvin_continuity_t *s, kelvin_clock_us_t now_us,
                       kelvin_decision_t *delivered)
{
    if (delivered) *delivered = KELVIN_INVALID;
    if (!a || !a->active) return false;
    kelvin_decision_t decision = kelvin_continuity_read(s, now_us);
    if (!send(a, decision == KELVIN_CLOSED)) return false;
    if (delivered) *delivered = decision;
    return true;
}

static bool prepare_fast(kelvin_audio_t *a, const dmm_selector_t *d, bool gpio)
{
    if (!a || !a->active) return false;
    a->fast_selector = NULL;
    a->fast_seen_open = false;
    a->fast_gpio = false;
    if (!a->pd_bus_idle || !a->pd_bus_idle(a->context) || !a->fast_check_ready ||
        !d || !d->recovered || d->target != DMM_EXPANSION || d->coil_requested)
        return false;
    uint32_t ready_epoch = d->ready_epoch, coil_epoch = d->coil_epoch;
    const supervisor_audio_io_t *io = &a->amplifier;
    uint8_t direction, polarity, pins;
    if (!io->read_reg(io->context, AUX_GPIO_ADDRESS, GPIO_CONFIG_REGISTER, &direction) ||
        !io->read_reg(io->context, AUX_GPIO_ADDRESS, GPIO_POLARITY_REGISTER, &polarity) ||
        !io->read_reg(io->context, AUX_GPIO_ADDRESS, GPIO_INPUT_REGISTER, &pins) ||
        !(direction & DMM_FAST_CONT_N) || (polarity & DMM_FAST_CONT_N) || !(pins & DMM_FAST_CONT_N) ||
        !a->fast_check_ready(d->io.context) || !a->pd_bus_idle(a->context) ||
        ready_epoch != d->ready_epoch || coil_epoch != d->coil_epoch)
        return false;
    if (gpio) {
        if (!link_ready(a))
            return false;
        config(GPIOE, GPIO_Pin_10, false);
        if (!GPIO_ReadInputDataBit(GPIOE, GPIO_Pin_10) ||
            !a->pd_bus_idle(a->context) || ready_epoch != d->ready_epoch || coil_epoch != d->coil_epoch)
            return false;
    }
    a->fast_selector = d;
    a->fast_epoch = ready_epoch;
    a->fast_coil_epoch = coil_epoch + 1u;
    a->fast_gpio = gpio;
    return true;
}

bool kelvin_audio_fast_prepare(kelvin_audio_t *a, const dmm_selector_t *d)
{
    return prepare_fast(a, d, false);
}

bool kelvin_audio_fast_prepare_pe10_candidate(kelvin_audio_t *a, const dmm_selector_t *d)
{
    return prepare_fast(a, d, true);
}

static bool fast_armed(const kelvin_audio_t *a, const kelvin_continuity_t *s)
{
    const dmm_selector_t *d = s ? s->selector : NULL;
    return s && s->running && s->loaded && d && d->recovered && d == a->fast_selector &&
           d->target == DMM_EXPANSION && d->coil_requested && d->io.ready(d->io.context) &&
           s->epoch == d->ready_epoch && a->fast_epoch == d->ready_epoch &&
           s->coil_epoch == d->coil_epoch && a->fast_coil_epoch == d->coil_epoch;
}

static bool read_fast_input(kelvin_audio_t *a, bool *high)
{
    if (a->fast_gpio) {
        *high = GPIO_ReadInputDataBit(GPIOE, GPIO_Pin_10) != 0;
        return true;
    }
    uint8_t pins;
    if (!a->amplifier.read_reg(a->amplifier.context, AUX_GPIO_ADDRESS, GPIO_INPUT_REGISTER, &pins))
        return false;
    *high = (pins & DMM_FAST_CONT_N) != 0;
    return true;
}

static bool final_fast_ready(kelvin_audio_t *a, const kelvin_continuity_t *s)
{
    if (!a->fast_gpio)
        return a->fast_check_ready(s->selector->io.context) && fast_armed(a, s);

    /* Recheck the gated pin immediately before committing a closure. A hardware
     * veto can arrive after the first sample without changing the cached epoch. */
    return !GPIO_ReadInputDataBit(GPIOE, GPIO_Pin_10) && fast_armed(a, s);
}

bool kelvin_audio_poll_fast(kelvin_audio_t *a, const kelvin_continuity_t *s,
                            kelvin_decision_t *delivered)
{
    if (delivered) *delivered = KELVIN_INVALID;
    if (!a || !a->active) return false;
    if (!a->pd_bus_idle || !a->pd_bus_idle(a->context))
        return disconnect(a);
    bool high;
    kelvin_decision_t decision = KELVIN_INVALID;
    if (fast_armed(a, s) && read_fast_input(a, &high) && fast_armed(a, s)) {
        if (high) {
            decision = KELVIN_OPEN;
        } else if (a->fast_seen_open) {
            if (!a->pd_bus_idle(a->context))
                return disconnect(a);
            if (final_fast_ready(a, s))
                decision = KELVIN_CLOSED;
            else if (!a->fast_gpio)
                a->fast_selector = NULL;
        }
    }
    if (decision == KELVIN_INVALID)
        a->fast_seen_open = false;
    else if (decision == KELVIN_OPEN)
        a->fast_seen_open = true;
    if (!a->pd_bus_idle(a->context))
        return disconnect(a);
    if (!send(a, decision == KELVIN_CLOSED)) return false;
    if (delivered) *delivered = decision;
    return true;
}

bool kelvin_audio_stop(kelvin_audio_t *a)
{
    if (!a) return false;
    bool acknowledged = a->active && send(a, false);
    if (acknowledged) a->wait_us(a->context, 50);
    bool muted = supervisor_audio_enable(&a->amplifier, false);
    if (a->active) {
        pads(false);
        a->active = false;
    }
    return acknowledged && muted;
}
