import pytest

import ticketmaster as tm


def make_event(**overrides) -> dict:
    """One Ticketmaster UAE city-API event, a Saturday club night in Dubai."""
    rec = {
        "title": "Skyline Saturdays", "id": "1830573512",
        "dates": {"startDate": "2026-11-28T18:00:00Z"},
        "timeZone": "Asia/Dubai",
        "url": "https://www.ticketmaster.ae/event/skyline-saturdays-tickets/1830573512",
        "venue": {"name": "The Penthouse", "city": "Dubai", "latitude": 25.10369,
                  "longitude": 55.14769, "addressLineOne": "Palm Jumeirah"},
        "cancelled": False, "virtual": False, "tba": False,
        "artists": [{"name": "RAFAEL"}, {"name": " "}],
        "majorCategory": {"id": "KZFzniwnSyZfZ7v7nJ", "major": True},
    }
    rec.update(overrides)
    return rec


def test_should_convert_the_utc_start_to_venue_local_time():
    assert tm.normalise(make_event()).start == "2026-11-28T22:00:00+04:00"


def test_should_move_a_late_utc_start_onto_the_next_local_day():
    ev = tm.normalise(make_event(dates={"startDate": "2026-11-28T21:30:00Z"}))
    assert ev.date_label == "2026-11-29"


def test_should_expose_the_local_clock_time():
    assert tm.normalise(make_event()).start_time == "22:00"


def test_should_leave_the_date_empty_when_it_is_to_be_announced():
    assert tm.normalise(make_event(tba=True)).start is None


@pytest.mark.parametrize("flag", ["cancelled", "virtual"])
def test_should_drop_cancelled_and_virtual_events(flag):
    assert tm.normalise(make_event(**{flag: True})) is None


def test_should_drop_events_without_a_title():
    assert tm.normalise(make_event(title=" ")) is None


def test_should_name_the_category_from_its_id():
    assert tm.normalise(make_event()).categories == ["Music"]


def test_should_leave_categories_empty_for_an_unknown_id():
    assert tm.normalise(make_event(majorCategory={"id": "unknown"})).categories == []


def test_should_keep_only_named_artists_in_the_lineup():
    assert tm.normalise(make_event()).lineup == ["RAFAEL"]


def test_should_carry_venue_city_and_coordinates():
    ev = tm.normalise(make_event())
    assert (ev.city, ev.venue_lat, ev.venue_lng) == ("Dubai", 25.10369, 55.14769)


@pytest.mark.parametrize("utc", [None, "", "not-a-date"])
def test_should_return_no_time_for_a_missing_or_malformed_start(utc):
    assert tm.local_iso(utc, "Asia/Dubai") is None


def test_should_fall_back_to_utc_for_an_unknown_timezone():
    assert tm.local_iso("2026-11-28T18:00:00Z", "Mars/Olympus") == "2026-11-28T18:00:00+00:00"
