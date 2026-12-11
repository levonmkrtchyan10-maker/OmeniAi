#!/usr/bin/env python3
"""Syntrating: чат, где несколько ИИ обсуждают задачу в закрытой комнате,
а в основной чат приходит только итоговый ответ.
Запуск: python app.py  ->  http://localhost:8000   (нужен только Python 3.9+)
"""
import hmac, html, json, os, re, threading, time, uuid, urllib.error, urllib.request, urllib.parse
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


def fetch_text(url, timeout=12):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def google_search(query, max_results=6):
    """Ищет актуальную информацию через Google Custom Search API (если заданы ключи)
    либо через открытый поиск веб-страниц с очисткой сниппетов.
    """
    q = (query or "").strip()
    if not q:
        return []
    api_key = os.environ.get("GOOGLE_SEARCH_API_KEY", "").strip()
    cx = os.environ.get("GOOGLE_SEARCH_CX", "").strip()
    results = []

    if api_key and cx:
        try:
            url = (
                "https://www.googleapis.com/customsearch/v1?key=%s&cx=%s&q=%s&num=%d"
                % (urllib.parse.quote(api_key), urllib.parse.quote(cx), urllib.parse.quote(q), min(10, max_results))
            )
            raw = fetch_text(url, timeout=12)
            data = json.loads(raw)
            for item in data.get("items", [])[:max_results]:
                results.append({
                    "title": item.get("title", ""),
                    "url": item.get("link", ""),
                    "snippet": item.get("snippet", ""),
                })
            if results:
                return results
        except Exception:
            pass

    try:
        g_url = "https://www.google.com/search?q=%s&hl=ru&num=%d" % (urllib.parse.quote(q), max_results + 2)
        page = fetch_text(g_url, timeout=12)
        for m in re.finditer(r'<a[^>]+href="/url\?q=([^&"]+)[^"]*"[^>]*>(.*?)</a>', page, re.S):
            link = urllib.parse.unquote(m.group(1))
            if not link.startswith("http") or "google.com" in link:
                continue
            title = html.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
            tail = page[m.end():m.end() + 900]
            snip_m = re.search(r'class="[^"]*(?:VwiC3b|s3v9rd|BNeawe)[^"]*"[^>]*>(.*?)</div>', tail, re.S)
            snippet = html.unescape(re.sub(r"<[^>]+>", " ", snip_m.group(1) if snip_m else "")).strip()
            snippet = re.sub(r"\s+", " ", snippet)
            if title and len(title) > 2:
                results.append({"title": title[:140], "url": link[:300], "snippet": snippet[:320]})
            if len(results) >= max_results:
                break
    except Exception:
        pass

    if not results:
        try:
            ddg_url = "https://html.duckduckgo.com/html/?q=%s" % urllib.parse.quote(q)
            page = fetch_text(ddg_url, timeout=12)
            for block in re.finditer(
                r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>.*?<a[^>]+class="result__snippet"[^>]*>(.*?)</a>',
                page,
                re.S,
            ):
                link = urllib.parse.unquote(block.group(1))
                if "uddg=" in link:
                    parsed = urllib.parse.parse_qs(urllib.parse.urlparse(link).query)
                    if "uddg" in parsed:
                        link = parsed["uddg"][0]
                title = html.unescape(re.sub(r"<[^>]+>", "", block.group(2))).strip()
                snippet = html.unescape(re.sub(r"<[^>]+>", " ", block.group(3))).strip()
                snippet = re.sub(r"\s+", " ", snippet)
                if title:
                    results.append({"title": title[:140], "url": link[:300], "snippet": snippet[:320]})
                if len(results) >= max_results:
                    break
        except Exception:
            pass

    return results


def format_search_context(results):
    if not results:
        return ""
    lines = ["Результаты поиска Google (используй эти данные для точного и актуального ответа):"]
    for idx, r in enumerate(results, 1):
        lines.append(f"{idx}. {r.get('title') or 'Источник'} ({r.get('url') or ''})\n   {r.get('snippet') or ''}")
    return "\n\n" + "\n".join(lines)


def ask(m, system, prompt):
    p, key = m["provider"], os.environ.get(KEYS.get(m["provider"], ""), "")
    if p == "anthropic":
        d = post("https://api.anthropic.com/v1/messages",
                 {"x-api-key": key, "anthropic-version": "2023-06-01"},
                 {"model": m["id"], "max_tokens": 3000, "system": system,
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
ADMIN_LOCK = threading.Lock()
REPORTS = []
ERRORS = []
STATS = {"asks": 0, "errors": 0}


def log_error(source, detail, task="", model=""):
    with ADMIN_LOCK:
        STATS["errors"] += 1
        ERRORS.append({
            "id": uuid.uuid4().hex[:8],
            "ts": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()),
            "source": str(source)[:80],
            "model": str(model)[:80],
            "task": str(task or "")[:240],
            "detail": str(detail or "")[:400],
        })
        if len(ERRORS) > 150:
            del ERRORS[:-150]


def add_report(payload, ip=""):
    with ADMIN_LOCK:
        item = {
            "id": uuid.uuid4().hex[:8],
            "ts": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()),
            "reason": str(payload.get("reason") or "other")[:60],
            "comment": str(payload.get("comment") or "").strip()[:500],
            "prompt": str(payload.get("prompt") or "").strip()[:500],
            "reply": str(payload.get("reply") or "").strip()[:800],
            "lang": str(payload.get("lang") or "ru")[:10],
            "mode": str(payload.get("mode") or "auto")[:20],
            "ip": str(ip or "")[:45],
        }
        REPORTS.append(item)
        if len(REPORTS) > 150:
            del REPORTS[:-150]
        return item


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


def safe(m, system, prompt, job=None, task=""):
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
            err_msg = str(e)[:200]
            log_error("model", err_msg, task=task, model=c["name"])
            if c is m:
                return "[ошибка: %s]" % err_msg, None
            DEAD[c["name"]] = time.time()
    log_error("quota", "у всех моделей закончились лимиты", task=task, model=m["name"])
    return "[ошибка: у всех моделей закончились лимиты]", None


def format_attachments(attachments):
    if not attachments:
        return ""
    parts = []
    for a in attachments[:8]:
        name = str(a.get("name") or "file")
        kind = str(a.get("kind") or "file")
        size = int(a.get("size") or 0)
        text = str(a.get("text") or "").strip()
        if text:
            parts.append(f"[{kind}: {name}, {size} B]\n{text[:4000]}")
        else:
            parts.append(f"[{kind}: {name}, {size} B]")
    return "\n\nПрикреплённые материалы:\n" + "\n---\n".join(parts)


def mkbase(history, task, attachments=None, search_ctx=""):
    ctx = "\n".join("%s: %s" % (h["role"], h["text"]) for h in history[-6:])
    att = format_attachments(attachments)
    return "Контекст диалога:\n%s\n\nЗадача пользователя: %s%s%s" % (ctx or "(нет)", task, att, search_ctx or "")


LANG_NAMES = {
    "ru": "русском",
    "en": "английском",
    "hy": "армянском",
    "de": "немецком",
    "es": "испанском",
}


def lang_label(lang):
    return LANG_NAMES.get(lang or "ru", "русском")


def make_images(job, task, names, lang="ru", attachments=None):
    models = [m for m in load() if m["name"] in names and has_key(m) and m.get("kind") == "image"]
    if not models:
        job["final"] = "Генератор картинок не подключён."
        job["done"] = True
        return
    texts = [x for x in load() if has_key(x) and x.get("kind", "text") == "text"]
    enh = next((x for x in texts if x["name"] == "Claude Haiku 5.5"), None) or (texts[0] if texts else None)
    prompt = task + format_attachments(attachments)
    if enh and not cancelled(job):
        t = safe(enh, "Преврати запрос в один подробный промпт для генератора изображений на английском "
                      "(сюжет, стиль, свет, композиция). Верни только промпт.", prompt, job, task=task)[0]
        if t and not t.startswith("[ошибка") and not t.startswith("[остановлено"):
            prompt = t
    if cancelled(job):
        job["final"] = ""
        job["done"] = True
        return
    with ThreadPoolExecutor(min(8, len(models) or 1)) as ex:
        res = list(ex.map(lambda m: (m, safe(m, "", prompt, job, task=task)[0]), models))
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


def run(job, task, history, names, editor, rounds, mode="auto", fast=None, lang="ru", attachments=None):
    try:
        if cancelled(job):
            job["done"] = True
            return
        allm = load()
        keyed = [m for m in allm if has_key(m) and m.get("kind", "text") == "text"]
        imgs = [m["name"] for m in allm if has_key(m) and m.get("kind") == "image"]
        fm = next((m for m in keyed if m["name"] == fast), None) or pick(keyed, FAST_PREF)
        if mode == "auto" and fm:
            v = safe(fm, CLASSIFY, task + format_attachments(attachments), job, task=task)[0].upper()
            if cancelled(job):
                job["done"] = True
                return
            mode = "image" if "IMAGE" in v else "council" if "COMPLEX" in v else "fast"
        if mode == "image":
            return make_images(job, task, names or imgs[:3], lang, attachments)
        if not keyed:
            job["final"] = "Не подключено ни одной модели. Добавьте API-ключи в настройках сервера (Render → Environment)."
            job["done"] = True
            return

        search_results = google_search(task, max_results=6)
        search_ctx = format_search_context(search_results)
        lname = lang_label(lang)
        base_prompt = mkbase(history, task, attachments, search_ctx=search_ctx)

        if mode == "fast" and fm:
            sys_fast = (
                f"Отвечай подробно, живо и структурированно на {lname} языке, а не одним сухим предложением. "
                "Если в контексте есть результаты поиска Google, опирайся на них как на актуальные данные и не ссылайся на устаревшее отсечение знаний."
            )
            out = safe(fm, sys_fast, base_prompt, job, task=task)[0]
            job["final"] = "" if cancelled(job) else out
            job["done"] = True
            return
        part = names or [m["name"] for m in keyed[:COUNCIL_MAX]]
        council(job, task, history, part, editor or pick(keyed, EDITOR_PREF)["name"], rounds, lang, attachments, search_ctx=search_ctx)
    except Exception as e:
        err_msg = str(e)[:200]
        log_error("run", err_msg, task=task)
        job["final"] = "Ошибка: %s" % err_msg
        job["done"] = True


def council(job, task, history, names, editor, rounds, lang="ru", attachments=None, search_ctx=""):
    ev = job["events"]
    models = [m for m in load() if m["name"] in names and has_key(m)]
    job["names"] = [m["name"] for m in models]
    base = mkbase(history, task, attachments, search_ctx=search_ctx)
    lname = lang_label(lang)
    sys1 = (
        f"Ты участник совета ИИ. Дай развёрнутый, точный и содержательный ответ на {lname} языке с деталями, "
        "пояснениями и выводами — не ограничивайся одним предложением. Используй результаты поиска, если они приведены."
    )
    answers = {}
    ev.append({"who": "Комната", "text": "Раунд 1: каждая модель отвечает самостоятельно"})
    with ThreadPoolExecutor(min(8, len(models) or 1)) as ex:
        res = list(ex.map(lambda m: (m, safe(m, sys1, base, job, task=task)), models))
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
        sys2 = (
            f"Ты участник совета ИИ. Ниже ответы коллег. Найди в них ошибки, возьми лучшее "
            f"и напиши развёрнутый, улучшенный ответ на {lname} языке. Сначала одна строка 'Критика:' затем 'Ответ:'."
        )
        with ThreadPoolExecutor(min(8, len(alive))) as ex:
            res = list(ex.map(lambda m: (m, safe(m, sys2, base + "\n\nОтветы коллег:\n" + board, job, task=task)), alive))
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
        log_error("council", "нет ответов от моделей", task=task, model=editor or "")
        job["final"] = "Нет ответов: проверьте API-ключи и id моделей."
    else:
        ev.append({"who": "Комната", "text": "Редактор (%s) собирает итог" % ed["name"]})
        board = "\n\n".join("### %s\n%s" % (k, v) for k, v in answers.items())
        sys_ed = (
            f"Ты главный редактор совета ИИ. Собери из ответов и данных поиска один цельный, подробный и живой итог "
            f"на {lname} языке, без упоминания совета и моделей. Пиши развёрнуто, с фактами, структурой и практическими деталями."
        )
        job["final"] = safe(ed, sys_ed, base + "\n\nМатериалы:\n" + board, job, task=task)[0]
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
        return not pw or hmac.compare_digest(self.headers.get("X-Pass") or "", pw)

    def admin_authed(self):
        apw = os.environ.get("ADMIN_PASSWORD")
        if not apw:
            return False
        return hmac.compare_digest(self.headers.get("X-Admin-Pass") or "", apw)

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
        if u.path.startswith("/api/admin/"):
            if not self.admin_authed():
                return self.send({"error": "admin_auth"}, 401)
            if u.path == "/api/admin/state":
                now = time.time()
                ms = []
                for m in load():
                    rem = max(0, int(DEAD_FOR - (now - DEAD.get(m["name"], 0))))
                    ms.append({
                        "name": m["name"],
                        "provider": m.get("provider"),
                        "kind": m.get("kind", "text"),
                        "key": has_key(m),
                        "dead_sec": rem,
                    })
                with ADMIN_LOCK:
                    active_jobs = sum(1 for j in JOBS.values() if not j.get("done"))
                    return self.send({
                        "stats": {
                            "asks": STATS["asks"],
                            "errors": STATS["errors"],
                            "reports": len(REPORTS),
                            "active_jobs": active_jobs,
                            "dead_models": sum(1 for x in ms if x["dead_sec"] > 0),
                        },
                        "models": ms,
                        "reports": list(reversed(REPORTS[-60:])),
                        "errors": list(reversed(ERRORS[-60:])),
                    })
            self.send("not found", 404, "text/plain")
            return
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
        d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.startswith("/api/admin/"):
            if not self.admin_authed():
                return self.send({"error": "admin_auth"}, 401)
            if self.path == "/api/admin/reset-dead":
                DEAD.clear()
                return self.send({"ok": True})
            if self.path == "/api/admin/clear-reports":
                with ADMIN_LOCK:
                    REPORTS.clear()
                return self.send({"ok": True})
            if self.path == "/api/admin/clear-errors":
                with ADMIN_LOCK:
                    ERRORS.clear()
                return self.send({"ok": True})
            self.send("not found", 404, "text/plain")
            return
        if not self.authed():
            return self.send({"error": "auth"}, 401)
        if self.path == "/api/report":
            ip = self.headers.get("X-Forwarded-For") or (self.client_address[0] if self.client_address else "")
            item = add_report(d, ip=ip)
            return self.send({"ok": True, "id": item["id"]})
        if self.path == "/api/ask":
            with ADMIN_LOCK:
                STATS["asks"] += 1
            jid = uuid.uuid4().hex
            JOBS[jid] = job = {"events": [], "done": False, "stop": False}
            threading.Thread(target=run, args=(job, d["task"], d.get("history", []), d.get("models", []),
                                               d.get("editor"), int(d.get("rounds") or os.environ.get("ROUNDS", "1")),
                                               d.get("mode", "auto"), d.get("fast"), d.get("lang", "ru"),
                                               d.get("attachments", [])), daemon=True).start()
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


SW = r"""const C='syntrating-v7';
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
body{display:flex;height:100dvh;background:var(--bg);color:var(--tx);font:15.5px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif}
button,select,textarea{font:inherit;color:inherit}
button{cursor:pointer}
.ico{width:18px;height:18px;display:block;fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round;flex-shrink:0}
.ico-sm{width:15px;height:15px}
.drawer{width:300px;flex-shrink:0;background:var(--pn);border-right:1px solid var(--ln);display:flex;flex-direction:column;padding:16px;gap:14px;overflow-y:auto;padding-top:max(16px,env(safe-area-inset-top))}
.brand{display:flex;align-items:center;gap:10px;font-weight:700;font-size:18px;letter-spacing:-.01em}
.brand i{width:28px;height:28px;border-radius:9px;background:conic-gradient(from 200deg,#3b4cca,#18a0a0,#c14fd0,#3b4cca)}
.sec{font-size:12.5px;font-weight:600;text-transform:uppercase;letter-spacing:.04em;color:var(--mu);display:flex;justify-content:space-between;align-items:center}
.sec button{background:none;border:0;color:var(--ac);font-size:12.5px;text-transform:none;letter-spacing:0;padding:2px 4px}
.chat-list{display:flex;flex-direction:column;gap:5px;flex:1;min-height:120px;max-height:55vh;overflow-y:auto}
.citem{display:flex;align-items:center;gap:6px;padding:8px 10px;border:1px solid var(--ln);border-radius:11px;background:var(--pn2);font-size:13.5px}
.citem.on{border-color:var(--ac);background:var(--as);font-weight:600}
.citem .ctitle{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;cursor:pointer}
.citem .cdel{background:none;border:0;color:var(--mu);padding:2px 5px;border-radius:6px;font-size:14px}
.citem .cdel:hover{color:var(--er);background:#d1394a18}
.btn{padding:10px 12px;border:1px solid var(--ln);border-radius:11px;background:var(--pn2);font-weight:500;transition:.15s;display:inline-flex;align-items:center;justify-content:center;gap:8px}
.btn:hover{border-color:var(--ac)}
.btn.pri{background:var(--ac);border-color:var(--ac);color:#fff}
.btn.sm{padding:6px 10px;font-size:12.5px;border-radius:9px}
.drawer-foot{margin-top:auto;padding-top:8px;border-top:1px solid var(--ln);display:flex;flex-direction:column;gap:8px}
main{flex:1;display:flex;flex-direction:column;min-width:0}
header{display:none;align-items:center;gap:8px;padding:10px 12px;padding-top:max(10px,env(safe-area-inset-top));background:var(--pn);border-bottom:1px solid var(--ln)}
header b{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:16px}
header button{background:none;border:0;padding:5px 7px;border-radius:8px;display:inline-flex;align-items:center;justify-content:center}
#log{flex:1;overflow-y:auto;padding:22px 14px;-webkit-overflow-scrolling:touch}
.col{max-width:780px;margin:0 auto}
.u{background:var(--ac);color:#fff;padding:11px 15px;border-radius:18px 18px 5px 18px;margin:18px 0 12px auto;width:fit-content;max-width:86%;white-space:pre-wrap;overflow-wrap:anywhere;box-shadow:var(--sh)}
.att-list{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.att-chip{display:inline-flex;align-items:center;gap:6px;padding:5px 9px;border-radius:10px;background:var(--pn);border:1px solid var(--ln);font-size:12.5px;color:var(--tx)}
.u .att-chip{background:#ffffff24;border-color:#ffffff40;color:#fff}
.att-chip button{background:none;border:0;color:var(--mu);padding:0 2px;font-size:14px;line-height:1}
.att-chip button:hover{color:var(--er)}
.a{white-space:pre-wrap;overflow-wrap:anywhere;margin:12px 0 6px;background:var(--pn);border:1px solid var(--ln);border-radius:16px;padding:15px 17px;box-shadow:var(--sh)}
.a pre{white-space:pre;overflow-x:auto;background:var(--pn2);border:1px solid var(--ln);border-radius:10px;padding:10px;font-size:13.5px}
.a code{background:var(--as);padding:1px 5px;border-radius:5px;font-size:.9em}.a pre code{background:none;padding:0}
.a h4{margin:12px 0 4px;font-size:15.5px}.a ul{margin:4px 0;padding-left:22px}
.tools{display:flex;gap:14px;margin:4px 2px 10px}.tools button{background:none;border:0;color:var(--mu);font-size:12.5px;padding:2px 0;display:inline-flex;align-items:center;gap:4px}
.tools button:hover{color:var(--ac)}
.tools button.rep:hover{color:var(--er)}
.room{border:1px solid var(--ln);background:var(--pn);border-radius:14px;overflow:hidden;margin-bottom:8px;box-shadow:var(--sh)}
.rh{display:flex;align-items:center;gap:10px;width:100%;padding:11px 13px;background:none;border:0;text-align:left}
.rh .t{flex:1;font-size:14px;color:var(--mu)}
.spin{width:16px;height:16px;border:2px solid var(--ln);border-top-color:var(--ac);border-radius:50%;animation:s 1s linear infinite;flex-shrink:0}
@keyframes s{to{transform:rotate(360deg)}}
.empty{text-align:center;margin-top:10vh}.empty h2{margin:0 0 6px;font-size:22px}.empty p{color:var(--mu);margin:0 0 20px}
.ex{display:block;width:100%;max-width:440px;margin:8px auto;padding:12px 14px;border:1px solid var(--ln);background:var(--pn);border-radius:13px;text-align:left;box-shadow:var(--sh);transition:.15s}
.ex:hover{border-color:var(--ac)}
.composer{padding:10px 12px;padding-bottom:max(10px,env(safe-area-inset-bottom));background:var(--bg);border-top:1px solid var(--ln)}
.cw{max-width:780px;width:100%;margin:0 auto;display:flex;flex-direction:column;gap:8px}
.input-row{display:flex;gap:8px;align-items:flex-end;width:100%}
.sub-row{display:flex;gap:7px;align-items:center;justify-content:space-between}
.sub-left{display:flex;gap:7px;align-items:center}
.ibtn{width:38px;height:38px;border-radius:50%;border:1px solid var(--ln);background:var(--pn);color:var(--tx);display:flex;align-items:center;justify-content:center;flex-shrink:0;box-shadow:var(--sh);transition:.15s}
.ibtn:hover{border-color:var(--ac)}
.ibtn.on{background:var(--ok);border-color:var(--ok);color:#fff}
.ibtn.rec{background:var(--er);border-color:var(--er);color:#fff}
textarea{flex:1;width:100%;resize:none;max-height:40vh;padding:12px 16px;border:1px solid var(--ln);border-radius:18px;background:var(--pn);color:var(--tx);font:inherit;font-size:16px;outline:none;box-shadow:var(--sh)}
textarea:focus{border-color:var(--ac)}
#b{height:44px;min-width:44px;padding:0 16px;border-radius:16px;border:0;background:var(--ac);color:#fff;font-size:14px;font-weight:600;display:inline-flex;align-items:center;justify-content:center;gap:6px;flex-shrink:0;box-shadow:var(--sh);transition:.15s}
#b.stop{background:var(--er)}
#b:disabled{opacity:.45}
.live-strip{display:none;align-items:center;justify-content:space-between;gap:8px;padding:7px 12px;border-radius:12px;background:var(--as);border:1px solid var(--ac);font-size:13px}
.live-strip.on{display:flex}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(155px,1fr));gap:8px;margin:10px 0}.grid figure{margin:0;background:var(--pn);border:1px solid var(--ln);border-radius:12px;padding:6px}.grid img{width:100%;border-radius:8px;display:block;background:var(--pn2);min-height:90px}.grid figcaption{font-size:12px;color:var(--mu);margin-top:4px}.scrim{display:none}
.modal{display:none;position:fixed;inset:0;background:#0008;z-index:50;align-items:center;justify-content:center;padding:16px}
.modal.open{display:flex}
.modal-card{width:min(440px,100%);max-height:88dvh;overflow-y:auto;background:var(--pn);border:1px solid var(--ln);border-radius:16px;padding:18px;display:flex;flex-direction:column;gap:14px;box-shadow:var(--sh)}
.modal-card.wide{width:min(720px,100%)}
.modal-head{display:flex;align-items:center;justify-content:space-between;font-weight:700;font-size:17px}
.modal-head button{background:none;border:0;font-size:20px;color:var(--mu);padding:2px 6px}
.field{display:flex;flex-direction:column;gap:5px;font-size:13px;color:var(--mu)}
select,.mtxt{width:100%;padding:9px 10px;border:1px solid var(--ln);border-radius:10px;background:var(--pn2);color:var(--tx);font-size:14px;outline:none}
select:focus,.mtxt:focus{border-color:var(--ac)}
.mtxt{min-height:76px;resize:vertical}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(115px,1fr));gap:8px}
.stat{border:1px solid var(--ln);background:var(--pn2);border-radius:11px;padding:10px}
.stat b{display:block;font-size:19px}
.stat span{font-size:12px;color:var(--mu)}
.tabs{display:flex;gap:6px;flex-wrap:wrap}
.tab{padding:7px 11px;border-radius:9px;border:1px solid var(--ln);background:var(--pn2);font-size:13px}
.tab.on{background:var(--ac);border-color:var(--ac);color:#fff}
.adm-list{display:flex;flex-direction:column;gap:8px;max-height:46vh;overflow-y:auto}
.adm-item{border:1px solid var(--ln);background:var(--pn2);border-radius:11px;padding:10px 12px;font-size:13px;display:flex;flex-direction:column;gap:4px}
.adm-meta{display:flex;justify-content:space-between;gap:8px;color:var(--mu);font-size:12px}
.tag{display:inline-block;padding:2px 7px;border-radius:6px;font-size:11.5px;font-weight:600}
.tag.ok{background:#169c6822;color:var(--ok)}
.tag.err{background:#d1394a22;color:var(--er)}
.tag.off{background:#64708722;color:var(--mu)}
@media(max-width:820px){
 header{display:flex}
 .drawer{position:fixed;inset:0 auto 0 0;width:min(88vw,320px);transform:translateX(-102%);transition:transform .22s;z-index:30}
 body.open .drawer{transform:none}
 body.open .scrim{display:block;position:fixed;inset:0;background:#0007;z-index:20}
}
@media(prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}}
</style></head><body>
<div class="scrim" onclick="document.body.classList.remove('open')"></div>
<aside class="drawer">
 <div class="brand"><i></i>Syntrating</div>
 <button class="btn pri" type="button" onclick="newChat()">+ <span data-i18n="newChat">Новый чат</span></button>
 <div style="display:flex;flex-direction:column;flex:1">
  <div class="sec"><span data-i18n="savedChats">Сохранённые чаты</span><button type="button" onclick="clearChats()" data-i18n="clearAll">Очистить</button></div>
  <div id="cl" class="chat-list" style="margin-top:8px"></div>
 </div>
 <div class="drawer-foot">
  <button class="btn" type="button" onclick="openSettings()">
   <svg class="ico" viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>
   <span data-i18n="settings">Настройки</span>
  </button>
 </div>
</aside>
<main>
 <header>
  <button type="button" onclick="document.body.classList.add('open')" aria-label="Меню">
   <svg class="ico" viewBox="0 0 24 24"><line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="18" x2="21" y2="18"/></svg>
  </button>
  <b id="hdrTitle">Syntrating</b>
  <button type="button" onclick="newChat()" aria-label="Новый чат">
   <svg class="ico" viewBox="0 0 24 24"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
  </button>
 </header>
 <div id="log"><div class="col" id="col"></div></div>
 <form id="f" class="composer"><div class="cw">
  <div id="liveStrip" class="live-strip">
   <span id="liveStatus">Live чат активен</span>
   <button class="btn" type="button" style="padding:4px 10px;font-size:12.5px" onclick="toggleLive()" data-i18n="liveStop">Выйти</button>
  </div>
  <div id="attDraft" class="att-list" style="margin-top:0"></div>
  <input id="fileInp" type="file" multiple accept="image/*,video/*,audio/*,.txt,.md,.py,.js,.html,.css,.json,.csv,.xml,.yaml,.yml,.log,.ts,.tsx,.jsx,.c,.cpp,.h,.java,.go,.rs,.sh" style="display:none">
  <div class="input-row">
   <textarea id="t" rows="1" placeholder="Опишите задачу или вопрос для поиска…"></textarea>
  </div>
  <div class="sub-row">
   <div class="sub-left">
    <button id="attBtn" class="ibtn" type="button" title="Прикрепить файл, фото или видео" aria-label="Прикрепить">
     <svg class="ico" viewBox="0 0 24 24"><path d="M21.44 11.05l-8.49 8.49a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48"/></svg>
    </button>
    <button id="micBtn" class="ibtn" type="button" title="Голосовой ввод" aria-label="Голосовой ввод">
     <svg class="ico" viewBox="0 0 24 24"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 10v1a7 7 0 0 0 14 0v-1"/><line x1="12" y1="18" x2="12" y2="22"/><line x1="8" y1="22" x2="16" y2="22"/></svg>
    </button>
    <button id="liveBtn" class="ibtn" type="button" title="Live чат" aria-label="Live чат">
     <svg class="ico" viewBox="0 0 24 24"><line x1="5" y1="9" x2="5" y2="15"/><line x1="9" y1="5" x2="9" y2="19"/><line x1="13" y1="7" x2="13" y2="17"/><line x1="17" y1="4" x2="17" y2="20"/><line x1="21" y1="9" x2="21" y2="15"/></svg>
    </button>
   </div>
   <button id="b" type="submit" aria-label="Найти и отправить">
    <svg id="sendIco" class="ico" viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>
    <span id="sendTxt">Найти</span>
   </button>
  </div>
 </div></form>
</main>
<div id="settingsModal" class="modal" onclick="if(event.target===this)closeSettings()">
 <div class="modal-card">
  <div class="modal-head">
   <span data-i18n="settings">Настройки</span>
   <button type="button" onclick="closeSettings()" aria-label="Закрыть">×</button>
  </div>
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
  <button class="btn" type="button" onclick="openAdmin()">
   <svg class="ico" viewBox="0 0 24 24"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
   <span data-i18n="adminPanel">Админ-панель</span>
  </button>
  <button class="btn pri" type="button" onclick="closeSettings()" data-i18n="done">Готово</button>
 </div>
</div>
<div id="reportModal" class="modal" onclick="if(event.target===this)closeReport()">
 <div class="modal-card">
  <div class="modal-head">
   <span data-i18n="reportTitle">Жалоба на ответ</span>
   <button type="button" onclick="closeReport()" aria-label="Закрыть">×</button>
  </div>
  <label class="field"><span data-i18n="reportReason">Причина</span>
   <select id="repReason">
    <option value="wrong" data-i18n="rWrong">Неверный или неточный ответ</option>
    <option value="error" data-i18n="rError">Ошибка или обрыв генерации</option>
    <option value="lang" data-i18n="rLang">Не тот язык или формат</option>
    <option value="other" data-i18n="rOther">Другое</option>
   </select>
  </label>
  <label class="field"><span data-i18n="reportComment">Комментарий (необязательно)</span>
   <textarea id="repComment" class="mtxt" placeholder="Опишите, что пошло не так…"></textarea>
  </label>
  <button class="btn pri" type="button" onclick="submitReport()" data-i18n="sendReport">Отправить жалобу</button>
 </div>
</div>
<div id="adminModal" class="modal" onclick="if(event.target===this)closeAdmin()">
 <div class="modal-card wide">
  <div class="modal-head">
   <span>Админ-панель</span>
   <div style="display:flex;gap:6px;align-items:center">
    <button class="btn sm" type="button" onclick="refreshAdmin()">Обновить</button>
    <button class="btn sm" type="button" onclick="logoutAdmin()">Выйти</button>
    <button type="button" onclick="closeAdmin()" aria-label="Закрыть">×</button>
   </div>
  </div>
  <div id="admStats" class="stats"></div>
  <div class="tabs">
   <button class="tab on" data-atab="reports" type="button">Жалобы</button>
   <button class="tab" data-atab="errors" type="button">Ошибки</button>
   <button class="tab" data-atab="models" type="button">Модели и лимиты</button>
  </div>
  <div style="display:flex;gap:8px;flex-wrap:wrap">
   <button class="btn sm" type="button" onclick="adminAct('/api/admin/clear-reports')">Очистить жалобы</button>
   <button class="btn sm" type="button" onclick="adminAct('/api/admin/clear-errors')">Очистить ошибки</button>
   <button class="btn sm" type="button" onclick="adminAct('/api/admin/reset-dead')">Сбросить лимиты (DEAD)</button>
  </div>
  <div id="admBody" class="adm-list"></div>
 </div>
</div>
<script>
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
const ICONS={
 image:'<svg class="ico ico-sm" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="16" rx="3"/><circle cx="15" cy="9" r="1.5"/><path d="M3 16l5-5 4 4 3-2 6 5"/></svg>',
 video:'<svg class="ico ico-sm" viewBox="0 0 24 24"><rect x="2.5" y="5" width="14" height="14" rx="2.5"/><polygon points="16.5 9.5 21.5 7 21.5 17 16.5 14.5"/></svg>',
 audio:'<svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M9 18V6l11-2v12"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="17.5" cy="16" r="2.5"/></svg>',
 file:'<svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><polyline points="14 3 14 9 20 9"/></svg>'
};
const attIcon=kind=>ICONS[kind]||ICONS.file;
const I18N={
 ru:{newChat:'Новый чат',savedChats:'Сохранённые чаты',clearAll:'Очистить',settings:'Настройки',adminPanel:'Админ-панель',lang:'Язык ответа и интерфейса',mode:'Режим работы',mAuto:'Авто (быстро / совет / арт)',mCouncil:'Всегда совет ИИ',mFast:'Только быстрый ответ',rounds:'Раундов обсуждения',done:'Готово',ph:'Опишите задачу или вопрос для поиска…',searchBtn:'Найти',stopBtn:'Стоп',emptyH:'Задайте задачу',emptyP:'Совет ИИ проверит данные в поиске и даст развёрнутый ответ.',copy:'Копировать',copied:'Скопировано',report:'Пожаловаться',reported:'Жалоба отправлена',reportTitle:'Жалоба на ответ',reportReason:'Причина',rWrong:'Неверный или неточный ответ',rError:'Ошибка или обрыв генерации',rLang:'Не тот язык или формат',rOther:'Другое',reportComment:'Комментарий (необязательно)',sendReport:'Отправить жалобу',stopped:'Генерация остановлена.',thinking:'Ищу и анализирую…',drawing:'Рисую…',liveOn:'Live чат: говорите, ответ озвучится',liveStop:'Выйти',voiceErr:'Голосовой ввод не поддерживается в этом браузере.'},
 en:{newChat:'New chat',savedChats:'Saved chats',clearAll:'Clear',settings:'Settings',adminPanel:'Admin panel',lang:'Language',mode:'Mode',mAuto:'Auto (fast / council / art)',mCouncil:'Always AI council',mFast:'Fast reply only',rounds:'Discussion rounds',done:'Done',ph:'Describe your task or search query…',searchBtn:'Search',stopBtn:'Stop',emptyH:'Start a task',emptyP:'The council checks search results and gives a detailed answer.',copy:'Copy',copied:'Copied',report:'Report',reported:'Report sent',reportTitle:'Report response',reportReason:'Reason',rWrong:'Incorrect or inaccurate answer',rError:'Error or cut-off response',rLang:'Wrong language or format',rOther:'Other',reportComment:'Comment (optional)',sendReport:'Send report',stopped:'Generation stopped.',thinking:'Searching & thinking…',drawing:'Drawing…',liveOn:'Live chat: speak, replies are spoken aloud',liveStop:'Exit',voiceErr:'Voice input is not supported in this browser.'},
 hy:{newChat:'Նոր զրույց',savedChats:'Պահպանված զրույցներ',clearAll:'Մաքրել',settings:'Կարգավորումներ',adminPanel:'Ադմին վահանակ',lang:'Լեզու',mode:'Աշխատանքի ռեժիմ',mAuto:'Ավտո (արագ / խորհուրդ / նկար)',mCouncil:'Միշտ AI խորհուրդ',mFast:'Միայն արագ պատասխան',rounds:'Քննարկման փուլեր',done:'Պատրաստ է',ph:'Նկարագրեք առաջադրանքը կամ որոնման հարցը…',searchBtn:'Գտնել',stopBtn:'Կանգնեցնել',emptyH:'Տվեք առաջադրանք',emptyP:'Խորհուրդը կստուգի որոնման տվյալները և կտա մանրամասն պատասխան։',copy:'Պատճենել',copied:'Պատճենվեց',report:'Բողոքել',reported:'Բողոքն ուղարկվեց',reportTitle:'Բողոք պատասխանի վերաբերյալ',reportReason:'Պատճառ',rWrong:'Սխալ կամ ոչ ճշգրիտ պատասխան',rError:'Սխալ կամ ընդհատված պատասխան',rLang:'Այլ լեզու կամ ձևաչափ',rOther:'Այլ',reportComment:'Մեկնաբանություն (ըստ ցանկության)',sendReport:'Ուղարկել բողոքը',stopped:'Գեներացումը կանգնեցվեց։',thinking:'Որոնում և վերլուծություն…',drawing:'Նկարում եմ…',liveOn:'Live զրույց. խոսեք, պատասխանը կհնչեցվի',liveStop:'Դուրս գալ',voiceErr:'Ձայնային մուտքը չի աջակցվում այս բրաուզերում։'},
 de:{newChat:'Neuer Chat',savedChats:'Gespeicherte Chats',clearAll:'Leeren',settings:'Einstellungen',adminPanel:'Admin-Bereich',lang:'Sprache',mode:'Modus',mAuto:'Auto (schnell / Rat / Bild)',mCouncil:'Immer KI-Rat',mFast:'Nur schnelle Antwort',rounds:'Diskussionsrunden',done:'Fertig',ph:'Aufgabe oder Suchanfrage beschreiben…',searchBtn:'Suchen',stopBtn:'Stopp',emptyH:'Aufgabe stellen',emptyP:'Der Rat prüft Suchergebnisse und liefert eine ausführliche Antwort.',copy:'Kopieren',copied:'Kopiert',report:'Melden',reported:'Meldung gesendet',reportTitle:'Antwort melden',reportReason:'Grund',rWrong:'Falsche oder ungenaue Antwort',rError:'Fehler oder abgebrochene Antwort',rLang:'Falsche Sprache oder Format',rOther:'Sonstiges',reportComment:'Kommentar (optional)',sendReport:'Meldung senden',stopped:'Generierung gestoppt.',thinking:'Suche & denke…',drawing:'Zeichne…',liveOn:'Live-Chat: sprich, Antworten werden vorgelesen',liveStop:'Beenden',voiceErr:'Spracheingabe wird in diesem Browser nicht unterstützt.'},
 es:{newChat:'Nuevo chat',savedChats:'Chats guardados',clearAll:'Borrar',settings:'Ajustes',adminPanel:'Panel de admin',lang:'Idioma',mode:'Modo',mAuto:'Auto (rápido / consejo / arte)',mCouncil:'Siempre consejo IA',mFast:'Solo respuesta rápida',rounds:'Rondas de debate',done:'Listo',ph:'Describe la tarea o búsqueda…',searchBtn:'Buscar',stopBtn:'Detener',emptyH:'Haz una pregunta',emptyP:'El consejo revisa búsquedas y entrega una respuesta detallada.',copy:'Copiar',copied:'Copiado',report:'Reportar',reported:'Reporte enviado',reportTitle:'Reportar respuesta',reportReason:'Motivo',rWrong:'Respuesta incorrecta o imprecisa',rError:'Error o respuesta incompleta',rLang:'Idioma o formato incorrecto',rOther:'Otro',reportComment:'Comentario (opcional)',sendReport:'Enviar reporte',stopped:'Generación detenida.',thinking:'Buscando y pensando…',drawing:'Dibujando…',liveOn:'Chat en vivo: habla, se leerán las respuestas',liveStop:'Salir',voiceErr:'La entrada por voz no es compatible con este navegador.'}
};
const LANG_LOCALE={ru:'ru-RU',en:'en-US',hy:'hy-AM',de:'de-DE',es:'es-ES'};
function md(s){s=esc(s);const k=[];
 s=s.replace(/```[\w-]*\n?([\s\S]*?)```/g,(_,c)=>{k.push(c);return "\u0000"+(k.length-1)+"\u0000"});
 s=s.replace(/`([^`\n]+)`/g,'<code>$1</code>').replace(/\*\*([^*\n]+)\*\*/g,'<b>$1</b>');
 s=s.replace(/^#{1,3} (.+)\n?/gm,'<h4>$1</h4>').replace(/^[-*] (.+)\n?/gm,'<li>$1</li>');
 s=s.replace(/(<li>[^\n]*?<\/li>)+/g,m=>'<ul>'+m+'</ul>');
 return s.replace(/\u0000(\d+)\u0000/g,(_,i)=>'<pre><code>'+k[i]+'</code></pre>')}

let busy=false,activeJob=null,pass=localStorage.pass||'',adminPass=sessionStorage.adminPass||'',draftAtts=[],reportIdx=null,adminData=null,adminTab='reports';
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
 $('#repComment').placeholder=tStr('reportComment');
 if(liveMode)$('#liveStatus').textContent=tStr('liveOn');
 syncSendBtn();
 renderChats();
 render();
}
function syncSendBtn(){
 const b=$('#b'),txt=$('#sendTxt'),ico=$('#sendIco');
 if(busy){
  b.classList.add('stop');
  if(txt)txt.textContent=tStr('stopBtn');
  if(ico)ico.innerHTML='<rect x="6" y="6" width="12" height="12" rx="2"/>';
  b.disabled=false;
 }else{
  b.classList.remove('stop');
  if(txt)txt.textContent=tStr('searchBtn');
  if(ico)ico.innerHTML='<circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>';
  b.disabled=false;
 }
}
function openSettings(){document.body.classList.remove('open');$('#settingsModal').classList.add('open')}
function closeSettings(){$('#settingsModal').classList.remove('open')}
function openReport(i){reportIdx=i;$('#repReason').value='wrong';$('#repComment').value='';$('#reportModal').classList.add('open')}
function closeReport(){reportIdx=null;$('#reportModal').classList.remove('open')}
async function submitReport(){
 if(reportIdx===null)return;
 const ans=chat[reportIdx];
 let prevUser='';
 for(let k=reportIdx-1;k>=0;k--){if(chat[k].role==='user'){prevUser=chat[k].text||'';break}}
 try{
  await api('/api/report',{
   reason:$('#repReason').value,
   comment:$('#repComment').value.trim(),
   prompt:prevUser,
   reply:ans&&ans.text?ans.text:'',
   lang:cfg.lang||'ru',
   mode:cfg.mode||'auto'
  });
  ans.reported=true;save();closeReport();render();
 }catch(e){}
}
async function api(p,body,retry=1){
 const r=await fetch(p,{method:body?'POST':'GET',headers:{'X-Pass':pass},body:body?JSON.stringify(body):undefined});
 if(r.status===401&&retry){const x=prompt('Пароль доступа (он напечатан в консоли сервера)');if(x===null)throw 0;pass=x;localStorage.pass=x;return api(p,body,0)}
 return r.json()}
async function adminApi(p,body,askPass=true){
 const r=await fetch(p,{method:body?'POST':'GET',headers:{'X-Admin-Pass':adminPass},body:body?JSON.stringify(body):undefined});
 if(r.status===401){
  if(!askPass)return null;
  const x=prompt('Введите пароль администратора (ADMIN_PASSWORD)');
  if(!x)return null;
  adminPass=x;sessionStorage.adminPass=x;
  return adminApi(p,body,false);
 }
 return r.json();
}
async function openAdmin(){
 closeSettings();
 const d=await adminApi('/api/admin/state');
 if(!d||d.error)return;
 adminData=d;
 $('#adminModal').classList.add('open');
 renderAdmin();
}
function closeAdmin(){$('#adminModal').classList.remove('open')}
function logoutAdmin(){adminPass='';sessionStorage.removeItem('adminPass');adminData=null;closeAdmin()}
async function refreshAdmin(){const d=await adminApi('/api/admin/state',null,false);if(d&&!d.error){adminData=d;renderAdmin()}}
async function adminAct(p){const d=await adminApi(p,{},false);if(d&&d.ok)refreshAdmin()}
function renderAdmin(){
 if(!adminData)return;
 const st=adminData.stats||{};
 $('#admStats').innerHTML=`
  <div class="stat"><b>${st.asks??0}</b><span>Запросов</span></div>
  <div class="stat"><b>${st.reports??0}</b><span>Жалоб</span></div>
  <div class="stat"><b>${st.errors??0}</b><span>Ошибок</span></div>
  <div class="stat"><b>${st.dead_models??0}</b><span>В лимите (DEAD)</span></div>
  <div class="stat"><b>${st.active_jobs??0}</b><span>Активных задач</span></div>`;
 const box=$('#admBody');
 if(adminTab==='reports'){
  const list=adminData.reports||[];
  box.innerHTML=list.length?list.map(r=>`
   <div class="adm-item">
    <div class="adm-meta"><span><span class="tag err">${esc(r.reason)}</span> · ${esc(r.lang)}/${esc(r.mode)}</span><span>${esc(r.ts)}</span></div>
    ${r.comment?`<div><b>Комментарий:</b> ${esc(r.comment)}</div>`:''}
    ${r.prompt?`<div style="color:var(--mu)"><b>Запрос:</b> ${esc(r.prompt)}</div>`:''}
    ${r.reply?`<div style="color:var(--mu)"><b>Ответ:</b> ${esc(r.reply.slice(0,260))}</div>`:''}
   </div>`).join(''):'<div class="adm-item">Жалоб пока нет.</div>';
 }else if(adminTab==='errors'){
  const list=adminData.errors||[];
  box.innerHTML=list.length?list.map(e=>`
   <div class="adm-item">
    <div class="adm-meta"><span><span class="tag err">${esc(e.source)}</span> ${e.model?`<b>${esc(e.model)}</b>`:''}</span><span>${esc(e.ts)}</span></div>
    <div>${esc(e.detail)}</div>
    ${e.task?`<div style="color:var(--mu)"><b>Задача:</b> ${esc(e.task)}</div>`:''}
   </div>`).join(''):'<div class="adm-item">Ошибок пока нет.</div>';
 }else{
  const list=adminData.models||[];
  box.innerHTML=list.map(m=>`
   <div class="adm-item">
    <div class="adm-meta">
     <span><b>${esc(m.name)}</b> <span class="tag off">${esc(m.provider)}</span></span>
     <span>${m.key?'<span class="tag ok">KEY</span>':'<span class="tag off">NO KEY</span>'} ${m.dead_sec>0?`<span class="tag err">DEAD ${m.dead_sec}s</span>`:''}</span>
    </div>
   </div>`).join('');
 }
}
document.querySelectorAll('[data-atab]').forEach(btn=>{
 btn.onclick=()=>{
  document.querySelectorAll('[data-atab]').forEach(x=>x.classList.remove('on'));
  btn.classList.add('on');adminTab=btn.dataset.atab;renderAdmin();
 };
});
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
 if(window.speechSynthesis)window.speechSynthesis.cancel();
 if(jid){try{await api('/api/stop',{id:jid})}catch(e){}}
 const last=chat[chat.length-1];
 if(last&&last.role==='assistant'&&!last.done){last.done=true;last.open=false;if(!last.text)last.text=tStr('stopped');save();render()}
}
function renderAttDraft(){
 $('#attDraft').innerHTML=draftAtts.map((a,idx)=>`<span class="att-chip">${attIcon(a.kind)} ${esc(a.name)}<button type="button" data-rmatt="${idx}" aria-label="Удалить">×</button></span>`).join('');
}
$('#attDraft').onclick=e=>{const b=e.target.closest('[data-rmatt]');if(!b)return;draftAtts.splice(Number(b.dataset.rmatt),1);renderAttDraft()};
$('#attBtn').onclick=()=>$('#fileInp').click();
$('#fileInp').onchange=async e=>{
 const files=[...(e.target.files||[])];
 for(const f of files){
  const mime=f.type||'';
  const kind=mime.startsWith('image/')?'image':mime.startsWith('video/')?'video':mime.startsWith('audio/')?'audio':'file';
  let text='';
  const isTextLike=kind==='file'||/\.(txt|md|py|js|html|css|json|csv|xml|yaml|yml|log|ts|tsx|jsx|c|cpp|h|java|go|rs|sh)$/i.test(f.name);
  if(isTextLike&&f.size<=300000){
   try{text=await f.text()}catch(err){}
  }
  draftAtts.push({name:f.name,kind,size:f.size,text});
 }
 e.target.value='';
 renderAttDraft();
};

const SR=window.SpeechRecognition||window.webkitSpeechRecognition;
let rec=null,listening=false,liveMode=false;
function speakReply(txt){
 if(!window.speechSynthesis||!txt)return;
 window.speechSynthesis.cancel();
 const clean=txt.replace(/```[\s\S]*?```/g,' ').replace(/[#*`]/g,' ').slice(0,1200);
 const u=new SpeechSynthesisUtterance(clean);
 u.lang=LANG_LOCALE[cfg.lang||'ru']||'ru-RU';
 u.onend=()=>{if(liveMode&&!busy)startRec(true)};
 window.speechSynthesis.speak(u);
}
function startRec(autoSubmit){
 if(!SR){alert(tStr('voiceErr'));return}
 if(listening){try{rec.stop()}catch(e){}return}
 if(window.speechSynthesis)window.speechSynthesis.cancel();
 rec=new SR();
 rec.lang=LANG_LOCALE[cfg.lang||'ru']||'ru-RU';
 rec.interimResults=true;
 rec.onstart=()=>{listening=true;$('#micBtn').classList.add('rec')};
 rec.onresult=ev=>{
  let finalText='',interim='';
  for(let i=ev.resultIndex;i<ev.results.length;i++){
   const tr=ev.results[i][0].transcript;
   if(ev.results[i].isFinal)finalText+=tr;else interim+=tr;
  }
  const combined=(finalText||interim).trim();
  if(combined){$('#t').value=combined;$('#t').oninput()}
  if(finalText.trim()&&(autoSubmit||liveMode)){
   try{rec.stop()}catch(e){}
   setTimeout(()=>$('#f').requestSubmit(),80);
  }
 };
 rec.onerror=()=>{listening=false;$('#micBtn').classList.remove('rec')};
 rec.onend=()=>{listening=false;$('#micBtn').classList.remove('rec')};
 rec.start();
}
$('#micBtn').onclick=()=>startRec(false);
function toggleLive(){
 liveMode=!liveMode;
 $('#liveBtn').classList.toggle('on',liveMode);
 $('#liveStrip').classList.toggle('on',liveMode);
 $('#liveStatus').textContent=tStr('liveOn');
 if(liveMode)startRec(true);
 else{if(rec){try{rec.stop()}catch(e){}}if(window.speechSynthesis)window.speechSynthesis.cancel()}
}
$('#liveBtn').onclick=toggleLive;

function render(keep){
 const L=$('#log'),near=L.scrollHeight-L.scrollTop-L.clientHeight<140;
 let h='';
 if(!chat.length)h=`<div class="empty"><h2>${esc(tStr('emptyH'))}</h2><p>${esc(tStr('emptyP'))}</p>
 ${['Кто выиграл Лигу чемпионов 2025 года и как прошёл финал?','Придумай план запуска мобильного приложения за 30 дней','Нарисуй кота-астронавта в стиле акварели'].map(x=>`<button type="button" class="ex" data-ex="${esc(x)}">${esc(x)}</button>`).join('')}</div>`;
 chat.forEach((m,i)=>{
  if(m.role=='user'){
   const atts=(m.attachments||[]).map(a=>`<span class="att-chip">${attIcon(a.kind)} ${esc(a.name)}</span>`).join('');
   h+=`<div class="u">${esc(m.text)}${atts?`<div class="att-list">${atts}</div>`:''}</div>`;
   return;
  }
  if(!m.done){
   h+=`<div class="room"><div class="rh"><span class="spin"></span><span class="t">${esc(m.mode=='image'?tStr('drawing'):tStr('thinking'))}</span></div></div>`;
  }
  if(m.images&&m.images.length)h+=`<div class="grid">${m.images.map(x=>x.url?`<figure><a href="${x.url.replace(/"/g,'%22')}" target="_blank"><img src="${x.url.replace(/"/g,'%22')}" loading="lazy"></a><figcaption>${esc(x.who)}</figcaption></figure>`:`<figure><figcaption>${esc(x.who)}: не получилось</figcaption></figure>`).join('')}</div>`;
  if(m.done&&m.text)h+=`<div class="a">${md(m.text)}</div><div class="tools"><button type="button" data-c="${i}">${esc(tStr('copy'))}</button><button type="button" class="rep" data-rep="${i}">${esc(m.reported?tStr('reported'):tStr('report'))}</button></div>`;
 });
 $('#col').innerHTML=h;if(near||keep)L.scrollTop=1e9}
$('#cl').onclick=e=>{
 const del=e.target.closest('[data-del]');if(del){e.stopPropagation();deleteChat(del.dataset.del);return}
 const item=e.target.closest('[data-sid]');if(item)switchChat(item.dataset.sid);
};
$('#col').onclick=e=>{const t=e.target;let b;
 if(b=t.closest('[data-ex]')){$('#t').value=b.dataset.ex;$('#t').focus();return}
 if(b=t.closest('[data-c]')){navigator.clipboard&&navigator.clipboard.writeText(chat[b.dataset.c].text);b.textContent=tStr('copied');setTimeout(()=>b.textContent=tStr('copy'),1500);return}
 if(b=t.closest('[data-rep]')){openReport(Number(b.dataset.rep))}};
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
function offline(task,atts){T.value='';T.style.height='auto';const a=memo()[nk(task)];
 chat.push({role:'user',text:task,attachments:atts},{role:'assistant',room:[],names:[],done:true,text:a?a+NOTE:'Нет интернета, и этого вопроса нет в памяти. Задайте его один раз при интернете, и потом он будет отвечать без сети.'});save();renderChats();render(1)}
$('#f').onsubmit=async e=>{e.preventDefault();if(busy)return;const task=T.value.trim();if(!task&&!draftAtts.length)return;
 const finalTask=task||(draftAtts.length?'Разбери прикреплённые материалы: '+draftAtts.map(a=>a.name).join(', '):'');
 const atts=[...draftAtts];draftAtts=[];renderAttDraft();
 if(!navigator.onLine){offline(finalTask,atts);return}
 busy=true;syncSendBtn();T.value='';T.style.height='auto';
 const hist=chat.filter(m=>m.role=='user'||m.done).map(m=>({role:m.role,text:m.text||''})).filter(m=>m.text);
 chat.push({role:'user',text:finalTask,attachments:atts});const m={role:'assistant',room:[],names:[],open:false,done:false,text:'',mode:cfg.mode||'auto'};chat.push(m);renderChats();render(1);
 try{const {id}=await api('/api/ask',{task:finalTask,history:hist,mode:cfg.mode||'auto',rounds:cfg.rd||1,lang:cfg.lang||'ru',attachments:atts});
  activeJob=id;let n=0;
  while(busy&&activeJob===id){await new Promise(r=>setTimeout(r,1500));if(!busy||activeJob!==id)break;
   const d=await api('/api/job?id='+id+'&since='+n);
   if(!busy||activeJob!==id)break;
   m.room.push(...d.events);n+=d.events.length;if(d.names&&d.names.length)m.names=d.names;
   if(d.done){m.text=d.final||'';m.images=d.images||[];m.done=true;m.open=false;if(m.text&&!/^(Ошибка|Не подключено|\[ошибка)/.test(m.text))remember(finalTask,m.text);activeJob=null;busy=false;syncSendBtn();if(liveMode&&m.text)speakReply(m.text)}
   render();if(d.done)break}
 }catch(x){if(busy){const a=memo()[nk(finalTask)];m.text=a?a+NOTE:'Не удалось связаться с сервером.';m.done=true;activeJob=null;busy=false;syncSendBtn()}}
 save();renderChats();render(1)};
chat.forEach(m=>{if(m.role=='assistant'&&!m.done){m.done=true;m.text=m.text||'(прервано)'}});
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
