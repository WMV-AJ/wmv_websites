import pytest

import jsonld_scraper as j


def make_listing(**overrides) -> dict:
    """An event as a listing page publishes it: thin."""
    e = {
        "@type": "Event", "name": "Christmas Eve Celebration",
        "url": "https://www.highape.com/bangalore/events/christmas-eve",
        "startDate": "2026-12-24", "image": "https://img.example/thumb-500x250.png",
        "location": {"@type": "Place", "name": "Vapour Pub", "address": {"addressLocality": "Bangalore"}},
    }
    e.update(overrides)
    return e


def make_detail(**overrides) -> dict:
    """The same event on its own page: full."""
    e = {
        "@type": "Event", "name": "Christmas Eve Celebration",
        "url": "https://www.highape.com/bangalore/events/christmas-eve",
        "description": "Santa meet-and-greet and plum cake.",
        "startDate": "2026-12-24T20:00:00+05:30", "endDate": "2026-12-25T01:30:00+05:30",
        "image": ["https://img.example/full-1200.png"],
        "location": {"@type": "Place", "name": "Vapour Pub",
                     "address": {"streetAddress": "HAL 2nd Stage, Indiranagar", "addressLocality": "Bangalore",
                                 "addressCountry": "IN"},
                     "geo": {"latitude": 12.96932, "longitude": 77.638909}},
        "offers": {"price": "199", "priceCurrency": "INR"},
        "performer": [{"@type": "Person", "name": "DJ Nuthan"}],
        "organizer": {"@type": "Organization", "name": "Sky High Entertainment"},
    }
    e.update(overrides)
    return e


def merged(listing=None, detail=None):
    ev = j.normalise(listing or make_listing(), "highape", "Bangalore")
    changed = j.merge_detail(ev, detail or make_detail())
    return ev, changed


def test_should_take_the_description_from_the_event_page():
    assert merged()[0].description == "Santa meet-and-greet and plum cake."


def test_should_take_the_clock_time_the_listing_lacked():
    assert merged()[0].start == "2026-12-24T20:00:00+05:30"


def test_should_keep_a_listing_start_that_already_has_a_time():
    listing = make_listing(startDate="2026-12-24T21:00:00+05:30")
    assert merged(listing=listing)[0].start == "2026-12-24T21:00:00+05:30"


def test_should_take_end_price_and_performers():
    ev, _ = merged()
    assert (ev.end, ev.price, ev.currency, ev.lineup) == ("2026-12-25T01:30:00+05:30", "₹199", "INR", ["DJ Nuthan"])


def test_should_take_coordinates_and_the_longer_address():
    ev, _ = merged()
    assert (ev.venue_lat, ev.venue_lng, ev.venue_address) == (
        12.96932, 77.638909, "HAL 2nd Stage, Indiranagar, Bangalore, IN")


def test_should_prefer_the_full_size_image():
    assert merged()[0].image == "https://img.example/full-1200.png"


def test_should_keep_the_event_identity_from_the_listing():
    ev, _ = merged(detail=make_detail(url="https://www.highape.com/other"))
    assert ev.source_id == "https://www.highape.com/bangalore/events/christmas-eve"


def test_should_note_the_organizer_in_the_raw_record():
    assert merged()[0].raw["organizer"] == "Sky High Entertainment"


def test_should_report_no_change_when_the_page_adds_nothing():
    ev, changed = merged(detail={"@type": "Event", "name": "Christmas Eve Celebration"})
    assert (changed, ev.image, ev.start) == (False, "https://img.example/thumb-500x250.png", "2026-12-24")


def test_should_not_overwrite_listing_coordinates():
    listing = make_listing(location={"name": "Vapour Pub", "geo": {"latitude": 12.9, "longitude": 77.6}})
    assert merged(listing=listing)[0].venue_lat == 12.9


@pytest.mark.parametrize("value, expected", [("2026-12-24T20:00:00", True), ("2026-12-24", False), (None, False)])
def test_should_tell_a_timed_start_from_a_bare_date(value, expected):
    assert j._has_clock(value) is expected
