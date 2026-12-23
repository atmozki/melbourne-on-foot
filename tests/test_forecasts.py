import tempfile
import unittest
from pathlib import Path

import pandas as pd

from app.insights import balanced_forecast, matched_week, score_history, wape
from ml.archive import daily_predictions, update_archive


def forecast(issued="2026-12-19T12:59:00Z", count=10):
    return pd.DataFrame(
        {
            "sensing_date": pd.Timestamp("2026-12-20"),
            "location_id": 7,
            "hour_of_day": range(24),
            "p50": count,
            "generated_at": issued,
        }
    )


def observations():
    return pd.DataFrame(
        {
            "sensing_date": pd.to_datetime(["2026-12-13", "2026-12-20", "2026-12-20"]),
            "daily_count": [210, 250, 999],
            "hours_reported": [24, 24, 24],
            "location_name": ["First", "First", "Other"],
            "location_id": [7, 7, 8],
        }
    )


class ArchiveTests(unittest.TestCase):
    def test_strictly_before_local_midnight(self):
        self.assertEqual(daily_predictions(forecast()).prediction.tolist(), [240])
        self.assertTrue(daily_predictions(forecast("2026-12-19T13:00:00Z")).empty)

    def test_partial_duplicate_and_missing_hours_are_excluded(self):
        frame = forecast()
        self.assertTrue(daily_predictions(frame.iloc[1:]).empty)
        frame.loc[1, "hour_of_day"] = 0
        self.assertTrue(daily_predictions(frame).empty)
        self.assertTrue(daily_predictions(forecast().assign(p50=None)).empty)

    def test_repeated_runs_use_latest_eligible_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.parquet"
            update_archive([forecast()], path)
            history = update_archive(
                [forecast("2026-12-18T10:00:00Z", 25), forecast("2026-12-20T05:00:00Z", 50), forecast()],
                path,
            )
            self.assertEqual(history.prediction.tolist(), [240])


class ComparisonTests(unittest.TestCase):
    def test_history_pairs_only_matched_sensor_days(self):
        row = daily_predictions(forecast())
        scores = score_history(row, observations())
        self.assertAlmostEqual(wape(scores, "absolute_error"), 10 / 250)
        self.assertAlmostEqual(wape(scores, "baseline_error"), 40 / 250)
        self.assertIsNone(wape(scores.iloc[0:0], "absolute_error"))
        data = observations()
        data.loc[1, "hours_reported"] = 23
        self.assertTrue(score_history(row, data).empty)

    def test_previous_week_requires_same_day_at_same_complete_sensor(self):
        data = observations()
        last = data.sensing_date.max()
        self.assertEqual(matched_week(data, last).prior.tolist(), [210])
        data.loc[0, "hours_reported"] = 23
        self.assertTrue(matched_week(data, last).empty)
        self.assertTrue(matched_week(data.iloc[1:], last).empty)

    def test_rankings_drop_partially_covered_locations(self):
        fc = forecast()
        fc["ts"] = fc.sensing_date + pd.to_timedelta(fc.hour_of_day, unit="h")
        combined = pd.concat([fc, fc.iloc[1:].assign(location_id=8)])
        self.assertEqual(balanced_forecast(combined).location_id.unique().tolist(), [7])
