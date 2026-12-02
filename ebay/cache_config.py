"""Cache TTL per /ebay/* endpoint (cache.py, keyed on the validated params).
eBay is a live marketplace: prices, stock and bids move by the minute, so
the listing endpoints are cached for minutes; what a seller or a catalog
product is moves by the day.
"""
from datetime import timedelta

# A search page reorders as listings are added, sold and bid on.
SEARCH_CACHE = timedelta(minutes=10)
# One listing: its price, stock, bid count and time left.
ITEM_CACHE = timedelta(minutes=10)
# What people type into the search box changes slowly.
SUGGESTIONS_CACHE = timedelta(hours=24)
# A seller's profile: feedback percent, items sold, followers.
SELLER_CACHE = timedelta(hours=12)
# A seller's listings: the same clock as a search.
SELLER_ITEMS_CACHE = timedelta(minutes=10)
# Feedback arrives all day on a busy seller; an hour keeps page 1 fresh.
SELLER_REVIEWS_CACHE = timedelta(hours=1)
# A catalog product page lists live offers next to its fixed details.
PRODUCT_CACHE = timedelta(hours=1)
# Product reviews are written rarely.
PRODUCT_REVIEWS_CACHE = timedelta(hours=12)
# The category tree changes a few times a year.
CATEGORIES_CACHE = timedelta(days=7)
