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
    with ThreadPoolExecutor(min(