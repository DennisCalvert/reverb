"""Remember which listings were already posted.

Shape: {search id: {listing id: {"price": cents, "seen": "YYYY-MM-DD"}}}
"""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, timedelta
from typing import Any, Iterable

from .match import Deal

FORGET_AFTER_DAYS = 90
# Foreign listings are converted to USD, so their price drifts a little on its own.
MIN_DROP = 0.02

State = dict[str, dict[str, dict[str, Any]]]


def select_new(state: State, search_id: str, deals: Iterable[Deal], today: date) -> list[Deal]:
    """Deals never posted, plus posted ones whose price has since dropped."""
    known = state.setdefault(search_id, {})
    fresh = []
    for deal in deals:
        entry = known.get(deal.id)
        if entry is None:
            fresh.append(deal)
            continue
        entry['seen'] = today.isoformat()
        if deal.price_cents <= entry['price'] * (1 - MIN_DROP):
            fresh.append(replace(deal, previous_cents=entry['price']))
    return fresh


def record(state: State, search_id: str, deals: Iterable[Deal], today: date) -> None:
    known = state.setdefault(search_id, {})
    for deal in deals:
        known[deal.id] = {'price': deal.price_cents, 'seen': today.isoformat()}


def prune(state: State, today: date) -> State:
    cutoff = (today - timedelta(days=FORGET_AFTER_DAYS)).isoformat()
    kept = {sid: {i: e for i, e in rows.items() if e['seen'] >= cutoff} for sid, rows in state.items()}
    return {sid: rows for sid, rows in kept.items() if rows}


class S3Store:
    def __init__(self, s3: Any, bucket: str, key: str = 'state/posted.json') -> None:
        self._s3, self._bucket, self._key = s3, bucket, key

    def load(self) -> State:
        # Any other failure must propagate: treating it as "nothing posted yet"
        # would repeat every deal in the channel.
        try:
            body = self._s3.get_object(Bucket=self._bucket, Key=self._key)['Body']
        except self._s3.exceptions.NoSuchKey:
            return {}
        return json.loads(body.read())

    def save(self, state: State) -> None:
        self._s3.put_object(
            Bucket=self._bucket, Key=self._key, ContentType='application/json',
            Body=json.dumps(state, sort_keys=True).encode('utf-8'),
        )
