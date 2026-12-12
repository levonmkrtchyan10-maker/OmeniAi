#!/usr/bin/env python3
"""Syntrating: чат, где несколько ИИ обсуждают задачу в закрытой комнате,
а в основной чат приходит только итоговый ответ.
Запуск: python app.py  ->  http://localhost:8000   (нужен только Python 3.9+)
"""
import json, os, re, struct, threading, time, uuid, urllib.error, urllib.request, urllib.parse, zlib
from datetime import datetime, timezone, timedelta
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(HERE, "models.json")

LANG_CONFIG = {
    "ru": {
        "label": "Русский (Москва)",
        "lang_name": "русском",
        "offset_hours": 3,
        "tz_label": "МСК (UTC+3)",
        "weekdays": ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"],
        "months": ["", "января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"],
    },
    "hy": {
        "label": "Հայերեն (Армения, +1 от МСК)",
        "lang_name": "армянском (Հայերեն)",
        "offset_hours": 4,
        "tz_label": "AMT (UTC+4, +1 ч. к МСК)",
        "weekdays": ["երկուշաբթի", "երեքշաբթի", "չորեքշաբթի", "հինգշաբթի", "ուրբաթ", "շաբաթ", "կիրակի"],
        "months": ["", "հունվարի", "փետրվարի", "մարտի", "ապրիլի", "մայիսի", "հունիսի", "հուլիսի", "օգոստոսի", "սեպտեմբերի", "հոկտեմբերի", "նոյեմբերի", "դեկտեմբերի"],
    },
    "en": {
        "label": "English (UTC)",
        "lang_name": "английском (English)",
        "offset_hours": 0,
        "tz_label": "UTC+0",
        "weekdays": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
        "months": ["", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"],
    },
}

PROFANITY_PATTERNS = [
    r"\bху[йяеёюи]",
    r"\bп[ие]зд",
    r"\b[её]б[аоуиыеёлн]",
    r"\bбл[яе]т?",
    r"\bмуд[аоак]",
    r"\bпид[оае]р",
    r"\bшлюх",
    r"\bсучк",
    r"\bfuck",
    r"\bshit",
    r"\bbitch",
    r"\basshole",
    r"\bbastard",
]
PROFANITY_RE = re.compile("|".join(PROFANITY_PATTERNS), re.IGNORECASE | re.UNICODE)


def has_profanity(text: str) -> bool:
    cleaned = re.sub(r"[^a-zа-яё0-9\s]+", " ", (text or "").lower(), flags=re.UNICODE)
    collapsed = re.sub(r"(.)\1{2,}", r"\1\1", cleaned)
    return bool(PROFANITY_RE.search(cleaned) or PROFANITY_RE.search(collapsed))


def norm_lang(lang: str) -> str:
    code = (lang or "ru").strip().lower()
    return code if code in LANG_CONFIG else "ru"


def now_context(lang: str = "ru", user_name: str = "") -> str:
    code = norm_lang(lang)
    cfg = LANG_CONFIG[code]
    now = datetime.now(timezone.utc) + timedelta(hours=cfg["offset_hours"])
    wd = cfg["weekdays"][now.weekday()]
    mo = cfg["months"][now.month]
    if code == "hy":
        date_str = f"{now.year}թ. {mo} {now.day} ({wd})"
    elif code == "en":
        date_str = f"{mo} {now.day}, {now.year} ({wd})"
    else:
        date_str = f"{now.day} {mo} {now.year} г. ({wd})"
    who = f" Имя собеседника: {user_name.strip()}. Обращайся к нему по имени естественно." if (user_name or "").strip() else ""
    return (
        f"Текущая дата и время ({cfg['tz_label']}): {date_str}, {now.strftime('%H:%M')}. "
        f"Отвечай на {cfg['lang_name']} языке.{who}"
    )


def with_now(system: str, lang: str = "ru", user_name: str = "") -> str:
    nc = now_context(lang, user_name)
    return f"{nc}\n{system}".strip() if system else nc


def T(name, provider, mid, **kw):
    return dict(name=name, provider=provider, id=mid, kind="text", **kw)


def I(name, mid, fb=None):
    return dict(name=name, provider="fal", id=mid, kind="image", fallback=[fb] if fb else [])


def F(name, provider, mid):
    return dict(name=name, provider=provider, id=mid, kind="text")


def P(name, mid):
    return dict(name=name, provider="pollinations", id=mid, kind="image", fallback=[])


FREE = [
    F("Gemini 3.5 Flash-Lite", "gemini", "gemini-3.5-flash-lite"),
    F("GPT-OSS 120B · Groq", "groq", "openai/gpt-oss-120b"),
    F("GPT-OSS 20B · Groq", "groq", "openai/gpt-oss-20b"),
    F("Qwen3.8 27B · Groq", "groq", "qwen/qwen3.8-27b"),
    F("Nemotron 3 Ultra · OpenRouter", "openrouter", "nvidia/nemotron-3-ultra:free"),
    F("Muse Ember 1.1 · OpenRouter", "openrouter", "meta/muse-ember-1.1:free"),
    F("Gemma 4 26B A4B · OpenRouter", "openrouter", "google/gemma-4-26b-a4b-it:free"),
    F("Muse Spark Open · Groq", "groq", "meta-models/muse-spark-open"),
    F("Nemotron 3.5 Super · OpenRouter", "openrouter", "nvidia/nemotron-3.5-super-vl:free"),
    F("Flint V1.1 · OpenRouter", "openrouter", "recursive/flint-v1.1:free"),
    F("Nemotron 3 Nano · OpenRouter", "openrouter", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"),
    F("Mistral Small", "mistral", "mistral-small-latest"),
    F("Llama 70B · Cerebras", "cerebras", "llama-3.3-70b"),
    F("GLM Flash", "zai", "glm-4.7-flash"),
    F("OpenRouter Auto-Free", "openrouter", "openrouter/free"),
    F("GPT-OSS 120B · OpenRouter", "openrouter", "openai/gpt-oss-120b:free"),
    F("Gemma 4 31B · OpenRouter", "openrouter", "google/gemma-4-31b-it:free"),
    F("Qwen3 Next 80B · OpenRouter", "openrouter", "qwen/qwen3-next-80b-a3b-instruct:free"),
    F("Llama 3.3 70B · OpenRouter", "openrouter", "meta-llama/llama-3.3-70b-instruct:free"),
    # +20 умных моделей разных семейств и провайдеров
    F("DeepSeek R1 · OpenRouter", "openrouter", "deepseek/deepseek-r1:free"),
    F("DeepSeek V3 · OpenRouter", "openrouter", "deepseek/deepseek-chat-v3-0324:free"),
    F("Qwen3 235B A22B · OpenRouter", "openrouter", "qwen/qwen3-235b-a22b:free"),
    F("Llama 4 Scout · Groq", "groq", "meta-llama/llama-4-scout-17b-16e-instruct"),
    F("Llama 4 Maverick · OpenRouter", "openrouter", "meta-llama/llama-4-maverick:free"),
    F("Mistral Nemo · OpenRouter", "openrouter", "mistralai/mistral-nemo:free"),
    F("GLM-4.5 Air · OpenRouter", "openrouter", "z-ai/glm-4.5-air:free"),
    F("Kimi K2 · OpenRouter", "openrouter", "moonshotai/kimi-k2:free"),
    F("Gemma 3 27B · OpenRouter", "openrouter", "google/gemma-3-27b-it:free"),
    F("Phi-4 Reasoning · OpenRouter", "openrouter", "microsoft/phi-4-reasoning:free"),
    F("Hermes 3 70B · OpenRouter", "openrouter", "nousresearch/hermes-3-llama-3.1-70b:free"),
    F("Qwen3 Coder · OpenRouter", "openrouter", "qwen/qwen3-coder:free"),
    F("DeepSeek V3.1 · Groq", "groq", "deepseek-r1-distill-llama-70b"),
    F("Mistral Medium", "mistral", "mistral-medium-latest"),
    F("Codestral", "mistral", "codestral-latest"),
    F("Llama 3.1 8B · Cerebras", "cerebras", "llama3.1-8b"),
    F("Qwen3 32B · Cerebras", "cerebras", "qwen-3-32b"),
    F("GLM-4.6", "zai", "glm-4.6"),
    F("Kimi K2 Instruct · Groq", "groq", "moonshotai/kimi-k2-instruct"),
    F("Gemma 4 12B · OpenRouter", "openrouter", "google/gemma-4-12b-it:free"),
    P("Картинки Pollinations (без ключа)", "flux"),
    P("3D-рендер Pollinations (без ключа)", "flux-3d"),
    P("GPT-Image Pollinations (без ключа)", "gptimage"),
    P("Seedream Pollinations (без ключа)", "seedream"),
]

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

DEFAULT = FREE
KEYS = {
    "anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY",
    "moonshot": "MOONSHOT_API_KEY", "openrouter": "OPENROUTER_API_KEY", "minimax": "MINIMAX_API_KEY",
    "qwen": "DASHSCOPE_API_KEY", "zai": "ZAI_API_KEY", "fal": "FAL_KEY", "groq": "GROQ_API_KEY",
    "mistral": "MISTRAL_API_KEY", "cerebras": "CEREBRAS_API_KEY"
}
BASES = {
    "openai": "https://api.openai.com/v1", "moonshot": "https://api.moonshot.ai/v1",
    "openrouter": "https://openrouter.ai/api/v1", "minimax": "https://api.minimax.io/v1",
    "qwen": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "zai": "https://api.z.ai/api/paas/v4",
    "groq": "https://api.groq.com/openai/v1", "mistral": "https://api.mistral.ai/v1",
    "cerebras": "https://api.cerebras.ai/v1"
}

STATS_LOCK = threading.Lock()
MODEL_STATS = {}


def record_stat(name: str, ok: bool, detail: str = "", switched: bool = False):
    with STATS_LOCK:
        st = MODEL_STATS.setdefault(name, {"calls": 0, "ok": 0, "err": 0, "switches": 0, "last_status": "ожидание", "last_ts": 0})
        st["calls"] += 1
        if ok:
            st["ok"] += 1
            st["last_status"] = "OK"
        else:
            st["err"] += 1
            st["last_status"] = (detail or "ошибка")[:140]
        if switched:
            st["switches"] += 1
        st["last_ts"] = time.time()


def load():
    if not os.path.exists(CFG):
        json.dump(DEFAULT, open(CFG, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return json.load(open(CFG, encoding="utf-8"))


def save_models_cfg(items):
    json.dump(items, open(CFG, "w", encoding="utf-8"), ensure_ascii=False, indent=2)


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
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            **headers,
        },
    )
    with urllib.request.urlopen(req, timeout=45) as r:
        return json.load(r)


def ask(m, system, prompt, lang="ru", max_tokens=1000, user_name=""):
    sys_full = with_now(system, lang, user_name)
    p, key = m["provider"], os.environ.get(KEYS.get(m["provider"], ""), "")
    if p == "anthropic":
        d = post("https://api.anthropic.com/v1/messages",
                 {"x-api-key": key, "anthropic-version": "2023-06-01"},
                 {"model": m["id"], "max_tokens": max_tokens, "system": sys_full,
                  "messages": [{"role": "user", "content": prompt}]})
        return "".join(b.get("text", "") for b in d["content"])
    if p == "gemini":
        url = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=%s" % (
            urllib.parse.quote(m["id"]), key)
        d = post(url, {}, {"systemInstruction": {"parts": [{"text": sys_full}]},
                           "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                           "generationConfig": {"maxOutputTokens": max_tokens}})
        return "".join(x.get("text", "") for x in d["candidates"][0]["content"]["parts"])
    base = m.get("base_url") or BASES[p]
    d = post(base + "/chat/completions", {"Authorization": "Bearer " + key},
             {"model": m["id"], "max_tokens": max_tokens,
              "messages": [{"role": "system", "content": sys_full},
                           {"role": "user", "content": prompt}]})
    return d["choices"][0]["message"]["content"]


def gen_image(m, prompt):
    if m["provider"] == "pollinations":
        return "https://image.pollinations.ai/prompt/%s?width=768&height=768&nologo=true&model=%s" % (
            urllib.parse.quote(prompt[:600]), m["id"])
    key = os.environ.get(KEYS[m["provider"]], "")
    d = post("https://fal.run/" + m["id"], {"Authorization": "Key " + key}, {"prompt": prompt})
    return d["images"][0]["url"]


JOBS = {}
JOBS_LOCK = threading.Lock()

QUOTA_WORDS = ("quota", "insufficient", "exhausted", "billing", "credit", "limit", "overload", "too many", "capacity", "rate limit")
DEAD = {}
DEAD_FOR = int(os.environ.get("DEAD_FOR", "120"))


def dead_left(m):
    rem = DEAD_FOR - (time.time() - DEAD.get(m["name"], 0))
    return max(0, int(rem))


def is_dead(m):
    return dead_left(m) > 0


class Soft(Exception):
    """Лимит закончился или сервис временно недоступен: можно тихо подменить модель."""
    def __init__(self, msg, cooldown=None):
        super().__init__(msg)
        self.cooldown = cooldown


def is_cancelled(job):
    return bool(job and job.get("cancel"))


def classify_local(task: str, has_attachments: bool = False) -> str:
    s = (task or "").strip()
    low = s.lower()
    if any(w in low for w in (
        "нарисуй", "сгенерируй", "3d-рендер", "3d рендер", "картинк", "арт",
        "draw ", "generate ", "render ", "նկարիր", "ստեղծիր"
    )):
        return "image"
    complex_markers = (
        "напиши код", "код ", "python", "javascript", "html", "sql", "архитектур",
        "сравни", "разбери", "почему ", "как сделать", "пошагов", "план ", "проанализируй",
        "оптимизируй", "исправь ошибку", "write code", "explain ", "compare ", "plan "
    )
    if has_attachments or len(s) > 130 or "\n" in s or any(w in low for w in complex_markers):
        return "council"
    return "fast"


def ask_checked(m, system, prompt, lang="ru", max_tokens=1000, user_name=""):
    try:
        if m.get("kind") == "image":
            return gen_image(m, prompt)
        return ask(m, system, prompt, lang, max_tokens=max_tokens, user_name=user_name)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "ignore")[:300].lower()
        if e.code == 404 or "model_not_found" in body or "no longer available" in body:
            raise Soft(body or f"http {e.code}", cooldown=3600)
        if e.code in (401, 402, 403, 429, 500, 502, 503, 504, 529) or "1010" in body or (
                e.code in (400, 403) and any(w in body for w in QUOTA_WORDS)):
            raise Soft(body or f"http {e.code}")
        raise Exception("HTTP %d: %s" % (e.code, body[:120]))
    except OSError as e:
        raise Soft(str(e))


def fallbacks(m):
    allm = [x for x in load() if has_key(x) and not is_dead(x) and x["name"] != m["name"]
            and x.get("kind", "text") == m.get("kind", "text")]
    pref = m.get("fallback", [])
    return sorted(
        allm,
        key=lambda x: (
            0 if x["name"] in pref else 1,
            pref.index(x["name"]) if x["name"] in pref else 0,
            0 if x.get("provider") != m.get("provider") else 1,
        ),
    )[:8]


def safe(m, system, prompt, lang="ru", job=None, max_tokens=1000, allow_fallback=True, user_name=""):
    candidates = ([m] + fallbacks(m)) if allow_fallback else [m]
    for c in candidates:
        if is_cancelled(job):
            return "(отменено)", None
        if c is not m and is_dead(c):
            continue
        try:
            out = ask_checked(c, system, prompt, lang, max_tokens=max_tokens, user_name=user_name).strip()
            if is_cancelled(job):
                return "(отменено)", None
            record_stat(c["name"], True, "OK", switched=(c is not m))
            if c is not m:
                print("[тихая замена] %s -> %s" % (m["name"], c["name"]), flush=True)
            return out, c["name"] if c is not m else None
        except Soft as why:
            msg = str(why)[:120]
            record_stat(c["name"], False, msg or "лимит/пауза")
            print("[недоступна] %s: %s" % (c["name"], msg), flush=True)
            cd = why.cooldown or DEAD_FOR
            DEAD[c["name"]] = time.time() + max(0, cd - DEAD_FOR)
        except Exception as e:
            err_msg = str(e)[:140]
            record_stat(c["name"], False, err_msg)
            if not allow_fallback or c is m:
                return "[ошибка: %s]" % str(e)[:200], None
            DEAD[c["name"]] = time.time()
    return "Сейчас лимиты провайдеров временно исчерпаны — подожди 1–2 минуты и повтори запрос.", None


def format_attachments(attachments):
    if not attachments:
        return ""
    blocks = []
    for att in attachments[:6]:
        name = (att.get("name") or "вложение")[:120]
        kind = att.get("kind") or "file"
        size = int(att.get("size") or 0)
        text_part = (att.get("text") or "").strip()
        if text_part:
            blocks.append(f"[Файл: {name} ({kind}, {size} Б)]\n{text_part[:2000]}")
        else:
            blocks.append(f"[Вложение: {name} ({kind}, {size} Б)]")
    return "\n\n".join(blocks)


def mkbase(history, task, lang="ru", attachments=None, user_name=""):
    recent = history[-2:]
    ctx = "\n".join("%s: %s" % (h["role"], (h["text"] or "")[:280]) for h in recent)
    att_txt = format_attachments(attachments)
    att_sec = f"\n\nПрикреплённые материалы:\n{att_txt}" if att_txt else ""
    return f"{now_context(lang, user_name)}\nКонтекст:\n%s\n\nЗадача: %s%s" % (ctx or "(нет)", task, att_sec)


def make_images(job, task, names, lang="ru", user_name=""):
    if is_cancelled(job):
        job["final"] = "Запрос отменён."
        job["done"] = True
        return
    models = [m for m in load() if m["name"] in names and has_key(m) and m.get("kind") == "image"]
    if not models:
        models = [m for m in load() if has_key(m) and m.get("kind") == "image"]
    if not models:
        job["final"] = "Генератор картинок не подключён."
        job["done"] = True
        return
    prompt = task
    texts = [x for x in load() if has_key(x) and not is_dead(x) and x.get("kind", "text") == "text"]
    enh = next((x for x in texts if "Flash-Lite" in x["name"] or "Groq" in x["name"]), None) or (texts[0] if texts else None)
    if enh and not is_cancelled(job):
        t = safe(
            enh,
            "Преврати запрос в один краткий точный промпт на английском для генератора картинок. Только промпт.",
            task,
            lang,
            job,
            max_tokens=140,
            allow_fallback=True,
            user_name=user_name,
        )[0]
        if t and not t.startswith("[ошибка") and not t.startswith("Сейчас лимиты") and t != "(отменено)":
            prompt = t
    if is_cancelled(job):
        job["final"] = "Запрос отменён."
        job["done"] = True
        return
    selected = models[:1]
    with ThreadPoolExecutor(1) as ex:
        res = list(ex.map(lambda m: (m, safe(m, "", prompt, lang, job, allow_fallback=True, user_name=user_name)[0]), selected))
    if is_cancelled(job):
        job["final"] = "Запрос отменён."
        job["done"] = True
        return
    job["images"] = [{"who": m["name"], "url": t} if t.startswith("http") else {"who": m["name"], "error": t}
                     for m, t in res]
    job["final"] = "" if any(x.get("url") for x in job["images"]) else "Не удалось создать картинки."
    job["done"] = True


EDITOR_PREF = [
    "Gemini 3.5 Flash-Lite",
    "GPT-OSS 20B · Groq",
    "DeepSeek V3 · OpenRouter",
    "Qwen3.8 27B · Groq",
]
FAST_PREF = [
    "Gemini 3.5 Flash-Lite",
    "GPT-OSS 20B · Groq",
    "DeepSeek V3 · OpenRouter",
    "Qwen3.8 27B · Groq",
]
COUNCIL_MAX = int(os.environ.get("COUNCIL_MAX", "2"))


def pick_live(models, prefs):
    live = [m for m in models if not is_dead(m)]
    pool = live or models
    return next((m for p in prefs for m in pool if m["name"] == p), None) or (pool[0] if pool else None)


def run(job, task, history, names, editor, rounds, mode="auto", fast=None, lang="ru", attachments=None, user_name=""):
    code = norm_lang(lang)
    atts = attachments or []
    uname = (user_name or "").strip()[:40]
    try:
        if has_profanity(task) or has_profanity(uname):
            job["final"] = "Сообщение или имя содержат недопустимую лексику. Пожалуйста, переформулируйте без мата."
            job["done"] = True
            return
        if is_cancelled(job):
            job["final"] = "Запрос отменён."
            job["done"] = True
            return
        allm = load()
        keyed = [m for m in allm if has_key(m) and m.get("kind", "text") == "text"]
        imgs = [m["name"] for m in allm if has_key(m) and m.get("kind") == "image"]
        fm = next((m for m in keyed if m["name"] == fast and not is_dead(m)), None) or pick_live(keyed, FAST_PREF)
        if mode == "auto":
            mode = classify_local(task, bool(atts))
        if mode == "image":
            return make_images(job, task, names or imgs[:1], code, user_name=uname)
        if not keyed:
            job["final"] = "Не подключено ни одной модели. Добавьте API-ключи в настройках сервера (Render → Environment)."
            job["done"] = True
            return
        if mode == "fast" and fm:
            ans = safe(
                fm,
                "Отвечай точно, кратко и по делу. Пиши чистым читаемым текстом без LaTeX-команд (не используй \\(, \\), \\[, \\], \\frac, фигурные скобки). Формулы пиши просто, например: V = W / q, м³.",
                mkbase(history, task, code, atts, uname),
                code,
                job,
                max_tokens=500,
                allow_fallback=True,
                user_name=uname,
            )[0]
            job["final"] = "Запрос отменён." if is_cancelled(job) else ans
            job["done"] = True
            return
        live_keyed = [m for m in keyed if not is_dead(m)] or keyed
        part = names or [m["name"] for m in live_keyed[:COUNCIL_MAX]]
        ed_model = next((m for m in keyed if m["name"] == editor), None) or pick_live(keyed, EDITOR_PREF)
        council(job, task, history, part, ed_model["name"] if ed_model else None, 1, code, atts, user_name=uname)
    except Exception as e:
        job["final"] = "Ошибка: %s" % str(e)[:200]
        job["done"] = True


def council(job, task, history, names, editor, rounds, lang="ru", attachments=None, user_name=""):
    code = norm_lang(lang)
    lang_name = LANG_CONFIG[code]["lang_name"]
    ev = job["events"]
    models = [m for m in load() if m["name"] in names and has_key(m) and not is_dead(m)][:COUNCIL_MAX]
    if not models:
        models = [m for m in load() if m["name"] in names and has_key(m)][:COUNCIL_MAX]
    job["names"] = [m["name"] for m in models]
    base = mkbase(history, task, code, attachments, user_name)
    sys1 = (
        f"Ты участник совета ИИ. Дай точный и полезный ответ на {lang_name} языке. "
        f"Кратко, без воды и без LaTeX-команд (не используй \\(, \\), \\[, \\], \\frac, фигурные скобки; формулы пиши простым текстом)."
    )
    answers = {}
    ev.append({"who": "Комната", "text": "Совет: участники готовят ответы"})
    with ThreadPoolExecutor(min(2, len(models) or 1)) as ex:
        res = list(ex.map(lambda m: (m, safe(m, sys1, base, code, job, max_tokens=850, allow_fallback=True, user_name=user_name)), models))
    if is_cancelled(job):
        job["final"] = "Запрос отменён."
        job["done"] = True
        return
    for m, (t, via) in res:
        label = f"{m['name']} → {via}" if via else m["name"]
        ev.append({"who": label, "text": t, "via": via})
        if not t.startswith("[ошибка") and not t.startswith("Сейчас лимиты"):
            answers[label] = t
    if is_cancelled(job):
        job["final"] = "Запрос отменён."
        job["done"] = True
        return
    all_live = [m for m in load() if has_key(m) and m.get("kind", "text") == "text" and not is_dead(m)]
    ed = next((m for m in all_live if m["name"] == editor), None) or pick_live(all_live, EDITOR_PREF)
    if not answers:
        job["final"] = "Сейчас лимиты моделей временно исчерпаны. Подожди 1–2 минуты и повтори вопрос."
    elif len(answers) == 1 or not ed:
        job["final"] = next(iter(answers.values()))
    else:
        ev.append({"who": "Комната", "text": "Редактор (%s) собирает итог" % ed["name"]})
        board = "\n\n".join("### %s\n%s" % (k, v[:950]) for k, v in answers.items())
        job["final"] = safe(
            ed,
            f"Ты главный редактор. Объедини ответы в один чёткий, полный и точный итог на {lang_name} языке, "
            f"без упоминания совета и моделей. Пиши чистым текстом без LaTeX-команд (\\(, \\), \\[, \\], \\frac, скобок вида {{...}}).",
            base + "\n\nОтветы:\n" + board,
            code,
            job,
            max_tokens=1500,
            allow_fallback=True,
            user_name=user_name,
        )[0]
    job["done"] = True


def build_admin_snapshot():
    items = []
    for m in load():
        st = MODEL_STATS.get(m["name"], {})
        items.append({
            **m,
            "key": has_key(m),
            "dead": is_dead(m),
            "dead_left": dead_left(m),
            "calls": st.get("calls", 0),
            "ok": st.get("ok", 0),
            "err": st.get("err", 0),
            "switches": st.get("switches", 0),
            "last_status": st.get("last_status", "ожидание"),
        })
    with JOBS_LOCK:
        jobs_info = [
            {"id": jid, "done": j.get("done"), "cancel": j.get("cancel"), "events": len(j.get("events", [])), "names": j.get("names", [])}
            for jid, j in list(JOBS.items())[-25:]
        ]
    return {
        "models": items,
        "dead_for": DEAD_FOR,
        "council_max": COUNCIL_MAX,
        "active_jobs": len([j for j in jobs_info if not j["done"]]),
        "jobs": jobs_info,
    }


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
        if u.path == "/admin":
            return self.send(ADMIN_PAGE, ctype="text/html")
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
        if u.path == "/api/auth-status":
            return self.send({"required": bool(os.environ.get("ACCESS_PASSWORD")), "ok": self.authed()})
        if not self.authed():
            return self.send({"error": "auth"}, 401)
        if u.path == "/api/models":
            return self.send([dict(m, key=has_key(m), dead=is_dead(m), dead_left=dead_left(m)) for m in load()])
        if u.path == "/api/admin/state":
            return self.send(build_admin_snapshot())
        if u.path == "/api/job":
            j = JOBS.get(q["id"][0], {"events": [], "done": True, "final": "Задача не найдена"})
            s = int(q.get("since", ["0"])[0])
            return self.send({"events": j["events"][s:], "done": j["done"], "final": j.get("final"),
                              "images": j.get("images", []), "names": j.get("names", [])})
        self.send("not found", 404, "text/plain")

    def do_POST(self):
        d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/auth":
            pw = os.environ.get("ACCESS_PASSWORD", "")
            provided = str(d.get("pass") or "")
            if not pw or provided == pw:
                return self.send({"ok": True})
            return self.send({"ok": False, "error": "Неверный ключ доступа"}, 401)
        if not self.authed():
            return self.send({"error": "auth"}, 401)
        if self.path == "/api/admin/reset-dead":
            DEAD.clear()
            return self.send({"ok": True, **build_admin_snapshot()})
        if self.path == "/api/admin/restore-github":
            save_models_cfg(DEFAULT)
            DEAD.clear()
            return self.send({"ok": True, **build_admin_snapshot()})
        if self.path == "/api/admin/save-models":
            items = d.get("models")
            if isinstance(items, list):
                save_models_cfg(items)
                return self.send({"ok": True, **build_admin_snapshot()})
            return self.send({"ok": False, "error": "Неверный формат списка"}, 400)
        if self.path == "/api/ask":
            jid = uuid.uuid4().hex
            with JOBS_LOCK:
                JOBS[jid] = job = {"events": [], "done": False, "cancel": False}
            threading.Thread(target=run, args=(job, d["task"], d.get("history", []), d.get("models", []),
                                               d.get("editor"), int(d.get("rounds") or os.environ.get("ROUNDS", "1")),
                                               d.get("mode", "auto"), d.get("fast"), d.get("lang", "ru"),
                                               d.get("attachments", []), d.get("user_name", "")), daemon=True).start()
            return self.send({"id": jid})
        if self.path == "/api/cancel":
            jid = d.get("id", "")
            with JOBS_LOCK:
                if jid in JOBS:
                    JOBS[jid]["cancel"] = True
                    JOBS[jid]["done"] = True
                    if not JOBS[jid].get("final"):
                        JOBS[jid]["final"] = "Запрос отменён."
            return self.send({"ok": True})
        self.send("not found", 404, "text/plain")


_PNG = {}


def icon_png(n):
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


SW = r"""const C='syntrating-v1';
self.addEventListener('install',e=>{e.waitUntil(caches.open(C).then(c=>c.addAll(['/','/icon.svg','/manifest.json'])));self.skipWaiting()});
self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));
self.addEventListener('fetch',e=>{const u=new URL(e.request.url);if(e.request.method!=='GET'||u.pathname.startsWith('/api/'))return;
e.respondWith(fetch(e.request).then(r=>{const c=r.clone();caches.open(C).then(x=>x.put(e.request,c));return r}).catch(()=>caches.match(e.request)))});"""

ICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="100" height="100" rx="22" fill="#3b4cca"/>'
        '<circle cx="50" cy="30" r="11" fill="#fff"/><circle cx="29" cy="66" r="11" fill="#9fb0ff"/><circle cx="71" cy="66" r="11" fill="#7fe0d6"/></svg>')

LOGO_CENTER_SVG = (
    '<svg class="center-logo-svg" viewBox="0 0 120 120" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">'
    '<defs><linearGradient id="synGrad" x1="12" y1="12" x2="108" y2="108" gradientUnits="userSpaceOnUse">'
    '<stop offset="0%" stop-color="#3b4cca"/><stop offset="55%" stop-color="#18a0a0"/><stop offset="100%" stop-color="#c14fd0"/></linearGradient></defs>'
    '<rect x="10" y="10" width="100" height="100" rx="28" fill="url(#synGrad)" fill-opacity=".14" stroke="url(#synGrad)" stroke-width="2.5"/>'
    '<circle cx="60" cy="36" r="11" fill="#3b4cca"/><circle cx="36" cy="76" r="11" fill="#18a0a0"/><circle cx="84" cy="76" r="11" fill="#c14fd0"/>'
    '<path d="M60 47L42 66M60 47L78 66M47 76H73" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" opacity=".65"/>'
    '</svg>'
)

FONT_HEAD = (
    '<link rel="preconnect" href="https://fonts.googleapis.com">'
    '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
    '<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">'
)

PAGE = r"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#3b4cca"><meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-title" content="Syntrating">
""" + FONT_HEAD + r"""
<link rel="manifest" href="/manifest.json"><link rel="apple-touch-icon" href="/apple-touch-icon.png"><link rel="icon" href="/icon.svg"><title>Syntrating</title>
<style>
:root{--bg:#f4f5f8;--pn:#fff;--tx:#151a26;--mu:#667085;--ln:#e3e6ec;--ac:#3b4cca;--as:#eceefc;--ok:#1a9d6b;--er:#d1394a;--font-sans:"Inter",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;--font-mono:"JetBrains Mono",ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
@media(prefers-color-scheme:dark){:root{--bg:#0f1219;--pn:#171b24;--tx:#e9ecf3;--mu:#8e98aa;--ln:#272d3a;--ac:#8a9bff;--as:#1d2440}}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{height:100%;margin:0}
body{display:flex;height:100dvh;background:var(--bg);color:var(--tx);font:400 15.5px/1.6 var(--font-sans);letter-spacing:-0.006em;-webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility}
button,input,textarea{font-family:var(--font-sans);color:inherit}
code,pre{font-family:var(--font-mono)}
button{cursor:pointer}
.ico{width:20px;height:20px;display:block;flex-shrink:0}
.gate{position:fixed;inset:0;z-index:80;background:var(--bg);display:none;align-items:center;justify-content:center;padding:20px}
.gate.open{display:flex}
.gate-card{width:100%;max-width:420px;background:var(--pn);border:1px solid var(--ln);border-radius:22px;padding:26px;box-shadow:0 16px 40px rgba(0,0,0,.14);display:flex;flex-direction:column;gap:14px;text-align:center}
.gate-card h1{margin:0;font-size:22px}
.gate-card p{margin:0;color:var(--mu);font-size:14px}
.gate-input{width:100%;padding:12px 14px;border:1px solid var(--ln);border-radius:14px;background:var(--bg);font-size:16px;outline:none}
.gate-input:focus{border-color:var(--ac)}
.gate-btn{width:100%;padding:12px 16px;border:0;border-radius:14px;background:var(--ac);color:#fff;font-weight:600;font-size:15px}
.gate-err{color:var(--er);font-size:13px;min-height:18px}
.drawer{width:300px;flex-shrink:0;background:var(--pn);border-right:1px solid var(--ln);display:flex;flex-direction:column;padding:16px;gap:14px;overflow-y:auto;padding-top:max(16px,env(safe-area-inset-top));padding-bottom:max(16px,env(safe-area-inset-bottom))}
.drawer-top{display:flex;flex-direction:column;gap:14px;flex:1;min-height:0}
.brand{display:flex;align-items:center;gap:10px;font-weight:700;font-size:18px}
.brand i{width:28px;height:28px;border-radius:9px;background:conic-gradient(from 200deg,#3b4cca,#18a0a0,#c14fd0,#3b4cca)}
.user-badge{font-size:13px;color:var(--mu);background:var(--bg);border:1px solid var(--ln);border-radius:12px;padding:8px 12px;display:flex;align-items:center;justify-content:space-between;gap:8px}
.user-badge b{color:var(--tx);font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.link-mini{border:0;background:none;color:var(--ac);font-size:12px;padding:0;flex-shrink:0;text-decoration:none}
.sec{font-size:13px;color:var(--mu);margin-bottom:8px}
.hist-list{display:flex;flex-direction:column;gap:6px;overflow-y:auto;max-height:52vh}
.hitem{width:100%;text-align:left;padding:10px 12px;border:1px solid var(--ln);border-radius:12px;background:var(--bg);font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.hitem.on{border-color:var(--ac);background:var(--as)}
.drawer-foot{border-top:1px solid var(--ln);padding-top:12px;display:flex;align-items:center;justify-content:space-between;gap:10px;position:relative}
.foot-label{font-size:13px;color:var(--mu)}
#gear{width:42px;height:42px;border-radius:50%;border:1px solid var(--ln);background:transparent;color:var(--tx);flex-shrink:0;display:flex;align-items:center;justify-content:center}
.lang-pop{position:fixed;left:16px;bottom:72px;background:var(--pn);border:1px solid var(--ln);border-radius:14px;padding:8px;box-shadow:0 10px 28px rgba(0,0,0,.22);z-index:50;display:none;flex-direction:column;gap:4px;min-width:230px}
.lang-pop.open{display:flex}
.lang-pop button{border:0;background:none;text-align:left;padding:9px 12px;border-radius:10px;font-size:14px}
.lang-pop button:hover{background:var(--as)}
.lang-pop button.on{background:var(--ac);color:#fff}
.dot{width:10px;height:10px;border-radius:50%;flex-shrink:0}
.btn{padding:11px;border:1px solid var(--ln);border-radius:12px;background:none}
main{flex:1;display:flex;flex-direction:column;min-width:0;position:relative}
header{display:none;align-items:center;gap:8px;padding:10px 12px;padding-top:max(10px,env(safe-area-inset-top));background:var(--pn);border-bottom:1px solid var(--ln)}
header b{flex:1}header button{background:none;border:0;padding:4px 8px;display:flex;align-items:center;justify-content:center}
#log{flex:1;overflow-y:auto;padding:20px 14px;-webkit-overflow-scrolling:touch;position:relative}
.chat-watermark{position:fixed;left:calc(50% + 150px);top:50%;transform:translate(-50%,-50%);pointer-events:none;opacity:.07;z-index:0}
@media(max-width:820px){.chat-watermark{left:50%}}
.center-logo-svg{width:96px;height:96px}
.empty .center-logo-svg{width:84px;height:84px;margin:0 auto 10px;display:block}
.col{max-width:780px;margin:0 auto;position:relative;z-index:1}
.u{background:var(--ac);color:#fff;padding:10px 14px;border-radius:18px 18px 4px 18px;margin:18px 0 12px auto;width:fit-content;max-width:88%;white-space:pre-wrap;overflow-wrap:anywhere}
.u-atts{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.u-chip{display:inline-flex;align-items:center;gap:6px;background:rgba(255,255,255,.16);padding:4px 9px;border-radius:10px;font-size:12px}
.u-chip img{width:22px;height:22px;object-fit:cover;border-radius:5px}
.a{white-space:pre-wrap;overflow-wrap:anywhere;margin:12px 0 6px;animation:fadeIn .22s ease-out}
@keyframes fadeIn{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}
.a.typing::after{content:"";display:inline-block;width:7px;height:1.05em;margin-left:3px;vertical-align:-2px;background:var(--ac);border-radius:2px;animation:blink .85s steps(1) infinite}
@keyframes blink{0%,49%{opacity:1}50%,100%{opacity:0}}
.a pre{white-space:pre;overflow-x:auto;background:var(--pn);border:1px solid var(--ln);border-radius:10px;padding:10px;font-size:13.5px;line-height:1.5}
.a code{background:var(--as);padding:1px 5px;border-radius:5px;font-size:.9em}.a pre code{background:none;padding:0}
.a h4{margin:10px 0 2px;font-size:16px}.a ul{margin:4px 0;padding-left:22px}
.tools{display:flex;gap:8px;margin-bottom:6px}.tools button{background:none;border:0;color:var(--mu);font-size:13px;padding:4px 0}
.room{border:1px solid var(--ln);background:var(--pn);border-radius:14px;overflow:hidden}
.rh{display:flex;align-items:center;gap:10px;width:100%;padding:11px 12px;background:none;border:0;text-align:left}
.rh .t{flex:1;font-size:14px}.rh .t small{display:block;color:var(--mu);font-size:12px}
.chips{display:flex;gap:4px;flex-wrap:wrap;margin-top:6px}.chips span{width:12px;height:12px;border-radius:50%;opacity:.25;transition:.2s}
.chips span.y{opacity:1}.chips span.x{opacity:1;outline:2px solid var(--er);outline-offset:1px}
.spin{width:16px;height:16px;border:2px solid var(--ln);border-top-color:var(--ac);border-radius:50%;animation:s 1s linear infinite;flex-shrink:0}
@keyframes s{to{transform:rotate(360deg)}}
.ev{border-top:1px solid var(--ln);padding:10px 12px;font-size:14px}
.ev .w{display:flex;align-items:center;gap:8px;font-weight:600;margin-bottom:2px}
.ev .b{white-space:pre-wrap;overflow-wrap:anywhere;max-height:5.2em;overflow:hidden;color:var(--mu);cursor:pointer}
.ev.x .b{max-height:none;color:var(--tx)}
.ev.st{color:var(--mu);font-style:italic;background:var(--bg)}
.empty{text-align:center;margin-top:10vh}.empty h2{margin:0 0 6px}.empty p{color:var(--mu);margin:0 0 20px}
.ex{display:block;width:100%;max-width:420px;margin:8px auto;padding:12px;border:1px solid var(--ln);background:var(--pn);border-radius:12px;text-align:left}
.composer-wrap{padding:8px 12px;padding-bottom:max(10px,env(safe-area-inset-bottom));background:var(--bg);position:relative;z-index:2}
.cw{max-width:780px;width:100%;margin:0 auto;display:flex;flex-direction:column;gap:8px;position:relative}
.att-bar{display:none;flex-wrap:wrap;gap:8px;padding:6px 4px 2px}
.att-bar.open{display:flex}
.att-item{display:inline-flex;align-items:center;gap:8px;background:var(--pn);border:1px solid var(--ln);border-radius:12px;padding:6px 10px;font-size:13px;max-width:240px}
.att-item img{width:34px;height:34px;border-radius:8px;object-fit:cover;flex-shrink:0}
.att-name{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.att-rm{border:0;background:transparent;color:var(--mu);padding:0 2px;display:flex;align-items:center;justify-content:center}
.att-rm:hover{color:var(--er)}
.input-row{display:flex;gap:8px;align-items:flex-end}
#plusBtn{width:46px;height:46px;border-radius:50%;border:1px solid var(--ln);background:transparent;color:var(--tx);flex-shrink:0;display:flex;align-items:center;justify-content:center}
#plusBtn:hover,#gear:hover{background:var(--as);border-color:var(--ac)}
.attach-menu{position:absolute;left:0;bottom:56px;background:var(--pn);border:1px solid var(--ln);border-radius:14px;padding:6px;box-shadow:0 10px 28px rgba(0,0,0,.22);z-index:40;display:none;flex-direction:column;gap:2px;min-width:210px}
.attach-menu.open{display:flex}
.attach-menu button{border:0;background:transparent;display:flex;align-items:center;gap:10px;padding:10px 12px;border-radius:10px;text-align:left;font-size:14px}
.attach-menu button:hover{background:var(--as)}
textarea{flex:1;resize:none;max-height:40vh;padding:12px 14px;border:1px solid var(--ln);border-radius:20px;background:var(--pn);color:var(--tx);font-size:15.5px;line-height:1.45;outline:none}
textarea:focus{border-color:var(--ac)}
#b{width:46px;height:46px;border-radius:50%;border:0;background:var(--ac);color:#fff;flex-shrink:0;display:flex;align-items:center;justify-content:center}
#b.cancel{background:var(--er)}
#b:disabled{opacity:.4}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px;margin:10px 0}.grid figure{margin:0}.grid img{width:100%;border-radius:10px;display:block;background:var(--ln);min-height:90px}.grid figcaption{font-size:12px;color:var(--mu)}.scrim{display:none}
@media(max-width:820px){
 header{display:flex}
 .drawer{position:fixed;inset:0 auto 0 0;width:min(88vw,330px);transform:translateX(-102%);transition:transform .22s;z-index:30}
 body.open .drawer{transform:none}
 body.open .scrim{display:block;position:fixed;inset:0;background:#0007;z-index:20}
}
@media(prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}}
</style></head><body>
<div id="keyGate" class="gate">
 <form id="keyForm" class="gate-card">
  <h1>Syntrating</h1>
  <p>Введите ключ доступа, указанный в настройках доступа сервера.</p>
  <input type="password" id="keyInput" class="gate-input" placeholder="Ключ доступа" autocomplete="current-password">
  <button type="submit" class="gate-btn">Продолжить</button>
  <div id="keyErr" class="gate-err"></div>
 </form>
</div>
<div id="nameGate" class="gate">
 <form id="nameForm" class="gate-card">
  <h1>Как вас зовут?</h1>
  <p>Напишите ваше имя — бот будет обращаться к вам по имени.</p>
  <input type="text" id="nameInput" class="gate-input" placeholder="Ваше имя" maxlength="40" autocomplete="name">
  <button type="submit" class="gate-btn">Войти в чат</button>
  <div id="nameErr" class="gate-err"></div>
 </form>
</div>
<div class="scrim" onclick="document.body.classList.remove('open')"></div>
<aside class="drawer">
 <div class="drawer-top">
  <div class="brand"><i></i>Syntrating</div>
  <div class="user-badge">
   <span>Вы: <b id="userNameLabel">Гость</b></span>
   <button type="button" class="link-mini" onclick="openNameScreen()">Изменить</button>
  </div>
  <button class="btn" id="newBtn" onclick="startFreshChat()">+ Новый чат</button>
  <div style="min-height:0;flex:1">
   <div class="sec" id="histSec">Сохранённые чаты</div>
   <div id="hl" class="hist-list"></div>
  </div>
 </div>
 <div class="drawer-foot">
  <a href="/admin" class="link-mini" style="font-size:13px">Админ-панель</a>
  <button type="button" id="gear" onclick="toggleLang(event)" aria-label="Язык и время">
   <svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>
  </button>
 </div>
</aside>
<main>
 <header>
  <button onclick="document.body.classList.add('open')" aria-label="Меню">
   <svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="18" x2="21" y2="18"/></svg>
  </button>
  <b>Syntrating</b>
  <button onclick="startFreshChat()" aria-label="Новый чат">
   <svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
  </button>
 </header>
 <div id="log">
  <div class="chat-watermark">""" + LOGO_CENTER_SVG + r"""</div>
  <div class="col" id="col"></div>
 </div>
 <div id="langPop" class="lang-pop">
  <button data-lang="ru" onclick="setLang('ru')">Русский (Москва · МСК)</button>
  <button data-lang="hy" onclick="setLang('hy')">Հայերեն (Армения · +1 от МСК)</button>
  <button data-lang="en" onclick="setLang('en')">English (UTC+0)</button>
 </div>
 <div class="composer-wrap">
  <div class="cw">
   <div id="attachMenu" class="attach-menu">
    <button type="button" onclick="pickAttach('image')">
     <svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15l-5-5L5 21"/></svg>
     <span id="addPhotoLbl">Добавить фото</span>
    </button>
    <button type="button" onclick="pickAttach('file')">
     <svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="8" y1="13" x2="16" y2="13"/><line x1="8" y1="17" x2="13" y2="17"/></svg>
     <span id="addFileLbl">Добавить файл</span>
    </button>
   </div>
   <input type="file" id="filePhoto" accept="image/*" multiple style="display:none">
   <input type="file" id="fileAny" multiple style="display:none">
   <div id="attBar" class="att-bar"></div>
   <form id="f" class="input-row">
    <button type="button" id="plusBtn" onclick="toggleAttachMenu(event)" aria-label="Добавить вложение">
     <svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
    </button>
    <textarea id="t" rows="1" placeholder="Опишите задачу…"></textarea>
    <button type="submit" id="b" aria-label="Отправить">
     <svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/></svg>
    </button>
   </form>
  </div>
 </div>
</main>
<script>
const $=s=>document.querySelector(s);
const esc=s=>String(s||'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
const BAD_RE=/\b(ху[йяеёюи]|п[ие]зд|[её]б[аоуиыеёлн]|бл[яе]т?|муд[аоак]|пид[оае]р|шлюх|сучк|fuck|shit|bitch|asshole|bastard)/i;
function hasSwear(s){
 const clean=String(s||'').toLowerCase().replace(/[^a-zа-яё0-9\s]+/gu,' ').replace(/(.)\1{2,}/g,'$1$1');
 return BAD_RE.test(clean);
}
function cleanTex(s){
 return String(s||'')
  .replace(/\\\[([\s\S]*?)\\\]/g,(_,m)=>m.trim())
  .replace(/\\\(([\s\S]*?)\\\)/g,(_,m)=>m.trim())
  .replace(/\\frac\{([^{}]+)\}\{([^{}]+)\}/g,'($1) / ($2)')
  .replace(/\\text\{([^{}]+)\}/g,'$1')
  .replace(/\\cdot/g,'·')
  .replace(/\\times/g,'×')
  .replace(/\^{([^{}]+)}/g,'^$1')
  .replace(/_{([^{}]+)}/g,'_$1')
  .replace(/[{}]/g,'');
}
function md(s){s=esc(cleanTex(s));const k=[],bt=String.fromCharCode(96);
 const fenceRe=new RegExp(bt+bt+bt+'[\\w-]*\\n?([\\s\\S]*?)'+bt+bt+bt,'g');
 const codeRe=new RegExp(bt+'([^'+bt+'\\n]+)'+bt,'g');
 s=s.replace(fenceRe,(_,c)=>{k.push(c);return "\u0000"+(k.length-1)+"\u0000"});
 s=s.replace(codeRe,'<code>$1</code>').replace(/\*\*([^*\n]+)\*\*/g,'<b>$1</b>');
 s=s.replace(/^#{1,3} (.+)\n?/gm,'<h4>$1</h4>').replace(/^[-*] (.+)\n?/gm,'<li>$1</li>');
 s=s.replace(/(<li>[^\n]*?<\/li>)+/g,m=>'<ul>'+m+'</ul>');
 return s.replace(/\u0000(\d+)\u0000/g,(_,i)=>'<pre><code>'+k[i]+'</code></pre>')}
const CENTER_LOGO_HTML=`""" + LOGO_CENTER_SVG + r"""`;
const I18N={
 ru:{title:'Задайте задачу',sub:'Чат готов. Прошлые чаты сохранены в меню.',ph:'Опишите задачу…',
  newChat:'+ Новый чат',histSec:'Сохранённые чаты',noChats:'Пока нет сохранённых чатов',
  footLabel:'Язык и время',copy:'Копировать',copied:'Скопировано',
  addPhoto:'Добавить фото',addFile:'Добавить файл',
  swearWarn:'Нельзя отправлять сообщения с матом. Напишите вежливо и по делу.',
  nameSwear:'Имя не должно содержать мат.',
  ex:['Придумай план запуска мобильного приложения за 30 дней','Когда родился Криштиану Роналду?','Нарисуй кота-астронавта в стиле 3D-рендера']},
 hy:{title:'Տվեք առաջադրանք',sub:'Զրույցը պատրաստ է։ Նախորդ զրույցները պահված են մենյուում։',ph:'Նկարագրեք առաջադրանքը…',
  newChat:'+ Նոր զրույց',histSec:'Պահպանված զրույցներ',noChats:'Պահպանված զրույցներ չկան',
  footLabel:'Լեզու և ժամ',copy:'Պատճենել',copied:'Պատճենված է',
  addPhoto:'Ավելացնել նկար',addFile:'Ավելացնել ֆայլ',
  swearWarn:'Արգելվում է հայհոյանք պարունակող հաղորդագրություններ ուղարկել։',
  nameSwear:'Անունը չի կարող պարունակել հայհոյանք։',
  ex:['Կազմիր բջջային հավելվածի թողարկման 30-օրյա պլան','Ե՞րբ է ծնվել Կրիշտիանու Ռոնալդուն','Նկարիր 3D ռենդեր ոճով տիեզերագնաց կատու']},
 en:{title:'Enter a task',sub:'Chat is ready. Past chats are saved in the menu.',ph:'Describe your task…',
  newChat:'+ New chat',histSec:'Saved chats',noChats:'No saved chats yet',
  footLabel:'Language & time',copy:'Copy',copied:'Copied',
  addPhoto:'Add photo',addFile:'Add file',
  swearWarn:'Profanity is not allowed in messages.',
  nameSwear:'Name cannot contain profanity.',
  ex:['Create a 30-day mobile app launch plan','When was Cristiano Ronaldo born?','Draw an astronaut cat in 3D render style']}
};
const SEND_ICO='<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/></svg>';
const STOP_ICO='<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>';
const FILE_ICO='<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>';
const RM_ICO='<svg class="ico" style="width:16px;height:16px" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>';
let models=[],sessions=[],activeId=null,busy=false,activeJobId=null,pollTimer=null,typeTimer=null,pendingAtts=[],pass=localStorage.pass||'';
let userName=(localStorage.userName||'').trim();
let cfg=JSON.parse(localStorage.cfg||'{"on":null,"img":null,"ed":null,"fast":null,"mode":"auto","rd":1,"lang":"ru"}');
if(!cfg.lang)cfg.lang='ru';
function syncUserNameUI(){
 $('#userNameLabel').textContent=userName||'Гость';
}
function openKeyScreen(){
 $('#keyGate').classList.add('open');
 $('#nameGate').classList.remove('open');
 $('#keyErr').textContent='';
 setTimeout(()=>$('#keyInput').focus(),40);
}
function openNameScreen(){
 $('#keyGate').classList.remove('open');
 $('#nameGate').classList.add('open');
 $('#nameInput').value=userName||'';
 $('#nameErr').textContent='';
 document.body.classList.remove('open');
 setTimeout(()=>$('#nameInput').focus(),40);
}
$('#keyForm').onsubmit=async e=>{
 e.preventDefault();
 const val=$('#keyInput').value.trim();
 if(!val){$('#keyErr').textContent='Введите ключ доступа';return}
 try{
  const r=await fetch('/api/auth',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({pass:val})});
  if(!r.ok){$('#keyErr').textContent='Неверный ключ доступа';return}
  pass=val;
  localStorage.pass=val;
  $('#keyGate').classList.remove('open');
  openNameScreen();
 }catch(err){$('#keyErr').textContent='Ошибка проверки ключа'}
};
$('#nameForm').onsubmit=e=>{
 e.preventDefault();
 const val=$('#nameInput').value.trim().slice(0,40);
 if(!val){$('#nameErr').textContent='Пожалуйста, напишите ваше имя';return}
 if(hasSwear(val)){$('#nameErr').textContent=tr().nameSwear;return}
 userName=val;
 localStorage.userName=val;
 syncUserNameUI();
 $('#nameGate').classList.remove('open');
 $('#nameErr').textContent='';
 $('#t').focus();
};
async function initAccessFlow(){
 syncUserNameUI();
 try{
  const st=await fetch('/api/auth-status',{headers:{'X-Pass':pass}}).then(r=>r.json());
  if(st.required&&!st.ok){openKeyScreen();return}
  if(!userName){openNameScreen();return}
 }catch(e){
  if(!userName){openNameScreen();return}
 }
}
function loadSessions(){
 try{const raw=JSON.parse(localStorage.sessions||'[]');return Array.isArray(raw)?raw:[]}catch(e){return[]}
}
sessions=loadSessions();
function saveSessions(){
 const nonEmpty=sessions.filter(s=>Array.isArray(s.messages)&&s.messages.length>0).slice(0,30);
 sessions=nonEmpty;
 try{localStorage.sessions=JSON.stringify(nonEmpty)}catch(e){}
}
const saveCfg=()=>{try{localStorage.cfg=JSON.stringify(cfg)}catch(e){}};
function currentMessages(){
 const cur=sessions.find(s=>s.id===activeId);
 return cur?cur.messages:[];
}
function ensureActiveSession(firstUserText){
 let cur=sessions.find(s=>s.id===activeId);
 if(!cur){
  cur={id:Date.now().toString(36)+Math.random().toString(36).slice(2,6),title:(firstUserText||'Чат').slice(0,42),messages:[]};
  sessions.unshift(cur);
  activeId=cur.id;
 }else if(!cur.title&&firstUserText){
  cur.title=firstUserText.slice(0,42);
 }
 return cur;
}
function toggleAttachMenu(e){e.stopPropagation();$('#langPop').classList.remove('open');$('#attachMenu').classList.toggle('open')}
function pickAttach(type){
 $('#attachMenu').classList.remove('open');
 if(type==='image')$('#filePhoto').click();
 else $('#fileAny').click();
}
function readFileAsDataUrl(file){
 return new Promise((resolve,reject)=>{
  const r=new FileReader();
  r.onload=()=>resolve(String(r.result||''));
  r.onerror=reject;
  r.readAsDataURL(file);
 });
}
function readFileAsText(file){
 return new Promise(resolve=>{
  const r=new FileReader();
  r.onload=()=>resolve(String(r.result||''));
  r.onerror=()=>resolve('');
  r.readAsText(file.slice(0,12000));
 });
}
async function handleFiles(fileList,forceImage){
 const files=Array.from(fileList||[]);
 for(const f of files){
  if(pendingAtts.length>=6)break;
  const isImg=forceImage||(f.type&&f.type.startsWith('image/'))||/\.(png|jpe?g|webp|gif|bmp)$/i.test(f.name);
  let thumb='',textContent='';
  if(isImg){
   try{thumb=await readFileAsDataUrl(f)}catch(e){}
  }else{
   textContent=await readFileAsText(f);
  }
  pendingAtts.push({
   id:Date.now().toString(36)+Math.random().toString(36).slice(2,6),
   name:f.name,
   kind:isImg?'image':'file',
   size:f.size||0,
   thumb:thumb,
   text:textContent
  });
 }
 renderAttachments();
}
$('#filePhoto').onchange=e=>{handleFiles(e.target.files,true);e.target.value=''};
$('#fileAny').onchange=e=>{handleFiles(e.target.files,false);e.target.value=''};
function renderAttachments(){
 const bar=$('#attBar');
 if(!pendingAtts.length){bar.classList.remove('open');bar.innerHTML='';return}
 bar.classList.add('open');
 bar.innerHTML=pendingAtts.map(a=>`<div class="att-item">
  ${a.thumb?`<img src="${a.thumb}" alt="${esc(a.name)}">`:FILE_ICO}
  <span class="att-name" title="${esc(a.name)}">${esc(a.name)}</span>
  <button type="button" class="att-rm" onclick="removeAtt('${a.id}')" aria-label="Удалить">${RM_ICO}</button>
 </div>`).join('');
}
function removeAtt(id){pendingAtts=pendingAtts.filter(x=>x.id!==id);renderAttachments()}
function stopTypeAnim(finishAll){
 if(typeTimer){clearInterval(typeTimer);typeTimer=null}
 if(finishAll){
  sessions.forEach(s=>(s.messages||[]).forEach(m=>{
   if(m.role==='assistant'&&typeof m.shown==='number'&&m.text){m.shown=m.text.length}
  }));
 }
}
function animateMessageText(msg){
 stopTypeAnim(false);
 const full=msg.text||'';
 if(!full){msg.shown=0;render();return}
 const step=full.length>600?18:full.length>220?9:4;
 msg.shown=Math.min(full.length,msg.shown||0);
 render();
 typeTimer=setInterval(()=>{
  msg.shown=Math.min(full.length,(msg.shown||0)+step);
  render();
  if(msg.shown>=full.length){
   clearInterval(typeTimer);typeTimer=null;
  }
 },22);
}
function setBusy(v){
 busy=v;
 $('#b').innerHTML=v?STOP_ICO:SEND_ICO;
 $('#b').classList.toggle('cancel',v);
 $('#b').setAttribute('aria-label',v?'Отменить':'Отправить');
 $('#b').disabled=false;
 $('#plusBtn').disabled=v;
}
async function cancelRequest(){
 if(!busy)return;
 if(pollTimer){clearTimeout(pollTimer);pollTimer=null}
 stopTypeAnim(true);
 const jid=activeJobId;
 activeJobId=null;
 if(jid){try{await api('/api/cancel',{id:jid})}catch(e){}}
 const cur=sessions.find(s=>s.id===activeId);
 const last=cur&&cur.messages&&cur.messages[cur.messages.length-1];
 if(last&&last.role==='assistant'&&!last.done){
  last.done=true;last.open=false;last.text=last.text||'Запрос отменён.';last.shown=last.text.length;
  saveSessions();
 }
 setBusy(false);renderHistory();render(1);
}
$('#b').onclick=e=>{if(busy){e.preventDefault();cancelRequest()}};
const col=n=>'hsl('+((Math.max(0,models.findIndex(m=>m.name==n))*47)%360)+',62%,52%)';
const tr=()=>I18N[cfg.lang]||I18N.ru;
function applyLangUI(){
 const d=tr();
 document.documentElement.lang=cfg.lang;
 $('#t').placeholder=d.ph;$('#newBtn').textContent=d.newChat;$('#histSec').textContent=d.histSec;
 $('#addPhotoLbl').textContent=d.addPhoto;$('#addFileLbl').textContent=d.addFile;
 document.querySelectorAll('#langPop button').forEach(b=>b.classList.toggle('on',b.dataset.lang===cfg.lang));
 renderHistory();render();
}
function toggleLang(e){e.stopPropagation();$('#attachMenu').classList.remove('open');$('#langPop').classList.toggle('open')}
function setLang(code){cfg.lang=code;saveCfg();$('#langPop').classList.remove('open');applyLangUI()}
document.addEventListener('click',e=>{
 if(!e.target.closest('#langPop')&&!e.target.closest('#gear'))$('#langPop').classList.remove('open');
 if(!e.target.closest('#attachMenu')&&!e.target.closest('#plusBtn'))$('#attachMenu').classList.remove('open');
});
async function api(p,body,retry=1){
 const r=await fetch(p,{method:body?'POST':'GET',headers:{'X-Pass':pass},body:body?JSON.stringify(body):undefined});
 if(r.status===401&&retry){openKeyScreen();throw 0}
 return r.json()}
function renderHistory(){
 const d=tr();
 const list=sessions.filter(s=>Array.isArray(s.messages)&&s.messages.length>0);
 if(!list.length){$('#hl').innerHTML=`<div style="color:var(--mu);font-size:13px">${d.noChats}</div>`;return}
 $('#hl').innerHTML=list.map(s=>`<button type="button" class="hitem ${s.id===activeId?'on':''}" data-sid="${s.id}">${esc(s.title||'Чат')}</button>`).join('');
}
$('#hl').onclick=e=>{
 const btn=e.target.closest('[data-sid]');
 if(!btn||busy)return;
 stopTypeAnim(true);
 activeId=btn.dataset.sid;
 document.body.classList.remove('open');
 renderHistory();render(1);
};
function startFreshChat(){
 if(busy)return;
 stopTypeAnim(true);
 saveSessions();
 activeId=null;
 document.body.classList.remove('open');
 renderHistory();render(1);
}
function render(keep){
 const d=tr(),chat=currentMessages(),L=$('#log'),near=L.scrollHeight-L.scrollTop-L.clientHeight<140;
 let h='';
 if(!chat.length)h=`<div class="empty">${CENTER_LOGO_HTML}<h2>${d.title}</h2><p>${d.sub}</p>
 ${d.ex.map(x=>`<button class="ex" data-ex="${x}">${x}</button>`).join('')}</div>`;
 chat.forEach((m,i)=>{
  if(m.role=='user'){
   const atts=m.attachments||[];
   const attHtml=atts.length?`<div class="u-atts">${atts.map(a=>`<span class="u-chip">${a.thumb?`<img src="${a.thumb}" alt="">`:FILE_ICO}<span>${esc(a.name)}</span></span>`).join('')}</div>`:'';
   h+=`<div class="u">${esc(m.text)}${attHtml}</div>`;
   return;
  }
  const ev=m.room||[],who=[...new Set(ev.filter(e=>e.who!='Комната').map(e=>e.who))],names=m.names||[];
  const bad=n=>ev.some(e=>e.who==n&&e.text.startsWith('[ошибка'));
  const st=[...ev].reverse().find(e=>e.who=='Комната');
  if(ev.length){
  h+=`<div class="room"><button class="rh" data-r="${i}">${m.done?'<span style="font-size:18px">💬</span>':'<span class="spin"></span>'}
  <span class="t">${m.done?'Обсуждение':'Модели обсуждают…'}<small>${st?esc(st.text):'запуск'} · сообщений: ${ev.filter(e=>e.who!='Комната').length}</small>
  <div class="chips">${names.map(n=>`<span class="${bad(n)?'x':who.includes(n)?'y':''}" title="${n}" style="background:${col(n)}"></span>`).join('')}</div></span><span>${m.open?'▴':'▾'}</span></button>`;
  if(m.open)h+=ev.map((e,j)=>e.who=='Комната'?`<div class="ev st">${esc(e.text)}</div>`:
   `<div class="ev ${m.exp&&m.exp[j]?'x':''}" data-e="${i}:${j}"><div class="w"><span class="dot" style="background:${col(e.who)}"></span>${e.who}</div><div class="b">${esc(e.text)}</div></div>`).join('');
  h+='</div>'}
  else if(!m.done)h+=`<div class="room"><div class="rh"><span class="spin"></span><span class="t">${m.mode=='image'?'Рисую…':'Печатаю ответ…'}</span></div></div>`;
  if(m.images&&m.images.length)h+=`<div class="grid">${m.images.map(x=>x.url?`<figure><a href="${x.url.replace(/"/g,'%22')}" target="_blank"><img src="${x.url.replace(/"/g,'%22')}" loading="lazy"></a><figcaption>${x.who}</figcaption></figure>`:`<figure><figcaption>${x.who}: не получилось</figcaption></figure>`).join('')}</div>`;
  if(m.done&&m.text){
   const full=m.text;
   const shownLen=(typeof m.shown==='number')?m.shown:full.length;
   const isTyping=shownLen<full.length;
   const partText=full.slice(0,shownLen);
   h+=`<div class="a ${isTyping?'typing':''}" data-m="${i}">${md(partText)}</div><div class="tools"><button data-c="${i}">${d.copy}</button></div>`;
  }
 });
 $('#col').innerHTML=h;if(near||keep)L.scrollTop=1e9}
$('#col').onclick=e=>{const t=e.target,d=tr(),chat=currentMessages();let b;
 if(b=t.closest('[data-ex]')){$('#t').value=b.dataset.ex;$('#t').focus();return}
 if(b=t.closest('[data-r]')){const m=chat[b.dataset.r];m.open=!m.open;render();return}
 if(b=t.closest('[data-e]')){const[i,j]=b.dataset.e.split(':');const m=chat[i];m.exp=m.exp||{};m.exp[j]=!m.exp[j];render();return}
 if(b=t.closest('[data-m]')){const m=chat[b.dataset.m];if(m&&m.text&&m.shown<m.text.length){stopTypeAnim(false);m.shown=m.text.length;render();return}}
 if(b=t.closest('[data-c]')){navigator.clipboard&&navigator.clipboard.writeText(chat[b.dataset.c].text);b.textContent=d.copied;setTimeout(()=>b.textContent=d.copy,1500)}};
const T=$('#t');T.oninput=()=>{T.style.height='auto';T.style.height=Math.min(T.scrollHeight,window.innerHeight*.4)+'px'};
T.onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&matchMedia('(min-width:821px)').matches){e.preventDefault();$('#f').requestSubmit()}};
const nk=q=>q.toLowerCase().replace(/[^\p{L}\p{N}]+/gu,' ').trim();
const memo=()=>{try{return JSON.parse(localStorage.memo||'{}')}catch(x){return{}}};
function remember(q,a){const m=memo();m[nk(q)]=a;const k=Object.keys(m);if(k.length>60)delete m[k[0]];try{localStorage.memo=JSON.stringify(m)}catch(x){}}
const NOTE='\n\n(ответ из памяти, без интернета)';
function offline(task,atts){
 T.value='';T.style.height='auto';
 pendingAtts=[];renderAttachments();
 const cur=ensureActiveSession(task||(atts[0]&&atts[0].name)||'Вложение'),chat=cur.messages;
 const a=memo()[nk(task)];
 const txt=a?a+NOTE:'Нет интернета, и этого вопроса нет в памяти. Задайте его один раз при интернете, и потом он будет отвечать без сети.';
 chat.push({role:'user',text:task,attachments:atts},{role:'assistant',room:[],names:[],done:true,text:txt,shown:0});
 saveSessions();renderHistory();render(1);animateMessageText(chat[chat.length-1]);
}
$('#f').onsubmit=async e=>{e.preventDefault();
 if(busy){cancelRequest();return}
 if(!userName){openNameScreen();return}
 const task=T.value.trim();
 const atts=pendingAtts.slice();
 if(!task&&!atts.length)return;
 if(hasSwear(task)||hasSwear(userName)){
  const cur=ensureActiveSession(task||'Сообщение'),chat=cur.messages;
  chat.push({role:'user',text:task,attachments:atts},{role:'assistant',room:[],names:[],done:true,text:tr().swearWarn,shown:0});
  T.value='';T.style.height='auto';pendingAtts=[];renderAttachments();
  saveSessions();renderHistory();render(1);animateMessageText(chat[chat.length-1]);
  return;
 }
 const effectiveTask=task||(atts.length?`Разбери прикреплённые материалы: ${atts.map(x=>x.name).join(', ')}`:'');
 if(!navigator.onLine){offline(effectiveTask,atts);return}
 stopTypeAnim(true);
 setBusy(true);T.value='';T.style.height='auto';
 pendingAtts=[];renderAttachments();
 const cur=ensureActiveSession(effectiveTask),chat=cur.messages;
 const hist=chat.filter(m=>m.role=='user'||m.done).map(m=>({role:m.role,text:m.text||''})).filter(m=>m.text);
 chat.push({role:'user',text:task,attachments:atts});const m={role:'assistant',room:[],names:[],open:true,done:false,text:'',shown:0,mode:'auto'};chat.push(m);
 saveSessions();renderHistory();render(1);
 const apiAtts=atts.map(x=>({name:x.name,kind:x.kind,size:x.size,text:x.text}));
 try{const {id}=await api('/api/ask',{task:effectiveTask,history:hist,mode:'auto',lang:cfg.lang,attachments:apiAtts,user_name:userName});
  activeJobId=id;let n=0;
  while(busy&&activeJobId===id){
   await new Promise(r=>{pollTimer=setTimeout(r,700)});
   if(!busy||activeJobId!==id)break;
   const d=await api('/api/job?id='+id+'&since='+n);
   if(!busy||activeJobId!==id)break;
   m.room.push(...d.events);n+=d.events.length;if(d.names&&d.names.length)m.names=d.names;
   if(d.done){
    m.text=d.final||'';m.images=d.images||[];m.done=true;m.open=false;m.shown=0;
    if(m.text&&!atts.length&&!/^(Ошибка|Не подключено|Запрос отменён|Нельзя отправлять|\[ошибка)/.test(m.text))remember(effectiveTask,m.text);
    render();
    if(m.text)animateMessageText(m);
    break;
   }
   render();
  }
 }catch(x){if(busy){const a=memo()[nk(effectiveTask)];m.text=a?a+NOTE:'Не удалось связаться с сервером.';m.done=true;m.shown=0;render();if(m.text)animateMessageText(m)}}
 if(pollTimer){clearTimeout(pollTimer);pollTimer=null}
 activeJobId=null;
 saveSessions();setBusy(false);renderHistory();render(1)};
sessions.forEach(s=>{
 (s.messages||[]).forEach(m=>{if(m.role=='assistant'&&!m.done){m.done=true;m.text=m.text||'(прервано)'}if(m.role=='assistant'&&m.text){m.shown=m.text.length}})
});
saveSessions();
activeId=null;
applyLangUI();
initAccessFlow();
api('/api/models').then(ms=>{models=ms}).catch(()=>{});
if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js').catch(()=>{});
</script></body></html>
"""

ADMIN_PAGE = r"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
""" + FONT_HEAD + r"""
<title>Syntrating · Админ-панель</title>
<style>
:root{--bg:#f4f5f8;--pn:#fff;--tx:#151a26;--mu:#667085;--ln:#e3e6ec;--ac:#3b4cca;--as:#eceefc;--ok:#1a9d6b;--er:#d1394a;--wa:#b56b00;--font-sans:"Inter",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;--font-mono:"JetBrains Mono",ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
@media(prefers-color-scheme:dark){:root{--bg:#0f1219;--pn:#171b24;--tx:#e9ecf3;--mu:#8e98aa;--ln:#272d3a;--ac:#8a9bff;--as:#1d2440;--wa:#e5a93c}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--tx);font:400 14.5px/1.55 var(--font-sans);-webkit-font-smoothing:antialiased}
code,pre{font-family:var(--font-mono)}
.wrap{max-width:1180px;margin:0 auto;padding:20px 16px 48px;display:flex;flex-direction:column;gap:16px}
.top{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px}
.top h1{margin:0;font-size:20px}
.actions{display:flex;flex-wrap:wrap;gap:8px}
button,a.btn{font:600 13.5px/1 var(--font-sans);padding:10px 14px;border-radius:11px;border:1px solid var(--ln);background:var(--pn);color:var(--tx);cursor:pointer;text-decoration:none;display:inline-flex;align-items:center;gap:6px}
button.pri{background:var(--ac);border-color:var(--ac);color:#fff}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px}
.card{background:var(--pn);border:1px solid var(--ln);border-radius:14px;padding:12px 14px}
.card small{display:block;color:var(--mu);font-size:12px}
.card b{font-size:20px;margin-top:4px;display:block}
.tbl-wrap{background:var(--pn);border:1px solid var(--ln);border-radius:14px;overflow:auto}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:9px 11px;border-bottom:1px solid var(--ln);text-align:left;white-space:nowrap}
th{color:var(--mu);font-weight:600;background:var(--bg)}
tr:last-child td{border-bottom:0}
.pill{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600}
.pill.ok{background:rgba(26,157,107,.14);color:var(--ok)}
.pill.er{background:rgba(209,57,74,.14);color:var(--er)}
.pill.wa{background:rgba(181,107,0,.15);color:var(--wa)}
textarea{width:100%;min-height:220px;background:var(--pn);color:var(--tx);border:1px solid var(--ln);border-radius:14px;padding:12px;font:12.5px/1.5 var(--font-mono)}
.msg{font-size:13px;color:var(--ok);min-height:18px}
</style></head><body>
<div class="wrap">
 <div class="top">
  <h1>Syntrating · Полная админ-панель</h1>
  <div class="actions">
   <a class="btn" href="/">← В чат</a>
   <button onclick="loadState()">Обновить</button>
   <button class="pri" onclick="resetDead()">Сбросить паузы моделей</button>
   <button onclick="restoreGitHub()">Вернуть список из GitHub</button>
  </div>
 </div>
 <div id="cards" class="cards"></div>
 <div class="tbl-wrap">
  <table>
   <thead>
    <tr><th>#</th><th>Название</th><th>Провайдер</th><th>ID модели</th><th>Тип</th><th>Ключ</th><th>Пауза</th><th>Вызовы / OK / Ош.</th><th>Замен</th><th>Статус</th></tr>
   </thead>
   <tbody id="tbody"></tbody>
  </table>
 </div>
 <div>
  <div style="margin-bottom:6px;font-weight:600">Редактор models.json</div>
  <textarea id="jsonBox"></textarea>
  <div style="margin-top:8px;display:flex;align-items:center;gap:12px">
   <button class="pri" onclick="saveJson()">Сохранить models.json</button>
   <span id="statusMsg" class="msg"></span>
  </div>
 </div>
</div>
<script>
const $=s=>document.querySelector(s);
const esc=s=>String(s||'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
let pass=localStorage.pass||'';
async function req(p,body){
 const r=await fetch(p,{method:body?'POST':'GET',headers:{'X-Pass':pass},body:body?JSON.stringify(body):undefined});
 if(r.status===401){const x=prompt('Ключ доступа (ACCESS_PASSWORD)');if(x===null)throw 0;pass=x;localStorage.pass=x;return req(p,body)}
 return r.json();
}
function paint(d){
 const ms=d.models||[];
 const withKey=ms.filter(m=>m.key).length;
 const deadCnt=ms.filter(m=>m.dead).length;
 $('#cards').innerHTML=`
  <div class="card"><small>Всего моделей</small><b>${ms.length}</b></div>
  <div class="card"><small>С подключённым ключом</small><b>${withKey}</b></div>
  <div class="card"><small>На паузе (лимиты)</small><b>${deadCnt}</b></div>
  <div class="card"><small>Активных задач</small><b>${d.active_jobs||0}</b></div>
  <div class="card"><small>Пауза / Совет макс.</small><b>${d.dead_for}с / ${d.council_max}</b></div>`;
 $('#tbody').innerHTML=ms.map((m,i)=>`<tr>
  <td>${i+1}</td>
  <td><b>${esc(m.name)}</b></td>
  <td>${esc(m.provider)}</td>
  <td><code>${esc(m.id)}</code></td>
  <td>${esc(m.kind||'text')}</td>
  <td><span class="pill ${m.key?'ok':'er'}">${m.key?'Есть':'Нет'}</span></td>
  <td><span class="pill ${m.dead?'wa':'ok'}">${m.dead?('Пауза '+m.dead_left+'с'):'Активна'}</span></td>
  <td>${m.calls||0} / ${m.ok||0} / ${m.err||0}</td>
  <td>${m.switches||0}</td>
  <td>${esc(m.last_status||'ожидание')}</td>
 </tr>`).join('');
 $('#jsonBox').value=JSON.stringify(ms.map(({name,provider,id,kind,fallback,base_url})=>{
  const o={name,provider,id,kind:kind||'text'};
  if(fallback&&fallback.length)o.fallback=fallback;
  if(base_url)o.base_url=base_url;
  return o;
 }),null,2);
}
async function loadState(){paint(await req('/api/admin/state'));$('#statusMsg').textContent='Данные обновлены'}
async function resetDead(){paint(await req('/api/admin/reset-dead',{}));$('#statusMsg').textContent='Паузы моделей сброшены'}
async function restoreGitHub(){paint(await req('/api/admin/restore-github',{}));$('#statusMsg').textContent='Список возвращён из GitHub'}
async function saveJson(){
 try{
  const parsed=JSON.parse($('#jsonBox').value);
  paint(await req('/api/admin/save-models',{models:parsed}));
  $('#statusMsg').textContent='models.json сохранён';
 }catch(e){$('#statusMsg').textContent='Ошибка JSON: '+e.message}
}
loadState().catch(()=>{});
</script></body></html>
"""


def run_server():
    port = int(os.environ.get("PORT", "8000"))
    pw = os.environ.get("ACCESS_PASSWORD")
    if pw:
        print(f"[Syntrating] Ключ доступа активен: {pw}", flush=True)
    srv = ThreadingHTTPServer(("0.0.0.0", port), H)
    print(f"[Syntrating] Запущен на http://0.0.0.0:{port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    run_server()