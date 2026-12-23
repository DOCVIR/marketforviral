# MarketForViral — NSE End-of-Day Scanner

Live site: **https://marketforviral.com**

Updates itself every trading day after **4:30 PM IST** on GitHub's computers (your PC can be off).
**LIVE mode:** during market hours (9:15 AM – 3:30 PM IST) it also refreshes about every 15 minutes using Yahoo Finance prices, which are about 15 minutes delayed. GitHub's timer can run late or skip a slot on busy days, so treat the live view as a guide. The 4:30 PM bhavcopy run is the final, official update.
If NSE hasn't uploaded the bhavcopy yet, it retries every 30 minutes until 10 PM, and again at 8 AM next morning.

## What's on the dashboard
| Widget | Rule |
|---|---|
| ⑤ Markets | Nifty 50, Bank Nifty, Gold, Silver, Dollar Index (DXY) |
| ① RSI × SMA | RSI(14) crossed above its 10-day SMA |
| ② EMA 20 | Close crossed above EMA 20, RSI > 50, EMA 20 > EMA 50 > EMA 200 |
| ③ RSI 70 | RSI(14) crossed above 70 |
| ④ EMA 50 | Close crossed above EMA 50, RSI > 50, EMA 20 > EMA 50 > EMA 200 |
| ⑥ IPO breakouts | IPOs from the last 5 years (no base filter). Under 6 months old: close crossed above the listing-week high (first 5 sessions). Older: close crossed above the first 6-month high |

**Base filter (widgets ① to ④):** any NSE stock, up more than 30% in 6 months, ADR(10) above 2%, today's price × volume above ₹10 crore (same as the TradingView screener).

- **Green "TODAY"** = crossed today. Grey "1D/2D AGO" = crossed in the last 2 days and still above.
- **FNO** tag = the stock trades in NSE futures & options (list refreshed daily from NSE's lot-size file).
- **RS (1–99)** = 40% 6-month + 30% 3-month + 30% 1-month return, ranked inside the scanned stocks.
- **Row colour:** green = above weekly SMA 10 and 20, blue = above weekly SMA 10 only, pink = above weekly SMA 20 only.
- Click any column header to sort. Click a stock to open its TradingView chart.

## Settings you can change
Open `scanner/scanner.py` on GitHub, click the ✏️ pencil, edit a number in the **SETTINGS** block, then **Commit changes**.
The next daily run uses it. To apply immediately: **Actions → Daily NSE scan → Run workflow** (tick "Rebuild").

| Setting | Default | Meaning |
|---|---|---|
| `MIN_6M_MOVE_PCT` | 30 | Minimum 6-month gain % |
| `MIN_ADR_PCT` / `ADR_DAYS` | 2 / 10 | ADR filter |
| `MIN_TURNOVER_CR` / `TURNOVER_DAYS` | 10 / 1 | Price × volume above ₹ crore; 1 = today only |
| `UNIVERSE` | ALL_NSE | `ALL_NSE` or `NIFTY500` |
| `RSI_LEN` / `RSI_SMA_LEN` | 14 / 10 | RSI and its SMA |
| `RSI_MIN` / `RSI_HOT` | 50 / 70 | RSI levels |
| `CROSS_LOOKBACK_DAYS` | 3 | 1 = today only, 3 = today + 2 previous days |
| `RS_WEIGHT_6M/3M/1M` | 0.4 / 0.3 / 0.3 | RS ranking weights (must add to 1) |
| `WEEKLY_SMA_SHORT/LONG` | 10 / 20 | Weekly SMAs for highlighting |
| `IPO_YEARS` / `IPO_FIRST_PERIOD_DAYS` / `IPO_LISTING_WEEK_DAYS` | 5 / 182 / 5 | IPO widget settings |
| `MARKETS` | 5 markets | Add more with their Yahoo Finance code |

Widget colours: top of `docs/index.html`, the **WIDGET COLOURS** block.

## Data sources
NSE bhavcopy (official end-of-day prices, turnover) and the NSE Nifty 500 list (sectors).
Yahoo Finance for 2-year price history and for Gold, Silver, DXY and the indices.

*For education only — not investment advice.*
