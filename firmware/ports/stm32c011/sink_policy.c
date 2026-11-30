#include "sink_policy.h"

enum {
    TPS_MODE_APP = 0x20505041u,
    TPS_ATTACHED_AS_SINK = 3u,
    TPS_TYPEC_1A5 = 1u,
    TPS_TYPEC_3A = 2u,
    TPS_EXPLICIT_PD = 3u,
    TPS_PP3_SHIFT = 12u,
    TPS_PP3_MASK = 7u,
    TPS_PP3_INPUT = 3u,
    MIN_CONTRACT_MA = 1500u,
};

static bool voltage_matches(uint16_t observed, uint16_t nominal)
{
    /* Covers the allowed rail tolerance and measurement error. The three
       fixed-voltage bands remain disjoint and separately protected by OVLO. */
    return 100u * observed >= 92u * nominal
        && 100u * observed <= 108u * nominal;
}

static bool snapshot_is_admissible(const sink_snapshot *sample)
{
    if (sample->mode != TPS_MODE_APP || !sample->attached_sink
        || sample->negotiating || (sample->power_status & 3u) != TPS_ATTACHED_AS_SINK
        || ((sample->power_path_status >> TPS_PP3_SHIFT) & TPS_PP3_MASK) != TPS_PP3_INPUT) {
        return false;
    }

    uint16_t current_kind = (sample->power_status >> 2) & 3u;
    if (current_kind == TPS_TYPEC_1A5 || current_kind == TPS_TYPEC_3A) {
        return voltage_matches(sample->pphv_mv, 5000u);
    }

    if (current_kind != TPS_EXPLICIT_PD || (sample->pdo >> 30) != 0u) {
        return false;
    }

    uint32_t position = sample->rdo >> 28;
    bool giveback_or_mismatch = (sample->rdo & ((1u << 27) | (1u << 26))) != 0;
    uint16_t advertised_ma = (sample->pdo & 1023u) * 10u;
    uint16_t operating_ma = ((sample->rdo >> 10) & 1023u) * 10u;
    uint16_t maximum_ma = (sample->rdo & 1023u) * 10u;
    uint16_t contract_mv = ((sample->pdo >> 10) & 1023u) * 50u;
    return position >= 1u && position <= 7u && !giveback_or_mismatch
        && operating_ma >= MIN_CONTRACT_MA && operating_ma <= maximum_ma
        && maximum_ma <= advertised_ma
        && (contract_mv == 5000u || contract_mv == 9000u || contract_mv == 15000u)
        && voltage_matches(sample->pphv_mv, contract_mv);
}

bool sink_admit(const sink_snapshot *first, const sink_snapshot *second)
{
    return ((first->power_status ^ second->power_status) & 15u) == 0u
        && first->pdo == second->pdo && first->rdo == second->rdo
        && snapshot_is_admissible(first) && snapshot_is_admissible(second);
}
