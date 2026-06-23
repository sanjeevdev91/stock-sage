import yfinance as yf
import time

ticker = yf.Ticker("RELIANCE.NS")

# ── Method 1: fast_info (light endpoint, rarely rate-limited) ──
print("=== fast_info ===")
fi = ticker.fast_info
print("Last price   :", fi.last_price)
print("Prev close   :", fi.previous_close)
print("52w High     :", fi.year_high)
print("52w Low      :", fi.year_low)
print("Market cap   :", fi.market_cap)
print("Volume       :", fi.last_volume)

# ── Method 2: history (most reliable of all — pure OHLCV data) ─
print("\n=== history (last 5 days) ===")
hist = ticker.history(period="5d")
print(hist[["Open", "High", "Low", "Close", "Volume"]])

# ── Bad symbol test ────────────────────────────────────────────
print("\n=== Bad symbol test ===")
time.sleep(2)   # be polite to Yahoo between requests
bad = yf.Ticker("FAKESTOCKXYZ.NS")
try:
    bad_hist = bad.history(period="1d")
    print("Rows returned:", len(bad_hist))   # will be 0 for bad symbol
    print("Empty?", bad_hist.empty)
except Exception as e:
    print("Exception:", e)