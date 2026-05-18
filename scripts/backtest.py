"""
Walk-forward backtest harness for XAUUSD strategy.

Walks bar-by-bar through historical 5m data, generates a signal at each step
(using the strategy with 1h / 15m / 5m context), simulates execution with
slippage and spread, manages the three-leg exit (TP1 50%, TP2 30%, runner 20%
trailed by 2x ATR), and logs every trade.

Outputs:
  - backtest_results/run_{ts}.json   (aggregate stats + every trade)
  - knowledge_base/trade_log.jsonl   (appended)
"""
from __future__ import annotations
import argparse
import json
import time
import uuid
from pathlib import Path
from datetime import datetime, timezone, timedelta
from typing import Optional

import pandas as pd

from data_client import get_ohlc
from indicators import enrich
from strategy import generate_signal, load_params
from smc import precompute_all

SKILL_ROOT = Path(__file__).resolve().parent.parent
RESULTS_DIR = SKILL_ROOT / "backtest_results"
TRADE_LOG = SKILL_ROOT / "knowledge_base" / "trade_log.jsonl"

# Execution costs (in XAUUSD price points). Calibrated for paper-trading
# on free-tier 5m data which is already smoothed. Real broker spread on a
# tight-spread broker (Exness Raw, IC Markets) is ~0.10 round trip.
SPREAD = 0.05      # 5 cents
SLIPPAGE = 0.02    # 2 cents per side


def _slice_to(df: pd.DataFrame, t: pd.Timestamp) -> pd.DataFrame:
    """Return rows with datetime <= t."""
    return df[df["datetime"] <= t].copy()


def _simulate_trade(sig, ltf_future: pd.DataFrame, params: dict) -> dict:
    """
    Walk forward from entry bar through future 5m bars, applying:
      - TP1 hit -> close 50%, move SL to entry
      - TP2 hit -> close another 30%
      - Runner -> trail by max(2*atr, behind each new swing)
      - SL hit -> close remaining at SL
    Returns trade outcome dict.
    """
    entry = sig.entry
    sl = sig.sl
    tp1 = sig.tp1
    tp2 = sig.tp2
    side = sig.side
    risk = sig.risk_per_unit

    # Apply entry slippage
    if side == "LONG":
        fill = entry + SPREAD / 2 + SLIPPAGE
        sl_eff = sl
    else:
        fill = entry - SPREAD / 2 - SLIPPAGE
        sl_eff = sl

    remaining_pct = 100.0
    realized_r = 0.0
    legs = []
    trail_sl = None
    trail_active = False
    tp1_hit = False
    tp2_hit = False

    for _, bar in ltf_future.iterrows():
        h, l, c = bar["high"], bar["low"], bar["close"]
        atr5 = bar["atr14"] if pd.notna(bar["atr14"]) else risk

        # 1) Check SL first (conservative: assume worst-case intrabar)
        if side == "LONG":
            sl_now = trail_sl if trail_sl is not None else sl_eff
            if l <= sl_now:
                pnl_per = (sl_now - fill)
                r_per = pnl_per / risk
                realized_r += r_per * (remaining_pct / 100)
                legs.append({"type": "SL", "px": sl_now, "pct": remaining_pct,
                             "r": r_per, "ts": bar["datetime"].isoformat()})
                remaining_pct = 0
                break
        else:
            sl_now = trail_sl if trail_sl is not None else sl_eff
            if h >= sl_now:
                pnl_per = (fill - sl_now)
                r_per = pnl_per / risk
                realized_r += r_per * (remaining_pct / 100)
                legs.append({"type": "SL", "px": sl_now, "pct": remaining_pct,
                             "r": r_per, "ts": bar["datetime"].isoformat()})
                remaining_pct = 0
                break

        # 2) Check TP1
        if not tp1_hit:
            if (side == "LONG" and h >= tp1) or (side == "SHORT" and l <= tp1):
                tp1_hit = True
                r_per = (tp1 - fill) / risk if side == "LONG" else (fill - tp1) / risk
                realized_r += r_per * 0.50
                legs.append({"type": "TP1", "px": tp1, "pct": 50,
                             "r": r_per, "ts": bar["datetime"].isoformat()})
                remaining_pct -= 50
                # Move SL to entry
                sl_eff = fill
                trail_sl = fill

        # 3) Check TP2
        if tp1_hit and not tp2_hit:
            if (side == "LONG" and h >= tp2) or (side == "SHORT" and l <= tp2):
                tp2_hit = True
                r_per = (tp2 - fill) / risk if side == "LONG" else (fill - tp2) / risk
                realized_r += r_per * 0.30
                legs.append({"type": "TP2", "px": tp2, "pct": 30,
                             "r": r_per, "ts": bar["datetime"].isoformat()})
                remaining_pct -= 30
                trail_active = True

        # 4) Trail the runner
        if trail_active and remaining_pct > 0:
            mult = params.get("runner_trail_atr_mult", 2.0)
            if side == "LONG":
                new_trail = c - mult * atr5
                if trail_sl is None or new_trail > trail_sl:
                    trail_sl = new_trail
            else:
                new_trail = c + mult * atr5
                if trail_sl is None or new_trail < trail_sl:
                    trail_sl = new_trail

    # 5) If still open at end of data, close at last close
    if remaining_pct > 0 and len(ltf_future) > 0:
        last = ltf_future.iloc[-1]
        last_c = last["close"]
        r_per = (last_c - fill) / risk if side == "LONG" else (fill - last_c) / risk
        realized_r += r_per * (remaining_pct / 100)
        legs.append({"type": "EOD", "px": last_c, "pct": remaining_pct,
                     "r": r_per, "ts": last["datetime"].isoformat()})

    return {
        "side": side,
        "entry_ts": sig.ts,
        "entry": fill,
        "sl_initial": sl_eff if not tp1_hit else None,
        "tp1": tp1,
        "tp2": tp2,
        "session": sig.session,
        "htf_bias": sig.htf_bias,
        "confluence": sig.confluence,
        "reason": sig.reason,
        "sentiment_score": sig.sentiment_score,
        "size_mult": sig.size_mult,
        "legs": legs,
        "realized_r": round(realized_r, 3),
        "tp1_hit": tp1_hit,
        "tp2_hit": tp2_hit,
        "fully_closed": remaining_pct == 0,
    }


def run_backtest(days: int = 30, ltf: str = "5min", sentiment_score: float = 0.0,
                 max_bars: int = 5000, cooldown_bars: int = 6) -> dict:
    """
    days: how far back to pull data
    ltf: lower timeframe to walk
    sentiment_score: static score for backtest (live use pulls real sentiment)
    cooldown_bars: minimum LTF bars between trade entries
    """
    print(f"[backtest] Pulling {days}d of XAUUSD data...")
    end = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    start = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")

    h1 = enrich(get_ohlc("1h", start=start, end=end, limit=days * 24))
    m15 = enrich(get_ohlc("15min", start=start, end=end, limit=days * 96))
    m5 = enrich(get_ohlc(ltf, start=start, end=end, limit=min(days * 288, max_bars)))

    print(f"[backtest] Bars: 1h={len(h1)}, 15m={len(m15)}, 5m={len(m5)}")
    if len(m5) < 250:
        raise RuntimeError(f"Not enough 5m bars to backtest: {len(m5)}")

    # Precompute SMC primitives ONCE for HTF and LTF (huge speedup)
    print("[backtest] Precomputing SMC primitives (cached on disk)...")
    import time as _t
    _t0 = _t.time()
    smc_htf = precompute_all(h1, tf="1h")
    smc_ltf = precompute_all(m5, tf="5min")
    print(f"[backtest] SMC precompute done in {_t.time() - _t0:.1f}s "
          f"(LTF events={len(smc_ltf.structure_events)}, OBs={len(smc_ltf.order_blocks)}, "
          f"FVGs={len(smc_ltf.fvgs)})")

    # Build a per-LTF-bar -> HTF-bar lookup so we slice both DataFrames at the right point
    htf_times = h1["datetime"].values
    htf_idx_for_ltf = []
    j = 0
    for ts in m5["datetime"].values:
        while j + 1 < len(htf_times) and htf_times[j + 1] <= ts:
            j += 1
        htf_idx_for_ltf.append(j)

    params = load_params()
    trades = []
    last_entry_idx = -cooldown_bars - 1

    # Need warmup
    for i in range(200, len(m5) - 24):
        if i - last_entry_idx < cooldown_bars:
            continue
        h_idx = htf_idx_for_ltf[i]
        if h_idx < 30:
            continue

        sig = generate_signal(
            h1.iloc[: h_idx + 1], m15.tail(200), m5.iloc[: i + 1],
            sentiment_score=sentiment_score, params=params,
            smc_htf=smc_htf, smc_ltf=smc_ltf,
            htf_idx=h_idx, ltf_idx=i,
        )
        if sig.side == "NONE":
            continue
        # Walk forward up to 144 bars (12h on 5m)
        future = m5.iloc[i + 1: i + 145]
        trade = _simulate_trade(sig, future, params)
        trades.append(trade)
        last_entry_idx = i

    # Aggregate
    if not trades:
        stats = {"trades": 0, "win_rate": 0, "expectancy": 0, "total_r": 0,
                 "avg_win_r": 0, "avg_loss_r": 0, "profit_factor": 0,
                 "max_drawdown_r": 0, "by_session": {}, "by_bias": {}}
    else:
        wins = [t for t in trades if t["realized_r"] > 0]
        losses = [t for t in trades if t["realized_r"] <= 0]
        rs = [t["realized_r"] for t in trades]
        # max drawdown in R
        peak = 0.0; cum = 0.0; max_dd = 0.0
        for r in rs:
            cum += r
            peak = max(peak, cum)
            max_dd = min(max_dd, cum - peak)
        def grp(key):
            out = {}
            for t in trades:
                k = t.get(key, "NA") or "NA"
                out.setdefault(k, []).append(t["realized_r"])
            return {k: {"n": len(v), "win_rate": round(sum(1 for x in v if x > 0)/len(v), 3),
                        "total_r": round(sum(v), 2), "avg_r": round(sum(v)/len(v), 3)}
                    for k, v in out.items()}
        stats = {
            "trades": len(trades),
            "win_rate": round(len(wins) / len(trades), 3),
            "expectancy": round(sum(rs) / len(rs), 3),
            "total_r": round(sum(rs), 2),
            "avg_win_r": round(sum(t["realized_r"] for t in wins) / len(wins), 3) if wins else 0,
            "avg_loss_r": round(sum(t["realized_r"] for t in losses) / len(losses), 3) if losses else 0,
            "profit_factor": round(sum(t["realized_r"] for t in wins) /
                                   abs(sum(t["realized_r"] for t in losses)), 2) if losses and sum(t["realized_r"] for t in losses) != 0 else float("inf"),
            "max_drawdown_r": round(max_dd, 2),
            "by_session": grp("session"),
            "by_bias": grp("htf_bias"),
        }

    run_id = uuid.uuid4().hex[:10]
    run_ts = datetime.now(timezone.utc).isoformat()
    result = {
        "run_id": run_id, "ts": run_ts, "days": days, "ltf": ltf,
        "params_used": params, "stats": stats, "trades": trades,
    }
    RESULTS_DIR.mkdir(exist_ok=True)
    out_path = RESULTS_DIR / f"run_{run_id}.json"
    out_path.write_text(json.dumps(result, indent=2, default=str))

    # Append to trade log
    with TRADE_LOG.open("a") as f:
        for t in trades:
            f.write(json.dumps({**t, "run_id": run_id, "run_ts": run_ts}, default=str) + "\n")

    print(f"[backtest] Done. {stats['trades']} trades, win_rate={stats['win_rate']}, "
          f"expectancy={stats['expectancy']}R, total={stats['total_r']}R, "
          f"max_dd={stats['max_drawdown_r']}R")
    print(f"[backtest] Results: {out_path}")
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--tf", default="5min")
    ap.add_argument("--sentiment", type=float, default=0.0)
    args = ap.parse_args()
    run_backtest(days=args.days, ltf=args.tf, sentiment_score=args.sentiment)
