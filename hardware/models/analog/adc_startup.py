"""Screen the evidence required to publish a Scope record after ADC startup."""

from itertools import permutations, product


STARTUP = (
    "rails_settled",
    "reset_released",
    "pd_asserted",
    "mode_configured_during_pd",
    "pd_released",
    "lvds_verified",
)
FAULTS = ("rails_lost", "reset_reasserted", "hardware_pd_reasserted",
          "clock_lost", "spi_failed", "lvds_lost")


def capture_ready(events, power_epoch):
    """Require fresh, ordered evidence, including any retained fault event."""
    return tuple(events) == tuple((power_epoch, event) for event in STARTUP)


def frame_can_commit(frame_epoch, live_epoch, now, release_at, fault_latched):
    """Release a buffered frame only after the fault observation window."""
    return frame_epoch == live_epoch and now >= release_at and not fault_latched


def frame_release_screen():
    """Check a delayed commit driven by an independent time base."""
    sample_tick = 16
    for guard_ticks, fault_phase in product(range(1, 17), range(-2, 3)):
        fault_tick = sample_tick + fault_phase
        for detection_delay in range(guard_ticks + 2):
            observed_tick = fault_tick + detection_delay
            commit_tick = sample_tick + guard_ticks
            # The retained fault wins when detection and commit share a tick.
            published = frame_can_commit(7, 7, commit_tick, commit_tick,
                                         fault_latched=observed_tick <= commit_tick)
            if fault_phase <= 0 and detection_delay <= guard_ticks:
                assert not published
            if observed_tick == commit_tick:
                assert not published
            if fault_phase == 0 and detection_delay == guard_ticks + 1:
                assert published  # A guard shorter than detection is insufficient.
    assert frame_can_commit(7, 7, 20, 20, False)
    assert not frame_can_commit(7, 8, 20, 20, False)
    assert not frame_can_commit(7, 7, 19, 20, False)
    assert not frame_can_commit(7, 7, 20, 20, True)
    return {
        "fault_guard_tick_cases": 5 * sum(range(3, 19)),
        "same_tick_fault_preempts_commit": True,
        "guard_must_cover_worst_case_fault_visibility": True,
    }


def screen(powerdown=None):
    generation = 7
    reference = tuple((generation, event) for event in STARTUP)
    accepted = 0
    reorder_cases = 0
    for order in permutations(reference):
        ready = capture_ready(order, generation)
        assert ready == (order == reference)
        accepted += ready
        reorder_cases += 1
    assert accepted == 1

    rejected = 0
    for index, mutation in product(range(len(reference)), ("missing", "duplicate", "stale")):
        before, after = reference[:index], reference[index + 1:]
        event = reference[index]
        if mutation == "missing":
            changed = before + after
        elif mutation == "duplicate":
            changed = before + (event, event) + after
        else:
            changed = before + ((generation - 1, event[1]),) + after
        assert not capture_ready(changed, generation)
        rejected += 1

    assert not capture_ready(reference, generation + 1)
    assert not capture_ready(reference[:-1], generation)
    retained_faults = 0
    for index, fault in product(range(1, len(reference) + 1), FAULTS):
        failed = reference[:index] + ((generation, fault),) + reference[index:]
        assert not capture_ready(failed, generation)
        assert not capture_ready(failed + reference, generation)
        retained_faults += 1
    result = {
        "evidence_order": STARTUP,
        "orderings_checked": reorder_cases,
        "orderings_accepted": accepted,
        "missing_duplicate_or_stale_evidence_rejected": rejected,
        "new_epoch_rejects_prior_evidence": True,
        "retained_faults_rejected_even_after_replaying_sequence": retained_faults,
        "requires_independent_fault_retention_and_fresh_epoch": True,
        "frame_release": frame_release_screen(),
        "status": "CONDITIONAL_MODEL",
    }
    if powerdown and powerdown.get("local_status_expander"):
        expander = powerdown["local_status_expander"]
        translated = expander.get("adc_pins_observable_via_level_translator", False)
        reset_readback = translated or expander["spi_reset_directly_observable"]
        pd_readback = translated or expander["powerdown_directly_observable"]
        result["native_startup_observation"] = {
            "reset_hold_command": powerdown["spi_reset_hold_control"],
            "resetn_pin_readback": reset_readback,
            "hardware_pd_pin_readback": pd_readback,
            "both_adc_pins_observable_before_spi": reset_readback and pd_readback,
        }
        if not reset_readback and not pd_readback:
            # A write acknowledgement confirms the expander transaction. A
            # local supervisor can still assert PD and hold RESETN low.
            states = (
                {"hold_command_readback": False, "i2c_ack": True,
                 "hardware_pd": False, "resetn": True},
                {"hold_command_readback": False, "i2c_ack": True,
                 "hardware_pd": True, "resetn": False},
            )
            projection = ("hold_command_readback", "i2c_ack")
            assert tuple(states[0][k] for k in projection) == tuple(states[1][k] for k in projection)
            result["native_startup_observation"]["indistinguishable_before_spi"] = states
    return result
