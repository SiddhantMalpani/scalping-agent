"""
Self-improvement loop for the SMC strategy.

Strategy:
  1. Run the baseline backtest with current params.
  2. Generate candidate parameter sets by toggling SMC component flags
     and tweaking thresholds.
  3. Backtest each candidate.
  4. Keep the candidate with the best score = expectancy × sqrt(min(trades, 30))
     (penalises low trade counts so we don't overfit to a handful).
  5. Snapshot baseline strategy.md to versions/, write the winning params,
     rewrite the AUTO block in strategy.md, append learnings.md entry.
  6. Repeat until no improvement.

Search space per iteration (greedy hill-climb, one knob at a time):
  - Toggle each SMC component flag (use_premium_discount, use_killzones, etc.)
  - Toggle each entry model (enable_model_a, enable_model_b)
  - Toggle indicator confluence (use_rsi_confluence)
  - Toggle sentiment usage (use_sentiment)
  - Tweak sweep_within_bars (3, 5, 8), choch_within_bars (3, 5, 8)
  - Tweak sl_atr_buffer (0.2, 0.3, 0.5)
  - Tweak runner_trail_atr_mult (1.5, 2.0, 2.5)

Edits are autonomous — no HITL approval, per user's instructions.
"""
from __future__ import annotations
import argparse
import json
import re
import shutil
import copy
import math
from pathlib import Path
from datetime import datetime, timezone

from backtest import run_backtest
from strategy import load_params, save_params, DEFAULT_PARAMS

SKILL_ROOT = Path(__file__).resolve().parent.parent
KB_DIR = SKILL_ROOT / "knowledge_base"
STRAT_MD = KB_DIR / "strategy.md"
LEARN_MD = KB_DIR / "learnings.md"
VERSIONS = KB_DIR / "versions"
VERSIONS.mkdir(exist_ok=True)

MIN_TRADES_FLOOR = 6   # below this, results are noise


def score(stats: dict) -> float:
    """Composite score: expectancy weighted by sample size (sqrt scaling)."""
    n = stats["trades"]
    if n < MIN_TRADES_FLOOR:
        return -999.0
    return stats["expectancy"] * math.sqrt(min(n, 30))


def candidate_mutations(p: dict) -> list[tuple[str, dict]]:
    """Return list of (label, new_params) variants to try in this round.
    Focused set — toggles + a few key thresholds. Hill-climb finds the rest
    over multiple iterations.
    """
    out = []
    # Most impactful flag toggles
    for flag in [
        "use_premium_discount", "require_killzone",
        "use_sentiment", "use_rsi_confluence",
        "enable_model_a", "enable_model_b",
        "use_order_blocks", "use_fvg",
    ]:
        np_ = copy.deepcopy(p)
        np_[flag] = not p.get(flag, False)
        out.append((f"toggle {flag} -> {np_[flag]}", np_))
    # SL buffer (smaller search)
    for v in [0.2, 0.5]:
        if abs(v - p.get("sl_atr_buffer", 0.3)) > 0.01:
            np_ = copy.deepcopy(p); np_["sl_atr_buffer"] = v
            out.append((f"sl_atr_buffer -> {v}", np_))
    # Runner trail
    for v in [1.5, 2.5]:
        if abs(v - p.get("runner_trail_atr_mult", 2.0)) > 0.01:
            np_ = copy.deepcopy(p); np_["runner_trail_atr_mult"] = v
            out.append((f"runner_trail_atr_mult -> {v}", np_))
    # Retest no-CHOCH window
    for v in [15, 50]:
        if v != p.get("retest_no_choch_bars", 30):
            np_ = copy.deepcopy(p); np_["retest_no_choch_bars"] = v
            out.append((f"retest_no_choch_bars -> {v}", np_))
    # Min risk-reward
    for v in [1.0, 1.2, 1.5, 2.0]:
        if abs(v - p.get("min_rr", 1.5)) > 0.01:
            np_ = copy.deepcopy(p); np_["min_rr"] = v
            out.append((f"min_rr -> {v}", np_))
    # TP1 ratio
    for v in [0.8, 1.0, 1.5]:
        if abs(v - p.get("tp1_r", 1.0)) > 0.01:
            np_ = copy.deepcopy(p); np_["tp1_r"] = v
            out.append((f"tp1_r -> {v}", np_))
    # TP2 ratio
    for v in [1.5, 2.0, 3.0]:
        if abs(v - p.get("tp2_r", 2.0)) > 0.01:
            np_ = copy.deepcopy(p); np_["tp2_r"] = v
            out.append((f"tp2_r -> {v}", np_))
    # TP1 close percentage
    for v in [40, 50, 60]:
        if v != p.get("tp1_close_pct", 50):
            np_ = copy.deepcopy(p); np_["tp1_close_pct"] = v
            out.append((f"tp1_close_pct -> {v}", np_))
    # Max daily trades
    for v in [5, 8, 12]:
        if v != p.get("max_daily_trades", 5):
            np_ = copy.deepcopy(p); np_["max_daily_trades"] = v
            out.append((f"max_daily_trades -> {v}", np_))
    return out


def bump_version(p: dict) -> str:
    cur = p.get("version", "2.0")
    try:
        major, minor = cur.split(".")
        return f"{major}.{int(minor) + 1}"
    except Exception:
        return "2.1"


def snapshot(version_tag: str):
    if STRAT_MD.exists():
        shutil.copy(STRAT_MD, VERSIONS / f"strategy_{version_tag}.md")
    pp = KB_DIR / "strategy_params.json"
    if pp.exists():
        shutil.copy(pp, VERSIONS / f"params_{version_tag}.json")


def write_strategy_md(params: dict, change_notes: list[str], stats: dict):
    if not STRAT_MD.exists():
        STRAT_MD.write_text(
            "# XAUUSD SMC Strategy\n\n"
            "Smart Money Concepts-driven strategy. The block below is rewritten by "
            "`self_improve.py` after every backtest.\n\n"
            "<!-- AUTO-START -->\n<!-- AUTO-END -->\n"
        )

    enabled = [k.replace("use_", "").replace("enable_", "")
               for k in ["use_structure", "use_liquidity", "use_order_blocks",
                         "use_fvg", "use_premium_discount", "use_killzones",
                         "use_sentiment", "use_rsi_confluence",
                         "enable_model_a", "enable_model_b"]
               if params.get(k)]
    disabled = [k.replace("use_", "").replace("enable_", "")
                for k in ["use_structure", "use_liquidity", "use_order_blocks",
                          "use_fvg", "use_premium_discount", "use_killzones",
                          "use_sentiment", "use_rsi_confluence",
                          "use_ema_confluence", "use_rsi_confluence",
                          "enable_model_a", "enable_model_b"]
                if not params.get(k, False)]

    auto = (
        "<!-- AUTO-START -->\n\n"
        f"## Strategy v{params['version']}  (auto-tuned)\n\n"
        f"**Latest backtest:** {stats['trades']} trades, "
        f"win rate {stats['win_rate']*100:.1f}%, "
        f"expectancy {stats['expectancy']:+.3f}R, "
        f"total {stats['total_r']:+.2f}R, "
        f"max DD {stats['max_drawdown_r']:.2f}R, "
        f"profit factor {stats['profit_factor']}\n\n"
        f"**Enabled components:** {', '.join(enabled) if enabled else 'none'}\n\n"
        f"**Disabled components:** {', '.join(disabled) if disabled else 'none'}\n\n"
        "**Risk & exits**\n\n"
        f"- Risk per trade: {params['risk_per_trade_pct']}%\n"
        f"- SL anchor: structural (sweep wick / OB edge / FVG edge) + "
        f"{params['sl_atr_buffer']}× ATR buffer\n"
        f"- Min SL: {params['min_sl_atr_mult']}× ATR, max: {params['max_sl_atr_mult']}× ATR\n"
        f"- TP1: {params['tp1_r']}R (close {params['tp1_close_pct']}%)\n"
        f"- TP2: {params['tp2_r']}R (close {params['tp2_close_pct']}%)\n"
        f"- Runner trail: {params['runner_trail_atr_mult']}× ATR\n\n"
        "**Entry models**\n\n"
        f"- Model A (sweep + CHOCH): **{'ON' if params['enable_model_a'] else 'OFF'}** "
        f"(sweep ≤ {params['sweep_within_bars']} bars before CHOCH, "
        f"CHOCH ≤ {params['choch_within_bars']} bars old)\n"
        f"- Model B (OB / FVG retest): **{'ON' if params['enable_model_b'] else 'OFF'}** "
        f"(no opposing CHOCH within {params.get('retest_no_choch_bars', 30)} bars)\n\n"
        "**Sentiment gate**\n\n"
        f"- Sentiment usage: **{'ON' if params['use_sentiment'] else 'OFF'}**\n"
        f"- Long requires sentiment ≥ {params['sentiment_long_min']}\n"
        f"- Short requires sentiment ≤ {params['sentiment_short_max']}\n"
        f"- Veto if |sentiment| ≥ {params['sentiment_veto_abs']}\n\n"
        "**Last auto-changes:**\n\n"
        + ("\n".join(f"- {n}" for n in change_notes) if change_notes else "- (no changes this cycle — local optimum)")
        + "\n\n<!-- AUTO-END -->"
    )
    text = STRAT_MD.read_text()
    new = re.sub(r"<!-- AUTO-START -->.*?<!-- AUTO-END -->", auto, text, flags=re.DOTALL)
    STRAT_MD.write_text(new)


def append_learning(version_tag: str, before_stats: dict, after_stats: dict,
                    notes: list[str], kept: bool):
    LEARN_MD.parent.mkdir(parents=True, exist_ok=True)
    if not LEARN_MD.exists():
        LEARN_MD.write_text("# Learnings — XAUUSD SMC strategy\n\n")
    entry = (
        f"\n## {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} — "
        f"v{version_tag} ({'KEPT' if kept else 'REVERTED'})\n\n"
        f"**Before:** trades={before_stats['trades']}, "
        f"win_rate={before_stats['win_rate']*100:.1f}%, "
        f"expectancy={before_stats['expectancy']:+.3f}R, "
        f"total={before_stats['total_r']:+.2f}R, "
        f"score={score(before_stats):+.3f}\n\n"
        f"**After:** trades={after_stats['trades']}, "
        f"win_rate={after_stats['win_rate']*100:.1f}%, "
        f"expectancy={after_stats['expectancy']:+.3f}R, "
        f"total={after_stats['total_r']:+.2f}R, "
        f"score={score(after_stats):+.3f}\n\n"
        f"**Changes:**\n"
        + ("\n".join(f"- {n}" for n in notes) if notes else "- (none)")
        + "\n"
    )
    with LEARN_MD.open("a") as f:
        f.write(entry)


def cycle(days: int, max_iter: int = 6):
    print(f"\n=== Self-improvement (greedy hill-climb, {max_iter} iterations max, {days}d backtest) ===\n")
    history = []

    # baseline
    print("--- Baseline ---")
    base_params = load_params()
    base_bt = run_backtest(days=days)
    base_stats = base_bt["stats"]
    base_score = score(base_stats)
    print(f"Baseline v{base_params.get('version','2.0')}: "
          f"trades={base_stats['trades']}, exp={base_stats['expectancy']:+.3f}R, "
          f"score={base_score:+.3f}")

    if base_stats["trades"] < MIN_TRADES_FLOOR:
        print(f"Baseline has only {base_stats['trades']} trades. Need {MIN_TRADES_FLOOR}+ to optimise. Stopping.")
        write_strategy_md(base_params, ["Baseline run — too few trades to optimise."], base_stats)
        return []

    write_strategy_md(base_params, ["Baseline run."], base_stats)

    current_params = base_params
    current_stats = base_stats
    current_score = base_score

    for it in range(1, max_iter + 1):
        print(f"\n--- Iteration {it} ---")
        candidates = candidate_mutations(current_params)
        print(f"Trying {len(candidates)} candidate mutations...")
        best_label = None
        best_params = None
        best_stats = None
        best_score = current_score

        for label, np_ in candidates:
            save_params(np_)
            try:
                bt = run_backtest(days=days)
                s = bt["stats"]
                sc = score(s)
            except Exception as e:
                print(f"  [skip] {label}: {e}")
                continue
            print(f"  {label:<50} trades={s['trades']:>3}  exp={s['expectancy']:+.3f}R  score={sc:+.3f}")
            if sc > best_score + 0.05:  # small improvement threshold to avoid noise
                best_score = sc
                best_label = label
                best_params = np_
                best_stats = s

        if best_params is None:
            print("[improve] No mutation improved score. Local optimum reached. Stopping.")
            save_params(current_params)
            break

        # Accept best mutation
        version_tag = bump_version(current_params)
        snapshot(current_params.get("version", "2.0"))
        best_params["version"] = version_tag
        save_params(best_params)
        write_strategy_md(best_params, [best_label], best_stats)
        append_learning(version_tag, current_stats, best_stats, [best_label], kept=True)
        print(f"[improve] v{version_tag} ACCEPTED: {best_label}  "
              f"(score {current_score:+.3f} -> {best_score:+.3f})")
        history.append({"version": version_tag, "change": best_label,
                        "before_score": current_score, "after_score": best_score,
                        "stats": best_stats})
        current_params = best_params
        current_stats = best_stats
        current_score = best_score

    print("\n=== Self-improvement complete ===")
    if history:
        print(f"Started at score {base_score:+.3f}, ended at {current_score:+.3f}")
        print(f"Final: trades={current_stats['trades']}, "
              f"win_rate={current_stats['win_rate']*100:.1f}%, "
              f"expectancy={current_stats['expectancy']:+.3f}R, "
              f"total={current_stats['total_r']:+.2f}R")
    else:
        print("No improvements found.")
    return history


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--backtest-days", type=int, default=30)
    ap.add_argument("--max-iter", type=int, default=6)
    args = ap.parse_args()
    cycle(days=args.backtest_days, max_iter=args.max_iter)
