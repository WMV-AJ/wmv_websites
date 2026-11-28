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
id. The page covers the whole UAE; only the requested city is kept.

The listing card is thin (a price on about one event in eight, no address).
Each kept event's own page carries the same object in full, so it is fetched
once per event for: the lowest ticket price, the street address, the venue's
coordinates (inside its Google Maps link), the end time, the full description
and the gallery. Dates and times are UAE local.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time

from curl_cffi import requests as cr

from schema import Event
from sortmyscene import parse_lineup_from_title

IMPERSONATE = "chrome124"
LISTING = "https://tickets.virginmegastore.me/ae/events"

# What we call the city -> the name written into each event, and the spellings
# the site uses in venue.address.city.
CITIES = {
    "dubai": {"city": "Dubai", "accept": {"dubai"}},
}

_PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
_CARD_START_RE = re.compile(r'\{"id":"')
_MAPS_AT_RE = re.compile(r"@(-?\d{1,2}\.\d+),(-?\d{1,3}\.\d+)")
_MAPS_EMBED_RE = re.compile(r"!1d(\d+(?:\.\d+)?)!2d(-?\d{1,3}\.\d+)!3d(-?\d{1,2}\.\d+)")
EMBED_MAX_SPAN_M = 15000      # wider than this and the map centre is not the venue
_TAGS = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")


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


def extract_detail(html: str, event_id: str) -> dict | None:
    """The full record for `event_id` from its own page, with the long
    description resolved, or None when the page does not carry it."""
    text = payload_text(html)
    decoder = json.JSONDecoder()
    for m in re.finditer(r'\{"id":"' + re.escape(str(event_id)) + '"', text):
        try:
            obj, _ = decoder.raw_decode(text, m.start())
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("model") == "event" and "minPrice" in obj:
            obj["text"] = resolve_text(text, obj.get("text"))
            return obj
    return None


def resolve_text(payload: str, ref) -> str | None:
    """Long text is shipped once and pointed at: "text": "$1b" means the row
    `1b:T<hex byte length>,<html>` elsewhere in the payload."""
    if not isinstance(ref, str) or not ref.startswith("$"):
        return ref if isinstance(ref, str) and ref.strip() else None
    m = re.search(r"(?:^|\n)" + re.escape(ref[1:]) + r":T([0-9a-f]+),", payload)
    if not m:
        return None
    raw = payload[m.end():].encode("utf-8")[: int(m.group(1), 16)]
    return raw.decode("utf-8", errors="ignore") or None


def clean_text(html: str | None) -> str | None:
    if not html:
        return None
    text = _SPACE.sub(" ", _TAGS.sub(" ", html).replace("&nbsp;", " ").replace("&amp;", "&")).strip()
    return text[:2000] or None


def coords_from_maps(link: str | None) -> tuple[float | None, float | None]:
    """Venue coordinates from whatever the organiser pasted as the map.

      place link   .../place/Name/@25.2275621,55.2943735,17z/...
      embed code   <iframe src=".../maps/embed?pb=!1m18!1m12!1m3!1d7225.8!2d55.1458!3d25.1044...">

    An embed gives the map's CENTRE, with !1d the width of the view in metres.
    Zoomed in on a venue the centre is the venue; zoomed out to the whole city
    it is nowhere in particular, so wide views are refused.
    """
    link = link or ""
    lat = lng = None
    m = _MAPS_AT_RE.search(link)
    if m:
        lat, lng = float(m.group(1)), float(m.group(2))
    else:
        m = _MAPS_EMBED_RE.search(link)
        if m and float(m.group(1)) <= EMBED_MAX_SPAN_M:
            lng, lat = float(m.group(2)), float(m.group(3))
    if lat is None or lng is None:
        return None, None
    return (lat, lng) if -90 <= lat <= 90 and -180 <= lng <= 180 and (lat, lng) != (0.0, 0.0) else (None, None)


def _amount_label(price: dict | None) -> str | None:
    """{"AED": {"amount": 300}} -> "AED 300"."""
    if not isinstance(price, dict):
        return None
    for currency, value in price.items():
        amount = value.get("amount") if isinstance(value, dict) else value
        try:
            number = float(amount)
        except (TypeError, ValueError):
            continue
        if number > 0:
            return f"{currency} {int(number) if number.is_integer() else number}"
    return None


def price_label(display: dict | None, min_price: dict | None = None) -> str | None:
    """The price on the card if it shows one, else the event page's lowest
    ticket price ("AED 15 onwards")."""
    shown = _amount_label((display or {}).get("currentPrice"))
    if shown:
        return shown
    lowest = _amount_label(min_price)
    return f"{lowest} onwards" if lowest else None


def _when(schedule: dict) -> tuple[str | None, str | None]:
    """(start, end) as local wall-clock strings. A single night has date+time;
    a run of dates has startDate/endDate instead."""
    date, clock = schedule.get("date"), schedule.get("time")
    if date:
        ends = schedule.get("ends")
        return (f"{date}T{clock}:00" if clock else date), (f"{date}T{ends}:00" if ends else None)
    return schedule.get("startDate") or None, schedule.get("endDate") or None


def normalise(card: dict, cfg: dict, detail: dict | None = None) -> Event | None:
    """One card (plus its event page, when fetched) -> Event, or None when it
    is elsewhere in the UAE or cannot be placed (no venue name)."""
    venue = card.get("venue") or {}
    city = ((venue.get("address") or {}).get("city") or "").strip()
    if city.lower() not in cfg["accept"]:
        return None
    title = (card.get("name") or "").strip()
    venue_name = (venue.get("name") or "").strip()
    eid = str(card.get("id") or "")
    if not title or not venue_name or not eid:
        return None

    detail = detail or {}
    full_address = (detail.get("venue") or {}).get("address") or {}
    lat, lng = coords_from_maps(full_address.get("location"))
    schedule = {**(card.get("schedule") or {}), **{k: v for k, v in (detail.get("schedule") or {}).items() if v}}
    start, end = _when(schedule)
    media = {**(card.get("media") or {}), **{k: v for k, v in (detail.get("media") or {}).items() if v}}
    label = card.get("typeLabel")
    return Event(
        source="virgintickets",
        source_id=eid,
        title=title,
        url=card.get("link") or "",
        city=cfg["city"],
        venue=venue_name,
        venue_lat=lat,
        venue_lng=lng,
        venue_address=(full_address.get("label") or full_address.get("address") or "").strip() or None,
        start=start,
        end=end,
        date_label=schedule.get("label") or start,
        start_time=schedule.get("time") or None,
        end_time=schedule.get("ends") or None,
        price=price_label(card.get("display"), detail.get("minPrice")),
        currency="AED",
        categories=[label] if label and label != "Others" else [],
        lineup=parse_lineup_from_title(title),
        description=clean_text(detail.get("text")) or (card.get("summary") or None),
        image=media.get("image") or media.get("banner") or None,
        # The card, plus the parts of the event page worth keeping. Coordinates
        # are passed explicitly above, so nothing here is guessed from.
        raw={"card": card, "gallery": media.get("gallery") or [], "video": media.get("video"),
             "banner": media.get("banner"), "organizer": (card.get("organizer") or {}).get("name"),
             "address": full_address},
    )


def fetch_detail(session, card: dict) -> dict | None:
    link = card.get("link")
    if not link or card.get("external"):
        return None
    try:
        r = session.get(link, timeout=40)
        return extract_detail(r.text, card.get("id")) if r.status_code == 200 else None
    except Exception:
        return None


def scrape(cfg: dict, enrich: bool = True, delay: float = 0.3) -> list[Event]:
    session = cr.Session(impersonate=IMPERSONATE)
    r = session.get(LISTING, timeout=40)
    if r.status_code != 200:
        print(f"  listing: HTTP {r.status_code}", file=sys.stderr)
        return []
    cards = extract_cards(r.text)
    wanted = [c for c in cards if normalise(c, cfg) is not None]
    print(f"  {len(cards)} events on the page, {len(wanted)} in {cfg['city']}", file=sys.stderr)

    events, enriched = [], 0
    for card in wanted:
        detail = fetch_detail(session, card) if enrich else None
        enriched += 1 if detail else 0
        events.append(normalise(card, cfg, detail))
        if enrich:
            time.sleep(delay)
    if enrich:
        print(f"  {enriched}/{len(wanted)} enriched from their event pages", file=sys.stderr)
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
