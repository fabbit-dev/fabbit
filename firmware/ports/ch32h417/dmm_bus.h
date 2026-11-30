#ifndef FABBIT_CH32H417_DMM_BUS_H
#define FABBIT_CH32H417_DMM_BUS_H

#include "dmm_selector.h"

typedef struct {
    void *context;
    bool (*read_reg)(void *, uint8_t address, uint8_t reg, uint8_t *);
    bool (*write_reg)(void *, uint8_t address, uint8_t reg, uint8_t);
    bool (*spi_exchange)(void *, const uint8_t *, uint8_t *, size_t);
    void (*wait_us)(void *, unsigned);
    /* Independent local Kelvin rail status, sampled with CS high. Return
     * false on stale data or transport error. Without this physical input
     * the expansion cannot transfer or energize its relay. U1012.P4 is Scope PD. */
    bool (*daughter_qualified)(void *);
} dmm_bus_transport_t;

typedef struct {
    dmm_selector_t selector;
    dmm_bus_transport_t transport;
    bool enabled;
    bool ready;
} dmm_bus_t;

/* Serialize access to I2C and the shared analog SPI controller. Before start,
 * configure SPI mode 1 with SCK/MOSI low and leave all other chip selects high.
 * Call supervisor_io_reset once at system startup. Start/recover only while
 * the mezzanine rails are expected to be up. */
void dmm_bus_init(dmm_bus_t *, dmm_bus_transport_t, bool has_coil);
bool dmm_bus_start(dmm_bus_t *);
void dmm_bus_stop(dmm_bus_t *);
/* Fresh physical READY read for the fast path using the selector context. */
bool dmm_bus_check_ready(void *);
/* Pass to the ADS1220 driver with the bus as selector callback context. */
bool dmm_bus_miso_high(void *);

#endif
