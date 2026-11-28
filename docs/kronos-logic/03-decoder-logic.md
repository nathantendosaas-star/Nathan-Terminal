# Kronos Tokenizer Decoder Logic Specification

**Document type:** Architecture / algorithm specification  
**Status:** Reference specification; implementation not authorized by this document  
**Reference implementation:** [Kronos `KronosTokenizer.decode`](https://github.com/shiyu-coder/Kronos/blob/main/model/kronos.py)  
**Scope:** Reconstruction half of the tokenizer: hierarchical token IDs → quantized representation → learned reconstruction → normalized K-line features.

---

## 1. Purpose

The decoder is the reconstruction component inside the original Kronos tokenizer. It reverses the learned compression path sufficiently to map a generated discrete token sequence back into the tokenizer's normalized numerical feature space.

It is not the same component as the autoregressive Transformer that predicts future token IDs.

The complete original inference chain is:

`historical K-lines → tokenizer encoder → S1/S2 IDs → Kronos predictor → future S1/S2 IDs → tokenizer decoder → normalized K-lines → inverse normalization → forecast candles`

The decoder does not forecast by itself. It cannot infer a future token sequence without a predictor or another valid source of token IDs.

## 2. Required inputs

The decoder receives the generated token IDs in the exact representation expected by the selected tokenizer checkpoint.

Supported conceptual inputs:

- combined code ID per time step; or
- hierarchical pair `(S1_t, S2_t)` per time step when `half=True` is used.

Required metadata:

- tokenizer checkpoint/revision;
- tokenizer configuration;
- `s1_bits` and `s2_bits`;
- bit order and index conversion convention;
- sequence length and target timestamps;
- expected output feature dimension;
- matching normalization statistics held by the forecast pipeline.

Reject tokens from a different tokenizer version. A token ID is not a universal semantic label.

## 3. Stage A — Convert integer IDs back to bits

The reference implementation's `indices_to_bits` converts integer IDs into bit vectors.

For a combined token ID, the decoder:

1. creates a powers-of-two mask over the configured total code dimension;
2. extracts each bit from the integer ID;
3. converts Boolean values into bipolar values `{-1, +1}`;
4. applies the quantization scale used by the tokenizer.

For hierarchical IDs, it extracts the S1 and S2 bit groups separately and concatenates them in the configured order.

The conceptual conversion is:

`bit_i = (token_id AND 2^i) != 0`

Then:

`bipolar_i = +1 if bit_i else -1`

And, when using the reference scaling convention:

`q_i = bipolar_i / sqrt(total_code_dimension)`

**Important:** the bit ordering in the actual implementation is authoritative. Do not reverse, reorder or concatenate S1/S2 differently. A bit-order mismatch creates a valid-looking vector with the wrong learned meaning.

## 4. Stage B — Learned post-quantization projection

The reconstructed quantized vector is mapped back into the tokenizer hidden dimension through a learned linear projection:

`h_0 = Linear(total_code_dimension → d_model)(q)`

This layer is trained jointly with the tokenizer. It is not a fixed mathematical inverse of the encoder projection. The model learns how the binary code should be interpreted in its latent space.

## 5. Stage C — Transformer decoder blocks

The hidden sequence passes through the configured tokenizer decoder Transformer blocks.

These blocks learn to reconstruct the original time-series representation from compressed code vectors. They can use sequence context to improve reconstruction across adjacent time steps.

The reference implementation applies the configured decoder layers and then a final learned projection.

The number of decoder blocks and all dimensions must match the checkpoint. The same trained decoder weights are used for all generated forecast steps in that checkpoint.

## 6. Stage D — Projection to numerical feature dimension

A final learned head maps the hidden state to the original tokenizer input dimension:

`x_reconstructed_norm = Linear(d_model → d_in)(h_final)`

The output shape is conceptually:

`[batch_size, generated_sequence_length, feature_dimension]`

The feature dimension and channel order are checkpoint-defined. If the tokenizer was trained with OHLCVA, the returned channels correspond to that trained order. If amount or volume was absent or treated differently in a particular checkpoint, do not invent those channels.

The output is a reconstruction in the normalized feature space, not yet a price-denominated candle.

## 7. Stage E — Inverse normalization

The decoder itself reconstructs the normalized values. The forecasting pipeline then reverses the preprocessing normalization using the statistics saved from the observed input context.

For each feature (j):

`x_original[:, j] = x_reconstructed_norm[:, j] * sigma_j + mu_j`

Use the exact saved `mu` and `sigma` from the same forecast origin and the same feature order. Never recompute them from generated outputs or future actual candles.

The inverse-normalization stage must also reverse any other checkpoint-specific preprocessing transformations, if present. The exact implementation in the pinned predictor source is authoritative.

## 8. Stage F — Reconstruct candle records

Map the restored feature vector to a timestamped forecast candle.

Each output candle should include:

- instrument/symbol;
- provider/source context;
- timeframe;
- canonical target interval start/end;
- open, high, low, close;
- volume and amount only when supported by the input/checkpoint;
- forecast run ID and step index;
- tokenizer and predictor checkpoint revisions;
- normalization/preprocessing version;
- generated/predicted status;
- data-quality and validation status.

The target timestamp comes from the forecast schedule, not from an arbitrary decoder output. The decoder reconstructs values; Python assigns authoritative time and provenance.

## 9. Stage G — Numerical and OHLC validation

A neural decoder may produce imperfect values. It must not be assumed to return valid candles.

Validate each reconstructed candle:

1. All required values are finite numbers.
2. Prices are positive where the instrument requires positive prices.
3. Volume and amount are non-negative where defined.
4. `high >= max(open, close)`.
5. `low <= min(open, close)`.
6. `high >= low`.
7. Values are within configured instrument-specific sanity bounds.
8. Target timestamp is exactly the expected interval.
9. Sequence contains no duplicate or out-of-order target intervals.

Do not silently repair invalid output by changing high/low/open/close. Either reject the candle, mark the forecast invalid/partial, or apply a separately documented and evaluated post-processing rule. The raw decoder output should remain auditable.

## 10. Reconstruction quality

Tokenizer reconstruction quality is separate from forecast quality.

### 10.1 Reconstruction evaluation

On held-out historical sequences:

1. normalize using the same preprocessing convention;
2. encode the original sequence;
3. decode the resulting token IDs;
4. inverse-normalize;
5. compare reconstruction against original numerical values.

Record per-feature MAE/RMSE, relative error where meaningful, distribution/range preservation, OHLC validity rate and performance by instrument/timeframe.

This isolates compression/reconstruction error from the predictor's forecasting error.

### 10.2 Forecast evaluation

For actual Kronos inference, the predictor generates future IDs before decoding. Compare the decoded future candles with subsequently observed candles using chronological walk-forward evaluation.

Do not confuse:
- tokenizer reconstruction error (encode then decode the same known input); and
- forecasting error (predict future tokens, decode them, then compare with future observations).

Both are required to understand total system behaviour.

## 11. Decoder pseudocode

```python
def decode_forecast(token_ids, tokenizer, normalization, timestamps):
    # token_ids are produced by the matching Kronos predictor.
    assert tokenizer.checkpoint_is_expected()
    assert token_ids.vocabulary_matches(tokenizer.config)

    # Recreate the quantized bipolar vector using exact checkpoint bit order.
    quantized = tokenizer.indices_to_bits(
        token_ids.ids,
        half=token_ids.is_hierarchical_pair,
    )

    # Learned reconstruction path inside KronosTokenizer.decode.
    hidden = tokenizer.post_quant_embed(quantized)
    for layer in tokenizer.decoder:
        hidden = layer(hidden)
    normalized_features = tokenizer.head(hidden)

    # Restore the original feature scale using the immutable input stats.
    features = inverse_normalize(
        normalized_features,
        mean=normalization.mean,
        std=normalization.std,
    )

    candles = attach_canonical_timestamps(features, timestamps)
    validate_finite_values(candles)
    validate_ohlc_constraints(candles)
    return candles
```

This pseudocode explains the stages; the actual call signature and tensor handling must follow the pinned upstream code. The original `KronosTokenizer.decode` implements the bit conversion, post-quantization projection, Transformer decoder and output head. Inverse normalization and final candle validation belong to the surrounding predictor/application pipeline.

## 12. Gemini compatibility boundary

The current Nathan Terminal experiment uses the existing Gemini integration rather than the original Kronos pretrained predictor. In the recommended Gemini mode, Gemini returns numerical OHLCV fields directly under a strict schema. Those values do not pass through the original Kronos tokenizer decoder.

Therefore:

- Do not feed Gemini's numeric OHLCV output into `indices_to_bits`.
- Do not invent token IDs from Gemini JSON and then call the Kronos decoder.
- Do not claim the Kronos decoder has reconstructed a Gemini forecast.
- Do not mix the Gemini path with original Kronos checkpoint IDs.
- Keep the Gemini numerical validation and candle assembly as a separate decoder-free path.

If the project later runs the actual pretrained Kronos tokenizer and predictor, it can use this decoder specification with the exact matching checkpoints. If it remains Gemini-only, this document serves as the reference for the original Kronos reconstruction architecture, not a component to be deployed in the Gemini route.

## 13. Failure handling

Reject decoding when:

- token IDs are outside the expected vocabulary;
- token shape or sequence length is invalid;
- S1/S2 pairing is incomplete;
- tokenizer checkpoint or config is missing;
- bit ordering or token mode is ambiguous;
- decoder output has non-finite values;
- normalization statistics do not match the forecast origin;
- target timestamps do not align with the requested timeframe.

Never substitute random IDs, zero vectors or default normalization statistics to force a successful-looking forecast.

## 14. Acceptance tests

1. Known token IDs produce the expected bipolar bit vectors.
2. Combined and split token modes round-trip correctly under the configured bit convention.
3. Token IDs outside vocabulary bounds are rejected.
4. Decoder output shape equals the configured feature dimension and sequence length.
5. Decoder output is finite for valid test inputs.
6. Encode/decode reconstruction metrics are computed on held-out data.
7. Inverse normalization uses the exact saved input statistics.
8. Candle timestamps are canonical and strictly ordered.
9. Invalid OHLC output is rejected without silent mutation.
10. A tokenizer/decoder revision mismatch is rejected.
11. Gemini numerical outputs bypass the original token decoder.
12. Historical observations and forecast candles remain stored/displayed as separate series.

## 15. Reference sources

- [Kronos repository](https://github.com/shiyu-coder/Kronos)
- [Tokenizer decode implementation](https://github.com/shiyu-coder/Kronos/blob/main/model/kronos.py)
- [BSQ bit/index conversion](https://github.com/shiyu-coder/Kronos/blob/main/model/module.py)
- [Kronos paper](https://arxiv.org/abs/2508.02739)

**Implementation rule:** use a matching tokenizer checkpoint and predictor checkpoint, pin their exact revisions, and preserve the preprocessing configuration. The decoder is a learned neural network—not a generic inverse formula.
