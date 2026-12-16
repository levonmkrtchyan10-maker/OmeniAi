"""Админ-панель Syntrating.

Подключается к app.py без его переписывания (см. main.py): добавляет
  /admin                  страница админ-панели (вход по ADMIN_PASSWORD)
  /api/report             жалоба от пользователя (кнопка «Пожаловаться»)
  /api/client-error       автоматическое сообщение об ошибке в браузере
  /api/admin/data|action  данные и действия панели (только с паролем админа)
Пароли пользователей хранятся только в виде хеша (PBKDF2): показать их нельзя ни вам, ни кому-либо.
"""
import atexit, hashlib, hmac, json, os, secrets, signal, sys, threading, time, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.environ.get("DATA_FILE", os.path.join(HERE, "data.json"))
LOCK = threading.RLock()
START = time.time()
STATS = {"asks": 0, "models": {}}
MODEL_METRICS = {}
FAILS, RATE = {}, {}
APP = None
RAW_HAS_KEY = None
DATA = {"users": [], "reports": [], "events": [], "disabled": []}


def _blocked_set():
    raw = os.environ.get("BLOCKED_MODELS", "")
    return {x.strip().lower() for x in raw.split(",") if x.strip()}


def _is_blocked_item(item, blocked):
    if not blocked:
        return False
    if isinstance(item, dict):
        name = str(item.get("name") or "").strip().lower()
        mid = str(item.get("id") or "").strip().lower()
        return name in blocked or mid in blocked
    return str(item or "").strip().lower() in blocked


def _clean_model_container(obj, blocked):
    if not blocked:
        return False
    changed = False
    if isinstance(obj, list):
        filtered = [x for x in obj if not _is_blocked_item(x, blocked)]
        if len(filtered) != len(obj):
            obj[:] = filtered
            changed = True
    elif isinstance(obj, dict):
        keys = [k for k, v in obj.items() if _is_blocked_item(k, blocked) or _is_blocked_item(v, blocked)]
        for k in keys:
            obj.pop(k, None)
            changed = True
    return changed


def _prune_models(app, admin=None, persist=False):
    blocked = _blocked_set()
    if not blocked:
        return False

    changed = False
    for attr in ("MODELS", "models", "ITEMS", "CACHE"):
        cur = getattr(app, attr, None)
        if isinstance(cur, (list, dict)) and _clean_model_container(cur, blocked):
            changed = True

    if isinstance(getattr(app, "DEAD", None), dict):
        for k in [k for k in app.DEAD if _is_blocked_item(k, blocked)]:
            app.DEAD.pop(k, None)
            changed = True

    if admin is not None:
        lock = getattr(admin, "LOCK", None) or LOCK
        with lock:
            for attr in ("MODELS", "models", "ITEMS", "CACHE", "PROVIDER_MODELS"):
                cur = getattr(admin, attr, None)
                if isinstance(cur, (list, dict)) and _clean_model_container(cur, blocked):
                    changed = True

            data_obj = getattr(admin, "DATA", None)
            if isinstance(data_obj, dict) and isinstance(data_obj.get("disabled"), list):
                new_dis = [x for x in data_obj["disabled"] if not _is_blocked_item(x, blocked)]
                if len(new_dis) != len(data_obj["disabled"]):
                    data_obj["disabled"][:] = new_dis
                    changed = True

            for metrics_obj in (
                getattr(admin, "MODEL_METRICS", None),
                (getattr(admin, "STATS", None) or {}).get("models"),
            ):
                if isinstance(metrics_obj, dict):
                    for k in [k for k in metrics_obj if _is_blocked_item(k, blocked)]:
                        metrics_obj.pop(k, None)
                        changed = True

        if persist and changed and hasattr(admin, "_save") and callable(admin._save):
            try:
                admin._save()
            except Exception:
                pass

    return changed


def _rec_model(name, ok=None, status=None, switched=False):
    if not name:
        return
    with LOCK:
        m = MODEL_METRICS.setdefault(name, {"calls": 0, "ok": 0, "err": 0, "switches": 0, "last": "ожидание", "ts": 0})
        if ok is True:
            m["calls"] += 1
            m["ok"] += 1
            m["last"] = status or "OK"
            m["ts"] = time.time()
        elif ok is False:
            m["calls"] += 1
            m["err"] += 1
            m["last"] = str(status or "ошибка")[:140]
            m["ts"] = time.time()
        elif status:
            m["last"] = str(status)[:140]
            m["ts"] = time.time()
        if switched:
            m["switches"] += 1
        STATS.setdefault("models", {})[name] = dict(m)
    _save()


# ---------- хранилище: файл или постоянная база Upstash Redis ----------
DB_KEYS = ("users", "reports", "events", "disabled")
R_URL = (os.environ.get("UPSTASH_REDIS_REST_URL") or "").rstrip("/")
R_TOKEN = os.environ.get("UPSTASH_REDIS_REST_TOKEN") or ""
REMOTE = bool(R_URL and R_TOKEN)
PREFIX = os.environ.get("DB_PREFIX", "syntrating:")
SAVE_EVERY = float(os.environ.get("SAVE_EVERY", "5"))
RUNTIME = os.path.join(HERE, "models.runtime.json")
ORIG_CFG = None
LAST = {}
STORE = {"mode": "upstash" if REMOTE else "file", "ready": False, "error": ""}
_timer = None


def _r(*cmd):
    req = urllib.request.Request(R_URL, json.dumps(list(cmd)).encode(), {
        "Authorization": "Bearer " + R_TOKEN, "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        d = json.load(resp)
    if d.get("error"):
        raise RuntimeError(d["error"])
    return d.get("result")


def _err(e):
    STORE["error"] = "%s: %s" % (type(e).__name__, str(e)[:100])
    print("[admin] хранилище:", STORE["error"], flush=True)


def _load():
    if REMOTE:
        try:
            _r("PING")
            for k in DB_KEYS:
                raw = _r("GET", PREFIX + k)
                if raw:
                    DATA[k] = json.loads(raw)
                    LAST[k] = raw
            raw_stats = _r("GET", PREFIX + "stats")
            if raw_stats:
                st_loaded = json.loads(raw_stats)
                STATS.update(st_loaded)
                if isinstance(st_loaded.get("models"), dict):
                    MODEL_METRICS.update(st_loaded["models"])
                LAST["stats"] = raw_stats
            STORE["ready"], STORE["error"] = True, ""
            print("[admin] Upstash подключён успешно.", flush=True)
            return
        except Exception as e:
            _err(e)
            print("[admin] Upstash недоступен: изменения не будут записаны в него, чтобы не затереть данные.", flush=True)
    try:
        with open(DATA_FILE, encoding="utf-8") as f:
            loaded = json.load(f)
            for k in DB_KEYS:
                if k in loaded:
                    DATA[k] = loaded[k]
            if "stats" in loaded and isinstance(loaded["stats"], dict):
                STATS.update(loaded["stats"])
                if isinstance(loaded["stats"].get("models"), dict):
                    MODEL_METRICS.update(loaded["stats"]["models"])
    except Exception:
        pass


def _schedule(delay):
    global _timer
    with LOCK:
        if _timer is None:
            _timer = threading.Timer(delay, _flush)
            _timer.daemon = True
            _timer.start()


def _save():
    _schedule(SAVE_EVERY if REMOTE else 1.0)


def _flush():
    global _timer
    with LOCK:
        if _timer is not None:
            _timer.cancel()
            _timer = None
        STATS["models"] = {k: dict(v) for k, v in MODEL_METRICS.items()}
        snap = {k: json.dumps(DATA[k], ensure_ascii=False) for k in DB_KEYS}
        snap["stats"] = json.dumps(STATS, ensure_ascii=False)
    try:
        tmp = DATA_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("{" + ",".join("%s:%s" % (json.dumps(k), v) for k, v in snap.items()) + "}")
        os.replace(tmp, DATA_FILE)
    except Exception as e:
        print("[admin] не удалось записать файл:", str(e)[:100], flush=True)
    if REMOTE and STORE["ready"]:
        failed = False
        for k, v in snap.items():
            if LAST.get(k) != v:
                try:
                    _r("SET", PREFIX + k, v)
                    LAST[k] = v
                    STORE["error"] = ""
                except Exception as e:
                    failed = True
                    _err(e)
        if failed:
            _schedule(20)


atexit.register(_flush)


def log_event(kind, model="", text=""):
    with LOCK:
        text = str(text)[:400]
        last = DATA["events"][-1] if DATA["events"] else None
        if last and last["kind"] == kind and last["model"] == model and last["text"] == text and time.time() - last["ts"] < 60:
            return
        DATA["events"].append({"ts": time.time(), "kind": kind, "model": model, "text": text})
        del DATA["events"][:-300]
    _save()


def notify(text):
    """Отправка в Telegram, если заданы TELEGRAM_BOT_TOKEN и TELEGRAM_CHAT_ID."""
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (tok and chat):
        return

    def go():
        try:
            req = urllib.request.Request("https://api.telegram.org/bot%s/sendMessage" % tok,
                                         json.dumps({"chat_id": chat, "text": text[:3500]}).encode(),
                                         {"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=15).read()
        except Exception as e:
            print("[telegram] не отправлено:", type(e).__name__, flush=True)
    threading.Thread(target=go, daemon=True).start()


# ---------- пользователи (пароли только в виде хеша) ----------
def hash_pw(pw, salt=None, iters=200000):
    salt = salt or secrets.token_hex(8)
    return "pbkdf2$%d$%s$%s" % (iters, salt, hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), iters).hex())


def check_pw(pw, stored):
    try:
        _, iters, salt, h = stored.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), int(iters)).hex()
        return hmac.compare_digest(calc, h)
    except Exception:
        return False


def create_user(name, email="", password="", note=""):
    name, email = (name or "").strip(), (email or "").strip().lower()
    if not name:
        raise ValueError("Укажите имя")
    if password and len(password) < 6:
        raise ValueError("Пароль не короче 6 символов")
    with LOCK:
        if email and any(u["email"] == email for u in DATA["users"]):
            raise ValueError("Пользователь с таким email уже есть")
        u = {"id": secrets.token_hex(4), "name": name[:60], "email": email[:120], "created": time.time(),
             "last_seen": None, "blocked": False, "note": (note or "")[:200],
             "pw": hash_pw(password) if password else ""}
        DATA["users"].append(u)
        _save()
        return u


def public_user(u):
    return {k: v for k, v in u.items() if k != "pw"} | {"has_password": bool(u.get("pw"))}


# ---------- защита ----------
def ip_of(h):
    xf = (h.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    return xf or h.client_address[0]


def mask_ip(ip):
    if ":" in ip:
        return ip.split(":")[0] + ":…"
    p = ip.split(".")
    return ".".join(p[:3] + ["x"]) if len(p) == 4 else ip[:20]


def _prune_bucket(bucket, ip, t, window):
    recent = [x for x in bucket.get(ip, []) if t - x < window]
    if recent:
        bucket[ip] = recent
    else:
        bucket.pop(ip, None)
    if len(bucket) > 2000:
        for k in list(bucket.keys())[:500]:
            if not [x for x in bucket.get(k, []) if t - x < window]:
                bucket.pop(k, None)
    return recent


def admin_state(h):
    pw = os.environ.get("ADMIN_PASSWORD")
    if not pw:
        return "off"
    ip, t = ip_of(h), time.time()
    with LOCK:
        recent = _prune_bucket(FAILS, ip, t, 900)
        if len(recent) >= 8:
            return "locked"
        ok = hmac.compare_digest((h.headers.get("X-Admin") or "").encode("utf-8", "replace"), pw.encode("utf-8"))
        if not ok:
            recent.append(t)
            FAILS[ip] = recent
        return ok


def rate_ok(ip, limit=10, window=600):
    t = time.time()
    with LOCK:
        recent = _prune_bucket(RATE, ip, t, window)
        if len(recent) >= limit:
            return False
        recent.append(t)
        RATE[ip] = recent
        return True


def read_json(h, limit=30000):
    n = int(h.headers.get("Content-Length") or 0)
    if n > limit:
        raise ValueError("Слишком большой запрос")
    return json.loads(h.rfile.read(n) or b"{}")


# ---------- жалобы и ошибки от пользователей ----------
def _report(h, kind):
    if not h.authed():
        h.send({"error": "auth"}, 401)
        return True
    ip = ip_of(h)
    if not rate_ok(ip):
        h.send({"error": "Слишком часто. Попробуйте позже."}, 429)
        return True
    d = read_json(h)
    ua = str(d.get("ua", ""))[:150]
    if kind == "client_error":
        log_event("client_error", "", "%s | %s" % (str(d.get("text", ""))[:300], ua[:80]))
        h.send({"ok": True})
        return True
    r = {"id": secrets.token_hex(4), "ts": time.time(), "status": "new",
         "text": str(d.get("text", ""))[:1000], "question": str(d.get("question", ""))[:2000],
         "answer": str(d.get("answer", ""))[:4000], "lang": str(d.get("lang", ""))[:5],
         "ip": mask_ip(ip), "ua": ua}
    with LOCK:
        DATA["reports"].append(r)
        del DATA["reports"][:-500]
        _save()
    notify("🚩 Жалоба в Syntrating\n%s\n\nВопрос: %s\nОтвет: %s\n\nПанель: /admin" % (
        r["text"] or "(без комментария)", r["question"][:300] or "—", r["answer"][:300] or "—"))
    h.send({"ok": True})
    return True


def _models_source():
    if STORE["mode"] == "upstash" and STORE["ready"]:
        try:
            if _r("GET", PREFIX + "models"):
                return "Upstash Redis"
        except Exception:
            pass
    if os.path.exists(RUNTIME):
        return "models.runtime.json"
    if os.path.exists(ORIG_CFG):
        return "models.json"
    return "DEFAULT (app.py)"


# ---------- данные и действия панели ----------
def snapshot():
    app, now = APP, time.time()
    cool = []
    models = []
    with LOCK:
        dead_snap = dict(app.DEAD)
        disabled_snap = set(DATA["disabled"])
        asks_count = STATS["asks"]
        reports_copy = list(DATA["reports"])
        events_copy = list(DATA["events"])
        users_copy = list(DATA["users"])
        metrics_snap = {k: dict(v) for k, v in MODEL_METRICS.items()}
    dead_for = int(getattr(app, "DEAD_FOR", 120))
    for m in app.load():
        left = max(0, int(dead_for - (now - dead_snap.get(m["name"], 0))))
        if left > 0:
            cool.append({"name": m["name"], "left": left})
        mt = metrics_snap.get(m["name"], {})
        models.append({
            "name": m["name"], "provider": m["provider"], "id": m["id"], "kind": m.get("kind", "text"),
            "key": bool(RAW_HAS_KEY(m)), "disabled": m["name"] in disabled_snap,
            "dead": left > 0, "dead_left": left,
            "calls": mt.get("calls", 0), "ok": mt.get("ok", 0), "err": mt.get("err", 0),
            "switches": mt.get("switches", 0), "last_status": mt.get("last", "ожидание"),
            "last_ts": mt.get("ts", 0),
        })
    ev24 = [e for e in events_copy if now - e["ts"] < 86400]
    ov = {"asks": asks_count, "uptime": int(now - START),
          "reports_new": sum(1 for r in reports_copy if r["status"] == "new"),
          "reports_total": len(reports_copy),
          "errors_24h": sum(1 for e in ev24 if e["kind"] in ("error", "client_error")),
          "limits_24h": sum(1 for e in ev24 if e["kind"] == "limit"),
          "users_total": len(users_copy), "users_blocked": sum(1 for u in users_copy if u["blocked"]),
          "models_ready": sum(1 for m in models if m["key"] and not m["disabled"]), "models_total": len(models),
          "cooldown": cool, "storage": STORE["mode"], "storage_ok": STORE["ready"] or not REMOTE,
          "storage_error": STORE["error"], "models_custom": APP.CFG == RUNTIME,
          "models_source": _models_source(),
          "telegram": bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))}
    return {"overview": ov, "reports": reports_copy[::-1], "events": events_copy[::-1],
            "users": [public_user(u) for u in users_copy], "models": models,
            "providers": sorted(list(app.KEYS) + ["pollinations"])}


def act(d):
    a = d.get("action")
    with LOCK:
        if a == "report_status":
            for r in DATA["reports"]:
                if r["id"] == d.get("id"):
                    r["status"] = "done" if d.get("status") == "done" else "new"
        elif a == "report_delete":
            DATA["reports"] = [r for r in DATA["reports"] if r["id"] != d.get("id")]
        elif a == "reports_clear_done":
            DATA["reports"] = [r for r in DATA["reports"] if r["status"] != "done"]
        elif a == "events_clear":
            DATA["events"] = []
        elif a == "user_add":
            create_user(d.get("name"), d.get("email"), d.get("password"), d.get("note"))
        elif a == "user_block":
            for u in DATA["users"]:
                if u["id"] == d.get("id"):
                    u["blocked"] = bool(d.get("blocked"))
        elif a == "user_delete":
            DATA["users"] = [u for u in DATA["users"] if u["id"] != d.get("id")]
        elif a == "user_password":
            pw = d.get("password") or ""
            if len(pw) < 6:
                raise ValueError("Пароль не короче 6 символов")
            for u in DATA["users"]:
                if u["id"] == d.get("id"):
                    u["pw"] = hash_pw(pw)
        elif a == "model_toggle":
            name = d.get("name")
            if d.get("disabled") and name not in DATA["disabled"]:
                DATA["disabled"].append(name)
            if not d.get("disabled") and name in DATA["disabled"]:
                DATA["disabled"].remove(name)
        elif a == "model_add":
            name, prov, mid = (d.get("name") or "").strip()[:60], d.get("provider"), (d.get("id") or "").strip()[:200]
            kind = d.get("kind") if d.get("kind") in ("text", "image") else "text"
            if not name or not mid:
                raise ValueError("Укажите название и id модели")
            if prov not in APP.KEYS and prov != "pollinations":
                raise ValueError("Неизвестный провайдер")
            models = APP.load()
            if any(m["name"] == name for m in models):
                raise ValueError("Модель с таким названием уже есть")
            m = {"name": name, "provider": prov, "id": mid, "kind": kind}
            if kind == "image":
                m["fallback"] = []
            models.append(m)
            _write_models(models)
        elif a == "models_reset":
            _models_reset()
        elif a == "models_seed_default":
            _models_seed_default()
        elif a == "cooldown_reset":
            APP.DEAD.clear()
        elif a == "model_delete":
            models = [m for m in APP.load() if m["name"] != d.get("name")]
            _write_models(models)
            if d.get("name") in DATA["disabled"]:
                DATA["disabled"].remove(d.get("name"))
        else:
            raise ValueError("Неизвестное действие")
        _save()
    return {"ok": True}


def _write_models(models):
    APP.CFG = RUNTIME
    with open(RUNTIME, "w", encoding="utf-8") as f:
        json.dump(models, f, ensure_ascii=False, indent=2)
    if REMOTE and STORE["ready"]:
        try:
            _r("SET", PREFIX + "models", json.dumps(models, ensure_ascii=False))
        except Exception as e:
            _err(e)


def _models_seed_default():
    default_list = list(getattr(APP, "DEFAULT", [])) or list(getattr(APP, "FREE", []))
    APP.DEAD.clear()
    with open(ORIG_CFG, "w", encoding="utf-8") as f:
        json.dump(default_list, f, ensure_ascii=False, indent=2)
    _write_models(default_list)


def _models_reset():
    APP.CFG = ORIG_CFG
    try:
        os.remove(RUNTIME)
    except OSError:
        pass
    if REMOTE and STORE["ready"]:
        try:
            _r("DEL", PREFIX + "models")
        except Exception as e:
            _err(e)


def handle(h, method):
    path = urllib.parse.urlparse(h.path).path
    if method == "GET" and path in ("/admin", "/admin/"):
        h.send(ADMIN_PAGE, ctype="text/html")
        return True
    if path not in ("/api/report", "/api/client-error") and not path.startswith("/api/admin/"):
        return False
    try:
        if method == "POST" and path == "/api/report":
            return _report(h, "complaint")
        if method == "POST" and path == "/api/client-error":
            return _report(h, "client_error")
        st = admin_state(h)
        if st == "off":
            h.send({"error": "ADMIN_PASSWORD не задан (Render → Environment)"}, 503)
        elif st == "locked":
            h.send({"error": "Слишком много попыток. Подождите 15 минут."}, 429)
        elif not st:
            h.send({"error": "Неверный пароль"}, 401)
        elif method == "GET" and path == "/api/admin/data":
            h.send(snapshot())
        elif method == "POST" and path == "/api/admin/action":
            h.send(act(read_json(h)))
        else:
            h.send({"error": "not found"}, 404)
    except ValueError as e:
        h.send({"error": str(e)}, 400)
    except Exception as e:
        h.send({"error": "Ошибка сервера: %s" % str(e)[:120]}, 500)
    return True


# ---------- подключение к app.py ----------
INJECT = r"""
const RTX={
 ru:{btn:'Пожаловаться',problem:'Сообщить о проблеме',ask:'Опишите, что не так (можно оставить пустым). Администратору будут отправлены этот вопрос и ответ.',askp:'Опишите проблему, администратор её получит.',thanks:'Отправлено. Спасибо!',fail:'Не удалось отправить.'},
 hy:{btn:'Բողոքել',problem:'Հայտնել խնդրի մասին',ask:'Նկարագրեք, թե ինչն է սխալ (կարելի է դատարկ թողնել)։ Ադմինիստրատորին կուղարկվեն այս հարցը և պատասխանը։',askp:'Նկարագրեք խնդիրը, ադմինիստրատորը կստանա այն։',thanks:'Ուղարկված է։ Շնորհակալություն։',fail:'Չհաջողվեց ուղարկել։'},
 en:{btn:'Report',problem:'Report a problem',ask:'Describe what is wrong (optional). This question and answer will be sent to the administrator.',askp:'Describe the problem; the administrator will receive it.',thanks:'Sent. Thank you!',fail:'Could not send.'}
};
function rt(k){return (RTX[cfg.lang]||RTX.ru)[k]}
async function sendReport(body){
 const r=await fetch('/api/report',{method:'POST',headers:{'X-Pass':pass,'Content-Type':'application/json'},body:JSON.stringify(body)});
 return r.ok}
async function reportAnswer(chat,i,btn){
 const m=chat[i];let q='';for(let j=i-1;j>=0;j--){if(chat[j].role==='user'){q=chat[j].text;break}}
 const c=prompt(rt('ask'),'');if(c===null)return;
 let ok=false;try{ok=await sendReport({text:c,question:q,answer:m.text||'',lang:cfg.lang,ua:navigator.userAgent})}catch(e){}
 btn.textContent=ok?rt('thanks'):rt('fail')}
async function reportProblem(){
 const c=prompt(rt('askp'),'');if(c===null||!c.trim())return;
 let ok=false;try{ok=await sendReport({text:c,lang:cfg.lang,ua:navigator.userAgent})}catch(e){}
 alert(ok?rt('thanks'):rt('fail'))}
let _errs=0;
function sendErr(t){if(_errs++>4)return;try{fetch('/api/client-error',{method:'POST',headers:{'X-Pass':pass,'Content-Type':'application/json'},body:JSON.stringify({text:String(t).slice(0,500),ua:navigator.userAgent})}).catch(()=>{})}catch(e){}}
addEventListener('error',e=>sendErr((e.message||'error')+' @'+(e.lineno||'')));
addEventListener('unhandledrejection',e=>sendErr('promise: '+((e.reason&&e.reason.message)||e.reason)));
"""

PAGE_PATCHES = [
    ('<div class="tools"><button data-c="${i}">${d.copy}</button></div>',
     '<div class="tools"><button data-c="${i}">${d.copy}</button><button data-rp="${i}">${rt(\'btn\')}</button></div>'),
    ("if(b=t.closest('[data-c]'))",
     "if(b=t.closest('[data-rp]')){reportAnswer(chat,+b.dataset.rp,b);return}\n if(b=t.closest('[data-c]'))"),
    ('<div class="drawer-foot">',
     '<button class="btn" onclick="reportProblem()">⚠ <span id="rpLabel">Сообщить о проблеме</span></button>\n <div class="drawer-foot">'),
    ("$('#newBtn').textContent=d.newChat;",
     "$('#newBtn').textContent=d.newChat;{const l=document.getElementById('rpLabel');if(l)l.textContent=rt('problem')}"),
]


def patch_page(page):
    ok = True
    for old, new in PAGE_PATCHES:
        if old in page:
            page = page.replace(old, new, 1)
        else:
            ok = False
            print("[admin] не найдено место для кнопки жалобы:", old[:50], flush=True)
    if ok and "<script>" in page:
        page = page.replace("<script>", "<script>\n" + INJECT, 1)
    elif not ok:
        print("[admin] кнопка «Пожаловаться» не добавлена (страница изменилась). Админ-панель работает.", flush=True)
    return page


def install(app):
    global APP, RAW_HAS_KEY, ORIG_CFG
    APP, RAW_HAS_KEY, ORIG_CFG = app, app.has_key, app.CFG
    _load()
    if REMOTE and STORE["ready"]:
        try:
            raw = _r("GET", PREFIX + "models")
            if raw:
                with open(RUNTIME, "w", encoding="utf-8") as f:
                    f.write(raw)
                app.CFG = RUNTIME
        except Exception as e:
            _err(e)

    def _on_sig(sig, frm):
        _flush()
        sys.exit(0)

    for sig_name in ("SIGTERM", "SIGINT"):
        if hasattr(signal, sig_name):
            try:
                signal.signal(getattr(signal, sig_name), _on_sig)
            except Exception:
                pass

    app.has_key = lambda m: m["name"] not in DATA["disabled"] and RAW_HAS_KEY(m)

    orig_ac = app.ask_checked

    def ask_checked(m, *a, **kw):
        try:
            res = orig_ac(m, *a, **kw)
            _rec_model(m["name"], ok=True, status="OK")
            return res
        except app.Soft as e:
            _rec_model(m["name"], ok=False, status=str(e) or "лимит/пауза")
            log_event("limit", m["name"], e)
            raise
        except Exception as e:
            _rec_model(m["name"], ok=False, status=str(e) or "ошибка")
            log_event("error", m["name"], e)
            raise
    app.ask_checked = ask_checked

    orig_safe = app.safe

    def safe(m, *a, **kw):
        out = orig_safe(m, *a, **kw)
        if isinstance(out, tuple):
            txt, via = out[0], out[1]
            if via:
                _rec_model(via, ok=True, status="OK (резерв)", switched=True)
                _rec_model(m["name"], status=f"заменена на {via}", switched=True)
            if str(txt).startswith("Сейчас не удалось получить ответ") or str(txt).startswith("Сейчас лимиты"):
                log_event("error", m["name"], "Все модели недоступны (лимиты или неверные ключи)")
        return out
    app.safe = safe

    orig_run = app.run

    def run(job, *a, **kw):
        with LOCK:
            STATS["asks"] += 1
        _save()
        orig_run(job, *a, **kw)
        if str(job.get("final") or "").startswith("Ошибка:"):
            log_event("error", "", job["final"])
    app.run = run

    def authed(self):
        pw = os.environ.get("ACCESS_PASSWORD")
        return not pw or hmac.compare_digest((self.headers.get("X-Pass") or "").encode("utf-8", "replace"),
                                             pw.encode("utf-8"))
    app.H.authed = authed

    og, op = app.H.do_GET, app.H.do_POST

    def do_GET(self):
        if not handle(self, "GET"):
            og(self)

    def do_POST(self):
        if not handle(self, "POST"):
            op(self)
    app.H.do_GET, app.H.do_POST = do_GET, do_POST
    app.PAGE = patch_page(app.PAGE)
    _prune_models(app, sys.modules.get(__name__), persist=True)


# ---------- страница админ-панели ----------
ADMIN_PAGE = r"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="robots" content="noindex">
<meta name="theme-color" content="#3b4cca">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
<title>Syntrating · Админ</title>
<style>
:root{--bg:#f4f5f8;--pn:#fff;--tx:#151a26;--mu:#667085;--ln:#e3e6ec;--ac:#3b4cca;--as:#eceefc;--ok:#1a9d6b;--er:#d1394a;--wn:#b7791f;--font-sans:"Inter",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;--font-mono:"JetBrains Mono",ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
@media(prefers-color-scheme:dark){:root{--bg:#0f1219;--pn:#171b24;--tx:#e9ecf3;--mu:#8e98aa;--ln:#272d3a;--ac:#8a9bff;--as:#1d2440;--wn:#e0b252}}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;background:var(--bg);color:var(--tx);font:400 15px/1.55 var(--font-sans);-webkit-font-smoothing:antialiased;padding-bottom:40px}
code,pre{font-family:var(--font-mono)}
button,input,select{font:inherit;color:inherit}
button{cursor:pointer}
header{position:sticky;top:0;z-index:5;background:var(--pn);border-bottom:1px solid var(--ln);padding:12px 14px;padding-top:max(12px,env(safe-area-inset-top));display:flex;align-items:center;gap:10px}
header b{flex:1}
.wrap{max-width:960px;margin:0 auto;padding:14px}
#tabs{display:flex;gap:6px;overflow-x:auto;padding:10px 14px;max-width:960px;margin:0 auto}
#tabs button{flex-shrink:0;padding:9px 14px;border:1px solid var(--ln);border-radius:20px;background:var(--pn)}
#tabs button.on{background:var(--ac);border-color:var(--ac);color:#fff}
.card{background:var(--pn);border:1px solid var(--ln);border-radius:14px;padding:14px;margin-bottom:10px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:10px;margin-bottom:10px}
.num{font-size:26px;font-weight:700}.lbl{color:var(--mu);font-size:13px}
.note{border:1px solid var(--wn);border-radius:12px;padding:10px 12px;color:var(--wn);font-size:14px;margin-bottom:10px}
.row{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
.btn{padding:8px 12px;border:1px solid var(--ln);border-radius:10px;background:var(--bg)}
.btn.p{background:var(--ac);border-color:var(--ac);color:#fff}.btn.d{color:var(--er);border-color:var(--er)}
.badge{display:inline-block;padding:2px 9px;border-radius:10px;font-size:12px;background:var(--as);color:var(--ac)}
.badge.ok{background:#1a9d6b22;color:var(--ok)}.badge.er{background:#d1394a22;color:var(--er)}.badge.wn{background:#b7791f22;color:var(--wn)}
.meta{color:var(--mu);font-size:13px}
pre{white-space:pre-wrap;overflow-wrap:anywhere;margin:6px 0 0;font:inherit;font-size:14px}
details{margin-top:8px}summary{cursor:pointer;color:var(--mu);font-size:14px}
input,select{width:100%;padding:11px;border:1px solid var(--ln);border-radius:10px;background:var(--bg);margin-bottom:8px}
.login{max-width:360px;margin:12vh auto;padding:0 14px}
h3{margin:0 0 8px;font-size:16px}
.err{color:var(--er);font-size:14px;margin:6px 0}
</style></head><body>
<div id="login" class="login" style="display:none"><div class="card"><h3>Админ-панель Syntrating</h3>
<form id="lf"><input id="lp" type="password" placeholder="Пароль администратора" autocomplete="current-password">
<button class="btn p" style="width:100%;padding:12px">Войти</button><div id="le" class="err"></div></form></div></div>
<div id="app" style="display:none">
<header><b>Syntrating · Админ</b><button class="btn" data-a="refresh">Обновить</button><button class="btn" data-a="logout">Выйти</button></header>
<div id="tabs"></div><div class="wrap" id="v"></div></div>
<script>
const $=s=>document.querySelector(s);
const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
let pw=sessionStorage.apw||'',D=null,tab='ov',mFilter='all';
const fmt=t=>t?new Date(t*1000).toLocaleString():'—';
const dur=s=>s>86400?Math.floor(s/86400)+' дн':s>3600?Math.floor(s/3600)+' ч':Math.floor(s/60)+' мин';
async function call(path,body){
 const r=await fetch(path,{method:body?'POST':'GET',headers:{'X-Admin':pw,'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});
 const j=await r.json().catch(()=>({}));
 if(!r.ok){const e=new Error(j.error||('Ошибка '+r.status));e.code=r.status;throw e}
 return j}
async function load(){D=await call('/api/admin/data');$('#login').style.display='none';$('#app').style.display='block';view()}
async function act(b){try{await call('/api/admin/action',b);await load()}catch(e){alert(e.message)}}
function tabs(){const o=D.overview;
 const T=[['ov','Обзор'],['rp','Жалобы'+(o.reports_new?' ('+o.reports_new+')':'')],['ev','Ошибки'],['us','Пользователи ('+D.users.length+')'],['md','Модели ('+D.models.length+')']];
 $('#tabs').innerHTML=T.map(([k,v])=>`<button class="${tab==k?'on':''}" data-tab="${k}">${v}</button>`).join('')}
function view(){tabs();({ov:vOv,rp:vRp,ev:vEv,us:vUs,md:vMd})[tab]()}
function vOv(){const o=D.overview;const st=o.storage=='upstash'?(o.storage_ok?'<div class="note" style="color:var(--ok);border-color:var(--ok)">✔ Данные сохраняются в Upstash и переживают перезапуски сервера.</div>':'<div class="note">⚠ Хранилище Upstash недоступно ('+esc(o.storage_error)+'). Изменения пока только в памяти сервера.</div>'):'<div class="note">⚠ Постоянное хранилище не подключено: данные стираются при перезапуске сервера.</div>';
 const c=(n,l)=>`<div class="card" style="margin:0"><div class="num">${n}</div><div class="lbl">${l}</div></div>`;
 $('#v').innerHTML=`${st}<div class="meta" style="margin-bottom:10px">${o.telegram?'Уведомления в Telegram включены.':'Telegram не подключён (необязательно).'} Источник списка моделей: <b>${esc(o.models_source||'models.json')}</b></div>
 <div class="grid">${c(o.reports_new,'новых жалоб')}${c(o.errors_24h,'ошибок за 24 ч')}${c(o.limits_24h,'лимитов моделей за 24 ч')}${c(o.asks,'запросов всего')}${c(o.users_total,'пользователей')}${c(o.models_ready+' из '+o.models_total,'моделей готово')}${c(dur(o.uptime),'работает с запуска')}</div>
 <div class="card"><h3>Модели на паузе</h3>${o.cooldown.length?o.cooldown.map(x=>`<div>${esc(x.name)} <span class="meta">ещё ${x.left} сек</span></div>`).join(''):'<span class="meta">Все доступны.</span>'}<div class="row"><button class="btn" data-a="cd_reset">Сбросить паузы моделей</button></div></div>
 <div class="card"><h3>Копия данных</h3><div class="meta">Скачайте жалобы, ошибки и список пользователей (без паролей) себе на телефон.</div><div class="row"><button class="btn" data-a="export">Скачать копию (JSON)</button></div></div>`}
function vRp(){const L=D.reports;
 $('#v').innerHTML=(L.length?`<div class="row" style="margin:0 0 10px"><button class="btn" data-a="rp_clear">Удалить решённые</button></div>`:'')+(L.length?L.map(r=>`<div class="card">
 <div><span class="badge ${r.status=='done'?'ok':'wn'}">${r.status=='done'?'решена':'новая'}</span> <span class="meta">${fmt(r.ts)} · ${esc(r.lang)} · ${esc(r.ip)}</span></div>
 <pre>${esc(r.text)||'<span class="meta">(без комментария)</span>'}</pre>
 ${r.question||r.answer?`<details><summary>Вопрос и ответ</summary><div class="meta" style="margin-top:6px">Вопрос</div><pre>${esc(r.question)}</pre><div class="meta" style="margin-top:6px">Ответ</div><pre>${esc(r.answer)}</pre></details>`:''}
 ${r.ua?`<div class="meta" style="margin-top:6px;overflow-wrap:anywhere">${esc(r.ua)}</div>`:''}
 <div class="row"><button class="btn p" data-a="${r.status=='done'?'rp_new':'rp_done'}" data-id="${r.id}">${r.status=='done'?'Вернуть':'Решено'}</button><button class="btn d" data-a="rp_del" data-id="${r.id}">Удалить</button></div></div>`).join(''):'<div class="card meta">Жалоб пока нет.</div>')}
function vEv(){const L=D.events,K={limit:['лимит','wn'],error:['ошибка','er'],client_error:['браузер','er']};
 $('#v').innerHTML=(L.length?`<div class="row" style="margin:0 0 10px"><button class="btn d" data-a="ev_clear">Очистить журнал</button></div>`:'')+(L.length?L.map(e=>{const k=K[e.kind]||[e.kind,''];return `<div class="card"><span class="badge ${k[1]}">${k[0]}</span> <span class="meta">${fmt(e.ts)}${e.model?' · '+esc(e.model):''}</span><pre>${esc(e.text)}</pre></div>`}).join(''):'<div class="card meta">Ошибок нет.</div>')}
function vUs(){const L=D.users;
 $('#v').innerHTML=`<div class="card"><h3>Добавить пользователя</h3>
 <input id="un" placeholder="Имя"><input id="ue" placeholder="Email (необязательно)" type="email"><input id="up" placeholder="Пароль (необязательно, от 6 символов)" type="password" autocomplete="new-password">
 <button class="btn p" data-a="u_add">Добавить</button>
 <div class="meta" style="margin-top:8px">Пароли хранятся только в виде хеша: прочитать их нельзя никому, включая вас. Можно задать новый.</div></div>
 <div class="note" style="color:var(--mu);border-color:var(--ln)">Регистрации на сайте пока нет, поэтому здесь появятся люди, когда вы её добавите (или вы добавите их вручную). Блокировка начнёт действовать после появления входа на сайте.</div>`
 +(L.length?L.map(u=>`<div class="card"><b>${esc(u.name)}</b> ${u.blocked?'<span class="badge er">заблокирован</span>':'<span class="badge ok">активен</span>'}
 <div class="meta">${esc(u.email)||'без email'} · создан ${fmt(u.created)} · вход ${fmt(u.last_seen)} · пароль ${u.has_password?'задан (скрыт)':'не задан'}</div>${u.note?`<div class="meta">${esc(u.note)}</div>`:''}
 <div class="row"><button class="btn" data-a="u_block" data-id="${u.id}" data-b="${u.blocked?0:1}">${u.blocked?'Разблокировать':'Заблокировать'}</button><button class="btn" data-a="u_pw" data-id="${u.id}">Новый пароль</button><button class="btn d" data-a="u_del" data-id="${u.id}">Удалить</button></div></div>`).join(''):'<div class="card meta">Пользователей пока нет.</div>')}
function vMd(){const all=D.models;
 const F=[['all','Все ('+all.length+')'],['key','С ключом ('+all.filter(x=>x.key).length+')'],['nokey','Без ключа ('+all.filter(x=>!x.key).length+')'],['dead','На паузе ('+all.filter(x=>x.dead).length+')'],['err','С ошибками ('+all.filter(x=>(x.err||0)>0).length+')']];
 const L=all.filter(x=>mFilter=='key'?x.key:mFilter=='nokey'?!x.key:mFilter=='dead'?x.dead:mFilter=='err'?((x.err||0)>0):true);
 $('#v').innerHTML=`<div class="card"><h3>Добавить модель</h3><input id="mn" placeholder="Название (как увидят в списке)">
 <select id="mp">${D.providers.map(p=>`<option>${p}</option>`).join('')}</select><input id="mi" placeholder="ID модели у провайдера">
 <select id="mk"><option value="text">Текст</option><option value="image">Картинки</option></select>
 <div class="row"><button class="btn p" data-a="m_add">Добавить</button><button class="btn" data-a="cd_reset">Сбросить паузы</button><button class="btn" data-a="m_seed">Загрузить полный список из кода</button>${D.overview.models_custom?'<button class="btn" data-a="m_reset">Вернуть список из GitHub</button>':''}</div>
 <div class="row" style="align-items:center"><select id="testProv" style="max-width:240px;margin:0"><option value="">Провайдер для точечной проверки…</option>${D.providers.map(p=>`<option value="${esc(p)}">${esc(p)}</option>`).join('')}</select><button class="btn" data-a="m_test_prov">Проверить провайдер</button></div>
 <div class="meta" style="margin-top:8px">Источник: <b>${esc(D.overview.models_source||'models.json')}</b>. Правки ${D.overview.storage=='upstash'?'сохраняются в Upstash':'живут до перезапуска'}.</div></div>
 <div class="row" style="margin:0 0 10px">${F.map(([k,lbl])=>`<button class="btn ${mFilter==k?'p':''}" data-mflt="${k}">${lbl}</button>`).join('')}</div>`
 +L.map((m,idx)=>`<div class="card"><b>${idx+1}. ${esc(m.name)}</b> ${m.key?'<span class="badge ok">ключ есть</span>':'<span class="badge er">нет ключа</span>'} ${m.disabled?'<span class="badge wn">выключена</span>':''} ${m.dead?'<span class="badge wn">пауза '+m.dead_left+'с</span>':''}
 <div class="meta">${esc(m.provider)} · <code>${esc(m.id)}</code> · ${m.kind=='image'?'картинки':'текст'}</div>
 <div class="meta" style="margin-top:4px">Вызовы: <b>${m.calls||0}</b> · OK: <b>${m.ok||0}</b> · Ошибок: <b>${m.err||0}</b> · Замен: <b>${m.switches||0}</b> · Статус: <b>${esc(m.last_status||'ожидание')}</b> · Активность: <b>${fmt(m.last_ts)}</b></div>
 <div class="row"><button class="btn" data-a="m_tog" data-n="${esc(m.name)}" data-d="${m.disabled?0:1}">${m.disabled?'Включить':'Выключить'}</button><button class="btn d" data-a="m_del" data-n="${esc(m.name)}">Удалить</button></div></div>`).join('')}
document.addEventListener('click',async e=>{
 const flt=e.target.closest('[data-mflt]');if(flt){mFilter=flt.dataset.mflt;view();return}
 const t=e.target.closest('[data-tab],[data-a]');if(!t)return;
 if(t.dataset.tab){tab=t.dataset.tab;view();return}
 const a=t.dataset.a,id=t.dataset.id,v=x=>($(x)||{}).value||'';
 if(a=='logout'){sessionStorage.removeItem('apw');location.reload();return}
 if(a=='refresh'){try{await load()}catch(x){alert(x.message)}return}
 if(a=='cd_reset')return act({action:'cooldown_reset'});
 if(a=='export'){const b=new Blob([JSON.stringify({reports:D.reports,events:D.events,users:D.users},null,1)],{type:'application/json'});const l=document.createElement('a');l.href=URL.createObjectURL(b);l.download='syntrating-backup.json';l.click();return}
 if(a=='rp_done'||a=='rp_new')return act({action:'report_status',id,status:a=='rp_done'?'done':'new'});
 if(a=='rp_del'){if(confirm('Удалить жалобу?'))act({action:'report_delete',id});return}
 if(a=='rp_clear'){if(confirm('Удалить все решённые жалобы?'))act({action:'reports_clear_done'});return}
 if(a=='ev_clear'){if(confirm('Очистить журнал ошибок?'))act({action:'events_clear'});return}
 if(a=='u_add')return act({action:'user_add',name:v('#un'),email:v('#ue'),password:v('#up')});
 if(a=='u_block')return act({action:'user_block',id,blocked:t.dataset.b=='1'});
 if(a=='u_pw'){const p=prompt('Новый пароль (не короче 6 символов)');if(p)act({action:'user_password',id,password:p});return}
 if(a=='u_del'){if(confirm('Удалить пользователя?'))act({action:'user_delete',id});return}
 if(a=='m_add')return act({action:'model_add',name:v('#mn'),provider:v('#mp'),id:v('#mi'),kind:v('#mk')});
 if(a=='m_tog')return act({action:'model_toggle',name:t.dataset.n,disabled:t.dataset.d=='1'});
 if(a=='m_del'){if(confirm('Удалить модель из списка?'))act({action:'model_delete',name:t.dataset.n});return}
 if(a=='m_test_prov'){const p=v('#testProv');if(!p)return alert('Выберите провайдер');act({action:'models_test_provider',provider:p});return}
 if(a=='m_seed'){if(confirm('Записать актуальный список моделей из app.py в models.json и хранилище?'))act({action:'models_seed_default'});return}
 if(a=='m_reset'){if(confirm('Вернуть список моделей из файла models.json?'))act({action:'models_reset'});return}
});
$('#lf').onsubmit=async e=>{e.preventDefault();pw=$('#lp').value;$('#le').textContent='';
 try{await load();sessionStorage.apw=pw}catch(x){$('#le').textContent=x.message}};
setInterval(()=>{if(D&&!document.hidden&&!document.querySelector('details[open]')&&!document.activeElement.matches('input,select'))load().catch(()=>{})},30000);
if(pw){load().catch(()=>{$('#login').style.display='block'})}else $('#login').style.display='block';
</script></body></html>"""
