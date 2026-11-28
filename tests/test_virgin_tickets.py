import json

import pytest

import virgin_tickets as vt

DUBAI = vt.CITIES["dubai"]


def make_card(**overrides) -> dict:
    """One event card as the page payload carries it: a beach-club night in Dubai."""
    card = {
        "id": "36270", "model": "event", "type": "music", "typeLabel": "Music", "rep": "single",
        "name": "Sunset Sessions", "summary": "DJs on the beach",
        "link": "https://tickets.virginmegastore.me/ae/event/36270/music/sunset-sessions",
        "schedule": {"date": "2026-12-05", "time": "18:00", "label": "Sat, 05 Dec 2026, 6:00 PM"},
        "media": {"image": "https://img.example/36270.jpeg"},
        "venue": {"name": "Bohemia Beach Club", "address": {"country": "United Arab Emirates", "city": "Dubai "}},
        "display": {"currentPrice": {"AED": {"amount": 300}}},
    }
    card.update(overrides)
    return card


def make_page(cards: list[dict]) -> str:
    """Wrap cards the way Next.js ships them: JSON inside an escaped string,
    split across two pushes to prove the chunks are joined."""
    payload = "1c:" + json.dumps(cards, separators=(",", ":"))
    half = len(payload) // 2
    pushes = "".join(f"<script>self.__next_f.push([1,{json.dumps(part)}])</script>"
                     for part in (payload[:half], payload[half:]))
    return f"<html><body>{pushes}</body></html>"


def test_should_read_cards_out_of_the_render_payload():
    assert [c["id"] for c in vt.extract_cards(make_page([make_card()]))] == ["36270"]


def test_should_keep_one_card_per_event_id():
    page = make_page([make_card(), make_card(), make_card(id="2")])
    assert [c["id"] for c in vt.extract_cards(page)] == ["36270", "2"]


def test_should_ignore_objects_that_are_not_events():
    page = make_page([make_card(model="voucher"), make_card(id="2")])
    assert [c["id"] for c in vt.extract_cards(page)] == ["2"]


def test_should_find_no_cards_in_a_page_without_a_payload():
    assert vt.extract_cards("<html></html>") == []


def test_should_accept_a_city_with_stray_spaces_and_write_the_clean_name():
    assert vt.normalise(make_card(), DUBAI).city == "Dubai"


def test_should_drop_events_elsewhere_in_the_uae():
    venue = {"name": "Etihad Arena", "address": {"city": "Abu Dhabi"}}
    assert vt.normalise(make_card(venue=venue), DUBAI) is None


def test_should_drop_events_without_a_venue_name():
    venue = {"name": " ", "address": {"city": "Dubai"}}
    assert vt.normalise(make_card(venue=venue), DUBAI) is None


def test_should_write_the_local_start_from_date_and_time():
    assert vt.normalise(make_card(), DUBAI).start == "2026-12-05T18:00:00"


def test_should_keep_the_date_alone_when_no_time_is_given():
    schedule = {"date": "2026-12-05", "time": None}
    assert vt.normalise(make_card(schedule=schedule), DUBAI).start == "2026-12-05"


def test_should_leave_the_start_empty_when_no_date_is_given():
    assert vt.normalise(make_card(schedule={"date": None, "time": None}), DUBAI).start is None


def test_should_not_use_others_as_a_category():
    assert vt.normalise(make_card(typeLabel="Others"), DUBAI).categories == []


def test_should_format_the_price_with_its_currency():
    assert vt.normalise(make_card(), DUBAI).price == "AED 300"


@pytest.mark.parametrize("display", [None, {}, {"currentPrice": None}, {"currentPrice": {"AED": {"amount": 0}}},
                                     {"currentPrice": {"AED": {"amount": "n/a"}}}])
def test_should_give_no_price_when_none_is_shown(display):
    assert vt.price_label(display) is None


def test_should_keep_decimals_in_a_price():
    assert vt.price_label({"currentPrice": {"AED": {"amount": 39.5}}}) == "AED 39.5"
