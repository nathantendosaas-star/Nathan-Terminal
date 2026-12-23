import { authHeaders } from "../lib/auth";
import { useEffect, useState } from "react";

type NewsItem = { title: string; url: string | null; source: string; published_at: string | null; summary: string; event_category: string; market_relevance: string };
type NewsResponse = { provider: string; fetched_at: string; instrument: string | null; items: NewsItem[]; disclaimer: string };
type Props = { symbol: string; compact?: boolean; onOpen?: () => void };
const API_BASE = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");
const CATEGORIES = ["all", "earnings", "workforce", "products", "regulation", "contracts", "leadership"];

export default function NewsPanel({ symbol, compact = false, onOpen }: Props) {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("all");
  const [data, setData] = useState<NewsResponse | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const load = async (search = query, selectedCategory = category) => {
    setLoading(true); setError("");
    try {
      const params = new URLSearchParams({ symbol, category: selectedCategory, limit: compact ? "5" : "30" });
      if (search.trim()) params.set("q", search.trim());
      const response = await fetch(`${API_BASE}/api/v1/news?${params.toString()}`, { headers: authHeaders() });
      const body = await response.json();
      if (!response.ok) throw new Error(body.detail || "Instrument news unavailable.");
      setData(body);
    } catch (err) { setError(err instanceof Error ? err.message : "News feed unavailable."); }
    finally { setLoading(false); }
  };
  useEffect(() => { void load("", category); }, [symbol, category]);
  const items = compact ? (data?.items ?? []).slice(0, 3) : (data?.items ?? []);
  return <div className={compact ? "news-workspace news-compact" : "news-workspace"}>
    {!compact && <section className="panel news-search-panel">
      <div className="panel-kicker">INSTRUMENT-SPECIFIC EVENT INTELLIGENCE · {symbol}</div>
      <form className="news-search" onSubmit={event => { event.preventDefault(); void load(); }}>
        <input aria-label="News search" value={query} maxLength={120} onChange={event => setQuery(event.target.value)} placeholder="Add a keyword or event..." />
        <select aria-label="Event category" value={category} onChange={event => setCategory(event.target.value)}>{CATEGORIES.map(value => <option key={value} value={value}>{value === "all" ? "All market-moving events" : value}</option>)}</select>
        <button className="outline-btn" type="submit" disabled={loading}>{loading ? "Searching…" : "Search news"}</button>
      </form>
      {data && <small className="news-meta">{data.instrument || symbol} · {data.provider} · Fetched {new Date(data.fetched_at).toLocaleString()} · {data.items.length} stories</small>}
    </section>}
    {error && <p className="analysis-empty error">{error}</p>}
    <section className="news-list">{items.map((item, index) => <article className="panel news-item" key={item.url || index}>
      <div className="panel-kicker">{item.event_category.toUpperCase()} · {item.source} {item.published_at ? `· ${new Date(item.published_at).toLocaleString()}` : ""}</div>
      <h2>{item.url ? <a href={item.url} target="_blank" rel="noreferrer">{item.title}</a> : item.title}</h2>
      <p>{item.summary}</p>
      <small>{item.market_relevance}</small>
    </article>)}</section>
    {!loading && data && data.items.length === 0 && <div className="analysis-empty">No matching event headlines were returned for {symbol}. Try another event category or keyword.</div>}
    {!compact && <p className="analysis-disclaimer">{data?.disclaimer || "Stories are filtered by instrument and market-moving event criteria. Verify the original reporting."}</p>}
    {compact && <button className="outline-btn" onClick={onOpen}>Open instrument news <span>→</span></button>}
  </div>;
}