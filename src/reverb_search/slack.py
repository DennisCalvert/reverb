"""Format deals and post them to a Slack incoming webhook."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Sequence
from urllib.parse import urlparse

from .config import Search
from .match import Deal

SLACK_HOST = 'hooks.slack.com'
DEALS_PER_MESSAGE = 45  # Slack allows 50 blocks; one is the header.
TITLE_MAX_CHARS = 200
TIMEOUT_SECONDS = 10


class SlackError(RuntimeError):
    pass


def money(cents: int) -> str:
    return '${:,.2f}'.format(cents / 100)


def _escape(text: str) -> str:
    return ' '.join(text.split()).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def deal_text(deal: Deal) -> str:
    title = ' '.join(deal.title.split()).replace('|', '/')
    if len(title) > TITLE_MAX_CHARS:
        title = title[:TITLE_MAX_CHARS - 1] + '…'
    price = 'Price %s' % money(deal.price_cents)
    if deal.previous_cents is not None:
        price += ' (was %s)' % money(deal.previous_cents)
    parts = [price]
    if deal.shipping_cents is None:
        parts.append('shipping not listed, may be pickup only')
    else:
        parts.append('shipping %s%s' % (money(deal.shipping_cents), ' est.' if deal.shipping_estimated else ''))
        parts.append('all-in *%s*' % money(deal.total_cents))
    if deal.offers:
        parts.append('takes offers')
    prefix = '*Price drop*  ' if deal.previous_cents is not None else ''
    return '%s<%s|%s>\n%s\n%s' % (
        prefix, _escape(deal.url), _escape(title), ' · '.join(parts),
        ' · '.join(_escape(p) for p in (deal.condition, deal.shop) if p),
    )


def _section(text: str) -> dict[str, Any]:
    return {'type': 'section', 'text': {'type': 'mrkdwn', 'text': text}}


def pages(deals: Sequence[Deal]) -> list[Sequence[Deal]]:
    return [deals[i:i + DEALS_PER_MESSAGE] for i in range(0, len(deals), DEALS_PER_MESSAGE)]


def build_message(search: Search, deals: Sequence[Deal]) -> dict[str, Any]:
    header = '%s: %d deal%s at or under %s%s' % (
        search.id, len(deals), '' if len(deals) == 1 else 's', money(search.max_cents),
        ' all-in' if search.include_shipping else ' before shipping',
    )
    return {
        'text': header,
        'unfurl_links': False,
        'unfurl_media': False,
        'blocks': [_section('*%s*' % header)] + [_section(deal_text(d)) for d in deals],
    }


def post(url: str, message: dict[str, Any]) -> None:
    """Raise SlackError unless Slack accepted the message. Never reveals the URL."""
    parsed = urlparse(url)
    if parsed.scheme != 'https' or parsed.netloc != SLACK_HOST:
        raise SlackError('SLACK_WEBHOOK_URL must be a https://%s URL' % SLACK_HOST)
    request = urllib.request.Request(
        url, data=json.dumps(message).encode('utf-8'), method='POST',
        headers={'Content-Type': 'application/json'},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS):
            return
    except urllib.error.HTTPError as exc:
        problem = 'HTTP %s' % exc.code
    except OSError as exc:
        problem = type(exc).__name__
    raise SlackError('Slack post failed: %s' % problem)
