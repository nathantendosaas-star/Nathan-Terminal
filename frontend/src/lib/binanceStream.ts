import type { Candle } from "./marketData";

const BINANCE_INTERVALS = new Set(["1m","3m","5m","15m","30m","1h","2h","4h","6h","8h","12h","1d","3d","1w","1M"]);

// Binance's 9443 endpoint is not reachable on every ISP/network. Rotate through
// the standard TLS port and Binance's market-data-only stream edge as fallbacks.
const STREAM_HOSTS = [
  "wss://stream.binance.com:9443",
  "wss://stream.binance.com:443",
  "wss://data-stream.binance.vision:443",
];

export function connectBinanceKlineStream(
  symbol: string,
  interval: string,
  onCandle: (candle: Candle, closed: boolean) => void,
  onStatus: (status: "connecting" | "connected" | "disconnected" | "error") => void,
): () => void {
  const normalized = symbol.toLowerCase().replace(/[^a-z0-9]/g, "");
  if (!/^[a-z0-9]{5,20}$/.test(normalized) || !BINANCE_INTERVALS.has(interval)) {
    onStatus("error");
    return () => undefined;
  }

  let socket: WebSocket | null = null;
  let stopped = false;
  let retryTimer: number | undefined;
  let retryDelay = 1000;
  let hostIndex = 0;
  let connectionTimer: number | undefined;

  const scheduleReconnect = () => {
    if (stopped || retryTimer !== undefined) return;
    onStatus("disconnected");
    const jitter = Math.floor(Math.random() * Math.min(1000, retryDelay / 4));
    retryTimer = window.setTimeout(() => {
      retryTimer = undefined;
      hostIndex = (hostIndex + 1) % STREAM_HOSTS.length;
      connect();
    }, retryDelay + jitter);
    retryDelay = Math.min(retryDelay * 2, 30000);
  };

  const connect = () => {
    if (stopped) return;
    onStatus("connecting");
    const url = `${STREAM_HOSTS[hostIndex]}/ws/${normalized}@kline_${interval}`;
    try {
      socket = new WebSocket(url);
    } catch {
      onStatus("error");
      scheduleReconnect();
      return;
    }
    const activeSocket = socket;
    connectionTimer = window.setTimeout(() => {
      if (activeSocket.readyState === WebSocket.CONNECTING) activeSocket.close();
    }, 12000);
    socket.onopen = () => {
      if (connectionTimer !== undefined) window.clearTimeout(connectionTimer);
      connectionTimer = undefined;
      retryDelay = 1000;
      onStatus("connected");
    };
    socket.onmessage = (event) => {
      try {
        const payload = JSON.parse(String(event.data));
        const k = payload?.k;
        if (!k || typeof k.t !== "number" || typeof k.T !== "number") return;
        const candle: Candle = {
          time: new Date(k.t).toISOString(),
          close_time: new Date(k.T).toISOString(),
          open: Number(k.o),
          high: Number(k.h),
          low: Number(k.l),
          close: Number(k.c),
          volume: Number(k.v),
        };
        if ([candle.open,candle.high,candle.low,candle.close,candle.volume].every(Number.isFinite)) {
          onCandle(candle, Boolean(k.x));
        }
      } catch { /* Ignore malformed frames; connection lifecycle handles recovery. */ }
    };
    socket.onerror = () => onStatus("error");
    socket.onclose = () => {
      if (connectionTimer !== undefined) window.clearTimeout(connectionTimer);
      connectionTimer = undefined;
      if (!stopped) scheduleReconnect();
    };
  };

  connect();
  return () => {
    stopped = true;
    if (retryTimer !== undefined) window.clearTimeout(retryTimer);
    if (connectionTimer !== undefined) window.clearTimeout(connectionTimer);
    socket?.close();
  };
}
