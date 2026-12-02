"""Streamlit interface for SafeStay."""

import json
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from typing import Any, Dict

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from ui.styles import inject_css


st.set_page_config(
    page_title="SafeStay Seattle",
    page_icon="🏙️",
    layout="wide",
)
inject_css()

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
INCIDENT_CONTEXT_NOTE = (
    "Reported incidents are counts of police reports. They are not a measure "
    "of risk to visitors, and they reflect reporting and policing as well as events."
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


def _render_incident_note() -> None:
    st.markdown(
        f'<div class="incident-note">{INCIDENT_CONTEXT_NOTE}</div>',
        unsafe_allow_html=True,
    )


def _render_price_fallback_notice(
    notices: Any,
    price_age_seconds: Any,
    has_cached_prices: bool,
    has_live_prices: bool = False,
) -> None:
    if has_live_prices:
        return
    if not any(
        "xotelo unavailable" in str(notice).casefold()
        for notice in (notices or [])
    ):
        return

    if not has_cached_prices:
        st.info("Live prices are unavailable, and no cached prices matched this stay.")
        return

    try:
        age_seconds = float(price_age_seconds)
    except (TypeError, ValueError):
        age_seconds = None

    if age_seconds is None or pd.isna(age_seconds):
        st.info("Live prices unavailable; cached prices are shown, but their age is unavailable.")
        return

    st.info(
        "Live prices unavailable, showing cached prices from "
        f"{max(0.0, age_seconds) / 3600:.1f} hours ago."
    )


def _has_priced_rows(tables: Any) -> bool:
    for csv_text in (tables or {}).values():
        try:
            table = pd.read_csv(StringIO(csv_text))
        except (pd.errors.ParserError, ValueError):
            continue
        for column in ("price_per_night", "cheapest_nearby_price", "median_nightly_price"):
            if column in table.columns and pd.to_numeric(
                table[column],
                errors="coerce",
            ).notna().any():
                return True
    return False


def _render_chat_message(message: Dict[str, Any]) -> None:
    with st.chat_message(message["role"]):
        content = message.get("content", "").replace("$", "&#36;")
        if message["role"] == "assistant" and message.get("declined"):
            st.info(content)
        else:
            st.markdown(content)
        if message["role"] == "assistant":
            _render_price_fallback_notice(
                message.get("notices"),
                message.get("price_age"),
                _has_priced_rows(message.get("tables")),
                message.get("source_kind") == "live",
            )
            if "outlook" in (message.get("tables") or {}):
                _render_incident_note()
            for table_name, csv_text in (message.get("tables") or {}).items():
                st.caption(f"Table: {table_name}")
                if not csv_text.strip():
                    st.caption(f"No {table_name.replace('_', ' ')} results are available.")
                    continue
                try:
                    table = pd.read_csv(StringIO(csv_text))
                except (pd.errors.ParserError, ValueError):
                    st.code(csv_text, language="csv")
                else:
                    if table.empty:
                        st.caption(
                            f"No {table_name.replace('_', ' ')} results matched this request."
                        )
                    else:
                        table = table.rename(columns={
                            "avg_incidents": "Reported incidents (monthly average)",
                        })
                        st.dataframe(table, width="stretch", hide_index=True)
            _show_message_sources(message)


def _new_conversation() -> None:
    st.session_state["safe_stay_history"] = [{
        "role": "assistant",
        "is_welcome": True,
        "content": (
            "Hi, I'm SafeStay. I can help with Seattle hotels, attractions, "
            "neighbourhoods, and reported incident outlooks."
        ),
        "sources": [],
        "tables": {},
        "retrieved_at": None,
        "source_kind": None,
        "price_age": None,
        "notices": [],
        "declined": False,
    }]
    st.session_state["safe_stay_details"] = {}


def _render_chat_tab() -> None:
    if "safe_stay_history" not in st.session_state:
        _new_conversation()
    if "safe_stay_details" not in st.session_state:
        st.session_state["safe_stay_details"] = {}

    history = st.session_state["safe_stay_history"]
    welcome_message = None
    if len(history) == 1 and (
        history[0].get("is_welcome")
        or history[0].get("content", "").startswith("Hi, I'm SafeStay.")
    ):
        welcome_message = history[0]
    else:
        for message in history:
            _render_chat_message(message)

    prompt = st.chat_input("Ask about Seattle hotels, places, or neighbourhoods")
    if not prompt:
        if welcome_message is not None:
            _render_chat_message(welcome_message)
        return

    if welcome_message is not None:
        history.clear()

    history.append({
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
        "notices": result.get("notices", []),
        "declined": result.get("declined", False),
    }
    history.append(assistant_message)
    _render_chat_message(history[-2])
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
        hotel_points["color"] = "#0F766E"

    attraction_points = places.copy()
    if not attraction_points.empty:
        attraction_points["kind"] = "Attraction"
        attraction_points["color"] = "#F97316"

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

    priced_hotels = hotel_result["hotels"]
    price_ages = [
        float(row["cache_age_seconds"])
        for row in priced_hotels
        if isinstance(row.get("cache_age_seconds"), (int, float))
    ]
    live_prices = any(row.get("live") is True for row in priced_hotels)
    if live_prices:
        price_badge = "Prices: live"
    elif price_ages:
        price_badge = f"Prices: cached, {max(price_ages) / 3600:.1f} hours old"
    else:
        price_badge = "Prices: cached, age unavailable"
    st.markdown(
        f'<div class="price-badge">{price_badge}</div>',
        unsafe_allow_html=True,
    )
    _render_price_fallback_notice(
        hotel_result.get("notices"),
        max(price_ages) if price_ages else None,
        any(row.get("price_per_night") is not None for row in priced_hotels),
        live_prices,
    )

    hotel_prices = pd.to_numeric(
        pd.Series([row.get("price_per_night") for row in priced_hotels]),
        errors="coerce",
    )
    hotels_within_budget = int(
        hotel_prices.le(float(budget)).fillna(False).sum()
    )
    metric_columns = st.columns(3)
    metric_columns[0].metric("Hotels within budget", hotels_within_budget)
    metric_columns[1].metric("Attractions shown", len(places))
    metric_columns[2].metric("Neighbourhoods ranked", len(neighbourhoods))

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
    st.markdown(
        """
        <div class="map-legend">
            <span><span class="map-legend-dot hotel"></span>Hotels</span>
            <span><span class="map-legend-dot attraction"></span>Attractions</span>
        </div>
        """,
        unsafe_allow_html=True,
    )
    _render_incident_note()

    st.subheader("Top 10 places")
    places_view = places[[
        "rank",
        "name",
        "type",
        "neighbourhood",
        "avg_incidents",
        "hotels_within_1km",
        "cheapest_nearby_hotel",
        "cheapest_nearby_price",
    ]].copy()
    places_view["price_retrieved"] = (
        pd.to_datetime(
            places["hotel_price_retrieved_at"],
            utc=True,
            errors="coerce",
        )
        .dt.strftime("%Y-%m-%d %H:%M UTC")
        .fillna("—")
    )
    places_view["price_age_hours"] = pd.to_numeric(
        places["hotel_cache_age_seconds"],
        errors="coerce",
    ).div(3600)
    if places_view.empty:
        st.caption("No places were found for the selected month and stay details.")
    else:
        st.dataframe(
            places_view,
            column_config={
                "rank": st.column_config.NumberColumn("Rank", format="%d"),
                "name": st.column_config.TextColumn("Attraction"),
                "type": st.column_config.TextColumn("Type"),
                "neighbourhood": st.column_config.TextColumn("Neighbourhood"),
                "avg_incidents": st.column_config.NumberColumn(
                    "Reported incidents (monthly average)",
                    format="%.2f",
                ),
                "hotels_within_1km": st.column_config.NumberColumn(
                    "Hotels within 1 km",
                    format="%d",
                ),
                "cheapest_nearby_hotel": st.column_config.TextColumn(
                    "Cheapest nearby hotel",
                ),
                "cheapest_nearby_price": st.column_config.NumberColumn(
                    "Cheapest nightly price",
                    format="$%.2f",
                ),
                "price_retrieved": st.column_config.TextColumn("Price retrieved"),
                "price_age_hours": st.column_config.NumberColumn(
                    "Price age",
                    format="%.1f h",
                ),
            },
            width="stretch",
            hide_index=True,
        )

    st.subheader("Top 5 neighbourhoods")
    neighbourhoods_view = neighbourhoods[[
        "rank",
        "neighbourhood",
        "avg_incidents",
        "attraction_count",
        "hotels_within_budget",
        "median_nightly_price",
        "budget",
    ]].copy()
    neighbourhoods_view["price_retrieved"] = (
        pd.to_datetime(
            neighbourhoods["hotel_prices_latest_retrieval"],
            utc=True,
            errors="coerce",
        )
        .dt.strftime("%Y-%m-%d %H:%M UTC")
        .fillna("—")
    )
    neighbourhoods_view["price_age_hours"] = pd.to_numeric(
        neighbourhoods["hotel_price_max_age_seconds"],
        errors="coerce",
    ).div(3600)
    if neighbourhoods_view.empty:
        st.caption("No neighbourhood rankings were found for the selected criteria.")
    else:
        st.dataframe(
            neighbourhoods_view,
            column_config={
                "rank": st.column_config.NumberColumn("Rank", format="%d"),
                "neighbourhood": st.column_config.TextColumn("Neighbourhood"),
                "avg_incidents": st.column_config.NumberColumn(
                    "Reported incidents (monthly average)",
                    format="%.2f",
                ),
                "attraction_count": st.column_config.NumberColumn(
                    "Attractions",
                    format="%d",
                ),
                "hotels_within_budget": st.column_config.NumberColumn(
                    "Hotels within budget",
                    format="%d",
                ),
                "median_nightly_price": st.column_config.NumberColumn(
                    "Median nightly price",
                    format="$%.2f",
                ),
                "budget": st.column_config.NumberColumn(
                    "Nightly budget",
                    format="$%.2f",
                ),
                "price_retrieved": st.column_config.TextColumn("Price retrieved"),
                "price_age_hours": st.column_config.NumberColumn(
                    "Price age",
                    format="%.1f h",
                ),
            },
            width="stretch",
            hide_index=True,
        )

    if summary_passed:
        st.subheader("Summary")
        st.markdown(summary)


st.markdown(
    """
    <div class="safestay-hero">
        <h1>SafeStay</h1>
        <p>Plan a Seattle stay with open data</p>
    </div>
    """,
    unsafe_allow_html=True,
)

with st.sidebar:
    st.markdown("### How it works")
    st.caption(
        "Ask about Seattle hotels, attractions, neighbourhoods, or reported "
        "incidents. Results use local data and show their sources."
    )
    if st.button("New conversation", key="safe_stay_new_conversation"):
        _new_conversation()
        st.rerun()

chat_tab, map_tab = st.tabs(["Chat", "Map"])

with chat_tab:
    _render_chat_tab()

with map_tab:
    _render_map_tab()
