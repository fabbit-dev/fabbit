#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#include "scope_adc.h"

static const uint8_t expected[][3] = {
    {0x0f, 0x02, 0x00}, {0x31, 0x00, 0x02}, {0x42, 0x00, 0x20}, {0x53, 0x00, 0x20},
    {0x56, 0x00, 0x04}, {0x3a, 0x02, 0x02}, {0x3b, 0x04, 0x04},
    {0x0f, 0x00, 0x00},
};

enum { WORDS = sizeof expected / sizeof expected[0], TRAIN_WRITES = 6, CHECKPOINTS = 4 };

static const uint8_t training_words[TRAIN_WRITES][3] = {
    {0x26, 0x0b, 0x00}, {0x25, 0x00, 0x10}, {0x25, 0x00, 0x00},
    {0x26, 0xf4, 0x00}, {0x25, 0x00, 0x10}, {0x25, 0x00, 0x00},
};

typedef struct {
    uint32_t current_epoch;
    unsigned writes, failure_at, reset_after;
    unsigned checkpoints, checkpoint_failure, checkpoint_reset;
    bool training;
    bool available;
} fixture;

static bool qualified(void *context, uint32_t epoch)
{
    const fixture *f = context;
    return f->available && f->current_epoch == epoch;
}

static bool write_word(void *context, const uint8_t word[3])
{
    fixture *f = context;
    assert(f->writes < (f->training ? WORDS + TRAIN_WRITES : WORDS));
    const uint8_t *wanted = f->writes < WORDS ? expected[f->writes]
                                               : training_words[f->writes - WORDS];
    assert(memcmp(word, wanted, 3) == 0);
    ++f->writes;
    if (f->writes == f->reset_after) {
        ++f->current_epoch;
    }
    return f->writes != f->failure_at;
}

static bool checkpoint(void *context, uint32_t epoch, scope_adc_checkpoint_t phase)
{
    static const unsigned phase_writes[] = {WORDS, WORDS + 2, WORDS + 5, WORDS + 6};
    fixture *f = context;
    assert(f->checkpoints < CHECKPOINTS && (unsigned)phase == f->checkpoints);
    assert(f->writes == phase_writes[f->checkpoints]);
    assert(epoch == f->current_epoch);
    ++f->checkpoints;
    if (f->checkpoints == f->checkpoint_reset) {
        ++f->current_epoch;
    }
    return f->checkpoints != f->checkpoint_failure;
}

static void test_training(void)
{
    fixture f = {.current_epoch = 7, .available = true, .training = true};
    const scope_adc_io_t io = {&f, qualified, write_word};
    scope_adc_startup_t startup = {0};
    assert(scope_adc_train_dual_375(&startup, &io, 7, checkpoint));
    assert(f.writes == WORDS + TRAIN_WRITES && f.checkpoints == CHECKPOINTS);
    for (unsigned word = 1; word <= WORDS + TRAIN_WRITES; ++word) {
        f = (fixture){.current_epoch = 7, .failure_at = word, .available = true, .training = true};
        startup = (scope_adc_startup_t){0};
        assert(!scope_adc_train_dual_375(&startup, &io, 7, checkpoint));
        assert(!scope_adc_train_dual_375(&startup, &io, 7, checkpoint));
        assert(f.writes == word);
    }
    for (unsigned step = 1; step <= CHECKPOINTS; ++step) {
        f = (fixture){.current_epoch = 7, .checkpoint_failure = step,
                      .available = true, .training = true};
        startup = (scope_adc_startup_t){0};
        assert(!scope_adc_train_dual_375(&startup, &io, 7, checkpoint));
        assert(!scope_adc_train_dual_375(&startup, &io, 7, checkpoint));
        assert(f.checkpoints == step);

        f = (fixture){.current_epoch = 7, .checkpoint_reset = step,
                      .available = true, .training = true};
        startup = (scope_adc_startup_t){0};
        assert(!scope_adc_train_dual_375(&startup, &io, 7, checkpoint));
        assert(f.checkpoints == step);
    }
}

typedef struct {
    uint8_t config, polarity, pins;
    unsigned fail_reg;
    unsigned reads;
} feedback_fixture;

static bool read_feedback_reg(void *context, uint8_t address, uint8_t reg, uint8_t *value)
{
    feedback_fixture *f = context;
    assert(address == 0x22);
    ++f->reads;
    if (reg == f->fail_reg)
        return false;
    switch (reg) {
    case 3: *value = f->config; return true;
    case 2: *value = f->polarity; return true;
    case 0: *value = f->pins; return true;
    default: assert(false); return false;
    }
}

static void test_feedback(void)
{
    feedback_fixture f = {.config = 0xf8, .fail_reg = 255};
    scope_adc_feedback_t status;
    for (unsigned byte = 0; byte <= 255; ++byte) {
        f.pins = byte;
        assert(scope_adc_read_feedback(&f, read_feedback_reg, &status));
        assert(status.hardware_pd == ((byte & 0x10) != 0));
        assert(status.reset_released == ((byte & 0x20) != 0));
        assert(status.run_retained == ((byte & 0x40) != 0));
        assert(status.rails_retained == ((byte & 0x80) != 0));
    }
    for (unsigned bit = 0x10; bit <= 0x80; bit <<= 1) {
        f.config = 0xf8 & ~bit;
        assert(!scope_adc_read_feedback(&f, read_feedback_reg, &status));
        f.config = 0xf8;
        f.polarity = bit;
        assert(!scope_adc_read_feedback(&f, read_feedback_reg, &status));
        f.polarity = 0;
    }
    const unsigned failed_regs[] = {0, 2, 3};
    for (unsigned index = 0; index < sizeof failed_regs / sizeof failed_regs[0]; ++index) {
        f.fail_reg = 255;
        assert(scope_adc_read_feedback(&f, read_feedback_reg, &status));
        f.fail_reg = failed_regs[index];
        assert(!scope_adc_read_feedback(&f, read_feedback_reg, &status));
        assert(!status.hardware_pd && !status.reset_released
               && !status.run_retained && !status.rails_retained);
    }
}

typedef struct {
    fixture training;
    feedback_fixture status;
    uint8_t config, output, initial_config, initial_output;
    unsigned edges;
    bool fail_after_raise;
    bool drop_rails_on_raise;
    bool miss_arm_at_latches;
    bool emulate_reset;
    bool miss_reset_at_adc;
    bool drop_run_after_spi;
    bool drop_rails_during_reset_wait;
    bool drop_rails_before_run_arm;
    unsigned reset_waits;
} arm_fixture;

static bool read_arm_reg(void *context, uint8_t address, uint8_t reg, uint8_t *value)
{
    arm_fixture *f = context;
    if (address == 0x22)
        return read_feedback_reg(&f->status, address, reg, value);
    assert(address == 0x38);
    switch (reg) {
    case 0: *value = f->output & ~f->config; return true;
    case 1: *value = f->output; return true;
    case 2: *value = 0; return true;
    case 3: *value = f->config; return true;
    default: assert(false); return false;
    }
}

static bool write_arm_reg(void *context, uint8_t address, uint8_t reg, uint8_t value)
{
    arm_fixture *f = context;
    assert(address == 0x38);
    const bool was_high = (f->output & ~f->config & 0x80) != 0;
    const bool was_hold = (f->output & ~f->config & 0x40) != 0;
    const unsigned preserve = f->emulate_reset ? 0x3f : 0x7f;
    if (reg == 1) {
        assert((value & preserve) == (f->initial_output & preserve));
        f->output = value;
    } else {
        assert(reg == 3 && (value & preserve) == (f->initial_config & preserve));
        f->config = value;
    }
    if (f->emulate_reset && !f->miss_reset_at_adc) {
        const bool hold = (f->output & ~f->config & 0x40) != 0;
        if (hold)
            f->status.pins &= ~0x60;
        else if (was_hold)
            f->status.pins |= 0x20;
    }
    if (!was_high && (f->output & ~f->config & 0x80)) {
        ++f->edges;
        if (f->drop_rails_before_run_arm && f->edges == 2)
            f->status.pins &= ~0x80;
        if (!f->miss_arm_at_latches) {
            if (f->drop_rails_on_raise)
                f->status.pins = 0x10;
            else if (f->emulate_reset)
                f->status.pins |= (f->output & ~f->config & 0x40) ? 0x80 : 0x40;
            else
                f->status.pins |= (f->status.pins & 0x20) ? 0xc0 : 0x80;
        }
        return !f->fail_after_raise;
    }
    return true;
}

static void test_arm(void)
{
    arm_fixture initial = {
        .status = {.config = 0xf8, .pins = 0x20, .fail_reg = 255},
        .config = 0xb5, .output = 0xc3, .initial_config = 0xb5, .initial_output = 0xc3,
    };
    arm_fixture f = initial;
    assert(scope_adc_arm_feedback(&f, read_arm_reg, write_arm_reg));
    assert(f.edges == 1 && f.output == 0x43 && f.config == 0x35);

    f = initial;
    f.status.pins = 0x10;
    assert(!scope_adc_arm_feedback(&f, read_arm_reg, write_arm_reg));
    assert(f.edges == 0 && f.output == 0x43);

    f = initial;
    f.fail_after_raise = true;
    assert(!scope_adc_arm_feedback(&f, read_arm_reg, write_arm_reg));
    assert(f.edges == 1 && f.output == 0x43);

    f = initial;
    f.drop_rails_on_raise = true;
    assert(!scope_adc_arm_feedback(&f, read_arm_reg, write_arm_reg));
    assert(f.edges == 1 && f.output == 0x43);

    f = initial;
    f.status.pins = 0xe0; /* Both latches still hold a previous result. */
    f.miss_arm_at_latches = true;
    assert(!scope_adc_arm_feedback(&f, read_arm_reg, write_arm_reg));
    assert(f.edges == 0 && f.output == 0x43);

    f = initial;
    f.miss_arm_at_latches = true;
    assert(!scope_adc_arm_feedback(&f, read_arm_reg, write_arm_reg));
    assert(f.edges == 1 && f.output == 0x43);
}

static void wait_reset(void *context, unsigned us)
{
    arm_fixture *f = context;
    assert(us == 1000 && !(f->status.pins & 0x60));
    assert(f->edges == 1 && (f->status.pins & 0x80));
    ++f->reset_waits;
    if (f->drop_rails_during_reset_wait)
        f->status.pins &= ~0x80;
}

static bool evt_spi_word(void *context, const uint8_t word[3])
{
    arm_fixture *f = context;
    assert(f->reset_waits == 1 && f->edges == 2);
    const bool ok = write_word(&f->training, word);
    if (f->drop_run_after_spi)
        f->status.pins &= ~0x40;
    return ok;
}

static void test_evt_start(void)
{
    arm_fixture initial = {
        .training = {.current_epoch = 7, .available = true, .training = true},
        .status = {.config = 0xf8, .pins = 0xe0, .fail_reg = 255},
        .config = 0xff, .output = 0x95, .initial_config = 0xff, .initial_output = 0x95,
        .emulate_reset = true,
    };
    arm_fixture f = initial;
    const scope_adc_evt_io_t io = {
        .adc = {&f, qualified, evt_spi_word},
        .read_reg = read_arm_reg, .write_reg = write_arm_reg,
        .wait_us = wait_reset, .checkpoint = checkpoint,
    };
    scope_adc_startup_t startup = {0};
    assert(scope_adc_start_evt(&startup, &io, 7));
    assert(f.training.writes == WORDS + TRAIN_WRITES && f.training.checkpoints == CHECKPOINTS);
    assert(f.output == 0x15 && f.config == 0x3f);
    assert(!scope_adc_start_evt(&startup, &io, 7) && f.reset_waits == 1);

    f = initial;
    f.miss_reset_at_adc = true;
    startup = (scope_adc_startup_t){0};
    assert(!scope_adc_start_evt(&startup, &io, 7));
    assert(f.training.writes == 0 && f.edges == 0 && !(f.output & 0xc0));

    f = initial;
    f.drop_rails_during_reset_wait = true;
    assert(!scope_adc_start_evt(&startup, &io, 7));
    assert(f.training.writes == 0 && f.edges == 1 && !(f.output & 0xc0));

    f = initial;
    f.drop_rails_before_run_arm = true;
    assert(!scope_adc_start_evt(&startup, &io, 7));
    assert(f.training.writes == 0 && f.edges == 2 && !(f.status.pins & 0x80));

    f = initial;
    f.drop_run_after_spi = true;
    assert(!scope_adc_start_evt(&startup, &io, 7));
    assert(f.training.writes == 1 && f.training.checkpoints == 0);
}

static void test_default_disabled(void)
{
    arm_fixture f = {
        .training = {.current_epoch = 7, .available = true, .training = true},
        .status = {.config = 0xf8, .pins = 0xe0, .fail_reg = 255},
        .config = 0xff, .output = 0x95, .initial_config = 0xff, .initial_output = 0x95,
        .emulate_reset = true,
    };
    const scope_adc_evt_io_t io = {
        .adc = {&f, qualified, evt_spi_word},
        .read_reg = read_arm_reg, .write_reg = write_arm_reg,
        .wait_us = wait_reset, .checkpoint = checkpoint,
    };
    scope_adc_startup_t startup = {0};
    scope_adc_feedback_t status;
    assert(scope_adc_read_feedback(&f, read_arm_reg, &status));
    assert(!status.hardware_pd && status.reset_released && status.rails_retained);
    assert(!scope_adc_start_evt(&startup, &io, 7));
    assert(!scope_adc_arm_feedback(&f, read_arm_reg, write_arm_reg));
    assert(!scope_adc_configure_dual_375(&startup, &io.adc, 7));
    assert(!scope_adc_train_dual_375(&startup, &io.adc, 7, checkpoint));
    assert(!startup.attempted && f.edges == 0 && f.reset_waits == 0);
    assert(f.training.writes == 0 && f.training.checkpoints == 0);
    assert(f.output == f.initial_output && f.config == f.initial_config);
}

int main(void)
{
    if (!FABBIT_EXPERIMENTAL_SCOPE_EVT) {
        test_default_disabled();
        return 0;
    }
    test_training();
    test_feedback();
    test_arm();
    test_evt_start();
    fixture f = {.current_epoch = 7};
    scope_adc_io_t io = {&f, qualified, write_word};
    scope_adc_startup_t startup = {0};

    assert(!scope_adc_configure_dual_375(&startup, &io, 7));
    assert(f.writes == 0);
    f.available = true;
    assert(!scope_adc_configure_dual_375(&startup, &io, 6));
    assert(scope_adc_configure_dual_375(&startup, &io, 7));
    assert(f.writes == WORDS);
    assert(!scope_adc_configure_dual_375(&startup, &io, 7));
    assert(f.writes == WORDS);

    for (unsigned word = 1; word <= WORDS; ++word) {
        f = (fixture){.current_epoch = 7, .failure_at = word, .available = true};
        startup = (scope_adc_startup_t){0};
        assert(!scope_adc_configure_dual_375(&startup, &io, 7));
        assert(!scope_adc_configure_dual_375(&startup, &io, 7));
        assert(f.writes == word);

        f = (fixture){.current_epoch = 7, .reset_after = word, .available = true};
        startup = (scope_adc_startup_t){0};
        assert(!scope_adc_configure_dual_375(&startup, &io, 7));
        assert(!scope_adc_configure_dual_375(&startup, &io, 7));
        assert(f.writes == word);
        f.writes = 0;
        f.reset_after = 0;
        assert(scope_adc_configure_dual_375(&startup, &io, 8));
        assert(f.writes == WORDS);
    }

    // Reject replay even if a stale backend reports the old epoch qualified.
    f = (fixture){.current_epoch = 7, .available = true};
    startup = (scope_adc_startup_t){0};
    assert(scope_adc_configure_dual_375(&startup, &io, 7));
    f = (fixture){.current_epoch = 8, .available = true};
    assert(scope_adc_configure_dual_375(&startup, &io, 8));
    f = (fixture){.current_epoch = 7, .available = true};
    assert(!scope_adc_configure_dual_375(&startup, &io, 7));
    assert(f.writes == 0);

    f = (fixture){.current_epoch = UINT32_MAX, .available = true};
    startup = (scope_adc_startup_t){0};
    assert(scope_adc_configure_dual_375(&startup, &io, UINT32_MAX));
    f = (fixture){.current_epoch = 0, .available = true};
    assert(scope_adc_configure_dual_375(&startup, &io, 0));
    f = (fixture){.current_epoch = UINT32_MAX, .available = true};
    assert(!scope_adc_configure_dual_375(&startup, &io, UINT32_MAX));
    assert(f.writes == 0);
}
