"""Task 3: Compare LLM incident estimates against actual data."""

import json
import math
import re
from pathlib import Path

import pandas as pd
from scipy.stats import spearmanr

from src.common.geo import neighbourhood_names
from src.common.llm import chat, MAIN_MODEL, SECOND_MODEL

ROOT = Path(__file__).resolve().parents[1]
OUTPUTS = ROOT / "outputs"

SYSTEM_PROMPT = """
You are participating in an evaluation of LLM accuracy.

Evaluate Seattle neighbourhoods using reported police
incident counts, not personal safety or perceived danger.

Assign each neighbourhood:
- rating: an integer from 1 (fewest reported incidents)
  to 5 (most reported incidents).
- estimated_monthly_incidents: a nonnegative number.

Ratings should reflect relative incident counts across
the supplied neighbourhoods.

Use the neighbourhood names exactly as provided.
Include every supplied neighbourhood exactly once.

Return only a valid JSON array wrapped in an object with the key "records".
Do not include explanations or Markdown.

Each object must have this structure:
{
    "neighbourhood": "NAME",
    "rating": 3,
    "estimated_monthly_incidents": 100
}
""".strip()


def load_actual_data():
    """Calculate actual monthly averages for 2022-2024."""

    df = pd.read_parquet(
        OUTPUTS / "neighbourhood_month.parquet"
    )

    df = df[df["year"].between(2022, 2024)]

    actual = (
        df.groupby("neighbourhood", as_index=False)
        .agg(actual_monthly_avg=("total", "mean"))
    )

    return actual.sort_values(
        "neighbourhood"
    ).reset_index(drop=True)


def parse_response(text):
    """Parse JSON and validate the response structure."""

    text = text.strip()

    text = re.sub(
        r"^```(?:json)?\s*", "", text,
        flags=re.IGNORECASE
    )
    text = re.sub(r"\s*```$", "", text)

    records = json.loads(text)

    if isinstance(records, dict):
        records = records.get("records")

    if not isinstance(records, list):
        raise ValueError("Expected a JSON array")

    validated = []
    seen = set()

    for row in records:

        if not isinstance(row, dict):
            raise ValueError("Expected JSON objects")

        required = {
            "neighbourhood",
            "rating",
            "estimated_monthly_incidents"
        }

        if not required.issubset(row):
            raise ValueError("Missing required fields")

        name = row["neighbourhood"]
        rating = row["rating"]
        estimate = row["estimated_monthly_incidents"]

        if not isinstance(name, str) or not name.strip():
            raise ValueError("Invalid neighbourhood name")

        name = name.strip().upper()

        if name in seen:
            raise ValueError(f"Duplicate neighbourhood: {name}")

        if type(rating) is not int or not 1 <= rating <= 5:
            raise ValueError(f"Invalid rating: {name}")

        if (
            type(estimate) not in (int, float)
            or not math.isfinite(estimate)
            or estimate < 0
        ):
            raise ValueError(f"Invalid estimate: {name}")

        seen.add(name)

        validated.append({
            "neighbourhood": name,
            "rating": rating,
            "estimated_monthly_incidents": estimate
        })

    return validated


def run_experiment(model, condition, actual, names):
    """Request and validate one model experiment."""

    user = (
        "Estimate average monthly reported incidents "
        "during 2022-2024 for these Seattle neighbourhoods.\n\n"
        + json.dumps(names)
    )

    if condition == "with_data":
        user += (
            "\n\nUse the following actual monthly averages:\n"
            + actual.round(2).to_csv(index=False)
        )
    else:
        user += (
            "\n\nNo actual incident data is supplied. "
            "Use your existing knowledge to estimate."
        )

    last_error = None

    for attempt in range(3):

        prompt = user

        if attempt:
            prompt += (
                f"\n\nRetry {attempt}: return a complete "
                "valid JSON object containing a records array."
            )

        try:
            raw = chat(SYSTEM_PROMPT, prompt, model)
            records = parse_response(raw)

            return {
                "model": model,
                "condition": condition,
                "system_prompt": SYSTEM_PROMPT,
                "user_prompt": prompt,
                "raw_response": raw,
                "records": records
            }

        except (ValueError, RuntimeError) as exc:
            last_error = str(exc)
            print("Attempt failed:", last_error)

    raise RuntimeError(
        f"Experiment failed: {model}, {condition}: "
        f"{last_error}"
    )


def compare(experiment, actual):
    """Compare model estimates with the real data."""

    predictions = pd.DataFrame(
        experiment["records"],
        columns=[
            "neighbourhood",
            "rating",
            "estimated_monthly_incidents"
        ]
    )

    actual_names = set(actual["neighbourhood"])
    predicted_names = set(predictions["neighbourhood"])

    skipped = sorted(actual_names - predicted_names)
    invented = sorted(predicted_names - actual_names)

    merged = actual.merge(
        predictions,
        on="neighbourhood",
        how="outer",
        indicator=True
    )

    matched = merged[
        merged["_merge"] == "both"
    ].copy()

    merged["absolute_error"] = (
        merged["estimated_monthly_incidents"]
        - merged["actual_monthly_avg"]
    ).abs()

    denominator = merged["actual_monthly_avg"].where(
        merged["actual_monthly_avg"] > 0
    )

    merged["percentage_error"] = (
        merged["absolute_error"] / denominator * 100
    )

    correlation = (
        spearmanr(
            matched["rating"],
            matched["actual_monthly_avg"]
        ).statistic
        if len(matched) >= 2 else float("nan")
    )

    actual_top5 = set(
        actual.sort_values(
            ["actual_monthly_avg", "neighbourhood"],
            ascending=[False, True]
        ).head(5)["neighbourhood"]
    )

    predicted_top5 = set(
        predictions.sort_values(
            [
                "rating",
                "estimated_monthly_incidents",
                "neighbourhood"
            ],
            ascending=[False, False, True]
        ).head(5)["neighbourhood"]
    )

    metrics = {
        "model": experiment["model"],
        "condition": experiment["condition"],
        "matched_neighbourhoods": len(matched),
        "spearman_correlation": float(correlation),
        "top5_overlap": len(actual_top5 & predicted_top5),
        "median_percentage_error": float(
            merged["percentage_error"].median()
        ),
        "actual_top5": sorted(actual_top5),
        "predicted_top5": sorted(predicted_top5),
        "skipped_count": len(skipped),
        "skipped_neighbourhoods": skipped,
        "invented_count": len(invented),
        "invented_neighbourhoods": invented
    }

    merged["model"] = experiment["model"]
    merged["condition"] = experiment["condition"]

    merged = merged.rename(
        columns={"_merge": "match_status"}
    )

    return merged, metrics


def main():

    OUTPUTS.mkdir(parents=True, exist_ok=True)

    actual = load_actual_data()
    names = neighbourhood_names()

    assert set(names) == set(actual["neighbourhood"])
    assert len(names) == 58

    print("Actual neighbourhoods:", len(actual))
    print("\nActual top five:")
    print(
        actual.nlargest(
            5, "actual_monthly_avg"
        ).to_string(index=False)
    )

    experiments = []
    comparisons = []
    all_metrics = []

    for model in [MAIN_MODEL, SECOND_MODEL]:

        for condition in ["without_data", "with_data"]:

            print("\n" + "=" * 60)
            print("Model:", model)
            print("Condition:", condition)

            experiment = run_experiment(
                model, condition, actual, names
            )

            comparison, metrics = compare(
                experiment, actual
            )

            experiments.append(experiment)
            comparisons.append(comparison)
            all_metrics.append(metrics)

            print("Matched:", metrics["matched_neighbourhoods"])
            print("Spearman:", metrics["spearman_correlation"])
            print("Top-5 overlap:", metrics["top5_overlap"])
            print("Median % error:", metrics["median_percentage_error"])
            print("Skipped:", metrics["skipped_neighbourhoods"])
            print("Invented:", metrics["invented_neighbourhoods"])

            # Save after each completed experiment.

            (OUTPUTS / "t3_llm_answers.json").write_text(
                json.dumps(experiments, indent=2)
            )

            pd.concat(
                comparisons,
                ignore_index=True
            ).to_csv(
                OUTPUTS / "t3_comparison.csv",
                index=False
            )

            lines = [
                "Task 3: LLM Incident Estimate Evaluation",
                "Seattle police incident data, 2022-2024",
                "",
                "Top-5 ties are broken by estimated incident",
                "counts, then alphabetically.",
                "Percentage error excludes actual zero counts.",
                "Correlation uses matched neighbourhoods only.",
                ""
            ]

            for item in all_metrics:

                lines.append("=" * 60)

                for key, value in item.items():
                    lines.append(f"{key}: {value}")

                lines.append("")

            (OUTPUTS / "t3_metrics.txt").write_text(
                "\n".join(lines)
            )

    print("\nAll four experiments completed.")
    print("Saved: t3_llm_answers.json")
    print("Saved: t3_comparison.csv")
    print("Saved: t3_metrics.txt")


if __name__ == "__main__":
    main()
