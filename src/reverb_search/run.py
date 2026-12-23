"""Run every enabled search and post what is new."""
from __future__ import annotations

import time
from datetime import date
from typing import Any, Callable, Optional, Sequence

from . import slack, state as posted
from .client import Fetch, ReverbError, find_listings
from .config import Search
from .match import Deal, find_deals

Post = Callable[[dict[str, Any]], None]
POST_PAUSE_SECONDS = 1.0  # Incoming webhooks accept about one message per second.


def run(
    searches: Sequence[Search],
    fetch: Fetch,
    state: posted.State,
    today: date,
    post: Optional[Post] = None,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[dict[str, list[Deal]], list[str]]:
    """Return the new deals per search and any errors.

    ``state`` is updated in place, one message at a time and only after Slack
    accepts it, so a failed post is tried again on the next run. Without
    ``post`` nothing is sent or recorded.
    """
    found: dict[str, list[Deal]] = {}
    errors: list[str] = []
    for search in searches:
        if not search.enabled:
            continue
        try:
            listings, complete = find_listings(search, fetch)
            deals = find_deals(listings, search)
            fresh = posted.select_new(state, search.id, deals, today)
            found[search.id] = fresh
            print('%s: %d listings, %d deals, %d new%s' % (
                search.id, len(listings), len(deals), len(fresh),
                '' if complete else ' (only the newest pages were read; narrow the search)',
            ))
            if post:
                for page in slack.pages(fresh):
                    post(slack.build_message(search, page))
                    posted.record(state, search.id, page, today)
                    sleep(POST_PAUSE_SECONDS)
        except (ReverbError, slack.SlackError, KeyError, TypeError, ValueError) as exc:
            # One bad search must not stop the others. The caller reports it.
            errors.append('%s: %s: %s' % (search.id, type(exc).__name__, exc))
            print('ERROR ' + errors[-1])
    return found, errors
