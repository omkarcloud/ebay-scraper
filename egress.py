"""The network helpers the ebay module needs. Requests go out from your own
connection, or through the proxy config.py names; there is no exit policy
here, so every session is a plain curl_cffi session."""

ACCEPT_LANGUAGE = "en-US,en;q=0.9"
# What Chrome in each country announces: a session says the language of the
# country its eBay site is asked from.
ACCEPT_LANGUAGES = {
    "us": ACCEPT_LANGUAGE,
    "gb": "en-GB,en;q=0.9",
    "de": "de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7",
    "fr": "fr-FR,fr;q=0.9,en-US;q=0.8,en;q=0.7",
    "it": "it-IT,it;q=0.9,en-US;q=0.8,en;q=0.7",
    "es": "es-ES,es;q=0.9,en-US;q=0.8,en;q=0.7",
    "ca": "en-CA,en;q=0.9,fr-CA;q=0.8",
    "au": "en-AU,en;q=0.9",
}


def site_accept_language(site=None):
    return ACCEPT_LANGUAGE


def accept_language(proxy=None, country=None):
    return ACCEPT_LANGUAGES.get((country or "us").lower(), ACCEPT_LANGUAGE)


def gateway_country(exit=None):
    return None


def exit_country(proxy=None):
    return None


def exit_proxy(exit=None):
    return exit if exit and "://" in str(exit) else None


def accept_header(languages):
    """The Accept-Language Chrome builds from a list of languages: the first
    tag bare, then q=0.9, 0.8, ... down to 0.1 ("en-US,en;q=0.9")."""
    tags = [t.strip() for t in (languages.split(",") if isinstance(languages, str) else languages or []) if t and t.strip()]
    if not tags:
        return None
    return ",".join(t if i == 0 else f"{t};q={max(1, 10 - i) / 10:.1f}" for i, t in enumerate(tags))


def new_session(exit=None, impersonate="chrome", **kw):
    from curl_cffi import requests as curl
    sess = curl.Session(impersonate=impersonate, **kw)
    proxy = exit_proxy(exit)
    if proxy:
        sess.proxies = {"http": proxy, "https": proxy}
    return sess


def exit_session(exit=None, impersonate="chrome", **kw):
    return new_session(exit, impersonate, **kw)
