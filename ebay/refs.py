"""Reference resolvers and the filter tables for /ebay/*.

ONE param per input: every id param also takes the site link of the same
record. Resolvers raise ValueError with a user-facing message (RefField
turns it into a 400).

  item      a listing id (9-14 digits) or any eBay item link
            (/itm/<id>, /itm/<slug>/<id>, ...?item=<id>)
  seller    a username (onlyonedeal) or a link: /usr/<name>, /str/<store>,
            /fdbk/feedback_profile/<name>, /sch/<name>/m.html, ...?_ssn=<name>.
            A store link names the store, not the user (the store of
            onlyonedeal is only1deal), so it resolves to "store:<slug>" and
            api.py reads the username from the store page.
  product   an ePID (eBay's catalog product id) or a /p/<epid> or
            /urw/.../product-reviews/<epid> link

The filter tables are the tokens eBay's own search page puts in its filter
links (search page captured 2026-12-01): the public value on the left, the
site's token on the right.
"""
import re
from urllib.parse import parse_qs, quote, urlparse

SITE = "https://www.ebay.com"

ITEM_ID_RE = re.compile(r"^[0-9]{9,14}$")
EPID_RE = re.compile(r"^[0-9]{4,15}$")
USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._*\-]{1,63}$")
STORE_PREFIX = "store:"

_ITEM_PATH_RE = re.compile(r"/itm/(?:[^/?#]+/)?([0-9]{9,14})(?:[/?#]|$)")
_PRODUCT_PATH_RE = re.compile(r"/(?:p|product-reviews)/([0-9]{4,15})(?:[/?#]|$)")
_USER_PATH_RE = re.compile(r"/(?:usr|fdbk/feedback_profile)/([^/?#]+)")
_STORE_PATH_RE = re.compile(r"/str/([^/?#]+)")
_SELLER_LIST_RE = re.compile(r"/sch/([^/?#]+)/m\.html")

# _sop: the search page's own sort menu.
SORTS = {
    "best_match": "12",
    "ending_soonest": "1",
    "newly_listed": "10",
    "price_low": "15",
    "price_high": "16",
    "nearest": "7",
}

# LH_ItemCondition: the condition filter's codes, with the label eBay prints.
CONDITIONS = {
    "new": "1000",
    "open_box": "1500",
    "certified_refurbished": "2000",
    "excellent_refurbished": "2010",
    "very_good_refurbished": "2020",
    "good_refurbished": "2030",
    "used": "3000",
    "for_parts": "7000",
}

# The buying-format filter: each is its own LH_ flag set to 1.
BUYING_FORMATS = {
    "auction": "LH_Auction",
    "buy_it_now": "LH_BIN",
    "accepts_offers": "LH_BO",
}

# LH_PrefLoc: where the item is.
ITEM_LOCATIONS = {
    "us_only": "1",
    "north_america": "3",
    "worldwide": "2",
}

# Search page sizes the site serves; any other value silently falls back to 60.
PAGE_SIZES = (60, 120, 240)
# _pgn above this is refused outright (HTTP 403 for a browser too, 2026-12-01).
MAX_SEARCH_PAGE = 100

# Feedback page: sizes, sorts and filters of the page's own controls.
FEEDBACK_PAGE_SIZES = (25, 50, 100, 200)
FEEDBACK_SORTS = {"relevance": "RELEVANCEV2", "newest": "TIME"}
FEEDBACK_ROLES = {
    "all": "All",
    "as_seller": "RECEIVED_AS_SELLER",
    "as_buyer": "RECEIVED_AS_BUYER",
    "left_for_others": "LEFT_FOR_OTHERS",
}
FEEDBACK_PERIODS = {
    "all": "All",
    "1_month": "ONE_MONTH",
    "6_months": "SIX_MONTHS",
    "12_months": "TWELVE_MONTHS",
}
FEEDBACK_RATINGS = {"positive": "POSITIVE", "neutral": "NEUTRAL", "negative": "NEGATIVE"}

# Product reviews: the sort menu's ids. "Most relevant" is the page's own
# default, sent as no sort at all: the menu's id for it, "+relevant", gives
# the least relevant first (one-word reviews), and "-relevant" equals the
# default (2026-12-01, the Nintendo Switch OLED's reviews).
REVIEW_SORTS = {
    "relevance": None,
    "newest": "-lastEditedDate",
    "rating_high": "-rating",
    "rating_low": "+rating",
}
REVIEWS_PAGE_SIZE = 10


def _is_ebay_host(url):
    host = (urlparse(url).hostname or "").lower()
    return bool(re.search(r"(^|\.)ebay\.[a-z.]{2,6}$", host))


def _as_url(value):
    """The value as a URL when it looks like a link ("ebay.com/itm/1" gets https://), else None."""
    if value.startswith("//"):
        return "https:" + value
    if value.startswith(("http://", "https://")):
        return value
    if re.match(r"^(?:[a-z0-9-]+\.)*ebay\.[a-z.]{2,6}/", value, re.I):
        return "https://" + value
    return None


def resolve_item(value):
    """A listing id or an eBay item link -> the listing id."""
    value = (value or "").strip()
    if ITEM_ID_RE.match(value):
        return value
    url = _as_url(value)
    if url:
        if not _is_ebay_host(url):
            raise ValueError("Must be an eBay link.")
        match = _ITEM_PATH_RE.search(urlparse(url).path)
        if match:
            return match.group(1)
        for key in ("item", "itemId", "iid"):
            got = parse_qs(urlparse(url).query).get(key)
            if got and ITEM_ID_RE.match(got[0]):
                return got[0]
        raise ValueError("Must be an eBay item link (https://www.ebay.com/itm/<item id>).")
    raise ValueError("Must be an eBay item id (156831672234) or an eBay item link.")


def resolve_product(value):
    """An ePID or a /p/<epid> or product-reviews link -> the ePID."""
    value = (value or "").strip()
    if EPID_RE.match(value):
        return value
    url = _as_url(value)
    if url:
        if not _is_ebay_host(url):
            raise ValueError("Must be an eBay link.")
        match = _PRODUCT_PATH_RE.search(urlparse(url).path)
        if match:
            return match.group(1)
        raise ValueError("Must be an eBay product link (https://www.ebay.com/p/<product id>).")
    raise ValueError("Must be an eBay product id (ePID, e.g. 12072564491) or an eBay product link.")


def resolve_seller(value):
    """A username or a seller / store link -> the username, or
    "store:<slug>" for a store link (the store's slug is not the username)."""
    value = (value or "").strip()
    url = _as_url(value)
    if url:
        if not _is_ebay_host(url):
            raise ValueError("Must be an eBay link.")
        parsed = urlparse(url)
        seller = parse_qs(parsed.query).get("_ssn") or parse_qs(parsed.query).get("username")
        if seller and USERNAME_RE.match(seller[0]):
            return seller[0].lower()
        match = _USER_PATH_RE.search(parsed.path) or _SELLER_LIST_RE.search(parsed.path)
        if match and USERNAME_RE.match(match.group(1)):
            return match.group(1).lower()
        match = _STORE_PATH_RE.search(parsed.path)
        if match and re.match(r"^[A-Za-z0-9._\-]{1,80}$", match.group(1)):
            return STORE_PREFIX + match.group(1).lower()
        raise ValueError("Must be an eBay seller link (https://www.ebay.com/usr/<username> or https://www.ebay.com/str/<store>).")
    if USERNAME_RE.match(value):
        return value.lower()
    raise ValueError("Must be an eBay username (onlyonedeal) or an eBay seller / store link.")


def resolve_seller_name(value):
    """A username alone (the search filter): no store link here, since the
    search takes the username."""
    seller = resolve_seller(value)
    if seller.startswith(STORE_PREFIX):
        raise ValueError("Must be the seller's username or a /usr/<username> link (a store link names the store, not the user).")
    return seller


def is_store(seller):
    return seller.startswith(STORE_PREFIX)


def store_slug(seller):
    return seller[len(STORE_PREFIX):]


def item_link(item_id):
    return f"{SITE}/itm/{item_id}"


def product_link(epid):
    return f"{SITE}/p/{epid}"


def product_reviews_path(epid):
    """The reviews page of a product: the slug before /product-reviews/ is
    free text (the site redirects any slug to its own)."""
    return f"/urw/product/product-reviews/{epid}"


def user_link(username):
    return f"{SITE}/usr/{quote(username)}"


def store_link(slug):
    return f"{SITE}/str/{quote(slug)}"


def feedback_link(username):
    return f"{SITE}/fdbk/feedback_profile/{quote(username)}"


def category_link_id(link):
    """The numeric category id in a /b/<slug>/<id>/bn_<n> browse link, or None."""
    match = re.search(r"/b/[^/]+/(\d+)/bn_", link or "")
    return match.group(1) if match else None


def aspect_token(text):
    """An item-specific name or value as eBay's own filter links write it:
    every character but a letter or a digit percent-encoded (UTF-8), so the
    link, encoded once more, carries it encoded twice ("Tiffany & Co." ->
    Tiffany%20%26%20Co%2E -> Brand=Tiffany%2520%2526%2520Co%252E). A value
    encoded only once is ignored by the site: the search answers as if it
    had no filter (2026-12-02)."""
    return "".join(c if c.isascii() and c.isalnum() else "".join(f"%{b:02X}" for b in c.encode("utf-8"))
                   for c in text)


# The "Not Specified" value every item specific has in the filter rail (the
# listings that leave it empty) is not written by its label: its link carries
# "!" (Charger%2520Included=%21), encoded once like the "|" between values.
# Sent as text (Not%2520Specified) the site ignores it (live, 2026-12-02:
# 57,000 results with it as without a filter, 49,000 with "!").
ASPECT_NOT_SPECIFIED = "!"


def aspect_value_token(text):
    """One value of an item specific as the filter links write it: aspect_token
    of the label, or "!" for the "Not Specified" value."""
    if text == ASPECT_NOT_SPECIFIED or text.casefold() == "not specified":
        return ASPECT_NOT_SPECIFIED
    return aspect_token(text)
