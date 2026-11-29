"""Recommended application entry point.

Run `python3 main.py`; it preserves compatibility with the existing
`Ghosted.py` launcher while the code is being migrated module by module.
"""

import asyncio
from datetime import datetime
import fcntl
import os
from pathlib import Path

from aggregator import TelegramAggregator
from config import logger


def acquire_instance_lock():
    """Prevent two launches from sharing Telethon's SQLite session file."""
    lock_file = Path(__file__).with_name('.ghosted.lock').open('a+', encoding='utf-8')
    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock_file.close()
        return None
    lock_file.seek(0)
    lock_file.truncate()
    lock_file.write(str(os.getpid()))
    lock_file.flush()
    return lock_file


async def main() -> None:
    """Start the modular application."""
    print('=' * 60)
    print('TELEGRAM CHANNEL AGGREGATOR → BOT')
    print(f"Запуск: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print('=' * 60 + '\n')
    logger.info('Starting Telegram Channel Aggregator...')
    aggregator = TelegramAggregator()
    stop_message = '🟡 Ghosted был штатно остановлен.'
    try:
        aggregator.start_preview_service()
        await aggregator.start()
    except KeyboardInterrupt:
        print('\n\n⏹️  Остановка...')
        logger.info('Shutting down gracefully...')
    except Exception as error:
        stop_message = f'🔴 Ghosted остановился из-за ошибки: {error}'
        logger.error('Fatal error: %s', error, exc_info=True)
        print(f'\n❌ КРИТИЧЕСКАЯ ОШИБКА: {error}\n')
    finally:
        aggregator.stop_preview_service()
        logger.info('Application stopped')
        if aggregator.publisher.user_id:
            await aggregator.publisher.send_message(stop_message, chat_id=aggregator.publisher.user_id)


if __name__ == '__main__':
    instance_lock = acquire_instance_lock()
    if instance_lock is None:
        print('❌ Ghosted уже запущен. Остановите второй экземпляр и оставьте один процесс.')
        raise SystemExit(1)
    asyncio.run(main())
