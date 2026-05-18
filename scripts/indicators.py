"""
Technical indicators + market structure for XAUUSD.
All functions take a DataFrame with columns: datetime, open, high, low, close, volume.
All return the DataFrame with additional columns. Mutating-safe.
"""
from __future__ import annotations
import pandas as pd
import numpy as np


def ema(df: pd.DataFrame, period: int, col: str = "close") -> pd.Series:
    return df[col].ewm(span=period, adjust=False).mean()


def rsi(df: pd.DataFrame, period: int = 14, col: str = "close") -> pd.Series:
    delta = df[col].diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = -delta.clip(upper=0).rolling(period).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def macd(df: pd.DataFrame, fast: int = 12, slow: int = 26, signal: int = 9):
    ema_fast = df["close"].ewm(span=fast, adjust=False).mean()
    ema_slow = df["close"].ewm(span=slow, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    sig = macd_line.ewm(span=signal, adjust=False).mean()
    return macd_line, sig, macd_line - sig


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    h, l, c = df["high"], df["low"], df["close"]
    prev_c = c.shift(1)
    tr = pd.concat([h - l, (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
    return tr.rolling(period).mean()


def vwap(df: pd.DataFrame) -> pd.Series:
    # Session-based VWAP (resets daily)
    typical = (df["high"] + df["low"] + df["close"]) / 3
    pv = typical * df["volume"]
    # Reset cumulative sums each UTC day
    day = df["datetime"].dt.date
    cum_pv = pv.groupby(day).cumsum()
    cum_v = df["volume"].groupby(day).cumsum().replace(0, np.nan)
    return cum_pv / cum_v


def swing_points(df: pd.DataFrame, window: int = 5):
    """Mark swing highs and lows. A swing high at i means high[i] is the max of [i-window, i+window]."""
    highs = df["high"].values
    lows = df["low"].values
    n = len(df)
    sh = np.zeros(n, dtype=bool)
    sl = np.zeros(n, dtype=bool)
    for i in range(window, n - window):
        if highs[i] == max(highs[i - window:i + window + 1]):
            sh[i] = True
        if lows[i] == min(lows[i - window:i + window + 1]):
            sl[i] = True
    return pd.Series(sh, index=df.index), pd.Series(sl, index=df.index)


def market_structure(df: pd.DataFrame, window: int = 5) -> pd.Series:
    """
    Tag each candle with the prevailing structure based on swing point sequence:
      'HH_HL' (uptrend), 'LH_LL' (downtrend), 'RANGE' (mixed), 'NONE'
    Also detects BOS (break of structure) and CHOCH (change of character).
    """
    sh, sl = swing_points(df, window=window)
    n = len(df)
    structure = ["NONE"] * n
    last_high = None
    last_low = None
    trend = "NONE"
    for i in range(n):
        if sh.iloc[i]:
            h = df["high"].iloc[i]
            if last_high is not None:
                if h > last_high:
                    trend = "HH_HL" if trend in ("HH_HL", "NONE") else "RANGE"
                else:
                    trend = "LH_LL" if trend == "LH_LL" else "RANGE"
            last_high = h
        if sl.iloc[i]:
            l = df["low"].iloc[i]
            if last_low is not None:
                if l < last_low:
                    trend = "LH_LL" if trend in ("LH_LL", "NONE") else "RANGE"
                else:
                    trend = "HH_HL" if trend == "HH_HL" else "RANGE"
            last_low = l
        structure[i] = trend
    return pd.Series(structure, index=df.index)


def session_tag(df: pd.DataFrame) -> pd.Series:
    """Tag each row with the active session (UTC hours)."""
    hours = df["datetime"].dt.hour
    def tag(h):
        if 0 <= h < 7:
            return "ASIA"
        if 7 <= h < 9:
            return "LDN_OPEN"
        if 9 <= h < 12:
            return "LDN"
        if 12 <= h < 16:
            return "LDN_NY"
        if 16 <= h < 21:
            return "NY"
        return "LATE_NY"
    return hours.apply(tag)


def enrich(df: pd.DataFrame) -> pd.DataFrame:
    """Add all standard indicators in one go."""
    out = df.copy()
    out["ema8"] = ema(out, 8)
    out["ema21"] = ema(out, 21)
    out["ema50"] = ema(out, 50)
    out["ema200"] = ema(out, 200)
    out["rsi14"] = rsi(out, 14)
    macd_line, sig, hist = macd(out)
    out["macd"] = macd_line
    out["macd_sig"] = sig
    out["macd_hist"] = hist
    out["atr14"] = atr(out, 14)
    if out["volume"].sum() > 0:
        out["vwap"] = vwap(out)
    else:
        out["vwap"] = np.nan
    out["structure"] = market_structure(out)
    out["session"] = session_tag(out)
    out["bias_long"] = (out["close"] > out["ema50"]) & (out["ema50"] > out["ema200"])
    out["bias_short"] = (out["close"] < out["ema50"]) & (out["ema50"] < out["ema200"])
    return out


def last_signal_context(df_enriched: pd.DataFrame) -> dict:
    """Snapshot of indicators on the last bar — used by strategy.py for entry decisions."""
    last = df_enriched.iloc[-1]
    return {
        "ts": last["datetime"].isoformat(),
        "close": float(last["close"]),
        "ema8": float(last["ema8"]),
        "ema21": float(last["ema21"]),
        "ema50": float(last["ema50"]),
        "ema200": float(last["ema200"]),
        "rsi14": float(last["rsi14"]),
        "macd": float(last["macd"]),
        "macd_hist": float(last["macd_hist"]),
        "atr14": float(last["atr14"]),
        "structure": str(last["structure"]),
        "session": str(last["session"]),
        "bias_long": bool(last["bias_long"]),
        "bias_short": bool(last["bias_short"]),
    }


if __name__ == "__main__":
    from data_client import get_ohlc
    df = get_ohlc("5min", limit=300)
    enriched = enrich(df)
    print(enriched.tail(5)[["datetime", "close", "ema21", "ema50", "rsi14", "atr14", "structure", "session"]])
    print("\nLast signal context:")
    import json as _json
    print(_json.dumps(last_signal_context(enriched), indent=2))
