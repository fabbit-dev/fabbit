#include "scope_adc.h"

#include <stddef.h>

bool scope_adc_read_feedback(void *context,
                            bool (*read_reg)(void *, uint8_t, uint8_t, uint8_t *),
                            scope_adc_feedback_t *feedback)
{
    enum { U1012 = 0x22, INPUT = 0, POLARITY = 2, CONFIG = 3,
           PD = 1u << 4, RESET = 1u << 5, RUN = 1u << 6, RAILS = 1u << 7,
           FEEDBACK_PINS = PD | RESET | RUN | RAILS };
    uint8_t config, polarity, pins;

    if (!feedback)
        return false;
    *feedback = (scope_adc_feedback_t){0};
    if (!read_reg || !read_reg(context, U1012, CONFIG, &config)
        || (config & FEEDBACK_PINS) != FEEDBACK_PINS
        || !read_reg(context, U1012, POLARITY, &polarity) || (polarity & FEEDBACK_PINS)
        || !read_reg(context, U1012, INPUT, &pins))
        return false;

    *feedback = (scope_adc_feedback_t){
        .hardware_pd = (pins & PD) != 0,
        .reset_released = (pins & RESET) != 0,
        .run_retained = (pins & RUN) != 0,
        .rails_retained = (pins & RAILS) != 0,
    };
    return true;
}

static bool pulse_feedback(void *context,
                           bool (*read_reg)(void *, uint8_t, uint8_t, uint8_t *),
                           bool (*write_reg)(void *, uint8_t, uint8_t, uint8_t),
                           bool arm_run, bool require_retained_rails)
{
    enum { U1403 = 0x38, INPUT = 0, OUTPUT = 1, POLARITY = 2, CONFIG = 3, ARM = 0x80 };
    uint8_t config, polarity, output, pins;
    scope_adc_feedback_t feedback;

    if (!read_reg || !write_reg
        || !read_reg(context, U1403, CONFIG, &config)
        || !read_reg(context, U1403, POLARITY, &polarity) || (polarity & ARM)
        || !read_reg(context, U1403, OUTPUT, &output))
        return false;

    const uint8_t low = output & ~ARM;
    if (!write_reg(context, U1403, OUTPUT, low)
        || ((config & ARM) && !write_reg(context, U1403, CONFIG, config & ~ARM))
        || !read_reg(context, U1403, INPUT, &pins) || (pins & ARM)
        || !scope_adc_read_feedback(context, read_reg, &feedback)
        || feedback.hardware_pd || feedback.reset_released != arm_run || feedback.run_retained
        || (require_retained_rails && !feedback.rails_retained))
        return false;

    const bool raised = write_reg(context, U1403, OUTPUT, low | ARM)
        && read_reg(context, U1403, INPUT, &pins) && (pins & ARM);
    /* An I2C error may occur after the expander accepted the byte. */
    const bool lowered = write_reg(context, U1403, OUTPUT, low)
        && read_reg(context, U1403, INPUT, &pins) && !(pins & ARM);
    return raised && lowered
        && scope_adc_read_feedback(context, read_reg, &feedback)
        && !feedback.hardware_pd && feedback.reset_released == arm_run
        && feedback.run_retained == arm_run && feedback.rails_retained;
}

bool scope_adc_arm_feedback(void *context,
                            bool (*read_reg)(void *, uint8_t, uint8_t, uint8_t *),
                            bool (*write_reg)(void *, uint8_t, uint8_t, uint8_t))
{
    if (!FABBIT_EXPERIMENTAL_SCOPE_EVT) {
        return false;
    }
    return pulse_feedback(context, read_reg, write_reg, true, false);
}

static bool write_checked(const scope_adc_io_t *io, uint32_t epoch, const uint8_t word[3])
{
    return io->write_word(io->context, word) && io->qualified(io->context, epoch);
}

static bool fresh_epoch(const scope_adc_startup_t *startup, uint32_t epoch)
{
    const uint32_t advance = epoch - startup->attempted_epoch;
    return !startup->attempted || (advance != 0 && advance <= UINT32_MAX / 2);
}

bool scope_adc_configure_dual_375(scope_adc_startup_t *startup, const scope_adc_io_t *io,
                                  uint32_t epoch)
{
    static const uint8_t settings[][3] = {
        {0x0f, 0x02, 0x00}, /* Assert full PD after hardware reset to defaults. */
        {0x31, 0x00, 0x02}, /* Dual mode, clock divider /1. */
        {0x42, 0x00, 0x20}, /* LCLK phase code 01 for the 375 MHz capture eye. */
        {0x53, 0x00, 0x20}, /* Normal clock range, delay data and FCLK by one LCLK cycle. */
        {0x56, 0x00, 0x04}, /* 6144 startup clocks in this mode. */
        {0x3a, 0x02, 0x02}, /* First logical channel uses IN1. */
        {0x3b, 0x04, 0x04}, /* Second logical channel uses IN2. */
        {0x0f, 0x00, 0x00}, /* Release PD after programming. */
    };

    if (!FABBIT_EXPERIMENTAL_SCOPE_EVT || !startup || !io || !io->qualified || !io->write_word) {
        return false;
    }
    if (!fresh_epoch(startup, epoch) || !io->qualified(io->context, epoch)) {
        return false;
    }
    startup->attempted = true;
    startup->attempted_epoch = epoch;
    for (size_t index = 0; index < sizeof settings / sizeof settings[0]; ++index) {
        if (!write_checked(io, epoch, settings[index])) {
            return false;
        }
    }
    return true;
}

bool scope_adc_train_dual_375(scope_adc_startup_t *startup, const scope_adc_io_t *io,
                             uint32_t epoch,
                             bool (*checkpoint)(void *, uint32_t, scope_adc_checkpoint_t))
{
    static const uint8_t alignment_value[] = {0x26, 0x0b, 0x00};
    static const uint8_t complement_value[] = {0x26, 0xf4, 0x00};
    static const uint8_t enable_custom[] = {0x25, 0x00, 0x10};
    static const uint8_t disable_custom[] = {0x25, 0x00, 0x00};

    return checkpoint && scope_adc_configure_dual_375(startup, io, epoch)
        && checkpoint(io->context, epoch, SCOPE_ADC_WAIT_STARTUP_CLOCKS)
        && io->qualified(io->context, epoch)
        && write_checked(io, epoch, alignment_value)
        && write_checked(io, epoch, enable_custom)
        && checkpoint(io->context, epoch, SCOPE_ADC_WAIT_SYNC_PATTERN)
        && io->qualified(io->context, epoch)
        && write_checked(io, epoch, disable_custom)
        && write_checked(io, epoch, complement_value)
        && write_checked(io, epoch, enable_custom)
        && checkpoint(io->context, epoch, SCOPE_ADC_WAIT_CUSTOM_PATTERN)
        && io->qualified(io->context, epoch)
        && write_checked(io, epoch, disable_custom)
        && checkpoint(io->context, epoch, SCOPE_ADC_WAIT_NORMAL_DATA)
        && io->qualified(io->context, epoch);
}

static bool evt_qualified(void *context, uint32_t epoch)
{
    const scope_adc_evt_io_t *io = context;
    scope_adc_feedback_t status;
    return io->adc.qualified(io->adc.context, epoch)
        && scope_adc_read_feedback(io->adc.context, io->read_reg, &status)
        && !status.hardware_pd && status.reset_released
        && status.rails_retained && status.run_retained;
}

static bool evt_write(void *context, const uint8_t word[3])
{
    const scope_adc_evt_io_t *io = context;
    return io->adc.write_word(io->adc.context, word);
}

static bool evt_checkpoint(void *context, uint32_t epoch, scope_adc_checkpoint_t phase)
{
    const scope_adc_evt_io_t *io = context;
    return io->checkpoint(io->adc.context, epoch, phase);
}

bool scope_adc_start_evt(scope_adc_startup_t *startup, const scope_adc_evt_io_t *io,
                         uint32_t epoch)
{
    enum { U1403 = 0x38, OUTPUT = 1, CONFIG = 3, HOLD = 0x40, ARM = 0x80 };
    uint8_t config, output;
    scope_adc_feedback_t status;
    if (!FABBIT_EXPERIMENTAL_SCOPE_EVT || !startup || !fresh_epoch(startup, epoch)
        || !io || !io->read_reg || !io->write_reg || !io->wait_us
        || !io->adc.qualified || !io->adc.write_word || !io->checkpoint)
        return false;
    void *context = io->adc.context;
    if (!io->adc.qualified(context, epoch)
        || !scope_adc_read_feedback(context, io->read_reg, &status) || status.hardware_pd
        || !io->read_reg(context, U1403, CONFIG, &config)
        || !io->read_reg(context, U1403, OUTPUT, &output))
        return false;

    const uint8_t released = output & ~(HOLD | ARM);
    /* With RESETN held low, the first pulse arms RAIL while RUN stays clear. */
    const bool asserted = io->write_reg(context, U1403, OUTPUT, released | HOLD)
        && io->write_reg(context, U1403, CONFIG, config & ~HOLD)
        && scope_adc_read_feedback(context, io->read_reg, &status)
        && !status.hardware_pd && !status.reset_released && !status.run_retained
        && pulse_feedback(context, io->read_reg, io->write_reg, false, false);
    if (asserted)
        io->wait_us(context, 1000);
    const bool hold_observed = asserted
        && scope_adc_read_feedback(context, io->read_reg, &status)
        && !status.hardware_pd && !status.reset_released && !status.run_retained && status.rails_retained;
    const bool lowered = io->write_reg(context, U1403, OUTPUT, released);
    if (!hold_observed || !lowered || !io->adc.qualified(context, epoch)
        || !pulse_feedback(context, io->read_reg, io->write_reg, true, true))
        return false;

    const scope_adc_io_t witnessed = {(void *)io, evt_qualified, evt_write};
    return scope_adc_train_dual_375(startup, &witnessed, epoch, evt_checkpoint);
}
