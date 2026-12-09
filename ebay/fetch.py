"""eBay transport: plain curl_cffi, no browser. www.ebay.com sits behind
Akamai Bot Manager, which judges the TLS fingerprint, the exit address and
the session's `bm_s` cookie, and treats its paths differently. Three lanes
(pod probes 2026-12-01, notes/config/ebay.md):

  * PAGES  search (/sch/i.html) and item pages (/itm/<id>): the strict
    paths. A curl session with the Chrome fingerprint is refused on every
    exit. A session with a Safari fingerprint the site does not refuse
    (config.EBAY_PAGE_PROFILES) is let in when (a) its first request is the
    home page and (b) it leaves from an exit address eBay trusts: one US
    address in five to ten. The address decides (four new sessions on one
    address: all pass or all are refused), so the scraper keeps the
    addresses that passed and opens every new session on one of them. A
    session serves about 20 pages before its cookie is refused; one is
    retired after EBAY_SESSION_PAGES and a new one (empty jar, home page
    first) starts on the same address: one address served 156 of 160 pages
    in 8 sessions. The profile decides too: safari17_0 went from one address
    in five to none in an afternoon, so a hunt in which no address let the
    home page in moves the next hunts on to the next profile of the list.
    Sessions are pooled (identity_pool, exclusive: one request at a time
    per session), shared by every request thread.

  * PLAIN  feedback, store, user, product, product-review and category
    pages: lenient paths. A Chrome-fingerprint session gets them once it
    holds any `bm_s` cookie: a session's FIRST request is refused (HTTP 403,
    it sets the cookie), so each session first asks /robots.txt (200, sets
    the cookie). One such session served 61 of 61 pages. The pod's own IP
    passed on the day of the build, then got the captcha page; the lane
    rides config.EBAY_PLAIN_EXIT (US residential). A call refused here on
    every retry is sent through a PAGES session once.

  * OPEN   autosug.ebay.com (search suggestions, JSON) and
    itm.ebaydesc.com (the seller's item description): other hosts, no bot
    wall; they share the PLAIN lane's session and its exit.

The page language and currency follow the exit's country (a Korean exit
gets Korean text and KRW prices), so every exit is a US one. The delivery
place of a search follows `_stpos=<zip>&_fcid=1`.

Countries (the `country` param, ebay/refs.py SITES). Each country is its own
eBay site (www.ebay.co.uk, www.ebay.de, ...) with its own bot wall and
cookies, so each site has its own exit addresses, Safari sessions and plain
sessions. A link's host names its site (refs.site_of), so a lane is called
with the link alone. The delivery place, the prices and the import charges a
page shows follow the visitor's country: a site is asked through the proxy
config names for its country (config.EBAY_PROXIES, `EBAY_PROXY_DE=...`),
else through the general one.

A refusal is HTTP 403 with an "Error Page | eBay" body from AkamaiGHost, or
HTTP 200 with a "Security Measure" (captcha) page. Sold / completed
listings answer a 302 to the sign-in page: they are not fetched.

Failure taxonomy (scraper_errors, mapped to HTTP by route_glue):
  EbayUpstreamError  transport failure / 5xx                 retryable
  EbayBlocked        403 / 429 / captcha page / no address   retryable
  EbayBadRequest     upstream 400                            never retried
  EbayNotFound       unknown item / seller / product         never retried
"""
import logging
import os
import re
import sys
import threading
import time
from urllib.parse import quote, urlencode

# Allow direct execution (python ebay/fetch.py): flat imports resolve like
# under the server. Idempotent when imported normally.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import egress
import fastjson
import identity_pool
from ebay import refs
from scraper_errors import BadRequest, Blocked, NotFound, UpstreamError
from scraper_utils import fanout, retry, sessions
from scraper_utils.pages import page_title as _page_title

log = logging.getLogger(__name__)

US = refs.SITES[refs.DEFAULT_COUNTRY]
SITE = US.origin
HOME = SITE + "/"
PRIME_PATH = "/robots.txt"
SUGGEST = "https://autosug.ebay.com/autosug"
DESCRIPTION = "https://itm.ebaydesc.com/itmdesc/"

PAGE_TIMEOUT = 40        # a search page is about 2 MB (4 MB at 240 rows)
HOME_TIMEOUT = 20        # the home page of an address being tried
OPEN_TIMEOUT = 15

def _home(site):
    return site.origin + "/"


def _from_home(site, headers=None):
    """`headers` (or none) with the referer of a visitor arriving from the site's home page.
    A Safari session sends the profile's own headers and this referer alone."""
    return dict(headers or {}, referer=_home(site))


def _key(site):
    """The key of a site's sessions in the pool: "" for the US site (the key it
    always had), the country for another."""
    return "" if site is US else site.country


def _exit_in(exit_name, site):
    """The exit a site is asked through: the proxy config names for its
    country (EBAY_PROXY_DE=...), else the configured one."""
    return (getattr(config, "EBAY_PROXIES", None) or {}).get(site.country) or exit_name


# A navigation as Chrome sends it (samples/pages/1-sch_i.html_20ab2c.html.request.json).
PAGE_HEADERS = {
    "accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,image/jxl,image/avif,image/webp,"
               "image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7"),
    "priority": "u=0, i",
    "sec-fetch-dest": "document",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "none",
    "sec-fetch-user": "?1",
    "upgrade-insecure-requests": "1",
}
SUGGEST_HEADERS = {"accept": "*/*", "referer": HOME}
# The description is an iframe of the item page.
DESCRIPTION_HEADERS = {
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "referer": HOME,
    "sec-fetch-dest": "iframe",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "cross-site",
    "upgrade-insecure-requests": "1",
}

REDIRECTS = (301, 302, 303, 307, 308)
BLOCK_TITLES = ("Error Page | eBay", "Security Measure | eBay")
# The captcha page is written in the site's language ("Sicherheitsmaßnahme | eBay"); the
# service that renders it names itself the same on every site.
CHALLENGE_MARK = '"serviceName":"splashui"'
SIGN_IN_TITLE = "Sign in or Register | eBay"
USER_MISSING = "Sorry, this user was not found."
STORE_MISSING = "Sorry, this store was not found."
FEEDBACK_MISSING = "There seems to be a problem loading the page."
# What a page that is there carries, whatever its language (the sentences above are the US
# site's; www.ebay.co.uk says "this Shop", www.ebay.fr says it in French): a seller's page has
# its seller card, a feedback profile its member block. The "nothing here" page of an unknown
# item is titled "Discover  | eBay" on the English sites and " | eBay" on the others; an ended
# listing's own page is titled with the listing's name.
SELLER_MARK = "str-seller-card"
FEEDBACK_MARK = "userDetails"

# The country an item page priced shipping for: the visitor's, as eBay reads the exit.
_SHIP_TO_RE = re.compile(r'"ViewerShipToLocation"[^{}]*?"country":"([A-Z]{2})"')


def ship_to_country(text):
    """The two-letter country an item page's shipping is worked out for, or None
    when the page does not say."""
    match = _SHIP_TO_RE.search(text or "")
    return match.group(1) if match else None


class EbayUpstreamError(UpstreamError):
    """Transport failure or 5xx — retryable."""


class EbayBlocked(EbayUpstreamError, Blocked):
    """403 / 429, a captcha page, or no exit address that is let in — retryable."""


class EbayBadRequest(BadRequest):
    """Upstream 400 — never retried."""


class EbayNotFound(NotFound):
    """Item / seller / product does not exist — never retried."""


# ---- reading an answer ---------------------------------------------------------

def _is_real(resp):
    """An answer eBay itself wrote (its own server header), not the bot wall's."""
    return resp.status_code in (200, 404, 410) and "akamaighost" not in (resp.headers.get("server") or "").lower()


def _read(resp, label):
    """(status, text, final link) of a page answer; raises for a refusal."""
    status = resp.status_code
    if status in (401, 403, 429):
        raise EbayBlocked(f"HTTP {status} for {label}")
    if status == 400:
        raise EbayBadRequest((resp.text or "")[:200])
    if status not in (200, 404, 410):
        raise EbayUpstreamError(f"HTTP {status} for {label}")
    link = str(getattr(resp, "url", "") or "")
    if "/splashui/" in link:
        raise EbayBlocked(f"challenge page for {label}")
    if "signin.ebay." in link:
        raise EbayUpstreamError(f"{label}: the site asked for a sign-in")
    text = resp.text or ""
    title = _page_title(text[:20000])
    if title in BLOCK_TITLES:
        raise EbayBlocked(f"{title.split(' |')[0]} page for {label}")
    if CHALLENGE_MARK in text[:4000]:
        raise EbayBlocked(f"Security Measure page for {label}")
    if title == SIGN_IN_TITLE:
        raise EbayUpstreamError(f"{label}: the site asked for a sign-in")
    return status, text, link


# ---- PAGES: Safari sessions on exit addresses that are let in -------------------

def _known_profiles():
    """config.EBAY_PAGE_PROFILES that this curl_cffi can send (an older one
    lacks the newest Safari), in their order."""
    from curl_cffi.requests import impersonate
    names = {b.value for b in impersonate.BrowserType}
    known = [p for p in config.EBAY_PAGE_PROFILES
             if p in names or hasattr(impersonate, "DEFAULT_" + p.upper())]     # "safari": its newest
    return known or list(config.EBAY_PAGE_PROFILES)


class _Profile:
    """The profile a hunt opens new sessions with: the first known one, and
    the next one after a hunt in which no address let the home page in."""

    def __init__(self):
        self._lock = threading.Lock()
        self._at = 0

    def current(self):
        names = _known_profiles()
        with self._lock:
            return names[self._at % len(names)]

    def failed(self, profile):
        """A hunt as `profile` let nothing in: the next hunts take the next
        profile (one step, however many hunts as `profile` failed side by side)."""
        names = _known_profiles()
        with self._lock:
            if names[self._at % len(names)] == profile:
                self._at += 1

    def reset(self):
        with self._lock:
            self._at = 0


_profile = _Profile()


class _PageSession(identity_pool.Identity):
    """One Safari curl session on one exit address, for one site. `address`
    is the pair (sticky proxy URL, curl profile) that was let in. The pool
    keeps its budget and age; `dead` marks a refused session for retirement."""

    def __init__(self, address, site=US):
        from curl_cffi import requests as curl_requests
        proxy, profile = address
        super().__init__(exit=proxy)
        # ONE curl handle for the session's life: the pool lends the session
        # to one request at a time, so threads take turns on it
        self.curl = curl_requests.Session(impersonate=profile, use_thread_local_curl=False)
        if proxy:
            self.curl.proxies = {"http": proxy, "https": proxy}
        self.curl.headers["accept-language"] = egress.accept_language(proxy, country=site.exit)
        self.address = address
        self.site = site
        self.proxy = proxy
        self.served = 0
        self.closed = False

    def open(self):
        """The home page first, as a visitor would: True when the address let it in."""
        try:
            resp = self.curl.get(_home(self.site), headers=_from_home(self.site), timeout=HOME_TIMEOUT)
        except Exception:
            return False
        text = (resp.text or "")[:20000]
        return (resp.status_code == 200 and _is_real(resp) and _page_title(text) not in BLOCK_TITLES
                and CHALLENGE_MARK not in text)

    def close(self):
        if self.closed:
            return
        self.closed = True
        sessions.close_quietly(self.curl)


class _Addresses:
    """Exit addresses ((sticky proxy URL, curl profile) pairs) whose home
    page a Safari session got, and that no live session is on. An address
    that refuses a new session right after its home page twice is forgotten."""

    def __init__(self):
        self._lock = threading.Lock()
        self._good = []          # most recently good last
        self._strikes = {}

    def take(self):
        with self._lock:
            return self._good.pop() if self._good else None

    def keep(self, proxy):
        with self._lock:
            self._strikes.pop(proxy, None)
            if proxy not in self._good:
                self._good.append(proxy)
                del self._good[:-config.EBAY_ADDRESSES_KEPT]

    def strike(self, proxy):
        """One early refusal on `proxy`: kept until EBAY_ADDRESS_STRIKES of them."""
        with self._lock:
            strikes = self._strikes.get(proxy, 0) + 1
            if strikes >= config.EBAY_ADDRESS_STRIKES:
                self._strikes.pop(proxy, None)
                if proxy in self._good:
                    self._good.remove(proxy)
                return
            self._strikes[proxy] = strikes
            if proxy not in self._good:
                self._good.append(proxy)

    def clear(self):
        with self._lock:
            self._good.clear()
            self._strikes.clear()

    def __len__(self):
        with self._lock:
            return len(self._good)


# Each site's own good addresses; the US site's under the name it always had.
_books = {country: _Addresses() for country in refs.SITES}
_addresses = _books[US.country]
# Looking for a new address costs up to EBAY_ADDRESS_TRIES home-page requests:
# few threads do it at once, the others wait for a session to come back.
_hunt_gate = threading.BoundedSemaphore(2)


def _hunt_exit(n, site=US):
    """The exit the n-th address of a hunt is taken from: EBAY_EXIT, and
    every second one from EBAY_FALLBACK_EXIT when it is set; for another
    site, the proxy of its country when config names one."""
    if config.EBAY_FALLBACK_EXIT and n % 2:
        return _exit_in(config.EBAY_FALLBACK_EXIT, site)
    return _exit_in(config.EBAY_EXIT, site)


def _new_address(n, profile, site=US):
    """The n-th new address of a hunt: (a sticky proxy URL, the profile it is tried as)."""
    return egress.exit_proxy(_hunt_exit(n, site)), profile


def _try_address(address, site=US):
    """A session on `address` whose home page passed, else None (the session is closed)."""
    sess = _PageSession(address, site)
    if sess.open():
        return sess
    sess.close()
    return None


def _mint(key, hint=None):
    """The pool's mint: a session on an address known to be let in, else on
    the first of up to EBAY_ADDRESS_TRIES new addresses whose home page passes.
    `key` names the site (_key): its good addresses are its own."""
    site = refs.site(key)
    us = site is US                        # the US site is called as it always was (no site argument)
    addresses = _books[site.country]
    try_address = _try_address if us else (lambda address: _try_address(address, site))
    while True:
        address = addresses.take()
        if address is None:
            break
        sess = try_address(address)
        if sess is not None:
            return sess
    tried = 0
    started = time.monotonic()
    with _hunt_gate:
        address = addresses.take()         # another hunt may have left one meanwhile
        if address is not None:
            sess = try_address(address)
            if sess is not None:
                return sess
        profile = _profile.current()
        while tried < config.EBAY_ADDRESS_TRIES:
            batch = [_new_address(tried + i, profile) if us else _new_address(tried + i, profile, site)
                     for i in range(config.EBAY_HUNT_PARALLEL)]
            tried += len(batch)
            results = fanout.guarded_per_call([lambda a=a: try_address(a) for a in batch], len(batch))
            won = [value for kind, value in results if kind == "ok" and value is not None]
            if won:
                for spare in won[1:]:      # a second good address: kept for the next session
                    spare.close()
                    addresses.keep(spare.address)
                log.info("ebay: a new %s exit address let the home page in as %s after %d tried (%.1f s)",
                         site.country, profile, tried, time.monotonic() - started)
                return won[0]
        _profile.failed(profile)
    log.warning("ebay: no %s exit address let the home page in as %s (%d tried, %.1f s); the next hunt is as %s",
                site.country, profile, tried, time.monotonic() - started, _profile.current())
    raise EbayBlocked(f"no exit address let the home page in ({tried} tried)")


def _retired(ident, reason):
    """The pool is done with a session: close it and decide about its address.
    A session that spent its pages, aged out, or was refused after serving
    pages leaves a good address behind; one refused right after its home
    page counts against the address."""
    ident.close()
    if reason == "clear":
        return
    addresses = _books[getattr(ident, "site", US).country]
    if getattr(ident, "misplaced", False):
        return                               # an address eBay reads as another country is not kept
    if reason == "refused" and not ident.served:
        addresses.strike(ident.address)
    else:
        addresses.keep(ident.address)


_pages = identity_pool.Pool(
    "ebay", _mint, mode="exclusive",
    budget=lambda: config.EBAY_SESSION_PAGES,
    max_age=lambda: config.EBAY_SESSION_MAX_AGE,
    mint_wait=lambda: config.EBAY_SESSION_WAIT,
    on_retire=_retired)


def _retrying(fn, on_error=None):
    """Run fn() under the shared retry policy (EbayUpstreamError only;
    NotFound / BadRequest surface immediately)."""
    return retry.run(fn, config, EbayUpstreamError, on_error)


def _answer(resp, label, follow):
    """_read(), or (status, "", where it points) for a redirect that was not followed."""
    if not follow and resp.status_code in REDIRECTS:
        location = resp.headers.get("location") or ""
        if "/splashui/" in location:       # sent to the challenge page: a refusal, as _read() reads it once followed
            raise EbayBlocked(f"challenge page for {label}")
        if "signin.ebay." in location:
            raise EbayUpstreamError(f"{label}: the site asked for a sign-in")
        return resp.status_code, "", location
    return _read(resp, label)


def _page(url, label, follow=True, accept=None):
    """GET a page on a pooled Safari session -> (status, text, final link).
    A refused session is retired, so the retry rides another one.
    `accept(text)` False (an item page whose shipping was priced for another
    country: eBay reads the exit as being there) retires the session and its
    address like a refusal; the page is the answer when the retries end
    without a better one. On your own connection (no proxy for the site)
    there is no other exit to ask from: the page is taken as it is."""
    site = refs.site_of(url)
    headers = _from_home(site)
    unwanted = []
    if not _exit_in(config.EBAY_EXIT, site):
        accept = None

    def once():
        with _pages.lend(_key(site)) as sess:
            try:
                resp = sess.curl.get(url, headers=headers, timeout=PAGE_TIMEOUT, allow_redirects=follow)
            except Exception as e:
                sess.dead = True
                raise EbayUpstreamError(f"request failed: {type(e).__name__}: {e}")
            try:
                answer = _answer(resp, label, follow)
            except EbayBlocked:
                sess.dead = True
                raise
            if accept is not None and not accept(answer[1]):
                unwanted.append(answer)
                sess.dead = True
                sess.misplaced = True              # its address is read as another country: not kept
                raise EbayUpstreamError(f"{label}: priced for another country on this exit")
            sess.served += 1
            return answer
    try:
        return _retrying(once)
    except EbayUpstreamError:
        if unwanted:
            return unwanted[-1]
        raise


# ---- PLAIN and OPEN: one Chrome session per thread on config.EBAY_PLAIN_EXIT -------

# One session per request thread and site: a curl handle must not be shared
# across threads, and a site's cookie is its own. The session carries nothing
# expensive (one /robots.txt request).
_local = threading.local()


def _thread_state():
    if not hasattr(_local, "sessions"):
        _local.sessions, _local.primed = {}, set()
    return _local.sessions, _local.primed


def _session(site=US):
    """The thread's session for `site`, on the exit of its country."""
    found, _ = _thread_state()
    sess = found.get(site.country)
    if sess is None:
        sess = found[site.country] = egress.exit_session(
            _exit_in(config.EBAY_PLAIN_EXIT, site), impersonate=config.EBAY_PLAIN_PROFILE)
        sess.headers["accept-language"] = egress.accept_language(country=site.exit)
    return sess


def _drop_session(site=US):
    """Close the thread's session for `site` so a refused cookie (or exit) dies."""
    found, primed = _thread_state()
    primed.discard(site.country)
    sessions.close_quietly(found.pop(site.country, None))


def _primed_session(site=US):
    """The thread's session for `site`, holding a `bm_s` cookie of the site: a
    session's first request to www.ebay.com is refused, /robots.txt is not."""
    sess = _session() if site is US else _session(site)
    _, primed = _thread_state()
    if site.country not in primed:
        try:
            sess.get(site.origin + PRIME_PATH, headers=PAGE_HEADERS, timeout=OPEN_TIMEOUT)
        except Exception as e:
            raise EbayUpstreamError(f"request failed: {type(e).__name__}: {e}")
        primed.add(site.country)
    return sess


def _plain(url, label, follow=True):
    """GET a lenient page on the thread's own session -> (status, text, final
    link); when every retry is refused, once more on a PAGES session."""
    site = refs.site_of(url)

    def once():
        try:
            sess = _primed_session() if site is US else _primed_session(site)
            resp = sess.get(url, headers=PAGE_HEADERS, timeout=PAGE_TIMEOUT, allow_redirects=follow)
        except EbayUpstreamError:
            raise
        except Exception as e:
            raise EbayUpstreamError(f"request failed: {type(e).__name__}: {e}")
        return _answer(resp, label, follow)
    try:
        return _retrying(once, lambda e: _drop_session() if site is US else _drop_session(site))
    except EbayBlocked:
        return _page(url, label, follow)


def _open(url, headers, label, params=None, site=US):
    """GET on a host without the bot wall -> the response (the site's own session)."""
    def once():
        try:
            sess = _session() if site is US else _session(site)
            resp = sess.get(url, params=params, headers=headers, timeout=OPEN_TIMEOUT)
        except Exception as e:
            raise EbayUpstreamError(f"request failed: {type(e).__name__}: {e}")
        if resp.status_code in (401, 403, 429):
            raise EbayBlocked(f"HTTP {resp.status_code} for {label}")
        if resp.status_code >= 500:
            raise EbayUpstreamError(f"HTTP {resp.status_code} for {label}")
        return resp
    return _retrying(once, lambda e: _drop_session() if site is US else _drop_session(site))


# ---- the calls ------------------------------------------------------------------

def search_link(params, country=None):
    """The search page link for a dict of the site's own query params (None values left out)."""
    return refs.site(country).origin + "/sch/i.html?" + urlencode([(k, v) for k, v in params.items() if v is not None])


def fetch_search(params, country=None):
    """GET one search page (HTML). `params` are the site's own query params."""
    status, text, _ = _page(search_link(params, country), "search")
    if status != 200:
        raise EbayUpstreamError(f"HTTP {status} for search")
    return text


def fetch_item(item_id, country=None):
    """GET an item page -> (html, is_ended). An ended listing answers HTTP
    404 with its own page (title, last price, end date), or redirects to
    its catalog product: then the listing itself is asked for again with the
    site's own `nordt` link. A listing that never existed is EbayNotFound.
    The page is taken from an exit eBay reads as being in the site's country
    (the page says which country it priced shipping for), from another exit
    when the first is read as elsewhere."""
    label = f"item {item_id}"
    home = refs.site(country).exit.upper()       # the country a visitor of this site is in ("GB" for the UK site)

    def at_home(text):
        """False for a page whose shipping was priced for another country: eBay
        read the exit as being there ("Kein Versand nach USA" on www.ebay.de)."""
        return ship_to_country(text) in (None, home)
    status, text, link = _page(refs.item_link(item_id, country), label, accept=at_home)
    if "/p/" in link and "/itm/" not in link:
        status, text, link = _page(refs.item_link(item_id, country) + "?nordt=true&orig_cvip=true", label, accept=at_home)
    if status in (404, 410) and _page_title(text[:20000]).split("|")[0].strip() in ("", "Discover"):
        raise EbayNotFound(f"{label} not found")
    if "/itm/" not in link and status == 200:
        raise EbayNotFound(f"{label} not found")
    return text, status != 200


def fetch_item_description(item_id, country=None):
    """GET the seller's description of an item (its own small page on
    another host, the same host for every site), or None when the item has
    none."""
    site = refs.site(country)
    resp = _open(DESCRIPTION + quote(str(item_id)), _from_home(site, DESCRIPTION_HEADERS), f"description {item_id}", site=site)
    if resp.status_code != 200:
        return None
    return resp.text or None


def fetch_seller(seller, country=None):
    """GET a seller's page with its About section -> (html, final link).
    A user with a store redirects to the store, whose About tab is its own
    page; a user without one has a single profile page."""
    if refs.is_store(seller):
        slug = refs.store_slug(seller)
    else:
        status, text, link = _plain(refs.user_link(seller, country), f"seller {seller}", follow=False)
        if status in REDIRECTS:
            if "/str/" not in link:
                raise EbayNotFound(f"seller {seller} not found")
            slug = link.split("/str/", 1)[1].split("?")[0].split("/")[0]
        else:
            if status != 200 or USER_MISSING in text or SELLER_MARK not in text:
                raise EbayNotFound(f"seller {seller} not found")
            return text, refs.user_link(seller, country)
    status, text, link = _plain(refs.store_link(slug, country) + "?_tab=about", f"store {slug}")
    if status != 200 or STORE_MISSING in text or SELLER_MARK not in text:
        raise EbayNotFound(f"store {slug} not found")
    return text, refs.store_link(slug, country)


def feedback_query(username, page, per_page, sort, role, period, rating):
    """The feedback page's own query string (the links of its controls)."""
    parts = [f"feedback_page:{role}"]
    if role == "All":
        parts.append(f"period:{period}")
        if rating:
            parts.append(f"overall_rating:{rating}")
        parts += ["image_filter:false", "video_filter:false", "include_automated_feedback:true"]
    return {"username": username, "sort": sort, "filter": ",".join(parts), "page_id": page, "limit": per_page}


def fetch_feedback(username, page=1, per_page=25, sort="RELEVANCEV2", role="All", period="All", rating=None, country=None):
    """GET one page of a member's feedback profile (HTML)."""
    query = feedback_query(username, page, per_page, sort, role, period, rating)
    url = refs.feedback_link(username, country) + "?" + urlencode(query)
    status, text, _ = _plain(url, f"feedback {username}")
    if status != 200 or (FEEDBACK_MISSING in text and "Member since" not in text) or FEEDBACK_MARK not in text:
        raise EbayNotFound(f"seller {username} not found")
    return text


def fetch_product(epid, country=None):
    """GET a catalog product page (HTML)."""
    status, text, link = _plain(refs.product_link(epid, country), f"product {epid}")
    if status != 200 or "/p/" not in link:
        raise EbayNotFound(f"product {epid} not found")
    return text


def fetch_product_reviews(epid, page=1, sort=None, country=None):
    """GET one page of a product's reviews (HTML)."""
    query = {}
    if sort:
        query["sort"] = sort
    if page > 1:
        query["pgn"] = page
    url = refs.site(country).origin + refs.product_reviews_path(epid) + ("?" + urlencode(query) if query else "")
    status, text, link = _plain(url, f"reviews {epid}")
    if status != 200 or "/product-reviews/" not in link or not _page_title(text[:20000]).startswith("Reviews"):
        raise EbayNotFound(f"product {epid} not found")
    return text


def fetch_categories(country=None):
    """GET the "all categories" page (HTML)."""
    status, text, _ = _plain(refs.site(country).origin + "/n/all-categories", "categories")
    if status != 200:
        raise EbayUpstreamError(f"HTTP {status} for categories")
    return text


def fetch_suggestions(query, country=None):
    """GET the search box's suggestions -> the raw JSON dict."""
    site = refs.site(country)
    params = {"kwd": query, "sId": site.site_id, "_ch": "0", "_jgr": "1", "callback": "0", "_ps": "1", "_richres": "1"}
    resp = _open(SUGGEST, _from_home(site, SUGGEST_HEADERS), "suggestions", params=params, site=site)
    try:
        payload = fastjson.loads(resp.text or "")
    except ValueError:
        raise EbayUpstreamError(f"non-JSON suggestions answer: {(resp.text or '')[:120]}")
    if not isinstance(payload, dict):
        raise EbayUpstreamError("unexpected suggestions answer")
    return payload
