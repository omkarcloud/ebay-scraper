"""Offline tests for the /ebay/* request schemas.

    python -m pytest ebay/test_schemas.py -q
"""
import os
import sys

import pytest
from marshmallow import ValidationError

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ebay import schemas  # noqa: E402
from schema_fields import load_query  # noqa: E402


def errors(schema, query):
    data, body = load_query(schema, query)
    assert data is None, f"accepted: {data}"
    return body["errors"]


# ---- items/search -----------------------------------------------------------------------

def test_search_defaults():
    data = schemas.ItemsSearchSchema().load({"query": "  mechanical   keyboard "})
    assert data["query"] == "mechanical keyboard"
    assert data["page"] == 1 and data["per_page"] == 60
    assert data["sort"] is None and data["condition"] is None and data["buying_format"] is None
    assert data["zip_code"] is None and data["aspects"] is None and data["seller"] is None


def test_search_filters_map_to_the_site_tokens():
    data = schemas.ItemsSearchSchema().load({
        "query": "mechanical keyboard", "page": "2", "per_page": "240", "sort": "PRICE_LOW", "condition": "used",
        "buying_format": "buy_it_now", "min_price": "50", "max_price": "100", "free_shipping": "true",
        "free_returns": "1", "item_location": "us_only", "zip_code": "90001", "category_id": "33963",
        "seller": "https://www.ebay.com/usr/OnlyOneDeal", "aspects": "Brand:Corsair|Logitech, Color:Black"})
    assert data["page"] == 2 and data["per_page"] == 240
    assert data["sort"] == "15" and data["condition"] == "3000" and data["buying_format"] == "LH_BIN"
    assert data["min_price"] == 50 and data["max_price"] == 100
    assert data["free_shipping"] is True and data["free_returns"] is True
    assert data["item_location"] == "1" and data["zip_code"] == "90001" and data["category_id"] == 33963
    assert data["seller"] == "onlyonedeal"
    assert data["aspects"] == {"Brand": "Corsair|Logitech", "Color": "Black"}


@pytest.mark.parametrize("sort, token", [("best_match", "12"), ("ending_soonest", "1"), ("newly_listed", "10"),
                                         ("price_low", "15"), ("price_high", "16"), ("nearest", "7")])
def test_search_sorts(sort, token):
    assert schemas.ItemsSearchSchema().load({"query": "x", "sort": sort})["sort"] == token


@pytest.mark.parametrize("condition, token", [("new", "1000"), ("open_box", "1500"), ("certified_refurbished", "2000"),
                                              ("excellent_refurbished", "2010"), ("very_good_refurbished", "2020"),
                                              ("good_refurbished", "2030"), ("used", "3000"), ("for_parts", "7000")])
def test_search_conditions(condition, token):
    assert schemas.ItemsSearchSchema().load({"query": "x", "condition": condition})["condition"] == token


@pytest.mark.parametrize("query, field", [
    ({}, "query"),
    ({"query": ""}, "query"),
    ({"query": "x", "per_page": "100"}, "per_page"),          # the site would fall back to 60
    ({"query": "x", "page": "101"}, "page"),                  # the site refuses pages above 100
    ({"query": "x", "page": "0"}, "page"),
    ({"query": "x", "sort": "cheapest"}, "sort"),
    ({"query": "x", "condition": "mint"}, "condition"),
    ({"query": "x", "buying_format": "sold"}, "buying_format"),
    ({"query": "x", "item_location": "europe"}, "item_location"),
    ({"query": "x", "zip_code": "ABC"}, "zip_code"),
    ({"query": "x", "zip_code": "1234"}, "zip_code"),
    ({"query": "x", "min_price": "-1"}, "min_price"),
    ({"query": "x", "min_price": "90", "max_price": "10"}, "min_price"),
    ({"query": "x", "aspects": "Brand"}, "aspects"),
    ({"query": "x", "aspects": "LH_Sold:1"}, "aspects"),
    ({"query": "x", "aspects": "_sop:1"}, "aspects"),
    ({"query": "x", "seller": "https://www.ebay.com/str/only1deal"}, "seller"),
    ({"query": "x", "free_shipping": "maybe"}, "free_shipping"),
    ({"query": "x", "sold": "true"}, "sold"),                 # an unknown param is refused, never ignored
])
def test_search_rejects(query, field):
    assert field in errors(schemas.ItemsSearchSchema, query)


def test_search_error_messages_say_what_is_accepted():
    assert errors(schemas.ItemsSearchSchema, {"query": "x", "per_page": "100"})["per_page"] == ["Must be one of: 60, 120, 240."]
    assert errors(schemas.ItemsSearchSchema, {"query": "x", "zip_code": "ABC"})["zip_code"] == ["Must be a 5-digit US ZIP code (10001)."]
    assert "price_low" in errors(schemas.ItemsSearchSchema, {"query": "x", "sort": "cheapest"})["sort"][0]


# ---- items/details, items/suggestions ---------------------------------------------------

@pytest.mark.parametrize("value", ["156831672234", "https://www.ebay.com/itm/156831672234?hash=item1",
                                   "https://www.ebay.com/itm/Corsair-K70/156831672234"])
def test_item_accepts_id_and_link(value):
    assert schemas.ItemDetailsSchema().load({"item": value}) == {"item": "156831672234", "country": "US"}


@pytest.mark.parametrize("value", ["", "abc", "123", "https://www.amazon.com/dp/B000"])
def test_item_rejects(value):
    with pytest.raises(ValidationError):
        schemas.ItemDetailsSchema().load({"item": value})


def test_item_error_message():
    assert errors(schemas.ItemDetailsSchema, {"item": "abc"})["item"] == \
        ["Must be an eBay item id (156831672234) or an eBay item link."]


def test_suggestions():
    assert schemas.ItemsSuggestionsSchema().load({"query": "mech"}) == {"query": "mech", "country": "US"}
    assert "query" in errors(schemas.ItemsSuggestionsSchema, {})
    assert "query" in errors(schemas.ItemsSuggestionsSchema, {"query": "x" * 101})


# ---- sellers ----------------------------------------------------------------------------

def test_seller_accepts_username_and_links():
    assert schemas.SellerSchema().load({"seller": "OnlyOneDeal"}) == {"seller": "onlyonedeal", "country": "US"}
    assert schemas.SellerSchema().load({"seller": "https://www.ebay.com/usr/onlyonedeal"})["seller"] == "onlyonedeal"
    assert schemas.SellerSchema().load({"seller": "https://www.ebay.com/str/only1deal"})["seller"] == "store:only1deal"


@pytest.mark.parametrize("value", ["", "x", "two words", "https://www.amazon.com/usr/x"])
def test_seller_rejects(value):
    with pytest.raises(ValidationError):
        schemas.SellerSchema().load({"seller": value})


def test_seller_items():
    data = schemas.SellerItemsSchema().load({"seller": "https://www.ebay.com/str/only1deal", "query": "keyboard",
                                             "sort": "price_low", "page": "3"})
    assert data["seller"] == "store:only1deal" and data["query"] == "keyboard" and data["sort"] == "15" and data["page"] == 3
    assert schemas.SellerItemsSchema().load({"seller": "onlyonedeal"})["query"] is None
    assert "per_page" in errors(schemas.SellerItemsSchema, {"seller": "onlyonedeal", "per_page": "10"})
    assert "seller" in errors(schemas.SellerItemsSchema, {})


def test_seller_reviews_defaults_and_filters():
    data = schemas.SellerReviewsSchema().load({"seller": "onlyonedeal"})
    assert data.pop("country") == "US"
    assert data == {"seller": "onlyonedeal", "page": 1, "per_page": 25, "role": "All", "period": "All",
                    "rating": None, "sort": None}
    data = schemas.SellerReviewsSchema().load({"seller": "onlyonedeal", "period": "12_months", "rating": "negative",
                                               "per_page": "200", "sort": "newest"})
    assert data["period"] == "TWELVE_MONTHS" and data["rating"] == "NEGATIVE" and data["per_page"] == 200 and data["sort"] == "TIME"
    assert schemas.SellerReviewsSchema().load({"seller": "onlyonedeal", "role": "left_for_others"})["role"] == "LEFT_FOR_OTHERS"


@pytest.mark.parametrize("query, field", [
    ({"seller": "onlyonedeal", "rating": "negative"}, "period"),                       # the rating filter needs a period
    ({"seller": "onlyonedeal", "role": "as_buyer", "period": "1_month"}, "role"),
    ({"seller": "onlyonedeal", "role": "as_buyer", "sort": "relevance"}, "sort"),
    ({"seller": "onlyonedeal", "per_page": "30"}, "per_page"),
    ({"seller": "onlyonedeal", "page": "2001"}, "page"),
    ({"seller": "onlyonedeal", "rating": "great", "period": "1_month"}, "rating"),
    ({"seller": "onlyonedeal", "period": "2_years"}, "period"),
])
def test_seller_reviews_rejects(query, field):
    assert field in errors(schemas.SellerReviewsSchema, query)


def test_seller_reviews_messages():
    assert errors(schemas.SellerReviewsSchema, {"seller": "onlyonedeal", "rating": "negative"})["period"] == \
        ["rating needs a period: 1_month, 6_months or 12_months."]
    assert errors(schemas.SellerReviewsSchema, {"seller": "onlyonedeal", "per_page": "30"})["per_page"] == \
        ["Must be one of: 25, 50, 100, 200."]


# ---- products, categories ---------------------------------------------------------------

def test_product_accepts_id_and_link():
    assert schemas.ProductSchema().load({"product": "12072564491"}) == {"product": "12072564491", "country": "US"}
    assert schemas.ProductSchema().load({"product": "https://www.ebay.com/p/12072564491?iid=1"})["product"] == "12072564491"
    with pytest.raises(ValidationError):
        schemas.ProductSchema().load({"product": "abc"})


def test_product_reviews():
    data = schemas.ProductReviewsSchema().load({"product": "12072564491", "page": "2", "sort": "newest"})
    assert data == {"product": "12072564491", "page": 2, "sort": "-lastEditedDate", "country": "US"}
    assert schemas.ProductReviewsSchema().load({"product": "12072564491"})["sort"] is None
    # "relevance" is the page's own default order: no sort param at all ("+relevant" is the least relevant first)
    assert schemas.ProductReviewsSchema().load({"product": "12072564491", "sort": "relevance"})["sort"] is None
    assert schemas.ProductReviewsSchema().load({"product": "12072564491", "sort": "rating_low"})["sort"] == "+rating"
    assert "sort" in errors(schemas.ProductReviewsSchema, {"product": "12072564491", "sort": "oldest"})
    assert "page" in errors(schemas.ProductReviewsSchema, {"product": "12072564491", "page": "501"})


def test_categories_takes_the_country_alone():
    assert schemas.CategoriesListSchema().load({}) == {"country": "US"}
    assert schemas.CategoriesListSchema().load({"country": "de"}) == {"country": "DE"}
    assert "parent" in errors(schemas.CategoriesListSchema, {"parent": "1"})


# ---- country ----------------------------------------------------------------------------

ALL_SCHEMAS = [schemas.ItemsSearchSchema, schemas.ItemDetailsSchema, schemas.ItemsSuggestionsSchema, schemas.SellerSchema,
               schemas.SellerItemsSchema, schemas.SellerReviewsSchema, schemas.ProductSchema, schemas.ProductReviewsSchema,
               schemas.CategoriesListSchema]
REQUIRED = {"ItemsSearchSchema": {"query": "x"}, "ItemDetailsSchema": {"item": "156831672234"},
            "ItemsSuggestionsSchema": {"query": "x"}, "SellerSchema": {"seller": "onlyonedeal"},
            "SellerItemsSchema": {"seller": "onlyonedeal"}, "SellerReviewsSchema": {"seller": "onlyonedeal"},
            "ProductSchema": {"product": "12072564491"}, "ProductReviewsSchema": {"product": "12072564491"},
            "CategoriesListSchema": {}}


@pytest.mark.parametrize("schema", ALL_SCHEMAS)
def test_every_route_takes_a_country_and_defaults_to_the_us(schema):
    required = REQUIRED[schema.__name__]
    assert schema().load(dict(required))["country"] == "US"
    assert schema().load(dict(required, country=""))["country"] == "US"          # sent empty: as if absent
    assert schema().load(dict(required, country=" de "))["country"] == "DE"
    assert schema().load(dict(required, country="UK"))["country"] == "UK"
    assert schema().load(dict(required, country="gb"))["country"] == "UK"        # the ISO code of the UK


@pytest.mark.parametrize("schema", ALL_SCHEMAS)
def test_an_unknown_country_is_refused_with_the_allowed_values(schema):
    found = errors(schema, dict(REQUIRED[schema.__name__], country="JP"))
    assert found["country"] == ["Must be one of: US, UK, DE, FR, IT, ES, CA, AU."]


@pytest.mark.parametrize("country, good, bad", [
    ("US", "90001", "EC1A 1BB"), ("UK", "EC1A 1BB", "90001"), ("UK", "sw1a1aa", "1234"), ("DE", "10115", "1011"),
    ("FR", "75001", "7500A"), ("IT", "00184", "184"), ("ES", "28001", "2800"), ("CA", "M5H 2N2", "90001"),
    ("CA", "m5h2n2", "M5H"), ("AU", "2000", "20000"),
])
def test_the_postal_code_is_one_of_the_country(country, good, bad):
    assert schemas.ItemsSearchSchema().load({"query": "x", "country": country, "zip_code": good})["zip_code"] == good
    assert "zip_code" in errors(schemas.ItemsSearchSchema, {"query": "x", "country": country, "zip_code": bad})
    assert "zip_code" in errors(schemas.SellerItemsSchema, {"seller": "onlyonedeal", "country": country, "zip_code": bad})


def test_the_postal_code_message_names_the_country_form():
    assert errors(schemas.ItemsSearchSchema, {"query": "x", "country": "UK", "zip_code": "90001"})["zip_code"] == \
        ["Must be a UK postcode (EC1A 1BB)."]
    assert errors(schemas.ItemsSearchSchema, {"query": "x", "country": "DE", "zip_code": "ABC"})["zip_code"] == \
        ["Must be a 5-digit German postal code (10115)."]


def test_item_location_has_names_for_any_site():
    load = schemas.ItemsSearchSchema().load
    assert load({"query": "x", "item_location": "country_only"})["item_location"] == "1"
    assert load({"query": "x", "item_location": "us_only"})["item_location"] == "1"
    assert load({"query": "x", "item_location": "region"})["item_location"] == "3"
    assert load({"query": "x", "item_location": "north_america"})["item_location"] == "3"
    assert load({"query": "x", "item_location": "worldwide"})["item_location"] == "2"


def test_every_field_has_a_description():
    for name in dir(schemas):
        schema = getattr(schemas, name)
        if isinstance(schema, type) and issubclass(schema, schemas.BaseSchema) and schema is not schemas.BaseSchema:
            for field_name, field in schema().fields.items():
                assert field.metadata.get("description"), f"{name}.{field_name} has no description"
