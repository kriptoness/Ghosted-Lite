"""Stage 2: draft persistence, fallbacks, and per-user profile controls (offline)."""

import asyncio
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aggregator import TelegramAggregator
from ai_services import GroqHandler, GroqNoChangeError
from Meta.Prosmotr import render_page
from post_database import PostStore, StoredPost, SCHEMA_SQL, connect_database
from preview_service import preview_post
from social_preview import (
    adapted_versions, plain_post_text, platform_text_length, source_versions, validate_profile_field,
)
from stores import ChannelStore, PromptStore
from telegram_bot import TelegramBotPublisher


class SocialDraftTests(unittest.TestCase):
    def test_plain_text_keeps_link_target_and_literal_html(self):
        self.assertEqual(plain_post_text('**Текст** [ссылка](https://example.org/?a=1&b=2) <b>x</b>'),
                         'Текст ссылка (https://example.org/?a=1&b=2) <b>x</b>')

    def test_bad_platform_response_does_not_erase_source(self):
        versions = adapted_versions('**Исходник**', {'instagram': 'Подпись', 'threads': []})
        self.assertEqual(versions['instagram'], {'text': 'Подпись', 'status': 'adapted'})
        self.assertEqual(versions['threads'], {'text': 'Исходник', 'status': 'failed'})

    def test_long_generated_text_is_preserved_and_flagged(self):
        body = 'x' * 501
        self.assertEqual(adapted_versions('Источник', {'threads': body})['threads'],
                         {'text': body, 'status': 'needs_review'})

    def test_threads_budget_uses_utf8_bytes_for_emoji(self):
        self.assertEqual(platform_text_length('threads', 'а😀'), 5)
        body = 'a' * 497 + '😀'
        self.assertEqual(adapted_versions('Источник', {'threads': body})['threads']['status'], 'needs_review')

    def test_media_only_post_does_not_get_fabricated_caption(self):
        self.assertTrue(all(item == {'text': '', 'status': 'empty'}
                            for item in source_versions('').values()))

    def test_preview_enables_three_platforms_without_reusing_source_as_author(self):
        post = preview_post({'text': '**Telegram**', 'source_channel': '@source',
                             'platform_versions': adapted_versions('Telegram', {
                                 'instagram': 'Instagram текст', 'threads': 'Threads текст'}),
                             'preview_profiles': {'instagram': {'username': 'my_profile'}},
                             'media_reference': {'items': [
                                 {'type': 'photo', 'width': 500, 'height': 700},
                                 {'type': 'video', 'width': 1080, 'height': 1920}]}}, 'a' * 32)
        self.assertEqual(post['available_networks'], ['telegram', 'instagram', 'threads'])
        self.assertEqual(post['instagram_text'], 'Instagram текст')
        self.assertEqual(post['threads_text'], 'Threads текст')
        self.assertEqual(post['platform_profiles']['instagram']['username'], 'my_profile')
        self.assertEqual(post['platform_profiles']['threads']['username'], '')
        self.assertEqual([item['type'] for item in post['media']], ['image', 'video'])
        self.assertIn('/media/1', post['media'][1]['source'])
        page = render_page(post)
        for fake in ('2 846', '128</div>', '18 ответов', '431 лайк', 'AI studio', '<span>2 ч.</span>'):
            self.assertNotIn(fake, page)

    def test_legacy_post_is_explicitly_unadapted_and_not_truncated(self):
        text = 'А' * 600
        post = preview_post({'text': text}, 'a' * 32)
        self.assertEqual(post['threads_text'], text)
        self.assertEqual(post['platform_versions']['threads']['status'], 'source')
        self.assertTrue(post['platform_issues']['threads'])
        self.assertFalse(post['platform_issues']['instagram'])

    def test_generated_html_is_escaped_in_script(self):
        attack = '</script><script>alert(1)</script>'
        post = preview_post({'text': 'Telegram', 'platform_versions': {
            'threads': {'text': attack, 'status': 'adapted'}},
            'preview_profiles': {'threads': {'username': attack}}}, 'a' * 32)
        self.assertNotIn(attack, render_page(post))
        self.assertIn('\\u003c/script>', render_page(post))

    def test_profile_validation_and_clear(self):
        self.assertEqual(validate_profile_field('instagram', 'username', '@my.name_1'), 'my.name_1')
        self.assertEqual(validate_profile_field('threads', 'username', '-'), '')
        for platform, field, value in [('wrong', 'username', 'test'), ('threads', 'password', 'x'),
                                       ('threads', 'username', 'https://example.com'),
                                       ('threads', 'display_name', 'a\nb')]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_profile_field(platform, field, value)


class SocialStorageTests(unittest.TestCase):
    def test_additive_migration_preserves_old_post_and_media(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'posts.db'
            with connect_database(path) as connection:
                connection.executescript(SCHEMA_SQL.split('CREATE TABLE IF NOT EXISTS post_platform_versions')[0])
                connection.execute("INSERT INTO posts (token,user_id,text,source_link) VALUES ('old',1,'old text','')")
                connection.execute("INSERT INTO post_media (post_token,position,media_type,file_id) VALUES ('old',0,'photo','id')")
            store = PostStore(path)
            post = store.get('old')
            self.assertEqual(post['text'], 'old text')
            self.assertEqual(post['media_reference']['items'][0]['file_id'], 'id')
            self.assertEqual(preview_post(post, 'a' * 32)['platform_versions']['threads']['status'], 'source')

    def test_versions_survive_restart_profiles_are_isolated_and_completion_cascades(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'posts.db'
            store = PostStore(path)
            store.set_preview_profile(11, 'instagram', 'username', '@first')
            store.set_preview_profile(22, 'instagram', 'username', '@second')
            versions = adapted_versions('TG', {'instagram': 'IG', 'threads': 'TH'})
            store.save(StoredPost.from_action_payload('one', 'TG', '', 11, platform_versions=versions))
            store.save(StoredPost.from_action_payload('two', 'TG', '', 22, platform_versions=versions))
            reopened = PostStore(path)
            self.assertEqual(reopened.get('one')['platform_versions'], versions)
            self.assertEqual(reopened.get('one')['preview_profiles']['instagram']['username'], 'first')
            self.assertEqual(reopened.get('two')['preview_profiles']['instagram']['username'], 'second')
            reopened.set_preview_profile(11, 'instagram', 'username', 'renamed')
            self.assertEqual(reopened.get('one')['preview_profiles']['instagram']['username'], 'renamed')
            reopened.set_platform_version('two', 'threads', 'Only Threads changed', 'adapted')
            updated = reopened.get('two')
            self.assertEqual(updated['platform_versions']['threads']['text'], 'Only Threads changed')
            self.assertEqual(updated['platform_versions']['instagram'], versions['instagram'])
            self.assertEqual(updated['text'], 'TG')
            reopened.update_telegram_text('two', '**Edited Telegram**')
            updated = reopened.get('two')
            self.assertEqual(updated['text'], '**Edited Telegram**')
            self.assertEqual(updated['platform_versions']['threads']['text'], 'Only Threads changed')
            self.assertEqual(updated['platform_versions']['instagram'], versions['instagram'])
            reopened.mark_completed('one', 'published')
            reopened.cleanup()
            with connect_database(path) as connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM post_platform_versions WHERE post_token='one'").fetchone()[0], 0)
            self.assertEqual(reopened.get_preview_profiles(11)['instagram']['username'], 'renamed')
            self.assertIsNotNone(reopened.get('two'))


class SocialWorkflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.agg = object.__new__(TelegramAggregator)
        self.agg.post_store = PostStore(Path(self.directory.name) / 'posts.db')
        self.agg.prompts = PromptStore(Path(self.directory.name) / 'prompts.json')
        self.agg.editable_posts = {}
        self.agg.preview_service = MagicMock()
        self.agg.preview_service.url_for.side_effect = lambda token: 'https://preview.example/preview/' + token
        self.agg.groq_semaphore = asyncio.Semaphore(1)
        self.agg.social_defaults = SimpleNamespace(is_enabled=lambda _platform: True)
        self.agg.statistics = SimpleNamespace(increment=MagicMock(), totals_snapshot=MagicMock(return_value={}))
        self.agg.ai = SimpleNamespace(prepare_social_versions=AsyncMock(return_value=adapted_versions('TG', {'instagram': 'IG', 'threads': 'TH'})),
                                      rewrite_telegram_text=AsyncMock(return_value='Telegram rewritten'),
                                      rewrite_message=AsyncMock(return_value='TG'))
        self.agg.publisher = SimpleNamespace(send_post_actions=AsyncMock(), send_message=AsyncMock(),
                                            send_preview_profiles_menu=AsyncMock(), answer_callback_query=AsyncMock())
        self.agg.subscribers = SimpleNamespace(is_subscribed=lambda uid: uid == 11)
        self.agg.waiting_for_password = set()
        for name in ('pending_edit_tokens', 'pending_channel_actions', 'pending_prompt_categories',
                     'pending_environment_keys', 'pending_preview_profile_fields'):
            setattr(self.agg, name, {})

    async def test_groq_uses_separate_configured_prompts_for_social_drafts(self):
        handler = GroqHandler('fake', self.agg.prompts)
        handler._generate = AsyncMock(side_effect=['**IG**', 'TH'])
        result = await handler.prepare_social_versions('Переписанный Telegram-текст')
        self.assertEqual(result['instagram']['text'], 'IG')
        self.assertEqual(result['threads']['text'], 'TH')
        prompts = [call.args[0] for call in handler._generate.await_args_list]
        self.assertEqual(len(prompts), 2)
        self.assertIn('до 2 000 символов', prompts[0])
        self.assertIn('обычной публикации Threads', prompts[1])
        self.assertTrue(all('Переписанный Telegram-текст' in prompt for prompt in prompts))

    async def test_groq_edit_targets_only_the_requested_network(self):
        handler = GroqHandler('fake', self.agg.prompts)
        handler._generate = AsyncMock(return_value='Только версия Threads')
        result = await handler.rewrite_social_version('Длинный исходный текст', 'threads', 'Замени первое слово')
        prompt = handler._generate.await_args.args[0]
        self.assertEqual(result, 'Только версия Threads')
        self.assertIn('только текущий черновик для Threads', prompt)
        self.assertIn('Замени первое слово', prompt)
        self.assertNotIn('Instagram:', prompt)
        handler._generate.assert_awaited_once()

    async def test_groq_social_edit_retries_when_it_returns_the_source_unchanged(self):
        source = 'Первый абзац.\n\nПоследний абзац.'
        handler = GroqHandler('fake', self.agg.prompts)
        handler._generate = AsyncMock(side_effect=[source, 'Первый абзац.'])

        result = await handler.rewrite_social_version(source, 'instagram', 'Убери последний абзац')

        self.assertEqual(result, 'Первый абзац.')
        self.assertEqual(handler._generate.await_count, 2)
        retry_prompt = handler._generate.await_args_list[1].args[0]
        self.assertIn('совпал с исходным текстом', retry_prompt)
        self.assertIn('полностью исключи последний абзац', retry_prompt)

    async def test_groq_social_edit_enforces_shorter_for_vague_conciseness_requests(self):
        source = (
            'Первый абзац содержит важную новость. '
            'Второй абзац повторяет те же подробности. Итог: проект запущен.'
        )
        result_text = 'Главная новость: проект запущен.'
        handler = GroqHandler('fake', self.agg.prompts)
        handler._generate = AsyncMock(side_effect=[source, result_text])

        result = await handler.rewrite_social_version(source, 'instagram', 'Сделай текст меньше')

        self.assertEqual(result, result_text)
        self.assertEqual(handler._generate.await_count, 2)
        first_prompt = handler._generate.await_args_list[0].args[0]
        retry_prompt = handler._generate.await_args_list[1].args[0]
        self.assertIn('примерно на 20–30%', first_prompt)
        self.assertIn('длиной не более', retry_prompt)

    async def test_groq_social_edit_reports_when_it_cannot_meet_shorter_target(self):
        source = 'Первый абзац. Второй абзац с подробностями.'
        handler = GroqHandler('fake', self.agg.prompts)
        handler._generate = AsyncMock(return_value=source)

        with self.assertRaisesRegex(GroqNoChangeError, 'не сократил текст'):
            await handler.rewrite_social_version(source, 'instagram', 'Сделай короче')

        self.assertEqual(handler._generate.await_count, 2)

    async def test_groq_social_edit_respects_an_explicit_shortening_amount(self):
        source = 'А' * 100
        handler = GroqHandler('fake', self.agg.prompts)
        handler._generate = AsyncMock(return_value='А' * 85)

        result = await handler.rewrite_social_version(source, 'instagram', 'Сделай короче на 10%')

        self.assertEqual(len(result), 85)
        self.assertNotIn('примерно на 20–30%', handler._generate.await_args.args[0])
        handler._generate.assert_awaited_once()

    async def test_groq_social_edit_does_not_report_an_unchanged_draft_as_success(self):
        source = 'Первый абзац.\n\nПоследний абзац.'
        handler = GroqHandler('fake', self.agg.prompts)
        handler._generate = AsyncMock(return_value=source)

        with self.assertRaisesRegex(GroqNoChangeError, 'дважды не изменил текст'):
            await handler.rewrite_social_version(source, 'instagram', 'Убери последний абзац')

        self.assertEqual(handler._generate.await_count, 2)

    async def test_groq_error_falls_back_and_does_not_prevent_saving_actions(self):
        self.agg.ai.prepare_social_versions.side_effect = RuntimeError('offline')
        await self.agg.send_post_actions('**TG**', '', user_id=11)
        token = self.agg.publisher.send_post_actions.call_args.args[1]
        post = self.agg.post_store.get(token)
        self.assertEqual(post['text'], '**TG**')
        self.assertEqual(post['platform_versions']['threads'], {'text': 'TG', 'status': 'failed'})

    async def test_no_extra_ai_call_without_preview_or_without_text(self):
        await self.agg.prepare_preview_versions('')
        self.agg.preview_service = None
        await self.agg.prepare_preview_versions('TG')
        self.agg.ai.prepare_social_versions.assert_not_awaited()

    async def test_edit_regenerates_versions_but_identical_text_reuses_them(self):
        old = adapted_versions('TG', {'instagram': 'old IG', 'threads': 'old TH'})
        self.agg.post_store.save(StoredPost.from_action_payload('old', 'TG', '', 11, platform_versions=old))
        await self.agg.send_post_actions('TG', '', user_id=11, previous_preview_token='old')
        self.agg.ai.prepare_social_versions.assert_not_awaited()
        await self.agg.send_post_actions('changed', '', user_id=11, previous_preview_token='old')
        self.agg.ai.prepare_social_versions.assert_awaited_once_with('changed', ['instagram', 'threads'])
        token = self.agg.publisher.send_post_actions.call_args.args[1]
        self.assertEqual(self.agg.post_store.get(token)['platform_versions']['threads']['text'], 'TH')
        self.assertEqual(self.agg.post_store.get('old')['platform_versions'], old)

    async def test_preview_groq_edit_changes_only_current_platform_version(self):
        old = adapted_versions('Telegram source', {'instagram': 'Instagram source', 'threads': 'Threads source'})
        self.agg.post_store.save(StoredPost.from_action_payload(
            'editable', 'Telegram source', '', 11, platform_versions=old,
        ))
        self.agg.ai.rewrite_social_version = AsyncMock(return_value='Новая короткая версия')

        result = await self.agg.edit_saved_platform_version('editable', 'threads', 'Сократи')

        self.agg.ai.rewrite_social_version.assert_awaited_once_with('Threads source', 'threads', 'Сократи')
        self.assertEqual(result['text'], 'Новая короткая версия')
        stored = self.agg.post_store.get('editable')
        self.assertEqual(stored['text'], 'Telegram source')
        self.assertEqual(stored['platform_versions']['threads']['text'], 'Новая короткая версия')
        self.assertEqual(stored['platform_versions']['instagram'], old['instagram'])

    async def test_preview_groq_edit_changes_only_telegram_text(self):
        old = adapted_versions('Telegram source', {'instagram': 'Instagram source', 'threads': 'Threads source'})
        self.agg.post_store.save(StoredPost.from_action_payload(
            'editable', 'Telegram source', '', 11, platform_versions=old,
        ))

        result = await self.agg.edit_saved_platform_version('editable', 'telegram', 'Перепиши короче')

        self.agg.ai.rewrite_telegram_text.assert_awaited_once_with('Telegram source', 'Перепиши короче')
        self.assertEqual(result['text'], 'Telegram rewritten')
        stored = self.agg.post_store.get('editable')
        self.assertEqual(stored['text'], 'Telegram rewritten')
        self.assertEqual(stored['platform_versions'], old)

    async def test_groq_telegram_rewrite_preserves_formatting_and_links(self):
        handler = GroqHandler('fake', self.agg.prompts)
        original = '**Bold** [link](https://example.org/a)'
        handler._generate = AsyncMock(return_value='**Новый текст** [ссылка](https://example.org/a)')
        rewritten = await handler.rewrite_telegram_text(original, 'Замени текст')
        prompt = handler._generate.await_args.args[0]
        self.assertEqual(rewritten, '**Новый текст** [ссылка](https://example.org/a)')
        self.assertIn('Замени текст', prompt)
        handler._generate = AsyncMock(return_value='Новый текст [ссылка](https://example.org/a)')
        self.assertEqual(
            await handler.rewrite_telegram_text(original, 'Убери жирное выделение'),
            'Новый текст [ссылка](https://example.org/a)',
        )
        handler._generate = AsyncMock(return_value='**Новый текст [ссылка](https://example.org/a)')
        with self.assertRaisesRegex(RuntimeError, 'форматирование'):
            await handler.rewrite_telegram_text(original, 'Замени текст')

    async def test_groq_telegram_shorter_request_sets_a_target_and_retries_noop(self):
        source = (
            'Главная новость: компания запустила проект. '
            'Далее повторяются подробности, которые уже были упомянуты. Итог остается тем же.'
        )
        handler = GroqHandler('fake', self.agg.prompts)
        handler._generate = AsyncMock(side_effect=[source, 'Компания запустила проект.'])

        result = await handler.rewrite_telegram_text(source, 'Сделай короче')

        self.assertEqual(result, 'Компания запустила проект.')
        self.assertEqual(handler._generate.await_count, 2)
        self.assertIn('примерно на 20–30%', handler._generate.await_args_list[0].args[0])
        self.assertIn('длиной не более', handler._generate.await_args_list[1].args[0])

    async def test_two_recipients_share_one_adaptation_request(self):
        self.agg.subscribers.enabled_user_ids = lambda: {11, 22}
        self.agg.channels = SimpleNamespace(category_for=lambda _: ChannelStore.UNFILTERED)
        self.agg.download_media = AsyncMock(return_value=([], []))
        self.agg.cleanup_media = lambda _: None
        self.agg.get_message_link = AsyncMock(return_value='https://t.me/source/1')

        async def send_notification(text, *args, **kwargs):
            preview_url = text.split('](', 1)[1].split(')', 1)[0]
            token = preview_url.rsplit('/', 1)[-1]
            stored_post = self.agg.post_store.get(token)
            self.assertIsNotNone(stored_post, 'The preview must exist before its URL is sent')
            self.assertEqual(stored_post['text'], 'TG')
            return True, None, [1]

        self.agg.publisher.send_post_message = AsyncMock(side_effect=send_notification)
        job = SimpleNamespace(channel_username='@source', group_key='1', delivered_user_ids=set())
        message = SimpleNamespace(text='source', message='source', media=None, id=1, grouped_id=None)
        with redirect_stdout(io.StringIO()):
            result = await self.agg.process_messages([message], object(), job)
        self.assertTrue(result)
        self.agg.ai.prepare_social_versions.assert_awaited_once_with('TG', ['instagram', 'threads'])
        self.agg.ai.rewrite_message.assert_awaited_once_with('source')
        notification_calls = self.agg.publisher.send_post_message.await_args_list
        action_calls = self.agg.publisher.send_post_actions.await_args_list
        self.assertEqual(len(notification_calls), 2)
        for notification_call, action_call in zip(notification_calls, action_calls):
            preview_url = action_call.kwargs['preview_url']
            self.assertEqual(
                notification_call.args[0],
                TelegramAggregator.format_bot_post_notification('TH', preview_url, 'https://t.me/source/1'),
            )
            self.assertIn(preview_url, notification_call.args[0])
            self.assertNotIn('https://t.me/source/1', notification_call.args[0])
        self.assertEqual(self.agg.publisher.send_post_actions.await_count, 2)
        for call in self.agg.publisher.send_post_actions.await_args_list:
            stored_post = self.agg.post_store.get(call.args[1])
            self.assertEqual(stored_post['text'], 'TG', 'The full Telegram draft remains unchanged')

    def test_bot_notification_contains_only_headline_and_preview_link(self):
        headline = 'Важная новость ' + ('с подробностями ' * 40)
        preview_url = 'https://preview.example/preview/' + 'a' * 32
        result = TelegramAggregator.format_bot_post_notification(
            headline, preview_url, 'https://t.me/source/2',
        )
        self.assertTrue(result.startswith('**Важная новость'))
        rendered_headline = result.split('\n\n')[0].strip('*')
        self.assertLessEqual(len(rendered_headline), 160)
        self.assertTrue(result.endswith(f'👀 [Открыть предпросмотр]({preview_url})'))
        self.assertNotIn('https://t.me/source/2', result)
        self.assertEqual(
            TelegramAggregator.format_bot_post_notification('Суть', None, 'https://t.me/source/2'),
            '**Суть**',
        )
        self.assertEqual(
            TelegramAggregator.format_bot_post_notification('Событие произошло. https://t.me/source/2', preview_url,
                                                            'https://t.me/source/2'),
            f'**Событие произошло.**\n\n👀 [Открыть предпросмотр]({preview_url})',
        )

    async def callback(self, data, user=11):
        await self.agg.handle_bot_update({'callback_query': {'id': 'test', 'from': {'id': user}, 'data': data}})
        await asyncio.sleep(0)

    async def message(self, text, user=11):
        await self.agg.handle_bot_update({'message': {'from': {'id': user}, 'text': text}})

    async def test_profile_menu_edit_clear_and_cancel(self):
        await self.callback('profile:instagram:username')
        await self.message('@my_profile')
        self.assertEqual(self.agg.post_store.get_preview_profiles(11)['instagram']['username'], 'my_profile')
        await self.callback('profile:instagram:username')
        await self.message('https://invalid.example')
        self.assertIn(11, self.agg.pending_preview_profile_fields)
        await self.message('/cancel')
        self.assertNotIn(11, self.agg.pending_preview_profile_fields)
        await self.callback('profile:instagram:username')
        await self.message('-')
        self.assertEqual(self.agg.post_store.get_preview_profiles(11)['instagram']['username'], '')

    async def test_unsubscribed_user_cannot_edit_profile(self):
        await self.callback('profile:instagram:username', user=22)
        self.assertNotIn(22, self.agg.pending_preview_profile_fields)
        self.agg.publisher.send_message.assert_not_awaited()

    async def test_profile_menu_escapes_names_and_uses_no_account_credentials(self):
        publisher = TelegramBotPublisher('fake', 11)
        response = SimpleNamespace(raise_for_status=lambda: None)
        with patch.object(publisher, '_post_interactive', return_value=response) as post:
            self.assertTrue(await publisher.send_preview_profiles_menu(11, {'instagram': {
                'username': 'test', 'display_name': '<b>Fake</b>'}}))
        sent = post.call_args.kwargs['data']
        self.assertIn('&lt;b&gt;Fake&lt;/b&gt;', sent['text'])
        self.assertIn('profile:threads:username', sent['reply_markup'])


if __name__ == '__main__':
    unittest.main()
