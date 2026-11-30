"""Instrument-scoped market-moving event news via Google News RSS."""
from __future__ import annotations
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
import re
from xml.etree import ElementTree
import httpx
from fastapi import APIRouter, HTTPException, Query

router = APIRouter(prefix="/api/v1/news", tags=["news"])
RSS_URL = "https://news.google.com/rss/search"
INSTRUMENTS = {"AAPL": ("Apple", "Apple OR AAPL"), "NVDA": ("NVIDIA", "NVIDIA OR NVDA"), "GOOGL": ("Alphabet", "Alphabet OR Google OR GOOGL"), "BTCUSDT": ("Bitcoin", "Bitcoin OR BTC"), "ETHUSDT": ("Ethereum", "Ethereum OR ETH"), "SOLUSDT": ("Solana", "Solana OR SOL")}
CATEGORY_TERMS = {
 "earnings": '"earnings" OR "quarterly results" OR revenue OR profit OR guidance OR outlook OR forecast',
 "workforce": '"layoffs" OR "job cuts" OR hiring OR "workforce reduction" OR restructuring',
 "products": '"product launch" OR "new product" OR release OR roadmap OR "new chip" OR "new model"',
 "regulation": '"regulatory" OR antitrust OR lawsuit OR investigation OR compliance OR ban OR legislation',
 "contracts": '"contract win" OR partnership OR acquisition OR merger OR investment OR deal OR agreement',
 "leadership": '"CEO" OR executive OR resignation OR appointment OR "board of directors"',
}

def _classify(text: str) -> str:
 value = text.lower()
 rules = (("earnings", ("earnings","quarterly results","revenue","profit","guidance","outlook")), ("workforce", ("layoff","job cuts","workforce reduction","restructuring","staff cuts")), ("products", ("product launch","new product","launches","unveils","new chip","new model")), ("regulation", ("antitrust","lawsuit","regulatory","investigation","ban","legislation")), ("contracts", ("contract","partnership","acquisition","merger","investment","agreement")), ("leadership", ("ceo","resignation","appointed","executive","board of directors")))
 for category, terms in rules:
  if any(term in value for term in terms): return category
 return "general"

def _plain_text(value: str) -> str:
 return re.sub(r"\\s+", " ", unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()

@router.get("")
async def get_news(symbol: str | None = Query(default=None, min_length=1, max_length=24), category: str = Query(default="all", pattern="^(all|earnings|workforce|products|regulation|contracts|leadership)$"), q: str | None = Query(default=None, min_length=2, max_length=120), limit: int = Query(default=20, ge=1, le=50)):
 normalized = symbol.strip().upper() if symbol else None
 profile = INSTRUMENTS.get(normalized) if normalized else None
 if normalized and profile is None: raise HTTPException(status_code=422, detail="News is not configured for this instrument.")
 if profile:
  company, aliases = profile
  terms = " OR ".join(CATEGORY_TERMS.values()) if category == "all" else CATEGORY_TERMS[category]
  search_query = f"({aliases}) ({terms})"
  if q: search_query += f" ({q})"
 else:
  company = None
  search_query = q or "(financial markets OR bitcoin OR stocks) (earnings OR guidance OR layoffs OR product launch OR regulation)"
  if category != "all": search_query += f" ({CATEGORY_TERMS[category]})"
 params = {"q": search_query, "hl": "en-US", "gl": "US", "ceid": "US:en"}
 try:
  async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
   response = await client.get(RSS_URL, params=params, headers={"User-Agent": "NathanTerminal/1.0"})
   response.raise_for_status()
  root = ElementTree.fromstring(response.content)
 except (httpx.HTTPError, ElementTree.ParseError) as exc:
  raise HTTPException(status_code=502, detail="News provider is temporarily unavailable.") from exc
 items = []
 for item in root.findall("./channel/item")[:limit]:
  source = item.findtext("source") or "Unknown"
  published = item.findtext("pubDate")
  try: published_at = parsedate_to_datetime(published).astimezone(timezone.utc).isoformat() if published else None
  except (TypeError, ValueError, OverflowError): published_at = None
  title = _plain_text(item.findtext("title") or "Untitled")
  summary = _plain_text(item.findtext("description") or "")
  items.append({"title": title, "url": item.findtext("link"), "source": source, "published_at": published_at, "summary": summary, "event_category": _classify(title + " " + summary), "market_relevance": "Potentially price-relevant event; verify the source and actual market reaction."})
 return {"query": search_query, "symbol": normalized, "instrument": company, "category": category, "provider": "Google News RSS", "fetched_at": datetime.now(timezone.utc).isoformat(), "count": len(items), "items": items, "disclaimer": "Stories are matched to the selected instrument and event terms. Category labels are heuristic; they do not establish causation or predict whether price will rise or fall. Verify the original reporting and market reaction."}