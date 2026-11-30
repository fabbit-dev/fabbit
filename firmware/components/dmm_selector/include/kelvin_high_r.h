#ifndef FABBIT_KELVIN_HIGH_R_H
#define FABBIT_KELVIN_HIGH_R_H

#include "dmm_selector.h"

typedef enum {
    KELVIN_HIGH_R_STANDARD_LOW,
    KELVIN_HIGH_R_STANDARD_HIGH,
    KELVIN_HIGH_R_CHECK,
    KELVIN_HIGH_R_DUT
} kelvin_high_r_load_t;

typedef struct {
    dmm_selector_t *selector;
    kelvin_clock_us_t now_us;
    bool (*miso_high)(void *);
    uint32_t ready_epoch, coil_epoch;
    uint64_t calibrated_us, checked_us;
    double low_inverse_code, high_inverse_code;
    double low_spread, high_spread;
    double low_ohms, high_ohms, low_uncertainty, high_uncertainty;
    double check_bound_ns;
    bool running, have_low, calibrated, checked;
} kelvin_high_r_t;

typedef struct {
    double ohms;
    double relative_error_bound;
    bool qualified;
} kelvin_high_r_result_t;

/* One serialized ADC owner. The caller attests that the selected passive load
 * is connected at confirmed_us and stays connected throughout this call.
 * Run begin, low and high finite standards, independent check, then DUT.
 * Opening and closing the daughter relay invalidates the session.
 * Unknown physical residual is passed as a negative value and yields an
 * estimate only. A nonnegative residual is a characterized worst-case
 * additional conductance error in nS between the independent check and the
 * DUT reading, including load dependence and drift from the fixture and ADC.
 * The API adds the check discrepancy and standard uncertainties. The caller
 * must characterize the additional error independently of this API. */
/* Both entry points use the same 64-bit monotonic microsecond clock as
 * confirmed_us. Extend any hardware timer wraps before passing its value.
 * The entry point without a DRDY reader provides estimates only. */
bool kelvin_high_r_begin(kelvin_high_r_t *, dmm_selector_t *, kelvin_clock_us_t now_us);
/* Read the physical MISO pin while SPI CS is low. */
bool kelvin_high_r_begin_with_drdy(kelvin_high_r_t *, dmm_selector_t *,
                                  kelvin_clock_us_t now_us, bool (*miso_high)(void *));
bool kelvin_high_r_standard(kelvin_high_r_t *, kelvin_high_r_load_t, uint64_t confirmed_us,
                            double ohms, double relative_uncertainty);
bool kelvin_high_r_read(kelvin_high_r_t *, uint64_t confirmed_us, double residual_ns,
                        kelvin_high_r_result_t *);
/* Always release on leaving the mode. On failure withdraw board-level SPI
 * enable to drop the relays before trying recovery. */
bool kelvin_high_r_end(kelvin_high_r_t *);

#endif
