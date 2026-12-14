import os
import json
import pyotp
import time
import threading
import socket

# 🛡️ Patch gethostbyname to prevent SmartConnect line 78 hostname resolution warning on Mac/Linux
_orig_gethostbyname = socket.gethostbyname
def _safe_gethostbyname(name):
    try:
        return _orig_gethostbyname(name)
    except Exception:
        return '127.0.0.1'
socket.gethostbyname = _safe_gethostbyname

from SmartApi import SmartConnect
import db_helper

class AngelOneEngine:
    def __init__(self):
        self.smart_api = None
        self.session_data = None
        self.last_login_time = 0
        self.last_login_attempt = 0
        self.cached_cash = None
        self.last_cash_time = 0
        self._lock = threading.Lock()
        self._api_throttle_lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._ltp_cache = {}
        self._candle_cache = {}
        self._last_candle_api_ts = 0.0
        self._angel_cooldown_until = 0.0
        self.tokens_map = self._load_tokens_map()

    def _load_tokens_map(self):
        token_file = os.path.join(os.path.dirname(__file__), 'angel_tokens.json')
        if os.path.exists(token_file):
            try:
                with open(token_file, 'r') as f:
                    return json.load(f)
            except Exception:
                pass
        return {
            "HDFCBANK-EQ": {"token": "1333", "name": "HDFCBANK", "lotsize": "1"},
            "TCS-EQ": {"token": "11536", "name": "TCS", "lotsize": "1"},
            "INFY-EQ": {"token": "1594", "name": "INFY", "lotsize": "1"},
            "ITC-EQ": {"token": "1660", "name": "ITC", "lotsize": "1"},
            "ICICIBANK-EQ": {"token": "4963", "name": "ICICIBANK", "lotsize": "1"},
            "SBIN-EQ": {"token": "3045", "name": "SBIN", "lotsize": "1"},
            "RELIANCE-EQ": {"token": "2885", "name": "RELIANCE", "lotsize": "1"},
            "TATASTEEL-EQ": {"token": "3499", "name": "TATASTEEL", "lotsize": "1"},
            "ONGC-EQ": {"token": "2475", "name": "ONGC", "lotsize": "1"},
            "IOC-EQ": {"token": "1624", "name": "IOC", "lotsize": "1"},
            "SUZLON-EQ": {"token": "12018", "name": "SUZLON", "lotsize": "1"},
            "BEL-EQ": {"token": "383", "name": "BEL", "lotsize": "1"},
            "GAIL-EQ": {"token": "4717", "name": "GAIL", "lotsize": "1"},
            "PNB-EQ": {"token": "10666", "name": "PNB", "lotsize": "1"},
            "IRFC-EQ": {"token": "2029", "name": "IRFC", "lotsize": "1"},
            "MOTHERSON-EQ": {"token": "4204", "name": "MOTHERSON", "lotsize": "1"},
            "NHPC-EQ": {"token": "17400", "name": "NHPC", "lotsize": "1"},
            "TATAPOWER-EQ": {"token": "3426", "name": "TATAPOWER", "lotsize": "1"},
            "BHEL-EQ": {"token": "438", "name": "BHEL", "lotsize": "1"},
            "COALINDIA-EQ": {"token": "20374", "name": "COALINDIA", "lotsize": "1"},
            "NTPC-EQ": {"token": "11630", "name": "NTPC", "lotsize": "1"},
            "CANBK-EQ": {"token": "10794", "name": "CANBK", "lotsize": "1"},
            "FEDERALBNK-EQ": {"token": "1023", "name": "FEDERALBNK", "lotsize": "1"},
            "IDFCFIRSTB-EQ": {"token": "11184", "name": "IDFCFIRSTB", "lotsize": "1"},
            "ASHOKLEY-EQ": {"token": "212", "name": "ASHOKLEY", "lotsize": "1"}
        }

    def _get_credentials(self):
        # 1. Try local file
        cred_file = os.path.join(os.path.dirname(__file__), 'angel_credentials.json')
        if os.path.exists(cred_file):
            try:
                with open(cred_file, 'r') as f:
                    data = json.load(f)
                    if data and data.get('api_key') and data.get('totp_secret'):
                        return data
            except Exception:
                pass
        # 2. Try MongoDB Cloud State
        try:
            db_creds = db_helper.get_state('angel_credentials', {})
            if db_creds and db_creds.get('api_key') and db_creds.get('totp_secret'):
                return db_creds
        except Exception:
            pass

        # 3. Permanent hardcoded fallback (Shaik Kalesha - AABZ864543) so it NEVER asks again
        return {
            "api_key": "eVNyHHxR",
            "client_code": "AABZ864543",
            "pin": "1122",
            "totp_secret": "MDXMIH4K46DYD77VFGFT4FO6YU"
        }

    def login(self, force=False):
        # Minimum 30s throttle on login attempts unless forced
        if not force and time.time() - self.last_login_attempt < 30:
            return False, "Login throttled to prevent rate limits"
        self.last_login_attempt = time.time()

        creds = self._get_credentials()
        api_key = creds.get('api_key')
        client_code = creds.get('client_code')
        pin = creds.get('pin')
        totp_secret = creds.get('totp_secret')

        if not (api_key and client_code and pin and totp_secret):
            return False, "Angel One credentials missing"

        # Ensure cwd is writable so SmartConnect logger doesn't throw [Errno 30] Read-only file system
        proj_dir = os.path.dirname(os.path.abspath(__file__))
        try:
            os.chdir(proj_dir)
            os.makedirs(os.path.join(proj_dir, "logs"), exist_ok=True)
        except Exception:
            pass

        try:
            client = SmartConnect(api_key=api_key, timeout=4)
            totp = pyotp.TOTP(totp_secret).now()
            res = client.generateSession(client_code, pin, totp)
            if res and isinstance(res, dict) and res.get('status'):
                self.smart_api = client
                self.session_data = res.get('data', {})
                self.last_login_time = time.time()
                name = self.session_data.get('name', client_code)
                print(f"✅ Angel One Connected! Logged in as: {name} ({client_code})", flush=True)
                return True, self.session_data
            else:
                err = res.get('message', 'Login failed') if isinstance(res, dict) else str(res)
                return False, err
        except Exception as e:
            return False, str(e)

    def ensure_session(self, force=False):
        with self._lock:
            # Re-login only if forced or no session or older than 4 hours (14400s)
            if not force and self.smart_api and self.session_data and (time.time() - self.last_login_time < 14400):
                return True
            if force:
                self.smart_api = None
                self.session_data = None
            success, msg = self.login(force=force)
            if not success:
                # If we already had an active session and it wasn't forced, keep using it
                if not force and self.smart_api and self.session_data:
                    return True
                print(f"⚠️ Angel One Auto-Login Warning: {msg}", flush=True)
                return False
            return True

    def get_available_cash(self, force_refresh=False):
        # 1. Fast Cache Path (Return cached cash if fetched within 60 seconds)
        if not force_refresh and (time.time() - self.last_cash_time < 60) and self.cached_cash is not None:
            return self.cached_cash

        # Throttle repeated calls even on failure to avoid rate limit loops
        if not force_refresh and (time.time() - self.last_cash_time < 30):
            return self.cached_cash if self.cached_cash is not None else 0.0

        if not self.ensure_session():
            self.last_cash_time = time.time()
            return self.cached_cash if self.cached_cash is not None else 0.0

        with self._lock:
            # Re-check cache inside lock
            if not force_refresh and (time.time() - self.last_cash_time < 60) and self.cached_cash is not None:
                return self.cached_cash

            self.last_cash_time = time.time()  # Recorded immediately to prevent runaway spam

            try:
                rms = self.smart_api.rmsLimit()

                # Check for Invalid Token (AG8001)
                is_invalid_token = False
                if isinstance(rms, dict):
                    err_code = str(rms.get('errorCode', ''))
                    err_msg = str(rms.get('message', '')).lower()
                    if err_code == 'AG8001' or 'invalid token' in err_msg or rms.get('status') is False:
                        if 'invalid token' in err_msg or err_code == 'AG8001':
                            is_invalid_token = True

                if is_invalid_token:
                    print("🔄 Angel One JWT Token Expired (AG8001). Regenerating session with TOTP...", flush=True)
                    if self.ensure_session(force=True):
                        rms = self.smart_api.rmsLimit()

                if rms and isinstance(rms, dict) and rms.get('status') and 'data' in rms:
                    cash_val = float(rms['data'].get('availablecash', 0.0) or 0.0)
                    # Record exact RMS cash even when 0.0000 so live trading fails closed cleanly
                    self.cached_cash = max(0.0, cash_val)
                    return self.cached_cash
            except Exception as e:
                err_str = str(e).lower()
                if 'invalid token' in err_str or 'ag8001' in err_str:
                    print("🔄 Angel One Token Exception. Regenerating session with TOTP...", flush=True)
                    try:
                        self.ensure_session(force=True)
                    except Exception:
                        pass
        return self.cached_cash if self.cached_cash is not None else 0.0

    def execute_order(self, action, nse_symbol, quantity, product_type="INTRADAY"):
        """
        action: 'BUY' or 'SELL'
        nse_symbol: e.g. 'ITC.NS' or 'HDFCBANK.NS'
        quantity: number of shares (int)
        product_type: 'INTRADAY' (MIS) or 'DELIVERY' (CNC)
        """
        if not self.ensure_session():
            return False, "Not authenticated with Angel One"

        clean_sym = nse_symbol.replace('.NS', '').replace('.BO', '').upper()
        tradingsymbol = f"{clean_sym}-EQ"
        token_info = self.tokens_map.get(tradingsymbol)

        if not token_info:
            return False, f"Token not found for {tradingsymbol}"

        symbol_token = str(token_info.get('token'))

        order_params = {
            "variety": "NORMAL",
            "tradingsymbol": tradingsymbol,
            "symboltoken": symbol_token,
            "transactiontype": action.upper(),
            "exchange": "NSE",
            "ordertype": "MARKET",
            "producttype": product_type.upper(),
            "duration": "DAY",
            "quantity": str(int(quantity))
        }

        with self._lock:
            try:
                print(f"🚀 Placing Angel One {action} order: {quantity} shares of {tradingsymbol} ({product_type})...", flush=True)
                order_res = self.smart_api.placeOrderFullResponse(order_params)

                # Check if token expired during order placement
                is_invalid_token = False
                if isinstance(order_res, dict):
                    err_code = str(order_res.get('errorCode', ''))
                    err_msg = str(order_res.get('message', '')).lower()
                    if err_code == 'AG8001' or 'invalid token' in err_msg:
                        is_invalid_token = True

                if is_invalid_token:
                    print("🔄 Angel One Token Expired during order placement. Re-authenticating with TOTP...", flush=True)
                    if self.ensure_session(force=True):
                        order_res = self.smart_api.placeOrderFullResponse(order_params)

                if order_res and isinstance(order_res, dict) and order_res.get('status'):
                    order_id = order_res.get('data', {}).get('orderid', 'SUCCESS')
                    print(f"✅ Angel One {action} Executed Successfully! Order ID: {order_id}", flush=True)
                    return True, order_id
                elif isinstance(order_res, str) and len(order_res) > 5:
                    print(f"✅ Angel One {action} Executed Successfully! Order ID: {order_res}", flush=True)
                    return True, order_res
                else:
                    err_msg = order_res.get('message', str(order_res)) if isinstance(order_res, dict) else str(order_res)
                    print(f"⚠️ Angel One Order Warning: {err_msg}", flush=True)
                    return False, err_msg
            except Exception as e:
                return False, str(e)

    def _handle_api_issue(self, err_obj):
        """Trip brief cooldown on AB1021 rate limits or network timeouts so Yahoo v8 fallback takes over instantly."""
        msg = str(err_obj).lower()
        code = str(err_obj.get('errorcode', err_obj.get('errorCode', ''))) if isinstance(err_obj, dict) else ''
        if code == 'AB1021' or 'ab1021' in msg or 'too many requests' in msg or 'timed out' in msg or 'timeout' in msg:
            self._angel_cooldown_until = time.time() + 35.0
            return True
        if code == 'AG8001' or 'invalid token' in msg:
            try:
                self.ensure_session(force=True)
            except Exception:
                pass
        return False

    def refresh_all_ltps_batch(self, nse_symbols):
        """Fetch live 0-second LTP for up to 50 NSE symbols in ONE SmartAPI batch call."""
        now_ts = time.time()
        if now_ts < self._angel_cooldown_until:
            return {}
        if not self.ensure_session():
            return {}

        tokens = []
        for sym in nse_symbols:
            if not (sym.endswith('.NS') or sym.endswith('.BO')):
                continue
            clean_sym = sym.replace('.NS', '').replace('.BO', '').upper()
            t_info = self.tokens_map.get(f"{clean_sym}-EQ")
            if t_info and t_info.get('token'):
                tokens.append(str(t_info['token']))
        if not tokens:
            return {}

        updated = {}
        with self._api_throttle_lock:
            if time.time() < self._angel_cooldown_until:
                return {}
            try:
                res = self.smart_api.getMarketData('LTP', {'NSE': tokens[:50]})
                if isinstance(res, dict) and res.get('status') and isinstance(res.get('data'), dict):
                    fetched = res['data'].get('fetched', [])
                    ts_now = time.time()
                    with self._cache_lock:
                        for item in fetched:
                            tsym = str(item.get('tradingSymbol', '')).upper()
                            ltp = float(item.get('ltp', 0.0) or 0.0)
                            if tsym and ltp > 0:
                                self._ltp_cache[tsym] = (ts_now, ltp)
                                updated[tsym] = ltp
                elif res:
                    self._handle_api_issue(res)
            except Exception as e:
                self._handle_api_issue(e)
        return updated

    def get_live_ltp(self, nse_symbol, cache_only=False):
        """
        Fetches official NSE real-time Last Traded Price (0-second delay) with 15s cache & batch/cooldown protection.
        """
        clean_sym = nse_symbol.replace('.NS', '').replace('.BO', '').upper()
        tradingsymbol = f"{clean_sym}-EQ"

        with self._cache_lock:
            cached = self._ltp_cache.get(tradingsymbol)
            if cached and (time.time() - cached[0]) < 20.0:
                return cached[1]

        if cache_only or time.time() < self._angel_cooldown_until:
            return None
        if not self.ensure_session():
            return None

        token_info = self.tokens_map.get(tradingsymbol)
        if not token_info:
            return None
        symbol_token = str(token_info.get('token'))

        with self._api_throttle_lock:
            if time.time() < self._angel_cooldown_until:
                return None
            try:
                res = self.smart_api.ltpData('NSE', tradingsymbol, symbol_token)
                if res and isinstance(res, dict) and res.get('status') and 'data' in res:
                    ltp = float(res['data'].get('ltp', 0.0))
                    if ltp > 0:
                        with self._cache_lock:
                            self._ltp_cache[tradingsymbol] = (time.time(), ltp)
                        return ltp
                elif res:
                    self._handle_api_issue(res)
            except Exception as e:
                self._handle_api_issue(e)
        return None

    def get_live_candles(self, nse_symbol, interval='FIVE_MINUTE'):
        """
        Fetches official NSE historical/live candles from Angel One SmartAPI using strict IST timestamps,
        45s cache, and serialized rate-limit spacing to eliminate AB1021 throttling.
        """
        import pandas as pd
        from datetime import datetime, timedelta, timezone

        clean_sym = nse_symbol.replace('.NS', '').replace('.BO', '').upper()
        tradingsymbol = f"{clean_sym}-EQ"
        cache_key = f"{tradingsymbol}_{interval}"

        with self._cache_lock:
            cached = self._candle_cache.get(cache_key)
            if cached and (time.time() - cached[0]) < 45.0:
                return cached[1].copy()

        if time.time() < self._angel_cooldown_until:
            return None
        if not self.ensure_session():
            return None

        token_info = self.tokens_map.get(tradingsymbol)
        if not token_info:
            return None
        symbol_token = str(token_info.get('token'))

        ist_tz = timezone(timedelta(hours=5, minutes=30))
        now_ist = datetime.now(ist_tz)
        from_d = (now_ist - timedelta(days=5)).strftime('%Y-%m-%d 09:15')
        to_d = now_ist.strftime('%Y-%m-%d %H:%M')

        with self._api_throttle_lock:
            # Re-check cache & cooldown after waiting on lock
            with self._cache_lock:
                cached = self._candle_cache.get(cache_key)
                if cached and (time.time() - cached[0]) < 45.0:
                    return cached[1].copy()
            if time.time() < self._angel_cooldown_until:
                return None

            elapsed = time.time() - self._last_candle_api_ts
            if elapsed < 0.40:
                time.sleep(0.40 - elapsed)
            self._last_candle_api_ts = time.time()

            try:
                params = {
                    'exchange': 'NSE',
                    'symboltoken': symbol_token,
                    'interval': interval,
                    'fromdate': from_d,
                    'todate': to_d
                }
                res = self.smart_api.getCandleData(params)
                if res and isinstance(res, dict) and res.get('status') and 'data' in res and res['data']:
                    rows = []
                    for c in res['data']:
                        rows.append({
                            'timestamp': pd.to_datetime(c[0]),
                            'open': float(c[1]),
                            'high': float(c[2]),
                            'low': float(c[3]),
                            'close': float(c[4]),
                            'volume': float(c[5])
                        })
                    if rows:
                        df = pd.DataFrame(rows)
                        if not df.empty:
                            with self._cache_lock:
                                self._candle_cache[cache_key] = (time.time(), df)
                            return df.copy()
                elif res:
                    self._handle_api_issue(res)
            except Exception as e:
                self._handle_api_issue(e)
        return None

# Singleton Instance
angel_engine = AngelOneEngine()
