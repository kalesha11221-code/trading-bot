import json
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import binance_bot
import db_helper
import futures_bot

print("Starting 24/7 Trading Bot Backend Worker (Cloud Web Service)...", flush=True)
try:
    db_helper.sync_cloud_to_local(is_futures=False)
    db_helper.sync_cloud_to_local(is_futures=True)
except Exception as e:
    print(f"Startup cloud restore info: {e}", flush=True)


class BotWebHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Suppress noisy routine /health logs while keeping error logs visible
        if args and "/health" in str(args[0]):
            return
        super().log_message(format, *args)

    def _send_json(self, code, payload):
        self.send_response(code)
        self.send_header("Content-type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))

    def do_GET(self):
        # Fast health check for Render / Koyeb / Railway / UptimeRobot
        if self.path == "/health":
            self._send_json(200, {
                "status": "ok",
                "mode": binance_bot.get_current_trading_mode(),
                "heartbeat": db_helper.get_state("bot_heartbeat", {}),
            })
            return

        # Remote Reset Routes
        if self.path in ("/reset", "/reset_all"):
            try:
                db_helper.reset_trade_history(is_futures=False)
                db_helper.reset_trade_history(is_futures=True)
                db_helper.save_state("dca_state", {})
                db_helper.save_state("fo_state", {})
                self._send_json(200, {"status": "SUCCESS", "message": "All trade history and states reset successfully!"})
            except Exception as e:
                self._send_json(500, {"status": "ERROR", "error": str(e)})
            return

        if self.path == "/reset_futures":
            try:
                db_helper.reset_trade_history(is_futures=True)
                db_helper.save_state("fo_state", {})
                self._send_json(200, {"status": "SUCCESS", "message": "Futures trade history reset successfully!"})
            except Exception as e:
                self._send_json(500, {"status": "ERROR", "error": str(e)})
            return

        if self.path == "/reset_spot":
            try:
                db_helper.reset_trade_history(is_futures=False)
                db_helper.save_state("dca_state", {})
                self._send_json(200, {"status": "SUCCESS", "message": "Spot trade history reset successfully!"})
            except Exception as e:
                self._send_json(500, {"status": "ERROR", "error": str(e)})
            return

        # Remote Trading Mode Switch
        if self.path.startswith("/set_mode"):
            try:
                parsed = urllib.parse.urlparse(self.path)
                params = urllib.parse.parse_qs(parsed.query)
                new_mode = params.get("mode", ["ANGEL_VIRTUAL"])[0]
                db_helper.save_state("trading_mode", {"mode": new_mode})
                with open("trading_mode.txt", "w", encoding="utf-8") as f:
                    f.write(new_mode)
                if "angel" in new_mode.lower():
                    db_helper.save_state("fo_state", {})
                    cur_dca = db_helper.get_state("dca_state", {})
                    if isinstance(cur_dca, dict):
                        clean_dca = {k: v for k, v in cur_dca.items() if not k.endswith("-USD")}
                        db_helper.save_state("dca_state", clean_dca)
                self._send_json(200, {"status": "SUCCESS", "mode": new_mode, "message": f"Trading mode locked to {new_mode}"})
            except Exception as e:
                self._send_json(500, {"status": "ERROR", "error": str(e)})
            return

        # Default Status Snapshot for Dashboard Sync
        try:
            db_conn = db_helper.get_mongo_db()
            mongo_link = "Connected - Cloud Persistent Storage (Zero Data Loss)" if db_conn is not None else "Local Storage Fallback"
            out = {
                "status": "Trading Bot is running 24/7 in Cloud...",
                "MongoDB_Link": mongo_link,
                "heartbeat": db_helper.get_state("bot_heartbeat", {}),
                "dca_state": db_helper.get_state("dca_state", {}),
                "fo_state": db_helper.get_state("fo_state", {}),
                "scan_status": db_helper.get_state("live_scan_status", {}),
                "trades_log": db_helper.get_trade_history_csv(is_futures=False),
                "fo_trades_log": db_helper.get_trade_history_csv(is_futures=True),
            }
            self._send_json(200, out)
        except Exception as e:
            self._send_json(500, {"error": str(e)})


def run_dummy_server():
    port = int(os.environ.get("PORT", 10000))
    server = ThreadingHTTPServer(("0.0.0.0", port), BotWebHandler)
    print(f"Cloud Bot Web Service started on port {port}", flush=True)
    server.serve_forever()


def run_spot():
    while True:
        try:
            print("Starting Spot/Equity AI Trading Engine...", flush=True)
            binance_bot.run_bot_loop()
        except Exception as e:
            print(f"Spot Bot Error: {e}", flush=True)
            time.sleep(10)


def run_futures():
    while True:
        try:
            mode = binance_bot.get_current_trading_mode()
            if "ANGEL" in mode.upper():
                # Crypto futures trading stays paused while Angel One NSE mode is active
                time.sleep(30)
                continue
            print("Starting Futures Bot...", flush=True)
            futures_bot.run_futures_bot()
        except Exception as e:
            print(f"Futures Bot Error: {e}", flush=True)
            time.sleep(10)


def keep_alive_worker():
    """Anti-Sleep Keep-Alive Engine: Pings self /health and Streamlit Cloud every 2 minutes."""
    import requests

    self_url = os.environ.get("RENDER_EXTERNAL_URL", "https://trading-bot-leaw.onrender.com").rstrip("/")
    print(f"Anti-Sleep Keep-Alive Engine Started (target: {self_url}/health)...", flush=True)
    time.sleep(15)
    while True:
        try:
            requests.get(f"{self_url}/health", timeout=10)
        except Exception:
            pass
        try:
            requests.get("https://trading-bot-doea47tp79egvycwajfnjq.streamlit.app", timeout=10)
        except Exception:
            pass
        time.sleep(120)


if __name__ == "__main__":
    t1 = threading.Thread(target=run_spot, daemon=True)
    t1.start()

    t2 = threading.Thread(target=run_futures, daemon=True)
    t2.start()

    t3 = threading.Thread(target=keep_alive_worker, daemon=True)
    t3.start()

    run_dummy_server()
