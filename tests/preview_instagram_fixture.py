"""Offline visual fixture: python tests/preview_instagram_fixture.py.

Only synthetic data, no .env/database/API calls. Binds an ephemeral loopback port.
Open /?width=390 for a mobile-width frame, or /preview for the responsive page.
"""
from __future__ import annotations

import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Meta.Prosmotr import normalize_post, render_page


def fixture_page(platform: str = 'instagram') -> str:
    sample_sizes = [(600, 800), (1000, 700), (720, 1280)]
    post = normalize_post({
        'id': 'offline-fixture', 'read_only': True,
        'available_networks': ['telegram', 'instagram', 'threads'],
        'platform_profiles': {'instagram': {'username': 'preview_test'}},
        'media': [{'type': 'image', 'source': '/fixture.svg?slide=' + str(i),
                   'width': width, 'height': height, 'alt': 'Тестовое вложение ' + str(i)}
                  for i, (width, height) in enumerate(sample_sizes, 1)],
        'telegram_text': 'Тест Telegram: порядок вложений сохранён.',
        'instagram_text': 'Проверка подписи в ленте: имя и текст находятся на одной строке. '
                          'Длинная подпись должна раскрываться по нажатию «ещё», без внутренней прокрутки.\n\n'
                          'Второй абзац: переносы, эмодзи 💛 и буквальный текст <b>без HTML</b>.\n'
                          'Последняя строка полностью сохранена.',
        'threads_text': 'Тест Threads: оформление этого этапа не изменяет Threads.',
    })
    # Only the fixture starts on Instagram; production still starts on Telegram.
    if platform not in {'instagram', 'threads', 'telegram', 'tiktok', 'reels'}:
        platform = 'instagram'
    return render_page(post).replace("activeNetwork: 'telegram'", f"activeNetwork: '{platform}'")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlsplit(self.path)
        mime = 'text/html; charset=utf-8'
        if parsed.path == '/preview':
            platform = parse_qs(parsed.query).get('platform', ['instagram'])[0]
            body = fixture_page(platform)
        elif parsed.path == '/fixture.svg':
            number = parse_qs(parsed.query).get('slide', ['1'])[0]
            number = int(number) if number.isdigit() else 1
            width, height = [(600, 800), (1000, 700), (720, 1280)][(number - 1) % 3]
            color = ['#dfbd94', '#8daf9d', '#b7abc8'][(number - 1) % 3]
            mime = 'image/svg+xml'
            circle = min(width, height) * .23
            body = f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}"><rect width="{width}" height="{height}" fill="{color}"/><rect x="{width*.05}" y="{height*.04}" width="{width*.9}" height="{height*.92}" rx="8" fill="none" stroke="#fff" stroke-width="4"/><circle cx="{width/2}" cy="{height*.43}" r="{circle}" fill="#fff" opacity=".4"/><text x="{width/2}" y="{height*.45}" text-anchor="middle" font-size="{min(width,height)*.09}" font-family="sans-serif" fill="#333">{number} / 3</text><text x="{width/2}" y="{height*.78}" text-anchor="middle" font-size="{min(width,height)*.05}" font-family="sans-serif" fill="#333">{width} × {height}</text></svg>'
        elif parsed.path == '/':
            try:
                width = max(240, min(1200, int(parse_qs(parsed.query).get('width', ['390'])[0])))
            except ValueError:
                width = 390
            platform = parse_qs(parsed.query).get('platform', ['instagram'])[0]
            if platform not in {'instagram', 'threads', 'telegram', 'tiktok', 'reels'}:
                platform = 'instagram'
            body = f'<!doctype html><html><head><title>Offline {platform.title()} QA — {width}px</title><style>body{{margin:0;background:#888}}iframe{{display:block;width:{width}px;max-width:100%;height:100vh;border:0;margin:0 auto}}</style></head><body><iframe src="/preview?platform={platform}" title="Предпросмотр шириной {width}px"></iframe></body></html>'
        else:
            self.send_error(404)
            return
        data = body.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


if __name__ == '__main__':
    if '--html' in sys.argv:
        print(fixture_page())
    else:
        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            print(f'Offline QA: http://127.0.0.1:{server.server_port}/?width=390', flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
