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

The other countries' sites (captured 2026-12-09, each through exits of its
own country; see "other countries' sites" below): search pages of
www.ebay.co.uk and www.ebay.de (the `li.su-item-card` layout, German auctions
too), www.ebay.fr and www.ebay.it; one item page each of the four; German and
French feedback profiles and store About pages; a French product page and its
reviews; the category pages of www.ebay.ca (links to searches) and
www.ebay.co.uk (browse nodes without ids); the French not-found pages.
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


# ---- other countries' sites ------------------------------------------------------------
# Fixtures captured 2026-12-09, each through exits of its own country (the search, seller,
# feedback, product and category pages without their scripts and styles; item pages whole):
# www.ebay.co.uk and www.ebay.de in the `li.su-item-card` result layout, www.ebay.fr and
# www.ebay.it in `li.s-card`.

from ebay import lang  # noqa: E402


@pytest.mark.parametrize("text, value", [
    ("1,299.99", 1299.99), ("1.299,99", 1299.99), ("1 299,99", 1299.99), ("1 299,99", 1299.99),
    ("24,000", 24000), ("3.300", 3300), ("436 616", 436616), ("185,966", 185966), ("4.9", 4.9), ("4,9", 4.9),
    ("99,7% d'évaluations positives", 99.7), ("EUR 12,34", 12.34), ("0", 0), ("1.234.567", 1234567), ("none", None),
])
def test_number_reads_every_notation(text, value):
    assert lang.number(text) == value


@pytest.mark.parametrize("text, value", [
    ("45.4K", 45400), ("45,4K", 45400), ("279,1K", 279100), ("966.936", 966936), ("11+ sold", 11), ("167 mila", 167000),
    ("7,2 mil seguidores", 7200), ("882 224 objets vendus", 882224), ("2,4 Mio. Artikel verkauft", 2400000),
    ("1,7 Tsd.", 1700), ("(4 product ratings)", 4), ("12 members", 12), ("", None),
])
def test_count_reads_rounded_counts(text, value):
    assert lang.count(text) == value


@pytest.mark.parametrize("text, value", [
    ("Mar 04, 2004", "2004-03-04"), ("04 Mar, 2004", "2004-03-04"), ("Mar-03-04", "2004-03-03"), ("04-Mar-04", "2004-03-04"),
    ("24 août 2011", "2011-08-24"), ("28 juin 2017", "2017-06-28"), ("14 juil. 2020", "2020-07-14"),
    ("04 mar 2004", "2004-03-04"), ("27.09.00", "2000-09-27"), ("4. Dez. 2026", "2026-12-04"),
    ("Last updated on Dec 01, 2026 10:12:13 PST", "2026-12-01"), ("2026-12-09T10:00:00Z", "2026-12-09"), ("soon", None),
])
def test_date_reads_every_site_form(text, value):
    assert lang.date(text) == value


def test_month_year_in_any_language():
    assert lang.month_year("Joined Mar 2004") == "2004-03"
    assert lang.month_year("Membre depuis Aug 2011") == "2011-08"
    assert lang.month_year("Su eBay da: Oct 2018") == "2018-10"
    assert lang.month_year("Usually responds within 24 hours") is None


@pytest.mark.parametrize("text, currency, expected", [
    ("£19.99", "GBP", {"amount": 19.99, "currency": "GBP"}),
    ("EUR 36,89", "EUR", {"amount": 36.89, "currency": "EUR"}),
    ("34,84 EUR", "EUR", {"amount": 34.84, "currency": "EUR"}),
    ("1.299,00 EUR", "EUR", {"amount": 1299, "currency": "EUR"}),
    ("38,99 €", "EUR", {"amount": 38.99, "currency": "EUR"}),
    ("C $612.78", "CAD", {"amount": 612.78, "currency": "CAD"}),
    ("AU $719.05", "AUD", {"amount": 719.05, "currency": "AUD"}),
    ("$29.99", "AUD", {"amount": 29.99, "currency": "AUD"}),               # a bare $ is the site's own dollar
    ("$29.99", "USD", {"amount": 29.99, "currency": "USD"}),
    ("US $698,99", "EUR", {"amount": 698.99, "currency": "USD"}),
    ("USD15,95", "EUR", {"amount": 15.95, "currency": "USD"}),
    ("US $60,55 (circa EUR 55,73) eBay International Shipping", "EUR", {"amount": 55.73, "currency": "EUR"}),
])
def test_money_in_each_site_notation(text, currency, expected):
    assert P.money(text, currency) == expected


def test_refs_sites_and_links():
    assert set(refs.SITES) == {"US", "UK", "DE", "FR", "IT", "ES", "CA", "AU"}
    assert refs.site(None) is refs.site("US") is refs.site("") and refs.site("gb") is refs.site("UK")
    assert refs.site("DE").origin == "https://www.ebay.de" and refs.site("DE").currency == "EUR"
    assert refs.site("UK").exit == "gb" and refs.site("UK").country_id == "3"
    assert refs.item_link("1") == "https://www.ebay.com/itm/1"
    assert refs.item_link("1", "UK") == "https://www.ebay.co.uk/itm/1"
    assert refs.product_link("2", "AU") == "https://www.ebay.com.au/p/2"
    assert refs.user_link("a b", "FR") == "https://www.ebay.fr/usr/a%20b"
    assert refs.feedback_link("x", "IT") == "https://www.ebay.it/fdbk/feedback_profile/x"
    assert refs.site_of("https://www.ebay.de/sch/i.html?_nkw=x") is refs.site("DE")
    assert refs.site_of("https://www.ebay.com/itm/1") is refs.site("US") and refs.site_of("") is refs.site("US")
    assert refs.category_link_id("https://www.ebay.ca/sch/i.html?_fsrp=1&_sacat=34") == "34"
    assert refs.category_link_id("https://www.ebay.co.uk/b/bn_1838652") is None
    for site in refs.SITES.values():
        import re as _re
        assert _re.fullmatch(site.postal_re, site.postal_code), site.country


def by_id(result, item_id):
    return next(i for i in result["items"] if i["item_id"] == item_id)


@pytest.fixture(scope="module")
def uk_search():
    return P.parse_search(fixture("uk_search_keyboard.html"), 1, 60, "UK")


@pytest.fixture(scope="module")
def de_search():
    return P.parse_search(fixture("de_search_keyboard.html"), 1, 60, "DE")


@pytest.fixture(scope="module")
def fr_search():
    return P.parse_search(fixture("fr_search_keyboard.html"), 1, 60, "FR")


@pytest.fixture(scope="module")
def it_search():
    return P.parse_search(fixture("it_search_keyboard.html"), 1, 60, "IT")


def test_uk_search_reads_the_item_card_layout(uk_search):
    assert len(uk_search["items"]) == 60 and uk_search["is_total_estimated"] is True
    assert uk_search["pagination"] == {"page": 1, "items_per_page": 60, "has_next": True, "total_pages": 100,
                                       "total_count": 24000}
    assert {i["price"]["currency"] for i in uk_search["items"]} == {"GBP"}
    assert all(i["link"] == f"https://www.ebay.co.uk/itm/{i['item_id']}" for i in uk_search["items"])
    assert all(i["seller"] and i["condition"] and i["shipping"] and i["title"] for i in uk_search["items"])
    first = uk_search["items"][0]
    assert first["item_id"] == "197859327261" and first["condition"] == "Brand new" and first["sold_count"] == 90
    assert first["price"] == {"amount": 19.99, "currency": "GBP", "max_amount": None}
    assert first["shipping"] == {"amount": 0, "currency": "GBP", "is_free": True, "text": "Free delivery in 2 days"}
    assert first["seller"] == {"username": "justopeshop", "feedback_percent": 99.6, "feedback_count": 444600,
                               "is_top_rated": True, "store_link": None}
    assert first["notes"] == ["Get it by Fri 11 Dec", "Click & Collect"] and first["has_buy_it_now"] is True


def test_uk_search_card_kinds(uk_search):
    coupon = by_id(uk_search, "800004209640")
    assert coupon["coupon_price"] == {"amount": 22.49, "currency": "GBP"}
    assert coupon["original_price"] == {"amount": 74.86, "currency": "GBP"}        # not the "(£29.99/Unit)" beside it
    assert coupon["shipping"] == {"amount": 2.99, "currency": "GBP", "is_free": False, "text": "+£2.99 next day delivery"}
    assert coupon["product"] == {"product_id": "9047397483", "link": "https://www.ebay.co.uk/p/9047397483",
                                 "rating": 4.5, "ratings_count": 4}
    assert coupon["labels"] == ["Last one"] and coupon["sold_count"] == 11
    auction = by_id(uk_search, "128232787616")
    assert auction["is_auction"] is True and auction["bid_count"] == 0
    assert auction["time_left"] == "2h 34m left" and auction["ends"] == "Wed, 02:25"
    assert auction["price"]["amount"] == 26.69 and auction["has_buy_it_now"] is True     # the bid; it can be bought now too
    assert auction["condition"] == "Opened – never used"
    assert by_id(uk_search, "137349374628")["price"] == {"amount": 38.69, "currency": "GBP", "max_amount": 50.39}
    assert by_id(uk_search, "198636923132")["watchers"] == 11
    assert by_id(uk_search, "389163112792")["accepts_offers"] is True
    assert [f["name"] for f in uk_search["filters"] if f["is_aspect"]][:3] == ["Connectivity", "Type", "Brand"]
    assert uk_search["categories"][0] == {"category_id": "58058", "name": "Computers/Tablets & Networking"}


def test_de_search_reads_german_cards(de_search):
    assert len(de_search["items"]) == 60 and de_search["pagination"]["total_count"] == 3300
    assert de_search["is_total_estimated"] is True                       # "3.300 + Ergebnisse"
    assert {i["price"]["currency"] for i in de_search["items"]} == {"EUR"}
    assert all(i["link"].startswith("https://www.ebay.de/itm/") and i["seller"] and i["condition"] for i in de_search["items"])
    first = de_search["items"][0]
    assert first["condition"] == "Neu" and "Gewerblich" in first["notes"]             # "Neu · Gewerblich"
    assert first["price"] == {"amount": 36.89, "currency": "EUR", "max_amount": 44.09}
    assert first["original_price"] == {"amount": 48.99, "currency": "EUR"}
    assert first["shipping"] == {"amount": 0, "currency": "EUR", "is_free": True, "text": "Gratis 2-3 Tage Lieferung"}
    assert first["has_buy_it_now"] is True
    coupon = by_id(de_search, "407310044582")
    assert coupon["coupon_price"] == {"amount": 78.26, "currency": "EUR"} and coupon["has_free_returns"] is True
    far = by_id(de_search, "860194524635")
    assert far["location"] == "Italien" and far["condition"] == "Neu (Sonstige)"
    assert far["shipping"] == {"amount": 7.99, "currency": "EUR", "is_free": False, "text": "+EUR 7,99 Lieferung"}
    auction = by_id(de_search, "366867820462")
    assert auction["is_auction"] is True and auction["bid_count"] == 0
    assert auction["time_left"] == "Noch 6 T 3 Std" and auction["ends"] == "Di, 03:21"
    assert by_id(de_search, "298666433212")["watchers"] == 3 and by_id(de_search, "406013591138")["sold_count"] == 40
    assert any(i["accepts_offers"] for i in de_search["items"])
    counts = [v["count"] for f in de_search["filters"] for v in f["values"] if v["count"] is not None]
    assert counts and all(isinstance(c, int) for c in counts)            # "(3.392)" is 3392, not 3.392
    assert [f["name"] for f in de_search["filters"] if f["is_aspect"]][:2] == ["Tastatursprache", "Konnektivität"]
    # a pick-up notice names the delivery too: it is a note, the delivery line stays the shipping
    assert any("Lieferung an Abholstation möglich" in i["notes"] for i in de_search["items"])


def test_de_auction_page():
    result = P.parse_search(fixture("de_search_auctions.html"), 2, 60, "DE")
    assert result["items"] and all(i["is_auction"] and i["bid_count"] is not None and i["time_left"] for i in result["items"])
    assert by_id(result, "327491856016")["bid_count"] == 1 and by_id(result, "327491856016")["location"] == "Italien"


def test_fr_search_reads_french_cards(fr_search):
    assert len(fr_search["items"]) == 60 and fr_search["is_total_estimated"] is False
    assert fr_search["pagination"]["total_count"] == 256 and fr_search["pagination"]["total_pages"] == 5
    assert {i["price"]["currency"] for i in fr_search["items"]} == {"EUR"}
    assert all(i["link"].startswith("https://www.ebay.fr/itm/") and i["seller"] and i["condition"] for i in fr_search["items"])
    first = fr_search["items"][0]
    assert first["condition"] == "Occasion" and first["notes"][0] == "Pro"            # "Occasion |" "Pro"
    assert first["price"] == {"amount": 130, "currency": "EUR", "max_amount": None}
    assert first["shipping"] == {"amount": 20, "currency": "EUR", "is_free": False, "text": "+20,00 EUR pour la livraison"}
    assert first["seller"] == {"username": "rethrow", "feedback_percent": 99.2, "feedback_count": 951,
                               "is_top_rated": False, "store_link": None}
    abroad = by_id(fr_search, "198846254764")
    assert abroad["location"] == "Royaume-Uni" and abroad["condition"] == "Neuf"
    assert abroad["subtitle"] == "Pas des frais extra de douane ou d'importation"
    assert abroad["shipping"] == {"amount": 0, "currency": "EUR", "is_free": True, "text": "Livraison gratuite"}
    assert by_id(fr_search, "364489853886")["coupon_price"] == {"amount": 15.01, "currency": "EUR"}
    assert by_id(fr_search, "317055958627")["price"]["max_amount"] == 58.99
    assert by_id(fr_search, "317055958627")["watchers"] == 13 and by_id(fr_search, "317055958627")["has_free_returns"] is True
    assert by_id(fr_search, "177464563206")["seller"]["feedback_count"] == 177500      # "(177,5K)"
    assert any(i["accepts_offers"] for i in fr_search["items"])
    assert all("point de retrait" not in (i["shipping"] or {}).get("text", "") for i in fr_search["items"])


def test_it_search_reads_italian_cards(it_search):
    assert len(it_search["items"]) == 60
    assert it_search["pagination"]["total_count"] == 25000 and it_search["is_total_estimated"] is True   # "Più di 25.000 risultati"
    first = it_search["items"][0]
    assert first["condition"] == "Nuovo" and first["location"] == "Spagna" and first["link"].startswith("https://www.ebay.it/")
    assert first["shipping"] == {"amount": 12, "currency": "EUR", "is_free": False, "text": "+EUR 12,00 per la consegna"}
    ranged = by_id(it_search, "237182447402")
    assert ranged["price"] == {"amount": 67.59, "currency": "EUR", "max_amount": 68.15}
    assert ranged["original_price"] == {"amount": 79.74, "currency": "EUR"}
    assert ranged["shipping"]["is_free"] is True and ranged["shipping"]["text"] == "Consegna gratuita"
    assert by_id(it_search, "188580403666")["coupon_price"] == {"amount": 89.99, "currency": "EUR"}
    assert by_id(it_search, "117510141782")["watchers"] == 11                          # "Osservato da 11 utenti"
    assert by_id(it_search, "116009229386")["sold_count"] == 6 and by_id(it_search, "116009229386")["has_free_returns"] is True
    assert any(i["accepts_offers"] for i in it_search["items"]) and all(i["has_buy_it_now"] for i in it_search["items"])


def test_the_us_page_is_read_the_same_with_and_without_a_country():
    html = fixture("search_keyboard.html")
    assert P.parse_search(html, 1, 60) == P.parse_search(html, 1, 60, "US")
    html = fixture("item_156831672234.html")
    assert P.parse_item(html, "156831672234") == P.parse_item(html, "156831672234", country="US")


def test_uk_item():
    item = P.parse_item(fixture("uk_item_314606736369.html"), "314606736369", country="UK")
    assert item["link"] == "https://www.ebay.co.uk/itm/314606736369" and item["marketplace"] == "EBAY_GB"
    assert item["title"] == "ROYAL KLUDGE RK61 Wireless Mechanical Keyboard 2.4Ghz/BT5.0/USB-C White-Red RGB"   # no <wbr/>
    assert item["price"]["amount"] == 39 and item["price"]["currency"] == "GBP" and item["price_unit"] == "each"
    assert item["condition"] == "New" and item["availability"] == "More than 10 available" and item["sold_count"] == 188
    assert item["watchers"] == 105 and item["last_updated"] == "2026-11-30"
    shipping = item["shipping"]                          # the row is labelled "Postage:" there: read by its key
    assert shipping["summary"] == "Free delivery in 2-3 days - Arrives by Christmas"
    assert shipping["cost"] == {"amount": 0, "currency": "GBP"} and shipping["is_free"] is True
    assert shipping["delivery"] == "Estimated between Fri, 11 Dec and Sat, 12 Dec to SE100AA"
    assert shipping["delivery_zip_code"] == "SE100AA" and shipping["item_location"] == "Robertsbridge, United Kingdom"
    assert shipping["notes"] == ["Click & Collect - Select store at checkout."]
    assert item["returns"]["is_accepted"] is True and item["returns"]["summary"].startswith("14 days return.")
    seller = item["seller"]
    assert seller["username"] == "begoodiesuk" and seller["feedback_percent"] == 99.6 and seller["feedback_score"] == 36903
    assert seller["items_sold"] == 85000 and seller["member_since"] == "2020-03" and seller["has_store"] is True
    feedback = item["seller_feedback"]
    assert feedback["total_count"] == 38497 and feedback["this_item_count"] == 58 and len(feedback["this_item"]) == 8


def test_de_item():
    item = P.parse_item(fixture("de_item_147318679771.html"), "147318679771", country="DE")
    assert item["link"] == "https://www.ebay.de/itm/147318679771" and item["marketplace"] == "EBAY_DE"
    assert item["price"] == {"amount": 43.55, "max_amount": 52.33, "currency": "EUR", "original_amount": None,
                             "original_currency": None}
    assert item["condition"] == "Neu" and item["availability"] == "Mehr als 10 verfügbar" and item["sold_count"] == 7
    assert item["watchers"] == 10 and item["last_updated"] == "2026-09-01" and item["variations"]["variants"]
    shipping = item["shipping"]
    assert shipping["summary"] == "Gratis 1-2 Tage Lieferung - Rechtzeitig zu Weihnachten"
    assert shipping["cost"] == {"amount": 0, "currency": "EUR"} and shipping["is_free"] is True
    assert shipping["delivery"].startswith("Lieferung zwischen") and shipping["delivery_zip_code"] == "60313"
    assert shipping["item_location"] == "Bremen, Deutschland"
    assert shipping["notes"] == ["Lieferung an Abholstation möglich"]
    assert item["returns"]["is_accepted"] is True and item["returns"]["days"] == 30
    assert item["returns"]["summary"].startswith("30 Tage Rückgabe.") and "Widerrufsrecht" not in item["returns"]["summary"]
    seller = item["seller"]
    assert seller["username"] == "attackshark" and seller["feedback_percent"] == 99.6 and seller["feedback_score"] == 21083
    assert seller["items_sold"] == 70169 and seller["member_since"] == "2011-07"
    feedback = item["seller_feedback"]
    assert feedback["total_count"] == 22079 and feedback["this_item_count"] == 5 and len(feedback["this_item"]) == 5
    assert item["condition_description"].endswith("Weitere Einzelheiten im Angebot des Verkäufers.")   # the link after it is cut
    assert [c["category_id"] for c in item["categories"]][1:] == ["58058", "3676", "33963"]


def test_fr_item():
    item = P.parse_item(fixture("fr_item_177465293225.html"), "177465293225", country="FR")
    assert item["link"] == "https://www.ebay.fr/itm/177465293225" and item["marketplace"] == "EBAY_FR"
    assert item["price"]["amount"] == 30.99 and item["price"]["currency"] == "EUR"
    assert item["condition"] == "Occasion" and item["availability"] == "2 disponibles" and item["sold_count"] is None
    shipping = item["shipping"]
    assert shipping["summary"] == "Livraison gratuite - Recevez-le avant Noël" and shipping["is_free"] is True
    assert shipping["cost"] == {"amount": 0, "currency": "EUR"}
    assert shipping["delivery"] == "Recevoir l'objet entre le Mon 14 Dec et le Fri 18 Dec à 75001"
    assert shipping["delivery_zip_code"] == "75001" and shipping["item_location"] == "Rotenburg, Allemagne"
    assert item["returns"]["summary"] == "Retours non acceptés" and item["returns"]["is_accepted"] is False
    seller = item["seller"]
    assert seller["username"] == "bit-electronix" and seller["feedback_percent"] == 99.7      # "99,7% d'évaluations positives"
    assert seller["feedback_score"] == 177526 and seller["items_sold"] == 436616 and seller["member_since"] == "2009-01"
    feedback = item["seller_feedback"]               # one list, no tabs, on this site
    assert feedback["total_count"] == 185966 and feedback["this_item"] == [] and len(feedback["all_items"]) == 8
    assert feedback["all_items"][0]["item"]["link"].startswith("https://www.ebay.fr/itm/")
    assert item["last_updated"] == "2026-07-22" and item["seller_notes"].startswith("État : Très bon")


def test_it_item_priced_in_another_currency():
    item = P.parse_item(fixture("it_item_117510141782.html"), "117510141782", country="IT")
    assert item["link"] == "https://www.ebay.it/itm/117510141782" and item["marketplace"] == "EBAY_US"
    assert item["price"]["amount"] == 162.69 and item["price"]["currency"] == "EUR"
    assert item["price"]["original_amount"] == 176.75 and item["price"]["original_currency"] == "USD"
    shipping = item["shipping"]
    assert shipping["summary"] == "US $60,55 (circa EUR 55,73) eBay International Shipping"
    assert shipping["cost"] == {"amount": 55.73, "currency": "EUR"} and shipping["is_free"] is False
    assert shipping["delivery_zip_code"] == "39046" and shipping["item_location"] == "Layton, UT, Stati Uniti"
    assert shipping["import_fees"] == "Importo stimato: EUR 6,09"
    assert item["availability"] == "2 disponibili" and item["sold_count"] == 1 and item["watchers"] == 11
    assert item["seller"]["feedback_percent"] == 99.7 and item["seller"]["items_sold"] == 16000   # "16 mila oggetti venduti"
    assert item["returns"]["is_accepted"] is True and item["payment_methods"][:2] == ["PayPal", "Google Pay"]


def test_de_feedback_profile():
    page = P.parse_feedback(fixture("de_feedback_koka_shop.html"), "koka.shop", 1, 25, "DE")
    assert page["link"] == "https://www.ebay.de/fdbk/feedback_profile/koka.shop"
    assert page["feedback_score"] == 966943 and page["positive_feedback_percent"] == 99.5
    assert page["member_since"] == "2000-09-27" and page["country"] == "Deutschland" and page["is_top_rated"] is True
    assert page["ratings"]["positive"] == {"last_month": 5575, "last_6_months": 42032, "last_12_months": 104794}
    assert page["ratings"]["negative"]["last_12_months"] == 545
    assert page["detailed_ratings"][0] == {"name": "Genaue Beschreibung", "rating": 4.9, "ratings_count": 27677}
    assert page["revised_feedback_count"] == 408 and page["automated_feedback_count"] == 67415
    assert page["pagination"]["total_count"] == 1075452 and page["pagination"]["has_next"] is True
    row = page["feedback"][0]
    assert len(page["feedback"]) == 25 and row["rating"] == "positive" and row["is_verified_purchase"] is True
    assert row["from"] == {"role": "buyer", "username": "2***2", "feedback_score": 102}
    assert row["item"]["item_id"] == "377624946576" and row["item"]["link"] == "https://www.ebay.de/itm/377624946576"
    assert row["item"]["price"] == {"amount": 20.82, "currency": "EUR"} and row["when"] == "Letzter Monat"


def test_fr_feedback_profile():
    page = P.parse_feedback(fixture("fr_feedback_rarewaves.html"), "rarewaves-europe", 1, 25, "FR")
    assert page["feedback_score"] == 279169 and page["positive_feedback_percent"] == 98.1
    assert page["member_since"] == "2011-08-24" and page["country"] == "Royaume-Uni" and page["is_top_rated"] is True
    assert page["ratings"]["neutral"] == {"last_month": 49, "last_6_months": 213, "last_12_months": 609}
    assert page["revised_feedback_count"] == 83 and page["automated_feedback_count"] == 178
    assert page["pagination"]["total_count"] == 356405
    row = page["feedback"][0]
    assert row["from"] == {"role": "buyer", "username": "1***r", "feedback_score": 1} and row["is_verified_purchase"] is True
    assert row["item"]["item_id"] == "188816593028" and row["item"]["title"].endswith("CD NUOVO")     # "(n°188816593028)"
    assert row["item"]["price"] == {"amount": 21.59, "currency": "EUR"} and row["when"] == "6 derniers mois"


def test_de_and_fr_seller_pages():
    seller = P.parse_seller(fixture("de_seller_store_kokashopme_about.html"), "https://www.ebay.de/str/kokashopme", "DE")
    assert seller["username"] == "koka.shop" and seller["store_slug"] == "kokashopme" and seller["has_store"] is True
    assert seller["link"] == "https://www.ebay.de/str/kokashopme" and seller["location"] == "Deutschland"
    assert seller["member_since"] == "2000-09-28" and seller["positive_feedback_percent"] == 99.5
    assert seller["items_sold"] == 2400000 and seller["followers"] == 39186          # "2,4 Mio. Artikel verkauft"
    assert seller["feedback_link"] == "https://www.ebay.de/fdbk/feedback_profile/koka.shop"
    seller = P.parse_seller(fixture("fr_seller_store_rarewaves_about.html"), "https://www.ebay.fr/str/rarewavesoutleteurope", "FR")
    assert seller["username"] == "rarewaves-europe" and seller["location"] == "Royaume-Uni"
    assert seller["member_since"] == "2011-08-24" and seller["positive_feedback_percent"] == 98.1      # "24 août 2011", "98,1 %"
    assert seller["items_sold"] == 882224 and seller["followers"] == 45063 and seller["is_top_rated"] is True


def test_fr_product_and_its_reviews():
    product = P.parse_product(fixture("fr_product_805271460.html"), "805271460", "FR")
    assert product["link"] == "https://www.ebay.fr/p/805271460" and product["title"] == "KLIM K851 Clavier Mécanique RGB - Noir (AZERTY)"
    assert product["rating"] == 5.0 and product["ratings_count"] == 2 and product["upc"] == "0788012515513"
    assert [c["category_id"] for c in product["categories"]][1:] == ["58058", "3676", "33963"]
    listing = product["listings"][0]                 # the listings grid, found by its class
    assert len(product["listings"]) == 2 and listing["link"] == "https://www.ebay.fr/itm/177464563206"
    assert listing["price"] == {"amount": 38.99, "currency": "EUR"} and listing["condition"] == "Occasion"
    assert listing["shipping"] == {"amount": 0, "currency": "EUR", "is_free": True, "text": "Livraison gratuite"}
    assert product["featured_offer"]["price"] == {"amount": 38.99, "currency": "EUR"}
    assert product["featured_offer"]["seller"] == {"username": "bit-electronix", "feedback_score": 177526, "feedback_percent": 99.7}
    review = product["reviews"][0]
    assert review["date"] == "2017-06-28" and review["is_verified_purchase"] is True and review["condition"] == "Neuf"
    assert review["author"]["link"].startswith("https://www.ebay.fr/usr/")
    reviews = P.parse_product_reviews(fixture("fr_product_reviews_805271460.html"), "805271460", 1, "FR")
    assert reviews["rating"] == 5.0 and reviews["ratings_count"] == 2 and reviews["pagination"]["total_count"] == 1
    assert reviews["rating_histogram"][0] == {"stars": 5, "count": 2}
    row = reviews["reviews"][0]
    assert row["date"] == "2017-06-28" and row["is_verified_purchase"] is True and row["condition"] == "neuf"
    assert row["sold_by"] and reviews["review_highlights"][0] == {"name": "Bonne conception", "percent": 100}


def test_categories_of_the_canadian_and_uk_sites():
    tops = P.parse_categories(fixture("ca_categories_all.html"), "CA")      # links to searches: ...?_sacat=<id>
    assert len(tops) == 35 and tops[0]["name"] == "Collectibles" and tops[0]["category_id"] == "1"
    assert tops[0]["children"][0] == {"category_id": "34", "name": "Advertising - Collectibles",
                                      "link": "https://www.ebay.ca/sch/i.html?_fsrp=1&_sacat=34"}
    assert all(child["category_id"] for top in tops for child in top["children"])
    tops = P.parse_categories(fixture("uk_categories_all.html"), "UK")      # browse nodes alone: no category ids
    assert len(tops) == 12 and tops[0]["name"] == "Motors" and tops[0]["category_id"] is None
    assert tops[0]["children"][0] == {"category_id": None, "name": "Vehicle Parts & Accessories",
                                      "link": "https://www.ebay.co.uk/b/bn_1838652"}
    assert sum(len(top["children"]) for top in tops) > 500


def test_spanish_card_lines():
    """The lines of www.ebay.es result cards (live answer, 2026-12-09), read by the Spanish words."""
    site, words = refs.site("ES"), lang.words("es")
    assert P._seller_line("attackshark 99,6% positivo(s) (21K)", words) == ("attackshark", 99.6, 21000)
    assert P._seller_line("koka.shop 99,5% positivo(s) (966,9K)", words) == ("koka.shop", 99.5, 966900)
    card = P._new_card("1", "t", "l", None, 1)
    card["price"] = {"amount": 95, "currency": "EUR", "max_amount": None}
    P._read_lines(card, [["¡Cómpralo ya!"], ["o Mejor oferta"], ["+ 5,00 EUR de envío"], ["de China"], ["Más de 15 seguidores"],
                         ["7 vendidos"], ["Último"], ["Casi no quedan"], ["Devoluciones gratis"], ["Vendedor profesional"]],
                  site, words)
    assert card["has_buy_it_now"] is True and card["accepts_offers"] is True and card["has_free_returns"] is True
    assert card["shipping"] == {"amount": 5, "currency": "EUR", "is_free": False, "text": "+ 5,00 EUR de envío"}
    assert card["location"] == "China" and card["watchers"] == 15 and card["sold_count"] == 7
    assert card["labels"] == ["Último", "Casi no quedan"] and card["notes"] == ["Vendedor profesional"]
    free = P._shipping("Envío gratis", site, words)
    assert free == {"amount": 0, "currency": "EUR", "is_free": True, "text": "Envío gratis"}


def test_the_us_search_line_from_a_price_with_coupon_is_a_promotion_not_a_place():
    """www.ebay.ca prints "from China" for where an item is; "From $153.29 with coupon" is a promotion."""
    result = P.parse_search(fixture("search_necklace_rail_div.html"), 1, 60)
    assert result["items"][0]["promotions"] == ["From $153.29 with coupon"] and result["items"][0]["location"] != "$153.29 with coupon"
    card = P._new_card("1", "t", "l", None, 1)
    P._read_lines(card, [["from China"], ["From $50.99 with coupon"]], refs.site("CA"), lang.words("en"))
    assert card["location"] == "China" and card["promotions"] == ["From $50.99 with coupon"]


def test_a_store_with_a_response_time_row_keeps_its_seller_name():
    """Some stores print a fourth About row ("Antwortzeit: innerhalb 6 Stunden"): the rows are told by their labels."""
    seller = P.parse_seller(fixture("de_seller_store_wuerstchentheke_about.html"), "https://www.ebay.de/str/wuerstchentheke", "DE")
    assert seller["username"] == "wuerstchentheke" and seller["location"] == "Deutschland"
    assert seller["member_since"] == "2003-08-28" and seller["feedback_link"].endswith("/fdbk/feedback_profile/wuerstchentheke")
    for language, labels in (("de", ("Standort:", "Angemeldet seit:", "Verkäufer:")), ("fr", ("Lieu :", "Membre depuis :", "Vendeur :")),
                             ("it", ("Luogo:", "Utente dal:", "Venditore:")), ("es", ("Ubicación:", "Usuario desde:", "Vendedor:")),
                             ("en", ("Location:", "Member since:", "Seller:"))):
        table = lang.words(language).table("info")
        assert [table[label.rstrip(": \u00a0").lower()] for label in labels] == ["location", "member_since", "seller"]
