"""Eventbrite scraper (Dubai, Bangalore, Mumbai, Delhi NCR).

Eventbrite's public search page embeds its whole result set as JSON:

    https://www.eventbrite.com/d/{place}/all-events/?page=N
    window.__SERVER_DATA__ = {... "search_data": {"events": {"results": [...],
                                                  "pagination": {"page_count": 15}}}}

Each result carries the local date and time, the timezone, and the venue with
its coordinates, so no detail page is needed. The city "browse" page
(/d/{place}/events/) looks similar but ignores ?page= and its JSON-LD has no
start time; do not use it.

Two things to know:
  * The venue's own `city` is whatever the organiser typed, in any script
    ("دبي" for Dubai). We file the event under the city we searched for and
    only check that the venue's coordinates are actually near it.
  * Search for a place also returns online events and a few from elsewhere;
    both are dropped, as is anything tagged as a business event (OFF_BRAND).
  * New Delhi, Gurgaon and Noida searches return the same NCR-wide list, so
    one of them is enough.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time

from curl_cffi import requests as cr

from schema import Event

IMPERSONATE = "chrome124"
SEARCH = "https://www.eventbrite.com/d/{place}/all-events/?page={page}"
MAX_PAGES = 30            # 20 a page; a safety stop, not a target
RADIUS_KM = 60            # how far from the centre still counts as the city

# What we call the city -> how Eventbrite names the place, and where it is.
# `city` is the name written into each event; the importer maps it to our slug.
CITIES = {
    "dubai":     {"place": "united-arab-emirates--dubai", "city": "Dubai", "lat": 25.2048, "lng": 55.2708},
    "bengaluru": {"place": "india--bangalore", "city": "Bengaluru", "lat": 12.9716, "lng": 77.5946},
    "mumbai":    {"place": "india--mumbai", "city": "Mumbai", "lat": 19.0760, "lng": 72.8777},
    "new delhi": {"place": "india--new-delhi", "city": "New Delhi", "lat": 28.6139, "lng": 77.2090},
    "gurgaon":   {"place": "india--gurgaon", "city": "Gurgaon", "lat": 28.4595, "lng": 77.0266},
    "noida":     {"place": "india--noida", "city": "Noida", "lat": 28.5355, "lng": 77.3910},
}
CITIES["bangalore"] = CITIES["bengaluru"]
CITIES["delhi"] = CITIES["new delhi"]
CITIES["gurugram"] = CITIES["gurgaon"]

# Most of what Eventbrite lists for these cities is business networking, expos
# and property shows. None of it is a night out, and sending it downstream only
# buys an AI call to reject it. An event tagged with any of these is dropped.
OFF_BRAND = {
    "Business & Professional", "Startups & Small Business", "Real Estate", "Career",
    "Sales & Marketing", "Investment", "Finance", "Government & Politics",
    "Science & Technology", "Medical", "Educators", "Non Profit & NGOs",
    "Environment & Sustainability",
    "Tradeshow, Consumer Show, or Expo", "Conference", "Meeting or Networking Event",
    "Seminar or Talk", "Class, Training, or Workshop",
}

_SERVER_DATA_RE = re.compile(r"window\.__SERVER_DATA__\s*=\s*")
_TAG_PREFIXES = ("EventbriteCategory", "EventbriteSubCategory", "EventbriteFormat")


def extract_search(html: str) -> tuple[list[dict], int]:
    """(results, page_count) from a search page; ([], 0) when the blob is missing."""
    m = _SERVER_DATA_RE.search(html)
    if not m:
        return [], 0
    try:
        data, _ = json.JSONDecoder().raw_decode(html, m.end())
    except json.JSONDecodeError:
        return [], 0
    events = ((data.get("search_data") or {}).get("events") or {})
    pages = (events.get("pagination") or {}).get("page_count") or 0
    return events.get("results") or [], int(pages)


def _float(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f != 0 else None


def km_between(lat1, lng1, lat2, lng2) -> float:
    """Great-circle distance; plenty accurate for "is this in the city"."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2)
    return 6371.0 * 2 * math.asin(math.sqrt(a))


def _iso(date: str | None, clock: str | None) -> str | None:
    """Local wall-clock ISO string. No offset: the importer keeps the date and
    time exactly as written, and these are already in the venue's timezone."""
    if not date:
        return None
    return f"{date}T{clock}:00" if clock else date


def normalise(rec: dict, cfg: dict) -> Event | None:
    """One search result -> Event, or None when it is not a real-world event
    in this city."""
    if rec.get("is_online_event") or rec.get("is_cancelled"):
        return None
    name = (rec.get("name") or "").strip()
    eid = str(rec.get("id") or rec.get("eid") or "")
    if not name or not eid:
        return None

    venue = rec.get("primary_venue") or {}
    addr = venue.get("address") or {}
    lat, lng = _float(addr.get("latitude")), _float(addr.get("longitude"))
    if lat is None or lng is None:
        return None                      # no place, nothing to match it to
    if km_between(lat, lng, cfg["lat"], cfg["lng"]) > RADIUS_KM:
        return None

    tags = [t.get("display_name") for t in (rec.get("tags") or [])
            if isinstance(t, dict) and t.get("prefix") in _TAG_PREFIXES and t.get("display_name")]
    if OFF_BRAND.intersection(tags):
        return None
    image = (rec.get("image") or {}).get("url")
    return Event(
        source="eventbrite",
        source_id=eid,
        title=name,
        url=rec.get("url") or "",
        city=cfg["city"],
        venue=(venue.get("name") or "").strip() or None,
        venue_lat=lat,
        venue_lng=lng,
        venue_address=addr.get("localized_address_display") or addr.get("address_1") or None,
        start=_iso(rec.get("start_date"), rec.get("start_time")),
        end=_iso(rec.get("end_date"), rec.get("end_time")),
        date_label=rec.get("start_date"),
        start_time=rec.get("start_time"),
        end_time=rec.get("end_time"),
        categories=list(dict.fromkeys(tags)),
        description=(rec.get("summary") or None),
        image=image,
        raw=rec,
    )


def scrape(cfg: dict, max_pages: int = MAX_PAGES, delay: float = 1.0) -> list[Event]:
    session = cr.Session(impersonate=IMPERSONATE)
    events, seen = [], set()
    page, page_count = 1, 1
    while page <= min(page_count, max_pages):
        url = SEARCH.format(place=cfg["place"], page=page)
        try:
            r = session.get(url, timeout=40)
        except Exception as e:
            print(f"  page {page}: ERR {e}", file=sys.stderr)
            break
        if r.status_code != 200:
            print(f"  page {page}: HTTP {r.status_code}", file=sys.stderr)
            break
        results, pages = extract_search(r.text)
        page_count = max(page_count, pages)
        new = 0
        for rec in results:
            ev = normalise(rec, cfg)
            if ev is None or ev.source_id in seen:
                continue
            seen.add(ev.source_id)
            events.append(ev)
            new += 1
        print(f"  page {page}/{page_count}: {len(results)} listed, +{new} kept (total {len(events)})",
              file=sys.stderr)
        if not results:
            break
        page += 1
        time.sleep(delay)
    return events


def main():
    from jsonld_scraper import write_out

    ap = argparse.ArgumentParser(description="Scrape Eventbrite's public search for one city.")
    ap.add_argument("--city", default="Dubai", help=f"one of: {', '.join(sorted(CITIES))}")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    cfg = CITIES.get(args.city.strip().lower())
    if not cfg:
        sys.exit(f"Unknown city {args.city!r}. Known: {', '.join(sorted(CITIES))}.")
    out = args.out or f"eventbrite_{args.city.strip().lower().replace(' ', '_')}"
    print(f"[eventbrite] {cfg['city']} :: {cfg['place']}", file=sys.stderr)
    n = write_out(scrape(cfg), out)
    print(f"[eventbrite] {n} events -> {out}.json / .csv", file=sys.stderr)


if __name__ == "__main__":
    main()
