"""Virgin Megastore Tickets scraper (tickets.virginmegastore.me) - UAE.

The events page is a Next.js app-router page. It has no JSON-LD and no data
API we may call (robots.txt disallows /api/), but the whole listing is shipped
inside the HTML as the page's own render payload:

    self.__next_f.push([1, "<escaped chunk of the payload>"])

Joined together, those chunks contain one JSON object per event card:

    {"id": "36270", "model": "event", "name": ..., "link": ...,
     "schedule": {"date": "2027-02-06", "time": "08:00"},
     "venue": {"name": "Zabeel Park", "address": {"city": "Dubai "}},
     "display": {"currentPrice": ...}}

The same event appears in several page sections, so cards are de-duplicated by
id. The page covers the whole UAE; only the requested city is kept. There are
no coordinates here, so these events are placed by venue name downstream.
Dates and times are UAE local.
"""
from __future__ import annotations

import argparse
import json
import re
import sys

from curl_cffi import requests as cr

from schema import Event

IMPERSONATE = "chrome124"
LISTING = "https://tickets.virginmegastore.me/ae/events"

# What we call the city -> the name written into each event, and the spellings
# the site uses in venue.address.city.
CITIES = {
    "dubai": {"city": "Dubai", "accept": {"dubai"}},
}

_PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
_CARD_START_RE = re.compile(r'\{"id":"')


def payload_text(html: str) -> str:
    """The page's render payload, un-escaped and joined in order."""
    parts = []
    for m in _PUSH_RE.finditer(html):
        try:
            parts.append(json.loads(m.group(1)))
        except json.JSONDecodeError:
            continue
    return "".join(parts)


def extract_cards(html: str) -> list[dict]:
    """Every event card in the page, one per event id, in page order."""
    text = payload_text(html)
    decoder = json.JSONDecoder()
    cards, seen = [], set()
    for m in _CARD_START_RE.finditer(text):
        try:
            obj, _ = decoder.raw_decode(text, m.start())
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict) or obj.get("model") != "event" or "schedule" not in obj:
            continue
        if obj.get("id") in seen:
            continue
        seen.add(obj.get("id"))
        cards.append(obj)
    return cards


def price_label(display: dict | None) -> str | None:
    """display.currentPrice is {"AED": {"amount": 300}}; -> "AED 300"."""
    current = (display or {}).get("currentPrice")
    if not isinstance(current, dict):
        return None
    for currency, value in current.items():
        amount = value.get("amount") if isinstance(value, dict) else value
        try:
            number = float(amount)
        except (TypeError, ValueError):
            continue
        if number > 0:
            return f"{currency} {int(number) if number.is_integer() else number}"
    return None


def normalise(card: dict, cfg: dict) -> Event | None:
    """One card -> Event, or None when it is elsewhere in the UAE or cannot be
    placed (no venue name)."""
    venue = card.get("venue") or {}
    city = ((venue.get("address") or {}).get("city") or "").strip()
    if city.lower() not in cfg["accept"]:
        return None
    title = (card.get("name") or "").strip()
    venue_name = (venue.get("name") or "").strip()
    eid = str(card.get("id") or "")
    if not title or not venue_name or not eid:
        return None

    schedule = card.get("schedule") or {}
    date, clock = schedule.get("date"), schedule.get("time")
    start = (f"{date}T{clock}:00" if clock else date) if date else None
    media = card.get("media") or {}
    label = card.get("typeLabel")
    return Event(
        source="virgintickets",
        source_id=eid,
        title=title,
        url=card.get("link") or "",
        city=cfg["city"],
        venue=venue_name,
        start=start,
        date_label=schedule.get("label") or date,
        start_time=clock or None,
        price=price_label(card.get("display")),
        currency="AED",
        categories=[label] if label and label != "Others" else [],
        description=(card.get("summary") or None),
        image=media.get("image") or media.get("banner") or None,
        raw=card,
    )


def scrape(cfg: dict) -> list[Event]:
    session = cr.Session(impersonate=IMPERSONATE)
    r = session.get(LISTING, timeout=40)
    if r.status_code != 200:
        print(f"  listing: HTTP {r.status_code}", file=sys.stderr)
        return []
    cards = extract_cards(r.text)
    events = [ev for ev in (normalise(c, cfg) for c in cards) if ev is not None]
    print(f"  {len(cards)} events on the page, {len(events)} in {cfg['city']}", file=sys.stderr)
    return events


def main():
    from jsonld_scraper import write_out

    ap = argparse.ArgumentParser(description="Scrape Virgin Megastore Tickets (UAE) for one city.")
    ap.add_argument("--city", default="Dubai", help=f"one of: {', '.join(sorted(CITIES))}")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    cfg = CITIES.get(args.city.strip().lower())
    if not cfg:
        sys.exit(f"Unknown city {args.city!r}. Known: {', '.join(sorted(CITIES))}.")
    out = args.out or f"virgintickets_{args.city.strip().lower()}"
    print(f"[virgintickets] {cfg['city']}", file=sys.stderr)
    n = write_out(scrape(cfg), out)
    print(f"[virgintickets] {n} events -> {out}.json / .csv", file=sys.stderr)


if __name__ == "__main__":
    main()
