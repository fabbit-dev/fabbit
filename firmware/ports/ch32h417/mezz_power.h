#ifndef FABBIT_CH32H417_MEZZ_POWER_H
#define FABBIT_CH32H417_MEZZ_POWER_H

#include <stdbool.h>
#include <stdint.h>

#ifndef FABBIT_EXPERIMENTAL_SMA
#define FABBIT_EXPERIMENTAL_SMA 0
#endif

typedef enum {
    MEZZ_SUPPLY_NONE,
    MEZZ_SUPPLY_BATTERY,
    MEZZ_SUPPLY_PD,
} mezz_supply_t;

typedef struct {
    mezz_supply_t supply;
    /* Change on attach, detach, contract change, or charger supplement/DPM. */
    uint32_t generation;
    uint16_t available_vsys_mw;
    uint16_t vsys_mv;
    uint16_t battery_emf_lower_mv;
    uint16_t battery_path_upper_mohm;
    /* Fresh measurements plus qualified source/profile. A valid PD contract
     * alone is insufficient. Reject reverse/backup operation, stale charger
     * state, unqualified packs, or unverified VSYS power claims. */
    bool qualified;
    bool charger_supplement_or_dpm;
    bool lab_and_charge_off;
    bool adc_and_pll_in_powerdown;
} mezz_supply_state_t;

typedef struct {
    void *context;
    bool (*read_reg)(void *, uint8_t address, uint8_t reg, uint8_t *value);
    bool (*write_reg)(void *, uint8_t address, uint8_t reg, uint8_t value);
    bool (*read_supply)(void *, mezz_supply_state_t *);
    /* Revoke analog/output permissions independently of the I2C transport.
     * This callback must also invalidate any pending generator ARM. */
    void (*disarm_instrument)(void *);
} mezz_power_io_t;

typedef struct {
    bool present;
    bool vsys_fault;
    bool rail_3v3_fault;
    bool mezz_ready;
    bool raw_ready;
    bool generator_ready;
    bool dmm_fast_cont_asserted;
} mezz_power_status_t;

typedef enum {
    MEZZ_POWER_OFF,
    MEZZ_POWER_VERIFY_OFF,
    MEZZ_POWER_WAIT_RAILS,
    MEZZ_POWER_WAIT_RAW,
    MEZZ_POWER_WAIT_GENERATOR,
    MEZZ_POWER_MEZZ_READY,
    MEZZ_POWER_GENERATOR_READY,
    MEZZ_POWER_FAULT,
} mezz_power_state_t;

typedef struct {
    const mezz_power_io_t *io;
    mezz_power_state_t state;
    mezz_supply_t supply;
    uint32_t generation;
    uint32_t request_id;
    uint32_t since_ms;
    uint32_t ready_since_ms;
    uint32_t last_service_ms;
    bool request_seen;
    bool ready_observed;
    bool off_clock_started;
    bool shutdown_pending;
    bool generator;
} mezz_power_t;

/* Serialize each call with all I2C clients and expander output owners. Addresses
 * are seven-bit. I2C operations and source sampling must have bounded latency.
 * Call on POR and on core-local restart before granting analog permissions. */
bool mezz_power_init(mezz_power_t *, const mezz_power_io_t *);

/* Submit a fresh operator request ID. A repeated ID never starts the latches.
 * A fresh command is required after source change, fault, or explicit stop.
 * Startup holds MEZZ off for at least 1 s for U807 to rearm. The default build
 * rejects generator requests. The SMA opt-in exercises the experimental path. */
bool mezz_power_start(mezz_power_t *, uint32_t request_id, bool generator, uint32_t now_ms);

/* Service at least every 10 ms while requested or shutting down. No call can arm the generator
 * output. Only its separate safety protocol may arm after GENERATOR_READY. */
mezz_power_state_t mezz_power_step(mezz_power_t *, uint32_t now_ms);
/* Confirms the power-off commands. Rails may still be discharging. */
bool mezz_power_stop(mezz_power_t *);
bool mezz_power_read_status(const mezz_power_io_t *, mezz_power_status_t *);

#endif
