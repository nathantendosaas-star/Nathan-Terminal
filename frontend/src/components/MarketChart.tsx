import { useEffect, useRef } from "react";

type Props = {
  symbol: string;
  interval: string;
};

const TRADINGVIEW_SYMBOLS: Record<string, string> = {
  BTCUSDT: "BINANCE:BTCUSDT",
  ETHUSDT: "BINANCE:ETHUSDT",
  SOLUSDT: "BINANCE:SOLUSDT",
  AAPL: "NASDAQ:AAPL",
  NVDA: "NASDAQ:NVDA",
  GOOGL: "NASDAQ:GOOGL",
};

const TRADINGVIEW_INTERVALS: Record<string, string> = {
  "1m": "1",
  "5m": "5",
  "15m": "15",
  "30m": "30",
  "1h": "60",
  "4h": "240",
  "1d": "1D",
  "1w": "1W",
  "1M": "1M",
};

export default function MarketChart({ symbol, interval }: Props) {
  const host = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const element = host.current;
    if (!element) return;

    const container = document.createElement("div");
    container.className = "tradingview-widget-container";
    container.style.width = "100%";
    container.style.height = "100%";

    const widget = document.createElement("div");
    widget.className = "tradingview-widget-container__widget";
    widget.style.width = "100%";
    widget.style.height = "100%";

    const attribution = document.createElement("div");
    attribution.className = "tradingview-attribution";
    const link = document.createElement("a");
    link.href = "https://www.tradingview.com/";
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = "TradingView";
    attribution.append("Charts by ", link);

    const script = document.createElement("script");
    script.type = "text/javascript";
    script.src = "https://s3.tradingview.com/external-embedding/embed-widget-advanced-chart.js";
    script.async = true;
    script.text = JSON.stringify({
      autosize: true,
      width: "100%",
      height: "100%",
      symbol: TRADINGVIEW_SYMBOLS[symbol] ?? symbol,
      interval: TRADINGVIEW_INTERVALS[interval] ?? "60",
      timezone: "Etc/UTC",
      theme: "dark",
      style: "1",
      locale: "en",
      backgroundColor: "#0e141c",
      gridColor: "rgba(42, 58, 73, 0.35)",
      allow_symbol_change: false,
      calendar: false,
      hide_side_toolbar: true,
      hide_top_toolbar: false,
      hide_legend: false,
      withdateranges: true,
      save_image: false,
      details: false,
      hotlist: false,
      show_popup_button: false,
      support_host: "https://www.tradingview.com",
      studies: ["STD;Volume"],
    });

    container.append(widget, attribution, script);
    element.replaceChildren(container);

    return () => {
      element.replaceChildren();
    };
  }, [symbol, interval]);

  return (
    <div
      className="market-chart tradingview-chart"
      ref={host}
      aria-label={`TradingView live chart for ${symbol} on ${interval} timeframe`}
    />
  );
}
