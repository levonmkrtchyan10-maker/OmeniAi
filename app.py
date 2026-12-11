#!/usr/bin/env python3
"""Syntrating: чат, где несколько ИИ обсуждают задачу в закрытой комнате,
а в основной чат приходит только итоговый ответ.
Запуск: python app.py  ->  http://localhost:8000   (нужен только Python 3.9+)
"""
import json, os, threading, time, uuid, urllib.error, urllib.request, urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(HERE, "models.json")

# ВАЖНО: "id" это идентификатор модели у провайдера. Для Claude он известен,
# для остальных (особенно новых версий) это предположения: проверьте на сайте сервиса и поправьте.
def T(name, provider, mid, **kw):
    return dict(name=name, provider=provider, id=mid, kind="text", **kw)


def I(name, mid, fb=None):
    return dict(name=name, provider="fal", id=mid, kind="image", fallback=[fb] if fb else [])


PAID = [
    T("Claude Fable 5.2", "anthropic", "claude-fable-5-2"),
    T("GPT-6.2 Astra", "openai", "gpt-6.2-astra"),
    T("Gemini 4 Neon", "gemini", "gemini-4-neon"),
    T("Gemini 4 Carbon", "gemini", "gemini-4-carbon"),
    T("Claude Opus 5.5", "anthropic", "claude-opus-5-5"),
    T("Claude Mythos 5.2", "anthropic", "claude-mythos-5-2"),
    T("Muse Wonder Full", "openrouter", "meta/muse-wonder-full"),
    T("Claude Sonnet 5.5", "anthropic", "claude-sonnet-5-5"),
    T("Kimi K3.1 Pro", "moonshot", "kimi-k3.1-pro"),
    T("GPT-6.2 Sol", "openai", "gpt-6.2-sol"),
    T("Claude Haiku 5.5", "anthropic", "claude-haiku-5-5"),
    T("Gemini 4 Hydrogen", "gemini", "gemini-4-hydrogen"),
    T("GPT-6.1 Terra", "openai", "gpt-6.1-terra"),
    T("Gemini 4 Argon", "gemini", "gemini-4-argon"),
    T("MiniMax-M4", "minimax", "MiniMax-M4"),
    T("Muse Wonder", "openrouter", "meta/muse-wonder"),
    T("Qwen4 Max", "qwen", "qwen4-max"),
    T("GLM-5.4", "zai", "glm-5.4"),
    T("Muse Ember 1.1", "openrouter", "meta/muse-ember-1.1"),
    T("Amazon Ergo", "openrouter", "amazon/ergo"),
    I("Seedream 5.0", "fal-ai/bytedance/seedream/v5/text-to-image", "Seedream 4.5"),
    I("Seedream 4.5", "fal-ai/bytedance/seedream/v4.5/text-to-image"),
    I("Flux 3", "fal-ai/flux-3", "Flux 2"),
    I("Flux 2", "fal-ai/flux-2"),
    I("Recraft V4", "fal-ai/recraft/v4/text-to-image", "Recraft V3"),
    I("Recraft V3", "fal-ai/recraft/v3/text-to-image"),
    I("Ideogram 4.5", "fal-ai/ideogram/v4.5", "Ideogram V3"),
    I("Ideogram V3", "fal-ai/ideogram/v3"),
    I("Krea AI", "fal-ai/flux/krea"),
    I("Reve AI", "fal-ai/reve/text-to-image"),
]

def F(name, provider, mid):
    return dict(name=name, provider=provider, id=mid, kind="text")


# Бесплатный набор: у каждого сервиса свой дневной лимит. Id проверяйте на сайтах сервисов.
FREE = [
    F("Llama 3.3 70B · Groq", "groq", "llama-3.3-70b-versatile"),
    F("GPT-OSS 120B · Groq", "groq", "openai/gpt-oss-120b"),
    F("Gemini Flash (бесплатно)", "gemini", "gemini-2.5-flash"),
    F("Mistral Small", "mistral", "mistral-small-latest"),
    F("Llama 70B · Cerebras", "cerebras", "llama-3.3-70b"),
    F("GLM Flash", "zai", "glm-4.7-flash"),
    F("OpenRouter Auto-Free", "openrouter", "openrouter/free"),
    F("GPT-OSS 120B · OpenRouter", "openrouter", "openai/gpt-oss-120b:free"),
    F("Gemma 4 31B · OpenRouter", "openrouter", "google/gemma-4-31b-it:free"),
    F("Qwen3 Next 80B · OpenRouter", "openrouter", "qwen/qwen3-next-80b-a3b-instruct:free"),
    F("Llama 3.3 70B · OpenRouter", "openrouter", "meta-llama/llama-3.3-70b-instruct:free"),
    dict(name="Картинки Pollinations (без ключа)", provider="pollinations", id="flux", kind="image", fallback=[]),
]
DEFAULT = FREE
KEYS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY",
        "moonshot": "MOONSHOT_API_KEY", "openrouter": "OPENROUTER_API_KEY", "minimax": "MINIMAX_API_KEY",
        "qwen": "DASHSCOPE_API_KEY", "zai": "ZAI_API_KEY", "fal": "FAL_KEY", "groq": "GROQ_API_KEY",
        "mistral": "MISTRAL_API_KEY", "cerebras": "CEREBRAS_API_KEY"}
BASES = {"openai": "https://api.openai.com/v1", "moonshot": "https://api.moonshot.ai/v1",
         "openrouter": "https://openrouter.ai/api/v1", "minimax": "https://api.minimax.io/v1",
         "qwen": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "zai": "https://api.z.ai/api/paas/v4", "groq": "https://api.groq.com/openai/v1",
         "mistral": "https://api.mistral.ai/v1", "cerebras": "https://api.cerebras.ai/v1"}


def load():
    if not os.path.exists(CFG):
        json.dump(DEFAULT, open(CFG, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return json.load(open(CFG, encoding="utf-8"))


def has_key(m):
    if m["provider"] == "pollinations":
        return True
    return bool(os.environ.get(KEYS.get(m["provider"], "")))


def post(url, headers, body):
    req = urllib.request.Request(
        url,
        json.dumps(body).encode(),
        {
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            **headers,
        },
    )
    with urllib.request.urlopen(req, timeout=240) as r:
        return json.load(r)


def ask(m, system, prompt):
    p, key = m["provider"], os.environ.get(KEYS.get(m["provider"], ""), "")
    if p == "anthropic":
        d = post("https://api.anthropic.com/v1/messages",
                 {"x-api-key": key, "anthropic-version": "2023-06-01"},
                 {"model": m["id"], "max_tokens": 2000, "system": system,
                  "messages": [{"role": "user", "content": prompt}]})
        return "".join(b.get("text", "") for b in d["content"])
    if p == "gemini":
        url = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=%s" % (
            urllib.parse.quote(m["id"]), key)
        d = post(url, {}, {"systemInstruction": {"parts": [{"text": system}]},
                           "contents": [{"role": "user", "parts": [{"text": prompt}]}]})
        return "".join(x.get("text", "") for x in d["candidates"][0]["content"]["parts"])
    base = m.get("base_url") or BASES[p]
    d = post(base + "/chat/completions", {"Authorization": "Bearer " + key},
             {"model": m["id"], "messages": [{"role": "system", "content": system},
                                             {"role": "user", "content": prompt}]})
    return d["choices"][0]["message"]["content"]


def gen_image(m, prompt):
    if m["provider"] == "pollinations":   # сервис без ключа: сама ссылка и есть картинка
        return "https://image.pollinations.ai/prompt/%s?width=768&height=768&nologo=true&model=%s" % (
            urllib.parse.quote(prompt[:600]), m["id"])
    key = os.environ.get(KEYS[m["provider"]], "")
    d = post("https://fal.run/" + m["id"], {"Authorization": "Key " + key}, {"prompt": prompt})
    return d["images"][0]["url"]


JOBS = {}


QUOTA_WORDS = ("quota", "insufficient", "exhausted", "billing", "credit", "limit", "overload", "too many", "capacity")
DEAD = {}          # модель -> когда закончился лимит (на 10 минут её не трогаем)
DEAD_FOR = 600


class Soft(Exception):
    """Лимит закончился или сервис временно недоступен: можно тихо подменить модель."""


def cancelled(job):
    return bool(job.get("stop"))


def ask_checked(m, system, prompt):
    try:
        if m.get("kind") == "image":
            return gen_image(m, prompt)
        return ask(m, system, prompt)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "ignore")[:300].lower()
        if e.code in (402, 404, 429, 500, 502, 503, 504, 529) or (
                e.code in (400, 403) and any(w in body for w in QUOTA_WORDS)):
            raise Soft(body)
        raise Exception("HTTP %d: %s" % (e.code, body[:120]))
    except OSError as e:           # таймауты и обрывы связи
        raise Soft(str(e))


def fallbacks(m):
    """Запасные модели: сначала из поля "fallback" в models.json, потом все остальные с ключом."""
    allm = [x for x in load() if has_key(x) and x["name"] != m["name"]
            and x.get("kind", "text") == m.get("kind", "text")]
    pref = m.get("fallback", [])
    return sorted(allm, key=lambda x: pref.index(x["name"]) if x["name"] in pref else len(pref))


def safe(m, system, prompt, job=None):
    """Возвращает (текст, имя_запасной_модели или None). Лимиты обрабатываются без шума."""
    for c in [m] + fallbacks(m):
        if job and cancelled(job):
            return "[остановлено]", None
        if time.time() - DEAD.get(c["name"], 0) < DEAD_FOR:
            continue
        try:
            out = ask_checked(c, system, prompt).strip()
            if job and cancelled(job):
                return "[остановлено]", None
            if c is not m:   # замена видна только в логе сервера, не в интерфейсе
                print("[замена] %s -> %s" % (m["name"], c["name"]), flush=True)
            return out, None
        except Soft as why:
            print("[недоступна] %s: %s" % (c["name"], str(why)[:120]), flush=True)
            DEAD[c["name"]] = time.time()
        except Exception as e:
            if c is m:
                return "[ошибка: %s]" % str(e)[:200], None
            DEAD[c["name"]] = time.time()
    return "[ошибка: у всех моделей закончились лимиты]", None


def mkbase(history, task):
    ctx = "\n".join("%s: %s" % (h["role"], h["text"]) for h in history[-6:])
    return "Контекст диалога:\n%s\n\nЗадача пользователя: %s" % (ctx or "(нет)", task)


LANG_NAMES = {
    "ru": "русском",
    "en": "английском",
    "hy": "армянском",
    "de": "немецком",
    "es": "испанском",
}


def lang_label(lang):
    return LANG_NAMES.get(lang or "ru", "русском")


def make_images(job, task, names, lang="ru"):
    models = [m for m in load() if m["name"] in names and has_key(m) and m.get("kind") == "image"]
    if not models:
        job["final"] = "Генератор картинок не подключён."
        job["done"] = True
        return
    texts = [x for x in load() if has_key(x) and x.get("kind", "text") == "text"]
    enh = next((x for x in texts if x["name"] == "Claude Haiku 5.5"), None) or (texts[0] if texts else None)
    prompt = task
    if enh and not cancelled(job):
        t = safe(enh, "Преврати запрос в один подробный промпт для генератора изображений на английском "
                      "(сюжет, стиль, свет, композиция). Верни только промпт.", task, job)[0]
        if t and not t.startswith("[ошибка") and not t.startswith("[остановлено"):
            prompt = t
    if cancelled(job):
        job["final"] = ""
        job["done"] = True
        return
    with ThreadPoolExecutor(min(8, len(models) or 1)) as ex:
        res = list(ex.map(lambda m: (m, safe(m, "", prompt, job)[0]), models))
    job["images"] = [{"who": m["name"], "url": t} if t.startswith("http") else {"who": m["name"], "error": t}
                     for m, t in res]
    job["final"] = "" if any(x.get("url") for x in job["images"]) else "Не удалось создать картинки."
    job["done"] = True


CLASSIFY = ("Ответь одним словом. IMAGE: человек просит нарисовать, сгенерировать или создать картинку, "
            "иллюстрацию, логотип, фото. SIMPLE: короткий фактический или бытовой вопрос, ответ можно дать "
            "сразу (дата, факт, перевод, определение). COMPLEX: нужен анализ, код, план, сравнение, "
            "длинный текст или высок риск ошибки.")
EDITOR_PREF = ["Claude Fable 5.2", "Gemini Flash (бесплатно)"]     # кто собирает итог, если есть ключ
FAST_PREF = ["Claude Haiku 5.5", "Llama 3.3 70B · Groq"]           # кто отвечает на простое
COUNCIL_MAX = int(os.environ.get("COUNCIL_MAX", "5"))              # сколько моделей в обсуждении


def pick(models, prefs):
    return next((m for p in prefs for m in models if m["name"] == p), None) or (models[0] if models else None)


def run(job, task, history, names, editor, rounds, mode="auto", fast=None, lang="ru"):
    try:
        if cancelled(job):
            job["done"] = True
            return
        allm = load()
        keyed = [m for m in allm if has_key(m) and m.get("kind", "text") == "text"]
        imgs = [m["name"] for m in allm if has_key(m) and m.get("kind") == "image"]
        fm = next((m for m in keyed if m["name"] == fast), None) or pick(keyed, FAST_PREF)
        if mode == "auto" and fm:
            v = safe(fm, CLASSIFY, task, job)[0].upper()
            if cancelled(job):
                job["done"] = True
                return
            mode = "image" if "IMAGE" in v else "council" if "COMPLEX" in v else "fast"
        if mode == "image":
            return make_images(job, task, names or imgs[:3], lang)
        if not keyed:
            job["final"] = "Не подключено ни одной модели. Добавьте API-ключи в настройках сервера (Render → Environment)."
            job["done"] = True
            return
        lname = lang_label(lang)
        if mode == "fast" and fm:
            out = safe(fm, f"Отвечай точно и кратко на {lname} языке.", mkbase(history, task), job)[0]
            job["final"] = "" if cancelled(job) else out
            job["done"] = True
            return
        part = names or [m["name"] for m in keyed[:COUNCIL_MAX]]
        council(job, task, history, part, editor or pick(keyed, EDITOR_PREF)["name"], rounds, lang)
    except Exception as e:
        job["final"] = "Ошибка: %s" % str(e)[:200]
        job["done"] = True


def council(job, task, history, names, editor, rounds, lang="ru"):
    ev = job["events"]
    models = [m for m in load() if m["name"] in names and has_key(m)]
    job["names"] = [m["name"] for m in models]
    base = mkbase(history, task)
    lname = lang_label(lang)
    sys1 = f"Ты участник совета ИИ. Дай сильный, точный ответ на {lname} языке. Кратко и по делу."
    answers = {}
    ev.append({"who": "Комната", "text": "Раунд 1: каждая модель отвечает самостоятельно"})
    with ThreadPoolExecutor(min(8, len(models) or 1)) as ex:
        res = list(ex.map(lambda m: (m, safe(m, sys1, base, job)), models))
    if cancelled(job):
        job["done"] = True
        return
    for m, (t, via) in res:
        ev.append({"who": m["name"], "text": t, "via": via})
        if not t.startswith("[ошибка") and not t.startswith("[остановлено"):
            answers[m["name"]] = t
    for r in range(2, rounds + 1):
        if cancelled(job) or len(answers) < 2:
            break
        ev.append({"who": "Комната", "text": "Раунд %d: критика и улучшение" % r})
        alive = [m for m in models if m["name"] in answers]
        board = "\n\n".join("### %s\n%s" % (k, v) for k, v in answers.items())
        sys2 = (f"Ты участник совета ИИ. Ниже ответы коллег. Найди в них ошибки, возьми лучшее "
                f"и напиши улучшенный ответ на {lname} языке. Сначала одна строка 'Критика:' затем 'Ответ:'.")
        with ThreadPoolExecutor(min(8, len(alive))) as ex:
            res = list(ex.map(lambda m: (m, safe(m, sys2, base + "\n\nОтветы коллег:\n" + board, job)), alive))
        if cancelled(job):
            job["done"] = True
            return
        for m, (t, via) in res:
            ev.append({"who": m["name"], "text": t, "via": via})
            if not t.startswith("[ошибка") and not t.startswith("[остановлено"):
                answers[m["name"]] = t
    if cancelled(job):
        job["done"] = True
        return
    ed = next((m for m in models if m["name"] == editor), None) or (models[0] if models else None)
    if not ed or not answers:
        job["final"] = "Нет ответов: проверьте API-ключи и id моделей (см. комнату обсуждения)."
    else:
        ev.append({"who": "Комната", "text": "Редактор (%s) собирает итог" % ed["name"]})
        board = "\n\n".join("### %s\n%s" % (k, v) for k, v in answers.items())
        job["final"] = safe(ed, f"Ты главный редактор совета ИИ. Собери из ответов один лучший итог на {lname} языке, "
                                "без упоминания совета и моделей. Исправь ошибки.",
                            base + "\n\nМатериалы:\n" + board, job)[0]
    job["done"] = True


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def send(self, obj, code=200, ctype="application/json"):
        if isinstance(obj, bytes):
            b = obj
        else:
            b = obj.encode() if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.end_headers(); self.wfile.write(b)

    def authed(self):
        pw = os.environ.get("ACCESS_PASSWORD")
        return not pw or self.headers.get("X-Pass") == pw

    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = urllib.parse.parse_qs(u.query)
        if u.path == "/":
            return self.send(PAGE, ctype="text/html")
        if u.path == "/manifest.json":
            return self.send({"name": "Syntrating", "short_name": "Syntrating", "start_url": "/",
                              "display": "standalone", "background_color": "#f4f5f8", "theme_color": "#3b4cca",
                              "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
                                        {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
                                        {"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"}]})
        if u.path == "/icon.svg":
            return self.send(ICON, ctype="image/svg+xml")
        if u.path == "/sw.js":
            return self.send(SW, ctype="application/javascript")
        if u.path in ("/icon-192.png", "/icon-512.png", "/apple-touch-icon.png"):
            return self.send(icon_png({"/icon-192.png": 192, "/icon-512.png": 512}.get(u.path, 180)), ctype="image/png")
        if not self.authed():
            return self.send({"error": "auth"}, 401)
        if u.path == "/api/models":
            return self.send([dict(m, key=has_key(m)) for m in load()])
        if u.path == "/api/job":
            j = JOBS.get(q["id"][0], {"events": [], "done": True, "final": "Задача не найдена"})
            s = int(q.get("since", ["0"])[0])
            return self.send({"events": j["events"][s:], "done": j["done"], "final": j.get("final"),
                              "images": j.get("images", []), "names": j.get("names", [])})
        self.send("not found", 404, "text/plain")

    def do_POST(self):
        if not self.authed():
            return self.send({"error": "auth"}, 401)
        d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/ask":
            jid = uuid.uuid4().hex
            JOBS[jid] = job = {"events": [], "done": False, "stop": False}
            threading.Thread(target=run, args=(job, d["task"], d.get("history", []), d.get("models", []),
                                               d.get("editor"), int(d.get("rounds") or os.environ.get("ROUNDS", "1")),
                                               d.get("mode", "auto"), d.get("fast"), d.get("lang", "ru")), daemon=True).start()
            return self.send({"id": jid})
        if self.path == "/api/stop":
            jid = d.get("id")
            if jid and jid in JOBS:
                JOBS[jid]["stop"] = True
                JOBS[jid]["done"] = True
            return self.send({"ok": True})
        self.send("not found", 404, "text/plain")


import struct, zlib
_PNG = {}


def icon_png(n):
    """PNG-иконка нужного размера (рисуется один раз, без внешних библиотек)."""
    if n in _PNG:
        return _PNG[n]
    circles = [(.5, .30, .11, (255, 255, 255)), (.29, .66, .11, (159, 176, 255)), (.71, .66, .11, (127, 224, 214))]
    rows = []
    for y in range(n):
        row = bytearray([0])
        for x in range(n):
            px = [59, 76, 202]
            for cx, cy, r, col in circles:
                d = ((x + .5 - cx * n) ** 2 + (y + .5 - cy * n) ** 2) ** .5
                c = max(0.0, min(1.0, r * n - d + .5))
                if c:
                    px = [int(p * (1 - c) + q * c) for p, q in zip(px, col)]
            row += bytes(px)
        rows.append(bytes(row))

    def ch(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    _PNG[n] = (b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 2, 0, 0, 0))
               + ch(b"IDAT", zlib.compress(b"".join(rows), 6)) + ch(b"IEND", b""))
    return _PNG[n]


SW = r"""const C='syntrating-v3';
self.addEventListener('install',e=>{e.waitUntil(caches.open(C).then(c=>c.addAll(['/','/icon.svg','/manifest.json'])));self.skipWaiting()});
self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));
self.addEventListener('fetch',e=>{const u=new URL(e.request.url);if(e.request.method!=='GET'||u.pathname.startsWith('/api/'))return;
e.respondWith(fetch(e.request).then(r=>{const c=r.clone();caches.open(C).then(x=>x.put(e.request,c));return r}).catch(()=>caches.match(e.request)))});"""

ICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="100" height="100" rx="22" fill="#3b4cca"/>'
        '<circle cx="50" cy="30" r="11" fill="#fff"/><circle cx="29" cy="66" r="11" fill="#9fb0ff"/><circle cx="71" cy="66" r="11" fill="#7fe0d6"/></svg>')

PAGE = r"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#3b4cca"><meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-title" content="Syntrating">
<link rel="manifest" href="/manifest.json"><link rel="apple-touch-icon" href="/apple-touch-icon.png"><link rel="icon" href="/icon.svg"><title>Syntrating</title>
<style>
:root{--bg:#f3f5f9;--pn:#ffffff;--pn2:#f8f9fc;--tx:#141925;--mu:#647087;--ln:#e2e7f0;--ac:#3b4cca;--as:#eef0ff;--ok:#169c68;--er:#d1394a;--sh:0 4px 18px rgba(20,25,37,.05)}
@media(prefers-color-scheme:dark){:root{--bg:#0e121b;--pn:#161b26;--pn2:#1d2332;--tx:#ecf0f7;--mu:#8f9bb0;--ln:#262e3f;--ac:#8b9cff;--as:#1e2644;--sh:0 6px 22px rgba(0,0,0,.32)}}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{height:100%;margin:0}
body{display:flex;height:100dvh;background:var(--bg);color:var(--tx);font:15.5px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
button,select{font:inherit;color:inherit}
button{cursor:pointer}
.drawer{width:310px;flex-shrink:0;background:var(--pn);border-right:1px solid var(--ln);display:flex;flex-direction:column;padding:16px;gap:14px;overflow-y:auto;padding-top:max(16px,env(safe-area-inset-top))}
.brand{display:flex;align-items:center;gap:10px;font-weight:700;font-size:18px;letter-spacing:-.01em}
.brand i{width:28px;height:28px;border-radius:9px;background:conic-gradient(from 200deg,#3b4cca,#18a0a0,#c14fd0,#3b4cca)}
.sec{font-size:12.5px;font-weight:600;text-transform:uppercase;letter-spacing:.04em;color:var(--mu);display:flex;justify-content:space-between;align-items:center}
.sec button{background:none;border:0;color:var(--ac);font-size:12.5px;text-transform:none;letter-spacing:0;padding:2px 4px}
.chat-list{display:flex;flex-direction:column;gap:5px;max-height:210px;overflow-y:auto}
.citem{display:flex;align-items:center;gap:6px;padding:8px 10px;border:1px solid var(--ln);border-radius:11px;background:var(--pn2);font-size:13.5px}
.citem.on{border-color:var(--ac);background:var(--as);font-weight:600}
.citem .ctitle{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;cursor:pointer}
.citem .cdel{background:none;border:0;color:var(--mu);padding:2px 5px;border-radius:6px;font-size:14px}
.citem .cdel:hover{color:var(--er);background:#d1394a18}
.panel{border:1px solid var(--ln);background:var(--pn2);border-radius:13px;padding:11px;display:flex;flex-direction:column;gap:10px}
.field{display:flex;flex-direction:column;gap:5px;font-size:13px;color:var(--mu)}
select{width:100%;padding:9px 10px;border:1px solid var(--ln);border-radius:10px;background:var(--pn);color:var(--tx);font-size:14px;outline:none}
select:focus{border-color:var(--ac)}
.mrow{display:flex;align-items:center;gap:9px;padding:8px 10px;border:1px solid var(--ln);border-radius:11px;margin-bottom:6px;background:var(--pn2);font-size:14px}
.mrow.off{opacity:.52}.mrow .nm{flex:1;line-height:1.3}.mrow small{color:var(--mu);font-size:12px}
.dot{width:9px;height:9px;border-radius:50%;flex-shrink:0}
.btn{padding:10px 12px;border:1px solid var(--ln);border-radius:11px;background:var(--pn2);font-weight:500;transition:.15s}
.btn:hover{border-color:var(--ac)}
.btn.pri{background:var(--ac);border-color:var(--ac);color:#fff}
main{flex:1;display:flex;flex-direction:column;min-width:0}
header{display:none;align-items:center;gap:8px;padding:10px 12px;padding-top:max(10px,env(safe-area-inset-top));background:var(--pn);border-bottom:1px solid var(--ln)}
header b{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:16px}
header button{background:none;border:0;font-size:21px;padding:4px 9px;border-radius:8px}
#log{flex:1;overflow-y:auto;padding:22px 14px;-webkit-overflow-scrolling:touch}
.col{max-width:780px;margin:0 auto}
.u{background:var(--ac);color:#fff;padding:11px 15px;border-radius:18px 18px 5px 18px;margin:18px 0 12px auto;width:fit-content;max-width:86%;white-space:pre-wrap;overflow-wrap:anywhere;box-shadow:var(--sh)}
.a{white-space:pre-wrap;overflow-wrap:anywhere;margin:12px 0 6px;background:var(--pn);border:1px solid var(--ln);border-radius:16px;padding:14px 16px;box-shadow:var(--sh)}
.a pre{white-space:pre;overflow-x:auto;background:var(--pn2);border:1px solid var(--ln);border-radius:10px;padding:10px;font-size:13.5px}
.a code{background:var(--as);padding:1px 5px;border-radius:5px;font-size:.9em}.a pre code{background:none;padding:0}
.a h4{margin:10px 0 4px;font-size:15.5px}.a ul{margin:4px 0;padding-left:22px}
.tools{display:flex;gap:12px;margin:4px 2px 10px}.tools button{background:none;border:0;color:var(--mu);font-size:12.5px;padding:2px 0}
.tools button:hover{color:var(--ac)}
.room{border:1px solid var(--ln);background:var(--pn);border-radius:14px;overflow:hidden;margin-bottom:8px;box-shadow:var(--sh)}
.rh{display:flex;align-items:center;gap:10px;width:100%;padding:11px 13px;background:none;border:0;text-align:left}
.rh .t{flex:1;font-size:14px}.rh .t small{display:block;color:var(--mu);font-size:12px;margin-top:1px}
.chips{display:flex;gap:5px;flex-wrap:wrap;margin-top:6px}.chips span{width:11px;height:11px;border-radius:50%;opacity:.28;transition:.2s}
.chips span.y{opacity:1}.chips span.x{opacity:1;outline:2px solid var(--er);outline-offset:1px}
.spin{width:16px;height:16px;border:2px solid var(--ln);border-top-color:var(--ac);border-radius:50%;animation:s 1s linear infinite;flex-shrink:0}
@keyframes s{to{transform:rotate(360deg)}}
.ev{border-top:1px solid var(--ln);padding:10px 13px;font-size:13.5px}
.ev .w{display:flex;align-items:center;gap:8px;font-weight:600;margin-bottom:3px}
.ev .b{white-space:pre-wrap;overflow-wrap:anywhere;max-height:5.2em;overflow:hidden;color:var(--mu);cursor:pointer}
.ev.x .b{max-height:none;color:var(--tx)}
.ev.st{color:var(--mu);font-style:italic;background:var(--pn2)}
.empty{text-align:center;margin-top:10vh}.empty h2{margin:0 0 6px;font-size:22px}.empty p{color:var(--mu);margin:0 0 20px}
.ex{display:block;width:100%;max-width:440px;margin:8px auto;padding:12px 14px;border:1px solid var(--ln);background:var(--pn);border-radius:13px;text-align:left;box-shadow:var(--sh);transition:.15s}
.ex:hover{border-color:var(--ac)}
form{display:flex;gap:8px;align-items:flex-end;padding:10px 12px;padding-bottom:max(10px,env(safe-area-inset-bottom));background:var(--bg);border-top:1px solid var(--ln)}
.cw{max-width:780px;width:100%;margin:0 auto;display:flex;gap:8px;align-items:flex-end}
textarea{flex:1;resize:none;max-height:40vh;padding:12px 15px;border:1px solid var(--ln);border-radius:20px;background:var(--pn);color:var(--tx);font:inherit;font-size:16px;outline:none;box-shadow:var(--sh)}
textarea:focus{border-color:var(--ac)}
#b{width:46px;height:46px;border-radius:50%;border:0;background:var(--ac);color:#fff;font-size:19px;display:flex;align-items:center;justify-content:center;flex-shrink:0;box-shadow:var(--sh);transition:.15s}
#b.stop{background:var(--er);font-size:15px}
#b:disabled{opacity:.45}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(155px,1fr));gap:8px;margin:10px 0}.grid figure{margin:0;background:var(--pn);border:1px solid var(--ln);border-radius:12px;padding:6px}.grid img{width:100%;border-radius:8px;display:block;background:var(--pn2);min-height:90px}.grid figcaption{font-size:12px;color:var(--mu);margin-top:4px}.scrim{display:none}
@media(max-width:820px){
 header{display:flex}
 .drawer{position:fixed;inset:0 auto 0 0;width:min(88vw,330px);transform:translateX(-102%);transition:transform .22s;z-index:30}
 body.open .drawer{transform:none}
 body.open .scrim{display:block;position:fixed;inset:0;background:#0007;z-index:20}
}
@media(prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}}
</style></head><body>
<div class="scrim" onclick="document.body.classList.remove('open')"></div>
<aside class="drawer">
 <div class="brand"><i></i>Syntrating</div>
 <button class="btn pri" type="button" onclick="newChat()">+ <span data-i18n="newChat">Новый чат</span></button>
 <div>
  <div class="sec"><span data-i18n="savedChats">Сохранённые чаты</span><button type="button" onclick="clearChats()" data-i18n="clearAll">Очистить</button></div>
  <div id="cl" class="chat-list" style="margin-top:8px"></div>
 </div>
 <div class="panel">
  <div class="sec"><span data-i18n="settings">Настройки</span></div>
  <label class="field"><span data-i18n="lang">Язык ответа и интерфейса</span>
   <select id="langSel">
    <option value="ru">Русский</option>
    <option value="en">English</option>
    <option value="hy">Հայերեն</option>
    <option value="de">Deutsch</option>
    <option value="es">Español</option>
   </select>
  </label>
  <label class="field"><span data-i18n="mode">Режим работы</span>
   <select id="modeSel">
    <option value="auto" data-i18n="mAuto">Авто (быстро / совет / арт)</option>
    <option value="council" data-i18n="mCouncil">Всегда совет ИИ</option>
    <option value="fast" data-i18n="mFast">Только быстрый ответ</option>
   </select>
  </label>
  <label class="field"><span data-i18n="rounds">Раундов обсуждения</span>
   <select id="roundsSel">
    <option value="1">1</option>
    <option value="2">2</option>
    <option value="3">3</option>
   </select>
  </label>
 </div>
 <div><div class="sec"><span data-i18n="models">Подключённые модели</span></div><div id="ml" style="margin-top:8px"></div></div>
</aside>
<main>
 <header><button type="button" onclick="document.body.classList.add('open')" aria-label="Меню">☰</button><b id="hdrTitle">Syntrating</b><button type="button" onclick="newChat()" aria-label="Новый чат">＋</button></header>
 <div id="log"><div class="col" id="col"></div></div>
 <form id="f"><div class="cw"><textarea id="t" rows="1" placeholder="Опишите задачу…"></textarea><button id="b" type="submit" aria-label="Отправить">↑</button></div></form>
</main>
<script>
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
const I18N={
 ru:{newChat:'Новый чат',savedChats:'Сохранённые чаты',clearAll:'Очистить',settings:'Настройки',lang:'Язык ответа и интерфейса',mode:'Режим работы',mAuto:'Авто (быстро / совет / арт)',mCouncil:'Всегда совет ИИ',mFast:'Только быстрый ответ',rounds:'Раундов обсуждения',models:'Подключённые модели',ph:'Опишите задачу…',emptyH:'Задайте задачу',emptyP:'Модели обсудят её между собой, вы получите итог.',copy:'Копировать',copied:'Скопировано',stopped:'Генерация остановлена.'},
 en:{newChat:'New chat',savedChats:'Saved chats',clearAll:'Clear',settings:'Settings',lang:'Language',mode:'Mode',mAuto:'Auto (fast / council / art)',mCouncil:'Always AI council',mFast:'Fast reply only',rounds:'Discussion rounds',models:'Connected models',ph:'Describe your task…',emptyH:'Start a task',emptyP:'Models discuss it in a private room and give you the best result.',copy:'Copy',copied:'Copied',stopped:'Generation stopped.'},
 hy:{newChat:'Նոր զրույց',savedChats:'Պահպանված զրույցներ',clearAll:'Մաքրել',settings:'Կարգավորումներ',lang:'Լեզու',mode:'Աշխատանքի ռեժիմ',mAuto:'Ավտո (արագ / խորհուրդ / նկար)',mCouncil:'Միշտ AI խորհուրդ',mFast:'Միայն արագ պատասխան',rounds:'Քննարկման փուլեր',models:'Միացված մոդելներ',ph:'Նկարագրեք առաջադրանքը…',emptyH:'Տվեք առաջադրանք',emptyP:'Մոդելները կքննարկեն և կտան պատրաստի արդյունքը։',copy:'Պատճենել',copied:'Պատճենվեց',stopped:'Գեներացումը կանգնեցվեց։'},
 de:{newChat:'Neuer Chat',savedChats:'Gespeicherte Chats',clearAll:'Leeren',settings:'Einstellungen',lang:'Sprache',mode:'Modus',mAuto:'Auto (schnell / Rat / Bild)',mCouncil:'Immer KI-Rat',mFast:'Nur schnelle Antwort',rounds:'Diskussionsrunden',models:'Verbundene Modelle',ph:'Aufgabe beschreiben…',emptyH:'Aufgabe stellen',emptyP:'Modelle beraten sich und liefern das beste Ergebnis.',copy:'Kopieren',copied:'Kopiert',stopped:'Generierung gestoppt.'},
 es:{newChat:'Nuevo chat',savedChats:'Chats guardados',clearAll:'Borrar',settings:'Ajustes',lang:'Idioma',mode:'Modo',mAuto:'Auto (rápido / consejo / arte)',mCouncil:'Siempre consejo IA',mFast:'Solo respuesta rápida',rounds:'Rondas de debate',models:'Modelos conectados',ph:'Describe la tarea…',emptyH:'Haz una pregunta',emptyP:'Los modelos debaten y te entregan la mejor respuesta.',copy:'Copiar',copied:'Copiado',stopped:'Generación detenida.'}
};
function md(s){s=esc(s);const k=[];
 s=s.replace(/```[\w-]*\n?([\s\S]*?)```/g,(_,c)=>{k.push(c);return "\u0000"+(k.length-1)+"\u0000"});
 s=s.replace(/`([^`\n]+)`/g,'<code>$1</code>').replace(/\*\*([^*\n]+)\*\*/g,'<b>$1</b>');
 s=s.replace(/^#{1,3} (.+)\n?/gm,'<h4>$1</h4>').replace(/^[-*] (.+)\n?/gm,'<li>$1</li>');
 s=s.replace(/(<li>[^\n]*?<\/li>)+/g,m=>'<ul>'+m+'</ul>');
 return s.replace(/\u0000(\d+)\u0000/g,(_,i)=>'<pre><code>'+k[i]+'</code></pre>')}

let models=[],busy=false,activeJob=null,pass=localStorage.pass||'';
let cfg=Object.assign({lang:'ru',mode:'auto',rd:1},JSON.parse(localStorage.cfg||'{}'));
function makeSession(title){return {id:Date.now().toString(36)+Math.random().toString(36).slice(2,6),title:title||'Новый чат',messages:[]}}
let sessions=JSON.parse(localStorage.sessions||'null');
if(!Array.isArray(sessions)||!sessions.length){
 const legacy=JSON.parse(localStorage.chat||'[]');
 const s=makeSession(legacy.find(x=>x.role==='user')?.text?.slice(0,36)||'Новый чат');
 s.messages=legacy;
 sessions=[s];
}
let curId=localStorage.curSession||sessions[0].id;
if(!sessions.some(s=>s.id===curId))curId=sessions[0].id;
const curSession=()=>sessions.find(s=>s.id===curId)||sessions[0];
let chat=curSession().messages;

const tStr=k=>(I18N[cfg.lang]||I18N.ru)[k]||I18N.ru[k]||'';
function save(){
 const s=curSession();
 if(s){s.messages=chat.slice(-40);const firstUser=chat.find(x=>x.role==='user');if(firstUser)s.title=firstUser.text.trim().slice(0,38)||s.title}
 localStorage.sessions=JSON.stringify(sessions.slice(-25));
 localStorage.curSession=curId;
 localStorage.cfg=JSON.stringify(cfg);
}
function applyLang(){
 document.documentElement.lang=cfg.lang||'ru';
 document.querySelectorAll('[data-i18n]').forEach(el=>{el.textContent=tStr(el.dataset.i18n)});
 $('#t').placeholder=tStr('ph');
 syncSendBtn();
 renderChats();
 render();
}
function syncSendBtn(){
 const b=$('#b');
 if(busy){b.classList.add('stop');b.innerHTML='■';b.setAttribute('aria-label','Остановить');b.disabled=false}
 else{b.classList.remove('stop');b.innerHTML='↑';b.setAttribute('aria-label','Отправить');b.disabled=false}
}
const col=n=>'hsl('+((Math.max(0,models.findIndex(m=>m.name==n))*47)%360)+',62%,52%)';
async function api(p,body,retry=1){
 const r=await fetch(p,{method:body?'POST':'GET',headers:{'X-Pass':pass},body:body?JSON.stringify(body):undefined});
 if(r.status===401&&retry){const x=prompt('Пароль доступа (он напечатан в консоли сервера)');if(x===null)throw 0;pass=x;localStorage.pass=x;return api(p,body,0)}
 return r.json()}
function drawer(){
 const ok=models.filter(m=>m.key);
 $('#ml').innerHTML=(ok.length?'':'<p style="color:var(--er);font-size:13.5px;margin:0 0 8px">Нет подключённых моделей. Добавьте API-ключи в Render → Environment.</p>')
 +models.map(m=>`<div class="mrow ${m.key?'on':'off'}"><span class="dot" style="background:${col(m.name)}"></span><span class="nm">${esc(m.name)}${m.key?'':'<br><small>нет API-ключа</small>'}</span></div>`).join('')}
function renderChats(){
 $('#cl').innerHTML=sessions.map(s=>`<div class="citem ${s.id===curId?'on':''}" data-sid="${s.id}"><span class="ctitle">${esc(s.title)}</span><button type="button" class="cdel" data-del="${s.id}" title="Удалить">×</button></div>`).join('');
 const active=curSession();
 $('#hdrTitle').textContent=active?active.title:'Syntrating';
}
function newChat(){
 if(busy)stopGen();
 const s=makeSession(tStr('newChat'));
 sessions.unshift(s);curId=s.id;chat=s.messages;
 save();document.body.classList.remove('open');renderChats();render(1);
}
function switchChat(id){
 if(busy)stopGen();
 const s=sessions.find(x=>x.id===id);if(!s)return;
 curId=s.id;chat=s.messages;
 save();document.body.classList.remove('open');renderChats();render(1);
}
function deleteChat(id){
 sessions=sessions.filter(x=>x.id!==id);
 if(!sessions.length){const s=makeSession(tStr('newChat'));sessions=[s];curId=s.id}
 else if(curId===id){curId=sessions[0].id}
 chat=curSession().messages;save();renderChats();render(1);
}
function clearChats(){
 if(busy)stopGen();
 const s=makeSession(tStr('newChat'));
 sessions=[s];curId=s.id;chat=s.messages;
 save();renderChats();render(1);
}
async function stopGen(){
 const jid=activeJob;activeJob=null;busy=false;syncSendBtn();
 if(jid){try{await api('/api/stop',{id:jid})}catch(e){}}
 const last=chat[chat.length-1];
 if(last&&last.role==='assistant'&&!last.done){last.done=true;last.open=false;if(!last.text)last.text=tStr('stopped');save();render()}
}
function render(keep){
 const L=$('#log'),near=L.scrollHeight-L.scrollTop-L.clientHeight<140;
 let h='';
 if(!chat.length)h=`<div class="empty"><h2>${esc(tStr('emptyH'))}</h2><p>${esc(tStr('emptyP'))}</p>
 ${['Придумай план запуска мобильного приложения за 30 дней','Когда родился Криштиану Роналду?','Нарисуй кота-астронавта в стиле акварели'].map(x=>`<button type="button" class="ex" data-ex="${esc(x)}">${esc(x)}</button>`).join('')}</div>`;
 chat.forEach((m,i)=>{
  if(m.role=='user'){h+=`<div class="u">${esc(m.text)}</div>`;return}
  const ev=m.room||[],who=[...new Set(ev.filter(e=>e.who!='Комната').map(e=>e.who))],names=m.names||[];
  const bad=n=>ev.some(e=>e.who==n&&e.text.startsWith('[ошибка'));
  const st=[...ev].reverse().find(e=>e.who=='Комната');
  if(ev.length){
  h+=`<div class="room"><button class="rh" type="button" data-r="${i}">${m.done?'<span style="font-size:18px">💬</span>':'<span class="spin"></span>'}
  <span class="t">${m.done?'Обсуждение':'Модели обсуждают…'}<small>${st?esc(st.text):'запуск'} · сообщений: ${ev.filter(e=>e.who!='Комната').length}</small>
  <div class="chips">${names.map(n=>`<span class="${bad(n)?'x':who.includes(n)?'y':''}" title="${esc(n)}" style="background:${col(n)}"></span>`).join('')}</div></span><span>${m.open?'▴':'▾'}</span></button>`;
  if(m.open)h+=ev.map((e,j)=>e.who=='Комната'?`<div class="ev st">${esc(e.text)}</div>`:
   `<div class="ev ${m.exp&&m.exp[j]?'x':''}" data-e="${i}:${j}"><div class="w"><span class="dot" style="background:${col(e.who)}"></span>${esc(e.who)}</div><div class="b">${esc(e.text)}</div></div>`).join('');
  h+='</div>'}
  else if(!m.done)h+=`<div class="room"><div class="rh"><span class="spin"></span><span class="t">${m.mode=='image'?'Рисую…':'Думаю…'}</span></div></div>`;
  if(m.images&&m.images.length)h+=`<div class="grid">${m.images.map(x=>x.url?`<figure><a href="${x.url.replace(/"/g,'%22')}" target="_blank"><img src="${x.url.replace(/"/g,'%22')}" loading="lazy"></a><figcaption>${esc(x.who)}</figcaption></figure>`:`<figure><figcaption>${esc(x.who)}: не получилось</figcaption></figure>`).join('')}</div>`;
  if(m.done&&m.text)h+=`<div class="a">${md(m.text)}</div><div class="tools"><button type="button" data-c="${i}">${esc(tStr('copy'))}</button></div>`;
 });
 $('#col').innerHTML=h;if(near||keep)L.scrollTop=1e9}
$('#cl').onclick=e=>{
 const del=e.target.closest('[data-del]');if(del){e.stopPropagation();deleteChat(del.dataset.del);return}
 const item=e.target.closest('[data-sid]');if(item)switchChat(item.dataset.sid);
};
$('#col').onclick=e=>{const t=e.target;let b;
 if(b=t.closest('[data-ex]')){$('#t').value=b.dataset.ex;$('#t').focus();return}
 if(b=t.closest('[data-r]')){const m=chat[b.dataset.r];m.open=!m.open;render();return}
 if(b=t.closest('[data-e]')){const[i,j]=b.dataset.e.split(':');const m=chat[i];m.exp=m.exp||{};m.exp[j]=!m.exp[j];render();return}
 if(b=t.closest('[data-c]')){navigator.clipboard&&navigator.clipboard.writeText(chat[b.dataset.c].text);b.textContent=tStr('copied');setTimeout(()=>b.textContent=tStr('copy'),1500)}};
const T=$('#t');T.oninput=()=>{T.style.height='auto';T.style.height=Math.min(T.scrollHeight,window.innerHeight*.4)+'px'};
T.onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&matchMedia('(min-width:821px)').matches){e.preventDefault();$('#f').requestSubmit()}};
$('#b').onclick=e=>{if(busy){e.preventDefault();stopGen()}};
$('#langSel').value=cfg.lang||'ru';
$('#modeSel').value=cfg.mode||'auto';
$('#roundsSel').value=String(cfg.rd||1);
$('#langSel').onchange=e=>{cfg.lang=e.target.value;save();applyLang()};
$('#modeSel').onchange=e=>{cfg.mode=e.target.value;save()};
$('#roundsSel').onchange=e=>{cfg.rd=Number(e.target.value)||1;save()};

const nk=q=>q.toLowerCase().replace(/[^\p{L}\p{N}]+/gu,' ').trim();
const memo=()=>{try{return JSON.parse(localStorage.memo||'{}')}catch(x){return{}}};
function remember(q,a){const m=memo();m[nk(q)]=a;const k=Object.keys(m);if(k.length>60)delete m[k[0]];try{localStorage.memo=JSON.stringify(m)}catch(x){}}
const NOTE='\n\n(ответ из памяти, без интернета)';
function offline(task){T.value='';T.style.height='auto';const a=memo()[nk(task)];
 chat.push({role:'user',text:task},{role:'assistant',room:[],names:[],done:true,text:a?a+NOTE:'Нет интернета, и этого вопроса нет в памяти. Задайте его один раз при интернете, и потом он будет отвечать без сети.'});save();renderChats();render(1)}
$('#f').onsubmit=async e=>{e.preventDefault();if(busy)return;const task=T.value.trim();if(!task)return;
 if(!navigator.onLine){offline(task);return}
 busy=true;syncSendBtn();T.value='';T.style.height='auto';
 const hist=chat.filter(m=>m.role=='user'||m.done).map(m=>({role:m.role,text:m.text||''})).filter(m=>m.text);
 chat.push({role:'user',text:task});const m={role:'assistant',room:[],names:[],open:true,done:false,text:'',mode:cfg.mode||'auto'};chat.push(m);renderChats();render(1);
 try{const {id}=await api('/api/ask',{task,history:hist,mode:cfg.mode||'auto',rounds:cfg.rd||1,lang:cfg.lang||'ru'});
  activeJob=id;let n=0;
  while(busy&&activeJob===id){await new Promise(r=>setTimeout(r,1500));if(!busy||activeJob!==id)break;
   const d=await api('/api/job?id='+id+'&since='+n);
   if(!busy||activeJob!==id)break;
   m.room.push(...d.events);n+=d.events.length;if(d.names&&d.names.length)m.names=d.names;
   if(d.done){m.text=d.final||'';m.images=d.images||[];m.done=true;m.open=false;if(m.text&&!/^(Ошибка|Не подключено|\[ошибка)/.test(m.text))remember(task,m.text);activeJob=null;busy=false;syncSendBtn()}
   render();if(d.done)break}
 }catch(x){if(busy){const a=memo()[nk(task)];m.text=a?a+NOTE:'Не удалось связаться с сервером.';m.done=true;activeJob=null;busy=false;syncSendBtn()}}
 save();renderChats();render(1)};
api('/api/models').then(ms=>{models=ms;
 chat.forEach(m=>{if(m.role=='assistant'&&!m.done){m.done=true;m.text=m.text||'(прервано)'}});drawer();renderChats();render(1)}).catch(()=>{renderChats();render(1)});
applyLang();
if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js').catch(()=>{});
</script></body></html>
"""

if __name__ == "__main__":
    import socket, sys, random
    load()
    phone = "--phone" in sys.argv
    port = int(os.environ.get("PORT", "8000"))
    if os.environ.get("PORT"):  # режим хостинга (Render и т.п.)
        if not os.environ.get("ACCESS_PASSWORD"):
            sys.exit("Задайте переменную ACCESS_PASSWORD (пароль для входа), иначе сервис открыт всем.")
        print("Сервер запущен на порту %d" % port)
        ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
    print("На компьютере: http://localhost:%d   |  модели и id: models.json" % port)
    if phone:
        os.environ.setdefault("ACCESS_PASSWORD", str(random.randint(100000, 999999)))
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80)); ip = s.getsockname()[0]
        except Exception:
            ip = "IP-вашего-компьютера"
        print("С телефона (тот же Wi-Fi): http://%s:%d   пароль: %s" % (ip, port, os.environ["ACCESS_PASSWORD"]))
    ThreadingHTTPServer(("0.0.0.0" if phone else "127.0.0.1", port), H).serve_forever()
