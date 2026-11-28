import pytest

import sortmyscene as sms
from schema import Event


def make_event() -> Event:
    return Event(source="sortmyscene", source_id="1", title="Saturday Sessions",
                 url="https://sortmyscene.com/event/saturday-sessions", raw={})


def make_detail(**overrides) -> dict:
    """The detail sheet as the site returns it today (event at the top level)."""
    detail = {
        "description": {"blocks": [{"text": "Manisha takes over NEKTR."}, {"text": "Doors at 8."}]},
        "artists": [{"name": "Manisha Dsouza"}],
        "coordinates": {"lat": 13.0730235, "long": 77.5952504, "place_id": "ChIJKUv3os0ZrjsRz_IWDUofgFI",
                        "address": "10/1, Jakkur Rd, Bengaluru 560064"},
        "additional_images": ["https://assets.example/2.png"],
    }
    detail.update(overrides)
    return detail


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload, self.status_code = payload, status_code

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, payload, status_code=200):
        self.response = FakeResponse(payload, status_code)

    def post(self, url, json=None, timeout=None):
        return self.response


def enriched(payload, status_code=200) -> Event:
    ev = make_event()
    sms.enrich_description(FakeSession(payload, status_code), ev, delay=0)
    return ev


def test_should_read_the_description_from_rich_text_blocks():
    assert enriched(make_detail()).description == "Manisha takes over NEKTR.\nDoors at 8."


def test_should_still_read_the_old_wrapped_shape():
    assert enriched({"event": make_detail(description="<p>Old <b>html</b></p>")}).description == "Old html"


def test_should_take_venue_coordinates_and_address():
    ev = enriched(make_detail())
    assert (ev.venue_lat, ev.venue_lng, ev.venue_address) == (13.0730235, 77.5952504, "10/1, Jakkur Rd, Bengaluru 560064")


def test_should_keep_the_google_place_id_and_extra_images_in_the_raw_record():
    ev = enriched(make_detail())
    assert (ev.raw["venue_place_id"], ev.raw["additional_images"]) == (
        "ChIJKUv3os0ZrjsRz_IWDUofgFI", ["https://assets.example/2.png"])


def test_should_use_structured_artists_as_the_lineup():
    assert enriched(make_detail()).lineup == ["Manisha Dsouza"]


@pytest.mark.parametrize("coordinates", [None, {}, {"lat": None, "long": None}, {"lat": "x", "long": "y"}, {"lat": 0, "long": 0}])
def test_should_leave_coordinates_empty_when_the_sheet_has_none(coordinates):
    assert enriched(make_detail(coordinates=coordinates)).venue_lat is None


def test_should_change_nothing_when_the_detail_call_fails():
    assert enriched({}, status_code=500).description is None


@pytest.mark.parametrize("desc", [None, "", {"blocks": []}, {"blocks": [{"text": "  "}]}, 42])
def test_should_give_no_description_for_empty_input(desc):
    assert sms.description_text(desc) is None
