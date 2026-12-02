"""Offline tests for the eBay parsers, reference resolvers and value helpers.

    python -m pytest ebay/test_parsers.py -q

Fixtures are real answers captured 2026-12-01 through US exits
(ebay/fixtures/, large pages packed): search pages (a plain search, one
with product attributes and ratings, auctions, a seller's listings, no
result, a page past the end, one of 2026-12-02 whose filter rail is a
div, one of 2026-12-02 with an item specific chosen), item pages (a refurbished listing with bulk
prices, a multi-variation listing, an auction priced in another currency,
an ended listing, a listing without a condition module, one that writes
its delivery estimate in the shipping row, the not-found page), a seller's description page, a
store's About page and a user profile (found and unknown), feedback
profiles (page 1, a rating filter, a small seller, seller replies, past
the end, unknown user), catalog product pages and their review pages, the
category page, two suggestion answers and three refusal pages. No network.
"""
import gzip
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ebay import parsers as P, refs  # noqa: E402

FX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def fixture(name):
    path = os.path.join(FX, name)
    if os.path.exists(path + ".gz"):
        with gzip.open(path + ".gz", "rt", encoding="utf-8") as f:
            text = f.read()
    else:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    return json.loads(text) if name.endswith(".json") else text


@pytest.fixture(scope="module")
def search():
    return P.parse_search(fixture("search_keyboard.html"), 1, 60)


@pytest.fixture(scope="module")
def auctions():
    return P.parse_search(fixture("search_auctions.html"), 1, 60)


@pytest.fixture(scope="module")
def phones():
    return P.parse_search(fixture("search_iphone_page2.html"), 2, 60)


@pytest.fixture(scope="module")
def item():
    return P.parse_item(fixture("item_156831672234.html"), "156831672234")


@pytest.fixture(scope="module")
def variations():
    return P.parse_item(fixture("item_236422107547_variations.html"), "236422107547")


@pytest.fixture(scope="module")
def auction():
    return P.parse_item(fixture("item_168891455222_auction.html"), "168891455222")


@pytest.fixture(scope="module")
def ended():
    return P.parse_item(fixture("item_158181277298_ended.html"), "158181277298", True)


@pytest.fixture(scope="module")
def feedback():
    return P.parse_feedback(fixture("feedback_onlyonedeal.html"), "onlyonedeal", 1, 25)


@pytest.fixture(scope="module")
def product():
    return P.parse_product(fixture("product_12072564491.html"), "12072564491")


# ---- refs -------------------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("156831672234", "156831672234"),
    ("https://www.ebay.com/itm/156831672234", "156831672234"),
    ("https://www.ebay.com/itm/Corsair-K70-Pro/156831672234?hash=item2483b0c1ea", "156831672234"),
    ("ebay.co.uk/itm/156831672234", "156831672234"),
    ("https://www.ebay.com/p/12072564491?iid=267859608173", "267859608173"),
])
def test_resolve_item(value, expected):
    assert refs.resolve_item(value) == expected


@pytest.mark.parametrize("value", ["", "abc", "12345", "https://www.amazon.com/itm/156831672234", "https://www.ebay.com/usr/onlyonedeal"])
def test_resolve_item_rejects(value):
    with pytest.raises(ValueError):
        refs.resolve_item(value)


@pytest.mark.parametrize("value, expected", [
    ("OnlyOneDeal", "onlyonedeal"),
    ("https://www.ebay.com/usr/onlyonedeal", "onlyonedeal"),
    ("https://www.ebay.com/fdbk/feedback_profile/onlyonedeal?filter=x", "onlyonedeal"),
    ("https://www.ebay.com/sch/onlyonedeal/m.html", "onlyonedeal"),
    ("https://www.ebay.com/sch/i.html?_ssn=onlyonedeal&_nkw=keyboard", "onlyonedeal"),
    ("https://www.ebay.com/str/only1deal?_tab=about", "store:only1deal"),
    ("jonathalob-59", "jonathalob-59"),
])
def test_resolve_seller(value, expected):
    assert refs.resolve_seller(value) == expected


@pytest.mark.parametrize("value", ["", "a", "two words", "https://www.etsy.com/usr/x", "https://www.ebay.com/itm/156831672234"])
def test_resolve_seller_rejects(value):
    with pytest.raises(ValueError):
        refs.resolve_seller(value)


def test_resolve_seller_name_refuses_a_store_link():
    assert refs.resolve_seller_name("https://www.ebay.com/usr/onlyonedeal") == "onlyonedeal"
    with pytest.raises(ValueError):
        refs.resolve_seller_name("https://www.ebay.com/str/only1deal")


@pytest.mark.parametrize("value, expected", [
    ("12072564491", "12072564491"),
    ("https://www.ebay.com/p/12072564491", "12072564491"),
    ("https://www.ebay.com/urw/Apple-iPhone-15-Pro/product-reviews/12072564491?pgn=2", "12072564491"),
])
def test_resolve_product(value, expected):
    assert refs.resolve_product(value) == expected


@pytest.mark.parametrize("value", ["", "abc", "https://www.ebay.com/itm/156831672234", "https://example.com/p/1"])
def test_resolve_product_rejects(value):
    with pytest.raises(ValueError):
        refs.resolve_product(value)


def test_category_link_id():
    assert refs.category_link_id("https://www.ebay.com/b/Laptops-Netbooks/175672/bn_1648276") == "175672"
    assert refs.category_link_id("https://www.ebay.com/b/Electronics/bn_7000259124") is None


@pytest.mark.parametrize("text, token", [
    ("Corsair", "Corsair"),
    ("Tiffany & Co.", "Tiffany%20%26%20Co%2E"),          # the page's link: Brand=Tiffany%2520%2526%2520Co%252E
    ("Charger Included", "Charger%20Included"),           # a name too: Charger%2520Included=Yes
    ("USB 2.0", "USB%202%2E0"),
    ("USB-C", "USB%2DC"),
    ("PS/2", "PS%2F2"),
    ("Crème", "Cr%C3%A8me"),
])
def test_aspect_token_is_written_as_the_filter_links_write_it(text, token):
    assert refs.aspect_token(text) == token


@pytest.mark.parametrize("text, token", [
    ("Not Specified", "!"),                               # the page's link: Charger%2520Included=%21
    ("not specified", "!"),
    ("!", "!"),
    ("Yes", "Yes"),
    ("Tiffany & Co.", "Tiffany%20%26%20Co%2E"),
    ("Not Specified Brand", "Not%20Specified%20Brand"),
])
def test_aspect_value_token_writes_not_specified_as_the_filter_links_do(text, token):
    assert refs.aspect_value_token(text) == token


# ---- money ------------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("$44.99", {"amount": 44.99, "currency": "USD"}),
    ("US $49.99/ea", {"amount": 49.99, "currency": "USD"}),
    ("$16,181.30", {"amount": 16181.3, "currency": "USD"}),
    ("+$54.00 delivery", {"amount": 54, "currency": "USD"}),
    ("C $15.11", {"amount": 15.11, "currency": "CAD"}),
    ("C $25.00 (approx US $17.51) Canada Post Expedited Parcel - USA", {"amount": 17.51, "currency": "USD"}),
    ("£5.00", {"amount": 5, "currency": "GBP"}),
    ("Free delivery", None),
    (None, None),
])
def test_money(text, expected):
    assert P.money(text) == expected


# ---- search -----------------------------------------------------------------------------

def test_search_page(search):
    assert search["is_total_estimated"] is True
    assert len(search["items"]) == 60
    assert search["pagination"] == {"page": 1, "items_per_page": 60, "has_next": True, "total_pages": 100, "total_count": 57000}
    assert "mechanical keyboard wireless" in search["related_searches"]
    assert {"category_id": "3676", "name": "Keyboards, Mice & Pointers"} in search["categories"]


def test_search_card(search):
    card = search["items"][1]
    assert card["item_id"] == "227491491183"
    assert card["link"] == "https://www.ebay.com/itm/227491491183"
    assert card["title"].startswith("Corsair K65 PLUS Wireless")
    assert card["image"].startswith("https://i.ebayimg.com/")
    assert card["condition"] == "Certified - Refurbished"
    assert card["price"] == {"amount": 53.65, "currency": "USD", "max_amount": None}
    assert card["original_price"] == {"amount": 119, "currency": "USD"}
    assert card["has_buy_it_now"] is True and card["is_auction"] is False
    assert card["shipping"] == {"amount": 0, "currency": "USD", "is_free": True, "text": "Free delivery"}
    assert card["location"] == "United States"
    assert card["has_free_returns"] is True
    assert card["sold_count"] == 106
    assert card["seller"]["username"] == "corsairdirect"
    assert card["seller"]["feedback_percent"] == 99.7 and card["seller"]["feedback_count"] == 6000
    assert card["seller"]["store_link"] == "https://stores.ebay.com/corsairdirect"
    assert card["labels"] == ["eBay Refurbished"]


def test_search_fixed_price_card_that_takes_offers_is_buy_it_now(search):
    # such a card prints "or Best Offer" where the others print "Buy It Now"
    offers = [c for c in search["items"] if c["accepts_offers"]]
    assert len(offers) == 22 and all(c["has_buy_it_now"] and not c["is_auction"] for c in offers)
    assert all(c["has_buy_it_now"] for c in search["items"] if not c["is_auction"])


def test_search_leaves_out_placeholder_cards_and_keeps_positions(search):
    ids = [c["item_id"] for c in search["items"]]
    assert "123456" not in ids and len(set(ids)) == len(ids)
    assert [c["position"] for c in search["items"]] == list(range(1, 61))


def test_search_every_card_has_the_core_fields(search, auctions, phones):
    for page in (search, auctions, phones):
        for card in page["items"]:
            assert card["item_id"] and card["title"] and card["link"]
            assert card["price"] and card["price"]["amount"] > 0 and card["price"]["currency"] == "USD"
            assert card["seller"] and card["seller"]["username"], card["item_id"]
            assert "derosnopS" not in json.dumps(card)          # the scrambled "Sponsored" marker


def test_search_filters(search):
    by_name = {f["name"]: f for f in search["filters"]}
    brand = by_name["Brand"]
    assert brand["is_aspect"] is True
    assert {"label": "Corsair", "count": brand["values"][[v["label"] for v in brand["values"]].index("Corsair")]["count"]} in brand["values"]
    assert all(isinstance(v["count"], int) for v in brand["values"])
    assert by_name["Condition"]["is_aspect"] is False
    assert [v["label"] for v in by_name["Condition"]["values"]][:2] == ["New", "Open box"]


def test_search_filter_rail_in_a_div():
    # since 2026-12-02 the rail is a <div class="x-refine__body"> holding a ul.su-accordion (it was the <ul>)
    page = P.parse_search(fixture("search_necklace_rail_div.html"))
    assert len(page["items"]) == 60
    assert len(page["categories"]) == 39
    assert {"category_id": "155101", "name": "Fashion Necklaces & Pendants"} in page["categories"]
    by_name = {f["name"]: f for f in page["filters"]}
    assert list(by_name) == ["Shipping and pickup", "Brand", "Price", "Condition", "Buying Format", "Item Location", "Show only"]
    assert by_name["Brand"]["is_aspect"] is True and {"label": "Tiffany & Co.", "count": 29094} in by_name["Brand"]["values"]
    assert by_name["Condition"]["is_aspect"] is False


def test_search_filters_with_an_item_specific_chosen():
    # Charger Included = Not Specified or Yes (Charger%2520Included=%21%7CYes), asked by a session
    # whose earlier searches had chosen the brands Logitech and Corsair
    page = P.parse_search(fixture("search_keyboard_aspect_chosen.html"))
    assert len(page["items"]) == 60 and page["pagination"]["total_count"] == 50000
    by_name = {f["name"]: f for f in page["filters"]}
    # the chosen group stays an item specific: the links that untick its values carry _oaa=1
    assert by_name["Charger Included"]["is_aspect"] is True
    assert [v["label"] for v in by_name["Charger Included"]["values"]] == ["Yes", "Not Specified", "No"]
    assert by_name["Brand"]["is_aspect"] is True and by_name["Condition"]["is_aspect"] is False
    # the session's "Recently used filters" (Logitech, Corsair) are no group of this search
    assert "Recently used filters" not in by_name
    assert list(by_name)[:3] == ["Shipping and pickup", "Charger Included", "Connectivity"]


def test_search_auction_cards(auctions):
    assert auctions["pagination"]["total_count"] == 330 and auctions["is_total_estimated"] is False
    assert auctions["pagination"]["total_pages"] == 6
    card = auctions["items"][0]
    assert card["is_auction"] is True and card["bid_count"] == 0
    assert card["time_left"] == "6d 20h left" and card["ends"] == "Mon, 09:57 PM"
    assert card["accepts_offers"] is True and card["has_buy_it_now"] is False
    assert card["shipping"] == {"amount": 25.55, "currency": "USD", "is_free": False, "text": "+$25.55 delivery"}
    assert card["labels"] == ["Just Listed"]
    assert all(c["is_auction"] for c in auctions["items"])


def test_search_product_attributes_and_ratings(phones):
    card = phones["items"][0]
    assert card["attributes"] == ["Apple iPhone 15 Pro", "128 GB", "Unlocked"]
    assert card["subtitle"] == "Free Shipping, Free 30 Day Returns"
    assert card["condition"] == "Pre-Owned"
    assert card["product"] == {"product_id": "3062772408", "link": "https://www.ebay.com/p/3062772408",
                               "rating": 5.0, "ratings_count": 14}
    # the other seller layout: one badge with the name, the feedback and the top-rated icon
    assert card["seller"] == {"username": "yywirelesss", "feedback_percent": 99.5, "feedback_count": 207700,
                              "is_top_rated": True, "store_link": None}
    assert phones["pagination"]["page"] == 2


def test_search_seller_listings_coupon_price():
    page = P.parse_search(fixture("search_seller_items.html"), 1, 60)
    assert page["pagination"]["total_count"] == 469 and len(page["items"]) == 60
    assert all(c["seller"]["username"] == "onlyonedeal" for c in page["items"])
    card = page["items"][0]
    assert card["price"]["amount"] == 285.99 and card["coupon_price"] == {"amount": 243.09, "currency": "USD"}


def test_search_without_results_skips_the_fewer_words_matches():
    page = P.parse_search(fixture("search_no_results.html"), 1, 60)
    assert page["pagination"]["total_count"] == 0 and page["items"] == []
    assert page["pagination"]["has_next"] is False and page["pagination"]["total_pages"] == 0


def test_search_price_sort_notice_does_not_hide_the_results():
    # "We've streamlined your search results" sits in the same block as "Results matching fewer words"
    page = P.parse_search(fixture("search_price_low.html"), 1, 60)
    assert len(page["items"]) == 60 and page["pagination"]["total_count"] == 35000
    # the order is price plus shipping, lowest first (the site mixes a few promoted cards in further down)
    totals = [card["price"]["amount"] + card["shipping"]["amount"] for card in page["items"][:4]]
    assert totals == sorted(totals) and totals[0] == 7.99


def test_search_page_past_the_end_is_empty():
    page = P.parse_search(fixture("search_past_end.html"), 100, 240)
    assert page["items"] == [] and page["pagination"]["has_next"] is False
    # no pager to compare the filter links with: an aspect is still told from the other filters
    by_name = {f["name"]: f["is_aspect"] for f in page["filters"]}
    assert by_name["Brand"] is True and by_name["Keyboard Language"] is True
    assert by_name["Price"] is False and by_name["Shipping and pickup"] is False and by_name["Show only"] is False


# ---- suggestions, categories ------------------------------------------------------------

def test_suggestions():
    rows = P.parse_suggestions(fixture("suggestions_mechanical_key.json"))
    assert len(rows) == 10
    assert rows[0] == {"query": "mechanical keyboard", "categories": [
        {"category_id": "3676", "name": "Computer Keyboards, Mice & Pointers"},
        {"category_id": "11189", "name": "Vintage Computers, Parts & Accessories"}]}
    assert rows[1] == {"query": "mechanical keyboard wireless", "categories": []}


def test_suggestions_none():
    assert P.parse_suggestions(fixture("suggestions_none.json")) == []
    assert P.parse_suggestions(None) == []


def test_categories():
    tops = P.parse_categories(fixture("categories_all.html"))
    names = [t["name"] for t in tops]
    assert len(tops) == 18 and "Electronics" in names and "Home & Garden" in names
    motors = tops[names.index("eBay Motors")]
    assert motors["category_id"] == "6000" and motors["link"].startswith("https://www.ebay.com/b/")
    electronics = tops[names.index("Electronics")]
    assert {"category_id": "58058", "name": "Computers/Tablets & Networking",
            "link": "https://www.ebay.com/b/Computers-Tablets-Network-Hardware/58058/bn_1865247"} in electronics["children"]
    assert sum(len(t["children"]) for t in tops) > 1000


# ---- items ------------------------------------------------------------------------------

def test_item_identity_and_price(item):
    assert item["item_id"] == "156831672234"
    assert item["title"] == "Corsair K70 Pro mini Wireless RGB LED Keyboard - CH-9189014-NA"
    assert item["link"] == "https://www.ebay.com/itm/156831672234"
    assert item["status"] == "active" and item["is_ended"] is False
    assert item["marketplace"] == "EBAY_US"
    assert item["listed_at"] == "2025-03-26T05:12:07Z" and item["ends_at"] == "2026-12-26T06:12:07Z"
    assert item["last_updated"] == "2026-10-30"
    assert item["price"] == {"amount": 49.99, "max_amount": None, "currency": "USD",
                             "original_amount": None, "original_currency": None}
    assert item["price_unit"] == "each"
    assert item["is_auction"] is False and item["has_buy_it_now"] is True and item["auction"] is None


def test_item_condition_stock_and_signals(item):
    assert item["condition"] == "Excellent - Refurbished"
    assert item["condition_description"].startswith("The item is in like-new condition")
    assert not item["condition_description"].endswith("definitions")
    assert item["seller_notes"].startswith("Manufacturer refurbished")
    assert item["availability"] == "More than 10 available"
    assert item["quantity_available"] is None          # the exact stock stays off (config.EBAY_EXACT_STOCK)
    assert item["sold_count"] == 123 and item["watchers"] == 236
    assert "People want this. 236 people are watching this." in item["signals"]
    assert item["badges"] == ["eBay Refurbished"] and item["programs"] == ["EBAY_REFURBISHED"]
    assert item["promotion"] == "SAVE UP TO 15% WHEN YOU BUY MORE"


def test_item_exact_stock_only_when_switched_on(monkeypatch):
    import config
    monkeypatch.setattr(config, "EBAY_EXACT_STOCK", True, raising=False)
    assert P.parse_item(fixture("item_156831672234.html"), "156831672234")["quantity_available"] == 107


def test_item_media_specifics_and_category(item):
    assert len(item["images"]) == 4
    assert item["images"][0] == {
        "link": "https://i.ebayimg.com/images/g/Q3cAAeSw8eRopBjc/s-l1600.jpg",
        "description": "Black Corsair K70 Pro mini wireless RGB LED keyboard with multicolor keys and visible rear dust filter.",
        "is_stock_photo": False}
    assert item["videos"][0]["link"].endswith("playlist.m3u8")
    assert {"name": "Connectivity", "value": "Wireless, Bluetooth, USB"} in item["item_specifics"]
    assert not any(s["name"] in ("Condition", "Seller Notes") for s in item["item_specifics"])
    assert item["brand"] == "Corsair" and item["mpn"] == "CH-9189014-NA"
    assert item["category_id"] == "33963"


def test_item_bulk_prices(item):
    tiers = item["volume_pricing"]
    assert [t["quantity"] for t in tiers] == [1, 2, 3, 4]
    assert tiers[1]["unit_price"]["amount"] == 47.49 and tiers[1]["savings"] == "Save US $2.50 (5% off)"
    assert tiers[0]["savings"] is None


def test_item_shipping_returns_payments(item):
    assert item["shipping"] == {
        "summary": "Free USPS First Class®", "cost": {"amount": 0, "currency": "USD"}, "is_free": True,
        "delivery": "Estimated between Fri, Dec 4 and Thu, Dec 10 to 10001", "delivery_zip_code": "10001",
        "item_location": "San Jose, California, United States", "import_fees": None, "notes": []}
    assert item["returns"]["summary"] == "30 days returns. Seller pays for return shipping"
    assert item["returns"]["is_accepted"] is True and item["returns"]["days"] == 30
    assert {"name": "Refund", "value": "Money Back"} in item["returns"]["details"]
    assert "PayPal" in item["payment_methods"] and "Visa" in item["payment_methods"]


def test_item_seller(item):
    seller = item["seller"]
    assert seller["username"] == "onlyonedeal" and seller["name"] == "Only1Deal"
    assert seller["link"] == "https://www.ebay.com/str/only1deal" and seller["has_store"] is True
    assert seller["feedback_percent"] == 99.6 and seller["feedback_score"] == 45497
    assert seller["items_sold"] == 167000 and seller["member_since"] == "2004-03"
    assert seller["is_top_rated"] is True
    assert {"name": "Accurate description", "rating": 4.9} in seller["detailed_ratings"]


def test_item_reviews_and_feedback(item):
    reviews = item["product_reviews"]
    assert reviews["product_id"] == "7055677789" and reviews["rating"] == 4.5 and reviews["ratings_count"] == 2
    assert reviews["rating_histogram"][0] == {"stars": 5, "count": 1}
    assert reviews["reviews"][0]["author"] == "davijimen" and reviews["reviews"][0]["date"] == "2025-05-17"
    assert reviews["reviews"][0]["is_verified_purchase"] is True and reviews["reviews"][0]["sold_by"] == "onlyonedeal"
    feedback = item["seller_feedback"]
    assert feedback["total_count"] == 48180 and feedback["this_item_count"] == 90
    assert len(feedback["this_item"]) == 8 and len(feedback["all_items"]) == 8
    row = feedback["all_items"][0]
    assert row["rating"] == "positive" and row["from"] == {"username": "4***6", "feedback_score": 408}
    assert row["item"]["item_id"] == "960102132531" and row["when"] == "Past month"


def test_item_variations(variations):
    assert variations["price"]["amount"] == 24.99 and variations["price"]["max_amount"] == 64.99
    options = variations["variations"]["options"]
    assert options == [{"name": "Keyboard and mouse", "values": ["Black", "White", "Pink", "None"]},
                       {"name": "Mousepad", "values": ["RGB Mousepad", "None"]}]
    variants = variations["variations"]["variants"]
    assert len(variants) == 7
    first = variants[0]
    assert first["options"] == [{"name": "Keyboard and mouse", "value": "None"}, {"name": "Mousepad", "value": "RGB Mousepad"}]
    assert first["price"]["amount"] == 24.99 and first["availability"] == "5 available" and first["sold_count"] == 8
    assert first["quantity_available"] is None
    assert variations["categories"][-1] == {"category_id": "33963", "name": "Keyboards & Keypads",
                                            "link": "https://www.ebay.com/b/Computer-Keyboards-Keypads/33963/bn_320058"}
    reply = [r for r in variations["seller_feedback"]["all_items"] if r["reply"]][0]["reply"]
    assert reply["from"] == "tech_world_pc" and reply["comment"].startswith("Thank you so much")


def test_item_auction_in_another_currency(auction):
    assert auction["is_auction"] is True and auction["has_buy_it_now"] is True
    assert auction["price"] == {"amount": 10.58, "max_amount": None, "currency": "USD",
                                "original_amount": 15.11, "original_currency": "CAD"}
    assert auction["auction"]["bid_count"] == 0
    assert auction["auction"]["ends_at"] == "2026-12-08T05:20:56Z"
    assert auction["auction"]["buy_it_now_price"]["amount"] == 35.02
    assert auction["marketplace"] == "EBAY_CA"
    assert auction["shipping"]["cost"] == {"amount": 17.51, "currency": "USD"}
    assert auction["shipping"]["delivery_zip_code"] == "10001"
    assert auction["seller"]["has_store"] is False and auction["seller"]["username"] == "br_907784"
    assert auction["gtin"] == "0097855168856"


def test_item_without_a_condition_module_reads_the_about_row():
    # no CONDITION module: the "About this item" row reads "New with packaging: This item is brand new ..."
    item = P.parse_item(fixture("item_195148615756_no_condition_module.html"), "195148615756")
    assert item["condition"] == "New with packaging"
    assert item["condition_description"].startswith("This item is brand new and has never been worn.")
    assert not item["condition_description"].endswith("definitions")
    assert item["watchers"] == 1487           # the heart rounds it ("1.5K watchers"); the listing's own count is exact
    assert {"name": "Department", "value": "Women"} in item["item_specifics"]
    assert not any(s["name"] == "Condition" for s in item["item_specifics"])


def test_item_delivery_estimate_inside_the_shipping_row():
    item = P.parse_item(fixture("item_224797492467_delivery_in_shipping_row.html"), "224797492467")
    shipping = item["shipping"]
    assert shipping["summary"] == "Free 2-4 day delivery" and shipping["is_free"] is True
    assert shipping["delivery"] == "Get it between Thu, Dec 3 and Sat, Dec 5 to 10025"
    assert shipping["delivery_zip_code"] == "10025" and shipping["notes"] == []
    assert shipping["item_location"] == "Brooklyn, New York, United States"
    assert item["watchers"] == 6533 and item["sold_count"] == 15608
    assert len(item["variations"]["variants"]) == 48


def test_item_ended_is_sparse(ended):
    assert ended["status"] == "ended" and ended["is_ended"] is True
    assert ended["title"].startswith("Creative Labs Creative Pebble")
    assert ended["price"]["amount"] == 16.95 and ended["ends_at"] == "2026-08-24T17:12:56Z"
    assert ended["condition"] is None and ended["availability"] is None and ended["volume_pricing"] == []
    assert ended["item_specifics"] == [{"name": "Country of Origin", "value": "China"}]
    assert ended["seller"]["username"] == "onlyonedeal"


def test_item_pages_without_listing_data():
    assert P.parse_item(fixture("item_not_found.html"), "999999999999") is None
    for name in ("blocked_error_page.html", "blocked_security_measure.html", "blocked_deep_page.html"):
        assert P.parse_item(fixture(name), "1") is None
        assert P.parse_search(fixture(name))["items"] == []


def test_item_description():
    text = P.parse_item_description(fixture("item_description_156831672234.html"))
    assert "The CORSAIR K70 PRO MINI WIRELESS RGB 60% Mechanical Gaming Keyboard" in text
    assert "<" not in text and "\n" in text
    assert P.parse_item_description("") is None and P.parse_item_description(None) is None


# ---- sellers ----------------------------------------------------------------------------

def test_seller_store():
    seller = P.parse_seller(fixture("seller_store_only1deal_about.html"), "https://www.ebay.com/str/only1deal")
    assert seller["username"] == "onlyonedeal" and seller["name"] == "Only1Deal"
    assert seller["link"] == "https://www.ebay.com/str/only1deal"
    assert seller["has_store"] is True and seller["store_slug"] == "only1deal"
    assert seller["positive_feedback_percent"] == 99.6
    assert seller["items_sold"] == 167000 and seller["followers"] == 7100
    assert seller["location"] == "United States" and seller["member_since"] == "2004-03-04"
    assert seller["is_top_rated"] is True
    assert seller["description"].startswith("Welcome to Only1Deal") and "\n\n" in seller["description"]
    assert "Keyboards" in seller["store_categories"]
    assert seller["feedback_link"] == "https://www.ebay.com/fdbk/feedback_profile/onlyonedeal"


def test_seller_without_a_store_is_sparse():
    seller = P.parse_seller(fixture("seller_user_matteastw00d.html"), "https://www.ebay.com/usr/matteastw00d")
    assert seller["username"] == "matteastw00d" and seller["has_store"] is False and seller["store_slug"] is None
    assert seller["positive_feedback_percent"] == 100.0 and seller["feedback_count"] == 14 and seller["items_sold"] == 17
    assert seller["followers"] is None and seller["description"] is None and seller["banner"] is None
    assert seller["member_since"] == "2011-07-19"
    assert seller["feedback_last_12_months"] == {"positive": 3, "neutral": 0, "negative": 0}


def test_unknown_seller_pages_carry_no_seller():
    for name in ("seller_user_unknown.html", "seller_store_unknown.html"):
        seller = P.parse_seller(fixture(name), "https://www.ebay.com/usr/zzqqxx")
        assert seller["name"] is None and seller["positive_feedback_percent"] is None


# ---- feedback ---------------------------------------------------------------------------

def test_feedback_profile(feedback):
    assert feedback["username"] == "onlyonedeal" and feedback["feedback_score"] == 45497
    assert feedback["positive_feedback_percent"] == 99.6
    assert feedback["member_since"] == "2004-03-03" and feedback["country"] == "United States"
    assert feedback["is_top_rated"] is True and feedback["store_link"] == "https://stores.ebay.com/only1deal"
    assert feedback["ratings"]["positive"] == {"last_month": 756, "last_6_months": 5172, "last_12_months": 11933}
    assert feedback["ratings"]["negative"]["last_12_months"] == 49
    assert {"name": "Shipping speed", "rating": 4.9, "ratings_count": 2273} in feedback["detailed_ratings"]
    assert feedback["revised_feedback_count"] == 25 and feedback["automated_feedback_count"] == 11793
    assert feedback["pagination"] == {"page": 1, "items_per_page": 25, "has_next": True,
                                      "total_pages": 1965, "total_count": 49104}


def test_feedback_row(feedback):
    assert len(feedback["feedback"]) == 25
    row = feedback["feedback"][1]
    assert row["feedback_id"] == "2820372864012" and row["rating"] == "positive"
    assert row["comment"].startswith("Stellar customer support")
    assert row["is_verified_purchase"] is True and row["is_automated"] is False
    assert row["when"] == "Past 6 months"
    assert row["item"] == {"item_id": "158181277298",
                           "title": "Creative Labs Creative Pebble USB 2.0 Desktop Speakers (BLACK) 51MF1680AA000",
                           "link": "https://www.ebay.com/itm/158181277298", "price": {"amount": 16.95, "currency": "USD"}}
    assert row["from"] == {"role": "buyer", "username": "l***3", "feedback_score": 31}
    assert row["reply"] is None


def test_feedback_rating_filter():
    page = P.parse_feedback(fixture("feedback_onlyonedeal_negative.html"), "onlyonedeal", 1, 25)
    assert page["pagination"]["total_count"] == 49 and page["pagination"]["total_pages"] == 2
    assert {row["rating"] for row in page["feedback"]} == {"negative"}


def test_feedback_small_seller():
    page = P.parse_feedback(fixture("feedback_small_seller.html"), "matteastw00d", 1, 25)
    assert page["feedback_score"] == 14 and page["is_top_rated"] is False and page["store_link"] is None
    assert len(page["feedback"]) == 12 and page["pagination"]["has_next"] is False
    # feedback a seller left: the name and the score are links after the "Seller: " label
    assert page["feedback"][-1]["from"] == {"role": "seller", "username": "thesellerofthings88", "feedback_score": 382}
    assert page["feedback"][3]["from"] == {"role": "seller", "username": "*****", "feedback_score": None}
    assert page["feedback"][0]["from"]["role"] == "buyer"


def test_feedback_seller_replies():
    page = P.parse_feedback(fixture("feedback_with_replies.html"), "tech_world_pc", 1, 25)
    assert len(page["feedback"]) == 25
    replied = [row for row in page["feedback"] if row["reply"]]
    assert len(replied) == 8
    assert replied[0]["reply"]["from"] == "tech_world_pc"
    assert replied[0]["reply"]["when"] == "Left within past 6 months"
    assert replied[0]["reply"]["comment"].startswith("Thank you so much for the amazing feedback!")
    assert replied[0]["image"].startswith("https://i.ebayimg.com/")


def test_feedback_past_the_end_and_unknown_user():
    page = P.parse_feedback(fixture("feedback_past_end.html"), "onlyonedeal", 5000, 25)
    assert page["feedback"] == [] and page["pagination"]["has_next"] is False and page["feedback_score"] == 45497
    unknown = P.parse_feedback(fixture("feedback_unknown_user.html"), "zzqqxx", 1, 25)
    assert unknown["feedback"] == [] and unknown["feedback_score"] is None and unknown["ratings"] is None


# ---- products ---------------------------------------------------------------------------

def test_product(product):
    assert product["product_id"] == "12072564491"
    assert product["title"] == "Apple iPhone 15 Pro - 256 GB - Blue Titanium (Unlocked)"
    assert product["link"] == "https://www.ebay.com/p/12072564491"
    assert product["brand"] == "Apple" and product["model"] == "Apple iPhone 15 Pro"
    assert len(product["images"]) == 5
    assert [c["name"] for c in product["categories"]] == ["Electronics", "Cell Phones & Accessories", "Cell Phones & Smartphones"]
    assert product["categories"][-1]["category_id"] == "9355"
    assert product["rating"] == 4.7 and product["ratings_count"] == 12
    assert product["rating_histogram"][0] == {"stars": 5, "count": 11}
    assert {"name": "Long battery life", "percent": 83} in product["review_highlights"]
    assert {"section": "Product Identifiers", "name": "eBay Product ID (ePID)", "value": "12072564491"} in product["details"]
    assert product["description"].startswith("Internal 128GB 8GB RAM")


def test_product_offer_listings_and_reviews(product):
    offer = product["featured_offer"]
    assert offer["price"] == {"amount": 779.99, "currency": "USD"} and offer["condition"] == "New"
    assert offer["seller"] == {"username": "belcom_cell", "feedback_score": 757, "feedback_percent": 98.1}
    assert len(product["listings"]) == 55
    listing = product["listings"][0]
    assert listing["item_id"] == "267859608173" and listing["link"] == "https://www.ebay.com/itm/267859608173"
    assert listing["price"] == {"amount": 391, "currency": "USD"} and listing["condition"] == "Pre-Owned"
    assert listing["shipping"]["is_free"] is True
    review = product["reviews"][0]
    assert review["author"]["username"] == "leerhh" and review["rating"] == 5.0 and review["date"] == "2024-11-22"
    assert review["is_verified_purchase"] is True


def test_product_identifiers():
    product = P.parse_product(fixture("product_2255387644.html"), "2255387644")
    assert product["mpn"] == "PDKB400B" and product["gtin"] == "4939761301582" and product["upc"] == "4939761301582"
    assert len(product["listings"]) == 3 and product["listings"][0]["shipping"]["amount"] == 44.94
    assert product["description"] is None


def test_product_unknown_page_carries_no_product():
    product = P.parse_product(fixture("product_unknown.html"), "99999999999991")
    assert product["title"] is None and product["listings"] == [] and product["details"] == []


def test_product_reviews():
    page = P.parse_product_reviews(fixture("product_reviews_12072564491.html"), "12072564491", 1)
    assert page["title"] == "Apple iPhone 15 Pro - 256 GB - Blue Titanium (Unlocked)"
    assert page["rating"] == 4.7 and page["ratings_count"] == 12
    assert page["rating_histogram"] == [{"stars": 5, "count": 11}, {"stars": 4, "count": 0}, {"stars": 3, "count": 0},
                                        {"stars": 2, "count": 0}, {"stars": 1, "count": 1}]
    assert page["review_highlights"][0] == {"name": "Good value", "percent": 100}
    assert len(page["reviews"]) == 10
    assert page["pagination"] == {"page": 1, "items_per_page": 10, "has_next": True, "total_pages": 2, "total_count": 12}
    review = page["reviews"][0]
    assert review["title"] == "Good value as long as you're not expecting it to be new."
    assert review["rating"] == 5.0 and review["date"] == "2024-11-22"
    assert review["author"] == {"username": "leerhh", "link": "https://www.ebay.com/usr/leerhh"}
    assert review["is_verified_purchase"] is True and review["sold_by"] == "directauth"
    assert review["helpful_votes"] == 1 and review["label"] == "Top favorable review"


def test_product_reviews_past_the_end_and_unknown():
    page = P.parse_product_reviews(fixture("product_reviews_past_end.html"), "12072564491", 999)
    assert page["reviews"] == [] and page["pagination"]["has_next"] is False and page["ratings_count"] == 12
    unknown = P.parse_product_reviews(fixture("product_reviews_unknown.html"), "99999999999991", 1)
    assert unknown["reviews"] == [] and unknown["ratings_count"] is None and unknown["pagination"]["total_count"] is None
