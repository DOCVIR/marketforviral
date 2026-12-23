# =============================================================================
#  MARKETFORVIRAL.COM  -  End-of-Day NSE Scanner
# -----------------------------------------------------------------------------
#  What this file does (in simple words):
#   1. Checks whether NSE has published today's "bhavcopy" (the official
#      end-of-day price file). If not, it quietly stops and tries again later.
#   2. Downloads the Nifty 500 stock list (with each stock's sector) from NSE.
#   3. Downloads ~2 years of daily price history from Yahoo Finance, and puts
#      today's official NSE bhavcopy prices on top as the latest day.
#   4. Calculates RSI, EMAs, ADR, turnover, RS ranking and weekly SMAs.
#   5. Runs the 4 scans + the Markets panel and saves everything into
#      docs/data.json, which the website (docs/index.html) reads and shows.
#
#  This runs automatically on GitHub every weekday (see .github/workflows).
#  You never need to run it yourself, but you can:  python scanner/scanner.py
# =============================================================================

# ---- Libraries (installed automatically by GitHub; locally use:
#      pip install pandas numpy requests yfinance) ----------------------------
import io
import json
import math
import os
import sys
import time
import zipfile
from datetime import datetime, timedelta, timezone, time as dtime
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import yfinance as yf

import angel
from nse_store import NSEStore


# =============================================================================
#  SETTINGS  -  CHANGE THESE NUMBERS TO TUNE THE SCANNER
#  (Edit the number, save the file, and the next daily run will use it.)
# =============================================================================

# --- Base filter: every stock must pass ALL of these to appear in any widget --
MIN_6M_MOVE_PCT = 30.0        # Stock must be UP more than this % in ~6 months
SIX_MONTH_DAYS = 126          # Trading days counted as "6 months" (used for RS ranking)
#  The 6-month filter itself works like TradingView: price now vs. the close
#  6 calendar months ago. Stocks listed less than 6 months ago use their
#  performance since listing (TradingView does the same).
MIN_ADR_PCT = 2.0             # Average Daily Range % must be above this
ADR_DAYS = 14                 # Days for ADR. TradingView formula:
                              # (average High - average Low) / Close x 100
MIN_TURNOVER_CR = 10.0        # Price x volume must be above ₹ this many crore (10 Cr = 100M INR)
TURNOVER_DAYS = 1             # 1 = today only (like TradingView "Price x vol"); 20 = 20-day average

# --- Which stocks to scan ------------------------------------------------------
#     "ALL_NSE"  = every NSE stock (EQ/BE series) that passes the turnover filter
#     "NIFTY500" = only Nifty 500 stocks
UNIVERSE = "ALL_NSE"
INCLUDE_SME = True            # True = also scan NSE SME (Emerge) stocks, like TradingView

# --- Indicator lengths --------------------------------------------------------
RSI_LEN = 14                  # RSI period
RSI_SMA_LEN = 10              # SMA of RSI (widget 1)
RSI_MIN = 50                  # "RSI is above" level (widgets 2 and 4)
RSI_HOT = 70                  # RSI level for widget 3
EMA_FAST, EMA_MID, EMA_SLOW = 20, 50, 200

# --- "Crossed" means: crossed today, or within the last N trading days -------
#     1 = today only, 3 = today + 2 previous days
CROSS_LOOKBACK_DAYS = 3

# --- RS ranking (1 = weakest, 99 = strongest, ranked inside the Nifty 500) ----
#     The three weights should add up to 1.0
RS_WEIGHT_6M = 0.40
RS_WEIGHT_3M = 0.30
RS_WEIGHT_1M = 0.30

# --- Weekly moving averages used for row highlighting -------------------------
WEEKLY_SMA_SHORT = 10
WEEKLY_SMA_LONG = 20

# --- Markets panel: name shown on the site -> Yahoo Finance code --------------
MARKETS = {
    "Nifty 50": "^NSEI",
    "Bank Nifty": "^NSEBANK",
    "Gold": "GC=F",
    "Silver": "SI=F",
    "Dollar Index (DXY)": "DX-Y.NYB",
}

# --- IPO breakout widget (does NOT use the base filter above) ---------------
IPO_YEARS = 5                 # IPOs listed in the last this-many years
IPO_FIRST_PERIOD_DAYS = 182   # "First 6 months" after listing (calendar days)
IPO_LISTING_WEEK_DAYS = 5     # "Listing week" = first this-many trading sessions

IPO_NEAR_PCT = 85             # Intraday: watch IPOs whose close is within this % of their level

# --- Intraday (LIVE) updates: prices from Yahoo Finance, ~15 minutes delayed --
INTRADAY_START = dtime(9, 15)   # IST
INTRADAY_END = dtime(15, 45)    # IST (a little after the close for the last tick)

# --- Chart popup: how many daily candles to save for each listed stock -------
CHART_BARS = 250

# --- Where prices come from -----------------------------------------------------
#     "NSE"   = our own history built from NSE's daily bhavcopy files (official)
#     "YAHOO" = Yahoo Finance (the old way)
#     Live intraday prices: Angel One when its 4 GitHub Secrets are set, else Yahoo.
DATA_SOURCE = "NSE"
HISTORY_YEARS = 6             # years of NSE history kept (IPO widget needs ~5.5)
NSE_INDEX_NAMES = {"^NSEI": "Nifty 50", "^NSEBANK": "Nifty Bank"}

# --- How far back to look for the most recent bhavcopy ------------------------
LOOKBACK_CALENDAR_DAYS = 7

# =============================================================================
#  (You normally don't need to change anything below this line.)
# =============================================================================

ROOT = Path(__file__).resolve().parent.parent
OUTPUT_FILE = ROOT / "docs" / "data.json"
CHART_DIR = ROOT / "docs" / "charts"
FNO_FILE = ROOT / "docs" / "fno.json"        # F&O stock list, for the small FNO tag
STORE_DIR = ROOT / "data" / "nse"           # saved in GitHub's build cache
NIFTY500_CACHE = ROOT / "scanner" / "nifty500_cache.csv"
EQUITY_LIST_CACHE = ROOT / "scanner" / "equity_list_cache.csv"
IPO_WATCH_FILE = ROOT / "scanner" / "ipo_watch.json"   # made by the EOD run, used intraday
UNIVERSE_FILE = ROOT / "scanner" / "universe.csv"      # today's scan list, used intraday
SECTOR_CACHE = ROOT / "scanner" / "sector_cache.json"  # sectors for non-Nifty 500 stocks
IST = timezone(timedelta(hours=5, minutes=30))

NSE_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/",
}


def log(msg):
    """Print a message with the Indian time, so the GitHub log is easy to read."""
    print(f"[{datetime.now(IST):%Y-%m-%d %H:%M:%S} IST] {msg}", flush=True)


# -----------------------------------------------------------------------------
#  STEP 1  -  Talk to NSE: bhavcopy + Nifty 500 list
# -----------------------------------------------------------------------------
def nse_session():
    """Open a browser-like connection to NSE (NSE blocks plain scripts)."""
    s = requests.Session()
    s.headers.update(NSE_HEADERS)
    try:
        s.get("https://www.nseindia.com/", timeout=15)   # picks up cookies
    except Exception:
        pass  # archives usually work even without the cookies
    return s


def fetch_bhavcopy(session, day):
    """Download the official NSE end-of-day file for one date.
    Returns a table of stocks, or None if NSE hasn't published it."""
    url = ("https://nsearchives.nseindia.com/content/cm/"
           f"BhavCopy_NSE_CM_0_0_0_{day:%Y%m%d}_F_0000.csv.zip")
    for attempt in range(3):
        try:
            r = session.get(url, timeout=30)
            if r.status_code == 404:
                return None
            if r.status_code == 200 and r.content[:2] == b"PK":
                with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                    with z.open(z.namelist()[0]) as f:
                        df = pd.read_csv(f)
                df.columns = [c.strip() for c in df.columns]
                series = ["EQ", "BE"] + (["SM", "ST"] if INCLUDE_SME else [])
                df = df[df["SctySrs"].astype(str).str.strip().isin(series)]
                df = df.rename(columns={
                    "TckrSymb": "symbol", "OpnPric": "open", "HghPric": "high",
                    "LwPric": "low", "ClsPric": "close", "PrvsClsgPric": "prev_close",
                    "TtlTradgVol": "volume", "TtlTrfVal": "turnover"})
                df["symbol"] = df["symbol"].astype(str).str.strip()
                return df.set_index("symbol")[
                    ["open", "high", "low", "close", "prev_close", "volume", "turnover"]]
        except Exception as e:
            log(f"  bhavcopy attempt {attempt + 1} failed: {e}")
        time.sleep(3)
    return None


def find_latest_bhavcopy(session, today):
    """Look back day by day (skipping weekends) for the newest bhavcopy."""
    for back in range(LOOKBACK_CALENDAR_DAYS):
        day = today - timedelta(days=back)
        if day.weekday() >= 5:      # Saturday / Sunday
            continue
        log(f"Checking bhavcopy for {day:%d-%b-%Y} ...")
        df = fetch_bhavcopy(session, day)
        if df is not None and len(df) > 100:
            log(f"  found: {len(df)} stocks")
            return day, df
    return None, None


def fetch_nifty500(session):
    """Get the Nifty 500 list with company name and sector (Industry)."""
    url = "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv"
    try:
        r = session.get(url, timeout=30)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text))
        df.columns = [c.strip() for c in df.columns]
        df = df.rename(columns={"Symbol": "symbol", "Company Name": "name",
                                "Industry": "sector"})[["symbol", "name", "sector"]]
        if len(df) > 400:
            df.to_csv(NIFTY500_CACHE, index=False)    # keep a backup copy
            return df
    except Exception as e:
        log(f"Nifty 500 download failed ({e}); using saved copy")
    return pd.read_csv(NIFTY500_CACHE)


def fetch_equity_list(session):
    """NSE's master list of all listed stocks (series EQ/BE) with names and
    listing dates."""
    url = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
    df = None
    try:
        r = session.get(url, timeout=30)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text))
        df.columns = [c.strip() for c in df.columns]
        if len(df) > 1000:
            df.to_csv(EQUITY_LIST_CACHE, index=False)
        else:
            df = None
    except Exception as e:
        log(f"Equity list download failed ({e}); using saved copy")
    if df is None:
        df = pd.read_csv(EQUITY_LIST_CACHE)
    df = df.rename(columns={"SYMBOL": "symbol", "NAME OF COMPANY": "name",
                            "SERIES": "series", "DATE OF LISTING": "listed"})
    df["listed"] = pd.to_datetime(df["listed"].astype(str).str.strip(),
                                  format="%d-%b-%Y", errors="coerce")
    df = df[df["series"].astype(str).str.strip().isin(["EQ", "BE"])]
    df["symbol"] = df["symbol"].astype(str).str.strip()
    return df[["symbol", "name", "listed"]].reset_index(drop=True)


def update_fno_list(session):
    """Save the stocks that trade in NSE futures & options (from NSE's official
    lot-size file) for the FNO tag. If NSE fails, the last saved list is kept."""
    url = "https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv"
    try:
        r = session.get(url, timeout=30)
        r.raise_for_status()
        rows = [[c.strip() for c in line.split(",")] for line in r.text.splitlines()]
        # Indices come first; stocks start after the "Derivatives on Individual Securities" row
        start = next(i for i, c in enumerate(rows) if c[0].startswith("Derivatives on Individual"))
        symbols = sorted({c[1] for c in rows[start + 1:] if len(c) > 1 and c[1]})
        if len(symbols) < 100:
            raise ValueError(f"only {len(symbols)} stocks in the file")
        FNO_FILE.write_text(json.dumps({"symbols": symbols}, indent=0))
        log(f"  F&O list: {len(symbols)} stocks")
    except Exception as e:
        log(f"F&O list download failed ({e}); keeping the saved list")


def fetch_ipo_list(equity_list, today):
    """Stocks first listed on NSE in the last IPO_YEARS years."""
    since = pd.Timestamp(today) - pd.DateOffset(years=IPO_YEARS)
    return equity_list[equity_list["listed"] >= since].reset_index(drop=True)


def build_universe(nifty500, equity_list, bhav):
    """The list of stocks to scan, with name and sector for each."""
    if UNIVERSE == "NIFTY500":
        syms = nifty500["symbol"].tolist()
    else:
        traded_cr = bhav["close"] * bhav["volume"] / 1e7
        floor = MIN_TURNOVER_CR if TURNOVER_DAYS == 1 else MIN_TURNOVER_CR / 3
        syms = sorted(traded_cr[traded_cr > floor].index)
    names = dict(zip(equity_list["symbol"], equity_list["name"]))
    names.update(dict(zip(nifty500["symbol"], nifty500["name"])))
    sectors = load_sector_cache()
    sectors.update(dict(zip(nifty500["symbol"], nifty500["sector"])))
    return pd.DataFrame({"symbol": syms,
                         "name": [names.get(x, x) for x in syms],
                         "sector": [sectors.get(x, "") for x in syms]})


def load_sector_cache():
    try:
        return json.loads(SECTOR_CACHE.read_text())
    except Exception:
        return {}


def nse_sector(session, sym):
    """Industry of one stock from NSE's quote page data."""
    r = session.get("https://www.nseindia.com/api/quote-equity",
                    params={"symbol": sym}, timeout=15)
    r.raise_for_status()
    info = r.json().get("industryInfo") or {}
    return info.get("basicIndustry") or info.get("industry") or info.get("sector") or ""


def fill_sectors(scans, max_lookups=80):
    """Stocks outside the Nifty 500 have no sector in NSE's index files, so look
    them up once (NSE first, then Yahoo) and remember them in sector_cache.json.
    Failed lookups are not saved, so they are tried again next time."""
    cache = {k: v for k, v in load_sector_cache().items() if v}
    session = None
    looked = 0
    for rows in scans.values():
        for row in rows:
            if row.get("sector"):
                continue
            sym = row["symbol"]
            if sym not in cache and looked < max_lookups:
                looked += 1
                found = ""
                try:
                    session = session or nse_session()
                    found = nse_sector(session, sym)
                    time.sleep(0.4)
                except Exception:
                    pass
                if not found:
                    try:
                        info = yf.Ticker(sym + ".NS").info or {}
                        found = info.get("industry") or info.get("sector") or ""
                    except Exception:
                        pass
                if found:
                    cache[sym] = found
            row["sector"] = cache.get(sym, "")
    SECTOR_CACHE.write_text(json.dumps(cache, indent=0, sort_keys=True))
    if looked:
        log(f"  looked up {looked} sectors, {sum(1 for r in scans.values() for x in r if x['sector'])} rows now have one")


# -----------------------------------------------------------------------------
#  STEP 2  -  Price history from Yahoo Finance
# -----------------------------------------------------------------------------
def download_yahoo(tickers, period="2y"):
    """Download daily candles for many tickers. Returns dict of wide tables
    (rows = dates, columns = tickers) for open/high/low/close/volume."""
    frames = []
    for i in range(0, len(tickers), 100):          # 100 at a time = polite
        chunk = tickers[i:i + 100]
        for attempt in range(3):
            try:
                d = yf.download(chunk, period=period, interval="1d",
                                auto_adjust=False, group_by="column",
                                threads=True, progress=False)
                if d is not None and not d.empty:
                    frames.append(d)
                    break
            except Exception as e:
                log(f"  Yahoo attempt {attempt + 1} failed: {e}")
            time.sleep(5)
        time.sleep(1)
    if not frames:
        raise RuntimeError("Yahoo Finance returned no data")
    data = pd.concat(frames, axis=1)
    out = {}
    for field in ["Open", "High", "Low", "Close", "Volume"]:
        w = data[field].copy()
        if isinstance(w, pd.Series):
            w = w.to_frame(tickers[0])
        w.index = pd.to_datetime(w.index).tz_localize(None).normalize()
        w = w[~w.index.duplicated(keep="last")].sort_index()
        out[field.lower()] = w
    return out


def add_bhavcopy_day(px, bhav, day, symbols):
    """Write today's official NSE prices into the history (overwrites Yahoo's
    row for that day if it has one, or adds the day if Yahoo doesn't yet)."""
    ts = pd.Timestamp(day)
    cols = [s for s in symbols if s in bhav.index]
    for field in ["open", "high", "low", "close", "volume"]:
        w = px[field]
        if ts not in w.index:
            w.loc[ts] = np.nan
        w.loc[ts, cols] = bhav.loc[cols, field].astype(float).values
        px[field] = w.sort_index()
    # Drop any later junk rows (Yahoo occasionally shows a partial next day)
    for field in px:
        px[field] = px[field][px[field].index <= ts]
    return px


# -----------------------------------------------------------------------------
#  STEP 3  -  Indicators
# -----------------------------------------------------------------------------
def rsi(close, n=RSI_LEN):
    """Wilder's RSI - same formula TradingView uses."""
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = gain / loss
    return 100 - 100 / (1 + rs)


def ema(close, n):
    return close.ewm(span=n, adjust=False, min_periods=n).mean()


def cross_age(a, b, lookback=CROSS_LOOKBACK_DAYS):
    """For every stock: how many days ago did line `a` cross ABOVE line `b`?
    0 = today, 1 = yesterday, ... ; NaN = no cross in the window, or `a`
    has since fallen back below `b`."""
    b_prev = b.shift(1) if isinstance(b, pd.DataFrame) else b
    crossed = (a > b) & (a.shift(1) <= b_prev)
    still_above = (a > b).iloc[-1]
    recent = crossed.iloc[-lookback:][::-1]          # newest first
    age = pd.Series(np.nan, index=a.columns)
    for i, (_, row) in enumerate(recent.iterrows()):
        age = age.where(age.notna() | ~row, i)
    return age.where(still_above)


def weekly_status(close):
    """Is the latest price above the weekly SMA10 / SMA20? (Weeks end Friday;
    the current unfinished week uses the latest price.)"""
    wk = close.resample("W-FRI").last()
    sma_s = wk.rolling(WEEKLY_SMA_SHORT).mean().iloc[-1]
    sma_l = wk.rolling(WEEKLY_SMA_LONG).mean().iloc[-1]
    last = close.ffill().iloc[-1]
    return last > sma_s, last > sma_l


def perf_6m_tv(close, opens=None):
    """6-month performance the TradingView way: latest close vs. the close on
    or before the date 6 calendar months ago. Newer listings: since listing."""
    ref_date = close.index[-1] - pd.DateOffset(months=6)
    past = close[close.index <= ref_date]
    base = past.ffill().iloc[-1] if len(past) else pd.Series(np.nan, index=close.columns)
    # TradingView measures new listings from the listing-day OPEN price
    first = (opens if opens is not None else close).bfill().iloc[0]
    listed_recently = close.apply(lambda c: c.first_valid_index() is not None
                                  and c.first_valid_index() > ref_date)
    base = base.where(~listed_recently, first)
    return (close.ffill().iloc[-1] / base - 1) * 100


def pct_change(close, days):
    return (close.iloc[-1] / close.iloc[-1 - days] - 1) * 100


def rs_rank(r6, r3, r1):
    """Composite RS score ranked from 1 (weakest) to 99 (strongest)."""
    score = RS_WEIGHT_6M * r6 + RS_WEIGHT_3M * r3 + RS_WEIGHT_1M * r1
    pct = score.rank(pct=True)
    return (pct * 98 + 1).round()


# -----------------------------------------------------------------------------
#  STEP 4  -  Scans
# -----------------------------------------------------------------------------
def clean(v, nd=2):
    """Make numbers safe for the website (no NaN / infinity)."""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, nd)


def run_stock_scans(px, universe, turnover_offset=0):
    close, high, low, vol = px["close"], px["high"], px["low"], px["volume"]
    close = close.ffill(limit=3)

    r = rsi(close)
    r_sma = r.rolling(RSI_SMA_LEN).mean()
    e20, e50, e200 = ema(close, EMA_FAST), ema(close, EMA_MID), ema(close, EMA_SLOW)
    # ADR% exactly like TradingView: (SMA(high) - SMA(low)) / close x 100
    adr = ((high.rolling(ADR_DAYS, min_periods=5).mean()
            - low.rolling(ADR_DAYS, min_periods=5).mean()) / close * 100).iloc[-1]
    # turnover_offset=1 intraday: today's volume is still partial, so use the last full day
    turnover_cr = (close * vol).rolling(TURNOVER_DAYS).mean().iloc[-1 - turnover_offset] / 1e7
    r6, r3, r1 = pct_change(close, SIX_MONTH_DAYS), pct_change(close, 63), pct_change(close, 21)
    perf6 = perf_6m_tv(close, px["open"].reindex_like(close))          # used for the base filter
    rs = rs_rank(r6, r3, r1)
    rs_score = RS_WEIGHT_6M * r6 + RS_WEIGHT_3M * r3 + RS_WEIGHT_1M * r1
    wk_s, wk_l = weekly_status(close)
    day_chg = pct_change(close, 1)

    last = lambda df: df.iloc[-1]
    stacked = (last(e20) > last(e50)) & (last(e50) > last(e200))
    base = (perf6 > MIN_6M_MOVE_PCT) & (adr > MIN_ADR_PCT) & (turnover_cr > MIN_TURNOVER_CR)

    age_rsi_sma = cross_age(r, r_sma)
    age_ema20 = cross_age(close, e20)
    age_rsi70 = cross_age(r, RSI_HOT)
    age_ema50 = cross_age(close, e50)
    rsi_ok = last(r) > RSI_MIN

    scans = {
        "rsi_sma": (base & age_rsi_sma.notna(), age_rsi_sma),
        "ema20": (base & age_ema20.notna() & rsi_ok & stacked, age_ema20),
        "rsi70": (base & age_rsi70.notna(), age_rsi70),
        "ema50": (base & age_ema50.notna() & rsi_ok & stacked, age_ema50),
    }

    info = universe.set_index("symbol")
    results = {}
    for key, (mask, age) in scans.items():
        rows = []
        for sym in mask[mask.fillna(False)].index:
            rows.append({
                "symbol": sym,
                "name": info.at[sym, "name"] if sym in info.index else sym,
                "sector": info.at[sym, "sector"] if sym in info.index else "",
                "close": clean(close[sym].iloc[-1]),
                "chg": clean(day_chg[sym]),
                "rsi": clean(r[sym].iloc[-1], 1),
                "rsi_sma": clean(r_sma[sym].iloc[-1], 1),
                "rs": clean(rs[sym], 0),
                "r6m": clean(perf6[sym], 1),
                "adr": clean(adr[sym]),
                "turnover": clean(turnover_cr[sym], 1),
                "cross_days": int(age[sym]),
                "wk10": bool(wk_s[sym]),
                "wk20": bool(wk_l[sym]),
            })
        rows.sort(key=lambda x: (x["cross_days"], -(x["rs"] or 0)))
        results[key] = rows
        log(f"  {key}: {len(rows)} stocks")

    stats = {"universe": int(close.iloc[-1].notna().sum()),
             "passed_base_filter": int(base.fillna(False).sum()),
             "base_list": sorted(base[base.fillna(False)].index.tolist())}
    return results, stats, rs_score.dropna()


def run_ipo_scan(px, ipos, sectors, nifty_scores, fixed=None):
    """IPO breakout widget.
    - Listed less than 6 months ago: close crosses above the LISTING-WEEK high.
    - Listed 6 months to 5 years ago: close crosses above the FIRST-6-MONTH high.
    `fixed`: breakout levels saved by the end-of-day run (used intraday).
    Returns (rows, {symbol: level}, {symbol: info for IPOs close to their level})."""
    close = px["close"].ffill(limit=3)
    high = px["high"]
    today = close.index[-1]
    rows, refs, near = [], {}, {}
    r_all = rsi(close)
    wk_s, wk_l = weekly_status(close)
    sorted_scores = np.sort(nifty_scores.values)
    for _, ipo in ipos.iterrows():
        sym, listed = ipo["symbol"], ipo["listed"]
        if sym not in close.columns:
            continue
        c = close[sym][close.index >= listed].dropna()
        h = high[sym].reindex(c.index).fillna(c)
        if len(c) < 2:
            continue
        if fixed is not None:                        # intraday: use the saved level
            f = fixed.get(sym)
            if not f:
                continue
            ref, ref_name = float(f["ref"]), f["ref_type"]
            start = int((c.index <= pd.Timestamp(f["window_end"])).sum())
        elif len(c) <= IPO_LISTING_WEEK_DAYS + 1:
            continue                                 # too new to judge
        elif (today - listed).days <= IPO_FIRST_PERIOD_DAYS:
            ref = h.iloc[:IPO_LISTING_WEEK_DAYS].max()
            ref_name = "Listing-week high"
            start = IPO_LISTING_WEEK_DAYS            # crosses only count after the week
        else:
            first = h[h.index <= listed + pd.Timedelta(days=IPO_FIRST_PERIOD_DAYS)]
            ref = first.max()
            ref_name = "First 6-month high"
            start = len(first)
        if fixed is None and np.isfinite(ref) and start > 0 and \
                c.iloc[-1] >= ref * IPO_NEAR_PCT / 100:
            near[sym] = {"ref": float(ref), "ref_type": ref_name, "name": ipo["name"],
                         "listed": f"{listed:%Y-%m-%d}",
                         "window_end": f"{c.index[start - 1]:%Y-%m-%d}"}
        after = c.iloc[start:]
        if len(after) < 2 or not np.isfinite(ref):
            continue
        cross = (after > ref) & (after.shift(1) <= ref)
        if start > 0:   # the first bar after the window compares with the window's last close
            cross.iloc[0] = (after.iloc[0] > ref) and (c.iloc[start - 1] <= ref)
        recent = cross.iloc[-CROSS_LOOKBACK_DAYS:][::-1]
        if after.iloc[-1] <= ref or not recent.any():
            continue
        age = int(np.argmax(recent.values))
        # RS: compare this stock's score with the Nifty 500 scores (1-99)
        rs_val = None
        if len(c) > SIX_MONTH_DAYS:
            sc = (RS_WEIGHT_6M * (c.iloc[-1] / c.iloc[-1 - SIX_MONTH_DAYS] - 1)
                  + RS_WEIGHT_3M * (c.iloc[-1] / c.iloc[-64] - 1)
                  + RS_WEIGHT_1M * (c.iloc[-1] / c.iloc[-22] - 1)) * 100
            pct = np.searchsorted(sorted_scores, sc) / max(len(sorted_scores), 1)
            rs_val = round(pct * 98 + 1)
        refs[sym] = float(ref)
        rows.append({
            "symbol": sym, "name": ipo["name"], "sector": sectors.get(sym, ""),
            "listed": f"{listed:%d-%b-%Y}", "ref_type": ref_name,
            "ref": clean(ref), "above_ref": clean((c.iloc[-1] / ref - 1) * 100),
            "close": clean(c.iloc[-1]), "chg": clean((c.iloc[-1] / c.iloc[-2] - 1) * 100),
            "rsi": clean(r_all[sym].iloc[-1], 1), "rs": rs_val,
            "cross_days": age, "wk10": bool(wk_s[sym]), "wk20": bool(wk_l[sym]),
        })
    rows.sort(key=lambda x: (x["cross_days"], -(x["rs"] or 0)))
    log(f"  ipo: {len(rows)} stocks")
    return rows, refs, near


def write_charts(symbols, px, refs=None):
    """Save a small chart file (docs/charts/SYMBOL.json) for every stock shown
    on the site, so the chart popup can draw candles + EMAs + RSI.
    Old files from previous days are removed to keep the site small."""
    CHART_DIR.mkdir(parents=True, exist_ok=True)
    for old in CHART_DIR.glob("*.json"):
        old.unlink()
    n = CHART_BARS
    refs = refs or {}
    for sym in symbols:
        o, h, l = px["open"][sym], px["high"][sym], px["low"][sym]
        c = px["close"][sym].ffill(limit=3)
        cf = c.to_frame(sym)
        r = rsi(cf)[sym]
        r_sma = r.rolling(RSI_SMA_LEN).mean()
        e20, e50, e200 = (ema(c, x) for x in (EMA_FAST, EMA_MID, EMA_SLOW))
        idx = c.dropna().index[-n:]
        f = lambda ser: [clean(v) for v in ser.reindex(idx)]
        data = {
            "t": [f"{d:%Y-%m-%d}" for d in idx],
            "o": f(o.fillna(c)), "h": f(h.fillna(c)), "l": f(l.fillna(c)), "c": f(c),
            "e20": f(e20), "e50": f(e50), "e200": f(e200),
            "rsi": [clean(v, 1) for v in r.reindex(idx)],
            "rsi_sma": [clean(v, 1) for v in r_sma.reindex(idx)],
            "ref": clean(refs.get(sym)),
        }
        (CHART_DIR / f"{sym}.json").write_text(json.dumps(data, separators=(",", ":")))
    log(f"  saved {len(symbols)} chart files")


def run_markets(data_day, store=None, live=None):
    """Markets panel: Nifty, Bank Nifty, Gold, Silver, DXY.
    Nifty / Bank Nifty come from NSE's own index files when available (plus the
    live price intraday); Gold, Silver and DXY come from Yahoo Finance."""
    rows = []
    for name, code in MARKETS.items():
        try:
            c = None
            if store is not None and code in NSE_INDEX_NAMES:
                idx = store.load_index(NSE_INDEX_NAMES[code],
                                       start=pd.Timestamp(data_day) - pd.DateOffset(years=2))
                if idx is not None and len(idx) > 200:
                    c = idx["close"].dropna()
                    if live is not None and code in live.index and pd.notna(live.at[code, "close"]):
                        c.loc[pd.Timestamp(data_day)] = float(live.at[code, "close"])
                        c = c.sort_index()
            if c is None:
                d = yf.download(code, period="2y", interval="1d", auto_adjust=False,
                                progress=False)
                c = d["Close"]
                c = (c.iloc[:, 0] if isinstance(c, pd.DataFrame) else c).dropna()
                c.index = pd.to_datetime(c.index).tz_localize(None).normalize()
            if code.startswith("^NSE"):
                c = c[c.index <= pd.Timestamp(data_day)]
            cf = c.to_frame(code)
            r = rsi(cf)[code]
            ws, wl = weekly_status(cf)
            last = c.iloc[-1]
            rows.append({
                "name": name, "code": code, "date": f"{c.index[-1]:%d-%b-%Y}",
                "close": clean(last), "chg": clean((last / c.iloc[-2] - 1) * 100),
                "w1": clean((last / c.iloc[-6] - 1) * 100),
                "m1": clean((last / c.iloc[-22] - 1) * 100),
                "m6": clean((last / c.iloc[-127] - 1) * 100),
                "rsi": clean(r.iloc[-1], 1),
                "rsi_sma": clean(r.rolling(RSI_SMA_LEN).mean().iloc[-1], 1),
                "ema20": bool(last > ema(cf, EMA_FAST)[code].iloc[-1]),
                "ema50": bool(last > ema(cf, EMA_MID)[code].iloc[-1]),
                "ema200": bool(last > ema(cf, EMA_SLOW)[code].iloc[-1]),
                "wk10": bool(ws[code]), "wk20": bool(wl[code]),
            })
        except Exception as e:
            log(f"  market {name} failed: {e}")
            rows.append({"name": name, "code": code, "error": True})
    return rows


# -----------------------------------------------------------------------------
#  MAIN  -  ties all the steps together
# -----------------------------------------------------------------------------
def load_px(symbols, period):
    """Yahoo history for NSE symbols, with the '.NS' removed from column names."""
    raw = download_yahoo([x + ".NS" for x in symbols], period=period)
    return {k: v.rename(columns=lambda c: c[:-3] if c.endswith(".NS") else c)
            for k, v in raw.items()}


def store_px(store, symbols, day, years):
    px = store.load(symbols, start=pd.Timestamp(day) - pd.Timedelta(days=int(365.25 * years)))
    if px is None:
        raise RuntimeError("NSE store is empty")
    return cut(px, day)


def add_live_day(px, live, day):
    """Put today's live prices in as the latest (still unfinished) day."""
    ts = pd.Timestamp(day)
    cols = [c for c in px["close"].columns if c in live.index]
    for k in ["open", "high", "low", "close", "volume"]:
        w = px[k]
        if ts not in w.index:
            w.loc[ts] = np.nan
        w.loc[ts, cols] = pd.to_numeric(live.loc[cols, k], errors="coerce").values
        px[k] = w.sort_index()
    return px


def get_live(symbols, today):
    """Live prices for today: Angel One (real-time) if set up, else Yahoo."""
    obj = angel.connect(log)
    if obj is not None:
        try:
            live = angel.live_bars(obj, symbols, log)
            if live is not None and len(live) > len(symbols) * 0.5:
                return live, "Angel One (real-time)"
        except Exception as e:
            log(f"  Angel One prices failed ({e}) - using Yahoo")
    raw = load_px(list(symbols), "5d")
    ts = pd.Timestamp(today)
    if ts not in raw["close"].index:
        return None, None
    live = pd.DataFrame({k: raw[k].loc[ts] for k in ["open", "high", "low", "close", "volume"]})
    for code in ["^NSEI", "^NSEBANK"]:
        try:
            d = yf.download(code, period="5d", interval="1d", auto_adjust=False, progress=False)
            d.index = pd.to_datetime(d.index).tz_localize(None).normalize()
            if ts in d.index:
                live.loc[code, "close"] = float(np.ravel(d.loc[ts, "Close"])[0])
        except Exception:
            pass
    return live.dropna(subset=["close"]), "Yahoo (about 15 min delayed)"


def merge_px(a, b):
    """Join two price sets; columns in `b` replace the same columns in `a`."""
    out = {}
    for k in a:
        keep = a[k].drop(columns=[c for c in b[k].columns if c in a[k].columns])
        out[k] = pd.concat([keep, b[k]], axis=1).sort_index()
    return out


def cut(px, day):
    return {k: v[v.index <= pd.Timestamp(day)] for k, v in px.items()}


def read_previous():
    try:
        return json.loads(OUTPUT_FILE.read_text())
    except Exception:
        return {}


def save_output(day, mode, stats, scans, markets, live_source=None):
    output = {
        "mode": mode,
        "source": "NSE bhavcopy" if DATA_SOURCE == "NSE" else "Yahoo Finance",
        "live_source": live_source,                         # "eod" = bhavcopy, "live" = intraday
        "data_date": f"{day:%Y-%m-%d}",
        "data_date_label": f"{day:%a, %d %b %Y}",
        "generated_at": f"{datetime.now(IST):%d %b %Y, %I:%M %p} IST",
        "stats": stats,
        "settings": {
            "min_6m_move": MIN_6M_MOVE_PCT, "min_adr": MIN_ADR_PCT,
            "adr_days": ADR_DAYS, "min_turnover_cr": MIN_TURNOVER_CR,
            "rsi_len": RSI_LEN, "rsi_sma_len": RSI_SMA_LEN, "rsi_min": RSI_MIN,
            "rsi_hot": RSI_HOT, "lookback": CROSS_LOOKBACK_DAYS,
            "wk_short": WEEKLY_SMA_SHORT, "wk_long": WEEKLY_SMA_LONG,
            "ipo_years": IPO_YEARS, "ipo_week_days": IPO_LISTING_WEEK_DAYS,
            "universe": "All NSE stocks" if UNIVERSE == "ALL_NSE" else "Nifty 500",
            "turnover_days": TURNOVER_DAYS,
        },
        "scans": scans,
        "markets": markets,
    }
    OUTPUT_FILE.write_text(json.dumps(output, indent=1, default=str))
    log(f"Saved {OUTPUT_FILE}  -  done! ({mode})")


def main_eod(force):
    """End-of-day run: official NSE bhavcopy. The final update of each day."""
    now = datetime.now(IST)
    prev = read_previous()
    session = nse_session()
    day, bhav = find_latest_bhavcopy(session, now.date())
    if day is None:
        log("No bhavcopy available yet - will try again on the next scheduled run.")
        return 0
    if prev.get("data_date") == f"{day:%Y-%m-%d}" and prev.get("mode", "eod") == "eod" \
            and not force:
        log(f"Website already shows the final data for {day:%d-%b-%Y}. Nothing to do.")
        return 0

    store = None
    if DATA_SOURCE == "NSE":
        store = NSEStore(STORE_DIR, session, log)
        store.sync(day, HISTORY_YEARS)
        store.update_corporate_actions(day, HISTORY_YEARS)
        if os.environ.get("GITHUB_ENV"):      # tell GitHub to save the updated store
            with open(os.environ["GITHUB_ENV"], "a") as fh:
                fh.write("STORE_CHANGED=1\n")

    update_fno_list(session)
    nifty500 = fetch_nifty500(session)
    equity_list = fetch_equity_list(session)
    universe = build_universe(nifty500, equity_list, bhav)
    universe.to_csv(UNIVERSE_FILE, index=False)
    symbols = universe["symbol"].tolist()
    log(f"Stocks to scan ({UNIVERSE}): {len(symbols)}")
    if store is not None:
        log("Loading price history from the NSE store ...")
        px = store_px(store, symbols, day, 2.2)
    else:
        log("Downloading price history from Yahoo Finance ...")
        px = add_bhavcopy_day(load_px(symbols, "2y"), bhav, day, symbols)

    log("Running scans ...")
    scans, stats, nifty_scores = run_stock_scans(px, universe)

    log("IPO breakout scan ...")
    ipos = fetch_ipo_list(equity_list, day)
    log(f"  IPOs listed in last {IPO_YEARS} years: {len(ipos)}")
    if store is not None:
        first = store.first_day()
        too_old = ipos["listed"] < first
        if too_old.any():
            log(f"  {int(too_old.sum())} IPOs listed before the NSE store starts - skipped")
        ipos = ipos[~too_old].reset_index(drop=True)
        ipo_syms = ipos["symbol"].tolist()
        ipo_px = store_px(store, ipo_syms, day, IPO_YEARS + 0.6)
    else:
        ipo_syms = ipos["symbol"].tolist()
        ipo_px = add_bhavcopy_day(load_px(ipo_syms, f"{IPO_YEARS + 1}y"), bhav, day, ipo_syms)
    ipx = cut(merge_px(px, ipo_px), day)
    sectors = load_sector_cache()
    sectors.update(dict(zip(nifty500["symbol"], nifty500["sector"])))
    scans["ipo"], refs, near = run_ipo_scan(ipx, ipos, sectors, nifty_scores)
    stats["ipo_tracked"] = int(len(ipos))
    fill_sectors(scans)
    IPO_WATCH_FILE.write_text(json.dumps(near, indent=0))
    log(f"  {len(near)} IPOs saved for intraday watching")

    listed = sorted({row["symbol"] for rows in scans.values() for row in rows})
    write_charts(listed, ipx, refs)
    log("Markets panel ...")
    save_output(day, "eod", stats, scans, run_markets(day, store))
    return 0


def main_intraday(force):
    """Intraday run: same scans on live Yahoo prices (about 15 min delayed)."""
    now = datetime.now(IST)
    today = now.date()
    if not force and (now.weekday() >= 5 or not INTRADAY_START <= now.time() <= INTRADAY_END):
        log("Market is closed - no intraday update.")
        return 0
    prev = read_previous()
    if prev.get("mode") == "eod" and prev.get("data_date") == f"{today:%Y-%m-%d}":
        log("Today's final (bhavcopy) data is already on the site.")
        return 0

    if UNIVERSE_FILE.exists():
        universe = pd.read_csv(UNIVERSE_FILE).fillna("")   # last end-of-day scan list
    else:
        universe = fetch_nifty500(nse_session())
    symbols = universe["symbol"].tolist()
    watch = json.loads(IPO_WATCH_FILE.read_text()) if IPO_WATCH_FILE.exists() else {}
    store = NSEStore(STORE_DIR, None, log) if DATA_SOURCE == "NSE" else None
    if store is not None and store.first_day() is None:
        store = None                    # cache missing: fall back to Yahoo history
    log(f"Getting live prices for {len(symbols) + len(watch)} stocks ...")
    live, live_source = get_live(set(symbols) | set(watch), today)
    if live is None or len(live) < 100:
        log("No live prices for today (market holiday?) - nothing to do.")
        return 0
    if store is not None:
        px = add_live_day(store_px(store, symbols, today, 2.2), live, today)
    else:
        px = cut(load_px(symbols, "2y"), today)

    log("Running scans ...")
    scans, stats, nifty_scores = run_stock_scans(px, universe, turnover_offset=1)

    refs, ipx = {}, px
    if watch:
        log(f"IPO scan on {len(watch)} watched IPOs ...")
        ipos = pd.DataFrame([{"symbol": k, "name": v["name"],
                              "listed": pd.Timestamp(v["listed"])} for k, v in watch.items()])
        if store is not None:
            wpx = add_live_day(store_px(store, list(watch), today, 1), live, today)
        else:
            wpx = load_px(list(watch), "1y")
        ipx = cut(merge_px(px, wpx), today)
        sectors = load_sector_cache()
        sectors.update(dict(zip(universe["symbol"], universe["sector"])))
        scans["ipo"], refs, _ = run_ipo_scan(ipx, ipos, sectors, nifty_scores, fixed=watch)
    else:
        scans["ipo"] = []
    stats["ipo_tracked"] = prev.get("stats", {}).get("ipo_tracked", len(watch))
    fill_sectors(scans, max_lookups=20)

    listed = sorted({row["symbol"] for rows in scans.values() for row in rows})
    write_charts(listed, ipx, refs)
    save_output(today, "live", stats, scans, run_markets(today, store, live), live_source)
    return 0


def test_broker():
    """Check the Angel One login and show a few live prices. Changes nothing on the site."""
    obj = angel.connect(log)
    if obj is None:
        log("BROKER TEST FAILED: could not log in to Angel One (see the message above).")
        return 1
    live = angel.live_bars(obj, ["RELIANCE", "TCS", "HDFCBANK", "INFY"], log)
    if live is None or live.empty:
        log("BROKER TEST FAILED: logged in, but no prices came back.")
        return 1
    log("BROKER TEST OK - prices from Angel One (last trading day when the market is closed):")
    log("\n" + live.to_string())
    return 0


def main():
    force = "--force" in sys.argv
    log("=== marketforviral scanner starting ===")
    if "--test-broker" in sys.argv:
        return test_broker()
    if "--intraday" in sys.argv:
        return main_intraday(force)
    return main_eod(force)


if __name__ == "__main__":
    sys.exit(main())
