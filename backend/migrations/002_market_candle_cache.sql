-- Persistent rolling OHLCV cache. The backend stores compact normalized candle JSON per provider/symbol/timeframe.
CREATE TABLE IF NOT EXISTS app.market_candle_cache (
  provider TEXT NOT NULL,
  symbol TEXT NOT NULL,
  interval TEXT NOT NULL,
  candles_json TEXT NOT NULL,
  fetched_at TEXT NOT NULL,
  PRIMARY KEY (provider, symbol, interval)
);