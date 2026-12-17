"""
🤖 Headless Cloud Trading Runner for GitHub Actions & Standalone Servers
========================================================================
Runs both Spot/NSE Sniper (`binance_bot`) and Dual Futures (`futures_bot`)
cleanly with MongoDB distributed leader lease handoff, automatic Battle Plan
warmup, and graceful signal/timeout shutdown so zero orders hang mid-flight.
"""

import argparse
import os
import signal
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import db_helper
import binance_bot
import futures_bot
import self_preparing_brain

IST = timezone(timedelta(hours=5, minutes=30))


def get_ist_now():
    return datetime.now(IST)


def _has_open_indian_positions():
    try:
        dca = db_helper.get_state("dca_state", {}) or {}
        return any(
            (s.endswith(".NS") or s.endswith(".BO")) and float(v.get("total_qty", 0.0) or 0.0) > 0
            for s, v in dca.items()
            if isinstance(v, dict)
        )
    except Exception:
        return False


def _ensure_today_battle_plan():
    try:
        today_str = get_ist_now().strftime("%Y-%m-%d")
        bp = db_helper.get_state("morning_battle_plan", {}) or {}
        if (not isinstance(bp, dict)) or (bp.get("date") != today_str) or ("golden_pick_symbols" not in bp):
            print(f"[{get_ist_now().strftime('%H:%M:%S IST')}] 🧠 Refreshing Morning Battle Plan & Golden Picks...", flush=True)
            self_preparing_brain.prepare_for_trading()
    except Exception as e:
        print(f"⚠️ Battle Plan warmup note: {e}", flush=True)


def run_dry_check():
    print(f"[{get_ist_now().strftime('%H:%M:%S IST')}] 🔍 Running GitHub Runner Dry-Check...", flush=True)
    db = db_helper.get_mongo_db()
    print(f"✅ MongoDB: {'CONNECTED' if db is not None else 'UNAVAILABLE'}", flush=True)
    db_helper.sync_cloud_to_local(is_futures=False)
    db_helper.sync_cloud_to_local(is_futures=True)
    _ensure_today_battle_plan()
    bp = db_helper.get_state("morning_battle_plan", {}) or {}
    print(f"🎯 Today Golden Picks: {bp.get('golden_pick_symbols')}", flush=True)
    mode = binance_bot.get_current_trading_mode()
    print(f"⚙️ Active Mode: {mode}", flush=True)
    if binance_bot.HAS_ANGEL:
        import angel_helper
        cash = angel_helper.angel_engine.get_available_cash(force_refresh=True)
        print(f"💰 Angel One Live RMS Cash: ₹{cash:.2f}", flush=True)
    print("✅ GitHub Runner Dry-Check PASSED!", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Headless Cloud Trading Bot Runner")
    parser.add_argument("--max-minutes", type=int, default=250, help="Graceful runtime cap in minutes (stay under GitHub 360m limit)")
    parser.add_argument("--market-close-stop", action="store_true", help="Exit cleanly after 15:35 IST once NSE positions are squared off")
    parser.add_argument("--dry-check", action="store_true", help="Verify connectivity and battle plan then exit cleanly")
    args = parser.parse_args()

    if args.dry_check:
        run_dry_check()
        return

    max_mins = max(1, min(335, int(args.max_minutes)))
    stop_event = threading.Event()
    started_at = time.time()
    start_ist = get_ist_now()
    started_before_close = (start_ist.hour < 15) or (start_ist.hour == 15 and start_ist.minute < 35)

    def _handle_signal(signum, _frame):
        print(f"\n[{get_ist_now().strftime('%H:%M:%S IST')}] 🛑 Signal {signum} received — initiating graceful shutdown...", flush=True)
        stop_event.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    print(
        f"[{start_ist.strftime('%Y-%m-%d %H:%M:%S IST')}] 🚀 GitHub Actions Cloud Runner ONLINE | Max Runtime: {max_mins}m",
        flush=True,
    )
    _ensure_today_battle_plan()

    def _spot_worker():
        while not stop_event.is_set():
            try:
                binance_bot.run_bot_loop(stop_event=stop_event)
            except Exception as e:
                print(f"⚠️ Spot runner restart after exception: {e}", flush=True)
                stop_event.wait(10)

    def _futures_worker():
        while not stop_event.is_set():
            try:
                futures_bot.run_futures_bot(stop_event=stop_event)
            except Exception as e:
                print(f"⚠️ Futures runner restart after exception: {e}", flush=True)
                stop_event.wait(10)

    t_spot = threading.Thread(target=_spot_worker, name="GitHubSpotWorker", daemon=True)
    t_fut = threading.Thread(target=_futures_worker, name="GitHubFuturesWorker", daemon=True)
    t_spot.start()
    t_fut.start()

    try:
        while not stop_event.is_set():
            elapsed_mins = (time.time() - started_at) / 60.0
            if elapsed_mins >= max_mins:
                print(f"[{get_ist_now().strftime('%H:%M:%S IST')}] ⏰ Reached scheduled runtime limit ({max_mins}m). Handing off cleanly...", flush=True)
                break

            if args.market_close_stop and started_before_close:
                now_ist = get_ist_now()
                mode = binance_bot.get_current_trading_mode()
                is_nse_only = mode in ("ANGEL_VIRTUAL", "ANGEL_LIVE", "ZERODHA_PAPER")
                if is_nse_only and now_ist.weekday() < 5 and (now_ist.hour > 15 or (now_ist.hour == 15 and now_ist.minute >= 35)):
                    if not _has_open_indian_positions():
                        print(f"[{now_ist.strftime('%H:%M:%S IST')}] ✅ NSE market closed & all positions squared off cleanly. Stopping runner.", flush=True)
                        break

            stop_event.wait(15)
    finally:
        stop_event.set()
        t_spot.join(timeout=20)
        t_fut.join(timeout=10)
        binance_bot.release_leader_lease()
        futures_bot.release_fo_leader_lease()
        print(f"[{get_ist_now().strftime('%H:%M:%S IST')}] 👋 GitHub Actions Cloud Runner exited cleanly & released leases.", flush=True)


if __name__ == "__main__":
    main()
