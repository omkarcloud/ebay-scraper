"""What eBay's pages say, per language: numbers, dates and the words the
parsers tell lines apart by (ebay/parsers.py).

Each eBay site writes its pages in its own language (ebay/refs.py SITES):
www.ebay.com, .co.uk, .ca and .com.au in English, www.ebay.de in German,
.fr in French, .it in Italian, .es in Spanish. The page structure (classes,
the item page's state object) is the same on every site; the text is not.
Read from pages captured through each country's own exits on 2026-12-09.

  * numbers  "1,299.99" (English), "1.299,99" (German, Italian, Spanish),
             "1 299,99" (French). number() reads all three without being
             told the language: the pages mix them (the French item page
             prints "436 616 objets vendus" next to "(185,966)").
  * dates    month names per language; day-first and month-first forms.
  * words    WORDS[language][name] is a compiled pattern, matched against a
             whole line of a page (case ignored). English is the default: a
             language's table holds only what it writes differently.
"""
import re

_SPACES = "    "
_NUMBER_RE = re.compile(r"\d{1,3}(?:[" + _SPACES + r"]\d{3})+(?:[.,]\d+)?|\d[\d.,]*\d|\d")
_SCALES = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}


def _plain(text):
    """One written number -> its float. A lone separator followed by exactly
    three digits groups thousands ("3.300", "24,000"); the last of two kinds
    is the decimal mark ("1.299,99", "1,299.99"); spaces group thousands."""
    for space in _SPACES:
        text = text.replace(space, "")
    dots, commas = text.count("."), text.count(",")
    if dots and commas:
        decimal = "." if text.rfind(".") > text.rfind(",") else ","
        text = text.replace("," if decimal == "." else ".", "").replace(decimal, ".")
    elif dots or commas:
        mark = "." if dots else ","
        head, _, tail = text.rpartition(mark)
        if text.count(mark) > 1 or (len(tail) == 3 and head.lstrip("0")):
            text = text.replace(mark, "")
        else:
            text = head + "." + tail
    try:
        return float(text)
    except ValueError:
        return None


def number(text):
    """The first number in a text, in any of the three notations -> int when
    whole, else float; None without one. A number passes through."""
    if text is None or isinstance(text, bool):
        return None
    if isinstance(text, (int, float)):
        value = float(text)
    else:
        match = _NUMBER_RE.search(str(text))
        value = _plain(match.group(0)) if match else None
    if value is None:
        return None
    return int(value) if value == int(value) else value


_SCALED_RE = re.compile(r"(\d{1,3}(?:[" + _SPACES + r"]\d{3})+(?:[.,]\d+)?|\d[\d.,]*\d|\d)\s*(?:([kKmMbB])(?![A-Za-z])|(Tsd|Mio|mila|mil)\b)?")


def count(text):
    """A count as the pages round it -> int: "45.4K" / "45,4K" -> 45400,
    "1,7 Tsd." -> 1700, "11+ sold" -> 11, "436 616" -> 436616."""
    if text is None or isinstance(text, bool):
        return None
    if isinstance(text, (int, float)):
        return int(text)
    match = _SCALED_RE.search(str(text))
    if not match:
        return None
    letter, word = match.group(2), (match.group(3) or "").lower()
    written = match.group(1)
    if letter or word:
        # a rounded count has one decimal at most: its separator is the decimal mark ("1.7K", "1,7K")
        for space in _SPACES:
            written = written.replace(space, "")
        value = float(written.replace(",", ".")) if written.count(".") + written.count(",") <= 1 else _plain(written)
    else:
        value = _plain(written)
    if value is None:
        return None
    scale = _SCALES.get((letter or "").lower()) or {"tsd": 1_000, "mil": 1_000, "mila": 1_000, "mio": 1_000_000}.get(word, 1)
    return int(round(value * scale))


# ---- dates ---------------------------------------------------------------------------------------

# The start of a month's name -> its number, every language of SITES (a name is matched by its
# first three letters, accents dropped: "déc." / "dic" / "Dez" / "December").
_MONTHS = {
    "jan": 1, "gen": 1, "ene": 1,
    "feb": 2, "fev": 2,
    "mar": 3, "mae": 3, "mrz": 3,
    "apr": 4, "avr": 4, "abr": 4,
    "may": 5, "mai": 5, "mag": 5,
    "jun": 6, "jui": 6, "giu": 6,
    "jul": 7, "lug": 7,
    "aug": 8, "aou": 8, "ago": 8,
    "sep": 9, "set": 9,
    "oct": 10, "okt": 10, "ott": 10,
    "nov": 11,
    "dec": 12, "dez": 12, "dic": 12,
}
_ACCENTS = str.maketrans("éèêëàâäôöûüùîïç", "eeeeaaaoouuuiic")


def month(name):
    """A month's name or abbreviation in any language of SITES -> 1..12, else None.
    French "juin" / "juil." share their first three letters: told apart by the fourth."""
    key = (name or "").strip(". ").lower().translate(_ACCENTS)
    if key.startswith("juil"):
        return 7
    if key.startswith("juin"):
        return 6
    return _MONTHS.get(key[:3])


_YEAR = r"(\d{4}|\d{2})"
_NAME = r"([^\W\d_]{3,12})\.?"
_DATE_FORMS = (
    (re.compile(rf"\b(\d{{1,2}})\.?[\s-]+{_NAME},?[\s-]+{_YEAR}\b"), ("d", "m", "y")),      # 04 Mar, 2004 / 4. Mär. 2004 / 03-mars-04
    (re.compile(rf"\b{_NAME}[\s-]+(\d{{1,2}}),?[\s-]+{_YEAR}\b"), ("m", "d", "y")),          # Mar 04, 2004 / Mar-03-04
    (re.compile(rf"\b(\d{{1,2}}) de {_NAME} de {_YEAR}\b"), ("d", "m", "y")),                # 4 de marzo de 2004
)
_NUMERIC_DATE_RE = re.compile(rf"\b(\d{{1,2}})\.(\d{{1,2}})\.{_YEAR}\b")                      # 27.09.00 (German)


def _year(text):
    year = int(text)
    if len(text) == 2:
        year += 2000 if year < 95 else 1900      # eBay opened in 1995
    return year


def date(text):
    """A full date as a page writes it, day first or month first, the month
    by name in any language of SITES -> "YYYY-MM-DD"; anything else -> None."""
    text = " ".join((text or "").split())
    match = re.search(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)", text)
    if match:
        return match.group(0)
    for pattern, order in _DATE_FORMS:
        for match in pattern.finditer(text):
            parts = dict(zip(order, match.groups()))
            number_of_month = month(parts["m"])
            if number_of_month and 1 <= int(parts["d"]) <= 31:
                return f"{_year(parts['y']):04d}-{number_of_month:02d}-{int(parts['d']):02d}"
    match = _NUMERIC_DATE_RE.search(text)
    if match and 1 <= int(match.group(1)) <= 31 and 1 <= int(match.group(2)) <= 12:
        return f"{_year(match.group(3)):04d}-{int(match.group(2)):02d}-{int(match.group(1)):02d}"
    return None


def month_year(text):
    """"Mar 2004" / "mars 2004" / "Mär 2004" -> "2004-03"; anything else -> None."""
    match = re.search(rf"{_NAME}\s+(\d{{4}})\b", text or "")
    number_of_month = month(match.group(1)) if match else None
    return f"{match.group(2)}-{number_of_month:02d}" if number_of_month else None


# ---- words ---------------------------------------------------------------------------------------

_N = r"(\d[\d.,   ]*)"       # a count inside a line

_ENGLISH = {
    # search cards: one pattern per kind of line
    "buy_now": r"buy it now",
    "best_offer": r"or best offer",
    "bids": rf"{_N} bids?",
    "located": r"located in (.+)|(?-i:from) ((?-i:[A-Z]).+)",
    "free_returns": r"free returns",
    "sold": rf"{_N}\+? sold",
    "watchers": rf"{_N}\+? watchers?",
    "listed": r"listed (.+) ago",
    "delivery": r".*\b(?:delivery|shipping|postage|p&p)\b.*",
    "free": r"free\b.*",
    "coupon_price": r".+ with coupon",
    "promotion": r".*(?:coupon|\bsave\b|% off|multi-buy).*",
    "scarce": r"last one|almost gone|benefits charity|only .+",
    "not_results": r".*(?:fewer words|no exact matches).*",
    "each": r".*(?:/ea|\beach)",
    # the seller line of a card and of an item page: "99.6% positive (45.4K)"
    "positive": r"positive",
    # item pages
    "location_label": r"located in",
    "estimate": r"(?:get it|estimated|est\. delivery|delivered|arrives)\b.*",
    "to_place": r"\bto\s+([A-Z0-9][A-Z0-9 \-]{2,9})$",
    "links": r"see details|see map|learn more|read more|view all revisions|see all condition definitions",
    "no_returns": r".*(?:does not accept|no returns|not accepted).*",
    "items_sold": rf"{_N}\s?([KMB])?\s+items? sold",
    "joined": r"joined\s+(.+)",
    "updated": r"last updated on\s+(.+?)(?:\s+view all revisions)?",
    "watching": rf"{_N}\s?([KM])?\s+watchers?",
    "this_item": r"this item\b.*",
    "top_rated": r".*top[- ]rated.*",
    "offer": r".*(?:make offer|best offer).*",
    "by": r"by ",
    # feedback profiles, seller pages, product pages
    "positive_percent": r"positive feedback \(last 12 months\):\s*([\d.,]+)\s?%",
    "member_since": r"member since:?\s*(.+)",
    "member_in": r"\s+in\s+",
    "feedback_total": rf"{_N}\s+feedback\b",
    "revised": rf"revised feedback:\s*{_N}",
    "automated": rf"automated feedback:\s*{_N}",
    "automated_row": r"ebay automated feedback",
    "verified_row": r"verified purchase",
    "roles": {"buyer": "buyer", "seller": "seller"},
    "item_number": r"\(#\s*(\d{9,14})\s*\)",
    "all_listings": r"all listings for this product",
    "full_description": r"see full description.*",
    "all_categories": r"all categories",
    "info": {"seller": "seller", "location": "location", "member since": "member_since"},
    "stats": {"feedback": r"positive feedback", "sold": r"items? sold", "followers": r"followers?"},
    "review_attributes": {"verified purchase": "verified", "condition": "condition", "sold by": "sold_by"},
    "yes": r"yes",
    "ratings_count": rf"{_N}\s+product ratings?",
    "reviews_count": rf"{_N}\s+reviews?\b",
    "stars": r"([\d.,]+)\s+out of 5 stars",
}

_GERMAN = {
    "buy_now": r"sofort-kaufen",
    "best_offer": r"oder preisvorschlag",
    "bids": rf"{_N} gebote?",
    "located": r"aus ((?-i:[A-ZÄÖÜ]).+)",
    "free_returns": r"kostenlose[rn]? (?:rückversand|rücksendung|rückgabe)",
    "sold": rf"{_N}\+? verkauft",
    "watchers": rf"{_N}\+? beobachter",
    "listed": r"eingestellt vor (.+)",
    "delivery": r"(?!.*abholstation).*(?:lieferung|versand)\b.*",
    "free": r".*\b(?:gratis|kostenlos\w*)\b.*",
    "coupon_price": r".+ mit gutschein",
    "promotion": r".*(?:gutschein|sparen|rabatt).*",
    "scarce": r"letzter artikel|fast ausverkauft|nur noch .+",
    "not_results": r".*(?:weniger suchbegriffe|keine genauen treffer).*",
    "each": r".*/einheit",
    "positive": r"positiv\w*",
    "location_label": r"standort",
    "estimate": r"(?:lieferung|zustellung|voraussichtlich|erhalten sie)\b.*",
    "to_place": r"\bnach\s+(\d{4,6})\b",
    "links": r"informationen zum widerrufsrecht|karte anzeigen|weitere details|details ansehen|mehr erfahren|mehr zum thema|alle änderungen (?:anzeigen|ansehen)|alle zustandsdefinitionen (?:aufrufen|ansehen)",
    "no_returns": r".*(?:keine rücknahme|nicht akzeptiert|keine rückgabe|nimmt diesen artikel nicht zurück).*",
    "items_sold": rf"{_N}\s?(Mio|Tsd)?\.?\s+artikel verkauft",
    "joined": r"mitglied seit\s+(.+)",
    "updated": r"zuletzt geändert am\s+(.+?)(?:\s+mesz|\s+mez|\s+alle änderungen.*)?",
    "watching": rf"{_N}\s?(Tsd|Mio)?\.?\s+beobachter",
    "this_item": r"dieser artikel\b.*",
    "top_rated": r".*(?:top-bewertung|top-service|verkäufer mit top).*",
    "offer": r".*preisvorschlag.*",
    "by": r"von ",
    "positive_percent": r"positive bewertungen \(letzte 12 monate\):\s*([\d.,]+)\s?%",
    "member_since": r"mitglied seit:?\s*(.+)",
    "member_in": r"\s+in\s+",
    "feedback_total": rf"{_N}\s+bewertung(?:en)?\b",
    "revised": rf"geänderte bewertung(?:en)?:\s*{_N}",
    "automated": rf"automatische bewertung(?:en)?:\s*{_N}",
    "automated_row": r"automatische bewertung von ebay",
    "verified_row": r"bestätigter kauf",
    "roles": {"käufer": "buyer", "verkäufer": "seller"},
    "item_number": r"\(nr\.\s*(\d{9,14})\s*\)",
    "all_listings": r"alle angebote für dieses produkt",
    "full_description": r"vollständige beschreibung.*",
    "all_categories": r"alle kategorien",
    "info": {"verkäufer": "seller", "standort": "location", "mitglied seit": "member_since"},
    "stats": {"feedback": r"positive bewertungen", "sold": r"artikel verkauft", "followers": r"follower"},
    "review_attributes": {"bestätigter kauf": "verified", "artikelzustand": "condition", "zustand": "condition",
                          "verkauft von": "sold_by"},
    "yes": r"ja",
    "ratings_count": rf"{_N}\s+produktbewertung(?:en)?",
    "reviews_count": rf"{_N}\s+rezension(?:en)?\b",
    "stars": r"([\d.,]+)\s+von 5 sternen",
}

_FRENCH = {
    "buy_now": r"achat immédiat",
    "best_offer": r"ou (?:faire une offre|offre directe)",
    "bids": rf"{_N} enchères?",
    "located": r"(?:de |du |des |d')((?-i:[A-ZÀ-Ý]).+)",
    "free_returns": r"retours? gratuits?",
    "sold": rf"(?:\+ de )?{_N}\+? vendus?",
    "watchers": rf"suivi par (?:\+ de )?{_N} personnes?",
    "listed": r"mis en vente il y a (.+)",
    "delivery": r"(?!.*point de retrait).*\blivraison\b.*",
    "free": r".*\bgratuite?s?\b.*",
    "coupon_price": r".+ avec bon de réduction",
    "promotion": r".*(?:bon de réduction|économisez|selon la quantité).*",
    "scarce": r"c'est le dernier|presque épuisé|plus que .+",
    "not_results": r".*(?:moins de mots|aucun résultat exact|aucune correspondance exacte).*",
    "each": r".*/unité",
    "positive": r"(?:d'évaluations )?positives?",
    "location_label": r"lieu où se trouve l'objet",
    "estimate": r"(?:recevoir|livraison prévue|livraison estimée|livré)\b.*",
    "to_place": r"\bà\s+([A-Z0-9][A-Z0-9 \-]{2,9})$",
    "links": r"afficher les détails|en savoir plus|lire la suite|afficher toutes les (?:révisions|définitions des états)",
    "no_returns": r".*(?:retours non acceptés|n'accepte pas les retours|pas de retours?).*",
    "items_sold": rf"{_N}\s?([KM])?\s+objets? vendus?",
    "joined": r"membre depuis\s+(.+)",
    "updated": r"dernière mise à jour le\s+(.+?)(?:\s+paris|\s+afficher toutes.*)?",
    "watching": rf"{_N}\s?([KM])?\s+(?:personnes? suiv|suiveurs?)",
    "this_item": r"cet objet\b.*",
    "top_rated": r".*(?:service premium|vendeur top fiabilité|top fiabilité).*",
    "offer": r".*(?:faire une offre|offre directe).*",
    "by": r"par ",
    "positive_percent": r"évaluations positives \(12 derniers mois\)\s*:\s*([\d.,]+)\s?%",
    "member_since": r"membre depuis\s*:?\s*(.+)",
    "member_in": r"\s+(?:en|au|aux|à)\s+",
    "feedback_total": rf"{_N}\s+évaluations?\b",
    "revised": rf"évaluations? modifiées?\s*:\s*{_N}",
    "automated": rf"évaluations? automatiques?\s*:\s*{_N}",
    "automated_row": r"évaluation automatique d'ebay",
    "verified_row": r"achat vérifié",
    "roles": {"acheteur": "buyer", "vendeur": "seller"},
    "item_number": r"\(n°\s*(\d{9,14})\s*\)",
    "all_listings": r"toutes les annonces pour ce produit",
    "full_description": r"afficher la description complète.*",
    "all_categories": r"toutes les catégories",
    "info": {"vendeur": "seller", "lieu": "location", "membre depuis": "member_since"},
    "stats": {"feedback": r"évaluations positives", "sold": r"objets? vendus?", "followers": r"abonnés?|suiveurs?"},
    "review_attributes": {"achat vérifié": "verified", "état": "condition", "vendu par": "sold_by"},
    "yes": r"oui",
    "ratings_count": rf"{_N}\s+notes? du produit",
    "reviews_count": rf"{_N}\s+avis\b",
    "stars": r"([\d.,]+)\s+étoiles? sur 5",
}

_ITALIAN = {
    "buy_now": r"compralo subito",
    "best_offer": r"o proposta d'acquisto",
    "bids": rf"{_N} offert[ae]",
    "located": r"(?:da |dal |dalla |dagli |dai |dalle |dall')((?-i:[A-ZÀ-Ý]).+)",
    "free_returns": r"res[oi] gratuit[oi]|restituzion[ei] gratuit[ae]",
    "sold": rf"(?:più di )?{_N}\+? vendut[oi]",
    "watchers": rf"osservato da (?:più di )?{_N} utent[ei]|{_N}\+? osservatori",
    "listed": r"messo in vendita (.+) fa",
    "delivery": r".*\b(?:spedizione|consegna)\b.*",
    "free": r".*\b(?:gratis|gratuit[aoie])\b.*",
    "coupon_price": r".+ con (?:il )?(?:coupon|buono sconto)",
    "promotion": r".*(?:coupon|buono sconto|risparmia|sconto).*",
    "scarce": r"ultimo disponibile|quasi esaurito|solo .+",
    "not_results": r".*(?:meno parole|nessuna corrispondenza esatta).*",
    "each": r".*/unità",
    "positive": r"(?:di feedback )?positiv[io]",
    "location_label": r"oggetto che si trova a|luogo in cui si trova l'oggetto",
    "estimate": r"(?:ricevi|consegna prevista|consegna stimata|consegnato)\b.*",
    "to_place": r"\ba\s+([A-Z0-9][A-Z0-9 \-]{2,9})$",
    "links": r"vedi i dettagli|vedi dettagli|ulteriori informazioni|leggi tutto|vedi tutte le (?:revisioni|definizioni delle condizioni)",
    "no_returns": r".*(?:non accetta|restituzion[ei] non accettat[ae]|nessuna restituzione).*",
    "items_sold": rf"{_N}\s?([KM])?\s+oggetti venduti",
    "joined": r"(?:utente|iscritto) dal\s+(.+)",
    "updated": r"ultimo aggiornamento:?\s+(.+?)(?:\s+cest|\s+cet|\s+vedi tutte.*)?",
    "watching": rf"{_N}\s?([KM])?\s+(?:osservatori|utenti)",
    "this_item": r"questo oggetto\b.*",
    "top_rated": r".*(?:servizio premium|affidabilità top|venditore affidabilità).*",
    "offer": r".*proposta d'acquisto.*",
    "by": r"di ",
    "positive_percent": r"feedback positivi \(ultimi 12 mesi\):\s*([\d.,]+)\s?%",
    "member_since": r"(?:utente|membro|iscritto) dal:?\s*(.+)",
    "member_in": r"\s+in\s+",
    "feedback_total": rf"{_N}\s+feedback\b",
    "revised": rf"feedback modificati:\s*{_N}",
    "automated": rf"feedback automatic[io]:\s*{_N}",
    "automated_row": r"feedback automatico di ebay",
    "verified_row": r"acquisto verificato",
    "roles": {"acquirente": "buyer", "venditore": "seller"},
    "item_number": r"\(n°\s*(\d{9,14})\s*\)",
    "all_listings": r"tutte le inserzioni per questo prodotto",
    "full_description": r"vedi la descrizione completa.*",
    "all_categories": r"tutte le categorie",
    "info": {"venditore": "seller", "luogo": "location", "utente dal": "member_since", "membro dal": "member_since"},
    "stats": {"feedback": r"feedback positivi", "sold": r"oggetti venduti", "followers": r"follower|seguaci"},
    "review_attributes": {"acquisto verificato": "verified", "condizioni": "condition", "venduto da": "sold_by"},
    "yes": r"sì|si",
    "ratings_count": rf"{_N}\s+valutazion[ei] del prodotto",
    "reviews_count": rf"{_N}\s+recension[ei]\b",
    "stars": r"([\d.,]+)\s+stelle su 5",
}

_SPANISH = {
    "buy_now": r"¡?cómpralo ya!?",
    "best_offer": r"o mejor oferta",
    "bids": rf"{_N} pujas?",
    "located": r"(?:de|desde) ((?-i:[A-ZÀ-Ý]).+)",
    "free_returns": r"devoluci(?:ón|ones) grat(?:is|uitas?)",
    "sold": rf"(?:más de )?{_N}\+? vendidos?",
    "watchers": rf"(?:más de )?{_N}\+? (?:seguidores|en seguimiento)|(?:lo siguen|seguido por) (?:más de )?{_N} (?:usuarios|personas)",
    "listed": r"publicado hace (.+)",
    "delivery": r".*\b(?:envío|entrega)\b.*",
    "free": r".*\b(?:gratis|gratuit[ao]s?)\b.*",
    "coupon_price": r".+ con (?:el )?cupón",
    "promotion": r".*(?:cupón|ahorra|descuento).*",
    "scarce": r"último|último disponible|casi no quedan|casi agotado|¡?solo .+",
    "not_results": r".*(?:menos palabras|ninguna coincidencia exacta).*",
    "each": r".*/unidad",
    "positive": r"(?:de votos )?positiv[oa](?:\(s\)|s)?",
    "location_label": r"ubicado en",
    "estimate": r"(?:recíbelo|entrega prevista|entrega estimada|entregado)\b.*",
    "to_place": r"\ba\s+([A-Z0-9][A-Z0-9 \-]{2,9})$",
    "links": r"ver detalles|más información|leer más|ver todas las (?:revisiones|definiciones de estado)",
    "no_returns": r".*(?:no se aceptan devoluciones|no acepta devoluciones|sin devoluciones).*",
    "items_sold": rf"{_N}\s?([KM]|mil)?\s+artículos vendidos",
    "joined": r"(?:miembro|registrado) desde\s+(.+)",
    "updated": r"última actualización el\s+(.+?)(?:\s+h\.?esp|\s+ver todas.*)?",
    "watching": rf"{_N}\s?([KM]|mil)?\s+(?:seguidores|usuarios)",
    "this_item": r"este artículo\b.*",
    "top_rated": r".*(?:servicio premium|excelente reputación|vendedor excelente).*",
    "offer": r".*(?:mejor oferta|hacer oferta).*",
    "by": r"de ",
    "positive_percent": r"votos positivos \(últimos 12 meses\):\s*([\d.,]+)\s?%",
    "member_since": r"(?:miembro|registrado) desde:?\s*(.+)",
    "member_in": r"\s+en\s+",
    "feedback_total": rf"{_N}\s+votos\b",
    "revised": rf"votos modificados:\s*{_N}",
    "automated": rf"votos automáticos:\s*{_N}",
    "automated_row": r"voto automático de ebay",
    "verified_row": r"compra verificada",
    "roles": {"comprador": "buyer", "vendedor": "seller"},
    "item_number": r"\(n\.?º\s*(\d{9,14})\s*\)",
    "all_listings": r"todos los anuncios de este producto",
    "full_description": r"ver la descripción completa.*",
    "all_categories": r"todas las categorías",
    "info": {"vendedor": "seller", "ubicación": "location", "miembro desde": "member_since"},
    "stats": {"feedback": r"votos positivos", "sold": r"artículos vendidos", "followers": r"seguidores?"},
    "review_attributes": {"compra verificada": "verified", "estado": "condition", "vendido por": "sold_by"},
    "yes": r"sí|si",
    "ratings_count": rf"{_N}\s+valoraciones del producto",
    "reviews_count": rf"{_N}\s+opiniones\b",
    "stars": r"([\d.,]+)\s+de 5 estrellas",
}


class Words:
    """The compiled table of one language. `words.match("sold", line)` is a
    whole-line match, `words.search(...)` one anywhere in the text; a name
    the language does not write differently falls back to English."""

    def __init__(self, table):
        self._table = {**_ENGLISH, **table}
        self._compiled = {}

    def pattern(self, name):
        found = self._compiled.get(name)
        if found is None:
            found = self._compiled[name] = re.compile(self._table[name], re.I)
        return found

    def match(self, name, text):
        return self.pattern(name).fullmatch((text or "").strip())

    def search(self, name, text):
        return self.pattern(name).search(text or "")

    def table(self, name):
        """A {label: key} table of the language (the labels lower-cased)."""
        return self._table[name]


WORDS = {"en": Words({}), "de": Words(_GERMAN), "fr": Words(_FRENCH), "it": Words(_ITALIAN), "es": Words(_SPANISH)}


def words(language):
    return WORDS[language]
