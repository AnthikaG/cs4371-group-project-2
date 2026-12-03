"""Category and offence counts from the cleaned Seattle incident data."""

import re
from functools import lru_cache
from pathlib import Path

import pandas as pd

from src.common.geo import neighbourhood_names
from src.common.parquet import read_parquet


OFFENCE_FILE = Path(__file__).resolve().parents[1] / "outputs" / "incident_offences.parquet"
NEIGHBOURHOOD_FILE = OFFENCE_FILE.with_name("neighbourhood_month.parquet")
COUNT = "reported_incidents"
CATEGORIES = {
    "persons": "Crimes against persons",
    "property": "Crimes against property",
    "other": "Other reports",
}


def _location_words(text):
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


@lru_cache(maxsize=1)
def _neighbourhood_keys():
    return {f" {_location_words(name)} ": name for name in neighbourhood_names()}


def neighbourhoods_mentioned(text):
    """Find full neighbourhood names in a message, ignoring case and punctuation."""
    words = f" {_location_words(text)} "
    return [name for key, name in _neighbourhood_keys().items() if key in words]


@lru_cache(maxsize=1)
def _offence_counts(version):
    return read_parquet(OFFENCE_FILE)


def _counts():
    part = OFFENCE_FILE / "part-00000.parquet"
    return _offence_counts(part.stat().st_mtime_ns)


def incident_breakdown(neighbourhood=None, month=None, year=None):
    """Return report totals for each category and every offence in the selected scope."""
    rows = _counts()
    if neighbourhood is not None:
        rows = rows[rows["neighbourhood"].eq(neighbourhood)]
    if month is not None:
        rows = rows[rows["month"].eq(month)]
    if year is not None:
        rows = rows[rows["year"].eq(year)]

    totals = rows.groupby("category")[COUNT].sum().reindex(CATEGORIES, fill_value=0)
    categories = pd.DataFrame({
        "category": list(CATEGORIES.values()),
        COUNT: totals.to_numpy(),
    })
    offences = rows.groupby(["category", "offence"], as_index=False)[COUNT].sum()
    offences["category"] = pd.Categorical(offences["category"], categories=list(CATEGORIES), ordered=True)
    offences = offences.sort_values(["category", COUNT, "offence"], ascending=[True, False, True])
    offences["category"] = offences["category"].map(CATEGORIES)
    return categories, offences


def neighbourhood_incident_totals(month=None, year=None):
    """Rank police reporting areas by the total recorded in the selected period."""
    rows = read_parquet(NEIGHBOURHOOD_FILE)
    if month is not None:
        rows = rows[rows["month"].eq(month)]
    if year is not None:
        rows = rows[rows["year"].eq(year)]

    return (
        rows.groupby("neighbourhood", as_index=False)[["total", *CATEGORIES]].sum()
        .sort_values(["total", "neighbourhood"])
        .rename(columns={"total": COUNT, **CATEGORIES})
        .reset_index(drop=True)
    )


def common_offences_by_neighbourhood(month):
    """Name the most commonly recorded offence types for the monthly outlook."""
    rows = _counts()
    totals = (
        rows[rows["month"].eq(month)]
        .groupby(["neighbourhood", "offence"], as_index=False)[COUNT].sum()
        .sort_values(["neighbourhood", COUNT, "offence"], ascending=[True, False, True])
    )
    return totals.groupby("neighbourhood").head(3).groupby("neighbourhood")["offence"].agg("; ".join)
