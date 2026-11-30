#include <assert.h>
#include <stdio.h>

#include "ch32h417_gpio.h"
#include "ch32h417_rcc.h"
#include "dmm_bus.h"
#include "supervisor_io.h"

static uint16_t pads[GPIOF + 1];
static unsigned clocked;

typedef struct {
    uint8_t registers[4];
    bool mezz_ready;
    bool read_fails;
    bool write_fails;
    bool transfer_fails;
    bool ready_lost_in_transfer;
    bool daughter_present;
    bool scope_pd;
    bool daughter_power_lost_in_transfer;
    bool daughter_power_lost_at_relay_settle;
    unsigned status_read_count;
    unsigned spi_count;
} Fixture;

void RCC_HB2PeriphClockCmd(unsigned mask, int enable)
{
    assert(enable == ENABLE);
    clocked |= mask;
}

void GPIO_Init(int bank, GPIO_InitTypeDef *init)
{
    assert(init->GPIO_Mode == GPIO_Mode_Out_PP);
    if (bank == GPIOC) {
        assert(clocked & RCC_HB2Periph_GPIOC);
        assert(init->GPIO_Pin == GPIO_Pin_11);
        assert(pads[GPIOC] & GPIO_Pin_11);
    } else if (bank == GPIOA) {
        assert((clocked & RCC_HB2Periph_GPIOA) && init->GPIO_Pin == (GPIO_Pin_9 | GPIO_Pin_10 | GPIO_Pin_11));
    } else if (bank == GPIOB) {
        assert((clocked & RCC_HB2Periph_GPIOB) && init->GPIO_Pin == GPIO_Pin_15);
    } else {
        assert(bank == GPIOF && (clocked & RCC_HB2Periph_GPIOF) && init->GPIO_Pin == GPIO_Pin_10);
    }
}

void GPIO_ResetBits(int bank, uint16_t mask) { pads[bank] &= (uint16_t)~mask; }
void GPIO_SetBits(int bank, uint16_t mask) { pads[bank] |= mask; }
uint8_t GPIO_ReadInputDataBit(int bank, uint16_t mask) { return (pads[bank] & mask) != 0; }

static bool read_reg(void *context, uint8_t address, uint8_t reg, uint8_t *value)
{
    Fixture *f = context;
    assert(address == 0x22 && reg < 4);
    assert(pads[GPIOC] & GPIO_Pin_11);
    if (!reg)
        f->status_read_count++;
    if (f->read_fails)
        return false;
    *value = reg ? f->registers[reg] :
        (((f->mezz_ready && (pads[GPIOA] & GPIO_Pin_10) ? 0x08 : 0)
          | (f->scope_pd ? 0x10 : 0)) ^ f->registers[2]);
    return true;
}

static bool write_reg(void *context, uint8_t address, uint8_t reg, uint8_t value)
{
    Fixture *f = context;
    assert(address == 0x22 && (reg == 1 || reg == 3));
    assert(pads[GPIOC] & GPIO_Pin_11);
    f->registers[reg] = value;
    return !f->write_fails;  /* Model writes that apply before a timeout. */
}

static bool spi_exchange(void *context, const uint8_t *tx, uint8_t *rx, size_t size)
{
    Fixture *f = context;
    assert(!(pads[GPIOC] & GPIO_Pin_11) && (pads[GPIOA] & GPIO_Pin_10));
    assert(size == 1 && *tx == 0x24);
    if (rx)
        *rx = 0x53;
    f->spi_count++;
    if (f->ready_lost_in_transfer)
        f->mezz_ready = false;
    if (f->daughter_power_lost_in_transfer)
        f->daughter_present = false;
    return !f->transfer_fails;
}

static bool daughter(void *context)
{
    assert(pads[GPIOC] & GPIO_Pin_11);
    return ((Fixture *)context)->daughter_present;
}
static void wait_us(void *context, unsigned amount)
{
    Fixture *f = context;
    assert(amount != 0);
    if (f->daughter_power_lost_at_relay_settle && amount == 1500)
        f->daughter_present = false;
}

static void assert_isolated(const dmm_bus_t *bus)
{
    assert(!(pads[GPIOA] & GPIO_Pin_10));
    assert(pads[GPIOC] & GPIO_Pin_11);
    assert(!bus->enabled && !bus->selector.recovered && !bus->selector.coil_requested);
}

int main(void)
{
    pads[GPIOE] = GPIO_Pin_11 | GPIO_Pin_7;
    supervisor_io_reset();
    Fixture f = {.registers = {0, 0xff, 0, 0xff}};
    dmm_bus_t bus;
    dmm_bus_init(&bus, (dmm_bus_transport_t){&f, read_reg, write_reg, spi_exchange, wait_us, daughter}, true);
    assert(!dmm_bus_start(&bus));  /* READY is physically low. */
    assert_isolated(&bus);
    f.mezz_ready = true;
    f.registers[2] = 0x08;
    assert(!dmm_bus_start(&bus));  /* A retained inverted pin must fail closed. */
    assert_isolated(&bus);
    f.registers[2] = 0;
    f.registers[3] = 0xf7;
    assert(!dmm_bus_start(&bus));  /* P3 misconfigured as an output. */
    assert_isolated(&bus);
    f.registers[3] = 0xff;
    pads[GPIOB] = GPIO_Pin_3;
    assert(!dmm_bus_start(&bus));  /* SCK must be idle before releasing isolation. */
    assert_isolated(&bus);
    pads[GPIOB] = 0;
    assert(dmm_bus_start(&bus));
    assert(f.registers[3] == 0xf8 && bus.selector.target == DMM_ONBOARD);
    pads[GPIOB] = GPIO_Pin_4;
    assert(dmm_bus_miso_high(&bus));
    assert(dmm_selector_select(&bus.selector, DMM_EXPANSION));
    assert(!dmm_selector_request_coil(&bus.selector, true));
    f.daughter_present = true;
    assert(dmm_selector_request_coil(&bus.selector, true));
    assert(dmm_bus_check_ready(&bus));
    f.mezz_ready = false;
    assert(bus.selector.io.ready(bus.selector.io.context));
    assert(!dmm_bus_check_ready(&bus));
    assert_isolated(&bus);
    f.mezz_ready = true;
    assert(dmm_bus_start(&bus));
    assert(dmm_selector_select(&bus.selector, DMM_EXPANSION));
    assert(dmm_selector_request_coil(&bus.selector, true));

    uint8_t tx = 0x24, rx;
    assert(dmm_selector_transfer(&bus.selector, &tx, &rx, 1) && rx == 0x53);
    f.ready_lost_in_transfer = true;
    assert(!dmm_selector_transfer(&bus.selector, &tx, &rx, 1));
    assert_isolated(&bus);
    assert(f.spi_count == 2 && !dmm_selector_transfer(&bus.selector, &tx, &rx, 1));

    f.ready_lost_in_transfer = false;
    f.mezz_ready = true;
    /* DOUT can be stuck even when the expander still reports READY. A failed
     * conversion must withdraw physical permission and release the coil. */
    for (unsigned stuck_high = 0; stuck_high <= 1; stuck_high++) {
        assert(dmm_bus_start(&bus));
        assert(dmm_selector_select(&bus.selector, DMM_EXPANSION));
        assert(dmm_selector_request_coil(&bus.selector, true));
        pads[GPIOB] = stuck_high ? GPIO_Pin_4 : 0;
        uint8_t data[4];
        unsigned ready_reads = f.status_read_count;
        assert(!dmm_selector_read_ads1220(&bus.selector, dmm_bus_miso_high, data));
        assert_isolated(&bus);
        assert(f.status_read_count == ready_reads + 1); /* No I2C before physical shutdown. */
        assert(f.spi_count == 2);
    }
    assert(dmm_bus_start(&bus));
    f.read_fails = true;
    assert(!dmm_selector_transfer(&bus.selector, &tx, &rx, 1));
    assert_isolated(&bus);
    assert(f.spi_count == 2);
    f.read_fails = false;
    assert(dmm_bus_start(&bus));
    f.write_fails = true;
    assert(!dmm_selector_select(&bus.selector, DMM_EXPANSION));
    assert_isolated(&bus);
    f.write_fails = false;
    assert(dmm_bus_start(&bus));
    f.transfer_fails = true;
    assert(!dmm_selector_transfer(&bus.selector, &tx, &rx, 1));
    assert_isolated(&bus);
    f.transfer_fails = false;

    /* A real Rev. A Scope PD signal on P4 can be high while Kelvin is off. */
    f.daughter_present = false;
    f.scope_pd = true;
    assert(dmm_bus_start(&bus));
    assert(dmm_selector_transfer(&bus.selector, &tx, &rx, 1));
    assert(dmm_selector_select(&bus.selector, DMM_EXPANSION));
    assert(!dmm_selector_request_coil(&bus.selector, true));
    assert(!dmm_selector_transfer(&bus.selector, &tx, &rx, 1));
    assert_isolated(&bus);

    assert(dmm_bus_start(&bus));
    assert(dmm_selector_select(&bus.selector, DMM_EXPANSION));
    f.daughter_present = true;
    f.scope_pd = false;
    assert(dmm_selector_request_coil(&bus.selector, true));
    assert(dmm_selector_transfer(&bus.selector, &tx, &rx, 1));
    f.daughter_power_lost_in_transfer = true;
    assert(!dmm_selector_transfer(&bus.selector, &tx, &rx, 1));
    assert(f.mezz_ready && !f.daughter_present);
    assert_isolated(&bus);
    f.daughter_power_lost_in_transfer = false;
    f.daughter_present = true;
    assert(!dmm_selector_transfer(&bus.selector, &tx, &rx, 1));
    assert(dmm_bus_start(&bus));
    assert(!bus.selector.coil_requested && bus.selector.target == DMM_ONBOARD);
    assert(dmm_selector_select(&bus.selector, DMM_EXPANSION));
    f.daughter_power_lost_at_relay_settle = true;
    assert(!dmm_selector_request_coil(&bus.selector, true));
    assert_isolated(&bus);
    f.daughter_power_lost_at_relay_settle = false;
    dmm_bus_stop(&bus);
    bus.transport.daughter_qualified = NULL;
    assert(dmm_bus_start(&bus));
    assert(dmm_selector_transfer(&bus.selector, &tx, &rx, 1));
    assert(dmm_selector_select(&bus.selector, DMM_EXPANSION));
    assert(!dmm_selector_request_coil(&bus.selector, true));
    unsigned spi_count = f.spi_count;
    assert(!dmm_selector_transfer(&bus.selector, &tx, &rx, 1));
    assert(f.spi_count == spi_count);
    assert_isolated(&bus);
    puts("PASS CH32 DMM readback, chip select, fail-off and recovery");
}
