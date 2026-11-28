"""Deterministic validation for one Gemini-produced forecast candle.

This validates structure and numerical candle invariants only. It does not
measure predictive accuracy and never repairs model output.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("Forecast timestamps must include a timezone.")
    return value.astimezone(timezone.utc)


class ForecastStepCandidate(BaseModel):
    """Strict, provider-neutral candidate returned for exactly one step."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    step: int = Field(ge=1)
    open: float
    high: float
    low: float
    close: float
    volume: float | None = None
    scenario_note: str | None = Field(default=None, max_length=240)

    @field_validator("open", "high", "low", "close", "volume")
    @classmethod
    def finite_numeric_values(cls, value: float | None) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool) or not math.isfinite(value):
            raise ValueError("Forecast numeric values must be finite numbers.")
        return value

    @field_validator("scenario_note")
    @classmethod
    def bounded_note(cls, value: str | None) -> str | None:
        if value is not None and len(value.strip()) == 0:
            return None
        return value.strip() if value is not None else None


class PredictedCandle(BaseModel):
    """Canonical predicted record; deliberately distinct from observed candles."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: str = "PREDICTED"
    job_id: str = Field(min_length=1, max_length=128)
    step_index: int = Field(ge=1)
    symbol: str = Field(min_length=1, max_length=40)
    provider: str = Field(min_length=1, max_length=40)
    timeframe: str = Field(min_length=1, max_length=8)
    forecast_origin: datetime
    target_timestamp: datetime
    created_at: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float | None = None
    scenario_note: str | None = Field(default=None, max_length=240)
    model_alias: str = Field(min_length=1, max_length=80)
    model_version: str = Field(min_length=1, max_length=120)
    prompt_version: str = Field(min_length=1, max_length=80)
    schema_version: str = Field(min_length=1, max_length=80)
    validation_status: str = "VALID"

    @field_validator("forecast_origin", "target_timestamp", "created_at")
    @classmethod
    def normalize_timestamps(cls, value: datetime) -> datetime:
        return _utc(value)

    @model_validator(mode="after")
    def validate_predicted_record(self) -> "PredictedCandle":
        if self.status != "PREDICTED":
            raise ValueError("Forecast records must be tagged PREDICTED.")
        if self.validation_status != "VALID":
            raise ValueError("Only validated forecast records may be constructed.")
        if self.target_timestamp <= self.forecast_origin:
            raise ValueError("target_timestamp must be after forecast_origin.")
        values = (self.open, self.high, self.low, self.close)
        if not all(math.isfinite(value) and value > 0 for value in values):
            raise ValueError("OHLC prices must be finite and greater than zero.")
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("high must be >= max(open, close, low).")
        if self.low > min(self.open, self.close, self.high):
            raise ValueError("low must be <= min(open, close, high).")
        if self.volume is not None and (
            not math.isfinite(self.volume) or self.volume < 0
        ):
            raise ValueError("volume must be finite and non-negative.")
        return self


class ForecastStepValidator:
    """Attach trusted job metadata and validate one candidate without repair."""

    def validate(
        self,
        candidate: ForecastStepCandidate,
        *,
        job_id: str,
        expected_step: int,
        symbol: str,
        provider: str,
        timeframe: str,
        forecast_origin: datetime,
        target_timestamp: datetime,
        model_alias: str,
        model_version: str,
        prompt_version: str,
        schema_version: str,
        created_at: datetime | None = None,
    ) -> PredictedCandle:
        if candidate.step != expected_step:
            raise ValueError(
                f"Candidate step {candidate.step} does not match expected step {expected_step}."
            )
        origin = _utc(forecast_origin)
        target = _utc(target_timestamp)
        created = _utc(created_at or datetime.now(timezone.utc))
        if target <= origin:
            raise ValueError("Target timestamp must be after forecast origin.")
        return PredictedCandle(
            job_id=job_id,
            step_index=expected_step,
            symbol=symbol.strip().upper(),
            provider=provider.strip().upper(),
            timeframe=timeframe,
            forecast_origin=origin,
            target_timestamp=target,
            created_at=created,
            open=candidate.open,
            high=candidate.high,
            low=candidate.low,
            close=candidate.close,
            volume=candidate.volume,
            scenario_note=candidate.scenario_note,
            model_alias=model_alias,
            model_version=model_version,
            prompt_version=prompt_version,
            schema_version=schema_version,
        )
