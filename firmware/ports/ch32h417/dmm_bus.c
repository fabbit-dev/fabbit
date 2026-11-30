#include "dmm_bus.h"

#include "ch32h417_gpio.h"
#include "ch32h417_rcc.h"
#include "supervisor_io.h"

enum { SELECTOR_ADDRESS = 0x22, INPUT = 0, POLARITY = 2, CONFIG = 3,
       READY_BIT = 1u << 3 };

static bool daughter_ready(void *context)
{
    dmm_bus_t *bus = context;
    return bus->enabled && bus->ready && bus->transport.daughter_qualified
        && bus->transport.daughter_qualified(bus->transport.context);
}

static bool refresh_ready(dmm_bus_t *bus, bool require_daughter)
{
    uint8_t pins;
    if (!bus->enabled)
        return false;
    bus->ready = bus->transport.read_reg(bus->transport.context, SELECTOR_ADDRESS, INPUT, &pins)
                 && (pins & READY_BIT) != 0;
    return bus->ready && (!require_daughter || daughter_ready(bus));
}

static bool write_selector(void *context, uint8_t address, uint8_t reg, uint8_t value)
{
    dmm_bus_t *bus = context;
    return address == SELECTOR_ADDRESS && (reg != CONFIG || (value & READY_BIT))
        && refresh_ready(bus, false)
        && bus->transport.write_reg(bus->transport.context, address, reg, value);
}

static bool drive_cs_n(void *context, bool high)
{
    dmm_bus_t *bus = context;
    if (!high) {
        if (!refresh_ready(bus, bus->selector.target == DMM_EXPANSION))
            return false;
        GPIO_ResetBits(GPIOC, GPIO_Pin_11);
        return !GPIO_ReadInputDataBit(GPIOC, GPIO_Pin_11);
    }
    GPIO_SetBits(GPIOC, GPIO_Pin_11);
    return GPIO_ReadInputDataBit(GPIOC, GPIO_Pin_11)
        && refresh_ready(bus, bus->selector.busy && bus->selector.target == DMM_EXPANSION);
}

static bool cs_n_high(void *context)
{
    (void)context;
    return GPIO_ReadInputDataBit(GPIOC, GPIO_Pin_11) != 0;
}

static bool ready(void *context)
{
    const dmm_bus_t *bus = context;
    return bus->ready;
}

static bool transfer(void *context, const uint8_t *tx, uint8_t *rx, size_t size)
{
    dmm_bus_t *bus = context;
    return bus->transport.spi_exchange(bus->transport.context, tx, rx, size);
}

static void wait_us(void *context, unsigned us)
{
    dmm_bus_t *bus = context;
    bus->transport.wait_us(bus->transport.context, us);
}

static void isolate(void *context)
{
    dmm_bus_t *bus = context;
    supervisor_analog_spi_enable(false);
    GPIO_SetBits(GPIOC, GPIO_Pin_11);
    bus->enabled = false;
    bus->ready = false;
}

void dmm_bus_init(dmm_bus_t *bus, dmm_bus_transport_t transport, bool has_coil)
{
    *bus = (dmm_bus_t){.transport = transport};
    dmm_selector_init(&bus->selector, (dmm_selector_io_t){
        .context = bus, .write_reg = write_selector, .drive_cs_n = drive_cs_n,
        .cs_n_high = cs_n_high, .ready = ready, .daughter_ready = daughter_ready,
        .transfer = transfer, .wait_us = wait_us, .isolate = isolate,
    }, has_coil);
}

bool dmm_bus_start(dmm_bus_t *bus)
{
    uint8_t config, polarity;
    if (!bus->transport.read_reg || !bus->transport.write_reg ||
        !bus->transport.wait_us || !bus->transport.spi_exchange) {
        if (bus->enabled)
            dmm_bus_stop(bus);
        return false;
    }

    GPIO_InitTypeDef cs = {
        .GPIO_Pin = GPIO_Pin_11, .GPIO_Mode = GPIO_Mode_Out_PP,
        .GPIO_Speed = GPIO_Speed_Low,
    };
    RCC_HB2PeriphClockCmd(RCC_HB2Periph_GPIOC, ENABLE);
    GPIO_SetBits(GPIOC, GPIO_Pin_11);
    GPIO_Init(GPIOC, &cs);
    bus->enabled = supervisor_analog_spi_enable(true);
    if (bus->enabled
        && bus->transport.read_reg(bus->transport.context, SELECTOR_ADDRESS, CONFIG, &config)
        && (config & READY_BIT)
        && bus->transport.read_reg(bus->transport.context, SELECTOR_ADDRESS, POLARITY, &polarity)
        && !(polarity & READY_BIT)
        && dmm_selector_recover(&bus->selector))
        return true;
    dmm_bus_stop(bus);
    return false;
}

void dmm_bus_stop(dmm_bus_t *bus)
{
    isolate(bus);
    dmm_selector_invalidate(&bus->selector);
}

bool dmm_bus_check_ready(void *context)
{
    dmm_bus_t *bus = context;
    if (refresh_ready(bus, bus->selector.target == DMM_EXPANSION))
        return true;
    dmm_bus_stop(bus);
    return false;
}

bool dmm_bus_miso_high(void *context)
{
    (void)context;
    return GPIO_ReadInputDataBit(GPIOB, GPIO_Pin_4) != 0;
}
