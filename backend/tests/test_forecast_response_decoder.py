import unittest
from datetime import datetime, timedelta, timezone

from pydantic import ValidationError

from app.forecasting.forecast_validator import (
    ForecastStepCandidate,
    ForecastStepValidator,
    PredictedCandle,
)
from app.forecasting.response_decoder import (
    ForecastResponseDecodeError,
    ForecastResponseDecoder,
)

BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


class ForecastResponseDecoderTests(unittest.TestCase):
    def setUp(self):
        self.decoder = ForecastResponseDecoder()

    def valid_payload(self):
        return {
            "step": 1,
            "open": 100.1,
            "high": 102.0,
            "low": 99.5,
            "close": 101.4,
            "volume": None,
            "scenario_note": "Illustrative bounded scenario",
        }

    def test_decodes_valid_json_and_dict(self):
        payload = self.valid_payload()
        from_json = self.decoder.decode(__import__("json").dumps(payload))
        from_dict = self.decoder.decode(payload)
        self.assertEqual(from_json, from_dict)
        self.assertIsNone(from_json.volume)

    def test_accepts_utf8_bytes(self):
        import json
        result = self.decoder.decode(json.dumps(self.valid_payload()).encode("utf-8"))
        self.assertEqual(result.step, 1)

    def test_rejects_malformed_json_and_non_json_prose(self):
        for raw in ('{"step":', "The next candle may rise.", "null", "[]"):
            with self.subTest(raw=raw):
                with self.assertRaises(ForecastResponseDecodeError):
                    self.decoder.decode(raw)

    def test_rejects_nan_and_infinity(self):
        for raw in (
            '{"step":1,"open":NaN,"high":2,"low":1,"close":1.5}',
            '{"step":1,"open":1,"high":Infinity,"low":1,"close":1.5}',
        ):
            with self.subTest(raw=raw):
                with self.assertRaises(ForecastResponseDecodeError):
                    self.decoder.decode(raw)

    def test_rejects_missing_fields_wrong_types_and_extra_fields(self):
        payloads = []
        missing = self.valid_payload()
        del missing["close"]
        payloads.append(missing)
        wrong_type = self.valid_payload()
        wrong_type["open"] = "100.1"
        payloads.append(wrong_type)
        extra = self.valid_payload()
        extra["target_timestamp"] = BASE.isoformat()
        payloads.append(extra)
        for payload in payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(ForecastResponseDecodeError):
                    self.decoder.decode(payload)

    def test_rejects_boolean_numeric_values(self):
        payload = self.valid_payload()
        payload["open"] = True
        with self.assertRaises(ForecastResponseDecodeError):
            self.decoder.decode(payload)

    def test_rejects_oversized_scenario_note(self):
        payload = self.valid_payload()
        payload["scenario_note"] = "x" * 241
        with self.assertRaises(ForecastResponseDecodeError):
            self.decoder.decode(payload)


class ForecastStepValidatorTests(unittest.TestCase):
    def setUp(self):
        self.validator = ForecastStepValidator()
        self.candidate = ForecastStepCandidate.model_validate({
            "step": 1, "open": 100.1, "high": 102.0, "low": 99.5,
            "close": 101.4, "volume": None, "scenario_note": None,
        })
        self.metadata = {
            "job_id": "job-123",
            "expected_step": 1,
            "symbol": "btcusdt",
            "provider": "binance_spot",
            "timeframe": "1h",
            "forecast_origin": BASE,
            "target_timestamp": BASE + timedelta(hours=1),
            "model_alias": "gemini-flash",
            "model_version": "gemini-3.8-flash",
            "prompt_version": "forecast-step.v1",
            "schema_version": "forecast-step.v1",
            "created_at": BASE + timedelta(minutes=1),
        }

    def test_assigns_server_metadata_and_marks_predicted(self):
        result = self.validator.validate(self.candidate, **self.metadata)
        self.assertIsInstance(result, PredictedCandle)
        self.assertEqual(result.status, "PREDICTED")
        self.assertEqual(result.validation_status, "VALID")
        self.assertEqual(result.symbol, "BTCUSDT")
        self.assertEqual(result.provider, "BINANCE_SPOT")
        self.assertEqual(result.target_timestamp, BASE + timedelta(hours=1))
        self.assertEqual(result.model_version, "gemini-3.8-flash")
        self.assertIsNone(result.volume)

    def test_rejects_step_mismatch(self):
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.validator.validate(
                self.candidate.model_copy(update={"step": 2}),
                **self.metadata,
            )

    def test_rejects_invalid_ohlc(self):
        invalid_candidates = (
            {"step": 1, "open": 100.1, "high": 99.0, "low": 99.5, "close": 101.4},
            {"step": 1, "open": 100.1, "high": 102.0, "low": 101.5, "close": 101.4},
            {"step": 1, "open": -1.0, "high": 102.0, "low": 99.5, "close": 101.4},
            {"step": 1, "open": 100.1, "high": 102.0, "low": 99.5, "close": 101.4, "volume": -1.0},
        )
        for payload in invalid_candidates:
            with self.subTest(payload=payload):
                with self.assertRaises(ValidationError):
                    candidate = ForecastStepCandidate.model_validate(payload)
                    self.validator.validate(candidate, **self.metadata)

    def test_rejects_naive_or_non_future_timestamps(self):
        with self.assertRaisesRegex(ValueError, "timezone"):
            self.validator.validate(
                self.candidate,
                **{**self.metadata, "target_timestamp": datetime(2026, 1, 1, 1)},
            )
        with self.assertRaisesRegex(ValueError, "after forecast origin"):
            self.validator.validate(
                self.candidate,
                **{**self.metadata, "target_timestamp": BASE},
            )

    def test_model_cannot_supply_or_override_canonical_timestamp(self):
        payload = self.candidate.model_dump()
        payload["target_timestamp"] = BASE + timedelta(days=30)
        with self.assertRaises(ValidationError):
            PredictedCandle(**payload)

    def test_predicted_record_is_immutable(self):
        result = self.validator.validate(self.candidate, **self.metadata)
        with self.assertRaises(ValidationError):
            result.close = 1.0


if __name__ == "__main__":
    unittest.main()
