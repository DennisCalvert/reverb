"""Read-only Reverb listing search. No sign-in is needed; a token is optional."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Mapping, Optional
from urllib.parse import urlencode, urlparse

from .config import Search

API_HOST = 'api.reverb.com'
SEARCH_URL = 'https://%s/api/listings/all' % API_HOST
PER_PAGE = 50  # Reverb returns at most 50 whatever is asked for.
MAX_PAGES = 5
ATTEMPTS = 3
MAX_WAIT_SECONDS = 60
TIMEOUT_SECONDS = 20

Fetch = Callable[[str], Mapping[str, Any]]


class ReverbError(RuntimeError):
    pass


def search_url(search: Search) -> str:
    params: dict[str, Any] = {
        'query': search.query,
        'price_max': '%.2f' % (search.max_cents / 100),
        'sort': 'published_at|desc',
        'per_page': PER_PAGE,
    }
    if search.min_cents is not None:
        params['price_min'] = '%.2f' % (search.min_cents / 100)
    if search.product_type:
        params['product_type'] = search.product_type
    if search.item_region:
        params['item_region'] = search.item_region
    return SEARCH_URL + '?' + urlencode(params)


def _wait_seconds(headers: Any, attempt: int) -> float:
    for name in ('Retry-After', 'x-ratelimit-reset'):
        value = headers.get(name) if headers else None
        if value and str(value).isdigit():
            return min(int(value) + 1, MAX_WAIT_SECONDS)
    return 2.0 ** attempt


def make_fetch(token: Optional[str] = None, sleep: Callable[[float], None] = time.sleep) -> Fetch:
    headers = {
        'Accept': 'application/hal+json',
        'Content-Type': 'application/hal+json',
        'Accept-Version': '3.0',
        'X-Display-Currency': 'USD',
        'User-Agent': 'reverb-deal-search/1.0',
    }
    if token:
        headers['Authorization'] = 'Bearer ' + token

    def fetch(url: str) -> Mapping[str, Any]:
        parsed = urlparse(url)
        if parsed.scheme != 'https' or parsed.netloc != API_HOST:
            raise ReverbError('refusing to follow a link away from %s' % API_HOST)
        problem = ''
        for attempt in range(1, ATTEMPTS + 1):
            wait = 2.0 ** attempt
            try:
                with urllib.request.urlopen(
                    urllib.request.Request(url, headers=headers), timeout=TIMEOUT_SECONDS,
                ) as response:
                    return json.load(response)
            except urllib.error.HTTPError as exc:
                problem = 'HTTP %s' % exc.code
                if exc.code != 429 and exc.code < 500:
                    break
                wait = _wait_seconds(exc.headers, attempt)
            except (OSError, ValueError) as exc:
                problem = type(exc).__name__
            if attempt < ATTEMPTS:
                sleep(wait)
        raise ReverbError('Reverb request failed: %s' % problem)

    return fetch


def find_listings(search: Search, fetch: Fetch) -> tuple[list[Mapping[str, Any]], bool]:
    """Newest listings first, and whether every result page was read."""
    listings: dict[Any, Mapping[str, Any]] = {}
    url: Optional[str] = search_url(search)
    for _ in range(MAX_PAGES):
        page = fetch(url)
        rows = page.get('listings')
        if not isinstance(rows, list):
            raise ReverbError('Reverb response has no listings')
        for row in rows:
            # A listing can move between pages while they are being read.
            listings.setdefault(row['id'], row)
        url = ((page.get('_links') or {}).get('next') or {}).get('href')
        if not url:
            return list(listings.values()), True
    return list(listings.values()), False
