import warnings
warnings.filterwarnings("ignore", category=DeprecationWarning)

import yfinance as yf
import time
from datetime import datetime
from database.db_manager import get_watchlist


def fetch_stock_snapshot(symbol: str) -> dict | None:
    try:
        ticker = yf.Ticker(symbol)
        fi = ticker.fast_info

        last_price = fi.last_price
        if last_price is None:
            print(f"⚠️  No price returned for {symbol}")
            return None

        prev_close = fi.previous_close

        if last_price and prev_close and prev_close != 0:
            day_change_pct = round(((last_price - prev_close) / prev_close) * 100, 2)
        else:
            day_change_pct = None

        return {
            "symbol":         symbol,
            "price":          last_price,
            "previous_close": prev_close,
            "day_change_pct": day_change_pct,
            "week_52_high":   fi.year_high,
            "week_52_low":    fi.year_low,
            "market_cap":     fi.market_cap,
            "volume":         fi.last_volume,
            "fetched_at":     datetime.now().isoformat(),
        }

    except Exception as e:
        print(f"❌ Exception fetching {symbol}: {e}")
        return None


def fetch_all_watchlist_prices() -> list[dict]:
    stocks  = get_watchlist()
    results = []
    failed  = []

    print(f"📡 Fetching prices for {len(stocks)} stocks...\n")

    for i, stock in enumerate(stocks):
        symbol = stock["symbol"]
        print(f"  [{i+1}/{len(stocks)}] {symbol}...", end=" ", flush=True)

        snapshot = fetch_stock_snapshot(symbol)

        if snapshot:
            results.append(snapshot)
            chg     = snapshot["day_change_pct"]
            arrow   = "▲" if chg and chg > 0 else ("▼" if chg and chg < 0 else "–")
            chg_str = f"{chg:+.2f}%" if chg is not None else "N/A"
            print(f"₹{snapshot['price']:.2f}  {arrow} {chg_str}")
        else:
            failed.append(symbol)
            print("FAILED")

        if i < len(stocks) - 1:
            time.sleep(2)

    print(f"\n✅ Success: {len(results)}/{len(stocks)}")
    if failed:
        print(f"❌ Failed:  {failed}")

    return results