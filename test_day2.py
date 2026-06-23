import warnings
warnings.filterwarnings("ignore", category=DeprecationWarning)

from scrapers.price_fetcher import fetch_all_watchlist_prices
from database.db_manager import insert_price_snapshot, get_connection

if __name__ == "__main__":

    # ── 1. Fetch ───────────────────────────────────────────────
    snapshots = fetch_all_watchlist_prices()

    # ── 2. Store ───────────────────────────────────────────────
    print("\n💾 Writing to database...")
    for snap in snapshots:
        insert_price_snapshot(snap)
    print(f"   Stored {len(snapshots)} snapshots.")

    # ── 3. Read back and display ───────────────────────────────
    print("\n📊 Reading back from DB:\n")
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT symbol, price, day_change_pct,
                   week_52_high, week_52_low, fetched_at
            FROM   price_snapshots
            ORDER  BY symbol
        """).fetchall()

    print(f"{'SYMBOL':<18} {'PRICE':>10} {'DAY %':>8} {'52W HIGH':>12} {'52W LOW':>10}")
    print("-" * 65)
    for row in rows:
        chg = f"{row['day_change_pct']:+.2f}%" if row['day_change_pct'] else "  N/A"
        h   = f"₹{row['week_52_high']:.1f}"    if row['week_52_high']   else "N/A"
        l   = f"₹{row['week_52_low']:.1f}"     if row['week_52_low']    else "N/A"
        print(f"{row['symbol']:<18} ₹{row['price']:>9.2f} {chg:>8} {h:>12} {l:>10}")

    print(f"\n✅ Day 2 complete. {len(rows)} rows in price_snapshots table.")