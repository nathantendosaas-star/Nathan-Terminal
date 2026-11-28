# Kronos Predictor Logic Specification

**Document type:** Architecture / algorithm specification  
**Status:** Reference specification; implementation not authorized by this document  
**Reference implementation:** [Kronos `model/kronos.py`](https://github.com/shiyu-coder/Kronos/blob/main/model/kronos.py)  
**Project provider choice:** Existing Gemini integration for the cloud-LLM experiment  
**Scope:** How the original Kronos predictor consumes hierarchical tokens and predicts future tokens, plus the explicit boundary for a Gemini-based alternative.

---

## 1. Purpose and terminology

The predictor is the forecasting stage between tokenizer encoding and tokenizer decoding.

In original Kronos:

1. The tokenizer converts historical numerical K-lines into two aligned token streams, S1 and S2.
2. The predictor reads those token streams plus temporal information.
3. A decoder-only Transformer predicts the next S1 code and then the corresponding S2 code conditioned on S1.
4. The generated token pairs are passed to the tokenizer decoder.
5. The decoder reconstructs normalized K-line features, which are inverse-normalized into price/volume units.

The word *decoder* has two different meanings in the original architecture:
- **Predictor's autoregressive Transformer:** predicts the next discrete token IDs.
- **Tokenizer's reconstruction decoder:** converts token IDs back into numerical K-line features.

This document covers the first. The third specification covers the second.

## 2. Inputs to the predictor

For a historical sequence of length (T), the predictor receives:

- `s1_ids`: integer S1 IDs, shape `[batch, T]`;
- `s2_ids`: integer S2 IDs, shape `[batch, T]`;
- `stamp`: temporal stamp representation, shape `[batch, T]`, optional only where supported by the checkpoint;
- `padding_mask`: optional mask for padded positions.

The ID ranges must match the loaded predictor's vocabularies:

`0 <= s1_id < 2^s1_bits`  
`0 <= s2_id < 2^s2_bits`

S1 and S2 at a given sequence position must correspond to the same candle and tokenizer revision.

### 2.1 Temporal context

Kronos adds temporal embeddings so the model can distinguish otherwise similar token patterns occurring at different points in time. The timestamp representation is converted to a temporal embedding and added to the token embedding.

The exact stamp fields and encoding order are checkpoint/code-defined. Do not substitute local-time strings or arbitrary timestamp integers. Use the timestamp feature builder compatible with the pinned upstream implementation.

## 3. Hierarchical token embeddings

The predictor uses a hierarchical embedding module to transform the S1/S2 IDs into the model hidden dimension.

Conceptually:

`e_t = EmbedHierarchical(S1_t, S2_t)`

The two code streams are represented together as one time-step embedding. This gives the Transformer a learned representation of the complete quantized candle state.

Temporal embeddings are added:

`h_t = e_t + TemporalEmbed(stamp_t)`

The sequence then passes through token dropout (relevant to training; disabled/effectively inactive in evaluation mode) and the stacked Transformer blocks.

## 4. Decoder-only Transformer context model

The predictor's main Transformer is causal/autoregressive. At position (t), it can use the permitted history up to (t), not future token positions.

The model applies:

1. hierarchical token embedding;
2. temporal embedding addition;
3. configured token dropout;
4. repeated Transformer blocks;
5. final RMS normalization;
6. output heads for hierarchical token prediction.

The reference modules include Transformer attention with rotary positional embedding (RoPE), feed-forward processing, residual connections and normalization. The exact layer count, hidden dimension, attention heads and dropout are read from the checkpoint configuration.

### 4.1 Causal rule

The forecasting context must never contain future observed tokens. Padding masks must not accidentally expose padded or future positions. Training and inference must use the same temporal ordering convention.

## 5. Hierarchical prediction: S1 first, S2 second

Kronos does not treat the two token IDs as unrelated outputs. It factorizes the next-step distribution hierarchically:

`P(S1_t, S2_t | history) = P(S1_t | history) × P(S2_t | history, S1_t)`

### Stage A — Coarse S1 distribution

The final Transformer representation is passed to the S1 output head, producing logits over the S1 vocabulary:

`logits_S1 = Head_S1(context)`

A softmax converts logits to probabilities. A decoding policy selects an S1 ID, using the configured sampling/selection parameters.

### Stage B — Conditioned S2 distribution

The selected S1 ID is embedded. A dependency-aware layer combines this sibling/coarse embedding with the Transformer context. The conditional S2 head then produces logits over the S2 vocabulary:

`logits_S2 = Head_S2(DependencyLayer(context, Embed_S1(selected_S1)))`

A decoding policy selects the S2 ID.

This conditional stage is essential: S2 is predicted with knowledge of the S1 choice. Predicting both IDs independently would not reproduce the original hierarchical dependency.

### 5.1 Teacher forcing

During training, the implementation can condition S2 on the ground-truth S1 target (teacher forcing). During inference, it conditions S2 on the S1 ID selected by the model. Never use future ground-truth S1 values during validation or live inference.

## 6. Sampling and forecast paths

The predictor can sample token IDs from the output distributions. Common controls include:

- temperature (T): adjusts distribution sharpness;
- top-p (nucleus sampling): restricts sampling to a probability-mass subset;
- sample count: number of forecast paths generated.

These parameters must be explicit configuration, logged with each run and evaluated on validation data. Do not present temperature or top-p as a calibrated probability of market direction.

A multi-sample forecast may decode several possible paths. If the application averages numerical outputs, document exactly how and at what stage the aggregation occurs. An average of OHLCV paths is not necessarily a valid sampled path and may need OHLC constraint validation.

## 7. Multi-step forecasting loop

The original predictor generates a future token sequence autoregressively. At each next time step:

1. Use all historical token pairs and previously generated future token pairs.
2. Build the correct temporal stamp for the next target interval.
3. Run the predictor to obtain S1 logits.
4. Select/sample S1.
5. Condition the S2 head on the selected S1.
6. Select/sample S2.
7. Append the pair to the generated token history.
8. Repeat until the requested prediction length is reached.

The maximum context length is checkpoint-specific. The model zoo lists different context capacities for different Kronos checkpoints; do not hardcode one global value. Enforce the loaded checkpoint's context limit and its supported generation length.

For a forecast of (H) intervals, the output must contain exactly (H) aligned pairs (or explicitly report partial completion). The target timestamps are generated from the selected instrument timeframe and the last observed interval using a calendar policy appropriate to that market. Do not blindly assume every market trades continuously.

## 8. Output contract to the tokenizer decoder

The predictor returns generated token IDs, not OHLCV values:

| Field | Description |
|---|---|
| `s1_ids` | Generated coarse token IDs |
| `s2_ids` | Generated conditional fine token IDs |
| `target_timestamps` | Timestamp for each generated step |
| `checkpoint_id` | Exact predictor checkpoint/revision |
| `tokenizer_id` | Required matching tokenizer checkpoint/revision |
| `sampling_config` | Temperature, top-p, sample count and selection policy |
| `context_origin` | Last observed timestamp used as forecast origin |
| `run_id` | Immutable forecast run identifier |

The predictor must not output arbitrary token IDs outside their vocabularies. The downstream tokenizer decoder must verify compatibility before reconstructing values.

## 9. Original Kronos versus Nathan Terminal Gemini mode

The project has selected the existing Gemini integration for its cloud-LLM experiment. This must be documented honestly.

### 9.1 Original Kronos mode

Original Kronos uses a purpose-trained Transformer with learned token embeddings, temporal embeddings, hierarchical S1/S2 heads and pretrained weights. It predicts the tokenizer's discrete vocabulary directly.

### 9.2 Gemini-based mode

Gemini is a general-purpose cloud model accessed through an API. It does not become the Kronos predictor merely because the prompt mentions Kronos, and it does not automatically possess the trained semantics of the S1/S2 token vocabulary.

For the Gemini mode, the recommended contract is therefore:

1. Python receives normalized, timestamped market records and deterministic numerical features.
2. Python builds a bounded, versioned context with units, instrument, timeframe and quality flags.
3. Gemini is asked for exactly one next-interval numerical forecast using a strict structured-output schema.
4. Python parses and validates the response.
5. Only a valid forecast is appended as a **predicted** record.
6. The next Gemini request receives the original immutable observed history plus prior validated predicted steps.
7. Repeat until horizon completion or a bounded failure.

This is a sequential, Kronos-inspired LLM forecasting experiment. It is not the original Kronos S1/S2 prediction process, and the original BSQ tokenizer decoder is not applicable to arbitrary Gemini-generated OHLCV numbers.

If a future experiment asks Gemini to produce S1/S2 IDs, it must first establish and test a faithful mapping from the exact tokenizer checkpoint to Gemini's input/output. Opaque IDs without their learned embedding space are not meaningful to a general LLM. Do not claim compatibility based on integer range checks alone.

### 9.3 Gemini structured output contract (proposed)

The Gemini response for one step should contain only the agreed schema, for example:

```json
{
  "target_timestamp": "2026-11-28T16:00:00Z",
  "open": 0.0,
  "high": 0.0,
  "low": 0.0,
  "close": 0.0,
  "volume": 0.0,
  "amount": null,
  "reasoning_summary": "Short, non-authoritative explanation",
  "limitations": []
}
```

This is an illustrative contract, not an assertion about the currently enabled Gemini model's exact API schema. Confirm the exact Gemini API model identifier, structured-output support, quotas, context limits, latency and pricing before implementation. Do not expose chain-of-thought; store only a concise rationale or explanation intended for the product.

Python, not Gemini, assigns the canonical target timestamp and authoritative data provenance. The model-supplied timestamp is checked or discarded.

## 10. Python orchestration responsibilities

Python owns all deterministic controls:

- freeze immutable observed input snapshot;
- enforce instrument/timeframe/context bounds;
- calculate and version deterministic features;
- construct Gemini request or original Kronos model input;
- validate provider response schema;
- validate numeric finiteness and OHLC invariants;
- validate target timestamp and horizon index;
- track each step's provenance and latency;
- append only validated predictions;
- enforce maximum calls, timeouts, retries and cost limits;
- stop on invalid output or stale input;
- persist job and per-step state;
- return historical and predicted series separately.

Gemini must not control risk approval, position sizing, trade execution, provider credentials, SQL, URLs or arbitrary tools.

## 11. Failure and recovery rules

- A timeout or rate limit may be retried only within configured bounded retry policy.
- Invalid structured output is not appended to context.
- A failed step stops the sequence or returns an explicitly marked partial forecast; do not fabricate the missing step.
- A changed market snapshot does not silently rewrite an in-progress job's original forecast origin.
- Duplicate job requests should be idempotent.
- A forecast job must have explicit states such as queued, running, completed, partial, failed and cancelled.
- Persist model/provider name, model version, prompt/schema version and request metadata without storing secrets.
- Do not let a later model call alter already validated earlier steps without starting a new forecast version.

## 12. Evaluation requirements

Evaluate the Gemini path independently from original Kronos. Compare against simple baselines and, where feasible, the actual Kronos-mini model.

Use chronological walk-forward evaluation with no future leakage. Record at least:

- close-price MAE/RMSE and return error;
- open/high/low error;
- directional accuracy with a defined neutral band;
- range and volatility error;
- invalid-output rate;
- forecast completion rate;
- per-step latency and total horizon latency;
- API calls, token usage and estimated cost per forecast;
- performance by asset, timeframe, regime and horizon step.

A convincing narrative or confident explanation is not a performance metric. Release only if the forecast improves on relevant baselines out of sample and satisfies cost, latency and reliability limits.

## 13. Acceptance tests

1. Original Kronos predictor accepts only compatible S1/S2 IDs and timestamps.
2. S1 and S2 outputs are legal vocabulary IDs.
3. S2 prediction is conditioned on the selected S1.
4. No future target tokens leak into model context.
5. Context limits are enforced from checkpoint metadata.
6. Generated token pairs align with exact future timestamps.
7. Gemini output conforms to the strict one-step schema.
8. Invalid Gemini output is rejected and never fed into the next step.
9. Each next step includes immutable observed history plus validated prior predictions.
10. Horizon length, retry count, latency and cost limits are enforced.
11. Gemini mode is labelled Kronos-inspired and never presented as original pretrained Kronos.
12. Risk engine and manual-only Trade Desk remain independent.

## 14. Reference sources

- [Kronos repository](https://github.com/shiyu-coder/Kronos)
- [Original predictor/tokenizer source](https://github.com/shiyu-coder/Kronos/blob/main/model/kronos.py)
- [Kronos paper](https://arxiv.org/abs/2508.02739)
- [Gemini API documentation](https://ai.google.dev/gemini-api/docs)

**Implementation rule:** pin exact Kronos and Gemini versions, schemas and limits before implementation. The Gemini design is an alternative forecast engine, not a drop-in replacement for the original learned predictor.
