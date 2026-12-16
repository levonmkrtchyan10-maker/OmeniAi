#!/usr/bin/env python3
"""Запуск Syntrating вместе с админ-панелью и улучшениями.
Локально:  python main.py  ->  http://localhost:8000   (админка: /admin)
На Render: Start Command = python main.py
"""
import os
import sys
import app
import admin
import fixes


def main():
    hosted = bool(os.environ.get("PORT"))
    port = int(os.environ.get("PORT", "8000"))

    if hosted and not os.environ.get("ACCESS_PASSWORD"):
        sys.exit("Задайте переменную ACCESS_PASSWORD (пароль для входа), иначе сервис открыт всем.")
    if not os.environ.get("ADMIN_PASSWORD"):
        print("Внимание: ADMIN_PASSWORD не задан, админ-панель будет закрыта.", flush=True)

    if callable(getattr(admin, "install", None)):
        admin.install(app)
    else:
        print("Внимание: в модуле admin не найдена функция install(app).", flush=True)

    fixes.apply(app, admin)

    try:
        app.load()
    except Exception as e:
        print("Внимание: ошибка при первичной загрузке моделей:", str(e)[:160], flush=True)

    print("Syntrating запущен на порту %d (админка: /admin)" % port, flush=True)
    server = app.ThreadingHTTPServer(("0.0.0.0" if hosted else "127.0.0.1", port), app.H)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановка сервера...", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()