"""HTML / JSON -> clean dicts for every /ebay/* endpoint. Pure functions, no I/O.

Every parse_* takes `country`: the eBay site the page is from (ebay/refs.py
SITES; None = the US site). The sites share one page structure; what differs
is the language of the text, the number and date notation, the currency and
the links. So a fact is read from the structure wherever the structure names
it (a class, the order of rows, the item state's own keys), and from the
words of the site's language only where a line of text is all there is
(ebay/lang.py). Fixtures of the other sites: 2026-12-09, each through exits
of its own country.

What eBay serves (fixtures captured 2026-12-01 through US exits, ebay/fixtures/):

  * search pages (/sch/i.html): server-rendered cards (`li.s-card`; on
    www.ebay.co.uk and www.ebay.de, 2026-12-09, `li.su-item-card`: the same
    facts in other elements, both are read), the rounded total ("57,000+
    results"), the filter rail with counts, the pager. Cards after a "Results matching fewer words" notice are not
    results of the search and are left out; so are the "Shop on eBay"
    placeholder cards (item id 123456). The "Sponsored" label is scrambled
    on every card, so it is not returned.
  * item pages (/itm/<id>): a state object in a script
    (`$..._C=(window.$..._C||[]).concat({...})`) whose `modules` hold the
    title, buy box, condition, pictures, item specifics, seller card,
    shipping, returns, variations, bulk prices, reviews; plus the schema.org
    product in its JSONLD module. An ended listing answers HTTP 404 with a
    sparse page of its own (title, last price, end date).
  * the seller's description: its own small page on another host.
  * store / user pages, feedback profiles, catalog product pages and
    product review pages: server-rendered HTML.
  * search suggestions: JSON.

Value conventions:
  * money   {"amount": 44.99, "currency": "USD"}; whole units, never cents.
            A price range adds "max_amount". The currency is the one printed
            beside the amount; a bare "$" is the site's own dollar.
  * dates   ISO where the site gives a full date ("Mar 04, 2004" ->
            "2004-03-04"; the item state carries ISO timestamps). What the
            site prints only as a period stays as written: a feedback row's
            "Past 6 months", a card's "6d 20h left".
  * counts  numbers; "45.4K" -> 45400, "11+ sold" -> 11, "3.300" (German)
            -> 3300, "436 616" (French) -> 436616.
  * text    what the site writes stays in its language: a condition is
            "Neu" on www.ebay.de, a delivery line "Livraison gratuite" on
            www.ebay.fr. On the sites that print the kind of seller beside
            the condition ("Neu · Gewerblich", "Neuf | Pro") the condition is
            the first part and the kind of seller a note of the card.
  * keys    snake_case; `link` not `url`; booleans as questions; a missing
            value is null, the key always present.
"""
import json
import re
from urllib.parse import parse_qsl, unquote, urlparse

import fastjson
from bs4 import BeautifulSoup, Comment

from ebay import lang, refs
from scraper_utils.dates import iso_date, iso_datetime
from scraper_utils.text import clean, html_to_text
from scraper_utils.values import first_float, first_int

# Currency signs as eBay prints them, longest first.
_CURRENCIES = (
    ("US $", "USD"), ("C $", "CAD"), ("CA $", "CAD"), ("AU $", "AUD"), ("NT$", "TWD"), ("HK$", "HKD"), ("S$", "SGD"),
    ("GBP", "GBP"), ("EUR", "EUR"), ("USD", "USD"), ("CAD", "CAD"), ("AUD", "AUD"), ("KRW", "KRW"), ("JPY", "JPY"),
    ("CHF", "CHF"), ("PLN", "PLN"), ("INR", "INR"), ("£", "GBP"), ("€", "EUR"), ("¥", "JPY"), ("₹", "INR"), ("$", "USD"),
)
_AMOUNT_RE = re.compile(r"\d{1,3}(?:[\u00a0\u202f ]\d{3})+(?:,\d+)?|\d[\d.,]*\d|\d")
_SIGNS = "|".join(re.escape(sign) for sign, _ in _CURRENCIES)
# An amount beside its currency sign, on either side: "US $49.99", "£7.99", "EUR 12,34", "12,34 EUR".
_PRICED_RE = re.compile(rf"(?:{_SIGNS})\s?(?:{_AMOUNT_RE.pattern})|(?:{_AMOUNT_RE.pattern})\s?(?:{_SIGNS})")
# The condition labels of a search card's subtitle (the filter's own labels and the short forms cards print).
_CONDITIONS = {
    "brand new", "new", "new (other)", "new with tags", "new without tags", "new with box", "new without box",
    "new with defects", "open box", "pre-owned", "used", "parts only", "for parts or not working",
    "certified - refurbished", "excellent - refurbished", "very good - refurbished", "good - refurbished",
    "seller refurbished", "refurbished", "like new", "very good", "good", "acceptable", "not specified",
    "opened – never used", "opened - never used",
}
# eBay's own conversion beside a price in another currency: "(approx US $17.51)", "(circa EUR 55,73)",
# "(environ 12,00 EUR)", "(ca. EUR 12,00)", "(aprox. 12,00 EUR)"
_APPROX_RE = re.compile(r"(?:approx\.?|circa|ca\.|environ|aprox\.?|soit)\s+(.+)$", re.I)
_PLACEHOLDER_ITEM = "123456"
_ITEM_NUMBER_RE = re.compile(r"\([^()\d]{0,6}(\d{9,14})\s*\)\s*$")
# "_oaa" rides on the link that unticks a chosen item specific
_LINK_NOISE = ("_dcat", "rt", "_from", "_trksid", "_oac", "_oaa", "_fsrp", "_blrs", "_dmd", "_odkw", "_osacat", "_pgn")
# The rail's "Recently used filters" group: the filters the session's earlier searches chose
_RECENT_FILTERS = 'input[name="su-selection-group__recentlyUsedFilters"]'


def _soup(html):
    return BeautifulSoup(html or "", "lxml")


def _text(node, sep=" "):
    """A node's text, whitespace collapsed; None when empty."""
    if node is None:
        return None
    return clean(node.get_text(sep, strip=True))


def _own_text(node):
    """The text a node holds directly, without its child elements' text."""
    if node is None:
        return None
    return clean(" ".join(s for s in node.find_all(string=True, recursive=False) if not isinstance(s, Comment)))


def money(text, default_currency="USD"):
    """"$44.99" / "US $49.99/ea" / "C $15.11" / "EUR 12,34" / "12,34 EUR" -> {"amount": 44.99, "currency": "USD"};
    no number -> None. `default_currency` is the site's own: what a bare "$" or no sign at all means there.
    Where the text holds eBay's own conversion ("C $25.00 (approx US $17.51)") the approximate amount is read."""
    text = clean(text)
    if not text:
        return None
    approx = _APPROX_RE.search(text)
    if approx and _AMOUNT_RE.search(approx.group(1)):
        text = approx.group(1)
    found = _AMOUNT_RE.search(text)
    if not found:
        return None
    amount = lang.number(found.group(0))
    if amount is None:
        return None
    currency = default_currency
    before = text[:found.start()].rstrip()
    after = text[found.end():].lstrip()
    for sign, code in _CURRENCIES:
        if before.endswith(sign) or after.startswith(sign):
            currency = default_currency if sign == "$" else code
            break
    return {"amount": int(amount) if amount == int(amount) else round(amount, 2), "currency": currency}


def _all_priced(text, default_currency="USD"):
    """Every amount of a text that stands beside a currency sign ("+£2.70 delivery in 2-3 days" ->
    the 2.70 alone), as money()."""
    return [money(match.group(0), default_currency) for match in _PRICED_RE.finditer(clean(text) or "")]


def _priced(text, default_currency="USD"):
    """The first amount of a text that stands beside a currency sign, as money(); None without one."""
    found = _all_priced(text, default_currency)
    return found[0] if found else None


def _is_amount(text, default_currency="USD"):
    """True for a text that is one amount with its currency sign and nothing else ("£74.86", "EUR 75,00")."""
    match = _PRICED_RE.fullmatch(clean(text) or "")
    return match is not None


def _query(link):
    return dict(parse_qsl(urlparse(link or "").query, keep_blank_values=True))


def _item_link(link, site=refs.SITES[refs.DEFAULT_COUNTRY]):
    """A card's tracking link -> the plain item link, on the site the page is from."""
    match = re.search(r"/itm/(?:[^/?#]+/)?(\d{9,14})", link or "")
    return refs.item_link(match.group(1), site.country) if match else None


# ---- search --------------------------------------------------------------------------------------

def _seller_line(text, words):
    """"onlyonedeal 99.6% positive (45.4K)" (the name may be missing: it then stands in the span
    before) -> (username or None, percent, count), in the site's language; anything else -> None."""
    match = re.match(rf"^(?:(\S+)\s+)?([\d.,]+)\s?% {words.pattern('positive').pattern}\s*\(([^()]+)\)$", text or "", re.I)
    if not match:
        return None
    return match.group(1), float(lang.number(match.group(2))), lang.count(match.group(3))


def _card_seller(rows, words):
    """The seller row of a card: "onlyonedeal" + "99.6% positive (45.4K)"."""
    for texts in rows:
        for i, text in enumerate(texts):
            found = _seller_line(text, words)
            if found and found[0] is None:
                username = texts[i - 1].strip() if i else None
                return {"username": username, "feedback_percent": found[1],
                        "feedback_count": found[2], "is_top_rated": False, "store_link": None}, texts
    return None, None


def _shipping(text, site=refs.SITES[refs.DEFAULT_COUNTRY], words=lang.WORDS["en"]):
    """A card's delivery line -> {amount, currency, is_free, text}."""
    is_free = bool(words.match("free", text)) or None
    cost = None if is_free else _priced(text, site.currency)
    if cost:
        return {"amount": cost["amount"], "currency": cost["currency"], "is_free": False, "text": text}
    return {"amount": 0 if is_free else None, "currency": site.currency if is_free else None,
            "is_free": bool(is_free) if is_free else None, "text": text}


def _new_card(item_id, title, link, image_link, position):
    return {
        "item_id": item_id, "title": title, "link": link, "image": image_link, "position": position,
        "condition": None, "subtitle": None, "attributes": [],
        "price": None, "original_price": None, "coupon_price": None,
        "is_auction": False, "has_buy_it_now": False, "accepts_offers": False,
        "bid_count": None, "time_left": None, "ends": None,
        "shipping": None, "location": None, "has_free_returns": False,
        "sold_count": None, "watchers": None, "listed_ago": None,
        "seller": None, "product": None, "labels": [], "promotions": [], "notes": [],
    }


def _condition_line(card, text):
    """The condition line of a card on a site that prints the kind of seller beside it
    ("Neu · Gewerblich", "Neuf | Pro"): the condition, and the kind of seller as a note."""
    parts = [part for part in re.split(r"\s*[|·]\s*", text) if part]
    if not parts:
        return
    card["condition"] = parts[0]
    card["notes"] += parts[1:]


def _read_lines(card, rows, site, words):
    """The text lines of a card (each a list of its spans' texts), told apart by the words of the
    site's language."""
    for texts in rows:
        joined = " ".join(texts)
        if (match := words.match("bids", joined)):
            card["bid_count"] = lang.count(match.group(1))
            card["is_auction"] = True
        elif words.match("buy_now", joined):
            card["has_buy_it_now"] = True
        elif words.match("best_offer", joined):
            card["accepts_offers"] = True
        elif words.match("coupon_price", joined) and len(texts) > 1 and _priced(texts[0], site.currency):
            card["coupon_price"] = money(texts[0], site.currency)
        elif (match := words.match("located", joined)):
            card["location"] = next(group for group in match.groups() if group)
        elif words.match("free_returns", joined):
            card["has_free_returns"] = True
        elif (match := words.match("sold", joined)):
            card["sold_count"] = lang.count(next(group for group in match.groups() if group))
        elif (match := words.match("watchers", joined)):
            card["watchers"] = lang.count(next(group for group in match.groups() if group))
        elif (match := words.match("listed", joined)):
            card["listed_ago"] = match.group(1)
        elif words.match("delivery", joined):
            if card["shipping"] is None:
                card["shipping"] = _shipping(joined, site, words)
            else:
                card["notes"].append(joined)
        elif words.match("promotion", joined):
            card["promotions"].append(joined)
        elif words.match("scarce", joined):
            card["labels"].append(joined)
        else:
            card["notes"].append(joined)
    if card["price"] is not None and not card["is_auction"]:
        # a fixed-price card prints "Buy It Now" or, when the seller takes offers, "or Best Offer" in
        # its place: both are bought at the price shown (the Buy It Now filter counts both)
        card["has_buy_it_now"] = True


def _price_range(texts, currency):
    """The price texts of a card ("$7.99", or "$7.99" "to" "$12.99", or one "EUR 7,99 bis EUR
    12,99") -> {amount, currency, max_amount}; None without a price."""
    found = [m for text in texts for m in _all_priced(text, currency)]
    if not found:
        found = [m for m in (money(text, currency) for text in texts) if m]
    if not found:
        return None
    price = dict(found[0])
    price["max_amount"] = found[-1]["amount"] if len(found) > 1 else None
    return price


def _timer(card, row):
    """An auction's clock ("6d 20h left", "(Sun, 10:12 AM)") -> time_left, ends; True when the row has one."""
    timer = row.select_one(".s-card__time")
    if timer is None:
        return False
    card["time_left"] = _text(timer.select_one(".s-card__time-left"))
    ends = _text(timer.select_one(".s-card__time-end"))
    card["ends"] = ends.strip("()") if ends else None
    card["is_auction"] = True
    return True


def _row_texts(row):
    """The texts of a row's own spans, the auction clock and the "·" between them left out."""
    texts = []
    for span in row.find_all("span", recursive=False):
        if "s-card__time" in (span.get("class") or []):
            continue
        text = clean(span.get_text(" ", strip=True))
        if text and text != "·":
            texts.append(text)
    return texts


def _card(li, position, site=refs.SITES[refs.DEFAULT_COUNTRY]):
    """A result card of the layout eBay has served since 2026 (`li.s-card`)."""
    words = lang.words(site.language)
    link = None
    for a in li.select("a.s-card__link"):
        link = _item_link(a.get("href"), site)
        if link:
            break
    if not link:
        return None
    item_id = link.rsplit("/", 1)[1]
    if item_id == _PLACEHOLDER_ITEM:
        return None
    title_node = li.select_one(".s-card__title")
    title = None
    if title_node is not None:
        spans = [s for s in title_node.find_all("span", recursive=False) if "clipped" not in (s.get("class") or [])]
        title = clean(" ".join(s.get_text(" ", strip=True) for s in spans)) or _text(title_node)
    image = li.select_one("img.s-card__image")
    image_link = None
    if image is not None:
        image_link = image.get("data-defer-load") or image.get("src")
        if image_link and "ebayimg.com" not in image_link:
            image_link = None

    card = _new_card(item_id, title, link, image_link, position)
    subtitle_rows = []
    for row in li.select(".s-card__subtitle-row .s-card__subtitle"):
        spans = [clean(s.get_text(" ", strip=True)) for s in row.find_all("span", recursive=False)]
        spans = [s for s in spans if s]
        if spans:
            subtitle_rows.append(spans)
    for n, spans in enumerate(subtitle_rows):
        if any(s.endswith("·") for s in spans):
            card["attributes"] += [s.rstrip("·").strip() for s in spans]
        elif site.language != "en":
            # the last line is the condition, with the kind of seller beside it ("Neuf |" "Pro")
            if n == len(subtitle_rows) - 1:
                _condition_line(card, " ".join(spans))
            elif card["subtitle"] is None:
                card["subtitle"] = " ".join(spans)
        elif len(spans) == 1 and spans[0].lower() in _CONDITIONS:
            card["condition"] = spans[0]
        elif card["condition"] is None and len(spans) == 1 and spans[0].lower().endswith("refurbished"):
            card["condition"] = spans[0]
        else:
            card["subtitle"] = " ".join(spans) if card["subtitle"] is None else card["subtitle"]

    for signal in li.select(".s-card__caption .signal"):
        label = _text(signal)
        if label:
            card["labels"].append(label.title() if label.isupper() else label)
    for badge in li.select(".s-card__program-badge-container"):
        text = _text(badge.select_one(".su-styled-text")) or _text(badge)
        if not text:
            continue
        found = _seller_line(text, words)
        if found and found[0] and "sellerOrStoreInfo" in " ".join(badge.get("class") or []):
            # the other seller layout: one badge with the name, the feedback and a "Top Rated Plus" icon
            icon = badge.select_one(".su-icon")
            card["seller"] = {"username": found[0], "feedback_percent": found[1], "feedback_count": found[2],
                              "is_top_rated": bool(icon is not None and "top rated" in (icon.get("aria-label") or "").lower()),
                              "store_link": None}
        else:
            card["labels"].append(text)

    rating = li.select_one(".s-card__reviews")
    if rating is not None:
        stars = lang.number(_text(rating.select_one(".x-star-rating .clipped")))
        count_node = rating.select_one(".s-card__reviews-count")
        count = lang.count(_own_text(count_node.find("span")) if count_node and count_node.find("span") else None)
        href = (rating.find("a") or {}).get("href") if rating.find("a") else None
        product_id = None
        match = re.search(r"/p/(\d+)", href or "")
        if match:
            product_id = match.group(1)
        card["product"] = {"product_id": product_id, "link": refs.product_link(product_id, site.country) if product_id else None,
                           "rating": float(stars) if stars is not None else None, "ratings_count": count}

    store = li.select_one("a.s-card__seller-logo")
    rows = []
    for row in li.select(".s-card__attribute-row"):
        if row.select_one(".s-card__program-badge, .s-card__seller-logo, .s-card__reviews"):
            continue
        prices = [_text(p) for p in row.select(".s-card__price")]
        prices = [p for p in prices if p]
        if prices:
            price = _price_range(prices, site.currency)
            if price:
                card["price"] = price
            struck = row.select_one(".strikethrough")
            if struck is not None:
                card["original_price"] = money(_text(struck), site.currency)
            continue
        _timer(card, row)
        texts = _row_texts(row)
        if texts:
            rows.append(texts)

    seller, seller_row = _card_seller(rows, words)
    if seller:
        card["seller"] = seller
    if card["seller"] is not None and store is not None and store.get("href"):
        card["seller"]["store_link"] = store.get("href").replace("http://", "https://")
    _read_lines(card, [texts for texts in rows if texts is not seller_row], site, words)
    return card


def _item_card(li, position, site):
    """A result card of the layout www.ebay.co.uk and www.ebay.de served on 2026-12-09
    (`li.su-item-card`): the same facts as `li.s-card`, in other elements."""
    words = lang.words(site.language)
    anchor = li.select_one("a.su-item-card__title") or li.select_one(".su-image a[href]")
    link = _item_link(anchor.get("href"), site) if anchor is not None else None
    if not link:
        return None
    item_id = link.rsplit("/", 1)[1]
    if item_id == _PLACEHOLDER_ITEM:
        return None
    title_node = li.select_one(".su-item-card__title")
    image = li.select_one(".su-image img")
    image_link = (image.get("data-defer-load") or image.get("src")) if image is not None else None
    if image_link and "ebayimg.com" not in image_link:
        image_link = None
    card = _new_card(item_id, _text(title_node), link, image_link, position)

    subtitles = [t for t in (_text(node) for node in li.select(".su-item-card__subtitle")) if t]
    if subtitles:              # the seller's own subtitle line, when there is one, stands above the condition
        _condition_line(card, subtitles[-1])
        card["subtitle"] = subtitles[0] if len(subtitles) > 1 else None
    for signal in li.select(".su-card-container__header .signal"):
        label = _text(signal)
        if label:
            card["labels"].append(label.title() if label.isupper() else label)

    card["price"] = _price_range([_text(li.select_one(".su-item-card__price-container .su-item-card__price")) or ""],
                                 site.currency)
    for accessory in li.select(".su-item-card__price-accessory"):
        text = _text(accessory) or ""
        if _is_amount(text, site.currency) and card["original_price"] is None:     # the price it had: a bare amount
            card["original_price"] = money(text, site.currency)                    # ("(£29.99/Unit)" is the unit price)

    rows = []
    primary = li.select_one(".su-card-container__attributes__primary")
    for node in (primary.find_all(recursive=False) if primary is not None else []):
        classes = node.get("class") or []
        if "su-star-rating" in classes:
            stars = lang.number((node.select_one(".star-rating") or {}).get("aria-label"))
            match = re.search(r"/p/(\d+)", node.get("href") or "")
            product_id = match.group(1) if match else None
            card["product"] = {"product_id": product_id,
                               "link": refs.product_link(product_id, site.country) if product_id else None,
                               "rating": float(stars) if stars is not None else None,
                               "ratings_count": lang.count(_text(node.select_one(".su-star-rating__review-count")))}
            continue
        if "su-item-card__price" in classes:
            # the second price of an auction that can also be bought now; the line after it says so
            rows.append([_text(node)])
            continue
        row = node.select_one(".s-card__attribute-row")
        if row is not None:            # an auction's bids and clock
            _timer(card, row)
            texts = _row_texts(row)
        elif node.name == "div":       # one line in two spans: "£22.49" "with coupon", "+£2.99" "next day delivery"
            texts = [t for t in (_text(span) for span in node.find_all("span", recursive=False)) if t]
        else:
            texts = [_text(node)] if _text(node) else []
        if texts:
            rows.append(texts)

    is_top_rated = li.select_one(".su-card-container__attributes__secondary .su-icon--top-rated-plus") is not None
    for badge in li.select(".su-card-container__attributes__secondary .su-program-badge"):
        text = _text(badge.select_one(".su-styled-text")) or _text(badge)
        if not text:
            continue
        found = _seller_line(text, words)
        if found and found[0]:
            card["seller"] = {"username": found[0], "feedback_percent": found[1], "feedback_count": found[2],
                              "is_top_rated": is_top_rated, "store_link": None}
        else:
            card["labels"].append(text)
    _read_lines(card, rows, site, words)
    return card


def _filters(soup, base_query):
    """The filter rail: every group with its values and the count eBay prints.
    A group whose values are item specifics (Brand, Color...) is an aspect:
    its name and a value's label are what the `aspects` request param takes.
    The rail is a <ul class="x-refine__body">, or since 2026-12-02 a <div> of
    that class holding a ul.su-accordion. "Recently used filters" is left out:
    it repeats what the session's earlier searches chose (sessions are shared
    by every request), and its name is no item specific."""
    groups = []
    for details in soup.select(".x-refine__body details.details"):
        name = _text(details.select_one(".details__label"))
        fields = details.select(".su-selection-group__field a.su-selection-group__link")
        if not name or not fields or details.select_one("details.details"):
            continue
        if details.select_one(_RECENT_FILTERS):
            continue
        values = []
        is_aspect = base_query is not None
        for a in fields:
            container = a.select_one(".su-selection-group__label--container")
            label = _own_text(container) or _text(container)
            if not label:
                continue
            count = lang.count((_text(a.select_one(".su-selection-group__label__count")) or "").strip("()"))
            query = _query(a.get("href"))
            if base_query is None:
                # nothing to compare with: an aspect's links carry a param of the group's own name
                # ("Keyboard%20Language" for Keyboard Language)
                is_aspect = is_aspect or any(unquote(k) == name for k in query)
            else:
                changed = [k for k, v in query.items() if base_query.get(k) != v and k not in _LINK_NOISE]
                if any(k.startswith(("LH_", "_")) for k in changed):
                    is_aspect = False
            values.append({"label": label, "count": count})
        if values:
            groups.append({"name": name, "is_aspect": is_aspect, "values": values})
    return groups


def _categories(soup):
    """The category links of the filter rail: [{category_id, name}]."""
    out, seen = [], set()
    for a in soup.select('.x-refine__body a[href*="/sch/"]'):
        match = re.search(r"/sch/(\d+)/i\.html", a.get("href") or "")
        name = _own_text(a) or _text(a)
        if match and name and match.group(1) not in seen:
            seen.add(match.group(1))
            out.append({"category_id": match.group(1), "name": name})
    return out


def parse_search(html, page=1, per_page=60, country=None):
    """A search page -> {is_total_estimated, items, categories, filters,
    related_searches, pagination}; the total is in the pagination block
    (rounded by the site when is_total_estimated). A search without results,
    and a page past the end, give no items. `country` names the site the page
    is from (its language, its currency, its links)."""
    site = refs.site(country)
    words = lang.words(site.language)
    soup = _soup(html)
    heading = soup.select_one(".srp-controls__count-heading")
    total = None
    estimated = False
    if heading is not None:
        text = _text(heading) or ""
        # "57,000+ results for ...", "3.300 + Ergebnisse für ...", "256 résultats pour ...",
        # "Più di 25.000 risultati per ...": the count leads, after at most the words for "more than"
        match = re.match(r"^([^\d]{0,14}?)(\d[\d.,\u00a0\u202f ]*?)\s*(\+)?\s*[^\W\d]", text)
        if match:
            total = lang.count(match.group(2))
            estimated = bool(match.group(3) or match.group(1).strip())
    items = []
    rewritten = False
    for node in soup.select("#srp-river-results .srp-river-answer--REWRITE_START, #srp-river-results li.s-card, "
                            "#srp-river-results li.su-item-card"):
        classes = node.get("class") or []
        if "s-card" not in classes and "su-item-card" not in classes:
            # the notice block has two uses: "Results matching fewer words" / "No exact matches found"
            # (what follows is not this search's results) and "We've streamlined your search
            # results" on a price sort (what follows is)
            if words.match("not_results", _text(node) or ""):
                rewritten = True
            continue
        if rewritten:
            continue
        card = (_card if "s-card" in classes else _item_card)(node, len(items) + 1, site)
        if card:
            items.append(card)
    canonical = soup.select_one(".pagination__items a[aria-current=page]")
    # None without a pager (one page of results, none, or a page past the end): _filters then has no
    # link of the search itself to compare the filter links with
    base_query = _query(canonical.get("href")) if canonical is not None else None
    if base_query is not None:
        base_query.pop("_pgn", None)
    next_link = soup.select_one("a.pagination__next")
    has_next = bool(next_link is not None and next_link.get("href") and next_link.get("aria-disabled") != "true"
                    and page < refs.MAX_SEARCH_PAGE and items)
    total_pages = None
    if total is not None:
        total_pages = min(max(-(-total // per_page), 1 if total else 0), refs.MAX_SEARCH_PAGE)
    related = [t for t in (_text(a) for a in soup.select(".srp-related-searches a")) if t]
    return {
        "is_total_estimated": estimated,
        "items": items,
        "categories": _categories(soup),
        "filters": _filters(soup, base_query),
        "related_searches": related,
        "pagination": {"page": page, "items_per_page": per_page, "has_next": has_next,
                       "total_pages": total_pages, "total_count": total},
    }


# ---- search suggestions --------------------------------------------------------------------------

def parse_suggestions(payload):
    """The search box's answer -> [{query, categories}]; no match -> []."""
    rows = ((payload or {}).get("richRes") or {}).get("sug") or []
    out = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("kwd"):
            continue
        categories = [{"category_id": str(c.get("catId")), "name": clean(c.get("catName"))}
                      for c in row.get("categories") or [] if isinstance(c, dict) and c.get("catId")]
        out.append({"query": clean(row["kwd"]), "categories": categories})
    if not out:
        plain = (payload or {}).get("res") or {}
        out = [{"query": clean(k), "categories": []} for k in (plain.get("sug") or []) if isinstance(k, str) and clean(k)]
    return out


# ---- categories ----------------------------------------------------------------------------------

def parse_categories(html, country=None):
    """The "all categories" page -> [{category_id, name, link, parent, children}]:
    the top categories (the page's headings) with the categories under each.
    A category's id is read from its link (/b/<slug>/<id>/bn_<n>, or
    ...?_sacat=<id> on the sites that link to a search). www.ebay.co.uk links
    its categories by browse node alone (/b/bn_<n>): there the names and
    links are returned with a null id (a search answer's `categories` carry
    the ids)."""
    soup = _soup(html)
    has_ids = any(refs.category_link_id(a.get("href")) for a in soup.select("a[href]"))
    tops = []
    seen = set()
    for heading in soup.select("h2"):
        name = _text(heading)
        container = heading.find_parent(["section", "div"])
        if not name or container is None:
            continue
        top_link = (heading.find("a") or container.find("a", href=re.compile(r"/b/"))
                    or heading.find_parent("a") or container.find("a", href=_CATEGORY_LINK_RE))
        children = []
        for a in container.select("a[href]"):
            href = a.get("href") or ""
            if not _CATEGORY_LINK_RE.search(href):
                continue
            child = _text(a)
            link = href if "_sacat=" in href else href.split("?")[0]
            cid = refs.category_link_id(link)
            key = (cid if has_ids else link, child)
            # on a page that carries ids, a link without one (a brand outlet, a campaign page) is no category
            if not child or (has_ids and not cid) or key in seen or child == name:
                continue
            seen.add(key)
            children.append({"category_id": cid, "name": child, "link": link})
        if not children:
            continue
        top_href = (top_link.get("href") or "") if top_link is not None else None
        if top_href is not None and "_sacat=" not in top_href:
            top_href = top_href.split("?")[0]
        tops.append({"category_id": refs.category_link_id(top_href), "name": name, "link": top_href, "children": children})
    return tops


_CATEGORY_LINK_RE = re.compile(r"/b/|[?&]_sacat=\d")


# ---- feedback ------------------------------------------------------------------------------------

_COUNT = r"\d[\d.,   ]*"
_MEMBER_DATE_RE = re.compile(r"\d{1,2}-[^\W\d_]{3,5}\.?-\d{2,4}|[^\W\d_]{3,5}\.?-\d{1,2}-\d{2,4}|\d{1,2}\.\d{1,2}\.\d{2,4}")


def _feedback_row(tr, site, words):
    rating = tr.select_one(".card__rating svg")
    comment = tr.select_one(".card__comment span")
    item_text = _text(tr.select_one(".card__item")) or ""
    item_id = None
    match = _ITEM_NUMBER_RE.search(item_text)             # "(#156831672234)", "(n°188816593028)", "(N° 96...)"
    if match:
        item_id = match.group(1)
    item_title = clean(item_text[:match.start()] if match else item_text) if item_text else None
    # "Buyer: 4***6" in one span; a seller's name is a link after the "Seller: " span, its score a link too
    who = " ".join(filter(None, (_text(tr.select_one(".card__from span")), _text(tr.select_one(".card__from > a")))))
    role = None
    username = who
    label, colon, name = who.partition(":")
    if colon and label.strip().lower() in words.table("roles"):
        role, username = words.table("roles")[label.strip().lower()], name.strip()
    score = lang.count(_text(tr.select_one(".card__from .no-wrap span, .card__from .no-wrap a")))
    cells = tr.find_all("td", recursive=False)
    when = _text(cells[-1].find("span")) if cells else None
    side = [t for t in (_text(d) for d in (cells[1].find_all("div", recursive=False) if len(cells) > 1 else [])) if t]
    image = tr.select_one(".card__image img")
    comment_text = clean(comment.get_text(" ", strip=True)) if comment is not None else None
    return {
        "feedback_id": tr.get("data-feedback-id"),
        "rating": (rating.get("data-test-type") or "").lower() or None if rating is not None else None,
        "comment": comment_text,
        # eBay's own feedback stands where the buyer would: "eBay automated feedback", no "Buyer: name", no score
        "is_automated": (any(words.match("automated_row", text) for text in side)
                         or (site.language != "en" and bool(who) and not colon and score is None)),
        "is_verified_purchase": any(words.match("verified_row", text) for text in side),
        "when": when,
        "item": {"item_id": item_id, "title": item_title,
                 "link": refs.item_link(item_id, site.country) if item_id else None,
                 "price": money(_text(tr.select_one(".card__price")), site.currency)},
        "from": {"role": role, "username": username or None, "feedback_score": score},
        "image": image.get("src") if image is not None else None,
        "reply": None,
    }


def _feedback_reply(tr):
    """A `tr.reply` row (it follows the feedback it answers) -> {from, when, comment}."""
    info = [t for t in (_text(s) for s in tr.select(".reply__info > span")) if t]
    who = next((t.split(":", 1)[1].strip() for t in info if ":" in t), None)
    when = next((t.rstrip(".") for t in info if ":" not in t), None)
    return {"from": who, "when": when, "comment": _text(tr.select_one(".reply__comment span")) or _text(tr.select_one(".reply__comment"))}


def _member_line(details):
    """The profile's "Member since: Mar-03-04 in United States" line -> (ISO date, country). Other
    sites write it "Member since: 04-Mar-04 in United States", "Membre depuis le 24-Aug-11. Pays :
    Royaume-Uni", "Utente dal 04-Mar-04. Paese: Stati Uniti": the date, then the country after a
    label with a colon or after one short word."""
    for node in details.find_all(string=_MEMBER_DATE_RE):
        text = clean(str(node))
        match = _MEMBER_DATE_RE.search(text)
        rest = text[match.end():].strip(" .")
        if ":" in rest:
            rest = rest.split(":", 1)[1]
        else:
            rest = re.sub(r"^[^\W\d_]{1,3}\s+", "", rest)
        return lang.date(match.group(0)), clean(rest) or None
    return None, None


def parse_feedback(html, username, page=1, per_page=25, country=None):
    """A feedback profile page -> the member's profile block, the feedback
    counts, the detailed seller ratings and this page's feedback rows. The
    page's blocks are found by their classes and their order, the same on
    every site; `country` names the site the page is from."""
    site = refs.site(country)
    words = lang.words(site.language)
    soup = _soup(html)
    details = soup.select_one("section.userDetails")
    score = positive = member_since = member_country = None
    store = None
    is_top_rated = False
    if details is not None:
        node = details.select_one('[aria-label^="Feedback score is"]')
        score = first_int(_text(node))
        if score is None:          # the label is in the site's language: the score stands in brackets after the name
            match = re.search(rf"\(\s*({_COUNT}?)\s*\)", _text(details.select_one(".userTopLine")) or _text(details) or "")
            score = lang.count(match.group(1)) if match else None
        text = _text(details) or ""
        match = re.search(r"([\d.,]+)\s?%", _text(details.select_one(".positiveFeedbackText")) or "")
        if match is None:
            match = re.search(r"Positive Feedback \(last 12 months\):\s*([\d.]+)%", text)
        positive = float(lang.number(match.group(1))) if match else None
        member_since, member_country = _member_line(details)
        a = details.select_one('a[href*="stores.ebay."], a[href*="/str/"]')
        store = a.get("href").replace("http://", "https://") if a is not None else None
        # "Top-rated seller: One of eBay's most reputable sellers...": the block is there, empty, for the others
        is_top_rated = bool(_text(details.select_one(".topRatedCriteria"))) or "Top-rated seller" in text

    ratings = {}
    table = soup.select_one("section.overall-rating-summary table")
    if table is not None:
        periods = ["last_month", "last_6_months", "last_12_months"]
        kinds = ("positive", "neutral", "negative")          # the rows' own order on every site
        for kind, tr in zip(kinds, table.select("tbody tr")):
            cells = [lang.count(_text(td)) for td in tr.find_all("td")]
            ratings[kind] = {period: (cells[i] if i < len(cells) else None) for i, period in enumerate(periods)}
    detailed = []
    for li in soup.select("table.dsrTable li"):
        name = _text(li.find("span"))
        stars = li.select_one(".stars")
        rating = first_float((stars.get("aria-label") or "").split("/")[0]) if stars is not None else None
        match = re.match(rf"\(?\s*({_COUNT})", _text(li.select_one(".number")) or "")
        if name:
            detailed.append({"name": name, "rating": rating, "ratings_count": lang.count(match.group(1)) if match else None})

    total = revised = automated = None
    node = soup.select_one(".totalFeedback")
    if node is not None:
        text = _text(node) or ""
        match = re.match(rf"\D{{0,20}}?({_COUNT})", text)          # "49,104 Feedback received (viewing 1-25)"
        total = lang.count(match.group(1)) if match else None
        match = re.search(rf":\s*({_COUNT})", text)                 # "Revised feedback: 25"
        revised = lang.count(match.group(1)) if match else None
    match = re.search(rf":\s*({_COUNT})", _text(soup.select_one(".autoFeedbackBubbleHelp")) or "")
    if match:                                                       # "eBay automated feedback: 11974"
        automated = lang.count(match.group(1))
    rows = []
    for tr in soup.select("tr[data-feedback-id], tr.reply"):
        if tr.get("data-feedback-id"):
            rows.append(_feedback_row(tr, site, words))
        elif rows and rows[-1]["reply"] is None:
            rows[-1]["reply"] = _feedback_reply(tr)
    total_pages = -(-total // per_page) if total is not None else None
    return {
        "username": username,
        "link": refs.feedback_link(username, site.country),
        "feedback_score": score,
        "positive_feedback_percent": positive,
        "member_since": member_since,
        "country": member_country,
        "is_top_rated": is_top_rated,
        "store_link": store,
        "ratings": {kind: ratings.get(kind) for kind in ("positive", "neutral", "negative")} if ratings else None,
        "detailed_ratings": detailed,
        "revised_feedback_count": revised,
        "automated_feedback_count": automated,
        "feedback": rows,
        "pagination": {"page": page, "items_per_page": per_page,
                       "has_next": bool(rows) and total is not None and page * per_page < total,
                       "total_pages": total_pages, "total_count": total},
    }


# ---- product reviews -----------------------------------------------------------------------------

def _review_attributes(pairs, words=lang.WORDS["en"]):
    """The (name, value) lines under a review -> its three facts. A name is the page's label in
    the site's language ("Verified purchase", "Achat vérifié") or already one of our keys."""
    names = words.table("review_attributes")
    out = {"is_verified_purchase": None, "condition": None, "sold_by": None}
    for name, value in pairs:
        name = (name or "").strip(" :•").lower()
        key = names.get(name, name)
        value = clean(value)
        if key == "verified":
            out["is_verified_purchase"] = bool(words.match("yes", value or ""))
        elif key == "condition":
            out["condition"] = value
        elif key == "sold_by":
            out["sold_by"] = value
    return out


def _date(value):
    """A full date in any notation the sites print -> "YYYY-MM-DD"."""
    return iso_date(value) or lang.date(value if isinstance(value, str) else None)


def parse_product_reviews(html, product_id, page=1, country=None):
    """A product's reviews page -> the rating summary and this page's reviews.
    Reviews are each site's own: a product reviewed on www.ebay.com can have
    none on www.ebay.it."""
    site = refs.site(country)
    words = lang.words(site.language)
    soup = _soup(html)
    title = _text(soup.select_one("h1, .product-header h2")) or None
    rating = ratings_count = None
    summary = soup.select_one(".ebay-review-start-rating, .reviews-right .ebay-review-start-rating")
    if summary is not None:
        rating = first_float(_text(summary))
    for node in soup.select(".ebay-reviews-count, .reviews-total, .ebay-review-total"):
        ratings_count = ratings_count or lang.count(_text(node))
    text = _text(soup.select_one(".reviews-right, .ebay-content-wrapper, body")) or ""
    if ratings_count is None:
        match = words.search("ratings_count", text)
        ratings_count = lang.count(match.group(1)) if match else None
    if rating is None:
        match = words.search("stars", text)
        rating = float(lang.number(match.group(1))) if match else None
    histogram = []
    for li in soup.select(".reviews-histogram .ebay-review-item"):
        stars = first_int(_own_text(li.select_one(".ebay-review-item-stars")))
        count = lang.count(_text(li.select_one(".ebay-review-item-c")))
        if stars:
            histogram.append({"stars": stars, "count": count})
    reviews_total = lang.count(_text(soup.select_one(".p-rvw-count")))      # the "12 Reviews" heading
    if reviews_total is None:
        match = words.search("reviews_count", text)
        reviews_total = lang.count(match.group(1)) if match else None
    reviews = []
    for node in soup.select(".ebay-review-section"):
        stars = node.select_one('[itemprop="ratingValue"]')
        author = node.select_one(".review-item-author")
        date = node.select_one(".review-item-date")
        body = node.select_one(".review-item-content")
        pairs = [(_text(c.select_one(".rvw-attr")), _text(c.select_one(".rvw-val"))) for c in node.select(".review-attr .rvw-container")]
        up = first_int(_text(node.select_one(".vote-up-link .positive-h-c")))
        down = first_int(_text(node.select_one(".vote-down-link .negative-h-c")))
        label = _text(node.select_one(".review-item-favorite, .review-item-critical"))
        reviews.append({
            "title": _text(node.select_one(".review-item-title")),
            "text": clean(html_to_text(body.decode_contents())) if body is not None else None,
            "rating": first_float(stars.get("content")) if stars is not None else None,
            "date": (_date(date.get("content")) or _date(_text(date))) if date is not None else None,
            "author": {"username": _text(author),
                       "link": refs.user_link(_text(author), site.country) if _text(author) else None},
            **_review_attributes(pairs, words),
            "helpful_votes": up or 0,
            "unhelpful_votes": down or 0,
            "label": label.capitalize() if label else None,
        })
    highlights = []
    for pie in soup.select(".pie-wrpr"):
        label = _text(pie.select_one(".pie-label"))
        if label:
            highlights.append({"name": label, "percent": first_int(_text(pie.select_one(".pie-percent")))})
    has_next = bool(soup.select_one('.pagination a[rel="next"]:not(.disabled)')) and bool(reviews)
    total_pages = -(-reviews_total // refs.REVIEWS_PAGE_SIZE) if reviews_total is not None else None
    return {
        "product_id": product_id,
        "title": title,
        "link": refs.product_link(product_id, site.country),
        "rating": rating,
        "ratings_count": ratings_count,
        "rating_histogram": histogram,
        "review_highlights": highlights,
        "reviews": reviews,
        "pagination": {"page": page, "items_per_page": refs.REVIEWS_PAGE_SIZE, "has_next": has_next,
                       "total_pages": total_pages, "total_count": reviews_total},
    }


# ---- sellers -------------------------------------------------------------------------------------

def parse_seller(html, link, country=None):
    """A store's About page, or a user's profile page (a seller without a
    store) -> one seller record. Both pages share the seller card and the
    About block; only a user page prints its feedback counts. The card's
    numbers and the About rows are read by their order, the same on every
    site: positive feedback (the one with a %), items sold, followers. The
    About rows (location, member since, seller) are told by their labels in
    the site's language."""
    site = refs.site(country)
    words = lang.words(site.language)
    soup = _soup(html)
    card = soup.select_one(".str-seller-card")
    canonical = soup.select_one('link[rel="canonical"]')
    page_link = (canonical.get("href") if canonical is not None else link or "").split("?")[0] or link
    has_store = "/str/" in (page_link or "")
    name = _text(card.select_one("h1")) if card is not None else None
    logo = card.select_one("img.str-header__logo--img") if card is not None else None
    banner = soup.select_one(".str-header__banner img")
    feedback_text = None
    stats = {"sold": None, "followers": None}
    patterns = words.table("stats")
    for div in (card.select(".str-seller-card__store-stats-content > div") if card is not None else []):
        text = _text(div) or ""
        if "%" in text and feedback_text is None:              # "99.6% positive feedback"
            feedback_text = text
        elif re.search(r"\d", text):
            # "167K items sold", "7.1K followers": by the site's words, else by their order on the card
            kind = next((k for k in stats if re.search(patterns[k], text, re.I)), None) or next(
                (k for k in stats if stats[k] is None), None)
            if kind and stats[kind] is None:
                stats[kind] = lang.count(_text(div.select_one(".BOLD")) or text)
    feedback_count = None
    if feedback_text:
        match = re.search(r"\(([^()]*\d[^()]*)\)", feedback_text)
        feedback_count = lang.count(match.group(1)) if match else None

    about = soup.select_one(".str-about-description")
    description = None
    location = member_since = seller_name = None
    if about is not None:
        body = about.select_one(".str-about-description__description span")
        description = html_to_text(body.decode_contents()) if body is not None else None
        description = description.strip() if description and description.strip() else None
        # "Location: United States", "Member since: Mar 04, 2004", "Seller: onlyonedeal", and on some
        # stores a further row ("Antwortzeit: innerhalb 6 Stunden"): each is told by its label
        labels = words.table("info")
        for span in about.select(".str-about-description__seller-info > span"):
            parts = [_text(s) for s in span.find_all("span", recursive=False)]
            if len(parts) < 2 or not parts[0] or not parts[1]:
                continue
            kind = labels.get(parts[0].rstrip(": \u00a0").lower())
            if kind == "location":
                location = parts[1]
            elif kind == "member_since":
                member_since = _date(parts[1])
            elif kind == "seller":
                seller_name = parts[1]
    username = seller_name or (None if has_store else name)
    if username is None and not has_store and page_link:
        username = page_link.rstrip("/").rsplit("/", 1)[-1]
    slug = page_link.split("/str/", 1)[1].split("/")[0] if has_store else None

    ratings = None
    block = soup.select_one(".fdbk-overall-rating__details")
    if block is not None:
        ratings = {}
        for kind, element in zip(("positive", "neutral", "negative"), block.select(".rating-element")):
            ratings[kind] = lang.count(_text(element.select_one(".INLINE_LINK")))
    categories = []
    for a in soup.select(".str-categories__L1Category a.str-categories__single--option"):
        label = clean(a.get("aria-label")) or _text(a)
        if label and label not in categories and not words.match("all_categories", label):
            categories.append(label)
    percent = lang.number(feedback_text) if feedback_text else None
    return {
        "username": username.lower() if username else None,
        "name": name,
        "link": page_link,
        "has_store": has_store,
        "store_slug": slug,
        "logo": logo.get("src") if logo is not None else None,
        "banner": banner.get("src") if banner is not None else None,
        "description": description,
        "location": location,
        "member_since": member_since,
        "is_top_rated": soup.select_one(".str-top-rated-seller") is not None,
        "positive_feedback_percent": float(percent) if percent is not None else None,
        "feedback_count": feedback_count,
        "items_sold": stats["sold"],
        "followers": stats["followers"],
        "feedback_last_12_months": ratings,
        "store_categories": categories,
        "feedback_link": refs.feedback_link(username.lower(), site.country) if username else None,
    }


# ---- catalog products ----------------------------------------------------------------------------

def _ld_blocks(html):
    """Every schema.org object a page carries in ld+json scripts."""
    out = []
    for match in re.finditer(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", html or "", flags=re.S):
        try:
            data = fastjson.loads(match.group(1).strip())
        except ValueError:
            continue
        out += data if isinstance(data, list) else [data]
    return [block for block in out if isinstance(block, dict)]


def _breadcrumbs(blocks):
    """The category path of a BreadcrumbList, without the "eBay" root."""
    for block in blocks:
        if block.get("@type") == "BreadcrumbList":
            path = []
            for element in block.get("itemListElement") or []:
                name = clean(element.get("name"))
                link = element.get("item") if isinstance(element.get("item"), str) else None
                if not name or name == "eBay":
                    continue
                path.append({"category_id": refs.category_link_id(link), "name": name, "link": link})
            return path
    return []


def _section_after(soup, title):
    """The container that follows the section title with this text."""
    for node in soup.select(".section-title__title"):
        if (_text(node) or "").lower().startswith(title.lower()):
            holder = node.find_parent(class_="section-title") or node.parent
            while holder is not None and holder.name != "body":
                if len(holder.select(".x-card, .x-prp-product-details_section, .x-review-section")) > 0:
                    return holder
                holder = holder.parent
    return None


def _product_card(card, site, words):
    link = (card.find("a") or {}).get("href") if card.find("a") else None
    item_id = _query(link).get("iid")
    if not item_id:
        match = re.search(r"/itm/(?:[^/?#]+/)?(\d{9,14})", link or "")
        item_id = match.group(1) if match else None
    title_node = card.select_one(".x-card_details-title")
    title = None
    if title_node is not None:
        visible = title_node.find("span", attrs={"aria-hidden": "true"})
        title = _text(visible) or _text(title_node)
    image = card.find("img")
    logistics = [t for t in (_text(n) for n in card.select(".x-card_details-logistics")) if t]
    shipping = next((t for t in logistics if words.match("delivery", t)), None)
    is_free = bool(words.match("free", shipping)) if shipping else None
    ship_cost = _priced(shipping, site.currency) if shipping and not is_free else None
    return {
        "item_id": item_id,
        "title": title,
        "link": refs.item_link(item_id, site.country) if item_id else None,
        "image": image.get("src") if image is not None else None,
        "condition": _text(card.select_one(".x-card_details-condition")),
        "price": money(_text(card.select_one(".x-card_details-price")), site.currency),
        "additional_price": _text(card.select_one(".x-card_details-additionalPrice")),
        "shipping": {"amount": ship_cost["amount"] if ship_cost else (0 if is_free else None),
                     "currency": (ship_cost or {}).get("currency") or (site.currency if is_free else None),
                     "is_free": is_free, "text": shipping},
        "notes": [t for t in logistics if t != shipping],
    }


def _page_review(node, site, words):
    stars = node.select_one(".x-review-section__star--rating .star-rating")
    author = node.select_one(".x-review-section__author a")
    pairs = []
    for span in node.select(".x-review-section__attr > span"):
        parts = [_text(s) for s in span.find_all("span", recursive=False)]
        if len(parts) >= 2:
            pairs.append((parts[0], parts[1]))
    body = node.select_one(".x-review-section__content")
    return {
        "title": _text(node.select_one(".x-review-section__title")),
        "text": clean(body.get_text(" ", strip=True)) if body is not None else None,
        "rating": first_float(stars.get("aria-label")) if stars is not None else None,
        "date": _date(_text(node.select_one(".x-review-section__date"))),
        "author": {"username": _text(author),
                   "link": refs.user_link(_text(author), site.country) if _text(author) else None},
        **_review_attributes(pairs, words),
        "label": _text(node.select_one(".signal")),
    }


def parse_product(html, product_id, country=None):
    """A catalog product page (/p/<epid>) -> the product's identifiers and
    features, its rating, the offer the page features, the listings of the
    product and the reviews the page shows. `country` names the site the page
    is from: the offers, the listings and the reviews are that site's own."""
    site = refs.site(country)
    words = lang.words(site.language)
    soup = _soup(html)
    blocks = _ld_blocks(html)
    ld = {}
    for block in blocks:
        offered = (((block.get("mainEntity") or {}).get("offers") or {}).get("itemOffered") or [])
        if offered and isinstance(offered[0], dict):
            ld = offered[0]
    details = []
    for section in soup.select(".x-prp-product-details_section"):
        section_name = _text(section.find("h3"))
        for col in section.select(".x-prp-product-details_col"):
            name = _text(col.select_one(".x-prp-product-details_name"))
            value = _text(col.select_one(".x-prp-product-details_value"))
            if name and value:
                details.append({"section": section_name, "name": name, "value": value})
    by_name = {d["name"].lower(): d["value"] for d in details}

    summary = soup.select_one(".x-rating-details")
    rating = first_float(_text(summary.select_one(".ux-summary__start--rating"))) if summary is not None else None
    ratings_count = lang.count(_text(summary.select_one(".ux-summary__count"))) if summary is not None else None
    if rating is None and isinstance(ld.get("aggregateRating"), dict):
        rating = first_float(ld["aggregateRating"].get("ratingValue"))
        ratings_count = first_int(ld["aggregateRating"].get("reviewCount"))
    histogram = []
    for li in soup.select(".ux-histogram__item"):
        stars = first_int(_text(li.select_one(".ux-histogram__item--bar--stars")))
        count = lang.count(_text(li.select_one(".ux-histogram__item--bar--c")))
        if stars:
            histogram.append({"stars": stars, "count": count})
    aspects = []
    for node in soup.select(".x-rating-details__aspects .ux-aspect"):
        label = _text(node.select_one(".ux-aspect__text"))
        if label:
            aspects.append({"name": label, "percent": first_int(node.get("aria-label"))})

    right = soup.select_one(".x-prp-main-container_col-right")
    featured = None
    if right is not None and right.select_one(".x-price-primary") is not None:
        seller_items = [_text(n) for n in right.select(".x-sellercard-atf__data-item")]
        seller_name = seller_count = seller_percent = None
        for text in seller_items:
            match = re.match(r"^(.+?)\s*\(([\d,.\u00a0\u202f ]+)\)$", text or "")
            if match:
                seller_name, seller_count = match.group(1), lang.count(match.group(2))
            elif text and "%" in text:
                seller_percent = float(lang.number(text))
        shipping = _text(right.select_one(".x-shipping-cost"))
        condition = _text(right.select_one('.x-item-condition-text [aria-hidden="true"]')) or _text(right.select_one(".x-item-condition-text"))
        featured = {
            "price": money(_text(right.select_one(".x-price-primary")), site.currency),
            "shipping": shipping,
            "condition": condition,
            "delivery": [t for t in (_text(n) for n in right.select(".x-delivery-message__textual-display")) if t],
            "seller": {"username": seller_name, "feedback_score": seller_count, "feedback_percent": seller_percent},
        }

    # the "All listings for this product" grid, by its own class (its title is in the site's language)
    cards = soup.select(".x-prp-all-listings_grid .x-card")
    if not cards:
        listings_holder = _section_after(soup, "All listings for this product")
        cards = listings_holder.select(".x-card") if listings_holder is not None else []
    listings = [_product_card(card, site, words) for card in cards]
    description = _text(soup.select_one(".x-item-description .ux-layout-section__textual-display")) or _text(soup.select_one(".x-sku-description"))
    if description and words.match("full_description", description):
        description = None
    images = [i for i in (ld.get("image") or []) if isinstance(i, str)]
    return {
        "product_id": product_id,
        "title": _text(soup.select_one("h1.x-item-title__mainTitle")) or clean(ld.get("name")),
        "link": refs.product_link(product_id, site.country),
        "brand": by_name.get("brand") or clean(ld.get("brand") if isinstance(ld.get("brand"), str) else None),
        "model": by_name.get("model") or clean(ld.get("model")),
        "mpn": by_name.get("mpn"),
        "gtin": by_name.get("gtin"),
        "upc": by_name.get("upc"),
        "description": description,
        "images": images,
        "categories": _breadcrumbs(blocks),
        "rating": rating,
        "ratings_count": ratings_count,
        "rating_histogram": histogram,
        "review_highlights": aspects,
        "details": details,
        "featured_offer": featured,
        "listings": [l for l in listings if l["item_id"]],
        "reviews": [_page_review(node, site, words) for node in soup.select(".x-review-section")],
    }


# ---- items ---------------------------------------------------------------------------------------

_STATE_RE = re.compile(r"\$\w+_C=\(window\.\$\w+_C\|\|\[\]\)\.concat\(")


def page_model(html):
    """The item page's model: the object with `modules` inside the page's
    state script. None when the page carries none (a refusal, another page)."""
    decoder = json.JSONDecoder()      # raw_decode reads one JSON value and stops: the object ends inside a script
    for match in _STATE_RE.finditer(html or ""):
        try:
            state, _ = decoder.raw_decode(html, match.end())
        except ValueError:
            continue
        try:
            model = state["o"]["w"][0][2]["model"]
        except (KeyError, IndexError, TypeError):
            continue
        if isinstance(model, dict) and isinstance(model.get("modules"), dict):
            return model
    return None


def _spans(node):
    """The text of a textual display ({"textSpans": [{"text": ...}]}); a plain string passes through."""
    if isinstance(node, str):
        return clean(node)
    if not isinstance(node, dict):
        return None
    if isinstance(node.get("textSpans"), list):
        return clean("".join(s.get("text") or "" for s in node["textSpans"] if isinstance(s, dict)))
    if isinstance(node.get("text"), (dict, str)):
        return _spans(node["text"])
    if isinstance(node.get("textualDisplays"), list):
        return clean(" ".join(filter(None, (_spans(d) for d in node["textualDisplays"]))))
    return None


def _g(obj, *path):
    for key in path:
        if isinstance(obj, dict):
            obj = obj.get(key)
        elif isinstance(obj, list) and isinstance(key, int) and -len(obj) <= key < len(obj):
            obj = obj[key]
        else:
            return None
    return obj


def _state_money(node):
    """A price display of the state ({"value": {"value": 49.99, "currency": "USD"}, "textSpans": ...})
    -> {amount, currency, original_amount, original_currency}: the last two when the
    seller prices in another currency and eBay shows the conversion."""
    value = _g(node, "value")
    if not isinstance(value, dict) or value.get("value") is None:
        return money(_spans(node)) if node else None
    amount = first_float(value.get("value"))
    out = {"amount": int(amount) if amount == int(amount) else round(amount, 2), "currency": value.get("currency")}
    if value.get("convertedFromValue") is not None:
        original = first_float(value.get("convertedFromValue"))
        out["original_amount"] = int(original) if original == int(original) else round(original, 2)
        out["original_currency"] = value.get("convertedFromCurrency")
    else:
        out["original_amount"] = None
        out["original_currency"] = None
    return out


def _labels_values(section):
    """The {label: [values]} rows of a layout section ({"dataItems": {key: {"labels": [...], "values": [...]}}})."""
    rows = []
    items = _g(section, "dataItems")
    items = list(items.values()) if isinstance(items, dict) else (items or [])
    for item in items:
        if not isinstance(item, dict):
            continue
        label = _spans(_g(item, "labels", 0))
        values = [v for v in (_spans(v) for v in item.get("values") or []) if v]
        if label and values:
            rows.append((label.rstrip(":"), values))
    return rows


def _span_texts(node):
    """The texts of a textual display's spans, one per span."""
    spans = node.get("textSpans") if isinstance(node, dict) else None
    return [t for t in (clean(span.get("text")) for span in spans or [] if isinstance(span, dict)) if t]


def _keyed_values(section):
    """{key: [values]} of a layout section: the keys are the page's own names of its rows
    ("shipping", "deliverto", "importCharges", "returns"), the same in every language."""
    items = _g(section, "dataItems")
    if not isinstance(items, dict):
        return {}
    out = {}
    for key, item in items.items():
        if isinstance(item, dict):
            values = [v for v in (_spans(v) for v in item.get("values") or []) if v]
            if values:
                out[key] = values
    return out


def _dash(text):
    """A placeholder dash ("--") -> None."""
    return None if text is None or not text.strip("-– ") else text


def _strip_cta(text, words=lang.WORDS["en"], period=True):
    """A value without the page's own link words at its end ("... See details"), and without the
    full stop before them unless `period` is False (a sentence that ends before the link keeps its own)."""
    if not text:
        return None
    stop = r"\.?" if period else ""
    return clean(re.sub(rf"\s*{stop}\s*(?:{words.pattern('links').pattern})\s*$", "", text, flags=re.I))


def _item_images(modules):
    out = []
    for media in _g(modules, "PICTURE", "mediaList") or []:
        if (media.get("mediaType") or "IMAGE").upper() != "IMAGE":
            continue
        image = _g(media, "image") or {}
        link = _g(image, "zoomImg", "URL") or _g(image, "largeImg", "URL") or _g(image, "originalImg", "URL")
        if link:
            out.append({"link": link, "description": clean(_g(image, "originalImg", "title")),
                        "is_stock_photo": bool(image.get("isStockPhoto"))})
    return out


def _item_videos(modules):
    """The listing's videos: the stream playlist link and the poster image of each."""
    out = []
    for media in _g(modules, "PICTURE", "mediaList") or []:
        if (media.get("mediaType") or "").upper() != "VIDEO":
            continue
        link = _g(media, "video", "playlistMap", "HLS") or _g(media, "video", "playlistMap", "DASH")
        if link:
            out.append({"link": link, "poster": _g(media, "image", "zoomImg", "URL") or _g(media, "image", "originalImg", "URL")})
    return out


def _item_seller(modules, ld):
    card = _g(modules, "SELLER_CARD_ATF", "sections", 0) or {}
    store_sections = _g(modules, "STORE_INFORMATION", "sections") or []
    store = next((s for s in store_sections if isinstance(s, dict) and (s.get("subTitles") or s.get("sellerBio") or s.get("logo"))), {})
    name = _spans(card.get("sellerName")) or _spans(_g(modules, "STORE_INFORMATION", "title"))
    link = (_g(card, "sellerName", "action", "URL") or _g(modules, "STORE_INFORMATION", "title", "action", "URL") or "").split("?")[0] or None
    percent = score = sold = None
    for item in card.get("dataItems") or []:
        text = _spans(item) or ""
        if "%" in text:                          # "99.6% positive", "99,7% d'évaluations positives"
            percent = lang.number(text)
    for item in card.get("sellerNameDataItems") or []:
        text = (_spans(item) or "").strip("() ")
        if re.match(r"^[\d,.\u00a0\u202f ]+$", text):
            score = lang.count(text)
    # "99.6% positive feedback•167K items sold", "99,9% di feedback positivi•8,7 mila oggetti venduti"
    for part in (_spans(_g(store, "subTitles", 0)) or "").split("•"):
        if "%" in part:
            percent = lang.number(part) if percent is None else percent
        elif re.search(r"\d", part):
            sold = lang.count(part)
    joined = None
    for item in store.get("dataItems") or []:    # "Joined Mar 2004", "Membre depuis Aug 2011", "Su eBay da: Oct 2018"
        joined = joined or lang.month_year(_spans(item))
    ratings = []
    for detail in _g(modules, "DETAILED_SELLER_RATING_SUMMARY_V2", "ratingDetails") or []:
        label = _spans(detail.get("ratingLabel"))
        if label:
            ratings.append({"name": label, "rating": first_float(_g(detail, "starRating", "averageRating", "value"))})
    confidence = [s for s in _g(modules, "SHOP_WITH_CONFIDENCE", "sections") or [] if isinstance(s, dict)]
    return {
        "username": clean(_g(modules, "SEMANTIC_DATA", "sellerUserName")),
        "name": name,
        "link": link,
        "has_store": bool(link and "/str/" in link),
        "logo": _g(card, "profileLogo", "URL") or _g(store, "logo", "URL"),
        "feedback_percent": float(percent) if percent is not None else None,
        "feedback_score": score,
        "items_sold": sold,
        "member_since": joined,
        "about": _spans(_g(store, "sellerBio")),
        # the "Top Rated Plus" row: by its icon, the same on every site (its title is in the site's language)
        "is_top_rated": any("TOP_RATED" in (_g(c, "icon", "name") or "") or "Top Rated" in (_spans(c.get("title")) or "")
                            for c in confidence),
        "detailed_ratings": ratings,
    }


def _item_shipping(modules, ld, site, words):
    """The shipping block of the buy box. Its rows are read by the page's own keys: "shipping"
    (the service, further lines, where the item is), "deliverto" (the estimate), "importCharges"."""
    rows = _keyed_values(_g(modules, "SHIPPING_ATF_SECTION_MODULE", "sections", "shipping") or {})
    shipping_values = rows.get("shipping") or []
    summary = _strip_cta(shipping_values[0], words) if shipping_values else None
    location = None
    extra = []
    for value in shipping_values[1:]:
        label, colon, place = value.partition(":")
        if colon and words.match("location_label", label):      # "Located in: San Jose, California, United States"
            location = place.strip()
        else:
            extra.append(_strip_cta(value, words))
    delivery = _strip_cta((rows.get("deliverto") or [None])[0], words)
    if delivery is None:
        # a fast-shipping listing writes its estimate inside the Shipping row:
        # "Free 2-4 day delivery" / "Get it between Thu, Dec 3 and Sat, Dec 5 to 10025"
        estimate = next((e for e in extra if e and (words.match("estimate", e) or words.search("to_place", e))), None)
        if estimate:
            delivery = estimate
            extra = [e for e in extra if e != estimate]
    zip_code = None
    match = words.search("to_place", delivery or "")
    if match:
        zip_code = match.group(1)
    cost = None
    is_free = None
    if summary:
        is_free = bool(words.match("free", summary))
        cost = {"amount": 0, "currency": site.currency} if is_free else (
            money(summary, site.currency) if _priced(summary, site.currency) else None)      # money() reads "(approx US $17.51)"
    if cost is None:
        rate = _g(ld, "offers", "shippingDetails", 0, "shippingRate") if isinstance(_g(ld, "offers", "shippingDetails"), list) else None
        if isinstance(rate, dict) and rate.get("value") is not None:
            amount = first_float(rate.get("value"))
            cost = {"amount": int(amount) if amount == int(amount) else round(amount, 2), "currency": rate.get("currency")}
            is_free = amount == 0 if is_free is None else is_free
    return {
        "summary": summary,
        "cost": cost,
        "is_free": is_free,
        "delivery": delivery,
        "delivery_zip_code": zip_code,
        "item_location": location,
        "import_fees": _strip_cta((rows.get("importCharges") or [None])[0], words),
        "notes": [e for e in extra if e] + [_strip_cta(v, words) for k, vs in rows.items()
                                            if k not in ("shipping", "deliverto", "importCharges") for v in vs],
    }


def _item_returns(modules, ld, words):
    atf = _keyed_values(_g(modules, "RETURNS_ATF_SECTION_MODULE", "sections", "returns") or {})
    details = [{"name": label, "value": " ".join(values)}
               for label, values in _labels_values(_g(modules, "RETURNS_SECTION_MODULE", "sections", "returns") or {})]
    policy = _g(ld, "offers", "hasMerchantReturnPolicy", 0) if isinstance(_g(ld, "offers", "hasMerchantReturnPolicy"), list) else None
    summary = _strip_cta((atf.get("returns") or [None])[0], words)
    accepted = None
    if summary:
        accepted = not words.match("no_returns", summary)
    return {
        "summary": summary,
        "is_accepted": accepted,
        "days": first_int(policy.get("merchantReturnDays")) if isinstance(policy, dict) and policy.get("merchantReturnDays") is not None else None,
        "details": details,
    }


def _item_variations(modules, words=lang.WORDS["en"]):
    """A multi-variation listing: the option menus and every combination with its price."""
    msku = _g(modules, "MSKU")
    if not isinstance(msku, dict):
        return None
    values = {}
    for value_id, value in (msku.get("menuItemMap") or {}).items():
        values[str(value_id)] = clean(value.get("displayName") or value.get("valueName")) if isinstance(value, dict) else None
    menus = []
    owner = {}
    for menu in msku.get("selectMenus") or []:
        name = clean(menu.get("displayLabel"))
        ids = [str(i) for i in menu.get("menuItemValueIds") or []]
        for value_id in ids:
            owner[value_id] = name
        menus.append({"name": name, "values": [values.get(i) for i in ids if values.get(i)]})
    combos = {}
    for combo, variation_id in (msku.get("variationCombinations") or {}).items():
        combos[str(variation_id)] = [{"name": owner.get(i), "value": values.get(i)} for i in str(combo).split("_")]
    variants = []
    for variation_id, variation in (msku.get("variationsMap") or {}).items():
        if not isinstance(variation, dict):
            continue
        quantity = _g(variation, "quantity") or {}
        stock = None
        if config_exact_stock():
            stock = first_int(_g(quantity, "quantityInput", "validations", 0, "maxValue"))
        availability, sold = _availability(quantity.get("availabilitySignal"), words)
        variants.append({
            "variation_id": str(variation_id),
            "options": combos.get(str(variation_id), []),
            "price": _state_money(_g(variation, "binModel", "price")),
            "is_out_of_stock": bool(quantity.get("outOfStock")),
            "availability": availability,
            "sold_count": sold,
            "quantity_available": stock,
        })
    return {"options": menus, "variants": variants}


def _availability(signal, words=lang.WORDS["en"]):
    """The stock line of the buy box, one span per fact ("More than 10 available", "123 sold")
    -> ("More than 10 available", 123)."""
    kept, sold = [], None
    for text in _span_texts(signal) or ([_spans(signal)] if _spans(signal) else []):
        match = words.match("sold", text.strip(" /·•"))
        if match and sold is None:
            sold = lang.count(next(group for group in match.groups() if group))
        else:
            kept.append(text)
    return clean(" ".join(kept).strip(" /·•")), sold


def config_exact_stock():
    """EBAY_EXACT_STOCK: the exact stock the page's data carries is returned
    only when the owner turns it on (the page itself prints "More than 10 available")."""
    try:
        import config
        return bool(getattr(config, "EBAY_EXACT_STOCK", False))
    except Exception:
        return False


def _item_reviews(modules, site, words):
    reviews = _g(modules, "REVIEWS")
    if not isinstance(reviews, dict):
        return None
    rows = []
    for record in reviews.get("reviewRecords") or []:
        info = record.get("purchaseInfo") or {}
        pairs = []
        for key, name in (("verifiedPurchase", "verified"), ("listingCondition", "condition"), ("soldBy", "sold_by")):
            text = _spans(info.get(key)) or ""
            if ":" in text:
                pairs.append((name, text.split(":", 1)[1]))
        author = re.sub(rf"^(?:{words.pattern('by').pattern})", "", _spans(record.get("author")) or "", flags=re.I).strip() or None
        rows.append({
            "review_id": str(record.get("reviewId")) if record.get("reviewId") else None,
            "title": clean(record.get("title")) if isinstance(record.get("title"), str) else _spans(record.get("title")),
            "text": _spans(record.get("description")),
            "rating": first_float(_g(record, "starRating", "averageRating", "value")),
            "date": _date(_spans(record.get("creationDate")) or record.get("creationDate")),
            "author": author,
            **_review_attributes(pairs, words),
            "label": _spans(record.get("reviewType")),
        })
    link = _g(reviews, "seeAllReviews", "action", "URL") or _g(reviews, "footer", "action", "URL") or ""
    match = re.search(r"/(?:p|product-reviews)/(\d+)", link)
    histogram = [{"stars": first_int(h.get("rating")), "count": first_int(h.get("count"))}
                 for h in reviews.get("ratingHistograms") or [] if isinstance(h, dict) and first_int(h.get("rating"))]
    return {
        "product_id": match.group(1) if match else None,
        "link": refs.product_link(match.group(1), site.country) if match else None,
        "rating": first_float(_g(reviews, "starRating", "averageRating", "value")),
        "ratings_count": lang.count(_spans(_g(reviews, "starRating", "count"))),
        "rating_histogram": histogram,
        "reviews": rows,
    }


def _card_reply(card):
    reply = _g(card, "followUpReplyFeedbacks", 0, "feedbackInfo")
    if not isinstance(reply, dict):
        return None
    who = _spans(reply.get("context")) or ""
    return {"from": who.split(":", 1)[1].strip() if ":" in who else (who or None),
            "when": (_spans(reply.get("contextTime")) or "").rstrip(".") or None,
            "comment": _spans(reply.get("comment"))}


def _feedback_card(card, site):
    info = card.get("feedbackInfo") or {}
    who = _spans(info.get("context")) or ""
    match = re.match(r"^(.+?)\s*\(([\d,.\u00a0\u202f ]+)\)$", who)
    summary = _spans(_g(info, "item", "itemSummary")) or ""
    item = _ITEM_NUMBER_RE.search(summary)       # "(#156831672234)", "(n°188816593028)", "(Nr. 188816593028)"
    return {
        "feedback_id": str(card.get("feedbackId")) if card.get("feedbackId") else None,
        "rating": (_g(info, "rating", "name") or "").lower() or None,
        "comment": _spans(info.get("comment")),
        "when": _spans(info.get("contextTime")),
        "is_verified_purchase": bool(_spans(info.get("verifiedPurchaseSignal"))),
        "from": {"username": match.group(1) if match else (who or None),
                 "feedback_score": lang.count(match.group(2)) if match else None},
        "item": {"item_id": item.group(1), "title": clean(summary[:item.start()]),
                 "link": refs.item_link(item.group(1), site.country)} if item else None,
        "image": _g(info, "image", "URL"),
        "reply": _card_reply(card),
    }


def _item_feedback(modules, site):
    """The seller feedback the item page shows: the totals, the rows about
    this item and the rows about the seller's other items. With two tabs the
    first is "This item (90)" and the second "All items"; a page without tabs
    shows the seller's feedback as one list."""
    module = _g(modules, "FEEDBACK_DETAIL_LIST_TABBED_V2") or _g(modules, "FEEDBACK_DETAIL_LIST_V2")
    if not isinstance(module, dict):
        return None
    tabs = module.get("feedbackTabViews") or [view for view in (module.get("feedbackView"),) if isinstance(view, dict)] or [module]
    this_item, all_items = [], []
    item_count = None
    for n, tab in enumerate(tabs):
        label = _spans(_g(tab, "tab", "label")) or ""
        cards = [_feedback_card(card, site) for card in tab.get("feedbackCards") or []]
        if n == 0 and len(tabs) > 1:
            match = re.search(r"\(([\d,.\u00a0\u202f ]+)\)", label)
            item_count = lang.count(match.group(1)) if match else None
            this_item = cards
        else:
            all_items += cards
    title = _spans(module.get("label")) or _spans(module.get("title")) or ""
    match = re.search(r"\(([\d,.\u00a0\u202f ]+)\)", title)
    return {"total_count": lang.count(match.group(1)) if match else None,
            "this_item_count": item_count, "this_item": this_item, "all_items": all_items}


def parse_item(html, item_id, is_ended=False, country=None):
    """An item page -> one listing record. An ended listing's page is sparse:
    the same keys, most of them null. `country` names the site the page is from."""
    site = refs.site(country)
    words = lang.words(site.language)
    model = page_model(html)
    if model is None:
        return None
    modules = model["modules"]
    ld = _g(modules, "JSONLD", "product")
    if not isinstance(ld, dict):
        ld = next((b for b in _ld_blocks(html) if b.get("@type") == "Product"), {})
    semantic = _g(modules, "SEMANTIC_DATA") or {}
    box = _g(modules, "BUY_BOX") or {}
    bid = box.get("bidPrice")
    bin_price = _g(box, "binModel", "price")
    is_auction = bid is not None
    price = _state_money(bid if is_auction else bin_price)
    if price is None and isinstance(_g(ld, "offers"), dict) and _g(ld, "offers", "price") is not None:
        amount = first_float(_g(ld, "offers", "price"))
        price = {"amount": int(amount) if amount == int(amount) else round(amount, 2),
                 "currency": _g(ld, "offers", "priceCurrency"), "original_amount": None, "original_currency": None}
    if price is None:        # an ended listing keeps its last price on a small card
        last = money(_spans(_g(modules, "ITEM_CONDENSED", "price")), site.currency)
        if last:
            price = {**last, "original_amount": None, "original_currency": None}
    price_text = _spans(bid if is_auction else bin_price) or ""
    actions = []
    for button in (_g(modules, "BUY_BOX_CTA", "buttons") or []) + (_g(modules, "BUY_BOX_CTA", "sections") or []):
        label = _spans(button.get("text") if isinstance(button, dict) and isinstance(button.get("text"), dict) else button)
        if label:
            actions.append(label)
    actions_text = fastjson.dumps(_g(modules, "BUY_BOX_CTA") or {})
    accepts_offers = ("Make offer" in actions_text or "MAKE_OFFER" in actions_text or "Best Offer" in actions_text
                      or "BEST_OFFER" in actions_text)

    condition_module = _g(modules, "CONDITION") or {}
    about_condition = None
    specifics = []
    condition_description = None
    seller_notes = None
    for key, item in (_g(modules, "ABOUT_THIS_ITEM", "sections", "features", "dataItems") or {}).items():
        if not isinstance(item, dict):
            continue
        label = _spans(_g(item, "labels", 0))
        values = [v for v in (_spans(v) for v in item.get("values") or []) if v]
        if not label or not values:
            continue
        if key == "condition":
            condition_description = clean(" ".join(filter(None, (_spans(t) for t in _g(item, "bubbleHelp", "messageText") or []))))
            # without a bubble the row itself reads "New with packaging: This item is brand new ..."
            about_condition, _, about_description = values[0].partition(": ")
            condition_description = condition_description or about_description or None
            condition_description = _strip_cta(condition_description, words, period=False) or ""
            continue
        if key == "sellerNotes":
            seller_notes = _strip_cta(values[0], words).strip("“”«»„\" ") if values[0] else None
            continue
        specifics.append({"name": label, "value": ", ".join(values) if len(values) > 1 else values[0]})

    breadcrumbs = []
    for crumb in (_g(modules, "SEOBREADCRUMBS", "modules", "breadcrumbsModule", "breadcrumbsList")
                  or _g(modules, "breadcrumbsModule", "breadcrumbsList") or []):
        name = _spans(crumb)
        link = (_g(crumb, "action", "URL") or "").split("?")[0] or None
        if name:
            breadcrumbs.append({"category_id": refs.category_link_id(link), "name": name, "link": link})
    description_link = _g(modules, "ITEM_DESCRIPTION_MIN_VIEW_MODULE", "sections", 0, "action", "URL")
    category_id = _query(description_link).get("category") if description_link else None
    if breadcrumbs and category_id and breadcrumbs[-1]["category_id"] is None:
        breadcrumbs[-1]["category_id"] = category_id

    quantity = _g(modules, "QUANTITY") or {}
    availability, sold = _availability(quantity.get("availabilitySignal"), words)
    watchers = first_int(_g(model, "data", "pixListingById", "pixListing", "listingRef", "listing", "watchCount"))
    if watchers is None:      # the heart's label rounds: "Add to watchlist - 4.4K watchers"
        watch_text = _g(modules, "PICTURE", "mainViewWatchAction", "offCallToAction", "accessibilityText") or ""
        _, dash, counted = watch_text.partition(" - ")          # the count follows the button's own label
        if dash and re.search(r"\d", counted):
            watchers = lang.count(counted)
    signals = []
    for section in _g(modules, "CONVERSATIONAL_SIGNALS", "sections") or []:
        for item in section.get("dataItems") or []:
            text = _spans(item)
            if text:
                signals.append(text)
    banner = _spans(_g(modules, "PICTURE", "bannerStatus")) or clean(_g(modules, "PICTURE", "bannerStatus"))
    if banner:
        signals.append(banner)

    tiers = []
    for entry in _g(modules, "VOLUME_PRICING", "group", "entries") or []:
        value = entry.get("paramValue") or {}
        tiers.append({
            "quantity": first_int(value.get("quantitySelected")),
            "label": _spans(entry.get("label")) or clean(entry.get("label")),
            "unit_price": _state_money(_g(value, "binModel", "price")),
            "savings": _spans(_g(value, "binModel", "additionalInfo", 0, "additionalText"))
            or _spans(_g(value, "binModel", "priceAdditionalInfo", "additionalText", 0)),
        })

    revision = _spans(_g(modules, "ITEM_SPEC_SUMMARY", "sections", "revisionHistory", "dataItems", "revisionHistory")) or ""
    last_updated = lang.date(revision)          # "Last updated on Dec 01, 2026 10:12:13 PST", "... le 01 déc. 2026 ..."
    offers = _g(ld, "offers") if isinstance(_g(ld, "offers"), dict) else {}
    payment_methods = []
    for method in offers.get("acceptedPaymentMethod") or []:
        name = clean(method.get("name")) if isinstance(method, dict) else None
        if name and name.replace("_", " ").title() not in payment_methods:
            payment_methods.append(name.replace("_", " ").title() if name.isupper() else name)
    promotion = _g(modules, "SME_BANNER", "htmlMessage")
    brand = _g(ld, "brand", "name") if isinstance(_g(ld, "brand"), dict) else _g(ld, "brand")
    status = (semantic.get("listingStatus") or ("ENDED" if is_ended else None))
    stock = first_int(_g(quantity, "quantityInput", "validations", 0, "maxValue")) if config_exact_stock() else None
    variations = _item_variations(modules, words)
    if price is not None:
        amounts = [v["price"]["amount"] for v in (variations or {}).get("variants") or [] if v.get("price")]
        price = {"amount": min(amounts + [price["amount"]]) if amounts else price["amount"],
                 "max_amount": max(amounts) if amounts and max(amounts) != min(amounts) else None,
                 "currency": price["currency"], "original_amount": price.get("original_amount"),
                 "original_currency": price.get("original_currency")}
    record = {
        "item_id": str(item_id),
        # the page breaks a long word with <wbr/>: not part of the title
        "title": clean(re.sub(r"<wbr\s*/?>", "", (_g(modules, "TITLE", "mainTitle") if isinstance(_g(modules, "TITLE", "mainTitle"), str)
                                                   else _spans(_g(modules, "TITLE", "mainTitle"))) or "")) or clean(ld.get("name")),
        "subtitle": _spans(_g(modules, "TITLE", "subTitle")),
        "link": refs.item_link(item_id, site.country),
        "status": status.lower() if status else None,
        "is_ended": bool(is_ended or (status and status.upper() != "ACTIVE")),
        "marketplace": clean(semantic.get("marketplaceListedOn")),
        "listed_at": iso_datetime(_g(semantic, "startDate", "value")) or iso_datetime(offers.get("availabilityStarts")),
        "ends_at": iso_datetime(_g(semantic, "endDate", "value")),
        "last_updated": last_updated,
        "price": price,
        "price_unit": "each" if words.match("each", price_text) else None,
        "is_auction": is_auction,
        "has_buy_it_now": bin_price is not None,
        "accepts_offers": accepts_offers,
        "auction": {
            "current_bid": _state_money(bid),
            "bid_count": first_int(_g(box, "bidInfo", "bidCount", "value")),
            "ends_at": iso_datetime(_g(box, "bidInfo", "endTime", "endTime", "value")),
            "buy_it_now_price": _state_money(bin_price) if bin_price is not None else None,
        } if is_auction else None,
        "condition": _dash(_spans(_g(condition_module, "displayValue")) or _spans(_g(condition_module, "displayValue", "text"))
                           or clean(about_condition)),
        "condition_description": condition_description,
        "seller_notes": seller_notes,
        "availability": availability or None,
        "is_out_of_stock": bool(quantity.get("outOfStock") or semantic.get("singleSkuOutOfStock")),
        "quantity_available": stock,
        "sold_count": sold,
        "watchers": watchers,
        "signals": signals,
        "badges": [b for b in [_spans(_g(modules, "TITLE", "badgeHighlight", "text")) or _spans(_g(modules, "TITLE", "badgeHighlight"))] if b],
        "programs": [clean(p) for p in _g(modules, "OFFERING_META", "eligiblePrograms") or [] if clean(p)],
        "promotion": clean(html_to_text(promotion)) if promotion else None,
        "brand": clean(brand),
        "model": clean(ld.get("model")),
        "mpn": clean(ld.get("mpn")),
        "gtin": clean(ld.get("gtin13") or ld.get("gtin12") or ld.get("gtin")),
        "images": _item_images(modules) or [{"link": i.get("url"), "description": clean(i.get("description")), "is_stock_photo": False}
                                            for i in ld.get("image") or [] if isinstance(i, dict) and i.get("url")],
        "videos": _item_videos(modules),
        "categories": breadcrumbs,
        "category_id": category_id or (breadcrumbs[-1]["category_id"] if breadcrumbs else None),
        "item_specifics": specifics,
        "variations": variations,
        "volume_pricing": tiers,
        "shipping": _item_shipping(modules, ld, site, words),
        "returns": _item_returns(modules, ld, words),
        "payment_methods": payment_methods,
        "seller": _item_seller(modules, ld),
        "product_reviews": _item_reviews(modules, site, words),
        "seller_feedback": _item_feedback(modules, site),
        "description": None,
        "description_link": description_link.split("?")[0] if description_link else None,
    }
    return record


def parse_item_description(html):
    """The seller's description page -> plain text (line breaks kept); None when it is empty."""
    if not html:
        return None
    soup = _soup(html)
    for node in soup(["script", "style", "noscript", "head"]):
        node.decompose()
    body = soup.select_one("#ds_div") or soup.body or soup
    text = html_to_text(body.decode_contents())
    text = re.sub(r"\n{3,}", "\n\n", text or "").strip()
    return text or None
