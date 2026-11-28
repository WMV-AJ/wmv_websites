import pytest

import platinumlist as pl

EVENT_PAGE = """
<meta property="og:image" content="https://cdn.platinumlist.net/upload/event/poster-orig.jpg" />
<meta name="description" content="ARTBAT bring Upperground to Dubai Harbour for one night only." />
<div class="event-item__venue-name-text"> Ushuaia Dubai Harbour </div>
<div class="buy-block__date-text">Sat 28 Nov 2026</div>
<span class="buy-block__time-text">Doors:</span><span class="buy-block__time-value">20:00</span>
<div class="location-block__address">34RH+G5 Dubai - United Arab Emirates</div>
<a href="https://www.google.com/maps?q=25.0913664,55.1278987&z=17">Directions</a>
"""


class FakeSession:
    def __init__(self, text, status_code=200):
        self.text, self.status_code = text, status_code

    def get(self, url, timeout=None):
        return self


def enriched(page=EVENT_PAGE, status_code=200) -> dict:
    card = {"id": "108298", "slug": "artbat", "url": "https://dubai.platinumlist.net/event-tickets/108298/artbat",
            "title": "Artbat", "price": "195.00 AED"}
    pl.enrich_detail(FakeSession(page, status_code), card)
    return card


def test_should_take_the_poster_image_from_the_event_page():
    assert enriched()["image"] == "https://cdn.platinumlist.net/upload/event/poster-orig.jpg"


def test_should_take_coordinates_from_the_directions_link():
    card = enriched()
    assert (card["lat"], card["lng"]) == (25.0913664, 55.1278987)


def test_should_take_the_address_and_door_time():
    card = enriched()
    assert (card["address"], card["time"]) == ("34RH+G5 Dubai - United Arab Emirates", "20:00")


def test_should_leave_the_card_untouched_when_the_event_page_fails():
    assert "image" not in enriched(status_code=404)


def test_should_not_invent_fields_the_page_does_not_show():
    card = enriched(page='<div class="event-item__venue-name-text">Hall</div>')
    assert [k for k in ("image", "lat", "address", "time") if k in card] == []


def test_should_carry_image_coordinates_address_and_time_into_the_event():
    ev = pl.normalise(enriched(), "dubai")
    assert (ev.image, ev.venue_lat, ev.venue_lng, ev.venue_address, ev.start, ev.start_time) == (
        "https://cdn.platinumlist.net/upload/event/poster-orig.jpg", 25.0913664, 55.1278987,
        "34RH+G5 Dubai - United Arab Emirates", "2026-11-28T20:00:00", "20:00")


@pytest.mark.parametrize("date, clock, expected", [
    ("2026-11-28", "20:00", "2026-11-28T20:00:00"), ("2026-11-28", None, "2026-11-28"), (None, "20:00", None),
])
def test_should_join_date_and_time_only_when_there_is_a_date(date, clock, expected):
    assert pl._with_time(date, clock) == expected


LISTING = '<a href="https://dubai.platinumlist.net/event-tickets/108298/artbat" title="Artbat at Ushuaia">x</a>'


class FlakySession:
    """Answers with each queued page in turn."""

    def __init__(self, pages):
        self.pages, self.calls = list(pages), 0

    def get(self, url, timeout=None):
        self.calls += 1
        text = self.pages.pop(0)
        return type("R", (), {"status_code": 200 if text is not None else 503, "text": text or ""})()


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(pl.time, "sleep", lambda _s: None)


def test_should_retry_a_first_page_that_comes_back_empty(no_sleep):
    session = FlakySession(["<html></html>", LISTING])
    assert [c["id"] for c in pl._listing_cards(session, "u", retries=2)] == ["108298"]


def test_should_give_up_after_the_allowed_retries(no_sleep):
    session = FlakySession(["", "", ""])
    assert (pl._listing_cards(session, "u", retries=2), session.calls) == ([], 3)


def test_should_not_retry_a_page_that_has_events(no_sleep):
    session = FlakySession([LISTING, LISTING])
    pl._listing_cards(session, "u", retries=2)
    assert session.calls == 1


def test_should_report_a_page_that_cannot_be_fetched(no_sleep):
    assert pl._listing_cards(FlakySession([None]), "u", retries=2) is None
