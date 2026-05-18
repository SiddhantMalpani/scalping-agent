"""
XAUUSD market data client.

Primary: Twelve Data (free tier — 8 req/min, 800/day). Symbol: XAU/USD.
Fallback: Yahoo Finance via yfinance. Symbol: GC=F (gold futures continuous).

Caches every response to data_cache/ with TTL by timeframe.
"""
from __future__ import annotations
import os
import time
import json
import hashlib
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests
import pandas as pd

CACHE_DIR = Path(__file__).resolve().parent.parent / "data_cache"
CACHE_DIR.mkdir(exist_ok=True)

TWELVEDATA_BASE = "https://api.twelvedata.com"
SYMBOL_TD = "XAU/USD"
SYMBOL_YF = "GC=F"

# Cache TTL per timeframe — don't refetch within this window for backtests
TTL_SECONDS = {
    "1min": 60,
    "5min": 5 * 60,
    "15min": 15 * 60,
    "30min": 30 * 60,
    "1h": 60 * 60,
    "4h": 4 * 60 * 60,
    "1day": 24 * 60 * 60,
}

# Map our internal TF names to Twelve Data and Yahoo intervals
TD_INTERVAL = {
    "1min": "1min", "5min": "5min", "15min": "15min",
    "30min": "30min", "1h": "1h", "4h": "4h", "1day": "1day",
}
YF_INTERVAL = {
    "1min": "1m", "5min": "5m", "15min": "15m",
    "30min": "30m", "1h": "60m", "4h": None, "1day": "1d",
    # 4h: yfinance doesn't have native 4h, resample from 1h
}

# Twelve Data free tier throttle: 8 calls/min
_last_call_times: list[float] = []
_MIN_INTERVAL = 60.0 / 8  # 7.5s


def _throttle():
    now = time.time()
    # Drop calls older than 60s
    global _last_call_times
    _last_call_times = [t for t in _last_call_times if now - t < 60]
    if len(_last_call_times) >= 8:
        sleep_for = 60 - (now - _last_call_times[0]) + 0.5
        time.sleep(max(0, sleep_for))
    # Enforce min interval too
    if _last_call_times and now - _last_call_times[-1] < _MIN_INTERVAL:
        time.sleep(_MIN_INTERVAL - (now - _last_call_times[-1]))
    _last_call_times.append(time.time())


def _cache_key(tf: str, start: Optional[str], end: Optional[str], limit: int) -> Path:
    raw = f"{tf}|{start}|{end}|{limit}"
    h = hashlib.sha1(raw.encode()).hexdigest()[:12]
    return CACHE_DIR / f"xauusd_{tf}_{h}.parquet"


def _read_cache(path: Path, ttl: int) -> Optional[pd.DataFrame]:
    if not path.exists():
        return None
    age = time.time() - path.stat().st_mtime
    if age > ttl:
        return None
    try:
        return pd.read_parquet(path)
    except Exception:
        return None


def _write_cache(path: Path, df: pd.DataFrame):
    try:
        df.to_parquet(path)
    except Exception as e:
        print(f"[cache] write failed: {e}")


def _fetch_twelvedata(tf: str, start: Optional[str], end: Optional[str], limit: int) -> Optional[pd.DataFrame]:
    api_key = os.environ.get("TWELVEDATA_API_KEY")
    if not api_key:
        return None

    # If asking for more than 5000 bars on a small TF, paginate by walking end_date back
    bars_per_day = {"1min": 1440, "5min": 288, "15min": 96, "30min": 48,
                    "1h": 24, "4h": 6, "1day": 1}.get(tf, 24)
    if start and end:
        from datetime import datetime as _dt
        try:
            span_days = (_dt.fromisoformat(end) - _dt.fromisoformat(start)).days
            est_bars = span_days * bars_per_day
        except Exception:
            est_bars = limit
        if est_bars > 5000:
            return _fetch_twelvedata_paginated(tf, start, end, limit, api_key)

    _throttle()
    params = {
        "symbol": SYMBOL_TD,
        "interval": TD_INTERVAL[tf],
        "apikey": api_key,
        "format": "JSON",
        "outputsize": min(limit, 5000),
        "timezone": "UTC",
    }
    if start:
        params["start_date"] = start
    if end:
        params["end_date"] = end
    try:
        r = requests.get(f"{TWELVEDATA_BASE}/time_series", params=params, timeout=30)
        r.raise_for_status()
        data = r.json()
        if data.get("status") == "error":
            print(f"[twelvedata] error: {data.get('message')}")
            return None
        values = data.get("values", [])
        if not values:
            return None
        df = pd.DataFrame(values)
        df["datetime"] = pd.to_datetime(df["datetime"], utc=True)
        for c in ["open", "high", "low", "close"]:
            df[c] = pd.to_numeric(df[c])
        if "volume" in df.columns:
            df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0)
        else:
            df["volume"] = 0
        df = df.sort_values("datetime").reset_index(drop=True)
        df["source"] = "twelvedata"
        return df[["datetime", "open", "high", "low", "close", "volume", "source"]]
    except Exception as e:
        print(f"[twelvedata] fetch failed: {e}")
        return None


def _fetch_twelvedata_paginated(tf: str, start: str, end: str, limit: int, api_key: str) -> Optional[pd.DataFrame]:
    """Walk backward from `end` in 5000-bar chunks until we reach `start` or run out."""
    from datetime import datetime as _dt, timezone as _tz
    chunks = []
    cur_end = end
    start_dt = _dt.fromisoformat(start).replace(tzinfo=_tz.utc)
    for _attempt in range(20):  # cap at 20 pages = 100k bars
        _throttle()
        params = {
            "symbol": SYMBOL_TD,
            "interval": TD_INTERVAL[tf],
            "apikey": api_key,
            "format": "JSON",
            "outputsize": 5000,
            "timezone": "UTC",
            "start_date": start,
            "end_date": cur_end,
        }
        try:
            r = requests.get(f"{TWELVEDATA_BASE}/time_series", params=params, timeout=30)
            r.raise_for_status()
            data = r.json()
            if data.get("status") == "error":
                print(f"[twelvedata] page error: {data.get('message')}")
                break
            values = data.get("values", [])
            if not values:
                break
            df = pd.DataFrame(values)
            df["datetime"] = pd.to_datetime(df["datetime"], utc=True)
            chunks.append(df)
            earliest = df["datetime"].min()
            print(f"[twelvedata] page {_attempt+1}: {len(df)} bars, earliest={earliest}")
            if earliest <= start_dt or len(df) < 4900:
                break
            # Next page ends just before this page's earliest bar
            cur_end = (earliest - pd.Timedelta(seconds=1)).strftime("%Y-%m-%d %H:%M:%S")
        except Exception as e:
            print(f"[twelvedata] page fetch failed: {e}")
            break

    if not chunks:
        return None
    df = pd.concat(chunks, ignore_index=True)
    for c in ["open", "high", "low", "close"]:
        df[c] = pd.to_numeric(df[c])
    if "volume" in df.columns:
        df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0)
    else:
        df["volume"] = 0
    df = df.drop_duplicates(subset=["datetime"]).sort_values("datetime").reset_index(drop=True)
    df["source"] = "twelvedata"
    return df[["datetime", "open", "high", "low", "close", "volume", "source"]]


def _fetch_yahoo(tf: str, start: Optional[str], end: Optional[str], limit: int) -> Optional[pd.DataFrame]:
    try:
        import yfinance as yf
    except ImportError:
        print("[yahoo] yfinance not installed")
        return None

    yf_int = YF_INTERVAL.get(tf)
    resample_from_1h = False
    if tf == "4h":
        yf_int = "60m"
        resample_from_1h = True
    if yf_int is None:
        return None

    # yfinance period vs start/end
    kwargs = {"interval": yf_int, "auto_adjust": False, "prepost": False}
    if start:
        kwargs["start"] = start
    if end:
        kwargs["end"] = end
    if not start and not end:
        # Default: pick a period that covers `limit` candles
        if tf in ("1min", "5min"):
            kwargs["period"] = "7d"  # yfinance hard cap on 1m
        elif tf in ("15min", "30min", "1h", "4h"):
            kwargs["period"] = "60d"
        else:
            kwargs["period"] = "2y"

    try:
        df = yf.download(SYMBOL_YF, progress=False, **kwargs)
        if df is None or df.empty:
            return None
        # Handle the MultiIndex columns yfinance sometimes returns
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df.reset_index()
        # First col might be 'Datetime' or 'Date'
        time_col = "Datetime" if "Datetime" in df.columns else "Date"
        df = df.rename(columns={
            time_col: "datetime",
            "Open": "open", "High": "high", "Low": "low",
            "Close": "close", "Volume": "volume",
        })
        df["datetime"] = pd.to_datetime(df["datetime"], utc=True)
        df = df[["datetime", "open", "high", "low", "close", "volume"]].dropna()

        if resample_from_1h:
            df = df.set_index("datetime").resample("4h").agg({
                "open": "first", "high": "max", "low": "min",
                "close": "last", "volume": "sum",
            }).dropna().reset_index()

        df["source"] = "yahoo"
        df = df.sort_values("datetime").reset_index(drop=True)
        if limit:
            df = df.tail(limit).reset_index(drop=True)
        return df
    except Exception as e:
        print(f"[yahoo] fetch failed: {e}")
        return None


def get_ohlc(
    tf: str = "5min",
    start: Optional[str] = None,
    end: Optional[str] = None,
    limit: int = 500,
    prefer: str = "twelvedata",
) -> pd.DataFrame:
    """
    Get OHLC for XAUUSD at the given timeframe.

    tf: one of 1min, 5min, 15min, 30min, 1h, 4h, 1day
    start, end: ISO date strings (YYYY-MM-DD) or None
    limit: max candles to return
    prefer: 'twelvedata' or 'yahoo'

    Returns a pandas DataFrame with columns:
      datetime (UTC), open, high, low, close, volume, source
    """
    if tf not in TTL_SECONDS:
        raise ValueError(f"Unsupported tf: {tf}")

    cache_path = _cache_key(tf, start, end, limit)
    cached = _read_cache(cache_path, TTL_SECONDS[tf])
    if cached is not None:
        return cached

    df = None
    if prefer == "twelvedata":
        df = _fetch_twelvedata(tf, start, end, limit)
        if df is None or df.empty:
            print("[data_client] twelvedata failed/empty, falling back to yahoo")
            df = _fetch_yahoo(tf, start, end, limit)
    else:
        df = _fetch_yahoo(tf, start, end, limit)
        if df is None or df.empty:
            df = _fetch_twelvedata(tf, start, end, limit)

    if df is None or df.empty:
        raise RuntimeError(f"Both data sources failed for tf={tf}")

    _write_cache(cache_path, df)
    return df


def latest_price() -> dict:
    """Quick spot price + change. Used by live_paper.py for the current quote."""
    api_key = os.environ.get("TWELVEDATA_API_KEY")
    if api_key:
        _throttle()
        try:
            r = requests.get(f"{TWELVEDATA_BASE}/quote", params={
                "symbol": SYMBOL_TD, "apikey": api_key,
            }, timeout=15)
            data = r.json()
            if "close" in data:
                return {
                    "price": float(data["close"]),
                    "change": float(data.get("change", 0)),
                    "percent_change": float(data.get("percent_change", 0)),
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "source": "twelvedata",
                }
        except Exception as e:
            print(f"[latest_price] td failed: {e}")
    # Fallback: take last close from 1m yahoo
    df = get_ohlc("1min", limit=2, prefer="yahoo")
    last = df.iloc[-1]
    prev = df.iloc[-2] if len(df) >= 2 else last
    return {
        "price": float(last["close"]),
        "change": float(last["close"] - prev["close"]),
        "percent_change": float((last["close"] - prev["close"]) / prev["close"] * 100),
        "ts": last["datetime"].isoformat(),
        "source": "yahoo",
    }


if __name__ == "__main__":
    import sys
    tf = sys.argv[1] if len(sys.argv) > 1 else "5min"
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 50
    df = get_ohlc(tf=tf, limit=limit)
    print(df.tail(10))
    print(f"\nTotal rows: {len(df)}, source: {df['source'].iloc[-1]}")
    print(f"Latest spot: {latest_price()}")
