#ifndef FABBIT_CH32H417_KELVIN_RAIL_FEEDBACK_H
#define FABBIT_CH32H417_KELVIN_RAIL_FEEDBACK_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct {
    void *context;
    /* All operations are bounded and bypass caches. Reads use a fresh register
     * pointer transaction and read multi-byte values atomically, MSB first. */
    bool (*read)(void *, uint8_t address, uint8_t reg, uint8_t *, size_t);
    bool (*write)(void *, uint8_t address, uint8_t reg, const uint8_t *, size_t);
    bool (*carrier_qualified)(void *);
    /* Heartbeat option only. Returns true after at least the requested wait. */
    bool (*observe_us)(void *, uint32_t minimum_us);
} kelvin_rail_feedback_io_t;

typedef struct {
    kelvin_rail_feedback_io_t io;
    uint32_t attempted_epoch;
    bool attempted;
    bool armed;
    bool heartbeat;
} kelvin_rail_feedback_t;

/* Optional backend for the ADC121C021 TP104–TP1001 candidate, address 0x55.
 * Keep it unbound for the working assembly. The caller serializes I2C and arms
 * only with qualified carrier power, high CS and the daughter relay disabled.
 * Clearing a retained alert is allowed only when arming a fresh power epoch. */
void kelvin_rail_feedback_init(kelvin_rail_feedback_t *, kelvin_rail_feedback_io_t);
/* TP104–TP1001 two-level oscillator revision. Use only with the matching
 * daughter hardware. The observation interval is additional to I2C traffic. */
void kelvin_rail_feedback_init_heartbeat_candidate(kelvin_rail_feedback_t *,
                                                   kelvin_rail_feedback_io_t);
bool kelvin_rail_feedback_arm_candidate(kelvin_rail_feedback_t *, uint32_t epoch);
/* Adapt this call to dmm_bus_transport_t.daughter_qualified. Any fault drops
 * the arm. A new explicit arm is required after carrier reset or NACK. */
bool kelvin_rail_feedback_candidate_check(kelvin_rail_feedback_t *);

#endif
