#include "supervisor_io.h"
#include "ch32h417_gpio.h"
#include "ch32h417_rcc.h"

enum { U901_ADDRESS = 0x25, INPUT1 = 1, OUTPUT0 = 2, OUTPUT1 = 3,
       POLARITY1 = 5, CONFIG0 = 6, CONFIG1 = 7,
       BOOT_STRAP = 1u << 4, AUDIO_SD_MODE = 1u << 5 };

void supervisor_disarm_outputs(void)
{
    GPIO_ResetBits(GPIOA, GPIO_Pin_9);  /* MCU_HV_REQ */
    GPIO_ResetBits(GPIOF, GPIO_Pin_10); /* MCU_GEN_REQ */
    GPIO_ResetBits(GPIOB, GPIO_Pin_15); /* MCU_CROW_REQ */
}

void supervisor_io_reset(void)
{
    GPIO_InitTypeDef gpio = {
        .GPIO_Pin = GPIO_Pin_9 | GPIO_Pin_10 | GPIO_Pin_11,
        .GPIO_Mode = GPIO_Mode_Out_PP,
        .GPIO_Speed = GPIO_Speed_Low,
    };
    RCC_HB2PeriphClockCmd(RCC_HB2Periph_GPIOA | RCC_HB2Periph_GPIOB | RCC_HB2Periph_GPIOF, ENABLE);
    supervisor_disarm_outputs();
    GPIO_ResetBits(GPIOA, GPIO_Pin_10 | GPIO_Pin_11);
    GPIO_Init(GPIOA, &gpio);
    gpio.GPIO_Pin = GPIO_Pin_15;
    GPIO_Init(GPIOB, &gpio);
    gpio.GPIO_Pin = GPIO_Pin_10;
    GPIO_Init(GPIOF, &gpio);
}

bool supervisor_analog_spi_enable(bool enable)
{
    if (!enable) {
        GPIO_ResetBits(GPIOA, GPIO_Pin_10);
        return true;
    }
    /* Caller owns the SPI pins; check actual idle pad levels before connecting. */
    if (!GPIO_ReadInputDataBit(GPIOC, GPIO_Pin_11)  /* DMM CS */
        || !GPIO_ReadInputDataBit(GPIOE, GPIO_Pin_7) /* ADC CS */
        || !GPIO_ReadInputDataBit(GPIOE, GPIO_Pin_11) /* PLL CS */
        || GPIO_ReadInputDataBit(GPIOB, GPIO_Pin_3)   /* SCK */
        || GPIO_ReadInputDataBit(GPIOB, GPIO_Pin_5)) { /* MOSI */
        GPIO_ResetBits(GPIOA, GPIO_Pin_10);
        return false;
    }
    GPIO_SetBits(GPIOA, GPIO_Pin_10);
    return true;
}

static bool strap_bit(const supervisor_radio_io_t *io, uint8_t reg, bool high)
{
    uint8_t data;
    if (!io->read_reg(io->context, U901_ADDRESS, reg, &data))
        return false;
    data = high ? (data | BOOT_STRAP) : (data & ~BOOT_STRAP);
    return io->write_reg(io->context, U901_ADDRESS, reg, data);
}

bool supervisor_radio_start(const supervisor_radio_io_t *io, bool download_mode)
{
    uint8_t polarity, pins;
    GPIO_ResetBits(GPIOA, GPIO_Pin_11);
    if (!io || !io->rf_ready || !io->wait_ms || !io->read_reg || !io->write_reg)
        return false;
    /* R1301/C1303 delay at CHIP_EN. Discharge fully even after a short warm reset. */
    io->wait_ms(io->context, 10);
    bool boot_high = !download_mode;
    if (!io->rf_ready(io->context) || !strap_bit(io, OUTPUT1, boot_high)
        || !strap_bit(io, CONFIG1, false)
        || !io->read_reg(io->context, U901_ADDRESS, POLARITY1, &polarity)
        || !io->read_reg(io->context, U901_ADDRESS, INPUT1, &pins)
        || (((pins ^ polarity) & BOOT_STRAP) != 0) != boot_high
        || !io->rf_ready(io->context))
        return false;
    GPIO_SetBits(GPIOA, GPIO_Pin_11);
    /* Allow the 1k/1uF EN ramp followed by the C5's 3 ms strap hold. */
    io->wait_ms(io->context, 10);
    if (!io->rf_ready(io->context)) {
        GPIO_ResetBits(GPIOA, GPIO_Pin_11);
        return false;
    }
    return true;
}

bool supervisor_audio_enable(const supervisor_audio_io_t *io, bool enable)
{
    uint8_t latch, config, value;
    if (!io || !io->read_reg || !io->write_reg ||
        !io->read_reg(io->context, U901_ADDRESS, OUTPUT0, &latch))
        return false;

    /* Preload P05 before switching it to output, including after a cold POR. */
    uint8_t muted = latch & ~AUDIO_SD_MODE;
    uint8_t desired = enable ? muted | AUDIO_SD_MODE : muted;
    if (io->write_reg(io->context, U901_ADDRESS, OUTPUT0, desired) &&
        io->read_reg(io->context, U901_ADDRESS, CONFIG0, &config) &&
        io->write_reg(io->context, U901_ADDRESS, CONFIG0, config & ~AUDIO_SD_MODE) &&
        io->read_reg(io->context, U901_ADDRESS, OUTPUT0, &value) && value == desired &&
        io->read_reg(io->context, U901_ADDRESS, CONFIG0, &value) &&
        value == (config & ~AUDIO_SD_MODE))
        return true;

    /* An I2C error can be reported after the write reached the expander. */
    if (enable)
        io->write_reg(io->context, U901_ADDRESS, OUTPUT0, muted);
    return false;
}
