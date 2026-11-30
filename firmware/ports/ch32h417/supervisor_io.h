#ifndef FABBIT_CH32H417_SUPERVISOR_IO_H
#define FABBIT_CH32H417_SUPERVISOR_IO_H

#include <stdbool.h>
#include <stdint.h>

/* Call on system start (and explicitly on any core-local restart). */
void supervisor_io_reset(void);
/* After reset initialization, revoke the LAB, crowbar and SMA requests
 * without depending on I2C. Does not report contact position. */
void supervisor_disarm_outputs(void);
/* Set true only after the SPI controller drives all CS high and SCK idle. */
bool supervisor_analog_spi_enable(bool enable);

/* The caller owns the system I2C bus / U901 port 1 for the entire call.
 * rf_ready reports a stable 3V3_RF rail; address arguments are seven-bit. */
typedef struct {
    void *context;
    bool (*read_reg)(void *, uint8_t address, uint8_t reg, uint8_t *value);
    bool (*write_reg)(void *, uint8_t address, uint8_t reg, uint8_t value);
    bool (*rf_ready)(void *);
    void (*wait_ms)(void *, unsigned ms);
} supervisor_radio_io_t;

bool supervisor_radio_start(const supervisor_radio_io_t *io, bool download_mode);

typedef struct {
    void *context;
    bool (*read_reg)(void *, uint8_t address, uint8_t reg, uint8_t *value);
    bool (*write_reg)(void *, uint8_t address, uint8_t reg, uint8_t value);
} supervisor_audio_io_t;

/* Hold ownership of system I2C and U901 port 0 throughout the call.
 * This confirms the output latch and direction. The caller owns audio clocks
 * and timing. Start with silent frames, enable, and wait for amplifier startup.
 * On exit send silence and confirm disable while the clocks still run. */
bool supervisor_audio_enable(const supervisor_audio_io_t *io, bool enable);

#endif
