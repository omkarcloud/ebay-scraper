"""Offline tests for the eBay transport: how an answer is read, how exit
addresses are kept and dropped, how a session is opened, and what each call
asks for. No network: sessions and answers are fakes.

    python -m pytest ebay/test_fetch.py -q
"""
import gzip
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from ebay import fetch  # noqa: E402

FX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def fixture(name):
    path = os.path.join(FX, name)
    if os.path.exists(path + ".gz"):
        with gzip.open(path + ".gz", "rt", encoding="utf-8") as f:
            return f.read()
    with open(path, encoding="utf-8") as f:
        return f.read()


class Answer:
    def __init__(self, status=200, text="", server="ebay-proxy-server", url="https://www.ebay.com/x", location=None):
        self.status_code = status
        self.text = text
        self.url = url
        self.headers = {"server": server}
        if location:
            self.headers["location"] = location


PAGE = "<html><head><title>Something for sale | eBay</title></head><body>" + "x" * 200 + "</body></html>"


def reset_state():
    for book in fetch._books.values():           # every site's own good addresses
        book.clear()
    fetch._pages.reset()
    fetch._profile.reset()
    fetch._local.__dict__.clear()


@pytest.fixture(autouse=True)
def clean_state():
    reset_state()
    yield
    reset_state()


# ---- reading an answer ------------------------------------------------------------------

def test_read_passes_a_real_page():
    assert fetch._read(Answer(200, PAGE), "search") == (200, PAGE, "https://www.ebay.com/x")
    assert fetch._read(Answer(404, PAGE), "item 1")[0] == 404          # the caller decides what a 404 page is


@pytest.mark.parametrize("answer", [
    Answer(403, fixture("blocked_error_page.html"), server="AkamaiGHost"),
    Answer(403, fixture("blocked_deep_page.html"), server="AkamaiGHost"),
    Answer(429, ""),
    Answer(200, fixture("blocked_security_measure.html")),            # the captcha page answers HTTP 200
    Answer(200, PAGE, url="https://www.ebay.com/splashui/challenge?ap=1"),
])
def test_read_refusals_are_blocked(answer):
    with pytest.raises(fetch.EbayBlocked):
        fetch._read(answer, "search")


def test_read_sign_in_and_errors():
    with pytest.raises(fetch.EbayUpstreamError, match="sign-in"):
        fetch._read(Answer(200, PAGE, url="https://signin.ebay.com/ws/eBayISAPI.dll?SignIn"), "search")
    with pytest.raises(fetch.EbayUpstreamError):
        fetch._read(Answer(503, ""), "search")
    with pytest.raises(fetch.EbayBadRequest):
        fetch._read(Answer(400, "bad"), "search")


def test_answer_reports_an_unfollowed_redirect():
    answer = Answer(301, "", location="https://www.ebay.com/str/only1deal")
    assert fetch._answer(answer, "seller x", follow=False) == (301, "", "https://www.ebay.com/str/only1deal")


def test_an_unfollowed_redirect_to_the_challenge_page_is_a_refusal(monkeypatch):
    challenge = Answer(302, "", location="https://www.ebay.com/splashui/challenge?ap=1&ru=https%3A%2F%2Fwww.ebay.com%2Fusr%2Fx")
    with pytest.raises(fetch.EbayBlocked):
        fetch._answer(challenge, "seller x", follow=False)
    with pytest.raises(fetch.EbayUpstreamError, match="sign-in"):
        fetch._answer(Answer(302, "", location="https://signin.ebay.com/ws/eBayISAPI.dll?SignIn"), "seller x", follow=False)
    # so a challenged user page is never read as "this seller has no store, so there is no such seller"
    monkeypatch.setattr(fetch, "_plain", lambda url, label, follow=True, accept=None: fetch._answer(challenge, label, follow))
    with pytest.raises(fetch.EbayBlocked):
        fetch.fetch_seller("onlyonedeal")


def test_error_classes_map_to_the_taxonomy():
    from scraper_errors import BadRequest, Blocked, NotFound, UpstreamError
    assert issubclass(fetch.EbayBlocked, Blocked) and issubclass(fetch.EbayBlocked, fetch.EbayUpstreamError)
    assert issubclass(fetch.EbayUpstreamError, UpstreamError)
    assert issubclass(fetch.EbayNotFound, NotFound) and issubclass(fetch.EbayBadRequest, BadRequest)


# ---- exit addresses ---------------------------------------------------------------------

def test_addresses_are_reused_most_recent_first():
    book = fetch._Addresses()
    book.keep("a")
    book.keep("b")
    book.keep("a")                      # already kept: not twice
    assert len(book) == 2
    assert book.take() == "b" and book.take() == "a" and book.take() is None


def test_an_address_is_forgotten_after_its_strikes(monkeypatch):
    monkeypatch.setattr(config, "EBAY_ADDRESS_STRIKES", 2)
    book = fetch._Addresses()
    book.strike("a")
    assert book.take() == "a"           # one early refusal: still tried
    book.strike("a")
    assert book.take() is None          # the second: forgotten
    book.strike("b")
    book.keep("b")                      # a session that did well clears the strike
    assert book.take() == "b"
    book.strike("b")
    assert book.take() == "b"


def test_only_so_many_addresses_are_kept(monkeypatch):
    monkeypatch.setattr(config, "EBAY_ADDRESSES_KEPT", 3)
    book = fetch._Addresses()
    for name in "abcde":
        book.keep(name)
    assert len(book) == 3 and book.take() == "e"


class FakeSession:
    """What _try_address builds: `good` says whether its address lets the home page in."""
    opened = []

    def __init__(self, proxy, good):
        self.address = proxy
        self.proxy = proxy
        self.exit = proxy
        self.good = good
        self.served = 0
        self.closed = False
        self.dead = False

    def close(self):
        self.closed = True


def fake_addresses(monkeypatch, good, profiles=None):
    """New addresses are named n0, n1, ...; `good` holds the ones that are let in.
    `profiles` (a list) gets the profile each new address was tried as."""
    tried = []

    def new_address(n, profile):
        if profiles is not None:
            profiles.append(profile)
        return f"n{n}"
    monkeypatch.setattr(fetch, "_new_address", new_address)

    def try_address(proxy):
        tried.append(proxy)
        return FakeSession(proxy, True) if proxy in good else None
    monkeypatch.setattr(fetch, "_try_address", try_address)
    return tried


def test_mint_prefers_a_known_good_address(monkeypatch):
    tried = fake_addresses(monkeypatch, {"kept"})
    fetch._addresses.keep("kept")
    sess = fetch._mint("")
    assert sess.proxy == "kept" and tried == ["kept"]


def test_mint_drops_a_kept_address_that_went_bad_and_hunts(monkeypatch):
    monkeypatch.setattr(config, "EBAY_HUNT_PARALLEL", 2)
    tried = fake_addresses(monkeypatch, {"n3"})
    fetch._addresses.keep("stale")
    sess = fetch._mint("")
    assert sess.proxy == "n3"
    assert tried[0] == "stale" and set(tried[1:]) == {"n0", "n1", "n2", "n3"}
    assert len(fetch._addresses) == 0                      # the stale one is gone


def test_mint_keeps_a_second_good_address_of_the_same_batch(monkeypatch):
    monkeypatch.setattr(config, "EBAY_HUNT_PARALLEL", 4)
    fake_addresses(monkeypatch, {"n1", "n2"})
    sess = fetch._mint("")
    assert sess.proxy == "n1"
    assert fetch._addresses.take() == "n2"


def test_mint_gives_up_as_blocked(monkeypatch):
    monkeypatch.setattr(config, "EBAY_HUNT_PARALLEL", 4)
    monkeypatch.setattr(config, "EBAY_ADDRESS_TRIES", 8)
    tried = fake_addresses(monkeypatch, set())
    with pytest.raises(fetch.EbayBlocked, match="8 tried"):
        fetch._mint("")
    assert len(tried) == 8


def test_known_profiles_skip_one_this_curl_lacks(monkeypatch):
    monkeypatch.setattr(config, "EBAY_PAGE_PROFILES", ("safari999", "safari184", "chrome"))
    assert fetch._known_profiles() == ["safari184", "chrome"]
    monkeypatch.setattr(config, "EBAY_PAGE_PROFILES", ("safari999",))
    assert fetch._known_profiles() == ["safari999"]        # none known: curl names the bad one


def test_a_hunt_that_lets_nothing_in_moves_on_to_the_next_profile(monkeypatch):
    monkeypatch.setattr(config, "EBAY_PAGE_PROFILES", ("safari184", "safari17_0"))
    monkeypatch.setattr(config, "EBAY_HUNT_PARALLEL", 2)
    monkeypatch.setattr(config, "EBAY_ADDRESS_TRIES", 4)
    profiles = []
    fake_addresses(monkeypatch, set(), profiles)
    for _ in range(3):
        with pytest.raises(fetch.EbayBlocked):
            fetch._mint("")
    assert profiles == ["safari184"] * 4 + ["safari17_0"] * 4 + ["safari184"] * 4
    profiles.clear()
    fake_addresses(monkeypatch, {"n1"}, profiles)
    assert fetch._mint("").proxy == "n1"
    assert profiles == ["safari17_0"] * 2 and fetch._profile.current() == "safari17_0"   # a hunt that won keeps its profile


def test_hunts_failing_side_by_side_move_the_profile_one_step(monkeypatch):
    monkeypatch.setattr(config, "EBAY_PAGE_PROFILES", ("safari184", "safari17_0", "chrome150"))
    fetch._profile.failed("safari184")
    fetch._profile.failed("safari184")                     # the second hunt as safari184 ended later
    assert fetch._profile.current() == "safari17_0"


def test_hunt_alternates_the_two_exits(monkeypatch):
    monkeypatch.setattr(config, "EBAY_EXIT", "datacenter:us")
    monkeypatch.setattr(config, "EBAY_FALLBACK_EXIT", "us")
    assert [fetch._hunt_exit(n) for n in range(4)] == ["datacenter:us", "us", "datacenter:us", "us"]
    monkeypatch.setattr(config, "EBAY_FALLBACK_EXIT", None)
    assert [fetch._hunt_exit(n) for n in range(3)] == ["datacenter:us"] * 3


def test_a_retired_session_leaves_its_address_by_how_it_ended(monkeypatch):
    monkeypatch.setattr(config, "EBAY_ADDRESS_STRIKES", 2)
    spent = FakeSession("spent", True)
    spent.served = 15
    fetch._retired(spent, "spent")
    assert spent.closed and fetch._addresses.take() == "spent"       # a spent session: the address is good

    late = FakeSession("late", True)
    late.served = 6
    fetch._retired(late, "refused")
    assert fetch._addresses.take() == "late"                          # refused after serving pages: the cookie ended early

    early = FakeSession("early", True)
    fetch._retired(early, "refused")
    fetch._retired(FakeSession("early", True), "refused")
    assert fetch._addresses.take() is None                            # refused right after the home page, twice: dropped


# ---- pooled page sessions ---------------------------------------------------------------

class Curl:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def pooled(monkeypatch, *curls):
    """The pool mints one fake session per Curl given."""
    monkeypatch.setattr(config, "RETRY_BACKOFF", 0)
    made = []
    queue = list(curls)

    def mint(key, hint=None):
        import identity_pool
        sess = identity_pool.Identity(exit=f"addr{len(made)}")
        sess.curl = queue.pop(0)
        sess.proxy = sess.exit
        sess.address = (sess.exit, "safari184")
        sess.served = 0
        sess.close = lambda: None
        made.append(sess)
        return sess
    monkeypatch.setattr(fetch._pages, "_mint_fn", mint)
    return made


def test_page_sends_the_safari_headers_and_counts_the_page(monkeypatch):
    curl = Curl([Answer(200, PAGE)])
    made = pooled(monkeypatch, curl)
    assert fetch._page("https://www.ebay.com/sch/i.html?_nkw=x", "search")[0] == 200
    url, kwargs = curl.calls[0]
    assert url == "https://www.ebay.com/sch/i.html?_nkw=x"
    assert kwargs["headers"] == {"referer": "https://www.ebay.com/"} and kwargs["allow_redirects"] is True
    assert made[0].served == 1 and not made[0].dead


def test_a_refused_session_is_retired_and_the_retry_rides_another(monkeypatch):
    first = Curl([Answer(403, fixture("blocked_error_page.html"), server="AkamaiGHost")])
    second = Curl([Answer(200, PAGE)])
    made = pooled(monkeypatch, first, second)
    assert fetch._page("https://www.ebay.com/itm/1", "item 1")[0] == 200
    assert made[0].dead and made[0].retired and not made[1].dead
    assert len(second.calls) == 1


def test_a_session_is_reused_until_its_pages_are_spent(monkeypatch):
    monkeypatch.setattr(config, "EBAY_SESSION_PAGES", 2)
    first = Curl([Answer(200, PAGE), Answer(200, PAGE)])
    second = Curl([Answer(200, PAGE)])
    made = pooled(monkeypatch, first, second)
    for _ in range(3):
        fetch._page("https://www.ebay.com/itm/1", "item 1")
    assert len(first.calls) == 2 and len(second.calls) == 1 and made[0].retired


def test_a_transport_failure_retires_the_session_too(monkeypatch):
    made = pooled(monkeypatch, Curl([OSError("reset")]), Curl([Answer(200, PAGE)]))
    assert fetch._page("https://www.ebay.com/itm/1", "item 1")[0] == 200
    assert made[0].dead


# ---- the calls --------------------------------------------------------------------------

def test_search_link_keeps_the_site_params_in_order():
    link = fetch.search_link({"_nkw": "mechanical keyboard", "_sacat": None, "Brand": "Corsair", "_sop": "15",
                              "_stpos": "10001", "_fcid": "1", "_pgn": 2})
    assert link == "https://www.ebay.com/sch/i.html?_nkw=mechanical+keyboard&Brand=Corsair&_sop=15&_stpos=10001&_fcid=1&_pgn=2"


def test_search_link_carries_item_specifics_encoded_twice_as_the_page_does():
    from ebay import refs
    link = fetch.search_link({"_nkw": "sterling silver necklace",
                              refs.aspect_token("Brand"): refs.aspect_token("Tiffany & Co."),
                              refs.aspect_token("Charger Included"): refs.aspect_token("Yes")})
    # the filter links of the search page (search_necklace_rail_div.html, search_keyboard.html)
    assert link == ("https://www.ebay.com/sch/i.html?_nkw=sterling+silver+necklace"
                    "&Brand=Tiffany%2520%2526%2520Co%252E&Charger%2520Included=Yes")


def test_search_params_write_item_specifics_as_the_page_links_do():
    from ebay import api
    params = api._search_params("mechanical keyboard", 1, 60, None, None, None, None, None, None, None, None, "10001",
                                aspects={"Charger Included": "Not Specified|Yes", "Brand": "Tiffany & Co."})
    # "Not Specified" is "!" in the page's links, and "|" parts the values: both encoded once
    # (search_keyboard_aspect_chosen.html: Charger%2520Included=%21%7CYes)
    assert fetch.search_link(params) == ("https://www.ebay.com/sch/i.html?_nkw=mechanical+keyboard"
                                         "&Charger%2520Included=%21%7CYes&Brand=Tiffany%2520%2526%2520Co%252E"
                                         "&_stpos=10001&_fcid=1")


def test_feedback_query_matches_the_page_links():
    assert fetch.feedback_query("onlyonedeal", 2, 25, "RELEVANCEV2", "All", "All", None) == {
        "username": "onlyonedeal", "sort": "RELEVANCEV2",
        "filter": "feedback_page:All,period:All,image_filter:false,video_filter:false,include_automated_feedback:true",
        "page_id": 2, "limit": 25}
    assert fetch.feedback_query("onlyonedeal", 1, 25, "RELEVANCEV2", "All", "TWELVE_MONTHS", "NEGATIVE")["filter"] == \
        "feedback_page:All,period:TWELVE_MONTHS,overall_rating:NEGATIVE,image_filter:false,video_filter:false,include_automated_feedback:true"
    assert fetch.feedback_query("onlyonedeal", 1, 25, "TIME", "LEFT_FOR_OTHERS", "All", None)["filter"] == "feedback_page:LEFT_FOR_OTHERS"


def test_fetch_item_tells_ended_from_never_existed(monkeypatch):
    pages = {
        "https://www.ebay.com/itm/156831672234": (200, fixture("item_156831672234.html"), "https://www.ebay.com/itm/156831672234"),
        "https://www.ebay.com/itm/158181277298": (404, fixture("item_158181277298_ended.html"), "https://www.ebay.com/itm/158181277298"),
        "https://www.ebay.com/itm/999999999999": (404, fixture("item_not_found.html"), "https://www.ebay.com/itm/999999999999"),
    }
    monkeypatch.setattr(fetch, "_page", lambda url, label, follow=True, accept=None: pages[url])
    assert fetch.fetch_item("156831672234")[1] is False
    html, is_ended = fetch.fetch_item("158181277298")
    assert is_ended is True and "Creative Labs" in html
    with pytest.raises(fetch.EbayNotFound):
        fetch.fetch_item("999999999999")


def test_fetch_item_asks_again_when_sent_to_the_product_page(monkeypatch):
    asked = []

    def page(url, label, follow=True, accept=None):
        asked.append(url)
        if "nordt" in url:
            return 404, fixture("item_158181277298_ended.html"), url
        return 200, PAGE, "https://www.ebay.com/p/7055677789"
    monkeypatch.setattr(fetch, "_page", page)
    assert fetch.fetch_item("158181277298")[1] is True
    assert asked == ["https://www.ebay.com/itm/158181277298",
                     "https://www.ebay.com/itm/158181277298?nordt=true&orig_cvip=true"]


def test_fetch_seller_follows_a_user_to_the_store_about_page(monkeypatch):
    asked = []

    def plain(url, label, follow=True):
        asked.append((url, follow))
        if "/usr/onlyonedeal" in url:
            return 301, "", "https://www.ebay.com/str/only1deal"
        return 200, fixture("seller_store_only1deal_about.html"), url
    monkeypatch.setattr(fetch, "_plain", plain)
    html, link = fetch.fetch_seller("onlyonedeal")
    assert link == "https://www.ebay.com/str/only1deal" and "Only1Deal" in html
    assert asked == [("https://www.ebay.com/usr/onlyonedeal", False), ("https://www.ebay.com/str/only1deal?_tab=about", True)]


def test_fetch_seller_user_page_store_link_and_unknown(monkeypatch):
    pages = {
        "https://www.ebay.com/usr/matteastw00d": (200, fixture("seller_user_matteastw00d.html")),
        "https://www.ebay.com/usr/zzqqxx": (200, fixture("seller_user_unknown.html")),          # HTTP 200, "not found" text
        "https://www.ebay.com/str/only1deal?_tab=about": (200, fixture("seller_store_only1deal_about.html")),
        "https://www.ebay.com/str/zzqqxx?_tab=about": (410, fixture("seller_store_unknown.html")),
    }
    monkeypatch.setattr(fetch, "_plain", lambda url, label, follow=True, accept=None: (*pages[url], url))
    assert fetch.fetch_seller("matteastw00d")[1] == "https://www.ebay.com/usr/matteastw00d"
    assert fetch.fetch_seller("store:only1deal")[1] == "https://www.ebay.com/str/only1deal"
    with pytest.raises(fetch.EbayNotFound):
        fetch.fetch_seller("zzqqxx")
    with pytest.raises(fetch.EbayNotFound):
        fetch.fetch_seller("store:zzqqxx")


def test_fetch_feedback_unknown_user_is_not_found(monkeypatch):
    monkeypatch.setattr(fetch, "_plain", lambda url, label, follow=True, accept=None: (200, fixture("feedback_unknown_user.html"), url))
    with pytest.raises(fetch.EbayNotFound):
        fetch.fetch_feedback("zzqqxx")
    monkeypatch.setattr(fetch, "_plain", lambda url, label, follow=True, accept=None: (200, fixture("feedback_past_end.html"), url))
    assert "onlyonedeal" in fetch.fetch_feedback("onlyonedeal", page=5000)       # a page past the end is a real page


def test_fetch_product_and_reviews_unknown_are_not_found(monkeypatch):
    monkeypatch.setattr(fetch, "_plain", lambda url, label, follow=True, accept=None: (404, fixture("product_unknown.html"), url))
    with pytest.raises(fetch.EbayNotFound):
        fetch.fetch_product("99999999999991")
    # an unknown product's reviews answer HTTP 200 with the home page
    monkeypatch.setattr(fetch, "_plain", lambda url, label, follow=True, accept=None: (200, fixture("product_reviews_unknown.html"), "https://www.ebay.com/"))
    with pytest.raises(fetch.EbayNotFound):
        fetch.fetch_product_reviews("99999999999991")
    known = "https://www.ebay.com/urw/Apple-iPhone-15-Pro/product-reviews/12072564491"
    asked = []

    def plain(url, label, follow=True):
        asked.append(url)
        return 200, fixture("product_reviews_12072564491.html"), known
    monkeypatch.setattr(fetch, "_plain", plain)
    fetch.fetch_product_reviews("12072564491", page=2, sort="-lastEditedDate")
    assert asked == ["https://www.ebay.com/urw/product/product-reviews/12072564491?sort=-lastEditedDate&pgn=2"]


def test_plain_falls_back_to_a_page_session_when_every_retry_is_refused(monkeypatch):
    monkeypatch.setattr(config, "RETRY_BACKOFF", 0)

    class Refusing:
        def get(self, url, **kwargs):
            return Answer(403, fixture("blocked_error_page.html"), server="AkamaiGHost")
    monkeypatch.setattr(fetch, "_primed_session", lambda: Refusing())
    monkeypatch.setattr(fetch, "_drop_session", lambda: None)
    monkeypatch.setattr(fetch, "_page", lambda url, label, follow=True, accept=None: (200, PAGE, url))
    assert fetch._plain("https://www.ebay.com/p/1", "product 1") == (200, PAGE, "https://www.ebay.com/p/1")


# ---- other countries' sites -------------------------------------------------------------
# Each site (ebay/refs.py SITES) has its own bot wall and cookies: its own addresses and
# sessions, asked through the proxy config names for its country. A link's host names its site.

DE = "https://www.ebay.de"


def test_a_site_is_asked_through_the_proxy_of_its_country(monkeypatch):
    from ebay import refs
    monkeypatch.setattr(config, "EBAY_PROXIES", {"DE": "http://u:p@de-proxy:1"}, raising=False)
    monkeypatch.setattr(config, "EBAY_EXIT", "http://u:p@us-proxy:1")
    monkeypatch.setattr(config, "EBAY_FALLBACK_EXIT", None)
    assert fetch._exit_in("http://u:p@us-proxy:1", refs.site("DE")) == "http://u:p@de-proxy:1"
    assert fetch._exit_in("http://u:p@us-proxy:1", refs.site("FR")) == "http://u:p@us-proxy:1"     # none named: the general one
    assert fetch._exit_in(None, refs.site("UK")) is None
    assert fetch._hunt_exit(0) == "http://u:p@us-proxy:1" and fetch._hunt_exit(0, refs.site("DE")) == "http://u:p@de-proxy:1"


def test_each_site_keeps_its_own_addresses(monkeypatch):
    monkeypatch.setattr(config, "EBAY_HUNT_PARALLEL", 2)
    monkeypatch.setattr(config, "EBAY_ADDRESS_TRIES", 2)
    hunted = []
    monkeypatch.setattr(fetch, "_new_address", lambda n, profile, site=fetch.US: hunted.append(site.country) or f"{site.country}{n}")
    monkeypatch.setattr(fetch, "_try_address", lambda address, site=fetch.US: FakeSession(address, True) if address in ("DE1", "de-kept") else None)
    assert fetch._mint("DE").proxy == "DE1" and hunted == ["DE", "DE"]
    fetch._books["DE"].keep("de-kept")
    assert fetch._addresses.take() is None                           # the US site knows nothing of it
    assert fetch._mint("DE").proxy == "de-kept" and hunted == ["DE", "DE"]
    spent = FakeSession("de-addr", True)
    from ebay import refs
    spent.site, spent.served = refs.site("DE"), 15
    fetch._retired(spent, "spent")
    assert fetch._addresses.take() is None and fetch._books["DE"].take() == "de-addr"


def test_a_page_of_another_site_rides_that_sites_sessions(monkeypatch):
    curl = Curl([Answer(200, PAGE, url=DE + "/itm/1")])
    keys = []
    monkeypatch.setattr(config, "RETRY_BACKOFF", 0)

    def mint(key, hint=None):
        import identity_pool
        keys.append(key)
        sess = identity_pool.Identity(exit="addr")
        sess.curl, sess.proxy, sess.address, sess.served, sess.close = curl, "addr", ("addr", "safari184"), 0, lambda: None
        return sess
    monkeypatch.setattr(fetch._pages, "_mint_fn", mint)
    assert fetch._page(DE + "/itm/1", "item 1")[0] == 200
    assert keys == ["DE"]
    url, kwargs = curl.calls[0]
    assert url == DE + "/itm/1" and kwargs["headers"] == {"referer": "https://www.ebay.de/"}


def test_a_plain_page_of_another_site_is_primed_on_that_site(monkeypatch):
    sent = []

    class Session:
        def get(self, url, **kwargs):
            sent.append(url)
            return Answer(206 if "robots" in url else 200, PAGE, url=url)
    sites = []
    monkeypatch.setattr(fetch, "_session", lambda site=fetch.US: sites.append(site.country) or Session())
    fetch._plain("https://www.ebay.co.uk/p/1", "product 1")
    fetch._plain("https://www.ebay.co.uk/p/2", "product 2")
    fetch._plain("https://www.ebay.com/p/1", "product 1")
    assert sent == ["https://www.ebay.co.uk/robots.txt", "https://www.ebay.co.uk/p/1", "https://www.ebay.co.uk/p/2",
                    "https://www.ebay.com/robots.txt", "https://www.ebay.com/p/1"]          # once per site
    assert sites == ["UK", "UK", "US"]


def test_the_calls_ask_the_countrys_site(monkeypatch):
    from ebay import api
    params = api._search_params("tastatur", 2, 60, None, None, None, None, None, None, None, None, "10115", country="DE")
    assert fetch.search_link(params, "DE") == "https://www.ebay.de/sch/i.html?_nkw=tastatur&_stpos=10115&_fcid=77&_pgn=2"
    assert api._default_zip("US") == config.EBAY_DEFAULT_ZIP and api._default_zip("UK") == "EC1A 1BB"
    asked = []

    def page(url, label, follow=True, accept=None):
        asked.append(url)
        return 200, PAGE, url
    monkeypatch.setattr(fetch, "_page", page)
    monkeypatch.setattr(fetch, "_plain", page)
    fetch.fetch_search({"_nkw": "x"}, "FR")
    fetch.fetch_item("156831672234", "UK")
    fetch.fetch_product("12072564491", "AU")
    fetch.fetch_categories("CA")
    assert asked == ["https://www.ebay.fr/sch/i.html?_nkw=x", "https://www.ebay.co.uk/itm/156831672234",
                     "https://www.ebay.com.au/p/12072564491", "https://www.ebay.ca/n/all-categories"]
    opened = []

    class Reply:
        status_code, text = 200, '{"res": {"sug": ["tastatur mechanisch"]}}'

    def open_(url, headers, label, params=None, site=fetch.US):
        opened.append((url, headers["referer"], params.get("sId") if params else None, site.country))
        return Reply()
    monkeypatch.setattr(fetch, "_open", open_)
    assert fetch.fetch_suggestions("tast", "DE") == {"res": {"sug": ["tastatur mechanisch"]}}
    assert opened == [("https://autosug.ebay.com/autosug", "https://www.ebay.de/", "77", "DE")]


def test_not_found_pages_are_told_without_their_words(monkeypatch):
    def plain(url, label, follow=True):
        if "/fdbk/" in url:
            return 200, fixture("fr_feedback_unknown_user.html" if "nobody" in url else "fr_feedback_rarewaves.html"), url
        if "/str/" in url:
            return 410, fixture("uk_seller_store_unknown.html"), url
        return 200, fixture("fr_seller_user_unknown.html" if "nobody" in url else "fr_seller_store_rarewaves_about.html"), url
    monkeypatch.setattr(fetch, "_plain", plain)
    monkeypatch.setattr(fetch, "_page", lambda url, label, follow=True, accept=None: (404, fixture("fr_item_not_found.html"), url))
    with pytest.raises(fetch.EbayNotFound):
        fetch.fetch_seller("nobody", "FR")
    with pytest.raises(fetch.EbayNotFound):
        fetch.fetch_seller("store:nostore", "UK")
    assert fetch.fetch_seller("rarewaves-europe", "FR")[1] == "https://www.ebay.fr/usr/rarewaves-europe"
    with pytest.raises(fetch.EbayNotFound):
        fetch.fetch_feedback("nobody", country="FR")
    with pytest.raises(fetch.EbayNotFound):
        fetch.fetch_item("199999999991", "FR")


def test_the_captcha_page_is_a_refusal_in_any_language():
    german = ('<html lang=de><head><title>Sicherheitsmaßnahme | eBay</title><script data-inlinepayload=\'{"loggerProps":'
              '{"serviceName":"splashui"}}\'></script></head><body>' + "x" * 300 + "</body></html>")
    with pytest.raises(fetch.EbayBlocked, match="Security Measure"):
        fetch._read(Answer(200, german), "search")


def test_an_item_page_priced_for_another_country_is_asked_again_on_another_session(monkeypatch):
    """eBay reads some exits as being elsewhere ("Kein Versand nach USA" on www.ebay.de): the item
    page says which country it priced shipping for, and one that is not the site's is not taken."""
    def ships_to(cc):
        return PAGE.replace("</body>", '<script>{"shipToLocation":{"__typename":"ViewerShipToLocation",'
                                       f'"city":null,"country":"{cc}","postalCode":"1"}}}}</script></body>')
    assert fetch.ship_to_country(ships_to("US")) == "US" and fetch.ship_to_country(PAGE) is None
    # on your own connection there is no other exit: the page is taken, the session lives on
    monkeypatch.setattr(config, "EBAY_EXIT", None)
    monkeypatch.setattr(config, "EBAY_PROXIES", {}, raising=False)
    own = pooled(monkeypatch, Curl([Answer(200, ships_to("IN"), url=DE + "/itm/1")]))
    assert fetch.ship_to_country(fetch.fetch_item("156831672233", "DE")[0]) == "IN" and not own[0].dead
    fetch._pages.reset()
    monkeypatch.setattr(config, "EBAY_PROXIES", {"DE": "http://u:p@proxy.example:1"}, raising=False)
    first, second = Curl([Answer(200, ships_to("US"), url=DE + "/itm/1")]), Curl([Answer(200, ships_to("DE"), url=DE + "/itm/1")])
    made = pooled(monkeypatch, first, second)
    html, ended = fetch.fetch_item("156831672234", "DE")
    assert fetch.ship_to_country(html) == "DE" and ended is False
    assert made[0].dead and made[0].misplaced and fetch._books["DE"].take() is None      # that address is not kept
    # every session read as elsewhere: the page is still the answer
    monkeypatch.setattr(config, "MAX_RETRIES", 2)
    pooled(monkeypatch, Curl([Answer(200, ships_to("IT"), url=DE + "/itm/1")]), Curl([Answer(200, ships_to("IT"), url=DE + "/itm/1")]))
    fetch._pages.reset()
    assert fetch.ship_to_country(fetch.fetch_item("156831672235", "DE")[0]) == "IT"
