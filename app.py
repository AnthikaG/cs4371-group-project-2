"""Streamlit interface for SafeStay."""

import json
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from typing import Any, Dict

import pandas as pd
import streamlit as st
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

from src.t5_assistant import process_request
from src.t4_hotels import search_hotels
from src.t8_places import attractions, best_neighbourhoods, generate_summary


BOUNDARY_FILE = ROOT / "data" / "seattle_mcpp_boundaries.geojson"
INCIDENTS_FILE = ROOT / "outputs" / "neighbourhood_month.parquet"
ATTRACTIONS_FILE = ROOT / "outputs" / "t8_attractions_base.csv"
MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)


def _file_version(path: Path) -> str:
    path = Path(path)
    if path.is_dir():
        files = sorted(path.rglob("*.parquet"))
        parts = [
            f"{item.relative_to(path)}:{item.stat().st_mtime_ns}:{item.stat().st_size}"
            for item in files
        ]
        return "|".join(parts)
    stat = path.stat()
    return f"{stat.st_mtime_ns}:{stat.st_size}"


@st.cache_data(show_spinner=False)
def _load_geojson(path: str, version: str) -> Dict[str, Any]:
    del version
    with Path(path).open(encoding="utf-8") as source:
        return json.load(source)


@st.cache_data(show_spinner=False, ttl=300)
def _load_map_recommendations(
    month: int,
    budget: float,
    check_in: str,
    nights: int,
    guests: int,
    source_version: str,
) -> tuple:
    del source_version
    hotel_result = search_hotels(
        check_in,
        nights,
        guests,
        budget,
        mode="cached",
    )
    hotel_rows = hotel_result["hotels"]
    ranking_hotels = hotel_rows
    if not ranking_hotels:
        ranking_hotels = pd.DataFrame(columns=[
            "hotel_key", "name", "lat", "lon", "neighbourhood",
            "price_per_night", "retrieved_at", "check_in", "check_out",
            "guests", "price_status", "live",
        ])
    top_places = attractions(month, hotels=ranking_hotels)
    top_neighbourhoods = best_neighbourhoods(
        month,
        budget,
        hotels=ranking_hotels,
    )
    summary, passed = generate_summary(top_places, top_neighbourhoods)
    return hotel_result, top_places, top_neighbourhoods, summary, passed


def _show_message_sources(message: Dict[str, Any]) -> None:
    with st.expander("Sources"):
        sources = message.get("sources") or []
        if sources:
            st.markdown("**Data sources**")
            for source in sources:
                st.markdown(f"- {source}")
        else:
            st.caption("No external data sources were used.")

        tables = message.get("tables") or {}
        st.markdown("**Tables used**")
        if tables:
            for table_name in tables:
                st.markdown(f"- `{table_name}`")
        else:
            st.caption("No result tables were used.")

        hotel_used = any("hotel" in source.lower() for source in sources)
        retrieved_values = []
        age_values = []
        live_found = message.get("source_kind") == "live"
        for csv_text in tables.values():
            try:
                frame = pd.read_csv(StringIO(csv_text))
            except (pd.errors.ParserError, ValueError):
                continue
            hotel_retrieved_columns = {
                "hotel_price_retrieved_at",
                "hotel_prices_latest_retrieval",
            } & set(frame.columns)
            if (
                "retrieved_at" in frame.columns
                and ({"hotel_key", "price_per_night"} & set(frame.columns))
            ):
                hotel_retrieved_columns.add("retrieved_at")
            age_columns = {
                "cache_age_seconds",
                "hotel_cache_age_seconds",
                "hotel_price_max_age_seconds",
            } & set(frame.columns)
            if (
                hotel_retrieved_columns
                or age_columns
                or "price_status" in frame.columns
                or "hotel_price_status" in frame.columns
            ):
                hotel_used = True
            for column in hotel_retrieved_columns:
                retrieved_values.extend(frame[column].dropna().astype(str).tolist())
            for column in age_columns:
                ages = pd.to_numeric(frame[column], errors="coerce").dropna()
                age_values.extend(ages.tolist())
            for column in ("price_status", "hotel_price_status"):
                if column in frame.columns:
                    statuses = frame[column].dropna().astype(str).str.lower()
                    live_found = live_found or statuses.str.contains("live").any()

        retrieved_at = message.get("retrieved_at")
        if retrieved_values:
            retrieved_at = max(retrieved_values)
        price_age = message.get("price_age")
        if price_age is None and age_values:
            price_age = max(age_values)

        if hotel_used:
            st.markdown("**Hotel price data**")
            if retrieved_at:
                st.caption(f"Latest retrieval: {retrieved_at}")
            if live_found:
                st.caption("Source kind: live")
            elif price_age is not None:
                age_hours = float(price_age) / 3600
                st.caption(f"Source kind: cached ({age_hours:.1f} hours old)")
            else:
                st.caption("Source kind: cached (age unavailable)")
        else:
            st.caption("Hotel price retrieval: not applicable.")


def _render_chat_message(message: Dict[str, Any]) -> None:
    with st.chat_message(message["role"]):
        content = message.get("content", "").replace("$", "&#36;")
        st.markdown(content)
        if message["role"] == "assistant":
            for table_name, csv_text in (message.get("tables") or {}).items():
                st.caption(f"Table: {table_name}")
                try:
                    table = pd.read_csv(StringIO(csv_text))
                except (pd.errors.ParserError, ValueError):
                    st.code(csv_text, language="csv")
                else:
                    st.dataframe(table, width="stretch", hide_index=True)
            _show_message_sources(message)


def _new_conversation() -> None:
    st.session_state["safe_stay_history"] = [{
        "role": "assistant",
        "content": (
            "Hi, I'm SafeStay. I can help with Seattle hotels, attractions, "
            "neighbourhoods, and reported incident outlooks."
        ),
        "sources": [],
        "tables": {},
        "retrieved_at": None,
        "source_kind": None,
        "price_age": None,
    }]
    st.session_state["safe_stay_details"] = {}


def _render_chat_tab() -> None:
    if "safe_stay_history" not in st.session_state:
        _new_conversation()
    if "safe_stay_details" not in st.session_state:
        st.session_state["safe_stay_details"] = {}

    if st.button("New conversation", key="safe_stay_new_conversation"):
        _new_conversation()
        st.rerun()

    for message in st.session_state["safe_stay_history"]:
        _render_chat_message(message)

    prompt = st.chat_input("Ask about Seattle hotels, places, or neighbourhoods")
    if not prompt:
        return

    st.session_state["safe_stay_history"].append({
        "role": "user",
        "content": prompt,
    })
    with st.spinner("Checking Seattle data…"):
        result = process_request(
            prompt,
            state=st.session_state["safe_stay_details"],
        )

    if not result.get("answer") and result.get("tables"):
        answer = "I couldn’t validate a written summary, so I’m showing the result tables only."
    else:
        answer = result.get("answer") or "I couldn’t complete that request."

    assistant_message = {
        "role": "assistant",
        "content": answer,
        "tables": result.get("tables", {}),
        "sources": result.get("sources", []),
        "retrieved_at": result.get("retrieved_at"),
        "source_kind": result.get("source_kind"),
        "price_age": result.get("price_age"),
    }
    st.session_state["safe_stay_history"].append(assistant_message)
    _render_chat_message(st.session_state["safe_stay_history"][-2])
    _render_chat_message(assistant_message)


def _render_map_tab() -> None:
    st.subheader("Seattle map")
    today = date.today()
    with st.form("safe_stay_map_filters"):
        controls = st.columns(5)
        month_name = controls[0].selectbox(
            "Month",
            MONTHS,
            index=6,
            key="safe_stay_map_month",
        )
        budget = controls[1].number_input(
            "Nightly budget (USD)",
            min_value=1.0,
            value=200.0,
            step=25.0,
            key="safe_stay_map_budget",
        )
        check_in = controls[2].date_input(
            "Check-in",
            value=today + timedelta(days=14),
            min_value=today + timedelta(days=1),
            max_value=today + timedelta(days=335),
            key="safe_stay_map_check_in",
        )
        nights = controls[3].number_input(
            "Nights",
            min_value=1,
            max_value=60,
            value=2,
            step=1,
            key="safe_stay_map_nights",
        )
        guests = controls[4].number_input(
            "Guests",
            min_value=1,
            max_value=32,
            value=2,
            step=1,
            key="safe_stay_map_guests",
        )
        submitted = st.form_submit_button("Load map and recommendations")

    if submitted:
        selected_month = MONTHS.index(month_name) + 1
        try:
            source_version = "|".join((
                _file_version(INCIDENTS_FILE),
                _file_version(ATTRACTIONS_FILE),
            ))
            with st.spinner("Loading selected-date Seattle hotels and recommendations..."):
                bundle = _load_map_recommendations(
                    selected_month,
                    float(budget),
                    check_in.isoformat(),
                    int(nights),
                    int(guests),
                    source_version,
                )
                geojson = _load_geojson(
                    str(BOUNDARY_FILE),
                    _file_version(BOUNDARY_FILE),
                )
            st.session_state["safe_stay_map_bundle"] = bundle
            st.session_state["safe_stay_map_geojson"] = geojson
        except (OSError, ValueError, KeyError, ImportError, RuntimeError) as exc:
            st.error(f"Could not load Seattle recommendations: {exc}")
            return

    bundle = st.session_state.get("safe_stay_map_bundle")
    geojson = st.session_state.get("safe_stay_map_geojson")
    if bundle is None or geojson is None:
        st.info("Choose travel details and load the map to see hotels and recommendations.")
        return

    hotel_result, places, neighbourhoods, summary, summary_passed = bundle

    boundary_neighbourhoods = {
        str((feature.get("properties") or {}).get("neighborhood", "")).strip().upper()
        for feature in geojson.get("features", [])
    }

    hotel_points = pd.DataFrame(hotel_result["hotels"])
    if not hotel_points.empty:
        hotel_points["kind"] = "Hotel"
        hotel_points["color"] = "#2563eb"

    attraction_points = places.copy()
    if not attraction_points.empty:
        attraction_points["kind"] = "Attraction"
        attraction_points["color"] = "#f97316"

    map_points = pd.concat(
        [hotel_points, attraction_points],
        ignore_index=True,
        sort=False,
    )
    if not map_points.empty:
        map_points["lat"] = pd.to_numeric(map_points["lat"], errors="coerce")
        map_points["lon"] = pd.to_numeric(map_points["lon"], errors="coerce")
        map_points = map_points.dropna(subset=["lat", "lon"])
        if "neighbourhood" in map_points.columns:
            map_points = map_points[
                map_points["neighbourhood"].astype(str).str.upper().isin(boundary_neighbourhoods)
            ]

    st.caption("Blue: hotels · Orange: attractions")
    if map_points.empty:
        st.info("No hotels or attractions with Seattle coordinates were found.")
    else:
        st.map(
            map_points,
            latitude="lat",
            longitude="lon",
            color="color",
            width="stretch",
            height=500,
        )
    st.caption("Map data © OpenStreetMap contributors")

    priced_hotels = hotel_result["hotels"]
    retrieved_at = [
        row["retrieved_at"]
        for row in priced_hotels
        if row.get("retrieved_at")
    ]
    price_ages = [
        float(row["cache_age_seconds"])
        for row in priced_hotels
        if isinstance(row.get("cache_age_seconds"), (int, float))
    ]
    if retrieved_at:
        st.caption(f"Hotel price retrieval time: {max(retrieved_at)}")
    else:
        st.caption("Hotel price retrieval time: unavailable")
    if any(row.get("live") is True for row in priced_hotels):
        st.caption("Hotel price source: live")
    elif price_ages:
        st.caption(f"Hotel price source: cached ({max(price_ages) / 3600:.1f} hours old)")
    else:
        st.caption("Hotel price source: cached (age unavailable)")

    st.subheader("Top 10 places")
    place_columns = [
        "rank", "name", "type", "neighbourhood", "avg_incidents",
        "hotels_within_1km", "cheapest_nearby_hotel",
        "cheapest_nearby_price", "score",
    ]
    st.dataframe(
        places.reindex(columns=place_columns),
        width="stretch",
        hide_index=True,
    )

    st.subheader("Top 5 neighbourhoods")
    neighbourhood_columns = [
        "rank", "neighbourhood", "avg_incidents", "attraction_count",
        "hotels_within_budget", "median_nightly_price", "budget", "score",
    ]
    st.dataframe(
        neighbourhoods.reindex(columns=neighbourhood_columns),
        width="stretch",
        hide_index=True,
    )

    if summary_passed:
        st.subheader("Summary")
        st.markdown(summary)


st.set_page_config(page_title="SafeStay Seattle", page_icon="🏙️", layout="wide")
st.title("SafeStay Seattle")
st.caption("Seattle travel information grounded in reported incidents, attractions, and hotel data.")
chat_tab, map_tab = st.tabs(["Chat", "Map"])

with chat_tab:
    _render_chat_tab()

with map_tab:
    _render_map_tab()
