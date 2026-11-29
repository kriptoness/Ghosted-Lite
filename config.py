"""Configuration, paths, and logging for the aggregator."""

import logging
import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

from network_proxy import configure_outbound_proxy


BASE_DIR = Path(__file__).parent
load_dotenv(BASE_DIR / '.env')
TELEGRAM_PROXY = configure_outbound_proxy()


def get_required_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Не задана обязательная переменная {name} в файле .env")
    return value


def get_optional_int_env(name: str) -> Optional[int]:
    value = os.getenv(name)
    if not value:
        return None
    try:
        return int(value)
    except ValueError as error:
        raise RuntimeError(f"Переменная {name} в .env должна быть целым числом") from error


try:
    API_ID = int(get_required_env('TELEGRAM_API_ID'))
except ValueError as error:
    raise RuntimeError('Переменная TELEGRAM_API_ID в .env должна быть целым числом') from error

API_HASH = get_required_env('TELEGRAM_API_HASH')
MARKETER_TELEGRAM_API_ID = get_optional_int_env('MARKETER_TELEGRAM_API_ID')
MARKETER_TELEGRAM_API_HASH = os.getenv('MARKETER_TELEGRAM_API_HASH', '').strip()
GROQ_API_KEY = get_required_env('GROQ_API_KEY')
GROQ_MODEL = os.getenv('GROQ_MODEL', 'qwen/qwen3.8-27b')
POLLINATIONS_API_KEY = os.getenv('POLLINATIONS_API_KEY', '').strip()
POLLINATIONS_IMAGE_MODEL = os.getenv(
    'POLLINATIONS_IMAGE_MODEL', 'black-forest-labs/flux.1-schnell',
).strip()
TAVILY_API_KEY = get_required_env('TAVILY_API_KEY')
BOT_TOKEN = get_required_env('TELEGRAM_BOT_TOKEN')
# Leave this unset to use Telegram's hosted Bot API.  A local Bot API Server
# can be enabled with, for example, http://127.0.0.1:8081.
BOT_API_BASE_URL = os.getenv('TELEGRAM_BOT_API_BASE_URL', 'https://api.telegram.org').rstrip('/')
PREVIEW_BASE_URL = os.getenv('PREVIEW_BASE_URL', '').strip().rstrip('/')
PREVIEW_HOST = os.getenv('PREVIEW_HOST', '127.0.0.1')
PREVIEW_PORT = get_optional_int_env('PREVIEW_PORT') or 8000
YOUR_USER_ID = get_optional_int_env('TELEGRAM_USER_ID')
ACCESS_PASSWORD = get_required_env('ACCESS_PASSWORD')
DEFAULT_PUBLISH_CHANNEL = os.getenv('PUBLISH_CHANNEL', '@your_channel')

FILTERED_CHANNELS = []
UNFILTERED_CHANNELS = []

TEMP_MEDIA_DIR = BASE_DIR / 'temp_media'
TEMP_MEDIA_DIR.mkdir(exist_ok=True)
MAIN_MENU_IMAGE = BASE_DIR / 'image' / 'IMG_5012.jpg'
SUBSCRIBERS_FILE = BASE_DIR / 'subscribers.json'
CHANNELS_FILE = BASE_DIR / 'channels.json'
PROMPTS_FILE = BASE_DIR / 'prompts.json'
STATS_FILE = BASE_DIR / 'stats.json'
SOCIAL_DEFAULTS_FILE = BASE_DIR / 'social_defaults.json'
ENV_FILE = BASE_DIR / '.env'
DATABASE_FILE = BASE_DIR / 'ghosted.db'

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[logging.FileHandler(BASE_DIR / 'telegram_aggregator.log')],
)
logger = logging.getLogger('ghosted')
