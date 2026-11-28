"""District (by Zomato, ex-Paytm Insider) scraper.

District's category pages are rendered on the server, so the first page of
events arrives inside the HTML and the browser fires no data call we could
listen for (that is what silently broke the old "intercept while scrolling"
version on 2026-11-17). We ask the discovery API ourselves instead:

  1. Akamai bot cookies (ak_bmsc / bm_sv) gate the data. A real browser loads
     the category page once per category to earn them; the API calls then go
     through that same browser context.
  2. POST https://www.district.in/gw/web/get_discovery_results
     headers: exactly what the site's own web app sends (see _headers). A
              wrong x-app-version or a missing city key returns 200 with no
              rails, not an error.
     body:  {"location":{...}, "entity_data":{"entity_id":<cat>,"entity_type":"events"},
             "request_type":"tab_switch"|"load_more", "postback_params":<from prev resp>}

Events live at EDSResponse.rails[].items[].ItemDetails.EventData.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from datetime import datetime, timezone, timedelta

from playwright.sync_api import sync_playwright

from schema import Event

DISCOVERY = "https://www.district.in/gw/web/get_discovery_results"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
IST = timezone(timedelta(hours=5, minutes=30))

# Location context per city, read off District's own /gw/web/city_details
# answer for that city key. `accept` is the set of EventData.city values that
# count as this city: a category page also lists touring shows elsewhere.
BENGALURU = {
    "city_id": 4, "pcity_id": 4, "city_name": "Bengaluru", "pcity_key": "bengaluru",
    "state_key": "karnataka", "lat": 12.9292, "lng": 77.6380,
    "accept": {"bengaluru", "bangalore"},
}
MUMBAI = {
    "city_id": 20, "pcity_id": 20, "city_name": "Mumbai", "pcity_key": "mumbai",
    "state_key": "maharashtra", "lat": 19.1286, "lng": 72.8775,
    "accept": {"mumbai"},
}
# One page for the whole capital region. Events come back labelled with the
# actual town, so every NCR spelling is accepted.
DELHI = {
    "city_id": 9, "pcity_id": 9, "city_name": "Delhi/NCR", "pcity_key": "delhi-ncr",
    "state_key": "delhi", "lat": 28.6139, "lng": 77.2090,
    "accept": {"delhi/ncr", "delhi ncr", "delhi", "new delhi", "gurugram", "gurgaon",
               "noida", "greater noida", "ghaziabad", "faridabad"},
}
LOCATIONS = {"bengaluru": BENGALURU, "bangalore": BENGALURU, "mumbai": MUMBAI,
             "delhi": DELHI, "new delhi": DELHI, "delhi-ncr": DELHI, "ncr": DELHI}
MAX_PAGES = 60          # 12 events a page; a safety stop, not a target
CATEGORIES = ["music", "nightlife", "comedy", "sports", "performances", "food-and-drink"]
GET_BY_SLUG = "https://www.district.in/gw/consumer/events/v1/event/getBySlug/"


def _extract_lineup(detail_json: dict) -> list[str]:
    """District event detail -> artist names from data.lineupsV2[].artists[].tag_id.name"""
    data = detail_json.get("data", detail_json) or {}
    names = []
    for grp in data.get("lineupsV2", []) or []:
        for a in grp.get("artists", []) or []:
            tag = a.get("tag_id") or {}
            nm = tag.get("name") or a.get("name")
            if nm and nm not in names:
                names.append(nm)
    return names


def _headers(loc, referer):
    return {
        "content-type": "application/json",
        "origin": "https://www.district.in", "referer": referer,
        "x-app-type": "ed_web", "x-app-version": "11.11.1",
        "x-client-id": "district-web", "x-guest-token": "1212",
        "x-city-id": str(loc["city_id"]), "x-city-key": loc["pcity_key"],
        "x-city-name": loc["city_name"],
        "x-pcity-id": str(loc["pcity_id"]), "x-pcity-key": loc["pcity_key"],
        "x-pcity-name": loc["city_name"], "x-pstate-key": loc.get("state_key", ""),
        "x-country-id": "1", "x-place-type": "", "x-place-id": "", "x-subzone-id": "",
        "x-available-tabs": "movies,events,comedy,dining,attr_home,attraction,play,shopping,ipl",
        "x-gps-lat": str(loc["lat"]), "x-gps-lng": str(loc["lng"]),
        "x-user-lat": str(loc["lat"]), "x-user-lng": str(loc["lng"]),
    }


def _location_body(loc):
    return {"city_id": loc["city_id"], "user_lng": loc["lng"], "user_lat": loc["lat"],
            "gps_lat": loc["lat"], "gps_lng": loc["lng"]}


def _city_ok(city, loc, only_city):
    """only_city=None -> the location's own accept set; '' -> keep everything."""
    name = (city or "").strip().lower()
    if only_city is None:
        return name in loc["accept"]
    return not only_city or name == only_city.strip().lower()


def _iter_event_items(resp: dict):
    eds = resp.get("EDSResponse", {}) or {}
    for rail in eds.get("rails", []) or []:
        for item in rail.get("items", []) or []:
            det = item.get("ItemDetails") or {}
            ed = det.get("EventData") if isinstance(det, dict) else None
            if ed and ed.get("name"):
                yield item, ed


def normalise(item: dict, ed: dict) -> Event:
    epoch = ed.get("start_time_epoch")
    end_epoch = ed.get("end_time_epoch")
    start_iso = datetime.fromtimestamp(epoch, IST).isoformat() if epoch else None
    end_iso = datetime.fromtimestamp(end_epoch, IST).isoformat() if end_epoch else None
    slug = ed.get("event_slug", "")
    url = f"https://www.district.in/events/{slug}-buy-tickets" if slug else ""
    date_label, start_time = None, None
    dv2 = ed.get("date_string_v2") or ed.get("date_string")
    if dv2 and "," in dv2:                      # "Sun, 09 Aug, 7:00 PM"
        *date_parts, last = [p.strip() for p in dv2.split(",")]
        if any(x in last for x in ("AM", "PM", ":")):
            start_time = last
            date_label = ", ".join(date_parts)
        else:
            date_label = dv2
    else:
        date_label = dv2
    return Event(
        source="district",
        source_id=ed.get("event_id") or item.get("entity_id") or slug,
        title=ed.get("name", "").strip(),
        url=url,
        city=ed.get("city"),
        venue=ed.get("venue_name"),
        start=start_iso,
        end=end_iso,
        date_label=date_label,
        start_time=start_time,
        price=ed.get("price_string") or item.get("price_string"),
        currency="INR",
        categories=[t for t in (ed.get("tags") or []) if t],
        lineup=[],
        image=ed.get("image"),
        raw={"item": item, "event": ed},
    )


def _discover_pages(ctx, loc, cat, referer):
    """Yield each discovery response for one category, first page then
    load_more until the API says there is nothing left."""
    headers = _headers(loc, referer)
    postback, request_type = None, "tab_switch"
    for _ in range(MAX_PAGES):
        body = {"location": _location_body(loc), "request_type": request_type,
                "entity_data": {"entity_id": cat, "entity_type": "events"}}
        if request_type == "load_more":
            body["postback_params"] = postback
        r = ctx.request.post(DISCOVERY, headers=headers, data=json.dumps(body), timeout=30000)
        if not r.ok:
            print(f"  [{cat}] discovery HTTP {r.status}", file=sys.stderr)
            return
        data = r.json()
        yield data
        eds = data.get("EDSResponse") or {}
        postback, request_type = eds.get("postback_params"), "load_more"
        if not eds.get("has_more") or not postback:
            return
        time.sleep(0.3)


def scrape(categories=CATEGORIES, loc=BENGALURU, only_city=None, headless=True, enrich_lineup=True):
    """A real browser loads each category page (Akamai cookies), then the
    discovery API is paged through that browser's own session."""
    events, seen = [], set()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=headless)
        ctx = browser.new_context(user_agent=UA, locale="en-US",
                                   viewport={"width": 1280, "height": 900})
        page = ctx.new_page()

        for cat in categories:
            before, listed = len(events), 0
            url = f"https://www.district.in/events/{cat}-in-{loc['pcity_key']}-book-tickets"
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
            except Exception as e:
                print(f"  [{cat}] goto failed: {e}", file=sys.stderr)
                continue
            page.wait_for_timeout(3000)               # Akamai sensor
            try:
                for data in _discover_pages(ctx, loc, cat, url):
                    for item, ed in _iter_event_items(data):
                        listed += 1
                        ev = normalise(item, ed)
                        if not ev.source_id or ev.source_id in seen:
                            continue
                        if not _city_ok(ev.city, loc, only_city):
                            continue
                        seen.add(ev.source_id)
                        events.append(ev)
            except Exception as e:
                print(f"  [{cat}] discovery failed: {e}", file=sys.stderr)
            print(f"  [{cat}] +{len(events) - before} events of {listed} listed "
                  f"(total {len(events)})", file=sys.stderr)

        # lineup enrichment: hit getBySlug for each event through the live session
        if enrich_lineup:
            print(f"  enriching lineup for {len(events)} events...", file=sys.stderr)
            dh = _headers(loc, "https://www.district.in/")
            for i, ev in enumerate(events, 1):
                slug = (ev.raw.get("event") or {}).get("event_slug")
                if not slug:
                    continue
                dh["referer"] = f"https://www.district.in/events/{slug}-buy-tickets"
                try:
                    r = ctx.request.get(GET_BY_SLUG + slug, headers=dh, timeout=20000)
                    if r.ok:
                        detail = r.json()
                        ev.lineup = _extract_lineup(detail)
                        data = detail.get("data", detail) or {}
                        desc = data.get("description") or data.get("meta_description")
                        if isinstance(desc, str) and desc.strip():
                            ev.description = re.sub(r"<[^>]+>", " ", desc).strip()[:2000]
                except Exception:
                    pass
                if i % 40 == 0:
                    print(f"    lineup {i}/{len(events)}", file=sys.stderr)
        browser.close()
    return events


def main():
    ap = argparse.ArgumentParser(description="Scrape District (Zomato) events via its discovery API.")
    ap.add_argument("--categories", default=",".join(CATEGORIES),
                    help="comma list: music,nightlife,comedy,sports,performances,food-and-drink")
    ap.add_argument("--city", default="Bengaluru",
                    help=f"which city's event pages to load: {', '.join(sorted(LOCATIONS))}")
    ap.add_argument("--only-city", default=None,
                    help="keep only events whose EventData.city equals this (default: the city's own "
                         "accepted names, e.g. Delhi also takes Gurugram and Noida; '' = keep all)")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    loc = LOCATIONS.get(args.city.lower())
    if not loc:
        sys.exit(f"Unknown city {args.city!r}. Known: {', '.join(sorted(LOCATIONS))}.")
    if args.out is None:
        args.out = f"district_{loc['pcity_key']}"
    cats = [c.strip() for c in args.categories.split(",") if c.strip()]
    only = args.only_city
    # The backend passes the city's own name here; that means "this city", so
    # it gets the full accept set rather than one exact spelling.
    if only is not None and only.strip().lower() in loc["accept"]:
        only = None
    print(f"[district] city={loc['city_name']} cats={cats} only_city={only!r}", file=sys.stderr)
    events = scrape(categories=cats, loc=loc, only_city=only)
    rows = [e.to_dict() for e in events]
    with open(f"{args.out}.json", "w") as f:
        json.dump(rows, f, indent=2, ensure_ascii=False)
    if rows:
        cols = [c for c in rows[0] if c != "raw"]
        with open(f"{args.out}.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                w.writerow({k: ("|".join(v) if isinstance(v, list) else v) for k, v in r.items() if k != "raw"})
    print(f"[district] {len(rows)} events -> {args.out}.json / .csv", file=sys.stderr)


if __name__ == "__main__":
    main()
