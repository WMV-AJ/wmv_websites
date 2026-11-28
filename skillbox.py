"""Skillbox scraper (skillboxes.com) - club gigs, concerts and festivals in India.

The site is an Angular app whose pages are empty without JavaScript. It reads
everything from a JSON API that only accepts POST:

  list    POST /servers/v3/api/event-new/get-event-new
          {"opcode": "search", "type": "fetchAll", "page": N}
          -> {"items": [6 per page], "next": true|false}
  detail  POST /servers/v3/api/event-new/event-details
          {"slug": "<event slug>"}
          -> {"data": {...}}

The list covers all of India and names the city but NOT the venue, so it is
used to find this city's events and the detail call is made once for each of
them to get the venue, its coordinates and the exact start and end.

Times in the detail (`starttime_ldjson`) are already India local time.
"""
from __future__ import annotations

import argparse
import re
import sys
import time

from curl_cffi import requests as cr

from schema import Event
from sortmyscene import parse_lineup_from_title

IMPERSONATE = "chrome124"
SITE = "https://www.skillboxes.com"
API = f"{SITE}/servers/v3/api/event-new"
MAX_PAGES = 200           # 6 a page; a safety stop, not a target

# What we call the city -> the name written into each event, and every
# spelling Skillbox uses for it in `city_name`.
CITIES = {
    "bengaluru": {"city": "Bengaluru", "accept": {"bengaluru", "bangalore", "bangalore city"}},
    "mumbai":    {"city": "Mumbai", "accept": {"mumbai"}},
    "delhi":     {"city": "New Delhi", "accept": {"new delhi", "delhi", "delhi ncr", "gurugram", "gurgaon",
                                                  "noida", "greater noida", "ghaziabad", "faridabad"}},
}
CITIES["bangalore"] = CITIES["bengaluru"]
CITIES["new delhi"] = CITIES["delhi"]

_TAGS = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")


def _headers(referer: str) -> dict:
    return {"content-type": "application/json", "accept": "application/json",
            "origin": SITE, "referer": referer}


def _float(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f != 0 else None


def in_city(item: dict, cfg: dict) -> bool:
    return (item.get("city_name") or "").strip().lower() in cfg["accept"]


def clean_text(html: str | None) -> str | None:
    """Event blurbs arrive as HTML; keep the words."""
    if not html:
        return None
    text = _SPACE.sub(" ", _TAGS.sub(" ", html).replace("&nbsp;", " ").replace("&amp;", "&")).strip()
    return text[:2000] or None


def price_label(lo, hi) -> str | None:
    """'₹1999 onwards' / '₹500' / 'Free'; None when the site gives no price."""
    lo, hi = _float(lo), _float(hi)
    if lo is None and hi is None:
        return None
    low = lo if lo is not None else hi
    label = f"₹{int(low) if float(low).is_integer() else low}"
    return f"{label} onwards" if hi is not None and lo is not None and hi > lo else label


def normalise(item: dict, detail: dict, cfg: dict) -> Event | None:
    """A list item plus its detail -> Event, or None when it cannot be placed
    (no venue) or is not a public in-person event."""
    title = (detail.get("event_display_name") or item.get("event_display_name")
             or item.get("event_name") or "").strip()
    slug = detail.get("slug") or detail.get("event_slug") or item.get("slug")
    venue = (detail.get("venue_name") or "").strip()
    if not title or not slug or not venue:
        return None
    if detail.get("is_private") or detail.get("past_event") or item.get("is_streams"):
        return None

    start = detail.get("starttime_ldjson") or None
    images = item.get("image_path") or []
    image = images[0].get("name") if images and isinstance(images[0], dict) else None
    artists = [a.get("name") if isinstance(a, dict) else a for a in (item.get("artists") or [])]
    category = item.get("category") or detail.get("category_name")
    return Event(
        source="skillbox",
        source_id=str(item.get("EventId") or detail.get("EventId") or slug),
        title=title,
        url=f"{SITE}/events/{slug}",
        city=cfg["city"],
        venue=venue,
        venue_lat=_float(detail.get("venue_latitude") or detail.get("latitude")),
        venue_lng=_float(detail.get("venue_longitude") or detail.get("longitude")),
        venue_address=(detail.get("venue_address") or "").strip() or None,
        start=start,
        end=detail.get("endtime_ldjson") or None,
        date_label=item.get("event_date") or (start[:10] if start else None),
        start_time=item.get("event_time") or None,
        end_time=detail.get("event_end_time") or None,
        price=price_label(item.get("min_price"), item.get("max_price")),
        currency="INR",
        categories=[category] if category else [],
        # Structured artists when the site fills them (it rarely does), else
        # the same title parse the other sources fall back on.
        lineup=[a for a in artists if isinstance(a, str) and a.strip()] or parse_lineup_from_title(title),
        description=clean_text(detail.get("event_description")),
        image=image,
        raw={"item": item, "detail": {k: detail.get(k) for k in (
            "venue_id", "venue_name", "venue_address", "venue_latitude", "venue_longitude",
            "starttime_ldjson", "endtime_ldjson", "city_name", "category_name", "min_price", "max_price")}},
    )


def list_items(session, delay: float = 0.4):
    """Yield every event in the all-India list, page by page."""
    seen = set()
    for page in range(1, MAX_PAGES + 1):
        r = session.post(f"{API}/get-event-new", headers=_headers(f"{SITE}/events"),
                         json={"opcode": "search", "type": "fetchAll", "page": page}, timeout=40)
        if r.status_code != 200:
            print(f"  list page {page}: HTTP {r.status_code}", file=sys.stderr)
            return
        data = r.json()
        items = data.get("items") or []
        fresh = [i for i in items if i.get("EventId") not in seen]
        seen.update(i.get("EventId") for i in fresh)
        yield from fresh
        # The list repeats its last page instead of ending on some filters, so
        # a page with nothing new also stops the walk.
        if not data.get("next") or not fresh:
            return
        time.sleep(delay)


def fetch_detail(session, slug: str) -> dict | None:
    try:
        r = session.post(f"{API}/event-details", headers=_headers(f"{SITE}/events/{slug}"),
                         json={"slug": slug}, timeout=40)
        if r.status_code != 200:
            return None
        body = r.json()
        return body.get("data") if body.get("success") else None
    except Exception:
        return None


def scrape(cfg: dict, delay: float = 0.4) -> list[Event]:
    session = cr.Session(impersonate=IMPERSONATE)
    listed, wanted = 0, []
    for item in list_items(session, delay):
        listed += 1
        if in_city(item, cfg):
            wanted.append(item)
    print(f"  {listed} events listed across India, {len(wanted)} in {cfg['city']}", file=sys.stderr)

    events, no_venue = [], 0
    for i, item in enumerate(wanted, 1):
        detail = fetch_detail(session, item.get("slug") or "")
        ev = normalise(item, detail, cfg) if detail else None
        if ev is None:
            no_venue += 1
        else:
            events.append(ev)
        if i % 25 == 0:
            print(f"    detail {i}/{len(wanted)}", file=sys.stderr)
        time.sleep(delay)
    if no_venue:
        print(f"  {no_venue} dropped: no venue, private, or detail unavailable", file=sys.stderr)
    return events


def main():
    from jsonld_scraper import write_out

    ap = argparse.ArgumentParser(description="Scrape Skillbox events for one city.")
    ap.add_argument("--city", default="Bengaluru", help=f"one of: {', '.join(sorted(CITIES))}")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    cfg = CITIES.get(args.city.strip().lower())
    if not cfg:
        sys.exit(f"Unknown city {args.city!r}. Known: {', '.join(sorted(CITIES))}.")
    out = args.out or f"skillbox_{args.city.strip().lower().replace(' ', '_')}"
    print(f"[skillbox] {cfg['city']}", file=sys.stderr)
    n = write_out(scrape(cfg), out)
    print(f"[skillbox] {n} events -> {out}.json / .csv", file=sys.stderr)


if __name__ == "__main__":
    main()
