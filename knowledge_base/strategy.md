# XAUUSD SMC Strategy

Smart Money Concepts driven strategy for XAUUSD. The block below is rewritten
automatically by `scripts/self_improve.py` after every backtest.

The strategy combines:

- **Market structure** — swing points, BOS, CHOCH
- **Liquidity** — equal H/L, session H/L, sweep detection
- **Order Blocks** — last opposing candle before a displacement, mitigation tracking
- **Fair Value Gaps** — 3-candle imbalances, 50% fill mitigation
- **Premium/Discount** — only long in discount, only short in premium
- **Killzones** — London open (07-10 UTC), NY AM (12:30-15 UTC)
- **Sentiment veto** — extreme news against the setup blocks the trade
- **Two entry models** — Model A (sweep + CHOCH), Model B (OB/FVG retest in HTF direction)

For documentation of each primitive see `scripts/smc.py`.

<!-- AUTO-START -->

## Strategy v3.6  (auto-tuned)

**Latest backtest:** 39 trades, win rate 74.4%, expectancy +0.970R, total +37.82R, max DD -2.37R, profit factor 4.75

**Enabled components:** structure, liquidity, order_blocks, killzones, sentiment, model_a, model_b

**Disabled components:** fvg, premium_discount, rsi_confluence, ema_confluence, rsi_confluence

**Risk & exits**

- Risk per trade: 0.5%
- SL anchor: structural (sweep wick / OB edge / FVG edge) + 0.5× ATR buffer
- Min SL: 0.8× ATR, max: 3.0× ATR
- TP1: 1.5R (close 50%)
- TP2: 2.0R (close 30%)
- Runner trail: 1.5× ATR

**Entry models**

- Model A (sweep + CHOCH): **ON** (sweep ≤ 5 bars before CHOCH, CHOCH ≤ 5 bars old)
- Model B (OB / FVG retest): **ON** (no opposing CHOCH within 20 bars)

**Sentiment gate**

- Sentiment usage: **ON**
- Long requires sentiment ≥ -0.4
- Short requires sentiment ≤ 0.4
- Veto if |sentiment| ≥ 0.8

**Last auto-changes:**

- toggle use_rsi_confluence -> False

<!-- AUTO-END -->

## How the self-improvement loop works

Each cycle:

1. Run baseline backtest with current params.
2. Generate ~14 candidate parameter mutations (toggle each component flag, sweep a few thresholds).
3. Backtest every candidate (~7 sec each warm-cache).
4. Pick the mutation with the best score: `expectancy × sqrt(min(trades, 30))`.
5. If score improved by >0.05, accept; snapshot prior version, write new params, append learning.
6. Repeat until no improvement found (local optimum) or `--max-iter` reached.

Per the user's instructions: **the loop writes changes autonomously, no HITL approval required**.
Every accepted change is reversible via `knowledge_base/versions/`.
