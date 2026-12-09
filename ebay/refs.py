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

`country` (every route): the eBay site the answer is read from (SITES). The
ids above are the same on every site; a link of any eBay site is accepted
whatever the country, and the country alone names the site that is asked.
"""
import re
from typing import NamedTuple
from urllib.parse import parse_qs, quote, urlparse


class Site(NamedTuple):
    """One eBay site: what the `country` param chooses."""
    country: str          # the param's value
    host: str             # the site's own host
    currency: str         # the currency its prices are in
    exit: str             # the country its pages are asked from (the page's delivery place and prices follow it)
    language: str         # the language its pages are written in (ebay/parsers.py reads labels by it)
    country_id: str       # eBay's own id of the country: `_fcid` next to `_stpos` on a search
    site_id: str          # eBay's id of the site: `sId` of the search box's suggestions
    postal_code: str      # the delivery place a search is priced for when the caller names none
    postal_re: str        # what a postal code of the country looks like
    postal_hint: str      # the same, in words

    @property
    def origin(self):
        return "https://" + self.host


# The sites whose pages ebay/parsers.py reads (pages captured 2026-12-09, each
# through exits of its own country). The country ids are the values of the
# search page's own "Item location" / delivery-country controls, the site ids
# the `sId` its search box sends.
SITES = {site.country: site for site in (
    Site("US", "www.ebay.com", "USD", "us", "en", "1", "0", "10001", r"\d{5}", "a 5-digit US ZIP code (10001)"),
    Site("UK", "www.ebay.co.uk", "GBP", "gb", "en", "3", "3", "EC1A 1BB",
         r"[A-Za-z]{1,2}\d[A-Za-z\d]? ?\d[A-Za-z]{2}", "a UK postcode (EC1A 1BB)"),
    Site("DE", "www.ebay.de", "EUR", "de", "de", "77", "77", "10115", r"\d{5}", "a 5-digit German postal code (10115)"),
    Site("FR", "www.ebay.fr", "EUR", "fr", "fr", "71", "71", "75001", r"\d{5}", "a 5-digit French postal code (75001)"),
    Site("IT", "www.ebay.it", "EUR", "it", "it", "101", "101", "00184", r"\d{5}", "a 5-digit Italian postal code (00184)"),
    Site("ES", "www.ebay.es", "EUR", "es", "es", "186", "186", "28001", r"\d{5}", "a 5-digit Spanish postal code (28001)"),
    Site("CA", "www.ebay.ca", "CAD", "ca", "en", "2", "2", "M5H 2N2",
         r"[A-Za-z]\d[A-Za-z] ?\d[A-Za-z]\d", "a Canadian postal code (M5H 2N2)"),
    Site("AU", "www.ebay.com.au", "AUD", "au", "en", "15", "15", "2000", r"\d{4}", "a 4-digit Australian postcode (2000)"),
)}
DEFAULT_COUNTRY = "US"
# The `country` param: the public value -> the key of SITES. GB is the ISO code of the UK.
COUNTRIES = {**{country: country for country in SITES}, "GB": "UK"}

SITE = SITES[DEFAULT_COUNTRY].origin


def site(country=None):
    """The site of a `country` value (None / "" = the US site)."""
    return SITES[COUNTRIES[(country or DEFAULT_COUNTRY).upper()]]


_HOSTS = {s.host: s for s in SITES.values()}


def site_of(link):
    """The site a link of ours is on (by its host); any other link -> the US site."""
    return _HOSTS.get((urlparse(link or "").hostname or "").lower(), SITES[DEFAULT_COUNTRY])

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

# LH_PrefLoc: where the item is. 1 is the site's own country ("US Only",
# "UK Only", "Deutschland"), 3 the region around it ("North America" on the
# US and Canadian sites, "European Union" on the European ones; the
# Australian site has none), 2 the world. us_only / north_america are the
# names the US site's values were given first; country_only / region say
# the same for any site.
ITEM_LOCATIONS = {
    "us_only": "1",
    "country_only": "1",
    "north_america": "3",
    "region": "3",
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


def item_link(item_id, country=None):
    return f"{site(country).origin}/itm/{item_id}"


def product_link(epid, country=None):
    return f"{site(country).origin}/p/{epid}"


def product_reviews_path(epid):
    """The reviews page of a product: the slug before /product-reviews/ is
    free text (the site redirects any slug to its own)."""
    return f"/urw/product/product-reviews/{epid}"


def user_link(username, country=None):
    return f"{site(country).origin}/usr/{quote(username)}"


def store_link(slug, country=None):
    return f"{site(country).origin}/str/{quote(slug)}"


def feedback_link(username, country=None):
    return f"{site(country).origin}/fdbk/feedback_profile/{quote(username)}"


def category_link_id(link):
    """The numeric category id in a /b/<slug>/<id>/bn_<n> browse link or a
    ...?_sacat=<id> search link (www.ebay.ca), or None."""
    match = re.search(r"/b/[^/]+/(\d+)/bn_|[?&]_sacat=(\d+)", link or "")
    return (match.group(1) or match.group(2)) if match else None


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
