#include <assert.h>
#include <stdio.h>
#include "../ports/stm32c011/sink_policy.h"

static sink_snapshot explicit_contract(unsigned mv, unsigned advertised_ma, unsigned operating_ma)
{
    return (sink_snapshot) {
        .mode = 0x20505041u,
        .power_status = 15u,
        .power_path_status = 3u << 12,
        .pdo = ((mv / 50u) << 10) | (advertised_ma / 10u),
        .rdo = (1u << 28) | ((operating_ma / 10u) << 10) | (operating_ma / 10u),
        .pphv_mv = mv,
        .attached_sink = true,
    };
}

int main(void)
{
    sink_snapshot good = explicit_contract(15000, 2000, 1500);
    sink_snapshot other = good;
    assert(sink_admit(&good, &good));
    for (unsigned pp3 = 0; pp3 < 8; ++pp3) {
        other.power_path_status = pp3 << 12;
        assert(sink_admit(&good, &other) == (pp3 == 3));
        assert(sink_admit(&other, &good) == (pp3 == 3));
    }
    other = good;
    other.negotiating = true;
    assert(!sink_admit(&good, &other));
    other = good;
    other.attached_sink = false;
    assert(!sink_admit(&other, &good));
    other = good;
    other.mode = 0;
    assert(!sink_admit(&other, &other));
    other = good;
    other.pphv_mv = 12500;
    assert(!sink_admit(&other, &other));
    other = explicit_contract(20000, 3000, 2000);
    assert(!sink_admit(&other, &other));
    other = explicit_contract(15000, 2000, 1490);
    assert(!sink_admit(&other, &other));
    other = explicit_contract(15000, 1500, 1600);
    assert(!sink_admit(&other, &other));
    for (unsigned maximum = 0; maximum < 1024; ++maximum) {
        other = good;
        other.rdo = (other.rdo & ~1023u) | maximum;
        assert(sink_admit(&other, &other) == (maximum >= 150 && maximum <= 200));
    }
    other = good;
    other.rdo |= 1u << 26;
    assert(!sink_admit(&other, &other));
    other = good;
    other.rdo ^= 1u << 28;
    assert(!sink_admit(&other, &other));
    other = good;
    other.pdo |= 1u << 30;
    assert(!sink_admit(&other, &other));
    other = explicit_contract(15000, 2000, 1600);
    assert(!sink_admit(&good, &other));
    other = explicit_contract(5000, 2000, 1500);
    assert(sink_admit(&other, &other));
    other = explicit_contract(9000, 2000, 1500);
    assert(sink_admit(&other, &other));

    for (unsigned status = 0; status < 16; status++) {
        other.power_status = status;
        other.pdo = 0;
        other.rdo = 0;
        other.pphv_mv = 5000;
        assert(sink_admit(&other, &other) == (status == 7u || status == 11u));
    }
    other.power_status = 7u;
    other.pphv_mv = 9000u;
    assert(!sink_admit(&other, &other));
    puts("USB sink policy: all cases passed");
}
