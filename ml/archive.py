"""Keep daily predictions that were actually issued before a Melbourne day began.

Run python -m ml.archive once in a full Git clone to include historic releases.
Weekly runs only need the archive already committed in data/marts.
"""

import subprocess
from io import BytesIO
from pathlib import Path

import pandas as pd

from pipeline.config import MARTS_DIR, PROJECT_ROOT

KEY = ["sensing_date", "location_id"]
ARCHIVE = MARTS_DIR / "mart_forecast_history.parquet"
CURRENT = MARTS_DIR / "mart_forecast.parquet"


def daily_predictions(frame: pd.DataFrame) -> pd.DataFrame:
    """Only score a full local day with a prediction for each of its 24 hours."""
    fc = frame[KEY + ["generated_at", "hour_of_day", "p50"]].copy()
    fc["sensing_date"] = pd.to_datetime(fc["sensing_date"])
    fc["generated_at"] = pd.to_datetime(fc["generated_at"], utc=True)
    issued = fc["generated_at"].dt.tz_convert("Australia/Melbourne").dt.tz_localize(None)
    fc = fc[issued < fc["sensing_date"]]
    grouped = fc.groupby(KEY + ["generated_at"], as_index=False, observed=True).agg(
        prediction=("p50", "sum"),
        valid=("p50", "count"),
        rows=("p50", "size"),
        hours=("hour_of_day", "nunique"),
        start=("hour_of_day", "min"),
        end=("hour_of_day", "max"),
    )
    return grouped.query("valid == rows == hours == 24 and start == 0 and end == 23")[
        KEY + ["generated_at", "prediction"]
    ]


def update_archive(releases, path: Path = ARCHIVE) -> pd.DataFrame:
    parts = [pd.read_parquet(path)] if path.exists() else []
    parts.extend(daily_predictions(release) for release in releases)
    history = pd.concat(parts, ignore_index=True)
    # A rerun may cover the same dates. Keep the most recent eligible release.
    history = (
        history.sort_values("generated_at")
        .drop_duplicates(KEY, keep="last")
        .sort_values(KEY)
        .reset_index(drop=True)
    )
    history.to_parquet(path, index=False, compression="zstd")
    return history


def from_git():
    relative = CURRENT.relative_to(PROJECT_ROOT).as_posix()

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=PROJECT_ROOT)

    revisions = git("log", "--format=%H", "--diff-filter=AM", "--", relative)
    for commit in revisions.decode().splitlines():
        yield pd.read_parquet(BytesIO(git("show", f"{commit}:{relative}")))


if __name__ == "__main__":
    print(f"Archived {len(update_archive(from_git())):,} complete location-days.")
