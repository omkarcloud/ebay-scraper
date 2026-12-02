"""The /ebay/* endpoint functions (route_glue's route_table calls them with
the schema's loaded kwargs). Every answer is cached here, keyed on the
validated params (ebay/cache_config.py).

Search and a seller's listings are the same upstream page (/sch/i.html)
with the site's own filter params; a seller given as a store link is first
turned into the username, read from the store's cached page.
"""
import config
from cache import cached_call
from ebay import cache_config as ttl
from ebay import fetch, parsers, refs


# ---- items/search, sellers/items -----------------------------------------------------------------

def _search_params(query, page, per_page, sort, condition, buying_format, min_price, max_price, free_shipping,
                   free_returns, item_location, zip_code, category_id=None, seller=None, aspects=None):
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
    params["_fcid"] = "1"                      # the United States: the country the ZIP code is in
    params["_ipg"] = per_page if per_page != 60 else None
    params["_pgn"] = page if page > 1 else None
    return params


def _number(value):
    if value is None:
        return None
    return int(value) if float(value).is_integer() else value


def _listing(data, seller=None):
    zip_code = data.get("zip_code") or config.EBAY_DEFAULT_ZIP
    params = _search_params(
        data.get("query"), data["page"], data["per_page"], data.get("sort"), data.get("condition"),
        data.get("buying_format"), data.get("min_price"), data.get("max_price"), data.get("free_shipping"),
        data.get("free_returns"), data.get("item_location"), zip_code,
        category_id=data.get("category_id"), seller=seller or data.get("seller"), aspects=data.get("aspects"))
    result = parsers.parse_search(fetch.fetch_search(params), data["page"], data["per_page"])
    return zip_code, result


def _items_search(**data):
    zip_code, result = _listing(data)
    return {"query": data["query"], "zip_code": zip_code, "currency": "USD", **result}


def items_search(**data):
    return cached_call("ebay.items_search", data, _items_search, ttl.SEARCH_CACHE)


def _username(seller):
    """The username of a seller ref: a store link resolves through the store's page."""
    if not refs.is_store(seller):
        return seller
    username = seller_details(seller=seller).get("username")
    if not username:
        raise fetch.EbayNotFound(f"store {refs.store_slug(seller)} not found")
    return username


def _sellers_items(**data):
    username = _username(data["seller"])
    zip_code, result = _listing(data, seller=username)
    return {"seller": username, "query": data.get("query"), "zip_code": zip_code, "currency": "USD", **result}


def sellers_items(**data):
    return cached_call("ebay.sellers_items", data, _sellers_items, ttl.SELLER_ITEMS_CACHE)


# ---- items/details -------------------------------------------------------------------------------

def _item_details(item):
    html, is_ended = fetch.fetch_item(item)
    record = parsers.parse_item(html, item, is_ended)
    if record is None:
        raise fetch.EbayUpstreamError(f"item {item}: the page carried no listing data")
    if record["description_link"]:
        try:
            record["description"] = parsers.parse_item_description(fetch.fetch_item_description(item))
        except fetch.EbayUpstreamError:
            record["description"] = None       # the description host failing never costs the listing
    return record


def item_details(**data):
    return cached_call("ebay.item_details", data, _item_details, ttl.ITEM_CACHE)


# ---- items/suggestions ---------------------------------------------------------------------------

def _items_suggestions(query):
    return {"query": query, "suggestions": parsers.parse_suggestions(fetch.fetch_suggestions(query))}


def items_suggestions(**data):
    return cached_call("ebay.items_suggestions", data, _items_suggestions, ttl.SUGGESTIONS_CACHE)


# ---- sellers/details, sellers/reviews ------------------------------------------------------------

def _seller_details(seller):
    html, link = fetch.fetch_seller(seller)
    return parsers.parse_seller(html, link)


def seller_details(**data):
    return cached_call("ebay.seller_details", data, _seller_details, ttl.SELLER_CACHE)


def _sellers_reviews(seller, page, per_page, role, period, rating, sort):
    username = _username(seller)
    if sort is None:      # the order each tab of the site's own page opens in
        sort = "TIME" if role in ("RECEIVED_AS_BUYER", "LEFT_FOR_OTHERS") else "RELEVANCEV2"
    html = fetch.fetch_feedback(username, page, per_page, sort, role, period, rating)
    return parsers.parse_feedback(html, username, page, per_page)


def sellers_reviews(**data):
    return cached_call("ebay.sellers_reviews", data, _sellers_reviews, ttl.SELLER_REVIEWS_CACHE)


# ---- products/details, products/reviews ----------------------------------------------------------

def _product_details(product):
    return parsers.parse_product(fetch.fetch_product(product), product)


def product_details(**data):
    return cached_call("ebay.product_details", data, _product_details, ttl.PRODUCT_CACHE)


def _products_reviews(product, page, sort):
    return parsers.parse_product_reviews(fetch.fetch_product_reviews(product, page, sort), product, page)


def products_reviews(**data):
    return cached_call("ebay.products_reviews", data, _products_reviews, ttl.PRODUCT_REVIEWS_CACHE)


# ---- categories/list -----------------------------------------------------------------------------

def _categories_list():
    categories = parsers.parse_categories(fetch.fetch_categories())
    return {"categories": categories}


def categories_list(**data):
    return cached_call("ebay.categories_list", data, _categories_list, ttl.CATEGORIES_CACHE)
