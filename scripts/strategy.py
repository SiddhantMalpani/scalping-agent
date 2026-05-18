"""
SMC/ICT-driven strategy engine.

Two entry models (both can fire on the same bar — model with higher confluence wins):

  MODEL A — Sweep + CHOCH (high-conviction, lower frequency)
    1. HTF (1H) trend is established (UP or DOWN).
    2. Liquidity sweep on LTF (5m) in the counter-trend direction
       (a buy-side sweep above an EQH in a DOWN trend; sell-side sweep below
        an EQL in an UP trend). For continuation: sweep in the same direction
        as the HTF trend (sweep retail stops, continue).
    3. Within next K bars, LTF prints a CHOCH in the HTF direction.
    4. Entry on the CHOCH close, SL beyond the swept wick.
    5. PD filter: long only if currently DISCOUNT, short only if PREMIUM.

  MODEL B — OB / FVG retest in HTF direction
    1. HTF (1H) trend is UP (DOWN).
    2. Last structure event on the LTF was BOS_UP (BOS_DOWN) — confirming continuation.
    3. Price is currently touching an unmitigated BULL (BEAR) OB or BULL (BEAR) FVG.
    4. Entry at the OB top / FVG mid, SL just beyond OB bottom / FVG opposite edge.
    5. PD filter applies.

Component flags (in strategy_params.json) let the self-improve loop toggle:
  use_structure, use_liquidity, use_order_blocks, use_fvg,
  use_premium_discount, use_killzones, use_sentiment,
  use_ema_confluence, use_rsi_confluence,
  enable_model_a (sweep+CHOCH), enable_model_b (OB/FVG retest).
"""
from __future__ import annotations
import json
from pathlib import Path
from dataclasses import dataclass, asdict, field
from typing import Optional

import pandas as pd

from smc import build_context, SMCContext, SMCData, precompute_all, context_at

KB_DIR = Path(__file__).resolve().parent.parent / "knowledge_base"
PARAMS_PATH = KB_DIR / "strategy_params.json"


DEFAULT_PARAMS = {
    "version": "2.0",
    # Risk
    "risk_per_trade_pct": 0.5,
    "max_daily_trades": 5,
    "max_daily_loss_pct": 2.0,
    "min_rr": 1.5,
    # SL/TP
    "sl_atr_buffer": 0.3,         # extra ATR beyond structural SL anchor
    "min_sl_atr_mult": 0.8,
    "max_sl_atr_mult": 3.0,
    "tp1_r": 1.0,
    "tp2_r": 2.0,
    "tp1_close_pct": 50,
    "tp2_close_pct": 30,
    "runner_trail_atr_mult": 2.0,
    # Sanity gates
    "atr_floor": 0.10,
    "atr_ceiling": 5.00,          # gold is much higher now, so widen
    # SMC component flags
    "use_structure": True,
    "use_liquidity": True,
    "use_order_blocks": True,
    "use_fvg": True,
    "use_premium_discount": False,
    "use_killzones": True,
    # Sentiment
    "use_sentiment": True,
    "sentiment_long_min": -0.4,
    "sentiment_short_max": 0.4,
    "sentiment_veto_abs": 0.8,
    "sentiment_boost_threshold": 0.3,
    "sentiment_boost_size_mult": 1.2,
    # Indicator confluence (veto-only, NOT signal-generating)
    "use_ema_confluence": False,
    "use_rsi_confluence": False,
    "rsi_long_max": 75,           # don't long if already overbought
    "rsi_short_min": 25,          # don't short if already oversold
    # Entry models
    "enable_model_a": True,       # sweep + CHOCH
    "enable_model_b": True,       # OB/FVG retest
    "sweep_within_bars": 5,
    "choch_within_bars": 5,
    "retest_no_choch_bars": 30,
    # Restrict to killzones?
    "require_killzone": True,
}


def load_params() -> dict:
    if PARAMS_PATH.exists():
        try:
            stored = json.loads(PARAMS_PATH.read_text())
            # Merge defaults for any missing keys (forward-compat)
            for k, v in DEFAULT_PARAMS.items():
                stored.setdefault(k, v)
            return stored
        except Exception:
            pass
    save_params(DEFAULT_PARAMS)
    return DEFAULT_PARAMS.copy()


def save_params(p: dict):
    PARAMS_PATH.write_text(json.dumps(p, indent=2))


@dataclass
class Signal:
    side: str                       # "LONG" | "SHORT" | "NONE"
    model: str                      # "A_SWEEP_CHOCH" | "B_RETEST" | "NONE"
    entry: float
    sl: float
    tp1: float
    tp2: float
    risk_per_unit: float
    reason: str
    confluence: list[str]
    htf_bias: Optional[str]
    pd_zone: Optional[str]
    killzone: Optional[str]
    sentiment_score: float = 0.0
    size_mult: float = 1.0
    skipped: Optional[str] = None
    ts: Optional[str] = None

    # Compatibility alias (backtest._simulate_trade reads .session)
    @property
    def session(self) -> str:
        return self.killzone or "OTHER"

    def to_dict(self):
        d = asdict(self)
        d["session"] = self.session
        return d


# ───────────────────────── helpers ─────────────────────────

def _resolve_htf_bias(htf_ctx: SMCContext) -> Optional[str]:
    """Translate HTF structure to a 'LONG'/'SHORT'/None bias."""
    if htf_ctx.htf_trend == "UP":
        return "LONG"
    if htf_ctx.htf_trend == "DOWN":
        return "SHORT"
    return None


def _pd_allows(side: str, pd_zone: str) -> bool:
    """Premium/discount filter. Long only in DISCOUNT, short only in PREMIUM."""
    if pd_zone == "EQ" or pd_zone == "NONE":
        return True  # neutral — don't block
    if side == "LONG":
        return pd_zone == "DISCOUNT"
    return pd_zone == "PREMIUM"


# ───────────────────────── entry model A: sweep + CHOCH ─────────────────────────

def _check_sweep_choch(ltf_df: pd.DataFrame, ltf_ctx: SMCContext, htf_bias: str,
                       params: dict,
                       smc_ltf: Optional[SMCData] = None,
                       at_idx: Optional[int] = None) -> Optional[dict]:
    """
    Returns dict with entry, sl, confluence if Model A fires this bar; else None.
    If smc_ltf+at_idx given, uses precomputed structure/liquidity.
    """
    if not params.get("enable_model_a"):
        return None
    sweep_window = int(params.get("sweep_within_bars", 5))
    choch_window = int(params.get("choch_within_bars", 5))

    if smc_ltf is not None and at_idx is not None:
        # Precomputed path
        i = at_idx
        ev_idx = smc_ltf.last_event_idx_by_bar[i] if i < len(smc_ltf.last_event_idx_by_bar) else -1
        if ev_idx < 0:
            return None
        last_ev = smc_ltf.structure_events[ev_idx]
        liq = smc_ltf.liquidity_zones
    else:
        from smc import swing_points, structure_events, liquidity_pools
        sws = swing_points(ltf_df, tf=ltf_ctx.tf)
        evs = structure_events(ltf_df, sws)
        if not evs:
            return None
        last_ev = evs[-1]
        liq = liquidity_pools(ltf_df, sws)
        i = len(ltf_df) - 1

    # CHOCH must be in the HTF direction AND recent
    if htf_bias == "LONG":
        if last_ev.kind != "CHOCH_UP" or (i - last_ev.idx) > choch_window:
            return None
    else:
        if last_ev.kind != "CHOCH_DOWN" or (i - last_ev.idx) > choch_window:
            return None

    # Sweep just before the CHOCH (opposite side stops)
    sweep = None
    for z in liq:
        if z.swept and z.swept_at_idx is not None and \
           (last_ev.idx - z.swept_at_idx) <= sweep_window and \
           z.swept_at_idx <= last_ev.idx:
            if htf_bias == "LONG" and z.side == "SELL_SIDE":
                sweep = z; break
            if htf_bias == "SHORT" and z.side == "BUY_SIDE":
                sweep = z; break
    if sweep is None:
        return None

    entry_idx = last_ev.idx
    entry = float(ltf_df["close"].iloc[entry_idx])
    atr_now = ltf_ctx.atr if ltf_ctx.atr > 0 else float(ltf_df["atr14"].iloc[entry_idx])
    buf = params.get("sl_atr_buffer", 0.3) * atr_now
    if htf_bias == "LONG":
        sl_anchor = float(ltf_df["low"].iloc[sweep.swept_at_idx])
        sl = sl_anchor - buf
    else:
        sl_anchor = float(ltf_df["high"].iloc[sweep.swept_at_idx])
        sl = sl_anchor + buf

    return {
        "model": "A_SWEEP_CHOCH",
        "entry": entry, "sl": sl, "sweep_idx": sweep.swept_at_idx,
        "confluence": [f"sweep_{sweep.side}", last_ev.kind, "htf_aligned"],
    }


# ───────────────────────── entry model B: OB / FVG retest ─────────────────────────

def _check_retest(ltf_df: pd.DataFrame, ltf_ctx: SMCContext, htf_bias: str,
                  params: dict) -> Optional[dict]:
    """OB or FVG retest in HTF direction. Returns entry candidate or None."""
    if not params.get("enable_model_b"):
        return None
    i = len(ltf_df) - 1
    last_bar_low = float(ltf_df["low"].iloc[i])
    last_bar_high = float(ltf_df["high"].iloc[i])
    last_close = ltf_ctx.last_close
    atr_now = ltf_ctx.atr
    buf = params.get("sl_atr_buffer", 0.3) * atr_now

    # Need LTF structure to not have flipped against HTF recently.
    # We allow BOS_DOWN or BOS_UP either way, as long as the last CHOCH
    # against the HTF direction is at least retest_no_choch_bars in the past.
    if params.get("use_structure") and ltf_ctx.last_structure is not None:
        ls = ltf_ctx.last_structure
        bars_since = ltf_ctx.last_idx - ls.idx
        no_choch_window = int(params.get("retest_no_choch_bars", 30))
        if bars_since < no_choch_window:
            if htf_bias == "LONG" and ls.kind == "CHOCH_DOWN":
                return None
            if htf_bias == "SHORT" and ls.kind == "CHOCH_UP":
                return None

    # Look at nearest unmitigated OB / FVG in trade direction.
    # "Retest" = the current bar's low (long) or high (short) is inside the zone.
    if htf_bias == "LONG":
        candidates = []
        if params.get("use_order_blocks") and ltf_ctx.nearest_unmit_bull_ob:
            ob = ltf_ctx.nearest_unmit_bull_ob
            if last_bar_low <= ob.top and last_close > ob.bottom:
                candidates.append(("OB", ob.bottom, ob.top, ["bull_OB_retest"]))
        if params.get("use_fvg") and ltf_ctx.nearest_unmit_bull_fvg:
            fvg = ltf_ctx.nearest_unmit_bull_fvg
            if last_bar_low <= fvg.top and last_close > fvg.bottom:
                candidates.append(("FVG", fvg.bottom, fvg.top, ["bull_FVG_retest"]))
        if not candidates:
            return None
        # Choose the zone whose bottom is the *highest* (closest, freshest)
        kind, btm, top, conf = max(candidates, key=lambda x: x[1])
        entry = last_close
        sl = btm - buf
    else:  # SHORT
        candidates = []
        if params.get("use_order_blocks") and ltf_ctx.nearest_unmit_bear_ob:
            ob = ltf_ctx.nearest_unmit_bear_ob
            if last_bar_high >= ob.bottom and last_close < ob.top:
                candidates.append(("OB", ob.bottom, ob.top, ["bear_OB_retest"]))
        if params.get("use_fvg") and ltf_ctx.nearest_unmit_bear_fvg:
            fvg = ltf_ctx.nearest_unmit_bear_fvg
            if last_bar_high >= fvg.bottom and last_close < fvg.top:
                candidates.append(("FVG", fvg.bottom, fvg.top, ["bear_FVG_retest"]))
        if not candidates:
            return None
        kind, btm, top, conf = min(candidates, key=lambda x: x[2])
        entry = last_close
        sl = top + buf

    return {"model": "B_RETEST", "entry": entry, "sl": sl,
            "confluence": conf + ["htf_aligned"]}


# ───────────────────────── master signal ─────────────────────────

def generate_signal(
    htf_1h: pd.DataFrame,
    mtf_15m: pd.DataFrame,
    ltf_5m: pd.DataFrame,
    sentiment_score: float = 0.0,
    params: Optional[dict] = None,
    smc_htf: Optional[SMCData] = None,
    smc_ltf: Optional[SMCData] = None,
    htf_idx: Optional[int] = None,
    ltf_idx: Optional[int] = None,
) -> Signal:
    p = params or load_params()
    if len(ltf_5m) < 60 or len(htf_1h) < 30:
        return Signal("NONE", "NONE", 0, 0, 0, 0, 0, "insufficient data", [],
                      None, None, None, sentiment_score, skipped="insufficient_data")

    # Build contexts (precomputed if available, otherwise compute fresh)
    if smc_htf is not None and htf_idx is not None:
        htf_ctx = context_at(smc_htf, htf_idx)
    else:
        htf_ctx = build_context(htf_1h, tf="1h")
    if smc_ltf is not None and ltf_idx is not None:
        ltf_ctx = context_at(smc_ltf, ltf_idx)
    else:
        ltf_ctx = build_context(ltf_5m, tf="5min")
    last_close = ltf_ctx.last_close
    last_ts = ltf_ctx.last_ts
    atr_now = ltf_ctx.atr

    # ATR sanity
    if atr_now < p["atr_floor"]:
        return Signal("NONE", "NONE", last_close, 0, 0, 0, 0, f"ATR {atr_now:.2f} below floor",
                      [], None, ltf_ctx.pd_zone, ltf_ctx.killzone,
                      sentiment_score, skipped="atr_too_low", ts=last_ts)
    if atr_now > p["atr_ceiling"]:
        return Signal("NONE", "NONE", last_close, 0, 0, 0, 0, f"ATR {atr_now:.2f} above ceiling",
                      [], None, ltf_ctx.pd_zone, ltf_ctx.killzone,
                      sentiment_score, skipped="atr_too_high", ts=last_ts)

    # Killzone gate
    if p.get("use_killzones") and p.get("require_killzone", True):
        if not ltf_ctx.in_killzone:
            return Signal("NONE", "NONE", last_close, 0, 0, 0, 0,
                          f"outside killzone ({ltf_ctx.killzone})",
                          [], None, ltf_ctx.pd_zone, ltf_ctx.killzone,
                          sentiment_score, skipped="killzone_filter", ts=last_ts)

    # HTF bias
    htf_bias = _resolve_htf_bias(htf_ctx)
    if not htf_bias:
        return Signal("NONE", "NONE", last_close, 0, 0, 0, 0, "no HTF bias",
                      [], None, ltf_ctx.pd_zone, ltf_ctx.killzone,
                      sentiment_score, skipped="no_htf_bias", ts=last_ts)

    # Sentiment veto / gate
    if p.get("use_sentiment"):
        if abs(sentiment_score) >= p["sentiment_veto_abs"] and \
           ((sentiment_score > 0 and htf_bias == "SHORT") or
            (sentiment_score < 0 and htf_bias == "LONG")):
            return Signal("NONE", "NONE", last_close, 0, 0, 0, 0,
                          f"sentiment veto ({sentiment_score:+.2f})",
                          [], htf_bias, ltf_ctx.pd_zone, ltf_ctx.killzone,
                          sentiment_score, skipped="sentiment_veto", ts=last_ts)
        if htf_bias == "LONG" and sentiment_score < p["sentiment_long_min"]:
            return Signal("NONE", "NONE", last_close, 0, 0, 0, 0,
                          f"sentiment too bearish ({sentiment_score:+.2f})",
                          [], htf_bias, ltf_ctx.pd_zone, ltf_ctx.killzone,
                          sentiment_score, skipped="sentiment_filter", ts=last_ts)
        if htf_bias == "SHORT" and sentiment_score > p["sentiment_short_max"]:
            return Signal("NONE", "NONE", last_close, 0, 0, 0, 0,
                          f"sentiment too bullish ({sentiment_score:+.2f})",
                          [], htf_bias, ltf_ctx.pd_zone, ltf_ctx.killzone,
                          sentiment_score, skipped="sentiment_filter", ts=last_ts)

    # PD zone filter
    if p.get("use_premium_discount") and not _pd_allows(htf_bias, ltf_ctx.pd_zone):
        return Signal("NONE", "NONE", last_close, 0, 0, 0, 0,
                      f"PD filter ({htf_bias} but zone is {ltf_ctx.pd_zone})",
                      [], htf_bias, ltf_ctx.pd_zone, ltf_ctx.killzone,
                      sentiment_score, skipped="pd_filter", ts=last_ts)

    # Try both entry models. Model A (sweep+CHOCH) preferred if both fire.
    cand_a = _check_sweep_choch(ltf_5m, ltf_ctx, htf_bias, p, smc_ltf, ltf_idx) if p.get("use_liquidity") else None
    cand_b = _check_retest(ltf_5m, ltf_ctx, htf_bias, p)
    chosen = cand_a or cand_b
    if chosen is None:
        return Signal("NONE", "NONE", last_close, 0, 0, 0, 0,
                      "no entry model fired",
                      [], htf_bias, ltf_ctx.pd_zone, ltf_ctx.killzone,
                      sentiment_score, skipped="no_setup", ts=last_ts)

    entry = chosen["entry"]
    sl = chosen["sl"]
    sl_dist = abs(entry - sl)

    # Clamp SL distance to sanity bounds (ATR units)
    sl_dist = max(p["min_sl_atr_mult"] * atr_now, sl_dist)
    sl_dist = min(p["max_sl_atr_mult"] * atr_now, sl_dist)
    if htf_bias == "LONG":
        sl = entry - sl_dist
        tp1 = entry + sl_dist * p["tp1_r"]
        tp2 = entry + sl_dist * p["tp2_r"]
    else:
        sl = entry + sl_dist
        tp1 = entry - sl_dist * p["tp1_r"]
        tp2 = entry - sl_dist * p["tp2_r"]

    # Indicator confluence (veto-only — never generates signals, can only reject)
    if p.get("use_rsi_confluence") and "rsi14" in ltf_5m.columns:
        rsi = float(ltf_5m["rsi14"].iloc[-1])
        if htf_bias == "LONG" and rsi > p.get("rsi_long_max", 75):
            return Signal("NONE", chosen["model"], last_close, 0, 0, 0, 0,
                          f"RSI {rsi:.1f} too high for long", chosen["confluence"],
                          htf_bias, ltf_ctx.pd_zone, ltf_ctx.killzone,
                          sentiment_score, skipped="rsi_veto", ts=last_ts)
        if htf_bias == "SHORT" and rsi < p.get("rsi_short_min", 25):
            return Signal("NONE", chosen["model"], last_close, 0, 0, 0, 0,
                          f"RSI {rsi:.1f} too low for short", chosen["confluence"],
                          htf_bias, ltf_ctx.pd_zone, ltf_ctx.killzone,
                          sentiment_score, skipped="rsi_veto", ts=last_ts)

    # Sentiment-aligned size boost
    size_mult = 1.0
    if p.get("use_sentiment"):
        if htf_bias == "LONG" and sentiment_score >= p["sentiment_boost_threshold"]:
            size_mult = p["sentiment_boost_size_mult"]
        if htf_bias == "SHORT" and sentiment_score <= -p["sentiment_boost_threshold"]:
            size_mult = p["sentiment_boost_size_mult"]

    return Signal(
        side=htf_bias, model=chosen["model"], entry=entry, sl=sl, tp1=tp1, tp2=tp2,
        risk_per_unit=sl_dist,
        reason=f"{chosen['model']} {htf_bias} | PD={ltf_ctx.pd_zone} KZ={ltf_ctx.killzone}",
        confluence=chosen["confluence"], htf_bias=htf_bias,
        pd_zone=ltf_ctx.pd_zone, killzone=ltf_ctx.killzone,
        sentiment_score=sentiment_score, size_mult=size_mult, ts=last_ts,
    )


if __name__ == "__main__":
    from data_client import get_ohlc
    from indicators import enrich
    h1 = enrich(get_ohlc("1h", limit=300))
    m15 = enrich(get_ohlc("15min", limit=500))
    m5 = enrich(get_ohlc("5min", limit=500))
    sig = generate_signal(h1, m15, m5, sentiment_score=0.0)
    print(json.dumps(sig.to_dict(), indent=2))
