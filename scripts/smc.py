"""
Smart Money Concepts / ICT engine for XAUUSD.

Six components:
  1. swing_points()        — fractal swing high/low detection
  2. structure_events()    — BOS (break of structure) and CHOCH (change of character)
  3. liquidity_pools()     — equal highs/lows, session H/L, PDH/PDL; sweep detection
  4. order_blocks()        — last opposing candle before a displacement move (>= disp_atr × ATR)
  5. fair_value_gaps()     — 3-candle imbalances, mitigation tracking
  6. premium_discount()    — divide active swing range into halves; tag each bar's zone
  + killzones()            — London 07-10 UTC, NY AM 12:30-15 UTC; Asian range as liquidity

Pure-function design: every function takes a DataFrame (datetime, open, high, low,
close, volume, atr14) and returns either a new column Series or a list of structured
events. Nothing here trades — that's strategy.py's job.

References (consensus interpretations of ICT/SMC, backtest-friendly):
  - Swing point: high(low) is the max(min) over [i-w, i+w]. Window adapts to TF.
  - BOS: price closes beyond the most recent confirmed swing high(low) in the current trend.
  - CHOCH: price closes beyond the most recent confirmed swing low(high) — reverses trend.
  - Liquidity sweep: wick pierces a prior swing/EQH but body closes back inside.
  - Order block: last bearish (bullish) candle before a >= disp × ATR move up (down)
    within next N candles. Validity: while unmitigated.
  - FVG: 3-candle gap where candle[i-1].high < candle[i+1].low (bullish) or
    candle[i-1].low > candle[i+1].high (bearish). Mitigated at 50% fill.
  - Premium/discount: 50% level of the active swing range (last BOS swing).
"""
from __future__ import annotations
from dataclasses import dataclass, field, asdict
from typing import Optional, Literal
import pandas as pd
import numpy as np

# Adaptive swing window by timeframe
SWING_WINDOW = {"1min": 5, "5min": 5, "15min": 3, "30min": 3, "1h": 2, "4h": 2, "1day": 2}

# How far forward to look when validating an order block displacement
OB_LOOKAHEAD = 5  # bars

# OB displacement: minimum total move from OB candle to lookahead high(low), in ATR units
OB_DISP_ATR_DEFAULT = 1.5

# FVG: ignore gaps narrower than this many ATR units (noise)
FVG_MIN_ATR = 0.15

# Equal H/L tolerance in ATR units
EQ_TOL_ATR = 0.15


# ───────────────────────── data classes ─────────────────────────

@dataclass
class SwingPoint:
    idx: int
    ts: str
    price: float
    kind: Literal["HIGH", "LOW"]


@dataclass
class StructureEvent:
    idx: int
    ts: str
    kind: Literal["BOS_UP", "BOS_DOWN", "CHOCH_UP", "CHOCH_DOWN"]
    broke_swing_idx: int
    broke_swing_price: float
    new_trend: Literal["UP", "DOWN"]


@dataclass
class OrderBlock:
    idx: int                  # bar index of OB candle
    ts: str
    side: Literal["BULL", "BEAR"]  # bullish OB = expect price to bounce up off it
    top: float
    bottom: float
    displacement_atr: float   # how strong was the move that validated it
    mitigated: bool = False
    mitigated_at_idx: Optional[int] = None


@dataclass
class FairValueGap:
    idx: int                  # the middle candle's index (the gap is between [idx-1] and [idx+1])
    ts: str
    side: Literal["BULL", "BEAR"]
    top: float
    bottom: float
    mid: float
    mitigated: bool = False
    mitigated_at_idx: Optional[int] = None


@dataclass
class LiquidityZone:
    """An equal-highs or equal-lows cluster (where stops pile up)."""
    idx_first: int
    idx_last: int
    price: float
    side: Literal["BUY_SIDE", "SELL_SIDE"]  # buy-side = above price = stops of shorts
    swept: bool = False
    swept_at_idx: Optional[int] = None


# ───────────────────────── primitives ─────────────────────────

def swing_points(df: pd.DataFrame, tf: str = "5min") -> list[SwingPoint]:
    """Fractal swings. A swing high at i means high[i] is max over [i-w, i+w]."""
    w = SWING_WINDOW.get(tf, 3)
    highs = df["high"].values
    lows = df["low"].values
    n = len(df)
    out: list[SwingPoint] = []
    for i in range(w, n - w):
        h = highs[i]
        if h == highs[i - w : i + w + 1].max():
            # avoid duplicate touches at same level
            if not out or out[-1].kind != "HIGH" or out[-1].price != h:
                out.append(SwingPoint(i, df["datetime"].iloc[i].isoformat(), float(h), "HIGH"))
        l = lows[i]
        if l == lows[i - w : i + w + 1].min():
            if not out or out[-1].kind != "LOW" or out[-1].price != l:
                out.append(SwingPoint(i, df["datetime"].iloc[i].isoformat(), float(l), "LOW"))
    return out


def structure_events(df: pd.DataFrame, swings: list[SwingPoint]) -> list[StructureEvent]:
    """
    Walk swings in order. Track current trend.
    - In UP trend, a close > last HIGH = BOS_UP. A close < last LOW = CHOCH_DOWN.
    - In DOWN trend, a close < last LOW = BOS_DOWN. A close > last HIGH = CHOCH_UP.
    Initial trend determined by first 2 swings.
    """
    if len(swings) < 2:
        return []
    closes = df["close"].values
    events: list[StructureEvent] = []
    # bootstrap trend
    first_two = swings[:2]
    if first_two[0].kind == "LOW" and first_two[1].kind == "HIGH":
        trend = "UP"
    elif first_two[0].kind == "HIGH" and first_two[1].kind == "LOW":
        trend = "DOWN"
    else:
        trend = "UP"

    # rolling: most recent confirmed swing of each kind
    last_high: Optional[SwingPoint] = None
    last_low: Optional[SwingPoint] = None
    for s in swings:
        if s.kind == "HIGH":
            last_high = s
        else:
            last_low = s
    if last_high is None or last_low is None:
        return []

    # Walk bars forward looking for breaks of the *active* opposite swing
    last_high = swings[0] if swings[0].kind == "HIGH" else None
    last_low = swings[0] if swings[0].kind == "LOW" else None
    # As we walk forward we update last_high/last_low whenever we pass a swing's confirmation idx
    swing_iter = iter(swings)
    next_swing = next(swing_iter, None)

    for i in range(len(df)):
        # Reveal swings as their confirmation bar is reached
        while next_swing is not None and next_swing.idx <= i:
            if next_swing.kind == "HIGH":
                last_high = next_swing
            else:
                last_low = next_swing
            next_swing = next(swing_iter, None)

        if last_high is None or last_low is None:
            continue

        c = closes[i]
        if trend == "UP":
            if c > last_high.price and i > last_high.idx:
                events.append(StructureEvent(
                    i, df["datetime"].iloc[i].isoformat(), "BOS_UP",
                    last_high.idx, last_high.price, "UP"))
                # consume — next break must be a new HH
                last_high = SwingPoint(i, events[-1].ts, c, "HIGH")
            elif c < last_low.price and i > last_low.idx:
                events.append(StructureEvent(
                    i, df["datetime"].iloc[i].isoformat(), "CHOCH_DOWN",
                    last_low.idx, last_low.price, "DOWN"))
                trend = "DOWN"
                last_low = SwingPoint(i, events[-1].ts, c, "LOW")
        else:  # DOWN
            if c < last_low.price and i > last_low.idx:
                events.append(StructureEvent(
                    i, df["datetime"].iloc[i].isoformat(), "BOS_DOWN",
                    last_low.idx, last_low.price, "DOWN"))
                last_low = SwingPoint(i, events[-1].ts, c, "LOW")
            elif c > last_high.price and i > last_high.idx:
                events.append(StructureEvent(
                    i, df["datetime"].iloc[i].isoformat(), "CHOCH_UP",
                    last_high.idx, last_high.price, "UP"))
                trend = "UP"
                last_high = SwingPoint(i, events[-1].ts, c, "HIGH")
    return events


def liquidity_pools(df: pd.DataFrame, swings: list[SwingPoint],
                    tol_atr: float = EQ_TOL_ATR) -> list[LiquidityZone]:
    """
    Find equal-high and equal-low clusters: 2+ swings of the same kind within tol_atr × ATR.
    Mark each cluster's last touch as the liquidity level. Detect sweeps (wick > level then
    close back inside) across the whole DataFrame.
    """
    atr = df["atr14"].bfill().values
    zones: list[LiquidityZone] = []
    by_kind = {"HIGH": [s for s in swings if s.kind == "HIGH"],
               "LOW":  [s for s in swings if s.kind == "LOW"]}
    for kind, lst in by_kind.items():
        used = set()
        for i, s in enumerate(lst):
            if i in used:
                continue
            cluster = [s]
            tol = tol_atr * atr[s.idx] if s.idx < len(atr) else 0.2
            for j in range(i + 1, len(lst)):
                if j in used:
                    continue
                if abs(lst[j].price - s.price) <= tol:
                    cluster.append(lst[j])
                    used.add(j)
            if len(cluster) >= 2:
                level = sum(c.price for c in cluster) / len(cluster)
                zones.append(LiquidityZone(
                    idx_first=cluster[0].idx, idx_last=cluster[-1].idx,
                    price=level,
                    side="BUY_SIDE" if kind == "HIGH" else "SELL_SIDE"))

    # Detect sweeps: after the zone's idx_last, find a bar that wicks past level
    # but closes back inside (body fails to break)
    highs, lows, closes = df["high"].values, df["low"].values, df["close"].values
    for z in zones:
        for i in range(z.idx_last + 1, len(df)):
            if z.side == "BUY_SIDE":
                if highs[i] > z.price and closes[i] < z.price:
                    z.swept = True
                    z.swept_at_idx = i
                    break
            else:
                if lows[i] < z.price and closes[i] > z.price:
                    z.swept = True
                    z.swept_at_idx = i
                    break
    return zones


def order_blocks(df: pd.DataFrame, disp_atr: float = OB_DISP_ATR_DEFAULT,
                 lookahead: int = OB_LOOKAHEAD) -> list[OrderBlock]:
    """
    A bullish OB = last bearish candle before a strong UP displacement.
    A bearish OB = last bullish candle before a strong DOWN displacement.

    Displacement: max(high) over [i+1, i+lookahead] - candle.close >= disp_atr × atr14[i].
    We require the *next* candle to be strongly in the displacement direction (sanity).
    """
    o, h, l, c = df["open"].values, df["high"].values, df["low"].values, df["close"].values
    atr = df["atr14"].bfill().values
    n = len(df)
    obs: list[OrderBlock] = []
    for i in range(20, n - lookahead - 1):
        a = atr[i]
        if a <= 0 or np.isnan(a):
            continue
        threshold = disp_atr * a
        # bullish OB: this candle bearish, next pushes up, sustained displacement up
        is_bear = c[i] < o[i]
        next_up = c[i + 1] > o[i + 1] and (c[i + 1] - o[i + 1]) > 0.4 * a
        if is_bear and next_up:
            max_high = h[i + 1 : i + 1 + lookahead].max()
            if max_high - c[i] >= threshold:
                obs.append(OrderBlock(
                    idx=i, ts=df["datetime"].iloc[i].isoformat(), side="BULL",
                    top=float(max(o[i], c[i])), bottom=float(l[i]),
                    displacement_atr=float((max_high - c[i]) / a)))
                continue  # don't also mark this as bearish
        # bearish OB
        is_bull = c[i] > o[i]
        next_dn = c[i + 1] < o[i + 1] and (o[i + 1] - c[i + 1]) > 0.4 * a
        if is_bull and next_dn:
            min_low = l[i + 1 : i + 1 + lookahead].min()
            if c[i] - min_low >= threshold:
                obs.append(OrderBlock(
                    idx=i, ts=df["datetime"].iloc[i].isoformat(), side="BEAR",
                    top=float(h[i]), bottom=float(min(o[i], c[i])),
                    displacement_atr=float((c[i] - min_low) / a)))

    # mitigation: bullish OB mitigated when low pierces the OB top going down
    # (price returned to it). bearish OB mitigated when high pierces OB bottom going up.
    # Once mitigated, it is consumed for trading. (First touch only.)
    for ob in obs:
        for j in range(ob.idx + 2, n):
            if ob.side == "BULL":
                if l[j] <= ob.top:
                    ob.mitigated = True
                    ob.mitigated_at_idx = j
                    break
            else:
                if h[j] >= ob.bottom:
                    ob.mitigated = True
                    ob.mitigated_at_idx = j
                    break
    return obs


def fair_value_gaps(df: pd.DataFrame, min_atr: float = FVG_MIN_ATR) -> list[FairValueGap]:
    """3-candle imbalances. Bullish: high[i-1] < low[i+1]. Bearish: low[i-1] > high[i+1]."""
    h, l = df["high"].values, df["low"].values
    atr = df["atr14"].bfill().values
    n = len(df)
    fvgs: list[FairValueGap] = []
    for i in range(1, n - 1):
        a = atr[i] if not np.isnan(atr[i]) else 0
        if a <= 0:
            continue
        if h[i - 1] < l[i + 1]:
            gap = l[i + 1] - h[i - 1]
            if gap >= min_atr * a:
                fvgs.append(FairValueGap(
                    idx=i, ts=df["datetime"].iloc[i].isoformat(), side="BULL",
                    top=float(l[i + 1]), bottom=float(h[i - 1]),
                    mid=float((l[i + 1] + h[i - 1]) / 2)))
        elif l[i - 1] > h[i + 1]:
            gap = l[i - 1] - h[i + 1]
            if gap >= min_atr * a:
                fvgs.append(FairValueGap(
                    idx=i, ts=df["datetime"].iloc[i].isoformat(), side="BEAR",
                    top=float(l[i - 1]), bottom=float(h[i + 1]),
                    mid=float((l[i - 1] + h[i + 1]) / 2)))
    # Mitigation: bullish FVG mitigated when low pierces 50% (mid) going down.
    # bearish FVG mitigated when high pierces 50% going up.
    for fvg in fvgs:
        for j in range(fvg.idx + 2, n):
            if fvg.side == "BULL":
                if l[j] <= fvg.mid:
                    fvg.mitigated = True
                    fvg.mitigated_at_idx = j
                    break
            else:
                if h[j] >= fvg.mid:
                    fvg.mitigated = True
                    fvg.mitigated_at_idx = j
                    break
    return fvgs


def premium_discount(df: pd.DataFrame, events: list[StructureEvent]) -> pd.Series:
    """
    For each bar, tag as 'PREMIUM' (upper half of active swing range), 'DISCOUNT'
    (lower half), or 'EQ' (equilibrium ± 5%). The active range resets on each BOS/CHOCH
    in the new direction, anchored to the structure's broken swing and the high(low)
    achieved since.
    """
    n = len(df)
    tag = ["NONE"] * n
    if not events:
        return pd.Series(tag, index=df.index)
    h, l = df["high"].values, df["low"].values
    # walk events in order; between events the range is anchored to (broken swing, opposite extreme so far)
    for k, ev in enumerate(events):
        start = ev.idx
        end = events[k + 1].idx if k + 1 < len(events) else n
        if ev.new_trend == "UP":
            anchor_low = ev.broke_swing_price  # the swing that was just broken UP through? actually that's the high.
            # Reinterpret: in BOS_UP, the broken swing is a swing HIGH. Range is from
            # the most recent swing LOW before this BOS up to the highs being made after.
            # Easier: range_low = min(low) since last opposite-direction structure event
            range_low = min(l[max(0, start - 50):start + 1].min(), ev.broke_swing_price)
            for i in range(start, end):
                range_high = h[start:i + 1].max()
                if range_high <= range_low:
                    tag[i] = "EQ"; continue
                pos = (h[i] + l[i]) / 2
                mid = (range_high + range_low) / 2
                if pos > mid + 0.05 * (range_high - range_low):
                    tag[i] = "PREMIUM"
                elif pos < mid - 0.05 * (range_high - range_low):
                    tag[i] = "DISCOUNT"
                else:
                    tag[i] = "EQ"
        else:  # DOWN
            range_high = max(h[max(0, start - 50):start + 1].max(), ev.broke_swing_price)
            for i in range(start, end):
                range_low = l[start:i + 1].min()
                if range_high <= range_low:
                    tag[i] = "EQ"; continue
                pos = (h[i] + l[i]) / 2
                mid = (range_high + range_low) / 2
                if pos > mid + 0.05 * (range_high - range_low):
                    tag[i] = "PREMIUM"
                elif pos < mid - 0.05 * (range_high - range_low):
                    tag[i] = "DISCOUNT"
                else:
                    tag[i] = "EQ"
    return pd.Series(tag, index=df.index)


def killzone_tag(df: pd.DataFrame) -> pd.Series:
    """ICT killzones in UTC."""
    def tag(ts):
        h, m = ts.hour, ts.minute
        if h < 7:
            return "ASIAN_RANGE"
        if 7 <= h < 10:
            return "LONDON_KZ"
        if (h == 12 and m >= 30) or (13 <= h < 15):
            return "NY_AM_KZ"
        if 15 <= h < 16:
            return "NY_PM_OPEN"
        return "OTHER"
    return df["datetime"].apply(tag)


def asian_range(df: pd.DataFrame) -> pd.DataFrame:
    """
    For each UTC day in df, compute the Asian range (00:00-07:00 UTC) high and low.
    Returns df with two new columns: asian_high, asian_low (forward-filled for the rest of the day).
    """
    out = df.copy()
    out["_date"] = out["datetime"].dt.date
    out["_hour"] = out["datetime"].dt.hour
    asia_mask = out["_hour"] < 7
    asia = out[asia_mask].groupby("_date").agg(asian_high=("high", "max"), asian_low=("low", "min"))
    out = out.merge(asia, left_on="_date", right_index=True, how="left")
    out = out.drop(columns=["_date", "_hour"])
    return out


# ───────────────────────── context bundle ─────────────────────────

@dataclass
class SMCContext:
    """Everything strategy.py needs to make a decision on the current bar."""
    tf: str
    last_idx: int
    last_close: float
    last_ts: str
    htf_trend: str                          # "UP", "DOWN", "RANGE"
    last_structure: Optional[StructureEvent]
    recent_sweep: Optional[LiquidityZone]   # most recent swept zone within last K bars
    nearest_unmit_bull_ob: Optional[OrderBlock]
    nearest_unmit_bear_ob: Optional[OrderBlock]
    nearest_unmit_bull_fvg: Optional[FairValueGap]
    nearest_unmit_bear_fvg: Optional[FairValueGap]
    pd_zone: str                            # "PREMIUM" | "DISCOUNT" | "EQ" | "NONE"
    killzone: str                           # "LONDON_KZ" | "NY_AM_KZ" | "ASIAN_RANGE" | "OTHER"
    in_killzone: bool
    asian_high: Optional[float]
    asian_low: Optional[float]
    atr: float


def build_context(df: pd.DataFrame, tf: str = "5min", sweep_window: int = 5) -> SMCContext:
    """Compute all SMC primitives on df and return a snapshot of the latest bar."""
    if "atr14" not in df.columns:
        # backfill ATR — many callers will already have it, but be robust
        from indicators import atr as _atr
        df = df.copy()
        df["atr14"] = _atr(df, 14)
    df_ar = asian_range(df)
    sws = swing_points(df, tf=tf)
    evs = structure_events(df, sws)
    obs = order_blocks(df)
    fvgs = fair_value_gaps(df)
    pd_zones = premium_discount(df, evs)
    kz = killzone_tag(df)

    i = len(df) - 1
    last_ts = df["datetime"].iloc[i].isoformat()
    last_close = float(df["close"].iloc[i])
    atr_now = float(df["atr14"].iloc[i]) if not pd.isna(df["atr14"].iloc[i]) else 0.0

    # HTF trend = direction of the most recent structure event's new_trend
    last_structure = evs[-1] if evs else None
    htf_trend = last_structure.new_trend if last_structure else "RANGE"

    # Most recent sweep in the last sweep_window bars
    recent_sweep = None
    liquidity = liquidity_pools(df, sws)
    swept_recent = [z for z in liquidity if z.swept and z.swept_at_idx is not None
                    and (i - z.swept_at_idx) <= sweep_window]
    if swept_recent:
        recent_sweep = sorted(swept_recent, key=lambda z: z.swept_at_idx)[-1]

    # Nearest unmitigated OBs / FVGs (closest to current price)
    def nearest_unmit(items, side):
        cands = [x for x in items if x.side == side and not x.mitigated and x.idx < i]
        if not cands:
            return None
        return min(cands, key=lambda x: abs(((x.top + x.bottom) / 2) - last_close))

    return SMCContext(
        tf=tf, last_idx=i, last_close=last_close, last_ts=last_ts,
        htf_trend=htf_trend, last_structure=last_structure,
        recent_sweep=recent_sweep,
        nearest_unmit_bull_ob=nearest_unmit(obs, "BULL"),
        nearest_unmit_bear_ob=nearest_unmit(obs, "BEAR"),
        nearest_unmit_bull_fvg=nearest_unmit(fvgs, "BULL"),
        nearest_unmit_bear_fvg=nearest_unmit(fvgs, "BEAR"),
        pd_zone=str(pd_zones.iloc[i]) if i < len(pd_zones) else "NONE",
        killzone=str(kz.iloc[i]),
        in_killzone=str(kz.iloc[i]) in ("LONDON_KZ", "NY_AM_KZ"),
        asian_high=float(df_ar["asian_high"].iloc[i]) if "asian_high" in df_ar.columns
                   and not pd.isna(df_ar["asian_high"].iloc[i]) else None,
        asian_low=float(df_ar["asian_low"].iloc[i]) if "asian_low" in df_ar.columns
                  and not pd.isna(df_ar["asian_low"].iloc[i]) else None,
        atr=atr_now,
    )


if __name__ == "__main__":
    from data_client import get_ohlc
    from indicators import enrich
    df = enrich(get_ohlc("5min", limit=500))
    ctx = build_context(df, tf="5min")
    print("HTF trend:", ctx.htf_trend, " killzone:", ctx.killzone,
          " PD zone:", ctx.pd_zone, " ATR:", round(ctx.atr, 3))
    if ctx.last_structure:
        print(f"Last structure event: {ctx.last_structure.kind} at {ctx.last_structure.ts}")
    if ctx.recent_sweep:
        print(f"Recent sweep: {ctx.recent_sweep.side} @ {ctx.recent_sweep.price:.2f}")
    for label, x in [
        ("Bull OB", ctx.nearest_unmit_bull_ob), ("Bear OB", ctx.nearest_unmit_bear_ob),
        ("Bull FVG", ctx.nearest_unmit_bull_fvg), ("Bear FVG", ctx.nearest_unmit_bear_fvg),
    ]:
        if x:
            print(f"  {label}: {x.bottom:.2f}–{x.top:.2f}")


# ═════════════════════════════════════════════════════════════════
#  CACHE + PRECOMPUTE
# ═════════════════════════════════════════════════════════════════
import hashlib
import pickle
from pathlib import Path as _Path

_CACHE_DIR = _Path(__file__).resolve().parent.parent / "data_cache" / "smc"
_CACHE_DIR.mkdir(parents=True, exist_ok=True)


@dataclass
class SMCData:
    """Precomputed SMC primitives for a whole DataFrame, plus fast per-bar lookups."""
    tf: str
    n: int
    df_ref: pd.DataFrame
    swings: list[SwingPoint]
    structure_events: list[StructureEvent]
    order_blocks: list[OrderBlock]
    fvgs: list[FairValueGap]
    liquidity_zones: list[LiquidityZone]
    pd_zones: pd.Series          # bar-indexed
    killzones: pd.Series         # bar-indexed
    asian_high: pd.Series
    asian_low: pd.Series
    # Pre-indexed lookup tables: event_at_or_before[i] -> last structure event idx<=i
    last_event_idx_by_bar: list[int]    # -1 if none
    # Pre-indexed swept liquidity zones by bar
    swept_zones_by_bar: list[list[int]]  # list of zone indices swept AT bar i
    # Active (unmitigated) OB/FVG lookups: for bar i, list of indices in self.order_blocks/fvgs that are unmitigated AND idx < i
    # Built once via a forward walk; updated by tracking mitigation_at_idx.


def _df_signature(df: pd.DataFrame, tf: str) -> str:
    """Stable hash for cache key: bar count + first/last timestamps + tf."""
    if len(df) == 0:
        return f"empty_{tf}"
    first = df["datetime"].iloc[0].isoformat()
    last = df["datetime"].iloc[-1].isoformat()
    raw = f"{tf}|{len(df)}|{first}|{last}|v2"
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def _cache_path(sig: str) -> _Path:
    return _CACHE_DIR / f"smc_{sig}.pkl"


def precompute_all(df: pd.DataFrame, tf: str = "5min", use_cache: bool = True) -> SMCData:
    """
    Run swings, structure, OBs, FVGs, liquidity, PD, killzones, asian range
    ONCE for the whole DataFrame. Returns an SMCData bundle that supports
    fast per-bar lookups via context_at(smc, i).

    Cached to data_cache/smc/ keyed on (tf, n, first_ts, last_ts).
    """
    if "atr14" not in df.columns:
        from indicators import atr as _atr_fn
        df = df.copy()
        df["atr14"] = _atr_fn(df, 14)

    if use_cache:
        sig = _df_signature(df, tf)
        cp = _cache_path(sig)
        if cp.exists():
            try:
                with open(cp, "rb") as f:
                    cached = pickle.load(f)
                # Reattach the DataFrame reference (not pickled — would bloat cache)
                cached.df_ref = df
                return cached
            except Exception:
                pass  # fall through and recompute

    # Compute all primitives
    sws = swing_points(df, tf=tf)
    evs = structure_events(df, sws)
    obs = order_blocks(df)
    fvgs = fair_value_gaps(df)
    liq = liquidity_pools(df, sws)
    pd_zones = premium_discount(df, evs)
    kz = killzone_tag(df)
    df_ar = asian_range(df)

    n = len(df)
    # Forward-walk: for each bar i, what's the most recent structure event?
    last_event_idx_by_bar = [-1] * n
    ev_ptr = 0
    cur = -1
    for i in range(n):
        while ev_ptr < len(evs) and evs[ev_ptr].idx <= i:
            cur = ev_ptr
            ev_ptr += 1
        last_event_idx_by_bar[i] = cur

    # For each bar, which liquidity zones got swept AT that bar (so strategy can query "recently swept")
    swept_zones_by_bar = [[] for _ in range(n)]
    for z_idx, z in enumerate(liq):
        if z.swept and z.swept_at_idx is not None and 0 <= z.swept_at_idx < n:
            swept_zones_by_bar[z.swept_at_idx].append(z_idx)

    data = SMCData(
        tf=tf, n=n, df_ref=df, swings=sws, structure_events=evs,
        order_blocks=obs, fvgs=fvgs, liquidity_zones=liq,
        pd_zones=pd_zones, killzones=kz,
        asian_high=df_ar["asian_high"], asian_low=df_ar["asian_low"],
        last_event_idx_by_bar=last_event_idx_by_bar,
        swept_zones_by_bar=swept_zones_by_bar,
    )

    if use_cache:
        try:
            sig = _df_signature(df, tf)
            cp = _cache_path(sig)
            tmp = data.df_ref
            data.df_ref = None  # don't pickle the big df
            with open(cp, "wb") as f:
                pickle.dump(data, f, protocol=pickle.HIGHEST_PROTOCOL)
            data.df_ref = tmp
        except Exception:
            pass

    return data


def context_at(smc: SMCData, i: int, sweep_window: int = 5) -> SMCContext:
    """
    Fast per-bar context — O(K) where K is the number of OBs/FVGs (typically <300).
    Slices precomputed arrays. No recomputation.
    """
    df = smc.df_ref
    if df is None:
        raise RuntimeError("SMCData.df_ref is None — call precompute_all with a real DataFrame")
    if i < 0 or i >= smc.n:
        raise IndexError(f"bar index {i} out of range [0, {smc.n})")
    last_close = float(df["close"].iloc[i])
    last_ts = df["datetime"].iloc[i].isoformat()
    atr_now = float(df["atr14"].iloc[i]) if not pd.isna(df["atr14"].iloc[i]) else 0.0

    # Last structure event at or before i
    ev_idx = smc.last_event_idx_by_bar[i] if i < len(smc.last_event_idx_by_bar) else -1
    last_structure = smc.structure_events[ev_idx] if ev_idx >= 0 else None
    htf_trend = last_structure.new_trend if last_structure else "RANGE"

    # Recent sweep (any liquidity zone swept in last sweep_window bars, up to and including bar i)
    recent_sweep = None
    best_swept_idx = -1
    lo = max(0, i - sweep_window)
    for j in range(lo, i + 1):
        for z_idx in smc.swept_zones_by_bar[j]:
            if smc.liquidity_zones[z_idx].swept_at_idx is not None and \
               smc.liquidity_zones[z_idx].swept_at_idx > best_swept_idx:
                best_swept_idx = smc.liquidity_zones[z_idx].swept_at_idx
                recent_sweep = smc.liquidity_zones[z_idx]

    # Nearest unmitigated OB / FVG: an item is "unmitigated as of bar i" if its
    # mitigated_at_idx is None OR > i, and its own idx < i.
    def nearest(items, side):
        cands = []
        for it in items:
            if it.side != side or it.idx >= i:
                continue
            if it.mitigated and it.mitigated_at_idx is not None and it.mitigated_at_idx <= i:
                continue
            cands.append(it)
        if not cands:
            return None
        return min(cands, key=lambda x: abs(((x.top + x.bottom) / 2) - last_close))

    pd_zone = str(smc.pd_zones.iloc[i]) if i < len(smc.pd_zones) else "NONE"
    kz = str(smc.killzones.iloc[i])
    asian_h = float(smc.asian_high.iloc[i]) if i < len(smc.asian_high) and not pd.isna(smc.asian_high.iloc[i]) else None
    asian_l = float(smc.asian_low.iloc[i]) if i < len(smc.asian_low) and not pd.isna(smc.asian_low.iloc[i]) else None

    return SMCContext(
        tf=smc.tf, last_idx=i, last_close=last_close, last_ts=last_ts,
        htf_trend=htf_trend, last_structure=last_structure,
        recent_sweep=recent_sweep,
        nearest_unmit_bull_ob=nearest(smc.order_blocks, "BULL"),
        nearest_unmit_bear_ob=nearest(smc.order_blocks, "BEAR"),
        nearest_unmit_bull_fvg=nearest(smc.fvgs, "BULL"),
        nearest_unmit_bear_fvg=nearest(smc.fvgs, "BEAR"),
        pd_zone=pd_zone, killzone=kz,
        in_killzone=kz in ("LONDON_KZ", "NY_AM_KZ"),
        asian_high=asian_h, asian_low=asian_l, atr=atr_now,
    )
