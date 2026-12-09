"""Marshmallow request schemas for every /ebay/* route.

ONE param per input (never a sibling `url` / `id` pair):

    item      an eBay item id (156831672234) OR any eBay item link
    seller    a username (onlyonedeal) OR a seller / store link
    product   an eBay product id (ePID) OR a /p/<epid> link

Every filter and sort is one of the site's own (ebay/refs.py holds the
tables, read from the search page's filter links on 2026-12-01). A value
the site would silently ignore is refused here: a page size other than
60 / 120 / 240 falls back to 60 upstream, a page above 100 is refused
outright, a feedback rating filter needs a period.

Every route takes `country`: the eBay site the answer is read from
(refs.SITES; US when absent or empty). An unknown value is a 400 that
names the allowed ones. The ids are the same on every site, so a link of
any eBay site is accepted whatever the country.
"""
import re

from marshmallow import ValidationError, fields, validate, validates_schema

import config
from ebay import refs
from schema_fields import (BaseSchema, ChoiceField, Flag, PageField, PositiveInt, Price, QueryField, RefField,
                           StrippedString)

MAX_FEEDBACK_PAGE = 2000       # 49,104 rows at 25 a page is 1,965 pages; a page past the end is an empty page
MAX_REVIEW_PAGE = 500
MAX_ASPECTS = 10


class ItemRefField(RefField):
    resolver = staticmethod(refs.resolve_item)


class SellerRefField(RefField):
    resolver = staticmethod(refs.resolve_seller)


class SellerNameField(RefField):
    resolver = staticmethod(refs.resolve_seller_name)


class ProductRefField(RefField):
    resolver = staticmethod(refs.resolve_product)


class SizeField(fields.Integer):
    """A page size that must be one of the sizes the site serves."""

    def __init__(self, sizes, default, **kwargs):
        self.sizes = tuple(sizes)
        kwargs.setdefault("load_default", default)
        super().__init__(strict=False, **kwargs)

    def _deserialize(self, value, attr, data, **kwargs):
        size = super()._deserialize(value, attr, data, **kwargs)
        if size not in self.sizes:
            raise ValidationError(f"Must be one of: {', '.join(str(s) for s in self.sizes)}.")
        return size


class CountryField(StrippedString):
    """The eBay site an answer is read from: US (default), UK, DE, FR, ...
    (refs.SITES; GB is read as UK). Absent or empty is the US site."""

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("load_default", refs.DEFAULT_COUNTRY)
        kwargs.setdefault("metadata", {"description": COUNTRY_DESCRIPTION})
        super().__init__(**kwargs)

    def _deserialize(self, value, attr, data, **kwargs):
        value = super()._deserialize(value, attr, data, **kwargs)
        if value is None:
            return refs.DEFAULT_COUNTRY
        country = refs.COUNTRIES.get(value.upper())
        if country is None:
            raise ValidationError(f"Must be one of: {', '.join(refs.SITES)}.")
        return country


COUNTRY_DESCRIPTION = ("the eBay site to read: " + ", ".join(
    f"{site.country} ({site.host.replace('www.', '')})" for site in refs.SITES.values())
    + "; default US. Prices, shipping and links are that site's own")


def check_postal_code(data):
    """The delivery postal code must be one of the request's country."""
    value = data.get("zip_code")
    if value is None:
        return
    site = refs.site(data.get("country"))
    if not re.fullmatch(site.postal_re, value):
        raise ValidationError(f"Must be {site.postal_hint}.", "zip_code")


class AspectsField(StrippedString):
    """Item-specific filters, as the search answer's `filters` name them:
    "Brand:Corsair,Color:Black" -> {"Brand": "Corsair", "Color": "Black"}.
    Several values of one name are separated by "|" (Brand:Corsair|Logitech)."""

    def _deserialize(self, value, attr, data, **kwargs):
        value = super()._deserialize(value, attr, data, **kwargs)
        if value is None:
            return None
        out = {}
        for part in value.split(","):
            name, sep, chosen = part.partition(":")
            name, chosen = name.strip(), chosen.strip()
            if not sep or not name or not chosen:
                raise ValidationError('Must be name:value pairs separated by commas (Brand:Corsair,Color:Black).')
            if name.startswith(("_", "LH_")) or not re.match(r"^[A-Za-z0-9][A-Za-z0-9 &/().'%+\-]{0,60}$", name):
                raise ValidationError(f"{name!r} is not an item-specific name (see `filters` in a search answer).")
            out[name] = "|".join(v.strip() for v in chosen.split("|") if v.strip())
        if len(out) > MAX_ASPECTS:
            raise ValidationError(f"At most {MAX_ASPECTS} item specifics.")
        return out


class _ListingFilters(BaseSchema):
    page = PageField(max_page=refs.MAX_SEARCH_PAGE, metadata={"description": "result page, from 1 (the site serves at most 100)"})
    per_page = SizeField(refs.PAGE_SIZES, 60, metadata={"description": "results per page: 60, 120 or 240"})
    sort = ChoiceField(refs.SORTS, load_default=None, metadata={
        "description": "best_match (default), ending_soonest, newly_listed, price_low, price_high (price plus shipping) or nearest"})
    condition = ChoiceField(refs.CONDITIONS, load_default=None, metadata={
        "description": "new, open_box, certified_refurbished, excellent_refurbished, very_good_refurbished, good_refurbished, used or for_parts"})
    buying_format = ChoiceField(refs.BUYING_FORMATS, load_default=None, metadata={
        "description": "auction, buy_it_now or accepts_offers"})
    min_price = Price(metadata={"description": "lowest price, in the site's currency (US dollars on the US site)"})
    max_price = Price(metadata={"description": "highest price, in the site's currency (US dollars on the US site)"})
    free_shipping = Flag(metadata={"description": "true keeps only listings with free shipping"})
    free_returns = Flag(metadata={"description": "true keeps only listings with free returns"})
    item_location = ChoiceField(refs.ITEM_LOCATIONS, load_default=None, metadata={
        "description": "where the item is: us_only, north_america or worldwide; on another country's site "
                       "country_only (that country), region (the European Union, North America) or worldwide"})
    zip_code = StrippedString(load_default=None, metadata={
        "description": "postal code the delivery costs and dates are worked out for: a US ZIP code (default 10001), "
                       "or a postal code of the chosen country (default: its capital or largest city)"})
    country = CountryField()

    @validates_schema
    def _price_range(self, data, **kwargs):
        low, high = data.get("min_price"), data.get("max_price")
        if low is not None and high is not None and low > high:
            raise ValidationError("min_price is above max_price.", "min_price")

    @validates_schema
    def _postal_code(self, data, **kwargs):
        check_postal_code(data)


class ItemsSearchSchema(_ListingFilters):
    query = QueryField(metadata={"description": "keywords to search for"})
    category_id = PositiveInt(metadata={"description": "eBay category id to search in (see /ebay/categories/list)"})
    seller = SellerNameField(required=False, load_default=None, metadata={"description": "only this seller's listings: a username or a /usr/ link"})
    aspects = AspectsField(load_default=None, metadata={
        "description": "item specifics to filter by, as name:value pairs from the answer's `filters` (Brand:Corsair,Color:Black)"})


class ItemDetailsSchema(BaseSchema):
    item = ItemRefField(metadata={"description": "eBay item id (156831672234), or an eBay item link"})
    country = CountryField()


class ItemsSuggestionsSchema(BaseSchema):
    query = QueryField(max_length=100, metadata={"description": "the start of a search, as typed into eBay's search box"})
    country = CountryField()


class SellerSchema(BaseSchema):
    seller = SellerRefField(metadata={"description": "eBay username (onlyonedeal), or a seller / store link"})
    country = CountryField()


class SellerItemsSchema(_ListingFilters):
    seller = SellerRefField(metadata={"description": "eBay username (onlyonedeal), or a seller / store link"})
    query = StrippedString(load_default=None, validate=validate.Length(max=200), metadata={
        "description": "keywords to search for among the seller's listings"})


class SellerReviewsSchema(BaseSchema):
    seller = SellerRefField(metadata={"description": "eBay username (onlyonedeal), or a seller / store link"})
    page = PageField(max_page=MAX_FEEDBACK_PAGE, metadata={"description": "feedback page, from 1"})
    per_page = SizeField(refs.FEEDBACK_PAGE_SIZES, 25, metadata={"description": "feedback rows per page: 25, 50, 100 or 200"})
    role = ChoiceField(refs.FEEDBACK_ROLES, load_default="All", metadata={
        "description": "all (default): every feedback received; as_seller, as_buyer: received in that role; left_for_others: feedback the member gave"})
    period = ChoiceField(refs.FEEDBACK_PERIODS, load_default="All", metadata={
        "description": "all (default), 1_month, 6_months or 12_months; with role=all"})
    rating = ChoiceField(refs.FEEDBACK_RATINGS, load_default=None, metadata={
        "description": "positive, neutral or negative; needs a period (1_month, 6_months or 12_months)"})
    sort = ChoiceField(refs.FEEDBACK_SORTS, load_default=None, metadata={
        "description": "relevance (default with role=all and as_seller) or newest (the only order of as_buyer and left_for_others)"})
    country = CountryField()

    @validates_schema
    def _combinations(self, data, **kwargs):
        role, period, rating, sort = data.get("role"), data.get("period"), data.get("rating"), data.get("sort")
        if role != "All" and (period != "All" or rating):
            raise ValidationError("period and rating filter the feedback of role=all only.", "role")
        if rating and period == "All":
            raise ValidationError("rating needs a period: 1_month, 6_months or 12_months.", "period")
        if role in ("RECEIVED_AS_BUYER", "LEFT_FOR_OTHERS") and sort == "RELEVANCEV2":
            raise ValidationError("as_buyer and left_for_others are listed newest first only.", "sort")


class ProductSchema(BaseSchema):
    product = ProductRefField(metadata={"description": "eBay product id (ePID, e.g. 12072564491), or an eBay product link"})
    country = CountryField()


class ProductReviewsSchema(BaseSchema):
    product = ProductRefField(metadata={"description": "eBay product id (ePID, e.g. 12072564491), or an eBay product link"})
    page = PageField(max_page=MAX_REVIEW_PAGE, metadata={"description": "review page, from 1 (10 reviews a page)"})
    sort = ChoiceField(refs.REVIEW_SORTS, load_default=None, metadata={
        "description": "relevance (default), newest, rating_high or rating_low"})
    country = CountryField()


class CategoriesListSchema(BaseSchema):
    country = CountryField()


def default_zip():
    return config.EBAY_DEFAULT_ZIP
