/**
 * Deterministic Kotlin port of backend/app/analysis/kronos_tokenizer.py.
 *
 * This is deliberately framework-free and has no third-party dependencies.
 * It preserves the Python implementation's token format and summary keys so
 * Android code can integrate it without changing the cloud-side contract.
 *
 * Integration note: move this file into the Android app's chosen package/source
 * set and add a package declaration when integrating. Keep parity tests against
 * the Python implementation before relying on local tokenization in production.
 */
import java.time.Instant
import java.time.OffsetDateTime
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import kotlin.math.abs
import kotlin.math.ln
import kotlin.math.max
import kotlin.math.min
import kotlin.math.round
import kotlin.math.sqrt

object KronosTokenizer {
    val INTERVAL_SECONDS: Map<String, Long> = mapOf(
        "1m" to 60, "3m" to 180, "5m" to 300, "15m" to 900,
        "30m" to 1800, "1h" to 3600, "2h" to 7200, "4h" to 14400,
        "6h" to 21600, "8h" to 28800, "12h" to 43200,
        "1d" to 86400, "3d" to 259200, "1w" to 604800, "1M" to 2592000
    )

    private fun clamp(value: Double, low: Double, high: Double): Double =
        min(high, max(low, value))

    private fun mean(values: List<Double>): Double =
        if (values.isEmpty()) 0.0 else values.sum() / values.size

    private fun std(values: List<Double>, avg: Double): Double {
        if (values.size < 2) return 1e-6
        val variance = values.sumOf { (it - avg) * (it - avg) } / values.size
        return max(sqrt(variance), 1e-6)
    }

    private fun number(value: Any?, default: Double = 0.0): Double =
        when (value) {
            null -> default
            is Number -> value.toDouble()
            is String -> value.toDoubleOrNull() ?: default
            is Boolean -> if (value) 1.0 else 0.0
            else -> default
        }

    private fun required(candle: Map<String, Any?>, key: String): Double {
        require(candle.containsKey(key) && candle[key] != null) { "Candle is missing '$key'." }
        return number(candle[key])
    }

    private fun computeAtr14(candles: List<Map<String, Any?>>): Double {
        require(candles.isNotEmpty()) { "At least one candle is required." }
        if (candles.size < 2) {
            val c = candles[0]
            return max(required(c, "high") - required(c, "low"), required(c, "close") * 0.005)
        }
        val trs = mutableListOf<Double>()
        for (i in 1 until candles.size) {
            val cur = candles[i]
            val prevClose = required(candles[i - 1], "close")
            val high = required(cur, "high")
            val low = required(cur, "low")
            trs += max(high - low, max(abs(high - prevClose), abs(low - prevClose)))
        }
        val period = min(14, trs.size)
        var atr = mean(trs.take(period))
        for (tr in trs.drop(period)) atr = (atr * (period - 1) + tr) / period
        val lastClose = required(candles.last(), "close").let { if (it == 0.0) 1.0 else it }
        return max(atr, lastClose * 0.0005)
    }

    /**
     * Encodes chronological OHLCV candles into normalized coarse + fine K-line tokens.
     * Candle maps require time/open/high/low/close; volume is optional and defaults to 0.
     * Optional technical fields use the same keys as Python's technical.py output.
     */
    fun tokenizeCandles(
        candles: List<Map<String, Any?>>,
        technical: Map<String, Any?>? = null,
        lookback: Int = 60
    ): Map<String, Any?> {
        require(candles.isNotEmpty()) { "At least one candle is required for tokenization." }
        require(lookback > 0) { "lookback must be greater than zero." }

        val windowSize = max(lookback, 20)
        val window = candles.takeLast(windowSize)
        val techAtr = technical?.get("atr_14")
        val atr14 = if (techAtr != null && number(techAtr) > 0.0) number(techAtr) else computeAtr14(window)
        val lastCandle = window.last()
        val lastClose = required(lastCandle, "close")
        val lastTime = lastCandle["time"]?.toString() ?: "null"

        val logReturns = (1 until window.size).map { i ->
            val prevC = max(required(window[i - 1], "close"), 1e-8)
            val curC = max(required(window[i], "close"), 1e-8)
            ln(curC / prevC)
        }
        val retMean = mean(logReturns)
        val retStd = std(logReturns, retMean)

        val volumes = window.map { max(number(it["volume"]), 0.0) }
        val volSlice = volumes.takeLast(20)
        val volMean = mean(volSlice)
        val volStd = std(volSlice, volMean)

        val encodedSlice = window.takeLast(lookback)
        val compactSequence = mutableListOf<String>()
        val baseOffset = window.size - encodedSlice.size

        encodedSlice.forEachIndexed { idx, candle ->
            val o = required(candle, "open")
            val h = required(candle, "high")
            val l = required(candle, "low")
            val c = required(candle, "close")
            val v = max(number(candle["volume"]), 0.0)
            val globalIndex = baseOffset + idx
            val prevC = if (globalIndex > 0) max(required(window[globalIndex - 1], "close"), 1e-8) else max(o, 1e-8)
            val logRet = ln(max(c, 1e-8) / prevC)
            val retZ = pyRound(clamp((logRet - retMean) / retStd, -4.0, 4.0), 2)
            val range = max(h - l, 1e-8)
            val rangeAtr = pyRound(clamp(range / atr14, 0.0, 6.0), 2)
            val body = c - o
            val bodyRatio = pyRound(clamp(body / range, -1.0, 1.0), 2)
            val upperWick = pyRound(clamp((h - max(o, c)) / range, 0.0, 1.0), 2)
            val lowerWick = pyRound(clamp((min(o, c) - l) / range, 0.0, 1.0), 2)
            val volZ = pyRound(clamp((v - volMean) / volStd, -3.0, 5.0), 2)

            val direction = if (abs(body) <= range * 0.1) "DOJI" else if (body > 0) "BULL" else "BEAR"
            val regime = if (rangeAtr >= 1.5) "EXP" else if (rangeAtr <= 0.65) "COMP" else "NORM"
            val offset = idx - encodedSlice.size
            compactSequence += "t$offset|$direction|$regime|rz:${fmt(retZ)}|ra:${fmt(rangeAtr)}|b:${fmt(bodyRatio)}|uw:${fmt(upperWick)}|lw:${fmt(lowerWick)}|vz:${fmt(volZ)}"
        }

        @Suppress("UNCHECKED_CAST")
        val ma = technical?.get("moving_averages") as? Map<String, Any?> ?: emptyMap()
        @Suppress("UNCHECKED_CAST")
        val support = technical?.get("support") as? Map<String, Any?> ?: emptyMap()
        @Suppress("UNCHECKED_CAST")
        val resistance = technical?.get("resistance") as? Map<String, Any?> ?: emptyMap()
        @Suppress("UNCHECKED_CAST")
        val macd = technical?.get("macd") as? Map<String, Any?> ?: emptyMap()

        fun optionalDistance(value: Any?, subtract: Boolean): Double? =
            if (value == null) null else pyRound(
                (if (subtract) lastClose - number(value) else number(value) - lastClose) / atr14, 2
            )

        val indicators = linkedMapOf<String, Any?>(
            "rsi_14" to technical?.get("rsi_14"),
            "macd_histogram" to macd["histogram"],
            "ema20_dist_atr" to optionalDistance(ma["ema_20"], true),
            "ema50_dist_atr" to optionalDistance(ma["ema_50"], true),
            "support_price" to support["price"],
            "support_dist_atr" to optionalDistance(support["price"], true),
            "resistance_price" to resistance["price"],
            "resistance_dist_atr" to optionalDistance(resistance["price"], false),
            "market_structure" to (technical?.get("market_structure") ?: "unknown")
        )

        return linkedMapOf(
            "version" to "kronos-tok-v1",
            "lookback_count" to compactSequence.size,
            "last_close" to lastClose,
            "last_time" to lastTime,
            "atr_14" to pyRound(atr14, 6),
            "atr_pct" to pyRound((atr14 / max(lastClose, 1e-8)) * 100.0, 3),
            "ret_mean" to pyRound(retMean, 6),
            "ret_std" to pyRound(retStd, 6),
            "indicators" to indicators,
            "compact_sequence" to compactSequence
        )
    }

    /**
     * Reconstructs OHLC forecast candles and p10/p90 bands from ATR-normalized model steps.
     * Included because the Python module exposes this companion function as part of
     * the same deterministic tokenization contract.
     */
    fun reconstructForecastCandles(
        rawSteps: List<Map<String, Any?>>,
        tokenizerSummary: Map<String, Any?>,
        interval: String = "1h",
        horizon: Int = 10
    ): Map<String, Any?> {
        require(horizon >= 0) { "horizon must not be negative." }
        val stepSeconds = INTERVAL_SECONDS[interval] ?: 3600L
        val lastClose = number(tokenizerSummary["last_close"])
        val atr = max(number(tokenizerSummary["atr_14"]), lastClose * 0.0005)
        val origin = parseTime(tokenizerSummary["last_time"]?.toString())
        val steps = rawSteps.take(horizon)
        var previousClose = lastClose
        var clampedCount = 0
        val predicted = mutableListOf<Map<String, Any?>>()

        steps.forEachIndexed { index, step ->
            val rawDelta = number(step["delta_close_atr"])
            val deltaAtr = clamp(rawDelta, -2.75, 2.75)
            if (deltaAtr != rawDelta) clampedCount++
            val rawRange = number(step["range_atr"], 1.0).let { if (it == 0.0) 1.0 else it }
            val rangeAtr = clamp(rawRange, 0.2, 3.5)
            if (rangeAtr != rawRange) clampedCount++

            val upperRatio = clamp(number(step["upper_wick_ratio"], 0.2).let { if (it == 0.0) 0.2 else it }, 0.0, 0.8)
            val lowerRatio = clamp(number(step["lower_wick_ratio"], 0.2).let { if (it == 0.0) 0.2 else it }, 0.0, 0.8)
            val open = previousClose
            val close = max(1e-8, previousClose + deltaAtr * atr)
            val body = abs(close - open)
            val totalRange = max(body, rangeAtr * atr)
            val wickBudget = max(0.0, totalRange - body)
            val wickSum = upperRatio + lowerRatio
            val upperWick = if (wickSum > 0) wickBudget * (upperRatio / wickSum) else wickBudget * 0.5
            val lowerWick = if (wickSum > 0) wickBudget * (lowerRatio / wickSum) else wickBudget * 0.5
            val high = max(open, close) + upperWick
            val low = max(1e-8, min(open, close) - lowerWick)

            val cumulativeOffsetAtr = (close - lastClose) / atr
            val rawP10 = step["p10_close_atr"]
            val rawP90 = step["p90_close_atr"]
            val p10Atr = if (rawP10 != null) min(number(rawP10), cumulativeOffsetAtr) else cumulativeOffsetAtr - 0.8 * sqrt((index + 1).toDouble())
            val p90Atr = if (rawP90 != null) max(number(rawP90), cumulativeOffsetAtr) else cumulativeOffsetAtr + 0.8 * sqrt((index + 1).toDouble())
            val p10 = max(1e-8, lastClose + p10Atr * atr)
            val p90 = max(p10, lastClose + p90Atr * atr)

            previousClose = close
            val timestamp = origin.plusSeconds((index + 1) * stepSeconds).toString()
            predicted += linkedMapOf(
                "step" to index + 1,
                "time" to timestamp,
                "open" to pyRound(open, 6),
                "high" to pyRound(high, 6),
                "low" to pyRound(low, 6),
                "close" to pyRound(close, 6),
                "p10" to pyRound(p10, 6),
                "p90" to pyRound(p90, 6),
                "delta_close_atr" to pyRound(deltaAtr, 3)
            )
        }

        val expectedReturn = if (predicted.isNotEmpty() && lastClose != 0.0)
            pyRound(((number(predicted.last()["close"]) - lastClose) / lastClose) * 100.0, 3)
        else 0.0

        return linkedMapOf(
            "candles" to predicted,
            "validation_status" to if (clampedCount > 0) "CLAMPED" else "VALIDATED",
            "clamped_fields" to clampedCount,
            "expected_return_pct" to expectedReturn
        )
    }

    private fun parseTime(value: String?): Instant {
        if (value.isNullOrBlank()) return Instant.now()
        return try {
            Instant.parse(value)
        } catch (_: Exception) {
            try {
                OffsetDateTime.parse(value).toInstant()
            } catch (_: Exception) {
                try {
                    java.time.LocalDateTime.parse(value).toInstant(ZoneOffset.UTC)
                } catch (_: Exception) {
                    Instant.now()
                }
            }
        }
    }

    // Python round uses ties-to-even; Math.rint matches that behavior for finite values.
    private fun pyRound(value: Double, digits: Int): Double {
        val factor = Math.pow(10.0, digits.toDouble())
        return Math.rint(value * factor) / factor
    }

    private fun fmt(value: Double): String {
        // Python f-string formatting of rounded numeric tokens does not force trailing zeros.
        return if (value == 0.0) "0.0" else value.toString()
    }
}
