#ifndef FABBIT_KELVIN_CONTINUITY_H
#define FABBIT_KELVIN_CONTINUITY_H

#include "dmm_selector.h"

/* Use one serialized owner of the selected daughter ADC and monotonic timer.
 * Relay contacts must already be settled on a passive DUT. Mute on INVALID or
 * OPEN. Call end on leaving the mode, including on failure. If end fails,
 * withdraw board-level SPI enable to release the relays before recovery, and
 * clear both ADC excitation routes before enabling the relays for another mode. */
typedef struct {
    dmm_selector_t *selector;
    bool (*miso_high)(void *);
    uint32_t epoch, coil_epoch;
    uint64_t previous_begin_us, previous_us;
    int32_t previous_shunt;
    bool running, loaded;
} kelvin_continuity_t;

typedef enum { KELVIN_INVALID, KELVIN_OPEN, KELVIN_CLOSED } kelvin_decision_t;

bool kelvin_continuity_begin(kelvin_continuity_t *, dmm_selector_t *, bool (*miso_high)(void *));
/* For daughters with the IDAC2-controlled ballast only. Open Force before
 * entry so both K3 states can be verified. A conducting DUT keeps legacy
 * limits and leaves loaded false. End and re-enter with Force open to qualify. */
bool kelvin_continuity_begin_loaded(kelvin_continuity_t *, dmm_selector_t *, bool (*miso_high)(void *));
kelvin_decision_t kelvin_continuity_read(kelvin_continuity_t *, kelvin_clock_us_t now_us);
bool kelvin_continuity_end(kelvin_continuity_t *);
#endif
