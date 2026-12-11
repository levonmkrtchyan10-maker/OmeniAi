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
        cleaned = re.sub(r"<(script|style|noscript|svg|header|footer|nav|aside)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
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