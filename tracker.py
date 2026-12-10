import json
import os
import re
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
    """Return all (arrival_airport_query, outbound_date, return_date) combinations.

    Note: By default ARRIVAL_QUERY is 'IST,SAW', which searches both Istanbul airports
    in a single SerpApi call (35 total combinations for 5 outbound x 7 return lengths).
    """
    start = date.fromisoformat(os.getenv("OUTBOUND_START", "2027-03-14"))
    end = date.fromisoformat(os.getenv("OUTBOUND_END", "2027-03-18"))
    min_days = int(os.getenv("MIN_TRIP_DAYS", "30"))
    max_days = int(os.getenv("MAX_TRIP_DAYS", "36"))
    arrival_query = os.getenv("ARRIVAL_QUERY", "IST,SAW").strip()

    combos: list[tuple[str, str, str]] = []
    current = start
    while current <= end:
        for stay in range(min_days, max_days + 1):
            ret = current + timedelta(days=stay)
            combos.append((arrival_query, current.isoformat(), ret.isoformat()))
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


def parse_baggage_summary(baggage_prices: dict[str, Any] | list[Any] | None) -> tuple[list[str], float | None]:
    """Extract readable baggage lines and an optional checked-bag fee estimate."""
    if not baggage_prices:
        return [], None

    lines: list[str] = []
    if isinstance(baggage_prices, dict):
        for section in ("together", "departing", "returning"):
            items = baggage_prices.get(section)
            if isinstance(items, list):
                for item in items:
                    lines.append(f"{section}: {item}")
    elif isinstance(baggage_prices, list):
        lines.extend(str(x) for x in baggage_prices)

    checked_fee: float | None = None
    for line in lines:
        lower = line.lower()
        if "checked" in lower:
            if "free" in lower or "included" in lower:
                checked_fee = 0.0
                break
            match = re.search(r"(\d+(?:\.\d+)?)", line.rsplit(":", 1)[-1])
            if match:
                checked_fee = float(match.group(1))
                break

    return lines, checked_fee


def format_booking_options(booking_options: list[dict[str, Any]] | None, currency: str) -> list[str]:
    """Summarize fare tiers (e.g. Light vs Saver/Flex with baggage) from booking_options."""
    if not booking_options:
        return []
    tiers: list[str] = []
    seen: set[str] = set()
    for opt in booking_options:
        together = opt.get("together") or {}
        if not together:
            continue
        provider = together.get("book_with", "Airline")
        title = together.get("option_title") or "Standard"
        price = together.get("price")
        exts = together.get("extensions") or []
        bag_exts = [e for e in exts if any(k in e.lower() for k in ("bag", "carry-on", "luggage", "checked"))]
        key = f"{provider}:{title}:{price}"
        if key in seen or price is None:
            continue
        seen.add(key)
        note = f" ({', '.join(bag_exts)})" if bag_exts else ""
        tiers.append(f"{provider} {title}: {price} {currency}{note}")
    return tiers[:5]


def fetch_baggage_details(
    api_key: str,
    departure_id: str,
    arrival_id: str,
    outbound_date: str,
    return_date: str,
    currency: str,
    gl: str,
    stops: str,
    carry_on_bags: str,
    departure_token: str | None,
) -> tuple[list[str], float | None, list[str]]:
    """Follow departure_token -> booking_token to retrieve baggage_prices and fare tiers."""
    if not departure_token:
        return [], None, []

    base_params = {
        "engine": "google_flights",
        "departure_id": departure_id,
        "arrival_id": arrival_id,
        "outbound_date": outbound_date,
        "return_date": return_date,
        "type": "1",
        "stops": stops,
        "currency": currency,
        "gl": gl,
        "carry_on_bags": carry_on_bags,
        "hl": "en",
        "api_key": api_key,
    }

    try:
        ret_resp = requests.get(
            SERPAPI_ENDPOINT,
            params={**base_params, "departure_token": departure_token},
            timeout=30,
        )
        ret_resp.raise_for_status()
        ret_data = ret_resp.json()
        ret_candidates = (ret_data.get("best_flights") or []) + (ret_data.get("other_flights") or [])
        valid_ret = [c for c in ret_candidates if c.get("booking_token") and not has_self_transfer(c)]
        if not valid_ret:
            return [], None, []

        cheapest_ret = min(valid_ret, key=lambda x: x.get("price", float("inf")))
        booking_token = cheapest_ret.get("booking_token")

        book_resp = requests.get(
            SERPAPI_ENDPOINT,
            params={**base_params, "booking_token": booking_token},
            timeout=30,
        )
        book_resp.raise_for_status()
        book_data = book_resp.json()

        booking_options = book_data.get("booking_options") or []
        fare_tiers = format_booking_options(booking_options, currency)

        baggage_prices = book_data.get("baggage_prices")
        if not baggage_prices and booking_options:
            first_opt = booking_options[0]
            baggage_prices = first_opt.get("baggage_prices") or (first_opt.get("together") or {}).get("baggage_prices")

        bag_lines, checked_fee = parse_baggage_summary(baggage_prices)
        return bag_lines, checked_fee, fare_tiers
    except Exception as exc:
        print(f"  WARN baggage lookup failed: {exc}")
        return [], None, []


def fetch_cheapest_flight(
    api_key: str,
    departure_id: str,
    arrival_query: str,
    outbound_date: str,
    return_date: str,
    currency: str,
    gl: str,
    stops: str,
    carry_on_bags: str,
) -> dict[str, Any] | None:
    """Query SerpApi Google Flights and return the cheapest valid itinerary."""
    params = {
        "engine": "google_flights",
        "departure_id": departure_id,
        "arrival_id": arrival_query,
        "outbound_date": outbound_date,
        "return_date": return_date,
        "type": "1",  # Round trip
        "stops": stops,  # 1 = Nonstop only, 2 = 1 stop or fewer
        "currency": currency,
        "gl": gl,
        "carry_on_bags": carry_on_bags,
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
        if price is None or has_self_transfer(item):
            continue
        valid.append(item)

    if not valid:
        return None

    cheapest = min(valid, key=lambda x: x["price"])
    flights = cheapest.get("flights") or []
    airlines = sorted({f.get("airline", "Unknown") for f in flights if f.get("airline")})
    flight_numbers = [f.get("flight_number", "") for f in flights if f.get("flight_number")]
    dep_time = ((flights[0].get("departure_airport") or {}).get("time")) if flights else None
    arr_time = ((flights[-1].get("arrival_airport") or {}).get("time")) if flights else None
    actual_arrival = ((flights[-1].get("arrival_airport") or {}).get("id")) if flights else arrival_query

    google_url = (data.get("search_metadata") or {}).get("google_flights_url") or (
        f"https://www.google.com/travel/flights?hl=en&gl={gl}&curr={currency}"
        f"&q=Flights%20to%20{actual_arrival}%20from%20{departure_id}"
        f"%20on%20{outbound_date}%20through%20{return_date}"
    )

    trip_days = (date.fromisoformat(return_date) - date.fromisoformat(outbound_date)).days

    return {
        "departure_id": departure_id,
        "arrival_id": actual_arrival,
        "arrival_query": arrival_query,
        "outbound_date": outbound_date,
        "return_date": return_date,
        "trip_days": trip_days,
        "price": cheapest["price"],
        "currency": currency,
        "carry_on_bags": int(carry_on_bags),
        "airlines": airlines,
        "flight_numbers": flight_numbers,
        "departure_time": dep_time,
        "arrival_time": arr_time,
        "total_duration_min": cheapest.get("total_duration"),
        "stops_count": max(0, len(flights) - 1),
        "departure_token": cheapest.get("departure_token"),
        "baggage_notes": [],
        "fare_tiers": [],
        "checked_bag_fee_est": None,
        "total_with_checked_bag_est": None,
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
    flight_nums = ", ".join(deal.get("flight_numbers") or [])
    duration = deal.get("total_duration_min")
    dur_str = f"{duration // 60}h {duration % 60}m" if isinstance(duration, int) else "N/A"
    trip_days = deal.get("trip_days") or (
        date.fromisoformat(deal["return_date"]) - date.fromisoformat(deal["outbound_date"])
    ).days

    lines = [
        f"Route: {deal['departure_id']} -> {deal['arrival_id']} (Round trip, Nonstop / 0 self-transfer)",
        f"Best Dates: {deal['outbound_date']} to {deal['return_date']} ({trip_days} days)",
        f"Base Price (with {deal.get('carry_on_bags', 1)} carry-on filter): {deal['price']} {deal['currency']}",
    ]

    if deal.get("total_with_checked_bag_est") is not None:
        lines.append(
            f"Estimated Total w/ Checked Bag: {deal['total_with_checked_bag_est']} {deal['currency']} "
            f"(+{deal['checked_bag_fee_est']} {deal['currency']} checked bag)"
        )
    if deal.get("baggage_notes"):
        lines.append("Baggage Details: " + " | ".join(deal["baggage_notes"]))
    if deal.get("fare_tiers"):
        lines.append("Fare Options: " + " | ".join(deal["fare_tiers"]))

    airline_line = f"Airline: {airlines}" + (f" ({flight_nums})" if flight_nums else "")
    lines.append(airline_line)
    if deal.get("departure_time") and deal.get("arrival_time"):
        lines.append(f"Outbound Times: {deal['departure_time']} -> {deal['arrival_time']} ({dur_str})")
    else:
        lines.append(f"Outbound Duration: {dur_str}")
    lines.append(f"Google Flights Link: {deal['google_flights_url']}")
    return "\n".join(lines) + "\n"


def main() -> None:
    api_key = os.environ["SERPAPI_KEY"]
    departure_id = os.getenv("DEPARTURE_AIRPORT", "HEL")
    currency = os.getenv("CURRENCY", "EUR")
    gl = os.getenv("COUNTRY_CODE", "fi")
    stops = os.getenv("STOPS", "1")  # 1 = Nonstop only (no self-transfer)
    carry_on_bags = os.getenv("CARRY_ON_BAGS", "1")
    fetch_baggage = os.getenv("FETCH_BAGGAGE_DETAILS", "true").lower() == "true"
    target_price_raw = os.getenv("TARGET_PRICE", "").strip()
    target_price = float(target_price_raw) if target_price_raw else None
    max_per_run = int(os.getenv("MAX_SEARCHES_PER_RUN", "5"))
    daily_report = os.getenv("DAILY_REPORT", "true").lower() == "true"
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

    print(
        f"Checking {len(batch)} of {len(matrix)} flexible date pairs "
        f"(gl={gl}, stops={stops}, carry_on_bags={carry_on_bags})..."
    )

    run_deals: list[dict[str, Any]] = []
    for arrival_query, out_date, ret_date in batch:
        try:
            deal = fetch_cheapest_flight(
                api_key=api_key,
                departure_id=departure_id,
                arrival_query=arrival_query,
                outbound_date=out_date,
                return_date=ret_date,
                currency=currency,
                gl=gl,
                stops=stops,
                carry_on_bags=carry_on_bags,
            )
            if deal:
                print(f"  {departure_id}->{deal['arrival_id']} {out_date}..{ret_date}: {deal['price']} {currency}")
                run_deals.append(deal)
                key = f"{out_date}_{ret_date}"
                prev = state["history"].get(key)
                if prev is None or deal["price"] < prev["price"]:
                    state["history"][key] = deal
            else:
                print(f"  {departure_id}->{arrival_query} {out_date}..{ret_date}: no matching flights")
        except Exception as exc:
            print(f"  ERROR {departure_id}->{arrival_query} {out_date}..{ret_date}: {exc}")

    state["cursor"] = next_cursor

    prev_best = state.get("best_overall")
    best_this_run = min(run_deals, key=lambda d: d["price"]) if run_deals else None

    if best_this_run and fetch_baggage:
        bag_notes, checked_fee, fare_tiers = fetch_baggage_details(
            api_key=api_key,
            departure_id=departure_id,
            arrival_id=best_this_run["arrival_id"],
            outbound_date=best_this_run["outbound_date"],
            return_date=best_this_run["return_date"],
            currency=currency,
            gl=gl,
            stops=stops,
            carry_on_bags=carry_on_bags,
            departure_token=best_this_run.get("departure_token"),
        )
        best_this_run["baggage_notes"] = bag_notes
        best_this_run["fare_tiers"] = fare_tiers
        best_this_run["checked_bag_fee_est"] = checked_fee
        if checked_fee is not None:
            best_this_run["total_with_checked_bag_est"] = round(best_this_run["price"] + checked_fee, 2)

    is_new_low = bool(best_this_run and (prev_best is None or best_this_run["price"] < prev_best["price"]))
    hits_target = bool(best_this_run and target_price is not None and best_this_run["price"] <= target_price)

    if is_new_low and best_this_run:
        state["best_overall"] = best_this_run

    for item in list(state.get("history", {}).values()) + ([state["best_overall"]] if state.get("best_overall") else []):
        if isinstance(item, dict):
            item.pop("departure_token", None)

    save_state(state)

    should_send = daily_report or always_notify or is_new_low or hits_target
    if not should_send:
        print("No new low or target-price match; no email sent.")
        return

    sections: list[str] = []
    if is_new_low and best_this_run:
        sections.append("NEW ALL-TIME LOW FOUND TODAY:\n" + format_deal(best_this_run))
    elif hits_target and best_this_run:
        sections.append(f"TARGET PRICE HIT (<= {target_price} {currency}):\n" + format_deal(best_this_run))

    if state.get("best_overall"):
        sections.append("CHEAPEST DATE OVERALL SO FAR:\n" + format_deal(state["best_overall"]))

    if best_this_run and best_this_run != state.get("best_overall"):
        sections.append("CHEAPEST CHECKED TODAY:\n" + format_deal(best_this_run))

    if run_deals:
        today_lines = [
            f"- {d['departure_id']}->{d['arrival_id']} | {d['outbound_date']} to {d['return_date']} ({d['trip_days']}d) | {d['price']} {d['currency']} | {', '.join(d['airlines'])}"
            for d in sorted(run_deals, key=lambda x: x["price"])
        ]
        sections.append("ALL FLEXIBLE DATES CHECKED TODAY:\n" + "\n".join(today_lines))
    else:
        sections.append("No matching nonstop flights were returned in today's batch.")

    sections.append(f"Flexible date coverage: {len(state.get('history', {}))} / {len(matrix)} date pairs checked so far.")

    best_ref = state.get("best_overall") or best_this_run
    if best_ref:
        subject = (
            f"[Daily Flight Report] Best: {best_ref['price']} {currency} "
            f"({best_ref['departure_id']}->{best_ref['arrival_id']} on {best_ref['outbound_date']})"
        )
    else:
        subject = f"[Daily Flight Report] {departure_id}->IST/SAW: No flights found today"

    send_email(subject, "\n\n---\n\n".join(sections))
    print("Daily email report sent.")


if __name__ == "__main__":
    main()
