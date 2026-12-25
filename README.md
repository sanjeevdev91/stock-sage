# Stock Sage

A personal assistant for Indian stocks (NSE) that is free to run and can stay online 24x7. It is one small Python program. It serves a website and watches your stocks in the background.

1. **Stock event alerts.** Add stocks to your watchlist. Stock Sage watches Google News, NSE filings, insider and promoter trades, bulk and block deals, and prices. AI reads each event, says what kind it is, whether it is good or bad, and how much it matters. It also estimates how far each piece of news could move the share price. Only news likely to move a stock **3% or more**, up or down, goes to your phone on Telegram: right away from 8:30 am to 5 pm, and in **one 8:30 am morning report** for anything found later. At **5 pm** on trading days, one report lists the holdings that moved **3% or more**, with your ₹ gain or loss and the likely reason in 2–3 lines.
2. **Portfolio risk check.** Type your holdings or import them from your broker (CSV, Excel or a screenshot). You get:
   - returns compared with the Nifty;
   - volatility, drawdown, VaR and beta;
   - concentration, sector mix and correlation;
   - stress tests and a rebalancing plan;
   - a plain-English explanation and a PDF report.
3. **Financial report analyzer.** Pick a company, or upload its annual report (PDF) or financials (Excel or CSV). You get:
   - ratios and 5-year trends;
   - forensic checks: Piotroski F-score, Altman Z and Beneish M;
   - red flags, the auditor's remarks and contingent liabilities;
   - a scored report card with pros and cons.
4. **IPO analysis.** Every IPO on NSE, main board and SME: open, upcoming, closed and recently listed. For each IPO you get:
   - live subscription by investor type (institutions, HNIs, retail);
   - issue facts;
   - the grey-market premium from the news;
   - a verdict that reads the offer document (RHP).

   The verdict says whether to **apply** (or apply one lot, avoid, or wait) and whether to **sell on listing or hold for the long term**, with a plan. On an IPO's last bidding day, Telegram tells you only about the good ones: those worth applying, at least for the listing gain.

Everything it uses is free: Yahoo Finance, NSE's public data, Google News RSS, the Groq and Google Gemini free AI tiers, and Telegram.

> Stock Sage is a research aid, not investment advice.

## Run it on your PC

You need Python 3.10 or newer. It is tested on 3.13.

**Windows (PowerShell)**

One-time setup:

```powershell
python -m venv venv
venv\Scripts\pip install -r requirements.txt
copy .env.example .env          # then open .env and add your keys
```

Then, in a terminal in this folder:

| Type | What it does |
|---|---|
| `.\start` | Starts Stock Sage in the background and prints the website address. You can close the terminal afterwards. |
| `.\stop` | Stops it |
| `.\status` | Shows whether it is running, its last monitor round and alerts sent today |

These are `start.cmd`, `stop.cmd` and `status.cmd`; you can also double-click them. The `.\` is needed because plain `start` is a built-in Windows command, used to open files and programs.

**macOS or Linux**

```bash
python3 -m venv venv
venv/bin/pip install -r requirements.txt
cp .env.example .env            # then open .env and add your keys
venv/bin/python -m stocksage start      # also: stop, status
```

Open <http://localhost:8000>. The first start does two things:
- downloads NSE's list of stocks, so search works;
- adds 8 starter stocks to the watchlist (BEL, HAL, ICICIBANK, ITC, JSWENERGY, LT, M&M and NTPC). You can remove them.

Alerts are sent only while it is running, which means while your PC is on. To get them all the time, put it on the internet for free. [deploy/DEPLOY.md](deploy/DEPLOY.md) covers two ways:
- **Render + Neon:** no card, all set up in the browser;
- **Oracle Cloud VM:** faster, but needs a card to sign up.

## Keys

All keys are free and all are optional. Put them in `.env`.

| Setting | What it is for | Where to get it |
|---|---|---|
| `GROQ_API_KEY` | Fast AI for event sorting, summaries and explanations | <https://console.groq.com/keys> |
| `GEMINI_API_KEY` | AI that can also read screenshots and PDFs | <https://aistudio.google.com/apikey> |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Alerts on your phone | See below |
| `DASHBOARD_PASSWORD` | Password-protects the website. Set it before putting the site online. | Choose one |
| `HOST`, `PORT`, `DATA_DIR` | Where the site listens and where data is stored | Defaults: `127.0.0.1`, `8000`, `./data` |
| `DATABASE_URL` | Only for cloud hosts that wipe their disk, such as Render: a free Postgres database. Leave blank on your PC. | <https://neon.com> (see the hosting guide) |

Having both AI keys is best. Each free tier has daily limits, and the app moves to the next model when one is busy or used up.

**What needs an AI key:**
- event alerts, because every event must be sorted by AI first;
- the AI explanations;
- importing a screenshot;
- reading uploaded PDFs.

**What works with no keys:** prices, price and volume alerts, collecting news and filings, all the portfolio maths, and ratios and scores from Yahoo data.

### Telegram setup (5 minutes)

1. In Telegram, open **@BotFather**, send `/newbot` and follow the steps. Copy the token it gives you into `TELEGRAM_BOT_TOKEN`.
2. Send any message to your new bot.
3. Open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser. Find `"chat":{"id":123456789` and copy that number into `TELEGRAM_CHAT_ID`.
4. Restart Stock Sage, then click **Settings → Send test message**.

The bot answers only your chat. These commands work:

| Command | What it does |
|---|---|
| `/list` | Your watchlist with prices |
| `/add SYMBOL` | Start watching a stock |
| `/remove SYMBOL` | Stop watching a stock |
| `/events [SYMBOL]` | The latest important events |
| `/digest` | A market summary now |
| `/status` | Checks that everything is running |

## The website

The menu groups the pages by job: **Monitor** (Overview, Watchlist, Events & alerts), **Research** (IPO Analysis, Portfolio risk, Report analyzer) and **System** (Settings). On a phone, a tab bar at the bottom opens Home, Watchlist, Events and IPOs; **More** opens the full menu. Press `/` anywhere to search for a stock. Light and dark themes follow your system until you pick one. Each section has its own colour (Overview indigo, Watchlist blue, Events violet, IPOs orange, Portfolio green, Analyzer pink) and a banner at the top of each page. The animations run in the browser only, add no server work, and are switched off if your device asks for reduced motion.

| Page | What it shows |
|---|---|
| **Overview** | Today at a glance. The top line gives the date and whether the market is open, closed or on a holiday (with its name, e.g. "Holiday · closed: Christmas"). On weekends, holidays and before 9:15 am no "today" change is shown anywhere — prices are the last close, marked **close**, and the watchlist is sorted by name instead of by move. Four tiles: how many of your stocks are up or down, important events, alerts sent, IPOs. Below them: **Needs your attention** (high and medium impact news, with the likely move), **Your stocks** (biggest moves first), the **Market** (indices and FII/DII flows), recent alerts, and open or upcoming IPOs. **Check now** runs a monitor round. |
| **Watchlist** | Search to add a stock, remove stocks, turn alerts on or off per stock, set a price-move % per stock |
| **Stock page** | Price and change, chart (1 day to 5 years), events (Important or All), key numbers with the 52-week position, the company profile the AI uses, and **Alert settings** (folded away): alerts on or off, extra names to match in news, the news search, notes |
| **Events** | Every event with filters for stock, sentiment, source, period and text. Each event shows one signal ("Could fall ~2%", "Bullish"…), its impact, the AI's reason, and what happened to its alert: **Sent to Telegram**, **In the morning report**, **For the 08:30 morning report**, or **Not sent** with the reason. The **Alert-worthy** view lists only the news that clears your alert rules (move size and confidence), which is what reaches your phone. A second tab has the history of alerts sent. |
| **Portfolio** | Holdings editor and broker import, for **stocks, ETFs and mutual funds**; the full risk report and the PDF download. See [Mutual funds and ETFs](#mutual-funds-and-etfs) |
| **IPO Analysis** | IPOs open now (closing soonest first), upcoming, closed (with the expected listing day) and listed in the last 30 days, each with its **GMP**; listed ones also show the GMP before listing, the listing gain and the return now. Open one for the GMP card (latest figure, estimated listing price, recent trend), a **Listing performance** card once listed (gain at the open, at the day-one close and now, ₹ per lot, and how it compared with the GMP), subscription, issue facts and the verdict |
| **Analyzer** | Analyse by company name or upload a report; earlier analyses are kept |
| **Settings** | Which news is alerted (move size, confidence, rises and falls or falls only), the 8:30 am morning report, the 5 pm holdings report, the evening digest, IPO alerts, quiet hours, sources, how many entries are kept, Telegram. Changed settings are highlighted; a bar at the bottom saves or discards them. The **System health** tab shows every background job, data source and AI model. |

You can change the alert settings on the website while the app runs. They are stored in the database, not in `.env`.

## What runs in the background

Every **60 minutes**, Stock Sage runs one **monitor round**, in this order:
1. prices (and price alerts, if you turn them on);
2. Google News;
3. NSE announcements;
4. insider and promoter trades;
5. AI sorting of everything new, then event alerts;
6. clean-up: every list keeps its newest **15** entries (see [How much is kept](#how-much-is-kept)).

You can change the interval under **Settings → Monitoring**, from 10 to 240 minutes. An hourly round keeps free news sources, free AI limits and a free cloud database well within their limits.

The AI sorts new events every round from 8 am to 5 pm on trading days. On trading-day evenings and nights it sorts them **every 3 hours**, and on weekends and holidays **every 6 hours**, so the news piles up into fewer, fuller requests, and always just before the 8:30 am morning report. Nothing is lost: news is collected every hour on trading days and every 3 hours on weekends and holidays.

Fixed-time jobs (Indian time):

| Job | When |
|---|---|
| Bulk and block deals | 17:45 and 19:45 on trading days |
| FII/DII flows | 18:30 and 20:30 on trading days |
| Morning report: news since the last report that could move a stock 3%+ | 08:30 on trading days (only if there is some) |
| Evening digest (off by default) | 15:45 on trading days |
| Holdings report: holdings that moved ±3% today, and why | 17:00 on trading days |
| IPOs: list, live subscription, last-day alert for good IPOs | every hour, 09:10 to 19:10 on trading days |
| Maintenance: stock list, holidays, clean-up, database compaction, **database backup** | 02:30 daily |

**Weekends and NSE holidays.** The holiday list (with names) comes from NSE every night. On those days nothing trading-related runs: no prices after the last close has been stored, no deals, no FII/DII fetch, no evening digest, no holdings report, no instant alerts. News and filings are still collected every 3 hours and the AI sorts them every 6 hours, so the next trading day's 8:30 report is ready. That report covers everything since the previous trading day's report and says so: "🏖 Includes the market holiday: Fri 25 Dec (Christmas) and the weekend."

**If the PC was off or asleep** at one of these times, the next monitor round runs the missed job. For example, start the PC in the morning and you see yesterday's FII/DII figures and deals within a minute or two. A missed morning report is sent by the first round after 8:45; the evening digest and the holdings report are caught up on the same day only, until 21:00. Deals missed over several days are fetched for each watchlist stock, up to 14 days back. NSE only publishes the latest day's FII/DII figures, so days missed in between stay blank.

### IPO analysis

The IPO page reads NSE's IPO lists, about every 30 minutes and every hour on trading days. Open **Get the verdict** on any IPO. Stock Sage then:
1. reads the latest subscription from NSE;
2. downloads the offer document (RHP) in memory and reads the parts that matter: business, financial summary, objects of the issue, basis for the issue price with listed peers, risk factors and litigation. It takes about 20 seconds; nothing is saved to disk;
3. reads the last 30 days of news headlines, including the grey-market premium (GMP: see below);
4. asks the free AI for a verdict, with the listing view and the long-term view kept separate.

Without an AI key, you still get a verdict from simple rules on subscription, GMP and how much of the issue is existing holders selling (OFS).

On an IPO's **last bidding day, from 10 am**, Stock Sage checks it every hour and sends a Telegram alert **only if it is worth applying** ("apply" or "apply one lot"), at least for the listing gain. Weak or doubtful IPOs are never sent; you can still see their verdict on the IPO page. To save the free AI quota, the simple rules (subscription and GMP) are checked first, and the AI is asked only when they look promising, at most once every 3 hours per IPO. **Settings → IPO alerts** chooses main-board IPOs only (the default), main board and SME, or off. SME IPOs are on NSE Emerge only; BSE-only SME IPOs are not covered.

**GMP and listing gain.** The grey-market premium is unofficial and nobody publishes it as data, so Stock Sage reads it from news headlines (two Google News searches per IPO, one aimed at GMP stories), every 3 hours for open, upcoming and awaiting-listing IPOs. Only headlines that name the IPO are used, so another IPO's GMP is never shown, and a headline that gives the expected listing price ("GMP points to ₹78 listing") is turned into a premium. Once an IPO lists, its last GMP before listing is kept for comparison; an IPO that listed before it was tracked gets one look back at the headlines from before its listing day. Coverage is partial: many small SME IPOs never have their GMP in a headline, and since SEBI's December 2026 advisory exchanges and brokers no longer publish it. The listing gain comes from Yahoo Finance prices and is refreshed every 6 hours; when Yahoo has no opening trade for a small SME listing, the day-one close is used and labelled so.

### What reaches your phone

For every event, the AI also estimates how far the share price is likely to move, scaled to the company's size. A stock alert is sent **only for news likely to move the stock 3% or more, up or down, with at least 85% confidence**: results far from expectations, a contract that is large for the company, regulatory action, fraud, lenders selling a promoter's pledged shares, and the like. The main use is knowing when to exit. There is no fixed number a day, only a safety limit of 10.

| Message | When |
|---|---|
| Stock alert | as soon as such news is found, **8:30 am to 5 pm** on trading days |
| Morning report | **8:30 am** on trading days: in one message, everything found since the last report (evenings, nights, weekends, holidays) that could move a stock 3%+, falls first. Not sent if there is nothing |
| Holdings report | 5 pm on trading days, only if a holding moved ±3% or more |
| Evening digest | 3:45 pm on trading days, **off by default** (turn it on in Settings) |
| IPO alert | last bidding day of a good IPO |

After 5 pm nothing is sent until the morning report. On weekends and holidays nothing is sent at all; the next trading day's 8:30 report covers them, and a trading day you missed (PC off) is covered too. If the PC is off at 8:30, the first monitor round after 8:45 sends the report. Each story goes out once: either on its own or in the morning report, where the same story from several outlets is folded into one line. The AI is told the date and whether the market is open, so old news that is already priced in is not rated as a big move.

In **Settings → Event alerts** you can change the move size (3%), the confidence (85%), the safety limit, or choose **Only falls (exit warnings)**. Intraday price alerts (big moves, 52-week highs and lows, volume spikes) are off by default and share the safety limit. The same story reported by several outlets produces one alert, not several.

The holdings report uses the stocks in your **Portfolio**, or your watchlist if no holdings are entered. For each stock that moved, it gives the move, the ₹ effect on your shares and 2–3 lines on why. That text is written by one AI request from the day's news and NSE filings. When there is no company news, the report says the stock most likely moved with the market and gives the Nifty move.

### Mutual funds and ETFs

The Portfolio page takes mutual funds as well as stocks. Type a fund's name (`parag parikh flexi direct`) or its AMFI code in the holdings editor, or import a broker export (Excel or CSV) or a screenshot of your holdings that lists the scheme names. CAS PDF statements are not read; export them to Excel first. Enter units and average NAV (or the invested amount).

- **Fund list and NAVs:** AMFI's daily NAV file (every open-ended scheme), downloaded about once a day and cached on disk; nothing is added to the database.
- **NAV history** for risk and the stress test: mfapi.in (free), cached for 6 hours.
- **ETFs** (NIFTYBEES, SBIGOLD, LIQUIDBEES…) are priced from Yahoo like a stock and treated like a fund.
- A fund counts as a basket, not one stock: about 10 holdings for a diversified fund, 4 for a sector or theme fund and 2 for gold. Funds have no single-stock cap and are never sold in the rebalancing suggestions, which cover your direct stocks only.
- **Asset mix:** debt, liquid and arbitrage funds count as debt; gold and silver as gold; hybrid funds are split by their usual equity share (for example 75% for aggressive hybrid). The age-fit check uses your real equity share.
- Funds have no "today" change (NAVs come once a day after the close).

### Finding a stock

The search box covers everything listed on NSE (main-board stocks, **SME (NSE Emerge)** stocks and **ETFs**) and the companies listed **only on BSE**. The lists are downloaded again every night, so new listings show up the next day. Until then, a stock is looked up on Yahoo Finance.

Stocks listed only on BSE are tagged **BSE only**. They get the same monitoring with two differences: their filings come from BSE instead of NSE, and their insider-trade disclosures arrive as BSE filings.

You can type:
- the NSE code (`INFY`, `M&M`, `BAJAJ-AUTO`) or, for a BSE-only company, its BSE code;
- the company name, in any word order and without punctuation (`mahindra and mahindra`, `dr reddys`);
- an old name or code, for example `Zomato` (now ETERNAL) or `TATAMOTORS` (now TMPV and TMCV);
- a well-known brand (`HUL`, `Policybazaar`).

Small typos are forgiven.

### How much is kept

Every list in the database keeps its newest **15** entries. You can change this from 5 to 100 under **Settings → Monitoring**. Older entries are deleted after every monitor round.

| List | What is kept |
|---|---|
| Events | each stock's newest 15 stories (each with up to 3 "also reported by" copies), and its newest 15 filtered-out headlines for one day at most (see **Events → Filtered**). A stock you stop watching loses its log |
| Alert history | the newest 15, plus everything from the last 2 days so nothing is sent twice |
| Job runs | the newest 15 of each job |
| Company analyses | the newest 15 |
| IPOs | open, upcoming and closed IPOs, plus the newest 15 listed ones. The offer-document text is dropped once the shares list |
| FII/DII flows and AI usage | the newest 15 days |

Events still waiting for the AI or for their alert are never deleted. Deleted events are remembered for 14 days, so the same story is not downloaded and sent to the AI again. Each night the database file is compacted when a lot was deleted, and backed up; the 7 newest backups are kept.

## Commands

Use `venv\Scripts\python` on Windows or `venv/bin/python` elsewhere:

```bash
python -m stocksage start              # start in the background (same as .\start)
python -m stocksage stop               # stop it (same as .\stop)
python -m stocksage status             # running? last round? alerts today? (same as .\status)
python -m stocksage restart            # stop, then start
python -m stocksage logs -n 100        # the last 100 lines of data/stocksage.log
python -m stocksage                    # run in this terminal until Ctrl+C (what servers use)
python -m stocksage start --port 8080  # a different port
python -m stocksage start --no-scheduler   # website only: no monitor, no alerts
python -m stocksage --job cycle        # run one monitor round now, print the result and exit
python -m pytest -q tests              # run the tests (offline: no keys or internet needed)
```

The jobs you can name with `--job` are:
- `cycle` (one monitor round);
- its steps: `quotes`, `news`, `filings`, `insider` and `classify_alert`;
- `deals`, `fii_dii`, `digest_morning`, `digest_evening`, `movers` (the holdings report), `ipos`, `profiles` and `maintenance`.

## Project layout

```
stocksage/            the application (Python package)
  __main__.py         entry point: python -m stocksage
  config.py           settings read from .env
  settings.py         settings you can change on the website (stored in the DB)
  db.py, schema.sql   database: SQLite file, or Postgres via DATABASE_URL; daily backups
  scheduler.py        the monitor round and the fixed-time jobs
  retention.py        keeps every list to its newest 15 entries
  api/                website API (FastAPI)
  watchlist/          watchlist and stock profiles
  events/             news and NSE sources, de-duplication, AI classification
  alerts/             Telegram messages, alert rules and daily limit, 5 pm holdings report, bot commands
  market/             prices (Yahoo), NSE and BSE data, symbol search
  portfolio/          Function 2: risk maths, stress tests, rebalancing, import, PDF
  fundamentals/       Function 3: statements, ratios, forensic scores, red flags, report card
  ipo/                IPO list and subscription (NSE), offer-document reader, verdict and last-day alert (good IPOs only)
  llm/                Groq / Gemini client with fallbacks and cool-downs
web/                  the website (plain JavaScript, no build step)
tests/                automated tests
deploy/               free hosting guide (Render + Neon, or Oracle VM), systemd service, scripts
render.yaml           Render blueprint (one free web service)
Dockerfile, docker-compose.yml   container setup (used by Render, optional elsewhere)
start.cmd, stop.cmd, status.cmd  Windows shortcuts for start / stop / status
data/                 created at run time: database, backups, uploads, logs (never committed)
```

## Notes

- **Your data stays with you.** Everything is in `data/` on your machine or server, or in your own Neon database if you host on Render. The only things sent out are requests to the AI providers (event text, uploaded reports and screenshots) and your Telegram messages.
- **Free sources can change.** Yahoo and NSE are unofficial free sources. They can rate-limit or block requests. Settings → System shows the health of each source. A failed run is retried on the next schedule.
- **Never commit `.env`.** It is in `.gitignore`. If a key has ever been pushed to GitHub (for example inside a zip file), create a new key and delete the old one.
