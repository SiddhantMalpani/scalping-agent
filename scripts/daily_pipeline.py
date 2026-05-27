#!/usr/bin/env python3
"""
All-in-one daily pipeline for remote agents.

Does everything in a single Python process so the agent can't mess up
the working directory between steps:
  1. Self-improve strat1 (3 iterations, 30-day backtest)
  2. Self-improve strat2 (3 iterations, 30-day backtest)
  3. Forward test scan + resolve
  4. Git push all changes
  5. Build HTML email report
  6. Send email via Resend API

Usage:
    python daily_pipeline.py                  # full pipeline
    python daily_pipeline.py --email-only     # just send report from current data
    python daily_pipeline.py --no-push        # skip git push
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPT_DIR.parent
KB_DIR = SKILL_ROOT / "knowledge_base"
STRAT1_PARAMS = KB_DIR / "strategies" / "strat1" / "strategy_params.json"
STRAT2_PARAMS = KB_DIR / "strategies" / "strat2" / "strategy_params.json"
DEFAULT_PARAMS = KB_DIR / "strategy_params.json"
PORTFOLIO_FILE = KB_DIR / "forward_portfolio.json"
FWD_LOG = KB_DIR / "forward_test_log.jsonl"
LEARNINGS = KB_DIR / "learnings.md"

RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "re_gc4Q11Fn_2RdNEK1cj5EHKtvxptdJ5j7n")
TWELVEDATA_KEY = os.environ.get("TWELVEDATA_API_KEY", "77dcdb20de37454c871ce2a6eba9ef3c")
EMAIL_TO = os.environ.get("EMAIL_TO", "siddhant.malpani77@gmail.com")

os.environ["TWELVEDATA_API_KEY"] = TWELVEDATA_KEY

log_lines = []


def log(msg: str):
    ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    log_lines.append(line)


def step_self_improve(strat_name: str, params_path: Path, days: int = 30, max_iter: int = 3):
    log(f"Self-improving {strat_name} ({days}d, {max_iter} iter)...")
    try:
        shutil.copy(params_path, DEFAULT_PARAMS)
        from self_improve import cycle
        history = cycle(days=days, max_iter=max_iter)
        shutil.copy(DEFAULT_PARAMS, params_path)
        if history:
            log(f"  {strat_name}: {len(history)} improvement(s). "
                f"Final score {history[-1]['after_score']:+.3f}")
        else:
            log(f"  {strat_name}: at local optimum, no changes.")
        return True
    except Exception as e:
        log(f"  {strat_name} FAILED: {e}")
        traceback.print_exc()
        return False


def step_forward_test():
    log("Running forward test scan + resolve...")
    try:
        from forward_test import scan, resolve
        scan()
        resolve()
        return True
    except Exception as e:
        log(f"  Forward test FAILED: {e}")
        traceback.print_exc()
        return False


def step_git_push():
    log("Pushing changes to GitHub...")
    try:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        subprocess.run(["git", "add", "-A"], cwd=SKILL_ROOT, check=False)
        result = subprocess.run(
            ["git", "commit", "-m", f"Daily pipeline {ts}"],
            cwd=SKILL_ROOT, capture_output=True, text=True
        )
        if result.returncode != 0:
            if "nothing to commit" in result.stdout + result.stderr:
                log("  No changes to commit.")
                return True
            log(f"  Commit failed: {result.stderr}")
            return False
        result = subprocess.run(
            ["git", "push", "origin", "main"],
            cwd=SKILL_ROOT, capture_output=True, text=True
        )
        if result.returncode == 0:
            log("  Pushed successfully.")
            return True
        else:
            log(f"  Push failed: {result.stderr}")
            return False
    except Exception as e:
        log(f"  Git push FAILED: {e}")
        return False


def build_email_html() -> str:
    now = datetime.now(timezone.utc)
    date_str = now.strftime("%A, %B %d, %Y")

    try:
        s1p = json.loads(STRAT1_PARAMS.read_text())
    except Exception:
        s1p = {}
    try:
        s2p = json.loads(STRAT2_PARAMS.read_text())
    except Exception:
        s2p = {}

    try:
        pf = json.loads(PORTFOLIO_FILE.read_text())
    except Exception:
        pf = {}

    p1 = pf.get("strat1", {})
    p2 = pf.get("strat2", {})
    b1 = p1.get("balance", 1000)
    b2 = p2.get("balance", 1000)
    pnl1 = p1.get("total_pnl", 0)
    pnl2 = p2.get("total_pnl", 0)
    sb1 = p1.get("starting_balance", 1000)
    sb2 = p2.get("starting_balance", 1000)
    pp1 = (pnl1 / sb1) * 100 if sb1 else 0
    pp2 = (pnl2 / sb2) * 100 if sb2 else 0
    dd1 = p1.get("max_drawdown_pct", 0)
    dd2 = p2.get("max_drawdown_pct", 0)

    all_trades = []
    if FWD_LOG.exists() and FWD_LOG.stat().st_size > 0:
        for line in FWD_LOG.read_text().strip().split("\n"):
            if line.strip():
                try:
                    all_trades.append(json.loads(line))
                except Exception:
                    pass

    today_str = now.strftime("%Y-%m-%d")
    today_trades = [t for t in all_trades if t.get("queued_ts", "").startswith(today_str)]

    def ss(trades):
        if not trades:
            return {"n": 0, "wins": 0, "losses": 0, "wr": 0, "total_r": 0, "total_pnl": 0}
        w = [t for t in trades if t.get("realized_r", 0) > 0]
        return {
            "n": len(trades), "wins": len(w), "losses": len(trades) - len(w),
            "wr": len(w) / len(trades) * 100,
            "total_r": sum(t.get("realized_r", 0) for t in trades),
            "total_pnl": sum(t.get("pnl_dollars", 0) for t in trades),
        }

    s1a = ss([t for t in all_trades if t.get("strategy") == "strat1"])
    s2a = ss([t for t in all_trades if t.get("strategy") == "strat2"])
    s1t = ss([t for t in today_trades if t.get("strategy") == "strat1"])
    s2t = ss([t for t in today_trades if t.get("strategy") == "strat2"])

    learn = ""
    try:
        if LEARNINGS.exists():
            ll = LEARNINGS.read_text().strip().split("\n")
            learn = "<br>".join(ll[-30:])
    except Exception:
        learn = "Could not read learnings."

    def trade_rows(trades, lim=20):
        r = ""
        for t in trades[-lim:]:
            rv = t.get("realized_r", 0)
            c = "#27ae60" if rv > 0 else "#e74c3c"
            ts = t.get("queued_ts", "")[:16].replace("T", " ")
            r += (f"<tr><td style='padding:6px;border-bottom:1px solid #eee'>{ts}</td>"
                  f"<td style='padding:6px;border-bottom:1px solid #eee'>{t.get('strategy', '?')}</td>"
                  f"<td style='padding:6px;border-bottom:1px solid #eee'>{t.get('side', '?')}</td>"
                  f"<td style='padding:6px;border-bottom:1px solid #eee;color:{c};font-weight:bold'>{rv:+.3f}R</td>"
                  f"<td style='padding:6px;border-bottom:1px solid #eee;color:{c}'>${t.get('pnl_dollars', 0):+.2f}</td>"
                  f"<td style='padding:6px;border-bottom:1px solid #eee'>${t.get('balance_after', 0):.2f}</td></tr>")
        return r

    pr = ""
    for k, l in [("version", "Version"), ("risk_per_trade_pct", "Risk %"),
                  ("tp1_r", "TP1"), ("tp2_r", "TP2"),
                  ("runner_trail_atr_mult", "Trail"), ("sl_atr_buffer", "SL Buf"),
                  ("min_rr", "Min RR"), ("use_premium_discount", "P/D"),
                  ("require_killzone", "KZ"), ("use_sentiment", "Sent"),
                  ("use_rsi_confluence", "RSI"), ("enable_model_a", "Mod A"),
                  ("enable_model_b", "Mod B")]:
        v1 = s1p.get(k, "?")
        v2 = s2p.get(k, "?")
        if isinstance(v1, bool):
            v1 = "ON" if v1 else "OFF"
        if isinstance(v2, bool):
            v2 = "ON" if v2 else "OFF"
        pr += (f"<tr><td style='padding:6px;border-bottom:1px solid #eee'>{l}</td>"
               f"<td style='padding:6px;border-bottom:1px solid #eee;text-align:center'>{v1}</td>"
               f"<td style='padding:6px;border-bottom:1px solid #eee;text-align:center'>{v2}</td></tr>")

    trades_section = ""
    if all_trades:
        trades_section = (
            "<h2 style='color:#1a1a2e;border-bottom:2px solid #1a1a2e;padding-bottom:8px'>Trades (last 20)</h2>"
            "<table style='width:100%;border-collapse:collapse;margin:15px 0'>"
            "<tr style='background:#1a1a2e;color:white'>"
            "<th style='padding:8px'>Time</th><th style='padding:8px'>Strat</th>"
            "<th style='padding:8px'>Side</th><th style='padding:8px'>R</th>"
            "<th style='padding:8px'>PnL</th><th style='padding:8px'>Bal</th></tr>"
            f"{trade_rows(all_trades)}</table>"
        )
    else:
        trades_section = "<p style='color:#666'>No forward test trades recorded yet.</p>"

    pipeline_log = "<br>".join(log_lines[-20:]) if log_lines else "No pipeline log."

    c1 = "#27ae60" if pnl1 >= 0 else "#e74c3c"
    c2 = "#27ae60" if pnl2 >= 0 else "#e74c3c"

    html = f"""<html><body style='font-family:Arial,sans-serif;max-width:750px;margin:0 auto;padding:20px;background:#fafafa'>
<div style='background:white;padding:30px;border-radius:10px;box-shadow:0 2px 10px rgba(0,0,0,0.1)'>
<h1 style='color:#1a1a2e;margin:0'>XAUUSD Daily Report</h1>
<p style='color:#666;margin:5px 0 25px'>{date_str} | Self-improvement + Forward Test</p>

<h2 style='color:#1a1a2e;border-bottom:2px solid #1a1a2e;padding-bottom:8px'>Portfolio</h2>
<table style='width:100%;border-collapse:collapse;margin:15px 0'>
<tr style='background:#1a1a2e;color:white'><th style='padding:10px;text-align:left'>Metric</th><th style='padding:10px;text-align:center'>Strat 1</th><th style='padding:10px;text-align:center'>Strat 2</th></tr>
<tr style='background:#f8f9fa'><td style='padding:10px;font-weight:bold'>Balance</td><td style='padding:10px;text-align:center;font-size:20px;font-weight:bold'>${b1:.2f}</td><td style='padding:10px;text-align:center;font-size:20px;font-weight:bold'>${b2:.2f}</td></tr>
<tr><td style='padding:10px'>P&L</td><td style='padding:10px;text-align:center;color:{c1}'>${pnl1:+.2f} ({pp1:+.1f}%)</td><td style='padding:10px;text-align:center;color:{c2}'>${pnl2:+.2f} ({pp2:+.1f}%)</td></tr>
<tr style='background:#f8f9fa'><td style='padding:10px'>Trades</td><td style='padding:10px;text-align:center'>{s1a["n"]} ({s1a["wins"]}W/{s1a["losses"]}L)</td><td style='padding:10px;text-align:center'>{s2a["n"]} ({s2a["wins"]}W/{s2a["losses"]}L)</td></tr>
<tr><td style='padding:10px'>Win Rate</td><td style='padding:10px;text-align:center'>{s1a["wr"]:.1f}%</td><td style='padding:10px;text-align:center'>{s2a["wr"]:.1f}%</td></tr>
<tr style='background:#f8f9fa'><td style='padding:10px'>Max DD</td><td style='padding:10px;text-align:center'>{dd1:.1f}%</td><td style='padding:10px;text-align:center'>{dd2:.1f}%</td></tr>
</table>

<h2 style='color:#1a1a2e;border-bottom:2px solid #1a1a2e;padding-bottom:8px'>Today</h2>
<table style='width:100%;border-collapse:collapse;margin:15px 0'>
<tr style='background:#1a1a2e;color:white'><th style='padding:10px;text-align:left'>Metric</th><th style='padding:10px;text-align:center'>Strat 1</th><th style='padding:10px;text-align:center'>Strat 2</th></tr>
<tr><td style='padding:10px'>Trades</td><td style='padding:10px;text-align:center'>{s1t["n"]}</td><td style='padding:10px;text-align:center'>{s2t["n"]}</td></tr>
<tr style='background:#f8f9fa'><td style='padding:10px'>P&L</td><td style='padding:10px;text-align:center'>${s1t["total_pnl"]:+.2f} ({s1t["total_r"]:+.2f}R)</td><td style='padding:10px;text-align:center'>${s2t["total_pnl"]:+.2f} ({s2t["total_r"]:+.2f}R)</td></tr>
</table>

<h2 style='color:#1a1a2e;border-bottom:2px solid #1a1a2e;padding-bottom:8px'>Strategy Params</h2>
<table style='width:100%;border-collapse:collapse;margin:15px 0'>
<tr style='background:#1a1a2e;color:white'><th style='padding:8px;text-align:left'>Param</th><th style='padding:8px;text-align:center'>Strat 1</th><th style='padding:8px;text-align:center'>Strat 2</th></tr>
{pr}
</table>

<h2 style='color:#1a1a2e;border-bottom:2px solid #1a1a2e;padding-bottom:8px'>Self-Improvement Log (Recent)</h2>
<div style='background:#f8f9fa;padding:15px;border-radius:5px;font-size:13px;font-family:monospace;white-space:pre-wrap;max-height:300px;overflow-y:auto'>{learn if learn else 'No learnings yet.'}</div>

{trades_section}

<h2 style='color:#1a1a2e;border-bottom:2px solid #1a1a2e;padding-bottom:8px'>Pipeline Log</h2>
<div style='background:#f0f0f0;padding:15px;border-radius:5px;font-size:12px;font-family:monospace;white-space:pre-wrap'>{pipeline_log}</div>

<div style='margin-top:25px;padding-top:15px;border-top:1px solid #eee'>
<p style='color:#999;font-size:12px'>XAUUSD Scalping Agent | Daily Pipeline</p>
</div>
</div></body></html>"""
    return html


def step_send_email(html: str) -> bool:
    log("Sending email...")
    now = datetime.now(timezone.utc)
    payload = json.dumps({
        "from": "XAUUSD Bot <onboarding@resend.dev>",
        "to": [EMAIL_TO],
        "subject": f"XAUUSD Daily Report - {now.strftime('%b %d, %Y')}",
        "html": html,
    })
    try:
        result = subprocess.run(
            ["curl", "-s", "-X", "POST", "https://api.resend.com/emails",
             "-H", f"Authorization: Bearer {RESEND_API_KEY}",
             "-H", "Content-Type: application/json",
             "-d", payload],
            capture_output=True, text=True, timeout=30
        )
        if '"id"' in result.stdout:
            log(f"  Email sent! Response: {result.stdout.strip()}")
            return True
        else:
            log(f"  Email FAILED: {result.stdout} {result.stderr}")
            return False
    except Exception as e:
        log(f"  Email FAILED: {e}")
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--email-only", action="store_true", help="Skip self-improve/fwd-test, just email")
    ap.add_argument("--no-push", action="store_true", help="Skip git push")
    ap.add_argument("--backtest-days", type=int, default=30)
    ap.add_argument("--max-iter", type=int, default=3)
    args = ap.parse_args()

    os.chdir(SCRIPT_DIR)

    log("=== XAUUSD Daily Pipeline Starting ===")

    results = {}

    if not args.email_only:
        results["strat1_improve"] = step_self_improve(
            "strat1", STRAT1_PARAMS, days=args.backtest_days, max_iter=args.max_iter)
        results["strat2_improve"] = step_self_improve(
            "strat2", STRAT2_PARAMS, days=args.backtest_days, max_iter=args.max_iter)
        results["forward_test"] = step_forward_test()

        if not args.no_push:
            results["git_push"] = step_git_push()

    html = build_email_html()
    results["email"] = step_send_email(html)

    log("=== Pipeline Complete ===")
    for k, v in results.items():
        log(f"  {k}: {'OK' if v else 'FAILED'}")

    if not results.get("email"):
        sys.exit(1)


if __name__ == "__main__":
    main()
