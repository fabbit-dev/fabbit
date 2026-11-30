#ifndef FABBIT_DMM_SELECTOR_H
#define FABBIT_DMM_SELECTOR_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* Extend hardware wraps before returning elapsed monotonic microseconds. */
typedef uint64_t (*kelvin_clock_us_t)(void *);

typedef struct {
    void *context;
    bool (*write_reg)(void *, uint8_t address, uint8_t reg, uint8_t value);
    bool (*drive_cs_n)(void *, bool high);
    bool (*cs_n_high)(void *);
    bool (*ready)(void *);
    bool (*daughter_ready)(void *);
    bool (*transfer)(void *, const uint8_t *tx, uint8_t *rx, size_t size);
    void (*wait_us)(void *, unsigned);
    /* Optional board shutdown on selector I/O faults. Drop SPI and coil
     * permission without calling back into the selector. Must be idempotent. */
    void (*isolate)(void *);
} dmm_selector_io_t;

typedef enum { DMM_ONBOARD, DMM_EXPANSION } dmm_target_t;

typedef struct {
    dmm_selector_io_t io;
    bool has_coil;
    bool recovered;
    bool busy;
    bool coil_requested;
    uint32_t ready_epoch;
    uint32_t coil_epoch;
    dmm_target_t target;
} dmm_selector_t;

/* Caller serializes the API. daughter_ready is required to enable the daughter
 * coil. Boards with an independent permission line provide isolate. Recover after MCU reset
 * and recover after any false result during actual I/O. Enforce CS idle around
 * latch writes on every board revision, including those with a feedback mux.
 * On startup, configure CS high and SCK/MOSI idle before board code enables SPI
 * isolation release. Qualify READY and then call recover. */
void dmm_selector_init(dmm_selector_t *, dmm_selector_io_t, bool has_coil);
/* Deliver a falling-READY notification in the same serialized context as I/O. */
void dmm_selector_invalidate(dmm_selector_t *);
bool dmm_selector_recover(dmm_selector_t *);
bool dmm_selector_select(dmm_selector_t *, dmm_target_t);
bool dmm_selector_request_coil(dmm_selector_t *, bool enable);
/* Discard RX data when the transfer reports false. */
bool dmm_selector_transfer(dmm_selector_t *, const uint8_t *tx, uint8_t *rx, size_t size);

/* Call immediately after START in single-shot mode with DRDYM enabled. */
bool dmm_selector_read_ads1220(dmm_selector_t *, bool (*miso_high)(void *), uint8_t data[4]);

#endif
