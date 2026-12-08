import { useEffect, useRef, useState } from "react";
import { ArrowUp, BrainCircuit, Newspaper, RefreshCw } from "lucide-react";
import { sendMarketChatMessage, type MarketChatMessage, type MarketChatResponse } from "../lib/aiAnalyst";

type Props = {
  symbol: string;
  provider: "binance" | "twelvedata";
  interval: string;
  model: "gemini-3.6-flash" | "gemini-3.5-flash-lite";
  modelSaving: boolean;
  modelError: string;
  onModelChange: (model: "gemini-3.6-flash" | "gemini-3.5-flash-lite") => void;
};

const STARTERS = [
  "Give me today's price and how it has moved over the last few days.",
  "Summarize the latest news and explain why it might matter.",
  "What are the biggest changes in this market this week?",
  "Explain the latest price move in simple terms.",
];

export default function MarketChat({ symbol, provider, interval, model, modelSaving, modelError, onModelChange }: Props) {
  const [messages, setMessages] = useState<MarketChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [lastContext, setLastContext] = useState<MarketChatResponse | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setMessages([]);
    setLastContext(null);
    setError("");
  }, [symbol, provider]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, loading]);

  const send = async (text = input) => {
    const prompt = text.trim();
    if (!prompt || loading) return;
    const prior = messages.slice(-12);
    const next = [...prior, { role: "user" as const, content: prompt }];
    setMessages(next);
    setInput("");
    setLoading(true);
    setError("");
    try {
      const response = await sendMarketChatMessage(symbol, provider, interval, prompt, prior, model);
      setLastContext(response);
      setMessages([...next, { role: "model", content: response.answer }]);
    } catch (err) {
      setMessages(prior);
      setInput(prompt);
      setError(err instanceof Error ? err.message : "Market chat is unavailable.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <section className="panel market-chat-panel">
      <div className="panel-head">
        <div>
          <div className="panel-kicker">GEMINI · GENERAL MARKET ASSISTANT</div>
          <h2>Market Chat <span className="live-pill">CONTEXT-AWARE</span></h2>
        </div>
        <BrainCircuit size={19} className="muted-icon" />
      </div>
      <p className="ai-intro">
        Ask naturally about prices, daily moves, recent history, or market news. Gemini receives the selected instrument's
        latest available candles, five daily candles, calculated indicators, and RSS headlines with source links.
      </p>
      <div className="ai-context">
        <span>{symbol}</span><span>{provider === "binance" ? "Binance Spot" : "Twelve Data"}</span>
        <span>{interval} context</span><span>ACTIVE MODEL · {lastContext?.model || model}</span>
      </div>
      <label className="ai-question-label" htmlFor="market-chat-model">GENERAL AGENT MODEL</label>
      <select id="market-chat-model" className="gemini-model-select" value={model} disabled={modelSaving} onChange={event => onModelChange(event.target.value as Props["model"])}><option value="gemini-3.5-flash-lite">Gemini 3.5 Flash-Lite · Default</option><option value="gemini-3.6-flash">Gemini 3.6 Flash</option></select>
      {modelSaving && <small role="status">Saving Market Chat model…</small>}
      {modelError && <div className="analysis-empty error" role="alert">{modelError}</div>}
      <div className="market-chat-transcript" aria-live="polite">
        {messages.length === 0 && (
          <div className="market-chat-welcome">
            <div className="market-chat-welcome-icon"><Newspaper size={20} /></div>
            <b>What would you like to know about {symbol}?</b>
            <p>I can summarize the latest RSS stories, explain price movements, compare recent daily candles, and answer follow-up questions using the available data.</p>
            <div className="market-chat-starters">
              {STARTERS.map((starter) => (
                <button key={starter} className="outline-btn" type="button" disabled={loading} onClick={() => void send(starter)}>{starter}</button>
              ))}
            </div>
          </div>
        )}
        {messages.map((message, index) => (
          <div className={message.role === "user" ? "market-chat-message user" : "market-chat-message assistant"} key={index}>
            <div className="market-chat-role">{message.role === "user" ? "YOU" : "GEMINI"}</div>
            <div className="market-chat-copy">{message.content}</div>
          </div>
        ))}
        {loading && <div className="market-chat-message assistant"><div className="market-chat-role">GEMINI</div><div className="market-chat-copy">Checking market data and news, then preparing a response…</div></div>}
        <div ref={bottomRef} />
      </div>
      {error && <div className="analysis-empty error" role="alert">{error}</div>}
      {lastContext && (
        <div className="market-chat-data-meta">
          <span>Market data as of {new Date(lastContext.market_data_as_of).toLocaleString()}</span>
          <span>{lastContext.market_data_available === false ? "Market data unavailable · answer uses available news/context" : "Market candles included"}</span><span>{lastContext.news_available ? "RSS news included" : "RSS news unavailable / no matching stories"}</span>
          <span>Response {new Date(lastContext.generated_at).toLocaleTimeString()}</span>
        </div>
      )}
      <form className="market-chat-composer" onSubmit={(event) => { event.preventDefault(); void send(); }}>
        <textarea
          aria-label="Message Gemini Market Chat"
          value={input}
          maxLength={2000}
          rows={2}
          disabled={loading}
          onChange={(event) => setInput(event.target.value)}
          onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); void send(); } }}
          placeholder={`Ask about ${symbol}, its latest price, recent moves, or news…`}
        />
        <button className="primary-btn" type="submit" disabled={loading || !input.trim()}>{loading ? "Thinking…" : "Send"} <ArrowUp size={16} /></button>
      </form>
      <div className="market-chat-footer">
        <span>Enter to send · Shift + Enter for a new line</span>
        <button className="text-btn" type="button" disabled={loading || messages.length === 0} onClick={() => { setMessages([]); setLastContext(null); setError(""); }}><RefreshCw size={13} /> New conversation</button>
      </div>
      <p className="analysis-disclaimer">{lastContext?.disclaimer || "Prices are the latest returned candle close, not guaranteed tick quotes. News labels and summaries may be incomplete. Research only; not investment advice."}</p>
    </section>
  );
}
