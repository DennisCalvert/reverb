"""Offline tests. The listing shape is copied from a live api.reverb.com response."""
import contextlib
import importlib
import io
import json
import os
import sys
import types
import unittest
from datetime import date, timedelta
from unittest import mock
from urllib.parse import parse_qs, urlparse

from reverb_search import client, config, match, slack, state
from reverb_search.run import run

TODAY = date(2026, 12, 23)
WEBHOOK = 'https://hooks.slack.com/services/T/B/secret'


def search(**fields):
    row = {'id': 'dm2', 'query': 'boss dm-2', 'max_price': 200, **fields}
    return config.parse({'searches': [row]})[0]


def rate(region='US_CON', cents=2000, **extra):
    return {'region_code': region, 'rate': {'amount_cents': cents, 'currency': 'USD'},
            'carrier_calculated': False, 'regional': False, **extra}


def listing(id=1, title='Boss DM-2 Delay', cents=15000, rates=None, **extra):
    return {
        'id': id, 'title': title, 'make': 'Boss', 'model': 'DM-2', 'shop_name': 'Tone Shop',
        'condition': {'slug': 'very-good', 'display_name': 'Very Good'},
        'price': {'amount_cents': cents, 'currency': 'USD'},
        'state': {'slug': 'live'}, 'offers_enabled': False,
        'shipping': {'rates': [rate()] if rates is None else rates},
        '_links': {'web': {'href': 'https://reverb.com/item/%s' % id}}, **extra,
    }


def page(*rows, next_url=None):
    return {'listings': list(rows), '_links': {'next': {'href': next_url}} if next_url else {}}


class ConfigTests(unittest.TestCase):
    def test_shipped_file_is_valid(self):
        config.load()

    def test_defaults_apply_and_exclusions_add_up(self):
        found = config.parse({
            'defaults': {'item_region': 'US', 'include_shipping': False, 'exclude_terms': ['tee']},
            'searches': [{'id': 'a', 'query': 'x', 'max_price': 9.99, 'exclude_terms': ['knob'],
                          'item_region': None}],
        })[0]
        self.assertEqual(found.exclude_terms, ('tee', 'knob'))
        self.assertEqual(found.max_cents, 999)
        self.assertIsNone(found.item_region)
        self.assertFalse(found.include_shipping)

    def test_mistakes_are_rejected(self):
        for fields in (
            {'max_price': 0}, {'max_price': '200'}, {'max_price': True}, {'max_price': None},
            {'min_price': 300}, {'max_pirce': 5}, {'id': 'Bad Id'}, {'query': ' '},
            {'product_type': 'pedals'}, {'conditions': ['used']}, {'conditions': 'good'},
            {'item_region': 'usa'}, {'enabled': 'yes'}, {'exclude_terms': ['-']},
        ):
            with self.subTest(fields), self.assertRaises(config.ConfigError):
                search(**fields)

    def test_missing_price_and_repeated_ids_are_rejected(self):
        row = {'id': 'a', 'query': 'x', 'max_price': 1}
        for raw in ({'searches': [row, row]}, {'searches': [{'id': 'a', 'query': 'x'}]},
                    {'defaults': {'max_price': 5}, 'searches': []}, {}, []):
            with self.subTest(raw), self.assertRaises(config.ConfigError):
                config.parse(raw)


class MatchTests(unittest.TestCase):
    def test_terms_ignore_punctuation_but_respect_words(self):
        for text in ('Boss DM-2', 'boss dm2 delay', 'BOSS DM 2'):
            self.assertTrue(match.has_term(text, 'dm-2'), text)
        for text in ('Boss DM-2W', 'Boss DM-20', 'ADM-2', 'Boss DM-3'):
            self.assertFalse(match.has_term(text, 'dm-2'), text)
        self.assertTrue(match.has_term('Gibson Les-Paul Studio', 'les paul'))

    def test_every_query_word_is_required(self):
        self.assertIsNone(match.evaluate(listing(title='Boss DM-3', model='DM-3'), search()))
        self.assertIsNotNone(match.evaluate(listing(title='Boss DM-3', model='DM-3'),
                                            search(require_terms=['boss'])))

    def test_exclusions_and_conditions(self):
        self.assertIsNone(match.evaluate(listing(title='Boss DM-2 T-Shirt'), search(exclude_terms=['t-shirt'])))
        self.assertIsNone(match.evaluate(listing(), search(conditions=['mint'])))
        stock = listing(condition={'slug': 'mint-inventory', 'display_name': 'Mint'})
        self.assertIsNotNone(match.evaluate(stock, search(conditions=['mint'])))

    def test_shipping_counts_toward_the_maximum(self):
        self.assertIsNotNone(match.evaluate(listing(cents=18000), search()))
        self.assertIsNone(match.evaluate(listing(cents=18001), search()))
        self.assertIsNotNone(match.evaluate(listing(cents=20000), search(include_shipping=False)))

    def test_shipping_rate_choice(self):
        def ship(*rates):
            return match.us_shipping({'shipping': {'rates': list(rates)}})
        self.assertEqual(ship(rate('XX', 7000), rate('US_CON', 2500)), (2500, False))
        self.assertEqual(ship(rate(cents=900, regional=True), rate(cents=2500)), (2500, False))
        self.assertEqual(ship(rate(cents=900, carrier_calculated=True)), (900, True))
        self.assertEqual(ship(rate('GB', 100)), (None, False))
        self.assertEqual(match.us_shipping({}), (None, False))

    def test_unlisted_shipping_is_kept_and_flagged(self):
        deal = match.evaluate(listing(rates=[]), search())
        self.assertIn('shipping not listed', slack.deal_text(deal))
        self.assertNotIn('all-in', slack.deal_text(deal))

    def test_sold_and_below_minimum_are_dropped_and_other_currency_fails(self):
        self.assertIsNone(match.evaluate(listing(state={'slug': 'sold'}), search()))
        self.assertIsNone(match.evaluate(listing(cents=500), search(min_price=50)))
        with self.assertRaises(ValueError):
            match.evaluate(listing(price={'amount_cents': 1, 'currency': 'GBP'}), search())


class ClientTests(unittest.TestCase):
    def test_url(self):
        query = parse_qs(urlparse(client.search_url(search(
            item_region='US', product_type='effects-and-pedals', min_price=50))).query)
        self.assertEqual(query, {
            'query': ['boss dm-2'], 'price_max': ['200.00'], 'price_min': ['50.00'],
            'sort': ['published_at|desc'], 'per_page': ['50'], 'item_region': ['US'],
            'product_type': ['effects-and-pedals'],
        })

    def test_follows_pages_without_duplicates(self):
        pages = iter([page(listing(1), listing(2), next_url='https://x'), page(listing(2), listing(3))])
        rows, complete = client.find_listings(search(), lambda url: next(pages))
        self.assertEqual(([r['id'] for r in rows], complete), ([1, 2, 3], True))

    def test_stops_at_the_page_limit(self):
        fetch = mock.Mock(return_value=page(listing(), next_url='https://x'))
        self.assertFalse(client.find_listings(search(), fetch)[1])
        self.assertEqual(fetch.call_count, client.MAX_PAGES)

    def _error(self, code, headers=None):
        return client.urllib.error.HTTPError('u', code, 'm', headers or {}, None)

    def test_retries_rate_limit_then_succeeds(self):
        waits = []
        answers = [self._error(429, {'x-ratelimit-reset': '7'}), io.BytesIO(b'{"listings": []}')]
        with mock.patch('urllib.request.urlopen', side_effect=answers):
            self.assertEqual(client.make_fetch(sleep=waits.append)(client.SEARCH_URL), {'listings': []})
        self.assertEqual(waits, [8])

    def test_gives_up(self):
        for code, calls in ((400, 1), (503, client.ATTEMPTS)):
            with mock.patch('urllib.request.urlopen', side_effect=lambda *a, **k: self._raise(code)) as opened:
                with self.assertRaises(client.ReverbError):
                    client.make_fetch(sleep=lambda s: None)(client.SEARCH_URL)
                self.assertEqual(opened.call_count, calls)

    def _raise(self, code):
        raise self._error(code)

    def test_token_only_goes_to_reverb(self):
        with mock.patch('urllib.request.urlopen') as opened, self.assertRaises(client.ReverbError):
            client.make_fetch('token')('https://evil.example/listings')
        opened.assert_not_called()


class SlackTests(unittest.TestCase):
    def test_text_is_escaped(self):
        text = slack.deal_text(match.evaluate(listing(title='Boss DM-2 <!channel> A|B & C'), search()))
        self.assertIn('|Boss DM-2 &lt;!channel&gt; A/B &amp; C>', text)
        self.assertIn('Price $150.00 · shipping $20.00 · all-in *$170.00*', text)

    def test_errors_do_not_reveal_the_webhook(self):
        failure = client.urllib.error.HTTPError(WEBHOOK, 404, 'm', {}, None)
        with mock.patch('urllib.request.urlopen', side_effect=failure):
            with self.assertRaises(slack.SlackError) as caught:
                slack.post(WEBHOOK, {})
        self.assertEqual(str(caught.exception), 'Slack post failed: HTTP 404')
        with self.assertRaises(slack.SlackError):
            slack.post('https://example.com/hook', {})


class RunTests(unittest.TestCase):
    def go(self, rows, known, post=None, searches=None):
        with contextlib.redirect_stdout(io.StringIO()):
            return run(searches or [search()], lambda url: page(*rows), known, TODAY, post, lambda s: None)

    def test_posts_once_then_only_on_a_real_drop(self):
        known, sent = {}, []
        for cents, expected in ((15000, 1), (15000, 1), (14900, 1), (16000, 1), (14000, 2), (14000, 2)):
            self.go([listing(cents=cents)], known, sent.append)
            self.assertEqual(len(sent), expected, cents)
        self.assertIn('*Price drop*', sent[1]['blocks'][1]['text']['text'])
        self.assertIn('(was $150.00)', sent[1]['blocks'][1]['text']['text'])

    def test_failed_post_is_retried_next_run(self):
        known = {}
        rows = [listing(i) for i in range(60)]
        post = mock.Mock(side_effect=[None, slack.SlackError('down')])
        _, errors = self.go(rows, known, post)
        self.assertEqual((len(errors), len(known['dm2'])), (1, 45))
        sent = []
        self.go(rows, known, sent.append)
        self.assertEqual(len(sent[0]['blocks']) - 1, 15)

    def test_dry_run_records_nothing_and_disabled_is_skipped(self):
        known = {}
        found, _ = self.go([listing()], known)
        self.assertEqual((len(found['dm2']), known['dm2']), (1, {}))
        self.assertEqual(self.go([listing()], {}, searches=[search(enabled=False)]), ({}, []))

    def test_one_bad_search_does_not_stop_the_next(self):
        def fetch(url):
            if 'broken' in url:
                raise client.ReverbError('boom')
            return page(listing())
        sent = []
        with contextlib.redirect_stdout(io.StringIO()):
            _, errors = run([search(id='bad', query='broken'), search()], fetch, {}, TODAY, sent.append, lambda s: None)
        self.assertEqual((len(errors), len(sent)), (1, 1))

    def test_prune(self):
        old = (TODAY - timedelta(days=91)).isoformat()
        kept = {'price': 1, 'seen': TODAY.isoformat()}
        self.assertEqual(state.prune({'a': {'1': {'price': 1, 'seen': old}, '2': kept}, 'b': {}}, TODAY),
                         {'a': {'2': kept}})


class HandlerTests(unittest.TestCase):
    def setUp(self):
        class NoSuchKey(Exception):
            pass
        self.s3 = mock.Mock()
        self.s3.exceptions.NoSuchKey = NoSuchKey
        self.s3.get_object.side_effect = NoSuchKey
        secrets = mock.Mock()
        secrets.get_secret_value.return_value = {'SecretString': json.dumps({'SLACK_WEBHOOK_URL': WEBHOOK})}
        boto3 = types.SimpleNamespace(client=lambda name: {'s3': self.s3, 'secretsmanager': secrets}[name])
        for patch in (mock.patch.dict(sys.modules, {'boto3': boto3}),
                      mock.patch.dict(os.environ, {'SECRET_NAME': 's', 'STATE_BUCKET': 'b'}),
                      mock.patch('reverb_search.config.load', return_value=[search()]),
                      mock.patch('reverb_search.run.POST_PAUSE_SECONDS', 0),
                      contextlib.redirect_stdout(io.StringIO())):
            patch.__enter__()
            self.addCleanup(patch.__exit__, None, None, None)
        sys.modules.pop('reverb_search.lambda_handler', None)
        lambda_handler = importlib.import_module('reverb_search.lambda_handler')
        self.module = lambda_handler
        self.fetch = mock.Mock(return_value=page(listing()))
        for patch in (mock.patch.object(lambda_handler, 'make_fetch', return_value=self.fetch),
                      mock.patch.object(lambda_handler.slack, 'post')):
            patch.start()
            self.addCleanup(patch.stop)

    def saved(self):
        return json.loads(self.s3.put_object.call_args.kwargs['Body'])

    def test_live_run_posts_and_saves(self):
        self.assertEqual(self.module.handler({}, None)['new'], {'dm2': 1})
        self.module.slack.post.assert_called_once()
        self.assertEqual(self.saved()['dm2']['1']['price'], 15000)

    def test_dry_run_does_neither(self):
        self.assertEqual(self.module.handler({'dry_run': True}, None)['new'], {'dm2': 1})
        self.module.slack.post.assert_not_called()
        self.s3.put_object.assert_not_called()

    def test_search_failure_fails_the_invocation(self):
        self.fetch.side_effect = client.ReverbError('boom')
        with self.assertRaises(RuntimeError):
            self.module.handler({}, None)

    def test_unreadable_state_posts_nothing(self):
        self.s3.get_object.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            self.module.handler({}, None)
        self.module.slack.post.assert_not_called()


if __name__ == '__main__':
    unittest.main()
