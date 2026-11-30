#!/usr/bin/env python3
"""Reference admission policy for a separately powered TPS25751D host."""

from dataclasses import dataclass
from itertools import product


@dataclass(frozen=True)
class Port:
    app: bool
    attached_as_sink: bool
    active_sink_path: bool
    transitioning: bool
    bus_valid: bool
    status: int
    fixed_pd_operating_ma: int | None = None
    fixed_pd_maximum_ma: int | None = None
    fixed_pd_advertised_ma: int | None = None

    def current_budget_ma(self):
        """Use current from a coherent, fresh APP snapshot."""
        if not (
            self.app and self.attached_as_sink and self.active_sink_path
            and self.bus_valid and not self.transitioning
            and self.status & 0b11 == 0b11
        ):
            return 0

        advertisement = (self.status >> 2) & 0b11
        if advertisement == 0b11:
            operating = self.fixed_pd_operating_ma or 0
            maximum = self.fixed_pd_maximum_ma or 0
            advertised = self.fixed_pd_advertised_ma or 0
            return operating if 0 < operating <= maximum <= advertised else 0
        return (100, 1500, 3000)[advertisement]


BOOT_ISLAND_TARGET_MA = 25
STARTUP_GATE_MIN_BUDGET_MA = 1500
BQ_STARTUP_BOUND_MA = 492
EFUSE_IDLE_RESERVE_MA = 1
OTHER_RESERVE_MA = 25
RAMP_CAPACITANCE_TARGET_UF = 100
RAMP_SLEW_TARGET_V_PER_MS = 1.0


def main():
    estimated_peak_ma = (
        BOOT_ISLAND_TARGET_MA + BQ_STARTUP_BOUND_MA + EFUSE_IDLE_RESERVE_MA
        + OTHER_RESERVE_MA + RAMP_CAPACITANCE_TARGET_UF * RAMP_SLEW_TARGET_V_PER_MS
    )
    assert BOOT_ISLAND_TARGET_MA < 100
    assert estimated_peak_ma < STARTUP_GATE_MIN_BUDGET_MA

    cases = 0
    for app, attached, path, transition, bus, lower, advertise, pd_ma in product(
        (False, True), (False, True), (False, True), (False, True), (False, True),
        range(4), range(4), (None, 100, 500, 1490, 1500, 3000),
    ):
        port = Port(app, attached, path, transition, bus, lower | (advertise << 2), pd_ma, pd_ma, 3000)
        allowed = port.current_budget_ma() >= STARTUP_GATE_MIN_BUDGET_MA
        expected = (
            app and attached and path and not transition and bus and lower == 3
            and (advertise in (1, 2) or (advertise == 3 and pd_ma in (1500, 3000)))
        )
        assert allowed == expected, port
        cases += 1

    contract_cases = 0
    for operating, maximum, advertised in product(
        (0, 1490, 1500, 2000, 3010), range(0, 10231, 10), (1490, 1500, 2000, 3000)
    ):
        port = Port(True, True, True, False, True, 15, operating, maximum, advertised)
        admitted = port.current_budget_ma() >= STARTUP_GATE_MIN_BUDGET_MA
        assert admitted == (1500 <= operating <= maximum <= advertised)
        contract_cases += 1

    print(f"{cases} admission snapshots checked")
    print(f"{contract_cases} explicit current-field combinations checked")
    print(f"VBUS boot island target: {BOOT_ISLAND_TARGET_MA} mA")
    print(f"Estimated inrush with design targets: {estimated_peak_ma:.0f} mA")
    print(f"Minimum source budget to enable high-current branch: {STARTUP_GATE_MIN_BUDGET_MA} mA")


if __name__ == "__main__":
    main()
