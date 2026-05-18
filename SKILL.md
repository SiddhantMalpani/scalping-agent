---
name: xauusd-scalping-strategy
description: Self-improving SMC/ICT strategy for XAUUSD (spot gold) scalping and intraday trading. Uses real Smart Money Concepts primitives (swing structure, BOS/CHOCH, liquidity sweeps, order blocks, fair value gaps, premium/discount, killzones) — not lagging indicators. Two entry models (sweep+CHOCH and OB/FVG retest). Pulls XAUUSD OHLC from Twelve Data (with Yahoo Finance fallback), pulls news sentiment from Moneycontrol/ForexLive/Reuters/Investing.com. Backtests on historical data with realistic slippage, simulates a three-leg exit (TP1 / TP2 / runner trailed by ATR), logs every paper trade with full reasoning, and autonomously rewrites its parameter set based on what wins and loses. Self-improvement loop is fast (~7s per backtest warm-cache) via precomputed SMC primitives. Use when the user asks to backtest, paper-trade, analyse XAUUSD, run the strategy, refine the rules, generate a trade signal, or check current gold setup. Triggers "xauusd strategy", "gold scalping", "run backtest", "paper trade gold", "analyse XAUUSD", "refine strategy", "what's the gold setup".
required_env:
  - TWELVEDATA_API_KEY
---

# XAUUSD SMC/ICT Strategy (Self-Improving)

## What this skill does

A self-improving trading framework for XAUUSD based on **Smart Money Concepts**, not lagging indicators. It does NOT place real orders — it generates paper trades, evaluates them against the actual market, and rewrites its own parameter file based on outcomes.

**Live state (after self-improvement to v2.4 on 30-day backtest):**
- 49 trades, **73.5% win rate**, +0.616R expectancy
- Total +30.19R, max drawdown -3.03R, profit factor ~5
- Active components: structure, liquidity, order_blocks, premium_discount, sentiment, RSI confluence (veto), both entry models
- Disabled (loop found these hurt): FVG, killzone gate

## Architecture

```
                  ┌──────────────────┐
                  │   Twelve Data    │  primary
                  └─────────┬────────┘
                            │
                  ┌─────────▼────────┐    ┌───────────────────┐
                  │   data_client    │◄───┤  Yahoo (fallback) │
                  └─────────┬────────┘    └───────────────────┘
                            │ OHLC (multi-TF)
                  ┌─────────▼────────┐
                  │   indicators     │  ATR, EMA, RSI (used as VETO only)
                  └─────────┬────────┘
                            │
                  ┌─────────▼────────┐
                  │       smc        │  SWINGS / BOS / CHOCH / LIQUIDITY /
                  │   (precomputed   │  ORDER BLOCKS / FVGs / PREMIUM-DISCOUNT
                  │   + on-disk cache)│  / KILLZONES — all on one pass
                  └─────────┬────────┘
                            │
                  ┌─────────▼────────┐    ┌───────────────────┐
                  │    strategy      │◄───┤    sentiment      │ Moneycontrol/ForexLive/Reuters
                  │  (2 entry models)│    └───────────────────┘
                  └─────────┬────────┘
                            │ trade signal
                  ┌─────────▼────────┐
                  │   backtest /     │  walk-forward, slippage, 3-leg exit, ATR trail
                  │   live_paper     │
                  └─────────┬────────┘
                            │ trade outcomes
                  ┌─────────▼────────┐
                  │  self_improve    │  greedy hill-climb over 14+ candidate mutations
                  │ (autonomous, no HITL)│  per iteration, keeps best score
                  └──────────────────┘
```

## SMC primitives implemented

| Primitive | What it detects |
|-----------|-----------------|
| Swing points | Fractal H/L over adaptive window per TF |
| Structure events | BOS_UP / BOS_DOWN / CHOCH_UP / CHOCH_DOWN with trend tracking |
| Liquidity zones | Equal H/L clusters (where stops pile up), sweep detection |
| Order Blocks | Last opposing candle before a >= 1.5× ATR displacement, mitigation tracking |
| Fair Value Gaps | 3-candle imbalances, 50% fill mitigation |
| Premium/Discount | Active swing range divided into halves |
| Killzones | London (07-10 UTC), NY AM (12:30-15 UTC), Asian range as liquidity |
| Asian range | Per-day Asian H/L, available to entire next session |

## How to run

```bash
# One-time: inject API key
inject_credential_to_sandbox(credential_id="45264c0b-2bd3-4987-9940-bb65c318ae02")

cd /home/siddhant-malpani/skills/xauusd-scalping-strategy

# Backtest current strategy (~16s cold, ~7s warm cache)
python scripts/backtest.py --days 30 --tf 5min

# Run autonomous self-improvement (greedy hill-climb)
python scripts/self_improve.py --backtest-days 30 --max-iter 5

# Get a live paper-trade signal RIGHT NOW
python scripts/live_paper.py

# Resolve pending live paper trades (call after waiting >5 min)
python scripts/live_paper.py --resolve

# Read current strategy state
cat knowledge_base/strategy.md

# Read every learning ever logged
cat knowledge_base/learnings.md
```

## File layout

```
xauusd-scalping-strategy/
├── SKILL.md                              ← this file
├── knowledge_base/
│   ├── strategy.md                       ← human-readable rule book (auto-rewritten)
│   ├── strategy_params.json              ← machine-readable params (auto-rewritten)
│   ├── learnings.md                      ← append-only learning log
│   ├── trade_log.jsonl                   ← every paper trade
│   └── versions/                         ← snapshots before each rewrite
├── scripts/
│   ├── data_client.py                    ← Twelve Data + Yahoo fallback, cached & throttled
│   ├── indicators.py                     ← ATR, EMA, RSI (veto-only)
│   ├── smc.py                            ← SMC engine + on-disk cache + context_at()
│   ├── sentiment.py                      ← news scraper + lexicon scoring
│   ├── strategy.py                       ← signal generator, 2 entry models
│   ├── backtest.py                       ← walk-forward harness with precomputed SMC
│   ├── self_improve.py                   ← autonomous hill-climb
│   └── live_paper.py                     ← live signal + paper trade queue
├── data_cache/                           ← OHLC + sentiment caches
│   └── smc/                              ← pickled precomputed SMC bundles
└── backtest_results/                     ← per-run JSON outputs
```

## Important rules for the agent invoking this skill

1. **Do not modify `strategy.md` or `strategy_params.json` manually unless the user explicitly asks.** The self-improvement loop owns them. Manual edits will be overwritten on the next cycle.
2. **Always inject the Twelve Data credential before running scripts.** It's not pre-injected.
3. **Respect Twelve Data rate limits.** Free tier: 8 req/min, 800/day. The data client caches and throttles — do not bypass.
4. **No real-money trading.** Paper only. If the user asks to wire it to a real broker, push back hard and require explicit re-confirmation.
5. **When the user asks "what's the setup right now", run `live_paper.py`** — do not freestyle from chart screenshots.
6. **Cache invalidation:** the SMC cache (`data_cache/smc/`) is keyed on `(tf, n_bars, first_ts, last_ts)`. If the bar count or timestamps change, it auto-recomputes. To force a refresh, delete the cache folder.
