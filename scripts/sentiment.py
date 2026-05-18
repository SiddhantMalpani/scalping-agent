"""
News sentiment for XAUUSD.

Sources:
- Moneycontrol commodities RSS
- ForexLive (gold tag)
- Reuters Markets RSS
- Investing.com commodities news RSS

For each headline+summary:
- Score bullish/bearish/neutral for GOLD specifically (not just risk-on/risk-off)
- Weight by recency (24h half-life)
- Combine into a single rolling score in [-1, +1]

Lexicon-based scoring is good enough for the gate role this plays.
The strategy uses sentiment as a veto, not a driver, so we don't need an LLM.
"""
from __future__ import annotations
import re
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional
import json
import math

import feedparser
import requests

CACHE_PATH = Path(__file__).resolve().parent.parent / "data_cache" / "sentiment_cache.json"
CACHE_TTL = 15 * 60  # 15 minutes

# Gold-specific positive / negative lexicons.
# Positive for gold = inflation, weak dollar, geopolitical fear, fed dovish, recession,
#                     china/india buying, rate cuts, debt fears, war, banking crisis.
# Negative for gold = strong dollar, fed hawkish, rate hikes, treasury yields up,
#                     risk-on rallies, stocks rally, crypto rally, recovery, etf outflows.

POS_TERMS = [
    "inflation surge", "inflation rises", "cpi rises", "cpi beats", "stagflation",
    "weaker dollar", "dollar falls", "dollar slides", "dxy falls",
    "rate cut", "rate-cut", "dovish", "fed cuts", "fed pivots", "dovish powell",
    "recession fears", "recession risk", "slowdown", "hard landing",
    "geopolitical tension", "war", "conflict", "missile strike", "ukraine", "middle east",
    "iran tension", "israel", "gaza", "china tension", "taiwan",
    "central bank buying", "etf inflow", "physical demand strong", "china gold demand",
    "india gold demand", "wedding season demand", "diwali demand",
    "banking crisis", "credit crunch", "debt ceiling", "default risk",
    "gold rally", "gold surge", "gold hits record", "gold breakout", "safe haven",
    "yields fall", "treasury yields drop", "bond rally",
]

NEG_TERMS = [
    "stronger dollar", "dollar rises", "dollar surges", "dxy rises", "dxy surges",
    "rate hike", "rate-hike", "hawkish", "fed hikes", "fed signals hikes",
    "powell hawkish", "tightening", "qt accelerates",
    "risk on", "risk-on", "stocks rally", "stocks surge", "tech rally", "s&p hits",
    "yields rise", "treasury yields jump", "10-year yield rises",
    "etf outflow", "gold demand weakens", "gold selloff", "gold falls", "gold tumbles",
    "gold drops", "gold slides", "profit taking gold",
    "recession averted", "soft landing", "growth surprise",
    "ceasefire", "peace deal", "tensions ease",
    "crypto rally", "bitcoin rally",
]

GOLD_KEYWORDS = ["gold", "xauusd", "xau", "bullion", "precious metals", "comex gold"]

FEEDS = [
    # Moneycontrol commodities
    "https://www.moneycontrol.com/rss/commodity.xml",
    # Investing.com commodities news
    "https://www.investing.com/rss/news_11.rss",
    # Reuters markets — generic, we filter for gold/dollar/fed in scoring
    "https://feeds.reuters.com/reuters/businessNews",
    # ForexLive doesn't expose a clean RSS for gold-only; we use the homepage as a fallback HTML scrape below.
]

FORELXIVE_URL = "https://www.forexlive.com/category/news/"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _is_relevant(text: str) -> bool:
    t = text.lower()
    if any(k in t for k in GOLD_KEYWORDS):
        return True
    # Strong macro drivers for gold even without 'gold' in the headline
    macro = ["dollar", "dxy", "fed", "powell", "cpi", "inflation", "yields", "treasury",
             "rate cut", "rate hike", "geopolit", "war", "iran", "israel", "ukraine"]
    return any(k in t for k in macro)


def _score_text(text: str) -> tuple[float, list[str]]:
    """Return (score in [-1, +1], list of matched terms)."""
    t = text.lower()
    pos_hits = [w for w in POS_TERMS if w in t]
    neg_hits = [w for w in NEG_TERMS if w in t]
    if not pos_hits and not neg_hits:
        return 0.0, []
    # Tanh-squashed difference; each hit = unit weight
    raw = len(pos_hits) - len(neg_hits)
    score = math.tanh(raw / 2)
    return score, pos_hits + [f"-{w}" for w in neg_hits]


def _parse_feed_entries(feed_url: str) -> list[dict]:
    try:
        parsed = feedparser.parse(feed_url)
    except Exception as e:
        print(f"[sentiment] feed parse failed {feed_url}: {e}")
        return []
    out = []
    for e in parsed.entries[:50]:
        title = e.get("title", "")
        summary = re.sub(r"<[^>]+>", " ", e.get("summary", ""))
        text = f"{title}. {summary}"
        if not _is_relevant(text):
            continue
        ts = e.get("published_parsed") or e.get("updated_parsed")
        if ts:
            published = datetime(*ts[:6], tzinfo=timezone.utc)
        else:
            published = _now()
        out.append({
            "title": title,
            "summary": summary[:300],
            "url": e.get("link", ""),
            "published": published.isoformat(),
            "source": feed_url,
        })
    return out


def _scrape_forexlive() -> list[dict]:
    try:
        r = requests.get(FORELXIVE_URL, timeout=15,
                         headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code != 200:
            return []
    except Exception as e:
        print(f"[sentiment] forexlive scrape failed: {e}")
        return []
    # Cheap regex pull of <h3><a ...>title</a></h3>
    out = []
    for m in re.finditer(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>([^<]+)</a>', r.text):
        url, title = m.group(1), m.group(2).strip()
        if not _is_relevant(title):
            continue
        out.append({
            "title": title, "summary": "", "url": url,
            "published": _now().isoformat(), "source": "forexlive",
        })
        if len(out) >= 30:
            break
    return out


def fetch_news() -> list[dict]:
    """Pull and dedupe news items across all feeds."""
    items = []
    for feed in FEEDS:
        items.extend(_parse_feed_entries(feed))
    items.extend(_scrape_forexlive())
    seen = set()
    deduped = []
    for it in items:
        key = it["title"].strip().lower()[:140]
        if key in seen:
            continue
        seen.add(key)
        deduped.append(it)
    return deduped


def score_news(items: list[dict]) -> dict:
    """
    Aggregate sentiment score across news items.
    Returns: {score, n_items, n_pos, n_neg, items_scored: [...]}
    """
    now = _now()
    total = 0.0
    weight_sum = 0.0
    n_pos = n_neg = 0
    items_scored = []
    for it in items:
        text = f"{it['title']}. {it['summary']}"
        s, terms = _score_text(text)
        if s == 0:
            continue
        # Decay weight by recency (24h half-life)
        try:
            pub = datetime.fromisoformat(it["published"].replace("Z", "+00:00"))
        except Exception:
            pub = now
        age_h = max(0.0, (now - pub).total_seconds() / 3600)
        w = 0.5 ** (age_h / 24)
        total += s * w
        weight_sum += w
        if s > 0: n_pos += 1
        if s < 0: n_neg += 1
        items_scored.append({**it, "score": round(s, 3), "weight": round(w, 3), "terms": terms})
    overall = total / weight_sum if weight_sum > 0 else 0.0
    overall = max(-1.0, min(1.0, overall))
    return {
        "score": round(overall, 3),
        "n_items": len(items_scored),
        "n_pos": n_pos,
        "n_neg": n_neg,
        "items": items_scored[:50],
        "ts": now.isoformat(),
    }


def get_sentiment(force_refresh: bool = False) -> dict:
    if CACHE_PATH.exists() and not force_refresh:
        try:
            cached = json.loads(CACHE_PATH.read_text())
            ts = datetime.fromisoformat(cached["ts"].replace("Z", "+00:00"))
            if (_now() - ts).total_seconds() < CACHE_TTL:
                return cached
        except Exception:
            pass
    items = fetch_news()
    result = score_news(items)
    CACHE_PATH.parent.mkdir(exist_ok=True)
    CACHE_PATH.write_text(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    s = get_sentiment(force_refresh=True)
    print(f"Score: {s['score']:+.3f}   ({s['n_pos']} bullish, {s['n_neg']} bearish, {s['n_items']} relevant)")
    for it in s["items"][:8]:
        print(f"  [{it['score']:+.2f}] {it['title'][:110]}")
