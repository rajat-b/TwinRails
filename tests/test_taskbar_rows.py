"""Fitting the bar's two rows inside the taskbar: the designed layout where
it fits, and a trimmed one, with every row drawn in full, where it doesn't.
Loads only the taskbar module, not src/ui's package __init__."""

import importlib
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

for package in ("src", "src.core", "src.ui"):
    module = types.ModuleType(package)
    module.__path__ = [str(ROOT / package.replace(".", "/"))]
    sys.modules.setdefault(package, module)

bar = importlib.import_module("src.ui.taskbar_bar")

DESIGNED = (bar._ROW_H_1X, bar._ROW_GAP_1X, bar._PAD_Y_1X, bar._BAR_HEIGHT_1X)


def layout(taskbar_h):
    bar._calibrate_rows(taskbar_h)
    canvas_h = bar.PAD_Y * 2 + bar.ROW_H * 2 + bar.ROW_GAP
    drawing_ends = bar.PAD_Y + bar.ROW_H + bar.ROW_GAP + bar._row_extent(bar.BAR_HEIGHT)
    return canvas_h, drawing_ends


def current():
    return (bar.ROW_H, bar.ROW_GAP, bar.PAD_Y, bar.BAR_HEIGHT)


class RowFitTests(unittest.TestCase):
    def tearDown(self):
        bar._calibrate_rows(None)

    def test_designed_layout_where_it_already_fits(self):
        # No taskbar found, and Windows 11 at 125% and 150%.
        for taskbar_h in (None, 60, 72):
            layout(taskbar_h)
            self.assertEqual(current(), DESIGNED, taskbar_h)

    def test_thin_taskbars_hold_both_rows_in_full(self):
        # Windows 11 at 100% (48px), Windows 10 at 100% (40px), and between.
        for taskbar_h in (40, 44, 47, 48, 50, 53, 56):
            canvas_h, drawing_ends = layout(taskbar_h)
            self.assertLessEqual(canvas_h, taskbar_h, taskbar_h)
            self.assertLessEqual(drawing_ends, canvas_h, taskbar_h)
            # Rows never overlap, and the bar only shrinks when it must.
            self.assertGreaterEqual(bar.ROW_H, bar._row_extent(bar.BAR_HEIGHT))
            self.assertGreaterEqual(bar.BAR_HEIGHT, bar._MIN_BAR_HEIGHT)

    def test_windows_11_at_100_percent_keeps_nearly_the_whole_bar(self):
        layout(48)
        self.assertEqual(bar.BAR_HEIGHT, bar._BAR_HEIGHT_1X - 1)

    def test_idempotent(self):
        layout(40)
        layout(None)
        self.assertEqual(current(), DESIGNED)


models = importlib.import_module("src.core.models")
RESET = datetime(2026, 12, 6, 11, 0, tzinfo=timezone.utc)


def weekly(key, label, resets_at=RESET):
    return models.UsageWindow(key=key, label=label, provider_id="claude",
                              utilization=40.0, resets_at=resets_at, window_hours=168)


ALL = weekly("claude_seven_day", "Weekly · All Models")
FABLE = weekly("limits_weekly_scoped_fable_29f7fd73", "Weekly · Fable")
OPUS = weekly("limits_weekly_scoped_opus_1234", "Weekly · Opus")


class WeeklyPairTests(unittest.TestCase):
    """Fable drawn inside the all-models weekly row."""

    def pair(self, primary=ALL, metrics=(ALL, OPUS, FABLE), shown=("claude_seven_day",), enabled=True):
        return bar.find_weekly_pair(primary, list(metrics), set(shown), enabled)

    def test_pairs_fable_with_the_all_models_weekly_row(self):
        self.assertIs(self.pair(), FABLE)
        legacy = weekly("seven_day", "Weekly · All Models")
        self.assertIs(self.pair(primary=legacy), FABLE)

    def test_setting_off_gives_the_plain_row(self):
        self.assertIsNone(self.pair(enabled=False))

    def test_only_the_all_models_weekly_row_is_paired(self):
        five_hour = models.UsageWindow(key="claude_five_hour", provider_id="claude")
        self.assertIsNone(self.pair(primary=five_hour))
        self.assertIsNone(self.pair(primary=OPUS))

    def test_no_fable_window_means_no_pair(self):
        self.assertIsNone(self.pair(metrics=(ALL, OPUS)))

    def test_fable_already_its_own_row_is_not_drawn_twice(self):
        self.assertIsNone(self.pair(shown=("claude_seven_day", FABLE.key)))

    def test_different_reset_times_cannot_share_a_rail(self):
        late = weekly(FABLE.key, FABLE.label, RESET + timedelta(hours=3))
        self.assertIsNone(self.pair(metrics=(ALL, late)))
        close = weekly(FABLE.key, FABLE.label, RESET + timedelta(seconds=30))
        self.assertIs(self.pair(metrics=(ALL, close)), close)
        unknown = weekly(FABLE.key, FABLE.label, None)
        self.assertIsNone(self.pair(metrics=(ALL, unknown)))

    def test_renamed_fable_model_still_pairs(self):
        renamed = weekly("limits_weekly_scoped_fable_new_1", "Weekly · Fable 2")
        self.assertIs(self.pair(metrics=(ALL, renamed)), renamed)
        # A model that merely starts with the same letters does not.
        lookalike = weekly("limits_weekly_scoped_fables_1", "Weekly · Fablestone")
        self.assertIsNone(self.pair(metrics=(ALL, lookalike)))

    def test_split_bar_is_two_equal_bars_with_a_gap(self):
        self.assertEqual(bar.split_pair_bar(2, 16), ((2, 8), (10, 16)))
        # The thinnest bar the rows ever shrink to still gives two bars.
        (t0, t1), (b0, b1) = bar.split_pair_bar(0, bar._MIN_BAR_HEIGHT)
        self.assertGreaterEqual(t1 - t0, 1)
        self.assertGreaterEqual(b1 - b0, 1)
        self.assertLessEqual(t1, b0)

    def test_text_lines_stay_apart_and_inside_the_row(self):
        for spacing in (8, 11, 14):
            top, low = bar.pair_text_centres(0, 2, 16, spacing)
            self.assertGreaterEqual(low - top, spacing)
            self.assertGreaterEqual(top - spacing / 2, 0)

    def test_both_limits_running_dry_get_both_caps(self):
        self.assertEqual(bar.pair_lockout_span(0.9, 0.8), (0.8, 0.9, 0.8))
        self.assertEqual(bar.pair_lockout_span(None, 0.8), (0.8, None, 0.8))
        self.assertEqual(bar.pair_lockout_span(1.0, None), (None, None, None))



class NarrowRowTests(unittest.TestCase):
    """The row's text, cut down to narrow the bar (2026-12-03)."""

    def test_reset_shows_one_value(self):
        soon = datetime.now(timezone.utc) + timedelta(hours=3)
        five = models.UsageWindow(key="claude_five_hour", resets_at=soon, window_hours=5)
        self.assertRegex(five.taskbar_reset_label, r"^\d{1,2}:\d{2}[ap]$")
        week = models.UsageWindow(key="claude_seven_day", resets_at=soon + timedelta(days=3),
                                  window_hours=168)
        self.assertRegex(week.taskbar_reset_label, r"^[A-Z][a-z] \d{1,2}:\d{2}[ap]$")
        # The tray tooltip keeps the countdown.
        self.assertIn("(", week.compact_reset_label)

    def test_weekly_run_out_forecast_has_no_weekday(self):
        reset = datetime.now(timezone.utc) + timedelta(days=3)
        # 60% used four days into seven: dry in about 2.7 days, before the reset.
        week = models.UsageWindow(key="claude_seven_day", utilization=60.0,
                                  resets_at=reset, window_hours=168)
        self.assertTrue(week.is_pace_critical)
        self.assertRegex(week.pace_label, r"^→\d{1,2}:\d{2}[ap] \(2d \d{1,2}h\)$")

    def test_slots_fit_the_text_in_steps(self):
        self.assertEqual(bar.fit_text_slot([]), 0)
        self.assertEqual(bar.fit_text_slot([0, 0]), 0)
        self.assertEqual(bar.fit_text_slot([56, 41]), 60)
        # A few pixels of change stays inside the same step, so the bar
        # does not twitch every time a countdown ticks.
        self.assertEqual(bar.fit_text_slot([93]), bar.fit_text_slot([95]))
        self.assertGreaterEqual(bar.fit_text_slot([96]) - 96, bar.FIT_SLACK)

    def test_column_width_follows_its_slots(self):
        full = bar.row_content_width(False, 60, 100)
        self.assertEqual(full - bar.row_content_width(False, 60, 90), 10)
        self.assertEqual(full - bar.row_content_width(True, 60, 100), bar.BAR_GAP + bar.BAR_WIDTH)


if __name__ == "__main__":
    unittest.main()
