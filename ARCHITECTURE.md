# XAUUSD Scalping Strategy — Architecture & Cost Reference

**Last updated:** 2026-05-17
**Current strategy version:** v2.4 (locked)
**Status:** Validated on 150-day walk-forward, ready for paper trading

---

## 1. File inventory

### Scripts (`scripts/`)

| File | Lines | Role |
|---|---|---|
| `data_client.py` | 354 | Fetches OHLC bars from Twelve Data (primary) + Yahoo Finance (fallback). Handles pagination, rate-limit throttling, parquet caching. |
| `smc.py` | 722 | The brain. Computes all Smart Money Concept primitives: swing structure, BOS/CHOCH, liquidity sweeps, order blocks, fair value gaps, premium/discount zones, killzones. Precomputes once per dataset for backtest speed. |
| `indicators.py` | 167 | Light indicator layer — ATR, EMA, RSI, session tagging. Used as confluence filters, not as primary signal source. |
| `sentiment.py` | 236 | Scrapes Moneycontrol, ForexLive, Reuters, Investing.com gold-news pages. Lexicon-based scoring. Acts as a veto gate on technical signals. |
| `strategy.py` | 445 | Combines SMC + indicators + sentiment into a `Signal` object. Two entry models: A (sweep + CHOCH) and B (OB/FVG retest). Loads params from `strategy_params.json`. |
| `backtest.py` | 299 | Walks historical bars, generates signals, simulates the three-leg exit (TP1 / TP2 / runner trailed by ATR), aggregates stats, writes results to `backtest_results/`. |
| `self_improve.py` | 284 | Reads trade log, identifies winning/losing patterns, proposes parameter tweaks, runs A/B backtests, commits the winner. Autonomous loop. |
| `live_paper.py` | 103 | Pulls latest bars + sentiment, generates a signal for "right now", queues pending paper trades, resolves them by walking forward when re-invoked. |

### Knowledge base (`knowledge_base/`)

| File | Role |
|---|---|
| `strategy.md` | Human-readable strategy spec — entry models, exit rules, risk framework. |
| `strategy_params.json` | The live parameter set. Strategy code reads this on every signal. **Currently v2.4.** |
| `trade_log.jsonl` | Append-only log of every trade (backtest + paper). Source of truth for self-improvement. |
| `learnings.md` | Notes from the self-improvement loop — what worked, what didn't. |
| `versions/` | Snapshots of every previous strategy + params version. v2.4 snapshot saved on 2026-05-17. |

### Caches & outputs (not version-controlled)

| Directory | Contents |
|---|---|
| `data_cache/` | Parquet files of OHLC bars + precomputed SMC primitives. Speeds up repeat backtests. |
| `backtest_results/` | JSON per backtest run with full trade list, stats, params used. |
| `knowledge_base/pending_paper_trades.json` | Open paper trades waiting to be resolved. |

### Top level

| File | Role |
|---|---|
| `SKILL.md` | Skill definition. Describes what the skill does and how to invoke it. |
| `ARCHITECTURE.md` | This file. |

---

## 2. Execution flow

### Triggers

**There are currently NO scheduled triggers.** Everything runs on manual invocation.

The skill is a toolbox, not a daemon. You decide when to run each script.

### Sequence: Backtest (validation)

```
data_client.get_ohlc()          ← Twelve Data API call (paginated, ~9 calls for 150d 5m)
    ↓
indicators.enrich()              ← Adds ATR, EMA, RSI, session labels
    ↓
smc.precompute_all()             ← Computes ALL primitives once (cached to disk)
    ↓
backtest.run_backtest()          ← Walks bars, calls strategy.generate_signal() at each
    ↓
strategy.generate_signal()       ← Per-bar: reads precomputed SMC + sentiment + params
    ↓
_simulate_trade()                ← Three-leg exit logic
    ↓
Stats aggregation + write to backtest_results/run_<id>.json
    ↓
Append all trades to trade_log.jsonl
```

**Cost:** ~9 Twelve Data API calls for 150d 5m, plus 1-2 for 1h/15m. First run = ~12 calls. Cached re-runs = 0 calls.

### Sequence: Live paper trade (no trigger yet)

```
live_paper.py
    ↓
sentiment.get_sentiment()        ← Scrapes 4 news sites (0 API cost, just HTTP)
    ↓
data_client.get_ohlc(limit=300)  ← 3 Twelve Data calls (1h, 15m, 5m)
    ↓
strategy.generate_signal()       ← Computes SMC on-the-fly (no cache for live)
    ↓
If signal: append to pending_paper_trades.json
If no signal: exit
```

**Cost per scan:** 3 Twelve Data API calls + 4 HTTP scrapes (free).

### Sequence: Self-improvement loop

```
self_improve.py
    ↓
Read trade_log.jsonl
    ↓
Identify patterns (worst sessions, worst confluences, etc.)
    ↓
Propose param tweaks (e.g. "tighten RSI veto", "raise min_rr")
    ↓
For each candidate: run_backtest() with new params  ← 0 new API calls if cache hot
    ↓
Pick winner by expectancy
    ↓
Write to strategy_params.json + snapshot to versions/
```

**Cost:** 0 API calls if backtest cache is warm. Otherwise inherits backtest cost.

---

## 3. API cost analysis

### Twelve Data (paid quota)

**Free tier:** 8 calls/minute, **800 calls/day**.

Per-action cost:

| Action | Calls | Daily room |
|---|---|---|
| Cold 30-day backtest | ~5 | 160 runs/day |
| Cold 150-day backtest | ~12 | 66 runs/day |
| Cached re-backtest | 0 | unlimited |
| Single live scan (3 TFs) | 3 | 266 scans/day |
| Self-improve loop (cached) | 0 | unlimited |
| Self-improve loop (cold) | ~12 | 66 runs/day |

### Sentiment scrapes

**Cost: $0.** Plain HTTP GET on public news pages. 4 sites, ~1 second total.
The only risk is the sites rate-limiting *you* — not an API quota issue.

### LLM cost

**Currently $0.** The strategy is pure Python — no LLM in the hot path. No API calls to Anthropic, OpenAI, or Gemini. The only LLM cost is when *I* (Pace) execute scripts on your behalf, which is fine.

### Practical daily budget for paper trading

If you scan every 15 minutes during the 14 hours when XAUUSD is liquid (London open through NY close):
- 56 scans/day × 3 calls = **168 Twelve Data calls/day**
- Well under the 800/day limit. ~20% of quota.

If you scan every 5 minutes during that same window:
- 168 scans × 3 = **504 calls/day**. Tight but workable (~63% of quota).

---

## 4. Cost optimization opportunities

### Already done

- **Parquet caching of OHLC** — repeat backtests don't re-fetch. Confirmed working.
- **SMC primitives cached to disk** — biggest single speedup (5min → 7s).
- **Rate-limit throttling in `data_client._throttle()`** — prevents 429s.
- **Pagination for long lookbacks** — added today, no more silent truncation.

### Worth doing (in order of impact)

1. **Cache live OHLC for the duration of one scan cycle.**
   `live_paper.py` calls `get_ohlc()` three times — 1h, 15m, 5m — but if scans run every 5min, the 1h bars haven't changed. A simple TTL cache on the 1h fetch (60min TTL) and 15m fetch (15min TTL) would cut **66% of live scan API calls** (3 → 1 most of the time).
   *Estimated savings: 168 calls/day → ~80 calls/day at 15min scan cadence.*

2. **Single-call multi-timeframe fetch where supported.**
   Twelve Data supports batch quote endpoints but not batch time_series. Skip this one — not worth the complexity.

3. **Move sentiment scrape behind a 30-minute cache.**
   Already cheap ($0) but reduces load on news sites and avoids being rate-limited. Currency: not API quota, but politeness.

4. **Use Yahoo Finance for the 1h timeframe always.**
   1h data is freely available from Yahoo with no rate limit. Reserve Twelve Data quota for 5m/15m where Yahoo's history is thin.
   *Estimated savings: 33% reduction in TD calls per live scan.*

5. **Skip scans when no killzone is active.**
   With `require_killzone: true` in params, signals only fire during London KZ, NY AM KZ, NY PM open, or Asian range. Outside these windows, ~60% of the trading day, scans are guaranteed-zero-signal. A scheduler that only fires inside killzones would cut total daily calls by ~60%.
   *Estimated savings: 168 → ~70 calls/day. Plus reduces noise in pending_paper_trades.*

### Not worth doing

- **Upgrading to Twelve Data paid tier.** Even at 5min scan cadence with no caching, you're at ~500 calls/day, well under the free 800 limit. Paid tier ($29/month) is unnecessary until you're scanning multiple instruments or sub-minute timeframes.
- **Switching primary provider.** Yahoo is free but unreliable for 5m. Twelve Data free tier is fine for this workload.

### Combined optimization estimate

If you implement #1 + #4 + #5:
- 15-min scan cadence
- During killzones only (~5.5 hours/day)
- 1h from Yahoo, 1h+15m TTL cache, 5m always fresh

→ **~25-40 Twelve Data calls/day**. 95%+ headroom on the free quota. Effectively free.

---

## 5. Recommended next reads

- `knowledge_base/strategy.md` — full strategy spec
- `knowledge_base/strategy_params.json` — current v2.4 parameters
- Latest `backtest_results/run_*.json` — 405-trade 150-day result

