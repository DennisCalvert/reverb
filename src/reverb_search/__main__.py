"""Try searches locally. Prints deals; never posts to Slack or saves state."""
from __future__ import annotations

import argparse
import os
import sys
from dataclasses import replace
from datetime import date

from . import config, slack
from .client import make_fetch
from .run import run


def main() -> int:
    parser = argparse.ArgumentParser(prog='python -m reverb_search', description=__doc__)
    parser.add_argument('ids', nargs='*', help='search ids to run, even if disabled (default: all enabled)')
    parser.add_argument('--check', action='store_true', help='only validate searches.json')
    args = parser.parse_args()
    try:
        searches = config.load()
    except config.ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    if args.check:
        print('searches.json is valid: %d searches, %d enabled' % (
            len(searches), sum(s.enabled for s in searches)))
        return 0
    if args.ids:
        unknown = set(args.ids) - {s.id for s in searches}
        if unknown:
            print('No such search: %s' % ', '.join(sorted(unknown)), file=sys.stderr)
            return 2
        searches = [replace(s, enabled=True) for s in searches if s.id in args.ids]
    found, errors = run(searches, make_fetch(os.environ.get('REVERB_TOKEN')), {}, date.today())
    for search_id, deals in found.items():
        for deal in deals:
            total = '%s all-in' % slack.money(deal.total_cents) if deal.shipping_cents is not None \
                else '%s + unlisted shipping' % slack.money(deal.price_cents)
            print('  %s  %s  [%s]\n      %s' % (total, deal.title, deal.condition, deal.url))
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
