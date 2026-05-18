"""
Live paper-trade signal generator.

Pulls latest 1h / 15m / 5m bars, fetches current sentiment, and prints the signal.
If a signal fires, appends a "pending paper trade" to knowledge_base/trade_log.jsonl
that will be resolved by a follow-up `python live_paper.py --resolve`.
"""
from __future__ import annotations
import argparse
import json
import uuid
from pathlib import Path
from datetime import datetime, timezone

from data_client import get_ohlc, latest_price
from indicators import enrich
from strategy import generate_signal, load_params
from sentiment import get_sentiment

SKILL_ROOT = Path(__file__).resolve().parent.parent
TRADE_LOG = SKILL_ROOT / "knowledge_base" / "trade_log.jsonl"
PENDING = SKILL_ROOT / "knowledge_base" / "pending_paper_trades.json"


def run():
    print("[live] Pulling sentiment...")
    sent = get_sentiment()
    print(f"[live] Sentiment score: {sent['score']:+.3f} "
          f"({sent['n_pos']} bullish / {sent['n_neg']} bearish, {sent['n_items']} items)")

    print("[live] Pulling OHLC...")
    h1 = enrich(get_ohlc("1h", limit=300))
    m15 = enrich(get_ohlc("15min", limit=300))
    m5 = enrich(get_ohlc("5min", limit=300))

    print(f"[live] Spot: {latest_price()}")
    sig = generate_signal(h1, m15, m5, sentiment_score=sent["score"])
    print("\n=== SIGNAL ===")
    print(json.dumps(sig.to_dict(), indent=2))

    if sig.side != "NONE":
        trade_id = uuid.uuid4().hex[:10]
        pending = {
            "trade_id": trade_id,
            "ts": datetime.now(timezone.utc).isoformat(),
            "signal": sig.to_dict(),
            "sentiment_snapshot": {"score": sent["score"], "n_items": sent["n_items"]},
            "status": "PENDING",
        }
        prev = []
        if PENDING.exists():
            try: prev = json.loads(PENDING.read_text())
            except Exception: prev = []
        prev.append(pending)
        PENDING.write_text(json.dumps(prev, indent=2))
        print(f"\n[live] Paper trade {trade_id} queued. Will be resolved by --resolve.")
    else:
        print("\n[live] No setup — nothing to log.")


def resolve():
    """Resolve pending paper trades by walking forward from entry to now."""
    if not PENDING.exists():
        print("[resolve] No pending trades.")
        return
    pending = json.loads(PENDING.read_text())
    still_pending = []
    for p in pending:
        sig = p["signal"]
        entry_ts = datetime.fromisoformat(sig["ts"].replace("Z", "+00:00"))
        bars_since = (datetime.now(timezone.utc) - entry_ts).total_seconds() / 300
        if bars_since < 1:
            still_pending.append(p)
            continue
        # Pull 5m bars after entry
        m5 = enrich(get_ohlc("5min", limit=300))
        future = m5[m5["datetime"] > entry_ts]
        if len(future) < 1:
            still_pending.append(p)
            continue
        from backtest import _simulate_trade
        from strategy import Signal
        # Drop derived/property keys before reconstruction
        sig_clean = {k: v for k, v in sig.items() if k != "session"}
        s = Signal(**sig_clean)
        outcome = _simulate_trade(s, future.head(48), load_params())
        outcome.update({"trade_id": p["trade_id"], "mode": "LIVE_PAPER",
                        "queued_ts": p["ts"]})
        with TRADE_LOG.open("a") as f:
            f.write(json.dumps(outcome, default=str) + "\n")
        print(f"[resolve] Trade {p['trade_id']} resolved: {outcome['realized_r']}R "
              f"(TP1={outcome['tp1_hit']}, TP2={outcome['tp2_hit']})")
    PENDING.write_text(json.dumps(still_pending, indent=2))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--resolve", action="store_true")
    args = ap.parse_args()
    if args.resolve:
        resolve()
    else:
        run()
