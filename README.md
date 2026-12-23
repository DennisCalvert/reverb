# Reverb deal search

Searches [Reverb](https://reverb.com) on a schedule and posts listings at or under your maximum price to the `#reverb-deals` Slack channel. There are no stored comps: you set the price for each item.

It only reads public listings. It never signs in, buys, offers, or messages.

## Configure searches

Edit [`src/searches.json`](src/searches.json). Merging to `main` deploys it.

```json
{
  "id": "boss-dm-2",
  "query": "boss dm-2",
  "max_price": 200
}
```

| Field | Default | Meaning |
|---|---|---|
| `id` | required | Name shown in Slack. Renaming it posts that search's current deals again. |
| `query` | required | What to search for on Reverb. |
| `max_price` | required | Most you would pay, in US dollars. |
| `include_shipping` | `true` | Compare price plus US shipping with `max_price`. `false` compares the price alone. |
| `min_price` | none | Skip cheaper listings (price before shipping). Useful for hiding parts and accessories. |
| `exclude_terms` | none | Skip a listing whose title has any of these. Added to the list in `defaults`. |
| `require_terms` | the words in `query` | Every term must be in the title, make, or model. `[]` accepts all of Reverb's loose matches. |
| `conditions` | any | Any of `brand-new`, `mint`, `excellent`, `very-good`, `good`, `fair`, `poor`, `non-functioning`. |
| `product_type` | any | A Reverb category, such as `electric-guitars` or `effects-and-pedals`. |
| `item_region` | any | Country the item is in. `defaults` in the file sets `US`. |
| `enabled` | `true` | `false` keeps a search without running it. |

`defaults` applies to every search, and a search can override it.

Terms match whole words and ignore punctuation: `dm-2` matches "DM2" and "DM 2", but not "DM-2W" or "DM-20". A title written "DM 2-W" does match `dm-2`, so add `dm-2w` to `exclude_terms` if you don't want those.

## Try a search

Needs Python 3.12 and nothing else. It prints results, and never posts or saves.

```bash
cd src && python3 -m reverb_search
```

Add search ids to run only those, including disabled ones. Add `--check` to only validate the file.

## What gets posted

- Each listing is posted once, then again only if its price falls by 2% or more.
- The first run of a new search posts everything that currently qualifies.
- If a listing states no US shipping cost, its price alone is compared and the post says so.
- Each search reads the newest 250 matches under the price. The log says when there were more.
- If a search or a post fails, the other searches still run, and the CloudWatch alarm `reverb-search-failed` notifies the `comic-search-alerts` SNS topic.

## One-time setup

1. **Slack webhook.** At [api.slack.com/apps](https://api.slack.com/apps), open the app that posts the comic results (or create one), choose **Incoming Webhooks → Add New Webhook**, and pick `#reverb-deals`.
2. **Secret.** In AWS Secrets Manager, `us-east-1`, create `reverb-search/runtime-secrets` with this JSON:

   ```json
   {"SLACK_WEBHOOK_URL": "https://hooks.slack.com/services/..."}
   ```

   `REVERB_TOKEN` is an optional second key: a Reverb personal token with only the `public` scope. Requests without a token are limited to 1,440 a day, and that limit may be shared with other users of the same AWS address.
3. **Deploy role.** Add the repository secret `AWS_LAMBDA_DEPLOY_ROLE_ARN`. The comic-search role only works if its trust policy also allows `repo:DennisCalvert/reverb:ref:refs/heads/main` and its permissions cover the `reverb-search` resources in [`template.yaml`](template.yaml).

The schedule is hourly from 7 AM to 10 PM Central. Change `ScheduleExpression` in `template.yaml`.

To test the deployed function without posting:

```bash
aws lambda invoke --function-name reverb-search --region us-east-1 \
  --cli-binary-format raw-in-base64-out --payload '{"dry_run": true}' /dev/stdout
```

## Tests

```bash
python3 -m unittest discover -s tests -t .
```
