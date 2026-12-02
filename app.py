"""Точка входа: python app.py

Поднимает локальный сервер и открывает браузер.
"""

from __future__ import annotations

import argparse
import threading
import webbrowser

from pyfires import config
from pyfires.server import serve


def main() -> None:
    cfg = config.load()
    parser = argparse.ArgumentParser(description="Просмотрщик пожаров (MPC + NASA FIRMS)")
    parser.add_argument("--host", default=cfg.get("host", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(cfg.get("port", 8765)))
    parser.add_argument("--no-browser", action="store_true", help="не открывать браузер")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"
    if not args.no_browser and not cfg.get("server_mode"):
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()

    serve(args.host, args.port)


if __name__ == "__main__":
    main()