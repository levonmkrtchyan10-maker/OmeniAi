"""fixes.py: исправления и улучшения Syntrating поверх app.py и admin.py.

Подключается из main.py:  admin.install(app); fixes.apply(app, admin)
Ничего в app.py и admin.py править не нужно.

Управление моделями без правки кода (переменные в Render → Environment):
  BLOCKED_MODELS       список имён или id через запятую: эти модели полностью скрываются
  UNBLOCK_MODELS     список имён или id через запятую: вернуть модель, заблокированную по умолчанию
  GITHUB_MODELS_TOKEN  ключ GitHub Models (бесплатные GPT-4.1 и др.), по желанию
"""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import os
import random
import re
import threading
import time
import urllib.error
import urllib.parse

USER_LIMIT = int(os.environ.get("USER_DAILY_LIMIT", "100"))
GLOBAL_LIMIT = int(os.environ.get("GLOBAL_DAILY_LIMIT", "0"))      # 0 = выключено
TEAM_COUNCIL_MAX = int(os.environ.get("COUNCIL_MAX", "4"))         # сколько моделей в командном совете
HIDE_USERS_TAB = True                                              # скрыть вкладку «Пользователи» в админке
MERGE_CODE_DEFAULTS = True      # добавлять к списку моделей из models.json/Upstash модели из кода (app.py + EXTRA_MODELS)
MAX_TASK = 4000
MAX_BODY = 3500000
USAGE = {"day": "", "total": 0, "ips": {}}
USAGE_LOCK = threading.Lock()
TEST = {"running": False, "done": 0, "total": 0}
USER_HIDDEN = set()
_tl = threading.local()

# порядок предпочтения: сначала то, что реально работало
TEAM_PREF = [
    "Gemini 3.5 Flash-Lite",
    "GPT-OSS 120B · Groq",
    "Nemotron 3 Ultra 550B · OpenRouter",
    "GLM Flash",
    "Qwen3.8 27B · Groq",
    "GPT-OSS 20B · Groq",
]
CODE_PREF = [
    "Gemini 3.5 Flash-Lite",
    "Qwen3.8 27B · Groq",
    "GPT-OSS 120B · Groq",
    "GLM Flash",
]
EDITOR_PREF = [
    "Gemini 3.5 Flash-Lite",
    "GPT-OSS 120B · Groq",
    "GPT-OSS 20B · Groq",
    "Qwen3.8 27B · Groq",
    "GLM Flash",
]

# ---------- новые провайдеры и модели ----------
EXTRA_KEYS = {"github": "GITHUB_MODELS_TOKEN"}
EXTRA_BASES = {"github": "https://models.github.ai/inference"}


def _t(name, provider, mid):
    return dict(name=name, provider=provider, id=mid, kind="text")


EXTRA_MODELS = [
    # OpenRouter (бесплатные :free)
    _t("Nemotron 3 Ultra 550B · OpenRouter", "openrouter", "nvidia/nemotron-3-ultra-550b-a55b:free"),
    _t("Nemotron 3 Super 120B · OpenRouter", "openrouter", "nvidia/nemotron-3-super-120b-a12b:free"),
    _t("Nemotron 3.5 Lightning · OpenRouter", "openrouter", "nvidia/nemotron-3.5-lightning:free"),
    _t("Qwen3.8 27B · OpenRouter", "openrouter", "qwen/qwen3.8-27b:free"),
    _t("Inkling · OpenRouter", "openrouter", "thinkingmachines/inkling:free"),
    # Groq: готовые «агентные» системы (могут сами искать в интернете)
    _t("Groq Compound Mini", "groq", "groq/compound-mini"),
    _t("Groq Compound", "groq", "groq/compound"),
    # Google Gemini
    _t("Gemini 3.1 Flash-Lite", "gemini", "gemini-3.1-flash-lite"),
    _t("Gemini 2.5 Flash-Lite", "gemini", "gemini-2.5-flash-lite"),
    _t("Gemini 3.5 Flash", "gemini", "gemini-3.5-flash"),
    _t("Gemini 3.6 Flash", "gemini", "gemini-3.6-flash"),
    _t("Gemini 3.8 Flash", "gemini", "gemini-3.8-flash"),
    # GitHub Models (нужен GITHUB_MODELS_TOKEN)
    _t("GPT-4.1 · GitHub", "github", "openai/gpt-4.1"),
    _t("GPT-4.1 mini · GitHub", "github", "openai/gpt-4.1-mini"),
    _t("DeepSeek V3 · GitHub", "github", "deepseek/DeepSeek-V3-0324"),
    _t("Llama 3.3 70B · GitHub", "github", "meta/Llama-3.3-70B-Instruct"),
    _t("Phi-4 · GitHub", "github", "microsoft/Phi-4"),
]

# Нерабочие / недоступные модели: скрываются везде
DEAD_MODELS = {
    # Groq
    "llama 3.3 70b · groq", "llama-3.3-70b-versatile", "llama-3.1-8b-instant",
    "muse spark open · groq", "muse spark open", "meta-models/muse-spark-open",
    "llama 4 scout · groq", "meta-llama/llama-4-scout-17b-16e-instruct",
    "deepseek distill 70b · groq", "deepseek-r1-distill-llama-70b",
    "kimi k2 instruct · groq", "moonshotai/kimi-k2-instruct",
    # Gemini
    "gemini flash (бесплатно)", "gemini-2.5-flash",
    # OpenRouter
    "gemma 4 12b · openrouter", "google/gemma-4-12b-it:free",
    "gemma 4 26b a4b · openrouter", "google/gemma-4-26b-a4b-it:free",
    "nemotron 3 ultra · openrouter", "nvidia/nemotron-3-ultra:free",
    "muse ember 1.1 · openrouter", "meta/muse-ember-1.1:free",
    "gpt-oss 120b · openrouter", "openai/gpt-oss-120b:free",
    "qwen3 next 80b · openrouter", "qwen/qwen3-next-80b-a3b-instruct:free",
    "llama 3.3 70b · openrouter", "meta-llama/llama-3.3-70b-instruct:free",
    "deepseek r1 · openrouter", "deepseek/deepseek-r1:free",
    "deepseek v3 · openrouter", "deepseek/deepseek-chat-v3-0324:free",
    "qwen3 235b a22b · openrouter", "qwen/qwen3-235b-a22b:free",
    "llama 4 maverick · openrouter", "meta-llama/llama-4-maverick:free",
    "mistral nemo · openrouter", "mistralai/mistral-nemo:free",
    "glm-4.5 air · openrouter", "z-ai/glm-4.5-air:free",
    "kimi k2 · openrouter", "moonshotai/kimi-k2:free",
    "gemma 3 27b · openrouter", "google/gemma-3-27b-it:free",
    "phi-4 reasoning · openrouter", "microsoft/phi-4-reasoning:free",
    "hermes 3 70b · openrouter", "nousresearch/hermes-3-llama-3.1-70b:free",
    "qwen3 coder · openrouter", "qwen/qwen3-coder:free",
    # Mistral и Z.ai
    "mistral small", "mistral-small-latest",
    "mistral medium", "mistral-medium-latest",
    "codestral", "codestral-latest",
    "glm-4.6",
}
DEAD_MODELS |= {x.strip().lower() for x in os.environ.get("BLOCKED_MODELS", "").split(",") if x.strip()}
DEAD_MODELS -= {x.strip().lower() for x in os.environ.get("UNBLOCK_MODELS", "").split(",") if x.strip()}

PROFANITY_MSG = "Сообщение или имя содержат недопустимую лексику. Пожалуйста, переформулируйте без мата."


def is_blocked_model(m):
    if not isinstance(m, dict):
        return False
    name = str(m.get("name") or "").strip().lower()
    mid = str(m.get("id") or "").strip().lower()
    return name in DEAD_MODELS or mid in DEAD_MODELS or name in USER_HIDDEN


def _is_blocked_name(val):
    low = str(val or "").strip().lower()
    return low in DEAD_MODELS or low in USER_HIDDEN


def _prune_models(app, admin=None):
    """Убирает заблокированные модели из пауз, отключённых и статистики."""
    changed = False
    if isinstance(getattr(app, "DEAD", None), dict):
        for k in [k for k in app.DEAD if _is_blocked_name(k)]:
            app.DEAD.pop(k, None)
    if admin is None:
        return
    lock = getattr(admin, "LOCK", None) or threading.RLock()
    with lock:
        data_obj = getattr(admin, "DATA", None)
        if isinstance(data_obj, dict) and isinstance(data_obj.get("disabled"), list):
            new_dis = [x for x in data_obj["disabled"] if not _is_blocked_name(x)]
            if len(new_dis) != len(data_obj["disabled"]):
                data_obj["disabled"][:] = new_dis
                changed = True
        for metrics_obj in (getattr(admin, "MODEL_METRICS", None),
                            (getattr(admin, "STATS", None) or {}).get("models")):
            if isinstance(metrics_obj, dict):
                for k in [k for k in metrics_obj if _is_blocked_name(k)]:
                    metrics_obj.pop(k, None)
                    changed = True
    if changed and callable(getattr(admin, "_save", None)):
        try:
            admin._save()
        except Exception:
            pass


# ---------- распознавание запросов ----------
IMG_RE = re.compile(
    r"\bнарису\w*"
    r"|\b(?:сгенерируй\w*|создай\w*|сделай\w*)\s+(?:\w+\s+){0,2}(?:картинк|изображени|фото|иллюстраци|логотип|аватар)\w*"
    r"|\b3d[- ]?рендер\w*|\bdraw\s+(?:me\s+)?(?:an?|the)\b"
    r"|\bgenerate\s+(?:an?\s+)?(?:image|picture|photo|logo)\b|նկարիր",
    re.I,
)
_CREATE = r"(?:напиши|создай|сделай|разработай|придумай|сгенерируй|запрограммируй|построй|реализуй)\w*"
_THING = (r"(?:игр\w*|симулятор\w*|приложени\w*|сайт\w*|веб-?страниц\w*|скрипт\w*|бот\w*|программ\w*"
          r"|проект\w*|калькулятор\w*|игрушк\w*)")
TEAMWORK_RE = re.compile(
    r"\b" + _CREATE + r"\b[^.\n]{0,60}\b" + _THING + r"\b|\b(?:сравни|проанализируй|оптимизируй|спроектируй)\w*",
    re.I,
)
MEMORIZE_RE = re.compile(
    r"(?:запомн\w*|сохран\w*|выуч\w*)[^.\n]{0,80}(?:офлайн|оффлайн|без\s+интернет|без\s+сет)"
    r"|подготов\w*[^.\n]{0,60}(?:офлайн|оффлайн|шпаргалк)"
    r"|^\s*(?:запомни|сохрани)\s+(?:все\s+)?(?:вопросы|темы|билеты|ответы|материал)",
    re.I,
)
CODE_RE = re.compile(
    r"\b(?:код|python|javascript|typescript|html|css|sql|react|node|api|баг|ошибк\w*|скрипт|функци\w*)\b",
    re.I,
)
COMPLEX = (
    "напиши код", "код ", "python", "javascript", "html", "sql", "архитектур", "сравни", "разбери",
    "почему ", "как сделать", "пошагов", "план ", "проанализируй", "оптимизируй", "исправь ошибку",
    "write code", "explain ", "compare ", "plan ",
)


def classify_local(task, has_attachments=False):
    s = (task or "").strip()
    low = s.lower()
    if IMG_RE.search(low):
        return "image"
    if has_attachments or len(s) > 120 or "\n" in s or any(w in low for w in COMPLEX):
        return "council"
    return "fast"


def classify_profile(task, has_attachments=False):
    s = (task or "").strip()
    if IMG_RE.search(s.lower()):
        return "image"
    if CODE_RE.search(s):
        return "code"
    return "council" if (has_attachments or len(s) > 120 or "\n" in s) else "fast"


def is_team_task(task):
    s = (task or "").strip()
    return bool(len(s) > 300 or TEAMWORK_RE.search(s))


# ---------- мат-фильтр по целым словам ----------
BAD_WORD = re.compile(
    r"^(?:ху[йяеёюи]\w*|п[ие]зд\w*|[её]б[аоуиыеёлн]\w*|бл[яе]ть?|бля\w*|муд(?:ак|ила|ло)\w*|пид[оае]р\w*"
    r"|шлюх\w*|fuck\w*|shit\w*|bitch\w*|asshole\w*)$"
)


def has_profanity(text):
    cleaned = re.sub(r"[^a-zа-яё0-9\s]+", " ", (text or "").lower())
    squeezed = re.sub(r"(.)\1{2,}", r"\1\1", cleaned)
    words = re.findall(r"[a-zа-яё0-9]+", cleaned) + re.findall(r"[a-zа-яё0-9]+", squeezed)
    return any(BAD_WORD.match(w) for w in words)


# ---------- стиль ответов и правила выдачи файлов ----------
STYLE = (
    "Правила стиля: всегда обращайся к собеседнику на «вы» (на английском you), никогда на «ты». "
    "Имя собеседника используй редко: не чаще одного раза за ответ и не начинай каждый ответ с имени. "
    "Не начинай с фраз вроде «давайте подведём итог» и не упоминай совет, модели или редактора. "
    "Не предполагай страну пользователя: если ответ зависит от страны (законы, налоги, банки, льготы), "
    "скажи об этом или уточни страну. Не обещай «абсолютной надёжности» и гарантированной доходности. "
    "Для вопросов о деньгах, здоровье и праве добавь одну короткую фразу, что это общая информация, "
    "а не консультация специалиста."
)
FILE_RULE = (
    "Если пользователь просит готовый файл, игру, симулятор, веб-страницу, скрипт, таблицу или документ, "
    "отдай полный рабочий файл целиком, без обрывов и «допишите сами», в блоке:\n"
    "```file:имя_файла.расширение\n<полное содержимое>\n```\n"
    "Рядом коротко опиши ключевые решения."
)


# ---------- квоты ----------
def _today():
    return time.strftime("%Y-%m-%d", time.gmtime())


def quota_take(ip):
    with USAGE_LOCK:
        if USAGE["day"] != _today():
            USAGE.update(day=_today(), total=0, ips={})
        if GLOBAL_LIMIT and USAGE["total"] >= GLOBAL_LIMIT:
            return False, "На сегодня общий лимит сервиса исчерпан. Он обновится завтра."
        n = USAGE["ips"].get(ip, 0)
        if USER_LIMIT and n >= USER_LIMIT:
            return False, "Дневной лимит запросов (%d) исчерпан. Он обновится завтра." % USER_LIMIT
        USAGE["ips"][ip] = n + 1
        USAGE["total"] += 1
    return True, ""


def used_today():
    with USAGE_LOCK:
        return USAGE["total"] if USAGE["day"] == _today() else 0


# ---------- страница чата ----------
NEWMD = r"""function md(s){
 const k=[],bt=String.fromCharCode(96);
 s=esc(String(s||''));
 const fenceRe=new RegExp(bt+bt+bt+'([^\\n]*)\\n?([\\s\\S]*?)'+bt+bt+bt,'g');
 const codeRe=new RegExp(bt+'([^'+bt+'\\n]+)'+bt,'g');
 s=s.replace(fenceRe,(_,info,c)=>{k.push('<pre><code>'+c+'</code></pre>');return "\u0000"+(k.length-1)+"\u0000"});
 s=s.replace(codeRe,(_,c)=>{k.push('<code>'+c+'</code>');return "\u0000"+(k.length-1)+"\u0000"});
 s=cleanTex(s);
 s=s.replace(/\*\*([^*\n]+)\*\*/g,'<b>$1</b>');
 s=s.replace(/^#{1,3} (.+)\n?/gm,'<h4>$1</h4>').replace(/^[-*] (.+)\n?/gm,'<li>$1</li>');
 s=s.replace(/(<li>[^\n]*?<\/li>)+/g,m=>'<ul>'+m+'</ul>');
 return s.replace(/\u0000(\d+)\u0000/g,(_,i)=>k[i])}
"""

FIXJS = r"""
const PAL=['#6366f1','#0ea5e9','#14b8a6','#22a06b','#8b5cf6','#d97706','#0891b2','#7c3aed','#2563eb','#059669'];
function modelColor(n){let h=0;for(const ch of String(n||''))h=(h*31+ch.charCodeAt(0))>>>0;return PAL[h%PAL.length]}
const BAD_WORD=/^(?:ху[йяеёюи][a-zа-яё0-9]*|п[ие]зд[a-zа-яё0-9]*|[её]б[аоуиыеёлн][a-zа-яё0-9]*|бл[яе]ть?|бля[a-zа-яё0-9]*|муд(?:ак|ила|ло)[a-zа-яё0-9]*|пид[оае]р[a-zа-яё0-9]*|шлюх[a-zа-яё0-9]*|fuck[a-z0-9]*|shit[a-z0-9]*|bitch[a-z0-9]*|asshole[a-z0-9]*)$/;
function hasSwear(s){
 const clean=String(s||'').toLowerCase().replace(/[^a-zа-яё0-9\s]+/g,' ');
 const w=clean.match(/[a-zа-яё0-9]+/g)||[],w2=clean.replace(/(.)\1{2,}/g,'$1$1').match(/[a-zа-яё0-9]+/g)||[];
 return w.concat(w2).some(x=>BAD_WORD.test(x))}
const SYS_RE=/^(Сообщение или имя содержат|Нельзя отправлять|Запрос отменён|Нет интернета|Не удалось связаться|Не подключено|Ошибка:|Сейчас лимиты|Дневной лимит|На сегодня общий лимит|Не удалось проанализировать|Не удалось прочитать фото|Фото сейчас)/;
const MEM_RE=/(?:запомн|сохран|выуч)[^.\n]{0,80}(?:офлайн|оффлайн|без\s+интернет|без\s+сет)|подготов[^.\n]{0,60}(?:офлайн|оффлайн|шпаргалк)|^\s*(?:запомни|сохрани)\s+(?:все\s+)?(?:вопросы|темы|билеты|ответы|материал)/i;
const ATT_DATA={};
const GEN_FILES={};
let chatSearch='';

function mimeForFile(name){
 const low=String(name||'').toLowerCase();
 if(low.endsWith('.html')||low.endsWith('.htm'))return 'text/html;charset=utf-8';
 if(low.endsWith('.json'))return 'application/json;charset=utf-8';
 if(low.endsWith('.csv'))return 'text/csv;charset=utf-8';
 if(low.endsWith('.md'))return 'text/markdown;charset=utf-8';
 return 'text/plain;charset=utf-8';
}
function renderFilesBar(msgIdx,text){
 const s=String(text||'');
 const re=/```file:([^\n\r`]+)\r?\n([\s\S]*?)```/g;
 const items=[];
 let m,idx=0;
 while((m=re.exec(s))!==null){
  const fname=(m[1]||'file.txt').trim().replace(/[\\/:*?"<>|]+/g,'_').slice(0,80)||'file.txt';
  const key=msgIdx+'_'+idx;
  GEN_FILES[key]={name:fname,content:m[2]||''};
  items.push('<div class="dl-file-card"><span>📄 <b>'+esc(fname)+'</b></span><button type="button" data-dl="'+key+'">Скачать</button></div>');
  idx++;
 }
 return items.length?'<div class="dl-files">'+items.join('')+'</div>':'';
}
function downloadGenFile(key){
 const f=GEN_FILES[key];
 if(!f)return;
 const b=new Blob([f.content],{type:mimeForFile(f.name)});
 const u=URL.createObjectURL(b);
 const a=document.createElement('a');
 a.href=u;a.download=f.name;document.body.appendChild(a);a.click();a.remove();
 setTimeout(()=>URL.revokeObjectURL(u),2000);
}

function loadOfflineDeck(){
 try{const a=JSON.parse(localStorage.offlineDeck||'[]');return Array.isArray(a)?a:[]}catch(e){return[]}
}
function updateOfflineBadge(){
 const el=document.getElementById('offDeckCnt');
 if(el)el.textContent=loadOfflineDeck().length;
}
function saveOfflineDeck(arr){
 try{localStorage.offlineDeck=JSON.stringify(arr.slice(-300))}catch(e){}
 updateOfflineBadge();
}
function parseAndStoreDeck(text){
 const lines=String(text||'').split(/\r?\n/);
 const deck=loadOfflineDeck();
 let curQ='',curA=[],added=0;
 const flush=()=>{
  const q=curQ.trim(),a=curA.join('\n').trim();
  if(q&&a){
   const idx=deck.findIndex(x=>x.q.toLowerCase()===q.toLowerCase());
   if(idx>=0)deck[idx]={q,a,ts:Date.now()};else deck.push({q,a,ts:Date.now()});
   added++;
  }
  curQ='';curA=[];
 };
 for(const raw of lines){
  const l=raw.trim();
  const mq=l.match(/^(?:Q|В|Вопрос|Հարց)\s*[:\-]\s*(.+)$/i);
  const ma=l.match(/^(?:A|О|Ответ|Պատասխան)\s*[:\-]\s*(.+)$/i);
  if(mq){flush();curQ=mq[1];continue}
  if(ma){curA.push(ma[1]);continue}
  if(curQ&&l)curA.push(l);
 }
 flush();
 if(added>0)saveOfflineDeck(deck);
 return added;
}
function tokenize(s){
 return String(s||'').toLowerCase().replace(/[^\p{L}\p{N}\s]+/gu,' ').split(/\s+/).filter(w=>w.length>=4);
}
function searchOfflineAnswer(query){
 const qTokens=tokenize(query);
 if(!qTokens.length)return '';
 const need=qTokens.length===1?1:2;
 const scored=[];
 for(const item of loadOfflineDeck()){
  const qLow=item.q.toLowerCase(),hay=(item.q+' '+item.a).toLowerCase();
  let hit=0,score=0;
  for(const tok of qTokens){
   if(qLow.includes(tok)){hit++;score+=3}else if(hay.includes(tok)){hit++;score+=1}
  }
  if(hit>=need)scored.push({score,q:item.q,a:item.a});
 }
 scored.sort((a,b)=>b.score-a.score);
 if(scored.length){
  return scored.slice(0,2).map(x=>x.q+'\n'+x.a).join('\n\n---\n\n')+'\n\n(ответ из офлайн-памяти без интернета)';
 }
 const hits=[];
 for(const s of sessions){
  const msgs=s.messages||[];
  for(let i=0;i<msgs.length;i++){
   if(msgs[i].role==='user'&&msgs[i+1]&&msgs[i+1].role==='assistant'&&msgs[i+1].text){
    const uLow=(msgs[i].text||'').toLowerCase();
    let hit=0;for(const tok of qTokens)if(uLow.includes(tok))hit++;
    if(hit>=need)hits.push({hit,a:msgs[i+1].text});
   }
  }
 }
 hits.sort((a,b)=>b.hit-a.hit);
 return hits.length?hits[0].a+'\n\n(найдено в сохранённой истории чатов без интернета)':'';
}
function showOfflineDeckModal(){
 const deck=loadOfflineDeck();
 if(!deck.length)return alert('Офлайн-память пока пуста. Пока есть интернет, напишите: «Запомни для офлайна: ...» и список вопросов или конспект.');
 const preview=deck.slice(-20).map((x,i)=>(i+1)+'. '+x.q+' — '+x.a.slice(0,80)+(x.a.length>80?'…':'')).join('\n');
 if(!confirm('В офлайн-памяти вопросов: '+deck.length+'\n\nПоследние:\n'+preview+'\n\nОК — закрыть, «Отмена» — перейти к очистке.')){
  if(confirm('Очистить всю офлайн-память?')){saveOfflineDeck([]);alert('Офлайн-память очищена')}
 }
}

function shrinkImage(file){return new Promise((res,rej)=>{
 const u=URL.createObjectURL(file),im=new Image();
 im.onload=()=>{
  const mk=(max,q)=>{const k=Math.min(1,max/Math.max(im.width,im.height)),c=document.createElement('canvas');
   c.width=Math.max(1,Math.round(im.width*k));c.height=Math.max(1,Math.round(im.height*k));
   c.getContext('2d').drawImage(im,0,0,c.width,c.height);return c.toDataURL('image/jpeg',q)};
  const big=mk(1024,.8),thumb=mk(96,.7);URL.revokeObjectURL(u);
  res({thumb:thumb,data:big.split(',')[1],mime:'image/jpeg'})};
 im.onerror=()=>{URL.revokeObjectURL(u);rej(new Error('img'))};im.src=u})}
function tickType(msg){
 const chat=currentMessages(),i=chat.indexOf(msg),el=document.querySelector('.a[data-m="'+i+'"]');
 if(!el){render();return}
 const full=msg.text||'',n=msg.shown||0;
 el.innerHTML=md(full.slice(0,n));el.classList.toggle('typing',n<full.length);
 const L=document.getElementById('log');if(L.scrollHeight-L.scrollTop-L.clientHeight<160)L.scrollTop=1e9;
 if(n>=full.length)render()}

const IMG={};
function imgLoad(u){
 if(IMG[u])return IMG[u];
 const st=IMG[u]={s:'load'};
 fetch(u).then(async r=>{
  const ct=r.headers.get('content-type')||'';
  if(r.ok&&ct.startsWith('image/')){st.b=URL.createObjectURL(await r.blob());st.s='ok'}else st.s='busy';
  render();
 }).catch(()=>{st.s='raw';render()});
 return st}
function imgFigure(x,mi,k,auto){
 if(!x.url)return '<figure><figcaption>'+esc(x.who)+': не получилось</figcaption></figure>';
 const u=x.url.replace(/"/g,'%22'),cap='<figcaption>'+esc(x.who)+'</figcaption>';
 if(!auto&&!IMG[x.url])return '<figure><a href="'+u+'" target="_blank"><img src="'+u+'" loading="lazy" alt=""></a>'+cap+'</figure>';
 const st=imgLoad(x.url);
 if(st.s==='ok')return '<figure><a href="'+st.b+'" target="_blank"><img src="'+st.b+'" alt=""></a>'+cap+'</figure>';
 if(st.s==='raw')return '<figure><a href="'+u+'" target="_blank"><img src="'+u+'" alt=""></a>'+cap+'</figure>';
 if(st.s==='busy')return '<figure><div class="imgph">Бесплатный генератор занят или достиг лимита.<button type="button" data-retry="'+mi+':'+k+'">Повторить</button></div>'+cap+'</figure>';
 return '<figure><div class="imgph">Рисую…</div>'+cap+'</figure>'}
function retryImg(key){
 const p=key.split(':').map(Number),m=currentMessages()[p[0]];if(!m||!m.images||!m.images[p[1]])return;
 const x=m.images[p[1]];delete IMG[x.url];
 x.url=x.url.replace(/seed=\d+/,'seed='+Math.floor(Math.random()*1e9));
 saveSessions();render()}

function exportCurrentChat(){
 const cur=sessions.find(s=>s.id===activeId);
 const msgs=cur&&cur.messages||[];
 if(!msgs.length)return alert('В чате пока нет сообщений');
 const lines=['# '+(cur.title||'Чат'),''];
 msgs.forEach(m=>{
  lines.push(m.role==='user'?'## Вы':'## Syntrating');
  lines.push(m.text||'');
  if(m.images&&m.images.length)m.images.forEach(x=>{if(x.url)lines.push('!['+x.who+']('+x.url+')')});
  lines.push('');
 });
 const b=new Blob([lines.join('\n')],{type:'text/markdown;charset=utf-8'});
 const a=document.createElement('a');a.href=URL.createObjectURL(b);
 a.download=(cur.title||'chat').replace(/[^a-zа-яё0-9_-]+/gi,'_').slice(0,40)+'.md';
 a.click();
}
function renameCurrentChat(){
 const cur=sessions.find(s=>s.id===activeId);
 if(!cur)return;
 const nv=prompt('Новое название чата',cur.title||'Чат');
 if(nv&&nv.trim()){cur.title=nv.trim().slice(0,42);saveSessions();renderHistory()}
}
function deleteCurrentChat(){
 if(!activeId)return;
 if(!confirm('Удалить этот чат из истории?'))return;
 sessions=sessions.filter(s=>s.id!==activeId);
 activeId=null;
 saveSessions();renderHistory();render(1);
}
let recObj=null,recActive=false;
function toggleVoice(){
 const menu=document.getElementById('attachMenu');
 if(menu)menu.classList.remove('open');
 const SR=window.SpeechRecognition||window.webkitSpeechRecognition;
 const lbl=document.getElementById('voiceLbl');
 if(!SR)return alert('Голосовой ввод не поддерживается в этом браузере');
 if(recActive&&recObj){recObj.stop();recActive=false;if(lbl)lbl.textContent='Голосовой ввод';return}
 recObj=new SR();
 recObj.lang=cfg.lang==='hy'?'hy-AM':cfg.lang==='en'?'en-US':'ru-RU';
 recObj.interimResults=false;
 recActive=true;
 if(lbl)lbl.textContent='Слушаю… (нажмите для стоп)';
 recObj.onresult=ev=>{
  const txt=(ev.results&&ev.results[0]&&ev.results[0][0]&&ev.results[0][0].transcript)||'';
  if(txt){T.value=(T.value?T.value+' ':'')+txt;T.dispatchEvent(new Event('input'));T.focus()}
 };
 recObj.onend=()=>{recActive=false;if(lbl)lbl.textContent='Голосовой ввод'};
 recObj.onerror=()=>{recActive=false;if(lbl)lbl.textContent='Голосовой ввод'};
 recObj.start();
}
"""

FIXCSS = (
    "#attachMenu button,#attachMenu button:hover{background:transparent!important}"
    ".chat-search{width:100%;padding:8px 10px;border:1px solid var(--ln);border-radius:10px;background:transparent;font-size:13px;margin-bottom:8px;outline:none}"
    ".chat-tools{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px}"
    ".chat-tools button{font-size:12px;padding:5px 8px;border:1px solid var(--ln);border-radius:9px;background:transparent}"
    ".dl-files{display:flex;flex-direction:column;gap:8px;margin-top:8px}"
    ".dl-file-card{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:10px 12px;border:1px solid var(--ln);border-radius:10px;background:var(--pn)}"
    ".dl-file-card button{padding:6px 12px;border:1px solid var(--ac);border-radius:8px;background:var(--ac);color:#fff;cursor:pointer;font-weight:600}"
    ".imgph{aspect-ratio:1;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;gap:8px;padding:10px;border:1px dashed var(--ln);border-radius:10px;color:var(--mu);font-size:13px}"
    ".imgph button{padding:6px 12px;border:1px solid var(--ln);border-radius:10px;background:var(--pn)}"
)


def _sub(text, old, new, label):
    if old in text:
        return text.replace(old, new, 1)
    print("[fixes] не найдено место для правки:", label, flush=True)
    return text


def _re_sub(text, pattern, repl, label, flags=0):
    out = re.sub(pattern, repl, text, count=1, flags=flags)
    if out == text:
        print("[fixes] не найдено место для правки:", label, flush=True)
    return out


def patch_page(page):
    a, b = page.find("const BAD_RE="), page.find("function cleanTex(s){")
    if a != -1 and b > a:
        page = page[:a] + page[b:]
    else:
        print("[fixes] не найдено место для правки: старый мат-фильтр", flush=True)
    a, b = page.find("function md(s){"), page.find("const CENTER_LOGO_HTML=")
    if a != -1 and b > a:
        page = page[:a] + NEWMD + page[b:]
    else:
        print("[fixes] не найдено место для правки: md", flush=True)
    page = _re_sub(page, r"const col=n=>[^\n]*\n", lambda m: "const col=n=>modelColor(n);\n", "цвета")
    a = page.find("if(m.images&&m.images.length)h+=")
    b = page.find("</div>`;", a) if a != -1 else -1
    if a != -1 and b != -1:
        page = (page[:a] + "if(m.images&&m.images.length)h+='<div class=\"grid\">'+m.images.map((x,k)=>imgFigure(x,i,k,i===chat.length-1)).join('')+'</div>';"
                + page[b + len("</div>`;"):])
    else:
        print("[fixes] не найдено место для правки: блок картинок", flush=True)
    page = _sub(page, "if(b=t.closest('[data-c]'))",
                "if(b=t.closest('[data-retry]')){retryImg(b.dataset.retry);return}\n"
                " if(b=t.closest('[data-dl]')){downloadGenFile(b.dataset.dl);return}\n"
                " if(b=t.closest('[data-c]'))", "обработчики кликов")
    page = _sub(page, "<button data-rp=\"${i}\">${rt('btn')}</button>",
                "${SYS_RE.test(m.text||'')?'':'<button data-rp=\"'+i+'\">'+rt('btn')+'</button>'}", "кнопка жалобы")
    page = _sub(page, "${md(partText)}</div>", "${md(partText)}</div>${!isTyping?renderFilesBar(i,full):''}", "карточки файлов")
    page = _re_sub(page, r"(msg\.shown=Math\.min\(full\.length,\(msg\.shown\|\|0\)\+step\);\s*)render\(\);",
                   lambda m: m.group(1) + "tickType(msg);", "печать ответа")
    page = _sub(page, "let thumb='',textContent='';", "let thumb='',textContent='',imgData=null;", "handleFiles 1")
    page = _sub(page, "try{thumb=await readFileAsDataUrl(f)}catch(e){}",
                "try{imgData=await shrinkImage(f);thumb=imgData.thumb}catch(e){imgData=null}", "handleFiles 2")
    page = _re_sub(page, r"text:textContent\s*\}\);",
                   lambda m: "text:textContent\n  });\n  if(imgData)ATT_DATA[pendingAtts[pendingAtts.length-1].id]=imgData;", "handleFiles 3")
    page = _sub(page, "const apiAtts=atts.map(x=>({name:x.name,kind:x.kind,size:x.size,text:x.text}));",
                "const apiAtts=atts.map(x=>{const d=ATT_DATA[x.id];return {name:x.name,kind:x.kind,size:x.size,text:x.text,data:d?d.data:'',mime:d?d.mime:''}});"
                "atts.forEach(x=>{delete ATT_DATA[x.id]});", "apiAtts")
    page = _sub(page, '<div id="hl" class="hist-list"></div>',
                '<input id="chatSearch" class="chat-search" placeholder="Поиск по чатам…" oninput="chatSearch=this.value.toLowerCase();renderHistory()">'
                '<div class="chat-tools"><button type="button" onclick="renameCurrentChat()">Переименовать</button>'
                '<button type="button" onclick="exportCurrentChat()">Экспорт .md</button>'
                '<button type="button" onclick="deleteCurrentChat()">Удалить</button>'
                '<button type="button" onclick="showOfflineDeckModal()">Офлайн-база (<span id="offDeckCnt">0</span>)</button></div>'
                '<div id="hl" class="hist-list"></div>', "поиск и управление чатом")
    page = _sub(page, "const list=sessions.filter(s=>Array.isArray(s.messages)&&s.messages.length>0);",
                "const list=sessions.filter(s=>Array.isArray(s.messages)&&s.messages.length>0&&(!chatSearch||(s.title||'').toLowerCase().includes(chatSearch)||s.messages.some(m=>(m.text||'').toLowerCase().includes(chatSearch))));",
                "фильтр поиска")
    page = _sub(page,
                "const a=memo()[nk(task)];\n const txt=a?a+NOTE:'Нет интернета, и этого вопроса нет в памяти. Задайте его один раз при интернете, и потом он будет отвечать без сети.';",
                "const a=memo()[nk(task)]||searchOfflineAnswer(task);\n const txt=a?(a.includes('офлайн-памяти')||a.includes('истории чатов')?a:a+NOTE):'Нет интернета, и этого вопроса нет в памяти. Задайте его один раз при интернете (или напишите «Запомни для офлайна: ...»), и потом он будет отвечать без сети.';",
                "офлайн-поиск")
    page = _sub(page,
                "if(m.text&&!atts.length&&!/^(Ошибка|Не подключено|Запрос отменён|Нельзя отправлять|\\[ошибка)/.test(m.text))remember(effectiveTask,m.text);",
                "if(m.text&&!atts.length&&!/^(Ошибка|Не подключено|Запрос отменён|Нельзя отправлять|\\[ошибка)/.test(m.text))remember(effectiveTask,m.text);"
                "if(m.text&&MEM_RE.test(effectiveTask)){const savedN=parseAndStoreDeck(m.text);if(savedN>0)m.text+='\\n\\n✔ Сохранено в офлайн-память вопросов: '+savedN}",
                "автосохранение офлайн-вопросов")
    page = _sub(page, "applyLangUI();", "applyLangUI();updateOfflineBadge();", "счётчик офлайн-базы")
    page = _sub(page, '<span id="addFileLbl">Добавить файл</span>\n    </button>',
                '<span id="addFileLbl">Добавить файл</span>\n    </button>'
                '<button type="button" onclick="toggleVoice()">'
                '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
                '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0"/><line x1="12" y1="18" x2="12" y2="21"/></svg>'
                '<span id="voiceLbl">Голосовой ввод</span></button>', "микрофон в меню +")
    page = _sub(page, "</style>", FIXCSS + "</style>", "css")
    page = _sub(page, "<script>", "<script>\n" + FIXJS, "script")
    return page


def patch_admin_page(ap):
    if HIDE_USERS_TAB:
        ap = _sub(ap, "['us','Пользователи ('+D.users.length+')'],", "", "админка: вкладка «Пользователи»")
    ap = _sub(ap, "${c(o.asks,'запросов всего')}",
              "${c(o.today||0,'запросов сегодня')}${c(o.asks,'запросов всего')}", "админка: карточка")
    ap = _sub(ap, '<button class="btn" data-a="cd_reset">Сбросить паузы</button>',
              '<button class="btn" data-a="cd_reset">Сбросить паузы</button>'
              '<button class="btn" data-a="m_test">${D.overview.testing?"Проверка идёт ("+D.overview.test_done+"/"+D.overview.test_total+")…":"Проверить все модели"}</button>',
              "админка: кнопка проверки")
    ap = _sub(ap, "if(a=='m_seed')", "if(a=='m_test')return act({action:'models_test'});\n if(a=='m_seed')", "админка: обработчик")
    return ap


# ---------- общие помощники ----------
def _rec(admin, name, ok, status):
    try:
        admin._rec_model(name, ok=ok, status=status)
    except Exception:
        pass


def _stat(app, name, ok, status):
    try:
        app.record_stat(name, ok, status)
    except Exception:
        pass


def _log(admin, kind, model, text):
    try:
        admin.log_event(kind, model, text)
    except Exception:
        pass


def _count(admin):
    try:
        with admin.LOCK:
            admin.STATS["asks"] += 1
        admin._save()
    except Exception:
        pass


# ---------- фото: Gemini, запасной вариант через OpenRouter ----------
def _vision_answer(app, admin, job, task, history, atts, code, uname):
    pics = [a for a in atts if a.get("kind") == "image" and a.get("data")][:3]
    if not pics:
        return "Не удалось прочитать фото (формат не поддерживается браузером). Попробуйте JPG или PNG."
    system = ("Посмотри на приложенные изображения и ответь на запрос пользователя. Отвечай точно и по делу, "
              "без выдумок: если что-то не видно, так и скажи.")
    base_prompt = app.mkbase(history, task, code, atts, uname)
    last = "нет ответа"
    gem_models = [m for m in app.load() if m.get("provider") == "gemini" and m.get("kind", "text") == "text"
                  and not is_blocked_model(m) and app.has_key(m) and not app.is_dead(m)]
    if gem_models:
        parts = [{"text": base_prompt}] + [
            {"inlineData": {"mimeType": a.get("mime") or "image/jpeg", "data": a["data"]}} for a in pics]
        body = {"systemInstruction": {"parts": [{"text": app.with_now(system, code, uname)}]},
                "contents": [{"role": "user", "parts": parts}], "generationConfig": {"maxOutputTokens": 900}}
        for m in gem_models:
            if app.is_cancelled(job):
                return "Запрос отменён."
            url = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=%s" % (
                urllib.parse.quote(m["id"]), os.environ.get(app.KEYS["gemini"], ""))
            try:
                d = app.post(url, {}, body)
                out = "".join(x.get("text", "") for x in d["candidates"][0]["content"]["parts"]).strip()
                if out:
                    _stat(app, m["name"], True, "OK (фото)")
                    _rec(admin, m["name"], True, "OK (фото)")
                    return out
                last = "пустой ответ"
            except urllib.error.HTTPError as e:
                text = e.read().decode("utf-8", "ignore")[:200]
                last = "HTTP %d" % e.code
                app.DEAD[m["name"]] = time.time() + (3600 - app.DEAD_FOR if e.code == 404 else 0)
                _stat(app, m["name"], False, last)
                _rec(admin, m["name"], False, last)
                _log(admin, "limit" if e.code in (403, 429, 503) else "error", m["name"], text)
            except Exception as ex:
                last = str(ex)[:100]
                _stat(app, m["name"], False, last)
                _rec(admin, m["name"], False, last)
    or_key = os.environ.get(app.KEYS.get("openrouter", ""), "")
    if or_key and not app.is_cancelled(job):
        cands = [m for m in app.load() if m.get("provider") == "openrouter" and m.get("kind", "text") == "text"
                 and not is_blocked_model(m) and app.has_key(m) and not app.is_dead(m)
                 and any(w in m["id"].lower() for w in ("vl", "vision", "gemma", "gemini", "gpt-4o", "gpt-4.1", "claude-3"))]
        if not cands:
            cands = [{"name": "OpenRouter Vision", "provider": "openrouter", "id": "openrouter/free", "kind": "text"}]
        content = [{"type": "text", "text": base_prompt}] + [
            {"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % (a.get("mime") or "image/jpeg", a["data"])}}
            for a in pics]
        for m in cands[:3]:
            try:
                d = app.post(app.BASES["openrouter"] + "/chat/completions", {"Authorization": "Bearer " + or_key},
                             {"model": m["id"], "max_tokens": 900,
                              "messages": [{"role": "system", "content": app.with_now(system, code, uname)},
                                           {"role": "user", "content": content}]})
                out = (d["choices"][0]["message"].get("content") or "").strip()
                if out:
                    _stat(app, m["name"], True, "OK (фото)")
                    _rec(admin, m["name"], True, "OK (фото)")
                    return out
            except Exception as ex:
                last = str(ex)[:100]
                _stat(app, m["name"], False, last)
                _rec(admin, m["name"], False, last)
    if not gem_models and not or_key:
        return "Фото сейчас анализировать нечем: нужен ключ GEMINI_API_KEY или OPENROUTER_API_KEY в настройках сервера."
    return "Не удалось проанализировать фото (%s). Попробуйте позже." % last


# ---------- офлайн-шпаргалка ----------
def _memorize_answer(app, admin, job, task, history, atts, code, uname):
    system = ("Ты помогаешь подготовить офлайн-шпаргалку. Разбери все вопросы, билеты, темы или приложенный текст/фото. "
              "Для КАЖДОГО вопроса или темы выведи строго пару строк:\n"
              "Вопрос: <краткая точная формулировка на том же языке>\n"
              "Ответ: <чёткий, правильный, лаконичный ответ по фактам, без воды>\n\n"
              "Не используй таблицы и вступления: только блоки «Вопрос: ...» и «Ответ: ...».")
    if any(a.get("kind") == "image" and a.get("data") for a in atts):
        return _vision_answer(app, admin, job, system + "\n\nЗапрос пользователя:\n" + task, history, atts, code, uname)
    keyed = [m for m in app.load() if not is_blocked_model(m) and app.has_key(m) and m.get("kind", "text") == "text"]
    if not keyed:
        return "Не подключено ни одной модели."
    ed = app.pick_live(keyed, getattr(app, "EDITOR_PREF", []))
    return app.safe(ed, system, app.mkbase(history, task, code, atts, uname), code, job,
                    max_tokens=1800, allow_fallback=True, user_name=uname)[0]


# ---------- сплочённый совет нескольких моделей ----------
def _select_team_models(app, names, cap):
    live = [m for m in app.load() if m.get("kind", "text") == "text" and not is_blocked_model(m) and app.has_key(m) and not app.is_dead(m)]
    if names:
        named = [m for m in live if m["name"] in names]
        if named:
            return named[:cap]
    rank = {n: i for i, n in enumerate(TEAM_PREF)}
    ordered = sorted(live, key=lambda m: (0 if m["name"] in rank else 1, rank.get(m["name"], 999)))
    if ordered:
        return ordered[:cap]
    return [m for m in app.load() if m.get("kind", "text") == "text" and not is_blocked_model(m) and app.has_key(m)][:cap]


def _team_council(app, job, task, history, names, editor, rounds=1, lang="ru", attachments=None, user_name=""):
    code = app.norm_lang(lang)
    lang_name = app.LANG_CONFIG[code]["lang_name"]
    ev = job["events"]
    cap = max(2, TEAM_COUNCIL_MAX)
    models = _select_team_models(app, names, cap)
    job["names"] = [m["name"] for m in models]
    base = app.mkbase(history, task, code, attachments or [], user_name)
    roles = ["Архитектура, логика и структура решения",
             "Практическая реализация, интерфейс и код",
             "Баланс, риски, крайние случаи и проверка на ошибки",
             "Удобство использования, детали и итоговая цельность",
             "Финальная сверка полноты и качества ответа"]
    answers = {}
    ev.append({"who": "Комната", "text": "Командный совет (%d моделей): распределение ролей и работа" % len(models)})

    def ask_member(item):
        idx, m = item
        role = roles[idx % len(roles)]
        sys_m = ("Ты участник сплочённой команды специалистов, работающей над единым решением без противоречий и повторов. "
                 "Твой фокус: %s. Отвечай на %s языке, по делу, без воды и без упоминания совета или моделей. "
                 "Не используй LaTeX-команды." % (role, lang_name))
        return m, role, app.safe(m, sys_m, base, code, job, max_tokens=1100, allow_fallback=True, user_name=user_name)

    with ThreadPoolExecutor(min(cap, len(models) or 1)) as ex:
        res = list(ex.map(ask_member, enumerate(models)))
    if app.is_cancelled(job):
        job["final"] = "Запрос отменён."
        return
    for m, role, (t, via) in res:
        label = "%s → %s" % (m["name"], via) if via else m["name"]
        ev.append({"who": label, "text": "[%s]\n%s" % (role, t), "via": via})
        if not t.startswith("[ошибка") and not t.startswith("Сейчас лимиты"):
            answers["%s (%s)" % (label, role)] = t
    if app.is_cancelled(job):
        job["final"] = "Запрос отменён."
        return
    all_live = [m for m in app.load() if m.get("kind", "text") == "text" and not is_blocked_model(m) and app.has_key(m) and not app.is_dead(m)]
    ed = next((m for m in all_live if m["name"] == editor), None) or app.pick_live(all_live, app.EDITOR_PREF)
    if not answers:
        job["final"] = "Сейчас лимиты моделей временно исчерпаны. Подождите 1–2 минуты и повторите вопрос."
    elif len(answers) == 1 or not ed:
        job["final"] = next(iter(answers.values()))
    else:
        ev.append({"who": "Комната", "text": "Редактор (%s) объединяет работу команды в единый итог" % ed["name"]})
        board = "\n\n".join("### %s\n%s" % (k, v[:2400]) for k, v in answers.items())
        job["final"] = app.safe(
            ed,
            "Ты главный редактор. Объедини наработки команды в один цельный, точный и завершённый ответ на %s языке, "
            "без противоречий, дублей и упоминания совета, ролей или моделей. Если нужен файл, оформи его блоком "
            "```file:имя.расширение``` целиком. Не используй LaTeX-команды." % lang_name,
            base + "\n\nНаработки команды:\n" + board, code, job,
            max_tokens=2400, allow_fallback=True, user_name=user_name)[0]


# ---------- вызов GitHub Models ----------
def _ask_github(app, m, system, prompt, lang="ru", max_tokens=1000, user_name=""):
    tok = os.environ.get(app.KEYS.get("github", "GITHUB_MODELS_TOKEN"), "")
    if not tok:
        raise RuntimeError("Не задан GITHUB_MODELS_TOKEN")
    url = app.BASES.get("github", EXTRA_BASES["github"]).rstrip("/") + "/chat/completions"
    body = {
        "model": m["id"],
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": app.with_now(system, lang, user_name)},
            {"role": "user", "content": prompt},
        ],
    }
    try:
        d = app.post(url, {"Authorization": "Bearer " + tok}, body)
        return (d["choices"][0]["message"].get("content") or "").strip()
    except urllib.error.HTTPError as e:
        err_txt = e.read().decode("utf-8", "ignore")[:240]
        if e.code in (429, 502, 503, 504) and hasattr(app, "Soft"):
            raise app.Soft("HTTP %d: %s" % (e.code, err_txt))
        raise RuntimeError("HTTP %d: %s" % (e.code, err_txt))


# ---------- проверка моделей одной кнопкой ----------
def _pause(app, name, seconds):
    dead_for = getattr(app, "DEAD_FOR", 120)
    app.DEAD[name] = time.time() + (seconds - dead_for)


def _test_all(app, provider=None):
    TEST.update(running=True, done=0, total=0)
    try:
        ms = [
            m for m in app.load()
            if m.get("kind", "text") == "text"
            and not is_blocked_model(m)
            and app.has_key(m)
            and (not provider or m.get("provider") == provider)
        ]
        TEST["total"] = len(ms)

        def one(m):
            try:
                app.ask_checked(m, "Отвечай одним словом.", "Скажи: ок", "ru", max_tokens=40)
                app.DEAD.pop(m["name"], None)
                _stat(app, m["name"], True, "OK (тест)")
            except app.Soft as e:
                _pause(app, m["name"], getattr(e, "cooldown", None) or getattr(app, "DEAD_FOR", 120))
                _stat(app, m["name"], False, str(e)[:100] or "пауза/лимит")
            except (KeyError, IndexError):
                _stat(app, m["name"], True, "OK (тест)")
            except Exception as ex:
                msg = str(ex)[:120]
                _pause(app, m["name"], 3600 if ("not a valid model id" in msg.lower() or "404" in msg or "unknown_model" in msg.lower()) else 300)
                _stat(app, m["name"], False, msg)
            finally:
                TEST["done"] += 1
                time.sleep(0.25)

        with ThreadPoolExecutor(3) as ex:
            list(ex.map(one, ms))
    finally:
        TEST["running"] = False


def _clean_jobs(app):
    now = time.time()
    with app.JOBS_LOCK:
        for k in [k for k, j in app.JOBS.items()
                  if j.get("ts") and ((now - j["ts"] > 3600 and j.get("done")) or now - j["ts"] > 10800)]:
            app.JOBS.pop(k, None)


# ---------- подключение ----------
def _merged_models(app, orig_load):
    res = orig_load()
    if not isinstance(res, list):
        return res
    out, names, ids = [], set(), set()

    def add(x):
        if not isinstance(x, dict) or is_blocked_model(x):
            return
        n = str(x.get("name", "")).strip().lower()
        i = (str(x.get("provider", "")), str(x.get("id", "")).strip().lower())
        if n in names or i in ids:
            return
        names.add(n)
        ids.add(i)
        out.append(x)

    for x in res:
        add(x)
    if MERGE_CODE_DEFAULTS:
        for x in list(getattr(app, "DEFAULT", None) or []) + EXTRA_MODELS:
            add(dict(x))
    return out


def apply(app, admin=None):
    for k, v in EXTRA_KEYS.items():
        app.KEYS.setdefault(k, v)
    for k, v in EXTRA_BASES.items():
        app.BASES.setdefault(k, v)

    app.COUNCIL_MAX = max(2, TEAM_COUNCIL_MAX)
    app.EDITOR_PREF = list(EDITOR_PREF)
    app.FAST_PREF = list(EDITOR_PREF)
    app.classify_local = classify_local
    app.has_profanity = has_profanity

    orig_has_key = app.has_key

    def has_key(m):
        if is_blocked_model(m):
            return False
        if m.get("provider") == "github":
            return bool(os.environ.get(app.KEYS.get("github", "GITHUB_MODELS_TOKEN"), ""))
        return orig_has_key(m)

    app.has_key = has_key

    if admin is not None and callable(getattr(admin, "RAW_HAS_KEY", None)):
        orig_raw_hk = admin.RAW_HAS_KEY

        def raw_has_key(m):
            if m.get("provider") == "github":
                return bool(os.environ.get(app.KEYS.get("github", "GITHUB_MODELS_TOKEN"), ""))
            return orig_raw_hk(m)

        admin.RAW_HAS_KEY = raw_has_key

    orig_ask_checked = app.ask_checked

    def ask_checked(m, system, prompt, lang="ru", max_tokens=1000, user_name="", *a, **kw):
        if m.get("provider") == "github":
            return _ask_github(app, m, system, prompt, lang=lang, max_tokens=max_tokens, user_name=user_name)
        return orig_ask_checked(m, system, prompt, lang, max_tokens=max_tokens, user_name=user_name, *a, **kw)

    app.ask_checked = ask_checked

    orig_load = app.load
    app.load = lambda: _merged_models(app, orig_load)

    _prune_models(app, admin)

    orig_with_now = app.with_now
    app.with_now = lambda system, lang="ru", user_name="": orig_with_now(system, lang, user_name) + "\n" + STYLE + "\n" + FILE_RULE
    orig_now_context = app.now_context
    app.now_context = lambda lang="ru", user_name="": orig_now_context(lang, user_name).replace(
        "Обращайся к нему по имени естественно.", "Используй имя редко.")

    orig_pick = app.pick_live

    def pick_live(models, prefs):
        filtered = [m for m in models if not is_blocked_model(m)]
        use_models = filtered or models
        if getattr(_tl, "profile", "fast") == "code":
            prefs = CODE_PREF + list(prefs)
        return orig_pick(use_models, prefs)

    app.pick_live = pick_live

    orig_safe = app.safe

    def safe(m, *a, **kw):
        if (is_blocked_model(m) or app.is_dead(m)) and kw.get("allow_fallback", True):
            alt = [x for x in app.fallbacks(m) if not is_blocked_model(x)]
            if alt:
                m = alt[0]
        return orig_safe(m, *a, **kw)

    app.safe = safe

    orig_gen = app.gen_image

    def gen_image(m, prompt):
        u = orig_gen(m, prompt)
        if m.get("provider") == "pollinations" and "seed=" not in u:
            u += "&seed=%d" % random.randint(1, 10 ** 9)
        return u

    app.gen_image = gen_image

    if admin is not None and hasattr(admin, "_rec_model"):
        orig_rec = admin._rec_model

        def rec(name, ok=None, status=None, switched=False):
            if _is_blocked_name(name):
                return
            if ok is True and status == "OK (резерв)":
                return orig_rec(name, ok=None, status=status, switched=False)
            return orig_rec(name, ok=ok, status=status, switched=switched)

        admin._rec_model = rec

    orig_run = app.run

    def run(job, task, history, names, editor, rounds, mode="auto", fast=None, lang="ru", attachments=None, user_name=""):
        job.setdefault("ts", time.time())
        atts = attachments or []
        code, uname = app.norm_lang(lang), (user_name or "").strip()[:40]
        _tl.profile = classify_profile(task, bool(atts))
        own = None
        if MEMORIZE_RE.search(task or ""):
            own = "memorize"
        elif any(a.get("kind") == "image" for a in atts):
            own = "vision"
        elif mode in ("auto", "fast", None, "") and not IMG_RE.search((task or "").lower()) and is_team_task(task):
            own = "team"
        if not own:
            try:
                return orig_run(job, task, history, names, editor, rounds, mode, fast, lang, attachments, user_name)
            finally:
                _tl.profile = "fast"
        if admin is not None:
            _count(admin)
        try:
            if app.has_profanity(task) or app.has_profanity(uname):
                job["final"] = PROFANITY_MSG
            elif own == "memorize":
                job["final"] = _memorize_answer(app, admin, job, task, history, atts, code, uname)
            elif own == "vision":
                job["final"] = _vision_answer(app, admin, job, task, history, atts, code, uname)
            else:
                _team_council(app, job, task, history, list(names or []), editor, rounds, lang, atts, uname)
        except Exception as e:
            job["final"] = "Ошибка: %s" % str(e)[:200]
        finally:
            _tl.profile = "fast"
            job["done"] = True

    app.run = run

    orig_get, orig_post = app.H.do_GET, app.H.do_POST

    def do_get(self):
        p = urllib.parse.urlparse(self.path)
        if p.path == "/health":
            return self.send("ok", ctype="text/plain")
        if p.path == "/api/job" and "id" not in urllib.parse.parse_qs(p.query):
            return self.send({"error": "no id"}, 400)
        return orig_get(self)

    def do_post(self):
        if urllib.parse.urlparse(self.path).path != "/api/ask":
            return orig_post(self)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > MAX_BODY:
            return self.send({"error": "Слишком большой запрос"}, 413)
        raw = self.rfile.read(n)
        self.rfile = BytesIO(raw)
        if not self.authed():
            return orig_post(self)
        try:
            d = json.loads(raw)
            assert isinstance(d, dict)
        except Exception:
            return self.send({"error": "Некорректный JSON"}, 400)
        d["task"] = str(d.get("task", ""))[:MAX_TASK]
        d["user_name"] = re.sub(r"[\x00-\x1f]+", " ", str(d.get("user_name", "")))[:40]
        d["models"] = [str(x)[:80] for x in (d.get("models") or [])[:10]]
        d["history"] = [{"role": str(h.get("role", ""))[:12], "text": str(h.get("text", ""))[:1500]}
                        for h in (d.get("history") or [])[-6:] if isinstance(h, dict)]
        atts = []
        for a in (d.get("attachments") or [])[:6]:
            if not isinstance(a, dict):
                continue
            is_img = a.get("kind") == "image"
            data = str(a.get("data", "")) if is_img else ""
            try:
                size = int(a.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            atts.append({"name": str(a.get("name", ""))[:120], "kind": "image" if is_img else "file", "size": size,
                         "text": str(a.get("text", ""))[:2000], "data": data if len(data) <= 600000 else "",
                         "mime": str(a.get("mime", ""))[:30]})
        d["attachments"] = atts
        ip = admin.ip_of(self) if (admin is not None and hasattr(admin, "ip_of")) else self.client_address[0]
        ok, msg = quota_take(ip)
        if not ok:
            job = {"events": [], "done": True, "cancel": False, "final": msg, "ts": time.time()}
            if hasattr(app, "register_job"):
                jid = app.register_job(job)
            else:
                import uuid
                jid = uuid.uuid4().hex
                with app.JOBS_LOCK:
                    app.JOBS[jid] = job
            return self.send({"id": jid})
        body = json.dumps(d, ensure_ascii=False).encode()
        self.rfile = BytesIO(body)
        self.headers.replace_header("Content-Length", str(len(body)))
        return orig_post(self)

    app.H.do_GET, app.H.do_POST = do_get, do_post

    def cleaner():
        while True:
            time.sleep(600)
            _clean_jobs(app)

    threading.Thread(target=cleaner, daemon=True).start()

    if admin is not None:
        orig_act = admin.act

        def act(d):
            if isinstance(d, dict):
                a = d.get("action")
                if a == "models_test":
                    if not TEST["running"]:
                        threading.Thread(target=_test_all, args=(app,), daemon=True).start()
                    return {"ok": True}
                if a == "models_test_provider":
                    prov = str(d.get("provider") or "").strip()
                    if not prov:
                        raise ValueError("Укажите провайдер")
                    if not TEST["running"]:
                        threading.Thread(target=_test_all, args=(app, prov), daemon=True).start()
                    return {"ok": True}
                if a == "model_delete":
                    del_name = str(d.get("name") or "").strip().lower()
                    if del_name:
                        USER_HIDDEN.add(del_name)
                if a in ("models_reset", "models_seed_default"):
                    USER_HIDDEN.clear()
            res = orig_act(d)
            _prune_models(app, admin)
            return res

        admin.act = act

        orig_snapshot = admin.snapshot

        def snapshot():
            s = orig_snapshot()
            s["overview"].update(today=used_today(), limit_user=USER_LIMIT, testing=TEST["running"],
                                 test_done=TEST["done"], test_total=TEST["total"])
            return s

        admin.snapshot = snapshot
        if hasattr(admin, "ADMIN_PAGE"):
            admin.ADMIN_PAGE = patch_admin_page(admin.ADMIN_PAGE)

    app.PAGE = patch_page(app.PAGE)
