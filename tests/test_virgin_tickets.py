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


def make_detail(**overrides) -> dict:
    """The fuller record the event's own page carries."""
    detail = {
        "id": "36270", "model": "event", "minPrice": {"AED": {"amount": 15}},
        "text": "<p>Get ready <strong>Dubai</strong>!</p>",
        "schedule": {"date": "2026-12-05", "time": "18:00", "ends": "23:30", "label": "Sat, 05 Dec 2026, 6:00 PM"},
        "media": {"image": "https://img.example/36270.jpeg", "gallery": ["https://img.example/g1.jpeg"], "video": None},
        "venue": {"name": "Bohemia Beach Club", "address": {
            "city": "Dubai ", "label": "Palm Jumeirah, Dubai , United Arab Emirates",
            "location": "https://www.google.com/maps/place/Bohemia/@25.1044036,55.1458604,17z/data=x"}},
    }
    detail.update(overrides)
    return detail


def test_should_take_address_and_coordinates_from_the_event_page():
    ev = vt.normalise(make_card(), DUBAI, make_detail())
    assert (ev.venue_address, ev.venue_lat, ev.venue_lng) == (
        "Palm Jumeirah, Dubai , United Arab Emirates", 25.1044036, 55.1458604)


def test_should_take_the_end_time_from_the_event_page():
    assert vt.normalise(make_card(), DUBAI, make_detail()).end == "2026-12-05T23:30:00"


def test_should_use_the_full_description_from_the_event_page_without_html():
    assert vt.normalise(make_card(), DUBAI, make_detail()).description == "Get ready Dubai !"


def test_should_fall_back_to_the_card_summary_without_an_event_page():
    assert vt.normalise(make_card(), DUBAI).description == "DJs on the beach"


def test_should_use_the_lowest_ticket_price_when_the_card_shows_none():
    card = make_card(display={"currentPrice": None})
    assert vt.normalise(card, DUBAI, make_detail()).price == "AED 15 onwards"


def test_should_keep_the_gallery_in_the_raw_record():
    assert vt.normalise(make_card(), DUBAI, make_detail()).raw["gallery"] == ["https://img.example/g1.jpeg"]


def test_should_read_a_run_of_dates_as_start_and_end():
    card = make_card(schedule={"startDate": "2026-12-12", "endDate": "2026-12-24", "label": "Dec 12 - 24"})
    ev = vt.normalise(card, DUBAI)
    assert (ev.start, ev.end) == ("2026-12-12", "2026-12-24")


EMBED = '<iframe src="https://www.google.com/maps/embed?pb=!1m18!1m12!1m3!1d{span}!2d55.1458604!3d25.1044036!2m3">'


def test_should_read_coordinates_from_a_zoomed_in_map_embed():
    assert vt.coords_from_maps(EMBED.format(span="7225.8")) == (25.1044036, 55.1458604)


def test_should_refuse_the_centre_of_a_city_wide_map_embed():
    assert vt.coords_from_maps(EMBED.format(span="284150.6")) == (None, None)


@pytest.mark.parametrize("link", [None, "", "https://maps.app.goo.gl/abc", "https://www.google.com/maps/@0.0,0.0,2z"])
def test_should_give_no_coordinates_for_links_without_a_usable_point(link):
    assert vt.coords_from_maps(link) == (None, None)


def test_should_resolve_a_pointer_to_the_long_description():
    payload = 'x\n1b:T5,héllo and more\n2:{"text":"$1b"}'
    assert vt.resolve_text(payload, "$1b") == "héll"


def test_should_find_the_full_record_on_an_event_page():
    page = make_page([make_card(), make_detail()])
    assert vt.extract_detail(page, "36270")["minPrice"] == {"AED": {"amount": 15}}


def test_should_return_nothing_when_the_event_page_lacks_the_full_record():
    assert vt.extract_detail(make_page([make_card()]), "36270") is None


def test_should_format_the_price_with_its_currency():
    assert vt.normalise(make_card(), DUBAI).price == "AED 300"


@pytest.mark.parametrize("display", [None, {}, {"currentPrice": None}, {"currentPrice": {"AED": {"amount": 0}}},
                                     {"currentPrice": {"AED": {"amount": "n/a"}}}])
def test_should_give_no_price_when_none_is_shown(display):
    assert vt.price_label(display) is None


def test_should_keep_decimals_in_a_price():
    assert vt.price_label({"currentPrice": {"AED": {"amount": 39.5}}}) == "AED 39.5"
