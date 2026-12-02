"""Use the scraper straight from Python, no server needed.

    python main.py

Each call validates its params with the same schema the API uses (so the
defaults apply) and returns the same JSON the API does, except that a list
keeps its `pagination` block instead of next / previous links. The results
are written to output/*.json.
"""
import json
import os

from ebay import api, schemas
from schema_fields import load_query

os.makedirs("output", exist_ok=True)


def run(schema_cls, impl, **params):
    data, error = load_query(schema_cls, {k: str(v) for k, v in params.items()})
    if error:
        raise ValueError(error)
    return impl(**data)


def save(name, data):
    path = os.path.join("output", name)
    with open(path, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"saved {path}")


if __name__ == "__main__":
    # a full listing: price, condition, stock, sold count, watchers, variations, shipping, returns and seller
    save("items_details.json", run(schemas.ItemDetailsSchema, api.item_details, item='144299527116'))

    # the searches eBay suggests while a buyer types "pandora", each with its top categories
    save("items_suggestions.json", run(schemas.ItemsSuggestionsSchema, api.items_suggestions, query='pandora'))

    # page 1 of a search: 60 listings with price, shipping, sold count and seller, plus the filters
    save("items_search.json", run(schemas.ItemsSearchSchema, api.items_search, query='sterling silver necklace'))
