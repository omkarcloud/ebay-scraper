"""HTML / JSON -> clean dicts for every /ebay/* endpoint. Pure functions, no I/O.

What eBay serves (fixtures captured 2026-12-01 through US exits, ebay/fixtures/):

  * search pages (/sch/i.html): server-rendered cards (`li.s-card`), the
    rounded total ("57,000+ results"), the filter rail with counts, the
    pager. Cards after a "Results matching fewer words" notice are not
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
            A price range adds "max_amount".
  * dates   ISO where the site gives a full date ("Mar 04, 2004" ->
            "2004-03-04"; the item state carries ISO timestamps). What the
            site prints only as a period stays as written: a feedback row's
            "Past 6 months", a card's "6d 20h left".
  * counts  numbers; "45.4K" -> 45400, "11+ sold" -> 11.
  * keys    snake_case; `link` not `url`; booleans as questions; a missing
            value is null, the key always present.
"""
import json
import re
from urllib.parse import parse_qsl, unquote, urlparse

import fastjson
from bs4 import BeautifulSoup, Comment

from ebay import refs
from scraper_utils.dates import iso_date, iso_datetime
from scraper_utils.text import clean, html_to_text
from scraper_utils.values import first_float, first_int, scaled_number

# Currency signs as eBay prints them, longest first.
_CURRENCIES = (
    ("US $", "USD"), ("C $", "CAD"), ("CA $", "CAD"), ("AU $", "AUD"), ("NT$", "TWD"), ("HK$", "HKD"), ("S$", "SGD"),
    ("GBP", "GBP"), ("EUR", "EUR"), ("USD", "USD"), ("CAD", "CAD"), ("AUD", "AUD"), ("KRW", "KRW"), ("JPY", "JPY"),
    ("CHF", "CHF"), ("PLN", "PLN"), ("INR", "INR"), ("£", "GBP"), ("€", "EUR"), ("¥", "JPY"), ("₹", "INR"), ("$", "USD"),
)
_AMOUNT_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
# The condition labels of a search card's subtitle (the filter's own labels and the short forms cards print).
_CONDITIONS = {
    "brand new", "new", "new (other)", "new with tags", "new without tags", "new with box", "new without box",
    "new with defects", "open box", "pre-owned", "used", "parts only", "for parts or not working",
    "certified - refurbished", "excellent - refurbished", "very good - refurbished", "good - refurbished",
    "seller refurbished", "refurbished", "like new", "very good", "good", "acceptable", "not specified",
}
_PLACEHOLDER_ITEM = "123456"
# "_oaa" rides on the link that unticks a chosen item specific
_LINK_NOISE = ("_dcat", "rt", "_from", "_trksid", "_oac", "_oaa", "_fsrp", "_blrs", "_dmd", "_odkw", "_osacat", "_pgn")
# The rail's "Recently used filters" group: the filters the session's earlier searches chose
_RECENT_FILTERS = 'input[name="su-selection-group__recentlyUsedFilters"]'
_NOT_RESULTS_RE = re.compile(r"fewer words|No exact matches", re.I)
_SELLER_RE = re.compile(r"^(\S+)\s+([\d.]+)% positive \(([\d.,]+[KMB]?)\)$")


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
    """"$44.99" / "US $49.99/ea" / "C $15.11" -> {"amount": 44.99, "currency": "USD"}; no number -> None.
    Where the text holds eBay's own conversion ("C $25.00 (approx US $17.51)") the approximate amount is read."""
    text = clean(text)
    if not text:
        return None
    approx = re.search(r"approx\.?\s+(.+)$", text, re.I)
    if approx and _AMOUNT_RE.search(approx.group(1)):
        text = approx.group(1)
    found = _AMOUNT_RE.search(text)
    if not found:
        return None
    amount = first_float(found.group(0))
    if amount is None:
        return None
    currency = default_currency
    before = text[:found.start()].rstrip()
    after = text[found.end():].lstrip()
    for sign, code in _CURRENCIES:
        if before.endswith(sign) or after.startswith(sign):
            currency = code
            break
    return {"amount": int(amount) if amount == int(amount) else round(amount, 2), "currency": currency}


def _query(link):
    return dict(parse_qsl(urlparse(link or "").query, keep_blank_values=True))


def _item_link(link):
    """A card's tracking link -> the plain item link."""
    match = re.search(r"/itm/(?:[^/?#]+/)?(\d{9,14})", link or "")
    return refs.item_link(match.group(1)) if match else None


# ---- search --------------------------------------------------------------------------------------

def _card_seller(rows):
    """The seller row of a card: "onlyonedeal" + "99.6% positive (45.4K)"."""
    for texts in rows:
        for i, text in enumerate(texts):
            match = re.match(r"^([\d.]+)% positive \(([\d.,]+[KMB]?)\)$", text)
            if match:
                username = texts[i - 1].strip() if i else None
                return {"username": username, "feedback_percent": first_float(match.group(1)),
                        "feedback_count": scaled_number(match.group(2)), "is_top_rated": False, "store_link": None}, texts
    return None, None


def _shipping(text):
    """A card's delivery line -> {amount, currency, is_free, text}."""
    cost = money(text) if "$" in text or re.search(r"\d", text.split("delivery")[0]) else None
    is_free = text.lower().startswith("free") or None
    if cost and not is_free:
        return {"amount": cost["amount"], "currency": cost["currency"], "is_free": False, "text": text}
    return {"amount": 0 if is_free else None, "currency": "USD" if is_free else None, "is_free": bool(is_free) if is_free else None,
            "text": text}


def _card(li, position):
    link = None
    for a in li.select("a.s-card__link"):
        link = _item_link(a.get("href"))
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

    condition = subtitle = None
    attributes = []
    for row in li.select(".s-card__subtitle-row .s-card__subtitle"):
        spans = [clean(s.get_text(" ", strip=True)) for s in row.find_all("span", recursive=False)]
        spans = [s for s in spans if s]
        if not spans:
            continue
        if any(s.endswith("·") for s in spans):
            attributes += [s.rstrip("·").strip() for s in spans]
        elif len(spans) == 1 and spans[0].lower() in _CONDITIONS:
            condition = spans[0]
        elif condition is None and len(spans) == 1 and spans[0].lower().endswith("refurbished"):
            condition = spans[0]
        else:
            subtitle = " ".join(spans) if subtitle is None else subtitle

    card = {
        "item_id": item_id, "title": title, "link": link, "image": image_link, "position": position,
        "condition": condition, "subtitle": subtitle, "attributes": attributes,
        "price": None, "original_price": None, "coupon_price": None,
        "is_auction": False, "has_buy_it_now": False, "accepts_offers": False,
        "bid_count": None, "time_left": None, "ends": None,
        "shipping": None, "location": None, "has_free_returns": False,
        "sold_count": None, "watchers": None, "listed_ago": None,
        "seller": None, "product": None, "labels": [], "promotions": [], "notes": [],
    }
    for signal in li.select(".s-card__caption .signal"):
        label = _text(signal)
        if label:
            card["labels"].append(label.title() if label.isupper() else label)
    for badge in li.select(".s-card__program-badge-container"):
        text = _text(badge.select_one(".su-styled-text")) or _text(badge)
        if not text:
            continue
        match = _SELLER_RE.match(text)
        if match and "sellerOrStoreInfo" in " ".join(badge.get("class") or []):
            # the other seller layout: one badge with the name, the feedback and a "Top Rated Plus" icon
            icon = badge.select_one(".su-icon")
            card["seller"] = {"username": match.group(1), "feedback_percent": first_float(match.group(2)),
                              "feedback_count": scaled_number(match.group(3)),
                              "is_top_rated": bool(icon is not None and "top rated" in (icon.get("aria-label") or "").lower()),
                              "store_link": None}
        else:
            card["labels"].append(text)

    rating = li.select_one(".s-card__reviews")
    if rating is not None:
        stars = first_float(_text(rating.select_one(".x-star-rating .clipped")))
        count_node = rating.select_one(".s-card__reviews-count")
        count = first_int(_own_text(count_node.find("span")) if count_node and count_node.find("span") else None)
        href = (rating.find("a") or {}).get("href") if rating.find("a") else None
        product_id = None
        match = re.search(r"/p/(\d+)", href or "")
        if match:
            product_id = match.group(1)
        card["product"] = {"product_id": product_id, "link": refs.product_link(product_id) if product_id else None,
                           "rating": stars, "ratings_count": count}

    store = li.select_one("a.s-card__seller-logo")
    rows = []
    for row in li.select(".s-card__attribute-row"):
        if row.select_one(".s-card__program-badge, .s-card__seller-logo, .s-card__reviews"):
            continue
        prices = [_text(p) for p in row.select(".s-card__price")]
        prices = [p for p in prices if p and p.lower() != "to"]
        if prices:
            low = money(prices[0])
            if low:
                card["price"] = dict(low)
                if len(prices) > 1 and money(prices[-1]):
                    card["price"]["max_amount"] = money(prices[-1])["amount"]
                else:
                    card["price"]["max_amount"] = None
            struck = row.select_one(".strikethrough")
            if struck is not None:
                card["original_price"] = money(_text(struck))
            continue
        timer = row.select_one(".s-card__time")
        if timer is not None:
            card["time_left"] = _text(timer.select_one(".s-card__time-left"))
            ends = _text(timer.select_one(".s-card__time-end"))
            card["ends"] = ends.strip("()") if ends else None
            card["is_auction"] = True
        texts = []
        for span in row.find_all("span", recursive=False):
            if "s-card__time" in (span.get("class") or []):
                continue
            text = clean(span.get_text(" ", strip=True))
            if text and text != "·":
                texts.append(text)
        if texts:
            rows.append(texts)

    seller, seller_row = _card_seller(rows)
    if seller:
        card["seller"] = seller
    if card["seller"] is not None and store is not None and store.get("href"):
        card["seller"]["store_link"] = store.get("href").replace("http://", "https://")
    for texts in rows:
        if texts is seller_row:
            continue
        joined = " ".join(texts)
        low = joined.lower()
        if re.match(r"^\d[\d,]* bids?$", low):
            card["bid_count"] = first_int(joined)
            card["is_auction"] = True
        elif low == "buy it now":
            card["has_buy_it_now"] = True
        elif low == "or best offer":
            card["accepts_offers"] = True
        elif low.endswith("with coupon") and "$" in texts[0] and len(texts) > 1:
            card["coupon_price"] = money(texts[0])
        elif low.startswith("located in "):
            card["location"] = joined[len("Located in "):]
        elif low == "free returns":
            card["has_free_returns"] = True
        elif re.match(r"^[\d,]+\+? sold$", low):
            card["sold_count"] = first_int(joined.replace(",", ""))
        elif re.match(r"^[\d,]+\+? watchers?$", low):
            card["watchers"] = first_int(joined.replace(",", ""))
        elif low.startswith("listed ") and low.endswith(" ago"):
            card["listed_ago"] = joined[len("Listed "):-len(" ago")]
        elif "delivery" in low or "shipping" in low:
            if card["shipping"] is None:
                card["shipping"] = _shipping(joined)
            else:
                card["notes"].append(joined)
        elif "coupon" in low or low.startswith("save ") or "% off" in low:
            card["promotions"].append(joined)
        elif low in ("last one", "almost gone", "benefits charity") or low.startswith("only "):
            card["labels"].append(joined)
        else:
            card["notes"].append(joined)
    if card["price"] is not None and not card["is_auction"]:
        # a fixed-price card prints "Buy It Now" or, when the seller takes offers, "or Best Offer" in
        # its place: both are bought at the price shown (the Buy It Now filter counts both)
        card["has_buy_it_now"] = True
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
            count = scaled_number((_text(a.select_one(".su-selection-group__label__count")) or "").strip("()"))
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


def parse_search(html, page=1, per_page=60):
    """A search page -> {is_total_estimated, items, categories, filters,
    related_searches, pagination}; the total is in the pagination block
    (rounded by the site when is_total_estimated). A search without results,
    and a page past the end, give no items."""
    soup = _soup(html)
    heading = soup.select_one(".srp-controls__count-heading")
    total = None
    estimated = False
    if heading is not None:
        text = _text(heading) or ""
        match = re.match(r"^([\d,]+)\s*(\+)?\s*results?", text)
        if match:
            total = int(match.group(1).replace(",", ""))
            estimated = bool(match.group(2))
    items = []
    rewritten = False
    for node in soup.select("#srp-river-results .srp-river-answer--REWRITE_START, #srp-river-results li.s-card"):
        if "s-card" not in (node.get("class") or []):
            # the notice block has two uses: "Results matching fewer words" / "No exact matches found"
            # (what follows is not this search's results) and "We've streamlined your search
            # results" on a price sort (what follows is)
            if _NOT_RESULTS_RE.search(_text(node) or ""):
                rewritten = True
            continue
        if rewritten:
            continue
        card = _card(node, len(items) + 1)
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

def parse_categories(html):
    """The "all categories" page -> [{category_id, name, link, parent, children}]:
    the top categories (the page's headings) with the categories under each."""
    soup = _soup(html)
    tops = []
    seen = set()
    for heading in soup.select("h2"):
        name = _text(heading)
        container = heading.find_parent(["section", "div"])
        if not name or container is None:
            continue
        top_link = heading.find("a") or container.find("a", href=re.compile(r"/b/"))
        children = []
        for a in container.select('a[href*="/b/"]'):
            child = _text(a)
            link = (a.get("href") or "").split("?")[0]
            cid = refs.category_link_id(link)
            if not child or not cid or (cid, child) in seen or child == name:
                continue
            seen.add((cid, child))
            children.append({"category_id": cid, "name": child, "link": link})
        if not children:
            continue
        top_href = (top_link.get("href") or "").split("?")[0] if top_link is not None else None
        tops.append({"category_id": refs.category_link_id(top_href), "name": name, "link": top_href, "children": children})
    return tops


# ---- feedback ------------------------------------------------------------------------------------

def _feedback_row(tr):
    rating = tr.select_one(".card__rating svg")
    comment = tr.select_one(".card__comment span")
    item_text = _text(tr.select_one(".card__item")) or ""
    item_id = None
    match = re.search(r"\(#\s*(\d{9,14})\s*\)", item_text)
    if match:
        item_id = match.group(1)
    item_title = clean(re.sub(r"\(#\s*\d{9,14}\s*\)\s*$", "", item_text)) if item_text else None
    # "Buyer: 4***6" in one span; a seller's name is a link after the "Seller: " span, its score a link too
    who = " ".join(filter(None, (_text(tr.select_one(".card__from span")), _text(tr.select_one(".card__from > a")))))
    role = None
    username = who
    match = re.match(r"^(Buyer|Seller):\s*(.+)$", who)
    if match:
        role, username = match.group(1).lower(), match.group(2)
    score = first_int(_text(tr.select_one(".card__from .no-wrap span, .card__from .no-wrap a")))
    cells = tr.find_all("td", recursive=False)
    when = _text(cells[-1].find("span")) if cells else None
    side = [t for t in (_text(d) for d in (cells[1].find_all("div", recursive=False) if len(cells) > 1 else [])) if t]
    image = tr.select_one(".card__image img")
    comment_text = clean(comment.get_text(" ", strip=True)) if comment is not None else None
    return {
        "feedback_id": tr.get("data-feedback-id"),
        "rating": (rating.get("data-test-type") or "").lower() or None if rating is not None else None,
        "comment": comment_text,
        "is_automated": "eBay automated feedback" in side,
        "is_verified_purchase": "Verified purchase" in side,
        "when": when,
        "item": {"item_id": item_id, "title": item_title, "link": refs.item_link(item_id) if item_id else None,
                 "price": money(_text(tr.select_one(".card__price")))},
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


def parse_feedback(html, username, page=1, per_page=25):
    """A feedback profile page -> the member's profile block, the feedback
    counts, the detailed seller ratings and this page's feedback rows."""
    soup = _soup(html)
    details = soup.select_one("section.userDetails")
    score = positive = member_since = country = None
    store = None
    if details is not None:
        node = details.select_one('[aria-label^="Feedback score is"]')
        score = first_int(_text(node))
        text = _text(details) or ""
        match = re.search(r"Positive Feedback \(last 12 months\):\s*([\d.]+)%", text)
        positive = first_float(match.group(1)) if match else None
        match = re.search(r"Member since:\s*([A-Za-z]{3}-\d{2}-\d{2})(?:\s+in\s+([A-Za-z .'\-]+?))?(?=\s*(?:Top-rated|$|\s{2}|Member|Icon))", text)
        if match:
            member_since = iso_date(_short_date(match.group(1)))
            country = clean(match.group(2))
        a = details.select_one('a[href*="stores.ebay."], a[href*="/str/"]')
        store = a.get("href").replace("http://", "https://") if a is not None else None
    is_top_rated = bool(details is not None and "Top-rated seller" in (_text(details) or ""))

    ratings = {}
    table = soup.select_one("section.overall-rating-summary table")
    if table is not None:
        periods = ["last_month", "last_6_months", "last_12_months"]
        for tr in table.select("tbody tr"):
            kind = (_text(tr.find("th")) or "").lower()
            cells = [first_int(_text(td)) for td in tr.find_all("td")]
            if kind in ("positive", "neutral", "negative"):
                ratings[kind] = {period: (cells[i] if i < len(cells) else None) for i, period in enumerate(periods)}
    detailed = []
    for li in soup.select("table.dsrTable li"):
        name = _text(li.find("span"))
        stars = li.select_one(".stars")
        rating = first_float((stars.get("aria-label") or "").split("/")[0]) if stars is not None else None
        count = first_int((_text(li.select_one(".number")) or "").strip("()").replace(",", ""))
        if name:
            detailed.append({"name": name, "rating": rating, "ratings_count": count})

    total = None
    node = soup.select_one(".totalFeedback")
    if node is not None:
        match = re.search(r"([\d,]+)\s+Feedback", _text(node) or "")
        total = int(match.group(1).replace(",", "")) if match else None
    revised = automated = None
    if node is not None:
        match = re.search(r"Revised feedback:\s*([\d,]+)", _text(node) or "")
        revised = int(match.group(1).replace(",", "")) if match else None
    match = re.search(r"automated feedback:\s*([\d,]+)", _text(soup.select_one(".autoFeedbackBubbleHelp")) or "")
    if match:
        automated = int(match.group(1).replace(",", ""))
    rows = []
    for tr in soup.select("tr[data-feedback-id], tr.reply"):
        if tr.get("data-feedback-id"):
            rows.append(_feedback_row(tr))
        elif rows and rows[-1]["reply"] is None:
            rows[-1]["reply"] = _feedback_reply(tr)
    total_pages = -(-total // per_page) if total is not None else None
    return {
        "username": username,
        "link": refs.feedback_link(username),
        "feedback_score": score,
        "positive_feedback_percent": positive,
        "member_since": member_since,
        "country": country,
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


def _short_date(value):
    """"Mar-03-04" (the feedback page's member date) -> "Mar 03, 2004"."""
    match = re.match(r"^([A-Za-z]{3})-(\d{2})-(\d{2})$", value or "")
    if not match:
        return value
    year = int(match.group(3))
    year += 2000 if year < 95 else 1900     # eBay opened in 1995
    return f"{match.group(1)} {match.group(2)}, {year}"


# ---- product reviews -----------------------------------------------------------------------------

def _review_attributes(pairs):
    out = {"is_verified_purchase": None, "condition": None, "sold_by": None}
    for name, value in pairs:
        name = (name or "").strip(" :•").lower()
        value = clean(value)
        if name == "verified purchase":
            out["is_verified_purchase"] = (value or "").lower() == "yes"
        elif name == "condition":
            out["condition"] = value
        elif name == "sold by":
            out["sold_by"] = value
    return out


def parse_product_reviews(html, product_id, page=1):
    """A product's reviews page -> the rating summary and this page's reviews."""
    soup = _soup(html)
    title = _text(soup.select_one("h1, .product-header h2")) or None
    rating = ratings_count = None
    summary = soup.select_one(".ebay-review-start-rating, .reviews-right .ebay-review-start-rating")
    if summary is not None:
        rating = first_float(_text(summary))
    for node in soup.select(".ebay-reviews-count, .reviews-total, .ebay-review-total"):
        ratings_count = ratings_count or first_int((_text(node) or "").replace(",", ""))
    text = _text(soup.select_one(".reviews-right, .ebay-content-wrapper, body")) or ""
    if ratings_count is None:
        match = re.search(r"([\d,]+)\s+product ratings?", text)
        ratings_count = int(match.group(1).replace(",", "")) if match else None
    if rating is None:
        match = re.search(r"([\d.]+)\s+out of 5 stars", text)
        rating = first_float(match.group(1)) if match else None
    histogram = []
    for li in soup.select(".reviews-histogram .ebay-review-item"):
        stars = first_int(_own_text(li.select_one(".ebay-review-item-stars")))
        count = first_int((_text(li.select_one(".ebay-review-item-c")) or "").replace(",", ""))
        if stars:
            histogram.append({"stars": stars, "count": count})
    reviews_total = None
    match = re.search(r"([\d,]+)\s+Reviews?\b", text)
    if match:
        reviews_total = int(match.group(1).replace(",", ""))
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
            "date": iso_date(date.get("content") or _text(date)) if date is not None else None,
            "author": {"username": _text(author), "link": refs.user_link(_text(author)) if _text(author) else None},
            **_review_attributes(pairs),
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
        "link": refs.product_link(product_id),
        "rating": rating,
        "ratings_count": ratings_count,
        "rating_histogram": histogram,
        "review_highlights": highlights,
        "reviews": reviews,
        "pagination": {"page": page, "items_per_page": refs.REVIEWS_PAGE_SIZE, "has_next": has_next,
                       "total_pages": total_pages, "total_count": reviews_total},
    }


# ---- sellers -------------------------------------------------------------------------------------

def _seller_stat(card, word):
    """The bold number in front of `word` on the seller card ("167K items sold")."""
    for div in card.select(".str-seller-card__store-stats-content > div"):
        text = _text(div) or ""
        if word in text:
            return text
    return None


def parse_seller(html, link):
    """A store's About page, or a user's profile page (a seller without a
    store) -> one seller record. Both pages share the seller card and the
    About block; only a user page prints its feedback counts."""
    soup = _soup(html)
    card = soup.select_one(".str-seller-card")
    canonical = soup.select_one('link[rel="canonical"]')
    page_link = (canonical.get("href") if canonical is not None else link or "").split("?")[0] or link
    has_store = "/str/" in (page_link or "")
    name = _text(card.select_one("h1")) if card is not None else None
    logo = card.select_one("img.str-header__logo--img") if card is not None else None
    banner = soup.select_one(".str-header__banner img")
    feedback_text = _seller_stat(card, "positive feedback") if card is not None else None
    sold_text = _seller_stat(card, "items sold") if card is not None else None
    followers_text = _seller_stat(card, "followers") if card is not None else None
    feedback_count = None
    if feedback_text:
        match = re.search(r"\(([\d.,]+[KMB]?)\)", feedback_text)
        feedback_count = scaled_number(match.group(1)) if match else None

    about = soup.select_one(".str-about-description")
    description = None
    info = {}
    if about is not None:
        body = about.select_one(".str-about-description__description span")
        description = html_to_text(body.decode_contents()) if body is not None else None
        description = description.strip() if description and description.strip() else None
        for span in about.select(".str-about-description__seller-info > span"):
            parts = [_text(s) for s in span.find_all("span", recursive=False)]
            if len(parts) >= 2 and parts[0]:
                info[parts[0].rstrip(": ").lower()] = parts[1]
    username = info.get("seller") or (None if has_store else name)
    if username is None and not has_store and page_link:
        username = page_link.rstrip("/").rsplit("/", 1)[-1]
    slug = page_link.split("/str/", 1)[1].split("/")[0] if has_store else None

    ratings = None
    block = soup.select_one(".fdbk-overall-rating__details")
    if block is not None:
        ratings = {}
        for element in block.select(".rating-element"):
            spans = element.find_all("span")
            kind = (_text(spans[0]) or "").lower() if spans else ""
            if kind in ("positive", "neutral", "negative"):
                ratings[kind] = first_int(_text(element.select_one(".INLINE_LINK")))
    categories = []
    for a in soup.select(".str-categories__L1Category a.str-categories__single--option"):
        label = clean(a.get("aria-label")) or _text(a)
        if label and label not in categories and label != "All categories":
            categories.append(label)
    return {
        "username": username.lower() if username else None,
        "name": name,
        "link": page_link,
        "has_store": has_store,
        "store_slug": slug,
        "logo": logo.get("src") if logo is not None else None,
        "banner": banner.get("src") if banner is not None else None,
        "description": description,
        "location": info.get("location"),
        "member_since": iso_date(info.get("member since")) if info.get("member since") else None,
        "is_top_rated": soup.select_one(".str-top-rated-seller") is not None,
        "positive_feedback_percent": first_float(feedback_text) if feedback_text else None,
        "feedback_count": feedback_count,
        "items_sold": scaled_number(sold_text) if sold_text else None,
        "followers": scaled_number(followers_text) if followers_text else None,
        "feedback_last_12_months": ratings,
        "store_categories": categories,
        "feedback_link": refs.feedback_link(username.lower()) if username else None,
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


def _product_card(card):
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
    shipping = next((t for t in logistics if "shipping" in t.lower() or "delivery" in t.lower()), None)
    ship_cost = money(shipping) if shipping and re.search(r"\d", shipping) else None
    return {
        "item_id": item_id,
        "title": title,
        "link": refs.item_link(item_id) if item_id else None,
        "image": image.get("src") if image is not None else None,
        "condition": _text(card.select_one(".x-card_details-condition")),
        "price": money(_text(card.select_one(".x-card_details-price"))),
        "additional_price": _text(card.select_one(".x-card_details-additionalPrice")),
        "shipping": {"amount": ship_cost["amount"] if ship_cost else (0 if shipping and "free" in shipping.lower() else None),
                     "currency": (ship_cost or {}).get("currency") or ("USD" if shipping and "free" in shipping.lower() else None),
                     "is_free": bool(shipping and "free" in shipping.lower()) if shipping else None, "text": shipping},
        "notes": [t for t in logistics if t != shipping],
    }


def _page_review(node):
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
        "date": iso_date(_text(node.select_one(".x-review-section__date"))),
        "author": {"username": _text(author), "link": refs.user_link(_text(author)) if _text(author) else None},
        **_review_attributes(pairs),
        "label": _text(node.select_one(".signal")),
    }


def parse_product(html, product_id):
    """A catalog product page (/p/<epid>) -> the product's identifiers and
    features, its rating, the offer the page features, the listings of the
    product and the reviews the page shows."""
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
    ratings_count = first_int((_text(summary.select_one(".ux-summary__count")) or "").replace(",", "")) if summary is not None else None
    if rating is None and isinstance(ld.get("aggregateRating"), dict):
        rating = first_float(ld["aggregateRating"].get("ratingValue"))
        ratings_count = first_int(ld["aggregateRating"].get("reviewCount"))
    histogram = []
    for li in soup.select(".ux-histogram__item"):
        stars = first_int(_text(li.select_one(".ux-histogram__item--bar--stars")))
        count = first_int((_text(li.select_one(".ux-histogram__item--bar--c")) or "").replace(",", ""))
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
            match = re.match(r"^(.+?)\s*\(([\d,]+)\)$", text or "")
            if match:
                seller_name, seller_count = match.group(1), int(match.group(2).replace(",", ""))
            elif text and "positive" in text:
                seller_percent = first_float(text)
        shipping = _text(right.select_one(".x-shipping-cost"))
        condition = _text(right.select_one('.x-item-condition-text [aria-hidden="true"]')) or _text(right.select_one(".x-item-condition-text"))
        featured = {
            "price": money(_text(right.select_one(".x-price-primary"))),
            "shipping": shipping,
            "condition": condition,
            "delivery": [t for t in (_text(n) for n in right.select(".x-delivery-message__textual-display")) if t],
            "seller": {"username": seller_name, "feedback_score": seller_count, "feedback_percent": seller_percent},
        }

    listings_holder = _section_after(soup, "All listings for this product")
    listings = [_product_card(card) for card in (listings_holder.select(".x-card") if listings_holder is not None else [])]
    description = _text(soup.select_one(".x-item-description .ux-layout-section__textual-display")) or _text(soup.select_one(".x-sku-description"))
    if description and description.lower().startswith("see full description"):
        description = None
    images = [i for i in (ld.get("image") or []) if isinstance(i, str)]
    return {
        "product_id": product_id,
        "title": _text(soup.select_one("h1.x-item-title__mainTitle")) or clean(ld.get("name")),
        "link": refs.product_link(product_id),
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
        "reviews": [_page_review(node) for node in soup.select(".x-review-section")],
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


def _dash(text):
    """A placeholder dash ("--") -> None."""
    return None if text is None or not text.strip("-– ") else text


def _strip_cta(text):
    """A value without the page's own link words at its end ("... See details")."""
    return clean(re.sub(r"\s*\.?\s*(See details|Learn more|Read more|View all revisions)\s*$", "", text or "")) if text else None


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


def _month_year(text):
    """"Mar 2004" -> "2004-03"; anything else -> None."""
    match = re.match(r"^([A-Za-z]{3})[a-z]*\s+(\d{4})$", text or "")
    months = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    if not match or match.group(1).lower() not in months:
        return None
    return f"{match.group(2)}-{months.index(match.group(1).lower()) + 1:02d}"


def _item_seller(modules, ld):
    card = _g(modules, "SELLER_CARD_ATF", "sections", 0) or {}
    store_sections = _g(modules, "STORE_INFORMATION", "sections") or []
    store = next((s for s in store_sections if isinstance(s, dict) and (s.get("subTitles") or s.get("sellerBio") or s.get("logo"))), {})
    name = _spans(card.get("sellerName")) or _spans(_g(modules, "STORE_INFORMATION", "title"))
    link = (_g(card, "sellerName", "action", "URL") or _g(modules, "STORE_INFORMATION", "title", "action", "URL") or "").split("?")[0] or None
    percent = score = sold = None
    for item in card.get("dataItems") or []:
        text = _spans(item) or ""
        if "positive" in text:
            percent = first_float(text)
    for item in card.get("sellerNameDataItems") or []:
        text = (_spans(item) or "").strip("() ")
        if re.match(r"^[\d,]+$", text):
            score = int(text.replace(",", ""))
    subtitle = _spans(_g(store, "subTitles", 0)) or ""
    match = re.search(r"([\d.,]+[KMB]?)\s+items? sold", subtitle)
    if match:
        sold = scaled_number(match.group(1))
    if percent is None and "positive" in subtitle:
        percent = first_float(subtitle)
    joined = None
    for item in store.get("dataItems") or []:
        text = _spans(item) or ""
        if text.startswith("Joined"):
            joined = text[len("Joined"):].strip()
    ratings = []
    for detail in _g(modules, "DETAILED_SELLER_RATING_SUMMARY_V2", "ratingDetails") or []:
        label = _spans(detail.get("ratingLabel"))
        if label:
            ratings.append({"name": label, "rating": first_float(_g(detail, "starRating", "averageRating", "value"))})
    confidence = [_spans(s.get("title")) for s in _g(modules, "SHOP_WITH_CONFIDENCE", "sections") or [] if isinstance(s, dict)]
    return {
        "username": clean(_g(modules, "SEMANTIC_DATA", "sellerUserName")),
        "name": name,
        "link": link,
        "has_store": bool(link and "/str/" in link),
        "logo": _g(card, "profileLogo", "URL") or _g(store, "logo", "URL"),
        "feedback_percent": percent,
        "feedback_score": score,
        "items_sold": sold,
        "member_since": _month_year(joined),
        "about": _spans(_g(store, "sellerBio")),
        "is_top_rated": any(c and "Top Rated" in c for c in confidence),
        "detailed_ratings": ratings,
    }


_ESTIMATE_RE = re.compile(r"^(Get it|Estimated|Est\. delivery|Delivered|Arrives)\b", re.I)


def _item_shipping(modules, ld):
    atf = _g(modules, "SHIPPING_ATF_SECTION_MODULE", "sections", "shipping") or {}
    rows = dict(_labels_values(atf))
    shipping_values = rows.get("Shipping") or []
    summary = _strip_cta(shipping_values[0]) if shipping_values else None
    location = next((v.split(":", 1)[1].strip() for v in shipping_values if v.startswith("Located in:")), None)
    extra = [_strip_cta(v) for v in shipping_values[1:] if not v.startswith("Located in:")]
    delivery = _strip_cta((rows.get("Delivery") or [None])[0])
    if delivery is None:
        # a fast-shipping listing writes its estimate inside the Shipping row:
        # "Free 2-4 day delivery" / "Get it between Thu, Dec 3 and Sat, Dec 5 to 10025"
        estimate = next((e for e in extra if e and _ESTIMATE_RE.match(e)), None)
        if estimate:
            delivery = estimate
            extra = [e for e in extra if e != estimate]
    zip_code = None
    match = re.search(r"\bto\s+([A-Z0-9][A-Z0-9 \-]{2,9})$", delivery or "")
    if match:
        zip_code = match.group(1)
    cost = None
    is_free = None
    if summary:
        is_free = summary.lower().startswith("free")
        cost = {"amount": 0, "currency": "USD"} if is_free else (money(summary) if re.search(r"\d", summary) else None)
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
        "import_fees": _strip_cta((rows.get("Import fees") or [None])[0]),
        "notes": [e for e in extra if e] + [_strip_cta(v) for k, vs in rows.items() if k not in ("Shipping", "Delivery", "Import fees") for v in vs],
    }


def _item_returns(modules, ld):
    atf = dict(_labels_values(_g(modules, "RETURNS_ATF_SECTION_MODULE", "sections", "returns") or {}))
    details = [{"name": label, "value": " ".join(values)}
               for label, values in _labels_values(_g(modules, "RETURNS_SECTION_MODULE", "sections", "returns") or {})]
    policy = _g(ld, "offers", "hasMerchantReturnPolicy", 0) if isinstance(_g(ld, "offers", "hasMerchantReturnPolicy"), list) else None
    summary = _strip_cta((atf.get("Returns") or [None])[0])
    accepted = None
    if summary:
        accepted = not re.search(r"does not accept|no returns", summary, re.I)
    return {
        "summary": summary,
        "is_accepted": accepted,
        "days": first_int(policy.get("merchantReturnDays")) if isinstance(policy, dict) and policy.get("merchantReturnDays") is not None else None,
        "details": details,
    }


def _item_variations(modules):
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
        availability, sold = _availability(_spans(quantity.get("availabilitySignal")))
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


def _availability(text):
    """"More than 10 available123 sold" -> ("More than 10 available", 123)."""
    text = text or ""
    sold = None
    match = re.search(r"([\d,]+)\s+sold", text)
    if match:
        sold = int(match.group(1).replace(",", ""))
        text = text[:match.start()] + text[match.end():]
    return clean(text.strip(" /·•")), sold


def config_exact_stock():
    """EBAY_EXACT_STOCK: the exact stock the page's data carries is returned
    only when the owner turns it on (the page itself prints "More than 10 available")."""
    try:
        import config
        return bool(getattr(config, "EBAY_EXACT_STOCK", False))
    except Exception:
        return False


def _item_reviews(modules):
    reviews = _g(modules, "REVIEWS")
    if not isinstance(reviews, dict):
        return None
    rows = []
    for record in reviews.get("reviewRecords") or []:
        info = record.get("purchaseInfo") or {}
        pairs = []
        for key in ("verifiedPurchase", "listingCondition", "soldBy"):
            text = _spans(info.get(key)) or ""
            if ":" in text:
                pairs.append(tuple(text.split(":", 1)))
        author = (_spans(record.get("author")) or "").replace("by ", "", 1).strip() or None
        rows.append({
            "review_id": str(record.get("reviewId")) if record.get("reviewId") else None,
            "title": clean(record.get("title")) if isinstance(record.get("title"), str) else _spans(record.get("title")),
            "text": _spans(record.get("description")),
            "rating": first_float(_g(record, "starRating", "averageRating", "value")),
            "date": iso_date(_spans(record.get("creationDate")) or record.get("creationDate")),
            "author": author,
            **_review_attributes(pairs),
            "label": _spans(record.get("reviewType")),
        })
    link = _g(reviews, "seeAllReviews", "action", "URL") or _g(reviews, "footer", "action", "URL") or ""
    match = re.search(r"/(?:p|product-reviews)/(\d+)", link)
    histogram = [{"stars": first_int(h.get("rating")), "count": first_int(h.get("count"))}
                 for h in reviews.get("ratingHistograms") or [] if isinstance(h, dict) and first_int(h.get("rating"))]
    return {
        "product_id": match.group(1) if match else None,
        "link": refs.product_link(match.group(1)) if match else None,
        "rating": first_float(_g(reviews, "starRating", "averageRating", "value")),
        "ratings_count": first_int((_spans(_g(reviews, "starRating", "count")) or "").replace(",", "")),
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


def _feedback_card(card):
    info = card.get("feedbackInfo") or {}
    who = _spans(info.get("context")) or ""
    match = re.match(r"^(.+?)\s*\(([\d,]+)\)$", who)
    summary = _spans(_g(info, "item", "itemSummary")) or ""
    item = re.search(r"\(#\s*(\d{9,14})\s*\)\s*$", summary)
    return {
        "feedback_id": str(card.get("feedbackId")) if card.get("feedbackId") else None,
        "rating": (_g(info, "rating", "name") or "").lower() or None,
        "comment": _spans(info.get("comment")),
        "when": _spans(info.get("contextTime")),
        "is_verified_purchase": bool(_spans(info.get("verifiedPurchaseSignal"))),
        "from": {"username": match.group(1) if match else (who or None),
                 "feedback_score": int(match.group(2).replace(",", "")) if match else None},
        "item": {"item_id": item.group(1), "title": clean(summary[:item.start()]),
                 "link": refs.item_link(item.group(1))} if item else None,
        "image": _g(info, "image", "URL"),
        "reply": _card_reply(card),
    }


def _item_feedback(modules):
    """The seller feedback the item page shows: the totals, the rows about
    this item and the rows about the seller's other items."""
    module = _g(modules, "FEEDBACK_DETAIL_LIST_TABBED_V2") or _g(modules, "FEEDBACK_DETAIL_LIST_V2")
    if not isinstance(module, dict):
        return None
    tabs = module.get("feedbackTabViews") or [module]
    this_item, all_items = [], []
    item_count = None
    for tab in tabs:
        label = _spans(_g(tab, "tab", "label")) or ""
        cards = [_feedback_card(card) for card in tab.get("feedbackCards") or []]
        if label.startswith("This item"):
            match = re.search(r"\(([\d,]+)\)", label)
            item_count = int(match.group(1).replace(",", "")) if match else None
            this_item = cards
        else:
            all_items += cards
    title = _spans(module.get("label")) or _spans(module.get("title")) or ""
    match = re.search(r"\(([\d,]+)\)", title)
    return {"total_count": int(match.group(1).replace(",", "")) if match else None,
            "this_item_count": item_count, "this_item": this_item, "all_items": all_items}


def parse_item(html, item_id, is_ended=False):
    """An item page -> one listing record. An ended listing's page is sparse:
    the same keys, most of them null."""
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
        last = money(_spans(_g(modules, "ITEM_CONDENSED", "price")))
        if last:
            price = {**last, "original_amount": None, "original_currency": None}
    price_text = _spans(bid if is_auction else bin_price) or ""
    actions = []
    for button in (_g(modules, "BUY_BOX_CTA", "buttons") or []) + (_g(modules, "BUY_BOX_CTA", "sections") or []):
        label = _spans(button.get("text") if isinstance(button, dict) and isinstance(button.get("text"), dict) else button)
        if label:
            actions.append(label)
    actions_text = fastjson.dumps(_g(modules, "BUY_BOX_CTA") or {})
    accepts_offers = "Make offer" in actions_text or "MAKE_OFFER" in actions_text or "Best Offer" in actions_text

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
            condition_description = clean(re.sub(r"\s*See all condition definitions\s*$", "", condition_description or ""))
            continue
        if key == "sellerNotes":
            seller_notes = _strip_cta(values[0]).strip("“”\" ") if values[0] else None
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
    availability, sold = _availability(_spans(quantity.get("availabilitySignal")))
    watchers = first_int(_g(model, "data", "pixListingById", "pixListing", "listingRef", "listing", "watchCount"))
    if watchers is None:      # the heart's label rounds: "Add to watchlist - 4.4K watchers"
        watch_text = _g(modules, "PICTURE", "mainViewWatchAction", "offCallToAction", "accessibilityText") or ""
        match = re.search(r"([\d.,]+[KM]?)\s+watchers?", watch_text)
        if match:
            watchers = scaled_number(match.group(1))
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
    last_updated = None
    match = re.search(r"Last updated on\s+([A-Za-z]{3} \d{1,2}, \d{4})", revision)
    if match:
        last_updated = iso_date(match.group(1))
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
    variations = _item_variations(modules)
    if price is not None:
        amounts = [v["price"]["amount"] for v in (variations or {}).get("variants") or [] if v.get("price")]
        price = {"amount": min(amounts + [price["amount"]]) if amounts else price["amount"],
                 "max_amount": max(amounts) if amounts and max(amounts) != min(amounts) else None,
                 "currency": price["currency"], "original_amount": price.get("original_amount"),
                 "original_currency": price.get("original_currency")}
    record = {
        "item_id": str(item_id),
        "title": clean(_g(modules, "TITLE", "mainTitle") if isinstance(_g(modules, "TITLE", "mainTitle"), str)
                       else _spans(_g(modules, "TITLE", "mainTitle"))) or clean(ld.get("name")),
        "subtitle": _spans(_g(modules, "TITLE", "subTitle")),
        "link": refs.item_link(item_id),
        "status": status.lower() if status else None,
        "is_ended": bool(is_ended or (status and status.upper() != "ACTIVE")),
        "marketplace": clean(semantic.get("marketplaceListedOn")),
        "listed_at": iso_datetime(_g(semantic, "startDate", "value")) or iso_datetime(offers.get("availabilityStarts")),
        "ends_at": iso_datetime(_g(semantic, "endDate", "value")),
        "last_updated": last_updated,
        "price": price,
        "price_unit": "each" if price_text.endswith("/ea") else None,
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
        "shipping": _item_shipping(modules, ld),
        "returns": _item_returns(modules, ld),
        "payment_methods": payment_methods,
        "seller": _item_seller(modules, ld),
        "product_reviews": _item_reviews(modules),
        "seller_feedback": _item_feedback(modules),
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
