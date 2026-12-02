FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1

COPY requirements.txt .

RUN python -m pip install --no-cache-dir -r requirements.txt

RUN mkdir app
WORKDIR /app
COPY . /app

EXPOSE 8000

# No browser needed: the scraper reads eBay's pages over plain HTTP (as Safari for
# search and item pages), through EBAY_PROXY when you set one.
CMD ["python", "run.py"]
