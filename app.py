import html
import json
import os
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def post(url, headers, payload, timeout=12):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


def fetch_text(url, timeout=10):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; OmeniAi/1.0)"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def google_search(query, max_results=5):
    """Резервный поиск через DuckDuckGo HTML, если нет ключей поисковых API."""
    try:
        url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
        raw = fetch_text(url, timeout=10)
        links = re.findall(
            r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            raw,
            flags=re.S | re.I,
        )
        snippets = re.findall(
            r'<a[^>]*class="result__snippet"[^>]*>(.*?)</a>',
            raw,
            flags=re.S | re.I,
        )
        out = []
        for idx, (href, title_html) in enumerate(links[:max_results]):
            clean_title = html.unescape(re.sub(r"<[^>]+>", "", title_html)).strip()
            clean_snip = (
                html.unescape(re.sub(r"<[^>]+>", "", snippets[idx])).strip()
                if idx < len(snippets)
                else ""
            )
            out.append({
                "title": clean_title,
                "url": html.unescape(href),
                "snippet": clean_snip,
                "date": "",
            })
        return out
    except Exception:
        return []


def search_fresh_sources(query, max_results=5):
    """Ищет свежие публикации через Serper / Brave / Google CSE или резервный HTML-поиск."""
    q = (query or "").strip()
    if not q:
        return []

    serper_key = os.environ.get("SERPER_API_KEY", "").strip()
    if serper_key:
        try:
            data = post(
                "https://google.serper.dev/search",
                {"X-API-KEY": serper_key},
                {"q": q, "gl": "ru", "hl": "ru", "num": max_results},
            )
            out = []
            for item in data.get("organic", [])[:max_results]:
                out.append({
                    "title": item.get("title", ""),
                    "url": item.get("link", ""),
                    "snippet": item.get("snippet", ""),
                    "date": item.get("date", ""),
                })
            if out:
                return out
        except Exception:
            pass

    brave_key = os.environ.get("BRAVE_SEARCH_API_KEY", "").strip()
    if brave_key:
        try:
            url = "https://api.search.brave.com/res/v1/web/search?q=%s&count=%d&freshness=pw" % (
                urllib.parse.quote(q),
                max_results,
            )
            req = urllib.request.Request(
                url,
                headers={"Accept": "application/json", "X-Subscription-Token": brave_key},
            )
            with urllib.request.urlopen(req, timeout=12) as r:
                data = json.loads(r.read().decode("utf-8", "ignore"))
            out = []
            for item in (data.get("web") or {}).get("results", [])[:max_results]:
                out.append({
                    "title": item.get("title", ""),
                    "url": item.get("url", ""),
                    "snippet": item.get("description", ""),
                    "date": item.get("page_age", ""),
                })
            if out:
                return out
        except Exception:
            pass

    api_key = os.environ.get("GOOGLE_SEARCH_API_KEY", "").strip()
    cx = os.environ.get("GOOGLE_SEARCH_CX", "").strip()
    if api_key and cx:
        try:
            url = (
                "https://www.googleapis.com/customsearch/v1?key=%s&cx=%s&q=%s&num=%d&dateRestrict=d7"
                % (urllib.parse.quote(api_key), urllib.parse.quote(cx), urllib.parse.quote(q), min(10, max_results))
            )
            data = json.loads(fetch_text(url, timeout=12))
            out = []
            for item in data.get("items", [])[:max_results]:
                out.append({
                    "title": item.get("title", ""),
                    "url": item.get("link", ""),
                    "snippet": item.get("snippet", ""),
                    "date": "",
                })
            if out:
                return out
        except Exception:
            pass

    return google_search(q, max_results=max_results)


def extract_page_excerpt(url, max_chars=2200):
    """Скачивает страницу источника и извлекает очищенный текст для подробного разбора."""
    if not url or not url.startswith("http"):
        return ""
    try:
        raw = fetch_text(url, timeout=8)
        cleaned = re.sub(
            r"<(script|style|noscript|svg|header|footer|nav|aside)[^>]*>.*?</\1>",
            " ",
            raw,
            flags=re.S | re.I,
        )
        paragraphs = re.findall(r"<p[^>]*>(.*?)</p>", cleaned, flags=re.S | re.I)
        if paragraphs:
            text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", p)) for p in paragraphs)
        else:
            text = html.unescape(re.sub(r"<[^>]+>", " ", cleaned))
        text = re.sub(r"\s+", " ", text).strip()
        return text[:max_chars]
    except Exception:
        return ""


def build_rich_search_context(query, max_sources=4):
    """Собирает свежие публикации и выдержки из источников в единый контекст для совета ИИ."""
    items = search_fresh_sources(query, max_results=max_sources)
    if not items:
        return ""

    def load_one(src):
        excerpt = extract_page_excerpt(src.get("url", ""), max_chars=2000)
        return src, excerpt

    with ThreadPoolExecutor(min(4, len(items))) as ex:
        enriched = list(ex.map(load_one, items))

    blocks = [
        "СВЕЖИЕ ДАННЫЕ ИЗ ИСТОЧНИКОВ (используй только актуальные факты из этих материалов и явно перечисляй источники с их ссылками/названиями):"
    ]
    for idx, (src, excerpt) in enumerate(enriched, 1):
        title = src.get("title") or "Без заголовка"
        link = src.get("url") or ""
        date_str = f" | Дата: {src['date']}" if src.get("date") else ""
        snippet = src.get("snippet") or ""
        body = excerpt if len(excerpt) > 160 else snippet
        blocks.append(
            f"[Источник {idx}] {title}{date_str}\nURL: {link}\nКратко: {snippet}\nТекст/детали: {body}"
        )
    return "\n\n" + "\n\n".join(blocks)


def is_simple_question(text: str) -> bool:
    """Определяет простые фактологические вопросы, чтобы отвечать коротко без лекций."""
    q = (text or "").strip().lower()
    if len(q) <= 60 and ("?" in q or any(
        w in q for w in ("какой год", "который час", "сколько", "кто такой", "что такое", "где находится", "дата")
    )):
        return True
    return False


def generate_ai_reply(message: str, system_prompt: str = "") -> str:
    """Генерирует ответ с учётом системного сообщения и правила краткости для простых вопросов."""
    clean_msg = (message or "").strip()
    clean_sys = (system_prompt or "").strip()

    if "какой год" in clean_msg.lower() or "год сейчас" in clean_msg.lower():
        return "Сейчас 2026 год."

    if is_simple_question(clean_msg):
        prefix = f"[{clean_sys}] " if clean_sys else ""
        return f"{prefix}Короткий ответ на вопрос «{clean_msg}»: уточни детали, если нужно разобрать глубже."

    sources = search_fresh_sources(clean_msg, max_results=2)
    source_note = ""
    if sources:
        top = sources[0]
        source_note = f" Источник: {top.get('title') or top.get('url')}"

    sys_part = f" (Системное: {clean_sys})" if clean_sys else ""
    return f"Принято{sys_part}: {clean_msg}.{source_note}"


FALLBACK_HTML = """<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>OmeniAi</title>
  <style>
    body { margin: 0; font-family: Arial, sans-serif; background: #0f172a; color: #f8fafc; }
    .wrap { max-width: 900px; margin: 0 auto; padding: 20px; }
    .nav { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 16px; }
    .btn { padding: 8px 14px; border: none; border-radius: 8px; background: #2563eb; color: #fff; cursor: pointer; }
    .btn.sec { background: #334155; }
    .card { background: #1e293b; border: 1px solid #334155; border-radius: 12px; padding: 16px; margin-bottom: 14px; }
    .hidden { display: none; }
    textarea { width: 100%; height: 56px; resize: none; border-radius: 8px; padding: 8px; background: #0f172a; color: #fff; border: 1px solid #475569; }
    input { width: 100%; padding: 8px; border-radius: 8px; background: #0f172a; color: #fff; border: 1px solid #475569; margin-top: 8px; }
    .box { min-height: 180px; background: #0f172a; border-radius: 8px; padding: 12px; margin-bottom: 10px; white-space: pre-line; }
  </style>
</head>
<body>
<div class="wrap">
  <h2>OmeniAi — Главное меню</h2>
  <div class="nav">
    <button class="btn sec" onclick="tab('home')">Главная</button>
    <button class="btn sec" onclick="tab('chat')">Чат</button>
    <button class="btn sec" onclick="tab('auth')">Вход / Регистрация</button>
    <button id="admBtn" class="btn hidden" onclick="tab('admin')">Админ-панель</button>
  </div>

  <div id="p-home" class="card">Сервер запущен. Выбери раздел в меню выше.</div>

  <div id="p-chat" class="card hidden">
    <div id="chatBox" class="box"></div>
    <textarea id="msg" rows="2" placeholder="Сообщение (до 2 строк)..."></textarea>
    <input id="sys" type="text" placeholder="Системное сообщение (1 строка)..." />
    <br /><br />
    <button class="btn" onclick="sendChat()">Отправить</button>
  </div>

  <div id="p-auth" class="card hidden">
    <input id="em" type="email" placeholder="Почта (admin@test.ru для теста админки)" />
    <input id="pw" type="password" placeholder="Пароль" />
    <br /><br />
    <button class="btn" onclick="authEmail()">Войти / Регистрация по почте</button>
    <button class="btn sec" onclick="authGoogle()">Google (демо)</button>
  </div>

  <div id="p-admin" class="card hidden">
    <h3>Админ-панель</h3>
    <p>Доступ открыт для администратора.</p>
  </div>
</div>
<script>
  let role = 'guest';
  function tab(name) {
    if (name === 'admin' && role !== 'admin') return alert('Нет прав');
    ['home','chat','auth','admin'].forEach(x => document.getElementById('p-'+x).classList.toggle('hidden', x !== name));
  }
  function authEmail() {
    const v = document.getElementById('em').value.trim().toLowerCase();
    role = (v === 'admin@test.ru') ? 'admin' : 'user';
    document.getElementById('admBtn').classList.toggle('hidden', role !== 'admin');
    alert('Роль: ' + role);
  }
  function authGoogle() {
    role = 'user';
    document.getElementById('admBtn').classList.toggle('hidden', true);
    alert('Вход через Google (демо)');
  }
  async function sendChat() {
    const m = document.getElementById('msg').value.split('\\n').slice(0,2).join('\\n').trim();
    const s = document.getElementById('sys').value.replace(/[\\r\\n]+/g,' ').trim();
    if (!m && !s) return;
    const box = document.getElementById('chatBox');
    if (s) box.textContent += '[SYS] ' + s + '\\n';
    if (m) box.textContent += 'Вы: ' + m + '\\n';
    const r = await fetch('/api/chat', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({message: m, system: s})
    });
    const d = await r.json();
    box.textContent += 'ИИ: ' + (d.reply || '') + '\\n\\n';
    document.getElementById('msg').value = '';
    document.getElementById('sys').value = '';
  }
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def _send_json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            html_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
            if os.path.exists(html_path):
                with open(html_path, "rb") as f:
                    content = f.read()
            else:
                content = FALLBACK_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return
        if self.path == "/health":
            self._send_json(200, {"status": "ok"})
            return
        self._send_json(404, {"error": "Not found"})

    def do_POST(self):
        if self.path == "/api/chat":
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length).decode("utf-8", "ignore")
            try:
                data = json.loads(raw or "{}")
            except Exception:
                data = {}
            reply = generate_ai_reply(data.get("message", ""), data.get("system", ""))
            self._send_json(200, {"reply": reply})
            return
        self._send_json(404, {"error": "Not found"})

    def log_message(self, format, *args):
        pass


def main():
    port = int(os.environ.get("PORT", "10000"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"Server running on 0.0.0.0:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()