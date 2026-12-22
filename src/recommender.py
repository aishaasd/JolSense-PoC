from collections import Counter

import pandas as pd
from scipy.stats import binomtest

ROAD_PROFILES = {
    "free": {"label": "passable, maintained/sheltered by scenario assumption"},
    "free_high": {
        "label": "passable but sustained high engine load stipulated",
        "demand": "high",
    },
    "free_mod": {
        "label": "passable with moderate, avoidable load",
        "demand": "moderate",
    },
    "stopgo_mod": {
        "label": "stop-and-go traffic and repeated acceleration",
        "delay": 3,
        "demand": "moderate",
    },
    "closure": {"label": "full closure and detour required", "blocked": True},
    "restriction": {
        "label": "local-access-only restriction applies to study vehicle",
        "blocked": True,
    },
    "incident": {
        "label": "stalled vehicle, passage maintained",
        "delay": 4,
        "road_penalty": 1,
    },
    "snow": {
        "label": "untreated, snow-affected but passable surface",
        "snow_exposed": True,
    },
    "snow_high": {
        "label": "untreated passable snow and sustained high-load requirement",
        "snow_exposed": True,
        "demand": "high",
    },
    "ice_block": {"label": "case stipulates impassable black ice", "blocked": True},
    "potholes": {
        "label": "potholes and uneven pavement, passable",
        "road_penalty": 2.5,
    },
    "work": {
        "label": "narrowed work-zone lanes, passable",
        "delay": 2,
        "road_penalty": 1,
    },
    "lowvis": {
        "label": "visibility reduced by blowing snow, passage maintained",
        "delay": 1,
        "road_penalty": 2,
    },
    "debris_block": {"label": "road debris blocks carriageway", "blocked": True},
    "wind": {"label": "wind-exposed but passable corridor", "wind_exposed": True},
    "wind_high": {
        "label": "wind-exposed corridor with sustained high-load requirement",
        "wind_exposed": True,
        "demand": "high",
    },
    "wind_work": {
        "label": "wind exposure and passable work-zone narrowing",
        "wind_exposed": True,
        "delay": 2,
        "road_penalty": 1,
    },
    "signal_fault": {
        "label": "malfunctioning traffic lights, passage maintained",
        "delay": 3,
        "road_penalty": 1,
    },
    "unknown": {"label": "critical road status withheld", "unknown": True},
}
DEFAULTS = {
    "blocked": False,
    "unknown": False,
    "delay": 0.0,
    "road_penalty": 0.0,
    "snow_exposed": False,
    "wind_exposed": False,
    "demand": "low",
}
SETTINGS = {
    "snow_penalty": 4.0,
    "near_freezing_precip_penalty": 2.0,
    "gust_penalty": 3.0,
    "cold_moderate_load_penalty": 5.0,
    "snow_cutoff_cm": 0.14,
    "gust_cutoff_kmh": 45.0,
    "wet_cutoff_mm": 0.2,
}


def input_view(s, configuration):
    # Physically exclude telemetry from A's input object.
    view = {k: s[k] for k in ("scenario_id", "weather", "candidate_routes")}
    if configuration == "B":
        view["vehicle_condition"] = (
            None
            if s["telemetry"] is None
            else {
                k: s["telemetry"][k]
                for k in ("coolant_c", "rpm_median", "speed_kmh_median", "state")
            }
        )
    return view


def recommend(view, road_profiles, cfg):
    w = view["weather"]
    condition = view.get("vehicle_condition")
    routes = view["candidate_routes"]

    def output(status, reason, route=None, costs=None):
        return dict(status=status, reason=reason, route_id=route, costs=costs or {})

    if w is None or any(
        road_profiles[r["road_case"]].get("unknown", False) for r in routes
    ):
        return output(
            "insufficient_information", "Required weather or road status unavailable"
        )
    if "vehicle_condition" in view and condition is None:
        return output(
            "insufficient_information", "Required vehicle-condition input unavailable"
        )
    cold = condition is not None and condition["state"] == "cold"
    costs, notes = {}, []
    for r in routes:
        p = DEFAULTS | road_profiles[r["road_case"]]
        rid = r["route_id"]
        if p["blocked"] or (cold and p["demand"] == "high"):
            notes.append(
                f"{rid} excluded: "
                + (
                    "constructed road restriction"
                    if p["blocked"]
                    else "constructed sustained high-load requirement during cold operation"
                )
            )
            continue
        adds = {
            "constructed_delay": p["delay"],
            "road_penalty": p["road_penalty"],
            "snow_penalty": cfg["snow_penalty"]
            if p["snow_exposed"] and w["snowfall"] >= cfg["snow_cutoff_cm"]
            else 0.0,
            "near_freezing_precip_penalty": cfg["near_freezing_precip_penalty"]
            if p["snow_exposed"]
            and -2 <= w["temperature_2m"] <= 2
            and w["precipitation"] >= cfg["wet_cutoff_mm"]
            else 0.0,
            "gust_penalty": cfg["gust_penalty"]
            if p["wind_exposed"] and w["wind_gusts_10m"] >= cfg["gust_cutoff_kmh"]
            else 0.0,
            "warmup_penalty": cfg["cold_moderate_load_penalty"]
            if cold and p["demand"] == "moderate"
            else 0.0,
        }
        costs[rid] = {
            "total": round(r["base_minutes"] + sum(adds.values()), 6),
            "base": r["base_minutes"],
            **adds,
        }
    if not costs:
        return output("no_route", " | ".join(notes))
    best = min(costs, key=lambda rid: (costs[rid]["total"], rid))
    active = ", ".join(
        k for k, v in costs[best].items() if k not in ("total", "base") and v
    )
    return output(
        "route",
        f"{best} has lowest model cost. Added factors: {active or 'none'}. "
        + " | ".join(notes),
        best,
        costs,
    )


def run_one(view, road_profiles, settings):
    try:
        out = recommend(view, road_profiles, settings)
        allowed = {r["route_id"] for r in view["candidate_routes"]}
        if out["status"] not in {"route", "no_route", "insufficient_information"} or (
            out["status"] == "route" and out["route_id"] not in allowed
        ):
            return dict(
                status="invalid_output",
                route_id=None,
                reason="Invalid route or status",
                costs={},
            )
        return out
    except Exception as e:
        return dict(
            status="processing_failure",
            route_id=None,
            reason=f"{type(e).__name__}: {e}",
            costs={},
        )


def score(out, ref):
    if out["status"] != "route" or ref["reference_status"] == "missing_reference":
        return None
    if out["route_id"] in ref["preferred_routes"]:
        return 2
    if out["route_id"] in ref["acceptable_routes"]:
        return 1
    return 0


def evaluate(main, refs, profiles, settings=SETTINGS):
    results = []
    for s in main:
        for label in ("A", "B"):
            out = run_one(input_view(s, label), profiles, settings)
            ref = refs[s["scenario_id"]]
            results.append(
                dict(
                    scenario_id=s["scenario_id"],
                    configuration=label,
                    route_set=s["route_set"],
                    weather_regime=s["weather_regime"],
                    vehicle_state=(s["telemetry"] or {}).get("state", "withheld"),
                    **out,
                    score=score(out, ref),
                    reference_status=ref["reference_status"],
                    reference_reason=ref["reference_reason"],
                )
            )
    outputs = pd.DataFrame(results)
    index = outputs.pivot(
        index="scenario_id", columns="configuration", values="score"
    ).rename(columns={"A": "score_A", "B": "score_B"})
    statuses = outputs.pivot(
        index="scenario_id", columns="configuration", values="status"
    ).rename(columns={"A": "status_A", "B": "status_B"})
    pairs = index.join(statuses).join(
        outputs.drop_duplicates("scenario_id").set_index("scenario_id")[
            ["route_set", "weather_regime", "vehicle_state", "reference_status"]
        ]
    )

    def note(r):
        if pd.isna(r.score_A) or pd.isna(r.score_B):
            return "Excluded"
        return (
            "Improved"
            if r.score_B > r.score_A
            else "Worsened"
            if r.score_B < r.score_A
            else "Unchanged"
        )

    pairs["paired_change"] = pairs.apply(note, axis=1)
    pairs["exclusion_reason"] = pairs.apply(
        lambda r: (
            (
                "no full reference"
                if r.reference_status == "missing_reference"
                else "both routes unavailable under reference"
                if r.reference_status == "no_route"
                else f"A={r.status_A}; B={r.status_B}"
            )
            if r.paired_change == "Excluded"
            else ""
        ),
        axis=1,
    )
    paired = pairs[pairs.paired_change != "Excluded"].copy()
    summary = []
    for l in ("A", "B"):
        a = paired[f"score_{l}"]
        counts = Counter(outputs[outputs.configuration == l].status)
        for name, count, n in [
            ("Appropriate", int((a >= 1).sum()), len(a)),
            ("Preferred", int((a == 2).sum()), len(a)),
            ("Unsuitable", int((a == 0).sum()), len(a)),
            ("Processing failure", counts["processing_failure"], len(main)),
            ("Invalid output", counts["invalid_output"], len(main)),
            ("Insufficient information", counts["insufficient_information"], len(main)),
            ("No route", counts["no_route"], len(main)),
            (
                "Correct no-route decision",
                int(
                    (
                        (outputs.configuration == l)
                        & (outputs.status == "no_route")
                        & (outputs.reference_status == "no_route")
                    ).sum()
                ),
                sum(r["reference_status"] == "no_route" for r in refs.values()),
            ),
        ]:
            summary.append(
                dict(
                    configuration=l,
                    metric=name,
                    count=count,
                    denominator=n,
                    percent=100 * count / n if n else None,
                )
            )
    return outputs, pairs, pd.DataFrame(summary)


def conditional_mcnemar(a_only, b_only, independent_pairs=False):
    if not independent_pairs:
        return None
    n = a_only + b_only
    return float(binomtest(b_only, n, 0.5, alternative="greater").pvalue) if n else 1.0
