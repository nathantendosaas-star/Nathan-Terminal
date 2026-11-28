# Kronos Tokenizer Logic Specification

**Document type:** Architecture / algorithm specification  
**Status:** Reference specification; not implementation approval  
**Reference implementation:** [Kronos `model/kronos.py`](https://github.com/shiyu-coder/Kronos/blob/main/model/kronos.py) and [`model/module.py`](https://github.com/shiyu-coder/Kronos/blob/main/model/module.py)  
**Scope:** The original Kronos continuous-market-data-to-discrete-token pipeline. This document describes the learned tokenizer, not a simple text tokenizer.

---

## 1. Purpose

The Kronos tokenizer converts a sequence of numerical financial K-lines into a compact sequence of hierarchical discrete codes. The predictor learns to forecast those codes. The tokenizer also contains a learned decoder that reconstructs numerical K-line features from predicted codes.

It is not a tokenizer like a language-model word-piece tokenizer. It does not split strings into words. It is a trained neural compression system for multi-dimensional time-series observations.

The tokenizer has two conceptual directions:

1. **Encode:** numerical K-line sequence → continuous hidden representations → binary spherical quantization → discrete token IDs.
2. **Decode:** predicted token IDs → bipolar code vectors → learned reconstruction layers → normalized numerical K-line sequence.

The tokenizer's encoder and decoder weights are learned during tokenizer training. A hand-written Python function that bins prices or formats JSON is not equivalent.

## 2. Inputs and canonical data contract

The original model is designed around K-line records with up to six numerical channels:

| Channel | Meaning | Requirements |
|---|---|---|
| Open | First traded price in the interval | Positive finite number |
| High | Highest traded price in the interval | Positive finite number |
| Low | Lowest traded price in the interval | Positive finite number |
| Close | Last traded price in the interval | Positive finite number |
| Volume | Traded quantity/volume | Non-negative when available |
| Amount | Traded notional/turnover | Non-negative when available |

The exact feature dimension is determined by the loaded tokenizer checkpoint's `d_in` configuration and the training data convention. Do not assume that every checkpoint uses the same input dimension or that amount can be reconstructed if it was not supplied.

### 2.1 Shape contract

The tokenizer's neural input is a floating-point tensor:

`[batch_size, sequence_length, feature_dimension]`

For one instrument, one sequence and six channels, this is conceptually `[1, T, 6]`.

- Batch dimension groups independent sequences.
- Time dimension preserves candle order.
- Feature dimension contains the configured K-line channels.
- Every sequence position represents one interval, not one individual trade tick.

### 2.2 Data integrity before encoding

The upstream data pipeline must establish:

- one instrument and one timeframe per sequence;
- monotonically increasing interval timestamps;
- consistent price and volume units;
- valid OHLC relationships: high ≥ max(open, close), low ≤ min(open, close), high ≥ low;
- no duplicate interval records;
- explicit treatment of missing intervals;
- consistent final/closed candle policy;
- finite values only.

Do not silently fill missing market observations with fabricated candles. If a gap is filled by an explicitly documented preprocessing policy, retain a quality flag outside the six numerical channels.

## 3. Normalization and timestamp handling

Normalization is part of the complete forecasting pipeline, but it is important to distinguish the predictor's preprocessing from the tokenizer neural network itself.

The reference predictor performs per-sequence/per-feature normalization before calling the tokenizer. Its implementation computes feature-wise statistics over the input lookback, standardizes values, and later applies the saved statistics to reconstructed outputs. The exact epsilon, clipping and missing-value behaviour must be taken from the pinned upstream implementation/checkpoint version used by the project; do not independently change them and still claim checkpoint compatibility.

Conceptually, for feature (j):

`mu_j = mean(x[:, j])`  
`sigma_j = std(x[:, j])`  
`x_norm[:, j] = (x[:, j] - mu_j) / max(sigma_j, epsilon)`

Implementation requirements:

1. Compute statistics from the permitted historical input window only.
2. Save the exact statistics with the forecast job.
3. Apply the same normalization convention used during pretraining.
4. Handle near-constant features with the checkpoint's epsilon convention.
5. Apply clipping only if the reference preprocessing does so.
6. Never calculate normalization statistics using future ground-truth candles.
7. Retain feature order and units as versioned metadata.

The predictor also uses timestamps for temporal embeddings. Timestamp features are not interchangeable with OHLCV channels. Preserve timezone and interval semantics, then create the exact temporal stamp representation expected by the selected checkpoint.

## 4. Learned encoder

The reference `KronosTokenizer` in `model/kronos.py` performs these operations for each time step:

### Stage A — Feature projection

A learned linear layer maps the input feature vector into the tokenizer's hidden dimension:

`h_0 = Linear(d_in → d_model)(x_norm)`

This lets the model represent the joint relationships among open, high, low, close, volume and amount in a shared latent space.

### Stage B — Temporal encoder blocks

The hidden sequence passes through the configured Transformer encoder blocks. Each block can use self-attention to combine information across time steps, together with feed-forward and residual processing.

The purpose is to encode both:
- within-candle relationships among numerical channels; and
- across-candle context such as movement, volatility and recurring local structure.

The number of layers, hidden width, head count, dropout and other dimensions are checkpoint configuration, not values to guess at runtime.

### Stage C — Projection into quantization space

A learned projection maps the hidden representation to the binary-code dimension:

`z = Linear(d_model → s1_bits + s2_bits)(h)`

The projected vector is normalized by the BSQ module before binary quantization.

## 5. Binary Spherical Quantization (BSQ)

Kronos uses Binary Spherical Quantization to transform continuous latent vectors into compact bipolar codes.

### 5.1 Normalize latent vector

The BSQ layer applies L2 normalization along the final embedding dimension:

`z_unit = normalize(z, dim=-1)`

This constrains the latent vector to a unit-length direction. Quantization then represents that direction with a fixed-length binary pattern.

### 5.2 Sign quantization

Each latent component is assigned a sign:

`q_i = +1 when z_unit_i > 0, otherwise -1`

The result is a bipolar vector whose components belong to `{-1, +1}`. In the reference implementation, a straight-through estimator is used so that gradients can pass through the hard sign operation during training.

### 5.3 Scale and binary representation

When L2 scaling is enabled, the quantized vector is scaled by:

`q_scaled = q / sqrt(codebook_dimension)`

The bipolar bits are converted into integer IDs using powers-of-two weights. The precise bit order is defined by the implementation; it must not be changed casually because token IDs would no longer match the pretrained predictor vocabulary.

### 5.4 Hierarchical split

The full code has two parts:

- **S1 (coarse / first code):** the first `s1_bits` components.
- **S2 (fine / second code):** the remaining `s2_bits` components.

The code dimensions and resulting vocabulary sizes are:

`S1 vocabulary = 2 ^ s1_bits`  
`S2 vocabulary = 2 ^ s2_bits`

For a common 10-bit + 10-bit configuration, each part has 1,024 possible IDs. This is a configuration example, not a universal constant. Read the actual values from the selected tokenizer checkpoint.

The pair `(S1_t, S2_t)` describes the quantized representation for time step `t`. S1 is the first hierarchical code; S2 supplies additional detail.

### 5.5 Why two levels?

The split creates a hierarchical representation rather than one undifferentiated ID. The predictor can model the coarse component first and then model the fine component conditioned on the coarse result. This is the dependency used by the original Kronos predictor.

## 6. Encoder output contract

The public encode operation returns discrete indices. Depending on the configured mode, it can return:

- one combined token ID per time step; or
- a pair of IDs `(S1_t, S2_t)` per time step.

The original predictor consumes the hierarchical pair. Keep the two IDs aligned to the same candle timestamp and preserve their ordering.

A valid encoded sequence must include metadata alongside the IDs:

- tokenizer repository and exact checkpoint revision;
- tokenizer configuration and checksum;
- feature schema/version and channel order;
- normalization statistics or a reference to the immutable preprocessing snapshot;
- instrument, timeframe and interval timestamps;
- whether IDs are combined or split;
- data-quality flags and source provenance.

Never treat token IDs as human-readable price values. An ID has meaning only relative to the exact trained tokenizer checkpoint and its bit-order/configuration.

## 7. Decoder relationship

The decoder is not an optional unrelated utility. It is the reverse learned half of the tokenizer and is specified in [03 — Decoder Logic](./03-decoder-logic.md).

The decoder reconstructs normalized numerical features from the quantized code representation. The forecast pipeline must then apply the saved inverse-normalization statistics to recover the original scale.

The decoder cannot correctly interpret arbitrary integers from an unrelated encoder. Tokenizer and decoder weights must be a matched checkpoint pair.

## 8. Training-time objectives (why the codes are useful)

The reference BSQ implementation includes objectives that encourage useful quantization:

- **Commitment loss:** encourages the continuous latent representation to remain close to its quantized representation.
- **Entropy-related terms:** balance per-sample information usage and codebook/code diversity so the model does not collapse into using only a tiny subset of codes.
- **Straight-through gradient estimation:** allows the encoder to be optimized despite the hard sign operation.

These are tokenizer-training concerns. They are not recalculated as part of ordinary inference in the same way as training, and they do not mean that an inference-time Python encoder can learn new token meanings.

## 9. Inference algorithm

High-level reference flow:

```text
closed K-line sequence
        |
        v
validate order, units, OHLC integrity
        |
        v
apply checkpoint-compatible normalization
        |
        v
tensor [batch, time, features]
        |
        v
learned input projection
        |
        v
Transformer encoder blocks
        |
        v
projection to quantization dimensions
        |
        v
L2 normalization
        |
        v
binary sign quantization (BSQ)
        |
        v
split / encode S1 and S2 IDs
        |
        v
hierarchical token sequence + timestamps
```

## 10. Critical distinction for Nathan Terminal's Gemini design

The project currently plans to use the existing Gemini API integration for cloud forecasting rather than the original Kronos pretrained predictor. This creates two possible, materially different architectures:

### Option A — Actual Kronos tokenizer + actual Kronos predictor

- Load the matching pretrained Kronos tokenizer and predictor checkpoints.
- Encode normalized K-line sequences into the exact S1/S2 IDs.
- Let the pretrained Kronos Transformer predict S1/S2 token IDs.
- Use the matched tokenizer decoder to reconstruct numerical K-line features.
- Inverse-normalize and validate the reconstructed candles.

This is the architecture that can accurately be called original Kronos inference.

### Option B — Gemini-based Kronos-inspired pipeline

- Python deterministically prepares structured market records and numerical features.
- Gemini receives those records in a documented structured prompt/schema.
- Gemini returns a one-step numerical forecast.
- Python validates the result and advances the sequential horizon.

This is **not** the original Kronos tokenizer pipeline. Gemini does not automatically understand the learned semantics of Kronos BSQ token IDs, and JSON serialization or custom integer bins do not recreate the trained encoder. If Gemini is used as the predictor, do not send opaque Kronos IDs unless a tested method gives Gemini their meaning. Prefer a clearly versioned numerical record representation for the Gemini path.

The two modes must have separate names, configuration, evaluation and output provenance. Never mix token IDs from one tokenizer revision with another predictor or decoder.

## 11. Failure handling

Reject or quarantine input when:

- required OHLC fields are missing;
- values are NaN, infinite, non-numeric or outside valid domain;
- timestamps are duplicated, unordered or inconsistent with timeframe;
- the input feature dimension differs from the checkpoint;
- tokenizer configuration/checksum does not match the expected model;
- normalization statistics are unavailable or invalid;
- a partial candle is supplied where only closed candles are allowed.

Do not silently repair invalid data and then present the result as a normal model prediction.

## 12. Acceptance tests

A future implementation must demonstrate:

1. Known valid input produces the expected tensor shape and finite values.
2. Encode output has the configured sequence length and legal S1/S2 ranges.
3. Identical input, preprocessing version and checkpoint produce reproducible token IDs in deterministic inference mode.
4. Changing feature order is detected, not silently accepted.
5. A tokenizer/decoder checkpoint mismatch is rejected.
6. Encode → decode reconstruction error is measured on a held-out dataset.
7. Missing, stale, duplicate and malformed candles are handled explicitly.
8. No future observations leak into normalization or encoding.
9. Token IDs retain timestamps and instrument/timeframe provenance.
10. The Gemini route does not claim to be the original Kronos token route.

## 13. Reference sources

- [Kronos repository](https://github.com/shiyu-coder/Kronos)
- [Tokenizer and model implementation](https://github.com/shiyu-coder/Kronos/blob/main/model/kronos.py)
- [BSQ and Transformer components](https://github.com/shiyu-coder/Kronos/blob/main/model/module.py)
- [Kronos research paper](https://arxiv.org/abs/2508.02739)

**Implementation rule:** pin the upstream commit and Hugging Face checkpoint revisions before coding. This specification explains the architecture; the pinned source and checkpoint configuration are the executable authority.
