"""AWS Lambda entry point. Invoke with {"dry_run": true} to post nothing."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

import boto3

from . import config, slack
from .client import make_fetch
from .run import run
from .state import S3Store, prune


def handler(event: Any, context: Any) -> dict[str, Any]:
    dry_run = bool((event or {}).get('dry_run'))
    searches = [s for s in config.load() if s.enabled]
    if not searches:
        print('No enabled searches.')
        return {'dry_run': dry_run, 'new': {}}
    secret = json.loads(boto3.client('secretsmanager').get_secret_value(
        SecretId=os.environ['SECRET_NAME'])['SecretString'])
    store = S3Store(boto3.client('s3'), os.environ['STATE_BUCKET'])
    state = store.load()
    today = datetime.now(timezone.utc).date()
    post = None if dry_run else lambda message: slack.post(secret['SLACK_WEBHOOK_URL'], message)
    try:
        found, errors = run(searches, make_fetch(secret.get('REVERB_TOKEN')), state, today, post)
    finally:
        # Save even after an unexpected failure, so posted deals are not repeated.
        if not dry_run:
            store.save(prune(state, today))
    if errors:
        # Fail the invocation so the CloudWatch alarm fires.
        raise RuntimeError('; '.join(errors))
    return {'dry_run': dry_run, 'new': {sid: len(deals) for sid, deals in found.items()}}
