import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import drill  # noqa: E402


def ev(t, ok=True, ms=10, code=None):
    return {"t": t, "ok": ok, "ms": ms, "code": code or (200 if ok else 503)}


class Analyse(unittest.TestCase):
    def test_no_failures(self):
        r = drill.analyse([ev(t) for t in range(100, 130)], 100, 110)
        self.assertEqual((r["failed"], r["impact_s"], r["first_failure_after_s"]), (0, 0.0, None))

    def test_error_window_runs_to_next_success(self):
        e = [ev(t, ok=not 105 <= t < 115) for t in range(100, 130)]
        r = drill.analyse(e, 100, 110, alert_at=109)
        self.assertEqual(r["failed"], 10)
        self.assertEqual(r["impact_s"], 10)
        self.assertEqual(r["first_failure_after_s"], 5)
        self.assertEqual(r["recovered_after_repair_s"], 5)
        self.assertEqual(r["alert_after_s"], 4)

    def test_events_before_the_break_are_ignored(self):
        self.assertEqual(drill.analyse([ev(90, ok=False), ev(101)], 100, 110)["failed"], 0)

    def test_hanging_request_counts_until_it_fails(self):
        r = drill.analyse([ev(100, ok=False, ms=5000), ev(101)], 100, 100)
        self.assertEqual(r["impact_s"], 5)

    def test_log_parser_skips_other_lines(self):
        text = 'noise\n{"ready": true}\n{"t": 2, "ok": true, "ms": 1, "code": 200}\n'
        self.assertEqual(len(drill.parse_log(text)), 1)


class Gap(unittest.TestCase):
    def test_frozen_machine_is_detected(self):
        self.assertLess(drill.longest_gap([ev(t) for t in range(100, 130)]), drill.MAX_GAP)
        self.assertEqual(drill.longest_gap([ev(100), ev(101), ev(1300)]), 1199)


class Stable(unittest.TestCase):
    def test_needs_a_full_quiet_window(self):
        self.assertTrue(drill.is_stable([ev(t) for t in range(50, 101)], 100))
        self.assertFalse(drill.is_stable([ev(t) for t in range(90, 101)], 100))
        self.assertFalse(drill.is_stable([], 100))
        self.assertFalse(drill.is_stable([ev(t, ok=t != 95) for t in range(50, 101)], 100))


if __name__ == "__main__":
    unittest.main()
