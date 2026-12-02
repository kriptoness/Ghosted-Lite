"""Offline checks for code that must stay stable during refactoring."""

import asyncio
import json
import io
import re
import tempfile
import unittest
import requests
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aggregator import TelegramAggregator
from post_database import (
    PostStore, StoredPost, cleanup_expired_posts, connect_database, initialize_database,
)
from preview_service import PreviewRequestHandler, PreviewService, preview_post, preview_text_html
from Meta.Prosmotr import EMPTY_TEXT_PLACEHOLDER, normalize_post, render_page
from stores import ChannelStore, EnvironmentStore, PromptStore, StatisticsStore, SubscriberStore
from ai_services import GroqAPIError, GroqHandler, GroqRateLimitError, TavilyHandler
from in_memory_queue import FifoPostQueue
from telegram_bot import MAX_MEDIA_GROUP_BYTES, MEDIA_UPLOAD_TIMEOUT, TelegramBotPublisher
from telegram_login import ensure_telegram_login
from telethon.errors import SessionPasswordNeededError
from utils import markdown_to_telegram_html


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def test_subscriber_delivery_toggle_is_persisted(self):
        file = self.path / 'subscribers.json'
        store = SubscriberStore(file)
        self.assertTrue(store.add(123))
        self.assertTrue(store.is_enabled(123))
        self.assertTrue(store.set_enabled(123, False))
        self.assertEqual(SubscriberStore(file).enabled_user_ids(), set())

    def test_channel_can_only_belong_to_one_category(self):
        file = self.path / 'channels.json'
        store = ChannelStore(file)
        store.add(ChannelStore.FILTERED, '@example_channel')
        store.add(ChannelStore.UNFILTERED, '@example_channel')
        self.assertNotIn('@example_channel', store.list_channels(ChannelStore.FILTERED))
        self.assertIn('@example_channel', store.list_channels(ChannelStore.UNFILTERED))

    def test_channel_username_is_case_insensitive(self):
        file = self.path / 'channels.json'
        store = ChannelStore(file)
        store.add(ChannelStore.FILTERED, '@RetailRus')
        self.assertIn('@retailrus', store.list_channels(ChannelStore.FILTERED))
        self.assertEqual(store.category_for('@RETAILRUS'), ChannelStore.FILTERED)

    def test_channel_id_mapping_works_without_telegram_username(self):
        store = ChannelStore(self.path / 'channels.json')
        store.add(ChannelStore.UNFILTERED, '@memachh')
        aggregator = object.__new__(TelegramAggregator)
        aggregator.channels = store
        aggregator.channel_usernames_by_chat_id = {-1001750716447: '@memachh'}
        message = SimpleNamespace(chat_id=-1001750716447)
        chat = SimpleNamespace(id=1750716447, username=None)

        self.assertEqual(
            aggregator.configured_channel_username(message, chat), '@memachh',
        )

    def test_prompt_requires_message_placeholder(self):
        store = PromptStore(self.path / 'prompts.json')
        with self.assertRaises(ValueError):
            store.set(PromptStore.REWRITE, 'Перепиши текст')
        store.set(PromptStore.REWRITE, 'Перепиши: {message_text}')
        self.assertEqual(json.loads(store.path.read_text(encoding='utf-8'))['rewrite'], 'Перепиши: {message_text}')

    def test_social_prompts_have_shortening_defaults_and_persist(self):
        path = self.path / 'prompts.json'
        store = PromptStore(path)
        self.assertIn('Сократи', store.get(PromptStore.INSTAGRAM))
        self.assertIn('{message_text}', store.get(PromptStore.THREADS))
        store.set(PromptStore.INSTAGRAM, 'Сожми для Instagram: {message_text}')
        store.set(PromptStore.THREADS, 'Сожми для Threads: {message_text}')
        reopened = PromptStore(path)
        self.assertEqual(reopened.get(PromptStore.INSTAGRAM), 'Сожми для Instagram: {message_text}')
        self.assertEqual(reopened.get(PromptStore.THREADS), 'Сожми для Threads: {message_text}')

    def test_tiktok_image_prompt_uses_visual_placeholder_and_persists(self):
        path = self.path / 'prompts.json'
        store = PromptStore(path)
        self.assertIn('{visual}', store.get(PromptStore.TIKTOK_IMAGE))
        with self.assertRaisesRegex(ValueError, r'\{visual\}'):
            store.set(PromptStore.TIKTOK_IMAGE, 'Создай изображение по {message_text}')
        store.set(PromptStore.TIKTOK_IMAGE, 'Создай промпт по описанию: {visual}')
        reopened = PromptStore(path)
        self.assertEqual(
            reopened.get(PromptStore.TIKTOK_IMAGE),
            'Создай промпт по описанию: {visual}',
        )

    def test_tiktok_visual_prompt_uses_post_placeholder_and_persists(self):
        path = self.path / 'prompts.json'
        store = PromptStore(path)
        self.assertIn('{message_text}', store.get(PromptStore.TIKTOK_VISUAL))
        store.set(PromptStore.TIKTOK_VISUAL, 'Составь сценарий по посту: {message_text}')
        reopened = PromptStore(path)
        self.assertEqual(
            reopened.get(PromptStore.TIKTOK_VISUAL),
            'Составь сценарий по посту: {message_text}',
        )

    def test_prompt_store_reloads_external_edits_without_restart(self):
        store = PromptStore(self.path / 'prompts.json')
        store.set(PromptStore.TIKTOK_VISUAL, 'Старый промпт: {message_text}')
        data = json.loads(store.path.read_text(encoding='utf-8'))
        data[PromptStore.TIKTOK_VISUAL] = 'Новый промпт: {message_text}'
        store.path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')

        self.assertEqual(store.get(PromptStore.TIKTOK_VISUAL), 'Новый промпт: {message_text}')

    def test_statistics_are_persisted_and_can_be_reset(self):
        file = self.path / 'stats.json'
        stats = StatisticsStore(file)
        stats.increment('published')
        self.assertEqual(StatisticsStore(file).stats['published'], 1)
        stats.reset()
        self.assertEqual(stats.stats, {'rejected': 0, 'edited': 0, 'published': 0, 'checked': 0})

    def test_environment_value_is_saved_and_reloaded(self):
        file = self.path / '.env'
        file.write_text('PUBLIC_VALUE=old\nAPI_TOKEN=secret\n', encoding='utf-8')
        environment = EnvironmentStore(file)
        self.assertEqual(environment.display_value('API_TOKEN'), '••••••••')
        environment.set('PUBLIC_VALUE', 'new value')
        self.assertEqual(EnvironmentStore(file).values['PUBLIC_VALUE'], 'new value')


class PromptTelegramTests(unittest.IsolatedAsyncioTestCase):
    async def test_updates_keep_connection_and_ask_telegram_to_wait(self):
        publisher = TelegramBotPublisher('test-token', 123)
        response = MagicMock()
        response.json.return_value = {'ok': True, 'result': [{'update_id': 10}]}
        with patch.object(publisher._update_session, 'get', return_value=response) as get:
            self.assertEqual(await publisher.get_updates(None), [{'update_id': 10}])
            await publisher.get_updates(11)
        first, second = [call.kwargs['params'] for call in get.call_args_list]
        self.assertGreater(first['timeout'], 0)
        self.assertNotIn('offset', first)
        self.assertEqual(second['offset'], 11)

    def test_interactive_posts_reuse_worker_session(self):
        publisher = TelegramBotPublisher('test-token', 123)
        with patch('telegram_bot.requests.Session') as create:
            publisher._post_interactive('https://api.telegram.org/test')
            publisher._post_interactive('https://api.telegram.org/test', timeout=20)
        create.assert_called_once_with()
        first, second = create.return_value.post.call_args_list
        self.assertEqual(first.kwargs['timeout'], (8, 15))
        self.assertEqual(second.kwargs['timeout'], 20)

    async def test_long_prompt_menu_is_short_and_has_download_button(self):
        publisher = TelegramBotPublisher('test-token', 123)
        response = SimpleNamespace(raise_for_status=MagicMock())
        prompt = ('Подробная инструкция.\n' * 300) + '{message_text}'

        with patch.object(publisher, '_post_interactive', return_value=response) as post:
            sent = await publisher.send_prompts_menu(123, PromptStore.TIKTOK_VISUAL, prompt)

        self.assertTrue(sent)
        payload = post.call_args.kwargs['data']
        self.assertLess(len(payload['text']), 4096)
        markup = json.loads(payload['reply_markup'])
        self.assertEqual(
            markup['inline_keyboard'][1][0]['callback_data'],
            f'prompt:download:{PromptStore.TIKTOK_VISUAL}',
        )
        self.assertIn('показана часть', payload['text'])

    async def test_prompt_can_be_sent_as_a_downloadable_utf8_file(self):
        publisher = TelegramBotPublisher('test-token', 123)
        response = SimpleNamespace(raise_for_status=MagicMock())
        prompt = 'Первая строка\nВторая строка: {message_text}'

        with patch('telegram_bot.requests.post', return_value=response) as post:
            sent = await publisher.send_prompt_document(123, PromptStore.TIKTOK_VISUAL, prompt)

        self.assertTrue(sent)
        filename, stream, content_type = post.call_args.kwargs['files']['document']
        self.assertEqual(filename, 'tiktok_visual.txt')
        self.assertEqual(stream.read().decode('utf-8'), prompt)
        self.assertEqual(content_type, 'text/plain')

    async def test_uploaded_txt_is_downloaded_and_decoded_as_utf8(self):
        publisher = TelegramBotPublisher('test-token', 123)
        file_info = SimpleNamespace(
            raise_for_status=MagicMock(),
            json=MagicMock(return_value={'ok': True, 'result': {'file_path': 'documents/prompt.txt'}}),
        )
        file_body = SimpleNamespace(
            raise_for_status=MagicMock(), headers={},
            iter_content=MagicMock(return_value=[b'\xef\xbb\xbf\xd0\x9f\xd1\x80\xd0\xbe', b'\xd0\xbc\xd0\xbf\xd1\x82']),
            close=MagicMock(),
        )

        with patch('telegram_bot.requests.get', side_effect=[file_info, file_body]) as get:
            prompt = await publisher.download_text_document({
                'file_name': 'VISUAL.TXT', 'file_id': 'file-id', 'file_size': 20,
            })

        self.assertEqual(prompt, 'Промпт')
        self.assertEqual(get.call_count, 2)
        file_body.close.assert_called_once()

    async def test_download_button_sends_the_complete_current_prompt(self):
        with tempfile.TemporaryDirectory() as directory:
            aggregator = object.__new__(TelegramAggregator)
            aggregator.prompts = PromptStore(Path(directory) / 'prompts.json')
            aggregator.prompts.set(PromptStore.TIKTOK_VISUAL, 'Полный промпт: {message_text}')
            aggregator.pending_preview_profile_fields = {}
            aggregator.subscribers = SimpleNamespace(is_subscribed=lambda _user_id: True)
            aggregator.publisher = SimpleNamespace(
                answer_callback_query=AsyncMock(),
                send_prompt_document=AsyncMock(return_value=True),
            )

            await aggregator.handle_bot_update({'callback_query': {
                'id': 'callback-id', 'from': {'id': 123},
                'data': f'prompt:download:{PromptStore.TIKTOK_VISUAL}',
            }})
            await asyncio.sleep(0)

            aggregator.publisher.send_prompt_document.assert_awaited_once_with(
                123, PromptStore.TIKTOK_VISUAL, 'Полный промпт: {message_text}',
            )
            aggregator.publisher.answer_callback_query.assert_awaited_once_with('callback-id')

    async def test_prompt_document_is_saved_and_invalid_prompt_keeps_edit_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            aggregator = object.__new__(TelegramAggregator)
            aggregator.prompts = PromptStore(Path(directory) / 'prompts.json')
            aggregator.pending_prompt_categories = {123: PromptStore.TIKTOK_VISUAL}
            aggregator.pending_preview_profile_fields = {}
            aggregator.pending_environment_keys = {}
            aggregator.waiting_for_password = set()
            aggregator.subscribers = SimpleNamespace(is_subscribed=lambda _user_id: True)
            aggregator.publisher = SimpleNamespace(
                download_text_document=AsyncMock(return_value='Новый сценарий: {message_text}'),
                send_message=AsyncMock(),
                send_prompts_menu=AsyncMock(),
            )

            await aggregator.handle_bot_update({'message': {
                'from': {'id': 123},
                'document': {'file_name': 'visual.txt', 'file_id': 'file-id'},
            }})

            self.assertEqual(
                aggregator.prompts.get(PromptStore.TIKTOK_VISUAL),
                'Новый сценарий: {message_text}',
            )
            self.assertNotIn(123, aggregator.pending_prompt_categories)

            aggregator.pending_prompt_categories[123] = PromptStore.TIKTOK_VISUAL
            await aggregator.handle_bot_update({'message': {
                'from': {'id': 123}, 'text': 'Промпт без обязательной переменной',
            }})
            self.assertEqual(aggregator.pending_prompt_categories[123], PromptStore.TIKTOK_VISUAL)
            self.assertIn('{message_text}', aggregator.prompts.get(PromptStore.TIKTOK_VISUAL))

class FormattingTests(unittest.TestCase):
    def test_markdown_is_converted_without_leaking_html(self):
        text = 'Ссылка: [сайт](https://example.com?a=1&b=2) и **важно** <тег>'
        self.assertEqual(
            markdown_to_telegram_html(text),
            'Ссылка: <a href="https://example.com?a=1&amp;b=2">сайт</a> и <b>важно</b> &lt;тег&gt;',
        )


class GroqRequestTests(unittest.IsolatedAsyncioTestCase):
    async def test_rewrite_caps_output_tokens_for_a_telegram_caption(self):
        class Prompts:
            def get(self, _category):
                return 'Перепиши: {message_text}'

        class Response:
            status_code = 200
            text = ''

            def json(self):
                return {'choices': [{'message': {'content': 'Готово'}}]}

            def raise_for_status(self):
                return None

        calls = []

        def post(*_args, **kwargs):
            calls.append(kwargs)
            return Response()

        handler = GroqHandler('test-key', Prompts())
        with patch('ai_services.requests.post', side_effect=post):
            self.assertEqual(await handler.rewrite_message('Исходный текст'), 'Готово')

        self.assertEqual(calls[0]['json']['max_completion_tokens'], 400)

    async def test_tiktok_image_prompt_uses_the_editable_template(self):
        with tempfile.TemporaryDirectory() as directory:
            prompts = PromptStore(Path(directory) / 'prompts.json')
            prompts.set(PromptStore.TIKTOK_IMAGE, 'Составь image prompt: {visual}')
            handler = GroqHandler('test-key', prompts)
            handler._generate = AsyncMock(return_value='A vertical scene with a blue bicycle.')

            result = await handler.generate_tiktok_image_prompt('Синий велосипед на улице')

        self.assertEqual(result, 'A vertical scene with a blue bicycle.')
        handler._generate.assert_awaited_once_with(
            'Составь image prompt: Синий велосипед на улице',
            .25,
            max_completion_tokens=600,
        )

    async def test_tiktok_visual_planning_uses_the_editable_template(self):
        with tempfile.TemporaryDirectory() as directory:
            prompts = PromptStore(Path(directory) / 'prompts.json')
            prompts.set(PromptStore.TIKTOK_VISUAL, 'МОЙ СЦЕНАРИЙ: {message_text}')
            handler = GroqHandler('test-key', prompts)
            response = {
                'background_style': 'Журнальный коллаж',
                'color_palette': ['чёрный', 'жёлтый', 'белый'],
                'layout': 'Заголовок сверху, объект в центре',
                'cards': [{
                    'visual': 'Витрина и товар',
                    'text_elements': [{
                        'text': 'Новая коллекция', 'size': 'large',
                        'position': 'top', 'emphasis': 'bold',
                    }],
                    'emojis': [{'emoji': '✨', 'position': 'bottom-right'}],
                    'graphic_elements': [{'element': 'Жёлтая стрелка', 'position': 'слева'}],
                }],
            }
            handler._generate = AsyncMock(return_value=json.dumps(response, ensure_ascii=False))

            cards = await handler.generate_tiktok_visuals('Текст исходного поста')

        self.assertEqual(cards, response)
        handler._generate.assert_awaited_once_with(
            'МОЙ СЦЕНАРИЙ: Текст исходного поста',
            .45,
            max_completion_tokens=3000,
            response_format={'type': 'json_object'},
        )

    async def test_tiktok_visual_planning_preserves_headline_and_supporting_text_types(self):
        with tempfile.TemporaryDirectory() as directory:
            prompts = PromptStore(Path(directory) / 'prompts.json')
            handler = GroqHandler('test-key', prompts)
            response = {
                'cards': [{
                    'visual': 'Серый кот на светлом фоне.',
                    'text_elements': [
                        {'type': 'supporting_text', 'text': 'Без 10-часовых смен'},
                        {'type': 'headline', 'text': 'Как стать продуктивнее?'},
                    ],
                }],
            }
            handler._generate = AsyncMock(return_value=json.dumps(response, ensure_ascii=False))

            cards = await handler.generate_tiktok_visuals('Текст исходного поста')

        elements = cards['cards'][0]['text_elements']
        self.assertEqual([item['type'] for item in elements], ['supporting_text', 'headline'])
        self.assertEqual([item['text'] for item in elements], [
            'Без 10-часовых смен', 'Как стать продуктивнее?',
        ])

    async def test_groq_rate_limit_returns_retry_wait_instead_of_generic_error(self):
        with tempfile.TemporaryDirectory() as directory:
            handler = GroqHandler('test-key', PromptStore(Path(directory) / 'prompts.json'))
            limited = MagicMock(status_code=429, headers={'retry-after': '3'})
            with patch('ai_services.requests.post', side_effect=[limited, limited]), \
                    patch('ai_services.asyncio.sleep', new_callable=AsyncMock):
                with self.assertRaises(GroqRateLimitError) as raised:
                    await handler._generate('JSON test', 0, response_format={'type': 'json_object'})

        self.assertEqual(raised.exception.retry_after, 3)
        self.assertIn('3 сек.', raised.exception.user_message)
        self.assertEqual(raised.exception.http_status, 429)

    async def test_groq_auth_error_is_actionable_without_exposing_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            handler = GroqHandler('test-key', PromptStore(Path(directory) / 'prompts.json'))
            rejected = MagicMock(status_code=401, headers={})
            rejected.raise_for_status.side_effect = requests.HTTPError('401 Client Error: Unauthorized')
            with patch('ai_services.requests.post', return_value=rejected):
                with self.assertRaises(GroqAPIError) as raised:
                    await handler._generate('test', 0)

        self.assertIn('GROQ_API_KEY', raised.exception.user_message)

    async def test_groq_uses_backup_key_when_primary_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            handler = GroqHandler('primary-key', PromptStore(Path(directory) / 'prompts.json'))
            handler.backup_api_key = 'backup-key'
            rejected = MagicMock(status_code=401, headers={})
            accepted = MagicMock(status_code=200, headers={})
            accepted.json.return_value = {'choices': [{'message': {'content': 'Готово'}}]}
            accepted.raise_for_status.return_value = None
            calls = []

            def post(*_args, **kwargs):
                calls.append(kwargs)
                return rejected if len(calls) == 1 else accepted

            with patch('ai_services.requests.post', side_effect=post):
                result = await handler._generate('test', 0)

        self.assertEqual(result, 'Готово')
        self.assertEqual([call['headers']['Authorization'] for call in calls], [
            'Bearer primary-key', 'Bearer backup-key',
        ])

    async def test_groq_tries_backup_key_before_pausing_on_primary_rate_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            handler = GroqHandler('primary-key', PromptStore(Path(directory) / 'prompts.json'))
            handler.backup_api_key = 'backup-key'
            limited = MagicMock(status_code=429, headers={'retry-after': '3'})
            accepted = MagicMock(status_code=200, headers={})
            accepted.json.return_value = {'choices': [{'message': {'content': 'Готово'}}]}
            accepted.raise_for_status.return_value = None
            calls = []

            def post(*_args, **kwargs):
                calls.append(kwargs)
                return limited if len(calls) == 1 else accepted

            with patch('ai_services.requests.post', side_effect=post):
                result = await handler._generate('test', 0)

        self.assertEqual(result, 'Готово')
        self.assertEqual([call['headers']['Authorization'] for call in calls], [
            'Bearer primary-key', 'Bearer backup-key',
        ])


class FifoQueueTests(unittest.IsolatedAsyncioTestCase):
    async def test_posts_are_processed_in_arrival_order_and_deduplicated(self):
        queue = FifoPostQueue()
        chat = object()
        self.assertTrue(queue.enqueue(-1001, 'first', '@example', ['first-message'], chat))
        self.assertTrue(queue.enqueue(-1001, 'second', '@example', ['second-message'], chat))
        self.assertFalse(queue.enqueue(-1001, 'first', '@example', ['first-message'], chat))

        first = await queue.get()
        queue.task_done()
        second = await queue.get()
        queue.task_done()

        self.assertEqual(first.group_key, 'first')
        self.assertEqual(second.group_key, 'second')
        self.assertEqual(queue.pending_count(), 0)


class PostDatabaseSchemaTests(unittest.TestCase):
    def test_schema_cleans_completed_and_expired_posts_with_related_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'ghosted.db'
            initialize_database(database)
            connection = connect_database(database)
            self.addCleanup(connection.close)

            connection.execute(
                """
                INSERT INTO posts (
                    token, user_id, text, source_link, status, created_at
                )
                VALUES
                    ('fresh', 1, 'fresh text', 'https://t.me/source/1', 'pending', datetime('now')),
                    ('old', 1, 'old text', 'https://t.me/source/2', 'pending', datetime('now', '-15 hours')),
                    ('published', 1, 'done text', 'https://t.me/source/3', 'published', datetime('now')),
                    ('rejected', 1, 'bad text', 'https://t.me/source/4', 'rejected', datetime('now'))
                """
            )
            connection.execute(
                "INSERT INTO post_media (post_token, position, media_type, file_id) VALUES ('old', 0, 'photo', 'photo-file')"
            )
            connection.execute(
                "INSERT INTO post_messages (post_token, message_id) VALUES ('old', 101)"
            )

            self.assertEqual(cleanup_expired_posts(connection), 3)
            remaining_tokens = [
                row['token']
                for row in connection.execute('SELECT token FROM posts ORDER BY token')
            ]
            self.assertEqual(remaining_tokens, ['fresh'])
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM post_media').fetchone()[0], 0)
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM post_messages').fetchone()[0], 0)

    def test_post_store_round_trips_action_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            store = PostStore(Path(directory) / 'ghosted.db')
            store.save(StoredPost.from_action_payload(
                token='token-1',
                post_text='Prepared text',
                source_link='https://t.me/source/10',
                user_id=123,
                media_reference={
                    'items': [
                        {
                            'type': 'video',
                            'file_id': 'video-file',
                            'width': 1080,
                            'height': 1920,
                            'duration': 12,
                        },
                        {'type': 'photo', 'file_id': 'photo-file'},
                    ],
                    'message_ids': [501, 502],
                },
                source_channel='@source',
                source_message_id=10,
                source_group_id='album-1',
            ))

            payload = store.get('token-1')

            self.assertEqual(payload['text'], 'Prepared text')
            self.assertEqual(payload['source_link'], 'https://t.me/source/10')
            self.assertEqual(payload['user_id'], 123)
            self.assertEqual(payload['message_ids'], [501, 502])
            self.assertEqual(payload['source_channel'], '@source')
            self.assertEqual(payload['source_message_id'], 10)
            self.assertEqual(payload['source_group_id'], 'album-1')
            self.assertEqual(payload['media_reference']['items'][0]['type'], 'video')
            self.assertEqual(payload['media_reference']['items'][0]['file_id'], 'video-file')
            self.assertEqual(payload['media_reference']['items'][0]['width'], 1080)
            self.assertEqual(payload['media_reference']['items'][1], {
                'type': 'photo',
                'file_id': 'photo-file',
            })

    def test_post_store_deletes_and_cleans_completed_posts(self):
        with tempfile.TemporaryDirectory() as directory:
            store = PostStore(Path(directory) / 'ghosted.db')
            store.save(StoredPost.from_action_payload(
                token='delete-me',
                post_text='Text',
                source_link='https://t.me/source/1',
                user_id=123,
            ))
            self.assertIsNotNone(store.get('delete-me'))
            self.assertTrue(store.delete('delete-me'))
            self.assertIsNone(store.get('delete-me'))

            store.save(StoredPost.from_action_payload(
                token='publish-me',
                post_text='Text',
                source_link='https://t.me/source/2',
                user_id=123,
            ))
            self.assertTrue(store.mark_completed('publish-me', 'published'))
            self.assertEqual(store.cleanup(), 1)
            self.assertIsNone(store.get('publish-me'))


class AggregatorPostStoreTests(unittest.TestCase):
    def test_saved_post_survives_without_editable_posts_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            aggregator = object.__new__(TelegramAggregator)
            aggregator.post_store = PostStore(Path(directory) / 'ghosted.db')
            aggregator.editable_posts = {}
            aggregator.post_store.save(StoredPost.from_action_payload(
                token='token-1',
                post_text='Prepared text',
                source_link='https://t.me/source/1',
                user_id=123,
            ))

            self.assertEqual(aggregator.get_saved_post('token-1')['text'], 'Prepared text')

    def test_saved_post_keeps_live_source_media_when_available(self):
        with tempfile.TemporaryDirectory() as directory:
            source_media = [object()]
            aggregator = object.__new__(TelegramAggregator)
            aggregator.post_store = PostStore(Path(directory) / 'ghosted.db')
            aggregator.editable_posts = {'token-1': {'source_media': source_media}}
            aggregator.post_store.save(StoredPost.from_action_payload(
                token='token-1',
                post_text='Prepared text',
                source_link='https://t.me/source/1',
                user_id=123,
            ))

            self.assertIs(aggregator.get_saved_post('token-1')['source_media'], source_media)


class PublishMediaRestoreTests(unittest.IsolatedAsyncioTestCase):
    async def test_publish_restores_single_source_media_after_restart(self):
        media = object()
        sent = {}
        test_case = self

        class Client:
            async def get_entity(self, channel):
                test_case.assertEqual(channel, '@source')
                return 'chat'

            async def get_messages(self, chat, ids):
                test_case.assertEqual(chat, 'chat')
                test_case.assertEqual(ids, 10)
                return SimpleNamespace(media=media)

            async def send_file(self, channel, source_media, caption, **kwargs):
                sent['file'] = (channel, source_media, caption, kwargs)

            async def send_message(self, *_args, **_kwargs):
                raise AssertionError('media post should not fall back to text')

        aggregator = object.__new__(TelegramAggregator)
        aggregator.client = Client()
        aggregator.channels = SimpleNamespace(publish_channel='@publish')

        await aggregator.publish_post({
            'text': 'Prepared text',
            'source_channel': '@source',
            'source_message_id': 10,
        })

        self.assertEqual(sent['file'], ('@publish', [media], 'Prepared text', {'parse_mode': None}))

    async def test_publish_restores_album_source_media_after_restart(self):
        first_media = object()
        second_media = object()
        sent = {}
        test_case = self

        class Client:
            async def get_entity(self, _channel):
                return 'chat'

            async def get_messages(self, chat, limit, max_id):
                test_case.assertEqual(chat, 'chat')
                test_case.assertEqual(limit, 20)
                test_case.assertEqual(max_id, 52)
                return [
                    SimpleNamespace(id=53, grouped_id=999, media=object()),
                    SimpleNamespace(id=52, grouped_id=123, media=second_media),
                    SimpleNamespace(id=51, grouped_id=123, media=first_media),
                ]

            async def send_file(self, channel, source_media, caption, **kwargs):
                sent['file'] = (channel, source_media, caption, kwargs)

            async def send_message(self, *_args, **_kwargs):
                raise AssertionError('album post should not fall back to text')

        aggregator = object.__new__(TelegramAggregator)
        aggregator.client = Client()
        aggregator.channels = SimpleNamespace(publish_channel='@publish')

        await aggregator.publish_post({
            'text': 'Album text',
            'source_channel': '@source',
            'source_message_id': 42,
            'source_group_id': '123',
        })

        self.assertEqual(sent['file'], ('@publish', [first_media, second_media], 'Album text', {'parse_mode': None}))

    async def test_publish_sends_long_text_before_media_without_caption_overflow(self):
        media = object()
        calls = []

        class Client:
            async def send_message(self, channel, text, **kwargs):
                calls.append(('message', channel, text, kwargs))

            async def send_file(self, channel, source_media, caption, **kwargs):
                calls.append(('file', channel, source_media, caption, kwargs))

        aggregator = object.__new__(TelegramAggregator)
        aggregator.client = Client()
        aggregator.channels = SimpleNamespace(publish_channel='@publish')

        await aggregator.publish_post({
            'text': 'x' * 1025,
            'source_media': [media],
        })

        self.assertEqual(calls[0], (
            'message', '@publish', 'x' * 1025,
            {'link_preview': False, 'parse_mode': None},
        ))
        self.assertEqual(calls[1], (
            'file', '@publish', [media], '',
            {'parse_mode': None},
        ))


class WatchdogCursorTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_channel_list_yields_to_other_tasks(self):
        aggregator = TelegramAggregator.__new__(TelegramAggregator)
        aggregator.monitored_channel_usernames = MagicMock(
            side_effect=[[], AssertionError('The empty iteration must sleep')]
        )
        aggregator.check_channel_head = AsyncMock()
        with patch('aggregator.asyncio.sleep', side_effect=asyncio.CancelledError) as sleep:
            with self.assertRaises(asyncio.CancelledError):
                await aggregator.watch_channel_heads()
        sleep.assert_awaited_once_with(aggregator.CHANNEL_WATCH_INTERVAL_SECONDS)
        aggregator.check_channel_head.assert_not_called()

    def test_retry_attempts_have_a_hard_ceiling(self):
        self.assertTrue(TelegramAggregator.should_retry_attempt(4))
        self.assertFalse(TelegramAggregator.should_retry_attempt(5))

    async def test_watchdog_does_not_skip_unaccepted_post(self):
        """A rejected watchdog post must remain eligible for the next check."""
        message = SimpleNamespace(id=42, date=datetime.now(timezone.utc), grouped_id=None)

        class Client:
            async def get_entity(self, _username):
                return object()

            async def get_messages(self, _chat, limit):
                self.assertEqual(limit, 10)
                return [message]

        aggregator = object.__new__(TelegramAggregator)
        aggregator.client = Client()
        aggregator.channel_watch_chats = {}
        aggregator.channel_last_seen_ids = {'@retailrus': 41}
        aggregator.last_channel_watch_at = None
        aggregator.last_checked_channel = None
        aggregator.remember_monitored_chat = lambda *_args: None

        async def reject(*_args, **_kwargs):
            return False

        aggregator.enqueue_messages = reject
        await aggregator.check_channel_head('@retailrus')
        self.assertEqual(aggregator.channel_last_seen_ids['@retailrus'], 41)

class MediaDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_visual_attachments_are_sent_in_one_media_group(self):
        """Several photos/videos must stay together in one native Telegram post."""
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / 'clip.mp4'
            second = Path(directory) / 'photo.jpg'
            first.write_bytes(b'video bytes')
            second.write_bytes(b'other bytes')
            publisher = TelegramBotPublisher('test-token', 123)
            calls = []

            class Response:
                status_code = 200
                text = ''

                def __init__(self, message_id):
                    self.message_id = message_id

                def json(self):
                    return {'result': [
                        {'message_id': 1, 'video': {'file_id': 'file-1'}},
                        {'message_id': 2, 'photo': [{'file_id': 'file-2', 'width': 720, 'height': 1280}]},
                    ]}

            def post(url, **kwargs):
                calls.append((url, kwargs))
                return Response(len(calls))

            with patch('telegram_bot.requests.post', side_effect=post):
                success, reference = await publisher._send_with_media_result(
                    'Текст', [first, second], 123,
                    [{'width': 1920, 'height': 1080, 'duration': 20}, {}],
                )

            self.assertTrue(success)
            self.assertEqual([url.rsplit('/', 1)[-1] for url, _ in calls], ['sendMediaGroup'])
            self.assertEqual(calls[0][1]['timeout'], MEDIA_UPLOAD_TIMEOUT)
            sent_media = json.loads(calls[0][1]['data']['media'])
            self.assertEqual(sent_media[0]['width'], 1920)
            self.assertEqual(sent_media[0]['height'], 1080)
            self.assertEqual(sent_media[0]['duration'], 20)
            self.assertEqual(reference['message_ids'], [1, 2])
            self.assertEqual([item['file_id'] for item in reference['items']], ['file-1', 'file-2'])
            self.assertEqual(reference['items'][1]['width'], 720)
            self.assertEqual(reference['items'][1]['height'], 1280)

    async def test_more_than_ten_attachments_are_split_without_loss(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = []
            for index in range(13):
                path = Path(directory) / f'photo-{index}.jpg'
                path.write_bytes(b'image')
                paths.append(path)
            publisher = TelegramBotPublisher('test-token', 123)
            calls = []

            class Response:
                status_code = 200
                text = ''

                def __init__(self, result):
                    self.result = result

                def json(self):
                    return {'result': self.result}

            def post(url, **kwargs):
                calls.append((url, kwargs))
                media = json.loads(kwargs['data']['media'])
                start = sum(len(json.loads(call[1]['data']['media'])) for call in calls[:-1])
                result = [
                    {'message_id': start + index + 1, 'photo': [{'file_id': f'file-{start + index + 1}'}]}
                    for index in range(len(media))
                ]
                return Response(result)

            with patch('telegram_bot.requests.post', side_effect=post):
                success, reference = await publisher._send_with_media_result('Текст', paths, 123)

            self.assertTrue(success)
            self.assertEqual([url.rsplit('/', 1)[-1] for url, _ in calls], ['sendMediaGroup', 'sendMediaGroup'])
            self.assertEqual([len(json.loads(call[1]['data']['media'])) for call in calls], [10, 3])
            self.assertEqual(len(reference['items']), 13)

    def test_large_videos_are_split_before_telegram_rejects_the_request(self):
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / 'first.mp4'
            second = Path(directory) / 'second.mp4'
            first.write_bytes(b'x' * (MAX_MEDIA_GROUP_BYTES // 2 + 1))
            second.write_bytes(b'x' * (MAX_MEDIA_GROUP_BYTES // 2 + 1))

            batches = list(TelegramBotPublisher._visual_media_batches([first, second], ['video', 'video']))

            self.assertEqual([[path.name for path in paths] for paths, _ in batches], [['first.mp4'], ['second.mp4']])

class TelegramQRLoginTests(unittest.IsolatedAsyncioTestCase):
    async def test_authorized_session_does_not_request_new_login(self):
        client = SimpleNamespace(
            connect=AsyncMock(),
            is_user_authorized=AsyncMock(return_value=True),
            qr_login=AsyncMock(),
        )
        await ensure_telegram_login(client)
        client.qr_login.assert_not_awaited()

    async def test_expired_qr_is_replaced_and_login_completes(self):
        first = SimpleNamespace(url='tg://login?token=first', wait=AsyncMock(side_effect=asyncio.TimeoutError))
        second = SimpleNamespace(url='tg://login?token=second', wait=AsyncMock())
        client = SimpleNamespace(
            connect=AsyncMock(),
            is_user_authorized=AsyncMock(return_value=False),
            qr_login=AsyncMock(side_effect=[first, second]),
        )
        with redirect_stdout(io.StringIO()) as output:
            await ensure_telegram_login(client)
        self.assertEqual(client.qr_login.await_count, 2)
        self.assertIn('Вход в Telegram выполнен', output.getvalue())

    async def test_two_step_password_is_requested_after_scanning(self):
        login = SimpleNamespace(
            url='tg://login?token=test',
            wait=AsyncMock(side_effect=SessionPasswordNeededError(request=None)),
        )
        client = SimpleNamespace(
            connect=AsyncMock(),
            is_user_authorized=AsyncMock(return_value=False),
            qr_login=AsyncMock(return_value=login),
            sign_in=AsyncMock(),
        )
        with redirect_stdout(io.StringIO()), patch('telegram_login.getpass.getpass', return_value='secret'):
            await ensure_telegram_login(client)
        client.sign_in.assert_awaited_once_with(password='secret')


class PreviewContentTests(unittest.TestCase):
    def test_tiktok_text_overlay_pipeline_uses_image_aware_layout(self):
        page = render_page(preview_post({'text': 'Тестовая карточка'}, 'a' * 32))
        for expected in (
            'data-tk-image-copy', 'data-tk-preferred-position', 'function chooseTextPlacement',
            'getImageData(0, 0, canvas.width, canvas.height)', 'tk-copy-dark',
            'tk-copy-panel', 'tk-copy-title', 'tk-copy-subtitle',
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, page)
        self.assertNotIn('tk-text-zone', page)

    def test_tiktok_overlay_moves_headline_ahead_of_earlier_supporting_text(self):
        page = render_page(preview_post({'text': 'Тестовая карточка'}, 'a' * 32))
        self.assertIn("item.type === 'headline'", page)
        self.assertIn("item.type === 'supporting_text'", page)
        self.assertIn('items[titleIndex], ...items.filter((_item, index) => index !== titleIndex)', page)
        self.assertIn("headlineIndex >= 0 ? headlineIndex", page)

    def test_tiktok_overlay_retains_legacy_large_title_fallback(self):
        page = render_page(preview_post({'text': 'Тестовая карточка'}, 'a' * 32))
        self.assertIn("item.size === 'large'", page)
        self.assertIn('headlineIndex >= 0 ? headlineIndex : legacyTitleIndex >= 0 ? legacyTitleIndex : 0', page)

    def test_tiktok_overlay_uses_first_item_when_type_and_size_are_missing(self):
        page = render_page(preview_post({'text': 'Тестовая карточка'}, 'a' * 32))
        self.assertIn('legacyTitleIndex >= 0 ? legacyTitleIndex : 0', page)
        self.assertIn("index === 0 ? 'tk-copy-title' : 'tk-copy-subtitle'", page)

    def test_album_dimensions_survive_preview_normalization(self):
        post = preview_post({'text': 'Альбом', 'media_reference': {'items': [
            {'type': 'photo', 'width': 720, 'height': 1280},
            {'type': 'photo', 'width': 1920, 'height': 1080},
            {'type': 'video', 'width': 1080, 'height': 1920},
        ]}}, 'a' * 32)
        self.assertEqual([(item['width'], item['height']) for item in post['media']],
                         [(720, 1280), (1920, 1080), (1080, 1920)])
        page = render_page(post)
        self.assertIn('function telegramAlbumLayout(', page)
        self.assertIn('document.addEventListener("load", learnMediaSize, true)', page)
        self.assertIn('document.addEventListener("loadedmetadata", learnMediaSize, true)', page)
        self.assertNotIn('grid-column: span', page)

    def test_old_album_without_dimensions_can_still_render(self):
        post = preview_post({'text': 'Старый альбом', 'media_reference': {'items': [
            {'type': 'photo'}, {'type': 'photo'}, {'type': 'photo'},
        ]}}, 'a' * 32)
        self.assertEqual(len(post['media']), 3)
        self.assertTrue(all(item['width'] == 0 and item['height'] == 0 for item in post['media']))
        self.assertIn('naturalWidth', render_page(post))

    def test_preview_uses_bot_bold_and_link_formatting_without_raw_html(self):
        text = '**Жером Мази** — [**работа**](https://example.com/?x=1&y=2)\n@retailrus'
        rendered = preview_text_html(text)
        self.assertIn('<b>Жером Мази</b>', rendered)
        self.assertIn('href="https://example.com/?x=1&amp;y=2"', rendered)
        self.assertIn('<b>работа</b></a>', rendered)
        self.assertIn('href="https://t.me/retailrus"', rendered)
        self.assertNotIn('**', rendered)
        self.assertEqual(preview_post({'text': text}, 'a' * 32)['telegram_html'], rendered)
        self.assertEqual(preview_text_html('<script>alert(1)</script>'),
                         '&lt;script&gt;alert(1)&lt;/script&gt;')
        self.assertNotIn('<a ', preview_text_html('[bad](javascript:alert(1))'))
        self.assertNotIn('<a ', preview_text_html('name@example.com'))

    def test_video_is_mapped_to_private_media_and_poster_urls(self):
        token = 'b' * 32
        post = preview_post({'text': '**Видео**', 'media_reference': {'items': [
            {'type': 'photo', 'file_id': 'photo'}, {'type': 'video', 'file_id': 'clip'},
        ]}}, token)
        self.assertEqual(post['media'][1]['type'], 'video')
        self.assertEqual(post['media'][1]['source'], f'/preview/{token}/media/1')
        self.assertEqual(post['media'][1]['poster'], f'/preview/{token}/poster/1')

    def test_telegram_preview_has_no_fabricated_metadata_or_in_post_header(self):
        page = render_page(preview_post({'text': 'Пост'}, 'a' * 32))
        telegram_renderer = page.split('function renderTelegram(post)', 1)[1].split(
            'function renderInstagram', 1,
        )[0]
        self.assertIn('telegram-content', telegram_renderer)
        self.assertLess(telegram_renderer.index('renderMedia('), telegram_renderer.index('renderText('))
        for obsolete in ('telegram-head', 'platform-label', 'renderAvatar', 'telegram-meta',
                         '12.4K', '14:28', '✓✓', 'renderPreviewWarnings'):
            self.assertNotIn(obsolete, telegram_renderer)

    def test_telegram_bubble_adapts_to_viewport_instead_of_screenshot_dimensions(self):
        page = render_page(preview_post({'text': 'Пост'}, 'a' * 32))
        self.assertIn('<body class="live-preview">', page)
        bubble = re.search(r'\.telegram-bubble \{([^}]+)\}', page).group(1)
        self.assertIn('width: 100%', bubble)
        self.assertIn('max-width: 36rem', bubble)
        media_bubble = re.search(r'\.telegram-bubble\.has-media \{([^}]+)\}', page).group(1)
        self.assertIn('max-width: 26rem', media_bubble)
        self.assertIn('border-radius: inherit', page)

    def test_long_caption_is_preserved_without_inner_scroll_or_helper_notes(self):
        caption = 'Абзац длинного поста.\n' * 200 + 'Последняя строка.'
        post = preview_post({'text': caption}, 'a' * 32)
        self.assertEqual(post['telegram_text'], caption)
        page = render_page(post)
        for obsolete in (
            '.long-text', '.very-long-text', 'text-fade-note',
            'Длинный текст: блок прокручивается внутри предпросмотра.',
            'Очень длинный текст ограничен внутренней прокруткой.',
        ):
            self.assertNotIn(obsolete, page)
        text_style = re.search(r'\.text \{([^}]+)\}', page).group(1)
        self.assertNotIn('max-height', text_style)
        self.assertNotRegex(text_style, r'overflow:\s*(auto|scroll|hidden)')
        self.assertIn('white-space: pre-wrap', text_style)

    def test_theme_is_initialized_before_page_content_and_toggle_is_available(self):
        page = render_page(preview_post({'text': 'Текст'}, 'a' * 32))
        self.assertLess(page.index('const themePreferenceKey'), page.index('<style>'))
        self.assertIn('id="theme-toggle"', page)
        self.assertIn('data-action="toggle-theme"', page)
        self.assertIn('aria-pressed="false"', page)
        self.assertIn('localStorage.setItem(themePreferenceKey, explicitTheme)', page)

    def test_theme_text_colors_have_readable_contrast(self):
        page = render_page(preview_post({'text': 'Текст'}, 'a' * 32))
        light_block = re.search(r':root \{([^}]+)\}', page).group(1)
        dark_block = re.search(r':root\[data-theme="dark"\] \{([^}]+)\}', page).group(1)

        def variables(block):
            return dict(re.findall(r'(--[\w-]+):\s*(#[0-9a-f]{6});', block))

        def luminance(color):
            channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
            linear = [value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4
                      for value in channels]
            return sum(value * weight for value, weight in zip(linear, (.2126, .7152, .0722)))

        light = variables(light_block)
        for name, palette in [('light', light), ('dark', {**light, **variables(dark_block)})]:
            pairs = [(text, background)
                     for text in ('--ink', '--muted', '--secondary-ink')
                     for background in ('--bg', '--surface', '--page-top')]
            pairs += [('--warning-ink', '--warning-bg'), ('--success-ink', '--success-bg'),
                      ('--primary-ink', '--primary-bg'),
                      ('--telegram-ink', '--telegram-bubble'),
                      ('--telegram-link', '--telegram-bubble')]
            for foreground, background in pairs:
                with self.subTest(theme=name, foreground=foreground, background=background):
                    values = sorted([luminance(palette[foreground]), luminance(palette[background])])
                    self.assertGreaterEqual((values[1] + .05) / (values[0] + .05), 4.5)

    def test_hidden_empty_versions_do_not_trigger_warnings(self):
        post = preview_post({'text': 'Текст для Telegram'}, 'a' * 32)
        self.assertFalse(post['preview_flags']['has_empty_text'])
        self.assertEqual(post['telegram_text'], 'Текст для Telegram')
        self.assertNotIn('Есть пустая версия текста, показан placeholder.', render_page(post))

    def test_photo_without_caption_does_not_gain_placeholder_text(self):
        post = preview_post({
            'text': '',
            'media_reference': {'items': [{'type': 'photo', 'file_id': 'photo'}]},
        }, 'a' * 32)
        self.assertEqual(post['telegram_text'], '')
        self.assertNotIn(EMPTY_TEXT_PLACEHOLDER, render_page(post))
        self.assertEqual(post['media_count'], 1)

    def test_album_keeps_every_photo_in_order_with_direct_urls(self):
        token = 'a' * 32
        post = preview_post({
            'text': 'Альбом',
            'media_reference': {'items': [
                {'type': 'photo', 'file_id': f'photo-{index}'} for index in range(15)
            ]},
        }, token)
        self.assertEqual(post['media_count'], 15)
        self.assertEqual(post['media_overflow_count'], 0)
        self.assertFalse(post['preview_flags']['media_was_limited'])
        self.assertEqual(
            [item['source'] for item in post['media']],
            [f'/preview/{token}/media/{index}' for index in range(15)],
        )

    def test_demo_still_has_placeholder_for_missing_editable_text(self):
        post = normalize_post({'telegram_text': ''})
        self.assertEqual(post['telegram_text'], EMPTY_TEXT_PLACEHOLDER)
        self.assertTrue(post['preview_flags']['has_empty_text'])

    def test_hidden_long_text_does_not_trigger_visible_warning(self):
        post = normalize_post({
            'telegram_text': 'Короткий текст',
            'instagram_text': 'a' * 1500,
            'available_networks': ['telegram'],
        })
        self.assertFalse(post['preview_flags']['has_very_long_text'])


class PreviewLinkTests(unittest.IsolatedAsyncioTestCase):
    def test_tiktok_visual_route_keeps_rich_plan_and_explains_rate_limit(self):
        from email.message import Message

        plan = {
            'background_style': 'Журнальная графика',
            'color_palette': ['чёрный', 'жёлтый', 'белый'],
            'layout': 'Заголовок сверху',
            'cards': [{'visual': 'Витрина', 'text_elements': [{'text': 'Новинка'}]}],
        }

        def make_handler(generator):
            handler = object.__new__(PreviewRequestHandler)
            handler.path = f"/preview/{'a' * 32}/tiktok-visuals"
            handler.headers = Message()
            handler.headers['Origin'] = 'https://preview.example'
            handler.headers['Content-Type'] = 'application/json'
            handler.headers['Content-Length'] = '2'
            handler.rfile = io.BytesIO(b'{}')
            handler.preview_base_url = 'https://preview.example'
            handler.post_store = SimpleNamespace(get=lambda _token: object())
            handler.tiktok_visual_generator = generator
            handler._reply = MagicMock()
            return handler

        success = make_handler(lambda _token: plan)
        success._tiktok_visuals()
        response_args = success._reply.call_args.args
        self.assertEqual(response_args[0], 200)
        self.assertEqual(json.loads(response_args[1]), plan)

        limited = make_handler(lambda _token: (_ for _ in ()).throw(GroqRateLimitError(4)))
        with patch('preview_service.logger.exception'):
            limited._tiktok_visuals()
        response_args = limited._reply.call_args.args
        self.assertEqual(response_args[0], 429)
        self.assertIn('4 сек.', json.loads(response_args[1])['error'])

    def test_cached_video_supports_head_ranges_cloning_and_access_expiration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = PostStore(root / 'posts.db')
            token, clone = 'e' * 32, 'f' * 32
            items = [{'type': 'video', 'file_id': 'clip'}]
            for key in (token, clone):
                store.save(StoredPost.from_action_payload(
                    key, '**Видео**', '', 123, media_reference={'items': items},
                ))
            service = PreviewService('https://preview.example', '127.0.0.1', 0, store,
                                     'http://127.0.0.1:8081', 'secret', root / 'media')
            data = b'0123456789abcdef'
            source = root / 'clip.mp4'
            source.write_bytes(data)
            with patch('preview_service.make_video_poster'):
                service.save_media(token, [source], items)
            (root / 'media' / token / '0.poster.jpg').write_bytes(b'poster')
            service.clone_media(token, clone)
            source.unlink()
            service.start()
            base = f'http://127.0.0.1:{service.server.server_port}/preview/'
            url = f'{base}{token}/media/0'
            try:
                with patch('preview_service.requests.get') as remote:
                    with urlopen(Request(url, method='HEAD')) as response:
                        self.assertEqual(response.headers['Content-Length'], str(len(data)))
                        self.assertEqual(response.headers['Content-Type'], 'video/mp4')
                        self.assertEqual(response.headers['Accept-Ranges'], 'bytes')
                        self.assertEqual(response.read(), b'')
                    for header, expected, content_range in [
                        ('bytes=2-5', b'2345', 'bytes 2-5/16'),
                        ('bytes=12-', b'cdef', 'bytes 12-15/16'),
                        ('bytes=-3', b'def', 'bytes 13-15/16'),
                        ('bytes=14-99', b'ef', 'bytes 14-15/16'),
                    ]:
                        with self.subTest(range=header), urlopen(Request(url, headers={'Range': header})) as response:
                            self.assertEqual(response.status, 206)
                            self.assertEqual(response.read(), expected)
                            self.assertEqual(response.headers['Content-Range'], content_range)
                    for header in ('bytes=16-', 'bytes=5-2', 'bytes=-0', 'bytes=0-1,3-4', 'invalid'):
                        with self.subTest(range=header), self.assertRaises(HTTPError) as error:
                            urlopen(Request(url, headers={'Range': header}))
                        self.assertEqual(error.exception.code, 416)
                        self.assertEqual(error.exception.headers['Content-Range'], 'bytes */16')
                    for key in (token, clone):
                        with urlopen(f'{base}{key}/media/0') as response:
                            self.assertEqual(response.read(), data)
                        with urlopen(f'{base}{key}/poster/0') as response:
                            self.assertEqual(response.read(), b'poster')
                    remote.assert_not_called()
                store.mark_completed(token, 'published')
                for kind in ('media', 'poster'):
                    with self.assertRaises(HTTPError) as expired:
                        urlopen(f'{base}{token}/{kind}/0')
                    self.assertEqual(expired.exception.code, 404)
                service.delete_media(token)
                self.assertFalse((root / 'media' / token).exists())
                self.assertTrue((root / 'media' / clone / '0.mp4').exists())
                self.assertTrue((root / 'media' / clone / '0.poster.jpg').exists())
            finally:
                service.stop()

    def test_remote_video_is_streamed_to_cache_and_size_limit_is_enforced(self):
        for limit, expected_status in [(100, 206), (5, 502)]:
            with self.subTest(limit=limit), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                store = PostStore(root / 'posts.db')
                token = 'e' * 32
                store.save(StoredPost.from_action_payload(
                    token, 'Видео', '', 123,
                    media_reference={'items': [{'type': 'video', 'file_id': 'clip'}]},
                ))
                service = PreviewService('https://preview.example', '127.0.0.1', 0, store,
                                         'https://api.telegram.org', 'secret', root / 'media')
                file_info = SimpleNamespace(raise_for_status=lambda: None,
                                            json=lambda: {'result': {'file_path': 'videos/clip.mp4'}})
                stream = MagicMock()
                stream.__enter__.return_value = stream
                stream.headers = {}  # Enforce the limit even without Content-Length.
                stream.iter_content.return_value = iter([b'0123', b'4567'])
                service.start()
                url = f'http://127.0.0.1:{service.server.server_port}/preview/{token}/media/0'
                try:
                    with patch('preview_service.requests.get', side_effect=[file_info, stream]) as get, \
                         patch('preview_service.MAX_VIDEO_BYTES', limit), \
                         patch('preview_service.make_video_poster'):
                        if expected_status == 206:
                            with urlopen(Request(url, headers={'Range': 'bytes=2-4'})) as response:
                                self.assertEqual(response.status, 206)
                                self.assertEqual(response.read(), b'234')
                            self.assertTrue(get.call_args.kwargs['stream'])
                            with urlopen(url) as response:
                                self.assertEqual(response.read(), b'01234567')
                            self.assertEqual(get.call_count, 2)
                        else:
                            with self.assertRaises(HTTPError) as error:
                                urlopen(url)
                            self.assertEqual(error.exception.code, 502)
                            self.assertFalse((root / 'media' / token / '0.mp4').exists())
                            self.assertEqual(list((root / 'media' / token).glob('*.part')), [])
                finally:
                    service.stop()

    def test_saved_post_has_private_live_preview_and_expires_after_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            store = PostStore(Path(directory) / 'posts.db')
            token = 'a' * 32
            store.save(StoredPost.from_action_payload(
                token, '</script><script>alert(1)</script>', 'https://t.me/source/1', 123,
                source_channel='@source', source_message_id=42,
            ))
            service = PreviewService(
                'https://preview.example', '127.0.0.1', 0, store,
                'https://api.telegram.org', 'test-token',
            )
            service.start()
            local_url = f'http://127.0.0.1:{service.server.server_port}/preview/{token}'
            try:
                with urlopen(local_url, timeout=5) as response:
                    page = response.read().decode('utf-8')
                    self.assertEqual(response.status, 200)
                self.assertIn('sourcePost', page)
                self.assertIn('\\u003c/script>', page)
                self.assertNotIn('</script><script>alert(1)', page)
                self.assertIn('"read_only": true', page)
                self.assertEqual(service.url_for(token), f'https://preview.example/preview/{token}')
                with self.assertRaises(HTTPError) as missing:
                    urlopen(f'{local_url}x', timeout=5)
                self.assertEqual(missing.exception.code, 404)

                store.mark_completed(token, 'published')
                with self.assertRaises(HTTPError) as expired:
                    urlopen(local_url, timeout=5)
                self.assertEqual(expired.exception.code, 404)
            finally:
                service.stop()

    async def test_bot_action_message_has_preview_button(self):
        publisher = TelegramBotPublisher('test-token', 123)
        response = SimpleNamespace(status_code=200)
        with patch('telegram_bot.requests.post', return_value=response) as post:
            sent = await publisher.send_post_actions(
                'https://t.me/source/1', 'a' * 32, 123,
                preview_url='https://preview.example/preview/' + 'a' * 32,
            )
        self.assertTrue(sent)
        markup = json.loads(post.call_args.kwargs['data']['reply_markup'])
        self.assertEqual(markup['inline_keyboard'][0][0]['text'], '👀 Предпросмотр')
        self.assertEqual(markup['inline_keyboard'][0][0]['url'], 'https://preview.example/preview/' + 'a' * 32)

    def test_photo_is_served_without_exposing_bot_token_in_page(self):
        with tempfile.TemporaryDirectory() as directory:
            store = PostStore(Path(directory) / 'posts.db')
            token = 'b' * 32
            store.save(StoredPost.from_action_payload(
                token, 'Фото', 'https://t.me/source/2', 123,
                media_reference={'items': [{'type': 'photo', 'file_id': 'file-123'}]},
            ))
            service = PreviewService(
                'https://preview.example', '127.0.0.1', 0, store,
                'https://api.telegram.org', 'private-bot-token',
            )
            service.start()
            local_url = f'http://127.0.0.1:{service.server.server_port}/preview/{token}'
            file_info = SimpleNamespace(
                raise_for_status=lambda: None,
                json=lambda: {'result': {'file_path': 'photos/file_1.jpg'}},
            )
            file_response = SimpleNamespace(raise_for_status=lambda: None, content=b'jpeg-data')
            try:
                with urlopen(local_url, timeout=5) as response:
                    self.assertNotIn('private-bot-token', response.read().decode('utf-8'))
                with patch('preview_service.requests.get', side_effect=[file_info, file_response]) as get:
                    with urlopen(local_url + '/media/0', timeout=5) as response:
                        self.assertEqual(response.headers['Content-Type'], 'image/jpeg')
                        self.assertEqual(response.read(), b'jpeg-data')
                self.assertEqual(get.call_count, 2)
            finally:
                service.stop()

    def test_cached_photo_survives_original_temp_file_and_edit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = PostStore(root / 'posts.db')
            old_token, new_token = 'c' * 32, 'd' * 32
            media_reference = {'items': [{'type': 'photo', 'file_id': 'file-123'}]}
            for token in (old_token, new_token):
                store.save(StoredPost.from_action_payload(
                    token, 'Фото', 'https://t.me/source/2', 123,
                    media_reference=media_reference,
                ))
            source = root / 'original.jpg'
            source.write_bytes(b'cached-jpeg')
            service = PreviewService(
                'https://preview.example', '127.0.0.1', 0, store,
                'http://127.0.0.1:8081', 'private-bot-token', root / 'preview_media',
            )
            service.save_media(old_token, [source], media_reference['items'])
            source.unlink()
            service.clone_media(old_token, new_token)
            service.start()
            local_base = f'http://127.0.0.1:{service.server.server_port}/preview/'
            try:
                with patch('preview_service.requests.get') as get:
                    for token in (old_token, new_token):
                        with urlopen(f'{local_base}{token}/media/0', timeout=5) as response:
                            self.assertEqual(response.read(), b'cached-jpeg')
                    get.assert_not_called()
                service.delete_media(old_token)
                self.assertFalse((root / 'preview_media' / old_token).exists())
                self.assertTrue((root / 'preview_media' / new_token / '0.jpg').exists())
            finally:
                service.stop()


class FactCheckRankingTests(unittest.TestCase):
    def test_exact_product_news_outranks_unrelated_company_news(self):
        claim = 'Компания Acme выпустила мессенджер Acme Chat'
        sources = [
            {'title': 'Acme запускает такси в Берлине', 'content': 'Новый сервис перевозок Acme.', 'url': 'https://news.example/taxi', 'score': .9},
            {'title': 'Acme launches Acme Chat messenger', 'content': 'Official product announcement for Acme Chat.', 'url': 'https://news.acme.com/chat', 'score': .6},
        ]
        ranked = TavilyHandler.rank_for_claim(sources, claim)
        self.assertIn('Chat', ranked[0]['title'])

    def test_direct_institutional_source_outranks_unrelated_social_post(self):
        claim = 'Документ опубликован 12 мая 2024 года'
        sources = [
            {'title': 'Обсуждение документа', 'content': 'Пользователи спорят о дате.', 'url': 'https://reddit.com/r/example/1', 'score': .9},
            {'title': 'Документ опубликован 12 мая 2024 года', 'content': 'Официальный архив документа.', 'url': 'https://agency.gov/doc', 'score': .5},
        ]
        ranked = TavilyHandler.rank_for_claim(sources, claim)
        self.assertEqual(ranked[0]['url'], 'https://agency.gov/doc')
        self.assertGreater(ranked[0]['strength'], ranked[1]['strength'])


if __name__ == '__main__':
    unittest.main()
