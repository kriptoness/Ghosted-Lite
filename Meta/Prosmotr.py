#!/usr/bin/env python3
"""Standalone Web Preview prototype for prepared Ghosted posts.

Run:
    python3 Meta/Prosmotr.py

Then open:
    http://localhost:8000/preview/1
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
from typing import Any
from urllib.parse import urlparse

from social_preview import platform_text_length

HOST = "localhost"
ALBUM_LAYOUT_JS = Path(__file__).with_name("album_layout.js").read_text(encoding="utf-8")
INSTAGRAM_CSS = Path(__file__).with_name("instagram_preview.css").read_text(encoding="utf-8")
INSTAGRAM_JS = Path(__file__).with_name("instagram_preview.js").read_text(encoding="utf-8")
THREADS_CSS = Path(__file__).with_name("threads_preview.css").read_text(encoding="utf-8")
THREADS_JS = Path(__file__).with_name("threads_preview.js").read_text(encoding="utf-8")
TIKTOK_CSS = Path(__file__).with_name("tiktok_preview.css").read_text(encoding="utf-8")
TIKTOK_JS = Path(__file__).with_name("tiktok_preview.js").read_text(encoding="utf-8")
REELS_CSS = Path(__file__).with_name("reels_preview.css").read_text(encoding="utf-8")
REELS_JS = Path(__file__).with_name("reels_preview.js").read_text(encoding="utf-8")
PORT = 8000
LONG_TEXT_LIMIT = 500
VERY_LONG_TEXT_LIMIT = 1200
EMPTY_TEXT_PLACEHOLDER = "Текст для этой версии пока не подготовлен."
SOCIAL_TEXT_LIMITS = {
    "telegram": 4096,
    "instagram": 2200,
    "threads": 500,
}
# Set to False to hide the source button in every live preview.
SHOW_SOURCE_BUTTON = True


# 1. Data source. Later this function can read from the Ghosted database.
POSTS: list[dict[str, Any]] = [
    {
        "id": 1,
        "content_type": "single_image",
        "username": "ghosted.ai",
        "display_name": "Ghosted AI",
        "avatar": "GA",
        "accent": "#1d9bf0",
        "media": [
            {
                "type": "image",
                "source": "linear-gradient(135deg, #151923 0%, #234b6f 44%, #48d6a0 100%)",
                "alt": "AI workflow visual",
            }
        ],
        "telegram_text": (
            "Нейросети перестали быть отдельным инструментом и стали слоем поверх работы. "
            "Хороший AI-пайплайн уже не просто пишет текст, а собирает контекст, предлагает "
            "варианты и помогает не терять скорость между идеей и публикацией."
        ),
        "instagram_text": (
            "AI больше не выглядит как магия из демо. Он становится рабочей привычкой: "
            "быстро проверить гипотезу, собрать черновик, увидеть слабые места и довести "
            "идею до публикации. Главное — не отдавать нейросети вкус, а использовать её "
            "как ускоритель мышления."
        ),
        "threads_text": (
            "Самый сильный сдвиг в AI сейчас не в том, что модели «умеют всё». А в том, "
            "что они сокращают расстояние между мыслью, черновиком и готовым постом."
        ),
    },
    {
        "id": 2,
        "content_type": "gallery",
        "username": "neuro.notes",
        "display_name": "Neuro Notes",
        "avatar": "NN",
        "accent": "#ff4f8b",
        "media": [
            {
                "type": "image",
                "source": "linear-gradient(135deg, #2b1438 0%, #b83280 48%, #f8d66d 100%)",
                "alt": "AI content strategy cover",
            },
            {
                "type": "image",
                "source": "linear-gradient(135deg, #0f172a 0%, #2563eb 48%, #7dd3fc 100%)",
                "alt": "Telegram adaptation slide",
            },
            {
                "type": "image",
                "source": "linear-gradient(135deg, #1f2937 0%, #f97316 48%, #fde68a 100%)",
                "alt": "Instagram adaptation slide",
            },
        ],
        "telegram_text": (
            "Мини-процесс для контента с AI: сначала тезис, затем три угла подачи, потом "
            "адаптация под площадку. Telegram любит плотный смысл, Instagram — образ и "
            "ритм, Threads — короткую мысль, которую легко продолжить."
        ),
        "instagram_text": (
            "Один пост не должен одинаково звучать везде. Для Instagram важны первые "
            "строки, визуальная сцена и ощущение сохранённой заметки. AI помогает сделать "
            "варианты, но финальный выбор всё ещё должен быть человеческим."
        ),
        "threads_text": (
            "Контент с AI работает лучше, когда вы не просите «напиши пост», а задаёте "
            "роль площадки: объясни глубже, сделай визуальнее, сократи до одной сильной мысли."
        ),
    },
    {
        "id": 3,
        "content_type": "long_text",
        "username": "future.stack",
        "display_name": "Future Stack",
        "avatar": "FS",
        "accent": "#7c5cff",
        "media": [],
        "telegram_text": (
            "Следующий этап автоматизации — не кнопка «сгенерировать», а редакторская "
            "панель, где человек видит версии для разных каналов, быстро правит тон и "
            "решает, куда публиковать.\n\n"
            "В такой системе важно видеть не только итоговый текст, но и то, как он поведёт "
            "себя в каждом канале: где он станет слишком длинным, где потеряет ритм, а где "
            "потребует визуальную опору. Именно поэтому предпросмотр должен понимать тип "
            "контента, а не просто вставлять всё в одну универсальную карточку."
        ),
        "instagram_text": (
            "Будущее контент-команд похоже на cockpit: несколько версий поста, визуальный "
            "предпросмотр, быстрые правки и понятная отправка. AI делает черновики, а "
            "человек управляет смыслом, контекстом и моментом публикации.\n\n"
            "Если текст получается большим, интерфейс должен сохранять аккуратность: "
            "не растягивать экран бесконечно, не ломать подпись и не прятать действия."
        ),
        "threads_text": (
            "Лучшие AI-инструменты для контента будут не «генераторами текста», а системами "
            "принятия решений: что сказать, где сказать и какой вариант уже готов.\n\n"
            "Длинный пост должен превращаться в читаемый тред, а не в один тяжёлый блок."
        ),
    },
]


def infer_content_type(post: dict[str, Any]) -> str:
    """Classify post shape so renderers can choose the right preview template."""
    media = post.get("media", [])
    texts = [
        post.get("telegram_text", ""),
        post.get("instagram_text", ""),
        post.get("threads_text", ""),
    ]
    longest_text_length = max(len(text) for text in texts)

    if not media:
        return "long_text" if longest_text_length > 500 else "text_only"
    if len(media) == 1:
        return "long_text" if longest_text_length > 500 else "single_image"
    return "gallery"


def normalize_text(value: Any) -> str:
    """Keep preview text renderable even when upstream data is empty or malformed."""
    if value is None:
        return EMPTY_TEXT_PLACEHOLDER

    text = str(value).strip()
    return text or EMPTY_TEXT_PLACEHOLDER


def normalize_media_item(item: Any, index: int) -> dict[str, Any]:
    """Normalize one media item into a small preview-safe shape."""
    if isinstance(item, str):
        return {
            "type": "image",
            "source": item,
            "alt": f"Post media {index + 1}",
        }

    if not isinstance(item, dict):
        return {
            "type": "image",
            "source": "linear-gradient(135deg, #20242c 0%, #6b7280 48%, #d1d5db 100%)",
            "alt": f"Post media {index + 1}",
        }

    media_type = str(item.get("type") or "image").lower()
    if media_type not in {"image", "video", "link"}:
        media_type = "image"

    source = item.get("source") or item.get("url") or item.get("preview")
    source = str(source).strip() if source else ""
    if not source:
        source = "linear-gradient(135deg, #20242c 0%, #6b7280 48%, #d1d5db 100%)"

    return {
        "type": media_type,
        "source": source,
        "width": item.get("width", 0),
        "height": item.get("height", 0),
        "duration": item.get("duration", 0),
        "poster": str(item.get("poster") or ""),
        "alt": str(item.get("alt") or f"Post media {index + 1}"),
    }


def normalize_post(post: dict[str, Any]) -> dict[str, Any]:
    """Prepare a post for preview while keeping the current UI backward-compatible."""
    normalized = dict(post)
    normalized["telegram_text"] = normalize_text(normalized.get("telegram_text"))
    normalized["instagram_text"] = normalize_text(normalized.get("instagram_text"))
    normalized["threads_text"] = normalize_text(normalized.get("threads_text"))
    # A live post without a caption is valid; do not invent text for it.
    if normalized.get("read_only"):
        for network in SOCIAL_TEXT_LIMITS:
            if normalized[f"{network}_text"] == EMPTY_TEXT_PLACEHOLDER:
                normalized[f"{network}_text"] = ""
    visible_networks = normalized.get("available_networks", list(SOCIAL_TEXT_LIMITS))

    media = list(normalized.get("media", []))

    if not media and normalized.get("image"):
        media = [
            {
                "type": "image",
                "source": normalized["image"],
                "alt": "Post visual",
            }
        ]

    normalized_media = [
        normalize_media_item(item, index)
        for index, item in enumerate(media)
    ]
    normalized["media"] = normalized_media
    normalized["media_count"] = len(normalized_media)
    normalized["media_overflow_count"] = max(len(media) - len(normalized_media), 0)
    normalized["content_type"] = normalized.get("content_type") or infer_content_type(normalized)
    normalized["text_profile"] = {
        network: platform_text_length(network, normalized.get(f"{network}_text", ""))
        for network in SOCIAL_TEXT_LIMITS
    }
    normalized["preview_flags"] = {
        "has_empty_text": any(
            normalized.get(f"{network}_text") in ("", EMPTY_TEXT_PLACEHOLDER)
            for network in visible_networks
        ),
        "has_very_long_text": any(
            normalized["text_profile"].get(network, 0) > VERY_LONG_TEXT_LIMIT
            for network in visible_networks
        ),
        "has_many_media": len(media) > 4,
        "media_was_limited": False,
    }
    normalized["limit_profile"] = {
        network: {
            "limit": limit,
            "length": normalized["text_profile"][network],
            "is_over_limit": normalized["text_profile"][network] > limit,
        }
        for network, limit in SOCIAL_TEXT_LIMITS.items()
    }

    first_image = next((item for item in normalized_media if item.get("type") == "image"), None)
    normalized["image"] = (
        first_image["source"]
        if first_image
        else "linear-gradient(135deg, #20242c 0%, #6b7280 48%, #d1d5db 100%)"
    )
    return normalized


def get_posts() -> list[dict[str, Any]]:
    """Return prepared posts. Swap this body for a DB query during integration."""
    return [normalize_post(post) for post in POSTS]


def get_post_by_id(post_id: int) -> dict[str, Any] | None:
    """Return one prepared post by its preview URL identifier."""
    return next((post for post in get_posts() if post["id"] == post_id), None)


# 2. Rendering. HTML, CSS and JS intentionally live in this file for easy testing.
def render_page(post: dict[str, Any]) -> str:
    # Text from Telegram must not be able to terminate the inline script.
    post_json = json.dumps(post, ensure_ascii=False).replace("<", "\\u003c")
    source_link = str(post.get("source_link") or "")
    parsed_source_link = urlparse(source_link)
    source_button = ""
    if (SHOW_SOURCE_BUTTON and parsed_source_link.scheme == "https"
            and parsed_source_link.netloc.lower() == "t.me"):
        source_button = (
            f'<a class="source-link" href="{html.escape(source_link, quote=True)}" '
            'aria-label="Открыть исходный пост в Telegram">📎 Источник</a>'
        )
    return f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <title>Ghosted Web Preview</title>
  <script>
    const themePreferenceKey = "ghosted-preview-theme";
    const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");
    let explicitTheme = null;
    try {{
      const saved = localStorage.getItem(themePreferenceKey);
      if (saved === "light" || saved === "dark") explicitTheme = saved;
    }} catch (_) {{ /* Storage may be disabled in an embedded browser. */ }}

    function applyTheme(theme) {{
      document.documentElement.dataset.theme = theme;
      const button = document.getElementById("theme-toggle");
      if (button) {{
        button.textContent = theme === "dark" ? "☀ Светлая" : "☾ Тёмная";
        button.setAttribute("aria-pressed", String(theme === "dark"));
        button.setAttribute("aria-label", theme === "dark"
          ? "Включить светлую тему" : "Включить тёмную тему");
      }}
    }}

    applyTheme(explicitTheme || (systemTheme.matches ? "dark" : "light"));
    systemTheme.addEventListener("change", (event) => {{
      if (!explicitTheme) applyTheme(event.matches ? "dark" : "light");
    }});
  </script>
  <style>
    :root {{
      color-scheme: light;
      --bg: #f4f6f8;
      --surface: #ffffff;
      --ink: #121417;
      --muted: #68707c;
      --line: #dfe4ea;
      --soft: #eef2f5;
      --telegram: #229ed9;
      --instagram: #e4405f;
      --threads: #101010;
      --ok: #0f9f6e;
      --page-top: #fbfcfd;
      --secondary-ink: #39404a;
      --telegram-bg: #dceef7;
      --telegram-bubble: #ffffff;
      --telegram-ink: #121417;
      --telegram-link: #0068b2;
      --warning-bg: #fff7ed;
      --warning-line: #fed7aa;
      --warning-ink: #9a3412;
      --danger-bg: #fef2f2;
      --danger-line: #fca5a5;
      --danger-ink: #991b1b;
      --success-bg: #ecfdf5;
      --success-line: #9ddfc9;
      --success-ink: #075f43;
      --primary-bg: #121417;
      --primary-ink: #ffffff;
      font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }}

    :root[data-theme="dark"] {{
      color-scheme: dark;
      --bg: #1e1e1e;
      --page-top: #1e1e1e;
      --surface: #292929;
      --ink: #eeeeee;
      --muted: #b0b0b0;
      --secondary-ink: #d0d0d0;
      --line: #454545;
      --soft: #383838;
      --telegram-bg: #1e1e1e;
      --telegram-bubble: #333333;
      --telegram-ink: #eeeeee;
      --telegram-link: #57b5ff;
      --telegram: #54b9ee;
      --instagram: #ff7894;
      --threads: #edf2f7;
      --warning-bg: #39291a;
      --warning-line: #76502b;
      --warning-ink: #ffd09b;
      --danger-bg: #451a1a;
      --danger-line: #7f1d1d;
      --danger-ink: #fecaca;
      --success-bg: #153b30;
      --success-line: #34765d;
      --success-ink: #a2edcb;
      --primary-bg: #b8dfff;
      --primary-ink: #102438;
    }}

    * {{ box-sizing: border-box; }}

    html {{
      overflow-x: hidden;
    }}

    body {{
      margin: 0;
      min-height: 100vh;
      min-height: 100dvh;
      overflow-x: hidden;
      background:
        radial-gradient(circle at 12% 0%, rgba(34, 158, 217, .12), transparent 28rem),
        linear-gradient(180deg, var(--page-top) 0%, var(--bg) 28rem);
      color: var(--ink);
    }}

    .preview-shell {{
      width: min(100%, 40rem);
      margin: 0 auto;
      padding:
        max(12px, env(safe-area-inset-top))
        max(12px, env(safe-area-inset-right))
        max(28px, env(safe-area-inset-bottom))
        max(12px, env(safe-area-inset-left));
    }}

    body.live-preview {{
      background: var(--telegram-bg);
    }}

    .live-preview .brand h1 {{
      font-size: 20px;
      line-height: 1.2;
    }}

    .live-preview .brand p {{
      font-size: 12px;
    }}

    .topbar {{
      position: sticky;
      top: 0;
      z-index: 5;
      display: grid;
      gap: 10px;
      padding: 4px 2px 16px;
      backdrop-filter: blur(16px);
    }}

    .topbar-main {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 14px;
    }}

    .brand h1 {{
      margin: 0;
      font-size: clamp(24px, 6vw, 38px);
      line-height: 1;
      letter-spacing: 0;
    }}

    .brand p {{
      margin: 7px 0 0;
      color: var(--muted);
      font-size: 14px;
    }}

    .status-pill {{
      flex: 0 0 auto;
      border: 1px solid var(--line);
      background: var(--surface);
      border-radius: 999px;
      padding: 9px 12px;
      font-size: 13px;
      color: var(--secondary-ink);
      box-shadow: 0 8px 28px rgba(31, 42, 55, .08);
    }}

    .preview-app {{
      width: 100%;
      min-width: 0;
    }}

    .topbar-actions {{
      display: flex;
      align-items: center;
      gap: 8px;
      flex-shrink: 0;
    }}

    .theme-toggle {{
      min-height: 44px;
      padding: 9px 12px;
      border: 1px solid var(--line);
      border-radius: 999px;
      background: var(--surface);
      color: var(--ink);
      font-size: 13px;
      font-weight: 700;
      white-space: nowrap;
      cursor: pointer;
    }}

    .theme-toggle:hover {{ background: var(--soft); }}
    .source-link {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      min-height: 44px;
      padding: 9px 12px;
      border: 1px solid var(--line);
      border-radius: 999px;
      background: var(--surface);
      color: var(--ink);
      font-size: 13px;
      font-weight: 700;
      text-decoration: none;
      white-space: nowrap;
    }}
    .source-link:hover {{ background: var(--soft); }}
    button:focus-visible, a:focus-visible {{
      outline: 2px solid var(--telegram);
      outline-offset: 3px;
    }}

    .preview-root {{
      display: grid;
      gap: 16px;
    }}

    .platform-tabs {{
      display: flex;
      gap: 6px;
      flex-wrap: nowrap;
      overflow-x: auto;
      scrollbar-width: none;
    }}

    .platform-tabs::-webkit-scrollbar {{ display: none; }}

    .platform-tabs button {{
      flex: 1 0 auto;
      min-height: 44px;
      padding: 8px;
      font-size: 13px;
      border-radius: 8px;
      border: 1px solid var(--line);
      background: var(--surface);
      color: var(--ink);
      cursor: pointer;
    }}

    .platform-tabs button[aria-pressed="true"] {{
      background: var(--soft);
      border-color: var(--telegram);
    }}

    .platform-notice {{
      padding: 10px 12px;
      border: 1px solid var(--line);
      border-radius: 8px;
      color: var(--secondary-ink);
      background: var(--surface);
      font-size: 13px;
      line-height: 1.45;
    }}

    .platform-notice.is-limit-exceeded {{
      border-color: var(--danger-line);
      color: var(--danger-ink);
      background: var(--danger-bg);
      font-weight: 700;
    }}

    .btn-select.is-limit-exceeded,
    .btn-select.is-limit-exceeded:disabled {{
      border: 1px solid var(--danger-line);
      color: var(--danger-ink);
      background: var(--danger-bg);
      cursor: not-allowed;
      opacity: 1;
    }}

    .edit-feedback {{
      margin: 0;
      color: var(--danger-ink);
      font-size: 13px;
      line-height: 1.4;
    }}

    .post-group {{
      display: grid;
      gap: 16px;
    }}

    .post-title {{
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: 12px;
      padding: 0 2px;
      flex-wrap: wrap;
    }}

    .post-title h2 {{
      margin: 0;
      font-size: 18px;
    }}

    .post-title span {{
      color: var(--muted);
      font-size: 13px;
    }}

    .preview-stack {{
      display: grid;
      gap: 18px;
    }}

    .network-section {{
      display: grid;
      gap: 10px;
      min-width: 0;
    }}

    .network-actions {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 8px;
    }}

    .section-arrow {{
      color: #8a94a3;
      text-align: center;
      font-size: 22px;
      line-height: 1;
      margin: 1px 0 3px;
    }}

    .preview-card {{
      overflow: hidden;
      min-width: 0;
      background: var(--surface);
      border: 1px solid var(--line);
      border-radius: 8px;
      box-shadow: 0 16px 42px rgba(25, 32, 45, .08);
    }}

    .platform-label {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      padding: 10px 12px;
      border-bottom: 1px solid var(--line);
      color: var(--secondary-ink);
      font-size: 13px;
      font-weight: 700;
      min-width: 0;
    }}

    .platform-label span {{
      min-width: 0;
      overflow-wrap: anywhere;
    }}

    .label-dot {{
      width: 9px;
      height: 9px;
      border-radius: 50%;
      display: inline-block;
      margin-right: 7px;
      vertical-align: 1px;
    }}

    .avatar {{
      display: grid;
      place-items: center;
      flex: 0 0 auto;
      width: 38px;
      height: 38px;
      border-radius: 50%;
      color: #fff;
      font-weight: 800;
      font-size: 13px;
      background: var(--avatar-bg, #111);
    }}

    .media {{
      aspect-ratio: 1 / .82;
      width: 100%;
      max-width: 100%;
      min-height: 0;
      background: var(--image-bg);
      position: relative;
      display: grid;
      place-items: center;
      color: rgba(255,255,255,.92);
      overflow: hidden;
    }}

    .media::before {{
      content: "";
      position: absolute;
      inset: 0;
      background:
        linear-gradient(120deg, rgba(255,255,255,.18), transparent 34%),
        repeating-linear-gradient(90deg, rgba(255,255,255,.08) 0 1px, transparent 1px 46px);
      opacity: .75;
    }}

    .media.media-photo {{
      aspect-ratio: auto;
      min-width: 0;
      min-height: 0;
      background: #111;
      text-decoration: none;
    }}

    .media.media-video {{
      aspect-ratio: auto;
      min-width: 0;
      background: #111;
    }}

    .media.media-photo::before, .media.media-video::before {{
      content: none;
    }}

    .media-photo img, .media-video video {{
      display: block;
      width: auto;
      height: auto;
      max-width: 100%;
      max-height: min(70vh, 560px);
      object-fit: contain;
    }}

    .video-error {{
      padding: 10px;
      font-size: 13px;
      color: #fff;
      overflow-wrap: anywhere;
    }}

    .video-error a {{ color: #8dccff; }}
    .video-error[hidden] {{ display: none; }}

    .media-mark {{
      position: relative;
      width: clamp(56px, 22vw, 86px);
      height: clamp(56px, 22vw, 86px);
      border-radius: 24px;
      display: grid;
      place-items: center;
      background: rgba(255,255,255,.18);
      border: 1px solid rgba(255,255,255,.42);
      font-size: 30px;
      font-weight: 900;
      backdrop-filter: blur(8px);
      max-width: 42%;
      max-height: 42%;
    }}

    .media-caption {{
      position: absolute;
      right: 10px;
      bottom: 10px;
      z-index: 1;
      border-radius: 999px;
      padding: 5px 9px;
      background: rgba(18,20,23,.56);
      color: #fff;
      font-size: 12px;
      font-weight: 800;
      backdrop-filter: blur(8px);
    }}

    .media-gallery {{
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 3px;
      background: #111;
      align-items: center;
    }}

    .media-gallery .media:not(.media-photo):not(.media-video) {{
      aspect-ratio: 1 / 1;
    }}

    .media-gallery .media-photo img {{
      max-height: min(50vh, 320px);
    }}

    .media-gallery.telegram-album {{
      display: block;
      position: relative;
      width: 100%;
      overflow: hidden;
    }}

    .telegram-album .album-item {{
      position: absolute;
      min-width: 0;
      overflow: hidden;
      border-radius: 4px;
    }}

    .telegram-album .album-item > .media {{
      width: 100%;
      height: 100%;
      aspect-ratio: auto;
    }}

    .telegram-album .media-photo img, .telegram-album .media-video video {{
      width: 100%;
      height: 100%;
      max-height: none;
      object-fit: cover;
    }}

    .telegram-album .video-error {{
      position: absolute;
      inset: 0;
      background: #111;
    }}

    .preview-warning {{
      margin: 8px 12px 0;
      padding: 8px 10px;
      border-radius: 8px;
      background: var(--warning-bg);
      border: 1px solid var(--warning-line);
      color: var(--warning-ink);
      font-size: 12px;
      line-height: 1.35;
    }}

    .telegram-card {{
      border: 0;
      border-radius: 0;
      box-shadow: none;
      background: transparent;
      overflow: visible;
    }}

    .telegram-body {{
      padding: 8px 0 8px 6px;
      background: var(--telegram-bg);
    }}

    .telegram-bubble {{
      position: relative;
      width: 100%;
      max-width: 36rem;
      background: var(--telegram-bubble);
      color: var(--telegram-ink);
      border-radius: 18px 18px 18px 6px;
    }}

    .telegram-bubble.has-media {{
      max-width: 26rem;
    }}

    .telegram-bubble::before {{
      content: "";
      position: absolute;
      left: -5px;
      bottom: 0;
      width: 12px;
      height: 12px;
      background: var(--telegram-bubble);
      border-radius: 0 0 10px 0;
      transform: skewX(-25deg);
    }}

    .telegram-content {{
      position: relative;
      border-radius: inherit;
      overflow: hidden;
    }}

    .thread-head {{
      display: flex;
      align-items: center;
      gap: 10px;
      padding: 10px 12px 2px;
    }}

    .name-lines {{
      min-width: 0;
    }}

    .name-lines strong {{
      display: block;
      font-size: 14px;
      line-height: 1.2;
      overflow-wrap: anywhere;
    }}

    .name-lines span {{
      color: var(--muted);
      font-size: 12px;
    }}

    .text {{
      white-space: pre-wrap;
      overflow-wrap: anywhere;
      word-break: break-word;
      hyphens: auto;
      line-height: 1.42;
      font-size: clamp(14px, 3.8vw, 16px);
    }}

    .telegram-text {{ padding: 9px 12px 10px; }}

    .telegram-text .text {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 16px;
      line-height: 1.3;
      hyphens: none;
    }}

    .telegram-text a {{
      color: var(--telegram-link);
      text-decoration: none;
    }}

    .telegram-text a:hover {{
      text-decoration: underline;
    }}

    button, textarea {{
      font: inherit;
    }}

    .btn {{
      min-height: 44px;
      border: 0;
      border-radius: 8px;
      padding: 10px 13px;
      font-weight: 800;
      cursor: pointer;
      min-width: 0;
      overflow-wrap: anywhere;
    }}

    .btn:disabled {{ cursor: wait; opacity: .7; }}

    .btn-edit {{ background: var(--soft); color: var(--ink); }}
    .btn-publish {{ background: var(--primary-bg); color: var(--primary-ink); }}
    .btn-save {{ background: var(--ok); color: white; }}
    .btn-select {{ background: var(--surface); color: var(--ink); border: 1px solid var(--line); }}
    .btn-select.is-selected {{ background: var(--success-bg); color: var(--success-ink); border: 1px solid var(--success-line); }}

    .editor {{
      display: none;
      gap: 8px;
      padding: 10px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: var(--surface);
    }}

    .editor.is-open {{ display: grid; }}

    .platform-edit-form {{
      display: grid;
      gap: 8px;
      padding: 10px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: var(--surface);
    }}

    .platform-edit-form label {{
      color: var(--secondary-ink);
      font-size: 14px;
      font-weight: 700;
    }}

    .platform-edit-form textarea {{ min-height: 86px; }}

    .platform-edit-buttons {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 8px;
    }}

    .btn-cancel {{ background: var(--soft); color: var(--ink); }}

    .editor-top {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      font-weight: 700;
      color: var(--secondary-ink);
      flex-wrap: wrap;
    }}

    textarea {{
      width: 100%;
      max-width: 100%;
      min-height: 132px;
      resize: vertical;
      padding: 11px;
      line-height: 1.42;
      overflow-wrap: anywhere;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: var(--surface);
      color: var(--ink);
    }}

    .publish-result {{
      display: none;
      padding: 11px 12px;
      border-radius: 8px;
      background: var(--success-bg);
      border: 1px solid var(--success-line);
      color: var(--success-ink);
      font-size: 14px;
      line-height: 1.45;
    }}

    .publish-result.is-open {{ display: block; }}

    .final-publish {{
      display: grid;
      gap: 10px;
      padding: 2px 0 8px;
    }}

    .final-publish .btn {{
      min-height: 50px;
      font-size: 16px;
    }}

    .publish-all-panel {{
      display: grid;
      gap: 9px;
      width: min(100%, 780px);
      margin: 12px auto;
      padding: 0 12px;
    }}

    .publish-all-actions {{ display: grid; gap: 8px; }}

    .publish-all-panel .btn {{
      min-height: 50px;
      font-size: 16px;
      background: var(--success-bg);
      color: var(--success-ink);
      border: 1px solid var(--success-line);
    }}

    .publish-all-panel .btn:disabled {{ cursor: wait; opacity: .7; }}

    .publish-all-panel .btn[data-action="fact-check"] {{
      background: var(--surface);
      color: var(--ink);
      border: 1px solid var(--line);
    }}

    .fact-check-header {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
    }}

    .fact-check-title {{ color: var(--ink); font-size: 14px; font-weight: 700; }}

    .publish-all-panel .btn[data-action="toggle-fact-check"] {{
      flex: 0 0 auto;
      min-height: 34px;
      padding: 4px 10px;
      background: transparent;
      color: var(--muted);
      border: 1px solid var(--line);
      border-radius: 999px;
      font-size: 13px;
      white-space: nowrap;
    }}

    .publish-all-result {{
      padding: 11px 12px;
      border-radius: 8px;
      background: var(--surface);
      border: 1px solid var(--line);
      color: var(--ink);
      font-size: 14px;
      line-height: 1.45;
      overflow-wrap: anywhere;
    }}

    .publish-all-result ul {{ margin: 0; padding-left: 20px; }}

    .fact-check-report {{ white-space: pre-wrap; }}

    .post-moderation {{
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto;
      align-items: center;
      gap: 10px;
      padding-top: 4px;
    }}
    .moderation-note {{ color: var(--muted); font-size: 13px; line-height: 1.4; }}
    .moderation-actions {{ display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 8px; }}
    .publish-all-panel .btn[data-action="mark-unverified"] {{
      min-height: 40px; padding: 7px 12px; background: #fff7e8; color: #8b5b00;
      border: 1px solid #efd49d; font-size: 14px;
    }}
    .publish-all-panel .btn[data-action="reject-post"] {{
      min-height: 40px; padding: 7px 12px; background: transparent; color: #b42318;
      border: 1px solid #e5b5b1; font-size: 14px;
    }}
    .publish-all-panel .btn[data-action="mark-unverified"].is-marked {{
      background: #fff7e8; color: #8b5b00; border-color: #efd49d; cursor: default;
    }}
    .moderation-status {{
      padding: 10px 12px; border-radius: 10px; background: #fff7e8;
      color: #754f09; border: 1px solid #efd49d; font-size: 14px; line-height: 1.45;
    }}
    .moderation-status[hidden] {{ display: none; }}
    .moderation-status.is-success {{ background: var(--success-bg); color: var(--success-ink); border-color: var(--success-line); }}
    .preview-warning.is-unverified {{
      margin: 10px 0; padding: 10px 12px; border-radius: 10px;
      background: #fff7e8; color: #754f09; border: 1px solid #efd49d;
      font-size: 14px; line-height: 1.4;
    }}
    .reject-dialog {{
      width: min(420px, calc(100% - 32px)); border: 1px solid var(--line);
      border-radius: 18px; padding: 22px; color: var(--ink); background: var(--surface);
      box-shadow: 0 24px 80px #0005;
    }}
    .reject-dialog::backdrop {{ background: #1119; backdrop-filter: blur(3px); }}
    .reject-dialog h2 {{ margin: 0 0 8px; font-size: 20px; }}
    .reject-dialog p {{ margin: 0 0 18px; color: var(--muted); line-height: 1.5; }}
    .reject-dialog-actions {{ display: flex; justify-content: flex-end; gap: 8px; }}
    .reject-dialog .btn {{ min-height: 42px; padding: 8px 13px; }}
    .reject-dialog .btn-confirm {{ color: #fff; background: #b42318; border: 1px solid #b42318; }}

    @media (max-width: 520px) {{
      .post-moderation {{ grid-template-columns: 1fr; align-items: stretch; }}
      .moderation-actions {{ display: grid; grid-template-columns: 1fr 1fr; }}
      .moderation-actions .btn {{ width: 100%; }}
    }}

    @media (max-width: 520px) {{
      .preview-shell {{
        padding:
          max(8px, env(safe-area-inset-top))
          max(8px, env(safe-area-inset-right))
          max(20px, env(safe-area-inset-bottom))
          max(8px, env(safe-area-inset-left));
      }}
      .topbar-main {{ align-items: flex-start; }}
      .brand {{ min-width: 0; }}
      .brand h1 {{ overflow-wrap: anywhere; }}
      .status-pill {{ display: none; }}
      .post-group {{ gap: 10px; }}
    }}

    @media (max-width: 340px) {{
      .network-actions {{ grid-template-columns: 1fr; }}
      .btn {{ min-height: 42px; padding-inline: 10px; }}
      .platform-label {{ align-items: flex-start; flex-direction: column; }}
      .media-gallery {{ grid-template-columns: 1fr; }}
    }}
    {INSTAGRAM_CSS}
    {THREADS_CSS}
    {TIKTOK_CSS}
    {REELS_CSS}
  </style>
</head>
<body class="{'live-preview' if post.get('read_only') else ''}">
  <main class="preview-shell">
    <header class="topbar">
      <div class="topbar-main">
        <div class="brand">
          <h1>Ghosted Preview</h1>
          <p>Уникальная ссылка предпросмотра одного поста</p>
        </div>
        <div class="topbar-actions">
          <div class="status-pill">{'Предпросмотр' if post.get('read_only') else 'Локальный прототип'}</div>
          {source_button}
          <button type="button" class="theme-toggle" id="theme-toggle" data-action="toggle-theme" aria-label="Включить тёмную тему" aria-pressed="false">☾ Тёмная</button>
        </div>
      </div>
    </header>
    {f'''<section class="publish-all-panel" aria-label="Общие действия с постом">
      <div class="publish-all-actions">
        <button type="button" class="btn btn-publish" data-action="publish-all">🚀 Опубликовать выбранные соцсети</button>
        <button type="button" class="btn" data-action="fact-check">🔎 Проверить информацию</button>
      </div>
      <div class="post-moderation">
        <div class="moderation-note">Управление статусом исходного поста</div>
        <div class="moderation-actions">
          <button type="button" class="btn" data-action="mark-unverified">⚠️ Недостоверная информация</button>
          <button type="button" class="btn" data-action="reject-post">🗑 Отклонить</button>
        </div>
      </div>
      <div class="moderation-status{' is-success' if 'Информация не подтверждена' in post.get('telegram_text', '') else ''}" id="moderation-status" role="status" aria-live="polite"{' hidden' if 'Информация не подтверждена' not in post.get('telegram_text', '') else ''}>{'Пост отмечен как непроверенный. Проверьте информацию перед публикацией.' if 'Информация не подтверждена' in post.get('telegram_text', '') else ''}</div>
      <div class="publish-all-result" id="publish-all-result" role="status" aria-live="polite" hidden></div>
      <div class="publish-all-result fact-check-result" id="fact-check-result" role="status" aria-live="polite" hidden>
        <div class="fact-check-header">
          <strong class="fact-check-title">Результат проверки</strong>
          <button type="button" class="btn" data-action="toggle-fact-check" aria-expanded="true" aria-controls="fact-check-report">⌃ Свернуть</button>
        </div>
        <div class="fact-check-report" id="fact-check-report"></div>
      </div>
    </section>''' if post.get('read_only') else ''}
    {'''<dialog class="reject-dialog" id="reject-dialog" aria-labelledby="reject-dialog-title">
      <h2 id="reject-dialog-title">Отклонить пост?</h2>
      <p>Уведомление с постом будет удалено из Telegram, а в статистике появится отметка об отклонении.</p>
      <div class="reject-dialog-actions">
        <button type="button" class="btn" data-action="cancel-reject">Оставить</button>
        <button type="button" class="btn btn-confirm" data-action="confirm-reject">Отклонить пост</button>
      </div>
    </dialog>''' if post.get('read_only') else ''}
    <div class="preview-app">
      <section id="preview-root" class="preview-root" aria-label="Предпросмотр поста"></section>
    </div>
  </main>

  <script>
    const sourcePost = {post_json};
    {ALBUM_LAYOUT_JS}
    {INSTAGRAM_JS}
    {THREADS_JS}
    {TIKTOK_JS}
    {REELS_JS}
    const networks = [
      {{ key: "telegram", title: "Telegram", color: "var(--telegram)" }},
      {{ key: "instagram", title: "Instagram", color: "var(--instagram)" }},
      {{ key: "threads", title: "Threads", color: "var(--threads)" }},
    ];

    const state = {{
      ...sourcePost,
      activeNetwork: 'telegram',
      unverified: String(sourcePost.telegram_text || '').includes('Информация не подтверждена'),
      post_rejected: false,
      selected: {{
        telegram: sourcePost.default_networks?.includes('telegram') ?? true,
        instagram: sourcePost.default_networks?.includes('instagram') ?? true,
        threads: sourcePost.default_networks?.includes('threads') ?? true,
        tiktok: false,
        reels: false,
      }},
      editing: {{ telegram: false, instagram: false, threads: false }},
      edit_prompt_open: {{ telegram: false, instagram: false, threads: false }},
      edit_instructions: {{ telegram: '', instagram: '', threads: '' }},
      edit_messages: {{}},
      drafts: {{
        telegram: sourcePost.telegram_text,
        instagram: sourcePost.instagram_text,
        threads: sourcePost.threads_text,
      }},
    }};

    function escapeHtml(value) {{
      return String(value)
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replaceAll('"', "&quot;")
        .replaceAll("'", "&#039;");
    }}

    function textFor(post, network) {{
      return post[`${{network}}_text`];
    }}

    function platformTextLength(network, text) {{
      const characters = Array.from(String(text || ""));
      if (network !== "threads") return characters.length;
      return characters.reduce((total, character) => {{
        const code = character.codePointAt(0);
        const emojiComponent = (code >= 0x1f000 && code <= 0x1faff)
          || (code >= 0x1fc00 && code <= 0x1fffd)
          || (code >= 0x2600 && code <= 0x27bf)
          || (code >= 0x2300 && code <= 0x23ff)
          || (code >= 0x2b00 && code <= 0x2bff)
          || (code >= 0x1f1e6 && code <= 0x1f1ff)
          || (code >= 0x1f3fb && code <= 0x1f3ff)
          || (code >= 0xe0020 && code <= 0xe007f)
          || [0x200d, 0x20e3, 0xfe0e, 0xfe0f].includes(code);
        return total + (emojiComponent ? new TextEncoder().encode(character).length : 1);
      }}, 0);
    }}

    function canSelectNetwork(post, network) {{
      if (network === "telegram") return true;
      const limit = post.limit_profile?.[network]?.limit || (network === "instagram" ? 2200 : 500);
      return platformTextLength(network, textFor(post, network)) <= limit;
    }}

    function clearInvalidSelections(post) {{
      for (const network of networks) {{
        if (!canSelectNetwork(post, network.key)) post.selected[network.key] = false;
      }}
    }}

    function renderAvatar(post) {{
      return `<div class="avatar" style="--avatar-bg: ${{escapeHtml(post.accent)}}">${{escapeHtml(post.avatar)}}</div>`;
    }}

    function renderText(post, network, className = "") {{
      if (!textFor(post, network)) return "";
      return `
        <div class="text ${{className}}">${{network === "telegram" ? (post.telegram_html ?? renderTelegramLinks(textFor(post, network))) : escapeHtml(textFor(post, network))}}</div>
      `;
    }}

    function renderTelegramLinks(text) {{
      // Escape each text segment and URL separately; never accept raw post HTML.
      const pattern = /https?:\\/\\/[^\\s<>]+|@[a-zA-Z0-9_]{{5,32}}\\b/g;
      let result = "";
      let cursor = 0;
      for (const match of text.matchAll(pattern)) {{
        const start = match.index;
        let label = match[0];
        if (label.startsWith("@") && start > 0 && /[\\w@]/.test(text[start - 1])) continue;
        if (!label.startsWith("@")) label = label.replace(/[.,!?;:]+$/, "");
        const href = label.startsWith("@") ? `https://t.me/${{label.slice(1)}}` : label;
        result += escapeHtml(text.slice(cursor, start));
        result += `<a href="${{escapeHtml(href)}}" target="_blank" rel="noopener noreferrer">${{escapeHtml(label)}}</a>`;
        cursor = start + label.length;
      }}
      return result + escapeHtml(text.slice(cursor));
    }}

    function renderPreviewWarnings(post) {{
      const flags = post.preview_flags || {{}};
      const warnings = [];
      if (flags.has_empty_text && !post.read_only) warnings.push("Текст для одной из версий пока не подготовлен.");
      return warnings.length ? warnings.join("") : "";
    }}

    function renderMediaTile(item, index, total = 1, fallbackImage = "", variant = "") {{
      const source = item.source || item.url || item.preview || fallbackImage;
      const isImageUrl = /^(https?:\\/\\/|\\/(?!\\/))/i.test(source);
      const extraClass = variant === "threads" ? " thread-media" : "";
      if (item.type === "image" && isImageUrl) {{
        return `
          <a class="media media-photo${{extraClass}}" href="${{escapeHtml(source)}}" target="_blank" rel="noopener noreferrer" aria-label="Открыть фото ${{index + 1}} из ${{total}}">
            <img src="${{escapeHtml(source)}}" alt="${{escapeHtml(item.alt || `Фото ${{index + 1}}`)}}" loading="lazy" decoding="async">
            ${{total > 1 && variant !== "telegram" ? `<span class="media-caption">${{index + 1}} / ${{total}}</span>` : ""}}
          </a>
        `;
      }}
      if (item.type === "video" && isImageUrl) {{
        const poster = /^(https?:\\/\\/|\\/(?!\\/))/i.test(item.poster || "") ? ` poster="${{escapeHtml(item.poster)}}"` : "";
        return `
          <div class="media media-video${{extraClass}}">
            <video controls playsinline preload="${{variant === "telegram" ? "metadata" : "none"}}" src="${{escapeHtml(source)}}#t=0.001"${{poster}} aria-label="Видео ${{index + 1}} из ${{total}}"></video>
            <div class="video-error" hidden>Не удалось воспроизвести видео. <a href="${{escapeHtml(source)}}" target="_blank" rel="noopener noreferrer">Открыть файл</a></div>
          </div>
        `;
      }}
      const label = item.type === "image" ? "AI" : item.type.toUpperCase();
      return `
        <div class="media${{extraClass}}" style="--image-bg: ${{escapeHtml(source)}}">
          <div class="media-mark">${{escapeHtml(label)}}</div>
        </div>
      `;
    }}

    function renderMedia(post, variant = "default") {{
      const media = Array.isArray(post.media) ? post.media : [];
      if (!media.length) {{
        return "";
      }}

      if (media.length === 1) {{
        return renderMediaTile(media[0], 0, 1, post.image, variant);
      }}

      if (variant === "telegram") {{
        const ratios = media.map(item => mediaRatio(item.width, item.height));
        const layout = telegramAlbumLayout(ratios);
        return `<div class="media-gallery telegram-album" style="aspect-ratio: ${{layout.width}} / ${{layout.height}}">${{media.map((item, index) =>
          `<div class="album-item" data-ratio="${{ratios[index]}}" style="${{albumItemStyle(layout.items[index], layout)}}">${{renderMediaTile(item, index, media.length, post.image, variant)}}</div>`
        ).join("")}}</div>`;
      }}

      return `
        <div class="media-gallery ${{variant === "threads" ? "thread-media" : ""}}">
          ${{media.map((item, index) => renderMediaTile(item, index, media.length, post.image, variant === "telegram" ? variant : "")).join("")}}
        </div>
      `;
    }}

    function renderTelegram(post) {{
      return `
        <article class="preview-card telegram-card" aria-label="Пост в Telegram">
          <div class="telegram-body">
            <div class="telegram-bubble ${{post.media?.length ? "has-media" : ""}}">
              <div class="telegram-content">
                ${{renderMedia(post, "telegram")}}
                ${{textFor(post, "telegram") ? `<div class="telegram-text">${{renderText(post, "telegram")}}</div>` : ""}}
              </div>
            </div>
          </div>
        </article>
      `;
    }}

    function mediaRatio(width, height) {{
      const value = Number(width) / Number(height);
      return Number.isFinite(value) && value > 0 ? value : 1;
    }}

    function albumItemStyle(item, layout) {{
      return `left:${{100 * item.x / layout.width}}%;top:${{100 * item.y / layout.height}}%;width:${{100 * item.width / layout.width}}%;height:${{100 * item.height / layout.height}}%;`;
    }}

    function updateAlbumGeometry(album) {{
      const items = Array.from(album.children);
      const layout = telegramAlbumLayout(items.map(item => Number(item.dataset.ratio)));
      album.style.aspectRatio = `${{layout.width}} / ${{layout.height}}`;
      items.forEach((item, index) => {{ item.style.cssText = albumItemStyle(layout.items[index], layout); }});
    }}

    function learnMediaSize(event) {{
      const media = event.target;
      if (media.tagName !== "IMG" && media.tagName !== "VIDEO") return;
      const item = media.closest(".album-item");
      if (!item) return;
      const width = media.naturalWidth || media.videoWidth;
      const height = media.naturalHeight || media.videoHeight;
      if (!width || !height) return;
      item.dataset.ratio = String(mediaRatio(width, height));
      // Only change geometry, never replace nodes or interrupt a playing video.
      updateAlbumGeometry(item.parentElement);
    }}

    function renderInstagram(post) {{
      return renderInstagramFeed(platformPost(post, 'instagram'));
    }}

    function renderThreads(post) {{
      return renderThreadsFeed(platformPost(post, 'threads'));
    }}

    function renderNetworkPreview(post, networkKey) {{
      if (networkKey === "telegram") return renderTelegram(post);
      if (networkKey === "instagram") return renderInstagram(post);
      return renderThreads(post);
    }}

    function platformPost(post, network) {{
      if (!post.read_only) return post;
      const profile = post.platform_profiles?.[network] || {{}};
      return {{...post, username: profile.username || '',
        display_name: profile.display_name || profile.username || 'Автор не задан',
        avatar: '?', accent: '#68707c'}};
    }}

    function renderPlatformNotice(post, network) {{
      if (!post.read_only) return '';
      if (canSelectNetwork(post, network)) return '';
      const length = platformTextLength(network, textFor(post, network));
      const limit = post.limit_profile?.[network]?.limit || (network === 'instagram' ? 2200 : 500);
      return `<aside class="platform-notice is-limit-exceeded" role="alert">⚠️ Лимит превышен: ${{length}} / ${{limit}} символов. Сократите текст, чтобы выбрать площадку.</aside>`;
    }}

    function renderNetworkSection(post, networkKey, index, total) {{
      const network = networks.find((item) => item.key === networkKey);
      const canSelect = canSelectNetwork(post, networkKey);
      const isSelected = canSelect && post.selected[networkKey] !== false;
      const isEditing = post.editing[networkKey];
      const canEdit = networkKey !== 'telegram' || Boolean(textFor(post, networkKey)?.trim());
      return `
        <section class="network-section" data-network-section="${{networkKey}}">
          ${{renderPlatformNotice(post, networkKey)}}
          ${{renderNetworkPreview(post, networkKey)}}
          <div class="network-actions">
            ${{post.read_only
              ? `<button class="btn btn-edit" data-action="edit-platform" data-network="${{networkKey}}" ${{isEditing || !canEdit ? 'disabled' : ''}}>${{isEditing ? '⏳ Groq меняет…' : '✏️ Изменить'}}</button>`
              : `<button class="btn btn-edit" data-action="edit" data-network="${{networkKey}}">✏️ Изменить</button>`}}
            <button class="btn btn-select ${{isSelected ? "is-selected" : ""}} ${{canSelect ? "" : "is-limit-exceeded"}}" data-action="toggle-network" data-network="${{networkKey}}" aria-pressed="${{isSelected}}" ${{canSelect ? '' : 'disabled aria-label="Нельзя выбрать: превышен лимит текста"'}}>
              ${{canSelect ? (isSelected ? "✓ Выбрано" : "Выбрать") : "Лимит превышен"}}
            </button>
          </div>
          ${{post.read_only && post.edit_prompt_open[networkKey] ? `<div class="platform-edit-form">
            <label for="edit-instruction-${{networkKey}}">Что изменить в версии ${{network.title}}?</label>
            <textarea id="edit-instruction-${{networkKey}}" data-edit-instruction="${{networkKey}}" maxlength="2000" rows="3" placeholder="Например: сократи текст, сохранив главные факты и ссылки." ${{isEditing ? 'disabled' : ''}}>${{escapeHtml(post.edit_instructions[networkKey])}}</textarea>
            ${{post.edit_messages?.[networkKey] ? `<p class="edit-feedback" role="status">${{escapeHtml(post.edit_messages[networkKey])}}</p>` : ''}}
            <div class="platform-edit-buttons">
              <button class="btn btn-save" data-action="submit-platform-edit" data-network="${{networkKey}}" ${{isEditing ? 'disabled' : ''}}>${{isEditing ? '⏳ Groq меняет…' : 'Применить'}}</button>
              <button class="btn btn-cancel" data-action="cancel-platform-edit" data-network="${{networkKey}}" ${{isEditing ? 'disabled' : ''}}>Отмена</button>
            </div>
          </div>` : ''}}
          ${{post.read_only ? '' : `<div class="editor ${{isEditing ? "is-open" : ""}}" id="editor-${{networkKey}}">
            <div class="editor-top">
              <span>${{network.title}}</span>
              <button class="btn btn-save" data-action="save" data-network="${{networkKey}}">💾 Сохранить</button>
            </div>
            <textarea data-editor-text="${{networkKey}}" aria-label="Текст для ${{network.title}}">${{escapeHtml(post.drafts[networkKey])}}</textarea>
          </div>`}}
          ${{!post.read_only && index < total - 1 ? '<div class="section-arrow">↓</div>' : ''}}
        </section>
      `;
    }}

    function renderPost(post) {{
      const visibleNetworks = networks.filter((network) =>
        !post.available_networks || post.available_networks.includes(network.key));
      const shownNetworks = post.read_only
        ? visibleNetworks.filter(network => network.key === post.activeNetwork)
        : visibleNetworks;
      return `
        <section class="post-group" data-post-id="${{escapeHtml(post.id)}}">
          ${{post.read_only ? `<nav class="platform-tabs" aria-label="Площадка предпросмотра">${{visibleNetworks.map(network =>
            `<button type="button" data-action="preview-network" data-network="${{network.key}}" aria-pressed="${{network.key === post.activeNetwork}}">${{network.title}}</button>`
          ).join('')}}
            <button type="button" data-action="preview-network" data-network="tiktok" aria-pressed="${{post.activeNetwork === 'tiktok'}}">TikTok</button>
            <button type="button" data-action="preview-network" data-network="reels" aria-pressed="${{post.activeNetwork === 'reels'}}">Reels</button>
          </nav>` : ''}}
          ${{post.read_only ? "" : `<div class="post-title"><h2>Пост №${{escapeHtml(post.id)}}</h2><span>${{visibleNetworks.length === 1 ? "Версия для Telegram" : `${{visibleNetworks.length}} версии для публикации`}}</span></div>`}}
          <div class="preview-stack">
            ${{post.read_only && post.activeNetwork === 'tiktok' ? TikTokPreview.render()
              : post.read_only && post.activeNetwork === 'reels' ? ReelsPreview.render(
                post.platform_profiles?.instagram || {{}}, post.instagram_text || post.telegram_text || '')
              : shownNetworks.map((network, index) => renderNetworkSection(post, network.key, index, shownNetworks.length)).join("")}}
          </div>
          ${{post.read_only ? '' : `<div class="final-publish">
            <button class="btn btn-publish" data-action="publish">🚀 Опубликовать выбранные</button>
            <div class="publish-result" id="publish-result"></div>
          </div>`}}
        </section>
      `;
    }}

    function render() {{
      clearInvalidSelections(state);
      const root = document.getElementById("preview-root");
      root.innerHTML = renderPost(state);
      initInstagramPreview(root);
      initThreadsMedia(root);
      TikTokPreview.init(root, state.tiktok_image_url, state.tiktok_enabled !== false,
        state.selected.tiktok, selected => {{ state.selected.tiktok = selected; }});
      ReelsPreview.init(root, state.reels_image_url, state.reels_enabled !== false,
        state.selected.reels, selected => {{ state.selected.reels = selected; }});
      if (state.read_only && state.activeNetwork === 'tiktok') {{
        TikTokPreview.ensureVisuals(state.tiktok_visuals_url);
      }}
      if (state.read_only && state.activeNetwork === 'reels') {{
        ReelsPreview.ensureVisuals(state.reels_visuals_url);
      }}
      // The design tab must not trigger real publishing or fact checking.
      document.querySelectorAll('.publish-all-actions button').forEach(button => {{
        if (['tiktok', 'reels'].includes(state.activeNetwork) && button.dataset.action === 'fact-check') {{
          if (!button.hasAttribute('data-design-disabled')) {{
            button.dataset.wasDisabled = String(button.disabled);
            button.dataset.designDisabled = 'true';
          }}
          button.disabled = true;
        }} else if (button.hasAttribute('data-design-disabled')) {{
          button.disabled = button.dataset.wasDisabled === 'true';
          delete button.dataset.designDisabled;
          delete button.dataset.wasDisabled;
        }}
      }});
      const markButton = document.querySelector('[data-action="mark-unverified"]');
      if (markButton) {{
        markButton.disabled = state.unverified || state.post_rejected;
        markButton.classList.toggle('is-marked', state.unverified);
        markButton.textContent = state.unverified ? '✓ Отмечено как непроверенное' : '⚠️ Недостоверная информация';
      }}
      const rejectButton = document.querySelector('[data-action="reject-post"]');
      if (rejectButton) rejectButton.disabled = state.post_rejected;
      if (state.post_rejected) {{
        document.querySelectorAll('.publish-all-actions button').forEach(button => button.disabled = true);
      }}
    }}

    document.addEventListener("click", async (event) => {{
      const target = event.target.closest("[data-action]");
      if (!target) return;
      if (['tiktok', 'reels'].includes(state.activeNetwork) && target.dataset.action === 'fact-check') return;

      if (target.dataset.action === 'reject-post') {{
        if (!state.post_rejected) document.getElementById('reject-dialog')?.showModal();
        return;
      }}
      if (target.dataset.action === 'cancel-reject') {{
        document.getElementById('reject-dialog')?.close();
        return;
      }}
      if (target.dataset.action === 'mark-unverified' || target.dataset.action === 'confirm-reject') {{
        const action = target.dataset.action === 'confirm-reject' ? 'reject' : 'mark-unverified';
        if (action === 'reject' && state.post_rejected) return;
        target.disabled = true;
        const originalLabel = target.textContent;
        target.textContent = action === 'reject' ? '⏳ Отклоняем…' : '⏳ Сохраняем отметку…';
        const statusBox = document.getElementById('moderation-status');
        statusBox.hidden = false;
        statusBox.classList.remove('is-success');
        statusBox.textContent = action === 'reject' ? 'Удаляю уведомление и записываю результат…' : 'Добавляю отметку к исходному тексту…';
        try {{
          const endpoint = `${{window.location.pathname.replace(/\\/+$/, "")}}/actions`;
          const response = await fetch(endpoint, {{
            method: 'POST', headers: {{ 'Content-Type': 'application/json' }},
            credentials: 'same-origin', body: JSON.stringify({{ action }}),
          }});
          const data = await response.json();
          if (!response.ok) throw new Error(data.error || 'Не удалось выполнить действие.');
          statusBox.classList.add('is-success');
          statusBox.textContent = data.message || 'Готово.';
          if (action === 'mark-unverified') {{
            state.telegram_text = data.text;
            state.telegram_html = renderTelegramLinks(data.text);
            state.unverified = true;
            render();
          }} else {{
            state.post_rejected = true;
            document.getElementById('reject-dialog')?.close();
            render();
          }}
        }} catch (error) {{
          statusBox.textContent = error.message || 'Не удалось связаться с сервером предпросмотра.';
          target.disabled = false;
          target.textContent = originalLabel;
        }}
        return;
      }}

      if (target.dataset.action === "publish-all") {{
        const box = document.getElementById("publish-all-result");
        if (Object.values(state.editing).some(Boolean)
            || Object.values(state.edit_prompt_open).some(Boolean)) {{
          box.hidden = false;
          box.textContent = "Примените инструкцию для Groq или отмените изменение перед публикацией.";
          return;
        }}
        const selectedPlatforms = networks.filter((network) => state.selected[network.key] !== false
          && canSelectNetwork(state, network.key))
          .map((network) => network.key);
        const tiktokSelected = state.selected.tiktok === true;
        const reelsSelected = state.selected.reels === true;
        box.hidden = false;
        if (!selectedPlatforms.length && !tiktokSelected && !reelsSelected) {{
          box.textContent = "Сначала выберите хотя бы одну площадку.";
          return;
        }}
        if (!selectedPlatforms.length && (tiktokSelected || reelsSelected)) {{
          const pending = [tiktokSelected ? 'TikTok' : '', reelsSelected ? 'Reels' : ''].filter(Boolean).join(' и ');
          box.textContent = `${{pending}} выбраны, но публикация через API ещё не подключена. Изображения сохранены в предпросмотре; пост не опубликован.`;
          return;
        }}
        target.disabled = true;
        target.textContent = "⏳ Публикуем…";
        const targets = [...selectedPlatforms, ...(tiktokSelected ? ['tiktok'] : []), ...(reelsSelected ? ['reels'] : [])];
        box.textContent = `Публикуем: ${{targets.map(key => ['tiktok', 'reels'].includes(key) ? (key === 'tiktok' ? 'TikTok' : 'Reels') : networks.find(n => n.key === key).title).join(", ")}}…`;
        try {{
          const endpoint = `${{window.location.pathname.replace(/\\/+$/, "")}}/publish`;
          const response = await fetch(endpoint, {{
            method: "POST",
            headers: {{ "Content-Type": "application/json" }},
            credentials: "same-origin",
            body: JSON.stringify({{ platforms: selectedPlatforms }}),
          }});
          const data = await response.json();
          if (!response.ok) throw new Error(data.error || "Сервер предпросмотра отклонил запрос.");
          box.replaceChildren();
          const list = document.createElement("ul");
          const labels = {{ telegram: "Telegram", instagram: "Instagram", threads: "Threads" }};
          for (const result of data.results || []) {{
            const item = document.createElement("li");
            item.textContent = `${{labels[result.platform] || result.platform}}: ${{result.message || "Нет результата."}}`;
            list.appendChild(item);
          }}
          if (tiktokSelected) {{
            const item = document.createElement("li");
            item.textContent = "TikTok: пропущен — TikTok API не подключён; публикации не было.";
            list.appendChild(item);
          }}
          if (reelsSelected) {{
            const item = document.createElement("li");
            item.textContent = "Reels: пропущен — публикация через API не подключена; изображения сохранены в предпросмотре.";
            list.appendChild(item);
          }}
          if (!list.childElementCount) {{
            const item = document.createElement("li");
            item.textContent = "Список площадок для публикации пуст.";
            list.appendChild(item);
          }}
          box.appendChild(list);
        }} catch (error) {{
          box.textContent = error.message || "Не удалось связаться с сервером предпросмотра.";
        }} finally {{
          target.disabled = false;
          target.textContent = "🚀 Опубликовать выбранные соцсети";
        }}
        return;
      }}

      if (target.dataset.action === "fact-check") {{
        const box = document.getElementById("fact-check-result");
        const report = document.getElementById("fact-check-report");
        const toggle = document.querySelector('[data-action="toggle-fact-check"]');
        if (Object.values(state.editing).some(Boolean)
            || Object.values(state.edit_prompt_open).some(Boolean)) {{
          box.hidden = false;
          report.hidden = false;
          toggle.setAttribute("aria-expanded", "true");
          toggle.textContent = "⌃ Свернуть";
          report.textContent = "Примените инструкцию для Groq или отмените изменение перед проверкой.";
          return;
        }}
        target.disabled = true;
        target.textContent = "⏳ Проверяем утверждения и ищем источники…";
        box.hidden = false;
        report.hidden = false;
        toggle.setAttribute("aria-expanded", "true");
        toggle.textContent = "⌃ Свернуть";
        report.textContent = "Проверяю основной текст поста. Это может занять несколько секунд…";
        try {{
          const endpoint = `${{window.location.pathname.replace(/\\/+$/, "")}}/fact-check`;
          const response = await fetch(endpoint, {{
            method: "POST",
            headers: {{ "Content-Type": "application/json" }},
            credentials: "same-origin",
            body: JSON.stringify({{}}),
          }});
          const data = await response.json();
          if (!response.ok) throw new Error(data.error || "Сервер предпросмотра отклонил проверку.");
          if (typeof data.html === "string") report.innerHTML = data.html;
          else report.textContent = data.report || "Проверка не вернула результат.";
        }} catch (error) {{
          report.textContent = error.message || "Не удалось связаться с сервером предпросмотра.";
        }} finally {{
          target.disabled = ['tiktok', 'reels'].includes(state.activeNetwork);
          if (target.hasAttribute('data-design-disabled')) target.dataset.wasDisabled = 'false';
          target.textContent = "🔎 Проверить информацию";
        }}
        return;
      }}

      if (target.dataset.action === "toggle-fact-check") {{
        const report = document.getElementById("fact-check-report");
        const expanded = target.getAttribute("aria-expanded") === "true";
        report.hidden = expanded;
        target.setAttribute("aria-expanded", String(!expanded));
        target.textContent = expanded ? "⌄ Развернуть" : "⌃ Свернуть";
        return;
      }}

      if (target.dataset.action === "edit-platform") {{
        const network = target.dataset.network;
        state.edit_prompt_open[network] = true;
        state.edit_messages[network] = "";
        render();
        document.querySelector(`[data-edit-instruction="${{network}}"]`)?.focus();
        return;
      }}

      if (target.dataset.action === "cancel-platform-edit") {{
        const network = target.dataset.network;
        if (state.editing[network]) return;
        state.edit_prompt_open[network] = false;
        state.edit_instructions[network] = "";
        state.edit_messages[network] = "";
        render();
        return;
      }}

      if (target.dataset.action === "submit-platform-edit") {{
        const network = target.dataset.network;
        const instruction = (state.edit_instructions[network] || "").trim();
        if (!instruction) {{
          state.edit_messages[network] = "Введите инструкцию для Groq.";
          render();
          return;
        }}
        state.editing[network] = true;
        state.edit_messages[network] = "Изменяется только версия текущей вкладки…";
        render();
        try {{
          const endpoint = `${{window.location.pathname.replace(/\\/+$/, "")}}/edit`;
          const response = await fetch(endpoint, {{
            method: "POST",
            headers: {{ "Content-Type": "application/json" }},
            credentials: "same-origin",
            body: JSON.stringify({{ platform: network, instruction }}),
          }});
          const data = await response.json();
          if (!response.ok) throw new Error(data.error || "Не удалось изменить версию.");
          state[`${{network}}_text`] = data.text;
          if (network === "telegram") {{
            state.telegram_html = data.telegram_html || renderTelegramLinks(data.text);
          }} else {{
            state.platform_versions[network] = {{ text: data.text, status: data.status || "adapted" }};
            state.platform_issues[network] = [];
          }}
          state.edit_prompt_open[network] = false;
          state.edit_instructions[network] = "";
          state.edit_messages[network] = "";
        }} catch (error) {{
          state.edit_messages[network] = error.message || "Groq не смог изменить текст; исходная версия сохранена.";
        }} finally {{
          state.editing[network] = false;
          render();
        }}
        return;
      }}

      if (target.dataset.action === 'preview-network') {{
        const key = target.dataset.network;
        if (key === state.activeNetwork) return;
        if (['tiktok', 'reels'].includes(key) || (networks.some(network => network.key === key) && state.available_networks?.includes(key))) {{
          document.querySelectorAll('#preview-root video').forEach(video => video.pause());
          state.activeNetwork = key;
          render();
        }}
        return;
      }}

      if (target.dataset.action === "toggle-theme") {{
        explicitTheme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
        applyTheme(explicitTheme);
        try {{ localStorage.setItem(themePreferenceKey, explicitTheme); }} catch (_) {{}}
        return;
      }}

      if (target.dataset.action === "edit") {{
        const network = target.dataset.network;
        state.editing[network] = !state.editing[network];
        state.drafts[network] = state[`${{network}}_text`];
        render();
      }}

      if (target.dataset.action === "save") {{
        const network = target.dataset.network;
        const textarea = document.querySelector(`[data-editor-text="${{network}}"]`);
        state.drafts[network] = textarea.value;
        state[`${{network}}_text`] = state.drafts[network].trim() || state.drafts[network];
        render();
      }}

      if (target.dataset.action === "toggle-network") {{
        const network = target.dataset.network;
        if (!canSelectNetwork(state, network)) return;
        state.selected[network] = !state.selected[network];
        render();
      }}

      if (target.dataset.action === "publish") {{
        const selected = networks.filter((network) => state.selected[network.key]).map((network) => network.title);
        const box = document.getElementById("publish-result");
        box.classList.add("is-open");
        box.innerHTML = selected.length
          ? `<strong>Выбрано для публикации:</strong><br>${{selected.map(escapeHtml).join("<br>")}}`
          : "Ни одна социальная сеть не выбрана.";
      }}
    }});

    document.addEventListener("input", (event) => {{
      const target = event.target;
      const network = target.dataset.editorText;
      if (network) state.drafts[network] = target.value;
      const instructionNetwork = target.dataset.editInstruction;
      if (instructionNetwork) state.edit_instructions[instructionNetwork] = target.value;
    }});

    document.addEventListener("error", (event) => {{
      if (event.target.tagName === "VIDEO") {{
        const message = event.target.parentElement.querySelector(".video-error");
        if (message) message.hidden = false;
      }}
    }}, true);

    document.addEventListener("load", learnMediaSize, true);
    document.addEventListener("loadedmetadata", learnMediaSize, true);

    applyTheme(document.documentElement.dataset.theme);
    render();
  </script>
</body>
</html>"""


# 3. Local prototype handler; live social publishing is served by preview_service.py.
class PreviewHandler(BaseHTTPRequestHandler):
    def _send_html(self, html_text: str, include_body: bool, status: int = 200) -> None:
        html = html_text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html)))
        self.end_headers()
        if include_body:
            self.wfile.write(html)

    def _send_redirect(self, location: str) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.end_headers()

    def _send_not_found(self, include_body: bool) -> None:
        html = """<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <title>Preview не найден</title>
  <style>
    body { margin: 0; min-height: 100vh; min-height: 100dvh; display: grid; place-items: center; font-family: system-ui, sans-serif; background: #f4f6f8; color: #121417; padding: max(12px, env(safe-area-inset-top)) max(12px, env(safe-area-inset-right)) max(12px, env(safe-area-inset-bottom)) max(12px, env(safe-area-inset-left)); }
    main { width: min(100%, 440px); background: white; border: 1px solid #dfe4ea; border-radius: 8px; padding: 22px; box-shadow: 0 16px 42px rgba(25,32,45,.08); }
    h1 { margin: 0 0 8px; font-size: 24px; }
    p { margin: 0; color: #68707c; line-height: 1.45; }
    a { display: inline-block; margin-top: 16px; color: #0f7cc7; font-weight: 700; }
  </style>
</head>
<body>
  <main>
    <h1>Preview не найден</h1>
    <p>Для каждого поста нужна отдельная ссылка вида /preview/1, /preview/2 или /preview/3.</p>
    <a href="/preview/1">Открыть тестовый пост №1</a>
  </main>
</body>
</html>"""
        self._send_html(html, include_body=include_body, status=404)

    def _resolve_post_from_path(self) -> dict[str, Any] | None:
        parsed = urlparse(self.path)
        if parsed.path in {"/", "/index.html"}:
            return get_post_by_id(1)

        parts = parsed.path.strip("/").split("/")
        if len(parts) != 2 or parts[0] != "preview":
            return None

        try:
            post_id = int(parts[1])
        except ValueError:
            return None

        return get_post_by_id(post_id)

    def _send_preview(self, include_body: bool) -> None:
        parsed = urlparse(self.path)
        if parsed.path in {"/", "/index.html"}:
            self._send_redirect("/preview/1")
            return

        post = self._resolve_post_from_path()
        if post is None:
            self._send_not_found(include_body=include_body)
            return

        html = render_page(post).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html)))
        self.end_headers()
        if include_body:
            self.wfile.write(html)

    def do_GET(self) -> None:
        self._send_preview(include_body=True)

    def do_HEAD(self) -> None:
        self._send_preview(include_body=False)

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[preview] {self.address_string()} - {format % args}")


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


def create_server(host: str, port: int) -> tuple[ReusableThreadingHTTPServer, int]:
    """Create server on the requested port or the next available local port."""
    last_error: OSError | None = None
    for candidate_port in range(port, port + 20):
        try:
            return ReusableThreadingHTTPServer((host, candidate_port), PreviewHandler), candidate_port
        except OSError as error:
            last_error = error
            if error.errno not in {48, 98, 10048}:
                raise

    raise RuntimeError(
        f"Не удалось найти свободный порт в диапазоне {port}-{port + 19}."
    ) from last_error


def run_server(host: str = HOST, port: int = PORT) -> None:
    """Start local preview server."""
    TCPServer.allow_reuse_address = True
    server, actual_port = create_server(host, port)
    url = f"http://{host}:{actual_port}"
    print("Ghosted Web Preview запущен.")
    if actual_port != port:
        print(f"Порт {port} занят, поэтому использую свободный порт {actual_port}.")
    print(f"Откройте тестовый Preview: {url}/preview/1")
    print("Каждый пост имеет отдельную ссылку: /preview/<id>.")
    print("Для остановки нажмите Ctrl+C.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nСервер остановлен.")
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
