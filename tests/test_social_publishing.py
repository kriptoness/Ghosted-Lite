"""Offline tests for the shared Telegram, Instagram, and Threads publish action."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import AsyncMock, Mock, patch

from Meta.Prosmotr import render_page
from aggregator import TelegramAggregator
from post_database import PostStore, StoredPost
from preview_service import PreviewService, preview_post
from social_publisher import MetaSocialPublisher


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status_code = status

    def json(self):
        return self.payload


class SocialPublisherTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.store = PostStore(self.root / 'posts.db')
        self.token = 'a' * 32
        self.media = {'items': [{'type': 'photo', 'file_id': 'image-id'}]}
        self.store.save(StoredPost.from_action_payload(
            self.token, 'Source text', '', 123, media_reference=self.media,
            platform_versions={
                'instagram': {'text': 'Instagram caption', 'status': 'adapted'},
                'threads': {'text': 'Threads text', 'status': 'adapted'},
            },
        ))

    def tearDown(self):
        self.directory.cleanup()

    def test_missing_credentials_return_warnings_without_api_calls(self):
        def unexpected(*_args, **_kwargs):
            self.fail('Meta API should not be called without credentials')

        publisher = MetaSocialPublisher(
            'https://preview.example', environ={}, request_post=unexpected, request_get=unexpected,
        )
        results = publisher.publish_all(self.token, self.store.get(self.token), self.store)
        self.assertEqual([item['status'] for item in results], [
            'missing_credentials', 'missing_credentials',
        ])
        self.assertIn('INSTAGRAM_ACCESS_TOKEN', results[0]['message'])
        self.assertIn('THREADS_ACCESS_TOKEN', results[1]['message'])
        self.assertIsNone(self.store.get_social_publication(self.token, 'instagram'))

    def test_instagram_image_container_is_published_and_not_duplicated(self):
        env = {
            'INSTAGRAM_ACCESS_TOKEN': 'test-access-token',
            'INSTAGRAM_USER_ID': '1789000000000',
            'META_GRAPH_API_VERSION': 'v26.0',
        }
        post_calls, get_calls = [], []

        def post(url, **kwargs):
            post_calls.append((url, kwargs))
            return FakeResponse({'id': 'container-1' if len(post_calls) == 1 else 'post-1'})

        def get(url, **kwargs):
            get_calls.append((url, kwargs))
            return FakeResponse({'status_code': 'FINISHED'})

        publisher = MetaSocialPublisher('https://preview.example', env, post, get, lambda _seconds: None)
        payload = self.store.get(self.token)
        result = publisher.publish_all(self.token, payload, self.store)
        self.assertEqual(result[0]['status'], 'published')
        self.assertEqual(result[0]['post_id'], 'post-1')
        self.assertEqual(result[1]['status'], 'missing_credentials')
        self.assertEqual(len(post_calls), 2)
        self.assertEqual(len(get_calls), 1)
        self.assertIn('/v26.0/1789000000000/media', post_calls[0][0])
        self.assertEqual(post_calls[0][1]['data']['image_url'],
                         f'https://preview.example/preview/{self.token}/media/0')
        self.assertEqual(post_calls[0][1]['data']['caption'], 'Instagram caption')
        self.assertEqual(post_calls[1][1]['data']['creation_id'], 'container-1')
        self.assertEqual(self.store.get_social_publication(self.token, 'instagram')['status'], 'published')

        repeated = publisher.publish_all(self.token, payload, self.store)
        self.assertEqual(repeated[0]['status'], 'already_published')
        self.assertEqual(len(post_calls), 2)

    def test_threads_text_post_uses_two_step_publish_without_media_host(self):
        env = {'THREADS_ACCESS_TOKEN': 'threads-token', 'THREADS_USER_ID': '123456'}
        calls = []

        def post(url, **kwargs):
            calls.append((url, kwargs))
            return FakeResponse({'id': 'container-t' if len(calls) == 1 else 'thread-post'})

        publisher = MetaSocialPublisher('http://127.0.0.1:8000', env, post, lambda *_a, **_k: None)
        payload = self.store.get(self.token)
        payload['media_reference'] = None
        results = publisher.publish_all(self.token, payload, self.store)
        self.assertEqual(results[0]['status'], 'missing_credentials')
        self.assertEqual(results[1]['status'], 'published')
        self.assertIn('/v1.0/123456/threads', calls[0][0])
        self.assertEqual(calls[0][1]['data']['media_type'], 'TEXT')
        self.assertEqual(calls[0][1]['data']['text'], 'Threads text')
        self.assertIn('/threads_publish', calls[1][0])

    def test_media_public_url_requirement_is_reported_and_can_retry(self):
        env = {'INSTAGRAM_ACCESS_TOKEN': 'token', 'INSTAGRAM_USER_ID': '123'}
        publisher = MetaSocialPublisher('http://127.0.0.1:8000', env,
                                        lambda *_a, **_k: self.fail('must not publish'))
        results = publisher.publish_all(self.token, self.store.get(self.token), self.store)
        self.assertEqual(results[0]['status'], 'error')
        self.assertIn('публичный HTTPS', results[0]['message'])
        self.assertEqual(self.store.get_social_publication(self.token, 'instagram')['status'], 'failed')

    def test_threads_limit_counts_emoji_as_utf8_and_publisher_blocks_overflow(self):
        env = {'THREADS_ACCESS_TOKEN': 'threads-token', 'THREADS_USER_ID': '123456'}
        publisher = MetaSocialPublisher('https://preview.example', env,
                                        lambda *_a, **_k: self.fail('over-limit text must not call Meta'))
        payload = self.store.get(self.token)
        payload['media_reference'] = None
        payload['platform_versions']['threads'] = {'text': 'a' * 497 + '😀', 'status': 'needs_review'}
        result = publisher.publish_all(self.token, payload, self.store, platforms=['threads'])[0]
        self.assertEqual(result['status'], 'error')
        self.assertIn('500', result['message'])

    def test_preview_page_has_top_level_social_button_but_not_on_demo(self):
        live = preview_post({'text': 'Текст', 'source_link': 'https://t.me/channel_name/123'}, self.token)
        page = render_page(live)
        anchor_start = page.index('<a class="source-link"')
        anchor_end = page.index('</a>', anchor_start) + len('</a>')
        source_anchor = page[anchor_start:anchor_end]
        self.assertIn('href="https://t.me/channel_name/123"', source_anchor)
        self.assertIn('📎 Источник', source_anchor)
        self.assertNotIn('target=', source_anchor, 'Source opens in the current tab, without creating a new one')
        with patch('Meta.Prosmotr.SHOW_SOURCE_BUTTON', False):
            self.assertNotIn('class="source-link"', render_page(live))
        self.assertNotIn('class="source-link"', render_page({
            'telegram_text': 'demo', 'source_link': 'javascript:alert(1)',
        }))
        self.assertIn('data-action="publish-all"', page)
        self.assertIn('data-action="fact-check"', page)
        self.assertLess(page.index('Проверить информацию'), page.index('class="preview-app"'))
        self.assertIn('fact-check-result', page)
        self.assertIn('data-action="toggle-fact-check"', page)
        self.assertIn('aria-controls="fact-check-report"', page)
        self.assertIn('⌄ Развернуть', page)
        self.assertIn('id="fact-check-report"', page)
        self.assertIn('/fact-check', page)
        self.assertLess(page.index('Опубликовать выбранные соцсети'), page.index('class="preview-app"'))
        self.assertNotIn('Telegram, Instagram и Threads.', page)
        self.assertIn('edit-platform', page)
        self.assertIn('data-edit-instruction=', page)
        self.assertIn('submit-platform-edit', page)
        self.assertIn("networkKey !== 'telegram'", page)
        self.assertIn('platforms: selectedPlatforms', page)
        self.assertNotIn('data-action="publish-all"', render_page({'telegram_text': 'demo'}))

    def test_fact_check_endpoint_is_same_origin_only_and_returns_report_with_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'posts.db'
            store = PostStore(path)
            store.save(StoredPost.from_action_payload(self.token, 'Text', '', 123))
            calls = []

            def fact_check(token):
                calls.append(token)
                return '🔎 **Проверка информации**\n\n[Источник](https://example.com/source)'

            service = PreviewService(
                'https://preview.example', '127.0.0.1', 0, store,
                'https://api.telegram.org', 'telegram-secret', Path(directory) / 'media',
                fact_checker=fact_check,
            )
            service.start()
            url = f'http://127.0.0.1:{service.server.server_port}/preview/{self.token}/fact-check'
            try:
                request = Request(url, data=b'{}', method='POST', headers={
                    'Origin': 'https://attacker.example', 'Content-Type': 'application/json',
                })
                with self.assertRaises(HTTPError) as rejected:
                    urlopen(request)
                self.assertEqual(rejected.exception.code, 403)
                self.assertEqual(calls, [])

                request = Request(url, data=b'{}', method='POST', headers={
                    'Origin': 'https://preview.example', 'Content-Type': 'application/json',
                })
                with urlopen(request) as response:
                    body = json.loads(response.read().decode('utf-8'))
                self.assertEqual(calls, [self.token])
                self.assertIn('<b>Проверка информации</b>', body['html'])
                self.assertIn('href="https://example.com/source"', body['html'])
                self.assertIn('rel="noopener noreferrer"', body['html'])
            finally:
                service.stop()

    def test_publish_endpoint_is_same_origin_only_and_supports_telegram(self):
        class Publisher:
            def __init__(self):
                self.called = False
                self.platforms = None

            def publish_all(self, token, payload, store, platforms=None):
                self.called = True
                self.platforms = platforms
                return [
                    {'platform': platform, 'status': 'missing_credentials', 'message': 'Нет ключа'}
                    for platform in (platforms or [])
                ]

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'posts.db'
            store = PostStore(path)
            store.save(StoredPost.from_action_payload(self.token, 'Text', '', 123))
            publisher = Publisher()
            telegram_calls = []

            def publish_telegram(token):
                telegram_calls.append(token)
                return {'platform': 'telegram', 'status': 'published', 'message': 'Опубликовано'}

            service = PreviewService(
                'https://preview.example', '127.0.0.1', 0, store,
                'https://api.telegram.org', 'telegram-secret', Path(directory) / 'media', publisher,
                telegram_publisher=publish_telegram,
            )
            service.start()
            url = f'http://127.0.0.1:{service.server.server_port}/preview/{self.token}/publish'
            try:
                request = Request(url, data=b'{}', method='POST', headers={
                    'Origin': 'https://attacker.example', 'Content-Type': 'application/json',
                })
                with self.assertRaises(HTTPError) as rejected:
                    urlopen(request)
                self.assertEqual(rejected.exception.code, 403)
                self.assertFalse(publisher.called)

                request = Request(url, data=b'{}', method='POST', headers={
                    'Origin': 'https://preview.example', 'Content-Type': 'application/json',
                })
                with urlopen(request) as response:
                    body = json.loads(response.read().decode('utf-8'))
                self.assertTrue(publisher.called)
                self.assertEqual(telegram_calls, [self.token])
                self.assertEqual([item['platform'] for item in body['results']],
                                 ['telegram', 'instagram', 'threads'])
                self.assertEqual(body['results'][0]['status'], 'published')

                request = Request(url, data=json.dumps({'platforms': ['threads']}).encode('utf-8'),
                                  method='POST', headers={
                    'Origin': 'https://preview.example', 'Content-Type': 'application/json',
                })
                with urlopen(request) as response:
                    selected_body = json.loads(response.read().decode('utf-8'))
                self.assertEqual(publisher.platforms, ['threads'])
                self.assertEqual([item['platform'] for item in selected_body['results']], ['threads'])
                self.assertEqual(telegram_calls, [self.token], 'Deselected Telegram must not be sent')
            finally:
                service.stop()

    def test_edit_endpoint_supports_the_active_telegram_or_social_platform(self):
        with tempfile.TemporaryDirectory() as directory:
            store = PostStore(Path(directory) / 'posts.db')
            store.save(StoredPost.from_action_payload(self.token, 'Source text', '', 123))
            calls = []

            def edit(token, platform, instruction):
                calls.append((token, platform, instruction))
                text = '**Edited Telegram text**' if platform == 'telegram' else 'Edited Threads text'
                return {'platform': platform, 'text': text, 'status': 'adapted'}

            service = PreviewService(
                'https://preview.example', '127.0.0.1', 0, store,
                'https://api.telegram.org', 'telegram-secret', Path(directory) / 'media',
                platform_editor=edit,
            )
            service.start()
            url = f'http://127.0.0.1:{service.server.server_port}/preview/{self.token}/edit'
            try:
                request = Request(url, data=json.dumps({
                    'platform': 'threads', 'instruction': 'Сократи',
                }, ensure_ascii=False).encode('utf-8'), method='POST', headers={
                    'Origin': 'https://preview.example', 'Content-Type': 'application/json',
                })
                with urlopen(request) as response:
                    body = json.loads(response.read().decode('utf-8'))
                self.assertEqual(calls, [(self.token, 'threads', 'Сократи')])
                self.assertEqual(body['text'], 'Edited Threads text')

                request = Request(url, data=json.dumps({
                    'platform': 'telegram', 'instruction': 'Сократи',
                }, ensure_ascii=False).encode('utf-8'), method='POST', headers={
                    'Origin': 'https://preview.example', 'Content-Type': 'application/json',
                })
                with urlopen(request) as response:
                    telegram_body = json.loads(response.read().decode('utf-8'))
                self.assertEqual(calls, [
                    (self.token, 'threads', 'Сократи'), (self.token, 'telegram', 'Сократи'),
                ])
                self.assertEqual(telegram_body['telegram_html'], '<b>Edited Telegram text</b>')
            finally:
                service.stop()

    def test_telegram_publication_uses_existing_publisher_and_is_idempotent(self):
        store = self.store
        publisher = object.__new__(TelegramAggregator)
        publisher.post_store = store
        publisher.get_saved_post = Mock(return_value={'text': 'Text', 'user_id': 123})
        publisher.publish_post = AsyncMock()
        publisher.channels = Mock(publish_channel='@destination')
        publisher.statistics = Mock()

        first = asyncio.run(publisher.publish_saved_post_to_telegram(self.token))
        second = asyncio.run(publisher.publish_saved_post_to_telegram(self.token))

        self.assertEqual(first['status'], 'published')
        self.assertEqual(second['status'], 'already_published')
        publisher.publish_post.assert_awaited_once_with({'text': 'Text', 'user_id': 123})
        publisher.statistics.increment.assert_called_once_with('published', None)
        self.assertIsNotNone(store.get(self.token), 'Telegram publish must leave social previews available')
        self.assertEqual(store.get_telegram_publication(self.token)['status'], 'published')


if __name__ == '__main__':
    unittest.main()
