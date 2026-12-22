# JolSense | Paired route recommendation PoC

Karima Shurenova and Aisha Yerbolat · SE-2405

This Python component tests whether adding a vehicle operating state can change a route choice while weather and road inputs remain identical. The key implementation risk is accidentally exposing telemetry to the baseline or changing the original experiment during integration.

A uses only weather and candidate routes. B adds the supplied vehicle condition. Both apply the same constructed road restrictions and weather costs. For a cold engine, B excludes sustained high-load routes and adds five model cost units for moderate load. Ties use route ID after rounding totals to six decimal places. Costs are model values. Road events and loads are constructed assumptions. This benchmark cannot establish actual safety, journey times or diagnostic accuracy.

## Original Colab notebook

The original experiment is in `notebooks/JolSense_Astana_Experiments.ipynb`. Open it in Colab and upload the original KIT archive as `10.35097-1130.zip` to the Colab working directory before running all cells. The API and tests below use exported examples and run without the raw archive.

## Install and run

Use Python 3.12. Run from the folder containing this README and requirements.txt. All examples use the virtual environment directly. Installation needs internet access. Tests and recommendations work offline.

Windows PowerShell

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m uvicorn src.main:app --reload
```

Linux or macOS

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m uvicorn src.main:app --reload
```

## Demonstrate S01

Open [Swagger UI](http://127.0.0.1:8000/docs), expand POST /recommend and select **Try it out**. Replace the request body with this S01 input and select **Execute**.

```json
{
  "configuration": "A",
  "scenario_id": "S01",
  "weather": {
    "snowfall": 0.0,
    "temperature_2m": -6.9,
    "precipitation": 0.0,
    "wind_gusts_10m": 26.6
  },
  "candidate_routes": [
    {
      "route_id": "R1",
      "base_minutes": 10.356666666666666,
      "road_case": "free_high"
    },
    {
      "route_id": "R2",
      "base_minutes": 11.610000000000001,
      "road_case": "free"
    }
  ],
  "telemetry": {
    "state": "cold",
    "coolant_c": 30.0,
    "rpm_median": 933.0,
    "speed_kmh_median": 8.0
  }
}
```

A returns HTTP 200 with status `route` and R1 at 10.356667. Change only configuration to B and execute again. R1 is excluded for high load during cold operation. R2 wins at 11.61. Inspect `reason` and `costs` for the explanation. Stop the server with Ctrl+C.

- Supply hourly snowfall in cm, temperature in °C, precipitation in mm and gusts in km/h. Send route durations in minutes and a road_case key from ROAD_PROFILES.
- Omit weather or use null for unavailable weather. Use the literal road profile `unknown` for withheld road status. Both return `insufficient_information`.
- Omit telemetry or use null when unavailable. A still runs and B returns `insufficient_information`. When supplied, send the complete four-field summary. The endpoint trusts the precomputed state. It does not infer state from a single temperature.
- Fully blocked routes return `no_route`. For non-route decisions route_id is null and costs is empty. Malformed objects, duplicate route IDs and unrecognized profile names return HTTP 422 at the API boundary.

## Implementation and evidence

| File | Role |
| --- | --- |
| src/main.py | Validates JSON, builds the selected input view, runs the engine and returns JSON |
| src/recommender.py | Notebook profiles, settings, isolated views, recommendation, scoring and paired evaluation helpers |
| src/telemetry_cleaner.py | Offline KIT ZIP processing and SHA-256 audit |
| tests/test_recommender.py | Pilot, reference, isolation, penalty, missing input, restriction, cleaner and HTTP checks |
| tests/fixtures/ | Four unchanged JSON exports from the authors' JolSense results archive |
| docs/ai-log.md | Key prompt record template |

The tests compare all 56 main outputs from 28 cases to the original status, route ID, reason, costs and reference score. Two pilot cases are checked separately. Scoring gives 2 for preferred, 1 for acceptable and 0 otherwise. Non-route and missing-reference outcomes are unscored. Reference labels never enter the decision function. Passing regression tests establishes reproducibility against the saved examples. It does not independently validate the reference labels.

For PA2, capture the pytest summary and both S01 responses with the commit ID. Distinguish prior research assets from the new API, modules and tests. The HTTP path starts at supplied JSON. Live OBD-II, weather retrieval, route generation and the mobile UI are outside this demonstration.

## Optional offline cleaning

Download the original KIT ZIP separately. From a Python session in this directory, use the following code with your local archive path.

```python
from src.telemetry_cleaner import clean_kit
audit, windows = clean_kit("10.35097-1130.zip")
audit.to_csv("kit_cleaning_audit.csv", index=False)
windows.to_csv("kit_operating_windows.csv", index=False)
```

The cleaner hashes CSV bytes, screens duplicate and measurement-error files, validates rows and drops all repeated timestamps. Each 30-second window needs at least 20 active samples at 500 RPM or above spanning at least 20 seconds. Cold requires median coolant ≤45 °C and maximum ≤50 °C. Warm requires median 80–105 °C, minimum ≥75 °C and maximum ≤110 °C. Other windows are skipped. The automated cleaner test uses synthetic CSV data. Never commit private trip data, credentials or your virtual environment.

## Sources and licences

- Shurenova and Yerbolat, *JolSense paired route recommendation experiment*. Original notebook logic reformatted into modules. The frozen scenarios, settings, rubric and expected results preserve the supplied exports.
- Marc Weber (2023), [Automotive OBD-II Dataset](https://doi.org/10.35097/1130), KIT, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The scenarios use filtered, aggregated windows from one SEAT Leon recorded in Germany.
- [Open-Meteo Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Selected Astana-area hours in January and February 2025. Contains modified Copernicus Climate Change Service information, [ERA5 hourly data on single levels](https://doi.org/10.24381/cds.adbb2d47), accessed via Open-Meteo. Neither the European Commission nor ECMWF is responsible for this use.
- Route candidates and durations derived from the [FOSSGIS OSRM service](https://routing.openstreetmap.de/about.html), 14 November 2026 snapshot. Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). [Fix the map](https://www.openstreetmap.org/fixthemap). The map and weather dates differ.
- Python dependencies are pinned in requirements.txt. BSD licences apply to [pandas](https://pandas.pydata.org/), [NumPy](https://numpy.org/), [SciPy](https://scipy.org/), [Uvicorn](https://www.uvicorn.org/), [Starlette](https://www.starlette.io/) and [HTTPX](https://www.python-httpx.org/). MIT licences apply to [FastAPI](https://fastapi.tiangolo.com/), [Pydantic](https://docs.pydantic.dev/) and [pytest](https://docs.pytest.org/).

## AI Use Statement

## AI Use Statement

OpenAI ChatGPT supported requirements drafting, technical-document structure, prototype code and test preparation, diagrams, consistency checks, and English grammar and spelling. The report combines that assistance with the supplied notebook, repository, reference data and team execution evidence. The authors remain responsible for source accuracy, code understanding, verification and final submission. Key prompts and affected work are recorded in the accompanying docs/ai-log.md, which must be committed to the submission repository.


Key prompts are retained in [docs/ai-log.md](docs/ai-log.md).
