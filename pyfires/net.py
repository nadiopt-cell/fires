"""Тонкая обёртка над requests: таймауты, повторы, понятные ошибки."""

from __future__ import annotations

import time

import requests

from .errors import UserError

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "fire-viewer/1.0 (local research tool)"})

RETRY_STATUS = {429, 500, 502, 503, 504}


def request(method: str, url: str, *, timeout: int = 120, **kwargs):
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            resp = SESSION.request(method, url, timeout=timeout, **kwargs)
        except requests.RequestException as exc:
            last_error = exc
            time.sleep(1.5 * (attempt + 1))
            continue

        if resp.status_code in RETRY_STATUS and attempt < 2:
            time.sleep(1.5 * (attempt + 1))
            continue

        if resp.status_code >= 400:
            snippet = resp.text[:400].replace("\n", " ")
            raise UserError(f"Внешний сервис вернул {resp.status_code}: {snippet}", 502)

        return resp

    raise UserError(f"Не удалось связаться с сервисом: {last_error}", 504)


def get(url: str, **kwargs):
    return request("GET", url, **kwargs)


def post_json(url: str, payload: dict, **kwargs):
    return request("POST", url, json=payload, **kwargs)