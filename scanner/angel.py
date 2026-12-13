# =============================================================================
#  ANGEL ONE SmartAPI  -  real-time intraday prices (no 15-minute delay)
# -----------------------------------------------------------------------------
#  Used only for the LIVE updates during market hours. It logs in with the four
#  GitHub Secrets (ANGEL_API_KEY, ANGEL_CLIENT_CODE, ANGEL_PIN, ANGEL_TOTP_SECRET).
#  If they are missing or the login fails, the scanner falls back to Yahoo.
#  It only READS prices - it never places orders.
# =============================================================================
import os
import time

import pandas as pd
import requests

SCRIP_MASTER = ("https://margincalculator.angelbroking.com/OpenAPI_File/files/"
                "OpenAPIScripMaster.json")
INDEX_TOKENS = {"^NSEI": "99926000", "^NSEBANK": "99926009"}   # Nifty 50, Nifty Bank
SUFFIX_ORDER = ["-EQ", "-BE", "-SM", "-ST"]


def has_credentials():
    return all(os.environ.get(k) for k in
               ["ANGEL_API_KEY", "ANGEL_CLIENT_CODE", "ANGEL_PIN", "ANGEL_TOTP_SECRET"])


def connect(log=print):
    """Log in to SmartAPI. Returns a connection, or None."""
    if not has_credentials():
        log("  Angel One: no secrets set - using Yahoo for live prices")
        return None
    try:
        import pyotp
        from SmartApi import SmartConnect
        obj = SmartConnect(api_key=os.environ["ANGEL_API_KEY"])
        totp = pyotp.TOTP(os.environ["ANGEL_TOTP_SECRET"].replace(" ", "")).now()
        res = obj.generateSession(os.environ["ANGEL_CLIENT_CODE"], os.environ["ANGEL_PIN"], totp)
        if not res or not res.get("status"):
            log(f"  Angel One login failed: {res.get('message') if res else 'no reply'}")
            return None
        log("  Angel One: logged in")
        return obj
    except Exception as e:
        log(f"  Angel One login error: {e}")
        return None


def token_map(symbols):
    """NSE symbol -> Angel token, from Angel's public instrument list."""
    data = requests.get(SCRIP_MASTER, timeout=60).json()
    best = {}
    for it in data:
        if it.get("exch_seg") != "NSE":
            continue
        ts = it.get("symbol", "")
        for rank, suf in enumerate(SUFFIX_ORDER):
            if ts.endswith(suf):
                name = ts[: -len(suf)]
                if name in symbols and (name not in best or rank < best[name][0]):
                    best[name] = (rank, it["token"])
    return {k: v[1] for k, v in best.items()}


def live_bars(obj, symbols, log=print):
    """Today's live open/high/low/last/volume for each symbol (plus Nifty and
    Bank Nifty under their Yahoo codes). Returns a DataFrame indexed by symbol."""
    tokens = token_map(set(symbols))
    tokens.update(INDEX_TOKENS)
    by_token = {v: k for k, v in tokens.items()}
    rows = []
    items = list(tokens.values())
    for i in range(0, len(items), 50):
        batch = items[i:i + 50]
        for attempt in range(3):
            try:
                res = obj.getMarketData("FULL", {"NSE": batch})
                for q in (res.get("data") or {}).get("fetched", []):
                    sym = by_token.get(str(q.get("symbolToken")))
                    if sym:
                        rows.append({"symbol": sym, "open": q.get("open"), "high": q.get("high"),
                                     "low": q.get("low"), "close": q.get("ltp"),
                                     "volume": q.get("tradeVolume", 0)})
                break
            except Exception as e:
                log(f"  Angel quote batch failed ({e}), retrying")
                time.sleep(2)
        time.sleep(1.1)       # SmartAPI allows about 1 quote request per second
    log(f"  Angel One: live prices for {len(rows)} symbols")
    return pd.DataFrame(rows).drop_duplicates("symbol").set_index("symbol") if rows else None
