# HEL → IST / SAW Google Flights Price Tracker

Automated GitHub Actions tracker that monitors **Google Flights** (via SerpApi) for round-trip flights from **Helsinki (`HEL`)** to **Istanbul (`IST` & `SAW`)** and emails you when a new lowest price or your target price is found.

## Default Search Rules
- **Outbound**: `2027-03-14` to `2027-03-18` (5 days)
- **Return**: `30` to `36` days after departure (7 durations)
- **Airports**: `IST` and `SAW`
- **Stops**: `1` (**Nonstop only** — zero self-transfer)
- **Quota protection**: Checks `3` combinations per daily run (~90 searches/month, fitting inside SerpApi's free monthly tier) and rotates through all 70 combinations automatically, saving progress in `state.json`.

---

## 1. Create a GitHub Repository & Push This Folder
Create a new repository on GitHub (public or private), then run inside this folder:

```bash
git init
git add .
git commit -m "Initial Google Flights tracker"
git branch -M main
git remote add origin https://github.com/<YOUR_USERNAME>/<YOUR_REPO>.git
git push -u origin main
```

---

## 2. Get Your API Key & Email Password
1. **SerpApi Key**: Sign up at [serpapi.com](https://serpapi.com/) and copy your API key from the dashboard.
2. **Gmail App Password** (recommended for `SMTP_PASSWORD`):
   - Enable 2-Step Verification on your Google account.
   - Go to **Google Account → Security → App passwords** and generate an app password for "Mail".

---

## 3. Add GitHub Secrets & Variables
In your GitHub repository, go to **Settings → Secrets and variables → Actions**:

### Required Secrets
| Name | Value |
|---|---|
| `SERPAPI_KEY` | Your SerpApi API key |
| `SMTP_USER` | Your Gmail address (e.g. `you@gmail.com`) |
| `SMTP_PASSWORD` | Your 16-character Gmail App Password |
| `EMAIL_TO` | Email address to receive alerts (can be same as `SMTP_USER`) |

### Optional Variables (under the **Variables** tab)
| Name | Default | Description |
|---|---|---|
| `TARGET_PRICE` | *(empty)* | Alert whenever a price is `<=` this amount (e.g. `180`) |
| `CURRENCY` | `EUR` | Currency code (`EUR`, `USD`, `TRY`, etc.) |
| `STOPS` | `1` | `1` = Nonstop only, `2` = 1 stop or fewer (self-transfers still filtered out) |
| `MAX_SEARCHES_PER_RUN` | `3` | Searches per run (`0` = check all 70 every run) |
| `ARRIVAL_AIRPORTS` | `IST,SAW` | Comma-separated arrival airports |

---

## 4. Test It Immediately
1. Go to your repo's **Actions** tab → **HEL-IST Google Flights Tracker**.
2. Click **Run workflow**.
3. Set **`always_notify`** to **`true`** for your first test so you receive an email right away even before a price drop.
