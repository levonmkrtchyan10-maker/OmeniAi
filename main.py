#!/usr/bin/env python3
"""Запуск Syntrating вместе с админ-панелью.
Локально:  python main.py  ->  http://localhost:8000   (админка: /admin)
На Render: Start Command = python main.py
Ваш app.py при этом не меняется: админка подключается к нему из admin.py.
"""
import os, sys
import app, admin


def main():
    admin.install(app)
    hosted = bool(os.environ.get("PORT"))
    port = int(os.environ.get("PORT", "8000"))
    if hosted and not os.environ.get("ACCESS_PASSWORD"):
        sys.exit("Задайте переменную ACCESS_PASSWORD (пароль для входа), иначе сервис открыт всем.")
    if not os.environ.get("ADMIN_PASSWORD"):
        print("Внимание: ADMIN_PASSWORD не задан, админ-панель будет закрыта.", flush=True)
    app.load()
    print("Syntrating запущен на порту %d (админка: /admin)" % port, flush=True)
    app.ThreadingHTTPServer(("0.0.0.0" if hosted else "127.0.0.1", port), app.H).serve_forever()


if __name__ == "__main__":
    main()