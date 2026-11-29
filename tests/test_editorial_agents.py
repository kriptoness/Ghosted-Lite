"""Offline checks for the durable editorial handoff and slot selection."""

import json
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aggregator import TelegramAggregator
from editorial_agents import EditorialStore, decode_editorial_response
from post_database import PostStore, StoredPost, connect_database


class EditorialStoreTests(unittest.TestCase):
    def test_persists_candidate_once_and_keeps_three_distinct_events(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'editorial.db'
            store = EditorialStore(path)
            self.assertTrue(store.capture('@one', '1', [1], 'Anthropic выпустила модель'))
            self.assertFalse(store.capture('@one', '1', [1], 'Повтор Telegram'))
            self.assertTrue(store.capture('@two', '2', [2], 'OpenAI выпустила модель'))
            self.assertEqual(len(EditorialStore(path).candidates()), 2)

    def test_rejects_incomplete_model_batch(self):
        with self.assertRaises(ValueError):
            decode_editorial_response(json.dumps([
                {'id': 1, 'fit': True, 'score': 100, 'event_key': 'anthropic/model/release'},
            ]), {1, 2})

    def test_published_today_uses_telegram_delivery_time_not_later_card_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'editorial.db'
            posts = PostStore(path)
            editorial = EditorialStore(path)
            token = 'c' * 32
            posts.save(StoredPost.from_action_payload(token, 'Post', '', 11))
            editorial.capture('@source', '1', [1], 'Post')
            candidate = editorial.candidates()[0]
            editorial.update(candidate['id'], 'selected', preview_token=token)
            self.assertEqual(posts.claim_telegram_publication(token), 'claimed')
            posts.finish_telegram_publication(token, 'published')
            with connect_database(path) as db:
                db.execute(
                    "UPDATE post_telegram_publications SET updated_at='2026-11-10 22:30:00' "
                    'WHERE post_token=?', (token,),
                )

            class FrozenDate(datetime):
                @classmethod
                def now(cls, tz=None):
                    return cls(2026, 11, 11, 12, 0, tzinfo=tz)

            with patch('editorial_agents.datetime', FrozenDate):
                self.assertEqual(editorial.published_today(), 1)

    def test_slots_stay_between_seven_and_midnight(self):
        with tempfile.TemporaryDirectory() as directory:
            store = EditorialStore(Path(directory) / 'editorial.db')
            class Clock(datetime):
                current = datetime(2026, 11, 11, 7, 0)

                @classmethod
                def now(cls, tz=None):
                    return cls.current.replace(tzinfo=tz)

            with patch('editorial_agents.datetime', Clock):
                self.assertIsNone(store.due_slot())
                Clock.current = datetime(2026, 11, 11, 7, 43)
                self.assertEqual(store.due_slot(), '2026-11-11:0')
                Clock.current = datetime(2026, 11, 11, 23, 18)
                self.assertEqual(store.due_slot(), '2026-11-11:11')
                Clock.current = datetime(2026, 11, 12, 0, 0)
                self.assertIsNone(store.due_slot())

    def test_quota_pause_is_persisted_before_capacity_runs_out(self):
        with tempfile.TemporaryDirectory() as directory:
            agent = object.__new__(TelegramAggregator)
            agent.editorial = EditorialStore(Path(directory) / 'editorial.db')
            response = SimpleNamespace(headers={
                'x-ratelimit-limit-requests': '1000',
                'x-ratelimit-remaining-requests': '10',
                'x-ratelimit-reset-requests': '2h15m',
                'x-ratelimit-limit-tokens': '100000',
                'x-ratelimit-remaining-tokens': '500',
                'x-ratelimit-reset-tokens': '1h',
            })
            agent.record_groq_quota(response)
            self.assertGreater(float(agent.editorial.setting('quota_pause_until')), time.time() + 8000)


class EditorialSelectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_marketer_command_returns_local_status_without_groq_request(self):
        with tempfile.TemporaryDirectory() as directory:
            agent = object.__new__(TelegramAggregator)
            agent.editorial = EditorialStore(Path(directory) / 'editorial.db')
            agent.social_defaults = SimpleNamespace(is_enabled=lambda platform: platform == 'telegram')
            agent.autonomous_agents = True
            agent.publisher = SimpleNamespace(send_message=AsyncMock())
            agent.ai = SimpleNamespace(_generate=AsyncMock())

            await agent.handle_marketer_instruction(11, '')

            status = agent.publisher.send_message.await_args.args[0]
            self.assertIn('Автоматический отбор: включён', status)
            self.assertIn('Опубликовано сегодня: 0 из 12', status)
            self.assertIn('Кандидатов в очереди: 0', status)
            agent.ai._generate.assert_not_awaited()

    async def test_selected_post_waits_for_quota_then_resumes_carousel(self):
        with tempfile.TemporaryDirectory() as directory:
            agent = object.__new__(TelegramAggregator)
            agent.editorial = EditorialStore(Path(directory) / 'editorial.db')
            agent.editorial.capture('@source', '1', [1], 'Новый AI-продукт')
            candidate = agent.editorial.candidates()[0]
            agent.editorial.update(candidate['id'], 'selected', score=90, event_key='ai/product/release')
            candidate.update(score=90, event_key='ai/product/release')
            agent.social_defaults = SimpleNamespace(is_enabled=lambda platform: platform == 'tiktok')
            agent.preview_service = SimpleNamespace(media_root=Path(directory))
            agent.post_store = SimpleNamespace(get=MagicMock(return_value={'text': 'Описание'}))
            agent.get_saved_post = MagicMock(return_value={'text': 'Описание'})
            agent.publisher = SimpleNamespace(user_id=11, send_message=AsyncMock(return_value=True))
            agent.marketer_notice = AsyncMock()
            agent.generate_saved_tiktok_visuals = AsyncMock(return_value={
                'cards': [{'visual': 'Сцена для карточки'}],
            })

            def write_image(token, index, _visual):
                target = Path(directory) / token
                target.mkdir(exist_ok=True)
                (target / f'tiktok-card-{index}.jpg').write_bytes(b'image')

            agent.generate_tiktok_image_from_preview = write_image
            agent.generate_saved_reels_visuals = AsyncMock()
            agent.generate_reels_image_from_preview = AsyncMock()
            token = 'b' * 32
            agent.editorial.set_setting('quota_pause_until', str(time.time() + 3600))

            with patch('aggregator.POLLINATIONS_API_KEY', 'test-key'):
                await agent.finish_editorial_publication(candidate, token, 'https://preview.example/post')
                self.assertEqual(agent.editorial.selected()['status'], 'selected')
                self.assertEqual(agent.generate_saved_tiktok_visuals.await_count, 0)

                agent.editorial.set_setting('quota_pause_until', '0')
                await agent.finish_editorial_publication(
                    agent.editorial.selected(), token, 'https://preview.example/post',
                )

            self.assertEqual(agent.generate_saved_tiktok_visuals.await_count, 1)
            self.assertEqual(agent.editorial.selected(), None)
            self.assertEqual(agent.editorial.published_today(), 1)
            notices = [call.args[0] for call in agent.marketer_notice.await_args_list]
            self.assertEqual(sum('Опубликован пост' in item for item in notices), 1)

    async def test_selected_tiktok_and_reels_build_separate_carousel_assets(self):
        with tempfile.TemporaryDirectory() as directory:
            agent = object.__new__(TelegramAggregator)
            agent.editorial = EditorialStore(Path(directory) / 'editorial.db')
            agent.editorial.capture('@source', '1', [1], 'Новый AI-продукт')
            candidate = agent.editorial.candidates()[0]
            agent.editorial.update(candidate['id'], 'selected', score=90, event_key='ai/product/release')
            candidate.update(score=90, event_key='ai/product/release')
            agent.social_defaults = SimpleNamespace(
                is_enabled=lambda platform: platform in {'tiktok', 'reels'},
            )
            agent.preview_service = SimpleNamespace(media_root=Path(directory))
            agent.post_store = SimpleNamespace(get=MagicMock(return_value={'text': 'Описание'}))
            agent.get_saved_post = MagicMock(return_value={'text': 'Описание'})
            agent.publisher = SimpleNamespace(user_id=11, send_message=AsyncMock(return_value=True))
            agent.marketer_notice = AsyncMock()
            agent.generate_saved_tiktok_visuals = AsyncMock(return_value={
                'cards': [{'visual': 'TikTok: карточка жёлтая'}],
            })
            agent.generate_saved_reels_visuals = AsyncMock(return_value={
                'cards': [{'visual': 'Reels: карточка синяя'}],
            })
            image_calls = []

            def save_image(platform):
                def write(token, index, visual):
                    image_calls.append((platform, index, visual))
                    target = Path(directory) / token
                    target.mkdir(exist_ok=True)
                    (target / f'{platform}-card-{index}.jpg').write_bytes(b'image')
                return write

            agent.generate_tiktok_image_from_preview = save_image('tiktok')
            agent.generate_reels_image_from_preview = save_image('reels')
            with patch('aggregator.POLLINATIONS_API_KEY', 'test-key'):
                await agent.finish_editorial_publication(
                    candidate, 'a' * 32, 'https://preview.example/preview/' + 'a' * 32,
                )

            self.assertEqual(image_calls, [
                ('tiktok', 0, 'TikTok: карточка жёлтая'),
                ('reels', 0, 'Reels: карточка синяя'),
            ])
            self.assertEqual(agent.publisher.send_message.await_count, 2)
            self.assertEqual(agent.editorial.candidates(), [])
            self.assertEqual(agent.editorial.published_today(), 1)

    async def test_two_model_releases_survive_separate_slots_and_off_format_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            agent = object.__new__(TelegramAggregator)
            agent.editorial = EditorialStore(Path(directory) / 'editorial.db')
            agent.statistics = SimpleNamespace(increment=MagicMock())
            agent.marketer_notice = AsyncMock()
            agent.publish_editorial_candidate = AsyncMock(side_effect=[
                ('a' * 32, 'https://preview.example/a'),
                ('b' * 32, 'https://preview.example/b'),
            ])
            agent.social_defaults = SimpleNamespace(is_enabled=lambda platform: False)
            agent.preview_service = None
            agent.ai = SimpleNamespace(_generate=AsyncMock())
            for channel, number, text in [
                ('@anthropic', 1, 'Anthropic выпустила новую модель'),
                ('@science', 2, 'Муху дрозофилу обучили'),
                ('@openai', 3, 'OpenAI выпустила новую модель'),
            ]:
                agent.editorial.capture(channel, str(number), [number], text)

            async def rank(prompt, *args, **kwargs):
                offered = json.loads(prompt.split('Кандидаты:\n', 1)[1])
                rows = []
                for item in offered:
                    text = item['text']
                    company = 'anthropic' if 'Anthropic' in text else 'openai' if 'OpenAI' in text else 'science'
                    rows.append({'id': item['id'], 'fit': company != 'science',
                                 'score': {'anthropic': 95, 'openai': 90, 'science': 99}[company],
                                 'event_key': f'{company}/model/release', 'reason': 'format'})
                return json.dumps({'items': rows}, ensure_ascii=False)

            agent.ai._generate.side_effect = rank
            await agent.fill_editorial_slot('2026-11-11:0')
            self.assertEqual(agent.editorial.published_events(), ['anthropic/model/release'])
            self.assertEqual(len(agent.editorial.candidates()), 1)
            self.assertEqual(agent.editorial.candidates()[0]['source_channel'], '@openai')
            await agent.fill_editorial_slot('2026-11-11:1')
            self.assertEqual(set(agent.editorial.published_events()),
                             {'anthropic/model/release', 'openai/model/release'})
            self.assertEqual(agent.statistics.increment.call_count, 1)
