#ifndef FABBIT_CH32H417_PD_BUS_H
#define FABBIT_CH32H417_PD_BUS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct {
    void *context;
    uint32_t (*now_us)(void *);
    void (*wait_us)(void *, unsigned);
    bool (*kelvin_active)(void *);
    bool (*exchange)(void *, uint8_t address, const uint8_t *, size_t,
                     uint8_t *, size_t, unsigned timeout_us);
} pd_bus_io_t;

typedef struct {
    pd_bus_io_t io;
    uint32_t released_us;
    bool initialized;
    bool idle;
} pd_bus_t;

void pd_bus_init(pd_bus_t *, pd_bus_io_t);

/* Serialize all SYS I/O here against other users and Kelvin session entry.
 * The transport must time out and release the CH32's own I2C outputs, even
 * when the target stretches SCL. Call quiesce before the first Kelvin session
 * and to recover if an exchange cannot confirm that isolation was restored.
 * The cached predicate performs no I/O and can be used in Kelvin's ready hook. */
bool pd_bus_quiesce(pd_bus_t *);
bool pd_bus_is_idle(const pd_bus_t *);

/* One combined register read, at most eight wire bytes including address
 * phases. The private STM32 port owns TPS register writes and 4CC commands. */
bool pd_bus_exchange(pd_bus_t *, const uint8_t *write, size_t write_size,
                     uint8_t *read, size_t read_size);

#endif
