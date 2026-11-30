#ifndef FABBIT_CH32H417_SCOPE_ADC_H
#define FABBIT_CH32H417_SCOPE_ADC_H

#include <stdbool.h>
#include <stdint.h>

/* Scope EVT requires a deliberate experimental build and the matching assembly. */
#ifndef FABBIT_EXPERIMENTAL_SCOPE_EVT
#define FABBIT_EXPERIMENTAL_SCOPE_EVT 0
#endif

typedef struct {
    void *context;
    /* Check the same power epoch, settled rails, completed hardware RESETN,
       inactive hardware PD, qualified 375 MHz clock and exclusive SPI access. */
    bool (*qualified)(void *context, uint32_t epoch);
    bool (*write_word)(void *context, const uint8_t word[3]);
} scope_adc_io_t;

typedef struct {
    uint32_t attempted_epoch;
    bool attempted;
} scope_adc_startup_t;

typedef enum {
    SCOPE_ADC_WAIT_STARTUP_CLOCKS,
    SCOPE_ADC_WAIT_SYNC_PATTERN,
    SCOPE_ADC_WAIT_CUSTOM_PATTERN,
    SCOPE_ADC_WAIT_NORMAL_DATA,
} scope_adc_checkpoint_t;

typedef struct {
    bool hardware_pd;
    bool reset_released;
    bool run_retained;
    bool rails_retained;
} scope_adc_feedback_t;

/* Scope EVT with the translated U1012 readbacks. Serialize with DMM access.
   Call only after the common I2C path and MEZZ_3V3 are qualified.
   The status is cleared on failure. A successful read is a snapshot. */
bool scope_adc_read_feedback(void *context,
                            bool (*read_reg)(void *, uint8_t, uint8_t, uint8_t *),
                            scope_adc_feedback_t *feedback);

/* Pulse U1403.P7 after a new hardware reset clears RUN and PD and RESETN
   indicate normal operation. Serialize expander access and keep capture
   disabled. A false return invalidates the attempt, including when the
   bus cannot confirm the final low level. After P7 returns LOW the Scope
   branch of MEZZ_IRQ_N is disabled. Read the retained status explicitly. */
bool scope_adc_arm_feedback(void *context,
                            bool (*read_reg)(void *, uint8_t, uint8_t, uint8_t *),
                            bool (*write_reg)(void *, uint8_t, uint8_t, uint8_t));

typedef struct {
    scope_adc_io_t adc;
    bool (*read_reg)(void *, uint8_t, uint8_t, uint8_t *);
    bool (*write_reg)(void *, uint8_t, uint8_t, uint8_t);
    void (*wait_us)(void *, unsigned);
    bool (*checkpoint)(void *, uint32_t, scope_adc_checkpoint_t);
} scope_adc_evt_io_t;

/* Scope EVT feedback variant only. Keep capture disabled and reserve both
   buses for this call. The caller supplies a fresh power epoch. For this
   entry point adc.qualified checks clock, power and ownership. This function
   qualifies RESETN and PD itself. Success permits the
   caller to proceed to capture qualification. */
bool scope_adc_start_evt(scope_adc_startup_t *, const scope_adc_evt_io_t *, uint32_t epoch);

/* Keep capture disabled for the entire call. Each checkpoint requires fresh
   evidence for the specified phase and epoch and must have a bounded timeout.
   Startup needs 6144 qualified sampling clocks. Keep each pattern active
   until its checkpoint returns with the receiver's tap scan complete.
   Normal-data qualification includes pipeline drain and retained receiver
   lock after clearing test mode.
   A failed attempt requires a new hardware reset epoch. */
bool scope_adc_train_dual_375(scope_adc_startup_t *, const scope_adc_io_t *,
                             uint32_t epoch,
                             bool (*checkpoint)(void *, uint32_t, scope_adc_checkpoint_t));

/* Start with zero-initialized state. Advance the reset epoch monotonically,
   modulo 2^32, by less than 2^31 since the last attempt. Every attempted
   sequence consumes its reset epoch, including partial transfers. A true
   result reports completion of local SPI writes. Qualify LVDS and timing
   before accepting samples. The transport owns CSN and all SPI timing. */
bool scope_adc_configure_dual_375(scope_adc_startup_t *, const scope_adc_io_t *, uint32_t epoch);

#endif
