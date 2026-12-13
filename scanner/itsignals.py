# =============================================================================
#  IT SIGNALS v2  -  Python copy of your TradingView (Pine v6) indicator
# -----------------------------------------------------------------------------
#  BUY  : close > DPL  AND  IT band > +5  AND  (P > ST and P > 0)  AND  MTF histogram > 0
#  SELL : close < DPL  AND  IT band < -5  AND  (P < ST and P < 0)  AND  MTF histogram < 0
#
#  Every formula below copies TradingView's own built-in maths (ta.rsi, ta.ema,
#  ta.wma, ta.cci) including how they start up on the first bars, so the numbers
#  match the chart as closely as possible.
# =============================================================================
import math

import numpy as np
import pandas as pd

# ---- SETTINGS (same defaults as the Pine script; change here if you change them in TV)
DPL_LEN = 200          # 1. DPL length
IT_LEN = 87            # 2. IT band CCI length
IT_UP, IT_DN = 5.0, -5.0
T_RSI_LEN = 45         # 3. TRL RSI length (core)
T_FAST = 15            #    P line  = EMA length
T_SLOW = 105           #    ST line = WMA length
M_RSI_LEN = 45         # 4. TRL_MTF RSI length
M_SLOW = 105           #    MTF WMA length
M_MIN = 0.0            #    MTF histogram must be above +/- this
NEED_CONF = True       #    last FINISHED higher-TF bar must be on the same side of 0
NEED_RISE = False      #    BUY only if MTF histogram rising / SELL only if falling


# ---------------- TradingView built-in functions ----------------
def _arr(s):
    return np.asarray(s, dtype=float)


def super_smoother(src, length):
    """Ehlers Super Smoother exactly as in the script (nz(f[1], src), nz(f[2], src))."""
    x = _arr(src)
    a = math.exp(-math.sqrt(2) * math.pi / length)
    c2 = 2 * a * math.cos(math.sqrt(2) * math.pi / length)
    c3 = -a * a
    c1 = 1 - c2 - c3
    f = np.full(len(x), np.nan)
    for i in range(len(x)):
        f1 = f[i - 1] if i >= 1 and not np.isnan(f[i - 1]) else x[i]
        f2 = f[i - 2] if i >= 2 and not np.isnan(f[i - 2]) else x[i]
        f[i] = c1 * x[i] + c2 * f1 + c3 * f2
    return f


def rma_pine(x, length):
    """ta.rma: starts with a simple average of the first `length` values."""
    x = _arr(x)
    out = np.full(len(x), np.nan)
    alpha = 1.0 / length
    prev = np.nan
    for i in range(len(x)):
        if np.isnan(prev):
            if i >= length - 1:
                win = x[i - length + 1:i + 1]
                if not np.isnan(win).any():
                    prev = win.mean()
                    out[i] = prev
        else:
            if not np.isnan(x[i]):
                prev = alpha * x[i] + (1 - alpha) * prev
            out[i] = prev
    return out


def rsi_pine(close, length):
    """ta.rsi (Wilder): RSI = 100 - 100 / (1 + RMA(up) / RMA(down))."""
    c = _arr(close)
    ch = np.diff(c, prepend=np.nan)
    up = rma_pine(np.where(np.isnan(ch), np.nan, np.maximum(ch, 0)), length)
    dn = rma_pine(np.where(np.isnan(ch), np.nan, np.maximum(-ch, 0)), length)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.where(dn == 0, 100.0, np.where(up == 0, 0.0, 100 - 100 / (1 + up / dn)))
    r[np.isnan(up) | np.isnan(dn)] = np.nan
    return r


def ema_pine(x, length):
    """ta.ema: starts at the first available value."""
    x = _arr(x)
    out = np.full(len(x), np.nan)
    alpha = 2.0 / (length + 1)
    prev = np.nan
    for i in range(len(x)):
        if np.isnan(x[i]):
            out[i] = prev
            continue
        prev = x[i] if np.isnan(prev) else alpha * x[i] + (1 - alpha) * prev
        out[i] = prev
    return out


def wma_pine(x, length):
    """ta.wma: newest value has weight `length`, oldest weight 1."""
    x = _arr(x)
    out = np.full(len(x), np.nan)
    if len(x) >= length:
        w = np.arange(1, length + 1, dtype=float)
        out[length - 1:] = np.convolve(x, w[::-1], mode="valid") / w.sum()   # NaN in window -> NaN
    return out


def cci_pine(src, length):
    """ta.cci: (src - SMA) / (0.015 * mean absolute deviation)."""
    s = pd.Series(_arr(src))
    sma = s.rolling(length).mean()
    win = np.lib.stride_tricks.sliding_window_view(s.to_numpy(), length) if len(s) >= length else None
    dev = pd.Series(np.nan, index=s.index)
    if win is not None:
        dev.iloc[length - 1:] = np.abs(win - win.mean(axis=1, keepdims=True)).mean(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        return ((s - sma) / (0.015 * dev)).to_numpy()


# ---------------- The indicator ----------------
def mtf_hist(close):
    """TRL_MTF histogram: core - WMA(core, 105), core = RSI(close, 45) - 50."""
    core = rsi_pine(close, M_RSI_LEN) - 50
    return core - wma_pine(core, M_SLOW)


def compute(bars, htf_bars, htf_key):
    """bars: chart-timeframe OHLC DataFrame (index = bar time, oldest first).
    htf_bars: higher-timeframe OHLC DataFrame.
    htf_key: Series (same index as bars) giving the higher-TF bar each chart bar
    belongs to (a value from htf_bars.index).
    Returns a DataFrame with every value plus 'buy' / 'sell' signal columns."""
    o, h, l, c = (bars[k].to_numpy(float) for k in ["open", "high", "low", "close"])
    hlc3 = (h + l + c) / 3
    dpl = super_smoother(hlc3, DPL_LEN)
    it = cci_pine(hlc3, IT_LEN) / 20
    core = rsi_pine(c, T_RSI_LEN) - 50
    p = ema_pine(core, T_FAST)
    st = wma_pine(core, T_SLOW)

    # Higher timeframe: value of the higher-TF bar this candle sits in (as TradingView
    # shows it with lookahead_on), and of the higher-TF bar before it.
    hh = pd.Series(mtf_hist(htf_bars["close"].to_numpy(float)), index=htf_bars.index)
    hprev = hh.shift(1)
    key = pd.Index(htf_key)
    m_now = hh.reindex(key).to_numpy()
    m_prev = hprev.reindex(key).to_numpy()
    ok = ~np.isnan(m_now) & ~np.isnan(m_prev)      # missing data -> no signal

    with np.errstate(invalid="ignore"):
        mtf_buy = ok & (m_now > M_MIN) & ((m_prev > M_MIN) | (not NEED_CONF)) & ((m_now > m_prev) | (not NEED_RISE))
        mtf_sell = ok & (m_now < -M_MIN) & ((m_prev < -M_MIN) | (not NEED_CONF)) & ((m_now < m_prev) | (not NEED_RISE))
        buy_all = (c > dpl) & (it > IT_UP) & (p > st) & (p > 0) & mtf_buy
        sell_all = (c < dpl) & (it < IT_DN) & (p < st) & (p < 0) & mtf_sell

    prev_b = np.concatenate([[False], buy_all[:-1]])
    prev_s = np.concatenate([[False], sell_all[:-1]])
    return pd.DataFrame({
        "open": o, "high": h, "low": l, "close": c, "dpl": dpl, "it": it, "p": p, "st": st,
        "mtf": m_now, "mtf_prev": m_prev,
        "buy": buy_all & ~prev_b, "sell": sell_all & ~prev_s,
    }, index=bars.index)


# ---------------- Building higher-timeframe bars ----------------
def resample(df, rule, **kw):
    agg = {"open": "first", "high": "max", "low": "min", "close": "last"}
    if "volume" in df:
        agg["volume"] = "sum"
    return df.resample(rule, **kw).agg(agg).dropna(subset=["close"])


def weekly_key(index):
    """Week (ending Friday) for each daily bar."""
    return pd.DatetimeIndex(index).to_period("W-FRI").to_timestamp(how="end").normalize()


def monthly_key(index):
    return pd.DatetimeIndex(index).to_period("M").to_timestamp()


def four_hour_key(index):
    """NSE 240-minute bars on TradingView: 09:15-13:15 and 13:15-15:30 each day."""
    idx = pd.DatetimeIndex(index)
    first = (idx.hour * 60 + idx.minute) < 13 * 60 + 15
    return pd.DatetimeIndex([t.normalize() + pd.Timedelta(hours=9, minutes=15) if f
                             else t.normalize() + pd.Timedelta(hours=13, minutes=15)
                             for t, f in zip(idx, first)])


def group_bars(df, key):
    agg = {"open": "first", "high": "max", "low": "min", "close": "last"}
    g = df.groupby(pd.Index(key, name="t")).agg(agg)
    return g.sort_index()
