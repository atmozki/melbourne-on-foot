"""Calendar-aligned comparisons for the public dashboard."""

import pandas as pd

KEY = ["sensing_date", "location_id"]
WEEK = pd.Timedelta(days=7)


def matched_week(daily, end):
    """Match the same sensor and weekday with full coverage on both dates."""
    complete = daily.loc[daily.hours_reported == 24, KEY + ["location_name", "daily_count"]]
    recent = complete[(complete.sensing_date > end - WEEK) & (complete.sensing_date <= end)]
    previous = complete[KEY + ["daily_count"]].rename(columns={"daily_count": "prior"})
    previous["sensing_date"] = previous.sensing_date + WEEK
    return recent.merge(previous, on=KEY, validate="1:1")


def score_history(history, daily):
    """Evaluate sums of hourly medians against complete daily counts only."""
    actual = daily.loc[daily.hours_reported == 24, KEY + ["daily_count", "location_name"]]
    prior = actual[KEY + ["daily_count"]].rename(columns={"daily_count": "prior"})
    prior["sensing_date"] = prior.sensing_date + WEEK
    scores = history.merge(actual, on=KEY, validate="1:1").merge(prior, on=KEY, how="left", validate="1:1")
    scores["absolute_error"] = (scores.prediction - scores.daily_count).abs()
    scores["baseline_error"] = (scores.prior - scores.daily_count).abs()
    return scores


def wape(scores, errors):
    total = scores.daily_count.sum()
    return scores[errors].sum() / total if total else None


def balanced_forecast(frame):
    """Use the same set of full-day locations for each day in a ranking."""
    if frame.empty:
        return frame
    hours = frame.groupby("location_id").ts.transform("nunique")
    return frame[hours == 24 * frame.sensing_date.nunique()]
