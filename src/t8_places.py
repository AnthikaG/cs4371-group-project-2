"""Task 8: Rank Seattle attractions and neighbourhoods."""

import calendar
from pathlib import Path

import pandas as pd

from src.common.geo import haversine_km
from src.common.llm import chat, check_numbers, MAIN_MODEL
from src.t2_outlook import monthly_table, normalize_month

ROOT = Path(__file__).resolve().parents[1]
OUTPUTS = ROOT / "outputs"

SYSTEM_PROMPT = """
You are SafeStay, a Seattle travel assistant.

Write two short paragraphs about the supplied rankings, one about
attractions and one about neighbourhoods. In each paragraph, name a
representative place and copy at least one exact number from its row
as digits. For an attraction, use the nearby hotel count or price.
For a neighbourhood, use its attraction count, hotels within budget,
or median nightly price. Keep each number next to the name it describes.
Explain the tradeoffs using only these results.

Leave the remaining values, dates, rankings, and scores in the tables.
Do not calculate percentages, round numbers, or invent values.
Do not infer popularity, safety or visitor volume.
Do not claim that the cheapest hotel is the closest.
Describe hotel availability only within the supplied dataset.
Reported incidents do not directly measure visitor risk.
Cached hotel prices may not reflect current rates.

Sources:
Incident data: Seattle police incident reports.
Attractions: OpenStreetMap contributors.
Hotel prices: Task 4 hotel API results.
""".strip()


def normalize(series):
    """Scale numerical values between zero and one."""

    low = series.min()
    high = series.max()

    if pd.isna(low) or pd.isna(high) or high == low:
        return series.fillna(0) * 0

    return (series - low) / (high - low)


def load_hotels(hotels=None):
    """Use supplied Task 4 results or the saved hotel snapshot."""

    if hotels is None:
        df = pd.read_csv(OUTPUTS / "t4_hotels.csv")
        snapshot = True
    else:
        if isinstance(hotels, dict):
            hotels = hotels["hotels"]

        df = pd.DataFrame(hotels).copy()
        snapshot = False

    df["price_per_night"] = pd.to_numeric(
        df["price_per_night"], errors="coerce"
    )

    df.loc[
        df["price_per_night"] <= 0,
        "price_per_night"
    ] = float("nan")

    df = df.dropna(subset=["lat", "lon"])
    df = df.drop_duplicates(subset=["hotel_key"])

    if snapshot:
        df["live"] = False
        df["price_status"] = "cached"

    retrieved = pd.to_datetime(
        df["retrieved_at"],
        utc=True,
        errors="coerce", format="mixed"
    )

    df["cache_age_seconds"] = (
        pd.Timestamp.now(tz="UTC") - retrieved
    ).dt.total_seconds().clip(lower=0).round()

    return df


def incident_data(month):
    """Get selected-month incident averages from Task 2."""

    table = monthly_table(month)

    return table[
        ["neighbourhood", "avg_incidents"]
    ].copy()


def rank_attractions(month, hotels=None):
    """Rank all attractions using incidents and nearby hotels."""

    month = normalize_month(month)
    hotels = load_hotels(hotels)

    places = pd.read_csv(
        OUTPUTS / "t8_attractions_base.csv"
    )

    incidents = incident_data(month)

    places = places.merge(
        incidents,
        on="neighbourhood",
        how="left"
    )

    nearby_counts = []
    cheapest_names = []
    cheapest_prices = []
    price_dates = []
    price_checkins = []
    price_checkouts = []
    price_guests = []
    price_statuses = []
    price_ages = []

    for place in places.itertuples(index=False):

        distances = hotels.apply(
            lambda hotel: haversine_km(
                place.lat,
                place.lon,
                hotel["lat"],
                hotel["lon"]
            ),
            axis=1
        )

        nearby = hotels[distances <= 1.0]

        nearby_counts.append(len(nearby))

        priced = nearby.dropna(
            subset=["price_per_night"]
        ).sort_values(
            ["price_per_night", "hotel_key"]
        )

        if priced.empty:
            cheapest_names.append(None)
            cheapest_prices.append(None)
            price_dates.append(None)
            price_checkins.append(None)
            price_checkouts.append(None)
            price_guests.append(None)
            price_statuses.append(None)
            price_ages.append(None)

        else:
            cheapest = priced.iloc[0]

            cheapest_names.append(cheapest["name"])
            cheapest_prices.append(
                cheapest["price_per_night"]
            )
            price_dates.append(cheapest["retrieved_at"])
            price_checkins.append(cheapest["check_in"])
            price_checkouts.append(cheapest["check_out"])
            price_guests.append(cheapest["guests"])
            price_statuses.append(cheapest["price_status"])
            price_ages.append(
                cheapest["cache_age_seconds"]
            )

    places["hotels_within_1km"] = nearby_counts
    places["cheapest_nearby_hotel"] = cheapest_names
    places["cheapest_nearby_price"] = cheapest_prices
    places["hotel_price_retrieved_at"] = price_dates
    places["hotel_check_in"] = price_checkins
    places["hotel_check_out"] = price_checkouts
    places["hotel_guests"] = price_guests
    places["hotel_price_status"] = price_statuses
    places["hotel_cache_age_seconds"] = price_ages

    wikipedia_score = (
        places["has_wikipedia"]
        .astype(str)
        .str.lower()
        .eq("true")
        .astype(int)
    )

    incident_score = (
        1 - normalize(places["avg_incidents"])
    ).where(places["avg_incidents"].notna(), 0)

    hotel_score = normalize(
        places["hotels_within_1km"]
    )

    attraction_score = (
        places["type"] != "park"
    ).astype(int)

    places["score"] = (
        40 * wikipedia_score
        + 30 * incident_score
        + 20 * hotel_score
        + 10 * attraction_score
    )

    places["month"] = calendar.month_name[month]

    places = places.sort_values(
        ["score", "name", "osm_id"],
        ascending=[False, True, True]
    ).reset_index(drop=True)

    places["rank"] = places.index + 1

    return places.round({"avg_incidents": 2, "score": 2, "cheapest_nearby_price": 2})


def attractions(month, hotels=None):
    """Return the top ten attractions for Task 5."""

    return rank_attractions(
        month, hotels
    ).head(10).copy()


def rank_neighbourhoods(month, budget, hotels=None):
    """Rank neighbourhoods using attractions, incidents and hotels."""

    month = normalize_month(month)
    budget = float(budget)

    if budget <= 0:
        raise ValueError("Budget must be positive")

    hotels = load_hotels(hotels)

    places = pd.read_csv(
        OUTPUTS / "t8_attractions_base.csv"
    )

    result = incident_data(month)

    attraction_counts = (
        places.groupby("neighbourhood")
        .size()
        .rename("attraction_count")
        .reset_index()
    )

    affordable = hotels[
        hotels["price_per_night"].notna()
        & (hotels["price_per_night"] <= budget)
    ]

    hotel_counts = (
        affordable.groupby("neighbourhood")
        .size()
        .rename("hotels_within_budget")
        .reset_index()
    )

    median_prices = (
        hotels.groupby("neighbourhood")
        ["price_per_night"]
        .median()
        .rename("median_nightly_price")
        .reset_index()
    )

    result = result.merge(
        attraction_counts,
        on="neighbourhood",
        how="left"
    )

    result = result.merge(
        hotel_counts,
        on="neighbourhood",
        how="left"
    )

    result = result.merge(
        median_prices,
        on="neighbourhood",
        how="left"
    )

    for col in [
        "attraction_count",
        "hotels_within_budget"
    ]:
        result[col] = result[col].fillna(0).astype(int)

    attraction_score = normalize(
        result["attraction_count"]
    )

    incident_score = (
        1 - normalize(result["avg_incidents"])
    )

    hotel_score = normalize(
        result["hotels_within_budget"]
    )

    price_score = (
        1 - normalize(result["median_nightly_price"])
    ).where(
        result["median_nightly_price"].notna(), 0
    )

    result["score"] = (
        35 * attraction_score
        + 30 * incident_score
        + 25 * hotel_score
        + 10 * price_score
    )

    result["budget"] = budget
    result["month"] = calendar.month_name[month]

    result["hotel_check_in"] = ", ".join(
        sorted(hotels["check_in"].dropna().astype(str).unique())
    )

    result["hotel_check_out"] = ", ".join(
        sorted(hotels["check_out"].dropna().astype(str).unique())
    )

    result["hotel_guests"] = ", ".join(
        sorted(hotels["guests"].dropna().astype(str).unique())
    )

    result["hotel_prices_oldest_retrieval"] = (
        pd.to_datetime(hotels["retrieved_at"], utc=True, errors="coerce", format="mixed").min()
    )

    result["hotel_prices_latest_retrieval"] = (
        pd.to_datetime(hotels["retrieved_at"], utc=True, errors="coerce", format="mixed").max()
    )

    result["hotel_price_max_age_seconds"] = (
        hotels["cache_age_seconds"].max()
    )

    result["hotel_price_status"] = (
        "live" if hotels["live"].eq(True).all()
        else "cached or mixed"
    )

    result = result.sort_values(
        ["score", "neighbourhood"],
        ascending=[False, True]
    ).reset_index(drop=True)

    result["rank"] = result.index + 1

    return result.round(2)


def best_neighbourhoods(month, budget, hotels=None):
    """Return the top five neighbourhoods for Task 5."""

    return rank_neighbourhoods(
        month, budget, hotels
    ).head(5).copy()


def generate_summary(places, neighbourhoods):
    """Generate a number-checked LLM summary."""

    places = places[[
        "name",
        "type",
        "neighbourhood",
        "avg_incidents",
        "hotels_within_1km",
        "cheapest_nearby_hotel",
        "cheapest_nearby_price",
        "hotel_price_status",
    ]]

    neighbourhoods = neighbourhoods[[
        "neighbourhood",
        "attraction_count",
        "avg_incidents",
        "hotels_within_budget",
        "median_nightly_price",
        "budget",
    ]]

    source = (
        "Top attractions:\n"
        + places.to_json(orient="records")
        + "\n\nTop neighbourhoods:\n"
        + neighbourhoods.to_json(orient="records")
    )

    prompt = (
        "Explain these Seattle recommendations using "
        "only the supplied historical incident data, "
        "attractions and date-specific hotel results.\n\n"
        + source
    )

    for attempt in range(2):

        user = prompt

        if attempt:
            user += (
                "\nRetry: do not calculate or round any "
                "numbers. Copy them exactly from the data."
            )

        try:
            summary = chat(
                SYSTEM_PROMPT, user, MAIN_MODEL
            )

            if check_numbers(summary, source, require_numbers=True):
                return summary, True

        except (RuntimeError, OSError):
            break

    return (
        "The LLM explanation could not be validated. "
        "Refer to the verified recommendation tables.",
        False
    )


def save_results(month, budget=200, hotels=None):

    month = normalize_month(month)
    name = calendar.month_name[month].lower()

    all_places = rank_attractions(month, hotels)
    all_neighbourhoods = rank_neighbourhoods(
        month, budget, hotels
    )

    top_places = all_places.head(10)
    top_neighbourhoods = all_neighbourhoods.head(5)

    summary, passed = generate_summary(
        top_places, top_neighbourhoods
    )

    all_places.to_csv(
        OUTPUTS / f"t8_attractions_{name}.csv",
        index=False
    )

    all_neighbourhoods.to_csv(
        OUTPUTS / f"t8_neighbourhoods_{name}.csv",
        index=False
    )

    (OUTPUTS / f"t8_summary_{name}.md").write_text(
        f"# Seattle recommendations: {name.title()}\n\n"
        f"Nightly budget: USD {budget}\n\n"
        "Sources: Seattle reported incidents, "
        "OpenStreetMap contributors (ODbL), "
        "and Task 4 hotel prices.\n\n"
        "Hotel prices apply only to the recorded "
        "check-in and check-out dates and guests. "
        "They are not necessarily prices for the "
        "selected historical incident month.\n\n"
        f"LLM number validation: "
        f"{'PASS' if passed else 'FAIL'}\n\n"
        f"{summary}\n\n"
        "Reported incident counts are not "
        "direct measures of personal safety.\n"
    )

    print(f"\nMONTH: {name.title()}")
    print(f"Budget: ${budget}")
    print("Total attractions:", len(all_places))
    print("Total neighbourhoods:", len(all_neighbourhoods))

    print("\nTOP TEN ATTRACTIONS")

    print(top_places[
        [
            "rank",
            "name",
            "type",
            "neighbourhood",
            "avg_incidents",
            "hotels_within_1km",
            "cheapest_nearby_price",
            "score"
        ]
    ].to_string(index=False))

    print("\nTOP FIVE NEIGHBOURHOODS")

    print(top_neighbourhoods[
        [
            "rank",
            "neighbourhood",
            "attraction_count",
            "avg_incidents",
            "hotels_within_budget",
            "median_nightly_price",
            "score"
        ]
    ].to_string(index=False))

    print("\nNumber validation:", "PASS" if passed else "FAIL")
    print("\nLLM summary:\n", summary)

    print(f"\nSaved Task 8 outputs for {name}.")


if __name__ == "__main__":

    import argparse

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "months",
        nargs="*",
        default=["July", "December"]
    )

    parser.add_argument(
        "--budget",
        type=float,
        default=200
    )

    args = parser.parse_args()

    for month in args.months:
        save_results(month, args.budget)
