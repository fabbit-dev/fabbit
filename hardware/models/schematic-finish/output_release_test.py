import tempfile
import unittest
from pathlib import Path

from output_release import measure, read_rows


class OutputReleaseTest(unittest.TestCase):
    options = dict(event_threshold_v=1.0, event_error_v=0.1, event_edge="rising",
                   off_current_a=0.05, current_error_a=0.01, time_error_s=0.0001,
                   post_s=0.002, max_gap_s=0.0011)

    def calculate(self, event, current, **overrides):
        rows = [(i / 1000, volts, amps) for i, (volts, amps) in
                enumerate(zip(event, current, strict=True))]
        return measure(rows, **(self.options | overrides))

    def test_uncertain_edge_and_current_rebound(self):
        event = [0, 0, 0.95, 2, 0, 2, 2, 2, 2, 2]
        current = [-0.2, -0.2, -0.2, 0, 0, -0.05, 0, 0, 0, 0]
        result = self.calculate(event, current)
        self.assertAlmostEqual(result["event_earliest_s"], 0.0009)
        self.assertAlmostEqual(result["current_off_latest_s"], 0.0061)
        self.assertAlmostEqual(result["release_delay_upper_s"], 0.0052)
        self.assertAlmostEqual(result["verified_post_window_s"], 0.0028)

    def test_late_rebound_invalidates_previous_post_window(self):
        with self.assertRaisesRegex(ValueError, "complete post-window"):
            self.calculate([0, 2, 2, 2, 2, 2, 2], [0.3, 0, 0, 0, 0, 0.1, 0])

    def test_clock_uncertainty_shortens_post_window(self):
        with self.assertRaisesRegex(ValueError, "complete post-window"):
            self.calculate([0, 2, 2, 2], [0.3, 0, 0, 0])

    def test_falling_edge(self):
        result = self.calculate([2, 0, 0, 0, 0], [0.3, 0, 0, 0, 0], event_edge="falling")
        self.assertAlmostEqual(result["release_delay_upper_s"], 0.0012)

    def test_truncated_during_release(self):
        with self.assertRaisesRegex(ValueError, "capture ends with current"):
            self.calculate([0, 2, 2], [0.3, 0.2, 0.05])

    def test_incomplete_event(self):
        with self.assertRaisesRegex(ValueError, "completed physical event"):
            self.calculate([0, 2, 0], [0.3, 0, 0])

    def test_no_pre_event_load(self):
        with self.assertRaisesRegex(ValueError, "actual current"):
            self.calculate([0, 2, 2], [0.05, 0, 0])

    def test_release_precedes_event(self):
        with self.assertRaisesRegex(ValueError, "predates"):
            self.calculate([0, 0, 0, 2, 2, 2, 2], [0.3, 0, 0, 0, 0, 0, 0])

    def test_off_at_last_inactive_event_sample(self):
        # The current has already disappeared when the event is definitely
        # inactive. Timestamp uncertainty cannot make this a valid shutdown.
        with self.assertRaisesRegex(ValueError, "predates"):
            self.calculate([0, 0, 2, 2, 2, 2, 2], [0.3, 0, 0, 0, 0, 0, 0])

    def test_missing_sample(self):
        with self.assertRaisesRegex(ValueError, "maximum sample gap"):
            self.calculate([0, 2, 2], [0.3, 0, 0], max_gap_s=0.0009)

    def test_gen_en_cannot_supply_current_column(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "capture.csv"
            path.write_text("time_s,event_v,GEN_EN\n0,2,1\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "current_a"):
                read_rows(path)


if __name__ == "__main__":
    unittest.main()
