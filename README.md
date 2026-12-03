# SafeStay Seattle

SafeStay is a local Streamlit trip planner for Seattle. It combines reported police incidents, hotel quotes, historical temperatures, and OpenStreetMap attractions. The incident data covers 2022–2024. Reported incidents provide historical context and do not measure a visitor’s personal risk.

## Set up locally

Run these PowerShell commands from the repository folder containing `app.py`. The project was tested with Python 3.14 and Java 21. Install a JDK and make sure `java -version` works before rebuilding the Spark outputs.

```powershell
python -m venv .venv
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $python -m pip install -r requirements.txt

if (!(Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
notepad .env
```

Add the credentials for the tasks you plan to run to `.env`. Leave unused entries blank. Keep API keys in your local `.env` and leave `.env.example` empty of credentials.

| Variable | Use |
| --- | --- |
| `GROQ_API_KEY` | Live Chat and the Groq summaries and comparisons in Tasks 2, 3, 5, 7, and 8. The main model is `openai/gpt-oss-120b`. |
| `SOCRATA_APP_TOKEN` | Free app token for Seattle incident ingestion in Task 1. |
| `GEMINI_API_KEY` | Gemini runs in the Task 3 two-model comparison. |
| `GEMINI_MODEL` | Optional override for the Task 3 Gemini model. The default is `gemini-3.5-flash-lite`. |
| `SERPAPI_API_KEY` | Optional Google Hotels backup for Task 4. The primary Xotelo search uses public endpoints. |
| `OPENROUTER_API_KEY` | Used when explicitly running a free OpenRouter model through the shared LLM client. |

## Start the web app

```powershell
& $python -X utf8 -m streamlit run app.py
```

Open [SafeStay on localhost](http://localhost:8501/). The app can start with the saved files in `data/` and `outputs/`. A working Groq key is needed for new Chat requests, and uncached hotel prices require network access.

- **Chat** supports incident outlooks, hotel searches, nearby alternatives, best months, and attractions. Try “What incident reports are there in Capitol Hill?” to see category totals and counts for each offence type. Follow up with “What about July 2023?” to narrow the same neighbourhood to that period.
- **Map** uses the selected month, nightly budget, check-in date, nights, and guest count. Use **Refresh live prices** for a live search and **Use cached prices** with the same stay details to replay available quotes. The tables appear before the optional **Summarize recommendations** action.
- **Demo hotel search (12 hotels)** is off by default. Regular searches use a sample of up to 55 hotels.

## Run individual tasks

Reuse the `$python` variable from setup. Run Task 1 before rebuilding incident-dependent outputs. Generate a hotel snapshot in Task 4 before rebuilding Task 8’s standalone recommendations.

### Task 1 · Incident ingestion and Spark processing

```powershell
& $python -X utf8 -m src.t1_ingest

$env:PYSPARK_PYTHON = $python
$env:SPARK_LOCAL_IP = '127.0.0.1'
$env:PYSPARK_SUBMIT_ARGS = '--master local[4] --conf spark.sql.shuffle.partitions=12 pyspark-shell'
& $python -X utf8 -m src.t1_pipeline
```

Ingestion caches Seattle’s API pages in `cache/socrata/` and saves the raw incident records under `data/raw/`. Spark applies the municipal boundary, cleans and classifies the reports, and writes `outputs/neighbourhood_month.parquet`, `outputs/incident_offences.parquet`, and `outputs/t1_summary.txt`.

### Task 2 · Monthly neighbourhood outlook

```powershell
& $python -X utf8 -m src.t2_outlook July December
```

Writes `outputs/t2_outlook_<month>.csv` and `outputs/t2_summary_<month>.md`. The tables show incident averages, seasonal ratios, and average counts by category. A written summary is included when it passes the number check.

### Task 3 · Compare Groq and Gemini with the incident data

```powershell
& $python -X utf8 -m src.t3_llm_evaluation
```

Set both LLM keys to run both models. The experiment compares each model’s estimates with and without the incident data and writes `t3_llm_answers.json`, `t3_comparison.csv`, and `t3_metrics.txt` in `outputs/`.

### Task 4 · Hotel prices and nearby alternatives

```powershell
$checkIn = (Get-Date).AddDays(14).ToString('yyyy-MM-dd')
& $python -X utf8 -m src.t4_hotels $checkIn --nights 2 --guests 2 --budget 200 --mode live
& $python -X utf8 -m src.t4_hotels $checkIn --nights 2 --guests 2 --budget 200 --mode cached --no-export
```

Run both commands with the same stay details to compare live fetches with cached quotes. The first command writes `outputs/t4_hotels.csv` and `outputs/t4_nearby.csv` when quotes are available. Chat can also find the cheapest option outside the five neighbourhoods with the most reported incidents for the selected month.

### Task 5 · Assistant and example conversations

Start Streamlit as shown above. To capture the example conversations or try a single request in the terminal, run the commands below. The transcript generator writes `outputs/t5_transcripts.md`.

```powershell
& $python -X utf8 scripts/make_transcripts.py
& $python -X utf8 scripts/try_assistant.py "What incident reports are there in Capitol Hill?"
```

### Task 6 · Best month to visit

```powershell
& $python -X utf8 -m src.t6_best_month
```

Writes `outputs/t6_best_months.csv`. The score weights closeness to 70°F at 70% and lower historical incident totals at 30% after normalizing both measures.

### Task 7 · End-to-end assistant evaluation

```powershell
& $python -X utf8 scripts/evaluate.py
```

Uses the labelled requests in `tests/test_requests.json` and writes `outputs/t7_evaluation.csv` and `outputs/t7_failure_analysis.md`. The CSV records parsed fields, response behavior, number checks, elapsed time, and actual API attempts. Add `--hotel-limit 12` to evaluate with the smaller demo sample.

### Task 8 · Attractions and neighbourhood recommendations

```powershell
& $python -X utf8 -m src.t8_attractions
& $python -X utf8 -m src.t8_places July December --budget 200
```

The first command fetches or reuses the Overpass attraction data and writes `outputs/t8_attractions_base.csv`. The second combines the attractions, incident outlook, and Task 4 hotel snapshot to write the month-specific attraction and neighbourhood CSVs and number-checked Markdown summaries. Map results use quotes for the stay selected in the app. Map and attraction data are © OpenStreetMap contributors.

## Tests and local files

```powershell
& $python -m unittest discover -s tests
& $python -X utf8 tests/smoke_test.py
```

The smoke tests use Groq and may request hotel quotes when the required stay is absent from the cache. Update the sample check-in dates once they expire. The provider response cache is under `cache/`. Keep `.env` and the full raw incident Parquet out of the submission.
