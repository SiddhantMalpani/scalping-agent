# XAUUSD Strategy v1.0 (seed — will be rewritten by self_improve.py)

> This is the seed rulebook. The self-improvement loop will rewrite it.
> Anything between `<!-- AUTO-START -->

## Auto-tuned parameters (version 1.0)

These were rewritten by the self-improvement loop. The reasoning is in `learnings.md`.

**Risk & exits**

- Risk per trade: 0.5%
- Min R:R: 1.5
- SL ATR mult: 1.2 (min 0.8, max 2.5)
- TP1: 1.0R (close 50%)
- TP2: 2.0R (close 30%)
- Runner trail: 2.0x ATR

**Filters**

- ATR window: 0.1 – 1.5
- RSI long: 40–70
- RSI short: 30–60
- EMA21 pullback: within 0.3x ATR
- Allowed sessions: LDN_OPEN, LDN, LDN_NY

**Sentiment gate**

- Long requires sentiment >= -0.2
- Short requires sentiment <= 0.2
- Veto if |sentiment| >= 0.7
- Size boost 1.2x when sentiment aligned beyond 0.3

**Last auto-changes:**

- Reverted v1.1 — no improvement.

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

## Auto-tuned parameters (version 1.0)

These were rewritten by the self-improvement loop. The reasoning is in `learnings.md`.

**Risk & exits**

- Risk per trade: 0.5%
- Min R:R: 1.5
- SL ATR mult: 1.2 (min 0.8, max 2.5)
- TP1: 1.0R (close 50%)
- TP2: 2.0R (close 30%)
- Runner trail: 2.0x ATR

**Filters**

- ATR window: 0.1 – 1.5
- RSI long: 40–70
- RSI short: 30–60
- EMA21 pullback: within 0.3x ATR
- Allowed sessions: LDN_OPEN, LDN, LDN_NY

**Sentiment gate**

- Long requires sentiment >= -0.2
- Short requires sentiment <= 0.2
- Veto if |sentiment| >= 0.7
- Size boost 1.2x when sentiment aligned beyond 0.3

**Last auto-changes:**

- Reverted v1.1 — no improvement.

<!-- AUTO-END -->

## Why these rules exist (rationale — do not delete)

- **EMA stack** (8/21/50/200): captures micro / short / medium / long trend. Standard for gold.
- **ATR-based SL**: gold's volatility regime shifts daily; fixed-pip SLs get whipsawed.
- **Session filtering**: 70%+ of clean XAUUSD trends happen in London or LDN/NY overlap.
- **Three-leg exit**: secures profit, removes risk, lets winners run. This is what gives the 1:2 / 1:3 / 1:4 outcomes the user asked for, on average.
- **Sentiment gate** (not driver): news doesn't predict price reliably, but extreme sentiment against your technical thesis usually wins. So sentiment vetoes, doesn't initiate.
