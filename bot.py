# -*- coding: utf-8 -*-
"""
ربات لیبرو — نسخهٔ منبع‌زنده
- شعر: گنجور (کامل، بدون دخل و تصرف)
- مقاله علمی: PubMed (با DOI)
- جستار: Aeon / Psyche (RSS)
- کیس شرکت‌ها: HBR / MIT Sloan (RSS)
- کتاب: Open Library (فقط عنوان و نویسنده، تأییدشده)
- ترجمه: Claude API (فقط ترجمه؛ اگر وفادار نبود، پست نمی‌رود)
قانون: تکراری، ناقص یا بدون منبع = ارسال نمی‌شود.
"""
import os
import re
import sys
import io
import json
import time
import html
import random
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from difflib import SequenceMatcher

import requests

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
CHANNEL_ID = os.environ.get("TELEGRAM_CHANNEL_ID")
ANTHROPIC_KEY = os.environ.get("ANTHROPIC_API_KEY")
NCBI_KEY = os.environ.get("NCBI_API_KEY")
MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")
DRY_RUN = os.environ.get("DRY_RUN") == "1"

LOG_FILE = "sent_log.json"
CHANNEL_HANDLE = "@sanchobook"
WEIGHTS = {"quote": 40, "essay": 35, "case": 25}
MAX_TRIES = 8  # حداکثر تعداد ترجمه برای هر باکس
UA = {"User-Agent": "LiberoBot/1.0 (+https://t.me/sanchobook)"}

SEP = "┈┈┈┈┈┈┈┈┈┈"
FOOTER = f"📚 لیبرو درمانی\n🤍 برای کسی که امشب به این نیاز دارد بفرست\n{CHANNEL_HANDLE}"

esc = html.escape


# ============================================================
# ابزارهای عمومی
# ============================================================
def get(url, **kw):
    try:
        r = requests.get(url, headers=UA, timeout=20, **kw)
        r.raise_for_status()
        return r
    except requests.RequestException as ex:
        print(f"[warn] {url}: {ex}")
        return None


def load_log():
    try:
        with open(LOG_FILE, encoding="utf-8") as f:
            data = json.load(f)
            # اگر داده‌ها لیست نبود، لیست خالی برگردان تا کد کرش نکند
            return data if isinstance(data, list) else []
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def save_log(log):
    with open(LOG_FILE, "w", encoding="utf-8") as f:
        json.dump(log, f, ensure_ascii=False, indent=1)  # لاگ کامل و دائمی


def norm(s):
    return re.sub(r"\W+", " ", s.lower()).strip()


def is_dup(log, item_id, src_text):
    t = norm(src_text)
    for e in log:
        # بررسی اینکه e حتما یک دیکشنری است تا خطای AttributeError رخ ندهد
        if not isinstance(e, dict):
            continue
        if e.get("id") == item_id:
            return True
        if SequenceMatcher(None, t, norm(e.get("src_title", ""))).ratio() > 0.9:
            return True
    return False


# ============================================================
# ترجمه و بررسی وفاداری
# ============================================================
SYSTEM = """You translate and condense source text into Persian for a Telegram channel about books and wellbeing.
Strict rules:
- Use ONLY information present in the source text. Never add facts, numbers, names, causes, advice or context of your own.
- Keep every limitation or caveat the source states (e.g. observational, small sample).
- Do not exaggerate. Do not give medical advice.
- Write in Persian (Farsi): warm, simple, short sentences. Keep journal and publication names in Latin letters.
- Reply with JSON only, no other text: {"title": str, "paragraphs": [str, str], "question": str}
- "paragraphs": 1 or 2 paragraphs, each at most 3 short sentences.
- "question": one short reflective question for the reader that states no facts.
- If the source is too thin to summarize faithfully, reply {"skip": true}."""

DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def numbers(s):
    s = s.translate(DIGITS).replace("٫", ".").replace("٬", "").replace(",", "")
    return set(re.findall(r"\d+(?:\.\d+)?", s))


def ask_claude(user_text):
    if not ANTHROPIC_KEY:
        print("[warn] ANTHROPIC_API_KEY not set")
        return None
    try:
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": ANTHROPIC_KEY,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": MODEL,
                "max_tokens": 1200,
                "system": SYSTEM,
                "messages": [{"role": "user", "content": "Source text:\n" + user_text}],
            },
            timeout=60,
        )
        r.raise_for_status()
        text = "".join(b.get("text", "") for b in r.json()["content"]).strip()
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
        return json.loads(text)
    except (requests.RequestException, KeyError, ValueError) as ex:
        print(f"[warn] claude: {ex}")
        return None


def faithful(out, source):
    """اگر ترجمه ساختار درست نداشت یا عددی داشت که در منبع نبود، رد می‌شود."""
    if not isinstance(out, dict) or out.get("skip"):
        return False
    title, paras, q = out.get("title"), out.get("paragraphs"), out.get("question")
    if not (isinstance(title, str) and isinstance(q, str) and title.strip() and q.strip()):
        return False
    if not (isinstance(paras, list) and 1 <= len(paras) <= 2):
        return False
    if not all(isinstance(p, str) and p.strip() for p in paras):
        return False
    text = " ".join([title, q] + paras)
    if not re.search(r"[\u0600-\u06FF]", text) or len(text) > 1500:
        return False
    if not numbers(text) <= numbers(source):
        print("[reject] number not in source")
        return False
    return True


# ============================================================
# کتاب — Open Library (فقط عنوان/نویسنده/لینک تأییدشده)
# ============================================================
def find_book(subjects, log):
    used = {e.get("book") for e in log if isinstance(e, dict) and e.get("book")}
    subs = list(subjects)
    random.shuffle(subs)
    for sub in subs:
        r = get(
            "https://openlibrary.org/search.json",
            params={
                "q": f'subject:"{sub}" language:eng',
                "sort": "rating",
                "limit": 30,
                "fields": "key,title,author_name,ratings_count",
            },
        )
        if not r:
            continue
        try:
            docs = r.json().get("docs", [])
        except ValueError:
            continue
        docs = [
            d for d in docs
            if d.get("title") and d.get("author_name") and d.get("key")
            and (d.get("ratings_count") or 0) >= 30 and d["key"] not in used
        ]
        if docs:
            d = random.choice(docs[:15])
            return {
                "key": d["key"],
                "title": d["title"],
                "author": d["author_name"][0],
                "url": "https://openlibrary.org" + d["key"],
            }
    return None


def book_block(b):
    return (
        "📖 <b>نسخهٔ لیبرو</b>\n"
        "اگر دوست داری این موضوع را عمیق‌تر دنبال کنی، این کتاب را ببین:\n"
        f"«{esc(b['title'])}» — {esc(b['author'])}\n{esc(b['url'])}"
    )


# ============================================================
# باکس ۱ — «یک جمله، یک نفس» (شعر کامل از گنجور)
# ============================================================
FONT_URL = "https://raw.githubusercontent.com/rastikerdar/vazirmatn/master/fonts/ttf/Vazirmatn-Regular.ttf"
FONT_PATH = "fonts/Vazirmatn-Regular.ttf"


def ensure_font():
    if os.path.exists(FONT_PATH):
        return FONT_PATH
    r = get(FONT_URL)
    if r and len(r.content) > 50_000:
        os.makedirs("fonts", exist_ok=True)
        with open(FONT_PATH, "wb") as f:
            f.write(r.content)
        return FONT_PATH
    return None


def render_card(couplets, poet, work):
    """کارت تصویری: کرم / سرمه‌ای / طلایی. اگر چیزی کم بود None برمی‌گرداند (پست بدون عکس می‌رود)."""
    try:
        from PIL import Image, ImageDraw, ImageFont
        import arabic_reshaper
        from bidi.algorithm import get_display
    except ImportError:
        return None
    font_path = ensure_font()
    if not font_path:
        return None
    try:
        W, H = 1080, 1350
        CREAM, NAVY, GOLD, GRAY = "#F6EFE2", "#1F2A44", "#B8923A", "#6B6F7B"
        img = Image.new("RGB", (W, H), CREAM)
        d = ImageDraw.Draw(img)

        def shape(t):
            return get_display(arabic_reshaper.reshape(t))

        lines = []
        for c in couplets:
            lines.extend(c)
            lines.append(None)
        lines.pop()

        size = 64
        while True:
            f = ImageFont.truetype(font_path, size)
            lh, gap = int(size * 1.8), int(size * 0.8)
            total = sum(lh if l else gap for l in lines)
            widest = max(d.textlength(shape(l), font=f) for l in lines if l)
            if (total <= 700 and widest <= W - 200) or size <= 28:
                break
            size -= 2

        d.text((W / 2, 110), shape("لیبرو"), font=ImageFont.truetype(font_path, 54), fill=GOLD, anchor="ma")
        d.line([(440, 215), (640, 215)], fill=GOLD, width=3)

        y = 300 + max(0, (700 - total) // 2)
        for l in lines:
            if l:
                d.text((W / 2, y), shape(l), font=f, fill=NAVY, anchor="ma")
                y += lh
            else:
                y += gap

        d.line([(440, 1040), (640, 1040)], fill=GOLD, width=3)
        d.text((W / 2, 1075), shape(poet), font=ImageFont.truetype(font_path, 46), fill=NAVY, anchor="ma")
        if work:
            d.text((W / 2, 1145), shape(work[:60]), font=ImageFont.truetype(font_path, 30), fill=GRAY, anchor="ma")
        d.text((W / 2, 1260), CHANNEL_HANDLE, font=ImageFont.truetype(font_path, 36), fill=GOLD, anchor="ma")

        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue()
    except Exception as ex:
        print(f"[warn] card: {ex}")
        return None


def build_quote(log):
    for _ in range(40):
        time.sleep(0.3)
        r = get("https://api.ganjoor.net/api/ganjoor/poem/random")
        if not r:
            continue
        try:
            p = r.json()
        except ValueError:
            continue
        verses = [v.get("text", "").strip() for v in p.get("verses", []) if v.get("text")]
        # فقط شعر کوتاه و کامل: تعداد مصرع‌ها زوج و حداکثر ۱۰
        if not (2 <= len(verses) <= 10) or len(verses) % 2:
            continue
        pid, full, url = p.get("id"), p.get("fullTitle", ""), p.get("fullUrl", "")
        if not (pid and full and url):
            continue
        text = "\n".join(verses)
        if is_dup(log, f"poem:{pid}", text):
            continue
        link = url if url.startswith("http") else "https://ganjoor.net" + url
        parts = [x.strip() for x in full.split("»")]
        poet, work = parts[0], " » ".join(parts[1:])
        couplets = [verses[i:i + 2] for i in range(0, len(verses), 2)]
        body = "\n\n".join("\n".join(esc(l) for l in c) for c in couplets)
        who = f"— <b>{esc(poet)}</b>" + (f"\n<i>{esc(work)}</i>" if work else "")
        msg = "\n\n".join([
            "💬 <b>یک جمله، یک نفس</b>", SEP,
            f"<blockquote>{body}</blockquote>", SEP,
            who, f"🔗 {esc(link)}", FOOTER, "#یک_جمله_یک_نفس",
        ])
        return {
            "id": f"poem:{pid}", "src_title": text, "message": msg,
            "image": render_card(couplets, poet, work), "book": None,
            "label": f"شعر — {poet}",
        }
    return None


# ============================================================
# باکس ۲ — «لیبرو امروز» (PubMed + Aeon/Psyche)
# ============================================================
TOPICS = [
    {"tag": "ذهن_و_بدن",
     "pm": '(walking OR "physical activity" OR exercise) AND (cognition OR brain OR mood)',
     "kw": [r"walk", r"exercise", r"physical activity", r"movement"], "books": ["exercise", "neuroscience"]},
    {"tag": "ذهن_آگاهی",
     "pm": '(mindfulness OR meditation) AND (brain OR stress OR wellbeing)',
     "kw": [r"mindful", r"meditat", r"attention"], "books": ["mindfulness", "meditation"]},
    {"tag": "کتاب_و_ذهن",
     "pm": '(reading OR bibliotherapy) AND (wellbeing OR "mental health" OR cognition)',
     "kw": [r"\breading\b", r"\bbooks?\b", r"literature", r"novel", r"librar"], "books": ["reading", "books and reading"]},
    {"tag": "خواب",
     "pm": 'sleep AND (cognition OR mood OR memory)',
     "kw": [r"sleep"], "books": ["sleep"]},
    {"tag": "هوش_مصنوعی",
     "pm": '("artificial intelligence" OR "large language model") AND (reading OR creativity OR learning OR cognition)',
     "kw": [r"\bai\b", r"artificial intelligence", r"chatgpt", r"machine"], "books": ["artificial intelligence"]},
    {"tag": "حال_خوب",
     "pm": '(resilience OR gratitude OR "positive psychology") AND wellbeing',
     "kw": [r"resilien", r"gratitude", r"happiness", r"wellbeing", r"meaning"], "books": ["happiness", "resilience"]},
]

NCBI = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"


def pubmed_search(topic):
    term = (f'({topic["pm"]}) AND hasabstract AND english[lang] AND '
            '(Meta-Analysis[pt] OR "Randomized Controlled Trial"[pt] OR "Systematic Review"[pt])')
    params = {"db": "pubmed", "term": term, "retmode": "json", "retmax": 25,
              "datetype": "pdat", "reldate": 120, "sort": "pub_date"}
    if NCBI_KEY:
        params["api_key"] = NCBI_KEY
    r = get(NCBI + "esearch.fcgi", params=params)
    if not r:
        return []
    try:
        ids = r.json()["esearchresult"]["idlist"]
    except (ValueError, KeyError):
        return []
    if not ids:
        return []
    time.sleep(0.4)
    params = {"db": "pubmed", "id": ",".join(ids), "retmode": "xml"}
    if NCBI_KEY:
        params["api_key"] = NCBI_KEY
    r = get(NCBI + "efetch.fcgi", params=params)
    if not r:
        return []
    try:
        return parse_pubmed(r.content)
    except ET.ParseError:
        return []


def parse_pubmed(xml_bytes):
    out = []
    root = ET.fromstring(xml_bytes)
    for a in root.iter("PubmedArticle"):
        art = a.find("MedlineCitation/Article")
        if art is None:
            continue
        t = art.find("ArticleTitle")
        title = "".join(t.itertext()).strip() if t is not None else ""
        parts = []
        for x in art.findall("Abstract/AbstractText"):
            txt = "".join(x.itertext()).strip()
            lab = x.get("Label")
            parts.append(f"{lab}: {txt}" if lab else txt)
        journal = art.findtext("Journal/Title") or ""
        year = art.findtext("Journal/JournalIssue/PubDate/Year") or ""
        if not year:
            m = re.search(r"\d{4}", art.findtext("Journal/JournalIssue/PubDate/MedlineDate") or "")
            year = m.group(0) if m else ""
        doi = ""
        for i in a.findall("PubmedData/ArticleIdList/ArticleId"):
            if i.get("IdType") == "doi" and i.text:
                doi = i.text.strip()
        out.append({"title": title, "abstract": " ".join(parts), "journal": journal, "year": year, "doi": doi})
    return out


def essay_message(header, tr, tag, source_line, link, book):
    blocks = [header, f"<b>{esc(tr['title'])}</b>", SEP, "\n\n".join(esc(p) for p in tr["paragraphs"]), SEP]
    if book:
        blocks.append(book_block(book))
    blocks += [
        f"💡 <b>سؤال:</b> {esc(tr['question'])}",
        f"🔗 <b>منبع:</b> {source_line}\n{esc(link)}",
        FOOTER,
        f"#لیبرو_امروز #{tag}",
    ]
    return "\n\n".join(blocks)


def build_pubmed_essay(log):
    topics = TOPICS[:]
    random.shuffle(topics)
    tried = 0
    for topic in topics:
        arts = pubmed_search(topic)
        random.shuffle(arts)
        for a in arts:
            if tried >= MAX_TRIES:
                return None
            if not (a["doi"] and a["journal"] and a["title"] and 400 <= len(a["abstract"]) <= 3500):
                continue
            if is_dup(log, "doi:" + a["doi"].lower(), a["title"]):
                continue
            tried += 1
            source = f"{a['title']}\n{a['journal']} {a['year']}\n{a['abstract']}"
            tr = ask_claude(source)
            if not faithful(tr, source):
                continue
            book = find_book(topic["books"], log)
            src_line = f"{esc(a['journal'])}، {esc(a['year'])}"
            return {
                "id": "doi:" + a["doi"].lower(), "src_title": a["title"],
                "message": essay_message("🧠 <b>لیبرو امروز</b>", tr, topic["tag"], src_line, "https://doi.org/" + a["doi"], book),
                "image": None, "book": book["key"] if book else None,
                "label": f"مقاله — {a['title'][:50]}",
            }
    return None


def clean_html(s):
    s = html.unescape(s)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def parse_feed(xml_bytes):
    items = []
    root = ET.fromstring(xml_bytes)
    for it in root.iter():
        if it.tag.split("}")[-1] not in ("item", "entry"):
            continue
        d = {}
        for c in it:
            t = c.tag.split("}")[-1]
            if t == "title" and "title" not in d:
                d["title"] = clean_html("".join(c.itertext()))
            elif t == "link" and "link" not in d:
                d["link"] = (c.get("href") or c.text or "").strip()
            elif t in ("description", "summary") and "summary" not in d:
                d["summary"] = clean_html("".join(c.itertext()))
        if d.get("title") and d.get("link") and d.get("summary"):
            items.append(d)
    return items


ESSAY_FEEDS = [("Aeon", "https://aeon.co/feed.rss"), ("Psyche", "https://psyche.co/feed")]
CASE_FEEDS = [("Harvard Business Review", "https://feeds.hbr.org/harvardbusiness"),
              ("MIT Sloan Management Review", "https://sloanreview.mit.edu/feed/")]


def build_from_feeds(log, feeds, header, min_summary, pick):
    items = []
    for name, url in feeds:
        r = get(url)
        if not r:
            continue
        try:
            items += [dict(i, site=name) for i in parse_feed(r.content)]
        except ET.ParseError:
            continue
    random.shuffle(items)
    tried = 0
    for it in items:
        if tried >= MAX_TRIES:
            break
        if len(it["summary"]) < min_summary:
            continue
        if is_dup(log, "url:" + it["link"], it["title"]):
            continue
        tried += 1
        source = f"{it['title']}\n{it['site']}\n{it['summary']}"
        tr = ask_claude(source)
        if not faithful(tr, source):
            continue
        tag, subjects = pick(source)
        book = find_book(subjects, log) if subjects else None
        return {
            "id": "url:" + it["link"], "src_title": it["title"],
            "message": essay_message(header, tr, tag, esc(it["site"]), it["link"], book),
            "image": None, "book": book["key"] if book else None,
            "label": f"{it['site']} — {it['title'][:50]}",
        }
    return None


def pick_essay_topic(text):
    low = text.lower()
    for t in TOPICS:
        if any(re.search(k, low) for k in t["kw"]):
            return t["tag"], t["books"]
    return "جستار", None  # موضوع مشخص نبود: کتابی پیشنهاد نمی‌شود


def pick_case_topic(_text):
    return "کیس_شرکت", ["leadership", "organizational behavior"]


def build_essay(log):
    sources = [
        lambda: build_pubmed_essay(log),
        lambda: build_from_feeds(log, ESSAY_FEEDS, "🧠 <b>لیبرو امروز</b>", 250, pick_essay_topic),
    ]
    random.shuffle(sources)
    for s in sources:
        post = s()
        if post:
            return post
    return None


# ============================================================
# باکس ۳ — کیس شرکت‌ها
# ============================================================
def build_case(log):
    return build_from_feeds(log, CASE_FEEDS, "🏢 <b>لیبرو امروز | کیس شرکت‌ها</b>", 200, pick_case_topic)


BUILDERS = {"quote": build_quote, "essay": build_essay, "case": build_case}


# ============================================================
# ارسال
# ============================================================
def send(post):
    api = f"https://api.telegram.org/bot{BOT_TOKEN}"
    for attempt in range(3):
        try:
            if post.get("image") and len(post["message"]) <= 1024:
                r = requests.post(
                    api + "/sendPhoto",
                    data={"chat_id": CHANNEL_ID, "caption": post["message"], "parse_mode": "HTML"},
                    files={"photo": ("card.png", post["image"], "image/png")},
                    timeout=40,
                )
            else:
                r = requests.post(
                    api + "/sendMessage",
                    data={"chat_id": CHANNEL_ID, "text": post["message"], "parse_mode": "HTML",
                          "disable_web_page_preview": "true"},
                    timeout=20,
                )
            if r.status_code == 200:
                return r.json()["result"]["message_id"]
            print(f"[telegram] {r.status_code}: {r.text[:200]}")
        except requests.RequestException as ex:
            print(f"[network] {ex}")
        time.sleep(3 * (attempt + 1))
    return None


def main():
    if not DRY_RUN and not (BOT_TOKEN and CHANNEL_ID):
        sys.exit("TELEGRAM_BOT_TOKEN / TELEGRAM_CHANNEL_ID not set")
    log = load_log()

    pool, order = list(WEIGHTS), []
    while pool:
        k = random.choices(pool, weights=[WEIGHTS[x] for x in pool])[0]
        order.append(k)
        pool.remove(k)

    for kind in order:
        post = BUILDERS[kind](log)
        if not post:
            print(f"[skip] no new verified item for '{kind}'")
            continue
        if DRY_RUN:
            print(post["message"])
            print("[image]", "yes" if post.get("image") else "no")
            return
        mid = send(post)
        if mid is None:
            sys.exit(1)
        log.append({
            "id": post["id"], "kind": kind, "src_title": post["src_title"],
            "book": post.get("book"), "message_id": mid,
            "date": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        })
        save_log(log)
        print(f"sent: {post['label']}")
        return
    print("no new verified content today; nothing sent")


if __name__ == "__main__":
    main()
