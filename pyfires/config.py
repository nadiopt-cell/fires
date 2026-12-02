"""Конфигурация приложения: локальный режим и серверный режим.

local  — ключ FIRMS можно сохранить в config.local.json через интерфейс.
server — всё задаётся переменными окружения, файл не читается и не пишется,
         ключ в интерфейсе не редактируется (чтобы пользователи не меняли общий).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .errors import UserError

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.local.json"
OUTPUT_DIR = ROOT / "output"
CACHE_DIR = OUTPUT_DIR / "cache"
TMP_DIR = ROOT / "tmp"
WEB_DIR = ROOT / "web"

APP_MODE = os.environ.get("APP_MODE", "local").strip().lower()
SERVER_MODE = APP_MODE == "server"


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


DEFAULTS = {
    "firms_map_key": "",
    "host": "0.0.0.0" if SERVER_MODE else "127.0.0.1",
    "port": _env_int("PORT", 8765),
    "max_output_pixels": _env_int("MAX_OUTPUT_PIXELS", 30_000_000),
    "max_concurrent_exports": max(1, _env_int("MAX_CONCURRENT_EXPORTS", 2)),
    "export_rate_limit": max(1, _env_int("EXPORT_RATE_LIMIT", 6)),
    "firms_rate_limit": max(1, _env_int("FIRMS_RATE_LIMIT", 30)),
    "cache_ttl_days": max(1, _env_int("CACHE_TTL_DAYS", 30)),
    "cache_max_gb": max(1, _env_int("CACHE_MAX_GB", 10)),
    "server_mode": SERVER_MODE,
}

LOCAL_ONLY_KEYS = {"server_mode"}


def load() -> dict:
    cfg = dict(DEFAULTS)
    if not SERVER_MODE and CONFIG_PATH.exists():
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update({
                    key: value
                    for key, value in raw.items()
                    if key in DEFAULTS and key not in LOCAL_ONLY_KEYS
                })
        except (OSError, ValueError):
            pass

    env_key = os.environ.get("FIRMS_MAP_KEY", "").strip()
    if env_key:
        cfg["firms_map_key"] = env_key
    return cfg


def public_config() -> dict:
    cfg = load()
    return {
        "has_firms_key": bool(cfg.get("firms_map_key")),
        "server_mode": bool(cfg.get("server_mode")),
        "max_output_pixels": cfg.get("max_output_pixels"),
    }


def save_settings(updates: dict) -> None:
    if SERVER_MODE:
        raise UserError(
            "На сервере ключ FIRMS задаётся администратором через переменную FIRMS_MAP_KEY.",
            403,
        )

    data: dict = {}
    if CONFIG_PATH.exists():
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = raw
        except (OSError, ValueError):
            data = {}

    if "firms_map_key" in updates:
        data["firms_map_key"] = str(updates["firms_map_key"] or "").strip()

    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CONFIG_PATH)