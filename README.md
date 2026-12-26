# 🚀 eBay Scraper

eBay Scraper is a **free and open-source** scraper that gets you **unlimited** detailed eBay data for free.

## ✨ What Can I Get?

- 🛒 **Full details of 2B+ live listings** — price, condition, stock, sold count, watchers, variations, item specifics, shipping, returns & seller
- 🔍 **Search with 10 filters and 6 sort orders** — category, brand and other item specifics, condition, price, auctions or Buy It Now, free shipping, any US ZIP
- 🏪 **All of a seller's feedback, even 86K+ of it** — rating, comment, item, buyer & reply, plus the seller's profile, listings, items sold and followers
- ⭐ **Catalog products across 1,406 categories** — specs, ratings, review highlights, the cheapest listings & every review with helpful votes

## 🛒 Example: A Full eBay Listing

```json
{
  "item_id": "144299527116",
  "title": "Real 925 Sterling Silver Diamond Cut Popcorn Chain Necklace Made in Italy",
  "link": "https://www.ebay.com/itm/144299527116",
  "status": "active",
  "price": { "amount": 11.89, "max_amount": 59.49, "currency": "USD" },
  "condition": "New with packaging",
  "availability": "More than 10 available",
  "sold_count": 11098,
  "watchers": 4408,
  "brand": "Rishi Alexander",
  "item_specifics": [
    { "name": "Base Metal", "value": "Sterling Silver" },
    { "name": "Chain Type", "value": "Popcorn" }
  ],
  "variations": {
    "options": [
      { "name": "Width", "values": ["1mm", "1.5mm", "2mm", "2.5mm"] },
      { "name": "Length", "values": ["16\" inches", "18\" inches", "20\" inches", "24\" inches"] }
    ]
  },
  "shipping": { "summary": "Free USPS First Class®", "is_free": true, "item_location": "Marietta, Georgia, United States" },
  "returns": { "summary": "30 days returns. Seller pays for return shipping", "days": 30 },
  "seller": { "username": "rishialexanderonline", "name": "Rishi Alexander", "feedback_percent": 99.8, "feedback_score": 130644, "items_sold": 535000 },
  "seller_feedback": { "total_count": 156716, "this_item_count": 4281 }
}
```

*Trimmed for readability.*

## 🚀 Unlimited Free eBay Data — Get It in 60 Seconds

1️⃣ Clone and install:
```bash
git clone https://github.com/omkarcloud/ebay-scraper
cd ebay-scraper
python -m pip install -r requirements.txt
```

2️⃣ Start the API:
```bash
python run.py
```

eBay sits behind Akamai, which lets only some addresses see its search and item pages, and it prices every page in the visitor's own country. Every request is plain HTTP, no browser.

**So use a rotating US residential proxy: each new session then gets a fresh US address, and the scraper keeps the ones eBay lets in.** Set it like this: `EBAY_PROXY=http://user:pass@host:port python run.py`.

For another country's eBay site (`country=UK`, `DE`, ...), set a proxy of that country too, so shipping is priced for a buyer there: `EBAY_PROXY_UK=http://user:pass@host:port` (also `_DE`, `_FR`, `_IT`, `_ES`, `_CA`, `_AU`).

The first search or item call can take up to a minute while the scraper finds an address eBay lets in. Got a `502`? eBay refused every address it tried: call again.

3️⃣ Get your first data:
```bash
curl "http://localhost:8000/items/details?item=144299527116"
```

```json
{
  "item_id": "144299527116",
  "title": "Real 925 Sterling Silver Diamond Cut Popcorn Chain Necklace Made in Italy",
  "subtitle": "Brand Name✔ Genuine Silver Jewelry✔ Stamped 925 Italy✔",
  "link": "https://www.ebay.com/itm/144299527116",
  "status": "active",
  "price": { "amount": 11.89, "max_amount": 59.49, "currency": "USD" },
  "condition": "New with packaging",
  "availability": "More than 10 available",
  "sold_count": 11098,
  "watchers": 4408,
  "brand": "Rishi Alexander",
  "shipping": {
    "summary": "Free 2-4 day delivery",
    "is_free": true,
    "delivery": "Get it between Fri, Dec 4 and Mon, Dec 7 to 10001",
    "item_location": "Marietta, Georgia, United States"
  },
  "returns": { "summary": "30 days returns. Seller pays for return shipping", "days": 30 },
  "seller": { "username": "rishialexanderonline", "name": "Rishi Alexander", "feedback_percent": 99.8, "items_sold": 535000 }
}
```

All 9 endpoints are now live at `http://localhost:8000`.

## 📚 Endpoints

9 endpoints cover everything you need.

| Endpoint | Path | Returns |
|---|---|---|
| Item Details | `/items/details` | A full listing: price, stock, sold count, watchers, variations and seller |
| Item Suggestions | `/items/suggestions` | The searches eBay suggests while a buyer types |
| Search Items | `/items/search` | Listings with 10 filters, 6 sort orders, up to 240 per page |
| Product Details / Reviews | `/products/details`, `/products/reviews` | Catalog products: specs, ratings, cheapest listings and every review |
| Seller Details | `/sellers/details` | Store name, location, positive feedback, items sold and followers |
| Seller Items | `/sellers/items` | Every listing of a seller, with the same filters as search |
| Seller Reviews | `/sellers/reviews` | Every feedback with comment, item, reply and 12-month totals |
| Categories | `/categories/list` | All 1,406 eBay categories with the IDs search takes |

Every endpoint takes `country`: `US` (default), `UK`, `DE`, `FR`, `IT`, `ES`, `CA` or `AU`. You get that eBay site's listings, with its prices, currency, shipping and links.

## 🔍 Exploring Parameters

The same API is hosted on Omkar Cloud, and its playground is the easiest place to try parameters and see raw responses. Once a request looks right, run it locally for **unlimited free** data.

1. [Try the endpoints in the playground](https://www.omkar.cloud/tools/ebay-scraper/playground?utm_source=github&utm_medium=readme&utm_campaign=ebay-scraper&utm_content=exploring-parameters). Every parameter is pre-filled, so you see real data in one click. No sign-up needed.
2. [Sign up free](https://www.omkar.cloud/auth/sign-up?redirect=/tools/ebay-scraper/playground&utm_source=github&utm_medium=readme&utm_campaign=ebay-scraper&utm_content=exploring-parameters-sign-up) for 1,000 calls every month, no credit card.
3. Open the **Code** tab, copy the code, replace `https://ebay-scraper.omkar.cloud` with `http://localhost:8000` and drop the `API-Key` header. It now runs against your local API.

```python
import requests

# copied from the playground, host swapped for the local API
response = requests.get(
    "http://localhost:8000/items/details",
    params={"item": "144299527116"},
)
print(response.json())
```

## 💬 Have Questions? We Have Answers.

You're a developer — we know how hard completing a project can be. So we offer full support: just message us and we'll reply ✅ with a solution within 1 working day.

[![Message Us on WhatsApp about eBay Scraper](https://raw.githubusercontent.com/omkarcloud/assets/master/images/whatsapp-us.png)](https://www.omkar.cloud/l/ebay-scraper-github-whatsapp)

[![Ask Us by Email about eBay Scraper](https://raw.githubusercontent.com/omkarcloud/assets/master/images/ask-on-email.png)](mailto:happy.to.help@omkar.cloud?subject=Help%20with%20eBay%20Scraper%20API&body=I%20need%20help%20using%20the%20eBay%20Scraper%20API.)

## ⚡ Popular Scrapers by Omkar Cloud

- [**Google Maps Scraper (3,100+ GitHub Stars)**](https://github.com/omkarcloud/google-maps-scraper) — type "dentists in New York", get every business as a ready-to-call lead list: phones, emails, websites & reviews. Up to 100K free leads/month.
- [**G2 Scraper**](https://www.omkar.cloud/tools/g2-scraper) — G2 product details, ratings & AI-found contacts
- [**Website Email Contact Scraper**](https://www.omkar.cloud/tools/website-email-contact-scraper) — emails, phones & socials from any website
- [**AliExpress Scraper**](https://www.omkar.cloud/tools/aliexpress-scraper-api) — live product details, SKU variants, stock & shipping
- [**Booking Scraper**](https://www.omkar.cloud/tools/booking-scraper) — Booking.com hotels: prices, ratings, rooms & amenities
- [**Etsy Scraper**](https://www.omkar.cloud/tools/etsy-scraper) — Etsy products: prices, discounts, shops & variations

## ⭐ Love It? [Star It ⭐!](https://github.com/omkarcloud/ebay-scraper)

Star the repo ⭐ and become my star hero!

It's just 1 click, but it means the world to me.

[![Star us on GitHub](https://raw.githubusercontent.com/omkarcloud/google-maps-scraper/master/screenshots/star-us.png)](https://github.com/omkarcloud/ebay-scraper)
