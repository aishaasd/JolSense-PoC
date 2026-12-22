"""Checks against the authors' frozen notebook exports and synthetic KIT CSVs."""

import asyncio
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

import httpx
import pytest

from src.main import app
from src.recommender import ROAD_PROFILES, SETTINGS, input_view, run_one, score
from src.telemetry_cleaner import clean_kit


def load(name):
    return json.loads(
        (Path(__file__).parent / "fixtures" / f"{name}.json").read_text(
            encoding="utf-8"
        )
    )


cases = load("scenario_register")
rows = load("reference_rubric_frozen")
expected = load("configuration_runs")
by_id = {s["scenario_id"]: s for s in cases}
refs = {r["scenario_id"]: r for r in rows}
main = [s for s in cases if s["split"] == "main"]


def run(sid, label):
    return run_one(input_view(by_id[sid], label), ROAD_PROFILES, SETTINGS)


def test_frozen_inputs():
    locked = load("frozen_inputs_and_settings")
    assert SETTINGS == locked["settings"]
    assert ROAD_PROFILES == locked["road_profiles"]
    for data, key in [(cases, "scenarios_sha256"), (rows, "reference_sha256")]:
        encoded = json.dumps(
            data, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False
        ).encode()
        assert hashlib.sha256(encoded).hexdigest() == locked[key]
    assert len(by_id) == len(cases)
    assert set(refs) == {s["scenario_id"] for s in main}
    assert len(refs) == len(rows) == len(main)
    assert len(expected) == 2 * len(main)
    assert {(e["scenario_id"], e["configuration"]) for e in expected} == {
        (sid, c) for sid in refs for c in "AB"
    }


def test_reference_rules():
    for s in main:
        r = refs[s["scenario_id"]]
        assert set(r["candidate_routes"]) == {
            a["route_id"] for a in s["candidate_routes"]
        }
        assert (
            set(r["preferred_routes"])
            <= set(r["acceptable_routes"])
            <= set(r["candidate_routes"])
        )
        available = (
            s["weather"] is not None
            and s["telemetry"] is not None
            and not any(
                ROAD_PROFILES[a["road_case"]].get("unknown", False)
                for a in s["candidate_routes"]
            )
        )
        assert r["required_inputs_available"] == available
        assert r["reference_status"] == (
            "missing_reference"
            if not available
            else "route"
            if r["acceptable_routes"]
            else "no_route"
        )
        assert r["reference_reason"].strip()


@pytest.mark.parametrize("sid", by_id)
def test_isolation_and_pilots(sid):
    s = by_id[sid]
    a, b = input_view(s, "A"), input_view(s, "B")
    assert set(a) == {"scenario_id", "weather", "candidate_routes"}
    assert "vehicle_condition" in b
    assert a == {k: v for k, v in b.items() if k != "vehicle_condition"}
    assert input_view(dict(s, telemetry=None), "A") == a
    if s["split"] == "pilot":
        assert run(sid, "A")["status"] == run(sid, "B")["status"] == "route"


def test_scores():
    for sid, rid, value in [("S01", "R2", 2), ("S01", "R1", 0), ("S05", "R1", 1)]:
        assert score(dict(status="route", route_id=rid), refs[sid]) == value


def test_cold_high_load():
    assert run("S01", "A")["route_id"] == "R1"
    b = run("S01", "B")
    assert b["route_id"] == "R2" and "R1" not in b["costs"]


def test_moderate_load():
    a, b = [run("S05", c)["costs"]["R1"] for c in "AB"]
    assert a["warmup_penalty"] == 0 and b["warmup_penalty"] == 5
    assert b["total"] == pytest.approx(a["total"] + 5)


def test_missing_and_blocked():
    assert run("S25", "A")["status"] == "route"
    assert run("S25", "B")["status"] == "insufficient_information"
    for c in "AB":
        for sid in ("S26", "S27"):
            assert run(sid, c)["status"] == "insufficient_information"
        out = run("S16", c)
        assert (
            out["status"] == "no_route"
            and out["route_id"] is None
            and out["costs"] == {}
        )


async def post(payload):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.post("/recommend", json=payload)


@pytest.mark.parametrize(
    "record", expected, ids=lambda r: r["scenario_id"] + r["configuration"]
)
def test_notebook_and_endpoint(record):
    sid, c = record["scenario_id"], record["configuration"]
    result = run(sid, c)
    assert result == {k: record[k] for k in ("status", "reason", "route_id", "costs")}
    assert score(result, refs[sid]) == record["score"]
    response = asyncio.run(post(dict(by_id[sid], configuration=c)))
    assert response.status_code == 200
    assert response.json() == result


def test_omitted_inputs():
    payload = dict(by_id["S01"], configuration="A")
    del payload["telemetry"]
    assert asyncio.run(post(payload)).json() == run("S01", "A")
    payload["configuration"] = "B"
    assert asyncio.run(post(payload)).json()["status"] == "insufficient_information"
    del payload["weather"]
    payload["configuration"] = "A"
    assert asyncio.run(post(payload)).json()["status"] == "insufficient_information"


def test_kit_nested_archive(tmp_path):
    header = "Time,Engine Coolant Temperature,Engine RPM,Vehicle Speed Sensor\n"
    data = header
    for i, temp in enumerate([45, 80, 105, 46, 79, 106, 45, 45, 80, 105]):
        for j in range(21):
            t = i * 30 + j
            value = {7: 51, 8: 74, 9: 111}.get(i, temp) if j == 0 else temp
            rpm = 499 if i == 6 else 500
            data += f"00:{t // 60:02}:{t % 60:02},{value},{rpm},0\n"
    raw = data.encode()
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as z:
        z.writestr("2025-01-01.csv", raw)
        z.writestr("copy.csv", raw)
        z.writestr("messfehler.csv", header)
    archive = tmp_path / "kit.zip"
    with ZipFile(archive, "w") as z:
        z.writestr("data/OBD-II-Dataset.zip", buffer.getvalue())
    audit, windows = clean_kit(archive)
    assert list(audit.status) == [
        "screened",
        "duplicate_file",
        "measurement_error_in_filename",
    ]
    assert audit.iloc[0].sha256 == hashlib.sha256(raw).hexdigest()
    assert list(windows.window_index) == [0, 1, 2]
    assert list(windows.state) == ["cold", "warm", "warm"]
