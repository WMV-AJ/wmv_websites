"""Ticketmaster UAE scraper (ticketmaster.ae).

The city page (/discover/dubai) fills itself from a public JSON endpoint:

    GET https://www.ticketmaster.ae/api/search/events/city
        ?cities=Dubai&countryCodes=AE&page=N&stateCodes=
    -> {"total": 47, "events": [20 per page]}

Each event has the venue with coordinates and a start time in UTC plus the
venue's timezone. We convert to local time before writing: the importer keeps
the date exactly as written, and a 1 AM club night stamped in UTC would land
on the previous day.
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from curl_cffi import requests as cr

from schema import Event

IMPERSONATE = "chrome124"
BASE = "https://www.ticketmaster.ae"
API = f"{BASE}/api/search/events/city"
MAX_PAGES = 25            # 20 a page; a safety stop, not a target

# What we call the city -> the names the API takes.
CITIES = {
    "dubai": {"cities": "Dubai", "country": "AE", "page_url": f"{BASE}/discover/dubai"},
}


# majorCategory arrives as an id, not a name.
CATEGORY_NAMES = {
    "KZFzniwnSyZfZ7v7nJ": "Music",
    "KZFzniwnSyZfZ7v7nE": "Sports",
    "KZFzniwnSyZfZ7v7na": "Arts & Theatre",
    "KZFzniwnSyZfZ7v7n1": "Family",
    "family": "Family",
}


def _float(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f != 0 else None


def local_iso(utc: str | None, tz: str | None) -> str | None:
    """'2026-12-20T11:00:00Z' + 'Asia/Dubai' -> '2026-12-20T15:00:00+04:00'."""
    if not utc:
        return None
    try:
        dt = datetime.fromisoformat(utc.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    try:
        return dt.astimezone(ZoneInfo(tz or "UTC")).isoformat()
    except Exception:
        return dt.isoformat()


def normalise(rec: dict) -> Event | None:
    if rec.get("cancelled") or rec.get("virtual"):
        return None
    title = (rec.get("title") or "").strip()
    eid = str(rec.get("id") or rec.get("discoveryId") or "")
    if not title or not eid:
        return None

    venue = rec.get("venue") or {}
    dates = rec.get("dates") or {}
    # A date still "to be announced" carries a placeholder start; leave it out
    # rather than publish a made-up night.
    start = None if rec.get("tba") else local_iso(dates.get("startDate"), rec.get("timeZone"))
    category = CATEGORY_NAMES.get((rec.get("majorCategory") or {}).get("id"))
    lineup = [a.get("name") if isinstance(a, dict) else a for a in (rec.get("artists") or [])]
    return Event(
        source="ticketmaster",
        source_id=eid,
        title=title,
        url=rec.get("url") or "",
        city=venue.get("city"),
        venue=(venue.get("name") or "").strip() or None,
        venue_lat=_float(venue.get("latitude")),
        venue_lng=_float(venue.get("longitude")),
        venue_address=venue.get("addressLineOne") or None,
        start=start,
        date_label=start[:10] if start else None,
        start_time=start[11:16] if start and len(start) > 15 else None,
        currency="AED",
        categories=[category] if category else [],
        lineup=[a for a in lineup if isinstance(a, str) and a.strip()],
        image=venue.get("imageUrl") or None,
        raw=rec,
    )


def scrape(cfg: dict, delay: float = 0.8) -> list[Event]:
    session = cr.Session(impersonate=IMPERSONATE)
    headers = {"accept": "application/json, text/plain, */*", "referer": cfg["page_url"]}
    events, seen, total = [], set(), None
    for page in range(MAX_PAGES):
        params = {"cities": cfg["cities"], "countryCodes": cfg["country"], "page": page, "stateCodes": ""}
        try:
            r = session.get(API, params=params, headers=headers, timeout=30)
        except Exception as e:
            print(f"  page {page}: ERR {e}", file=sys.stderr)
            break
        if r.status_code != 200:
            print(f"  page {page}: HTTP {r.status_code}", file=sys.stderr)
            break
        data = r.json()
        total = data.get("total", total)
        listed = data.get("events") or []
        new = 0
        for rec in listed:
            ev = normalise(rec)
            if ev is None or ev.source_id in seen:
                continue
            seen.add(ev.source_id)
            events.append(ev)
            new += 1
        print(f"  page {page}: {len(listed)} listed, +{new} kept (total {len(events)} of {total})",
              file=sys.stderr)
        if not listed or (total is not None and (page + 1) * 20 >= total):
            break
        time.sleep(delay)
    return events


def main():
    from jsonld_scraper import write_out

    ap = argparse.ArgumentParser(description="Scrape Ticketmaster UAE's city events.")
    ap.add_argument("--city", default="Dubai", help=f"one of: {', '.join(sorted(CITIES))}")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    cfg = CITIES.get(args.city.strip().lower())
    if not cfg:
        sys.exit(f"Unknown city {args.city!r}. Known: {', '.join(sorted(CITIES))}.")
    out = args.out or f"ticketmaster_{args.city.strip().lower()}"
    print(f"[ticketmaster] {cfg['cities']}", file=sys.stderr)
    n = write_out(scrape(cfg), out)
    print(f"[ticketmaster] {n} events -> {out}.json / .csv", file=sys.stderr)


if __name__ == "__main__":
    main()
