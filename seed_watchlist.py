from database.db_manager import init_db, get_connection

# symbol, company_name, sector, issuer_name (exact NSE issuer string)
WATCHLIST = [
    ("BEL.NS",      "Bharat Electronics",    "Defence",    "Bharat Electronics Limited"),
    ("HAL.NS",      "Hindustan Aeronautics", "Defence",    "Hindustan Aeronautics Limited"),
    ("ICICIBANK.NS","ICICI Bank",            "Banking",    "ICICI Bank Limited"),
    ("ITC.NS",      "ITC Ltd",               "FMCG",       "ITC Limited"),
    ("JSWENERGY.NS","JSW Energy",            "Energy",     "JSW Energy Limited"),
    ("LT.NS",       "Larsen & Toubro",       "Infra",      "Larsen And Toubro Limited"),
    ("M&M.NS", "Mahindra and Mahindra", "Automobile", "Mahindra And Mahindra Limited"),
    ("NTPC.NS",     "NTPC Limited",          "Energy",     "NTPC Limited"),
]

if __name__ == "__main__":
    init_db()

    with get_connection() as conn:
        # Drop and re-seed cleanly since we added a column
        conn.execute("DELETE FROM watchlist")
        conn.executemany(
            """INSERT OR IGNORE INTO watchlist
               (symbol, company_name, sector, issuer_name)
               VALUES (?, ?, ?, ?)""",
            WATCHLIST
        )
        conn.commit()

    print("✅ Watchlist re-seeded with issuer names:")
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT symbol, company_name, issuer_name FROM watchlist"
        ).fetchall()
        for row in rows:
            print(f"  {row['symbol']:<18} {row['issuer_name']}")