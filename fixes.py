"""fixes.py: исправления и улучшения Syntrating поверх вашего app.py и admin.py.

Подключается из main.py:  admin.install(app); fixes.apply(app, admin)
Ничего в app.py и admin.py править не нужно.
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
GLOBAL_LIMIT = int(os.environ.get("GLOBAL_DAILY_LIMIT", "0"))  # 0 = выключено
TEAM_COUNCIL_MAX = int(os.environ.get("COUNCIL_MAX", "4"))
MANUAL_PAUSED = set()
MANUAL_PAUSED_LOCK = threading.Lock()
MAX_TASK = 4000
MAX_BODY = 3500000
USAGE = {"day": "", "total": 0, "ips": {}}
USAGE_LOCK = threading.Lock()
TEST = {"running": False, "done": 0, "total": 0, "provider": ""}

TEAM_PREF = [
    "Gemini 3.5 Flash-Lite",
    "DeepSeek V3 · OpenRouter",
    "Qwen3 Coder · OpenRouter",
    "GPT-OSS 120B · Groq",
    "Qwen3 235B A22B · OpenRouter",
]

# ---------- распознавание просьбы нарисовать, офлайн-запоминания и профиля ----------
IMG_RE = re.compile(
    r"\bнарису\w*"
    r"|\b(?:сгенерируй\w*|создай\w*|сделай\w*)\s+(?:\w+\s+){0,2}(?:картинк|изображени|фото|иллюстраци|логотип|аватар)\w*"
    r"|\b3d[- ]?рендер\w*|\bdraw\s+(?:me\s+)?(?:an?|the)\b"
    r"|\bgenerate\s+(?:an?\s+)?(?:image|picture|photo|logo)\b|նկարիր",
    re.I,
)
MEMORIZE_RE = re.compile(
    r"(?:запомн\w*|сохран\w*|выуч\w*|подготов\w*).*(?:офлайн|оффлайн|без\s+интернет|без\s+сет|контрольн|экзамен|шпаргалк)"
    r"|^(?:запомни|сохрани)\s+(?:все\s+)?(?:вопросы|темы|билеты|ответы|материал)",
    re.I | re.S,
)
CODE_RE = re.compile(
    r"\b(?:код|python|javascript|typescript|html|css|sql|react|node|api|баг|ошибк\w*|скрипт|функци\w*|class |def |SELECT )\b",
    re.I,
)
COMPLEX = (
    "напиши код",
    "код ",
    "python",
    "javascript",
    "html",
    "sql",
    "архитектур",
    "сравни",
    "разбери",
    "почему ",
    "как сделать",
    "пошагов",
    "план ",
    "проанализируй",
    "оптимизируй",
    "исправь ошибку",
    "симулятор",
    "игру",
    "игра ",
    "мини-игр",
    "проект",
    "write code",
    "explain ",
    "compare ",
    "plan ",
)
TEAMWORK_RE = re.compile(
    r"\b(?:симулятор|игру|игра|мини-игр\w*|архитектур\w*|проект\w*|спроецируй\w*|разработ\w*|сравни\w*|проанализируй\w*|оптимизируй\w*)\b",
    re.I,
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
  if IMG_RE.search(s):
    return "image"
  if CODE_RE.search(s):
    return "code"
  if (
      has_attachments
      or len(s) > 120
      or "\n" in s
      or any(w in s.lower() for w in COMPLEX)
  ):
    return "council"
  return "fast"


def is_team_task(task, has_attachments=False):
  s = (task or "").strip()
  return bool(
      has_attachments or len(s) > 140 or "\n" in s or TEAMWORK_RE.search(s)
  )


# ---------- мат-фильтр по целым словам ----------
BAD_WORD = re.compile(
    r"^(?:ху[йяеёюи]\w*|п[ие]зд\w*|[её]б[аоуиыеёлн]\w*|бл[яе]ть?|бля\w*|муд(?:ак|ила|ло)\w*|пид[оае]р\w*"
    r"|шлюх\w*|fuck\w*|shit\w*|bitch\w*|asshole\w*)$"
)


def has_profanity(text):
  cleaned = re.sub(r"[^a-zа-яё0-9\s]+", " ", (text or "").lower())
  squeezed = re.sub(r"(.)\1{2,}", r"\1\1", cleaned)
  words = re.findall(r"[a-zа-яё0-9]+", cleaned) + re.findall(
      r"[a-zа-яё0-9]+", squeezed
  )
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
    "Когда пользователь просит создать готовый файл, игру, симулятор, веб-страницу, скрипт, таблицу, конфиг или "
    "документ для запуска/скачивания, всегда отдавай полный рабочий файл целиком (без обрывов и «допишите сами») "
    "в блоке вида:\n"
    "```file:имя_файла.расширение\n"
    "<полное содержимое файла>\n"
    "```\n"
    "Например: ```file:game.html``` или ```file:script.py```. Рядом коротко и по делу опиши ключевые решения."
)

TEAM_RULE = (
    "Работайте сплочённой командой специалистов над единым решением без противоречий и повторов: "
    "один участник продумывает архитектуру и логику, другой — интерфейс и практическую реализацию, "
    "третий — баланс, крайние случаи и проверку на ошибки. Соберите всё в цельный, завершённый результат."
)


# ---------- квоты ----------
def _today():
  return time.strftime("%Y-%m-%d", time.gmtime())


def quota_take(ip):
  with USAGE_LOCK:
    if USAGE["day"] != _today():
      USAGE.update(day=_today(), total=0, ips={})
    if GLOBAL_LIMIT and USAGE["total"] >= GLOBAL_LIMIT:
      return (
          False,
          "На сегодня общий лимит сервиса исчерпан. Он обновится завтра.",
      )
    n = USAGE["ips"].get(ip, 0)
    if USER_LIMIT and n >= USER_LIMIT:
      return (
          False,
          "Дневной лимит запросов (%d) исчерпан. Он обновится завтра."
          % USER_LIMIT,
      )
    USAGE["ips"][ip] = n + 1
    USAGE["total"] += 1
  return True, ""


def used_today():
  with USAGE_LOCK:
    return USAGE["total"] if USAGE["day"] == _today() else 0


# ---------- JavaScript и CSS для страницы чата ----------
FIXJS = r"""
const PAL=['#6366f1','#0ea5e9','#14b8a6','#22a06b','#8b5cf6','#d97706','#0891b2','#7c3aed','#2563eb','#059669'];
function modelColor(n){let h=0;for(const ch of String(n||''))h=(h*31+ch.charCodeAt(0))>>>0;return PAL[h%PAL.length]}
const SYS_RE=/^(Сообщение или имя содержат|Нельзя отправлять|Запрос отменён|Нет интернета|Не удалось связаться|Не подключено|Ошибка:|Сейчас лимиты|Дневной лимит|На сегодня общий лимит|Не удалось проанализировать|Не удалось прочитать фото|Фото сейчас)/;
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
  items.push(`<div class="dl-file-card"><span>📄 <b>${esc(fname)}</b></span><button type="button" data-dl="${key}">Скачать</button></div>`);
  idx++;
 }
 return items.length?`<div class="dl-files">${items.join('')}</div>`:'';
}
function downloadGenFile(key){
 const f=GEN_FILES[key];
 if(!f)return;
 const b=new Blob([f.content],{type:mimeForFile(f.name)});
 const u=URL.createObjectURL(b);
 const a=document.createElement('a');
 a.href=u;
 a.download=f.name;
 document.body.appendChild(a);
 a.click();
 a.remove();
 setTimeout(()=>URL.revokeObjectURL(u),2000);
}

// --- Офлайн-база вопросов и ответов (сохраняется в localStorage) ---
function loadOfflineDeck(){
 try{const a=JSON.parse(localStorage.offlineDeck||'[]');return Array.isArray(a)?a:[]}catch(e){return[]}
}
function saveOfflineDeck(arr){
 try{localStorage.offlineDeck=JSON.stringify(arr.slice(-300))}catch(e){}
 updateOfflineBadge();
}
function updateOfflineBadge(){
 const el=document.getElementById('offDeckCnt');
 if(el)el.textContent=loadOfflineDeck().length;
}
function parseAndStoreDeck(text){
 const lines=String(text||'').split(/\r?\n/);
 const deck=loadOfflineDeck();
 let curQ='',curA=[],added=0;
 const flush=()=>{
  const q=curQ.trim(),a=curA.join('\n').trim();
  if(q&&a){
   const idx=deck.findIndex(x=>x.q.toLowerCase()===q.toLowerCase());
   if(idx>=0)deck[idx]={q,a,ts:Date.now()};
   else deck.push({q,a,ts:Date.now()});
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
 return String(s||'').toLowerCase().replace(/[^\p{L}\p{N}\s]+/gu,' ').split(/\s+/).filter(w=>w.length>=2);
}
function searchOfflineAnswer(query){
 const qTokens=tokenize(query);
 const deck=loadOfflineDeck();
 const scored=[];
 for(const item of deck){
  const hay=(item.q+' '+item.a).toLowerCase();
  const qLow=item.q.toLowerCase();
  let score=0;
  for(const tok of qTokens){
   if(qLow.includes(tok))score+=3;
   else if(hay.includes(tok))score+=1;
  }
  if(score>0)scored.push({score,q:item.q,a:item.a});
 }
 scored.sort((a,b)=>b.score-a.score);
 if(scored.length){
  const top=scored.slice(0,2);
  return top.map(x=>`**${x.q}**\n${x.a}`).join('\n\n---\n\n')+'\n\n_(ответ из офлайн-памяти без интернета)_';
 }
 const histHits=[];
 for(const s of sessions){
  const msgs=s.messages||[];
  for(let i=0;i<msgs.length;i++){
   if(msgs[i].role==='user'){
    const uLow=(msgs[i].text||'').toLowerCase();
    let sc=0;
    for(const tok of qTokens)if(uLow.includes(tok))sc+=2;
    if(sc>0&&msgs[i+1]&&msgs[i+1].role==='assistant'&&msgs[i+1].text){
     histHits.push({sc,q:msgs[i].text,a:msgs[i+1].text});
    }
   }
  }
 }
 histHits.sort((a,b)=>b.sc-a.sc);
 if(histHits.length){
  return histHits[0].a+'\n\n_(найдено в сохранённой истории чатов без интернета)_';
 }
 return '';
}
function showOfflineDeckModal(){
 const deck=loadOfflineDeck();
 if(!deck.length)return alert('Офлайн-память пока пуста. Пока есть интернет, напишите: «Запомни для офлайна: ...» и список вопросов или конспект.');
 const preview=deck.slice(-20).map((x,i)=>`${i+1}. ${x.q} — ${x.a.slice(0,80)}${x.a.length>80?'…':''}`).join('\n');
 if(confirm(`В офлайн-памяти сохранено вопросов: ${deck.length}\n\nПоследние:\n${preview}\n\nНажмите «ОК», чтобы оставить базу, или «Отмена», если хотите очистить её.`))return;
 if(confirm('Точно очистить всю офлайн-память?')){saveOfflineDeck([]);alert('Офлайн-память очищена')}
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
function exportCurrentChat(){
 const cur=sessions.find(s=>s.id===activeId);
 const msgs=cur&&cur.messages||[];
 if(!msgs.length)return alert('В чате пока нет сообщений');
 const lines=['# '+(cur.title||'Чат'), ''];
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
)

ADMIN_CLEANUP_JS = r"""
<script>
(function(){
 function removeUsersTab(){
  document.querySelectorAll('button,a,[role="tab"],.tab,.nav-item').forEach(el=>{
   const txt=(el.textContent||'').trim();
   if(/^пользовател/i.test(txt)||/^users$/i.test(txt)){
    const target=el.closest('li,div.tab,button,a')||el;
    target.style.display='none';
   }
  });
  document.querySelectorAll('[id*="user" i],[data-tab*="user" i],[data-section*="user" i]').forEach(el=>{
   if(!el.closest('#keyGate')&&!el.closest('#nameGate')){
    el.style.display='none';
   }
  });
 }
 if(document.readyState==='loading'){
  document.addEventListener('DOMContentLoaded',()=>{removeUsersTab();setInterval(removeUsersTab,1200)});
 }else{
  removeUsersTab();setInterval(removeUsersTab,1200);
 }
})();
</script>
"""


def _sub(text, old, new, label):
  if old in text:
    return text.replace(old, new, 1)
  print("[fixes] не найдено место для правки:", label, flush=True)
  return text


def patch_page(page):
  page2 = re.sub(
      r"const col=n=>[^\n]*\n",
      "const col=n=>modelColor(n);\n",
      page,
      count=1,
  )
  if page2 == page:
    print("[fixes] не найдено место для правки: цвета", flush=True)
  page = page2

  page = _sub(
      page,
      "if(b=t.closest('[data-c]'))",
      "if(b=t.closest('[data-dl]')){downloadGenFile(b.dataset.dl);return}\n"
      " if(b=t.closest('[data-c]'))",
      "скачивание файлов",
  )

  page2 = re.sub(
      r"(msg\.shown=Math\.min\(full\.length,\(msg\.shown\|\|0\)\+step\);\s*)render\(\);",
      lambda m: m.group(1) + "tickType(msg);",
      page,
      count=1,
  )
  if page2 == page:
    print("[fixes] не найдено место для правки: печать ответа", flush=True)
  page = page2

  page = _sub(
      page,
      "let thumb='',textContent='';",
      "let thumb='',textContent='',imgData=null;",
      "handleFiles 1",
  )
  page = _sub(
      page,
      "try{thumb=await readFileAsDataUrl(f)}catch(e){}",
      "try{imgData=await shrinkImage(f);thumb=imgData.thumb}catch(e){imgData=null}",
      "handleFiles 2",
  )
  page2 = re.sub(
      r"text:textContent\s*\}\);",
      "text:textContent\n  });\n  if(imgData)ATT_DATA[pendingAtts[pendingAtts.length-1].id]=imgData;",
      page,
      count=1,
  )
  if page2 == page:
    print("[fixes] не найдено место для правки: handleFiles 3", flush=True)
  page = page2

  page = _sub(
      page,
      "const apiAtts=atts.map(x=>({name:x.name,kind:x.kind,size:x.size,text:x.text}));",
      "const apiAtts=atts.map(x=>{const d=ATT_DATA[x.id];return {name:x.name,kind:x.kind,size:x.size,text:x.text,data:d?d.data:'',mime:d?d.mime:''}});"
      "atts.forEach(x=>{delete ATT_DATA[x.id]});",
      "apiAtts",
  )

  page = _sub(
      page,
      '<div id="hl" class="hist-list"></div>',
      '<input id="chatSearch" class="chat-search" placeholder="Поиск по чатам…" oninput="chatSearch=this.value.toLowerCase();renderHistory()">'
      '<div class="chat-tools"><button type="button" onclick="renameCurrentChat()">Переименовать</button>'
      '<button type="button" onclick="exportCurrentChat()">Экспорт .md</button>'
      '<button type="button" onclick="deleteCurrentChat()">Удалить</button>'
      '<button type="button" onclick="showOfflineDeckModal()">Офлайн-база (<span id="offDeckCnt">0</span>)</button></div>'
      '<div id="hl" class="hist-list"></div>',
      "поиск и управление чатом",
  )

  page = _sub(
      page,
      "const list=sessions.filter(s=>Array.isArray(s.messages)&&s.messages.length>0);",
      "const list=sessions.filter(s=>Array.isArray(s.messages)&&s.messages.length>0&&(!chatSearch||(s.title||'').toLowerCase().includes(chatSearch)||s.messages.some(m=>(m.text||'').toLowerCase().includes(chatSearch))));",
      "фильтр поиска",
  )

  page = _sub(
      page,
      "const a=memo()[nk(task)];\n const txt=a?a+NOTE:'Нет интернета, и этого вопроса нет в памяти. Задайте его один раз при интернете, и потом он будет отвечать без сети.';",
      "const a=memo()[nk(task)]||searchOfflineAnswer(task);\n const txt=a?(a.includes('офлайн-памяти')||a.includes('истории чатов')?a:a+NOTE):'Нет интернета, и этого вопроса нет в памяти. Задайте его один раз при интернете (или напишите «Запомни для офлайна: ...»), и потом он будет отвечать без сети.';",
      "офлайн поиск",
  )

  page = _sub(
      page,
      "if(m.text&&!atts.length&&!/^(Ошибка|Не подключено|Запрос отменён|Нельзя отправлять|\\[ошибка)/.test(m.text))remember(effectiveTask,m.text);",
      "if(m.text&&!/^(Ошибка|Не подключено|Запрос отменён|Нельзя отправлять|\\[ошибка)/.test(m.text)){remember(effectiveTask,m.text);const savedN=parseAndStoreDeck(m.text);if(savedN>0)m.text+='\\n\\n✔ Сохранено в офлайн-память вопросов: '+savedN;}",
      "автосохранение офлайн-вопросов",
  )

  page = _sub(
      page,
      'h+=`<div class="a ${isTyping?\'typing\':\'\'}" data-m="${i}">${md(partText)}</div><div class="tools"><button data-c="${i}">${d.copy}</button></div>`;',
      'h+=`<div class="a ${isTyping?\'typing\':\'\'}" data-m="${i}">${md(partText)}</div>${!isTyping?renderFilesBar(i,full):\'\'}<div class="tools"><button data-c="${i}">${d.copy}</button></div>`;',
      "карточка скачивания файла",
  )

  page = _sub(
      page, "applyLangUI();", "applyLangUI();updateOfflineBadge();", "счётчик офлайн-базы"
  )

  page = _sub(
      page,
      '<span id="addFileLbl">Добавить файл</span>\n    </button>',
      '<span id="addFileLbl">Добавить файл</span>\n    </button>'
      '<button type="button" onclick="toggleVoice()" style="background:transparent">'
      '<svg class="ico" style="background:transparent" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
      '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0"/><line x1="12" y1="18" x2="12" y2="21"/></svg>'
      '<span id="voiceLbl">Голосовой ввод</span></button>',
      "микрофон в меню +",
  )

  page = _sub(page, "</style>", FIXCSS + "</style>", "css")
  page = _sub(page, "<script>", "<script>\n" + FIXJS, "script")
  return page


def patch_admin_page(ap):
  ap = re.sub(
      r"<button[^>]*>\s*Пользовател\w*\s*</button>|<a[^>]*>\s*Пользовател\w*\s*</a>",
      "",
      ap,
      flags=re.I,
  )
  ap = _sub(
      ap,
      "<tr><th>#</th><th>Название</th><th>Провайдер</th><th>ID модели</th><th>Тип</th><th>Ключ</th><th>Пауза</th><th>Вызовы / OK / Ош.</th><th>Замен</th><th>Статус</th></tr>",
      "<tr><th>#</th><th>Название</th><th>Провайдер</th><th>ID модели</th><th>Тип</th><th>Ключ</th><th>Пауза</th><th>Вызовы / OK / Ош.</th><th>Замен</th><th>Статус</th><th>Управление</th></tr>",
      "админка: заголовок таблицы",
  )
  ap = _sub(
      ap,
      "<td>${esc(m.last_status||'ожидание')}</td>\n </tr>",
      "<td>${esc(m.last_status||'ожидание')}</td>\n"
      "  <td><button type=\"button\" onclick=\"togglePauseModel('${encodeURIComponent(m.name)}',${m.dead?'false':'true'})\" style=\"padding:5px 9px;font-size:12px\">${m.dead?'Снять паузу':'На паузу'}</button></td>\n </tr>",
      "админка: кнопка паузы строки",
  )
  ap = _sub(
      ap,
      '<button class="pri" onclick="resetDead()">Сбросить паузы моделей</button>',
      '<button class="pri" onclick="resetDead()">Сбросить паузы моделей</button>'
      '<button onclick="testAllModels()">Проверить все модели</button>',
      "админка: кнопка проверки",
  )
  ap = _sub(
      ap,
      "async function saveJson(){",
      "async function togglePauseModel(encName,pause){const name=decodeURIComponent(encName);paint(await req('/api/admin/set-pause',{name,pause}));$('#statusMsg').textContent=(pause?'Поставлена на паузу: ':'Снята с паузы: ')+name}\n"
      "async function testAllModels(){const d=await req('/api/admin/test-models',{});$('#statusMsg').textContent=d.msg||'Проверка запущена';setTimeout(loadState,2500)}\nasync function saveJson(){",
      "админка: обработчики паузы и теста",
  )
  if "</body>" in ap:
    ap = ap.replace("</body>", ADMIN_CLEANUP_JS + "</body>", 1)
  else:
    ap = ap + ADMIN_CLEANUP_JS
  return ap


# ---------- подготовка офлайн-базы вопросов (пока есть интернет) ----------
def _memorize_answer(app, admin, job, task, history, atts, code, uname):
  system = (
      "Ты помогаешь подготовить офлайн-шпаргалку для ученика перед контрольной/экзаменом. "
      "Разбери все вопросы, билеты, темы или приложенный текст/фото. "
      "Для КАЖДОГО вопроса или темы выведи строго пару строк:\n"
      "Вопрос: <краткая точная формулировка вопроса на том же языке, на котором задан вопрос>\n"
      "Ответ: <чёткий, правильный, лаконичный ответ по фактам (даты, имена, события, определения), без воды>\n\n"
      "Не используй markdown-таблицы и лишние вступления — только блоки «Вопрос: ...» и «Ответ: ...»."
  )
  if any(a.get("kind") == "image" and a.get("data") for a in atts):
    return _vision_answer(
        app,
        admin,
        job,
        system + "\n\nЗапрос пользователя:\n" + task,
        history,
        atts,
        code,
        uname,
    )
  allm = app.load()
  keyed = [
      m for m in allm if app.has_key(m) and m.get("kind", "text") == "text"
  ]
  if not keyed:
    return "Не подключено ни одной модели."
  ed = app.pick_live(keyed, getattr(app, "EDITOR_PREF", []))
  return app.safe(
      ed,
      system,
      app.mkbase(history, task, code, atts, uname),
      code,
      job,
      max_tokens=1800,
      allow_fallback=True,
      user_name=uname,
  )[0]


# ---------- фото: чтение моделью Gemini с запасным вариантом через OpenRouter ----------
def _vision_answer(app, admin, job, task, history, atts, code, uname):
  pics = [a for a in atts if a.get("kind") == "image" and a.get("data")][:3]
  if not pics:
    return "Не удалось прочитать фото (формат не поддерживается браузером). Попробуйте JPG или PNG."
  system = (
      "Посмотри на приложенные изображения и ответь на запрос пользователя. Отвечай точно и по делу, "
      "без выдумок: если что-то не видно, так и скажи."
  )
  base_prompt = app.mkbase(history, task, code, atts, uname)
  last = "нет ответа"

  gem_models = [
      m
      for m in app.load()
      if m.get("provider") == "gemini"
      and m.get("kind", "text") == "text"
      and app.has_key(m)
      and not app.is_dead(m)
  ]
  if gem_models:
    parts = [{"text": base_prompt}] + [
        {
            "inlineData": {
                "mimeType": a.get("mime") or "image/jpeg",
                "data": a["data"],
            }
        }
        for a in pics
    ]
    body = {
        "systemInstruction": {
            "parts": [{"text": app.with_now(system, code, uname)}]
        },
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"maxOutputTokens": 900},
    }
    for m in gem_models:
      if app.is_cancelled(job):
        return "Запрос отменён."
      url = (
          "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=%s"
          % (
              urllib.parse.quote(m["id"]),
              os.environ.get(app.KEYS["gemini"], ""),
          )
      )
      try:
        d = app.post(url, {}, body)
        out = "".join(
            x.get("text", "") for x in d["candidates"][0]["content"]["parts"]
        ).strip()
        if out:
          app.record_stat(m["name"], True, "OK (фото)")
          return out
        last = "пустой ответ"
      except urllib.error.HTTPError as e:
        e.read().decode("utf-8", "ignore")[:200]
        last = "HTTP %d" % e.code
        app.DEAD[m["name"]] = time.time() + (
            3600 - app.DEAD_FOR if e.code == 404 else 0
        )
        app.record_stat(m["name"], False, last)
      except Exception as ex:
        last = str(ex)[:100]
        app.record_stat(m["name"], False, last)

  or_key = os.environ.get(app.KEYS.get("openrouter", ""), "")
  if or_key and not app.is_cancelled(job):
    or_cands = [
        m
        for m in app.load()
        if m.get("provider") == "openrouter"
        and m.get("kind", "text") == "text"
        and app.has_key(m)
        and not app.is_dead(m)
        and (
            "vl" in m["id"].lower()
            or "vision" in m["id"].lower()
            or "gemma" in m["id"].lower()
        )
    ]
    if not or_cands:
      or_cands = [
          {
              "name": "OpenRouter Vision",
              "provider": "openrouter",
              "id": "openrouter/free",
              "kind": "text",
          }
      ]
    content = [{"type": "text", "text": base_prompt}] + [
        {
            "type": "image_url",
            "image_url": {
                "url": f"data:{a.get('mime') or 'image/jpeg'};base64,{a['data']}"
            },
        }
        for a in pics
    ]
    for m in or_cands[:3]:
      try:
        d = app.post(
            app.BASES["openrouter"] + "/chat/completions",
            {"Authorization": "Bearer " + or_key},
            {
                "model": m["id"],
                "max_tokens": 900,
                "messages": [
                    {
                        "role": "system",
                        "content": app.with_now(system, code, uname),
                    },
                    {"role": "user", "content": content},
                ],
            },
        )
        out = (d["choices"][0]["message"].get("content") or "").strip()
        if out:
          app.record_stat(m["name"], True, "OK (фото)")
          return out
      except Exception as ex:
        last = str(ex)[:100]
        app.record_stat(m["name"], False, last)

  if not gem_models and not or_key:
    return "Фото сейчас анализировать нечем: нужен ключ GEMINI_API_KEY или OPENROUTER_API_KEY в настройках сервера."
  return "Не удалось проанализировать фото (%s). Попробуйте позже." % last


# ---------- проверка всех моделей или одного провайдера ----------
def _test_all(app, provider_filter=""):
  TEST.update(running=True, done=0, total=0, provider=provider_filter or "")
  try:
    ms = [
        m
        for m in app.load()
        if m.get("kind", "text") == "text"
        and app.has_key(m)
        and (not provider_filter or m.get("provider") == provider_filter)
    ]
    TEST["total"] = len(ms)

    def one(m):
      try:
        app.ask_checked(
            m, "Отвечай одним словом.", "Скажи: ок", "ru", max_tokens=40
        )
        app.record_stat(m["name"], True, "OK (тест)")
      except app.Soft as e:
        cd = getattr(e, "cooldown", None) or app.DEAD_FOR
        app.DEAD[m["name"]] = time.time() + max(0, cd - app.DEAD_FOR)
        app.record_stat(m["name"], False, str(e)[:100] or "пауза/лимит")
      except (KeyError, IndexError):
        pass
      except Exception as ex:
        app.DEAD[m["name"]] = time.time()
        app.record_stat(m["name"], False, str(ex)[:100])
      finally:
        TEST["done"] += 1

    with ThreadPoolExecutor(6) as ex:
      list(ex.map(one, ms))
  finally:
    TEST.update(running=False, provider="")


def _clean_jobs(app):
  now = time.time()
  with app.JOBS_LOCK:
    for k in [
        k
        for k, j in app.JOBS.items()
        if j.get("ts")
        and ((now - j["ts"] > 3600 and j.get("done")) or now - j["ts"] > 10800)
    ]:
      app.JOBS.pop(k, None)


def _select_team_models(app, names, cap):
  live_keyed = [
      m
      for m in app.load()
      if m.get("kind", "text") == "text"
      and app.has_key(m)
      and not app.is_dead(m)
  ]
  if names:
    named = [m for m in live_keyed if m["name"] in names]
    if named:
      return named[:cap]
  pref_rank = {n: i for i, n in enumerate(TEAM_PREF)}
  ordered = sorted(
      live_keyed,
      key=lambda m: (
          0 if m["name"] in pref_rank else 1,
          pref_rank.get(m["name"], 999),
      ),
  )
  if ordered:
    return ordered[:cap]
  return [
      m
      for m in app.load()
      if m.get("kind", "text") == "text" and app.has_key(m)
  ][:cap]


# ---------- сплочённый совет нескольких моделей ----------
def _team_council(
    app,
    job,
    task,
    history,
    names,
    editor,
    rounds,
    lang="ru",
    attachments=None,
    user_name="",
):
  code = app.norm_lang(lang)
  lang_name = app.LANG_CONFIG[code]["lang_name"]
  ev = job["events"]
  cap = max(2, TEAM_COUNCIL_MAX)
  models = _select_team_models(app, names, cap)
  job["names"] = [m["name"] for m in models]

  base = app.mkbase(history, task, code, attachments, user_name)
  roles = [
      "Архитектура, логика и структура решения",
      "Практическая реализация, интерфейс и код",
      "Баланс, риски, крайние случаи и проверка на ошибки",
      "Удобство использования, детали и итоговая цельность",
      "Финальная сверка полноты и качества ответа",
  ]
  answers = {}
  ev.append({
      "who": "Комната",
      "text": f"Командный совет ({len(models)} моделей): распределение ролей и работа",
  })

  def ask_member(idx_m):
    idx, m = idx_m
    role = roles[idx % len(roles)]
    sys_m = (
        f"Ты участник сплочённой команды специалистов. Твой фокус: {role}. "
        f"Отвечай на {lang_name} языке, по делу, без воды и без упоминания совета или моделей. "
        f"Не используй LaTeX-команды (\\(, \\), \\[, \\], \\frac, скобки вида {{...}})."
    )
    return (
        m,
        role,
        app.safe(
            m,
            sys_m,
            base,
            code,
            job,
            max_tokens=1100,
            allow_fallback=True,
            user_name=user_name,
        ),
    )

  with ThreadPoolExecutor(min(cap, len(models) or 1)) as ex:
    res = list(ex.map(ask_member, enumerate(models)))

  if app.is_cancelled(job):
    job["final"] = "Запрос отменён."
    return

  for m, role, (t, via) in res:
    label = f"{m['name']} → {via}" if via else m["name"]
    ev.append({"who": label, "text": f"[{role}]\n{t}", "via": via})
    if not t.startswith("[ошибка") and not t.startswith("Сейчас лимиты"):
      answers[f"{label} ({role})"] = t

  if app.is_cancelled(job):
    job["final"] = "Запрос отменён."
    return

  all_live = [
      m
      for m in app.load()
      if app.has_key(m) and m.get("kind", "text") == "text" and not app.is_dead(m)
  ]
  ed = next(
      (m for m in all_live if m["name"] == editor), None
  ) or app.pick_live(all_live, app.EDITOR_PREF)

  if not answers:
    job["final"] = (
        "Сейчас лимиты моделей временно исчерпаны. Подожди 1–2 минуты и повтори"
        " вопрос."
    )
  elif len(answers) == 1 or not ed:
    job["final"] = next(iter(answers.values()))
  else:
    ev.append({
        "who": "Комната",
        "text": "Редактор (%s) объединяет работу команды в единый итог" % ed["name"],
    })
    board = "\n\n".join(
        "### %s\n%s" % (k, v[:2400]) for k, v in answers.items()
    )
    job["final"] = app.safe(
        ed,
        f"Ты главный редактор. Объедини наработки команды в один цельный, точный и завершённый ответ на {lang_name} языке, "
        f"без противоречий, дублей и упоминания совета, ролей или моделей. Если в задаче нужен файл — оформи его в блоке ```file:имя.расширение``` целиком. "
        f"Не используй LaTeX-команды (\\(, \\), \\[, \\], \\frac, скобки вида {{...}}).",
        base + "\n\nНаработки команды:\n" + board,
        code,
        job,
        max_tokens=2400,
        allow_fallback=True,
        user_name=user_name,
    )[0]


# ---------- подключение ----------
def apply(app, admin=None):
  app.COUNCIL_MAX = max(2, TEAM_COUNCIL_MAX)
  app.classify_local = classify_local
  app.has_profanity = has_profanity

  orig_dead_left = app.dead_left

  def dead_left(m):
    with MANUAL_PAUSED_LOCK:
      if m["name"] in MANUAL_PAUSED:
        return 86400
    return orig_dead_left(m)

  app.dead_left = dead_left
  app.is_dead = lambda m: app.dead_left(m) > 0

  orig_with_now = app.with_now

  def with_now(system, lang="ru", user_name=""):
    extra = STYLE + "\n" + FILE_RULE
    if getattr(app, "_team_mode", False):
      extra += "\n" + TEAM_RULE
    return orig_with_now(system, lang, user_name) + "\n" + extra

  app.with_now = with_now

  orig_now_context = app.now_context
  app.now_context = lambda lang="ru", user_name="": orig_now_context(
      lang, user_name
  ).replace("Обращайся к нему по имени естественно.", "Используй имя редко.")

  orig_pick = app.pick_live

  def pick_live(models, prefs):
    prof = getattr(app, "_current_profile", "fast")
    if prof == "code":
      code_pref = [
          "Gemini 3.5 Flash-Lite",
          "Qwen3 Coder · OpenRouter",
          "DeepSeek V3 · OpenRouter",
          "GPT-OSS 120B · Groq",
      ] + list(prefs)
      return orig_pick(models, code_pref)
    return orig_pick(models, prefs)

  app.pick_live = pick_live

  orig_safe = app.safe

  def safe(m, *a, **kw):
    if app.is_dead(m) and kw.get("allow_fallback", True):
      alt = app.fallbacks(m)
      if alt:
        m = alt[0]
    out, via = orig_safe(m, *a, **kw)
    if via and hasattr(app, "record_stat"):
      app.record_stat(m["name"], True, f"заменена на {via}", switched=False)
    return out, via

  app.safe = safe

  orig_gen = app.gen_image

  def gen_image(m, prompt):
    u = orig_gen(m, prompt)
    if m.get("provider") == "pollinations" and "seed=" not in u:
      u += "&seed=%d" % random.randint(1, 10**9)
    return u

  app.gen_image = gen_image

  orig_run = app.run

  def run(
      job,
      task,
      history,
      names,
      editor,
      rounds,
      mode="auto",
      fast=None,
      lang="ru",
      attachments=None,
      user_name="",
  ):
    job.setdefault("ts", time.time())
    atts = attachments or []
    app._current_profile = classify_profile(task, bool(atts))
    team = is_team_task(task, bool(atts))
    app._team_mode = team
    code, uname = app.norm_lang(lang), (user_name or "").strip()[:40]

    if MEMORIZE_RE.search(task or ""):
      try:
        app.record_stat("Offline-Deck", True, "подготовка")
        if app.has_profanity(task) or app.has_profanity(uname):
          job["final"] = (
              "Сообщение или имя содержат недопустимую лексику. Пожалуйста,"
              " переформулируйте без мата."
          )
        else:
          job["final"] = _memorize_answer(
              app, admin, job, task, history, atts, code, uname
          )
      except Exception as e:
        job["final"] = "Ошибка: %s" % str(e)[:200]
      finally:
        app._team_mode = False
        job["done"] = True
      return

    if any(a.get("kind") == "image" for a in atts):
      try:
        if app.has_profanity(task) or app.has_profanity(uname):
          job["final"] = (
              "Сообщение или имя содержат недопустимую лексику. Пожалуйста,"
              " переформулируйте без мата."
          )
        else:
          job["final"] = _vision_answer(
              app, admin, job, task, history, atts, code, uname
          )
      except Exception as e:
        job["final"] = "Ошибка: %s" % str(e)[:200]
      finally:
        app._team_mode = False
        job["done"] = True
      return

    eff_mode = (
        "council"
        if (team and mode in ("auto", "fast", None, ""))
        else (mode or "auto")
    )
    if eff_mode == "auto":
      eff_mode = classify_local(task, bool(atts))
    eff_rounds = (
        max(rounds or 1, 2) if (team and eff_mode == "council") else rounds
    )
    eff_names = list(names or [])
    if not eff_names and team:
      picked = _select_team_models(app, [], max(2, TEAM_COUNCIL_MAX))
      eff_names = [m["name"] for m in picked]

    try:
      if eff_mode == "council" and team:
        if app.has_profanity(task) or app.has_profanity(uname):
          job["final"] = (
              "Сообщение или имя содержат недопустимую лексику. Пожалуйста,"
              " переформулируйте без мата."
          )
          return
        _team_council(
            app,
            job,
            task,
            history,
            eff_names,
            editor,
            eff_rounds,
            code,
            atts,
            user_name=uname,
        )
        return
      return orig_run(
          job,
          task,
          history,
          eff_names,
          editor,
          eff_rounds,
          eff_mode,
          fast,
          lang,
          attachments,
          user_name,
      )
    finally:
      app._team_mode = False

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
    parsed_path = urllib.parse.urlparse(self.path).path
    if parsed_path == "/api/admin/test-models":
      if not self.authed():
        return self.send({"error": "auth"}, 401)
      if not TEST["running"]:
        threading.Thread(target=_test_all, args=(app, ""), daemon=True).start()
      return self.send({"ok": True, "msg": "Проверка моделей запущена"})
    if parsed_path == "/api/admin/set-pause":
      if not self.authed():
        return self.send({"error": "auth"}, 401)
      try:
        n = int(self.headers.get("Content-Length") or 0)
        d = json.loads(self.rfile.read(n))
      except Exception:
        return self.send({"ok": False, "error": "Некорректный JSON"}, 400)
      name = str(d.get("name") or "")
      pause = bool(d.get("pause"))
      if name:
        with MANUAL_PAUSED_LOCK:
          if pause:
            MANUAL_PAUSED.add(name)
          else:
            MANUAL_PAUSED.discard(name)
            app.DEAD.pop(name, None)
      return self.send({"ok": True, **app.build_admin_snapshot()})
    if parsed_path != "/api/ask":
      return orig_post(self)
    try:
      n = int(self.headers.get("Content-Length") or 0)
    except ValueError:
      n = 0
    if n <= 0 or n > MAX_BODY:
      return self.send({"error": "Слишком большой запрос"}, 413)
    raw = self.rfile.read(n)
    try:
      d = json.loads(raw)
      assert isinstance(d, dict)
    except Exception:
      return self.send({"error": "Некорректный JSON"}, 400)
    if not self.authed():
      self.rfile = BytesIO(raw)
      return orig_post(self)
    d["task"] = str(d.get("task", ""))[:MAX_TASK]
    d["user_name"] = re.sub(
        r"[\x00-\x1f]+", " ", str(d.get("user_name", ""))
    )[:40]
    d["models"] = [str(x)[:80] for x in (d.get("models") or [])[:10]]
    d["history"] = [
        {"role": str(h.get("role", ""))[:12], "text": str(h.get("text", ""))[:1500]}
        for h in (d.get("history") or [])[-6:]
        if isinstance(h, dict)
    ]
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
      atts.append({
          "name": str(a.get("name", ""))[:120],
          "kind": "image" if is_img else "file",
          "size": size,
          "text": str(a.get("text", ""))[:2000],
          "data": data if len(data) <= 600000 else "",
          "mime": str(a.get("mime", ""))[:30],
      })
    d["attachments"] = atts
    ip_str = (
        admin.ip_of(self)
        if (admin and hasattr(admin, "ip_of"))
        else (self.client_address[0] if self.client_address else "0.0.0.0")
    )
    ok, msg = quota_take(ip_str)
    if not ok:
      jid = app.register_job({
          "events": [],
          "done": True,
          "cancel": False,
          "final": msg,
          "ts": time.time(),
      })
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

  orig_snap = app.build_admin_snapshot

  def build_admin_snapshot():
    s = orig_snap()
    s["today_asks"] = used_today()
    s["testing"] = TEST["running"]
    s["test_done"] = TEST["done"]
    s["test_total"] = TEST["total"]
    return s

  app.build_admin_snapshot = build_admin_snapshot

  app.ADMIN_PAGE = patch_admin_page(app.ADMIN_PAGE)
  app.PAGE = patch_page(app.PAGE)
