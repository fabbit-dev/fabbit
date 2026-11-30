#!/usr/bin/env python3
"""Reference permission for optional USB Sink loads after the host starts.

This policy issues a software permission only. It depends on timely polling
and coherent TPS25751 APP snapshots; it does not limit pre-boot current.
"""

from dataclasses import dataclass

from sink_admission import Port, STARTUP_GATE_MIN_BUDGET_MA


@dataclass(frozen=True)
class Snapshot:
    session: int
    sampled_ms: int
    port: Port
    fixed_contract_verified: bool = False

    def budget_ma(self):
        advertisement = (self.port.status >> 2) & 3
        if advertisement == 0 or (advertisement == 3 and not self.fixed_contract_verified):
            return 0
        budget = self.port.current_budget_ma()
        return budget if STARTUP_GATE_MIN_BUDGET_MA <= budget <= 3000 else 0


@dataclass(frozen=True)
class Load:
    base_ma: int
    optional_ma: int
    reserve_ma: int

    def total_ma(self):
        values = (self.base_ma, self.optional_ma, self.reserve_ma)
        if any(type(value) is not int or value <= 0 for value in values):
            raise ValueError("Use positive upper bounds in integer milliamperes")
        return sum(values)


class Admission:
    """Require two increasing, fresh snapshots at the same budget and session."""

    def __init__(self, *, max_age_ms):
        if type(max_age_ms) is not int or max_age_ms <= 0:
            raise ValueError("A positive polling watchdog deadline is required")
        self.max_age_ms = max_age_ms
        self.latest = None
        self.previous_session = -1
        self.previous_time = -1
        self.confirmed = False

    def invalidate(self):
        self.latest = None
        self.confirmed = False

    def update(self, snapshot, now_ms):
        previous = self.latest
        self.invalidate()
        if (
            snapshot.session < self.previous_session
            or snapshot.sampled_ms <= self.previous_time
            or not self.fresh(snapshot, now_ms)
        ):
            return
        self.previous_session = snapshot.session
        self.previous_time = snapshot.sampled_ms
        budget = snapshot.budget_ma()
        if budget == 0:
            return
        self.latest = snapshot
        self.confirmed = (
            previous is not None and self.fresh(previous, now_ms)
            and previous.session == snapshot.session
            and previous.port.status & 15 == snapshot.port.status & 15
            and previous.budget_ma() == budget
        )

    def fresh(self, snapshot, now_ms):
        return 0 <= now_ms - snapshot.sampled_ms < self.max_age_ms

    def permitted(self, load, now_ms):
        total = load.total_ma()
        if self.latest is None:
            return False
        if not self.fresh(self.latest, now_ms):
            self.invalidate()
            return False
        return self.confirmed and total <= self.latest.budget_ma()


def main():
    load = Load(base_ma=400, optional_ma=600, reserve_ma=100)

    def snap(ms, rp, *, session=1, verified=False, pd_ma=None, transitioning=False):
        port = Port(True, True, True, transitioning, True, 3 | (rp << 2), pd_ma, pd_ma, 3000)
        return Snapshot(session, ms, port, verified)

    gate = Admission(max_age_ms=30)
    assert not gate.permitted(load, 0)
    for ms in (1, 2):
        gate.update(snap(ms, 0), ms)
        assert not gate.permitted(load, ms)
    gate.update(snap(3, 1), 3)
    assert not gate.permitted(load, 3)
    gate.update(snap(4, 1), 4)
    assert gate.permitted(load, 4)
    assert not gate.permitted(Load(400, 1001, 100), 4)

    # Budget loss, replay, role/negotiation changes, missed poll and new attach.
    for sample in (snap(5, 0), snap(4, 1), snap(6, 1, transitioning=True),
                   snap(7, 3, pd_ma=3000), snap(8, 3, pd_ma=500, verified=True)):
        gate.update(sample, 8)
        assert not gate.permitted(load, 8)
    for ms in (9, 10):
        gate.update(snap(ms, 3, pd_ma=1500, verified=True), ms)
    assert gate.permitted(load, 10)
    assert not gate.permitted(load, 40)
    gate.update(snap(41, 1, session=2), 41)
    assert not gate.permitted(load, 41)
    gate.update(snap(42, 1, session=2), 42)
    assert gate.permitted(load, 42)
    gate.invalidate()
    assert not gate.permitted(load, 42)
    print("USB optional-load permission scenarios passed")


if __name__ == "__main__":
    main()
