# XAUUSD Strategy v1.0 (seed — will be rewritten by self_improve.py)

> This is the seed rulebook. The self-improvement loop will rewrite it.
> Anything between `<!-- AUTO-START -->

## Strategy v2.1  (auto-tuned)

**Latest backtest:** 71 trades, win rate 66.2%, expectancy +0.399R, total +28.35R, max DD -6.60R, profit factor 2.17

**Enabled components:** structure, liquidity, order_blocks, fvg, premium_discount, sentiment, model_a, model_b

**Disabled components:** killzones, rsi_confluence, ema_confluence, rsi_confluence

**Risk & exits**

- Risk per trade: 0.5%
- SL anchor: structural (sweep wick / OB edge / FVG edge) + 0.3× ATR buffer
- Min SL: 0.8× ATR, max: 3.0× ATR
- TP1: 1.0R (close 50%)
- TP2: 2.0R (close 30%)
- Runner trail: 2.0× ATR

**Entry models**

- Model A (sweep + CHOCH): **ON** (sweep ≤ 5 bars before CHOCH, CHOCH ≤ 5 bars old)
- Model B (OB / FVG retest): **ON** (no opposing CHOCH within 30 bars)

**Sentiment gate**

- Sentiment usage: **ON**
- Long requires sentiment ≥ -0.4
- Short requires sentiment ≤ 0.4
- Veto if |sentiment| ≥ 0.8

**Last auto-changes:**

- toggle use_premium_discount -> True

<!-- AUTO-END -->` is mutated automatically.

## Risk rules (hard, do not violate)

- Risk per trade: **0.5%** of account
- Max concurrent positions: **2**
- Max trades per day: **5** (scalping) / **2** (intraday)
- Max daily loss: **2%** of account → stop trading for the day
- Min reward:risk: **1.5R** (skip anything below)

## Sessions (UTC)

| Session | Hours | XAUUSD behaviour | Bias |
|---------|-------|------------------|------|
| Asian | 00:00 – 07:00 | Tight range, low volume | Range / mean-reversion |
| London open | 07:00 – 09:00 | First real move, often the day's range | Trend-follow breakout |
| London | 09:00 – 12:00 | Cleaner trends | Trend-follow |
| London/NY overlap | 12:00 – 16:00 | Highest volatility, biggest moves | Trend-follow (best window) |
| NY | 16:00 – 21:00 | Reversal-prone after data | Caution around USD news |
| Late NY / close | 21:00 – 00:00 | Thinning liquidity | Skip |

**Avoid trading 5 min before and 15 min after** high-impact USD news (NFP, CPI, FOMC).

## Multi-timeframe framework

- **1H** — overall bias. Above EMA50 = long bias, below = short bias. EMA50 above EMA200 = bullish regime.
- **15m** — setup. Looking for pullback to EMA21 in trending regime, OR break of structure at key level.
- **5m** — entry trigger. Confirmation candle, RSI alignment, or micro-structure break.
- **1m** — fine-tune entry only. Never use 1m as the setup TF.

<!-- AUTO-START -->

## Strategy v2.1  (auto-tuned)

**Latest backtest:** 71 trades, win rate 66.2%, expectancy +0.399R, total +28.35R, max DD -6.60R, profit factor 2.17

**Enabled components:** structure, liquidity, order_blocks, fvg, premium_discount, sentiment, model_a, model_b

**Disabled components:** killzones, rsi_confluence, ema_confluence, rsi_confluence

**Risk & exits**

- Risk per trade: 0.5%
- SL anchor: structural (sweep wick / OB edge / FVG edge) + 0.3× ATR buffer
- Min SL: 0.8× ATR, max: 3.0× ATR
- TP1: 1.0R (close 50%)
- TP2: 2.0R (close 30%)
- Runner trail: 2.0× ATR

**Entry models**

- Model A (sweep + CHOCH): **ON** (sweep ≤ 5 bars before CHOCH, CHOCH ≤ 5 bars old)
- Model B (OB / FVG retest): **ON** (no opposing CHOCH within 30 bars)

**Sentiment gate**

- Sentiment usage: **ON**
- Long requires sentiment ≥ -0.4
- Short requires sentiment ≤ 0.4
- Veto if |sentiment| ≥ 0.8

**Last auto-changes:**

- toggle use_premium_discount -> True

<!-- AUTO-END -->

## Why these rules exist (rationale — do not delete)

- **EMA stack** (8/21/50/200): captures micro / short / medium / long trend. Standard for gold.
- **ATR-based SL**: gold's volatility regime shifts daily; fixed-pip SLs get whipsawed.
- **Session filtering**: 70%+ of clean XAUUSD trends happen in London or LDN/NY overlap.
- **Three-leg exit**: secures profit, removes risk, lets winners run. This is what gives the 1:2 / 1:3 / 1:4 outcomes the user asked for, on average.
- **Sentiment gate** (not driver): news doesn't predict price reliably, but extreme sentiment against your technical thesis usually wins. So sentiment vetoes, doesn't initiate.
