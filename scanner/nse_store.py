# =============================================================================
#  NSE PRICE STORE  -  our own price history built from NSE's daily files
# -----------------------------------------------------------------------------
#  What this file does (in simple words):
#   - Downloads NSE's official end-of-day file ("bhavcopy") for every trading
#     day we don't have yet, and NSE's daily index file (Nifty, Bank Nifty...).
#   - Keeps them in the folder data/nse/ . On GitHub this folder is saved in
#     GitHub's build cache between runs, so each day only ONE new file is added.
#   - Reads splits and bonuses from NSE's corporate-actions list and adjusts
#     older prices, so charts and indicators don't show fake 50% crashes.
# =============================================================================
import io
import json
import re
import time
import zipfile
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

NEW_FORMAT_FROM = date(2024, 7, 8)   # NSE switched bhavcopy format on this day
SERIES_OK = {"EQ", "BE", "SM", "ST"}
RECENT_RETRY_DAYS = 10               # missing files this recent are retried


class NSEStore:
    def __init__(self, root, session, log=print):
        self.root = Path(root)
        self.eq_dir = self.root / "eq"
        self.idx_dir = self.root / "idx"
        self.eq_dir.mkdir(parents=True, exist_ok=True)
        self.idx_dir.mkdir(parents=True, exist_ok=True)
        self.session = session
        self.log = log
        self.no_data_file = self.root / "no_data.json"
        try:
            self.no_data = set(json.loads(self.no_data_file.read_text()))
        except Exception:
            self.no_data = set()
        self.ca_file = self.root / "corporate_actions.json"

    # ------------------------------------------------------------------ fetch
    def _get(self, url):
        for attempt in range(3):
            try:
                r = self.session.get(url, timeout=30)
                if r.status_code == 404:
                    return None
                if r.status_code == 200:
                    return r.content
            except Exception:
                pass
            time.sleep(2 + attempt * 3)
        return None

    def _fetch_eq(self, d):
        if d >= NEW_FORMAT_FROM:
            url = ("https://nsearchives.nseindia.com/content/cm/"
                   f"BhavCopy_NSE_CM_0_0_0_{d:%Y%m%d}_F_0000.csv.zip")
            raw = self._get(url)
            if not raw or raw[:2] != b"PK":
                return None
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                df = pd.read_csv(z.open(z.namelist()[0]))
            df.columns = [c.strip() for c in df.columns]
            df = df.rename(columns={"TckrSymb": "symbol", "SctySrs": "series",
                                    "OpnPric": "open", "HghPric": "high", "LwPric": "low",
                                    "ClsPric": "close", "PrvsClsgPric": "prev_close",
                                    "TtlTradgVol": "volume"})
        else:
            mon = f"{d:%b}".upper()
            url = ("https://nsearchives.nseindia.com/content/historical/EQUITIES/"
                   f"{d:%Y}/{mon}/cm{d:%d}{mon}{d:%Y}bhav.csv.zip")
            raw = self._get(url)
            if not raw or raw[:2] != b"PK":
                return None
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                df = pd.read_csv(z.open(z.namelist()[0]))
            df.columns = [c.strip() for c in df.columns]
            df = df.rename(columns={"SYMBOL": "symbol", "SERIES": "series", "OPEN": "open",
                                    "HIGH": "high", "LOW": "low", "CLOSE": "close",
                                    "PREVCLOSE": "prev_close", "TOTTRDQTY": "volume"})
        df["symbol"] = df["symbol"].astype(str).str.strip()
        df["series"] = df["series"].astype(str).str.strip()
        df = df[df["series"].isin(SERIES_OK)]
        return df[["symbol", "series", "open", "high", "low", "close", "prev_close", "volume"]]

    def _fetch_idx(self, d):
        url = f"https://nsearchives.nseindia.com/content/indices/ind_close_all_{d:%d%m%Y}.csv"
        raw = self._get(url)
        if not raw:
            return None
        try:
            df = pd.read_csv(io.BytesIO(raw))
        except Exception:
            return None
        df.columns = [c.strip() for c in df.columns]
        df = df.rename(columns={"Index Name": "name", "Open Index Value": "open",
                                "High Index Value": "high", "Low Index Value": "low",
                                "Closing Index Value": "close", "Volume": "volume"})
        if "close" not in df.columns:
            return None
        df["name"] = df["name"].astype(str).str.strip()
        for c in ["open", "high", "low", "close"]:
            df[c] = pd.to_numeric(df[c], errors="coerce")
        return df[["name", "open", "high", "low", "close"]]

    # ------------------------------------------------------------------- sync
    def sync(self, end, years, index_years=3):
        """Download every missing trading day between `end - years` and `end`."""
        start = end - timedelta(days=int(365.25 * years))
        idx_start = end - timedelta(days=int(365.25 * index_years))
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        days = [d for d in days if d.weekday() < 5]
        todo = [d for d in days if not (self.eq_dir / f"{d:%Y%m%d}.csv.gz").exists()
                and f"{d:%Y%m%d}" not in self.no_data]
        if todo:
            self.log(f"  NSE store: downloading {len(todo)} missing days ...")
        for i, d in enumerate(todo, 1):
            df = self._fetch_eq(d)
            if df is None or len(df) < 100:
                if (end - d).days > RECENT_RETRY_DAYS:
                    self.no_data.add(f"{d:%Y%m%d}")   # holiday: don't ask again
            else:
                df.to_csv(self.eq_dir / f"{d:%Y%m%d}.csv.gz", index=False)
            if i % 100 == 0:
                self.log(f"    {i}/{len(todo)} days done")
                self._save_no_data()
            time.sleep(0.25)
        for d in days:
            if d < idx_start or f"{d:%Y%m%d}" in self.no_data:
                continue
            p = self.idx_dir / f"{d:%Y%m%d}.csv.gz"
            if p.exists() or not (self.eq_dir / f"{d:%Y%m%d}.csv.gz").exists():
                continue
            df = self._fetch_idx(d)
            if df is not None:
                df.to_csv(p, index=False)
            time.sleep(0.25)
        self._save_no_data()

    def _save_no_data(self):
        self.no_data_file.write_text(json.dumps(sorted(self.no_data)))

    def has_day(self, d):
        return (self.eq_dir / f"{d:%Y%m%d}.csv.gz").exists()

    def first_day(self):
        files = sorted(self.eq_dir.glob("*.csv.gz"))
        return pd.Timestamp(files[0].name[:8]) if files else None

    # ------------------------------------------------------- corporate actions
    def update_corporate_actions(self, end, years):
        """Fetch splits / bonuses / consolidations from NSE (cached)."""
        try:
            known = json.loads(self.ca_file.read_text())
        except Exception:
            known = {"events": [], "fetched_to": None}
        start = end - timedelta(days=int(365.25 * years) + 10)
        if known.get("fetched_from") and known["fetched_from"] <= f"{start:%Y-%m-%d}":
            start = end - timedelta(days=90)          # only refresh the recent past
        events = {(e["symbol"], e["ex"]): e for e in known["events"]}
        chunk = start
        ok_any = False
        while chunk <= end:
            to = min(chunk + timedelta(days=89), end)
            url = ("https://www.nseindia.com/api/corporates-corporateActions?index=equities"
                   f"&from_date={chunk:%d-%m-%Y}&to_date={to:%d-%m-%Y}")
            try:
                r = self.session.get(url, timeout=30)
                rows = r.json() if r.status_code == 200 else []
                ok_any = ok_any or r.status_code == 200
            except Exception:
                rows = []
            for row in rows if isinstance(rows, list) else []:
                f = ca_factor(str(row.get("subject", "")))
                if f is None:
                    continue
                try:
                    ex = pd.to_datetime(row.get("exDate"), format="%d-%b-%Y")
                except Exception:
                    continue
                key = (str(row.get("symbol", "")).strip(), f"{ex:%Y-%m-%d}")
                events[key] = {"symbol": key[0], "ex": key[1], "factor": f,
                               "subject": row.get("subject", "")}
            chunk = to + timedelta(days=1)
            time.sleep(0.5)
        if ok_any:
            fetched_from = min(known.get("fetched_from") or "9999", f"{start:%Y-%m-%d}")
            self.ca_file.write_text(json.dumps({"events": list(events.values()),
                                                "fetched_from": fetched_from}, indent=0))
            self.log(f"  corporate actions known: {len(events)}")
        else:
            self.log("  WARNING: could not reach NSE corporate actions - prices not adjusted today")
        return list(events.values())

    # ------------------------------------------------------------------- load
    def load(self, symbols=None, start=None):
        """Wide tables (rows = dates, columns = symbols) for open/high/low/close/
        volume, adjusted for splits and bonuses."""
        files = sorted(self.eq_dir.glob("*.csv.gz"))
        if start is not None:
            files = [f for f in files if pd.Timestamp(f.name[:8]) >= pd.Timestamp(start)]
        want = set(symbols) if symbols is not None else None
        parts = []
        for f in files:
            df = pd.read_csv(f)
            if want is not None:
                df = df[df["symbol"].isin(want)]
            df = df.drop_duplicates("symbol")
            df["date"] = pd.Timestamp(f.name[:8])
            parts.append(df)
        if not parts:
            return None
        long = pd.concat(parts, ignore_index=True)
        px = {k: long.pivot(index="date", columns="symbol", values=k).sort_index()
              for k in ["open", "high", "low", "close", "volume"]}
        return self._adjust(px)

    def _adjust(self, px):
        try:
            events = json.loads(self.ca_file.read_text())["events"]
        except Exception:
            return px
        cols = set(px["close"].columns)
        for e in events:
            sym, f = e["symbol"], float(e["factor"])
            if sym not in cols or not (0 < f < 50) or abs(f - 1) < 1e-6:
                continue
            before = px["close"].index < pd.Timestamp(e["ex"])
            for k in ["open", "high", "low", "close"]:
                px[k].loc[before, sym] = px[k].loc[before, sym] * f
            px["volume"].loc[before, sym] = px["volume"].loc[before, sym] / f
        return px

    def load_index(self, name, start=None):
        files = sorted(self.idx_dir.glob("*.csv.gz"))
        rows = []
        for f in files:
            d = pd.Timestamp(f.name[:8])
            if start is not None and d < pd.Timestamp(start):
                continue
            df = pd.read_csv(f)
            hit = df[df["name"].str.upper() == name.upper()]
            if len(hit):
                r = hit.iloc[0]
                rows.append({"date": d, "open": r["open"], "high": r["high"],
                             "low": r["low"], "close": r["close"]})
        if not rows:
            return None
        return pd.DataFrame(rows).set_index("date").sort_index()


def ca_factor(subject):
    """Price factor for old prices from NSE's corporate-action text.
    'Bonus 1:1' -> 0.5 ; 'Face Value Split ... From Rs 10/- ... To Rs 2/-' -> 0.2"""
    s = subject.replace("\n", " ")
    m = re.search(r"bonus\D*(\d+)\s*:\s*(\d+)", s, re.I)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
        return b / (a + b) if a > 0 and b > 0 else None
    if re.search(r"split|sub-?division|consolidat", s, re.I):
        m = re.search(r"from\s*(?:rs|re|inr)?\.?\s*(\d+(?:\.\d+)?).*?to\s*(?:rs|re|inr)?\.?\s*(\d+(?:\.\d+)?)",
                      s, re.I)
        if m:
            a, b = float(m.group(1)), float(m.group(2))
            return b / a if a > 0 and b > 0 else None
    return None
