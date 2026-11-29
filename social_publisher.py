"""Publish saved preview drafts to Instagram and Threads through Meta APIs."""

from __future__ import annotations

import ipaddress
import os
import re
import time
from urllib.parse import urlparse

import requests

from social_preview import SOCIAL_PLATFORMS, TEXT_BUDGETS, platform_text_length


class PublishError(Exception):
    """A safe, user-facing publishing failure (never includes credentials)."""


class MetaSocialPublisher:
    def __init__(self, preview_origin: str, environ=None, request_post=None,
                 request_get=None, sleep_fn=time.sleep):
        self.preview_origin = preview_origin.rstrip("/")
        self.environ = os.environ if environ is None else environ
        self.request_post = request_post or requests.post
        self.request_get = request_get or requests.get
        self.sleep = sleep_fn

    def _credentials(self, platform: str) -> tuple[str, str] | None:
        token = self.environ.get(f"{platform.upper()}_ACCESS_TOKEN", "").strip()
        user_id = self.environ.get(f"{platform.upper()}_USER_ID", "").strip()
        if not token or not user_id:
            return None
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", user_id):
            raise PublishError(f"Некорректный {platform.upper()}_USER_ID в настройках.")
        return token, user_id

    @staticmethod
    def _safe_error(response, access_token: str) -> str:
        message = "Meta API отклонил публикацию. Проверьте токен, разрешения и формат медиа."
        try:
            payload = response.json()
            error = payload.get("error", {}) if isinstance(payload, dict) else {}
            detail = error.get("message") if isinstance(error, dict) else None
            if detail:
                message = str(detail)
        except (ValueError, TypeError, AttributeError):
            pass
        message = message.replace(access_token, "[скрыто]")
        return message[:400]

    def _json_request(self, method: str, url: str, token: str, **kwargs) -> dict:
        try:
            response = (self.request_post if method == "POST" else self.request_get)(
                url, timeout=(10, 90), **kwargs,
            )
        except requests.RequestException as error:
            raise PublishError("Не удалось связаться с Meta API. Проверьте интернет-соединение.") from error
        try:
            payload = response.json()
        except (ValueError, TypeError, AttributeError) as error:
            raise PublishError("Meta API вернул неожиданный ответ.") from error
        if getattr(response, "status_code", 200) >= 400 or not isinstance(payload, dict) or payload.get("error"):
            raise PublishError(self._safe_error(response, token))
        return payload

    @staticmethod
    def _public_origin(origin: str) -> bool:
        parsed = urlparse(origin)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username
                or parsed.password or parsed.path not in {"", "/"}
                or parsed.query or parsed.fragment):
            return False
        host = parsed.hostname.lower().rstrip(".")
        if host == "localhost" or host.endswith((".localhost", ".local", ".test")):
            return False
        try:
            address = ipaddress.ip_address(host)
            return address.is_global
        except ValueError:
            return True

    def _media_urls(self, platform: str, token: str, payload: dict) -> list[dict]:
        media = (payload.get("media_reference") or {}).get("items", []) or []
        if not isinstance(media, list):
            raise PublishError("Не удалось прочитать список медиа поста.")
        if platform == "instagram" and not media:
            raise PublishError("Instagram требует минимум одно фото или видео.")
        maximum = 10 if platform == "instagram" else 20
        if len(media) > maximum:
            raise PublishError(f"Для {platform.title()} в одном посте максимум {maximum} вложений.")
        if media and not self._public_origin(self.preview_origin):
            raise PublishError(
                "Для отправки медиа нужен публичный HTTPS PREVIEW_BASE_URL; "
                "текущий адрес предпросмотра недоступен Meta."
            )
        result = []
        for index, item in enumerate(media):
            if not isinstance(item, dict) or item.get("type") not in {"photo", "video"}:
                raise PublishError("Поддерживаются только фото и видео.")
            result.append({
                "type": item["type"],
                "url": f"{self.preview_origin}/preview/{token}/media/{index}",
            })
        return result

    def _graph_version(self) -> str:
        version = self.environ.get("META_GRAPH_API_VERSION", "v26.0").strip()
        if not re.fullmatch(r"v\d+\.\d+", version):
            raise PublishError("META_GRAPH_API_VERSION должен выглядеть как v26.0.")
        return version

    def _create_container(self, platform: str, user_id: str, access_token: str,
                          fields: dict, version: str) -> str:
        if platform == "instagram":
            host = self.environ.get(
                "INSTAGRAM_GRAPH_API_BASE_URL", "https://graph.facebook.com",
            ).rstrip("/")
            url = f"{host}/{version}/{user_id}/media"
        else:
            host = self.environ.get(
                "THREADS_GRAPH_API_BASE_URL", "https://graph.threads.net",
            ).rstrip("/")
            url = f"{host}/v1.0/{user_id}/threads"
        data = {**fields, "access_token": access_token}
        response = self._json_request("POST", url, access_token, data=data)
        container_id = response.get("id")
        if not isinstance(container_id, (str, int)) or not str(container_id):
            raise PublishError("Meta API не вернул идентификатор медиа-контейнера.")
        return str(container_id)

    def _wait_until_ready(self, platform: str, container_id: str,
                          access_token: str, version: str) -> None:
        if platform == "instagram":
            host = self.environ.get(
                "INSTAGRAM_GRAPH_API_BASE_URL", "https://graph.facebook.com",
            ).rstrip("/")
            url = f"{host}/{version}/{container_id}"
        else:
            host = self.environ.get(
                "THREADS_GRAPH_API_BASE_URL", "https://graph.threads.net",
            ).rstrip("/")
            url = f"{host}/v1.0/{container_id}"
        for attempt in range(60):
            response = self._json_request(
                "GET", url, access_token,
                params={"fields": "status,status_code"},
                headers={"Authorization": f"Bearer {access_token}"},
            )
            status = str(response.get("status_code") or response.get("status") or "").upper()
            if status in {"FINISHED", "PUBLISHED"}:
                return
            if status in {"ERROR", "EXPIRED"}:
                raise PublishError("Meta не смог обработать загруженное медиа.")
            if attempt < 59:
                self.sleep(5)
        raise PublishError("Meta всё ещё обрабатывает медиа. Повторите попытку позже.")

    def _publish_container(self, platform: str, user_id: str, access_token: str,
                           container_id: str, version: str) -> str:
        if platform == "instagram":
            host = self.environ.get(
                "INSTAGRAM_GRAPH_API_BASE_URL", "https://graph.facebook.com",
            ).rstrip("/")
            url = f"{host}/{version}/{user_id}/media_publish"
        else:
            host = self.environ.get(
                "THREADS_GRAPH_API_BASE_URL", "https://graph.threads.net",
            ).rstrip("/")
            url = f"{host}/v1.0/{user_id}/threads_publish"
        response = self._json_request(
            "POST", url, access_token,
            data={"creation_id": container_id, "access_token": access_token},
        )
        post_id = response.get("id")
        if not isinstance(post_id, (str, int)) or not str(post_id):
            raise PublishError("Meta не вернул идентификатор опубликованного поста.")
        return str(post_id)

    def _publish_one(self, platform: str, payload: dict, token: str,
                     credentials: tuple[str, str]) -> str:
        access_token, user_id = credentials
        version = self._graph_version()
        text = ((payload.get("platform_versions") or {}).get(platform) or {}).get("text", "")
        if not isinstance(text, str):
            text = ""
        if platform_text_length(platform, text) > TEXT_BUDGETS[platform]:
            raise PublishError(
                f"Текст превышает лимит {TEXT_BUDGETS[platform]} символов для {platform.title()}. "
                "Нажмите «Изменить» в этой вкладке или снимите площадку с публикации."
            )
        media = self._media_urls(platform, token, payload)
        if platform == "threads" and not text.strip() and not media:
            raise PublishError("Для Threads нужен текст или хотя бы одно фото/видео.")
        if platform == "instagram":
            if len(media) == 1:
                item = media[0]
                fields = {"caption": text}
                if item["type"] == "photo":
                    fields["image_url"] = item["url"]
                else:
                    fields.update({
                        "media_type": "REELS", "video_url": item["url"],
                        "share_to_feed": "true",
                    })
                container = self._create_container(platform, user_id, access_token, fields, version)
            else:
                children = []
                for item in media:
                    fields = {"is_carousel_item": "true"}
                    fields["image_url" if item["type"] == "photo" else "video_url"] = item["url"]
                    if item["type"] == "video":
                        fields["media_type"] = "VIDEO"
                    child = self._create_container(platform, user_id, access_token, fields, version)
                    self._wait_until_ready(platform, child, access_token, version)
                    children.append(child)
                container = self._create_container(
                    platform, user_id, access_token,
                    {"media_type": "CAROUSEL", "children": ",".join(children), "caption": text},
                    version,
                )
            self._wait_until_ready(platform, container, access_token, version)
        else:
            if len(media) == 0:
                fields = {"media_type": "TEXT", "text": text}
            elif len(media) == 1:
                item = media[0]
                fields = {
                    "media_type": "IMAGE" if item["type"] == "photo" else "VIDEO",
                    "text": text,
                    "image_url" if item["type"] == "photo" else "video_url": item["url"],
                }
            else:
                children = []
                for item in media:
                    fields = {
                        "media_type": "IMAGE" if item["type"] == "photo" else "VIDEO",
                        "is_carousel_item": "true",
                        "image_url" if item["type"] == "photo" else "video_url": item["url"],
                    }
                    children.append(self._create_container(
                        platform, user_id, access_token, fields, version,
                    ))
                fields = {"media_type": "CAROUSEL", "children": ",".join(children), "text": text}
            container = self._create_container(platform, user_id, access_token, fields, version)
            if media:
                self._wait_until_ready(platform, container, access_token, version)
        return self._publish_container(platform, user_id, access_token, container, version)

    def publish_all(self, token: str, payload: dict, post_store,
                    platforms: list[str] | None = None) -> list[dict]:
        """Publish selected Meta platforms; Telegram is handled by the existing Telethon path."""
        results = []
        requested = SOCIAL_PLATFORMS if platforms is None else tuple(dict.fromkeys(platforms))
        if any(platform not in SOCIAL_PLATFORMS for platform in requested):
            raise ValueError('Unsupported social platform')
        for platform in requested:
            try:
                credentials = self._credentials(platform)
            except PublishError as error:
                results.append({"platform": platform, "status": "error", "message": str(error)})
                continue
            if credentials is None:
                results.append({
                    "platform": platform,
                    "status": "missing_credentials",
                    "message": f"⚠️ Не настроены {platform.upper()}_ACCESS_TOKEN и {platform.upper()}_USER_ID.",
                })
                continue
            claim = post_store.claim_social_publication(token, platform)
            if claim == "published":
                results.append({
                    "platform": platform, "status": "already_published",
                    "message": "Этот пост уже опубликован.",
                })
                continue
            if claim != "claimed":
                results.append({
                    "platform": platform, "status": "busy",
                    "message": "Публикация уже выполняется. Подождите немного.",
                })
                continue
            try:
                post_id = self._publish_one(platform, payload, token, credentials)
            except (PublishError, requests.RequestException) as error:
                message = str(error) if isinstance(error, PublishError) else "Ошибка соединения с Meta API."
                post_store.finish_social_publication(token, platform, "failed", error=message)
                results.append({"platform": platform, "status": "error", "message": message})
            except Exception:
                post_store.finish_social_publication(
                    token, platform, "failed", error="Внутренняя ошибка публикации.",
                )
                results.append({
                    "platform": platform, "status": "error",
                    "message": "Внутренняя ошибка публикации.",
                })
            else:
                post_store.finish_social_publication(token, platform, "published", external_id=post_id)
                results.append({
                    "platform": platform, "status": "published",
                    "message": "Опубликовано.", "post_id": post_id,
                })
        return results
