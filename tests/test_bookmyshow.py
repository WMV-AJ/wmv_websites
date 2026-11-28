import pytest

import bookmyshow as bms


def make_card(url: str, **analytics) -> dict:
    """A listing card: title and venue as text leaves, the link in ctaUrl."""
    return {"ctaUrl": url, "image": "https://img.example/p.jpg",
            "analytics": {"title": "Usha Uthup Live", "category": "Music Shows", **analytics}}


@pytest.mark.parametrize("url, expected", [
    ("https://in.bookmyshow.com/events/kavi-sammelan/ET00499942", "ET00499942"),
    ("https://in.bookmyshow.com/events/usha-uthup-live-in-borivali/et3x0ifn4v", "et3x0ifn4v"),
    ("https://in.bookmyshow.com/events/usha-uthup-live/et3x0ifn4v?utm=1", "et3x0ifn4v"),
    ("https://in.bookmyshow.com/events/usha-uthup-live/et3x0ifn4v/", "et3x0ifn4v"),
])
def test_should_read_the_whole_event_code_from_the_link(url, expected):
    assert bms.event_code(url) == expected


def test_should_fall_back_to_the_code_in_the_card_analytics():
    assert bms.event_code("https://in.bookmyshow.com/explore/x", {"event_code": "etdk0v25d9"}) == "etdk0v25d9"


@pytest.mark.parametrize("url", ["", "https://in.bookmyshow.com/explore/events-mumbai", "https://in.bookmyshow.com/events/x/12345"])
def test_should_find_no_code_in_a_link_that_has_none(url):
    assert bms.event_code(url) is None


def test_should_keep_the_stored_upper_case_id_for_old_codes():
    assert bms.stable_id("et00499942") == "ET00499942"


def test_should_keep_new_codes_exactly_as_written():
    assert bms.stable_id("et3x0ifn4v") == "et3x0ifn4v"


def test_should_give_two_new_style_events_different_ids():
    a = bms.normalise(make_card("https://in.bookmyshow.com/events/a/et3x0ifn4v"), "Mumbai")
    b = bms.normalise(make_card("https://in.bookmyshow.com/events/b/et3k9zzq1a"), "Mumbai")
    assert a.source_id != b.source_id


def test_should_keep_the_exact_code_for_the_detail_call():
    ev = bms.normalise(make_card("https://in.bookmyshow.com/events/a/et3x0ifn4v"), "Mumbai")
    assert ev.raw["_event_code"] == "et3x0ifn4v"


class RecordingSession:
    def __init__(self):
        self.urls = []

    def get(self, url, params=None, timeout=None):
        self.urls.append(url)
        return type("R", (), {"status_code": 404, "json": lambda self: {}})()


def test_should_call_the_detail_api_with_the_exact_code():
    ev = bms.normalise(make_card("https://in.bookmyshow.com/events/a/et3x0ifn4v"), "Mumbai")
    session = RecordingSession()
    bms.enrich(session, ev, delay=0)
    assert session.urls == [f"{bms.DETAIL}et3x0ifn4v"]


def test_should_skip_the_detail_call_when_there_is_no_code():
    ev = bms.normalise(make_card("https://in.bookmyshow.com/explore/x"), "Mumbai")
    session = RecordingSession()
    bms.enrich(session, ev, delay=0)
    assert session.urls == []
