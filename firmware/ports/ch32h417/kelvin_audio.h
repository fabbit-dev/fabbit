#ifndef FABBIT_CH32H417_KELVIN_AUDIO_H
#define FABBIT_CH32H417_KELVIN_AUDIO_H
#include "kelvin_continuity.h"
#include "supervisor_io.h"

/* Exclusive owner of the Rev. A UHSIF pads. ready() attests that the
 * dedicated write-only audio profile is selected and the alternate-function
 * UHSIF master is disabled. Physical FPGA_READY is sampled separately. Start from a
 * zero-initialized session. The caller serializes access to U901 port 0 and
 * to the selected ADC, and supplies a monotonic timer and microsecond waits. */
typedef struct {
    void *context;
    bool (*ready)(void *);
    void (*wait_us)(void *, unsigned);
    supervisor_audio_io_t amplifier;
    bool (*pd_bus_idle)(void *);
    /* Live hardware read with the selector's I/O context. */
    bool (*fast_check_ready)(void *);
    bool active;
    bool fast_seen_open;
    bool fast_gpio;
    const dmm_selector_t *fast_selector;
    uint32_t fast_epoch, fast_coil_epoch;
} kelvin_audio_t;

bool kelvin_audio_begin(kelvin_audio_t *);
bool kelvin_audio_poll(kelvin_audio_t *, kelvin_continuity_t *, kelvin_clock_us_t now_us,
                       kelvin_decision_t *delivered);
/* For the daughter with hardware qualification on DMM_FAST_CONT_N. Prepare
 * with the relay coils off before each activation, then qualify K3 using
 * kelvin_continuity_begin_loaded.
 * The dispatcher keeps the PD bridge isolated through the fast session.
 * pd_bus_idle is a cached, no-I2C check. Use dmm_bus_check_ready for the
 * CH32 DMM bus. Bound the latency of both I2C reads at the qualified rate. */
bool kelvin_audio_fast_prepare(kelvin_audio_t *, const dmm_selector_t *);
/* Requires the PE10 tap and independent hardware veto on the continuity line.
 * The enabled audio profile must own PE10 with the UHSIF master disabled.
 * Live I2C readiness remains mandatory at prepare. */
bool kelvin_audio_fast_prepare_pe10_candidate(kelvin_audio_t *, const dmm_selector_t *);
bool kelvin_audio_poll_fast(kelvin_audio_t *, const kelvin_continuity_t *,
                            kelvin_decision_t *delivered);
bool kelvin_audio_stop(kelvin_audio_t *);

#endif
