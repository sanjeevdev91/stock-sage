from database.db_manager import init_db, get_connection

WATCHLIST = [
    ("RELIANCE.NS",  "Reliance Industries",    "Conglomerate"),
    ("TCS.NS",       "Tata Consultancy Svcs",  "IT"),
    ("HDFCBANK.NS",  "HDFC Bank",              "Banking"),
    ("INFY.NS",      "Infosys",                "IT"),
    ("ITC.NS",       "ITC Ltd",                "FMCG"),
    ("MARUTI.NS",    "Maruti Suzuki",          "Automobile"),
    ("SUNPHARMA.NS", "Sun Pharmaceutical",     "Pharma"),
    ("TATASTEEL.NS", "Tata Steel",             "Metals"),
    ("ONGC.NS",      "Oil & Natural Gas Corp", "Energy"),
]

if __name__ == "__main__":
    init_db()

    with get_connection() as conn:
        conn.executemany(
            """INSERT OR IGNORE INTO watchlist (symbol, company_name, sector)
               VALUES (?, ?, ?)""",
            WATCHLIST
        )
        conn.commit()

    print("\n✅ Watchlist seeded:")
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT symbol, company_name, sector FROM watchlist"
        ).fetchall()
        for row in rows:
            print(f"  {row['symbol']:<18} {row['company_name']:<30} {row['sector']}")