#include "stm32c011xx.h"
#include "sink_policy.h"

enum {
    HEARTBEAT = 1u << 1,
    QUALIFIED = 1u << 2,
    EFUSE_FAULT_N = 1u << 5,
    ATTACHED_AS_SINK = 1u << 6,
    NEGOTIATING = 1u << 7,
    SINK_TRANSITION = ATTACHED_AS_SINK | NEGOTIATING,
    BUS_REQUEST = 1u << 9,
    LOCAL_SCL = 1u << 6,
    LOCAL_SDA = 1u << 7,
    I2C_PINS = LOCAL_SCL | LOCAL_SDA,
    I2C_MODE_MASK = 15u << 12,
    I2C_MODE_AF = (2u << 12) | (2u << 14),
    I2C_MODE_GPIO = (1u << 12) | (1u << 14),
    TPS_ADDRESS = 0x23u << 1,
    TPS_ACTIVE_RDO = 0x35u,
    TPS_ACTIVE_RDO_LENGTH = 16u,
    TPS_ACTIVE_RDO_LEGACY_LENGTH = 12u,
    I2C_TIMEOUT_US = 340,
    BUS_GRANT_US = 1800,
    POLL_INTERVAL_MS = 3,
    SNAPSHOT_PAIR_MAX_MS = 12,
};
static volatile uint32_t ticks;

extern uint32_t _stack, _data, _edata, _sidata, _bss, _ebss;
void reset_handler(void);

static void systick_handler(void)
{
    ticks++;
}

static void halt_handler(void)
{
    /* IWDG resets the MCU when enabled. Without further heartbeats the
       independent hardware gate releases even if the core cannot reset. */
    for (;;) {
        __NOP();
    }
}

__attribute__((section(".vectors"), used))
const uintptr_t vectors[48] = {
    [0] = (uintptr_t)&_stack,
    [1] = (uintptr_t)reset_handler,
    [2] = (uintptr_t)halt_handler,
    [3] = (uintptr_t)halt_handler,
    [11] = (uintptr_t)halt_handler,
    [14] = (uintptr_t)halt_handler,
    [15] = (uintptr_t)systick_handler,
};

static bool elapsed(uint32_t start, uint32_t limit)
{
    return ticks - start >= limit;
}

static uint16_t time_us(void)
{
    return TIM3->CNT;
}

static bool elapsed_us(uint16_t start, uint16_t limit)
{
    return (uint16_t)(time_us() - start) >= limit;
}

static void delay_us(uint16_t limit)
{
    uint16_t start = time_us();
    while (!elapsed_us(start, limit)) {
        __NOP();
    }
}

static bool wait_set(volatile uint32_t *reg, uint32_t flags)
{
    uint32_t start = ticks;
    while (!(*reg & flags)) {
        if (elapsed(start, 2)) {
            return false;
        }
    }
    return true;
}

static void disarm(void)
{
    GPIOA->BSRR = (HEARTBEAT | QUALIFIED) << 16;
}

static bool attached_and_stable(uint32_t pins)
{
    return (pins & SINK_TRANSITION) == ATTACHED_AS_SINK;
}

static bool sink_transition_pending(void)
{
    return ((EXTI->RPR1 | EXTI->FPR1) & SINK_TRANSITION) != 0;
}

static bool efuse_fault_observed(void)
{
    return !(GPIOA->IDR & EFUSE_FAULT_N) || (EXTI->FPR1 & EFUSE_FAULT_N);
}

static void pulse_authority(void)
{
    GPIOA->BSRR = QUALIFIED;
    if (sink_transition_pending() || !attached_and_stable(GPIOA->IDR) || efuse_fault_observed()) {
        disarm();
        return;
    }
    GPIOA->BSRR = HEARTBEAT;
    __NOP();
    GPIOA->BSRR = HEARTBEAT << 16;
    if (sink_transition_pending() || !attached_and_stable(GPIOA->IDR) || efuse_fault_observed()) {
        disarm();
    }
}

static void i2c_reset(void)
{
    RCC->APBRSTR1 |= RCC_APBRSTR1_I2C1RST;
    RCC->APBRSTR1 &= ~RCC_APBRSTR1_I2C1RST;
    /* PCLK = 12 MHz. Fast-mode timing for up to 300 ns line edges:
       PRESC=0, SCLDEL=5, SDADEL=1, SCLH=10, SCLL=16 and one digital filter cycle. */
    I2C1->TIMINGR = (5u << 20) | (1u << 16) | (10u << 8) | 16u;
    I2C1->CR1 = I2C_CR1_ANFOFF | (1u << I2C_CR1_DNF_Pos) | I2C_CR1_PE;
}

static void recover_local_bus(void)
{
    const uint32_t pins = GPIOB->IDR & I2C_PINS;
    if (pins == I2C_PINS) {
        if (I2C1->ISR & I2C_ISR_BUSY)
            i2c_reset();
        return;
    }
    if (!(pins & LOCAL_SCL))
        return; /* A target holding SCL can only recover on its own. */

    I2C1->CR1 &= ~I2C_CR1_PE;
    GPIOB->BSRR = I2C_PINS; /* Open-drain outputs initially released. */
    GPIOB->MODER = (GPIOB->MODER & ~I2C_MODE_MASK) | I2C_MODE_GPIO;
    for (unsigned clock = 0; clock < 9 && !(GPIOB->IDR & LOCAL_SDA); clock++) {
        GPIOB->BSRR = LOCAL_SCL << 16;
        delay_us(4);
        GPIOB->BSRR = LOCAL_SCL;
        delay_us(4);
        if (!(GPIOB->IDR & LOCAL_SCL))
            break;
    }
    if ((GPIOB->IDR & I2C_PINS) == I2C_PINS) {
        /* Finish the interrupted transaction with a STOP. */
        GPIOB->BSRR = LOCAL_SCL << 16;
        delay_us(3);
        GPIOB->BSRR = LOCAL_SDA << 16;
        delay_us(3);
        GPIOB->BSRR = LOCAL_SCL;
        delay_us(4);
        GPIOB->BSRR = LOCAL_SDA;
        delay_us(3);
    }
    GPIOB->MODER = (GPIOB->MODER & ~I2C_MODE_MASK) | I2C_MODE_AF;
    i2c_reset();
}

static bool i2c_wait(uint32_t flag, uint16_t start)
{
    const uint32_t errors = I2C_ISR_ARLO | I2C_ISR_BERR | I2C_ISR_NACKF
                          | I2C_ISR_OVR | I2C_ISR_TIMEOUT;
    for (;;) {
        uint32_t status = I2C1->ISR;
        if ((status & errors) || elapsed_us(start, I2C_TIMEOUT_US)) {
            return false;
        }
        if (status & flag) {
            return true;
        }
    }
}

static bool abort_our_i2c_transfer(void)
{
    uint32_t status = I2C1->ISR;
    if (status & I2C_ISR_ARLO) {
        /* The other controller owns the line. Let the hardware track BUSY. */
        I2C1->ICR = I2C_ICR_ARLOCF | I2C_ICR_BERRCF | I2C_ICR_NACKCF;
    } else if (status & I2C_ISR_NACKF) {
        /* A target NACK causes a hardware STOP. */
        I2C1->ICR = I2C_ICR_NACKCF | I2C_ICR_STOPCF;
    } else {
        i2c_reset(); /* Release the STM32's outputs after a local timeout. */
    }
    return false;
}

static bool tps_read(uint8_t reg, unsigned count, uint8_t expected_len, uint32_t *value)
{
    if ((I2C1->ISR & I2C_ISR_BUSY) || (GPIOB->IDR & I2C_PINS) != I2C_PINS) {
        return false;
    }

    uint16_t start = time_us();
    I2C1->ICR = I2C_ICR_STOPCF;
    I2C1->CR2 = TPS_ADDRESS | (1u << I2C_CR2_NBYTES_Pos) | I2C_CR2_START;
    if (!i2c_wait(I2C_ISR_TXIS, start)) {
        return abort_our_i2c_transfer();
    }
    I2C1->TXDR = reg;
    if (!i2c_wait(I2C_ISR_TC, start)) {
        return abort_our_i2c_transfer();
    }

    I2C1->CR2 = TPS_ADDRESS | ((count + 1u) << I2C_CR2_NBYTES_Pos)
              | I2C_CR2_RD_WRN | I2C_CR2_AUTOEND | I2C_CR2_START;
    if (!i2c_wait(I2C_ISR_RXNE, start)) {
        return abort_our_i2c_transfer();
    }
    uint8_t returned_len = I2C1->RXDR;
    uint32_t result = 0;
    for (unsigned i = 0; i < count; i++) {
        if (!i2c_wait(I2C_ISR_RXNE, start)) {
            return abort_our_i2c_transfer();
        }
        result |= (uint32_t)I2C1->RXDR << (i * 8u);
    }
    if (!i2c_wait(I2C_ISR_STOPF, start)) {
        return abort_our_i2c_transfer();
    }
    I2C1->ICR = I2C_ICR_STOPCF;
    /* A fresh START needs a Fast-mode bus-free interval of at least 1.3 us. */
    delay_us(3);
    *value = result;
    /* TI TRM Rev. A reports 12 bytes for Active RDO. Rev. B adds the
       partner RDO in bytes 12..15 and keeps the Sink's first four bytes. */
    return returned_len == expected_len ||
           (reg == TPS_ACTIVE_RDO && returned_len == TPS_ACTIVE_RDO_LEGACY_LENGTH);
}

static void timers_init(void)
{
    RCC->APBENR1 |= RCC_APBENR1_TIM3EN;
    RCC->APBENR2 |= RCC_APBENR2_TIM1EN;
    (void)RCC->APBENR2;
    TIM3->PSC = 11;
    TIM3->ARR = UINT16_MAX;
    TIM3->EGR = TIM_EGR_UG;
    TIM3->CR1 = TIM_CR1_CEN;

    /* PWM mode 2 is low at CNT=0. OPM stops at the update and resets CNT to
       zero even if neither MCU can make progress while TPS stretches SCL. */
    TIM1->PSC = 11;
    TIM1->ARR = BUS_GRANT_US - 1u;
    TIM1->CCR1 = 1;
    TIM1->CCMR1 = 7u << TIM_CCMR1_OC1M_Pos;
    TIM1->CCER = TIM_CCER_CC1E;
    TIM1->EGR = TIM_EGR_UG;
    TIM1->BDTR = TIM_BDTR_MOE;
    TIM1->CR1 = TIM_CR1_OPM;
}

static void service_bus_request(bool *consumed)
{
    if (!(GPIOA->IDR & BUS_REQUEST)) {
        *consumed = false;
        return;
    }
    if (*consumed || (I2C1->ISR & I2C_ISR_BUSY) || (GPIOB->IDR & I2C_PINS) != I2C_PINS) {
        return;
    }

    *consumed = true;
    TIM1->CR1 = TIM_CR1_OPM | TIM_CR1_CEN;
    while (TIM1->CR1 & TIM_CR1_CEN) {
        if (!(GPIOA->IDR & BUS_REQUEST)) {
            TIM1->CR1 = TIM_CR1_OPM;
            TIM1->EGR = TIM_EGR_UG;
            *consumed = false;
            return;
        }
    }
}

static bool adc_channel(unsigned channel, uint16_t *result)
{
    ADC1->ISR = ADC_ISR_CCRDY | ADC_ISR_EOC | ADC_ISR_EOS;
    ADC1->CHSELR = 1u << channel;
    if (!wait_set(&ADC1->ISR, ADC_ISR_CCRDY)) {
        return false;
    }
    ADC1->CR |= ADC_CR_ADSTART;
    if (!wait_set(&ADC1->ISR, ADC_ISR_EOC)) {
        return false;
    }
    *result = ADC1->DR;
    return true;
}

static bool pphv_mv(uint16_t *result)
{
    /* STM32C011 factory VREFINT calibration at VDDA=3000 mV. */
    const uint16_t factory_vref = *(const uint16_t *)0x1fff756au;
    uint16_t vref, raw;
    if (!adc_channel(10, &vref) || !adc_channel(3, &raw)
        || factory_vref < 1300u || factory_vref > 1900u || vref < 1000u || vref > 2000u) {
        return false;
    }
    uint32_t vdda = ((uint32_t)factory_vref * 3000u + vref / 2u) / vref;
    if (vdda < 2850u || vdda > 3700u) {
        return false;
    }
    *result = ((uint32_t)raw * vdda * 11u + 2047u) / 4095u;
    return true;
}

static bool read_snapshot(sink_snapshot *sample)
{
    uint32_t status, path;
    if (!attached_and_stable(GPIOA->IDR)
        || !tps_read(0x03, 4, 4, &sample->mode)
        || !tps_read(0x3f, 2, 2, &status)
        || !tps_read(0x26, 2, 5, &path)) {
        return false;
    }
    sample->power_status = status;
    sample->power_path_status = path;
    sample->pdo = 0;
    sample->rdo = 0;
    if ((status & 15u) == 15u
        && (!tps_read(0x34, 4, 6, &sample->pdo) ||
            !tps_read(TPS_ACTIVE_RDO, 4, TPS_ACTIVE_RDO_LENGTH, &sample->rdo))) {
        return false;
    }
    uint32_t pins = GPIOA->IDR;
    sample->attached_sink = (pins & ATTACHED_AS_SINK) != 0;
    sample->negotiating = (pins & NEGOTIATING) != 0;
    return pphv_mv(&sample->pphv_mv);
}

static void hardware_init(void)
{
    RCC->CR = (RCC->CR & ~RCC_CR_HSIDIV) | RCC_CR_HSIDIV_1; /* HSI48 / 4 */
    SysTick_Config(12000u);
    RCC->IOPENR |= RCC_IOPENR_GPIOAEN | RCC_IOPENR_GPIOBEN;
    (void)RCC->IOPENR; /* delay after enabling GPIO clocks */

    disarm();
    GPIOA->MODER = (GPIOA->MODER & ~0xffffu) | (3u << 6) | (1u << 2) | (1u << 4);
    /* Latch either role edge on PA6/7 and a falling eFuse fault on PA5
       between GPIO reads, without enabling an ISR. */
    EXTI->EXTICR[1] &= ~(EXTI_EXTICR2_EXTI5_Msk | EXTI_EXTICR2_EXTI6_Msk | EXTI_EXTICR2_EXTI7_Msk);
    EXTI->RTSR1 |= SINK_TRANSITION;
    EXTI->FTSR1 |= SINK_TRANSITION | EFUSE_FAULT_N;
    GPIOB->OTYPER |= I2C_PINS;
    GPIOB->AFR[0] = (GPIOB->AFR[0] & 0x00ffffffu) | (6u << 24) | (6u << 28);
    GPIOB->MODER = (GPIOB->MODER & ~I2C_MODE_MASK) | I2C_MODE_AF;
    timers_init();
    GPIOA->AFR[1] = (GPIOA->AFR[1] & ~15u) | 2u;
    GPIOA->MODER = (GPIOA->MODER & ~(15u << 16)) | (2u << 16);

    RCC->APBENR1 |= RCC_APBENR1_I2C1EN;
    (void)RCC->APBENR1;
    i2c_reset();
    RCC->APBENR2 |= RCC_APBENR2_ADCEN;
    (void)RCC->APBENR2;
    ADC1->CFGR2 = ADC_CFGR2_CKMODE_0; /* PCLK / 2 */
    ADC1->SMPR = ADC_SMPR_SMP1; /* longest sample: 160.5 cycles */

    IWDG->KR = 0xccccu;
    IWDG->KR = 0x5555u;
    IWDG->PR = 1u;
    IWDG->RLR = 159u; /* ~40 ms at 32-kHz LSI */
    while (IWDG->SR) {
        __NOP();
    }
    IWDG->KR = 0xaaaau;

    ADC1->CR = ADC_CR_ADVREGEN;
    uint32_t start = ticks;
    while (!elapsed(start, 1)) {
        __NOP();
    }
    ADC1->CR |= ADC_CR_ADCAL;
    if (!wait_set(&ADC1->ISR, ADC_ISR_EOCAL)) {
        halt_handler();
    }
    ADC1_COMMON->CCR |= ADC_CCR_VREFEN;
    ADC1->ISR = ADC_ISR_ADRDY;
    ADC1->CR |= ADC_CR_ADEN;
    if (!wait_set(&ADC1->ISR, ADC_ISR_ADRDY)) {
        halt_handler();
    }
}

void reset_handler(void)
{
    for (uint32_t *destination = &_data, *source = &_sidata; destination < &_edata;) {
        *destination++ = *source++;
    }
    for (uint32_t *destination = &_bss; destination < &_ebss;) {
        *destination++ = 0;
    }

    hardware_init();
    bool monitor_fault = false;
    bool bus_request_consumed = false;
    for (;;) {
        uint32_t start = ticks;
        uint32_t pins = GPIOA->IDR;
        if (!(pins & ATTACHED_AS_SINK)) {
            disarm();
            monitor_fault = false;
        }
        if (monitor_fault && efuse_fault_observed()) {
            disarm();
        }
        if (sink_transition_pending()) {
            disarm();
            EXTI->RPR1 = SINK_TRANSITION;
            EXTI->FPR1 = SINK_TRANSITION;
        }
        /* The previous request's one-shot has ended by this point, so any
           recovery clocks remain on the isolated private bus. */
        recover_local_bus();
        sink_snapshot first, second;
        bool allow = !(monitor_fault && efuse_fault_observed())
                  && read_snapshot(&first) && read_snapshot(&second)
                  && !elapsed(start, SNAPSHOT_PAIR_MAX_MS) && sink_admit(&first, &second)
                  && attached_and_stable(GPIOA->IDR) && !sink_transition_pending();
        if (allow && (GPIOA->IDR & EFUSE_FAULT_N)) {
            if (!monitor_fault) {
                /* Discard pre-attach history once, while still disarmed.
                   A new fault remains pending until a sampled detach. */
                EXTI->FPR1 = EFUSE_FAULT_N;
                monitor_fault = true;
            }
            pulse_authority();
        } else {
            disarm();
        }
        IWDG->KR = 0xaaaau;
        /* One opportunity immediately after a snapshot pair. A request
           may not spend the next pair's polling budget near its deadline. */
        service_bus_request(&bus_request_consumed);
        while (!elapsed(start, POLL_INTERVAL_MS)) {
            __WFI();
        }
    }
}
