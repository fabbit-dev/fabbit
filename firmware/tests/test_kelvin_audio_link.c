#include "kelvin_adc_model.h"
#include "kelvin_audio.h"
#include "ch32h417_gpio.h"
#include "ch32h417_rcc.h"

/* stdout/stdin connect directly to the running RTL simulator. Each record
 * samples the GPIO banks and advances the same clock used by the ADC model. */
GPIO_TypeDef gpio_ports[6];
static adc_t adc;
static uint32_t reported, first_bit, last_bit, ones, flag;
static bool profile_ready = true;
static bool fpga_pin_ready = true;
static bool pd_bus_quiet = true;
static int override_flag = -1;
static bool fast_input_high = true;
static bool fast_read_ok = true;
static bool fast_hw_permit = true;
static bool drop_ready_on_fast_read;
static bool lose_pd_isolation_on_fast_read;
static uint32_t fast_touch_at;
static unsigned fast_bounce_us, fast_settle_us;
static unsigned fast_read_us = 90;
static unsigned fast_i2c_reads, fast_ready_reads;
static unsigned pe10_reads_before_veto;

static bool fast_pin_high(void)
{
    return !fast_hw_permit || (fast_touch_at ? adc.now < fast_touch_at + fast_bounce_us + fast_settle_us
                                             : fast_input_high);
}
static void exchange(void)
{
    printf("%u", (unsigned)(adc.now - reported));
    for (unsigned i = 0; i < 6; i++)
        printf(" %04x", gpio_ports[i].pins & gpio_ports[i].output);
    puts("");
    fflush(stdout);
    assert(scanf("%u %u %u %u", &flag, &ones, &first_bit, &last_bit) == 4);
    reported = adc.now;
}
static void sync_time(void) { if (reported != adc.now) exchange(); }
void GPIO_Init(GPIO_TypeDef *p, GPIO_InitTypeDef *v)
{
    sync_time();
    if (v->GPIO_Mode == GPIO_Mode_Out_PP) p->output |= v->GPIO_Pin;
    else p->output &= ~v->GPIO_Pin;
}
void GPIO_SetBits(GPIO_TypeDef *p, uint16_t mask) { sync_time(); p->pins |= mask; }
void GPIO_ResetBits(GPIO_TypeDef *p, uint16_t mask) { sync_time(); p->pins &= ~mask; }
void RCC_HB2PeriphClockCmd(unsigned mask, int enabled) { assert(mask == 252 && enabled); }
uint8_t GPIO_ReadInputDataBit(GPIO_TypeDef *p, uint16_t bit)
{
    sync_time();
    if (p == GPIOD && bit == (1 << 7)) {
        assert(!(p->output & bit));
        return fpga_pin_ready;
    }
    if (p == GPIOE && bit == GPIO_Pin_10) {
        assert(!(p->output & bit));
        if (pe10_reads_before_veto && --pe10_reads_before_veto == 0)
            fast_hw_permit = false;
        if (drop_ready_on_fast_read)
            adc.ready = false;
        if (lose_pd_isolation_on_fast_read)
            pd_bus_quiet = false;
        return fast_pin_high();
    }
    assert(p == GPIOE && bit == (1 << 14) && !(p->output & bit));
    return override_flag < 0 ? flag : (unsigned)override_flag;
}
static uint8_t expander[8] = {[2]=0xff, [6]=0xff};
static bool read_expander(void *ctx, uint8_t addr, uint8_t reg, uint8_t *v)
{
    (void)ctx;
    if (addr == 0x41) {
        assert(reg == 0 || reg == 2 || reg == 3);
        ++fast_i2c_reads;
        wait_us(&adc, fast_read_us); /* 36 SCL clocks per combined register read. */
        *v = reg == 3 ? 0x0f : reg == 0 && fast_pin_high() ? 4 : 0;
        if (reg == 0 && drop_ready_on_fast_read)
            adc.ready = false;
        if (reg == 0 && lose_pd_isolation_on_fast_read)
            pd_bus_quiet = false;
        return fast_read_ok;
    }
    assert(addr == 0x25 && (reg == 2 || reg == 6));
    *v = expander[reg];
    return true;
}
static bool write_expander(void *ctx, uint8_t addr, uint8_t reg, uint8_t v)
{
    (void)ctx;
    assert(addr == 0x25 && (reg == 2 || reg == 6));
    expander[reg] = v;
    return true;
}
static bool qualified(void *ctx) { (void)ctx; return profile_ready; }
static bool pd_isolated(void *ctx) { (void)ctx; return pd_bus_quiet; }
static bool physical_ready(void *ctx)
{
    ++fast_ready_reads;
    wait_us(ctx, fast_read_us);
    return ready(ctx);
}
static void advance(void *ctx, unsigned us) { wait_us(ctx, us); exchange(); }
static void released(void)
{
    for (unsigned i = 0; i < 6; i++) assert(!gpio_ports[i].output);
}

enum { RESPONSE_US = 5000, PHASE_MAX_US = 1400, PHASE_STEP_US = 70,
       PHASE_COUNT = PHASE_MAX_US / PHASE_STEP_US + 1 };

typedef struct {
    uint32_t touch_at;
    unsigned bounce_us, idac_half_us, cable_half_ns;
    bool loaded;
    double resistance, idac, ballast;
} closure_t;

/* Chord interpolation bounds an exponential residue from above between
 * successive half-lives. After 31 half-lives the residual is <1 ADC count. */
static double residue(uint64_t elapsed, unsigned half_life)
{
    unsigned halves = elapsed / half_life;
    if (halves >= 31) return 0;
    double fraction = (double)(elapsed % half_life) / half_life;
    return (1 - fraction / 2) / (1u << halves);
}

static int32_t closure_sample(void *ctx, uint8_t mux, uint64_t started)
{
    const closure_t *edge = ctx;
    assert(mux == 5 || mux == 0x55);
    bool read_shunt = mux == 5;
    enum { BOUNCE_HALF_US = 250 };
    if (started < edge->touch_at) return read_shunt ? 0 : 8388607;

    unsigned elapsed = started - edge->touch_at;
    if (elapsed < edge->bounce_us) {
        if ((elapsed / BOUNCE_HALF_US) % 2) return read_shunt ? 0 : 8388607;
        elapsed %= BOUNCE_HALF_US;
    } else {
        elapsed -= edge->bounce_us;
    }
    uint64_t elapsed_ns = (uint64_t)elapsed * 1000;
    if (edge->loaded) {
        const double shunt = 300, force = 20, ain0_cap_nf = 1.05;
        const double path = shunt + force + edge->resistance;
        const double equivalent = edge->ballast * path / (edge->ballast + path);
        /* Starting from the open-load DC voltage, discharge C(AIN0)
         * through the parallel ballast and Force paths after contact. */
        unsigned half_ns = (unsigned)(0.69315 * equivalent * ain0_cap_nf) + 1;
        double initial_v = edge->idac * edge->ballast;
        double settled_v = edge->idac * equivalent;
        double ain0 = settled_v + (initial_v - settled_v) * residue(elapsed_ns, half_ns);
        double reading_v = read_shunt ? shunt * ain0 / path : edge->resistance * ain0 / path;
        if (!read_shunt)
            reading_v += (5.25 - reading_v) * residue(elapsed_ns, edge->cable_half_ns);
        double counts = reading_v * 16384000;
        return counts >= 8388607 ? 8388607 : (int32_t)counts;
    }
    double current = 1 - residue(elapsed, edge->idac_half_us);
    if (read_shunt) return 4915200 * current; /* 300 ohm at 1 mA */
    double settled = 481690 * current;       /* 29.4 ohm at 1 mA */
    double cable = residue(elapsed_ns, edge->cable_half_ns);
    /* Differential node starts at a worst assumed 5.25 V. Clip to signed
     * 24-bit full scale (0.512 V) after its RC transient. */
    double dut = settled + (86016000 - settled) * cable;
    return dut >= 8388607 ? 8388607 : (int32_t)dut;
}

static void reject_loaded_faults(kelvin_audio_t *audio, kelvin_continuity_t *s)
{
    closure_t edge = {.loaded = true, .resistance = 30.6, .idac = .94e-3,
                      .ballast = 3160 * .99, .cable_half_ns = 183};
    for (unsigned phase = 0; phase <= PHASE_MAX_US; phase += PHASE_STEP_US) {
        adc.analog_sample = NULL;
        adc.shunt = 0;
        kelvin_decision_t decision;
        assert(kelvin_audio_poll(audio, s, now_us, &decision) && decision == KELVIN_INVALID);
        advance(&adc, 180);
        uint32_t silent_ones = ones;
        edge.touch_at = adc.now + phase;
        adc.analog_context = &edge;
        adc.analog_sample = closure_sample;
        for (unsigned n = 0; n < 4; n++) {
            advance(&adc, 20);
            assert(kelvin_audio_poll(audio, s, now_us, &decision) && decision != KELVIN_CLOSED);
            assert(ones == silent_ones);
        }
        assert(decision == KELVIN_OPEN);
    }
    adc.analog_sample = NULL;
    adc.analog_context = NULL;
    adc.shunt = 4202496;
    adc.dut = -8388608; /* Open Sense N, settled */
    kelvin_decision_t decision;
    assert(kelvin_audio_poll(audio, s, now_us, &decision) && decision == KELVIN_INVALID);
    adc.dut = 8388607; /* Open Sense P, or both Sense leads, settled */
    assert(kelvin_audio_poll(audio, s, now_us, &decision) && decision == KELVIN_INVALID);
    adc.corrupt = true;
    assert(kelvin_audio_poll(audio, s, now_us, &decision) && decision == KELVIN_INVALID && !s->running);
    assert(!adc.cfg[2] && !adc.cfg[3] && !s->selector->coil_requested);
    adc.corrupt = false;
}

static void sweep_closure(kelvin_audio_t *audio, kelvin_continuity_t *s, const char *name,
                         closure_t edge, bool expect_deadline)
{
    uint32_t best = UINT32_MAX, worst = 0;
    unsigned misses = 0, early = 0;
    bool loaded_bounce = edge.loaded && edge.bounce_us;
    adc.change_at = 0;
    adc.shunt = 0;
    adc.analog_context = &edge;
    for (unsigned phase = 0; phase <= PHASE_MAX_US; phase += PHASE_STEP_US) {
        adc.analog_sample = NULL;
        kelvin_decision_t decision;
        assert(kelvin_audio_poll(audio, s, now_us, &decision) && decision == KELVIN_INVALID);
        advance(&adc, 180);
        uint32_t silent_ones = ones;
        edge.touch_at = adc.now + phase;
        uint32_t stable_at = edge.touch_at + edge.bounce_us;
        uint32_t first_pcm = 0;
        adc.analog_sample = closure_sample;
        for (unsigned n = 0; n < 12; n++) {
            advance(&adc, 20);
            assert(kelvin_audio_poll(audio, s, now_us, &decision));
            if (!loaded_bounce && decision != KELVIN_CLOSED) assert(ones == silent_ones);
            if (!first_pcm && ones > silent_ones) first_pcm = first_bit;
            if (decision == KELVIN_CLOSED && (!loaded_bounce || adc.now >= stable_at))
                break;
        }
        advance(&adc, 80);
        assert(decision == KELVIN_CLOSED && ones > silent_ones && last_bit >= stable_at);
        if (!first_pcm) first_pcm = first_bit;
        assert(first_pcm >= edge.touch_at);
        if (first_pcm < stable_at) early++;
        uint32_t delay = first_pcm - edge.touch_at;
        if (delay > RESPONSE_US) misses++;
        if (delay < best) best = delay;
        if (delay > worst) worst = delay;
    }
    adc.analog_sample = NULL;
    adc.analog_context = NULL;
    fprintf(stderr, "%s: %u..%u us from first touch to first PCM bit, %u/%u phases exceed 5 ms\n",
            name, best, worst, misses, PHASE_COUNT);
    if (loaded_bounce)
        fprintf(stderr, "%s: %u/%u phases emit a PCM bit before stable contact\n",
                name, early, PHASE_COUNT);
    else
        assert(early == 0);
    assert(expect_deadline ? misses == 0 : misses > 0);
}

static void sweep_fast_continuity(kelvin_audio_t *audio, kelvin_continuity_t *s, unsigned rate_khz)
{
    kelvin_decision_t decision;
    uint32_t worst = 0, misses = 0;
    fast_read_us = 36000u / rate_khz;
    fast_bounce_us = 3500;
    fast_settle_us = 1050; /* Contact-to-pin envelope, including daughter hardware qualification. */
    for (unsigned phase = 0; phase < 40; ++phase) {
        assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_OPEN);
        advance(&adc, 100);
        uint32_t silent_ones = ones;
        fast_touch_at = adc.now + 1 + phase * 5;
        uint32_t stable_at = fast_touch_at + fast_bounce_us;
        while (adc.now < fast_touch_at + 7000) {
            advance(&adc, 100);
            assert(kelvin_audio_poll_fast(audio, s, &decision));
            if (adc.now < stable_at) assert(ones == silent_ones && decision == KELVIN_OPEN);
            if (ones > silent_ones) break;
        }
        assert(ones > silent_ones && first_bit >= stable_at);
        uint32_t delay = first_bit - fast_touch_at;
        if (delay > RESPONSE_US) misses++;
        if (delay > worst) worst = delay;
        fast_touch_at = 0;
        if (phase == 0 && !audio->fast_gpio) {
            fast_input_high = false;
            fast_read_ok = false;
            assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_INVALID);
            fast_read_ok = true;
            assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_INVALID);
            fast_input_high = true;
        }
    }
    assert(audio->fast_gpio || rate_khz == 400 ? misses == 0 : misses > 0);
    if (audio->fast_gpio)
        fprintf(stderr, "PASS Kelvin PE10 -> FPGA I2S, %u us worst, %u/40 phases exceed 5 ms\n", worst, misses);
    else
        fprintf(stderr, "PASS Kelvin input -> FPGA I2S at %u kHz, %u us worst, %u/40 phases exceed 5 ms\n",
                rate_khz, worst, misses);
}

static void test_fast_continuity(kelvin_audio_t *audio, kelvin_continuity_t *s, dmm_selector_t *d)
{
    kelvin_decision_t decision;
    /* Reject a short-to-ground that exists before the fast mode arms. */
    fast_input_high = false;
    assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_INVALID);
    fast_input_high = true;
    sweep_fast_continuity(audio, s, 400);
    sweep_fast_continuity(audio, s, 100);
    uint32_t last_epoch = s->epoch;
    s->epoch++;
    fast_input_high = false;
    assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_INVALID);
    s->epoch = last_epoch;
    assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_INVALID);
    fast_input_high = true;
    assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_OPEN);
    assert(kelvin_continuity_end(s));
    assert(dmm_selector_request_coil(d, true));
    assert(kelvin_continuity_begin_loaded(s, d, miso_high) && s->loaded);
    assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_INVALID);
    assert(kelvin_continuity_end(s));
    assert(kelvin_audio_fast_prepare(audio, d) && dmm_selector_request_coil(d, true));
    assert(kelvin_continuity_begin_loaded(s, d, miso_high) && s->loaded);
    assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_OPEN);
    fast_input_high = false;
    drop_ready_on_fast_read = true;
    assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_INVALID);
    drop_ready_on_fast_read = false;
    adc.ready = fast_input_high = true;
    assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_OPEN);
    fast_input_high = false;
    lose_pd_isolation_on_fast_read = true;
    assert(!kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_INVALID);
    lose_pd_isolation_on_fast_read = false;
    fast_input_high = true;
    assert(!audio->active);
    released();
    pd_bus_quiet = true;
    assert(kelvin_audio_begin(audio));
}

static void test_pe10_continuity(kelvin_audio_t *audio, kelvin_continuity_t *s, dmm_selector_t *d)
{
    kelvin_decision_t decision;
    assert(kelvin_continuity_end(s));
    fast_input_high = false;
    assert(!kelvin_audio_fast_prepare_pe10_candidate(audio, d));
    fast_input_high = true;
    assert(kelvin_audio_fast_prepare_pe10_candidate(audio, d));
    assert(dmm_selector_request_coil(d, true));
    assert(kelvin_continuity_begin_loaded(s, d, miso_high) && s->loaded);
    const unsigned reads = fast_i2c_reads, ready_reads = fast_ready_reads;
    sweep_fast_continuity(audio, s, 100);

    fast_input_high = false;
    fast_hw_permit = false;
    assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_OPEN);
    fast_hw_permit = true;
    ++s->epoch;
    assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_INVALID);
    --s->epoch;
    assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_INVALID);
    fast_input_high = true;
    assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_OPEN);
    fast_input_high = false;
    pe10_reads_before_veto = 2;
    assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_INVALID);
    assert(!fast_hw_permit && pe10_reads_before_veto == 0);
    fast_hw_permit = true;
    drop_ready_on_fast_read = true;
    assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_INVALID);
    drop_ready_on_fast_read = false;
    adc.ready = true;
    assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_INVALID);
    fast_input_high = true;
    assert(kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_OPEN);
    fast_input_high = false;
    lose_pd_isolation_on_fast_read = true;
    assert(!kelvin_audio_poll_fast(audio, s, &decision) && decision == KELVIN_INVALID);
    lose_pd_isolation_on_fast_read = false;
    fast_input_high = true;
    pd_bus_quiet = true;
    assert(reads == fast_i2c_reads && ready_reads == fast_ready_reads);
    assert(kelvin_audio_begin(audio));
}

int main(void)
{
    adc = (adc_t){.cs=true, .ready=true, .shunt=4915200, .dut=501350};
    dmm_selector_io_t io = {&adc, reg, drive, cs, ready, ready, transfer, wait_us, NULL};
    dmm_selector_t d;
    kelvin_continuity_t s;
    dmm_selector_init(&d, io, true);
    d.target = DMM_EXPANSION;
    d.recovered = d.coil_requested = true;
    kelvin_audio_t audio = {.context=&adc, .ready=qualified, .wait_us=advance,
                           .amplifier={NULL, read_expander, write_expander},
                           .pd_bus_idle=pd_isolated, .fast_check_ready=physical_ready};
    kelvin_decision_t decision;
    assert(kelvin_continuity_begin(&s, &d, miso_high));
    assert(kelvin_audio_begin(&audio) && expander[2] == 0xff && expander[6] == 0xdf);
    assert(kelvin_audio_poll(&audio, &s, now_us, &decision) && decision == KELVIN_OPEN);
    assert(!ones);
    uint32_t closed_at = adc.now;
    adc.dut = 481690;
    assert(kelvin_audio_poll(&audio, &s, now_us, &decision) && decision == KELVIN_CLOSED);
    advance(&adc, 50);
    assert(ones && first_bit >= closed_at && first_bit - closed_at < 5000);
    uint32_t response = first_bit - closed_at;
    /* Stop PCLK while leaving the last positive decision in the FPGA. */
    advance(&adc, 5000);
    assert(adc.now - last_bit >= 900);
    uint32_t expired_ones = ones;
    advance(&adc, 300);
    assert(ones == expired_ones);
    assert(kelvin_audio_poll(&audio, &s, now_us, &decision) && decision == KELVIN_CLOSED);
    advance(&adc, 100);
    assert(ones > expired_ones);
    adc.shunt = 0;
    assert(kelvin_audio_poll(&audio, &s, now_us, &decision) && decision == KELVIN_INVALID);
    advance(&adc, 80);
    uint32_t muted_ones = ones;
    advance(&adc, 200);
    assert(ones == muted_ones);
    uint32_t worst = response;
    for (unsigned phase = 0; phase <= PHASE_MAX_US; phase += PHASE_STEP_US) {
        adc.change_at = 0;
        adc.dut = 501350;
        adc.shunt = 4915200;
        assert(kelvin_audio_poll(&audio, &s, now_us, &decision) && decision == KELVIN_OPEN);
        advance(&adc, 180);
        adc.change_at = adc.now + phase;
        adc.next_shunt = adc.shunt;
        adc.next_dut = 481690;
        for (unsigned n = 0; n < 5 && decision != KELVIN_CLOSED; ++n) {
            advance(&adc, 20);
            assert(kelvin_audio_poll(&audio, &s, now_us, &decision));
        }
        advance(&adc, 80);
        assert(decision == KELVIN_CLOSED && first_bit >= adc.change_at &&
               first_bit - adc.change_at <= RESPONSE_US);
        if (first_bit - adc.change_at > worst) worst = first_bit - adc.change_at;
    }
    /* Cable half-life rounded up from (30.6 + 2*10 + 2*100) ohm * 1.05 nF
     * * ln(2). IDAC half-lives round up 250 and 1000 us recovery taus. */
    sweep_closure(&audio, &s, "Assumed IDAC and cable",
                  (closure_t){.idac_half_us = 174, .cable_half_ns = 183}, true);
    sweep_closure(&audio, &s, "Slower IDAC recovery",
                  (closure_t){.idac_half_us = 694, .cable_half_ns = 183}, false);
    sweep_closure(&audio, &s, "Contact bounce, nominal IDAC",
                  (closure_t){.bounce_us = 3500, .idac_half_us = 174, .cable_half_ns = 183}, false);
    assert(kelvin_continuity_end(&s) && dmm_selector_request_coil(&d, true));
    adc.shunt = 0;
    adc.ain0_loaded = 5301600;
    adc.ain0_unloaded = 8388607;
    adc.require_ballast_settle = true;
    assert(kelvin_continuity_begin_loaded(&s, &d, miso_high) && s.loaded);
    sweep_closure(&audio, &s, "Loaded Force-open, minimum IDAC and ballast",
                  (closure_t){.loaded = true, .resistance = 29.4, .idac = .94e-3,
                              .ballast = 3160 * .99, .cable_half_ns = 183}, true);
    sweep_closure(&audio, &s, "Loaded Force-open, maximum IDAC and ballast",
                  (closure_t){.loaded = true, .resistance = 29.4, .idac = 1.06e-3,
                              .ballast = 3160 * 1.01, .cable_half_ns = 183}, true);
    sweep_closure(&audio, &s, "Loaded Force-open, contact bounce",
                  (closure_t){.loaded = true, .bounce_us = 3500, .resistance = 29.4,
                              .idac = 1e-3, .ballast = 3160, .cable_half_ns = 183}, false);
    /* Clear audio from the preceding ADS bounce characterization. */
    adc.shunt = 0;
    assert(kelvin_audio_poll(&audio, &s, now_us, &decision) && decision == KELVIN_INVALID);
    advance(&adc, 150);
    assert(!kelvin_audio_fast_prepare(&audio, &d)); /* Coils must be off. */
    assert(kelvin_continuity_end(&s));
    pd_bus_quiet = false;
    assert(!kelvin_audio_fast_prepare(&audio, &d));
    pd_bus_quiet = true;
    fast_input_high = false;
    assert(!kelvin_audio_fast_prepare(&audio, &d)); /* Prior daughter grounds J2.9. */
    fast_input_high = true;
    assert(kelvin_audio_fast_prepare(&audio, &d) && dmm_selector_request_coil(&d, true));
    assert(kelvin_continuity_begin_loaded(&s, &d, miso_high) && s.loaded);
    test_fast_continuity(&audio, &s, &d);
    test_pe10_continuity(&audio, &s, &d);
    reject_loaded_faults(&audio, &s);
    assert(kelvin_continuity_end(&s) && !adc.cfg[2] && !adc.cfg[3]);
    assert(kelvin_audio_stop(&audio) && expander[2] == 0xdf);
    released();
    fpga_pin_ready = false;
    assert(!kelvin_audio_begin(&audio));
    released();
    fpga_pin_ready = true;
    assert(kelvin_audio_begin(&audio));
    fpga_pin_ready = false;
    assert(!kelvin_audio_poll(&audio, &s, now_us, &decision) && !audio.active);
    released();
    fpga_pin_ready = true;
    for (int level = 0; level <= 1; level++) {
        override_flag = level;
        assert(!kelvin_audio_begin(&audio) && !audio.active);
        released();
    }
    profile_ready = false;
    assert(!kelvin_audio_begin(&audio));
    fprintf(stderr, "PASS ADS1220 C driver -> CH32 GPIO -> FPGA -> I2S, %u us worst across %u phases of the settled step to first PCM bit; invalid sample, stopped PCLK, WRNF faults and disconnect passed\n",
            worst, PHASE_COUNT);
    return 0;
}
