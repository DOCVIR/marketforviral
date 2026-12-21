# =============================================================================
#  IT SIGNALS DASHBOARD  -  scans every stock with your "IT Signals v2" indicator
# -----------------------------------------------------------------------------
#  Makes docs/it-signals/data.json for the separate page
#  docvir.github.io/marketforviral/it-signals/
#
#    python scanner/it_scan.py --eod      -> Daily + Weekly signals (after the bhavcopy run)
#    python scanner/it_scan.py --hourly   -> 1-Hour signals (during market hours, Angel One)
#
#  Timeframes and their higher timeframe (same "auto" choice as your Pine script):
#    1 Hour  -> 4 Hour histogram       Daily -> Weekly       Weekly -> Monthly
# =============================================================================
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import itsignals as I                                         # noqa: E402
from scanner import IST, ROOT, STORE_DIR, UNIVERSE_FILE, log  # noqa: E402

# ---- SETTINGS you can change -------------------------------------------------
DAILY_BARS = 3          # list signals from the last 3 daily candles
WEEKLY_BARS = 2         # ... last 2 finished weekly candles
HOURLY_BARS = 7         # ... last 7 hourly candles (about one trading day)
HISTORY_YEARS = 6       # daily history used (from the NSE store)
HOURLY_WORKERS = 3      # hourly downloads running side by side (Angel allows about 3 per second)
HOURLY_RATE = 2.5       # max hourly-candle requests per second (Angel's limit is 3; we stay a bit under)
HOURLY_DAYS = 390       # hourly history kept (Angel One gives up to ~400 days per request)
CHART_BARS = 250        # candles saved for the chart popup
# -----------------------------------------------------------------------------

OUT_DIR = ROOT / "docs" / "it-signals"
OUT_FILE = OUT_DIR / "data.json"
IT_DIR = ROOT / "data" / "it"                  # kept in GitHub's build cache
HOURLY_FILE = IT_DIR / "hourly.pkl"
MONTHLY_FILE = IT_DIR / "monthly_yahoo.pkl"


def mark_cache_changed():
    if os.environ.get("GITHUB_ENV"):
        with open(os.environ["GITHUB_ENV"], "a") as fh:
            fh.write("IT_CACHE_CHANGED=1\n")


def read_out():
    try:
        return json.loads(OUT_FILE.read_text())
    except Exception:
        return {}


def write_out(section, payload):
    data = read_out()
    data[section] = payload
    data["generated_at"] = f"{datetime.now(IST):%d %b %Y, %I:%M %p} IST"
    data["settings"] = {"dpl": I.DPL_LEN, "it_len": I.IT_LEN, "it_up": I.IT_UP, "it_dn": I.IT_DN,
                        "rsi": I.T_RSI_LEN, "p": I.T_FAST, "st": I.T_SLOW,
                        "need_conf": I.NEED_CONF, "need_rise": I.NEED_RISE}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps(data, separators=(",", ":"), default=float))


def universe():
    u = pd.read_csv(UNIVERSE_FILE).fillna("")
    return u.set_index("symbol")[["name", "sector"]].to_dict("index")


def r2(v, d=2):
    return None if v is None or (isinstance(v, float) and np.isnan(v)) else round(float(v), d)


def pick_signals(res, nbars, label_fn, sym, info):
    """Rows for BUY / SELL signals that happened in the last `nbars` candles."""
    tail = res.iloc[-nbars:]
    rows = {"buy": [], "sell": []}
    for side in ["buy", "sell"]:
        hits = tail.index[tail[side].to_numpy()]
        if len(hits) == 0:
            continue
        t = hits[-1]                                    # most recent signal
        bars_ago = len(res) - 1 - res.index.get_loc(t)
        last = res.iloc[-1]
        rows[side].append({
            "symbol": sym, "name": info.get("name", ""), "sector": info.get("sector", ""),
            "when": label_fn(t), "bars_ago": int(bars_ago),
            "close": r2(last["close"]), "sig_close": r2(res.loc[t, "close"]),
            "dpl_pct": r2((last["close"] / last["dpl"] - 1) * 100),
            "it": r2(last["it"]), "p": r2(last["p"]), "st": r2(last["st"]), "mtf": r2(last["mtf"]),
        })
    return rows


def write_charts(tf, results, symbols, time_fn):
    """Small chart files: candles + DPL + every BUY/SELL triangle in view."""
    d = OUT_DIR / "charts" / tf
    d.mkdir(parents=True, exist_ok=True)
    for old in d.glob("*.json"):
        old.unlink()
    for sym in symbols:
        res = results[sym].iloc[-CHART_BARS:]
        t = [time_fn(x) for x in res.index]
        out = {"t": t}
        for k in ["open", "high", "low", "close", "dpl", "it"]:
            out[k[0] if k in ("open", "high", "low", "close") else k] = [r2(v) for v in res[k]]
        out["buy"] = [time_fn(x) for x in res.index[res["buy"].to_numpy()]]
        out["sell"] = [time_fn(x) for x in res.index[res["sell"].to_numpy()]]
        (d / f"{sym}.json").write_text(json.dumps(out, separators=(",", ":")))


def collect(results, nbars, label_fn, uni):
    buy, sell = [], []
    for sym, res in results.items():
        r = pick_signals(res, nbars, label_fn, sym, uni.get(sym, {}))
        buy += r["buy"]
        sell += r["sell"]
    buy.sort(key=lambda r: (r["bars_ago"], r["symbol"]))
    sell.sort(key=lambda r: (r["bars_ago"], r["symbol"]))
    return buy, sell


# =============================================================================
#  DAILY + WEEKLY  (NSE bhavcopy store)
# =============================================================================
def monthly_history(symbols, store_months):
    """Long monthly closes for the Weekly scan's Monthly histogram (it needs about
    150 months). Old months come from Yahoo (refreshed weekly), recent months
    from our own NSE data."""
    cache = None
    if MONTHLY_FILE.exists():
        cache = pd.read_pickle(MONTHLY_FILE)
        if (datetime.now() - cache["fetched"]).days > 6 or set(symbols) - set(cache["close"].columns):
            cache = None
    if cache is None:
        try:
            import yfinance as yf
            frames = []
            tick = [s + ".NS" for s in symbols]
            for i in range(0, len(tick), 100):
                d = yf.download(tick[i:i + 100], period="max", interval="1mo", auto_adjust=False,
                                group_by="column", threads=True, progress=False)
                if d is not None and not d.empty:
                    c = d["Close"]
                    if isinstance(c, pd.Series):
                        c = c.to_frame(tick[i])
                    frames.append(c)
                time.sleep(1)
            close = pd.concat(frames, axis=1)
            close.columns = [c[:-3] for c in close.columns]
            close.index = pd.to_datetime(close.index).tz_localize(None).to_period("M").to_timestamp()
            close = close[~close.index.duplicated(keep="last")]
            cache = {"fetched": datetime.now(), "close": close}
            IT_DIR.mkdir(parents=True, exist_ok=True)
            pd.to_pickle(cache, MONTHLY_FILE)
            mark_cache_changed()
            log(f"  Yahoo monthly history: {close.shape[1]} stocks")
        except Exception as e:
            log(f"  Yahoo monthly history failed ({e}) - weekly scan uses NSE data only")
            cache = {"close": pd.DataFrame()}
    return cache["close"]


def run_daily_weekly():
    from nse_store import NSEStore
    uni = universe()
    symbols = list(uni)
    store = NSEStore(STORE_DIR, None, log)
    start = pd.Timestamp.now().normalize() - pd.Timedelta(days=int(365.25 * HISTORY_YEARS))
    log(f"IT signals: loading {len(symbols)} stocks from the NSE store ...")
    px = store.load(symbols, start=start)
    day = px["close"].index.max()
    week_done = day.weekday() == 4          # Friday's close finishes the weekly candle
    yahoo_m = monthly_history(symbols, None)

    daily, weekly = {}, {}
    for sym in symbols:
        if sym not in px["close"].columns:
            continue
        bars = pd.DataFrame({k: px[k][sym] for k in ["open", "high", "low", "close"]}).dropna()
        if len(bars) < 60 or bars.index[-1] != day:
            continue
        # ---- Daily chart, Weekly histogram
        wkey = I.weekly_key(bars.index)
        wbars = I.group_bars(bars, wkey)
        daily[sym] = I.compute(bars, wbars, wkey)

        # ---- Weekly chart (time = first trading day of the week), Monthly histogram
        first_day = pd.Series(bars.index, index=bars.index).groupby(pd.Index(wkey)).min()
        wk = wbars.copy()
        wk.index = pd.DatetimeIndex(first_day.reindex(wbars.index).to_numpy())
        if not week_done:
            wk = wk.iloc[:-1]                   # this week's candle is not finished yet
        if len(wk) < 30:
            continue
        mkey = I.monthly_key(wk.index)
        mb = I.group_bars(bars, I.monthly_key(bars.index))
        if sym in yahoo_m.columns:
            old = yahoo_m[sym].dropna()
            old = old[old.index <= mb.index[0]]              # Yahoo up to our first month
            mb = mb[mb.index > (old.index[-1] if len(old) else pd.Timestamp(0))]
            extra = pd.DataFrame({"open": old, "high": old, "low": old, "close": old})
            mb = pd.concat([extra, mb]).sort_index()
        weekly[sym] = I.compute(wk, mb, mkey)

    log(f"  computed daily for {len(daily)} and weekly for {len(weekly)} stocks")
    dlabel = lambda t: f"{t:%a %d %b}"
    db, ds = collect(daily, DAILY_BARS, dlabel, uni)
    wlabel = lambda t: f"wk of {t:%d %b}"
    wb, ws = collect(weekly, WEEKLY_BARS, wlabel, uni) if weekly else ([], [])

    dtime = lambda t: f"{t:%Y-%m-%d}"
    write_charts("D", daily, {r["symbol"] for r in db + ds}, dtime)
    write_charts("W", weekly, {r["symbol"] for r in wb + ws}, dtime)
    write_out("daily", {"as_of": f"{day:%a, %d %b %Y}", "data_date": f"{day:%Y-%m-%d}", "bars": DAILY_BARS,
                        "scanned": len(daily), "buy": db, "sell": ds})
    last_wk = max((w.index[-1] for w in weekly.values()), default=None)
    write_out("weekly", {"as_of": f"week of {last_wk:%d %b %Y}" if last_wk is not None else "-",
                         "bars": WEEKLY_BARS, "scanned": len(weekly), "buy": wb, "sell": ws})
    log(f"IT signals daily: {len(db)} BUY, {len(ds)} SELL · weekly: {len(wb)} BUY, {len(ws)} SELL")


# =============================================================================
#  1 HOUR  (Angel One historical candles)
# =============================================================================
def last_closed_hour(now):
    """Start time of the newest finished hourly candle today (NSE: 9:15, 10:15 ... 15:15)."""
    starts = [now.replace(hour=9 + i, minute=15, second=0, microsecond=0, tzinfo=None) for i in range(7)]
    done = [s for s in starts if s + (timedelta(minutes=15) if s.hour == 15 else timedelta(hours=1))
            <= now.replace(tzinfo=None)]
    return done[-1] if done else None


def adjust_hourly(df, sym, events):
    for e in events.get(sym, []):
        before = df.index < pd.Timestamp(e["ex"])
        if before.any():
            df.loc[before, ["open", "high", "low", "close"]] *= e["factor"]
    return df


class RateLimiter:
    """Lets at most `rate` requests start per second, shared by all download threads."""
    def __init__(self, rate):
        self.gap = 1.0 / rate
        self.next_slot = time.monotonic()
        self.lock = threading.Lock()

    def wait(self):
        with self.lock:
            now = time.monotonic()
            slot = max(now, self.next_slot)
            self.next_slot = slot + self.gap
        time.sleep(max(0.0, slot - now))


def fetch_hourly(obj, token, start, end, log_fail, limiter):
    params = {"exchange": "NSE", "symboltoken": token, "interval": "ONE_HOUR",
              "fromdate": f"{start:%Y-%m-%d %H:%M}", "todate": f"{end:%Y-%m-%d %H:%M}"}
    msg = "no reply"
    for attempt in range(4):
        limiter.wait()                           # keeps all threads together under Angel's limit
        try:
            res = obj.getCandleData(params)
            if res and res.get("status") and res.get("data") is not None:
                rows = res["data"]
                if not rows:
                    return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
                df = pd.DataFrame(rows, columns=["t", "open", "high", "low", "close", "volume"])
                t = pd.to_datetime(df["t"], utc=True)            # "2026-12-11T09:15:00+05:30"
                df["t"] = t.dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
                return df.set_index("t").astype(float)
            msg = (res or {}).get("message", "no reply")
        except Exception as e:
            msg = str(e)
        time.sleep(2.0 * (attempt + 1))          # "too many requests" -> wait and retry
    log_fail(msg)
    return None


def run_hourly(force):
    import angel
    now = datetime.now(IST)
    if not force and now.weekday() >= 5:
        log("IT 1H: weekend - nothing to do.")
        return 0
    last = last_closed_hour(now)
    prev = read_out().get("hourly", {})
    if not force and last is None:
        log("IT 1H: no hourly candle has finished yet today.")
        return 0
    if not force and prev.get("last_bar") == f"{last:%Y-%m-%d %H:%M}":
        log("IT 1H: no new hourly candle since the last scan.")
        return 0

    obj = angel.connect(log)
    if obj is None:
        log("IT 1H: Angel One login failed - hourly signals skipped.")
        return 0
    uni = universe()
    tokens = angel.token_map(set(uni))
    cache = pd.read_pickle(HOURLY_FILE) if HOURLY_FILE.exists() else {}
    try:
        events = {}
        for e in json.loads((STORE_DIR / "corporate_actions.json").read_text())["events"]:
            f = float(e["factor"])
            if 0 < f < 50 and abs(f - 1) > 1e-6:
                events.setdefault(e["symbol"], []).append({"ex": e["ex"], "factor": f})
    except Exception:
        events = {}

    today = now.replace(tzinfo=None)
    fails = []
    log(f"IT 1H: downloading hourly candles for {len(tokens)} stocks "
        f"({HOURLY_WORKERS} at a time, about {HOURLY_RATE:g} per second) ...")
    t0 = time.time()
    limiter = RateLimiter(HOURLY_RATE)
    done = [0]
    lock = threading.Lock()

    def one(item):
        sym, tok = item
        old = cache.get(sym)
        start = (old.index[-1].normalize() if old is not None and len(old)
                 else today - timedelta(days=HOURLY_DAYS)).replace(hour=9, minute=15)
        new = fetch_hourly(obj, tok, start, today, lambda m, s=sym: fails.append(f"{s}: {m}"), limiter)
        with lock:                                # only one thread changes the cache at a time
            if new is not None:
                df = new if old is None else pd.concat([old[old.index < start], new])
                df = df[~df.index.duplicated(keep="last")].sort_index()
                cache[sym] = df[df.index >= today - timedelta(days=HOURLY_DAYS + 10)]
            done[0] += 1
            if done[0] % 200 == 0:
                log(f"  ... {done[0]} stocks done ({time.time() - t0:.0f}s)")

    with ThreadPoolExecutor(max_workers=HOURLY_WORKERS) as pool:
        list(pool.map(one, sorted(tokens.items())))
    log(f"  hourly download finished in {time.time() - t0:.0f}s")
    if fails:
        log(f"  {len(fails)} stocks failed, e.g. {fails[:3]}")
    IT_DIR.mkdir(parents=True, exist_ok=True)
    pd.to_pickle(cache, HOURLY_FILE)
    mark_cache_changed()

    # newest finished hourly candle across all stocks (works on weekends too)
    def finished(idx):
        end = idx + pd.Timedelta(hours=1)
        end = end.where(~((idx.hour == 15) & (idx.minute == 15)), idx + pd.Timedelta(minutes=15))
        return end <= pd.Timestamp(today)
    last_seen = [df.index[finished(df.index)].max() for df in cache.values() if len(df)]
    if not last_seen:
        log("IT 1H: no hourly candles.")
        return 0
    last = max(t for t in last_seen if pd.notna(t))

    results = {}
    for sym, raw in cache.items():
        bars = raw[raw.index <= last][["open", "high", "low", "close"]].dropna()   # finished candles only
        if len(bars) < 60 or bars.index[-1] != last:
            continue
        bars = adjust_hourly(bars.copy(), sym, events)
        key = I.four_hour_key(bars.index)
        results[sym] = I.compute(bars, I.group_bars(bars, key), key)

    hlabel = lambda t: f"{t:%a %H:%M}"
    hb, hs = collect(results, HOURLY_BARS, hlabel, uni)
    write_charts("H", results, {r["symbol"] for r in hb + hs},
                 lambda t: int(pd.Timestamp(t).tz_localize("UTC").timestamp()))   # IST shown as-is
    write_out("hourly", {"as_of": f"{last:%a, %d %b %Y} · candle {last:%H:%M}", "bars": HOURLY_BARS,
                         "last_bar": f"{last:%Y-%m-%d %H:%M}", "scanned": len(results),
                         "buy": hb, "sell": hs})
    log(f"IT signals 1H: {len(hb)} BUY, {len(hs)} SELL from {len(results)} stocks")
    return 0


def main():
    force = "--force" in sys.argv
    try:
        if "--hourly" in sys.argv:
            return run_hourly(force)
        main_data = json.loads((ROOT / "docs" / "data.json").read_text())
        done = read_out().get("daily", {}).get("data_date")
        if not force and (main_data.get("mode") != "eod" or done == main_data.get("data_date")):
            log("IT signals: daily/weekly already up to date.")
            return 0
        run_daily_weekly()
        return 0
    except Exception as e:                       # never break the main site update
        log(f"IT signals failed: {e}")
        import traceback
        traceback.print_exc()
        return 0


if __name__ == "__main__":
    sys.exit(main())
