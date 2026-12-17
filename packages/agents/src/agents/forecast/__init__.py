"""Forecast stage: 5-year integrated statements, the monthly budget and a checked commentary."""

from agents.forecast.config import ForecastConfig
from agents.forecast.stage import (
    DriverInput,
    ForecastResult,
    build,
    driver_inputs,
    driver_inputs_from_payload,
    payload,
    run_stage,
    stage_output,
)

__all__ = [
    "DriverInput",
    "ForecastConfig",
    "ForecastResult",
    "build",
    "driver_inputs",
    "driver_inputs_from_payload",
    "payload",
    "run_stage",
    "stage_output",
]
