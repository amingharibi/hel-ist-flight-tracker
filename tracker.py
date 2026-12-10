import json
import os
import smtplib
from datetime import date, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import requests

SERPAPI_ENDPOINT = "https://serpapi.com/search.json"
STATE_FILE = Path(os.getenv("STATE_FILE", "state.json"))


def parse_csv_env(name: str, default: str) -> list[str]:
    raw = os.getenv(name, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


def build_search_matrix() -> list[tuple[str, str, str]]:
    """Return all (arrival_airport, outbound_date, return_date) combinations."""
    start = date.fromisoformat(os.getenv("OUTBOUND_START", "2027-03-14"))
    end = date.fromisoformat(os.getenv("OUTBOUND_END", "2027-03-18"))
    min_days = int(os.getenv("MIN_TRIP_DAYS", "30"))
    max_days = int(os.getenv("MAX_TRIP_DAYS", "36"))
    arrivals = parse_csv_env("ARRIVAL_AIRPORTS", "IST,SAW")

    combos: list[tuple[str, str, str]] = []
    current = start
    while current <= end:
        for stay in range(min_days, max_days + 1):
            ret = current + timedelta(days=stay)
            for airport in arrivals:
                combos.append((airport, current.isoformat(), ret.isoformat()))
        current += timedelta(days=1)
    return combos


def load_state() -> dict[str, Any]:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {"cursor": 0, "best_overall": None, "history": {}}


def save_state(state: dict[str, Any]) -> None:
    STATE_FILE.write_text(
        json.dumps(state, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def has_self_transfer(itinerary: dict[str, Any]) -> bool:
    """Reject itineraries flagged with self-transfer or separate tickets."""
    blob = json.dumps(itinerary).lower()
    return "self-transfer" in blob or "self transfer" in blob or "separate tickets" in blob


def fetch_cheapest_flight(
    api_key: str,
    departure_id: str,
    arrival_id: str,
    outbound_date: str,
    return_date: str,
    currency: str,
    stops: str,
) -> dict[str, Any] | None:
    """Query SerpApi Google Flights and return the cheapest valid itinerary."""
    params = {
        "engine": "google_flights",
        "departure_id": departure_id,
        "arrival_id": arrival_id,
        "outbound_date": outbound_date,
        "return_date": return_date,
        "type": "1",  # Round trip
        "stops": stops,  # 1 = Nonstop only, 2 = 1 stop or fewer
        "currency": currency,
        "hl": "en",
        "api_key": api_key,
    }
    resp = requests.get(SERPAPI_ENDPOINT, params=params, timeout=30)
    resp.raise_for_status()
    data = resp.json()

    if "error" in data:
        raise RuntimeError(f"SerpApi error: {data['error']}")

    candidates = (data.get("best_flights") or []) + (data.get("other_flights") or [])
    valid: list[dict[str, Any]] = []
    for item in candidates:
        price = item.get("price")
        if price is None:
            continue
        if has_self_transfer(item):
            continue
        valid.append(item)

    if not valid:
        return None

    cheapest = min(valid, key=lambda x: x["price"])
    flights = cheapest.get("flights") or []
    airlines = sorted({f.get("airline", "Unknown") for f in flights if f.get("airline")})
    google_url = (data.get("search_metadata") or {}).get("google_flights_url") or (
        f"https://www.google.com/travel/flights?q=Flights%20to%20{arrival_id}%20from%20{departure_id}"
        f"%20on%20{outbound_date}%20through%20{return_date}"
    )

    return {
        "departure_id": departure_id,
        "arrival_id": arrival_id,
        "outbound_date": outbound_date,
        "return_date": return_date,
        "price": cheapest["price"],
        "currency": currency,
        "airlines": airlines,
        "total_duration_min": cheapest.get("total_duration"),
        "stops_count": max(0, len(flights) - 1),
        "google_flights_url": google_url,
    }


def send_email(subject: str, body_text: str) -> None:
    smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com")
    smtp_port = int(os.getenv("SMTP_PORT", "465"))
    smtp_user = os.environ["SMTP_USER"]
    smtp_password = os.environ["SMTP_PASSWORD"]
    email_to = os.getenv("EMAIL_TO", smtp_user)

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = smtp_user
    msg["To"] = email_to
    msg.set_content(body_text)

    with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=30) as server:
        server.login(smtp_user, smtp_password)
        server.send_message(msg)


def format_deal(deal: dict[str, Any]) -> str:
    airlines = ", ".join(deal.get("airlines") or ["Unknown"])
    duration = deal.get("total_duration_min")
    dur_str = f"{duration // 60}h {duration % 60}m" if isinstance(duration, int) else "N/A"
    return (
        f"Route: {deal['departure_id']} -> {deal['arrival_id']} (Round trip)\n"
        f"Dates: {deal['outbound_date']} to {deal['return_date']}\n"
        f"Price: {deal['price']} {deal['currency']}\n"
        f"Airlines: {airlines}\n"
        f"Outbound duration: {dur_str}\n"
        f"Book / View: {deal['google_flights_url']}\n"
    )


def main() -> None:
    api_key = os.environ["SERPAPI_KEY"]
    departure_id = os.getenv("DEPARTURE_AIRPORT", "HEL")
    currency = os.getenv("CURRENCY", "EUR")
    stops = os.getenv("STOPS", "1")  # 1 = Nonstop only (no self-transfer)
    target_price_raw = os.getenv("TARGET_PRICE", "").strip()
    target_price = float(target_price_raw) if target_price_raw else None
    max_per_run = int(os.getenv("MAX_SEARCHES_PER_RUN", "6"))
    always_notify = os.getenv("ALWAYS_NOTIFY", "false").lower() == "true"

    matrix = build_search_matrix()
    state = load_state()
    cursor = int(state.get("cursor", 0)) % len(matrix)

    if max_per_run <= 0 or max_per_run >= len(matrix):
        batch = matrix
        next_cursor = 0
    else:
        batch = [matrix[(cursor + i) % len(matrix)] for i in range(max_per_run)]
        next_cursor = (cursor + max_per_run) % len(matrix)

    print(f"Checking {len(batch)} of {len(matrix)} combinations (stops={stops}, currency={currency})...")

    run_deals: list[dict[str, Any]] = []
    for arrival_id, out_date, ret_date in batch:
        try:
            deal = fetch_cheapest_flight(
                api_key=api_key,
                departure_id=departure_id,
                arrival_id=arrival_id,
                outbound_date=out_date,
                return_date=ret_date,
                currency=currency,
                stops=stops,
            )
            if deal:
                print(f"  {departure_id}->{arrival_id} {out_date}..{ret_date}: {deal['price']} {currency}")
                run_deals.append(deal)
                key = f"{arrival_id}_{out_date}_{ret_date}"
                prev = state["history"].get(key)
                if prev is None or deal["price"] < prev["price"]:
                    state["history"][key] = deal
            else:
                print(f"  {departure_id}->{arrival_id} {out_date}..{ret_date}: no matching flights")
        except Exception as exc:
            print(f"  ERROR {departure_id}->{arrival_id} {out_date}..{ret_date}: {exc}")

    state["cursor"] = next_cursor

    prev_best = state.get("best_overall")
    best_this_run = min(run_deals, key=lambda d: d["price"]) if run_deals else None

    alerts: list[str] = []
    if best_this_run:
        is_new_low = prev_best is None or best_this_run["price"] < prev_best["price"]
        hits_target = target_price is not None and best_this_run["price"] <= target_price

        if is_new_low:
            state["best_overall"] = best_this_run
            alerts.append("NEW ALL-TIME LOW FOUND:\n" + format_deal(best_this_run))
        elif hits_target:
            alerts.append(
                f"TARGET PRICE HIT (<= {target_price} {currency}):\n" + format_deal(best_this_run)
            )
        elif always_notify:
            alerts.append("CHEAPEST THIS RUN:\n" + format_deal(best_this_run))

    save_state(state)

    if alerts:
        subject = (
            f"[Flight Alert] {departure_id}->IST/SAW: "
            f"{best_this_run['price']} {currency} ({best_this_run['outbound_date']})"
        )
        body = "\n---\n".join(alerts)
        if state.get("best_overall") and best_this_run != state["best_overall"]:
            body += "\n---\nALL-TIME BEST SO FAR:\n" + format_deal(state["best_overall"])
        send_email(subject, body)
        print("Email alert sent.")
    else:
        print("No new low or target-price match; no email sent.")


if __name__ == "__main__":
    main()
