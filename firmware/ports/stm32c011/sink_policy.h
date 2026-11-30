#ifndef FABBIT_SINK_POLICY_H
#define FABBIT_SINK_POLICY_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint32_t mode;
    uint32_t pdo;
    uint32_t rdo;
    uint16_t power_status;
    uint16_t power_path_status;
    uint16_t pphv_mv;
    bool attached_sink;
    bool negotiating;
} sink_snapshot;

bool sink_admit(const sink_snapshot *first, const sink_snapshot *second);

#endif
