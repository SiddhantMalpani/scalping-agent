#!/usr/bin/env python3
"""
Dual-strategy forward tester with dollar-based portfolio tracking.

Runs both Strat 1 and Strat 2 on live data, tracks $1000 starting balance
for each, and logs every trade with dollar P&L.

Usage:
    python forward_test.py              # scan for signals on both strategies
    python forward_test.py --resolve    # resolve pending trades
    python forward_test.py --report     # daily performance summary
"""
from __future__ import annotations
import argparse
import json
import uuid
from pathlib import Path
from datetime import datetime, timezone
from collections import defaultdict

from data_client import get_ohlc, latest_price
from indicators import enrich
from strategy import generate_signal, load_params, save_params
from sentiment import get_sentiment

SKILL_ROOT = Path(__file__).resolve().parent.parent
STRAT_DIR = SKILL_ROOT / "knowledge_base" / "strategies"
FWD_LOG = SKILL_ROOT / "knowledge_base" / "forward_test_log.jsonl"
FWD_PENDING = SKILL_ROOT / "knowledge_base" / "forward_pending.json"
FWD_PORTFOLIO = SKILL_ROOT / "knowledge_base" / "forward_portfolio.json"
TRADE_LOG = SKILL_ROOT / "knowledge_base" / "trade_log.jsonl"

STARTING_BALANCE = 1000.0

STRATEGIES = {
    "strat1": STRAT_DIR / "strat1" / "strategy_params.json",
    "strat2": STRAT_DIR / "strat2" / "strategy_params.json",
}


def load_portfolio() -> dict:
    if FWD_PORTFOLIO.exists():
        return json.loads(FWD_PORTFOLIO.read_text())
    portfolio = {}
    for name in STRATEGIES:
        portfolio[name] = {
            "starting_balance": STARTING_BALANCE,
            "balance": STARTING_BALANCE,
            "total_trades": 0,
            "wins": 0,
            "losses": 0,
            "total_r": 0.0,
            "total_pnl": 0.0,
            "max_balance": STARTING_BALANCE,
            "max_drawdown_pct": 0.0,
            "created": datetime.now(timezone.utc).isoformat(),
        }
    FWD_PORTFOLIO.write_text(json.dumps(portfolio, indent=2))
    return portfolio


def save_portfolio(p: dict):
    FWD_PORTFOLIO.write_text(json.dumps(p, indent=2))


def scan():
    portfolio = load_portfolio()

    print("[fwd] Pulling sentiment...")
    sent = get_sentiment()
    print(f"[fwd] Sentiment: {sent['score']:+.3f} "
          f"({sent['n_pos']} bull / {sent['n_neg']} bear)")

    print("[fwd] Pulling OHLC...")
    h1 = enrich(get_ohlc("1h", limit=300))
    m15 = enrich(get_ohlc("15min", limit=300))
    m5 = enrich(get_ohlc("5min", limit=300))
    spot = latest_price()
    print(f"[fwd] Spot: {spot['price']:.2f}")

    pending = []
    if FWD_PENDING.exists():
        try:
            pending = json.loads(FWD_PENDING.read_text())
        except Exception:
            pending = []

    for name, params_path in STRATEGIES.items():
        params = json.loads(params_path.read_text())
        bal = portfolio[name]["balance"]
        risk_pct = params.get("risk_per_trade_pct", 0.5)
        risk_dollars = bal * (risk_pct / 100.0)

        sig = generate_signal(h1, m15, m5, sentiment_score=sent["score"], params=params)

        if sig.side != "NONE":
            trade_id = f"{name}_{uuid.uuid4().hex[:8]}"
            entry = {
                "trade_id": trade_id,
                "strategy": name,
                "ts": datetime.now(timezone.utc).isoformat(),
                "signal": sig.to_dict(),
                "risk_dollars": round(risk_dollars, 2),
                "balance_at_entry": round(bal, 2),
                "status": "PENDING",
            }
            pending.append(entry)
            print(f"  [{name}] SIGNAL: {sig.side} {sig.model} | "
                  f"risk=${risk_dollars:.2f} (bal=${bal:.2f})")
        else:
            print(f"  [{name}] No setup — {sig.skipped}")

    FWD_PENDING.write_text(json.dumps(pending, indent=2))
    n_pending = len(pending)
    print(f"\n[fwd] {n_pending} pending trade(s). Run --resolve after 5+ min.")


def resolve():
    if not FWD_PENDING.exists():
        print("[resolve] No pending trades.")
        return
    pending = json.loads(FWD_PENDING.read_text())
    if not pending:
        print("[resolve] No pending trades.")
        return

    portfolio = load_portfolio()
    m5 = enrich(get_ohlc("5min", limit=300))
    still_pending = []

    for p in pending:
        sig = p["signal"]
        entry_ts = datetime.fromisoformat(sig["ts"].replace("Z", "+00:00"))
        bars_since = (datetime.now(timezone.utc) - entry_ts).total_seconds() / 300
        if bars_since < 1:
            still_pending.append(p)
            continue

        future = m5[m5["datetime"] > entry_ts]
        if len(future) < 1:
            still_pending.append(p)
            continue

        from backtest import _simulate_trade
        from strategy import Signal
        sig_clean = {k: v for k, v in sig.items() if k != "session"}
        s = Signal(**sig_clean)
        params_path = STRATEGIES[p["strategy"]]
        params = json.loads(params_path.read_text())
        outcome = _simulate_trade(s, future.head(48), params)

        realized_r = outcome["realized_r"]
        risk_dollars = p["risk_dollars"]
        pnl = realized_r * risk_dollars
        name = p["strategy"]

        pf = portfolio[name]
        pf["balance"] += pnl
        pf["total_trades"] += 1
        pf["total_r"] += realized_r
        pf["total_pnl"] += pnl
        if realized_r > 0:
            pf["wins"] += 1
        else:
            pf["losses"] += 1
        if pf["balance"] > pf["max_balance"]:
            pf["max_balance"] = pf["balance"]
        dd_pct = ((pf["max_balance"] - pf["balance"]) / pf["max_balance"]) * 100
        if dd_pct > pf["max_drawdown_pct"]:
            pf["max_drawdown_pct"] = dd_pct

        outcome.update({
            "trade_id": p["trade_id"],
            "strategy": name,
            "mode": "FORWARD_TEST",
            "risk_dollars": risk_dollars,
            "pnl_dollars": round(pnl, 2),
            "balance_after": round(pf["balance"], 2),
            "queued_ts": p["ts"],
        })
        with FWD_LOG.open("a") as f:
            f.write(json.dumps(outcome, default=str) + "\n")
        with TRADE_LOG.open("a") as f:
            f.write(json.dumps(outcome, default=str) + "\n")

        print(f"  [{name}] Trade {p['trade_id']}: {realized_r:+.3f}R = "
              f"${pnl:+.2f} | Balance: ${pf['balance']:.2f}")

    save_portfolio(portfolio)
    FWD_PENDING.write_text(json.dumps(still_pending, indent=2))
    print(f"\n[resolve] {len(still_pending)} still pending.")


def report():
    portfolio = load_portfolio()

    print("=" * 65)
    print("  FORWARD TEST — DAILY REPORT")
    print(f"  {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    print("=" * 65)

    for name in ["strat1", "strat2"]:
        pf = portfolio[name]
        bal = pf["balance"]
        pnl = pf["total_pnl"]
        pnl_pct = (pnl / pf["starting_balance"]) * 100
        n = pf["total_trades"]
        wr = (pf["wins"] / n * 100) if n else 0

        print(f"\n  {name.upper()}")
        print(f"  {'─' * 40}")
        print(f"  Starting balance:  ${pf['starting_balance']:.2f}")
        print(f"  Current balance:   ${bal:.2f}")
        print(f"  Total P&L:         ${pnl:+.2f} ({pnl_pct:+.1f}%)")
        print(f"  Total R:           {pf['total_r']:+.3f}R")
        print(f"  Trades:            {n} ({pf['wins']}W / {pf['losses']}L)")
        print(f"  Win rate:          {wr:.1f}%")
        print(f"  Max drawdown:      {pf['max_drawdown_pct']:.1f}%")

    if FWD_LOG.exists():
        print(f"\n  RECENT TRADES")
        print(f"  {'─' * 40}")
        lines = FWD_LOG.read_text().strip().split("\n")
        for line in lines[-10:]:
            t = json.loads(line)
            print(f"  [{t['strategy']}] {t.get('side','?')} {t['realized_r']:+.3f}R "
                  f"= ${t['pnl_dollars']:+.2f} | bal=${t['balance_after']:.2f}")

    n_pending = 0
    if FWD_PENDING.exists():
        try:
            n_pending = len(json.loads(FWD_PENDING.read_text()))
        except Exception:
            pass
    print(f"\n  Pending trades: {n_pending}")
    print("=" * 65)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--resolve", action="store_true")
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args()
    if args.resolve:
        resolve()
    elif args.report:
        report()
    else:
        scan()
