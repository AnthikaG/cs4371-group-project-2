"""Task 2: Monthly neighbourhood incident outlook."""

import calendar
import json
from pathlib import Path

import pandas as pd

from src.common.parquet import read_parquet
from src.common.llm import chat, check_numbers, MAIN_MODEL

ROOT = Path(__file__).resolve().parents[1]
OUTPUTS = ROOT / "outputs"
DATA_FILE = OUTPUTS / "neighbourhood_month.parquet"

SYSTEM_PROMPT = """
You are SafeStay, a responsible Seattle travel assistant.

Write a concise summary of the supplied historical data.

Rules:
- Write three short paragraphs, one for each group.
- In each paragraph, name two neighbourhoods from that group and copy
  each one's avg_incidents as an exact number of reported incidents.
- For the seasonal group, also copy each named neighbourhood's seasonal_ratio.
- Use the form "NAME averaged X reported incidents" to tie each value to its row.
- Leave overall averages and city share in the table. Do not calculate ranges,
  totals or percentages, round numbers, or introduce any new numbers.
- Do not use tables or numbered lists.
- Do not predict future incidents.
- Do not make assumptions about population or traffic.
- Refer only to reported incidents, not dangerous or safe areas.
- End by explaining that reported incidents do not directly measure visitor risk.
""".strip()


def normalize_month(month):
    """Accept a month number, full name or abbreviation."""

    if isinstance(month, str):
        month = month.strip().lower()

        if month.isdigit():
            month = int(month)
        else:
            names = {
                name.lower(): i
                for i, name in enumerate(calendar.month_name)
                if name
            }
            names.update({
                name.lower(): i
                for i, name in enumerate(calendar.month_abbr)
                if name
            })

            if month not in names:
                raise ValueError("Invalid month")

            month = names[month]

    if not isinstance(month, int) or not 1 <= month <= 12:
        raise ValueError("Month must be between 1 and 12")

    return month


def monthly_table(month):
    """Calculate the selected-month metrics for every neighbourhood."""

    month = normalize_month(month)
    df = read_parquet(DATA_FILE)

    df = df[df["year"].between(2022, 2024)]

    selected = df[df["month"] == month]

    monthly = (
        selected.groupby("neighbourhood", as_index=False)
        .agg(
            avg_incidents=("total", "mean"),
            avg_persons=("persons", "mean"),
            avg_property=("property", "mean"),
            avg_other=("other", "mean")
        )
    )

    overall = (
        df.groupby("neighbourhood", as_index=False)
        .agg(overall_avg=("total", "mean"))
    )

    result = monthly.merge(
        overall,
        on="neighbourhood",
        how="left"
    )

    city_total = result["avg_incidents"].sum()

    result["city_share_pct"] = (
        result["avg_incidents"] / city_total * 100
        if city_total > 0 else 0.0
    )

    denominator = result["overall_avg"].where(
        result["overall_avg"] > 0
    )

    result["seasonal_ratio"] = (
        result["avg_incidents"] / denominator
    )

    result["month"] = calendar.month_name[month]

    return result


def outlook(month):
    """Return the three ranked lists for a chosen month."""

    table = monthly_table(month)

    most = table.sort_values(
        ["avg_incidents", "neighbourhood"],
        ascending=[False, True]
    ).head(5).copy()

    seasonal = table.dropna(
        subset=["seasonal_ratio"]
    ).sort_values(
        ["seasonal_ratio", "neighbourhood"],
        ascending=[False, True]
    ).head(5).copy()

    fewest = table.sort_values(
        ["avg_incidents", "neighbourhood"],
        ascending=[True, True]
    ).head(5).copy()

    most["group"] = "Most reported incidents"
    seasonal["group"] = "Largest seasonal increase"
    fewest["group"] = "Fewest reported incidents"

    result = pd.concat(
        [most, seasonal, fewest],
        ignore_index=True
    )

    return result.round(2)


def generate_summary(rows):
    """Generate a grounded summary and validate its numbers."""

    source = rows[[
        "neighbourhood", "month", "group", "avg_incidents", "seasonal_ratio",
    ]].to_json(orient="records")

    user_prompt = (
        "Explain the following historical Seattle "
        "neighbourhood incident outlook. Describe the "
        "three groups and seasonal patterns. "
        "Use only the supplied facts and numbers.\n\n"
        + source
    )

    for attempt in range(2):
        try:
            prompt = user_prompt

            if attempt == 1:
                prompt += (
                    "\nPrevious answer failed numerical validation. "
                    "Use only numbers appearing exactly in the data."
                )

            summary = chat(
                SYSTEM_PROMPT,
                prompt,
                MAIN_MODEL
            )

            if check_numbers(summary, source, require_numbers=True):
                return summary, True

        except (RuntimeError, OSError):
            break

    return (
        "The LLM summary could not be generated or validated. "
        "Refer to the verified data table instead.",
        False
    )


def save_outlook(month):
    """Save the required Task 2 CSV and Markdown files."""

    month = normalize_month(month)
    month_name = calendar.month_name[month].lower()

    rows = outlook(month)
    summary, passed = generate_summary(rows)
    summary = "\n".join(line.rstrip() for line in summary.strip().splitlines())

    OUTPUTS.mkdir(parents=True, exist_ok=True)

    csv_path = OUTPUTS / f"t2_outlook_{month_name}.csv"
    md_path = OUTPUTS / f"t2_summary_{month_name}.md"

    rows.to_csv(csv_path, index=False)

    md_path.write_text(
        f"# Seattle: {calendar.month_name[month]} Outlook\n\n"
        "Source: Seattle police incident data, 2022–2024.\n\n"
        f"LLM number validation: {'PASS' if passed else 'FAIL'}\n\n"
        f"{summary}\n\n"
        "Reported incidents are historical counts and do "
        "not directly measure personal safety or visitor risk.\n"
    )

    print(f"\nMonth: {calendar.month_name[month]}")
    print(rows.to_string(index=False))
    print("\nNumber validation:", "PASS" if passed else "FAIL")
    print("\nLLM summary:\n", summary)
    print("\nSaved:", csv_path.name)
    print("Saved:", md_path.name)

    return rows


if __name__ == "__main__":
    import sys

    months = sys.argv[1:] or ["July", "December"]

    for month in months:
        save_outlook(month)
