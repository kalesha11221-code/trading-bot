import os
import db_helper
import time
import ml_brain
import json
import socket
import uuid
import urllib.request
import xml.etree.ElementTree as ET
import threading
import pandas as pd
import numpy as np
from datetime import datetime, timezone, timedelta

try:
    import angel_helper
    HAS_ANGEL = True
except Exception:
    angel_helper = None
    HAS_ANGEL = False

IST = timezone(timedelta(hours=5, minutes=30))


def get_ist_now():
    """Returns current datetime in Indian Standard Time (IST)."""
    return datetime.now(IST)


# ══════════════════════════════════════════════════════════════
# 🏛️ DUAL-MARKET INSTITUTIONAL AI FUTURES ENGINE (5x SIMULATOR)
# ══════════════════════════════════════════════════════════════
CRYPTO_FUTURES_SYMBOLS = ["BTC-USD", "ETH-USD", "SOL-USD", "BNB-USD", "DOGE-USD", "XRP-USD"]
BASE_NSE_FUTURES_SYMBOLS = [
    "^NSEI", "^NSEBANK", "RELIANCE.NS", "SBIN.NS", "BEL.NS",
    "PNB.NS", "TATASTEEL.NS", "IDFCFIRSTB.NS", "BHEL.NS", "ITC.NS"
]
NSE_FUTURES_SYMBOLS = list(BASE_NSE_FUTURES_SYMBOLS)
FUTURES_SYMBOLS = CRYPTO_FUTURES_SYMBOLS

LEVERAGE = 5
MARGIN_PER_TRADE = 5000.0  # ₹5,000 simulated margin per position (Zero Real Cash Risk)
MAX_POSITIONS = 2
USD_TO_INR = 84.5

STATE_FILE = 'fo_state.json'
LOG_FILE = 'fo_trades_log.csv'

file_lock = threading.Lock()
_cache_lock = threading.Lock()
_FO_INSTANCE_ID = f"fo-{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
btc_regime_cache = {"trend": "NEUTRAL", "ret6": 0.0, "last_check": 0.0}
nifty_fut_cache = {"bias": "FLAT", "ret": 0.0, "last_check": 0.0}
_candle_cache = {}
_news_cache = {}
_ai_ctx_cache = {"ts": 0.0, "ctx": {}}


def acquire_or_renew_fo_leader_lease(ttl_seconds=45):
    """Atomic MongoDB leader lock for futures loop so Render and Streamlit never race on fo_state."""
    try:
        curr_db = db_helper.get_mongo_db()
        if curr_db is None:
            return True
        now_ts = time.time()
        new_exp = now_ts + ttl_seconds
        from pymongo import ReturnDocument
        doc = curr_db["bot_leader_lease"].find_one_and_update(
            {
                "_id": "futures_leader",
                "$or": [
                    {"owner": _FO_INSTANCE_ID},
                    {"expires_at": {"$lt": now_ts}},
                    {"expires_at": {"$exists": False}},
                ],
            },
            {
                "$set": {
                    "owner": _FO_INSTANCE_ID,
                    "expires_at": new_exp,
                    "updated_at": get_ist_now().strftime("%Y-%m-%d %H:%M:%S"),
                }
            },
            upsert=False,
            return_document=ReturnDocument.AFTER,
        )
        if doc and doc.get("owner") == _FO_INSTANCE_ID:
            return True
        if curr_db["bot_leader_lease"].find_one({"_id": "futures_leader"}) is None:
            curr_db["bot_leader_lease"].insert_one({
                "_id": "futures_leader",
                "owner": _FO_INSTANCE_ID,
                "expires_at": new_exp,
                "updated_at": get_ist_now().strftime("%Y-%m-%d %H:%M:%S"),
            })
            return True
        return False
    except Exception as e:
        if "E11000" in str(e) or "DuplicateKey" in str(e):
            return False
        return True


def init_files():
    with file_lock:
        if not os.path.exists(STATE_FILE):
            with open(STATE_FILE, 'w') as f:
                json.dump({}, f)
        db_helper.sync_cloud_to_local(is_futures=True)
        if not os.path.exists(LOG_FILE):
            with open(LOG_FILE, 'w') as f:
                f.write("Timestamp,Symbol,Action,Side,EntryPrice,ExitPrice,Margin,Leverage,Profit_INR\n")


def get_state():
    state = db_helper.get_state('fo_state')
    return state if isinstance(state, dict) else {}


def save_state(state):
    db_helper.save_state('fo_state', state)


def log_trade(sym, action, side, entry_p, exit_p, margin, lev, profit):
    with file_lock:
        timestamp = get_ist_now().strftime('%Y-%m-%d %H:%M:%S')
        trade_data = {
            'Timestamp': timestamp,
            'Symbol': sym,
            'Action': action,
            'Side': side,
            'EntryPrice': entry_p,
            'ExitPrice': exit_p,
            'Margin': margin,
            'Leverage': lev,
            'Profit_INR': profit
        }
        db_helper.log_trade_persistent(trade_data, is_futures=True)


def get_active_futures_mode():
    """Returns 'NSE_VIRTUAL' when Angel/Zerodha Indian mode is active, else 'CRYPTO_PAPER'."""
    try:
        c_mode = db_helper.get_state('trading_mode')
        c_str = str(c_mode.get('mode', c_mode) if isinstance(c_mode, dict) else c_mode or '').strip().lower()
        if c_str:
            if "angel" in c_str or "zerodha" in c_str:
                return "NSE_VIRTUAL"
            return "CRYPTO_PAPER"
    except Exception:
        pass
    if os.path.exists('trading_mode.txt'):
        try:
            with open('trading_mode.txt', 'r') as f:
                txt = f.read().strip().lower()
                if "angel" in txt or "zerodha" in txt:
                    return "NSE_VIRTUAL"
        except Exception:
            pass
    return "CRYPTO_PAPER"


def is_paper_trading_allowed():
    """Backwards-compatible check: Crypto 5x paper stays paused while Angel Indian mode is active."""
    return get_active_futures_mode() == "CRYPTO_PAPER"


def _is_nse_symbol(sym):
    return sym.endswith('.NS') or sym.endswith('.BO') or sym.startswith('^')


def _is_nse_market_open_now():
    now_ist = get_ist_now()
    if now_ist.weekday() > 4:
        return False
    curr_t = now_ist.time()
    return datetime.strptime("09:15", "%H:%M").time() <= curr_t <= datetime.strptime("15:30", "%H:%M").time()


def _get_futures_ai_context(force_refresh=False):
    """Loads Morning Golden Picks, TradingView 26-Ind Consensus, and Win-Rate Memory with 60s cache."""
    now_ts = time.time()
    with _cache_lock:
        if not force_refresh and (now_ts - _ai_ctx_cache["ts"]) < 60.0 and _ai_ctx_cache["ctx"]:
            return _ai_ctx_cache["ctx"]

    bp = db_helper.get_state('morning_battle_plan', {}) or {}
    tv = db_helper.get_state('live_tv_consensus', {}) or {}
    wr = db_helper.get_state('ai_winrate_memory', {}) or {}
    cfg = db_helper.get_state('bot_settings', {}) or {}

    strict_top3 = bool(cfg.get('strict_top3_only', False)) if isinstance(cfg, dict) else False
    top3_syms = [
        p.get('symbol') for p in bp.get('top_3_picks', [])
        if isinstance(p, dict) and p.get('symbol')
    ] if isinstance(bp, dict) else []
    gold_syms = list(bp.get('golden_pick_symbols', []) or []) if isinstance(bp, dict) else []
    active_gold = top3_syms if (strict_top3 and top3_syms) else (gold_syms or top3_syms)

    quarantined = set(str(x).upper() for x in (wr.get('quarantined_symbols', []) or [])) if isinstance(wr, dict) else set()
    boosts = wr.get('symbol_boosts', {}) if isinstance(wr, dict) and isinstance(wr.get('symbol_boosts'), dict) else {}

    ctx = {
        "regime": str(bp.get('regime', 'NEUTRAL')) if isinstance(bp, dict) else 'NEUTRAL',
        "golden_symbols": active_gold,
        "all_golden_symbols": gold_syms or top3_syms,
        "top3_symbols": top3_syms,
        "tv_map": tv if isinstance(tv, dict) else {},
        "quarantined": quarantined,
        "symbol_boosts": boosts,
    }
    with _cache_lock:
        _ai_ctx_cache["ts"] = now_ts
        _ai_ctx_cache["ctx"] = ctx
    return ctx


def get_active_nse_futures_symbols():
    """Combines Indices + Today's Golden Picks + Base NSE liquid bellwethers (capped at 14)."""
    ctx = _get_futures_ai_context()
    ordered = ["^NSEI", "^NSEBANK"]
    for s in ctx.get("golden_symbols", []) + BASE_NSE_FUTURES_SYMBOLS:
        if s and s not in ordered:
            ordered.append(s)
    return ordered[:14]


def _get_futures_news_sentiment(sym):
    """Lightweight cached Google News RSS polarity score (-3..+3)."""
    now_ts = time.time()
    with _cache_lock:
        cached = _news_cache.get(sym)
        if cached and (now_ts - cached[0]) < 900.0:
            return cached[1]
    score = 0
    try:
        clean_name = sym.replace('.NS', '').replace('.BO', '').replace('^', '').replace('-USD', '')
        if clean_name == 'NSEI':
            query = "Nifty 50 share market India"
        elif clean_name == 'NSEBANK':
            query = "Bank Nifty stock market India"
        elif _is_nse_symbol(sym):
            query = f"{clean_name} NSE share stock India"
        else:
            query = f"{clean_name} crypto market news"
        url = f"https://news.google.com/rss/search?q={query.replace(' ', '+')}&hl=en-US&gl=US&ceid=US:en"
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            root = ET.fromstring(resp.read())
        pos_w = ('surge', 'soar', 'bull', 'rally', 'profit', 'gain', 'buy', 'breakout', 'upgrade', 'high')
        neg_w = ('crash', 'fall', 'bear', 'drop', 'loss', 'sell', 'plunge', 'downgrade', 'slump', 'warning')
        for item in root.findall('.//item')[:4]:
            t_el = item.find('title')
            title = (t_el.text or '').lower() if t_el is not None else ''
            score += sum(1 for w in pos_w if w in title)
            score -= sum(1 for w in neg_w if w in title)
        score = max(-3, min(3, score))
    except Exception:
        score = 0
    with _cache_lock:
        _news_cache[sym] = (now_ts, score)
    return score


def _compute_adx_rsi_indicators(df, session_vwap=False):
    d = df.copy()
    d['EMA_9'] = d['close'].ewm(span=9, adjust=False).mean()
    d['EMA_21'] = d['close'].ewm(span=21, adjust=False).mean()
    d['EMA_50'] = d['close'].ewm(span=50, adjust=False).mean()
    d['EMA_80'] = d['close'].ewm(span=80, adjust=False).mean()
    d['EMA_200'] = d['close'].ewm(span=200, adjust=False).mean()

    tp = (d['high'] + d['low'] + d['close']) / 3.0
    if session_vwap and 'timestamp' in d.columns:
        ts_dates = pd.to_datetime(d['timestamp']).dt.date
        tp_v = tp * d['volume']
        c_tv = tp_v.groupby(ts_dates).cumsum()
        c_v = d['volume'].groupby(ts_dates).cumsum()
        d['VWAP'] = np.where(c_v > 0, c_tv / (c_v + 1e-9), d['close'])
    else:
        d['VWAP'] = (tp * d['volume']).rolling(32, min_periods=5).sum() / (d['volume'].rolling(32, min_periods=5).sum() + 1e-9)

    delta = d['close'].diff()
    gain = delta.where(delta > 0, 0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.where(delta < 0, 0)).ewm(alpha=1 / 14, adjust=False).mean()
    d['RSI'] = 100 - (100 / (1 + gain / (loss + 1e-9)))
    d['Vol_MA'] = d['volume'].rolling(20, min_periods=5).mean()

    hl = d['high'] - d['low']
    hc = (d['high'] - d['close'].shift(1)).abs()
    lc = (d['low'] - d['close'].shift(1)).abs()
    tr = pd.concat([hl, hc, lc], axis=1).max(axis=1)
    d['ATR'] = tr.rolling(14, min_periods=5).mean().fillna(0.0)
    pdm = np.where((d['high'].diff() > -d['low'].diff()) & (d['high'].diff() > 0), d['high'].diff(), 0.0)
    ndm = np.where((-d['low'].diff() > d['high'].diff()) & (-d['low'].diff() > 0), -d['low'].diff(), 0.0)
    trs = pd.Series(tr, index=d.index).rolling(14).mean() + 1e-9
    pdi = 100 * (pd.Series(pdm, index=d.index).rolling(14).mean() / trs)
    ndi = 100 * (pd.Series(ndm, index=d.index).rolling(14).mean() / trs)
    dx = 100 * (pdi - ndi).abs() / (pdi + ndi + 1e-9)
    d['ADX'] = dx.rolling(14).mean().fillna(0.0)
    return ml_brain.detect_smc_features(d)


def _inject_angel_live_ltp(df, sym):
    """Overlay zero-delay Angel One cached LTP onto the latest candle during live NSE market hours."""
    if df.empty or not HAS_ANGEL or sym.startswith('^') or not _is_nse_symbol(sym):
        return df
    if not _is_nse_market_open_now():
        return df
    try:
        ltp = angel_helper.angel_engine.get_live_ltp(sym, cache_only=True)
        if ltp and ltp > 0:
            df = df.copy()
            idx_last = df.index[-1]
            df.at[idx_last, 'close'] = float(ltp)
            df.at[idx_last, 'high'] = max(float(df.at[idx_last, 'high']), float(ltp))
            df.at[idx_last, 'low'] = min(float(df.at[idx_last, 'low']), float(ltp))
    except Exception:
        pass
    return df


def fetch_binance_data(sym, interval='15m', limit=450):
    """
    Fetches IST-normalized candlestick data with short rate-limit cache:
    - Crypto: Binance Public API (15m) with Yahoo v8 fallback.
    - NSE Stocks/Indices: Yahoo Finance v8 (5m/15d) + Angel One SmartAPI 5m candle fallback & live LTP overlay.
    """
    is_nse = _is_nse_symbol(sym)
    ttl = (25.0 if _is_nse_market_open_now() else 120.0) if is_nse else 20.0
    c_key = (sym, interval, int(limit))
    now_ts = time.time()

    with _cache_lock:
        cached = _candle_cache.get(c_key)
        if cached and (now_ts - cached[0]) < ttl:
            return _inject_angel_live_ltp(cached[1], sym)

    df_out = pd.DataFrame()

    # 1. Binance Direct API (Crypto only)
    if not is_nse:
        try:
            coin = sym.replace('-USD', '')
            binance_pair = f'{coin}USDT'
            url = f'https://api.binance.com/api/v3/klines?symbol={binance_pair}&interval={interval}&limit={limit}'
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=4) as resp:
                data = json.loads(resp.read().decode())
                rows = [
                    {
                        'timestamp': datetime.fromtimestamp(k[0] / 1000.0, IST).replace(tzinfo=None),
                        'open': float(k[1]), 'high': float(k[2]),
                        'low': float(k[3]), 'close': float(k[4]), 'volume': float(k[5])
                    }
                    for k in data
                ]
                df_tmp = pd.DataFrame(rows)
                if not df_tmp.empty and len(df_tmp) >= 35:
                    df_out = df_tmp
        except Exception:
            pass

    # 2. Yahoo Finance v8 (IST timestamps, aligned 5m/15d for NSE or 15m/10d for Crypto)
    if df_out.empty:
        try:
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
                'Accept': 'application/json'
            }
            y_int = '5m' if is_nse else ('15m' if interval == '15m' else '5m')
            y_rng = '15d' if is_nse else '10d'
            url = f'https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval={y_int}&range={y_rng}'
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=5) as resp:
                res = json.loads(resp.read().decode())
                chart = res['chart']['result'][0]
                timestamps = chart.get('timestamp', [])
                quote = chart['indicators']['quote'][0]
                if timestamps and 'close' in quote:
                    rows = []
                    for i, ts_val in enumerate(timestamps):
                        c = quote['close'][i]
                        if c is not None:
                            rows.append({
                                'timestamp': datetime.fromtimestamp(ts_val, IST).replace(tzinfo=None),
                                'open': float(quote.get('open', [c])[i] or c),
                                'high': float(quote.get('high', [c])[i] or c),
                                'low': float(quote.get('low', [c])[i] or c),
                                'close': float(c),
                                'volume': float(quote.get('volume', [0.0])[i] or 0.0)
                            })
                    df_tmp = pd.DataFrame(rows)
                    if not df_tmp.empty and len(df_tmp) >= 35:
                        df_out = df_tmp.tail(max(limit, 450)).reset_index(drop=True)
        except Exception:
            pass

    # 3. Official Angel One SmartAPI 5m candle fallback (for NSE equities if Yahoo throttled)
    if df_out.empty and is_nse and HAS_ANGEL and not sym.startswith('^'):
        try:
            a_df = angel_helper.angel_engine.get_live_candles(sym, interval='FIVE_MINUTE')
            if a_df is not None and not a_df.empty and len(a_df) >= 35:
                a_df = a_df.copy()
                a_df['timestamp'] = pd.to_datetime(a_df['timestamp']).dt.tz_localize(None)
                df_out = a_df.tail(max(limit, 450)).reset_index(drop=True)
        except Exception:
            pass

    if not df_out.empty:
        with _cache_lock:
            _candle_cache[c_key] = (now_ts, df_out.copy())
        return _inject_angel_live_ltp(df_out, sym)

    return pd.DataFrame()


def get_btc_macro_trend():
    """Checks Bitcoin 15m Mother Market trend & 6-bar return with 60s cache."""
    global btc_regime_cache
    now_t = time.time()
    if now_t - btc_regime_cache["last_check"] < 60:
        return btc_regime_cache["trend"]

    try:
        btc_df = fetch_binance_data("BTC-USD", interval="15m", limit=220)
        if not btc_df.empty and len(btc_df) >= 55:
            btc_close = float(btc_df['close'].iloc[-1])
            ema_21 = float(btc_df['close'].ewm(span=21, adjust=False).mean().iloc[-1])
            ema_50 = float(btc_df['close'].ewm(span=50, adjust=False).mean().iloc[-1])
            ret6 = ((btc_close / float(btc_df['close'].iloc[-7])) - 1.0) * 100.0 if len(btc_df) >= 8 else 0.0

            if btc_close > ema_21 and ema_21 > ema_50:
                btc_regime_cache["trend"] = "BULLISH"
            elif btc_close < ema_21 and ema_21 < ema_50:
                btc_regime_cache["trend"] = "BEARISH"
            else:
                btc_regime_cache["trend"] = "NEUTRAL"
            btc_regime_cache["ret6"] = round(ret6, 3)
            btc_regime_cache["last_check"] = now_t
    except Exception:
        pass
    return btc_regime_cache["trend"]


def get_nifty_futures_bias():
    """Computes NIFTY 50 Opening Range (30m) + EMA 9/21/200 alignment with 60s cache."""
    global nifty_fut_cache
    now_t = time.time()
    if now_t - nifty_fut_cache["last_check"] < 60:
        return nifty_fut_cache["bias"], nifty_fut_cache["ret"]

    try:
        ndf = fetch_binance_data("^NSEI", interval="5m", limit=450)
        if not ndf.empty and len(ndf) >= 100:
            ndf = _compute_adx_rsi_indicators(ndf, session_vwap=True)
            today_d = get_ist_now().date()
            ts_series = pd.to_datetime(ndf['timestamp'])
            n_day = ndf[ts_series.dt.date == today_d]
            if len(n_day) >= 6:
                orb_bars = min(9, len(n_day))
                n_open = float(n_day['open'].iloc[0])
                n_close = float(n_day['close'].iloc[-1])
                n_ret = ((n_close - n_open) / n_open) * 100.0 if n_open > 0 else 0.0
                orb_h = float(n_day['high'].iloc[:orb_bars].max())
                orb_l = float(n_day['low'].iloc[:orb_bars].min())
                n_last = ndf.iloc[-1]
                if n_close > orb_h and n_last['EMA_9'] > n_last['EMA_21'] and (n_close > n_last['EMA_200'] or n_ret >= 0.15) and n_ret >= 0.06:
                    bias = "BULL"
                elif n_close < orb_l and n_last['EMA_9'] < n_last['EMA_21'] and (n_close < n_last['EMA_200'] or n_ret <= -0.15) and n_ret <= -0.06:
                    bias = "BEAR"
                else:
                    bias = "FLAT"
                nifty_fut_cache = {"bias": bias, "ret": round(n_ret, 3), "last_check": now_t}
                return bias, round(n_ret, 3)
    except Exception:
        pass
    return "FLAT", 0.0


def _score_confluence_common(side, sym, ml_prob, smc_bias, news_score, adx_val, vol_surge, smc_dir_hit, rs_val, tv_sig="", is_golden=False, win_boost=0, macro_aligned=True):
    """Unified Institutional AI scoring model (0..10) across NSE and Crypto Futures."""
    score = 3.0  # Base trend/VWAP/EMA structure met
    notes = []

    if adx_val >= 25.0:
        score += 1.0
        notes.append(f"ADX {adx_val:.1f}")
    elif adx_val >= 20.0:
        score += 0.5
        notes.append(f"ADX {adx_val:.1f}")

    if vol_surge:
        score += 1.0
        notes.append("VolSurge")
    if smc_dir_hit:
        score += 0.8
        notes.append("5m-SMC")

    if macro_aligned:
        score += 1.2
        notes.append("MacroAligned")
    elif abs(rs_val) >= 0.25:
        score += 0.5
        notes.append(f"RS {rs_val:+.2f}%")

    if side == "LONG":
        if ml_prob >= 0.56:
            score += 1.5
            notes.append(f"ML {ml_prob*100:.0f}%")
        elif ml_prob >= 0.50:
            score += 0.8
            notes.append(f"ML {ml_prob*100:.0f}%")
        elif ml_prob < 0.46:
            score -= 0.5
        if smc_bias == "BULLISH":
            score += 1.0
            notes.append("1H-SMC:BULL")
        if "STRONG BUY" in tv_sig or tv_sig == "BUY 🟢":
            score += 1.0
            notes.append("TV:BUY")
        if news_score >= 1:
            score += 0.5
            notes.append("News+")
        if is_golden:
            score += 0.8
            notes.append("GoldenPick")
        if win_boost >= 8:
            score += 0.4
            notes.append("HighWR")
    else:
        bear_prob = 1.0 - ml_prob
        if bear_prob >= 0.56:
            score += 1.5
            notes.append(f"ML-Bear {bear_prob*100:.0f}%")
        elif bear_prob >= 0.50:
            score += 0.8
            notes.append(f"ML-Bear {bear_prob*100:.0f}%")
        elif bear_prob < 0.46:
            score -= 0.5
        if smc_bias == "BEARISH":
            score += 1.0
            notes.append("1H-SMC:BEAR")
        if "SELL" in tv_sig:
            score += 1.0
            notes.append("TV:SELL")
        if news_score <= -1:
            score += 0.5
            notes.append("News-")

    return round(min(10.0, max(0.0, score)), 1), notes


def _evaluate_nse_direction(side, sym, is_idx, current_price, vwap_val, vwap_dist_pct, orb_lvl, last,
                            adx_val, rsi_val, rs_alpha, s_ret, n_bias, vol_surge, smc_dir_hit,
                            candle_ok, ml_prob, smc_bias, tv_sig, news_score, is_quarantined,
                            is_golden, win_boost):
    """Evaluates symmetric LONG/SHORT NSE Futures entry rules without duplicating condition branches."""
    is_long = (side == "LONG")
    opp_bias = "BEAR" if is_long else "BULL"
    req_bias = "BULL" if is_long else "BEAR"

    ema_ok = (
        float(last['EMA_9']) > float(last['EMA_21'])
        and current_price > vwap_val
        and current_price > float(last['EMA_50'])
        and (is_idx or current_price > float(last['EMA_200']))
    ) if is_long else (
        float(last['EMA_9']) < float(last['EMA_21'])
        and current_price < vwap_val
        and current_price < float(last['EMA_50'])
        and (is_idx or current_price < float(last['EMA_200']))
    )
    rsi_ok = (46.0 <= rsi_val <= 72.0) if is_long else (28.0 <= rsi_val <= 54.0)
    if not (adx_val >= 20.0 and ema_ok and rsi_ok and candle_ok):
        return None

    orb_break = (current_price > orb_lvl * 1.0003) if is_long else (current_price < orb_lvl * 0.9997)
    trend_pull = (rs_alpha >= 0.20) if is_long else (rs_alpha <= -0.20)
    trigger_ok = orb_break if is_idx else ((vol_surge or smc_dir_hit) and (orb_break or trend_pull))
    if not trigger_ok:
        return None

    blocked = (
        n_bias == opp_bias
        or (is_idx and n_bias != req_bias)
        or (is_long and is_quarantined)
        or (not is_long and win_boost >= 8 and not (n_bias == 'BEAR' and 'SELL' in tv_sig))
        or (('SELL' in tv_sig) if is_long else ('BUY' in tv_sig))
        or (smc_bias == ('BEARISH' if is_long else 'BULLISH'))
        or ((ml_prob < 0.42) if is_long else (ml_prob > 0.58))
        or ((news_score <= -2) if is_long else (news_score >= 2))
        or (not is_idx and ((s_ret > 2.2 or vwap_dist_pct > 1.25) if is_long else (s_ret < -2.2 or vwap_dist_pct < -1.25)))
        or (not is_idx and ((rs_alpha < (0.0 if n_bias == 'BULL' else 0.25)) if is_long else (rs_alpha > (0.0 if n_bias == 'BEAR' else -0.25))))
    )
    if blocked:
        return None

    score, notes = _score_confluence_common(
        side, sym, ml_prob, smc_bias, news_score, adx_val,
        vol_surge, smc_dir_hit, rs_alpha, tv_sig=tv_sig,
        is_golden=(is_golden if is_long else False),
        win_boost=(win_boost if is_long else 0),
        macro_aligned=(n_bias == req_bias)
    )
    min_req = 5.8 if (n_bias == req_bias or is_idx) else 6.0
    if score < min_req:
        return None
    return score, f"NSE AI {side} [{score}/10 | {', '.join(notes)}]"


# ══════════════════════════════════════════════════════════════
# 🧠 INSTITUTIONAL AI FUTURES SIGNAL ENGINE (LONG + SHORT)
# ══════════════════════════════════════════════════════════════
def evaluate_futures_candidate(df, sym="BTC-USD"):
    """
    Dual-Market Quant + ML + SMC + TV Consensus Futures Signal Engine.
    Returns (signal, current_price, thesis, telemetry_dict).
    """
    empty_meta = {
        "symbol": sym, "price": 0.0, "signal": "HOLD", "ai_score": 0.0,
        "ml_prob": 0.50, "smc_bias": "NEUTRAL", "tv_signal": "N/A",
        "adx": 0.0, "rsi": 50.0, "rs_alpha": 0.0, "news_score": 0,
        "is_golden": False, "thesis": "Awaiting 100-bar trend baseline"
    }
    if df.empty or len(df) < 100:
        if not df.empty:
            empty_meta["price"] = float(df['close'].iloc[-1])
        return 'HOLD', empty_meta["price"], empty_meta["thesis"], empty_meta

    is_nse = _is_nse_symbol(sym)
    df = _compute_adx_rsi_indicators(df, session_vwap=is_nse)
    last = df.iloc[-1]
    prev = df.iloc[-2]
    current_price = float(last['close'])
    adx_val = float(last['ADX'])
    rsi_val = float(last['RSI'])
    vol_surge = (last['volume'] > last['Vol_MA'] * 1.15) if last['Vol_MA'] > 0 else False
    is_candle_bullish = (current_price > float(last['open'])) and (current_price >= float(prev['close']) * 0.9995)
    is_candle_bearish = (current_price < float(last['open'])) and (current_price <= float(prev['close']) * 1.0005)
    smc_bull = bool(last['fvg_bull'] == 1 or last['ob_bull'] == 1 or last['liquidity_sweep'] == 1)
    smc_bear = bool(last['fvg_bear'] == 1 or last['ob_bear'] == 1 or last['liquidity_sweep'] == -1)

    try:
        ml_prob = float(ml_brain.get_ml_probability(sym))
    except Exception:
        ml_prob = 0.50
    try:
        smc_1h = ml_brain.get_smc_analysis(sym)
        smc_bias = str(smc_1h.get("bias", "NEUTRAL"))
    except Exception:
        smc_bias = "NEUTRAL"
    news_score = _get_futures_news_sentiment(sym)

    meta = {
        "symbol": sym,
        "price": round(current_price, 2),
        "signal": "HOLD",
        "ai_score": 0.0,
        "ml_prob": round(ml_prob, 3),
        "smc_bias": smc_bias,
        "tv_signal": "N/A",
        "adx": round(adx_val, 1),
        "rsi": round(rsi_val, 1),
        "rs_alpha": 0.0,
        "news_score": news_score,
        "is_golden": False,
        "thesis": ""
    }

    if is_nse:
        now = get_ist_now()
        curr_t = now.time()
        clean_name = sym.replace('.NS', '').replace('.BO', '').upper()
        ai_ctx = _get_futures_ai_context()
        is_idx = sym.startswith('^')
        is_golden = (sym in ai_ctx.get("all_golden_symbols", [])) or is_idx
        is_quarantined = (not is_idx) and (clean_name in ai_ctx.get("quarantined", set()))
        win_boost = int(ai_ctx.get("symbol_boosts", {}).get(clean_name, 0) or 0)
        tv_entry = ai_ctx.get("tv_map", {}).get(clean_name, {})
        tv_sig = str(tv_entry.get("signal", "N/A")) if isinstance(tv_entry, dict) else "N/A"
        meta["tv_signal"] = tv_sig
        meta["is_golden"] = is_golden

        if curr_t < datetime.strptime("09:45", "%H:%M").time() or curr_t > datetime.strptime("14:30", "%H:%M").time():
            th = "Outside NSE 09:45-14:30 AI Futures Entry Window"
            meta["thesis"] = th
            return 'HOLD', current_price, th, meta

        ts_series = pd.to_datetime(df['timestamp'])
        day_s = df[ts_series.dt.date == now.date()]
        if len(day_s) < 6:
            th = "Forming 30m NSE Opening Range"
            meta["thesis"] = th
            return 'HOLD', current_price, th, meta

        orb_bars = min(9, len(day_s))
        n_bias, n_ret = get_nifty_futures_bias()
        orb_h = float(day_s['high'].iloc[:orb_bars].max())
        orb_l = float(day_s['low'].iloc[:orb_bars].min())
        s_open = float(day_s['open'].iloc[0])
        s_ret = ((current_price - s_open) / s_open) * 100.0 if s_open > 0 else 0.0
        rs_alpha = s_ret - n_ret
        meta["rs_alpha"] = round(rs_alpha, 2)
        vwap_val = float(last['VWAP'])
        vwap_dist_pct = ((current_price - vwap_val) / vwap_val) * 100.0 if vwap_val > 0 else 0.0

        for side_cand, orb_lvl, smc_hit, candle_ok in (
            ("LONG", orb_h, smc_bull, is_candle_bullish),
            ("SHORT", orb_l, smc_bear, is_candle_bearish),
        ):
            hit = _evaluate_nse_direction(
                side_cand, sym, is_idx, current_price, vwap_val, vwap_dist_pct, orb_lvl, last,
                adx_val, rsi_val, rs_alpha, s_ret, n_bias, vol_surge, smc_hit,
                candle_ok, ml_prob, smc_bias, tv_sig, news_score, is_quarantined,
                is_golden, win_boost,
            )
            if hit:
                sc_val, th = hit
                meta.update({"signal": side_cand, "ai_score": sc_val, "thesis": th})
                return side_cand, current_price, th, meta

        # Informative HOLD telemetry explaining exact status / active blocker
        if is_quarantined:
            hold_why = f"Quarantined for LONG (PastWR) | Nifty:{n_bias} | TV:{tv_sig} | ML:{ml_prob*100:.0f}%"
        elif 'SELL' in tv_sig and current_price > float(last['VWAP']):
            hold_why = f"TV SELL Caution Block | ML:{ml_prob*100:.0f}% | SMC:{smc_bias}"
        else:
            hold_why = f"Nifty:{n_bias} ({n_ret:+.2f}%) | ADX:{adx_val:.1f} | RSI:{rsi_val:.1f} | ML:{ml_prob*100:.0f}% | SMC:{smc_bias}"
        meta["thesis"] = hold_why
        return 'HOLD', current_price, hold_why, meta

    # ── CRYPTO 15m FUTURES (24/7) ──
    btc_trend = get_btc_macro_trend()
    btc_ret6 = float(btc_regime_cache.get("ret6", 0.0))
    ret6 = ((current_price / float(df['close'].iloc[-7])) - 1.0) * 100.0 if len(df) >= 8 else 0.0
    rs_btc = ret6 - btc_ret6
    meta["rs_alpha"] = round(rs_btc, 2)

    htf_bull = (float(last['EMA_80']) > float(last['EMA_200'])) and (current_price > float(last['EMA_80']))
    htf_bear = (float(last['EMA_80']) < float(last['EMA_200'])) and (current_price < float(last['EMA_80']))

    if (adx_val >= 18.0 and htf_bull and current_price > float(last['VWAP']) and float(last['EMA_9']) > float(last['EMA_21'])
            and (46.0 <= rsi_val <= 65.0) and is_candle_bullish and (vol_surge or smc_bull)
            and btc_trend == 'BULLISH' and rs_btc >= 0.0 and smc_bias != 'BEARISH' and ml_prob >= 0.44 and news_score > -2):
        c_score, c_notes = _score_confluence_common(
            "LONG", sym, ml_prob, smc_bias, news_score, adx_val, vol_surge, smc_bull, rs_btc, macro_aligned=True
        )
        if c_score >= 5.5:
            th = f"Crypto AI LONG [{c_score}/10 | {', '.join(c_notes)}]"
            meta.update({"signal": "LONG", "ai_score": c_score, "thesis": th})
            return 'LONG', current_price, th, meta

    if (adx_val >= 18.0 and htf_bear and current_price < float(last['VWAP']) and float(last['EMA_9']) < float(last['EMA_21'])
            and (35.0 <= rsi_val <= 54.0) and is_candle_bearish and (vol_surge or smc_bear)
            and btc_trend == 'BEARISH' and rs_btc <= 0.0 and smc_bias != 'BULLISH' and ml_prob <= 0.56 and news_score < 2):
        c_score, c_notes = _score_confluence_common(
            "SHORT", sym, ml_prob, smc_bias, news_score, adx_val, vol_surge, smc_bear, rs_btc, macro_aligned=True
        )
        if c_score >= 5.5:
            th = f"Crypto AI SHORT [{c_score}/10 | {', '.join(c_notes)}]"
            meta.update({"signal": "SHORT", "ai_score": c_score, "thesis": th})
            return 'SHORT', current_price, th, meta

    hold_why = f"BTC:{btc_trend} | ADX:{adx_val:.1f} | RSI:{rsi_val:.1f} | ML:{ml_prob*100:.0f}% | SMC:{smc_bias}"
    meta["thesis"] = hold_why
    return 'HOLD', current_price, hold_why, meta


def generate_futures_signal(df, sym="BTC-USD"):
    """Backwards-compatible wrapper returning (signal, price, thesis)."""
    sig, price, thesis, _ = evaluate_futures_candidate(df, sym)
    return sig, price, thesis


def _get_today_nse_fut_stats():
    """Returns today's booked NSE Virtual Futures net PnL & loss count for daily protection."""
    today_str = get_ist_now().strftime('%Y-%m-%d')
    net_pnl = 0.0
    loss_cnt = 0
    try:
        df_fo = db_helper.get_trade_history_df(is_futures=True)
        if df_fo is not None and not df_fo.empty:
            for _, row in df_fo.iterrows():
                ts_s = str(row.get('Timestamp', ''))
                sym_s = str(row.get('Symbol', ''))
                act_s = str(row.get('Action', '')).upper()
                if ts_s.startswith(today_str) and act_s == 'CLOSE' and _is_nse_symbol(sym_s):
                    fee = float(row.get('Margin', MARGIN_PER_TRADE)) * float(row.get('Leverage', LEVERAGE)) * 0.001
                    p_net = float(row.get('Profit_INR', 0.0)) - fee
                    net_pnl += p_net
                    if p_net < 0:
                        loss_cnt += 1
    except Exception:
        pass
    return net_pnl, loss_cnt


def _publish_fo_telemetry(status_str, f_mode, loop_cnt, active_pos_cnt, last_action, scan_rows=None, extra=None):
    """Publishes AI Futures live heartbeat & scan matrix to MongoDB so Dashboard shows live progress."""
    now_ist = get_ist_now()
    payload = {
        "last_ping": time.time(),
        "timestamp": now_ist.strftime("%Y-%m-%d %H:%M:%S"),
        "status": status_str,
        "market_mode": f_mode,
        "loop_count": loop_cnt,
        "active_positions_count": active_pos_cnt,
        "nifty_bias": nifty_fut_cache.get("bias", "FLAT"),
        "nifty_ret": nifty_fut_cache.get("ret", 0.0),
        "btc_trend": btc_regime_cache.get("trend", "NEUTRAL"),
        "last_action": last_action,
    }
    if isinstance(extra, dict):
        payload.update(extra)
    try:
        db_helper.save_state('fo_heartbeat', payload)
        if scan_rows is not None:
            db_helper.save_state('fo_scan_status', {
                "timestamp": payload["timestamp"],
                "market_mode": f_mode,
                "nifty_bias": payload["nifty_bias"],
                "nifty_ret": payload["nifty_ret"],
                "btc_trend": payload["btc_trend"],
                "rows": scan_rows,
            })
    except Exception:
        pass


# ══════════════════════════════════════════════════════════════
# 🚀 24/7 DUAL-MARKET AI FUTURES EXECUTION LOOP
# ══════════════════════════════════════════════════════════════
def release_fo_leader_lease():
    """Release distributed MongoDB futures leader lease on graceful shutdown."""
    try:
        curr_db = db_helper.get_mongo_db()
        if curr_db is not None:
            curr_db["bot_leader_lease"].delete_one({"_id": "futures_leader", "owner": _FO_INSTANCE_ID})
    except Exception:
        pass


def run_futures_bot(stop_event=None):
    try:
        _run_futures_bot_inner(stop_event=stop_event)
    finally:
        release_fo_leader_lease()


def _run_futures_bot_inner(stop_event=None):
    init_files()
    cooldown_dict = {}
    was_standby = False
    loop_cnt = 0
    last_hb_ts = 0.0
    print("🚀 Dual-Market AI Futures Engine ONLINE (ML + SMC + TV + GoldenPicks + Angel LTP + Leader Lock)", flush=True)

    while not (stop_event and stop_event.is_set()):
        try:
            if not acquire_or_renew_fo_leader_lease(ttl_seconds=45):
                if not was_standby:
                    print(f"⏸️ Futures Standby: another cloud worker holds lease ({_FO_INSTANCE_ID}).", flush=True)
                    was_standby = True
                if stop_event:
                    stop_event.wait(15)
                else:
                    time.sleep(15)
                continue
            was_standby = False
            loop_cnt += 1

            now_ist = get_ist_now()
            curr_t = now_ist.time()
            f_mode = get_active_futures_mode()
            is_nse_mode = (f_mode == "NSE_VIRTUAL")
            active_syms = get_active_nse_futures_symbols() if is_nse_mode else CRYPTO_FUTURES_SYMBOLS
            is_nse_closed = (now_ist.weekday() > 4) or not (datetime.strptime("09:15", "%H:%M").time() <= curr_t <= datetime.strptime("15:30", "%H:%M").time())

            if is_nse_mode and HAS_ANGEL and not is_nse_closed:
                try:
                    angel_helper.angel_engine.refresh_all_ltps_batch(active_syms)
                except Exception:
                    pass

            state = get_state()
            last_action_msg = "Monitoring markets..."

            # ─── 1. MANAGE OPEN FUTURES POSITIONS (BOTH CRYPTO & NSE) ───
            for sym, pos in list(state.items()):
                side = pos.get('side', 'LONG')
                entry = float(pos.get('entry_price', 0))
                margin = float(pos.get('margin', MARGIN_PER_TRADE))
                qty = float(pos.get('qty', 0))
                is_sym_nse = _is_nse_symbol(sym)

                # Close stale Crypto paper position automatically if user switched to NSE_VIRTUAL
                if is_nse_mode and not is_sym_nse:
                    df_curr = fetch_binance_data(sym, interval='15m', limit=40)
                    c_p = float(df_curr['close'].iloc[-1]) if not df_curr.empty else entry
                    roe = (((c_p - entry) / entry) if side == 'LONG' else ((entry - c_p) / entry)) * 100.0 * LEVERAGE if entry > 0 else 0.0
                    pnl_inr = (margin * roe / 100.0)
                    log_trade(sym, "CLOSE", side, entry, c_p, margin, LEVERAGE, round(pnl_inr, 2))
                    del state[sym]
                    save_state(state)
                    continue

                # EOD auto-squareoff if NSE closed
                if is_sym_nse and is_nse_closed:
                    df_curr = fetch_binance_data(sym, interval='5m', limit=40)
                    c_p = float(df_curr['close'].iloc[-1]) if not df_curr.empty else entry
                    roe = (((c_p - entry) / entry) if side == 'LONG' else ((entry - c_p) / entry)) * 100.0 * LEVERAGE if entry > 0 else 0.0
                    pnl_inr = (margin * roe / 100.0)
                    log_trade(sym, "CLOSE", side, entry, c_p, margin, LEVERAGE, round(pnl_inr, 2))
                    del state[sym]
                    save_state(state)
                    last_action_msg = f"EOD Auto-Squareoff {side} {sym} (₹{pnl_inr:+.2f})"
                    continue

                df_curr = fetch_binance_data(sym, interval='5m' if is_sym_nse else '15m', limit=60)
                if df_curr.empty or entry <= 0:
                    continue
                current_price = float(df_curr['close'].iloc[-1])

                if is_sym_nse:
                    pnl_inr = ((current_price - entry) if side == 'LONG' else (entry - current_price)) * qty
                else:
                    pnl_inr = (((current_price - entry) if side == 'LONG' else (entry - current_price)) * qty) * USD_TO_INR

                roe_pct = (((current_price - entry) / entry) if side == 'LONG' else ((entry - current_price) / entry)) * 100.0 * LEVERAGE
                fee_inr = margin * LEVERAGE * 0.001
                net_pnl_inr = pnl_inr - fee_inr

                prev_peak = float(pos.get('peak_roe', 0.0))
                peak_roe = max(prev_peak, roe_pct)
                pos['peak_roe'] = peak_roe

                ema_50 = float(df_curr['close'].ewm(span=50, adjust=False).mean().iloc[-1])
                ema_21 = float(df_curr['close'].ewm(span=21, adjust=False).mean().iloc[-1])
                held_mins = 0.0
                try:
                    t_open = datetime.strptime(str(pos.get('timestamp', '')), '%Y-%m-%d %H:%M:%S').replace(tzinfo=IST)
                    held_mins = max(0.0, (now_ist - t_open).total_seconds() / 60.0)
                except Exception:
                    pass

                should_close = False
                reason = ""

                if is_sym_nse and curr_t >= datetime.strptime("15:08", "%H:%M").time():
                    should_close = True
                    reason = f"NSE_EOD_SQUAREOFF (Net: ₹{net_pnl_inr:+.2f})"
                elif roe_pct >= 6.0:
                    should_close = True
                    reason = f"TARGET_PROFIT (+{roe_pct:.1f}% ROE | Net: +₹{net_pnl_inr:.2f})"
                elif peak_roe >= 2.8 and roe_pct <= (peak_roe - 0.90):
                    should_close = True
                    reason = f"TRAILING_PROFIT_LOCK (Peak: +{peak_roe:.1f}% | Net: +₹{net_pnl_inr:.2f})"
                elif peak_roe >= 2.0 and roe_pct <= 0.6:
                    should_close = True
                    reason = f"BREAKEVEN_LOCK (+0.6% ROE | Net: +₹{net_pnl_inr:.2f})"
                elif is_sym_nse and held_mins >= 110.0 and roe_pct < 0.4 and ((side == 'LONG' and current_price < ema_21) or (side == 'SHORT' and current_price > ema_21)):
                    should_close = True
                    reason = f"DEAD_TRADE_TIMESTOP ({held_mins:.0f}m | Net: ₹{net_pnl_inr:+.2f})"
                elif (not is_sym_nse) and ((side == 'SHORT' and current_price > ema_50 * 1.005) or (side == 'LONG' and current_price < ema_50 * 0.995)):
                    should_close = True
                    reason = f"HTF_EMA50_TREND_CUT ({roe_pct:.1f}% ROE)"
                elif roe_pct <= (-3.5 if is_sym_nse else -3.0):
                    should_close = True
                    reason = f"STRICT_PRO_STOP_LOSS ({roe_pct:.1f}% ROE Cap)"

                if should_close:
                    log_trade(sym, "CLOSE", side, entry, current_price, margin, LEVERAGE, round(pnl_inr, 2))
                    del state[sym]
                    save_state(state)
                    cooldown_dict[sym] = time.time() + (2400 if is_sym_nse else 900)
                    last_action_msg = f"🛑 CLOSED {side} {sym} | Gross ₹{pnl_inr:+.2f} ({reason})"
                    print(f"[{get_ist_now().strftime('%H:%M:%S IST')}] {last_action_msg}", flush=True)
                    time.sleep(1)
                elif peak_roe > prev_peak:
                    save_state(state)

            # ─── 2. NEW HIGH-CONVICTION AI FUTURES ENTRIES + LIVE RADAR ───
            if is_nse_mode and is_nse_closed:
                if (time.time() - last_hb_ts) >= 30.0:
                    _publish_fo_telemetry(
                        "MARKET CLOSED", f_mode, loop_cnt, len(state),
                        "NSE Futures మార్కెట్ మూసివేయబడింది (సోమ–శుక్ర 09:15–15:30 IST). సిద్ధంగా వేచి చూస్తోంది.",
                    )
                    last_hb_ts = time.time()
                if stop_event:
                    stop_event.wait(30)
                else:
                    time.sleep(30)
                continue

            daily_capped = False
            day_fut_pnl, day_fut_losses = (0.0, 0)
            if is_nse_mode:
                day_fut_pnl, day_fut_losses = _get_today_nse_fut_stats()
                if day_fut_losses >= 2 or day_fut_pnl <= -300.0 or day_fut_pnl >= 500.0:
                    daily_capped = True
                    last_action_msg = f"Daily NSE Futures Shield Active (Net ₹{day_fut_pnl:+.2f} | Losses {day_fut_losses}/2)"

            mode_active_pos = {k: v for k, v in state.items() if (_is_nse_symbol(k) == is_nse_mode)}
            scan_rows = []
            for sym in active_syms:
                df = fetch_binance_data(sym, interval='5m' if is_nse_mode else '15m', limit=450)
                if df.empty:
                    continue

                signal, current_price, thesis, meta = evaluate_futures_candidate(df, sym)
                if cooldown_dict.get(sym, 0) > time.time() and sym not in state:
                    meta["signal"] = "COOLDOWN"
                scan_rows.append(meta)

                if daily_capped or len(mode_active_pos) >= MAX_POSITIONS:
                    continue
                if sym in state or time.time() < cooldown_dict.get(sym, 0):
                    continue

                if signal in ['LONG', 'SHORT'] and current_price > 0:
                    if is_nse_mode:
                        notional_inr = MARGIN_PER_TRADE * LEVERAGE
                        qty = notional_inr / current_price
                    else:
                        notional_usd = (MARGIN_PER_TRADE / USD_TO_INR) * LEVERAGE
                        qty = notional_usd / current_price

                    state[sym] = {
                        "side": signal,
                        "entry_price": current_price,
                        "qty": qty,
                        "margin": MARGIN_PER_TRADE,
                        "leverage": LEVERAGE,
                        "peak_roe": 0.0,
                        "market": f_mode,
                        "ai_score": meta.get("ai_score", 0.0),
                        "ml_prob": meta.get("ml_prob", 0.50),
                        "smc_bias": meta.get("smc_bias", "NEUTRAL"),
                        "tv_signal": meta.get("tv_signal", "N/A"),
                        "thesis": thesis,
                        "timestamp": get_ist_now().strftime('%Y-%m-%d %H:%M:%S')
                    }
                    mode_active_pos[sym] = state[sym]
                    save_state(state)
                    log_trade(sym, "OPEN", signal, current_price, 0, MARGIN_PER_TRADE, LEVERAGE, 0.0)
                    curr_mark = "₹" if is_nse_mode else "$"
                    last_action_msg = f"🚀 {signal} {sym} @ {curr_mark}{current_price:.2f} | {thesis}"
                    print(f"[{get_ist_now().strftime('%H:%M:%S IST')}] 🏛️ AI FUTURES ({f_mode}): {last_action_msg}", flush=True)
                    time.sleep(1)

            if last_action_msg == "Monitoring markets..." and scan_rows:
                top_names = ", ".join(r["symbol"].replace(".NS", "").replace("-USD", "") for r in scan_rows[:4])
                last_action_msg = f"AI Futures స్కానింగ్ ({top_names}...) — హై-కన్విక్షన్ ఎంట్రీ కోసం వేచి చూస్తోంది."

            _publish_fo_telemetry(
                "RUNNING", f_mode, loop_cnt, len(mode_active_pos),
                last_action_msg, scan_rows=scan_rows,
                extra={"day_fut_pnl": round(day_fut_pnl, 2), "day_fut_losses": day_fut_losses}
            )
            last_hb_ts = time.time()

            if stop_event:
                stop_event.wait(15)
            else:
                time.sleep(15)

        except Exception as e:
            print(f"Futures Bot Loop Exception: {e}", flush=True)
            if stop_event:
                stop_event.wait(10)
            else:
                time.sleep(10)


if __name__ == "__main__":
    run_futures_bot()
