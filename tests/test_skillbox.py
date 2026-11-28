import pytest

import skillbox as sb

MUMBAI = sb.CITIES["mumbai"]


def make_item(**overrides) -> dict:
    """One row of Skillbox's all-India list. It names the city, not the venue."""
    item = {
        "EventId": 43001, "event_name": "Yanamaste", "event_display_name": "Yanamaste | antiSOCIAL Mumbai",
        "city_name": "Mumbai", "slug": "yanamaste-antisocial-mumbai-sbhgaopu",
        "event_date": "13 Dec 2026 - 13 Dec 2026", "event_time": "07:00 PM",
        "min_price": 1999, "max_price": 2799, "category": "Club Gigs - Music",
        "artists": [{"name": "Yanamaste"}], "is_streams": 0,
        "image_path": [{"name": "https://img.example/cover.webp", "type": "image"}],
        "venue_name": "",
    }
    item.update(overrides)
    return item


def make_detail(**overrides) -> dict:
    """The detail call for the same event: this is where the venue lives."""
    detail = {
        "slug": "yanamaste-antisocial-mumbai-sbhgaopu",
        "event_display_name": "Yanamaste | antiSOCIAL Mumbai",
        "venue_name": "antiSOCIAL Lower Parel",
        "venue_address": "Mathuradas Mill Compound, Lower Parel, Mumbai 400013",
        "venue_latitude": "18.9992337", "venue_longitude": "72.8303041",
        "starttime_ldjson": "2026-12-13T19:00:00", "endtime_ldjson": "2026-12-13T23:55:00",
        "event_end_time": "11:55 PM", "event_description": "<p>Musifix &amp; antiSOCIAL<br />present</p>",
        "is_private": 0, "past_event": 0,
    }
    detail.update(overrides)
    return detail


def test_should_take_the_venue_and_coordinates_from_the_detail():
    ev = sb.normalise(make_item(), make_detail(), MUMBAI)
    assert (ev.venue, ev.venue_lat, ev.venue_lng) == ("antiSOCIAL Lower Parel", 18.9992337, 72.8303041)


def test_should_use_the_india_local_start_as_given():
    assert sb.normalise(make_item(), make_detail(), MUMBAI).start == "2026-12-13T19:00:00"


def test_should_build_the_event_url_from_the_slug():
    ev = sb.normalise(make_item(), make_detail(), MUMBAI)
    assert ev.url == "https://www.skillboxes.com/events/yanamaste-antisocial-mumbai-sbhgaopu"


def test_should_write_the_canonical_city_name():
    bengaluru = sb.CITIES["bengaluru"]
    assert sb.normalise(make_item(city_name="Bangalore City"), make_detail(), bengaluru).city == "Bengaluru"


def test_should_strip_html_from_the_description():
    assert sb.normalise(make_item(), make_detail(), MUMBAI).description == "Musifix & antiSOCIAL present"


@pytest.mark.parametrize("detail_change", [{"venue_name": ""}, {"venue_name": "  "}, {"is_private": 1}, {"past_event": 1}])
def test_should_drop_events_that_cannot_be_placed_or_are_not_public(detail_change):
    assert sb.normalise(make_item(), make_detail(**detail_change), MUMBAI) is None


def test_should_drop_livestreams():
    assert sb.normalise(make_item(is_streams=1), make_detail(), MUMBAI) is None


@pytest.mark.parametrize("city, expected", [("Mumbai", True), (" mumbai ", True), ("Navi Mumbai", False), ("Goa", False), (None, False)])
def test_should_match_only_the_requested_city(city, expected):
    assert sb.in_city(make_item(city_name=city), MUMBAI) is expected


@pytest.mark.parametrize("city", ["New Delhi", "Delhi NCR", "Gurugram", "Noida"])
def test_should_treat_every_ncr_town_as_delhi(city):
    assert sb.in_city(make_item(city_name=city), sb.CITIES["delhi"]) is True


@pytest.mark.parametrize("lo, hi, expected", [
    (1999, 2799, "₹1999 onwards"), (500, 500, "₹500"), (799, None, "₹799"),
    (0, 0, None), (None, None, None), ("", "", None),
])
def test_should_label_the_price(lo, hi, expected):
    assert sb.price_label(lo, hi) == expected


def test_should_fall_back_to_the_title_for_the_lineup_when_no_artists_are_listed():
    item = make_item(artists=[], event_display_name="Techno Night ft. Anna")
    detail = make_detail(event_display_name="Techno Night ft. Anna")
    assert sb.normalise(item, detail, MUMBAI).lineup == sb.parse_lineup_from_title("Techno Night ft. Anna")


def test_should_keep_only_named_artists():
    item = make_item(artists=[{"name": "Yanamaste"}, {"name": ""}, "Guest"])
    assert sb.normalise(item, make_detail(), MUMBAI).lineup == ["Yanamaste", "Guest"]


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload, self.status_code = payload, status_code

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, responses):
        self.responses, self.pages = list(responses), []

    def post(self, url, headers=None, json=None, timeout=None):
        self.pages.append(json.get("page"))
        return self.responses.pop(0)


def page(ids, more=True):
    return FakeResponse({"items": [make_item(EventId=i) for i in ids], "next": more})


def test_should_walk_pages_until_the_list_says_stop():
    session = FakeSession([page([1, 2]), page([3], more=False), page([99])])
    assert [i["EventId"] for i in sb.list_items(session, delay=0)] == [1, 2, 3]


def test_should_stop_when_a_page_repeats_events_already_seen():
    session = FakeSession([page([1, 2]), page([1, 2]), page([3])])
    assert [i["EventId"] for i in sb.list_items(session, delay=0)] == [1, 2]


def test_should_stop_on_an_http_error():
    session = FakeSession([page([1]), FakeResponse({}, status_code=500)])
    assert [i["EventId"] for i in sb.list_items(session, delay=0)] == [1]
