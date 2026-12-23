"""Decide which listings are deals. Pure functions, no I/O."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional

from .config import Search

# Most specific first. US_CON is the contiguous US; XX is "everywhere else".
US_SHIPPING_REGIONS = ('US_CON', 'US', 'NORTH_AMERICA', 'XX')


@dataclass(frozen=True)
class Deal:
    id: str
    title: str
    url: str
    condition: str
    price_cents: int
    shipping_cents: Optional[int]
    shipping_estimated: bool
    offers: bool
    shop: str
    previous_cents: Optional[int] = None

    @property
    def total_cents(self) -> int:
        return self.price_cents + (self.shipping_cents or 0)


def _tokens(text: str) -> list[str]:
    return re.findall(r'[^\W_]+', text.lower())


def has_term(text: str, term: str) -> bool:
    """Match whole words, ignoring how the words are punctuated or spaced.

    "dm-2" matches "DM-2", "DM2" and "DM 2", but not "DM-2W" or "DM-20".
    """
    wanted = ''.join(_tokens(term))
    tokens = _tokens(text)
    for start in range(len(tokens)):
        joined = ''
        for token in tokens[start:]:
            joined += token
            if joined == wanted:
                return True
            if not wanted.startswith(joined):
                break
    return False


def us_shipping(listing: Mapping[str, Any]) -> tuple[Optional[int], bool]:
    """US shipping cost in cents and whether it is an estimate. None if not stated."""
    rates = (listing.get('shipping') or {}).get('rates') or []
    for region in US_SHIPPING_REGIONS:
        # A regional rate covers only part of the region, so use it last.
        for rate in sorted(rates, key=lambda r: bool(r.get('regional'))):
            cents = (rate.get('rate') or {}).get('amount_cents')
            if rate.get('region_code') == region and cents is not None:
                return cents, bool(rate.get('carrier_calculated') or rate.get('regional'))
    return None, False


def evaluate(listing: Mapping[str, Any], search: Search) -> Optional[Deal]:
    """The deal, or None if the listing is not what the search asked for."""
    if (listing.get('state') or {}).get('slug') != 'live':
        return None
    price = listing['price']
    if price['currency'] != 'USD':
        raise ValueError('listing %s is priced in %s, not USD' % (listing['id'], price['currency']))
    condition = listing.get('condition') or {}
    # Dealers' unsold stock comes back as "mint-inventory" and the like.
    slug = str(condition.get('slug') or '').removesuffix('-inventory')
    if search.conditions and slug not in search.conditions:
        return None
    title = str(listing.get('title') or '')
    fields = [title, str(listing.get('make') or ''), str(listing.get('model') or '')]
    if not all(any(has_term(f, term) for f in fields) for term in search.require_terms):
        return None
    if any(has_term(title, term) for term in search.exclude_terms):
        return None
    shipping, estimated = us_shipping(listing)
    deal = Deal(
        id=str(listing['id']),
        title=title,
        url=listing['_links']['web']['href'],
        condition=str(condition.get('display_name') or 'Condition unknown'),
        price_cents=price['amount_cents'],
        shipping_cents=shipping,
        shipping_estimated=estimated,
        offers=bool(listing.get('offers_enabled')),
        shop=str(listing.get('shop_name') or ''),
    )
    cost = deal.total_cents if search.include_shipping else deal.price_cents
    if cost > search.max_cents or (search.min_cents and deal.price_cents < search.min_cents):
        return None
    return deal


def find_deals(listings: Iterable[Mapping[str, Any]], search: Search) -> list[Deal]:
    return [deal for deal in (evaluate(row, search) for row in listings) if deal]
