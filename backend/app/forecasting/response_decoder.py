"""Decode a structured one-step forecast response into a strict candidate."""
from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError

from app.forecasting.forecast_validator import ForecastStepCandidate


class ForecastResponseDecodeError(ValueError):
    """Raised when a provider response is not the required strict JSON object."""


def _reject_nonstandard_constant(value: str) -> None:
    raise ValueError(f"Non-standard JSON numeric constant is not allowed: {value}.")


class ForecastResponseDecoder:
    """Parse JSON or a decoded object; never scrape forecast values from prose."""

    def decode(self, response: str | bytes | dict[str, Any]) -> ForecastStepCandidate:
        if isinstance(response, bytes):
            try:
                response = response.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ForecastResponseDecodeError("Response must be UTF-8 JSON.") from exc
        if isinstance(response, str):
            try:
                payload = json.loads(
                    response,
                    parse_constant=_reject_nonstandard_constant,
                )
            except (json.JSONDecodeError, ValueError) as exc:
                raise ForecastResponseDecodeError("Response is not strict valid JSON.") from exc
        elif isinstance(response, dict):
            payload = response
        else:
            raise ForecastResponseDecodeError("Response must be a JSON object.")

        if not isinstance(payload, dict):
            raise ForecastResponseDecodeError("Top-level response must be a JSON object.")
        try:
            return ForecastStepCandidate.model_validate(payload)
        except ValidationError as exc:
            raise ForecastResponseDecodeError(
                "Response does not match the one-step forecast schema."
            ) from exc
