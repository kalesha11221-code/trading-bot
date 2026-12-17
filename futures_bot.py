import os
import db_helper
import time
import ml_brain
import json
import socket
import uuid
import urllib.request
import threading
import pandas as pd
import numpy as np
from datetime import datetime, timezone, timedelta

IST = timezone(timedelta(hours=5, minutes=30))


def get_ist_now():
    """Returns current datetime in Indian Standard Time (IST)."""
    return datetime.now(IST)


# ══════════════════════════════════════════════════════════════
# 🏛️ DUAL-MARKET INSTITUTIONAL AI FUTURES ENGINE (5x SIMULATOR)
# ══════════════════════════════════════════════════════════════
CRYPTO_FUTURES_SYMBOLS = ["BTC-USD", "ETH-USD", "SOL-USD", "BNB-USD", "DOGE-USD", "XRP-USD"]
NSE_FUTURES_SYMBOLS = [
    "^NSEI", "^NSEBANK", "RELIANCE.NS", "SBIN.NS", "BEL.NS",
    "PNB.NS", "TATASTEEL.NS", "IDFCFIRSTB.NS", "BHEL.NS", "ITC.NS"
]
FUTURES_SYMBOLS = CRYPTO_FUTURES_SYMBOLS

LEVERAGE = 5
MARGIN_PER_TRADE = 5000.0  # ₹5,000 simulated margin per position (Zero Real Cash Risk)
MAX_POSITIONS = 2
USD_TO_INR = 84.5

STATE_FILE = 'fo_state.json'
LOG_FILE = 'fo_trades_log.csv'

file_lock = threading.Lock()
_FO_INSTANCE_ID = f"fo-{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
btc_regime_cache = {"trend": "NEUTRAL", "ret6": 0.0, "last_check": 0.0}
nifty_fut_cache = {"bias": "FLAT", "ret": 0.0, "last_check": 0.0}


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
    pdm = np.where((d['high'].diff() > -d['low'].diff()) & (d['high'].diff() > 0), d['high'].diff(), 0.0)
    ndm = np.where((-d['low'].diff() > d['high'].diff()) & (-d['low'].diff() > 0), -d['low'].diff(), 0.0)
    trs = pd.Series(tr, index=d.index).rolling(14).mean() + 1e-9
    pdi = 100 * (pd.Series(pdm, index=d.index).rolling(14).mean() / trs)
    ndi = 100 * (pd.Series(ndm, index=d.index).rolling(14).mean() / trs)
    dx = 100 * (pdi - ndi).abs() / (pdi + ndi + 1e-9)
    d['ADX'] = dx.rolling(14).mean().fillna(0.0)
    return ml_brain.detect_smc_features(d)


def fetch_binance_data(sym, interval='15m', limit=220):
    """
    Fetches IST-normalized candlestick data.
    For Crypto: Binance Public API (15m) with Yahoo fallback.
    For NSE Stocks/Indices: Yahoo Finance v8 (5m/15d) with Angel One optional live LTP injection.
    """
    is_nse = _is_nse_symbol(sym)
    # 1. Binance Direct API (Crypto only)
    if not is_nse:
        try:
            coin = sym.replace('-USD', '')
            binance_pair = f'{coin}USDT'
            url = f'https://api.binance.com/api/v3/klines?symbol={binance_pair}&interval={interval}&limit={limit}'
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=4) as resp:
                data = json.loads(resp.read().decode())
                rows = []
                for k in data:
                    rows.append({
                        'timestamp': datetime.fromtimestamp(k[0] / 1000.0, IST).replace(tzinfo=None),
                        'open': float(k[1]), 'high': float(k[2]),
                        'low': float(k[3]), 'close': float(k[4]), 'volume': float(k[5])
                    })
                df = pd.DataFrame(rows)
                if not df.empty and len(df) >= 35:
                    return df
        except Exception:
            pass

    # 2. Yahoo Finance v8 (IST timestamps, aligned 5m/15d for NSE or 15m/14d for Crypto)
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
                for i in range(len(timestamps)):
                    c = quote['close'][i]
                    if c is not None:
                        rows.append({
                            'timestamp': datetime.fromtimestamp(timestamps[i], IST).replace(tzinfo=None),
                            'open': float(quote.get('open', [c])[i] or c),
                            'high': float(quote.get('high', [c])[i] or c),
                            'low': float(quote.get('low', [c])[i] or c),
                            'close': float(c),
                            'volume': float(quote.get('volume', [0.0])[i] or 0.0)
                        })
                df = pd.DataFrame(rows)
                if not df.empty and len(df) >= 35:
                    return df.tail(max(limit, 240)).reset_index(drop=True)
    except Exception:
        pass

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
    """Computes NIFTY 50 Opening Range + EMA 9/21/200 alignment with 90s cache."""
    global nifty_fut_cache
    now_t = time.time()
    if now_t - nifty_fut_cache["last_check"] < 90:
        return nifty_fut_cache["bias"], nifty_fut_cache["ret"]

    try:
        ndf = fetch_binance_data("^NSEI", interval="5m", limit=240)
        if not ndf.empty and len(ndf) >= 200:
            ndf = _compute_adx_rsi_indicators(ndf, session_vwap=False)
            today_d = get_ist_now().date()
            ts_series = pd.to_datetime(ndf['timestamp'])
            n_day = ndf[ts_series.dt.date == today_d]
            if len(n_day) >= 9:
                n_open = float(n_day['open'].iloc[0])
                n_close = float(n_day['close'].iloc[-1])
                n_ret = ((n_close - n_open) / n_open) * 100.0 if n_open > 0 else 0.0
                orb_h = float(n_day['high'].iloc[:9].max())
                orb_l = float(n_day['low'].iloc[:9].min())
                n_last = ndf.iloc[-1]
                if n_close > orb_h and n_last['EMA_9'] > n_last['EMA_21'] and n_close > n_last['EMA_200'] and n_ret >= 0.10:
                    bias = "BULL"
                elif n_close < orb_l and n_last['EMA_9'] < n_last['EMA_21'] and n_close < n_last['EMA_200'] and n_ret <= -0.10:
                    bias = "BEAR"
                else:
                    bias = "FLAT"
                nifty_fut_cache = {"bias": bias, "ret": round(n_ret, 3), "last_check": now_t}
                return bias, round(n_ret, 3)
    except Exception:
        pass
    return "FLAT", 0.0


# ══════════════════════════════════════════════════════════════
# 🧠 INSTITUTIONAL AI FUTURES SIGNAL ENGINE (LONG + SHORT)
# ══════════════════════════════════════════════════════════════
def generate_futures_signal(df, sym="BTC-USD"):
    """
    Dual-Market Quant Futures Signal Engine:
    - Crypto (15m): 1H HTF Proxy (EMA_80/200) + BTC Strict Regime + ADX>=20 + VWAP + Relative Strength
    - NSE Virtual (5m): 45m Opening Range Breakout + EMA_200 + Session VWAP + Nifty Regime + Relative Strength
    """
    if df.empty or len(df) < 200:
        return 'HOLD', (float(df['close'].iloc[-1]) if not df.empty else 0.0), "Awaiting 200-bar trend baseline"

    is_nse = _is_nse_symbol(sym)
    df = _compute_adx_rsi_indicators(df, session_vwap=is_nse)
    last = df.iloc[-1]
    prev = df.iloc[-2]
    current_price = float(last['close'])

    vol_surge = (last['volume'] > last['Vol_MA'] * (1.25 if not is_nse else 1.25)) if last['Vol_MA'] > 0 else False
    is_candle_bullish = (current_price > float(last['open'])) and (current_price > float(prev['close']))
    is_candle_bearish = (current_price < float(last['open'])) and (current_price < float(prev['close']))

    if is_nse:
        now = get_ist_now()
        curr_t = now.time()
        if curr_t < datetime.strptime("10:00", "%H:%M").time() or curr_t > datetime.strptime("14:15", "%H:%M").time():
            return 'HOLD', current_price, "Outside NSE 10:00-14:15 AI Futures Entry Window"

        ts_series = pd.to_datetime(df['timestamp'])
        day_s = df[ts_series.dt.date == now.date()]
        if len(day_s) < 9:
            return 'HOLD', current_price, "Forming 45m NSE Opening Range"

        n_bias, n_ret = get_nifty_futures_bias()
        orb_h = float(day_s['high'].iloc[:9].max())
        orb_l = float(day_s['low'].iloc[:9].min())
        s_open = float(day_s['open'].iloc[0])
        s_ret = ((current_price - s_open) / s_open) * 100.0 if s_open > 0 else 0.0
        rs_alpha = s_ret - n_ret
        is_idx = sym.startswith('^')
        vol_ok = True if is_idx else vol_surge

        if (n_bias == 'BULL' and last['ADX'] >= 20.0 and current_price > last['EMA_200']
                and current_price > orb_h * 1.0005 and (is_idx or current_price > last['VWAP'] * 1.001)
                and last['EMA_9'] > last['EMA_21'] and current_price > last['EMA_50']
                and (50 <= last['RSI'] <= 66) and is_candle_bullish and vol_ok and rs_alpha >= 0.0):
            return 'LONG', current_price, f"NSE Bull ORB+VWAP+EMA200 (ADX:{last['ADX']:.1f} | RS:{rs_alpha:+.2f}%)"

        if (n_bias == 'BEAR' and last['ADX'] >= 20.0 and current_price < last['EMA_200']
                and current_price < orb_l * 0.9995 and (is_idx or current_price < last['VWAP'] * 0.999)
                and last['EMA_9'] < last['EMA_21'] and current_price < last['EMA_50']
                and (34 <= last['RSI'] <= 50) and is_candle_bearish and vol_ok and rs_alpha <= 0.0):
            return 'SHORT', current_price, f"NSE Bear ORB+VWAP+EMA200 (ADX:{last['ADX']:.1f} | RS:{rs_alpha:+.2f}%)"

        return 'HOLD', current_price, f"Monitoring NSE Range (Nifty:{n_bias} | ADX:{last['ADX']:.1f})"

    # CRYPTO 15m FUTURES
    btc_trend = get_btc_macro_trend()
    btc_ret6 = float(btc_regime_cache.get("ret6", 0.0))
    ret6 = ((current_price / float(df['close'].iloc[-7])) - 1.0) * 100.0 if len(df) >= 8 else 0.0
    rs_btc = ret6 - btc_ret6

    smc_bull = bool(last['fvg_bull'] == 1 or last['ob_bull'] == 1 or last['liquidity_sweep'] == 1)
    smc_bear = bool(last['fvg_bear'] == 1 or last['ob_bear'] == 1 or last['liquidity_sweep'] == -1)
    smc_1h = ml_brain.get_smc_analysis(sym)
    smc_bias = smc_1h.get("bias", "NEUTRAL")

    htf_bull = (last['EMA_80'] > last['EMA_200']) and (current_price > last['EMA_80'])
    htf_bear = (last['EMA_80'] < last['EMA_200']) and (current_price < last['EMA_80'])

    if (last['ADX'] >= 20.0 and htf_bull and current_price > last['VWAP'] and last['EMA_9'] > last['EMA_21']
            and (46 <= last['RSI'] <= 62) and is_candle_bullish and (vol_surge or smc_bull)
            and btc_trend == 'BULLISH' and rs_btc >= 0.0 and smc_bias != 'BEARISH'):
        return 'LONG', current_price, f"Crypto HTF+VWAP Bullish (ADX:{last['ADX']:.1f} | RS:{rs_btc:+.2f}% | SMC:{smc_bias})"

    if (last['ADX'] >= 20.0 and htf_bear and current_price < last['VWAP'] and last['EMA_9'] < last['EMA_21']
            and (38 <= last['RSI'] <= 54) and is_candle_bearish and (vol_surge or smc_bear)
            and btc_trend == 'BEARISH' and rs_btc <= 0.0 and smc_bias != 'BULLISH'):
        return 'SHORT', current_price, f"Crypto HTF+VWAP Bearish (ADX:{last['ADX']:.1f} | RS:{rs_btc:+.2f}% | SMC:{smc_bias})"

    return 'HOLD', current_price, f"Awaiting Institutional Alignment (BTC:{btc_trend} | ADX:{last['ADX']:.1f})"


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
    print("🚀 Dual-Market AI Futures Engine ONLINE (Positive 2:1 R:R + ADX + HTF + Leader Lock)", flush=True)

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

            now_ist = get_ist_now()
            curr_t = now_ist.time()
            f_mode = get_active_futures_mode()
            is_nse_mode = (f_mode == "NSE_VIRTUAL")
            active_syms = NSE_FUTURES_SYMBOLS if is_nse_mode else CRYPTO_FUTURES_SYMBOLS
            is_nse_closed = (now_ist.weekday() > 4) or not (datetime.strptime("09:15", "%H:%M").time() <= curr_t <= datetime.strptime("15:30", "%H:%M").time())

            state = get_state()

            # ─── 1. MANAGE OPEN FUTURES POSITIONS (BOTH CRYPTO & NSE) ───
            for sym, pos in list(state.items()):
                side = pos.get('side', 'LONG')
                entry = float(pos.get('entry_price', 0))
                margin = float(pos.get('margin', MARGIN_PER_TRADE))
                qty = float(pos.get('qty', 0))
                is_sym_nse = _is_nse_symbol(sym)

                # Skip closing NSE positions offline except EOD auto-squareoff if past close
                if is_sym_nse and is_nse_closed:
                    df_curr = fetch_binance_data(sym, interval='5m', limit=40)
                    c_p = float(df_curr['close'].iloc[-1]) if not df_curr.empty else entry
                    roe = (((c_p - entry) / entry) if side == 'LONG' else ((entry - c_p) / entry)) * 100.0 * LEVERAGE
                    pnl_inr = (margin * roe / 100.0)
                    log_trade(sym, "CLOSE", side, entry, c_p, margin, LEVERAGE, round(pnl_inr, 2))
                    del state[sym]
                    save_state(state)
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
                should_close = False
                reason = ""

                if is_sym_nse and curr_t >= datetime.strptime("15:08", "%H:%M").time():
                    should_close = True
                    reason = f"NSE_EOD_SQUAREOFF (Net: ₹{net_pnl_inr:+.2f})"
                elif roe_pct >= 5.0:
                    should_close = True
                    reason = f"TARGET_PROFIT (+{roe_pct:.1f}% ROE | Net: +₹{net_pnl_inr:.2f})"
                elif peak_roe >= 2.5 and roe_pct <= (peak_roe - (0.75 if is_sym_nse else 0.90)):
                    should_close = True
                    reason = f"TRAILING_PROFIT_LOCK (Peak: +{peak_roe:.1f}% | Net: +₹{net_pnl_inr:.2f})"
                elif peak_roe >= 1.8 and roe_pct <= 0.7:
                    should_close = True
                    reason = f"BREAKEVEN_LOCK (+0.7% ROE | Net: +₹{net_pnl_inr:.2f})"
                elif (not is_sym_nse) and ((side == 'SHORT' and current_price > ema_50 * 1.005) or (side == 'LONG' and current_price < ema_50 * 0.995)):
                    should_close = True
                    reason = f"HTF_EMA50_TREND_CUT ({roe_pct:.1f}% ROE)"
                elif roe_pct <= (-2.5 if is_sym_nse else -3.0):
                    should_close = True
                    reason = f"STRICT_PRO_STOP_LOSS ({roe_pct:.1f}% ROE Cap)"

                if should_close:
                    log_trade(sym, "CLOSE", side, entry, current_price, margin, LEVERAGE, round(pnl_inr, 2))
                    del state[sym]
                    save_state(state)
                    cooldown_dict[sym] = time.time() + (2400 if is_sym_nse else 900)
                    print(f"[{get_ist_now().strftime('%H:%M:%S IST')}] 🛑 CLOSED {side} {sym} | PnL: ₹{pnl_inr:.2f} ({reason})", flush=True)
                    time.sleep(1)
                elif peak_roe > prev_peak:
                    save_state(state)

            # ─── 2. NEW HIGH-CONVICTION AI FUTURES ENTRIES ───
            if is_nse_mode and is_nse_closed:
                time.sleep(30)
                continue

            if is_nse_mode:
                day_fut_pnl, day_fut_losses = _get_today_nse_fut_stats()
                if day_fut_losses >= 2 or day_fut_pnl <= -300.0 or day_fut_pnl >= 500.0:
                    time.sleep(30)
                    continue

            mode_active_pos = {k: v for k, v in state.items() if (_is_nse_symbol(k) == is_nse_mode)}
            for sym in active_syms:
                if len(mode_active_pos) >= MAX_POSITIONS:
                    break
                if sym in state or time.time() < cooldown_dict.get(sym, 0):
                    continue

                df = fetch_binance_data(sym, interval='5m' if is_nse_mode else '15m', limit=240)
                if df.empty:
                    continue

                signal, current_price, thesis = generate_futures_signal(df, sym)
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
                        "thesis": thesis,
                        "timestamp": get_ist_now().strftime('%Y-%m-%d %H:%M:%S')
                    }
                    mode_active_pos[sym] = state[sym]
                    save_state(state)
                    log_trade(sym, "OPEN", signal, current_price, 0, MARGIN_PER_TRADE, LEVERAGE, 0.0)
                    curr_mark = "₹" if is_nse_mode else "$"
                    print(f"[{get_ist_now().strftime('%H:%M:%S IST')}] 🏛️ AI FUTURES ({f_mode}): {signal} {sym} @ {curr_mark}{current_price:.2f} | {thesis}", flush=True)
                    time.sleep(1)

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
