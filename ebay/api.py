"""The /ebay/* endpoint functions (route_glue's route_table calls them with
the schema's loaded kwargs). Every answer is cached here, keyed on the
validated params (ebay/cache_config.py).

Search and a seller's listings are the same upstream page (/sch/i.html)
with the site's own filter params; a seller given as a store link is first
turned into the username, read from the store's cached page.

`country` (every route, default US) names the eBay site the answer is read
from (ebay/refs.py SITES): its listings, its prices in its currency, its
links. It is one of the validated params, so it is part of every cache key.
"""
import config
from cache import cached_call
from ebay import cache_config as ttl
from ebay import fetch, parsers, refs


# ---- items/search, sellers/items -----------------------------------------------------------------

def _search_params(query, page, per_page, sort, condition, buying_format, min_price, max_price, free_shipping,
                   free_returns, item_location, zip_code, category_id=None, seller=None, aspects=None, country=None):
    """The site's own query params of a search page, in the order its links write them."""
    params = {"_nkw": query, "_sacat": category_id if category_id else None}
    for name, value in (aspects or {}).items():
        params[refs.aspect_token(name)] = "|".join(refs.aspect_value_token(v) for v in value.split("|"))
    params["_ssn"] = seller
    params["_sop"] = sort
    params["LH_ItemCondition"] = condition
    if buying_format:
        params[buying_format] = "1"
    params["_udlo"] = _number(min_price)
    params["_udhi"] = _number(max_price)
    params["LH_FS"] = "1" if free_shipping else None
    params["LH_FR"] = "1" if free_returns else None
    params["LH_PrefLoc"] = item_location
    params["_stpos"] = zip_code
    params["_fcid"] = refs.site(country).country_id      # the country the postal code is in (1 = the United States)
    params["_ipg"] = per_page if per_page != 60 else None
    params["_pgn"] = page if page > 1 else None
    return params


def _number(value):
    if value is None:
        return None
    return int(value) if float(value).is_integer() else value


def _country(data):
    """The request's country (US when the param was sent empty), written back so the cache key holds it."""
    data["country"] = data.get("country") or refs.DEFAULT_COUNTRY
    return data["country"]


def _default_zip(country):
    """The delivery place a search is priced for when the caller names none: the configured ZIP
    on the US site, the site's own central postal code elsewhere."""
    site = refs.site(country)
    return config.EBAY_DEFAULT_ZIP if site.country == refs.DEFAULT_COUNTRY else site.postal_code


def _listing(data, seller=None):
    country = data["country"]
    zip_code = data.get("zip_code") or _default_zip(country)
    params = _search_params(
        data.get("query"), data["page"], data["per_page"], data.get("sort"), data.get("condition"),
        data.get("buying_format"), data.get("min_price"), data.get("max_price"), data.get("free_shipping"),
        data.get("free_returns"), data.get("item_location"), zip_code,
        category_id=data.get("category_id"), seller=seller or data.get("seller"), aspects=data.get("aspects"),
        country=country)
    result = parsers.parse_search(fetch.fetch_search(params, country), data["page"], data["per_page"], country)
    return zip_code, result


def _items_search(**data):
    zip_code, result = _listing(data)
    return {"query": data["query"], "zip_code": zip_code, "currency": refs.site(data["country"]).currency, **result}


def items_search(**data):
    _country(data)
    return cached_call("ebay.items_search", data, _items_search, ttl.SEARCH_CACHE)


def _username(seller, country):
    """The username of a seller ref: a store link resolves through the store's page."""
    if not refs.is_store(seller):
        return seller
    username = seller_details(seller=seller, country=country).get("username")
    if not username:
        raise fetch.EbayNotFound(f"store {refs.store_slug(seller)} not found")
    return username


def _sellers_items(**data):
    username = _username(data["seller"], data["country"])
    zip_code, result = _listing(data, seller=username)
    return {"seller": username, "query": data.get("query"), "zip_code": zip_code,
            "currency": refs.site(data["country"]).currency, **result}


def sellers_items(**data):
    _country(data)
    return cached_call("ebay.sellers_items", data, _sellers_items, ttl.SELLER_ITEMS_CACHE)


# ---- items/details -------------------------------------------------------------------------------

def _item_details(item, country):
    html, is_ended = fetch.fetch_item(item, country)
    record = parsers.parse_item(html, item, is_ended, country)
    if record is None:
        raise fetch.EbayUpstreamError(f"item {item}: the page carried no listing data")
    if record["description_link"]:
        try:
            record["description"] = parsers.parse_item_description(fetch.fetch_item_description(item, country))
        except fetch.EbayUpstreamError:
            record["description"] = None       # the description host failing never costs the listing
    return record


def item_details(**data):
    _country(data)
    return cached_call("ebay.item_details", data, _item_details, ttl.ITEM_CACHE)


# ---- items/suggestions ---------------------------------------------------------------------------

def _items_suggestions(query, country):
    return {"query": query, "suggestions": parsers.parse_suggestions(fetch.fetch_suggestions(query, country))}


def items_suggestions(**data):
    _country(data)
    return cached_call("ebay.items_suggestions", data, _items_suggestions, ttl.SUGGESTIONS_CACHE)


# ---- sellers/details, sellers/reviews ------------------------------------------------------------

def _seller_details(seller, country):
    html, link = fetch.fetch_seller(seller, country)
    return parsers.parse_seller(html, link, country)


def seller_details(**data):
    _country(data)
    return cached_call("ebay.seller_details", data, _seller_details, ttl.SELLER_CACHE)


def _sellers_reviews(seller, page, per_page, role, period, rating, sort, country):
    username = _username(seller, country)
    if sort is None:      # the order each tab of the site's own page opens in
        sort = "TIME" if role in ("RECEIVED_AS_BUYER", "LEFT_FOR_OTHERS") else "RELEVANCEV2"
    html = fetch.fetch_feedback(username, page, per_page, sort, role, period, rating, country)
    return parsers.parse_feedback(html, username, page, per_page, country)


def sellers_reviews(**data):
    _country(data)
    return cached_call("ebay.sellers_reviews", data, _sellers_reviews, ttl.SELLER_REVIEWS_CACHE)


# ---- products/details, products/reviews ----------------------------------------------------------

def _product_details(product, country):
    return parsers.parse_product(fetch.fetch_product(product, country), product, country)


def product_details(**data):
    _country(data)
    return cached_call("ebay.product_details", data, _product_details, ttl.PRODUCT_CACHE)


def _products_reviews(product, page, sort, country):
    return parsers.parse_product_reviews(fetch.fetch_product_reviews(product, page, sort, country), product, page, country)


def products_reviews(**data):
    _country(data)
    return cached_call("ebay.products_reviews", data, _products_reviews, ttl.PRODUCT_REVIEWS_CACHE)


# ---- categories/list -----------------------------------------------------------------------------

def _categories_list(country):
    categories = parsers.parse_categories(fetch.fetch_categories(country), country)
    return {"categories": categories}


def categories_list(**data):
    _country(data)
    return cached_call("ebay.categories_list", data, _categories_list, ttl.CATEGORIES_CACHE)
