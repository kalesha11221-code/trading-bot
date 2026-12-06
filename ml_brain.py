import os
import json
import time
import threading
import urllib.request
import warnings
from datetime import datetime, timezone, timedelta
import pandas as pd
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

IST = timezone(timedelta(hours=5, minutes=30))

warnings.filterwarnings("ignore")

# Global thread-safe caches
_ml_cache_lock = threading.Lock()
signal_cache = {}
prob_cache = {}
smc_cache = {}
CACHE_DURATION = 600  # 10 minutes cache for real-time responsiveness


def fetch_klines(symbol, interval='1h', limit=150):
    """
    Dual-engine data fetcher: Binance Public API with Yahoo v8 fallback.
    Supports both Crypto (24/7) and Indian NSE Stocks / Indices.
    """
    # 1. Binance Public API (for Crypto)
    if not ('.NS' in symbol or '.BO' in symbol or symbol.startswith('^')):
        try:
            b_sym = symbol.replace('-USD', 'USDT')
            url = f"https://api.binance.com/api/v3/klines?symbol={b_sym}&interval={interval}&limit={limit}"
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode())
                if isinstance(data, list) and len(data) > 0:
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
                    if len(df) >= 30:
                        return df
        except Exception:
            pass

    # 2. Yahoo Finance v8 Fallback (Bypasses Geo-blocks & supports Indian Stocks + Indices)
    try:
        y_interval = '60m' if interval == '1h' else ('15m' if interval == '15m' else '5m')
        y_range = '30d' if interval == '1h' else '7d'
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
            'Accept': 'application/json'
        }
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval={y_interval}&range={y_range}"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=6) as resp:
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
                            'volume': float(quote.get('volume', [100.0])[i] or 100.0)
                        })
                df = pd.DataFrame(rows)
                if len(df) >= 30:
                    return df.tail(limit).reset_index(drop=True)
    except Exception:
        pass

    return pd.DataFrame()


def calculate_rsi(series, periods=14):
    delta = series.diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=periods).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=periods).mean()
    rs = gain / (loss + 1e-9)
    return 100 - (100 / (1 + rs))


# ══════════════════════════════════════════════════════════════
# 🏛️ SMART MONEY CONCEPTS (SMC) VECTORIZED ALGORITHMS
# ══════════════════════════════════════════════════════════════

def detect_smc_features(df):
    """
    Vectorized Smart Money Concepts (SMC) detector:
    1. Fair Value Gap (FVG)
    2. Order Blocks (OB)
    3. Liquidity Sweeps
    """
    if df.empty or len(df) < 20:
        return df

    df = df.copy()

    # 1. Fair Value Gaps (3-Candle Imbalance)
    c1_high = df['high'].shift(2)
    c1_low = df['low'].shift(2)
    df['fvg_bull'] = np.where(df['low'] > c1_high, 1, 0)
    df['fvg_bear'] = np.where(df['high'] < c1_low, 1, 0)
    df.loc[df.index[:2], ['fvg_bull', 'fvg_bear']] = 0

    # 2. Institutional Order Blocks
    vol_mean = df['volume'].rolling(window=10).mean().fillna(1.0)
    prev_high = df['high'].shift(1)
    prev_low = df['low'].shift(1)
    prev_close = df['close'].shift(1)
    prev_open = df['open'].shift(1)
    vol_boost = df['volume'] > (vol_mean * 1.2)

    df['ob_bull'] = np.where((df['close'] > prev_high) & vol_boost & (prev_close < prev_open), 1, 0)
    df['ob_bear'] = np.where((df['close'] < prev_low) & vol_boost & (prev_close > prev_open), 1, 0)
    df.loc[df.index[:3], ['ob_bull', 'ob_bear']] = 0

    # 3. Liquidity Sweeps (Stop Hunts)
    high_10 = prev_high.rolling(10).max()
    low_10 = prev_low.rolling(10).min()
    bear_sweep = (df['high'] > high_10) & (df['close'] < high_10)
    bull_sweep = (df['low'] < low_10) & (df['close'] > low_10)
    df['liquidity_sweep'] = np.where(bear_sweep, -1, np.where(bull_sweep, 1, 0))
    df.loc[df.index[:10], 'liquidity_sweep'] = 0

    return df


def get_smc_analysis(symbol, df_override=None):
    """
    Provides a real-time institutional snapshot for a symbol:
    - Bias: BULLISH / BEARISH / NEUTRAL
    - Key SMC Triggers: FVG, Order Block, Liquidity Sweep
    - Multi-timeframe trend alignment
    """
    global smc_cache
    now = time.time()
    if df_override is None:
        with _ml_cache_lock:
            if symbol in smc_cache:
                cached_t, cached_res = smc_cache[symbol]
                if now - cached_t < 180:  # 3 min cache
                    return cached_res

    df_1h = df_override.copy() if df_override is not None else fetch_klines(symbol, interval='1h', limit=60)
    if df_1h.empty or len(df_1h) < 25:
        return {
            "bias": "NEUTRAL",
            "score": 0.0,
            "htf_trend": "SIDEWAYS",
            "fvg": False,
            "order_block": False,
            "liquidity_sweep": False
        }

    df_smc = detect_smc_features(df_1h)

    # HTF Trend (20 EMA vs 50 EMA)
    ema_20 = df_smc['close'].ewm(span=20, adjust=False).mean().iloc[-1]
    ema_50 = df_smc['close'].ewm(span=50, adjust=False).mean().iloc[-1]
    htf_trend = "BULLISH" if ema_20 > ema_50 else "BEARISH"

    # Recent SMC signals (last 3 candles)
    recent = df_smc.iloc[-3:]
    has_bull_fvg = bool((recent['fvg_bull'] == 1).any())
    has_bear_fvg = bool((recent['fvg_bear'] == 1).any())
    has_bull_ob = bool((recent['ob_bull'] == 1).any())
    has_bear_ob = bool((recent['ob_bear'] == 1).any())
    has_bull_sweep = bool((recent['liquidity_sweep'] == 1).any())
    has_bear_sweep = bool((recent['liquidity_sweep'] == -1).any())

    bull_score = (2 if htf_trend == "BULLISH" else 0) + (1.5 if has_bull_fvg else 0) + (2 if has_bull_ob else 0) + (2.5 if has_bull_sweep else 0)
    bear_score = (2 if htf_trend == "BEARISH" else 0) + (1.5 if has_bear_fvg else 0) + (2 if has_bear_ob else 0) + (2.5 if has_bear_sweep else 0)

    if bull_score > bear_score and bull_score >= 3.5:
        bias = "BULLISH"
        score = bull_score
    elif bear_score > bull_score and bear_score >= 3.5:
        bias = "BEARISH"
        score = bear_score
    else:
        bias = "NEUTRAL"
        score = max(bull_score, bear_score)

    result = {
        "bias": bias,
        "score": round(score, 1),
        "htf_trend": htf_trend,
        "fvg": has_bull_fvg if bias == "BULLISH" else (has_bear_fvg if bias == "BEARISH" else False),
        "order_block": has_bull_ob if bias == "BULLISH" else (has_bear_ob if bias == "BEARISH" else False),
        "liquidity_sweep": has_bull_sweep if bias == "BULLISH" else (has_bear_sweep if bias == "BEARISH" else False)
    }

    if df_override is None:
        with _ml_cache_lock:
            smc_cache[symbol] = (now, result)
    return result


# ══════════════════════════════════════════════════════════════
# 🧠 ENHANCED RANDOM FOREST PROBABILITY ENGINE (SCALE-INVARIANT)
# ══════════════════════════════════════════════════════════════

def _build_ml_features(df):
    df = detect_smc_features(df)
    ema_10 = df['close'].ewm(span=10, adjust=False).mean()
    ema_20 = df['close'].ewm(span=20, adjust=False).mean()
    ema_50 = df['close'].ewm(span=50, adjust=False).mean()
    rsi_14 = calculate_rsi(df['close'], 14)

    high_low = df['high'] - df['low']
    high_close = (df['high'] - df['close'].shift(1)).abs()
    low_close = (df['low'] - df['close'].shift(1)).abs()
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    atr_14 = tr.rolling(14).mean()

    avg_vol = df['volume'].rolling(window=15).mean()
    df['dist_ema20'] = (df['close'] - ema_20) / (ema_20 + 1e-9)
    df['ema_spread'] = (ema_10 - ema_50) / (ema_50 + 1e-9)
    df['roc_3'] = df['close'].pct_change(3)
    df['roc_6'] = df['close'].pct_change(6)
    df['atr_pct'] = atr_14 / (df['close'] + 1e-9)
    df['vol_ratio'] = df['volume'] / (avg_vol + 1e-9)
    df['rsi_norm'] = (rsi_14 - 50.0) / 50.0
    df['smc_net'] = (df['fvg_bull'] * 1.0 - df['fvg_bear'] * 1.0) + \
                    (df['ob_bull'] * 1.5 - df['ob_bear'] * 1.5) + \
                    (df['liquidity_sweep'] * 2.0)

    features = ['dist_ema20', 'ema_spread', 'roc_3', 'roc_6', 'atr_pct', 'vol_ratio', 'rsi_norm', 'smc_net']
    return df, features


def get_ml_probability(symbol, df_override=None):
    """
    Returns calibrated bullish probability in [0.05, 0.95] for the CURRENT live candle.
    Extracts live features before creating forward labels so no recent candles are truncated.
    """
    global prob_cache
    now = time.time()
    if df_override is None:
        with _ml_cache_lock:
            if symbol in prob_cache:
                cached_time, cached_prob = prob_cache[symbol]
                if now - cached_time < CACHE_DURATION:
                    return cached_prob

    try:
        df = df_override.copy() if df_override is not None else fetch_klines(symbol, interval='1h', limit=250)
        if df.empty or len(df) < 55:
            return 0.52

        df, features = _build_ml_features(df)
        live_rows = df[features].dropna()
        if live_rows.empty:
            return 0.52
        X_live = live_rows.iloc[[-1]]
        live_row = X_live.iloc[0]

        # 1. Calibrated Structural Score (1H EMA Trend + SMC + RSI exhaustion zone)
        struct_score = 0.0
        if live_row['ema_spread'] > 0 and live_row['dist_ema20'] > 0:
            struct_score += 0.35
        elif live_row['ema_spread'] < 0 and live_row['dist_ema20'] < 0:
            struct_score -= 0.35
        if -0.25 <= live_row['rsi_norm'] <= 0.25:
            struct_score += 0.15 * float(np.sign(live_row['ema_spread']))
        elif live_row['rsi_norm'] > 0.44:
            struct_score -= 0.25
        elif live_row['rsi_norm'] < -0.44:
            struct_score += 0.25
        struct_score += 0.12 * float(np.clip(live_row['smc_net'], -2.0, 2.0))
        prob_struct = 1.0 / (1.0 + np.exp(-2.2 * struct_score))

        # 2. Regularized L2 LogisticRegression on stationary ratios (avoids raw-price tree overfitting)
        prob_lr = prob_struct
        df['Target'] = np.where(df['close'].shift(-3) > df['close'] * 1.001, 1.0,
                         np.where(df['close'].shift(-3).notna(), 0.0, np.nan))
        train_df = df[features + ['Target']].dropna()
        if len(train_df) >= 80 and train_df['Target'].nunique() >= 2:
            try:
                scaler = StandardScaler()
                X_train_sc = scaler.fit_transform(train_df[features])
                y_train = train_df['Target'].astype(int)
                clf = LogisticRegression(C=0.1, max_iter=200)
                clf.fit(X_train_sc, y_train)
                classes = list(clf.classes_)
                if 1 in classes:
                    prob_lr = float(clf.predict_proba(scaler.transform(X_live))[0][classes.index(1)])
            except Exception:
                prob_lr = prob_struct

        prob_up = (0.65 * prob_struct) + (0.35 * prob_lr)
        prob_up = round(min(0.95, max(0.05, prob_up)), 3)
        if df_override is None:
            with _ml_cache_lock:
                prob_cache[symbol] = (now, prob_up)
                signal_cache[symbol] = (now, 1 if prob_up >= 0.50 else 0)
        return prob_up
    except Exception:
        return 0.52


def get_ml_signal(symbol):
    """
    Institutional Machine Learning Engine:
    Returns:
       1 = Bullish probability >= 0.50
       0 = Bearish probability < 0.50
    """
    global signal_cache
    now = time.time()
    with _ml_cache_lock:
        if symbol in signal_cache:
            cached_time, cached_signal = signal_cache[symbol]
            if now - cached_time < CACHE_DURATION:
                return cached_signal

    prob_up = get_ml_probability(symbol)
    prediction = 1 if prob_up >= 0.50 else 0
    bias_str = f"🟢 BULLISH ({prob_up*100:.1f}%)" if prediction == 1 else f"🔴 BEARISH ({prob_up*100:.1f}%)"
    print(f"🏛️ [AI SMC+ML] {symbol} Prediction: {bias_str}", flush=True)
    return prediction
