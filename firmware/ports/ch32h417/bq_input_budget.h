#ifndef FABBIT_CH32H417_BQ_INPUT_BUDGET_H
#define FABBIT_CH32H417_BQ_INPUT_BUDGET_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct {
    uint32_t epoch;
    uint16_t pdo_mv, contract_ma;
    bool fresh_sink, ramp_done, lab_off, vsys_hold_up, detection_idle;
    bool restricted_input_safe;
} bq_input_source;

typedef struct {
    /* Characterized as a set across the intended 15 V operating corners. */
    uint16_t setting_ma, current_min_ma, current_max_ma;
    uint16_t bq_vbus_min_mv, vindpm_setting_mv, vindpm_max_mv, efficiency_min_permille;
    uint16_t overhead_max_ma;
    uint32_t system_mw, reserve_mw;
} bq_input_envelope;

typedef struct {
    void *context;
    bool (*source)(void *, bq_input_source *);
    bool (*exchange)(void *, uint8_t address, const uint8_t *, size_t, uint8_t *, size_t);
} bq_input_io;

typedef enum {
    BQ_INPUT_RESTRICTED,
    BQ_INPUT_INHIBITED,
    BQ_INPUT_COMMISSIONED,
    BQ_INPUT_STATE_UNKNOWN,
} bq_input_state;

/* Serialize against other SYS I2C clients, all charger settings and LAB routing.
 * Each source() call must check fresh PD contract and physical interlocks.
 * Report detection_idle only after pending BC1.2 detection has finished
 * or when detection was already disabled for the entire connection epoch.
 * Keep high system loads shed until COMMISSIONED; keep LAB off and charging
 * disabled throughout that mode. Continue monitoring the charger for input
 * DPM and thermal regulation after admission. On reset or source/charger-watchdog changes,
 * revoke high loads first and call restrict again. INHIBITED confirms Hi-Z
 * for the observed connection. Pending detection can update IINDPM, so call
 * restrict again after detection stops. A new VBUS plug-in can clear Hi-Z. Report
 * restricted_input_safe only when a fresh Sink is known safe to resume at its
 * low setting. This is sampled again after clearing Hi-Z. On STATE_UNKNOWN,
 * keep high loads disabled even if charger
 * communication cannot be restored. The autonomous POR path is independent. */
bq_input_state bq_input_commission(const bq_input_io *, const bq_input_envelope *);
bq_input_state bq_input_restrict(const bq_input_io *);

#endif
