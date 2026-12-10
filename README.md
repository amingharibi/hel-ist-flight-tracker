# HEL → IST / SAW Google Flights Price Tracker

Automated GitHub Actions tracker that monitors **Google Flights** (via SerpApi) every day for round-trip flights from **Helsinki (`HEL`)** to **Istanbul (`IST` & `SAW`)** and emails you a **daily report** with the cheapest dates, flight details, and baggage costs.

## Default Search Rules
- **Outbound**: `2027-03-14` to `2027-03-18` (5 days)
- **Return**: `30` to `36` days after departure (7 durations)
- **Airports**: `IST` and `SAW`
- **Stops**: `1` (**Nonstop only** — zero self-transfer)
- **Baggage**: Searches with `CARRY_ON_BAGS=1` and fetches Google Flights `baggage_prices` (carry-on + checked bag estimate) for the cheapest option each day.
- **Daily Email**: Sends a daily summary (`DAILY_REPORT=true`) listing the all-time cheapest dates so far, today's checked dates, baggage details, and Google Flights links.

---

## 1. Add GitHub Secrets
In your GitHub repository, go to **Settings → Secrets and variables → Actions → Secrets**:

| Name | Value |
|---|---|
| `SERPAPI_KEY` | Your SerpApi API key |
| `SMTP_USER` | Your Gmail address |
| `SMTP_PASSWORD` | Your 16-character Gmail App Password |
| `EMAIL_TO` | Email address to receive daily reports |

### Optional Variables (under **Variables** tab)
| Name | Default | Description |
|---|---|---|
| `DAILY_REPORT` | `true` | Send a daily summary email every run |
| `CARRY_ON_BAGS` | `1` | Carry-on bags included in Google Flights search |
| `FETCH_BAGGAGE_DETAILS` | `true` | Fetch checked-bag fee details for the cheapest flight |
| `TARGET_PRICE` | *(empty)* | Highlight when a price is `<=` this amount (e.g. `180`) |
| `CURRENCY` | `EUR` | Currency code (`EUR`, `USD`, `TRY`, etc.) |
| `STOPS` | `1` | `1` = Nonstop only, `2` = 1 stop or fewer |
| `MAX_SEARCHES_PER_RUN` | `2` | Date-airport pairs checked per daily run (`0` = all 70) |
| `ARRIVAL_AIRPORTS` | `IST,SAW` | Comma-separated arrival airports |

---

## 2. Run Manually Anytime
Go to **Actions → HEL-IST Google Flights Tracker → Run workflow**.
