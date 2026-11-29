"""Serve private, token-based previews of pending Telegram posts."""

from __future__ import annotations

import mimetypes
import html
from html.parser import HTMLParser
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, urlparse

import requests

from Meta.Prosmotr import normalize_post, render_page
from post_database import PostStore
from social_publisher import MetaSocialPublisher
from utils import markdown_to_telegram_html
from social_preview import SOCIAL_PLATFORMS, TEXT_BUDGETS, normalize_versions, platform_text_length


logger = logging.getLogger('ghosted')
TOKEN_PATTERN = re.compile(r"[0-9a-f]{32}\Z")
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_VIDEO_BYTES = 2 * 1024 * 1024 * 1024
IMAGE_FALLBACK = "linear-gradient(135deg, #20242c, #6b7280 55%, #d1d5db)"
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".gif")
VIDEO_EXTENSIONS = (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi")
MEDIA_EXTENSIONS = IMAGE_EXTENSIONS + VIDEO_EXTENSIONS
MEDIA_TTL_SECONDS = 14 * 3600
MAX_EDIT_INSTRUCTION_CHARS = 2000
MAX_EDIT_REQUEST_BYTES = 12_000


def make_video_poster(video: Path) -> None:
    """Optional thumbnail; absence of ffmpeg must not block video playback."""
    executable = shutil.which("ffmpeg")
    if not executable:
        return
    poster = video.with_name(f"{video.stem}.poster.jpg")
    if poster.is_file():
        return
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=video.parent, suffix=".jpg", delete=False) as output:
            temporary = Path(output.name)
        result = subprocess.run(
            [executable, "-nostdin", "-loglevel", "error", "-y",
             "-protocol_whitelist", "file,pipe", "-i", str(video),
             "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "4", str(temporary)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20,
        )
        if result.returncode == 0 and temporary.stat().st_size:
            os.replace(temporary, poster)
    except (OSError, subprocess.TimeoutExpired):
        pass
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def preview_text_html(text: str) -> str:
    """Use the bot's formatter, then linkify plain text without nesting anchors."""
    class PreviewHTML(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.parts = []
            self.in_link = False

        def handle_starttag(self, tag, attrs):
            if tag == "b":
                self.parts.append("<b>")
            elif tag == "a":
                href = dict(attrs).get("href", "")
                if href.lower().startswith(("http://", "https://")):
                    self.parts.append(
                        f'<a href="{html.escape(href, quote=True)}" target="_blank" rel="noopener noreferrer">'
                    )
                    self.in_link = True

        def handle_endtag(self, tag):
            if tag == "b":
                self.parts.append("</b>")
            elif tag == "a" and self.in_link:
                self.parts.append("</a>")
                self.in_link = False

        def handle_data(self, data):
            if self.in_link:
                self.parts.append(html.escape(data))
                return
            cursor = 0
            for match in re.finditer(r'https?://[^\s<>]+|(?<![\w@])@[a-zA-Z0-9_]{5,32}\b', data):
                label = match.group().rstrip(".,!?;:")
                href = "https://t.me/" + label[1:] if label.startswith("@") else label
                self.parts.extend((
                    html.escape(data[cursor:match.start()]),
                    f'<a href="{html.escape(href, quote=True)}" target="_blank" rel="noopener noreferrer">'
                    f'{html.escape(label)}</a>',
                ))
                cursor = match.start() + len(label)
            self.parts.append(html.escape(data[cursor:]))

    parser = PreviewHTML()
    parser.feed(markdown_to_telegram_html(text))
    parser.close()
    return "".join(parser.parts)


def preview_post(payload: dict, token: str, default_networks=None) -> dict:
    """Map the saved Telegram post into the existing Prosmotr view."""
    channel = payload.get("source_channel") or "Ghosted"
    versions = normalize_versions(payload['text'], payload.get('platform_versions'))
    defaults = set(
        default_networks if default_networks is not None
        else ('telegram', 'instagram', 'threads', 'tiktok')
    )
    profiles = payload.get('preview_profiles') or {}
    media = []
    for index, item in enumerate((payload.get("media_reference") or {}).get("items", [])):
        is_photo = item.get("type") == "photo"
        media.append({
            "type": "image" if is_photo else "video",
            "width": item.get("width", 0),
            "height": item.get("height", 0),
            "duration": item.get("duration", 0),
            "source": f"/preview/{token}/media/{index}",
            "poster": "" if is_photo else f"/preview/{token}/poster/{index}",
            "alt": f"Медиа {index + 1}",
        })

    return normalize_post({
        "id": payload.get("source_message_id") or token[:8],
        "username": str(channel).lstrip("@"),
        "source_link": payload.get("source_link", ""),
        "display_name": str(channel),
        "avatar": "G",
        "accent": "#229ed9",
        "media": media,
        "telegram_text": payload["text"],
        "telegram_html": preview_text_html(payload["text"]),
        "instagram_text": versions['instagram']['text'],
        "threads_text": versions['threads']['text'],
        "platform_versions": versions,
        "tiktok_visuals_url": f"/preview/{token}/tiktok-visuals",
        "tiktok_image_url": f"/preview/{token}/tiktok-image",
        "reels_visuals_url": f"/preview/{token}/reels-visuals",
        "reels_image_url": f"/preview/{token}/reels-image",
        "platform_profiles": {platform: {
            'username': str((profiles.get(platform) or {}).get('username') or ''),
            'display_name': str((profiles.get(platform) or {}).get('display_name') or ''),
        } for platform in versions},
        "platform_issues": {platform: (
            ([f'Текст превышает лимит {TEXT_BUDGETS[platform]} символов для обычной публикации.']
             if platform_text_length(platform, version['text']) > TEXT_BUDGETS[platform] else [])
        ) for platform, version in versions.items()},
        "available_networks": ["telegram", "instagram", "threads"],
        "default_networks": [network for network in ('telegram', 'instagram', 'threads') if network in defaults],
        "tiktok_enabled": "tiktok" in defaults,
        "reels_enabled": "reels" in defaults,
        "read_only": True,
    })


class PreviewRequestHandler(BaseHTTPRequestHandler):
    post_store: PostStore
    bot_api_base_url: str
    bot_token: str
    media_root: Path
    preview_base_url: str
    social_publisher: MetaSocialPublisher
    telegram_publisher: object | None = None
    platform_editor: object | None = None
    tiktok_visual_generator: object | None = None
    tiktok_image_generator: object | None = None
    reels_visual_generator: object | None = None
    reels_image_generator: object | None = None
    default_networks_provider: object | None = None
    post_action: object | None = None

    def _serve_file(self, path: Path, include_body: bool) -> None:
        """Stream files in bounded chunks, supporting seeking and mobile players."""
        with path.open("rb") as source:
            size = os.fstat(source.fileno()).st_size
            start, end, status = 0, size - 1, 200
            requested = self.headers.get("Range") if include_body else None
            if requested:
                match = re.fullmatch(r"bytes=(\d*)-(\d*)", requested.strip())
                valid = bool(match and any(match.groups()) and size)
                if valid:
                    first, last = match.groups()
                    if first:
                        start = int(first)
                        end = min(int(last), size - 1) if last else size - 1
                    else:
                        start = max(0, size - int(last))
                    valid = 0 <= start <= end < size
                if not valid:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    return
                status = 206
            self.send_response(status)
            self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(max(0, end - start + 1)))
            self.send_header("Accept-Ranges", "bytes")
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Robots-Tag", "noindex, nofollow")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if include_body:
                source.seek(start)
                remaining = end - start + 1
                try:
                    while remaining > 0:
                        chunk = source.read(min(256 * 1024, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # Seeking or closing the player cancels an HTTP request.

    def _download_video(self, url: str, target: Path) -> None:
        """Cache a remote video atomically without loading the entire clip into RAM."""
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with requests.get(url, timeout=(15, 60), stream=True) as response:
                response.raise_for_status()
                if int(response.headers.get("Content-Length", 0)) > MAX_VIDEO_BYTES:
                    raise ValueError("Video is too large")
                with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as output:
                    temporary = Path(output.name)
                    total = 0
                    for chunk in response.iter_content(chunk_size=256 * 1024):
                        total += len(chunk)
                        if total > MAX_VIDEO_BYTES:
                            raise ValueError("Video is too large")
                        output.write(chunk)
                os.replace(temporary, target)
                make_video_poster(target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _reply(self, status: int, body: bytes, content_type: str, include_body: bool) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if include_body:
            self.wfile.write(body)

    def _handle(self, include_body: bool) -> None:
        parts = urlparse(self.path).path.strip("/").split("/")
        if len(parts) not in (2, 4) or parts[0] != "preview":
            self._reply(404, b"Preview not found", "text/plain; charset=utf-8", include_body)
            return
        token = parts[1]
        if not TOKEN_PATTERN.fullmatch(token):
            self._reply(404, b"Preview not found", "text/plain; charset=utf-8", include_body)
            return
        payload = self.post_store.get(token)
        if payload is None:
            self._reply(404, b"Preview not found", "text/plain; charset=utf-8", include_body)
            return

        if len(parts) == 2:
            defaults = self.default_networks_provider() if self.default_networks_provider else None
            body = render_page(preview_post(payload, token, defaults)).encode("utf-8")
            self._reply(200, body, "text/html; charset=utf-8", include_body)
            return

        if parts[2] in {"tiktok-image", "reels-image"}:
            if not parts[3].isdigit() or int(parts[3]) >= 7:
                self._reply(404, b"Image not found", "text/plain; charset=utf-8", include_body)
                return
            index = int(parts[3])
            platform = parts[2].removesuffix('-image')
            for extension in ('.jpg', '.jpeg', '.png', '.webp'):
                image_path = self.media_root / token / f"{platform}-card-{index}{extension}"
                if image_path.is_file():
                    self._serve_file(image_path, include_body)
                    return
            self._reply(404, b"Image not found", "text/plain; charset=utf-8", include_body)
            return

        if parts[2] not in {"media", "poster"} or not parts[3].isdigit():
            self._reply(404, b"Media not found", "text/plain; charset=utf-8", include_body)
            return
        index = int(parts[3])
        items = (payload.get("media_reference") or {}).get("items", [])
        if index >= len(items) or items[index].get("type") not in {"photo", "video"}:
            self._reply(404, b"Media not found", "text/plain; charset=utf-8", include_body)
            return
        is_video = items[index]["type"] == "video"
        if parts[2] == "poster":
            poster = self.media_root / token / f"{index}.poster.jpg"
            if is_video and poster.is_file():
                self._serve_file(poster, include_body)
            else:
                self._reply(404, b"Poster unavailable", "text/plain; charset=utf-8", include_body)
            return
        extensions = VIDEO_EXTENSIONS if is_video else IMAGE_EXTENSIONS
        size_limit = MAX_VIDEO_BYTES if is_video else MAX_IMAGE_BYTES
        for extension in extensions:
            local_file = self.media_root / token / f"{index}{extension}"
            try:
                if local_file.is_file() and local_file.stat().st_size <= size_limit:
                    self._serve_file(local_file, include_body)
                    return
            except OSError:
                pass
        try:
            file_info = requests.get(
                f"{self.bot_api_base_url}/bot{self.bot_token}/getFile",
                params={"file_id": items[index]["file_id"]}, timeout=15,
            )
            file_info.raise_for_status()
            file_path = file_info.json()["result"]["file_path"]
            if not file_path or file_path.startswith("/"):
                raise ValueError("File is unavailable through the Bot API")
            extension = Path(file_path).suffix.lower()
            if extension not in extensions:
                raise ValueError("Unexpected media type")
            file_url = f"{self.bot_api_base_url}/file/bot{self.bot_token}/{quote(file_path, safe='/')}"
            if is_video:
                target = self.media_root / token / f"{index}{extension}"
                self._download_video(file_url, target)
                self._serve_file(target, include_body)
                return
            file_response = requests.get(
                file_url,
                timeout=30,
            )
            file_response.raise_for_status()
            body = file_response.content
            if len(body) > MAX_IMAGE_BYTES:
                raise ValueError("Image is too large for preview")
            content_type = mimetypes.guess_type(file_path)[0] or "image/jpeg"
            if not content_type.startswith("image/"):
                raise ValueError("Unexpected media type")
        except (requests.RequestException, KeyError, ValueError, TypeError, OSError):
            self._reply(502, b"Media unavailable", "text/plain; charset=utf-8", include_body)
            return
        self._reply(200, body, content_type, include_body)

    def do_GET(self) -> None:
        self._handle(include_body=True)

    def _publish(self) -> None:
        parts = urlparse(self.path).path.strip("/").split("/")
        if (len(parts) != 3 or parts[0] != "preview" or parts[2] != "publish"
                or not TOKEN_PATTERN.fullmatch(parts[1])):
            self._reply(404, b'{"error":"Preview not found"}', "application/json; charset=utf-8", True)
            return

        origin = self.headers.get("Origin", "").rstrip("/")
        if origin != self.preview_base_url:
            self._reply(403, '{"error":"Запрос должен быть отправлен со страницы предпросмотра."}'.encode("utf-8"),
                        "application/json; charset=utf-8", True)
            return
        if self.headers.get_content_type() != "application/json":
            self._reply(415, '{"error":"Ожидается JSON-запрос."}'.encode("utf-8"),
                        "application/json; charset=utf-8", True)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 1024:
                raise ValueError
            request_body = json.loads(self.rfile.read(length))
            if not isinstance(request_body, dict):
                raise ValueError
        except (ValueError, OSError):
            self._reply(400, '{"error":"Некорректный запрос."}'.encode("utf-8"),
                        "application/json; charset=utf-8", True)
            return
        token = parts[1]
        payload = self.post_store.get(token)
        if payload is None:
            self._reply(404, '{"error":"Предпросмотр истёк или не найден."}'.encode("utf-8"),
                        "application/json; charset=utf-8", True)
            return
        requested = request_body.get('platforms', ['telegram', *SOCIAL_PLATFORMS])
        allowed = {'telegram', *SOCIAL_PLATFORMS}
        if (not isinstance(requested, list)
                or any(not isinstance(platform, str) or platform not in allowed for platform in requested)):
            self._reply(400, '{"error":"Некорректный список площадок."}'.encode("utf-8"),
                        "application/json; charset=utf-8", True)
            return
        selected = list(dict.fromkeys(requested))
        if not selected:
            self._reply(400, '{"error":"Выберите хотя бы одну площадку для публикации."}'.encode("utf-8"),
                        "application/json; charset=utf-8", True)
            return
        results = []
        if 'telegram' in selected and self.telegram_publisher is not None:
            try:
                results.append(self.telegram_publisher(token))
            except Exception:
                results.append({
                    "platform": "telegram", "status": "error",
                    "message": "Не удалось выполнить публикацию в Telegram.",
                })
        try:
            selected_social = [platform for platform in selected if platform in SOCIAL_PLATFORMS]
            results.extend(self.social_publisher.publish_all(
                token, payload, self.post_store, platforms=selected_social,
            ))
        except Exception:
            results.extend([{"platform": platform, "status": "error",
                             "message": "Не удалось выполнить публикацию."}
                            for platform in selected if platform in SOCIAL_PLATFORMS])
        body = json.dumps({"results": results}, ensure_ascii=False).encode("utf-8")
        self._reply(200, body, "application/json; charset=utf-8", True)

    def _edit(self) -> None:
        parts = urlparse(self.path).path.strip('/').split('/')
        if (len(parts) != 3 or parts[0] != 'preview' or parts[2] != 'edit'
                or not TOKEN_PATTERN.fullmatch(parts[1])):
            self._reply(404, b'{"error":"Preview not found"}', 'application/json; charset=utf-8', True)
            return
        if self.headers.get('Origin', '').rstrip('/') != self.preview_base_url:
            self._reply(403, '{"error":"Запрос должен быть отправлен со страницы предпросмотра."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        if self.headers.get_content_type() != 'application/json':
            self._reply(415, '{"error":"Ожидается JSON-запрос."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if length <= 0 or length > MAX_EDIT_REQUEST_BYTES:
                raise ValueError
            request_body = json.loads(self.rfile.read(length))
            if not isinstance(request_body, dict):
                raise ValueError
        except (ValueError, OSError):
            self._reply(400, '{"error":"Некорректный запрос."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        platform = request_body.get('platform')
        if not isinstance(platform, str) or platform not in {'telegram', *SOCIAL_PLATFORMS}:
            self._reply(400, '{"error":"Изменять через Groq можно Telegram, Instagram или Threads."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        instruction = request_body.get('instruction')
        if (not isinstance(instruction, str) or not instruction.strip()
                or len(instruction) > MAX_EDIT_INSTRUCTION_CHARS):
            self._reply(400, json.dumps({
                'error': 'Введите инструкцию длиной от 1 до 2 000 символов.',
            }, ensure_ascii=False).encode('utf-8'), 'application/json; charset=utf-8', True)
            return
        token = parts[1]
        if self.post_store.get(token) is None:
            self._reply(404, '{"error":"Предпросмотр истёк или не найден."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        if self.platform_editor is None:
            self._reply(503, '{"error":"Редактирование через Groq сейчас недоступно."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        try:
            result = self.platform_editor(token, platform, instruction.strip())
        except ValueError as error:
            body = json.dumps({'error': str(error)}, ensure_ascii=False).encode('utf-8')
            self._reply(400, body, 'application/json; charset=utf-8', True)
            return
        except Exception:
            self._reply(502, '{"error":"Groq не смог изменить текст. Исходная версия сохранена."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        if not isinstance(result, dict) or not isinstance(result.get('text'), str):
            self._reply(502, '{"error":"Groq вернул некорректную версию; исходный текст сохранён."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        if platform == 'telegram':
            result = {**result, 'telegram_html': preview_text_html(result['text'])}
        body = json.dumps(result, ensure_ascii=False).encode('utf-8')
        self._reply(200, body, 'application/json; charset=utf-8', True)

    def _fact_check(self) -> None:
        parts = urlparse(self.path).path.strip('/').split('/')
        if (len(parts) != 3 or parts[0] != 'preview' or parts[2] != 'fact-check'
                or not TOKEN_PATTERN.fullmatch(parts[1])):
            self._reply(404, b'{"error":"Preview not found"}', 'application/json; charset=utf-8', True)
            return
        if self.headers.get('Origin', '').rstrip('/') != self.preview_base_url:
            self._reply(403, '{"error":"Запрос должен быть отправлен со страницы предпросмотра."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        if self.headers.get_content_type() != 'application/json':
            self._reply(415, '{"error":"Ожидается JSON-запрос."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if length <= 0 or length > 1024:
                raise ValueError
            request_body = json.loads(self.rfile.read(length))
            if not isinstance(request_body, dict):
                raise ValueError
        except (ValueError, OSError):
            self._reply(400, '{"error":"Некорректный запрос."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        token = parts[1]
        if self.post_store.get(token) is None:
            self._reply(404, '{"error":"Предпросмотр истёк или не найден."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        if self.fact_checker is None:
            self._reply(503, '{"error":"Проверка информации сейчас недоступна."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        try:
            report = self.fact_checker(token)
        except ValueError as error:
            body = json.dumps({'error': str(error)}, ensure_ascii=False).encode('utf-8')
            self._reply(409, body, 'application/json; charset=utf-8', True)
            return
        except Exception:
            self._reply(502, '{"error":"Не удалось проверить информацию. Поиск или анализ источников недоступен."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        if not isinstance(report, str) or not report.strip():
            self._reply(502, '{"error":"Проверка не вернула результат."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        body = json.dumps({'report': report, 'html': preview_text_html(report)},
                          ensure_ascii=False).encode('utf-8')
        self._reply(200, body, 'application/json; charset=utf-8', True)

    def _post_action(self) -> None:
        parts = urlparse(self.path).path.strip('/').split('/')
        if (len(parts) != 3 or parts[0] != 'preview' or parts[2] != 'actions'
                or not TOKEN_PATTERN.fullmatch(parts[1])):
            self._reply(404, b'{"error":"Preview not found"}', 'application/json; charset=utf-8', True)
            return
        if self.headers.get('Origin', '').rstrip('/') != self.preview_base_url:
            self._reply(403, '{"error":"Запрос должен быть отправлен со страницы предпросмотра."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        if self.headers.get_content_type() != 'application/json':
            self._reply(415, '{"error":"Ожидается JSON-запрос."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if length <= 0 or length > 1024:
                raise ValueError
            body = json.loads(self.rfile.read(length))
            action = body.get('action') if isinstance(body, dict) else None
            if action not in {'mark-unverified', 'reject'}:
                raise ValueError
        except (ValueError, OSError, json.JSONDecodeError):
            self._reply(400, '{"error":"Некорректное действие."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        if self.post_store.get(parts[1]) is None:
            self._reply(404, '{"error":"Этот пост уже недоступен."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        if self.post_action is None:
            self._reply(503, '{"error":"Действия с постом сейчас недоступны."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        try:
            result = self.post_action(parts[1], action)
        except ValueError as error:
            self._reply(409, json.dumps({'error': str(error)}, ensure_ascii=False).encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        except Exception:
            self._reply(502, '{"error":"Не удалось выполнить действие. Попробуйте ещё раз."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        self._reply(200, json.dumps(result, ensure_ascii=False).encode('utf-8'),
                    'application/json; charset=utf-8', True)

    def _tiktok_visuals(self, platform: str = 'tiktok') -> None:
        parts = urlparse(self.path).path.strip('/').split('/')
        if (len(parts) != 3 or parts[0] != 'preview' or parts[2] != f'{platform}-visuals'
                or not TOKEN_PATTERN.fullmatch(parts[1])):
            self._reply(404, b'{"error":"Preview not found"}', 'application/json; charset=utf-8', True)
            return
        if self.headers.get('Origin', '').rstrip('/') != self.preview_base_url:
            self._reply(403, '{"error":"Запрос должен быть отправлен со страницы предпросмотра."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        if self.headers.get_content_type() != 'application/json':
            self._reply(415, '{"error":"Ожидается JSON-запрос."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if length <= 0 or length > 64:
                raise ValueError
            request_body = json.loads(self.rfile.read(length))
            if not isinstance(request_body, dict) or request_body:
                raise ValueError
        except (ValueError, OSError):
            self._reply(400, '{"error":"Некорректный запрос."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return

        token = parts[1]
        if self.post_store.get(token) is None:
            self._reply(404, '{"error":"Предпросмотр истёк или не найден."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        generator = getattr(self, f'{platform}_visual_generator', None)
        if generator is None:
            self._reply(503, '{"error":"Генерация визуалов сейчас недоступна."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        try:
            plan = generator(token)
        except ValueError as error:
            body = json.dumps({'error': str(error)}, ensure_ascii=False).encode('utf-8')
            self._reply(400, body, 'application/json; charset=utf-8', True)
            return
        except Exception as error:
            logger.exception('%s visual planning failed', platform.title())
            status = getattr(error, 'http_status', 502)
            message = getattr(error, 'user_message', None)
            if not message and isinstance(error, (RuntimeError, TimeoutError)):
                message = str(error)
            if not message:
                message = 'Не удалось составить карточки. Попробуйте ещё раз.'
            body = json.dumps({'error': message}, ensure_ascii=False).encode('utf-8')
            self._reply(status, body, 'application/json; charset=utf-8', True)
            return
        if not isinstance(plan, dict):
            plan = {'cards': plan} if isinstance(plan, list) else {}
        cards = plan.get('cards')
        if (not isinstance(cards, list) or not 1 <= len(cards) <= 7
                or any(not isinstance(card, dict) or not isinstance(card.get('visual'), str)
                       or not card['visual'].strip() for card in cards)):
            self._reply(502, '{"error":"Groq вернул некорректные карточки."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        body = json.dumps(plan, ensure_ascii=False).encode('utf-8')
        self._reply(200, body, 'application/json; charset=utf-8', True)

    def _tiktok_image(self, platform: str = 'tiktok') -> None:
        parts = urlparse(self.path).path.strip('/').split('/')
        if (len(parts) != 3 or parts[0] != 'preview' or parts[2] != f'{platform}-image'
                or not TOKEN_PATTERN.fullmatch(parts[1])):
            self._reply(404, b'{"error":"Preview not found"}', 'application/json; charset=utf-8', True)
            return
        if self.headers.get('Origin', '').rstrip('/') != self.preview_base_url:
            self._reply(403, '{"error":"Запрос должен быть отправлен со страницы предпросмотра."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        if self.headers.get_content_type() != 'application/json':
            self._reply(415, '{"error":"Ожидается JSON-запрос."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if length <= 0 or length > 24_000:
                raise ValueError
            request_body = json.loads(self.rfile.read(length))
            if not isinstance(request_body, dict) or set(request_body) != {'card_index', 'visual'}:
                raise ValueError
        except (ValueError, OSError):
            self._reply(400, '{"error":"Некорректный запрос."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return

        token = parts[1]
        if self.post_store.get(token) is None:
            self._reply(404, '{"error":"Предпросмотр истёк или не найден."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        card_index = request_body.get('card_index')
        visual = request_body.get('visual')
        if (isinstance(card_index, bool) or not isinstance(card_index, int)
                or not 0 <= card_index < 7 or not isinstance(visual, str)
                or not visual.strip() or len(visual) > 8000):
            self._reply(400, '{"error":"Проверьте описание выбранной карточки."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        generator = getattr(self, f'{platform}_image_generator', None)
        if generator is None:
            self._reply(503, '{"error":"Генерация изображений сейчас недоступна."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        try:
            image_url = generator(token, card_index, visual.strip())
        except ValueError as error:
            body = json.dumps({'error': str(error)}, ensure_ascii=False).encode('utf-8')
            self._reply(400, body, 'application/json; charset=utf-8', True)
            return
        except Exception as error:
            logger.exception('%s image generation failed', platform.title())
            status = getattr(error, 'http_status', 502)
            message = getattr(error, 'user_message', None)
            if not message and isinstance(error, (RuntimeError, TimeoutError)):
                message = str(error)
            if not message:
                message = 'Не удалось создать изображение. Попробуйте ещё раз.'
            body = json.dumps({'error': message}, ensure_ascii=False).encode('utf-8')
            self._reply(status, body, 'application/json; charset=utf-8', True)
            return
        expected_url = f'/preview/{token}/{platform}-image/{card_index}'
        if image_url != expected_url:
            self._reply(502, '{"error":"Не удалось сохранить изображение предпросмотра."}'.encode('utf-8'),
                        'application/json; charset=utf-8', True)
            return
        body = json.dumps({'image_url': image_url}, ensure_ascii=False).encode('utf-8')
        self._reply(200, body, 'application/json; charset=utf-8', True)

    def do_POST(self) -> None:
        endpoint = urlparse(self.path).path.rstrip('/').rsplit('/', 1)[-1]
        if endpoint == 'edit':
            self._edit()
        elif endpoint == 'fact-check':
            self._fact_check()
        elif endpoint == 'actions':
            self._post_action()
        elif endpoint == 'tiktok-visuals':
            self._tiktok_visuals()
        elif endpoint == 'tiktok-image':
            self._tiktok_image()
        elif endpoint == 'reels-visuals':
            self._tiktok_visuals('reels')
        elif endpoint == 'reels-image':
            self._tiktok_image('reels')
        else:
            self._publish()

    def do_HEAD(self) -> None:
        self._handle(include_body=False)

    def log_message(self, format: str, *args: object) -> None:
        # URLs contain private access tokens, so do not put requests in logs.
        pass


class PreviewService:
    def __init__(
        self, base_url: str, host: str, port: int, post_store: PostStore,
        bot_api_base_url: str, bot_token: str, media_root: Path | None = None,
        social_publisher: MetaSocialPublisher | None = None,
        telegram_publisher=None,
        platform_editor=None,
        fact_checker=None,
        tiktok_visual_generator=None,
        tiktok_image_generator=None,
        reels_visual_generator=None,
        reels_image_generator=None,
        default_networks_provider=None,
        post_action=None,
    ) -> None:
        parsed = urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.path not in {"", "/"}:
            raise ValueError("PREVIEW_BASE_URL must be an HTTP(S) origin without a path")
        self.base_url = base_url.rstrip("/")
        self.media_root = media_root or Path(__file__).parent / "preview_media"
        self.media_root.mkdir(parents=True, exist_ok=True)
        handler = type("GhostedPreviewHandler", (PreviewRequestHandler,), {
            "post_store": post_store,
            "bot_api_base_url": bot_api_base_url.rstrip("/"),
            "bot_token": bot_token,
            "media_root": self.media_root,
            "preview_base_url": self.base_url,
            "social_publisher": social_publisher or MetaSocialPublisher(self.base_url),
            "telegram_publisher": (
                staticmethod(telegram_publisher) if telegram_publisher is not None else None
            ),
            "platform_editor": (
                staticmethod(platform_editor) if platform_editor is not None else None
            ),
            "fact_checker": (
                staticmethod(fact_checker) if fact_checker is not None else None
            ),
            "tiktok_visual_generator": (
                staticmethod(tiktok_visual_generator)
                if tiktok_visual_generator is not None else None
            ),
            "tiktok_image_generator": (
                staticmethod(tiktok_image_generator)
                if tiktok_image_generator is not None else None
            ),
            "reels_visual_generator": (
                staticmethod(reels_visual_generator)
                if reels_visual_generator is not None else None
            ),
            "reels_image_generator": (
                staticmethod(reels_image_generator)
                if reels_image_generator is not None else None
            ),
            "default_networks_provider": (
                staticmethod(default_networks_provider)
                if default_networks_provider is not None else None
            ),
            "post_action": staticmethod(post_action) if post_action is not None else None,
        })
        self.server = ThreadingHTTPServer((host, port), handler)
        self.server.daemon_threads = True
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self.server.serve_forever, name="ghosted-preview", daemon=True)
        self.thread.start()

    def url_for(self, token: str) -> str:
        if not TOKEN_PATTERN.fullmatch(token):
            raise ValueError("Invalid preview token")
        return f"{self.base_url}/preview/{token}"

    def save_media(self, token: str, media_paths: list, items: list[dict]) -> None:
        """Retain photos and videos after the normal upload temp files are removed."""
        if not TOKEN_PATTERN.fullmatch(token):
            raise ValueError("Invalid preview token")
        self.cleanup_old_media()
        directory = self.media_root / token
        for index, (path, item) in enumerate(zip(media_paths, items)):
            source = Path(path)
            extension = source.suffix.lower()
            is_video = item.get("type") == "video"
            extensions = VIDEO_EXTENSIONS if is_video else IMAGE_EXTENSIONS
            limit = MAX_VIDEO_BYTES if is_video else MAX_IMAGE_BYTES
            if item.get("type") not in {"photo", "video"} or extension not in extensions:
                continue
            if not source.is_file() or source.stat().st_size > limit:
                continue
            directory.mkdir(exist_ok=True)
            shutil.copyfile(source, directory / f"{index}{extension}")
            if is_video:
                make_video_poster(directory / f"{index}{extension}")

    def save_platform_image(self, token: str, platform: str, index: int, image: bytes, content_type: str) -> None:
        """Atomically cache one generated platform card beside this preview's media."""
        if platform not in {'tiktok', 'reels'}:
            raise ValueError('Invalid generated image platform')
        if not TOKEN_PATTERN.fullmatch(token) or not isinstance(index, int) or not 0 <= index < 7:
            raise ValueError('Invalid generated card target')
        extensions = {'image/jpeg': '.jpg', 'image/png': '.png', 'image/webp': '.webp'}
        extension = extensions.get(content_type)
        if not extension or not image or len(image) > MAX_IMAGE_BYTES:
            raise ValueError('Invalid generated platform image')
        directory = self.media_root / token
        directory.mkdir(exist_ok=True)
        target = directory / f'{platform}-card-{index}{extension}'
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=directory, suffix='.part', delete=False) as output:
                temporary = Path(output.name)
                output.write(image)
            os.replace(temporary, target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        for old_extension in set(extensions.values()) - {extension}:
            (directory / f'{platform}-card-{index}{old_extension}').unlink(missing_ok=True)

    def save_tiktok_image(self, token: str, index: int, image: bytes, content_type: str) -> None:
        """Backward-compatible TikTok image cache wrapper."""
        self.save_platform_image(token, 'tiktok', index, image, content_type)

    def clone_media(self, old_token: str, new_token: str) -> None:
        if not TOKEN_PATTERN.fullmatch(old_token) or not TOKEN_PATTERN.fullmatch(new_token):
            raise ValueError("Invalid preview token")
        source_dir = self.media_root / old_token
        if not source_dir.is_dir():
            return
        target_dir = self.media_root / new_token
        target_dir.mkdir(exist_ok=True)
        for item in source_dir.iterdir():
            if item.is_file() and item.suffix.lower() in MEDIA_EXTENSIONS and re.fullmatch(r"(?:\d+(?:\.poster)?|(?:tiktok|reels)-card-\d+)", item.stem):
                shutil.copyfile(item, target_dir / item.name)

    def delete_media(self, token: str) -> None:
        if not TOKEN_PATTERN.fullmatch(token):
            return
        directory = self.media_root / token
        if not directory.is_dir():
            return
        for item in directory.iterdir():
            if item.is_file() and item.suffix.lower() in MEDIA_EXTENSIONS and re.fullmatch(r"(?:\d+(?:\.poster)?|(?:tiktok|reels)-card-\d+)", item.stem):
                item.unlink()
        try:
            directory.rmdir()
        except OSError:
            pass

    def cleanup_old_media(self) -> None:
        cutoff = time.time() - MEDIA_TTL_SECONDS
        for directory in self.media_root.iterdir():
            if directory.is_dir() and TOKEN_PATTERN.fullmatch(directory.name) and directory.stat().st_mtime < cutoff:
                self.delete_media(directory.name)

    def stop(self) -> None:
        if self.thread is not None:
            self.server.shutdown()
            self.thread.join(timeout=5)
        self.server.server_close()
