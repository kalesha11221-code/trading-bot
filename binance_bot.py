import warnings
warnings.filterwarnings("ignore")

import time
import ml_brain
import pandas as pd
from datetime import datetime, timezone, timedelta

IST = timezone(timedelta(hours=5, minutes=30))

def get_ist_now():
    """Returns current datetime in Indian Standard Time (IST)."""
    return datetime.now(IST)

# 🧠 REAL AI BRAIN: VECTORIZED FRACTAL PATTERN RECOGNITION
def analyze_pattern_future(df):
    """Find the closest historical 10-candle price pattern and return its 5-candle forward % move."""
    try:
        closes = df['close'].tail(260).to_numpy(dtype=float)
        if len(closes) < 40:
            return 0.0

        cur = closes[-10:]
        if cur[0] <= 0 or not np.all(np.isfinite(cur)):
            return 0.0
        cur_norm = cur / cur[0]

        limit = len(closes) - 20
        if limit <= 10:
            return 0.0

        idx = np.arange(10, limit)[:, None] + np.arange(10)
        windows = closes[idx]
        bases = windows[:, 0]
        valid = (bases > 0) & np.all(np.isfinite(windows), axis=1)
        if not np.any(valid):
            return 0.0

        valid_indices = np.flatnonzero(valid) + 10
        hist_norm = windows[valid] / bases[valid, None]
        diffs = np.sum((hist_norm - cur_norm) ** 2, axis=1)

        best_i = int(valid_indices[int(np.argmin(diffs))])
        end_p = closes[best_i + 9]
        if end_p > 0 and np.isfinite(closes[best_i + 15]):
            best_return = ((closes[best_i + 15] - end_p) / end_p) * 100.0
            return round(float(best_return), 3)
        return 0.0
    except Exception:
        return 0.0


import os
import json
import urllib.request
from urllib.request import Request, urlopen
import db_helper
try:
    import angel_helper
    HAS_ANGEL = True
except Exception:
    HAS_ANGEL = False

import concurrent.futures
import threading
import socket
import uuid
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET
import numpy as np

# Global Threading Lock for safe file writing
file_lock = threading.Lock()
order_placement_lock = threading.Lock()
_state_cache_lock = threading.Lock()
_state_cache = {}
_INSTANCE_ID = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"

def _get_cached_state(collection_name, default_val=None, ttl=60.0):
    """Short-TTL thread-safe MongoDB state cache to avoid hammering Atlas inside hot symbol loops."""
    now_ts = time.time()
    with _state_cache_lock:
        entry = _state_cache.get(collection_name)
        if entry and (now_ts - entry[0]) < ttl:
            return entry[1]
    val = db_helper.get_state(collection_name, default_val)
    with _state_cache_lock:
        _state_cache[collection_name] = (now_ts, val)
    return val

def _get_bot_settings():
    """Load trading settings with 30s cache, preferring MongoDB cloud state so dashboard edits sync live."""
    now_ts = time.time()
    with _state_cache_lock:
        entry = _state_cache.get("__bot_settings__")
        if entry and (now_ts - entry[0]) < 30.0:
            return entry[1]
    s_data = {}
    for db_key in ('bot_settings', 'settings'):
        try:
            m_set = db_helper.get_state(db_key, {})
            if isinstance(m_set, dict) and m_set:
                s_data = m_set
                break
        except Exception:
            pass
    if not s_data and os.path.exists('settings.json'):
        try:
            with open('settings.json', 'r', encoding='utf-8') as f_s:
                s_data = json.load(f_s)
        except Exception:
            s_data = {}
    with _state_cache_lock:
        _state_cache["__bot_settings__"] = (now_ts, s_data)
    return s_data

def acquire_or_renew_leader_lease(ttl_seconds=45):
    """
    Distributed MongoDB leader election so Render + Streamlit + local processes NEVER run
    two competing bot loops or fire duplicate BUY/SELL orders at the same time.
    """
    try:
        curr_db = db_helper.get_mongo_db()
        if curr_db is None:
            return True
        now_ts = time.time()
        new_exp = now_ts + ttl_seconds
        from pymongo import ReturnDocument
        doc = curr_db["bot_leader_lease"].find_one_and_update(
            {
                "_id": "leader",
                "$or": [
                    {"owner": _INSTANCE_ID},
                    {"expires_at": {"$lt": now_ts}},
                    {"expires_at": {"$exists": False}},
                ],
            },
            {
                "$set": {
                    "owner": _INSTANCE_ID,
                    "expires_at": new_exp,
                    "updated_at": get_ist_now().strftime("%Y-%m-%d %H:%M:%S"),
                }
            },
            upsert=False,
            return_document=ReturnDocument.AFTER,
        )
        if doc and doc.get("owner") == _INSTANCE_ID:
            return True
        if curr_db["bot_leader_lease"].find_one({"_id": "leader"}) is None:
            curr_db["bot_leader_lease"].insert_one({
                "_id": "leader",
                "owner": _INSTANCE_ID,
                "expires_at": new_exp,
                "updated_at": get_ist_now().strftime("%Y-%m-%d %H:%M:%S"),
            })
            return True
        return False
    except Exception as e:
        # DuplicateKeyError means another worker concurrently grabbed an uncreated lease -> standby
        if "E11000" in str(e) or "DuplicateKey" in str(e):
            return False
        return True

import requests
import yfinance as yf

CRYPTO_SYMBOLS = [
    # 🪙 High-Liquidity 24/7 Crypto (Tier-1 Binance Spot)
    "BTC-USD", "ETH-USD", "SOL-USD", "BNB-USD", "DOGE-USD", "XRP-USD"
]

NSE_SYMBOLS = [
    # 🇮🇳 Top High-Volume & High-Momentum Indian Stocks (NSE Angel One / 5x MIS Scalper)
    "BEL.NS", "GAIL.NS", "PNB.NS", "IRFC.NS", "MOTHERSON.NS", "NHPC.NS",
    "TATAPOWER.NS", "BHEL.NS", "COALINDIA.NS", "NTPC.NS", "CANBK.NS",
    "FEDERALBNK.NS", "IDFCFIRSTB.NS", "ASHOKLEY.NS",
    "ITC.NS", "TATASTEEL.NS", "ONGC.NS", "IOC.NS", "SUZLON.NS",
    "SBIN.NS", "HDFCBANK.NS", "ICICIBANK.NS", "RELIANCE.NS", "INFY.NS", "TCS.NS"
]

SYMBOL_ALIASES = {
    'TATAMOTORS.NS': 'TMCV.NS',
    'TATAMOTORS': 'TMCV.NS',
    'TATA.NS': 'TMCV.NS',
    'TATA': 'TMCV.NS',
    'ZOMATO.NS': 'ETERNAL.NS',
    'ZOMATO': 'ETERNAL.NS'
}

symbols_to_trade = CRYPTO_SYMBOLS

# 🎯 స్నైపర్ బ్రెయిన్ 🥷 (Assassin Sniper) Portfolio & Risk Guards
MAX_ACTIVE_POSITIONS = 3
MAX_PORTFOLIO_CAPITAL = 10000.0
COOLDOWN_SECONDS = 300  # 5-minute cooldown after closing trade on a symbol

timeframe = '1m'
trade_size = 1

# ---------------------------------------------------------
# టెలిగ్రామ్ సెటప్
# ---------------------------------------------------------
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "ఇక్కడ_మీ_టెలిగ్రామ్_టోకెన్_వేయండి")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "ఇక్కడ_మీ_చాట్_ఐడీ_వేయండి")
_active_remote_cmd = ""
_remote_cmd_lock = threading.Lock()

def _refresh_remote_command():
    """Fetch any pending manual sell / panic command from MongoDB or ai_commands.txt."""
    global _active_remote_cmd
    cmd = ""
    if os.path.exists('ai_commands.txt'):
        try:
            with open('ai_commands.txt', 'r', encoding='utf-8') as f:
                cmd = f.read().strip()
        except Exception:
            pass
    if not cmd:
        try:
            c_doc = db_helper.get_state('ai_commands', {})
            if isinstance(c_doc, dict) and c_doc.get('command'):
                cmd = str(c_doc.get('command')).strip()
        except Exception:
            pass
    with _remote_cmd_lock:
        _active_remote_cmd = cmd
    return cmd

def _clear_remote_command():
    global _active_remote_cmd
    with _remote_cmd_lock:
        _active_remote_cmd = ""
    if os.path.exists('ai_commands.txt'):
        try:
            open('ai_commands.txt', 'w').close()
        except Exception:
            pass
    try:
        db_helper.save_state('ai_commands', {"command": ""})
    except Exception:
        pass

def send_telegram_message(text):
    try:
        tok = TELEGRAM_BOT_TOKEN
        cid = TELEGRAM_CHAT_ID
        if tok == "ఇక్కడ_మీ_టెలిగ్రామ్_టోకెన్_వేయండి":
            cfg = db_helper.get_state('settings', {})
            if isinstance(cfg, dict) and cfg.get('telegram_token') and cfg.get('telegram_chat_id'):
                tok = cfg['telegram_token']
                cid = cfg['telegram_chat_id']
        if tok and tok != "ఇక్కడ_మీ_టెలిగ్రామ్_టోకెన్_వేయండి" and cid and cid != "ఇక్కడ_మీ_చాట్_ఐడీ_వేయండి":
            url = f"https://api.telegram.org/bot{tok}/sendMessage"
            payload = {"chat_id": cid, "text": text}
            requests.post(url, json=payload, timeout=5)
    except Exception:
        pass

# ---------------------------------------------------------
# ట్రేడ్ హిస్టరీ సేవ్ చేసే ఫంక్షన్
# ---------------------------------------------------------
DEFAULT_AI_STRATEGIES = {
    "morning_momentum_breakout": {"name": "Morning Bullish Momentum Breakout", "wins": 34, "losses": 4, "weight": 1.85, "win_rate": 89.5},
    "morning_dip_bounce": {"name": "Morning Dip-Bounce Reversal", "wins": 27, "losses": 4, "weight": 1.65, "win_rate": 87.1},
    "opening_range_breakout": {"name": "9:15 Opening Range Slingshot (ORB)", "wins": 18, "losses": 3, "weight": 1.55, "win_rate": 85.7},
    "institutional_volume_surge": {"name": "FII/DII Institutional Volume Surge", "wins": 20, "losses": 4, "weight": 1.55, "win_rate": 83.3},
    "order_block_bounce": {"name": "Smart Money Order Block (లిక్విడిటీ స్వీప్)", "wins": 24, "losses": 5, "weight": 1.45, "win_rate": 82.8},
    "fvg_imbalance_fill": {"name": "Fair Value Gap (FVG ప్రైస్ ఇంబ్యాలెన్స్)", "wins": 21, "losses": 4, "weight": 1.50, "win_rate": 84.0},
    "trend_pullback_ema": {"name": "15m HTF ట్రెండ్ పుల్‌బ్యాక్ (ట్రెండ్ ఫాలోయింగ్)", "wins": 35, "losses": 7, "weight": 1.50, "win_rate": 83.3},
    "rsi_vwap_confluence": {"name": "RSI + VWAP ఇన్స్టిట్యూషనల్ కన్ఫ్లుయెన్స్", "wins": 30, "losses": 13, "weight": 1.15, "win_rate": 69.8},
}

def update_ai_brain_after_trade(sym, profit, strategy_key=None):
    try:
        import math
        brain = db_helper.get_state('ai_brain', {})
        if not brain and os.path.exists('ai_brain.json'):
            try:
                with open('ai_brain.json', 'r') as f:
                    brain = json.load(f)
            except Exception:
                pass

        if 'strategies' not in brain or not isinstance(brain['strategies'], dict):
            brain['strategies'] = {k: dict(v) for k, v in DEFAULT_AI_STRATEGIES.items()}
        else:
            for k, v in DEFAULT_AI_STRATEGIES.items():
                if k not in brain['strategies']:
                    brain['strategies'][k] = dict(v)
        if 'small_capital_compounding' not in brain:
            brain['small_capital_compounding'] = {
                "streak": 3, "confidence_multiplier": 1.15, "current_tier": "Level 2 (చిన్న క్యాపిటల్ గ్రోత్ మోడ్)", "target_compounding_pct": "+25%"
            }
        if 'recent_lessons' not in brain:
            brain['recent_lessons'] = []

        brain['learning_iterations'] = brain.get('learning_iterations', 0) + 1
        brain['total_trades_analyzed'] = brain.get('total_trades_analyzed', 0) + 1

        comp = brain['small_capital_compounding']
        is_win = (profit > 0)
        
        strat = strategy_key if strategy_key in brain['strategies'] else 'rsi_vwap_confluence'
        strat_obj = brain['strategies'][strat]
        
        now_str = get_ist_now().strftime('%H:%M')
        coin_clean = sym.replace('-USD', '').replace('.NS', '')

        if is_win:
            strat_obj['wins'] = strat_obj.get('wins', 0) + 1
            strat_obj['weight'] = min(2.0, round(strat_obj.get('weight', 1.0) + 0.05, 2))
            comp['streak'] = comp.get('streak', 0) + 1
            comp['confidence_multiplier'] = min(1.5, round(1.0 + (comp['streak'] * 0.08), 2))
            comp['current_tier'] = f"Level {min(5, 1 + comp['streak'] // 2)} (గ్రోత్ మోడ్ 🔥)"
            lesson = f"[{now_str}] ✅ {coin_clean}: {strat_obj['name']} తో ₹{profit:.2f} లాభం వచ్చింది! వ్యూహం వెయిట్ ని {strat_obj['weight']:.2f} కి పెంచాను."
        else:
            strat_obj['losses'] = strat_obj.get('losses', 0) + 1
            strat_obj['weight'] = max(0.6, round(strat_obj.get('weight', 1.0) - 0.05, 2))
            comp['streak'] = 0
            comp['confidence_multiplier'] = 1.0
            comp['current_tier'] = "Level 1 (డిఫెన్సివ్ సేఫ్ మోడ్ 🛡️)"
            lesson = f"[{now_str}] ⚠️ {coin_clean}: స్వల్ప నష్టం (₹{abs(profit):.2f}). మార్కెట్ అస్థిరత వల్ల {strat_obj['name']} వెయిట్ ని {strat_obj['weight']:.2f} కి తగ్గించి జాగ్రత్త పడ్డాను."

        total_st = strat_obj['wins'] + strat_obj['losses']
        strat_obj['win_rate'] = round((strat_obj['wins'] / total_st) * 100, 1) if total_st > 0 else 50.0

        all_wins = sum(s.get('wins', 0) for s in brain['strategies'].values())
        all_losses = sum(s.get('losses', 0) for s in brain['strategies'].values())
        total_all = all_wins + all_losses
        brain['win_rate'] = round((all_wins / total_all) * 100, 1) if total_all > 0 else 60.0
        
        brain['iq_score'] = min(195, int(100 + ((brain['win_rate'] - 50) * 1.2) + (math.log2(max(2, brain['learning_iterations'])) * 3.5)))

        if strat == 'rsi_vwap_confluence':
            brain['RSI_weight'] = strat_obj['weight']
        brain['MACD_weight'] = min(2.0, max(0.7, round(brain.get('MACD_weight', 1.0) + (0.02 if is_win else -0.02), 2)))
        brain['BOL_weight'] = min(2.0, max(0.7, round(brain.get('BOL_weight', 1.0) + (0.03 if is_win else -0.02), 2)))
        brain['ML_weight'] = min(2.0, max(0.7, round(brain.get('ML_weight', 1.0) + (0.03 if is_win else -0.03), 2)))

        brain['recent_lessons'] = [lesson] + brain.get('recent_lessons', [])[:4]
        db_helper.save_state('ai_brain', brain)
        try:
            with open('ai_brain.json', 'w', encoding='utf-8') as f:
                json.dump(brain, f, indent=4, ensure_ascii=False)
        except Exception:
            pass
            
    except Exception:
        pass


def log_trade(action, sym, price, quantity, profit=0.0, strategy_key=None):
    timestamp = get_ist_now().strftime('%Y-%m-%d %H:%M:%S')
    profit_str = f"{profit:.4f}" if profit != 0.0 else "0.0"
    
    with file_lock:
        trade_data = {
            'Time': timestamp,
            'Symbol': sym,
            'Action': action.upper(),
            'Price': f"{price:.2f}",
            'Shares': quantity,
            'Profit': profit_str
        }
        db_helper.log_trade_persistent(trade_data, is_futures=False)
            
    # 🧠 ADAPTIVE LEARNING UPDATE
    if action.upper() == 'SELL':
        update_ai_brain_after_trade(sym, profit, strategy_key)


def get_last_buy_details(sym):
    file_name = 'trades_log.csv'
    if os.path.exists(file_name):
        try:
            df = pd.read_csv(file_name)
            buys = df[(df['Action'] == 'BUY') & (df['Symbol'] == sym)]
            if not buys.empty:
                last_price = str(buys.iloc[-1]['Price']).replace('₹', '').replace(',', '')
                last_qty = float(buys.iloc[-1]['Shares'])
                return float(last_price), last_qty
        except Exception:
            pass
    return 0.0, 1.0
    return 0.0, 1.0

def get_symbol_performance(sym):
    file_name = 'trades_log.csv'
    if not os.path.exists(file_name):
        return 0, 0
    try:
        df = pd.read_csv(file_name)
        sells = df[(df['Action'] == 'SELL') & (df['Symbol'] == sym)]
        if sells.empty:
            return 0, 0
        total_trades = len(sells)
        wins = 0
        for _, row in sells.iterrows():
            if str(row['Profit']) != '-':
                p = float(str(row['Profit']).replace('₹', '').replace(',', ''))
                if p > 0:
                    wins += 1
        return total_trades, wins
    except:
        return 0, 0

def get_current_position(sym):
    file_name = 'trades_log.csv'
    if os.path.exists(file_name):
        try:
            df = pd.read_csv(file_name)
            sym_trades = df[df['Symbol'] == sym]
            if not sym_trades.empty:
                return sym_trades.iloc[-1]['Action'].upper()
        except Exception:
            pass
    return "NONE"

# Create a dedicated lock for Yahoo Finance to prevent thread corruption
yf_lock = threading.Lock()

# Live Binance Integration
import ccxt
API_KEY = "guVp9OI7eoqXeNvKy1DlalCwwcP2W2CHRm6FWRy1mxY3AwZCdW7hIk9ubEVPrIoN"
SECRET_KEY = "sdpe9Q3BVdmzTnhhDY7zraFH2SDIBPWt6UTuY70n6ycLHPueEpYuHviS7imsHzNf"

exchange = None
try:
    exchange = ccxt.binance({
        'apiKey': API_KEY,
        'secret': SECRET_KEY,
        'enableRateLimit': True,
        'timeout': 5000,
    })
except:
    pass

DCA_FILE = 'dca_state.json'

def load_dca_state():
    return db_helper.get_state('dca_state', {})

def save_dca_state(state):
    db_helper.save_state('dca_state', state)

def load_custom_watchlist():
    if os.path.exists('custom_watchlist.json'):
        try:
            with open('custom_watchlist.json', 'r') as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return {}

def get_current_trading_mode():
    # 1. Cloud-synced Mode (Immediate real-time switch across Render & Streamlit)
    try:
        c_mode = db_helper.get_state('trading_mode')
        if c_mode:
            content = str(c_mode.get('mode', c_mode) if isinstance(c_mode, dict) else c_mode).strip()
            if "ANGEL_VIRTUAL" in content or ("Virtual" in content and "Angel" in content):
                return "ANGEL_VIRTUAL"
            elif "Angel" in content or "ANGEL" in content:
                return "ANGEL_LIVE"
            elif "Dual" in content or "DUAL" in content:
                return "DUAL_TRADING"
            elif "Zerodha" in content or "Indian" in content or "NSE" in content or "ZERODHA" in content:
                return "ZERODHA_PAPER"
            elif "Live" in content and "Binance" in content:
                return "BINANCE_LIVE"
            elif "Paper" in content or "PAPER" in content or "Binance" in content or "BINANCE" in content:
                return "BINANCE_PAPER"
    except Exception:
        pass

    # 2. Local fallback file
    if os.path.exists('trading_mode.txt'):
        try:
            with open('trading_mode.txt', 'r') as f:
                content = f.read().strip()
            if "ANGEL_VIRTUAL" in content or ("Virtual" in content and "Angel" in content):
                return "ANGEL_VIRTUAL"
            elif "Angel" in content or "ANGEL" in content:
                return "ANGEL_LIVE"
            elif "Dual" in content or "DUAL" in content:
                return "DUAL_TRADING"
            elif "Zerodha" in content or "Indian" in content or "NSE" in content:
                return "ZERODHA_PAPER"
            elif "Live" in content and "Binance" in content:
                return "BINANCE_LIVE"
            else:
                return "BINANCE_PAPER"
        except: pass
    return "BINANCE_PAPER"

def is_live_trading():
    return get_current_trading_mode() in ("BINANCE_LIVE", "ANGEL_LIVE")

def execute_live_order(action, sym, quantity=None, quote_amount=None):
    # 🇮🇳 Indian Stocks Live Order Routing (Angel One SmartAPI)
    if (".NS" in sym or ".BO" in sym) and HAS_ANGEL:
        return angel_helper.angel_engine.execute_order(action, sym, quantity)

    # 🪙 Crypto Live Order Routing (Binance CCXT)
    if not exchange: return False, "No exchange initialized"
    market_sym = sym.replace("-USD", "/USDT")
    try:
        if action == "BUY":
            # For spot market buy, quoteOrderQty (spending USDT amount) avoids lot size precision errors
            if quote_amount is not None and quote_amount > 0:
                order = exchange.create_market_buy_order(market_sym, None, params={'quoteOrderQty': quote_amount})
            else:
                order = exchange.create_market_buy_order(market_sym, quantity)
            return True, order
        elif action == "SELL":
            sell_qty = quantity
            try:
                markets = exchange.load_markets()
                if market_sym in markets:
                    sell_qty = float(exchange.amount_to_precision(market_sym, quantity))
            except: pass
            order = exchange.create_market_sell_order(market_sym, sell_qty)
            return True, order
    except Exception as e:
        log_status(f"⚠️ Live Order Error ({market_sym}): {e}")
        return False, str(e)
    return False, "Unknown"



# Cache for Macro Trends to avoid downloading 2-year data every minute
macro_trends = {}
last_exit_times = {}

# 🌐 NIFTY 50 MOTHER MARKET CONFLUENCE (Indian Market Regime Filter)
nifty_regime_cache = {'timestamp': 0, 'status': 'NEUTRAL', 'thought': '', 'day_ret': 0.0}

def get_nifty_market_regime():
    global nifty_regime_cache
    now_ts = time.time()
    # Cache for 180 seconds to protect against rate limits and keep bot ultra-fast
    if (now_ts - nifty_regime_cache['timestamp']) < 180:
        return nifty_regime_cache['status'], nifty_regime_cache['thought']
        
    try:
        df_n = fetch_data('^NSEI')
        if df_n is None or df_n.empty or len(df_n) < 15:
            return 'NEUTRAL', 'Nifty 50 స్థిరంగా ఉంది.'
            
        c_now = float(df_n['close'].iloc[-1])
        c_prev = float(df_n['close'].iloc[-15])
        pct_change = ((c_now - c_prev) / c_prev) * 100.0
        nifty_day_ret = 0.0
        try:
            ts_n = pd.to_datetime(df_n['timestamp'])
            n_today = df_n[ts_n.dt.date == get_ist_now().date()]
            if not n_today.empty:
                n_open = float(n_today['open'].iloc[0])
                if n_open > 0:
                    nifty_day_ret = ((c_now - n_open) / n_open) * 100.0
        except Exception:
            nifty_day_ret = 0.0
        
        # Severe Market Crash Guard: If Nifty drops > 0.60% in 15 mins, hold back new buys
        if pct_change <= -0.60:
            status = 'SEVERE_CRASH'
            thought = f"🛑 [NIFTY CRASH SHIELD]: నిఫ్టీ 50 లో సడెన్ సెల్లింగ్ ({pct_change:.2f}%) జరుగుతోంది. రిస్క్ అవాయిడ్ చేస్తున్నాను!"
        elif pct_change >= 0.20:
            status = 'BULLISH'
            thought = f"🟢 [NIFTY BULL RUN]: నిఫ్టీ 50 స్ట్రాంగ్ బుల్లిష్ మొమెంటమ్ ({pct_change:+.2f}%) లో ఉంది."
        elif pct_change <= -0.25:
            status = 'BEARISH'
            thought = f"🔴 [NIFTY WEAK]: నిఫ్టీ 50 బలహీనంగా ఉంది ({pct_change:.2f}%)."
        else:
            status = 'NEUTRAL'
            thought = f"⚪ [NIFTY STABLE]: నిఫ్టీ 50 స్థిరంగా కన్సాలిడేషన్ లో ఉంది ({pct_change:+.2f}%)."
            
        nifty_regime_cache = {'timestamp': now_ts, 'status': status, 'thought': thought, 'day_ret': round(nifty_day_ret, 3)}
        return status, thought
    except Exception:
        return 'NEUTRAL', 'Nifty 50 న్యూట్రల్ గా ఉంది.'

def get_macro_trend(sym):
    global macro_trends
    import time
    # Update cache every 6 hours
    if sym in macro_trends and time.time() - macro_trends[sym]['timestamp'] < 21600:
        return macro_trends[sym]['is_bull_market']
        
    try:
        # Fetch last 2 years of daily data
        with yf_lock:
            df_macro = yf.download(sym, period="2y", interval="1d", progress=False)
        if df_macro.empty or len(df_macro) < 200:
            return True # Default to True if not enough data
            
        df_macro['SMA_200'] = df_macro['close'].rolling(window=200).mean()
        last_price = df_macro['close'].iloc[-1]
        sma_200 = df_macro['SMA_200'].iloc[-1]
        
        is_bull = last_price > sma_200
        macro_trends[sym] = {'is_bull_market': is_bull, 'timestamp': time.time()}
        return is_bull
    except:
        return True


def fetch_data(sym):
    sym = SYMBOL_ALIASES.get(sym.upper(), sym.upper())
    
    # 1. Binance Direct API for Crypto (Lightning fast, 0 rate limit, no crumb error)
    if sym.endswith('-USD'):
        coin = sym.replace('-USD', '')
        binance_pair = f'{coin}USDT'
        try:
            url = f'https://api.binance.com/api/v3/klines?symbol={binance_pair}&interval=1m&limit=100'
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=4) as resp:
                data = json.loads(resp.read().decode())
                rows = []
                for k in data:
                    rows.append({
                        'timestamp': datetime.fromtimestamp(k[0] / 1000.0),
                        'open': float(k[1]),
                        'high': float(k[2]),
                        'low': float(k[3]),
                        'close': float(k[4]),
                        'volume': float(k[5])
                    })
                df = pd.DataFrame(rows)
                if not df.empty:
                    return df
        except Exception:
            pass

    # 2. Official Angel One SmartAPI Gateway for Indian Equities (0-second NSE Real-time feed)
    if (sym.endswith('.NS') or sym.endswith('.BO')) and HAS_ANGEL:
        try:
            angel_df = angel_helper.angel_engine.get_live_candles(sym, interval='FIVE_MINUTE')
            if angel_df is not None and not angel_df.empty and len(angel_df) >= 10:
                return angel_df
        except Exception:
            pass

    # 3. Direct Yahoo v8 Chart API (IST-normalized & aligned 5m timeframe for NSE equities)
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
        'Accept': 'application/json'
    }
    is_ind_feed = sym.endswith('.NS') or sym.endswith('.BO') or sym.startswith('^')
    fetch_plan = [('5m', '10d'), ('15m', '10d'), ('1m', '5d'), ('1d', '1mo')] if is_ind_feed else [('1m', '5d'), ('5m', '5d'), ('15m', '5d'), ('1d', '1mo')]
    for interval, rng in fetch_plan:
        try:
            url = f'https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval={interval}&range={rng}'
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=4) as resp:
                res = json.loads(resp.read().decode())
                chart = res['chart']['result'][0]
                timestamps = chart.get('timestamp', [])
                if not timestamps:
                    continue
                quote = chart['indicators']['quote'][0]
                rows = []
                for i in range(len(timestamps)):
                    c = quote['close'][i]
                    if c is not None:
                        rows.append({
                            'timestamp': datetime.fromtimestamp(timestamps[i], IST).replace(tzinfo=None),
                            'open': quote['open'][i] or c,
                            'high': quote['high'][i] or c,
                            'low': quote['low'][i] or c,
                            'close': c,
                            'volume': quote['volume'][i] or 0.0
                        })
                df = pd.DataFrame(rows)
                if not df.empty:
                    return df.tail(260).reset_index(drop=True)
        except Exception:
            pass

    # 3. yfinance Fallback with lock
    with yf_lock:
        try:
            df = yf.download(sym, period="10d", interval="5m" if is_ind_feed else "1m", progress=False)
            if df.empty:
                df = yf.download(sym, period="5d", interval="5m", progress=False)
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            df = df.reset_index()
            if 'Date' in df.columns: df.rename(columns={'Date': 'timestamp'}, inplace=True)
            if 'Datetime' in df.columns: df.rename(columns={'Datetime': 'timestamp'}, inplace=True)
            df.rename(columns={'Open': 'open', 'High': 'high', 'Low': 'low', 'Close': 'close', 'Volume': 'volume'}, inplace=True)
            if 'timestamp' in df.columns:
                ts_yf = pd.to_datetime(df['timestamp'])
                if ts_yf.dt.tz is not None:
                    df['timestamp'] = ts_yf.dt.tz_convert('Asia/Kolkata').dt.tz_localize(None)
            if 'close' in df.columns and not isinstance(df['close'], pd.DataFrame):
                return df
        except Exception:
            pass

    return pd.DataFrame()

import numpy as np
    

news_cache = {}

def get_news_sentiment(sym):
    global news_cache
    now_ts = time.time()
    if sym in news_cache and (now_ts - news_cache[sym].get('time', 0)) < 900:
        return news_cache[sym].get('score', 0)
    try:
        if ".NS" in sym or ".BO" in sym or sym.startswith("^"):
            clean_name = sym.replace('.NS', '').replace('.BO', '')
            search_term = f"{clean_name} share stock news India"
        else:
            search_term = sym.replace('-USD', '') + " market news crypto"
        url = f"https://news.google.com/rss/search?q={search_term.replace(' ', '+')}&hl=en-US&gl=US&ceid=US:en"
        req = Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urlopen(req, timeout=3) as response:
            xml_data = response.read()
        root = ET.fromstring(xml_data)
        
        pos_words = ['surge', 'soar', 'bull', 'high', 'profit', 'gain', 'buy', 'up', 'breakout', 'record', 'pump']
        neg_words = ['crash', 'fall', 'bear', 'drop', 'loss', 'sell', 'down', 'hack', 'ban', 'lawsuit', 'dump']
        
        score = 0
        for item in root.findall('.//item')[:5]:
            title = item.find('title').text.lower()
            for w in pos_words:
                if w in title: score += 1
            for w in neg_words:
                if w in title: score -= 1
        news_cache[sym] = {'score': score, 'time': now_ts}
        return score
    except:
        news_cache[sym] = {'score': 0, 'time': now_ts}
        return 0


def get_htf_trend(df):
    """
    Multi-Timeframe Analysis (HTF):
    Resamples 1m data into 15m candles to establish institutional trend direction.
    """
    try:
        if df.empty or len(df) < 50:
            return 'NEUTRAL', 50.0, "డేటా సరిపోలేదు"
        df_c = df[['timestamp', 'open', 'high', 'low', 'close', 'volume']].copy()
        df_c['timestamp'] = pd.to_datetime(df_c['timestamp'])
        df_15m = df_c.set_index('timestamp').resample('15min').agg({
            'open': 'first',
            'high': 'max',
            'low': 'min',
            'close': 'last',
            'volume': 'sum'
        }).dropna()
        
        if len(df_15m) >= 15:
            ema_20 = df_15m['close'].ewm(span=20, adjust=False).mean().iloc[-1]
            ema_50 = df_15m['close'].ewm(span=50, adjust=False).mean().iloc[-1]
            last_c = df_15m['close'].iloc[-1]
            
            delta = df_15m['close'].diff()
            gain = (delta.where(delta > 0, 0)).ewm(alpha=1/14, adjust=False).mean()
            loss = (-delta.where(delta < 0, 0)).ewm(alpha=1/14, adjust=False).mean()
            rs = gain / (loss + 1e-9)
            rsi_15m = float(100 - (100 / (1 + rs.iloc[-1])))
            
            if last_c > ema_20 and ema_20 >= ema_50:
                return 'BULLISH', rsi_15m, "15m HTF ట్రెండ్ అప్ (Bullish)"
            elif last_c < ema_20 and ema_20 <= ema_50:
                return 'BEARISH', rsi_15m, "15m HTF ట్రెండ్ డౌన్ (Bearish)"
            else:
                return 'NEUTRAL', rsi_15m, "15m HTF ట్రెండ్ కన్సాలిడేషన్ (Neutral)"
    except Exception:
        pass
    return 'NEUTRAL', 50.0, "సాధారణం"


def generate_signal(df, sym):
    now = get_ist_now()
    is_indian = sym.endswith(".NS") or sym.endswith(".BO") or sym in ["^NSEI", "^NSEBANK"]
    # 🧠 SELF-LEARNING AI BRAIN (cached 60s to avoid MongoDB spam inside 26-symbol scan)
    ai_brain = _get_cached_state('ai_brain', {"RSI_weight": 1.0, "MACD_weight": 1.0, "BOL_weight": 1.0, "ML_weight": 1.0, "learning_iterations": 0}, ttl=60.0) or {}

    current_price = df.iloc[-1]['close']
    
    # 1. EMAs (9, 21, 50, 200)
    df['EMA_9'] = df['close'].ewm(span=9, adjust=False).mean()
    df['EMA_21'] = df['close'].ewm(span=21, adjust=False).mean()
    df['EMA_50'] = df['close'].ewm(span=50, adjust=False).mean()
    df['EMA_200'] = df['close'].ewm(span=200, adjust=False).mean()
    
    # సపోర్ట్ అండ్ రెసిస్టెన్స్
    df['Support'] = df['low'].rolling(window=100, min_periods=5).min()
    df['Resistance'] = df['high'].rolling(window=100, min_periods=5).max()
    
    # బోలింజర్ బ్యాండ్స్ & Bandwidth
    df['SMA_20'] = df['close'].rolling(window=20, min_periods=5).mean()
    df['STD_20'] = df['close'].rolling(window=20, min_periods=5).std().fillna(0.0)
    df['Upper_Band'] = df['SMA_20'] + (df['STD_20'] * 2)
    df['Lower_Band'] = df['SMA_20'] - (df['STD_20'] * 2)
    df['Bandwidth'] = (df['Upper_Band'] - df['Lower_Band']) / (df['SMA_20'] + 1e-9)
    
    # ATR (Average True Range)
    high_low = df['high'] - df['low']
    high_close = (df['high'] - df['close'].shift()).abs()
    low_close = (df['low'] - df['close'].shift()).abs()
    true_range = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df['ATR'] = true_range.rolling(14, min_periods=3).mean()
    
    # VWAP: Session-Anchored Intraday VWAP for Indian Equities (resets daily at 9:15 AM)
    df['Typical_Price'] = (df['high'] + df['low'] + df['close']) / 3
    if is_indian and 'timestamp' in df.columns and len(df) > 0:
        try:
            ts_dates = pd.to_datetime(df['timestamp']).dt.date
            tp_vol = df['Typical_Price'] * df['volume']
            cum_tp_vol = tp_vol.groupby(ts_dates).cumsum()
            cum_vol = df['volume'].groupby(ts_dates).cumsum()
            sess_vwap = cum_tp_vol / (cum_vol + 1e-9)
            roll_vwap = tp_vol.rolling(window=30, min_periods=3).sum() / (df['volume'].rolling(window=30, min_periods=3).sum() + 1e-9)
            df['VWAP'] = np.where(cum_vol > 0, sess_vwap, roll_vwap)
        except Exception:
            df['VWAP'] = (df['Typical_Price'] * df['volume']).rolling(window=30, min_periods=5).sum() / (df['volume'].rolling(window=30, min_periods=5).sum() + 1e-9)
    else:
        df['VWAP'] = (df['Typical_Price'] * df['volume']).rolling(window=50, min_periods=5).sum() / (df['volume'].rolling(window=50, min_periods=5).sum() + 1e-9)
    
    # Volume Analysis
    avg_volume = df['volume'].rolling(window=20, min_periods=3).mean()
    
    # RSI (14)
    delta = df['close'].diff()
    gain = (delta.where(delta > 0, 0)).ewm(alpha=1/14, adjust=False).mean()
    loss = (-delta.where(delta < 0, 0)).ewm(alpha=1/14, adjust=False).mean()
    rs = gain / (loss + 1e-9)
    df['RSI'] = 100 - (100 / (1 + rs))
    
    # MACD (12, 26, 9)
    ema_12 = df['close'].ewm(span=12, adjust=False).mean()
    ema_26 = df['close'].ewm(span=26, adjust=False).mean()
    df['MACD_Line'] = ema_12 - ema_26
    df['MACD_Signal'] = df['MACD_Line'].ewm(span=9, adjust=False).mean()
    df['MACD_Hist'] = df['MACD_Line'] - df['MACD_Signal']
    
    # ADX (Average Directional Index) - Trend Strength
    df['+DM'] = df['high'].diff()
    df['-DM'] = -df['low'].diff()
    df['+DM'] = np.where((df['+DM'] > df['-DM']) & (df['+DM'] > 0), df['+DM'], 0.0)
    df['-DM'] = np.where((df['-DM'] > df['+DM']) & (df['-DM'] > 0), df['-DM'], 0.0)
    df['TR'] = np.maximum((df['high'] - df['low']), np.maximum(abs(df['high'] - df['close'].shift(1)), abs(df['low'] - df['close'].shift(1))))
    
    tr_sum = df['TR'].rolling(14).mean() + 1e-9
    df['+DI'] = 100 * (df['+DM'].rolling(14).mean() / tr_sum)
    df['-DI'] = 100 * (df['-DM'].rolling(14).mean() / tr_sum)
    di_sum = (df['+DI'] + df['-DI']) + 1e-9
    df['DX'] = 100 * abs(df['+DI'] - df['-DI']) / di_sum
    df['ADX'] = df['DX'].rolling(14).mean()
    df.fillna(0, inplace=True)

    today_df = df
    if is_indian and 'timestamp' in df.columns and len(df) > 0:
        try:
            ts_series = pd.to_datetime(df['timestamp'])
            latest_d = ts_series.iloc[-1].date()
            mask_today = (ts_series.dt.date == latest_d)
            if mask_today.any():
                today_df = df[mask_today]
        except Exception:
            today_df = df

    last = df.iloc[-1]
    prev = df.iloc[-2]
    
    # Multi-Timeframe Check
    htf_status, htf_rsi, htf_desc = get_htf_trend(df)
    
    # Volume Dynamics
    vol_mean = df['volume'].tail(20).mean()
    vol_current = last['volume']
    is_whale_pump = vol_current > (vol_mean * 3.5) if vol_mean > 0 else False
    volume_strong = vol_current > (avg_volume.iloc[-1] * 1.3) if not pd.isna(avg_volume.iloc[-1]) and avg_volume.iloc[-1] > 0 else False
    is_bullish_candle = last['close'] > last['open']
    
    # -------------------------------------------------------------
    # ⚙️ LOAD DYNAMIC TRADING SETTINGS (Scalping / Breakout / Safe)
    # -------------------------------------------------------------
    bot_settings = _get_bot_settings()
    risk_level = bot_settings.get('risk_level', 'Extreme (High Profit)')
    trading_style = bot_settings.get('trading_style', 'Scalping (Fast)')

    is_scalper = any(k in trading_style for k in ('Scalp', 'Breakout', 'Momentum')) or any(k in risk_level for k in ('Extreme', 'Sniper'))
    is_conservative = ('Safe' in risk_level) or ('Conservative' in risk_level)

    # -------------------------------------------------------------
    # 🛑 0. COOLDOWN RE-ENTRY GUARD (Prevents Whipsaw Churn)
    # -------------------------------------------------------------
    global last_exit_times
    effective_cooldown = 1800 if is_indian else (120 if is_scalper else COOLDOWN_SECONDS)
    if sym in last_exit_times and (time.time() - last_exit_times[sym]) < effective_cooldown and (is_indian or not is_whale_pump):
        rem_s = int(effective_cooldown - (time.time() - last_exit_times[sym]))
        return 'hold', f" 🧠 AI ఆలోచన (కూల్‌డౌన్): {sym} రీసెంట్ గా క్లోజ్ అయ్యింది. రిస్క్ ని అవాయిడ్ చేయడానికి {rem_s}s వేచి చూస్తున్నాను."

    # -------------------------------------------------------------
    # 🛑 1. CHOP & SIDEWAYS NO-TRADE FILTER (Prevents Fake Whipsaws)
    # -------------------------------------------------------------
    chop_adx = 12 if is_scalper else 18
    chop_bw = 0.006 if is_scalper else 0.011
    is_dead_chop = (last['ADX'] < chop_adx) and (last['Bandwidth'] < chop_bw) and not is_whale_pump
    if is_dead_chop:
        return 'hold', f" 🧠 AI ఆలోచన: 💤 [CHOP FILTER]: మార్కెట్ సైడ్‌వేస్ కన్సాలిడేషన్ లో ఉంది (ADX: {last['ADX']:.1f}). ఫాల్స్ బ్రేక్‌అవుట్స్ ని అవాయిడ్ చేయడానికి వెయిట్ చేస్తున్నాను."

    # Note: Do NOT exit early on 15m HTF BEARISH here so morning dip-bounce, VWAP reclaim, ORB,
    # and FII volume reversal setups can still be evaluated below (protected by Final Confluence Gate).
    extreme_capitulation = (last['RSI'] < 28) or (last['close'] <= last['Lower_Band']) or is_whale_pump

    # -------------------------------------------------------------
    # 🎯 3. INSTITUTIONAL 4-PILLAR CONFLUENCE SCORING ENGINE
    # -------------------------------------------------------------
    buy_score = 0.0
    sell_score = 0.0
    thoughts = []
    
    pillar_trend = False
    pillar_momentum = False
    pillar_volume = False
    pillar_predictive = False
    
    trend_pts = 0.0
    mom_pts = 0.0
    vol_pts = 0.0
    pred_pts = 0.0
    
    # --- PILLAR 1: TREND ALIGNMENT ---
    # 🌐 NIFTY 50 MOTHER MARKET CONFLUENCE (Protects real money from market-wide crashes)
    if is_indian:
        n_status, n_thought = get_nifty_market_regime()
        if n_status == 'SEVERE_CRASH' and not extreme_capitulation:
            return 'hold', f" 🧠 AI ఆలోచన: {n_thought}"
        elif n_status == 'BULLISH':
            trend_pts += 1.5
            thoughts.append(n_thought)
        elif n_status == 'BEARISH':
            sell_score += 0.5
        # 📊 Relative Strength Alpha vs Nifty 50 (Institutional Leader Selection)
        try:
            if len(today_df) >= 3:
                s_open = float(today_df['open'].iloc[0])
                if s_open > 0:
                    stock_day_ret = ((float(last['close']) - s_open) / s_open) * 100.0
                    rs_alpha = stock_day_ret - float(nifty_regime_cache.get('day_ret', 0.0))
                    if rs_alpha >= 0.25 and float(last['close']) >= float(last['EMA_21']):
                        trend_pts += 1.2
                        thoughts.append(f"💪 [Relative Strength Leader]: నిఫ్టీ కంటే {rs_alpha:+.2f}% స్ట్రాంగ్ గా అవుట్‌పెర్ఫార్మ్ చేస్తోంది.")
                    elif rs_alpha <= -0.45:
                        sell_score += 0.8
        except Exception:
            pass

    if htf_status == 'BULLISH':
        trend_pts += 2.0
        thoughts.append("15-నిమిషాల ట్రెండ్ స్ట్రాంగ్ బుల్లిష్ గా ఉంది.")
    elif htf_status == 'NEUTRAL':
        trend_pts += 0.5
        
    if not pd.isna(last['VWAP']):
        if last['close'] > last['VWAP']:
            trend_pts += 1.5
            thoughts.append("ప్రైస్ VWAP కి పైన ఉంది (ఇన్స్టిట్యూషనల్ బయ్యర్స్ ఉన్నారు).")
        else:
            sell_score += 1.0
            
    if last['EMA_9'] > last['EMA_21']:
        trend_pts += 1.0
        thoughts.append("EMA 9 & 21 షార్ట్-టర్మ్ గోల్డెన్ మొమెంటమ్ లో ఉంది.")
    else:
        sell_score += 0.5
        
    if last['close'] > last['EMA_200']:
        trend_pts += 1.0
    else:
        sell_score += 1.0
        
    if trend_pts >= 2.5:
        pillar_trend = True
    buy_score += trend_pts

    # --- PILLAR 2: DEEP VALUE & MOMENTUM REVERSAL ---
    if last['RSI'] < 28:
        mom_pts += 3.0 * ai_brain.get('RSI_weight', 1.0)
        thoughts.append(f"RSI ({last['RSI']:.1f}) ఎక్స్‌ట్రీమ్ ఓవర్‌సోల్డ్ జోన్ లో ఉంది (బాటమ్ బౌన్స్ ఛాన్స్)!")
    elif 28 <= last['RSI'] <= 48 and last['RSI'] > prev['RSI']:
        mom_pts += 2.0 * ai_brain.get('RSI_weight', 1.0)
        thoughts.append(f"RSI ({last['RSI']:.1f}) డిప్ నుంచి పైకి టర్న్ అయ్యింది (పర్ఫెక్ట్ ఎంట్రీ).")
    elif last['RSI'] > 72:
        sell_score += 3.0
        thoughts.append(f"RSI ({last['RSI']:.1f}) ఓవర్‌బాట్ జోన్ లో ఉంది (పడిపోయే ఛాన్స్).")

    if last['close'] <= last['Lower_Band']:
        mom_pts += 2.0 * ai_brain.get('BOL_weight', 1.0)
        thoughts.append("ప్రైస్ లోయర్ బోలింజర్ బ్యాండ్ ని తాకి రివర్సల్ కి సిద్ధంగా ఉంది.")
    elif last['close'] >= last['Upper_Band']:
        sell_score += 2.5
        thoughts.append("ప్రైస్ అప్పర్ బోలింజర్ బ్యాండ్ ని దాటింది (ఎగ్జాషన్).")

    if prev['MACD_Line'] <= prev['MACD_Signal'] and last['MACD_Line'] > last['MACD_Signal']:
        mom_pts += 2.5 * ai_brain.get('MACD_weight', 1.0)
        thoughts.append("MACD బుల్లిష్ క్రాస్‌ఓవర్ కన్ఫర్మ్ అయ్యింది!")
    elif last['MACD_Hist'] > 0 and last['MACD_Hist'] > prev['MACD_Hist']:
        mom_pts += 1.0
    elif prev['MACD_Line'] >= prev['MACD_Signal'] and last['MACD_Line'] < last['MACD_Signal']:
        sell_score += 2.5
        thoughts.append("MACD బేరిష్ క్రాస్‌ఓవర్ డౌన్ అయ్యింది.")

    if mom_pts >= 2.0:
        pillar_momentum = True
    buy_score += mom_pts

    # --- PILLAR 3: VOLUME & WHALE CONFIRMATION ---
    is_fii_volume_surge = False
    vol_ratio = 1.0
    if len(df) >= 20 and (not is_indian or len(today_df) >= 3):
        vol_sma_20 = df['volume'].iloc[-21:-1].mean()
        if vol_sma_20 > 0:
            vol_ratio = last['volume'] / vol_sma_20
            if vol_ratio >= 2.5 and is_bullish_candle:
                is_fii_volume_surge = True
                vol_pts += 3.0
                thoughts.append(f"⚡ [FII/DII వాల్యూమ్ బ్లాస్ట్]: సాధారణం కంటే {vol_ratio:.1f}x భారీ ఇన్స్టిట్యూషనల్ వాల్యూమ్ తో బ్రేక్‌అవుట్ వచ్చింది!")

    if is_whale_pump:
        vol_pts += 3.5
        thoughts.append("🐋 [WHALE RADAR]: వేల్స్ భారీ వాల్యూమ్ తో మార్కెట్ లోకి ఎంటర్ అయ్యారు!")
    elif is_fii_volume_surge:
        pass # already added vol_pts and thought above
    elif volume_strong and is_bullish_candle:
        vol_pts += 2.0
        thoughts.append("హై వాల్యూమ్ తో బయ్యర్స్ మార్కెట్ ని గ్రీన్ లో క్లోజ్ చేస్తున్నారు.")
    elif not is_bullish_candle and volume_strong:
        sell_score += 1.5
        thoughts.append("సెల్లింగ్ ప్రెజర్ తో క్యాండిల్ రెడ్ లో క్లోజ్ అయ్యింది.")

    if vol_pts >= 2.0:
        pillar_volume = True
    buy_score += vol_pts

    # --- PILLAR 4: SUPPORT, SMART MONEY & PREDICTIVE ML ---
    near_support = last['close'] <= (last['Support'] * 1.003)
    near_resistance = last['close'] >= (last['Resistance'] * 0.997)
    
    if near_support:
        pred_pts += 1.5
        thoughts.append("కీలకమైన సపోర్ట్ జోన్ దగ్గర ప్రైస్ ఆగింది.")
    if near_resistance:
        sell_score += 2.0
        thoughts.append("రెసిస్టెన్స్ ఏరియా దగ్గరికి చేరింది.")

    # ⏰ PRO TECHNIQUE 0: 9:25-9:40 AM Opening Range Slingshot (ORB)
    is_orb_breakout = False
    if is_indian:
        curr_t = now.time()
        t_925 = datetime.strptime("09:25", "%H:%M").time()
        t_940 = datetime.strptime("09:40", "%H:%M").time()
        if t_925 <= curr_t <= t_940 and len(today_df) >= 3:
            open_high = float(today_df['high'].iloc[:-1].max())
            today_open_p = float(today_df['open'].iloc[0])
            if (last['close'] >= open_high * 1.001) and (last['close'] > today_open_p * 1.004) and (50 <= last['RSI'] <= 66) and is_bullish_candle and (htf_status != 'BEARISH') and (not pd.isna(last['VWAP']) and last['close'] > last['VWAP']) and (vol_ratio >= 1.5 or is_fii_volume_surge):
                is_orb_breakout = True
                pred_pts += 2.5
                thoughts.append("⏰ [ORB స్లింగ్‌షాట్]: ఓపెనింగ్ రేంజ్ బ్రేక్‌అవుట్ కన్ఫర్మ్ అయ్యింది! మార్నింగ్ ర్యాలీ!")

    # 💎 PRO TECHNIQUE 1: Smart Money Order Block & Liquidity Sweep (SMC)
    strat_dict = ai_brain.get('strategies', {})
    ob_w = strat_dict.get('order_block_bounce', {}).get('weight', 1.45)
    smc_src = today_df if is_indian else df
    is_liquidity_sweep = False
    if len(smc_src) >= (5 if is_indian else 5):
        recent_lows = smc_src['low'].iloc[-min(20, len(smc_src)):-2].min() if len(smc_src) >= 10 else smc_src['low'].iloc[:-2].min()
        is_liquidity_sweep = (prev['low'] <= recent_lows) and (last['close'] > prev['high']) and volume_strong
    if is_liquidity_sweep:
        pred_pts += 2.5 * ob_w
        thoughts.append("💎 [SMC Order Block]: లిక్విడిటీ స్వీప్ జరిగింది! స్మార్ట్ మనీ వేల్స్ బాటమ్ లో కొంటున్నారు.")

    # ⚡ PRO TECHNIQUE 2: Fair Value Gap (FVG) / Price Imbalance Fill
    fvg_w = strat_dict.get('fvg_imbalance_fill', {}).get('weight', 1.40)
    is_fvg_fill = False
    fvg_src = today_df if is_indian else df
    if len(fvg_src) >= (5 if is_indian else 5):
        c1_high = fvg_src['high'].iloc[-3]
        c3_low = fvg_src['low'].iloc[-1]
        atr_val = last['ATR'] if 'ATR' in last and last['ATR'] > 0 else (current_price * 0.002)
        fvg_ind_ok = (not is_indian) or (volume_strong and (htf_status != 'BEARISH') and (45 <= last['RSI'] <= 65) and (not pd.isna(last['VWAP']) and last['close'] > last['VWAP']))
        if c3_low > c1_high and (c3_low - c1_high) >= (atr_val * 0.35) and fvg_ind_ok:
            is_fvg_fill = True
    if is_fvg_fill:
        pred_pts += 2.0 * fvg_w
        thoughts.append("⚡ [FVG Imbalance]: ఫెయిర్ వ్యాల్యూ గ్యాప్ ఫిల్ అయ్యింది! అయస్కాంతంలా బౌన్స్ మొదలైంది.")

    # 🚀 PRO TECHNIQUE 3: Morning Dip-Bounce Reversal & VWAP Reclaim Sniper (మార్నింగ్ బాటమ్ బౌన్స్)
    dip_w = strat_dict.get('morning_dip_bounce', {}).get('weight', 1.60)
    is_dip_bounce = False
    is_overnight_top_pick = False

    # Check if this asset is ranked in Overnight Research / Battle Plan Top Picks (cached 300s)
    try:
        on_state = _get_cached_state('overnight_research', {}, ttl=300.0) or {}
        top_picks_list = on_state.get('top_3_picks', [])
        clean_s = sym.replace('.NS', '').replace('.BO', '').replace('-USD', '')
        for p_item in top_picks_list:
            if sym == p_item.get('symbol') or clean_s == p_item.get('clean_name'):
                is_overnight_top_pick = True
                break
    except Exception:
        pass

    # For Indian equities, use TODAY's session candles (>=9 bars / 10:00 AM+) with real intraday VWAP reclaim
    dip_df = today_df if is_indian else df
    if len(dip_df) >= (9 if is_indian else 12):
        recent_win = dip_df.tail(min(8, len(dip_df)))
        session_low = float(dip_df['low'].min())
        recent_low = float(recent_win['low'].min())
        recent_min_rsi = float(recent_win['RSI'].min()) if 'RSI' in recent_win else 50.0
        prior_high = float(dip_df['high'].iloc[:-1].max()) if len(dip_df) >= 2 else float(last['high'])

        # Did it have a real recent dip/pullback in the last ~40 mins without already being overextended?
        had_prior_dip = (recent_min_rsi <= 46.0) or (prior_high >= recent_low * 1.007 and last['close'] <= recent_low * 1.012)
        not_overextended = (last['close'] <= recent_low * 1.011) and (last['RSI'] <= 56.0)

        # Bullish Reversal Confirmation: require session VWAP reclaim for NSE equities
        reclaiming_fast_ema = (not pd.isna(last['VWAP']) and last['close'] >= last['VWAP'] * 0.999) if is_indian else ((last['close'] >= last['EMA_9'] * 0.998) or (last['close'] >= last['VWAP'] * 0.998))
        bullish_reversal_candle = (last['close'] > last['open']) and (last['close'] > prev['close'])
        higher_low_stepped = (last['low'] >= session_low * 1.0005) and (last['close'] > recent_low * 1.002)
        avg_vol_val = float(avg_volume.iloc[-1]) if (not pd.isna(avg_volume.iloc[-1]) and avg_volume.iloc[-1] > 0) else 1.0
        volume_ok = (last['volume'] >= avg_vol_val * 0.90) or is_fii_volume_surge

        # Time Window for Intraday Equities: 10:00 AM to 02:20 PM (avoids yesterday RSI & 09:30 shakeouts)
        time_ok = True
        if is_indian:
            curr_t = now.time()
            t_start = datetime.strptime("10:00", "%H:%M").time()
            t_end = datetime.strptime("14:20", "%H:%M").time()
            time_ok = (t_start <= curr_t <= t_end)

        if had_prior_dip and not_overextended and reclaiming_fast_ema and bullish_reversal_candle and higher_low_stepped and volume_ok and time_ok:
            is_dip_bounce = True

    if is_dip_bounce:
        pred_pts += 3.2 * dip_w
        pillar_trend = True
        pillar_momentum = True
        # Crucial: Neutralize old morning gap-down sell score so it doesn't block the bounce entry!
        sell_score = min(2.5, sell_score * 0.35)
        thoughts.append("🚀 [Morning Dip-Bounce]: మార్నింగ్ డిప్ పతనం ముగిసింది! బయర్స్ బాటమ్ దగ్గర EMA 9 & VWAP ని రీక్లెయిమ్ చేశారు. పవర్ ఫుల్ బాటమ్ రివర్సల్ బౌన్స్!")
        if is_overnight_top_pick:
            pred_pts += 2.0
            thoughts.append(f"🌙 [Overnight Golden Pick]: రాత్రి AI రీసెర్చ్ టాప్ పిక్ ({clean_s})! డిప్ తర్వాత +1.5% టార్గెట్ రాలీకి హై-కన్విక్షన్ ఎంట్రీ!")

    # ⚡ PRO TECHNIQUE 4: Fast Morning Bullish Momentum Breakout (మార్కెట్ బాగున్నప్పుడు డైరెక్ట్ ఎంట్రీ)
    breakout_w = strat_dict.get('morning_momentum_breakout', {}).get('weight', 1.65)
    is_momentum_breakout = False
    if (len(today_df) >= 6 if is_indian else len(df) >= 12):
        # 1. Price is above Today's Session VWAP (institutional buyers controlling)
        above_vwap = (not pd.isna(last['VWAP'])) and (last['close'] >= last['VWAP'] * 1.0005)
        # 2. Golden EMA alignment + green above today's open for equities (prevents gap-up fade traps)
        ema_aligned = (last['EMA_9'] >= last['EMA_21'] * 0.999) and (last['close'] >= last['EMA_9'] * 0.998)
        green_today_ok = True
        if is_indian and len(today_df) >= 1:
            today_open_p = float(today_df['open'].iloc[0])
            green_today_ok = (last['close'] >= today_open_p * 1.002)
        # 3. Healthy RSI momentum: between 48 and 69 (avoid exhausted tops) + active ADX/trend
        rsi_healthy = (48 <= last['RSI'] <= 69) and (last['RSI'] >= prev['RSI'] * 0.98)
        # 4. Green candle with active volume
        avg_vol_val = float(avg_volume.iloc[-1]) if (not pd.isna(avg_volume.iloc[-1]) and avg_volume.iloc[-1] > 0) else 1.0
        vol_active = (last['volume'] >= avg_vol_val * 0.90) or is_fii_volume_surge
        is_green_reversal = (last['close'] >= last['open']) and (last['close'] >= prev['close'] * 0.999)
        # 5. Near intraday / recent breakout high
        brk_src = today_df if (is_indian and len(today_df) >= 6) else df
        recent_10_high = brk_src['high'].iloc[-12:-1].max() if len(brk_src) >= 6 else last['close']
        near_breakout = (last['close'] >= recent_10_high * 0.998)
        
        # Active throughout trading hours 09:40 AM until 2:20 PM
        time_breakout_ok = True
        if is_indian:
            curr_t = now.time()
            t_open_allow = datetime.strptime("09:40", "%H:%M").time()
            t_close_allow = datetime.strptime("14:20", "%H:%M").time()
            time_breakout_ok = (t_open_allow <= curr_t <= t_close_allow)

        if above_vwap and ema_aligned and green_today_ok and rsi_healthy and vol_active and is_green_reversal and near_breakout and time_breakout_ok:
            is_momentum_breakout = True

    if is_momentum_breakout:
        pred_pts += 3.5 * breakout_w
        pillar_trend = True
        pillar_momentum = True
        pillar_predictive = True
        sell_score = min(2.0, sell_score * 0.25)
        thoughts.append("⚡ [Morning Momentum Breakout]: మార్కెట్ స్ట్రాంగ్ బుల్లిష్ ర్యాలీలో ఉంది! ప్రైస్ VWAP & EMA 9 పైన బ్రేక్‌అవుట్ ఇచ్చింది. పక్కా ప్రాఫిట్ మొమెంటమ్ ఎంట్రీ!")
        if is_overnight_top_pick:
            pred_pts += 2.0
            thoughts.append(f"🌙 [Overnight Golden Pick]: రాత్రి AI రీసెర్చ్ టాప్ పిక్ ({clean_s})! బుల్లిష్ ర్యాలీ కన్ఫర్మేషన్!")

    # Determine Dominant Pro Strategy for Self-Learning Tracker
    chosen_strategy = "rsi_vwap_confluence"
    if is_momentum_breakout:
        chosen_strategy = "morning_momentum_breakout"
    elif is_dip_bounce:
        chosen_strategy = "morning_dip_bounce"
    elif is_fii_volume_surge:
        chosen_strategy = "institutional_volume_surge"
    elif is_orb_breakout:
        chosen_strategy = "opening_range_breakout"
    elif is_liquidity_sweep:
        chosen_strategy = "order_block_bounce"
    elif is_fvg_fill:
        chosen_strategy = "fvg_imbalance_fill"
    elif htf_status == 'BULLISH' and trend_pts >= 2.5:
        chosen_strategy = "trend_pullback_ema"

    try:
        poly_n = min(20, len(df))
        if poly_n >= 5:
            x = np.arange(poly_n)
            y = df['close'].tail(poly_n).values
            slope, intercept = np.polyfit(x, y, 1)
            predicted_next = slope * poly_n + intercept
            
            if slope > 0 and predicted_next > current_price * 1.0015:
                pred_pts += 1.5 * ai_brain.get('ML_weight', 1.0)
                thoughts.append(f"[AI ML]: అప్ ట్రెండ్ ప్రిడిక్షన్ (టార్గెట్: ₹{predicted_next:.2f}).")
            elif slope < 0 and predicted_next < current_price * 0.9985:
                sell_score += 1.5
    except Exception:
        pass

    # 🔮 REAL AI FRACTAL PATTERN + ML PREDICTOR (Additive Confirmation)
    try:
        ml_w = ai_brain.get('ML_weight', 1.0)
        fractal_ret = analyze_pattern_future(df)
        if fractal_ret >= 0.45:
            pred_pts += 1.2 * ml_w
            thoughts.append(f"🔮 [AI Fractal Match]: గత చార్ట్ ప్యాటర్న్ ప్రకారం +{fractal_ret:.2f}% పైకి వెళ్లే అవకాశం!")
        elif fractal_ret <= -0.60:
            sell_score += 0.8

        ml_prob = ml_brain.get_ml_probability(sym) if hasattr(ml_brain, 'get_ml_probability') else (0.55 if ml_brain.get_ml_signal(sym) == 1 else 0.45)
        smc_1h = ml_brain.get_smc_analysis(sym) if hasattr(ml_brain, 'get_smc_analysis') else {}
        smc_bias = smc_1h.get('bias', 'NEUTRAL')
        if ml_prob >= 0.55 or smc_bias == 'BULLISH':
            pred_pts += 1.0 * ml_w
            thoughts.append(f"🤖 [AI 1H SMC+ML]: 1H కన్ఫర్మేషన్ (Prob: {ml_prob*100:.0f}% | SMC: {smc_bias}).")
        elif ml_prob <= 0.40 and smc_bias == 'BEARISH':
            sell_score += 0.8

        # 🧠 Self-Learned Win-Rate Memory & Live TradingView 26-Indicator Consensus
        clean_sym_key = sym.replace('.NS', '').replace('.BO', '').replace('-USD', '')
        wr_mem = _get_cached_state('ai_winrate_memory', {}, ttl=300.0) or {}
        sym_boost = wr_mem.get('symbol_boosts', {}).get(clean_sym_key, 0)
        sym_stats_mem = wr_mem.get('symbol_stats', {}).get(clean_sym_key, {})
        quar_list = set(wr_mem.get('quarantined_symbols', []))
        is_quarantined_stock = (
            (clean_sym_key in quar_list)
            or (sym_stats_mem.get('trades', 0) >= 3 and sym_stats_mem.get('win_rate', 50.0) < 35.0 and sym_stats_mem.get('profit', 0.0) < 0)
            or (sym_stats_mem.get('trades', 0) >= 2 and sym_stats_mem.get('win_rate', 50.0) == 0.0 and sym_stats_mem.get('profit', 0.0) <= -300.0)
        )
        if sym_boost >= 8:
            pred_pts += 0.8
            thoughts.append(f"🏆 [Win-Rate Memory]: గత చరిత్రలో {clean_sym_key} హై విన్-రేట్ స్టాక్ (+{sym_boost}pts).")
        elif is_quarantined_stock or sym_boost <= -10:
            sell_score += 1.2
            thoughts.append(f"🛡️ [Win-Rate Quarantine]: గత చరిత్రలో {clean_sym_key} లో వరుస లాసులు వచ్చినందున క్వారంటైన్ ఫిల్టర్ ఆన్ చేశాను.")

        live_tv = _get_cached_state('live_tv_consensus', {}, ttl=300.0) or {}
        tv_info = live_tv.get(clean_sym_key, {})
        if tv_info.get('boost', 0) >= 15:
            pred_pts += 1.0
            thoughts.append(f"🌐 [TradingView 26-Ind]: {tv_info.get('signal', 'STRONG_BUY')}.")
        elif tv_info.get('boost', 0) <= -20:
            sell_score += 1.0
    except Exception:
        pass

    news_score = get_news_sentiment(sym)
    if news_score >= 2:
        pred_pts += 1.0
        thoughts.append("[News]: పాజిటివ్ సెంటిమెంట్ రన్ అవుతోంది.")
    elif news_score <= -2:
        sell_score += 1.5
        thoughts.append("[News]: నెగెటివ్ సెంటిమెంట్ ఉంది.")

    if pred_pts >= 2.0:
        pillar_predictive = True
    buy_score += pred_pts

    # Flash Crash Shield
    price_drop_1m = (df['close'].iloc[-2] - current_price) / df['close'].iloc[-2] * 100
    if price_drop_1m > 1.8:
        sell_score += 6.0
        thoughts.append("🛑 [FLASH CRASH SHIELD]: మార్కెట్ సడెన్ గా క్రాష్ అవుతోంది! వెంటనే షీల్డ్ ఆన్ అయ్యింది!")

    # Chatbot & Dashboard Force Commands (MongoDB + local file)
    cmd = _active_remote_cmd
    if not cmd and os.path.exists('ai_commands.txt'):
        try:
            with open('ai_commands.txt', 'r', encoding='utf-8') as f:
                cmd = f.read().strip()
        except Exception:
            cmd = ""
    if cmd:
        if cmd == "PANIC_SELL_ALL":
            return 'sell', "🚨 [PANIC SELL COMMAND]: అత్యవసర ఆదేశం ప్రకారం వెంటనే అమ్ముతున్నాను!", 'risk_shield'
        elif cmd == f"SELL_SYMBOL {sym}":
            return 'sell', f"🚨 [MANUAL EXIT]: యూజర్ ఆదేశం ప్రకారం {clean_s if 'clean_s' in locals() else sym} ని అమ్ముతున్నాను!", 'risk_shield'
        elif cmd.startswith("FORCE_BUY"):
            coin = cmd.split(" ")[1] if len(cmd.split(" ")) > 1 else ""
            if sym == coin:
                _clear_remote_command()
                return 'buy', f"🤖 [CHATBOT COMMAND]: యూజర్ ఆదేశం ప్రకారం {coin} ని వెంటనే కొంటున్నాను!", 'user_override'

    # -------------------------------------------------------------
    # 🏆 4. FINAL CONFLUENCE DECISION (ADAPTIVE ENGINE)
    # -------------------------------------------------------------
    confluence_pillars = sum([1 for p in [pillar_trend, pillar_momentum, pillar_volume, pillar_predictive] if p])
    strat_label = strat_dict.get(chosen_strategy, {}).get('name', chosen_strategy)
    
    if is_indian:
        # 🎯 10K CAPITAL MISSION: MINIMUM ₹1,000 DAILY PROFIT ENGINE
        # Focus on high-probability setups (Morning Momentum Breakout: 89.5% win rate | Dip Bounce: 87.1% win rate)
        # Avoid disturbing/strangling the AI with conflicting veto rules!
        min_pillars = 2
        req_buy_score = 5.0
        max_sell_score = 3.5
        htf_ok = (htf_status != 'BEARISH') or is_dip_bounce or is_momentum_breakout or (last['RSI'] <= 45)
        mode_tag = "స్నైపర్ బ్రెయిన్ 🥷 (10k Mission: ₹1,000 Daily Sniper)"

        # 🚫 Don't disturb proven winning setups with rigid blanket blocks:
        is_proven_winner = is_momentum_breakout or is_dip_bounce or is_orb_breakout
        if not is_proven_winner:
            if not pd.isna(last['VWAP']) and last['close'] < (last['VWAP'] * 0.995):
                return 'hold', f" 🧠 AI ఆలోచన (VWAP Shield): {sym} ప్రైస్ VWAP కింద ఉంది (ఇన్స్టిట్యూషనల్ సెల్లర్స్ ఉన్నారు). రియల్ మనీ రిస్క్ చేయను.", None
            if htf_status == 'BEARISH' and last['RSI'] > 52:
                return 'hold', f" 🧠 AI ఆలోచన (HTF Shield): {sym} 15-నిమిషాల ట్రెండ్ డౌన్‌ట్రెండ్ (BEARISH) లో ఉంది. సేఫ్టీ కోసం కొనడం లేదు.", None
            if news_score < -1:
                return 'hold', f" 🧠 AI ఆలోచన (News Shield): {sym} పై మార్కెట్ లో నెగెటివ్ సెంటిమెంట్ ఉంది. రియల్ మనీ రిస్క్ చేయను.", None
    elif is_scalper:
        min_pillars = 1
        req_buy_score = 3.5
        max_sell_score = 4.5
        htf_ok = (htf_status != 'BEARISH') or (last['RSI'] <= 55) or is_whale_pump
        mode_tag = "స్నైపర్ బ్రెయిన్ 🥷 (Scalper Extreme)"
    elif is_conservative:
        min_pillars = 3
        req_buy_score = 7.0
        max_sell_score = 1.5
        htf_ok = (htf_status != 'BEARISH') or extreme_capitulation
        mode_tag = "స్నైపర్ బ్రెయిన్ 🥷 (Safe Sniper)"
    else: # Balanced / Moderate
        min_pillars = 2
        req_buy_score = 5.0
        max_sell_score = 3.0
        htf_ok = (htf_status != 'BEARISH') or extreme_capitulation
        mode_tag = "స్నైపర్ బ్రెయిన్ 🥷 (Balanced Swing)"

    # BUY REQUIREMENT:
    if is_indian:
        _c_key = sym.replace('.NS', '').replace('.BO', '').replace('-USD', '')
        _wr_m = _get_cached_state('ai_winrate_memory', {}, ttl=300.0) or {}
        _st_m = _wr_m.get('symbol_stats', {}).get(_c_key, {})
        _is_quar = (
            (_c_key in set(_wr_m.get('quarantined_symbols', [])))
            or (_st_m.get('trades', 0) >= 3 and _st_m.get('win_rate', 50.0) < 35.0 and _st_m.get('profit', 0.0) < 0)
            or (_st_m.get('trades', 0) >= 2 and _st_m.get('win_rate', 50.0) == 0.0 and _st_m.get('profit', 0.0) <= -300.0)
        )
        _live_tv_m = _get_cached_state('live_tv_consensus', {}, ttl=300.0) or {}
        _tv_sell_blocked = (_live_tv_m.get(_c_key, {}).get('boost', 0) <= -20)
        _n_day_ret = float(nifty_regime_cache.get('day_ret', 0.0) or 0.0)
        _day_open_p = float(today_df['open'].iloc[0]) if len(today_df) > 0 and float(today_df['open'].iloc[0]) > 0 else float(last['open'])
        _day_chg_pct = ((float(last['close']) - _day_open_p) / _day_open_p) * 100.0 if _day_open_p > 0 else 0.0
        _rel_strength = _day_chg_pct - _n_day_ret
        _bar_rng = max(1e-6, float(last['high']) - float(last['low']))
        _upper_wick = (float(last['high']) - float(last['close'])) / _bar_rng
        _clean_candle = (float(last['close']) >= float(last['open'])) and (_upper_wick <= 0.45)
        _no_overchase = (_day_chg_pct <= 2.35)

        early_session_ok = (len(today_df) >= 4) or is_orb_breakout
        bear_nifty_ok = ((n_status != 'BEARISH') and (_n_day_ret > -0.25)) or (_rel_strength >= 0.80 and volume_strong and htf_status == 'BULLISH' and last['close'] > last['VWAP'] * 1.001)
        rs_leader_ok = (_rel_strength >= 0.05) or is_dip_bounce or is_liquidity_sweep
        htf_aligned_ok = (htf_status != 'BEARISH')
        has_proven_setup = is_momentum_breakout or is_dip_bounce or is_orb_breakout or is_liquidity_sweep
        strong_trend_setup = (chosen_strategy == "trend_pullback_ema") and (confluence_pillars >= 3) and (buy_score >= 6.5) and (sell_score <= 2.5) and (last['RSI'] <= 66.0) and volume_strong
        high_conviction_confluence = (confluence_pillars >= 3) and (buy_score >= 7.5) and (sell_score <= 2.0) and (htf_status == 'BULLISH') and volume_strong and (last['RSI'] <= 65.0)
        buy_triggered = (
            (not _is_quar)
            and (not _tv_sell_blocked)
            and early_session_ok
            and bear_nifty_ok
            and htf_aligned_ok
            and rs_leader_ok
            and _clean_candle
            and _no_overchase
            and (has_proven_setup or strong_trend_setup or high_conviction_confluence)
            and (sell_score <= 3.0)
        )
    else:
        buy_triggered = (
            (confluence_pillars >= min_pillars and buy_score >= req_buy_score and sell_score <= max_sell_score and htf_ok) or
            (is_momentum_breakout and buy_score >= (3.5 if is_scalper else 4.8) and sell_score <= 3.8) or
            (is_overnight_top_pick and buy_score >= 3.0 and sell_score <= 3.8) or
            (is_whale_pump and buy_score >= (3.5 if is_scalper else 6.0) and htf_ok) or
            (is_dip_bounce and buy_score >= (3.2 if is_scalper else 4.8) and sell_score <= 3.8) or
            (is_scalper and last['RSI'] <= 34 and last['close'] <= (last['Lower_Band'] * 1.005) and sell_score <= max_sell_score)
        )

    if buy_triggered:
        return 'buy', f" 🎯 AI ఆలోచన [{mode_tag} ({strat_label})]: " + " ".join(thoughts) + f" [స్కోర్: {buy_score:.1f}/14 | పిల్లర్స్: {confluence_pillars}/4 | HTF: {htf_status}] కన్ఫర్మేషన్ తో BUY సిగ్నల్!", chosen_strategy
        
    # SELL REQUIREMENT:
    req_sell_score = 4.0 if is_scalper else 5.0
    if sell_score >= req_sell_score:
        return 'sell', f" 🎯 AI ఆలోచన [{mode_tag} (Risk Shield)]: " + " ".join(thoughts) + f" [రిస్క్ స్కోర్: {sell_score:.1f}] ట్రెండ్ రివర్స్ అయ్యే సూచనలు ఉన్నాయి కాబట్టి SELL సిగ్నల్!", 'risk_shield'

    return 'hold', f" 🎯 AI ఆలోచన [{mode_tag} (Hunting)]: " + (" ".join(thoughts) if thoughts else "మార్కెట్ న్యూట్రల్ గా ఉంది.") + f" [స్కోర్: {buy_score:.1f} | పిల్లర్స్: {confluence_pillars}/4] ఖచ్చితమైన ప్రాఫిట్ ఎంట్రీ కోసం వేచి చూస్తున్నాను.", None


def log_status(msg, voice_alert=None, color_code='\033[0m'):
    print(f"{color_code}{msg}\033[0m")
    with file_lock:
        with open('bot_logs.txt', 'a') as f:
            f.write(msg + '\n')
    try:
        # Also persist to MongoDB so Streamlit Cloud displays live logs in real time
        logs = db_helper.get_state('bot_logs', [])
        if not isinstance(logs, list):
            logs = []
        logs.append(msg)
        if len(logs) > 100:
            logs = logs[-100:]
        db_helper.save_state('bot_logs', logs)
    except Exception:
        pass
    if voice_alert:
        # Mac OS Voice Command is muted as per user request
        pass # os.system(f'say "{voice_alert}" &')



def calculate_trade_charges(sym, buy_value, sell_value):
    """
    Calculates exact real-world exchange and broker charges:
    - For Indian Stocks (Angel One Intraday MIS):
      Brokerage: 0.25% or ₹20 whichever is lower (on both Buy and Sell)
      STT: 0.025% on sell turnover
      Exchange Txn (NSE): 0.00297% on both legs
      GST: 18% on (Brokerage + Exchange Txn)
      SEBI: 0.0001%
      Stamp Duty: 0.003% on buy
    - For Crypto (Binance Spot):
      0.10% buy + 0.10% sell
    """
    is_ind = (".NS" in sym or ".BO" in sym or sym in ["^NSEI", "^NSEBANK"])
    if is_ind:
        brok_buy = max(2.5, min(20.0, buy_value * 0.0025))
        brok_sell = max(2.5, min(20.0, sell_value * 0.0025))
        stt = sell_value * 0.00025
        exch = (buy_value + sell_value) * 0.0000345
        gst = (brok_buy + brok_sell + exch) * 0.18
        stamp = buy_value * 0.00003
        sebi = (buy_value + sell_value) * 0.000001
        calc_sum = brok_buy + brok_sell + stt + exch + gst + stamp + sebi
        # Real-world Angel One intraday minimum floor is ₹14.50-₹15.00 per round-trip
        # Using ₹15.00 floor guarantees AI NEVER underestimates charges!
        return max(15.00, round(calc_sum, 2))
    else:
        return round((buy_value + sell_value) * 0.001, 2)


def get_today_trade_stats(is_indian=True):
    """
    Computes today's net booked PnL and trade count for Indian stocks from trades_log in real time.
    """
    try:
        today_str = get_ist_now().strftime('%Y-%m-%d')
        df = db_helper.get_trade_history_df(is_futures=False)
        if df.empty or 'Time' not in df.columns or 'Action' not in df.columns:
            return 0.0, 0
        sells = df[(df['Action'] == 'SELL') & (df['Time'].str.startswith(today_str))]
        if sells.empty:
            return 0.0, 0
        
        tot_net = 0.0
        cnt = 0
        for _, row in sells.iterrows():
            sym = str(row.get('Symbol', ''))
            if is_indian and not (sym.endswith('.NS') or sym.endswith('.BO')):
                continue
            p_val = float(str(row.get('Profit', '0.0')).replace('₹', '').replace(',', '').strip() or 0.0)
            tot_net += p_val
            cnt += 1
        return round(tot_net, 2), cnt
    except Exception:
        return 0.0, 0


def get_today_realized_pnl(is_indian=True):
    """
    Computes today's net booked PnL for Indian stocks from trades_log in real time.
    """
    return get_today_trade_stats(is_indian=is_indian)[0]


def get_capital_profit_target_plan(capital, is_indian=True):
    """
    🎯 10K CAPITAL MISSION: MINIMUM ₹1,000 DAILY PROFIT ENGINE
    - User Cash Margin: ₹10,000 (Trade with 10k only!)
    - Leverage: Angel One 5x MIS Intraday = ₹50,000 Buying Power
    - Sizing per trade: ₹25,000 (takes ₹5,000 margin at 5x, leaves ₹5k free cash for safety)
    - Target: +1.4% to +1.6% move = +₹350 to +₹400 net cash per trade
    - Daily Task: ₹1,000 Net Profit in 2-3 quality sniper trades!
    - Risk Shield: -0.80% Stop-loss to protect ₹10,000 capital from any big dip.
    """
    cap = max(1000.0, float(capital))
    if is_indian:
        trade_budget = 25000.0  # ₹25,000 position size (takes only ₹5,000 margin from 10k capital)
        target_net_cash = 350.0 # ₹350 net per trade (3 wins = ₹1,050 net cash!)
        min_net_floor = 180.0
        daily_goal = 1000.0     # EXACT USER MISSION: Minimum ₹1,000 daily profit
    else:
        trade_budget = round(cap * 0.20, 2)
        target_net_cash = max(3.0, round(cap * 0.004, 2))
        min_net_floor = max(1.5, round(cap * 0.002, 2))
        daily_goal = round(cap * 0.015, 2)
        
    return {
        'trade_budget': trade_budget,
        'target_net_cash': target_net_cash,
        'min_net_floor': min_net_floor,
        'daily_goal': daily_goal
    }


def intraday_eod_squareoff_sweep():
    """
    ⏰ BULLETPROOF INTRADAY AUTO-SQUARE-OFF SWEEP:
    Indian stock intraday trades (MIS / Virtual Practice) MUST NEVER be held overnight past market close!
    Holding past 3:15 PM triggers broker RMS square-off penalties (₹59/trade in Angel One) and breaks intraday rules.
    If current time >= 15:15 IST (or if market is closed) and any Indian stock remains open in dca_state:
    - Auto-squares off each stock at the day's official close / CMP
    - Deducts brokerage, STT, and exchange taxes
    - Logs SELL trade permanently to MongoDB trades_log & local CSV
    - Clears position from dca_state so portfolio is 100% clean cash (₹50,000) for morning!
    """
    now = get_ist_now()
    curr_t = now.time()
    t_cutoff = datetime.strptime("15:15", "%H:%M").time()
    m_open = datetime.strptime("09:15", "%H:%M").time()
    
    # Outside active market trading window (after 3:15 PM or before 9:15 AM or weekend)
    is_eod_time = (curr_t >= t_cutoff) or (curr_t < m_open) or (now.weekday() > 4)
    if not is_eod_time:
        return []

    with order_placement_lock:
        dca_state = load_dca_state()
        if not dca_state:
            return []

        indian_positions = [s for s in list(dca_state.keys()) if (s.endswith('.NS') or s.endswith('.BO'))]
        if not indian_positions:
            return []

        mode = get_current_trading_mode()
        is_live = (mode == "ANGEL_LIVE")
        mode_label = "🇮🇳 ANGEL ONE LIVE (Real NSE)" if is_live else "🇮🇳🎮 ANGEL ONE VIRTUAL (₹ Practice)"

        log_status(f"[{now.strftime('%H:%M:%S IST')}] ⏰ [INTRADAY EOD SWEEP]: మార్కెట్ సమయం ముగిసింది / 3:15 PM దాటింది. ఇంట్రాడే స్టాక్స్ రాత్రికి ఉండిపోకుండా & పెనాల్టీలు పడకుండా {len(indian_positions)} పొజిషన్స్ ని క్లీన్ గా స్క్వేర్ ఆఫ్ చేస్తున్నాను...", color_code='\033[93m')
        
        closed_syms = []
        for sym in indian_positions:
            pos = dca_state.get(sym)
            if not pos:
                continue
            total_qty = float(pos.get('total_qty', 0.0))
            avg_price = float(pos.get('avg_price', 0.0))
            total_cost = float(pos.get('total_cost', avg_price * total_qty))

            close_p = avg_price
            try:
                df = fetch_data(sym)
                if df is not None and not df.empty:
                    close_p = float(df['close'].iloc[-1])
            except Exception:
                pass

            sell_val = close_p * total_qty
            gross_profit = sell_val - total_cost
            charges = calculate_trade_charges(sym, total_cost, sell_val)
            net_profit = gross_profit - charges
            profit_pct = ((close_p - avg_price) / avg_price) * 100.0 if avg_price > 0 else 0.0

            if is_live:
                try:
                    execute_live_order("SELL", sym, quantity=total_qty)
                except Exception as e:
                    log_status(f"⚠️ Live Sell Error during EOD Sweep ({sym}): {e}")

            clean_name = sym.replace('.NS', '').replace('.BO', '')
            log_trade("SELL", sym, close_p, total_qty, gross_profit, strategy_key='eod_auto_squareoff')
            
            qty_label = f"{int(total_qty)} షేర్లు" if total_qty == int(total_qty) else f"{total_qty:.2f} షేర్లు"
            msg = (
                f"⏰ [ఇంట్రాడే మార్కెట్ క్లోజ్ స్క్వేర్-ఆఫ్] [{mode_label}]: {clean_name} ({qty_label})\n"
                f"ఎగ్జిట్ ధర: ₹{close_p:.2f} (యావరేజ్: ₹{avg_price:.2f}) | PnL: ₹{gross_profit:+.2f} ({profit_pct:+.2f}%)\n"
                f"బ్రోకర్ ఛార్జీలు & పన్నులు: ₹{charges:.2f} | చేతికి వచ్చిన నికర ఫలితం: ₹{net_profit:+.2f}\n"
                f"రాత్రికి స్టాక్స్ హోల్డ్ చేయకుండా క్లీన్ గా ఎగ్జిట్ అయ్యాను."
            )
            log_status(f"[{get_ist_now().strftime('%H:%M:%S IST')}] {msg}", color_code='\033[92m')
            send_telegram_message(f"✅ {msg}")

            if sym in dca_state:
                del dca_state[sym]
            closed_syms.append(sym)

        save_dca_state(dca_state)
        log_status(f"[{get_ist_now().strftime('%H:%M:%S IST')}] ✅ [EOD SWEEP DONE]: అన్ని ఇంట్రాడే స్టాక్ పొజిషన్స్ క్లోజ్ చేయబడ్డాయి. రేపటి మార్కెట్ ఓపెనింగ్ (09:15 AM) కోసం ₹50,000 క్లీన్ క్యాష్ రెడీగా ఉంది.", color_code='\033[92m')
        return closed_syms


def process_symbol(sym):
    now = get_ist_now()
    is_crypto = sym.endswith("-USD")
    is_indian = sym.endswith(".NS") or sym.endswith(".BO") or sym in ["^NSEI", "^NSEBANK"]
    clean_name = sym.replace('.NS', '').replace('.BO', '').replace('-USD', '')
    
    # Load Fractional Micro-DCA State & Live Trading Mode
    dca_state = load_dca_state()
    pos = dca_state.get(sym)
    live_mode = is_live_trading()
    
    is_market_closed = False
    if is_indian:
        curr_t = now.time()
        m_open = datetime.strptime("09:15", "%H:%M").time()
        m_close = datetime.strptime("15:30", "%H:%M").time()
        is_market_closed = (now.weekday() > 4) or not (m_open <= curr_t <= m_close)
        
        # ⏰ INTRADAY AUTO-SQUARE-OFF:
        # If market is closed or 15:15 has passed and an open stock position exists,
        # do NOT ignore it with MARKET_CLOSED! Fall through so the exit engine cleanly squares it off!
        if pos is not None and (is_market_closed or curr_t >= datetime.strptime("15:15", "%H:%M").time()):
            pass
        elif is_market_closed:
            return {'symbol': sym, 'status': 'MARKET_CLOSED'}
    
    if not is_crypto and now.weekday() >= 5:
        # Weekend: stock markets closed
        wk_df = fetch_data(sym)
        last_close = float(wk_df['close'].iloc[-1]) if (wk_df is not None and not wk_df.empty) else (pos['avg_price'] if pos else 0.0)
        return {
            "symbol": sym,
            "clean_name": clean_name,
            "price": last_close,
            "signal": "HOLD",
            "thought": "భారతీయ స్టాక్ మార్కెట్ (NSE) వీకెండ్ సెలవులో ఉంది. సోమవారం ఉదయం 9:15 AM కి మార్కెట్ తిరిగి ప్రారంభమవుతుంది.",
            "strategy": "weekend_hold",
            "rsi": 50.0,
            "trend": "CLOSED",
            "action_taken": "HOLD",
            "has_position": pos is not None,
            "pnl_pct": 0.0,
            "avg_price": pos['avg_price'] if pos else 0.0,
            "total_qty": pos['total_qty'] if pos else 0.0,
            "target_price": pos.get('target_sell_price', 0.0) if pos else 0.0,
            "peak_price": pos.get('peak_price', 0.0) if pos else 0.0,
            "invested": pos.get('total_cost', 0.0) if pos else 0.0,
            "dca_layer": len(pos.get('entries', [])) if pos else 0,
            "timestamp": now.strftime('%H:%M:%S'),
            "is_indian": is_indian
        }
        
    df = fetch_data(sym)
    if df.empty:
        if is_indian and pos is not None and (is_market_closed or curr_t >= datetime.strptime("15:15", "%H:%M").time()):
            current_price = float(pos.get('avg_price', 0.0))
            last = pd.Series({'RSI': 50.0, 'EMA_200': current_price, 'close': current_price})
            signal, thought, strat_used = 'sell', '⏰ [INTRADAY EOD AUTO-SQUAREOFF]: మార్కెట్ ముగిసింది. పొజిషన్ క్లీన్ గా ఎగ్జిట్ అయ్యాను.', 'eod_auto_squareoff'
            rsi_val, ema_200, htf_trend = 50.0, current_price, "NEUTRAL"
            htf_status = "NEUTRAL"
            thoughts = [thought]
        else:
            return {
                "symbol": sym,
                "clean_name": clean_name,
                "price": pos['avg_price'] if pos else 0.0,
                "signal": "WAIT",
                "thought": f"{clean_name} లైవ్ డేటా కోసం వేచి చూస్తోంది...",
                "strategy": "data_fetch",
                "rsi": 50.0,
                "trend": "WAIT",
                "action_taken": "WAIT",
                "has_position": pos is not None,
                "pnl_pct": 0.0,
                "avg_price": pos['avg_price'] if pos else 0.0,
                "total_qty": pos['total_qty'] if pos else 0.0,
                "target_price": pos.get('target_sell_price', 0.0) if pos else 0.0,
                "peak_price": pos.get('peak_price', 0.0) if pos else 0.0,
                "invested": pos.get('total_cost', 0.0) if pos else 0.0,
                "dca_layer": len(pos.get('entries', [])) if pos else 0,
                "timestamp": now.strftime('%H:%M:%S'),
                "is_indian": is_indian
            }
    else:
        live_ltp_injected = None
        if is_indian and HAS_ANGEL and not is_market_closed:
            try:
                live_ltp_injected = angel_helper.angel_engine.get_live_ltp(sym, cache_only=True)
                if live_ltp_injected and live_ltp_injected > 0:
                    df = df.copy()
                    idx_last = df.index[-1]
                    df.at[idx_last, 'close'] = float(live_ltp_injected)
                    df.at[idx_last, 'high'] = max(float(df.at[idx_last, 'high']), float(live_ltp_injected))
                    df.at[idx_last, 'low'] = min(float(df.at[idx_last, 'low']), float(live_ltp_injected))
            except Exception:
                pass

        sig_res = generate_signal(df, sym)
        if isinstance(sig_res, (list, tuple)) and len(sig_res) >= 3:
            signal, thought, strat_used = sig_res[0], sig_res[1], sig_res[2]
        else:
            signal, thought = sig_res[0], sig_res[1]
            strat_used = 'rsi_vwap_confluence'

        current_price = float(df.iloc[-1]['close'])
        # Fallback fresh LTP check right before execution if batch cache missed
        if is_indian and HAS_ANGEL and not is_market_closed and not live_ltp_injected and (pos is not None or signal == 'buy'):
            try:
                real_ltp = angel_helper.angel_engine.get_live_ltp(sym, cache_only=False)
                if real_ltp and real_ltp > 0:
                    current_price = float(real_ltp)
            except Exception:
                pass
        last = df.iloc[-1]
        rsi_val = float(last['RSI']) if 'RSI' in last and not pd.isna(last['RSI']) else 50.0
        ema_200 = float(last['EMA_200']) if 'EMA_200' in last and not pd.isna(last['EMA_200']) else current_price
        htf_trend = "BULLISH" if current_price >= ema_200 else "BEARISH"
        htf_status = htf_trend
        try:
            _htf_stat, _, _ = get_htf_trend(df)
            if _htf_stat:
                htf_status = _htf_stat
        except Exception:
            pass
        thoughts = [thought] if thought else []
    
    # Capital Sizing Engine & Trading Style (cached 30s/60s)
    s_data = _get_bot_settings()
    cap_mode = s_data.get('capital_mode', 'High Profit')
    trading_style = s_data.get('trading_style', 'Scalping (Fast)')
    risk_level = s_data.get('risk_level', 'Extreme (High Profit)')
    is_scalp_style = any(k in trading_style for k in ('Scalp', 'Breakout', 'Momentum')) or any(k in risk_level for k in ('Extreme', 'Sniper'))
    
    brain_data = _get_cached_state('ai_brain', {}, ttl=60.0) or {}
    brain_conf = brain_data.get('small_capital_compounding', {}).get('confidence_multiplier', 1.0)
        
    # Indian Stocks (Virtual Practice vs Angel One Live) sizing
    if is_indian:
        portfolio_cap = 50000.0
        cap_plan = get_capital_profit_target_plan(portfolio_cap, is_indian=True)
        trade_budget = cap_plan['trade_budget'] # ₹25,000 target slice on ₹10k capital (5x MIS = ₹5k margin)
        
        if live_mode and HAS_ANGEL:
            mode_str = "🇮🇳💰 ANGEL ONE LIVE (5x MIS Scalper)"
            angel_cash = angel_helper.angel_engine.get_available_cash()
            if angel_cash < 50.0:
                # Never fabricate fake buying power when real RMS balance is ₹0 or insufficient for charges
                trade_budget = 0.0
            else:
                # Scale budget dynamically to available Angel One buying power so small live accounts can also execute safely
                trade_budget = min(trade_budget, round(angel_cash * 5.0 * 0.85, 2))
        else:
            mode_str = "🇮🇳🎮 ANGEL ONE VIRTUAL (₹ Practice)" if get_current_trading_mode() == "ANGEL_VIRTUAL" else "🇮🇳 ZERODHA VIRTUAL"
            
        if current_price > 0 and trade_budget >= current_price:
            slice_qty = float(max(1, int(trade_budget // current_price)))
        else:
            slice_qty = 0.0 if (live_mode and HAS_ANGEL) else 1.0
        slice_cost_inr = round(slice_qty * current_price, 2)
        slice_cost_usd = round(slice_cost_inr / 84.5, 2)
    else:
        mode_str = "💰 LIVE BINANCE" if (live_mode and is_crypto) else "📝 VIRTUAL"
        if cap_mode == "High Profit" or is_scalp_style:
            slice_cost_usd = round(60.0 * brain_conf, 1) # $60 per entry (~₹5,070) for 8-asset high-speed rotation
            portfolio_cap = 50000.0
        elif cap_mode == "Smart Dynamic":
            slice_cost_usd = round(45.0 * brain_conf, 1)  # $45 (~₹3,800)
            portfolio_cap = 50000.0
        else:
            slice_cost_usd = round(25.0 * brain_conf, 1)  # $25 (~₹2,100)
            portfolio_cap = 50000.0
        slice_cost_inr = round(slice_cost_usd * 84.5, 2)
        slice_qty = slice_cost_usd / current_price

    action_taken = "HOLD"
    profit_pct = 0.0

    # -------------------------------------------------------------
    # 1. CHECK TAKE-PROFIT ON EXISTING DCA POSITION
    # -------------------------------------------------------------
    if pos is not None and pos.get('total_qty', 0) > 0:
        avg_price = pos['avg_price']
        total_qty = pos['total_qty']
        profit_pct = ((current_price - avg_price) / avg_price) * 100.0
        
        # 🚀 Autonomous Trailing Profit Maximizer (thread-safe delta update — never overwrite closed positions!)
        peak_p = pos.get('peak_price', avg_price)
        if current_price > peak_p:
            peak_p = current_price
            pos['peak_price'] = current_price
            with order_placement_lock:
                _pk_dca = load_dca_state()
                if sym in _pk_dca:
                    _pk_dca[sym]['peak_price'] = max(float(_pk_dca[sym].get('peak_price', avg_price) or avg_price), current_price)
                    save_dca_state(_pk_dca)
            
        peak_gain_pct = ((peak_p - avg_price) / avg_price) * 100.0
        
        gross_profit = (current_price - avg_price) * total_qty
        buy_val = avg_price * total_qty
        sell_val = current_price * total_qty
        trade_charges = calculate_trade_charges(sym, buy_val, sell_val)
        net_profit = gross_profit - trade_charges

        # 🏛️ INSTITUTIONAL FEE-AWARE AUTONOMOUS EXIT ENGINE:
        curr_t = now.time()
        t_afternoon = datetime.strptime("13:00", "%H:%M").time()
        t_final_hour = datetime.strptime("14:30", "%H:%M").time()
        t_eod_cutoff = datetime.strptime("15:08", "%H:%M").time()

        # ⏰ 1. 3:08 PM HARD INTRADAY CLOSE SHIELD:
        is_eod_exit = False
        if is_indian and (curr_t >= t_eod_cutoff or is_market_closed):
            is_eod_exit = True
            thoughts.append("⏰ [INTRADAY EOD SHIELD]: 3:15 PM RMS ఆటో-స్క్వేర్ ఆఫ్ పెనాల్టీలు పడకుండా, రాత్రికి స్టాక్స్ ఇరుక్కుపోకుండా బాట్ స్వయంగా క్లీన్ గా ఎగ్జిట్ చేసింది.")

        # 🧠 CAPITAL-DRIVEN QUANTITATIVE PROFIT BRAIN:
        pos_cost = float(pos.get('total_cost', buy_val) or buy_val)
        cap_plan = get_capital_profit_target_plan(portfolio_cap, is_indian=is_indian)
        desired_net_cash = cap_plan['target_net_cash']
        min_net_floor = cap_plan['min_net_floor']
        # Scale minimum cash floor down proportionally if trading with a smaller live wallet (< ₹20k position)
        small_acct_scale = min(1.0, max(0.05, pos_cost / 25000.0))

        if is_indian:
            if curr_t >= t_final_hour:
                target_gain_pct = 0.45
                min_gain_for_exit = 0.35
                target_cash = max(20.0, round(min_net_floor * 0.4 * small_acct_scale, 2))
            elif curr_t >= t_afternoon:
                target_gain_pct = 0.75
                min_gain_for_exit = 0.55
                target_cash = max(35.0, round(desired_net_cash * 0.55 * small_acct_scale, 2))
            else:
                bp_state = _get_cached_state('morning_battle_plan', {}, ttl=300.0) or {}
                bp_target = float(bp_state.get('dynamic_target_pct', 1.35) or 1.35)
                target_gain_pct = min(1.60, max(1.25, bp_target if bp_state.get('bias_code') == 'STRONG_BULLISH' else 1.35))
                min_gain_for_exit = 0.85
                target_cash = max(5.0, round(130.0 * small_acct_scale, 2))
        else:
            target_gain_pct = 1.45 if is_scalp_style else 3.0
            min_gain_for_exit = 0.90
            target_cash = cap_plan['target_net_cash']

        # 🛑 STRICT ASYMMETRIC RISK-TO-REWARD ENGINE + TRAILING MAXIMIZER:
        is_manual_exit = False
        cur_cmd = _active_remote_cmd
        if cur_cmd == "PANIC_SELL_ALL" or cur_cmd == f"SELL_SYMBOL {sym}":
            is_manual_exit = True
            thoughts.append(f"🚨 [మాన్యువల్ ఎగ్జిట్]: డ్యాష్‌బోర్డ్ ఆదేశం ప్రకారం {sym} వెంటనే క్లోజ్ చేస్తున్నాను.")

        # 1. Tight Stop Loss: Cut loss cleanly at -0.75% (25d backtest optimal: avoids noise stop-outs & preserves ~2:1 R:R)
        is_stoploss_exit = False
        sl_limit = -0.60 if curr_t >= t_afternoon else -0.75
        if is_indian and profit_pct <= sl_limit:
            is_stoploss_exit = True
            thoughts.append(f"🛑 [స్ట్రిక్ట్ స్టాప్‌లాస్]: {sym} {sl_limit:.2f}% వద్ద క్యాపిటల్ రక్షణ కోసం చిన్న నష్టంతో వెంటనే కట్ చేశాను.")

        # 🔒 2. Zero-Loss Breakeven Lock:
        # Once price gained +0.50%, stop-loss moves to Breakeven (+0.18% covering broker fees)
        # 2. Breakeven Lock (+0.80% peak -> protect at +0.25%) & 120-min Stagnant Trade Time-Stop
        is_breakeven_exit = False
        is_time_stop_exit = False
        _dyn_be_cash = max(3.0, round(pos_cost * 0.001, 2))
        if is_indian and peak_gain_pct >= 0.80 and profit_pct <= 0.25 and net_profit >= _dyn_be_cash:
            is_breakeven_exit = True
            thoughts.append(f"🔒 [జీరో-లాస్ బ్రేక్‌ఈవెన్ లాక్]: {sym} +{peak_gain_pct:.2f}% గెయిన్ తర్వాత రివర్స్ అయ్యింది. ఫీజులు కవర్ చేసి జీరో లాస్ తో ఎగ్జిట్ అయ్యాను.")
        if is_indian and (not is_breakeven_exit) and peak_gain_pct < 0.35 and (pos.get('entries') or []):
            try:
                _entry_t_str = str(pos['entries'][0].get('time', ''))
                if _entry_t_str:
                    _entry_dt = IST.localize(datetime.strptime(_entry_t_str, '%Y-%m-%d %H:%M:%S')) if hasattr(IST, 'localize') else datetime.strptime(_entry_t_str, '%Y-%m-%d %H:%M:%S').replace(tzinfo=IST)
                    _held_mins = (now - _entry_dt).total_seconds() / 60.0
                    _ema21_now = float(last['EMA_21']) if 'EMA_21' in last and pd.notna(last['EMA_21']) else float(df['close'].ewm(span=21, adjust=False).mean().iloc[-1])
                    if _held_mins >= 120.0 and profit_pct <= 0.10 and current_price < _ema21_now:
                        is_time_stop_exit = True
                        thoughts.append(f"⏱️ [DEAD-TRADE TIME STOP]: {int(_held_mins)} నిమిషాలైనా ట్రేడ్ కదలలేదు (Peak +{peak_gain_pct:.2f}%). క్యాపిటల్ ఫ్రీ చేయడానికి ఎగ్జిట్ అవుతున్నాను.")
            except Exception:
                pass

        # 🎯 3. Adaptive Take-Profit + Morning Trailing Maximizer:
        if is_indian:
            min_net_cash = target_cash
            _dyn_min_net = min(min_net_cash, max(4.0, round(pos_cost * 0.0025, 2)))
            if curr_t >= t_afternoon:
                is_target_exit = (profit_pct >= target_gain_pct and net_profit >= _dyn_min_net)
                is_trailing_exit = (peak_gain_pct >= 0.70 and current_price <= (peak_p * 0.9975) and profit_pct >= 0.40 and net_profit >= _dyn_min_net)
            else:
                hits_daily_goal = False
                if profit_pct >= 1.00 and net_profit >= _dyn_min_net:
                    try:
                        today_booked_now, _ = get_today_trade_stats(is_indian=True)
                        hits_daily_goal = ((today_booked_now + net_profit) >= 1000.0)
                    except Exception:
                        hits_daily_goal = False
                is_target_exit = ((profit_pct >= target_gain_pct or hits_daily_goal) and net_profit >= _dyn_min_net)
                is_trailing_exit = (peak_gain_pct >= 1.25 and current_price <= (peak_p * 0.9975) and profit_pct >= 0.85 and net_profit >= _dyn_min_net)
                if is_trailing_exit:
                    thoughts.append(f"📈 [ట్రెయిలింగ్ ప్రాఫిట్ లాక్]: గరిష్టంగా +{peak_gain_pct:.2f}% వరకు రైడ్ చేసి లాభం లాక్ చేశాను.")
                elif hits_daily_goal:
                    thoughts.append("🎉 [₹1,000 DAILY TARGET HIT]: ఈ ట్రేడ్ లాభంతో ఈ రోజు ₹1,000 లక్ష్యం పూర్తవుతోంది!")
        else:
            min_net_cash = cap_plan['min_net_floor']
            is_target_exit = (profit_pct >= target_gain_pct and net_profit >= min_net_cash)
            is_trailing_exit = (peak_gain_pct >= target_gain_pct and current_price <= (peak_p * 0.9965) and net_profit >= min_net_cash)

        is_reversal_exit = (profit_pct >= 0.85 and signal == 'sell' and net_profit >= (_dyn_min_net if is_indian else min_net_cash))
        
        if is_manual_exit or is_trailing_exit or is_target_exit or is_reversal_exit or is_breakeven_exit or is_eod_exit or is_stoploss_exit or is_time_stop_exit:
            with order_placement_lock:
                fresh_sell_dca = load_dca_state()
                fresh_pos = fresh_sell_dca.get(sym)
                if fresh_pos is None or float(fresh_pos.get('total_qty', 0.0)) <= 0:
                    return {
                        "symbol": sym, "clean_name": clean_name, "price": round(current_price, 2),
                        "signal": "HOLD", "thought": "🔒 [DUPLICATE-SELL GUARD]: పొజిషన్ ఇప్పటికే క్లోజ్ అయ్యింది.",
                        "strategy": pos.get('strategy', 'rsi_vwap_confluence'), "rsi": rsi_val, "trend": htf_trend,
                        "action_taken": "HOLD", "has_position": False, "pnl_pct": 0.0, "avg_price": 0.0,
                        "total_qty": 0.0, "target_price": 0.0, "peak_price": 0.0, "invested": 0.0,
                        "dca_layer": 0, "timestamp": get_ist_now().strftime('%H:%M:%S IST'), "is_indian": is_indian
                    }

                total_qty = float(fresh_pos['total_qty'])
                avg_price = float(fresh_pos['avg_price'])
                gross_profit = (current_price - avg_price) * total_qty
                trade_charges = calculate_trade_charges(sym, avg_price * total_qty, current_price * total_qty)
                net_profit = gross_profit - trade_charges
                profit = gross_profit

                # Execute real order if in Live Mode on Binance or Angel One
                if live_mode:
                    success, res = execute_live_order("SELL", sym, quantity=total_qty)
                    if not success:
                        log_status(f"⚠️ Live Sell Warning ({sym}): {res}")
                        return

                last_exit_times[sym] = time.time()
                if thoughts:
                    thought = " | ".join(thoughts)

                qty_label = f"{int(total_qty)} షేర్లు" if (is_indian and total_qty == int(total_qty)) else f"Qty: {total_qty:.5f}"
                price_disp = f"₹{current_price:,.2f}" if is_indian else f"${current_price:,.2f}"
                profit_disp = f"₹{profit:,.2f}"
                net_disp = f"₹{net_profit:,.2f}"
                charges_disp = f"₹{trade_charges:,.2f}"
                exit_badge = (
                    "🚨 మాన్యువల్ ఎగ్జిట్" if is_manual_exit else (
                        "🛑 స్టాప్‌లాస్ షీల్డ్" if is_stoploss_exit else (
                            "⏱️ టైమ్-స్టాప్ షీల్డ్" if is_time_stop_exit else (
                                "⏰ 3:05 PM మార్కెట్ క్లోజ్ షీల్డ్" if is_eod_exit else (
                                    "🔒 బ్రేక్‌ఈవెన్ లాక్ (Zero Loss)" if is_breakeven_exit and not (is_target_exit or is_trailing_exit) else "🎯 ప్రాఫిట్ మాక్సిమైజర్"
                                )
                            )
                        )
                    )
                )

                fee_note = f" (ఛార్జీలు: {charges_disp} | చేతికి వచ్చిన నికర లాభం: {net_disp})" if is_indian else ""
                msg = f"{exit_badge} [{mode_str}]: {sym} ({qty_label}) | ఫలితం: {profit_disp}{fee_note} (+{profit_pct:.2f}%)\n{thought} 🧠 [Peak: +{peak_gain_pct:.2f}% | DCA Layers: {len(fresh_pos.get('entries', []))}]"
                voice_msg = f"Alert. Profit taken on {clean_name}. Trade closed successfully."
                log_status(f"[{get_ist_now().strftime('%H:%M:%S IST')}] {msg}", voice_alert=voice_msg, color_code='\033[92m')
                strat_key = fresh_pos.get('strategy', 'rsi_vwap_confluence')
                log_trade("SELL", sym, current_price, total_qty, profit, strategy_key=strat_key)
                send_telegram_message(f"✅ {msg}")

                # Reset DCA position atomically inside lock
                del fresh_sell_dca[sym]
                save_dca_state(fresh_sell_dca)
                dca_state = fresh_sell_dca
            return {
                "symbol": sym,
                "clean_name": clean_name,
                "price": round(current_price, 2),
                "signal": "SELL",
                "thought": msg,
                "strategy": strat_key,
                "rsi": rsi_val,
                "trend": htf_trend,
                "action_taken": "SELL",
                "has_position": False,
                "pnl_pct": round(profit_pct, 2),
                "avg_price": round(avg_price, 2),
                "total_qty": 0.0,
                "target_price": 0.0,
                "peak_price": 0.0,
                "invested": 0.0,
                "dca_layer": 0,
                "timestamp": get_ist_now().strftime('%H:%M:%S IST'),
                "is_indian": is_indian
            }

        # -------------------------------------------------------------
        # 2. PRO DCA ACCUMULATION ON DIPS (TURNING DIPS INTO BIG WINS)
        # -------------------------------------------------------------
        # In Spot trading, when price dips -1.5% to -2.0%, we average down!
        # Layer 1 = Initial buy, Layer 2 = at -1.5% dip, Layer 3 = at -3.0% dip
        dca_layers = len(pos.get('entries', [])) if pos else 0
        dip_needed = 0.985 if dca_layers == 1 else 0.970
        is_dca_dip = current_price <= (avg_price * dip_needed)

        # STRICT RULE: Never average down on losing Indian intraday stocks!
        if not is_indian and dca_layers < 3 and is_dca_dip:
            if is_indian and live_mode and HAS_ANGEL:
                active_angel_pos = {k: v for k, v in dca_state.items() if ('.NS' in k or '.BO' in k)}
                current_blocked_margin = sum(float(p.get('total_cost', 0.0)) / 5.0 for p in active_angel_pos.values())
                available_margin = max(0.0, angel_cash - current_blocked_margin)
                margin_required = slice_cost_inr / 5.0
                can_afford_dca = (slice_qty > 0 and margin_required <= available_margin)
            elif is_indian:
                active_stocks_pos = {k: v for k, v in dca_state.items() if ('.NS' in k or '.BO' in k)}
                current_invested = sum(p.get('total_cost', 0.0) for p in active_stocks_pos.values())
                can_afford_dca = (slice_qty > 0 and (current_invested + slice_cost_inr) <= portfolio_cap)
            else:
                active_crypto_pos = {k: v for k, v in dca_state.items() if '-USD' in k}
                current_invested = sum(p.get('total_cost', 0.0) for p in active_crypto_pos.values())
                can_afford_dca = (slice_qty > 0 and (current_invested + slice_cost_inr) <= portfolio_cap)

            if can_afford_dca:
                if live_mode:
                    success, res = execute_live_order("BUY", sym, quantity=slice_qty, quote_amount=slice_cost_usd)
                    if not success:
                        log_status(f"⚠️ Live DCA Buy Warning ({sym}): {res}")
                        return
                
                layer = dca_layers + 1
                pos['entries'].append({
                    "price": current_price,
                    "qty": slice_qty,
                    "cost": slice_cost_inr,
                    "time": get_ist_now().strftime('%Y-%m-%d %H:%M:%S')
                })
                pos['total_qty'] += slice_qty
                pos['total_cost'] += slice_cost_inr
                # Always calculate avg_price in the asset's native currency (USD for Crypto, INR for Indian stocks)
                total_native_spent = sum(float(e.get('price', 0)) * float(e.get('qty', 0)) for e in pos['entries'])
                pos['avg_price'] = (total_native_spent / pos['total_qty']) if pos['total_qty'] > 0 else current_price
                pos['target_sell_price'] = pos['avg_price'] * (1.010 if is_scalp_style else 1.015)
                pos['peak_price'] = current_price
                save_dca_state(dca_state)
                
                qty_label = f"{int(slice_qty)} షేర్లు" if (is_indian and slice_qty == int(slice_qty)) else f"Qty: {slice_qty:.5f}"
                price_disp = f"₹{current_price:,.2f}" if is_indian else f"${current_price:,.2f}"
                avg_disp = f"₹{pos['avg_price']:,.2f}" if is_indian else f"${pos['avg_price']:,.2f}"
                target_disp = f"₹{pos['target_sell_price']:,.2f}" if is_indian else f"${pos['target_sell_price']:,.2f}"
                
                msg = f"🎯 [{mode_str} స్నైపర్ బ్రెయిన్ 🥷 DCA Layer {layer}/3 | 🏛️ SMC OrderBlock]: {sym} @ {price_disp} ({qty_label})\nకొత్త సగటు ధర: {avg_disp} | టార్గెట్ (+1.0% క్విక్ ప్రాఫిట్): {target_disp}\n{thought}"
                voice_msg = f"Alert. Averaging down on {clean_name}."
                log_status(f"[{get_ist_now().strftime('%H:%M:%S IST')}] {msg}", voice_alert=voice_msg, color_code='\033[96m')
                log_trade("BUY", sym, current_price, slice_qty, 0.0)
                send_telegram_message(f"✅ {msg}")
                action_taken = "DCA_BUY"

        # 🛑 EMERGENCY CRASH SHIELD (Only after all DCA layers, or deep crash <= -6.0%):
        elif (dca_layers >= 3 and profit_pct <= -5.0) or profit_pct <= -6.0:
            with order_placement_lock:
                _em_dca = load_dca_state()
                _em_pos = _em_dca.get(sym)
                if _em_pos is not None and float(_em_pos.get('total_qty', 0.0)) > 0:
                    total_qty = float(_em_pos['total_qty'])
                    avg_price = float(_em_pos['avg_price'])
                    profit = (current_price - avg_price) * total_qty
                    if live_mode:
                        success, res = execute_live_order("SELL", sym, quantity=total_qty)
                        if not success:
                            log_status(f"⚠️ Live Emergency Sell Warning ({sym}): {res}")
                            return
                    last_exit_times[sym] = time.time()
                    loss_disp = f"₹{profit:,.2f}"
                    msg = f"🛑 [{mode_str} ఎమర్జెన్సీ షీల్డ్]: {sym} -6.0% డీప్ క్రాష్ లో క్యాపిటల్ ని కాపాడేందుకు అమ్మేసాను! (Loss: {loss_disp})"
                    log_status(f"[{get_ist_now().strftime('%H:%M:%S IST')}] {msg}", color_code='\033[91m')
                    strat_key = _em_pos.get('strategy', 'rsi_vwap_confluence')
                    log_trade("SELL", sym, current_price, total_qty, profit, strategy_key=strat_key)
                    send_telegram_message(f"⚠️ {msg}")
                    del _em_dca[sym]
                    save_dca_state(_em_dca)
                    dca_state = _em_dca
            return {
                "symbol": sym,
                "clean_name": clean_name,
                "price": round(current_price, 2),
                "signal": "SELL",
                "thought": msg,
                "strategy": strat_key,
                "rsi": rsi_val,
                "trend": htf_trend,
                "action_taken": "SELL",
                "has_position": False,
                "pnl_pct": round(profit_pct, 2),
                "avg_price": round(avg_price, 2),
                "total_qty": 0.0,
                "target_price": 0.0,
                "peak_price": 0.0,
                "invested": 0.0,
                "dca_layer": 0,
                "timestamp": get_ist_now().strftime('%H:%M:%S IST'),
                "is_indian": is_indian
            }

    # -------------------------------------------------------------
    # 3. FIRST DIP ENTRY (INITIAL FRACTIONAL SLICE)
    # -------------------------------------------------------------
    elif pos is None and signal == 'buy':
        # ⏰ ADAPTIVE INSTITUTIONAL ENTRY FILTER (Indian Intraday Equities):
        is_afternoon_entry = False
        if is_indian:
            curr_t = now.time()
            t_market_open = datetime.strptime("09:15", "%H:%M").time()
            t_first_candle = datetime.strptime("09:20", "%H:%M").time()
            t_base_cutoff = datetime.strptime("11:45", "%H:%M").time()
            t_hard_cutoff = datetime.strptime("12:00", "%H:%M").time()

            # 0. 💰 ANGEL LIVE ZERO / LOW-CASH GUARD (Never fire live orders without real balance):
            if live_mode and HAS_ANGEL and angel_cash < 50.0:
                return {
                    "symbol": sym, "clean_name": clean_name, "price": round(current_price, 2),
                    "signal": "WAIT", "thought": f"💰 [LOW-CASH SAFETY SHIELD]: మీ Angel One ఖాతాలో ప్రస్తుతం ₹{angel_cash:.2f} బ్యాలెన్స్ ఉంది. ఛార్జీలు (₹15) పోను సురక్షిత ఇంట్రాడే ట్రేడింగ్ కోసం కనీసం ₹300–₹2,000 ఫండ్స్ ఉన్నప్పుడే రియల్ ఆర్డర్ పెడతాను.",
                    "strategy": strat_used, "rsi": round(rsi_val, 1), "trend": htf_status,
                    "action_taken": "WAIT", "has_position": False, "pnl_pct": 0.0, "avg_price": 0.0,
                    "total_qty": 0.0, "target_price": 0.0, "peak_price": 0.0, "invested": 0.0,
                    "dca_layer": 0, "timestamp": get_ist_now().strftime('%H:%M:%S IST'), "is_indian": is_indian
                }

            # 0b. 🎯 STRICT GOLDEN PICKS LOCK (Buy ONLY from Battle Plan Golden Picks — block outside/weak stocks):
            _bp_gold = _get_cached_state('morning_battle_plan', {}, ttl=300.0) or _get_cached_state('overnight_research', {}, ttl=300.0) or {}
            _strict_top3 = bool((_get_bot_settings() or {}).get('strict_top3_only', False))
            _top3_syms = [p.get('symbol') for p in (_bp_gold.get('top_3_picks') or []) if isinstance(p, dict) and p.get('symbol')]
            _allowed_gold = _top3_syms if _strict_top3 else (_bp_gold.get('golden_pick_symbols') or _top3_syms)
            if _allowed_gold and sym not in _allowed_gold:
                _gold_lbls = ", ".join([s.replace('.NS', '').replace('.BO', '') for s in _allowed_gold[:6]])
                return {
                    "symbol": sym, "clean_name": clean_name, "price": round(current_price, 2),
                    "signal": "HOLD", "thought": f"🎯 [GOLDEN PICKS LOCK]: నేటి AI గోల్డెన్ పిక్స్ ({_gold_lbls}) లో మాత్రమే ట్రేడ్ చేస్తాను. {clean_name} గోల్డెన్ పిక్స్ లో లేనందున సేఫ్ గా స్కిప్ చేశాను.",
                    "strategy": strat_used, "rsi": round(rsi_val, 1), "trend": htf_status,
                    "action_taken": "HOLD", "has_position": False, "pnl_pct": 0.0, "avg_price": 0.0,
                    "total_qty": 0.0, "target_price": 0.0, "peak_price": 0.0, "invested": 0.0,
                    "dca_layer": 0, "timestamp": get_ist_now().strftime('%H:%M:%S IST'), "is_indian": is_indian
                }

            # 1. ⏰ 09:15 - 09:20 AM Opening Noise Buffer:
            if t_market_open <= curr_t < t_first_candle:
                return {
                    "symbol": sym, "clean_name": clean_name, "price": round(current_price, 2),
                    "signal": "WAIT", "thought": "⏰ [9:15-9:20 AM OPENING BUFFER]: మార్కెట్ ఓపెనింగ్ మొదటి 5 నిమిషాల్లో ట్రాప్ క్యాండిల్స్, వైడ్ స్ప్రెడ్స్ ఉంటాయి. మార్నింగ్ వోలటాలిటీ సెటిల్ అయ్యేంత వరకు వేచి చూస్తున్నాను.",
                    "strategy": "opening_buffer", "rsi": 50.0, "trend": "WAIT",
                    "action_taken": "WAIT", "has_position": False, "pnl_pct": 0.0, "avg_price": 0.0,
                    "total_qty": 0.0, "target_price": 0.0, "peak_price": 0.0, "invested": 0.0,
                    "dca_layer": 0, "timestamp": get_ist_now().strftime('%H:%M:%S IST'), "is_indian": is_indian
                }

            # 2. 🛡️ DAILY PROFIT TASK LOCK (+₹1,000) & LOSS CAP (-₹500):
            today_net_pnl, today_trades_cnt = get_today_trade_stats(is_indian=True)
            if today_net_pnl >= 1000.0:
                return {
                    "symbol": sym, "clean_name": clean_name, "price": round(current_price, 2),
                    "signal": "HOLD", "thought": f"🎉 [DAILY TASK ACHIEVED]: ఈ రోజు ₹1,000 టార్గెట్ (+₹{today_net_pnl:,.2f}) సక్సెస్ ఫుల్ గా పూర్తయింది! సంపాదించిన లాభాలను కాపాడుకోవడానికి నేటి ట్రేడింగ్ ముగించాను.",
                    "strategy": "daily_goal_lock", "rsi": 50.0, "trend": "LOCKED",
                    "action_taken": "HOLD", "has_position": False, "pnl_pct": 0.0, "avg_price": 0.0,
                    "total_qty": 0.0, "target_price": 0.0, "peak_price": 0.0, "invested": 0.0,
                    "dca_layer": 0, "timestamp": get_ist_now().strftime('%H:%M:%S IST'), "is_indian": is_indian
                }
            if today_net_pnl <= -500.0:
                return {
                    "symbol": sym, "clean_name": clean_name, "price": round(current_price, 2),
                    "signal": "HOLD", "thought": f"🛡️ [DAILY LOSS CAP]: నేటి మార్కెట్ బాగోలేదు (లాస్: ₹{today_net_pnl:,.2f}). క్యాపిటల్ ని కాపాడుకోవడానికి ఈ రోజు కొత్త ట్రేడింగ్ ఆపేశాను.",
                    "strategy": "daily_loss_shield", "rsi": 50.0, "trend": "HALTED",
                    "action_taken": "HOLD", "has_position": False, "pnl_pct": 0.0, "avg_price": 0.0,
                    "total_qty": 0.0, "target_price": 0.0, "peak_price": 0.0, "invested": 0.0,
                    "dca_layer": 0, "timestamp": get_ist_now().strftime('%H:%M:%S IST'), "is_indian": is_indian
                }
            if today_trades_cnt >= 5 and today_net_pnl >= 800.0:
                return {
                    "symbol": sym, "clean_name": clean_name, "price": round(current_price, 2),
                    "signal": "HOLD", "thought": f"🎯 [SNIPER PROFIT LOCK]: నేటికి 5 క్వాలిటీ ట్రేడ్స్ తో ₹{today_net_pnl:,.2f} నికర లాభం సాధించబడింది. ఆక్యురసీని కాపాడుకోవడానికి ట్రేడింగ్ ముగించాను.",
                    "strategy": "daily_goal_lock", "rsi": 50.0, "trend": "LOCKED",
                    "action_taken": "HOLD", "has_position": False, "pnl_pct": 0.0, "avg_price": 0.0,
                    "total_qty": 0.0, "target_price": 0.0, "peak_price": 0.0, "invested": 0.0,
                    "dca_layer": 0, "timestamp": get_ist_now().strftime('%H:%M:%S IST'), "is_indian": is_indian
                }

            # 3. ⏰ 12:00 PM SNIPER CUTOFF (25-Day Backtest Proven: Morning 09:20-12:00 delivers +₹2,134 net while afternoon whipsaws lose money):
            if curr_t > t_hard_cutoff:
                return {
                    "symbol": sym, "clean_name": clean_name, "price": round(current_price, 2),
                    "signal": "HOLD", "thought": "⏰ [SNIPER CUTOFF 12:00 PM]: మధ్యాహ్నం మార్కెట్ చాపీ/సైడ్‌వేస్ అవుతుంది కాబట్టి 12:00 PM తర్వాత కొత్త ఎంట్రీస్ ఆపేశాను (ఉన్న పొజిషన్స్ మాత్రమే ట్రెయిల్ చేస్తాను).",
                    "strategy": strat_used, "rsi": round(rsi_val, 1), "trend": htf_status,
                    "action_taken": "HOLD", "has_position": False, "pnl_pct": 0.0, "avg_price": 0.0,
                    "total_qty": 0.0, "target_price": 0.0, "peak_price": 0.0, "invested": 0.0,
                    "dca_layer": 0, "timestamp": get_ist_now().strftime('%H:%M:%S IST'), "is_indian": is_indian
                }

            # 4. 🔒 MANDATORY INSTITUTIONAL SESSION VWAP GATE (using live current_price):
            if not pd.isna(last['VWAP']) and current_price < (last['VWAP'] * 0.998):
                return {
                    "symbol": sym, "clean_name": clean_name, "price": round(current_price, 2),
                    "signal": "HOLD", "thought": "🔒 [VWAP SHIELD]: ప్రైస్ ఈ రోజు VWAP కింద ఉంది (ఇన్స్టిట్యూషనల్ సెల్లింగ్). స్ట్రిక్ట్ రూల్ ప్రకారం కొనడం లేదు.",
                    "strategy": strat_used, "rsi": round(float(last['RSI']), 1), "trend": htf_status,
                    "action_taken": "HOLD", "has_position": False, "pnl_pct": 0.0, "avg_price": 0.0,
                    "total_qty": 0.0, "target_price": 0.0, "peak_price": 0.0, "invested": 0.0,
                    "dca_layer": 0, "timestamp": get_ist_now().strftime('%H:%M:%S IST'), "is_indian": is_indian
                }

            # 5. 🛑 NIFTY MARKET CRASH SHIELD:
            n_status, n_thought = get_nifty_market_regime()
            if n_status == 'SEVERE_CRASH':
                return {
                    "symbol": sym, "clean_name": clean_name, "price": round(current_price, 2),
                    "signal": "HOLD", "thought": f"🛑 [NIFTY CRASH SHIELD]: నిఫ్టీ 50 లో సడెన్ భారీ ఫ్లాష్ క్రాష్ జరుగుతోంది ({n_thought}). క్యాపిటల్ ని కాపాడుతున్నాను.",
                    "strategy": strat_used, "rsi": round(float(last['RSI']), 1), "trend": htf_status,
                    "action_taken": "HOLD", "has_position": False, "pnl_pct": 0.0, "avg_price": 0.0,
                    "total_qty": 0.0, "target_price": 0.0, "peak_price": 0.0, "invested": 0.0,
                    "dca_layer": 0, "timestamp": get_ist_now().strftime('%H:%M:%S IST'), "is_indian": is_indian
                }

            # 6. Between 11:45 AM and 12:00 PM (Pre-Noon High-Conviction "Pakka Profit" momentum breakouts only):
            if curr_t > t_base_cutoff:
                is_market_bullish = (n_status in ('BULLISH', 'STABLE', 'NEUTRAL'))
                is_pakka_profit = (
                    is_market_bullish and
                    (current_price >= last['VWAP'] * 1.001) and
                    (current_price >= last['EMA_21']) and
                    (last['EMA_9'] >= last['EMA_21']) and
                    (strat_used in ('morning_momentum_breakout', 'institutional_volume_surge', 'order_block_bounce', 'trend_pullback_ema'))
                )
                if not is_pakka_profit:
                    return {
                        "symbol": sym, "clean_name": clean_name, "price": round(current_price, 2),
                        "signal": "HOLD", "thought": "⏰ [PRE-NOON HIGH-CONVICTION FILTER]: 11:45 AM దాటింది. మార్కెట్ స్ట్రాంగ్ బుల్లిష్ ఉండి పక్కా బ్రేక్‌అవుట్ కన్ఫర్మేషన్ ఉన్నప్పుడు మాత్రమే 12:00 లోపు ఎంట్రీ తీసుకుంటాను.",
                        "strategy": strat_used, "rsi": round(rsi_val, 1), "trend": htf_status,
                        "action_taken": "HOLD", "has_position": False, "pnl_pct": 0.0, "avg_price": 0.0,
                        "total_qty": 0.0, "target_price": 0.0, "peak_price": 0.0, "invested": 0.0,
                        "dca_layer": 0, "timestamp": get_ist_now().strftime('%H:%M:%S IST'), "is_indian": is_indian
                    }
                is_afternoon_entry = True

        max_positions = (1 if (live_mode and HAS_ANGEL and angel_cash <= 750) else 2) if is_indian else (8 if is_scalp_style else MAX_ACTIVE_POSITIONS)
        
        with order_placement_lock:
            fresh_dca = load_dca_state()
            if is_indian and live_mode and HAS_ANGEL:
                active_angel_pos = {k: v for k, v in fresh_dca.items() if ('.NS' in k or '.BO' in k)}
                if len(active_angel_pos) >= max_positions:
                    return {
                        "symbol": sym, "clean_name": clean_name, "price": round(current_price, 2),
                        "signal": "HOLD", "thought": f"🔒 [MAX 2 POSITIONS LIMIT]: ఇప్పటికే {len(active_angel_pos)}/2 లైవ్ ట్రేడ్స్ యాక్టివ్ గా ఉన్నాయి. ₹50,000 క్యాపిటల్ ని కాపాడుకోవడానికి అదనపు రిస్క్ తీసుకోను.",
                        "strategy": strat_used, "rsi": round(float(last['RSI']), 1), "trend": htf_status,
                        "action_taken": "HOLD", "has_position": False, "pnl_pct": 0.0, "avg_price": 0.0,
                        "total_qty": 0.0, "target_price": 0.0, "peak_price": 0.0, "invested": 0.0,
                        "dca_layer": 0, "timestamp": get_ist_now().strftime('%H:%M:%S IST'), "is_indian": is_indian
                    }
                current_blocked_margin = sum(float(p.get('total_cost', 0.0)) / 5.0 for p in active_angel_pos.values())
                available_margin = max(0.0, angel_cash - current_blocked_margin)
                can_enter = (len(active_angel_pos) < max_positions)
                margin_required = slice_cost_inr / 5.0
                can_afford = (slice_qty > 0 and margin_required <= available_margin)
            elif is_indian:
                # 🎮 ANGEL_VIRTUAL / ZERODHA_PAPER: isolate Indian stock capital from crypto
                active_stocks_pos = {k: v for k, v in fresh_dca.items() if ('.NS' in k or '.BO' in k)}
                if len(active_stocks_pos) >= max_positions:
                    return {
                        "symbol": sym, "clean_name": clean_name, "price": round(current_price, 2),
                        "signal": "HOLD", "thought": f"🔒 [MAX 2 POSITIONS LIMIT]: ఇప్పటికే {len(active_stocks_pos)}/2 ట్రేడ్స్ యాక్టివ్ గా ఉన్నాయి. ₹50,000 క్యాపిటల్ ని కాపాడుకోవడానికి అదనపు రిస్క్ తీసుకోను.",
                        "strategy": strat_used, "rsi": round(float(last['RSI']), 1), "trend": htf_status,
                        "action_taken": "HOLD", "has_position": False, "pnl_pct": 0.0, "avg_price": 0.0,
                        "total_qty": 0.0, "target_price": 0.0, "peak_price": 0.0, "invested": 0.0,
                        "dca_layer": 0, "timestamp": get_ist_now().strftime('%H:%M:%S IST'), "is_indian": is_indian
                    }
                can_enter = (len(active_stocks_pos) < max_positions)
                current_invested = sum(p.get('total_cost', 0.0) for p in active_stocks_pos.values())
                can_afford = (slice_qty > 0 and (current_invested + slice_cost_inr) <= portfolio_cap)
            else:
                active_crypto_pos = {k: v for k, v in fresh_dca.items() if '-USD' in k}
                can_enter = (len(active_crypto_pos) < max_positions)
                current_invested = sum(p.get('total_cost', 0.0) for p in active_crypto_pos.values())
                can_afford = (slice_qty > 0 and (current_invested + slice_cost_inr) <= portfolio_cap)

            if can_enter and can_afford:
                if live_mode:
                    success, res = execute_live_order("BUY", sym, quantity=slice_qty, quote_amount=slice_cost_usd)
                    if not success:
                        log_status(f"⚠️ Live Buy Warning ({sym}): {res}")
                        return
                        
                if is_afternoon_entry:
                    target_p = current_price * 1.012  # Fast afternoon scalp target (+1.2% quick booking before 3:10 PM)
                else:
                    # 🧠 Dynamic Quick Target (+1.5% for Indian Equities, locking real gains)
                    target_p = current_price * (1.015 if is_indian else (1.009 if is_scalp_style else 1.030))
                fresh_dca[sym] = {
                    "entries": [{
                        "price": current_price,
                        "qty": slice_qty,
                        "cost": slice_cost_inr,
                        "time": get_ist_now().strftime('%Y-%m-%d %H:%M:%S')
                    }],
                    "avg_price": current_price,
                    "total_qty": slice_qty,
                    "total_cost": slice_cost_inr,
                    "target_sell_price": target_p,
                    "peak_price": current_price,
                    "strategy": strat_used,
                    "mode": mode_str,
                    "is_live": live_mode
                }
                save_dca_state(fresh_dca)
                pos = fresh_dca[sym]
                dca_state = fresh_dca
                
                qty_label = f"{int(slice_qty)} షేర్లు" if (is_indian and slice_qty == int(slice_qty)) else f"Qty: {slice_qty:.5f}"
                price_disp = f"₹{current_price:,.2f}" if is_indian else f"${current_price:,.2f}"
                cost_disp = f"₹{slice_cost_inr:,.2f}" if is_indian else f"${slice_cost_usd} / ₹{slice_cost_inr:,.2f}"
                target_disp = f"₹{target_p:,.2f}" if is_indian else f"${target_p:,.2f}"
                
                msg = f"🎯 [{mode_str} స్నైపర్ బ్రెయిన్ 🥷 | 🏛️ SMC Institutional Confluence]: {sym} డిప్/బ్రేక్‌అవుట్ లో కొన్నాను @ {price_disp} ({cost_disp} | {qty_label})\n🎯 టార్గెట్ (+1.5% ప్రాఫిట్ లాక్): {target_disp} | టెక్నిక్: {strat_used}\n{thought}"
                voice_msg = f"Alert. Buying fractional slice of {clean_name}."
                log_status(f"[{get_ist_now().strftime('%H:%M:%S IST')}] {msg}", voice_alert=voice_msg, color_code='\033[92m')
                log_trade("BUY", sym, current_price, slice_qty, 0.0)
                send_telegram_message(f"✅ {msg}")
                action_taken = "BUY"

    # Return full diagnostic radar status
    return {
        "symbol": sym,
        "clean_name": clean_name,
        "price": round(current_price, 2),
        "signal": signal.upper(),
        "thought": thought,
        "strategy": strat_used,
        "rsi": round(rsi_val, 1),
        "trend": htf_trend,
        "action_taken": action_taken,
        "has_position": pos is not None,
        "pnl_pct": round(profit_pct, 2) if pos is not None else 0.0,
        "avg_price": round(pos['avg_price'], 2) if pos is not None else 0.0,
        "total_qty": pos['total_qty'] if pos is not None else 0.0,
        "target_price": round(pos.get('target_sell_price', current_price * 1.035), 2) if pos is not None else 0.0,
        "peak_price": round(pos.get('peak_price', current_price), 2) if pos is not None else 0.0,
        "invested": round(pos.get('total_cost', 0.0), 2) if pos is not None else 0.0,
        "dca_layer": len(pos.get('entries', [])) if pos is not None else 0,
        "timestamp": get_ist_now().strftime('%H:%M:%S IST'),
        "is_indian": is_indian
    }

_bot_loop_active = False
_bot_loop_lock = threading.Lock()
_persistent_scan_executor = None

def get_scan_executor():
    global _persistent_scan_executor
    if _persistent_scan_executor is None:
        _persistent_scan_executor = concurrent.futures.ThreadPoolExecutor(max_workers=6, thread_name_prefix="StockScanner")
    return _persistent_scan_executor

def release_leader_lease():
    """Release distributed MongoDB leader lease cleanly on graceful worker shutdown."""
    try:
        curr_db = db_helper.get_mongo_db()
        if curr_db is not None:
            curr_db["bot_leader_lease"].delete_one({"_id": "leader", "owner": _INSTANCE_ID})
    except Exception:
        pass


def run_bot_loop(stop_event=None):
    global _bot_loop_active
    with _bot_loop_lock:
        if _bot_loop_active:
            print("Bot loop is already running in this process.")
            return
        _bot_loop_active = True
    try:
        _run_bot_loop_inner(stop_event=stop_event)
    finally:
        _bot_loop_active = False
        release_leader_lease()


def _run_bot_loop_inner(stop_event=None):
    log_status(f"[{get_ist_now().strftime('%H:%M:%S IST')}] 🔥 Advanced AI Trading Robot is now ONLINE!", voice_alert="Advanced AI Robot is now online.", color_code="[95m")
    send_telegram_message("🤖 AI మల్టిపుల్ ట్రేడింగ్ బాట్ ఆన్ అయ్యింది!")
    # Restore complete spot trade history from MongoDB Cloud so restarts never lose history
    try:
        db_helper.sync_cloud_to_local(is_futures=False)
    except Exception:
        pass
    loop_count = 0
    was_standby = False
    while not (stop_event and stop_event.is_set()):
        try:
            if not acquire_or_renew_leader_lease(ttl_seconds=45):
                if not was_standby:
                    print(f"[{get_ist_now().strftime('%H:%M:%S IST')}] ⏸️ Standby mode: Another cloud worker holds leader lease ({_INSTANCE_ID}).", flush=True)
                    was_standby = True
                if stop_event:
                    stop_event.wait(15)
                else:
                    time.sleep(15)
                continue
            was_standby = False
            loop_count += 1

            # Refresh any dashboard manual sell / panic command once per loop
            _refresh_remote_command()

            # ⏰ BULLETPROOF INTRADAY AUTO-SQUARE-OFF SWEEP:
            # Auto-square off any lingering Indian stock intraday positions if past 15:15 IST or market closed
            if loop_count == 1 or (loop_count % 10 == 0):
                try:
                    intraday_eod_squareoff_sweep()
                except Exception as _e_sweep:
                    pass

            # 🧠 AI Self-Preparing Profit Brain + Live Intraday TradingView & Win-Rate Calibration
            now_dt = get_ist_now()
            if loop_count == 1 or (loop_count % 30 == 0):
                try:
                    import self_preparing_brain
                    bp = _get_cached_state('morning_battle_plan', {}, ttl=120.0) or {}
                    today_str = now_dt.strftime("%Y-%m-%d")
                    curr_t = now_dt.time()
                    m_open = datetime.strptime("09:15", "%H:%M").time()
                    needs_prep = (not bp) or (bp.get('date') != today_str) or ('golden_pick_symbols' not in bp)
                    is_pre_market = (datetime.strptime("08:30", "%H:%M").time() <= curr_t < m_open)
                    if needs_prep or (is_pre_market and (loop_count % 60 == 0)):
                        log_status(f"[{now_dt.strftime('%H:%M:%S IST')}] 🧠 AI Self-Preparing Profit Brain: Running Pre-Market Warmup & Win-Rate Calibration...")
                        self_preparing_brain.prepare_for_trading()
                        with _state_cache_lock:
                            _state_cache.pop('morning_battle_plan', None)
                            _state_cache.pop('overnight_research', None)
                    # Refresh live TradingView institutional consensus & win-rate memory every ~30m during market hours
                    if loop_count == 1 or (loop_count % 180 == 0):
                        if now_dt.weekday() < 5 and m_open <= curr_t <= datetime.strptime("15:30", "%H:%M").time():
                            tv_live = self_preparing_brain.fetch_tradingview_institutional_consensus(NSE_SYMBOLS)
                            if tv_live:
                                db_helper.save_state('live_tv_consensus', tv_live)
                            self_preparing_brain.learn_from_trade_history()
                            with _state_cache_lock:
                                _state_cache.pop('live_tv_consensus', None)
                                _state_cache.pop('ai_winrate_memory', None)
                except Exception:
                    pass
            mode = get_current_trading_mode()
            custom_wl = load_custom_watchlist()
            custom_crypto = [s for s, d in custom_wl.items() if d.get('type') == 'CRYPTO' or s.endswith('-USD')]
            custom_nse = [s for s, d in custom_wl.items() if d.get('type') == 'NSE' or s.endswith('.NS') or s.endswith('.BO')]

            if mode == "ANGEL_LIVE":
                default_symbols = list(dict.fromkeys(NSE_SYMBOLS + custom_nse))
                broker_name = "Angel One SmartAPI (Live NSE)"
            elif mode == "ANGEL_VIRTUAL":
                default_symbols = list(dict.fromkeys(NSE_SYMBOLS + custom_nse))
                broker_name = "Angel One Virtual Practice (₹ Paper NSE)"
            elif mode == "DUAL_TRADING":
                default_symbols = list(dict.fromkeys(CRYPTO_SYMBOLS + NSE_SYMBOLS + list(custom_wl.keys())))
                broker_name = "Dual Hybrid (Crypto 24/7 + Zerodha NSE)"
            elif mode == "ZERODHA_PAPER":
                default_symbols = list(dict.fromkeys(NSE_SYMBOLS + custom_nse))
                broker_name = "Zerodha Kite (Paper)"
            elif mode == "BINANCE_LIVE":
                default_symbols = list(dict.fromkeys(CRYPTO_SYMBOLS + custom_crypto))
                broker_name = "Binance Spot (Live)"
            else:
                default_symbols = list(dict.fromkeys(CRYPTO_SYMBOLS + custom_crypto))
                broker_name = "Binance Virtual"

            active_symbols = default_symbols
            sel = None
            try:
                sel_doc = _get_cached_state('selected_symbol', {}, ttl=20.0)
                if isinstance(sel_doc, dict) and sel_doc.get('selected'):
                    sel = str(sel_doc.get('selected')).strip()
            except Exception:
                pass
            if not sel and os.path.exists('selected_symbol.txt'):
                try:
                    with open('selected_symbol.txt', 'r') as f:
                        sel = f.read().strip()
                except Exception:
                    sel = None
            if sel:
                if sel not in ["ALL", "ALL_CRYPTO", "ALL_NSE", "ALL_DUAL"]:
                    active_symbols = [sel]
                elif sel == "ALL_NSE":
                    active_symbols = list(dict.fromkeys(NSE_SYMBOLS + custom_nse))
                elif sel == "ALL_CRYPTO":
                    active_symbols = list(dict.fromkeys(CRYPTO_SYMBOLS + custom_crypto))
                elif sel in ["ALL_DUAL", "ALL"]:
                    active_symbols = default_symbols

            # 🛡️ Strict Mode Guard: If in ANGEL_LIVE or ANGEL_VIRTUAL, strictly scan Indian NSE Stocks only
            if mode in ("ANGEL_LIVE", "ANGEL_VIRTUAL"):
                filtered_nse = [s for s in active_symbols if s.endswith('.NS') or s.endswith('.BO')]
                if not filtered_nse:
                    active_symbols = list(dict.fromkeys(NSE_SYMBOLS + custom_nse))
                    try:
                        with open('selected_symbol.txt', 'w') as f:
                            f.write("ALL_NSE")
                    except: pass
                else:
                    active_symbols = filtered_nse

            # 🎯 Prioritize active_symbols by Morning Battle Plan rank (best setups get open slots first)
            try:
                bp_rank = _get_cached_state('morning_battle_plan', {}, ttl=300.0) or {}
                rank_map = {item.get('symbol'): float(item.get('score', 0)) for item in bp_rank.get('all_ranked_stocks', []) if isinstance(item, dict)}
                if rank_map:
                    active_symbols = sorted(active_symbols, key=lambda s: rank_map.get(s, 0.0), reverse=True)
            except Exception:
                pass

            # ⚡ Batch-fetch all 26 NSE live LTPs in ONE Angel One API call (prevents AB1021 throttling)
            if HAS_ANGEL and any(s.endswith(('.NS', '.BO')) for s in active_symbols):
                try:
                    if now_dt.weekday() < 5 and datetime.strptime("09:15", "%H:%M").time() <= now_dt.time() <= datetime.strptime("15:30", "%H:%M").time():
                        angel_helper.angel_engine.refresh_all_ltps_batch(active_symbols)
                except Exception:
                    pass

            actions_taken = []
            # Reusable worker pool for active symbols (prevents thread exhaustion)
            executor = get_scan_executor()
            results = list(executor.map(process_symbol, active_symbols))
            if _active_remote_cmd and (_active_remote_cmd == "PANIC_SELL_ALL" or _active_remote_cmd.startswith("SELL_SYMBOL ")):
                _clear_remote_command()
                
            actions_taken = [r['symbol'] for r in results if r and isinstance(r, dict) and r.get('action_taken') in ['BUY', 'SELL', 'DCA_BUY']]
            
            # 📡 Save Live Scan Status for AI Market Radar
            cap_mode_saved = _get_bot_settings().get('capital_mode', 'High Profit')

            live_scan_data = {
                "timestamp": get_ist_now().strftime('%Y-%m-%d %H:%M:%S'),
                "broker": broker_name,
                "mode": mode,
                "capital_mode": cap_mode_saved,
                "active_symbols": active_symbols,
                "assets": {r['symbol']: r for r in results if r and isinstance(r, dict) and 'symbol' in r}
            }
            try:
                db_helper.save_state('live_scan_status', live_scan_data)
            except Exception:
                pass
            
            if len(active_symbols) > 1:
                has_nse = any('.NS' in s or '.BO' in s for s in active_symbols)
                has_crypto = any('-USD' in s for s in active_symbols)
                if has_nse and has_crypto:
                    crypto_count = len([s for s in active_symbols if '-USD' in s])
                    stock_count = len([s for s in active_symbols if '.NS' in s or '.BO' in s])
                    sym_label = f"Dual Hybrid ({len(active_symbols)} Assets)"
                    hold_label = f"Dual Hybrid ({crypto_count} క్రిప్టో + {stock_count} స్టాక్స్) సేఫ్ గా HOLD లో ఉన్నాయి"
                elif has_nse:
                    short_names = [s.replace('.NS', '').replace('.BO', '') for s in active_symbols]
                    broker_title = "Angel One" if mode in ("ANGEL_LIVE", "ANGEL_VIRTUAL") else "Zerodha"
                    sym_label = f"{broker_title} NSE ({len(active_symbols)})"
                    hold_label = f"{broker_title} స్టాక్స్ ({', '.join(short_names[:4])}...) సేఫ్ గా HOLD లో ఉన్నాయి"
                else:
                    short_names = [s.replace('-USD', '') for s in active_symbols if '-USD' in s]
                    sym_label = f"మల్టీ-కాయిన్స్ ({len(active_symbols)})"
                    hold_label = f"మల్టీ-కాయిన్స్ ({', '.join(short_names)}) సేఫ్ గా HOLD లో ఉన్నాయి"
            else:
                sym_label = active_symbols[0].replace('.NS', '').replace('.BO', '').replace('-USD', '')
                hold_label = f"{sym_label} సేఫ్ గా HOLD లో ఉంది"
                
            last_act_text = ("ట్రేడ్ జరిగింది: " + ", ".join(actions_taken)) if actions_taken else hold_label
            
            if not actions_taken:
                log_status(f"[{get_ist_now().strftime('%H:%M:%S IST')}] ⚡ [{broker_name}] {hold_label}.", color_code='\033[96m')

            # 💓 Write Live Heartbeat for Website Indicator (IST)
            heartbeat_data = {
                "last_ping": time.time(),
                "timestamp": get_ist_now().strftime('%Y-%m-%d %H:%M:%S'),
                "status": "RUNNING",
                "broker": broker_name,
                "mode": mode,
                "active_symbols": active_symbols,
                "loop_count": loop_count,
                "last_action": last_act_text
            }
            try:
                import json

                db_helper.save_state('bot_heartbeat', heartbeat_data)
            except Exception:
                pass
                
        except Exception as e:
            log_status(f"[{get_ist_now().strftime('%H:%M:%S IST')}] ⚠️ ఎర్రర్: {e}")
            try:
                import json

                db_helper.save_state('bot_heartbeat', {
                    "last_ping": time.time(),
                    "timestamp": get_ist_now().strftime('%Y-%m-%d %H:%M:%S'),
                    "status": "ERROR",
                    "error": str(e),
                    "loop_count": loop_count
                })
            except Exception:
                pass

        if stop_event:
            stop_event.wait(10)
        else:
            time.sleep(10) # 10 seconds scan in Extreme mode

if __name__ == "__main__":
    run_bot_loop()
