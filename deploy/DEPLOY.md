# Put Stock Sage on the internet for free

Stock Sage is one program: website, monitor and Telegram bot. Online, it needs a host that keeps it running and a place to keep its data. There are two free ways:

| | **A. Render + Neon** (recommended) | **B. Oracle Cloud VM** |
|---|---|---|
| Card | Not needed: Render may still ask for one as an anti-abuse check | Needed to sign up; never charged. Indian debit cards are often rejected. |
| Setup | All in the browser, about 20 minutes | A Linux server over SSH, about 45 minutes |
| Updates | Automatic on every `git push` | `sudo bash deploy/update.sh` |
| Speed | Slow (0.1 CPU, 512 MB): fine for alerts, while portfolio and report analyses take longer | Fast (up to 4 cores, 24 GB) |
| Data | Free Neon Postgres database (1 GB) | SQLite on the VM's disk, with nightly backups |
| Region | Singapore | Mumbai or Hyderabad |

Either way, the monitor checks prices, news, NSE filings and insider trades **every 60 minutes** (Settings → Monitoring), and Telegram alerts go out the same way as on your PC.

**Run only one monitor.** If your PC and the cloud copy both run, every alert arrives twice. Once the cloud copy works, stop the one on your PC with `.\stop`.

## Option A: Render + Neon (no card)

How it fits together:
- **[Render](https://render.com)** runs the app from your GitHub repo. Its free plan sleeps after 15 minutes without visits and wipes its disk on every restart.
- **[Neon](https://neon.com)** is a free Postgres database that keeps the data. It is permanent, needs no card, and gives 1 GB.
- **[cron-job.org](https://cron-job.org)** opens the site every 10 minutes, so it never falls asleep and the monitor keeps running.

### 1. Put the code on GitHub

Push this folder to a GitHub repository. A private one is fine. Render deploys whichever branch you choose.

### 2. Create the database (Neon)

1. Sign up at <https://neon.com>. Logging in with GitHub is fine; no card is needed.
2. Create a project named `stock-sage`, in region **AWS Asia Pacific (Singapore)**, the same region as the app.
3. On the project dashboard, click **Connect** and copy the connection string. It looks like `postgresql://user:password@ep-something.ap-southeast-1.aws.neon.tech/neondb?sslmode=require`.

Keep the string secret: it is the database password. Stock Sage creates its tables on first start.

### 3. Create the app (Render)

1. Sign up at <https://render.com> with GitHub.
2. Click **New → Blueprint** and pick your repository and branch. Render reads [`render.yaml`](../render.yaml).
3. When asked, fill in the values. These are the same as in your `.env`:
   - `DATABASE_URL`: the Neon string from step 2.
   - `GROQ_API_KEY`, `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
   - `DASHBOARD_PASSWORD`: a strong password. The site is public, so this is what protects it. The username is `admin`.
4. Click **Apply**. The first build takes about 5 to 10 minutes. Your site will be at `https://stock-sage-XXXX.onrender.com`.

### 4. Keep it awake (cron-job.org)

1. Sign up at <https://cron-job.org> (free).
2. Click **Create cronjob**.
   - **URL:** `https://stock-sage-XXXX.onrender.com/api/health`
   - **Schedule:** every **10 minutes**.
3. Save.

This page needs no password and doesn't touch the database, so Neon can still sleep between monitor rounds and stay inside its free hours.

Render gives 750 free hours a month, and one always-on app uses about 744. So don't run a second free Render service in the same account.

### 5. Check it

1. Open your Render URL and log in with `admin` and your password.
2. Go to **Settings → System**. You should see "Monitor round every 60 min (running) · Postgres database", and the first round finishes within a minute or two of start-up.
3. Send `/status` to your Telegram bot.
4. Stop the copy on your PC with `.\stop`.

### Good to know (Render + Neon)

- **It starts empty.** The cloud copy begins with the 8 starter stocks. Your PC's watchlist, settings and history don't move across, so add your stocks again on the website or with `/add SYMBOL` in Telegram. The first round may re-send a few alerts your PC already sent.
- **Annual-report PDFs work, but slowly.** In a test, a 16 MB, 218-page report peaked at about 310 MB of memory, inside Render's 512 MB.
- **Keep the interval at 30 minutes or more.** Neon's free plan includes about 100 compute-hours a month, and the database only runs while it is being used. Hourly rounds use roughly a quarter of that.
- **NSE blocks Render's servers**, so the blueprint sets `NSE_FETCH=false` and the app skips its NSE calls. A GitHub Action in your repository, [`nse-feed.yml`](../.github/workflows/nse-feed.yml), fetches the NSE data instead and writes it into the same Neon database once an hour. That data is company filings, insider trades, bulk deals, FII/DII, IPOs, the holiday list and the stock list. To switch it on, add your Neon string as a repository secret named `DATABASE_URL`: GitHub → your repository → **Settings → Secrets and variables → Actions → New repository secret**. Then run it once from the **Actions** tab (**NSE feed → Run workflow**). Its log shows only counts. NSE's holiday list also ships with the code (`stocksage/market/nse_holidays.json`), so holidays are right even before the first run.
- **Updates deploy themselves.** After the tests pass on `main`, the `tests` workflow ([`tests.yml`](../.github/workflows/tests.yml)) deploys to Render and waits until the new version is live. It also redeploys every Sunday at 08:00 IST with the newest library versions, so fixes such as a new yfinance arrive without anyone pushing. A failing test or build stops the deploy: the running version stays, and GitHub emails you. To set this up, add your Render API key (Render → Account settings → API keys) as the repository secret `RENDER_API_KEY`, and put your service ID and URL in `tests.yml`.
- **GitHub pauses scheduled Actions** in a repository with no commits for 60 days. The weekly `keepalive` job adds an empty commit when the repository has been quiet for 50 days, so this doesn't happen. If NSE data ever stops updating, open the Actions tab and re-enable **NSE feed**.
- **Logs:** Render dashboard → your service → **Logs**.
- **If Settings → System says "Data will be lost",** `DATABASE_URL` is missing. Add it under Render → your service → **Environment**.

## Option B: Oracle Cloud VM (card needed)

A free always-on Linux VM in an Indian region. The data stays on the VM's disk as SQLite, so no Neon is needed.

| Option | Cost | What you get | Watch out for |
|---|---|---|---|
| **Oracle Cloud Always Free** | ₹0. A card is needed to sign up, for identity checks only. | Ampere ARM VM with up to 4 cores and 24 GB RAM (or a 1 GB AMD VM), and 200 GB of disk | Oracle can take back VMs that look idle (see below). Choose an Indian home region. |
| Google Cloud e2-micro | ₹0. A card is needed. | 2 shared vCPUs, 1 GB RAM, 30 GB disk | US regions only. NSE may block US cloud addresses. |
| An always-on PC or Raspberry Pi at home | ₹0 | Whatever it has | It must stay on and online all the time. |

**Oracle idle rule.** Oracle may reclaim an Always Free VM that looks idle: CPU use below 20% (95th percentile) over 7 days. Users report that upgrading the account to *Pay As You Go* stops this. You are still not charged within the Always Free limits. Oracle does not clearly document this, so check the [Always Free resources page](https://docs.oracle.com/en-us/iaas/Content/FreeTier/resourceref.htm) first. If you do upgrade, set a budget alert of ₹1 under *Billing → Budgets*.

The same steps work on Google Cloud or any Ubuntu 22.04 or 24.04 machine. Skip the Oracle-only parts.

### 1. Create the VM

1. Sign up at <https://www.oracle.com/cloud/free/>. Pick **India South (Hyderabad)** or **India West (Mumbai)** as your home region. You cannot change it later.
2. Go to **Compute → Instances → Create instance**.
   - **Image:** Canonical Ubuntu 24.04.
   - **Shape:** Ampere `VM.Standard.A1.Flex` with 1 OCPU and 6 GB, which is plenty. If you get "Out of capacity", try again later or in another availability domain. You can also use `VM.Standard.E2.1.Micro`, the AMD VM with 1 GB.
   - **SSH keys:** download the generated private key and keep it safe.
3. Copy the VM's **public IP** and connect:
   ```bash
   ssh -i path/to/private.key ubuntu@<public-ip>
   ```

### 2. Add swap (1 GB machines only)

Reading a large annual-report PDF can briefly need more than 1 GB of memory. Swap prevents the app from being killed when that happens:

```bash
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

### 3. Install Stock Sage

First push your code to GitHub. Then, on the server:

```bash
sudo git clone https://github.com/<you>/stock-sage.git /opt/stocksage
cd /opt/stocksage
sudo bash deploy/setup-ubuntu.sh
```

For a private repo, Git asks for a username and password. Use your GitHub username, and a [fine-grained personal access token](https://github.com/settings/personal-access-tokens) with read-only *Contents* access as the password.

The setup script does the following:
- installs Python;
- creates a locked-down `stocksage` user;
- builds the virtualenv;
- creates `.env` from `.env.example`;
- installs the systemd service, which starts on boot and restarts after a crash.

### 4. Add your keys and start

```bash
sudo nano /opt/stocksage/.env
```

1. Fill in `GROQ_API_KEY` and/or `GEMINI_API_KEY`, and `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. The README explains how to get each one.
2. Set a `DASHBOARD_PASSWORD`.
3. Leave `HOST=127.0.0.1`. The website is reached through Tailscale or Caddy (next section), not directly.

Then start the service:

```bash
sudo systemctl start stocksage
journalctl -u stocksage -f              # watch it start; Ctrl+C stops watching, not the app
curl -s http://127.0.0.1:8000/api/health
```

**Telegram alerts work from this point on.** The bot only makes outgoing connections, so nothing has to be opened to the internet. Send `/status` to your bot to check.

### 5. Open the website from your phone or laptop

#### Way 1: Tailscale (recommended: private, with HTTPS and no open ports)

On the server:

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up                  # open the link it prints and log in
sudo tailscale serve --bg 8000     # prints https://<name>.<tailnet>.ts.net
```

If it asks you to enable HTTPS for your tailnet, follow the link it shows.

Install the Tailscale app on your phone or laptop and log in with the same account. The URL then works from those devices and nowhere else. The personal plan is free.

#### Way 2: a public web address with Caddy (free DuckDNS name and automatic HTTPS)

Only do this with `DASHBOARD_PASSWORD` set.

1. At <https://www.duckdns.org>, create a name such as `mystocks.duckdns.org` and point it at the VM's public IP.
2. In Oracle Cloud, go to **Networking → Virtual cloud networks → your VCN → Security Lists → Default**. Add ingress rules for TCP **80** and **443** from `0.0.0.0/0`.
3. Oracle's Ubuntu images also block these ports in the server's own firewall, so open them there too:
   ```bash
   sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
   sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
   sudo netfilter-persistent save
   ```
4. Install Caddy, which fetches and renews HTTPS certificates by itself:
   ```bash
   sudo apt install -y caddy
   echo 'mystocks.duckdns.org {
       reverse_proxy 127.0.0.1:8000
   }' | sudo tee /etc/caddy/Caddyfile
   sudo systemctl reload caddy
   ```

## Day to day on the VM (Option B)

| Task | Command |
|---|---|
| See logs | `journalctl -u stocksage -f`, or `/opt/stocksage/data/stocksage.log` |
| Update to the latest code | `cd /opt/stocksage && sudo bash deploy/update.sh` |
| Restart or stop | `sudo systemctl restart stocksage` / `sudo systemctl stop stocksage` |
| Check every job and data source | Website → **Settings → System** |

**Backups.** The app backs up its database every night at 02:30 IST to `data/backups/` and keeps the last 7 copies. To copy them to your PC, run this on your PC:

```bash
scp -i path/to/private.key "ubuntu@<public-ip>:/opt/stocksage/data/backups/*" .
```

To restore a backup:

```bash
sudo systemctl stop stocksage
sudo cp /opt/stocksage/data/backups/stocksage-YYYYMMDD-HHMMSS.db /opt/stocksage/data/stocksage.db
sudo rm -f /opt/stocksage/data/stocksage.db-wal /opt/stocksage/data/stocksage.db-shm
sudo chown stocksage:stocksage /opt/stocksage/data/stocksage.db
sudo systemctl start stocksage
```

**Moving your data from your PC.** To keep your watchlist and history:
1. Stop the app on both machines.
2. Copy `data/stocksage.db` to `/opt/stocksage/data/` on the server.
3. `chown` it as shown in the restore steps above, then start the server.

## Docker instead of systemd

If you prefer Docker (after installing Docker and the compose plugin), run this from the project folder:

```bash
cp .env.example .env && nano .env
docker compose up -d --build
docker compose logs -f
```

- Data lives in the `stocksage-data` volume and survives rebuilds.
- After a `git pull`, run `docker compose up -d --build` again.
- The port is bound to `127.0.0.1`, so use Tailscale or Caddy to reach it, exactly as above.

## Troubleshooting

- **The NSE source shows errors under Settings → System.** NSE is probably blocking the server's IP. News, prices, digests and AI still work. An Indian region is the main fix.
- **No event alerts but price alerts arrive.** No AI key is set, or the free quota for the day is used up. Settings → System shows the AI models and today's usage.
- **The website asks for a password.** That is `DASHBOARD_USERNAME` (default `admin`) and `DASHBOARD_PASSWORD`, from `.env` or Render's Environment page.
- **Times look wrong.** The app always works in Indian time, whatever the server's clock zone.
