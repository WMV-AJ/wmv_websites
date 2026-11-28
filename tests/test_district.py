import json

import pytest

import district as d


def make_response(event_ids: list[str], city: str = "Mumbai", has_more: bool = False) -> dict:
    """A discovery API answer holding one rail of events."""
    items = [{"ItemDetails": {"EventData": {"event_id": i, "name": f"Gig {i}", "city": city,
                                            "event_slug": f"gig-{i}", "start_time_epoch": 1797003000}}}
             for i in event_ids]
    return {"EDSResponse": {"rails": [{"items": items}], "has_more": has_more,
                            "postback_params": "token" if has_more else None}}


class FakeResponse:
    def __init__(self, payload, ok=True, status=200):
        self._payload, self.ok, self.status = payload, ok, status

    def json(self):
        return self._payload


class FakeContext:
    """Stands in for the Playwright browser context; records every POST."""

    def __init__(self, responses):
        self.responses, self.bodies, self.headers = list(responses), [], []
        self.request = self

    def post(self, url, headers=None, data=None, timeout=None):
        self.bodies.append(json.loads(data))
        self.headers.append(headers)
        return self.responses.pop(0)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(d.time, "sleep", lambda _s: None)


def pages(ctx, loc=d.MUMBAI):
    return list(d._discover_pages(ctx, loc, "music", "https://www.district.in/events/x"))


def test_should_ask_for_the_first_page_as_a_tab_switch():
    ctx = FakeContext([FakeResponse(make_response(["a"]))])
    pages(ctx)
    assert ctx.bodies[0]["request_type"] == "tab_switch"


def test_should_page_with_load_more_and_the_previous_postback_token():
    ctx = FakeContext([FakeResponse(make_response(["a"], has_more=True)), FakeResponse(make_response(["b"]))])
    pages(ctx)
    assert (ctx.bodies[1]["request_type"], ctx.bodies[1]["postback_params"]) == ("load_more", "token")


def test_should_stop_when_the_api_says_there_is_no_more():
    ctx = FakeContext([FakeResponse(make_response(["a"])), FakeResponse(make_response(["never"]))])
    assert len(pages(ctx)) == 1


def test_should_stop_on_an_http_error():
    ctx = FakeContext([FakeResponse({}, ok=False, status=404)])
    assert pages(ctx) == []


def test_should_never_exceed_the_page_cap():
    ctx = FakeContext([FakeResponse(make_response([str(i)], has_more=True)) for i in range(d.MAX_PAGES + 5)])
    assert len(pages(ctx)) == d.MAX_PAGES


def test_should_send_the_app_version_the_site_itself_sends():
    ctx = FakeContext([FakeResponse(make_response(["a"]))])
    pages(ctx)
    assert ctx.headers[0]["x-app-version"] == "11.11.1"


def test_should_send_the_city_key_of_the_requested_city():
    ctx = FakeContext([FakeResponse(make_response(["a"]))])
    pages(ctx, d.DELHI)
    assert ctx.headers[0]["x-city-key"] == "delhi-ncr"


@pytest.mark.parametrize("city", ["Delhi/NCR", "New Delhi", "Gurugram", "gurgaon", "Noida", " Ghaziabad "])
def test_should_accept_every_ncr_town_for_delhi(city):
    assert d._city_ok(city, d.DELHI, None) is True


@pytest.mark.parametrize("city", ["Goa", "Thane", "Abu Dhabi", "", None])
def test_should_reject_other_cities_listed_on_a_mumbai_page(city):
    assert d._city_ok(city, d.MUMBAI, None) is False


def test_should_keep_everything_when_only_city_is_empty():
    assert d._city_ok("Goa", d.MUMBAI, "") is True


def test_should_match_exactly_when_only_city_names_one_town():
    assert (d._city_ok("Noida", d.DELHI, "Noida"), d._city_ok("Gurugram", d.DELHI, "Noida")) == (True, False)


@pytest.mark.parametrize("name", ["delhi", "new delhi", "ncr", "delhi-ncr"])
def test_should_resolve_delhi_names_to_the_ncr_location(name):
    assert d.LOCATIONS[name] is d.DELHI


def test_should_write_india_time_for_the_start():
    item, ed = next(d._iter_event_items(make_response(["a"])))
    assert d.normalise(item, ed).start == "2026-12-11T21:00:00+05:30"
