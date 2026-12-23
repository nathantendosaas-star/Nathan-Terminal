import { useEffect, useRef } from "react";
import { CandlestickSeries, ColorType, LineSeries, createChart, type UTCTimestamp } from "lightweight-charts";
import type { KronosForecast, ObservedCandle } from "../lib/aiAnalyst";

type Props = {
  observed: ObservedCandle[];
  forecast: KronosForecast;
};

function toTimestamp(iso: string): UTCTimestamp {
  return Math.floor(Date.parse(iso) / 1000) as UTCTimestamp;
}

export default function KronosForecastChart({ observed, forecast }: Props) {
  const host = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const element = host.current;
    if (!element) return;

    const chart = createChart(element, {
      width: element.clientWidth || 640,
      height: 290,
      layout: {
        background: { type: ColorType.Solid, color: "#0a1017" },
        textColor: "#8ea0b3",
        fontFamily: "'DM Mono', monospace",
        fontSize: 10,
      },
      grid: {
        vertLines: { color: "rgba(42, 58, 73, 0.25)" },
        horzLines: { color: "rgba(42, 58, 73, 0.25)" },
      },
      timeScale: {
        borderColor: "#243240",
        timeVisible: true,
        secondsVisible: false,
      },
      rightPriceScale: {
        borderColor: "#243240",
      },
      crosshair: {
        mode: 0,
      },
    });

    const observedSeries = chart.addSeries(CandlestickSeries, {
      upColor: "#3ecf8e",
      downColor: "#ef5350",
      borderVisible: false,
      wickUpColor: "#3ecf8e",
      wickDownColor: "#ef5350",
    });

    const predictedSeries = chart.addSeries(CandlestickSeries, {
      upColor: "rgba(245, 166, 35, 0.88)",
      downColor: "rgba(196, 114, 24, 0.88)",
      borderVisible: true,
      borderUpColor: "#f5a623",
      borderDownColor: "#e67e22",
      wickUpColor: "#f5a623",
      wickDownColor: "#e67e22",
    });

    const upperBand = chart.addSeries(LineSeries, {
      color: "rgba(96, 198, 255, 0.7)",
      lineWidth: 1,
      lineStyle: 2,
      priceLineVisible: false,
      lastValueVisible: false,
    });

    const lowerBand = chart.addSeries(LineSeries, {
      color: "rgba(255, 138, 101, 0.7)",
      lineWidth: 1,
      lineStyle: 2,
      priceLineVisible: false,
      lastValueVisible: false,
    });

    const seenObserved = new Set<number>();
    const obsData = observed
      .map((c) => ({
        time: toTimestamp(c.time),
        open: Number(c.open),
        high: Number(c.high),
        low: Number(c.low),
        close: Number(c.close),
      }))
      .filter((c) => {
        if (!Number.isFinite(c.time) || seenObserved.has(c.time)) return false;
        seenObserved.add(c.time);
        return true;
      })
      .sort((a, b) => a.time - b.time);

    const lastObsTime = obsData.length ? obsData[obsData.length - 1].time : 0;
    const predData = forecast.candles
      .map((c) => ({
        time: toTimestamp(c.time),
        open: Number(c.open),
        high: Number(c.high),
        low: Number(c.low),
        close: Number(c.close),
        p10: Number(c.p10),
        p90: Number(c.p90),
      }))
      .filter((c) => Number.isFinite(c.time) && c.time > lastObsTime)
      .sort((a, b) => a.time - b.time);

    if (obsData.length) observedSeries.setData(obsData);
    if (predData.length) {
      predictedSeries.setData(predData.map(({ time, open, high, low, close }) => ({ time, open, high, low, close })));
      upperBand.setData(predData.map(({ time, p90 }) => ({ time, value: p90 })));
      lowerBand.setData(predData.map(({ time, p10 }) => ({ time, value: p10 })));
    }

    if (forecast.invalidation_price !== null && Number.isFinite(forecast.invalidation_price)) {
      predictedSeries.createPriceLine({
        price: forecast.invalidation_price,
        color: "#ef5350",
        lineWidth: 1,
        lineStyle: 2,
        axisLabelVisible: true,
        title: "Invalidation",
      });
    }

    chart.timeScale().fitContent();

    const observer = new ResizeObserver((entries) => {
      for (const entry of entries) {
        if (entry.contentRect.width > 0) {
          chart.applyOptions({ width: entry.contentRect.width });
        }
      }
    });
    observer.observe(element);

    return () => {
      observer.disconnect();
      chart.remove();
    };
  }, [observed, forecast]);

  return (
    <div className="kronos-chart-wrap">
      <div className="kronos-chart-legend">
        <span><i className="dot-obs" /> Observed OHLCV</span>
        <span><i className="dot-pred" /> Kronos-Gemini {forecast.horizon}-Candle Forecast</span>
        <span><i className="dot-cone" /> p10 / p90 Uncertainty Cone</span>
      </div>
      <div ref={host} className="kronos-chart-canvas" aria-label="Kronos 10-candle forecast chart" />
    </div>
  );
}
