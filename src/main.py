"""HTTP adapter for the frozen JolSense recommendation rules."""

from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel, FiniteFloat, field_validator

from .recommender import ROAD_PROFILES, SETTINGS, input_view, run_one

app = FastAPI(title="JolSense paired route PoC")


class Weather(BaseModel):
    snowfall: FiniteFloat
    temperature_2m: FiniteFloat
    precipitation: FiniteFloat
    wind_gusts_10m: FiniteFloat


class Route(BaseModel):
    route_id: str
    base_minutes: FiniteFloat
    road_case: str

    @field_validator("road_case")
    @classmethod
    def known_profile(cls, value: str) -> str:
        if value not in ROAD_PROFILES:
            raise ValueError(
                "Use a notebook road profile, including 'unknown' for withheld status"
            )
        return value


class Telemetry(BaseModel):
    state: Literal["cold", "warm"]
    coolant_c: FiniteFloat
    rpm_median: FiniteFloat
    speed_kmh_median: FiniteFloat


class Request(BaseModel):
    configuration: Literal["A", "B"]
    scenario_id: str | None = None
    weather: Weather | None = None
    candidate_routes: list[Route]
    telemetry: Telemetry | None = None

    @field_validator("candidate_routes")
    @classmethod
    def distinct_routes(cls, routes: list[Route]) -> list[Route]:
        if len({r.route_id for r in routes}) != len(routes):
            raise ValueError("Duplicate route_id")
        return routes


@app.post("/recommend")
def post_recommend(request: Request) -> dict:
    view = input_view(request.model_dump(), request.configuration)
    return run_one(view, ROAD_PROFILES, SETTINGS)
