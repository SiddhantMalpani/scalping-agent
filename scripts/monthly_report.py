#!/usr/bin/env python3
"""Monthly breakdown report from the latest backtest run."""

import json, glob, os, sys
from collections import defaultdict
from datetime import datetime

RESULTS_DIR = os.path.join(os.path.dirname(__file__), "..", "backtest_results")


def latest_run(results_dir):
    files = glob.glob(os.path.join(results_dir, "run_*.json"))
    if not files:
        print("No backtest results found.")
        sys.exit(1)
    return max(files, key=os.path.getmtime)


def monthly_breakdown(run_file):
    with open(run_file) as f:
        data = json.load(f)

    trades = data["trades"]
    if not trades:
        print("No trades in this run.")
        return

    months = defaultdict(lambda: {
        "trades": [],
        "wins": 0,
        "losses": 0,
        "total_r": 0.0,
        "peak_r": 0.0,
        "trough_r": 0.0,
        "running_r": 0.0,
        "max_dd": 0.0,
    })

    for t in trades:
        ts = t["entry_ts"][:7]  # "2026-04"
        m = months[ts]
        r = t["realized_r"]
        m["trades"].append(r)
        if r > 0:
            m["wins"] += 1
        else:
            m["losses"] += 1
        m["total_r"] += r

        m["running_r"] += r
        if m["running_r"] > m["peak_r"]:
            m["peak_r"] = m["running_r"]
        dd = m["running_r"] - m["peak_r"]
        if dd < m["max_dd"]:
            m["max_dd"] = dd

    print(f"Run: {os.path.basename(run_file)}")
    print(f"Params: v{data['params_used'].get('version', '?')}")
    print(f"Period: {data['days']}d, TF: {data['ltf']}")
    s = data['stats']
    print(f"Overall: {s['trades']} trades, "
          f"{s['win_rate']*100:.1f}% WR, "
          f"+{s['expectancy']:.3f}R exp, "
          f"+{s['total_r']:.2f}R total, "
          f"{s['max_drawdown_r']:.2f}R max DD\n")

    print(f"{'Month':<10} {'Trades':>6} {'Wins':>5} {'Losses':>6} "
          f"{'WR%':>6} {'Total R':>8} {'Avg R':>7} {'Max DD':>8} "
          f"{'Best':>7} {'Worst':>7}")
    print("-" * 85)

    for month in sorted(months.keys()):
        m = months[month]
        n = len(m["trades"])
        wr = (m["wins"] / n * 100) if n else 0
        avg_r = m["total_r"] / n if n else 0
        best = max(m["trades"])
        worst = min(m["trades"])
        print(f"{month:<10} {n:>6} {m['wins']:>5} {m['losses']:>6} "
              f"{wr:>5.1f}% {m['total_r']:>+7.2f}R {avg_r:>+6.3f}R "
              f"{m['max_dd']:>+7.2f}R {best:>+6.3f}R {worst:>+6.3f}R")

    print("-" * 85)
    total_trades = sum(len(months[m]["trades"]) for m in months)
    total_wins = sum(months[m]["wins"] for m in months)
    total_r = sum(months[m]["total_r"] for m in months)
    overall_wr = (total_wins / total_trades * 100) if total_trades else 0
    print(f"{'TOTAL':<10} {total_trades:>6} {total_wins:>5} "
          f"{total_trades - total_wins:>6} {overall_wr:>5.1f}% "
          f"{total_r:>+7.2f}R {total_r/total_trades:>+6.3f}R")


if __name__ == "__main__":
    run_file = sys.argv[1] if len(sys.argv) > 1 else latest_run(RESULTS_DIR)
    monthly_breakdown(run_file)
