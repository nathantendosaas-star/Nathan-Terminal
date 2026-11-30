import { useEffect, useRef } from "react";

const SYMBOLS = [
  { s: "BINANCE:BTCUSDT", d: "Bitcoin" },
  { s: "BINANCE:ETHUSDT", d: "Ethereum" },
  { s: "BINANCE:SOLUSDT", d: "Solana" },
  { s: "NASDAQ:AAPL", d: "Apple" },
  { s: "NASDAQ:NVDA", d: "NVIDIA" },
  { s: "NASDAQ:GOOGL", d: "Alphabet" },
];

export default function TradingViewMarketOverview() {
  const host = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const element = host.current;
    if (!element) return;
    const container = document.createElement("div");
    container.className = "tradingview-widget-container";
    container.style.width = "100%";
    container.style.height = "360px";
    const widget = document.createElement("div");
    widget.className = "tradingview-widget-container__widget";
    widget.style.width = "100%";
    widget.style.height = "100%";
    const script = document.createElement("script");
    script.type = "text/javascript";
    script.src = "https://s3.tradingview.com/external-embedding/embed-widget-market-overview.js";
    script.async = true;
    script.text = JSON.stringify({
      colorTheme: "dark",
      dateRange: "12M",
      showChart: false,
      locale: "en",
      isTransparent: true,
      showSymbolLogo: true,
      showFloatingTooltip: false,
      width: "100%",
      height: "100%",
      tabs: [{ title: "Watchlist", symbols: SYMBOLS }],
    });
    container.append(widget, script);
    element.replaceChildren(container);
    return () => element.replaceChildren();
  }, []);
  return <div ref={host} className="tradingview-market-overview" aria-label="Live TradingView watchlist quotes" style={{ width: "100%", minHeight: "360px" }} />;
}