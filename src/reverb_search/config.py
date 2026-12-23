"""Load and validate searches.json."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional

DEFAULT_PATH = Path(__file__).resolve().parent.parent / 'searches.json'

# Reverb silently ignores a filter value it does not know and returns the
# unfiltered results, so typos have to be caught here.
PRODUCT_TYPES = frozenset({
    'accessories', 'acoustic-guitars', 'amps', 'band-and-orchestra', 'bass-guitars',
    'dj-and-lighting-gear', 'drums-and-percussion', 'effects-and-pedals', 'electric-guitars',
    'folk-instruments', 'home-audio', 'keyboards-and-synths', 'parts', 'pro-audio',
})
CONDITIONS = frozenset({
    'brand-new', 'mint', 'excellent', 'very-good', 'good', 'fair', 'poor', 'non-functioning',
})
FIELDS = frozenset({
    'id', 'enabled', 'query', 'max_price', 'min_price', 'product_type', 'conditions',
    'item_region', 'include_shipping', 'require_terms', 'exclude_terms',
})
# Each search needs its own identity and price, so these cannot be defaults.
NOT_DEFAULTABLE = frozenset({'id', 'query', 'max_price', 'require_terms'})


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Search:
    id: str
    query: str
    max_cents: int
    min_cents: Optional[int]
    enabled: bool
    product_type: Optional[str]
    conditions: frozenset[str]
    item_region: Optional[str]
    include_shipping: bool
    require_terms: tuple[str, ...]
    exclude_terms: tuple[str, ...]


def _fail(where: str, problem: str) -> None:
    raise ConfigError('%s: %s' % (where, problem))


def _cents(where: str, name: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < 1e7:
        _fail(where, '%s must be a positive number of dollars' % name)
    return round(value * 100)


def _strings(where: str, name: str, value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        _fail(where, '%s must be a list of strings' % name)
    if any(not re.search(r'[^\W_]', v) for v in value):
        _fail(where, '%s has an entry with no letters or digits' % name)
    return tuple(value)


def _flag(where: str, name: str, value: Any) -> bool:
    if not isinstance(value, bool):
        _fail(where, '%s must be true or false' % name)
    return value


def _check_fields(where: str, raw: Any, allowed: frozenset[str]) -> None:
    if not isinstance(raw, dict):
        _fail(where, 'must be an object')
    unknown = sorted(set(raw) - allowed)
    if unknown:
        _fail(where, 'unknown field(s): %s' % ', '.join(unknown))


def _search(raw: Mapping[str, Any], defaults: Mapping[str, Any], where: str) -> Search:
    _check_fields(where, raw, FIELDS)
    merged = {**defaults, **raw}
    search_id = merged.get('id')
    if not isinstance(search_id, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]*', search_id):
        _fail(where, 'id must be lowercase letters, digits and hyphens')
    where = 'search "%s"' % search_id
    query = merged.get('query')
    if not isinstance(query, str) or not query.strip():
        _fail(where, 'query is required')
    if 'max_price' not in merged:
        _fail(where, 'max_price is required')
    max_cents = _cents(where, 'max_price', merged['max_price'])
    min_cents = None
    if merged.get('min_price') is not None:
        min_cents = _cents(where, 'min_price', merged['min_price'])
        if min_cents > max_cents:
            _fail(where, 'min_price is above max_price')
    product_type = merged.get('product_type')
    if product_type is not None and product_type not in PRODUCT_TYPES:
        _fail(where, 'product_type must be one of: %s' % ', '.join(sorted(PRODUCT_TYPES)))
    conditions = _strings(where, 'conditions', merged.get('conditions', []))
    if set(conditions) - CONDITIONS:
        _fail(where, 'conditions must be from: %s' % ', '.join(sorted(CONDITIONS)))
    region = merged.get('item_region')
    if region is not None and not (isinstance(region, str) and re.fullmatch('[A-Z]{2}', region)):
        _fail(where, 'item_region must be a two-letter country code such as US, or null')
    words = [w for w in query.split() if re.search(r'[^\W_]', w)]
    return Search(
        id=search_id,
        query=query.strip(),
        max_cents=max_cents,
        min_cents=min_cents,
        enabled=_flag(where, 'enabled', merged.get('enabled', True)),
        product_type=product_type,
        conditions=frozenset(conditions),
        item_region=region,
        include_shipping=_flag(where, 'include_shipping', merged.get('include_shipping', True)),
        require_terms=_strings(where, 'require_terms', merged.get('require_terms', words)),
        # Exclusions add to the defaults; every other field replaces them.
        exclude_terms=(_strings('defaults', 'exclude_terms', defaults.get('exclude_terms', []))
                       + _strings(where, 'exclude_terms', raw.get('exclude_terms', []))),
    )


def parse(raw: Any) -> list[Search]:
    _check_fields('searches.json', raw, frozenset({'defaults', 'searches'}))
    defaults = raw.get('defaults', {})
    _check_fields('defaults', defaults, FIELDS - NOT_DEFAULTABLE)
    rows = raw.get('searches')
    if not isinstance(rows, list):
        _fail('searches.json', 'searches must be a list')
    searches = [_search(row, defaults, 'searches[%d]' % i) for i, row in enumerate(rows)]
    ids = [s.id for s in searches]
    repeated = sorted({i for i in ids if ids.count(i) > 1})
    if repeated:
        _fail('searches.json', 'repeated id(s): %s' % ', '.join(repeated))
    return searches


def load(path: Path = DEFAULT_PATH) -> list[Search]:
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as exc:
        raise ConfigError('%s is not valid JSON: %s' % (path.name, exc)) from exc
    return parse(raw)
