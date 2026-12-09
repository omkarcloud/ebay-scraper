"""Configuration for the eBay Scraper. Everything can be set with an environment
variable; the defaults work out of the box.

    PORT         port the API listens on (default 8000)
    EBAY_PROXY   a rotating US residential proxy, e.g. http://user:pass@host:port.
                 eBay lets only some addresses see its search and item pages, and
                 it prices every page in the visitor's own country, so each new
                 session needs a fresh US address: a rotating proxy gives it one
                 (default: none, requests go out from your own connection)
    EBAY_PROXY_UK, EBAY_PROXY_DE, EBAY_PROXY_FR, EBAY_PROXY_IT, EBAY_PROXY_ES,
    EBAY_PROXY_CA, EBAY_PROXY_AU
                 a rotating residential proxy of that country, for calls with
                 `country=UK` (DE, FR, ...): that eBay site then prices shipping
                 for a visitor there (default: EBAY_PROXY, or your own connection)
    CACHE        0 fetches anew on every call (default 1: an answer is kept in memory for
                 a while)

Everything else below is a plain constant with a working default.
"""
import os

PORT = int(os.environ.get("PORT", "8000"))

EBAY_PROXY = os.environ.get("EBAY_PROXY") or None
# country -> the proxy its eBay site is asked through, where one is set
EBAY_PROXIES = {country: os.environ[f"EBAY_PROXY_{country}"] for country in ("UK", "DE", "FR", "IT", "ES", "CA", "AU")
                if os.environ.get(f"EBAY_PROXY_{country}")}


# ---- what the code reads off config: defaults for a direct run ----
CACHE_ENABLED = os.environ.get("CACHE", "1").lower() not in ("0", "false", "no", "off")   # answers kept in memory for a while (cache.py)
EBAY_ADDRESSES_KEPT = 32
EBAY_ADDRESS_STRIKES = 2
EBAY_ADDRESS_TRIES = 40
EBAY_DEFAULT_ZIP = '10001'
EBAY_EXACT_STOCK = False
EBAY_EXIT = EBAY_PROXY      # the exit every session leaves through: your proxy, or direct
EBAY_FALLBACK_EXIT = None
EBAY_HUNT_PARALLEL = 4
EBAY_PAGE_PROFILES = ('safari184', 'safari270')
EBAY_PLAIN_EXIT = EBAY_PROXY      # the service's 'us' exit: in a direct run, your proxy, or direct
EBAY_PLAIN_PROFILE = 'chrome'
EBAY_SESSION_MAX_AGE = 900
EBAY_SESSION_PAGES = 15
EBAY_SESSION_WAIT = 20
MAX_RETRIES = 3
RETRY_BACKOFF = 2
