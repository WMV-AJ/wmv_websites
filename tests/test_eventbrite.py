import json

import pytest

import eventbrite as eb

DUBAI = eb.CITIES["dubai"]


def make_result(**overrides) -> dict:
    """One Eventbrite search result, a real-world party in central Dubai."""
    rec = {
        "id": "1001",
        "name": "All White Pool Party",
        "summary": "Pool party with DJs",
        "start_date": "2026-11-28", "start_time": "16:00",
        "end_date": "2026-11-28", "end_time": "23:00",
        "timezone": "Asia/Dubai",
        "url": "https://www.eventbrite.com/e/all-white-pool-party-tickets-1001",
        "is_online_event": False, "is_cancelled": None,
        "tags": [{"prefix": "EventbriteFormat", "display_name": "Party or Social Gathering"},
                 {"prefix": "OrganizerTag", "display_name": "ignored"}],
        "image": {"url": "https://img.example/1.jpg"},
        "primary_venue": {"name": " Pool Club ", "address": {
            "address_1": "Jumeirah", "city": "دبي",
            "latitude": "25.2027", "longitude": "55.2413",
            "localized_address_display": "Jumeirah, Dubai"}},
    }
    rec.update(overrides)
    return rec


def make_page(results: list[dict], page_count: int = 3) -> str:
    blob = {"search_data": {"events": {"results": results, "pagination": {"page_count": page_count}}}}
    return f"<html><script>window.__SERVER_DATA__ = {json.dumps(blob)};</script></html>"


def test_should_read_results_and_page_count_from_the_embedded_blob():
    results, pages = eb.extract_search(make_page([make_result()], page_count=15))
    assert (len(results), pages) == (1, 15)


@pytest.mark.parametrize("html", ["", "<html>no data</html>", "window.__SERVER_DATA__ = {broken"])
def test_should_return_nothing_when_the_blob_is_missing_or_broken(html):
    assert eb.extract_search(html) == ([], 0)


def test_should_file_the_event_under_the_searched_city_not_the_organisers_spelling():
    assert eb.normalise(make_result(), DUBAI).city == "Dubai"


def test_should_write_local_wall_clock_start_without_an_offset():
    assert eb.normalise(make_result(), DUBAI).start == "2026-11-28T16:00:00"


def test_should_keep_the_date_alone_when_no_time_is_given():
    assert eb.normalise(make_result(start_time=None), DUBAI).start == "2026-11-28"


def test_should_carry_venue_name_and_coordinates():
    ev = eb.normalise(make_result(), DUBAI)
    assert (ev.venue, ev.venue_lat, ev.venue_lng) == ("Pool Club", 25.2027, 55.2413)


def test_should_keep_only_eventbrite_category_tags():
    assert eb.normalise(make_result(), DUBAI).categories == ["Party or Social Gathering"]


def test_should_drop_online_events():
    assert eb.normalise(make_result(is_online_event=True), DUBAI) is None


def test_should_drop_cancelled_events():
    assert eb.normalise(make_result(is_cancelled=True), DUBAI) is None


def test_should_drop_events_tagged_as_business():
    tags = [{"prefix": "EventbriteCategory", "display_name": "Business & Professional"}]
    assert eb.normalise(make_result(tags=tags), DUBAI) is None


def test_should_drop_events_far_from_the_city():
    abu_dhabi = {"name": "Hall", "address": {"latitude": "24.4539", "longitude": "54.3773"}}
    assert eb.normalise(make_result(primary_venue=abu_dhabi), DUBAI) is None


@pytest.mark.parametrize("address", [{}, {"latitude": "0", "longitude": "0"}, {"latitude": None, "longitude": "55.2"}])
def test_should_drop_events_without_a_usable_coordinate(address):
    assert eb.normalise(make_result(primary_venue={"name": "TBA", "address": address}), DUBAI) is None


@pytest.mark.parametrize("field", ["id", "name"])
def test_should_drop_results_missing_an_id_or_a_name(field):
    rec = make_result(**{field: ""})
    rec.pop("eid", None)
    assert eb.normalise(rec, DUBAI) is None


def test_should_measure_dubai_to_abu_dhabi_as_roughly_120_km():
    assert eb.km_between(25.2048, 55.2708, 24.4539, 54.3773) == pytest.approx(123, abs=8)


def test_should_treat_delhi_gurgaon_aliases_as_known_cities():
    assert eb.CITIES["delhi"] is eb.CITIES["new delhi"] and eb.CITIES["gurugram"] is eb.CITIES["gurgaon"]
