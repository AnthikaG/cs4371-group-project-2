"""Task 1, steps 2-4: clean, classify and summarise the Seattle incidents with Spark.

Reads  data/raw/seattle_incidents_raw.parquet   (from t1_ingest.py)
Writes outputs/neighbourhood_month.parquet      (one row per neighbourhood, year, month)
       outputs/incident_offences.parquet        (counts by neighbourhood, month, category and offence)
       outputs/t1_summary.txt                   (row counts per cleaning step, etc.)

Run from the repo root:
    python src/t1_pipeline.py
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from pyspark.sql import SparkSession, Window
from pyspark.sql import functions as F
from src.common.geo import point_in_polygon

RAW_IN = "data/raw/seattle_incidents_raw.parquet"
OUT_TABLE = "outputs/neighbourhood_month.parquet"
OUT_OFFENCES = Path("outputs/incident_offences.parquet")
OUT_SUMMARY = Path("outputs/t1_summary.txt")
CITY_BOUNDARY = Path("data/seattle_city_limits.geojson")

# Placeholder values Seattle uses when a field is unknown.
MISSING = ["", "-", "UNKNOWN", "NULL"]

# How the city's offence field maps to our three categories.
CATEGORY_MAP = {"PERSON": "persons", "PROPERTY": "property"}  # everything else -> "other"


def _city_polygons(boundary):
    """Pair each city polygon with its bounds for a quick rejection test."""
    polygons = []
    for feature in boundary["features"]:
        geometry = feature["geometry"]
        if geometry["type"] == "Polygon":
            parts = [geometry["coordinates"]]
        elif geometry["type"] == "MultiPolygon":
            parts = geometry["coordinates"]
        else:
            raise ValueError(f"Unsupported city boundary geometry: {geometry['type']}")
        for polygon in parts:
            longitudes, latitudes = zip(*polygon[0])
            bounds = (min(longitudes), min(latitudes), max(longitudes), max(latitudes))
            polygons.append((polygon, bounds))
    if not polygons:
        raise ValueError("Seattle city boundary contains no polygons")
    return polygons


def _within_city(lon, lat, polygons):
    if lon is None or lat is None:
        return False
    return any(
        west <= lon <= east and south <= lat <= north and point_in_polygon(lon, lat, polygon)
        for polygon, (west, south, east, north) in polygons
    )


def _write_summary_table(table, path):
    """Publish the small Spark aggregate as Parquet on Windows and Unix."""
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    rows = table.toPandas()
    staged = output.with_name(f".{output.name}-{uuid4().hex}")
    staged.mkdir()
    part = staged / "part-00000.parquet"
    try:
        rows.to_parquet(part, index=False)
        _publish_parquet(staged, output)
    finally:
        if staged.exists():
            part.unlink(missing_ok=True)
            staged.rmdir()
    return len(rows)


def _publish_parquet(staged, output):
    with TemporaryDirectory(dir=output.parent) as directory:
        previous = Path(directory) / "previous"
        if output.exists():
            output.replace(previous)
        try:
            staged.replace(output)
        except OSError:
            if previous.exists():
                previous.replace(output)
            raise


def main():
    boundary = json.loads(CITY_BOUNDARY.read_text(encoding="utf-8"))
    polygons = _city_polygons(boundary)
    spark = (
        SparkSession.builder.appName("SafeStay-Task1")
        .config("spark.sql.session.timeZone", "UTC")  # treat the city's local times as-is
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("WARN")

    counts = []  # (step, rows after step)

    df = spark.read.parquet(RAW_IN)
    counts.append(("Raw rows downloaded", df.count()))

    # 1. Duplicates: Seattle has one row per offence, identified by offense_id.
    df = df.dropDuplicates(["offense_id"])
    counts.append(("After removing duplicate offense_id", df.count()))

    # 2. Rows without a date.
    df = df.withColumn("ts", F.expr("try_cast(offense_date AS TIMESTAMP)"))  # bad dates -> NULL
    df = df.filter(F.col("ts").isNotNull())
    counts.append(("After removing rows without a date", df.count()))

    # 3. Rows without a neighbourhood.
    df = df.withColumn("neighbourhood", F.upper(F.trim(F.col("neighborhood"))))
    df = df.filter(F.col("neighbourhood").isNotNull() & ~F.col("neighbourhood").isin(MISSING))
    counts.append(("After removing rows without a neighbourhood", df.count()))

    # 4. Rows without valid coordinates. Seattle uses "REDACTED", -1 or 0 for hidden
    #    locations; try_cast turns any text that isn't a number into NULL.
    df = (
        df.withColumn("lat", F.expr("try_cast(latitude AS DOUBLE)"))
          .withColumn("lon", F.expr("try_cast(longitude AS DOUBLE)"))
    )
    df = df.filter(
        F.col("lat").isNotNull() & F.col("lon").isNotNull()
        & (F.col("lat") != 0) & (F.col("lon") != 0)
        & (F.col("lat") != -1) & (F.col("lon") != -1)
    )
    counts.append(("After removing rows without valid coordinates", df.count()))

    # 5. Apply the municipal polygon, including all parts and holes.
    city_geometry = spark.sparkContext.broadcast(polygons)

    @F.udf("boolean")
    def inside_seattle(lon, lat):
        return _within_city(lon, lat, city_geometry.value)

    df = df.filter(inside_seattle(F.col("lon"), F.col("lat"))).cache()
    counts.append(("After keeping only incidents inside the Seattle city boundary", df.count()))

    # Classify into persons / property / other.
    against = F.upper(F.trim(F.col("nibrs_crime_against_category")))
    cat_expr = F.lit("other")
    for source_value, category in CATEGORY_MAP.items():
        cat_expr = F.when(against == source_value, category).otherwise(cat_expr)
    df = df.withColumn("category", cat_expr)
    df = df.withColumn("offence", F.trim(F.col("nibrs_offense_code_description")))
    df = df.withColumn("year", F.year("ts")).withColumn("month", F.month("ts"))

    mapping_rows = (
        df.groupBy("nibrs_crime_against_category", "category").count()
          .orderBy("category", F.desc("count")).collect()
    )

    # Totals per neighbourhood, year and month.
    totals = df.groupBy("neighbourhood", "year", "month").agg(
        F.count("*").alias("total"),
        F.sum(F.when(F.col("category") == "persons", 1).otherwise(0)).alias("persons"),
        F.sum(F.when(F.col("category") == "property", 1).otherwise(0)).alias("property"),
        F.sum(F.when(F.col("category") == "other", 1).otherwise(0)).alias("other"),
    )

    # Three most common offence types per neighbourhood, year and month.
    offence_counts = df.groupBy("neighbourhood", "year", "month", "offence").count()
    w = Window.partitionBy("neighbourhood", "year", "month").orderBy(
        F.desc("count"), F.asc("offence")
    )
    top3 = (
        offence_counts.withColumn("rank", F.row_number().over(w))
        .filter(F.col("rank") <= 3)
        .groupBy("neighbourhood", "year", "month")
        .agg(F.array_sort(F.collect_list(F.struct("rank", "offence"))).alias("ranked"))
        .withColumn("top_offences", F.concat_ws("; ", F.col("ranked.offence")))
        .drop("ranked")
    )

    # Every neighbourhood gets all 36 months, with 0 where nothing was reported,
    # so the averages in Tasks 2, 3 and 6 are not inflated by missing months.
    hoods = df.select("neighbourhood").distinct()
    months = spark.createDataFrame(
        [(y, m) for y in (2022, 2023, 2024) for m in range(1, 13)], ["year", "month"]
    )
    table = (
        hoods.crossJoin(months)
        .join(totals, ["neighbourhood", "year", "month"], "left")
        .join(top3, ["neighbourhood", "year", "month"], "left")
        .fillna(0, subset=["total", "persons", "property", "other"])
        .fillna("", subset=["top_offences"])
        .select("neighbourhood", "year", "month", "total",
                "persons", "property", "other", "top_offences")
        .orderBy("neighbourhood", "year", "month")
    )
    table_rows = _write_summary_table(table, OUT_TABLE)

    offence_breakdown = (
        df.withColumn(
            "offence",
            F.when(F.col("offence").isNull() | (F.col("offence") == ""), "Unspecified")
            .otherwise(F.col("offence")),
        )
        .groupBy("neighbourhood", "year", "month", "category", "offence")
        .count()
        .withColumnRenamed("count", "reported_incidents")
        .orderBy("neighbourhood", "year", "month", "category", "offence")
    )
    _write_summary_table(offence_breakdown, OUT_OFFENCES)

    # Summary file.
    n_hoods = hoods.count()
    date_min, date_max = df.agg(
        F.date_format(F.min("ts"), "yyyy-MM-dd HH:mm"),
        F.date_format(F.max("ts"), "yyyy-MM-dd HH:mm"),
    ).first()
    lines = ["Task 1 summary: Seattle incident reports, 2022-2024", ""]
    lines.append("Row counts after each cleaning step:")
    prev = None
    for step, n in counts:
        removed = "" if prev is None else f"  (removed {prev - n:,})"
        lines.append(f"  {step}: {n:,}{removed}")
        prev = n
    lines += [
        "",
        f"Number of neighbourhoods: {n_hoods}",
        f"Date range of cleaned incidents: {date_min} to {date_max}",
        f"Rows in neighbourhood_month table: {table_rows:,} ({n_hoods} neighbourhoods x 36 months)",
        f"City boundary source: {boundary['source_url']}",
        f"City boundary retrieved at: {boundary['retrieved_at']}",
        "",
        "Category mapping (nibrs_crime_against_category -> category: incidents):",
    ]
    for r in mapping_rows:
        lines.append(f"  {r['nibrs_crime_against_category']} -> {r['category']}: {r['count']:,}")
    OUT_SUMMARY.parent.mkdir(parents=True, exist_ok=True)
    OUT_SUMMARY.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))

    spark.stop()


if __name__ == "__main__":
    main()
