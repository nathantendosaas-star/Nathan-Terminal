import { useEffect, useRef, useState } from "react";
import type { Candle, ForecastCandle } from "../lib/marketData";
import {
  cancelLlmForecastJob,
  createIdempotencyKey,
  createLlmForecastJob,
  fetchLatestLlmForecastJob,
  fetchLlmForecastJob,
  fetchLlmForecastResult,
  fetchLlmForecastStatus,
  isTerminalLlmJobStatus,
  nextLlmPollDelayMs,
  type LlmForecastJob,
  type LlmForecastResult,
  type LlmForecastServiceStatus,
} from "../lib/llmForecast";
import KronosForecastChart from "./KronosForecastChart";

type Props = {
  symbol: string;
  provider: "binance" | "twelvedata";
  timeframe: string;
  historicalCandles: Candle[];
  isLive: boolean;
};

export default function LlmForecastPanel({
  symbol,
  provider,
  timeframe,
  historicalCandles,
  isLive,
}: Props) {
  const [serviceStatus, setServiceStatus] = useState<LlmForecastServiceStatus | null>(null);
  const [job, setJob] = useState<LlmForecastJob | null>(null);
  const [result, setResult] = useState<LlmForecastResult | null>(null);
  const [horizon, setHorizon] = useState(3);
  const [submitting, setSubmitting] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState("");
  const submitLockRef = useRef(false);

  // Load feature status and recover the latest job on mount (never auto-creates a job).
  useEffect(() => {
    let active = true;
    fetchLlmForecastStatus()
      .then((status) => {
        if (active) {
          setServiceStatus(status);
          if (status.limits.max_horizon < horizon) {
            setHorizon(status.limits.max_horizon);
          }
        }
      })
      .catch((err) => {
        if (active) {
          setError(err instanceof Error ? err.message : "LLM forecast status unavailable.");
        }
      });

    fetchLatestLlmForecastJob()
      .then(({ job: latest }) => {
        if (!active || !latest) return;
        setJob(latest);
        if (isTerminalLlmJobStatus(latest.status) && latest.completed_steps > 0) {
          fetchLlmForecastResult(latest.job_id)
            .then((res) => {
              if (active) setResult(res);
            })
            .catch(() => {});
        }
      })
      .catch(() => {});

    return () => {
      active = false;
    };
  }, []);

  // Poll active jobs with bounded backoff; stop on terminal state or unmount.
  useEffect(() => {
    if (!job || isTerminalLlmJobStatus(job.status)) return;
    let active = true;
    let attempt = 0;
    let timerId: number | undefined;

    const poll = async () => {
      if (!active) return;
      try {
        const { job: updated } = await fetchLlmForecastJob(job.job_id);
        if (!active) return;
        setJob(updated);
        if (isTerminalLlmJobStatus(updated.status)) {
          if (updated.completed_steps > 0) {
            const res = await fetchLlmForecastResult(updated.job_id);
            if (active) setResult(res);
          }
          return;
        }
      } catch (err) {
        if (active) {
          setError(err instanceof Error ? err.message : "Unable to refresh forecast job status.");
        }
      }
      attempt += 1;
      if (active) {
        timerId = window.setTimeout(poll, nextLlmPollDelayMs(attempt));
      }
    };

    timerId = window.setTimeout(poll, nextLlmPollDelayMs(0));
    return () => {
      active = false;
      if (timerId !== undefined) window.clearTimeout(timerId);
    };
  }, [job?.job_id, job?.status]);

  const startJob = async () => {
    if (submitLockRef.current || submitting) return;
    submitLockRef.current = true;
    setSubmitting(true);
    setError("");
    setResult(null);
    try {
      const idempotencyKey = createIdempotencyKey(symbol, timeframe);
      const response = await createLlmForecastJob({
        symbol,
        provider,
        timeframe,
        horizon,
        idempotency_key: idempotencyKey,
      });
      setJob(response.job);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to start sequential forecast job.");
    } finally {
      setSubmitting(false);
      submitLockRef.current = false;
    }
  };

  const handleCancel = async () => {
    if (!job || cancelling || isTerminalLlmJobStatus(job.status)) return;
    setCancelling(true);
    setError("");
    try {
      const response = await cancelLlmForecastJob(job.job_id);
      setJob(response.job);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to cancel forecast job.");
    } finally {
      setCancelling(false);
    }
  };

  const maxHorizon = serviceStatus?.limits.max_horizon ?? 6;
  const isEnabled = serviceStatus?.enabled ?? false;
  const isSupportedTimeframe = serviceStatus?.allowed_timeframes.includes(timeframe) ?? false;
  const isRunning = job !== null && !isTerminalLlmJobStatus(job.status);
  const historicalSeries: ForecastCandle[] = historicalCandles.slice(-48).map((c) => ({
    time: c.time,
    open: c.open,
    high: c.high,
    low: c.low,
    close: c.close,
    volume: c.volume,
  }));

  return (
    <div className="llm-forecast-section" style={{ marginTop: "1rem", paddingTop: "1rem", borderTop: "1px solid #1e2936" }}>
      <div className="structure-line" style={{ marginBottom: "0.5rem" }}>
        <span>EXPERIMENTAL SEQUENTIAL LLM FORECAST</span>
        <b>{serviceStatus ? (isEnabled ? "ENABLED" : "DISABLED BY SERVER") : "CHECKING..."}</b>
        <small>NOT GUARANTEED</small>
      </div>

      {error && <div className="analysis-empty error">{error}</div>}

      {job && (
        <div className="structure-line" style={{ marginBottom: "0.5rem" }}>
          <span>
            {job.symbol} · {job.provider.toUpperCase()} · {job.timeframe} · {job.model_version}
          </span>
          <b>
            {job.status} ({job.completed_steps}/{job.horizon})
          </b>
          <small>Origin: {new Date(job.forecast_origin).toISOString()}</small>
        </div>
      )}

      {result && result.job.symbol === symbol && result.job.provider === provider && result.job.timeframe === timeframe && result.predicted_candles.length > 0 && historicalSeries.length > 0 && (
        <>
          <div className="chart-foot">
            <span>OBSERVED HISTORY <i className="legend-dot" /></span>
            <span style={{ color: "#6c9ee8" }}>
              PREDICTED (EXPERIMENTAL) · {result.predicted_candles.length} STEPS
            </span>
          </div>
          <div className="chart-wrap">
            <KronosForecastChart historical={historicalSeries} predicted={result.predicted_candles} />
          </div>
          <p className="analysis-disclaimer">{result.disclaimer}</p>
        </>
      )}

      <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", flexWrap: "wrap", marginTop: "0.5rem" }}>
        <label style={{ fontSize: "0.75rem", color: "#8290a2" }}>
          Horizon:
          <select
            value={horizon}
            disabled={isRunning || submitting}
            onChange={(e) => setHorizon(Number(e.target.value))}
            style={{ marginLeft: "0.35rem" }}
          >
            {Array.from({ length: maxHorizon }, (_, idx) => idx + 1).map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </select>
        </label>

        <button
          className="outline-btn"
          disabled={!isEnabled || !isSupportedTimeframe || submitting || isRunning || !isLive}
          onClick={startJob}
        >
          {submitting ? "Starting..." : isRunning ? `Running (${job?.completed_steps}/${job?.horizon})...` : "Run LLM forecast"}
          <span>→</span>
        </button>

        {isRunning && (
          <button className="outline-btn" disabled={cancelling} onClick={handleCancel}>
            {cancelling ? "Cancelling..." : "Cancel job"}
          </button>
        )}
      </div>
    </div>
  );
}
