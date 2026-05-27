# Learnings log — XAUUSD strategy

Append-only. Every entry has: date, trigger (which backtest/run revealed it), the pattern observed, the evidence (trade IDs and stats), the rule change made in `strategy.md`, and the post-change result.

Format:

```
## YYYY-MM-DD HH:MM — <one-line headline>

**Trigger:** backtest run_<id>
**Pattern observed:** ...
**Evidence:** N trades, win rate X%, expectancy Y R, trade IDs [...]
**Change made:** ...
**Post-change result:** ...
```

---

(No learnings yet. First backtest will populate this.)

## 2026-05-17 19:02 UTC — v1.1 (reverted)

**Trigger:** self_improve cycle

**Before:** trades=35, win_rate=0.0, expectancy=-0.448R, total=-15.67R, max_dd=-15.67R

**Proposed changes:**
- Removed session LDN (n=13, avg=-0.429R, win_rate=0.0).
- Removed session LDN_NY (n=16, avg=-0.478R, win_rate=0.0).
- Tightened RSI gate (long_min=45, short_max=55).

**After:** trades=6, win_rate=0.0, expectancy=-0.408R, total=-2.45R, max_dd=-2.45R

**Decision:** REVERTED (expectancy did not improve; trade volume collapsed).

## 2026-05-17 19:03 UTC — v1.1 (reverted)

**Trigger:** self_improve cycle

**Before:** trades=35, win_rate=0.171, expectancy=-0.566R, total=-19.81R, max_dd=-19.81R

**Proposed changes:**
- Removed session LDN (n=13, avg=-0.655R, win_rate=0.231).
- Removed session LDN_NY (n=16, avg=-0.614R, win_rate=0.125).
- Tightened RSI gate (long_min=45, short_max=55).

**After:** trades=6, win_rate=0.167, expectancy=-0.244R, total=-1.47R, max_dd=-1.47R

**Decision:** REVERTED (expectancy did not improve; trade volume collapsed).

## 2026-05-17 20:16 UTC — v2.1 (KEPT)

**Before:** trades=181, win_rate=60.2%, expectancy=+0.221R, total=+39.97R, score=+1.210

**After:** trades=71, win_rate=66.2%, expectancy=+0.399R, total=+28.35R, score=+2.185

**Changes:**
- toggle use_premium_discount -> True

## 2026-05-17 20:17 UTC — v2.2 (KEPT)

**Before:** trades=71, win_rate=66.2%, expectancy=+0.399R, total=+28.35R, score=+2.185

**After:** trades=50, win_rate=70.0%, expectancy=+0.535R, total=+26.73R, score=+2.930

**Changes:**
- toggle use_fvg -> False

## 2026-05-17 20:19 UTC — v2.3 (KEPT)

**Before:** trades=50, win_rate=70.0%, expectancy=+0.535R, total=+26.73R, score=+2.930

**After:** trades=50, win_rate=72.0%, expectancy=+0.584R, total=+29.19R, score=+3.199

**Changes:**
- sl_atr_buffer -> 0.5

## 2026-05-17 20:21 UTC — v2.4 (KEPT)

**Before:** trades=50, win_rate=72.0%, expectancy=+0.584R, total=+29.19R, score=+3.199

**After:** trades=49, win_rate=73.5%, expectancy=+0.616R, total=+30.19R, score=+3.374

**Changes:**
- toggle use_rsi_confluence -> True

## 2026-05-18 17:25 UTC — v2.5 (KEPT)

**Before:** trades=96, win_rate=71.9%, expectancy=+0.554R, total=+53.16R, score=+3.034

**After:** trades=95, win_rate=72.6%, expectancy=+0.570R, total=+54.17R, score=+3.122

**Changes:**
- toggle enable_model_a -> False

## 2026-05-18 17:42 UTC — v2.6 (KEPT)

**Before:** trades=401, win_rate=69.8%, expectancy=+0.474R, total=+190.21R, score=+2.596

**After:** trades=401, win_rate=71.6%, expectancy=+0.525R, total=+210.37R, score=+2.876

**Changes:**
- sl_atr_buffer -> 0.2

## 2026-05-18 17:55 UTC — v2.7 (KEPT)

**Before:** trades=401, win_rate=71.6%, expectancy=+0.525R, total=+210.37R, score=+2.876

**After:** trades=831, win_rate=71.0%, expectancy=+0.581R, total=+483.15R, score=+3.182

**Changes:**
- toggle use_premium_discount -> False

## 2026-05-18 18:41 UTC — v3.1 (KEPT)

**Before:** trades=330, win_rate=57.6%, expectancy=+0.172R, total=+56.91R, score=+0.942

**After:** trades=174, win_rate=70.1%, expectancy=+0.464R, total=+80.80R, score=+2.541

**Changes:**
- toggle use_fvg -> False

## 2026-05-18 18:57 UTC — v3.2 (KEPT)

**Before:** trades=174, win_rate=70.1%, expectancy=+0.464R, total=+80.80R, score=+2.541

**After:** trades=90, win_rate=75.6%, expectancy=+0.568R, total=+51.13R, score=+3.111

**Changes:**
- toggle use_premium_discount -> True

## 2026-05-18 19:13 UTC — v3.3 (KEPT)

**Before:** trades=90, win_rate=75.6%, expectancy=+0.568R, total=+51.13R, score=+3.111

**After:** trades=90, win_rate=76.7%, expectancy=+0.596R, total=+53.61R, score=+3.264

**Changes:**
- sl_atr_buffer -> 0.5

## 2026-05-20 17:55 UTC — v2.8 (KEPT)

**Before:** trades=186, win_rate=67.7%, expectancy=+0.450R, total=+83.78R, score=+2.465

**After:** trades=186, win_rate=59.7%, expectancy=+0.575R, total=+106.87R, score=+3.149

**Changes:**
- tp1_r -> 1.5

## 2026-05-20 17:56 UTC — v2.9 (KEPT)

**Before:** trades=186, win_rate=59.7%, expectancy=+0.575R, total=+106.87R, score=+3.149

**After:** trades=186, win_rate=59.7%, expectancy=+0.617R, total=+114.75R, score=+3.379

**Changes:**
- tp2_r -> 3.0

## 2026-05-20 17:59 UTC — v3.4 (KEPT)

**Before:** trades=13, win_rate=84.6%, expectancy=+0.959R, total=+12.47R, score=+3.458

**After:** trades=38, win_rate=78.9%, expectancy=+0.781R, total=+29.69R, score=+4.278

**Changes:**
- toggle use_premium_discount -> False

## 2026-05-20 18:00 UTC — v3.5 (KEPT)

**Before:** trades=38, win_rate=78.9%, expectancy=+0.781R, total=+29.69R, score=+4.278

**After:** trades=38, win_rate=73.7%, expectancy=+0.944R, total=+35.88R, score=+5.171

**Changes:**
- tp1_r -> 1.5

## 2026-05-20 18:02 UTC — v3.6 (KEPT)

**Before:** trades=38, win_rate=73.7%, expectancy=+0.944R, total=+35.88R, score=+5.171

**After:** trades=39, win_rate=74.4%, expectancy=+0.970R, total=+37.82R, score=+5.313

**Changes:**
- toggle use_rsi_confluence -> False

## 2026-05-27 18:48 UTC — v2.10 (KEPT)

**Before:** trades=192, win_rate=60.4%, expectancy=+0.570R, total=+109.41R, score=+3.122

**After:** trades=98, win_rate=61.2%, expectancy=+0.619R, total=+60.71R, score=+3.390

**Changes:**
- toggle use_premium_discount -> True

## 2026-05-27 18:49 UTC — v2.11 (KEPT)

**Before:** trades=98, win_rate=61.2%, expectancy=+0.619R, total=+60.71R, score=+3.390

**After:** trades=98, win_rate=63.3%, expectancy=+0.722R, total=+70.72R, score=+3.955

**Changes:**
- sl_atr_buffer -> 0.5

## 2026-05-27 18:50 UTC — v2.12 (KEPT)

**Before:** trades=98, win_rate=63.3%, expectancy=+0.722R, total=+70.72R, score=+3.955

**After:** trades=102, win_rate=63.7%, expectancy=+0.740R, total=+75.52R, score=+4.053

**Changes:**
- retest_no_choch_bars -> 15

## 2026-05-27 18:51 UTC — v3.7 (KEPT)

**Before:** trades=38, win_rate=76.3%, expectancy=+0.974R, total=+37.01R, score=+5.335

**After:** trades=38, win_rate=81.6%, expectancy=+1.081R, total=+41.09R, score=+5.921

**Changes:**
- sl_atr_buffer -> 0.2

## 2026-05-27 18:52 UTC — v3.8 (KEPT)

**Before:** trades=38, win_rate=81.6%, expectancy=+1.081R, total=+41.09R, score=+5.921

**After:** trades=38, win_rate=81.6%, expectancy=+1.177R, total=+44.71R, score=+6.447

**Changes:**
- runner_trail_atr_mult -> 2.5

## 2026-05-27 18:53 UTC — v3.9 (KEPT)

**Before:** trades=38, win_rate=81.6%, expectancy=+1.177R, total=+44.71R, score=+6.447

**After:** trades=37, win_rate=83.8%, expectancy=+1.238R, total=+45.79R, score=+6.781

**Changes:**
- toggle use_rsi_confluence -> True
