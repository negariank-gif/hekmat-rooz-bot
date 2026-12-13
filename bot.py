# -*- coding: utf-8 -*-
"""
ربات لیبرو — نسخهٔ ۳
۴۰٪ لیبرو شعر      : گنجور — حداقل ۴ بیت پشت‌سرهم + معنی کوتاه (شاعران کلاسیک؛ کمی شعر نو)
۳۰٪ یک جمله، یک نفس : جملهٔ کوتاه از کتاب‌ها (Wikiquote) + نسخهٔ صوتی (فقط اگر تأییدشده باشد)
۳۰٪ لیبرو امروز     : مقالهٔ علمی مثبت (PubMed) و جستار (Aeon / Psyche)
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
import hashlib
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from difflib import SequenceMatcher

import requests

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
CHANNEL_ID = os.environ.get("TELEGRAM_CHANNEL_ID")
ANTHROPIC_KEY = os.environ.get("ANTHROPIC_API_KEY")
GEMINI_KEY = os.environ.get("GEMINI_API_KEY")
NCBI_KEY = os.environ.get("NCBI_API_KEY")
MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
DRY_RUN = os.environ.get("DRY_RUN") == "1"

LOG_FILE = "sent_log.json"
CHANNEL_HANDLE = "@sanchobook"
BRAND_LINE = "لیبرو | کتاب و حال خوب"
WEIGHTS = {"poem": 40, "quote": 30, "science": 30}
MAX_TRIES = 8
UA = {"User-Agent": "LiberoBot/3.0 (+https://t.me/sanchobook)"}

# آیدی در خط جدا، تا تلگرام جای @ را در متن فارسی جابه‌جا نکند
FOOTER = f"🤍 اگه خوشت اومد، برای دوستات بفرست\n{BRAND_LINE}\n{CHANNEL_HANDLE}"

# اگر عکس‌ها مشکل داشتند، True را به False تغییر بده؛ پست‌ها بدون عکس می‌روند.
CARDS_ENABLED = True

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
            raw = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []
    log = []
    for e in raw:
        if isinstance(e, dict):
            log.append(e)
        elif isinstance(e, str):  # فرمت قدیمی لاگ: فقط رشته
            log.append({"id": e, "src_title": e})
    return log


def save_log(log):
    with open(LOG_FILE, "w", encoding="utf-8") as f:
        json.dump(log, f, ensure_ascii=False, indent=1)  # لاگ کامل و دائمی


def norm(s):
    return re.sub(r"\W+", " ", s.lower()).strip()


def is_dup(log, item_id, src_text):
    t = norm(src_text)
    for e in log:
        if e.get("id") == item_id:
            return True
        if SequenceMatcher(None, t, norm(e.get("src_title", ""))).ratio() > 0.9:
            return True
    return False


def link(url, text="لینک منبع"):
    return f'<a href="{esc(url)}">{text}</a>'


def fix_url(u):
    """آدرس‌های فارسی را درصدی می‌کند (اگر از قبل درصدی بود، دست نمی‌زند)."""
    return urllib.parse.quote(u, safe=":/%?=&#")


def is_fa(s):
    return bool(re.search(r"[\u0600-\u06FF]", s))


def blocks_join(blocks):
    return "\n\n".join(b for b in blocks if b)


# ============================================================
# مدل زبانی (Claude یا Gemini) + بررسی وفاداری
# ============================================================
SYSTEM_TR = """You translate and condense source text into Persian for a Telegram channel about books, learning and living well.
Strict rules:
- Use ONLY information present in the source text. Never add facts, numbers, names, causes, advice or context of your own.
- Keep every limitation or caveat the source states (e.g. observational, small sample).
- Do not exaggerate. Do not give medical advice. Never turn a negative or neutral finding into a positive one.
- If the source is mainly about a disease, patients, a clinical treatment or a medical condition, reply {"skip": true}.
- Write in Persian (Farsi): warm, simple, short sentences. Keep journal and publication names in Latin letters.
- Reply with JSON only, no other text: {"title": str, "paragraphs": [str, str], "question": str}
- "title": a short emotional or curiosity-driven hook (a contrast, a surprising fact, a human-feeling line), at most 12 words, built ONLY from facts stated in the source. Inviting words such as "how", "secret", "better" are allowed only when the source's findings truly justify them. Never exaggerate, never promise results.
- Focus on ONE idea only.
- "paragraphs": 1 or 2 paragraphs, each at most 3 short sentences.
- "question": one short reflective question for the reader that states no facts.
- If the source is too thin to summarize faithfully, reply {"skip": true}."""

SYSTEM_QUOTE = """Translate the given English quotation into natural, faithful Persian (Farsi).
Rules: translate only; add nothing, remove nothing, no explanation, do not add quotation marks.
Reply with JSON only: {"persian": str}. If the quote cannot be translated faithfully on its own, reply {"skip": true}."""

SYSTEM_POEM = """You are given several consecutive lines of classical or modern Persian poetry.
1) Decide whether these lines form one self-contained thought that a reader can understand without the rest of the poem. Set "complete" to true or false.
2) Write the plain meaning of these lines in Persian, in 1 or 2 short sentences: say only what the lines themselves say; no facts about the poet, no historical context, no moral of your own, do not quote the lines.
If the meaning is unclear to you, do not guess: reply {"complete": false, "meaning": ""}.
Reply with JSON only: {"complete": bool, "meaning": str}"""

DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def numbers(s):
    s = s.translate(DIGITS).replace("٫", ".").replace("٬", "").replace(",", "")
    return set(re.findall(r"\d+(?:\.\d+)?", s))


def llm_json(system, user):
    try:
        if ANTHROPIC_KEY:
            r = requests.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": ANTHROPIC_KEY, "anthropic-version": "2023-06-01",
                         "content-type": "application/json"},
                json={"model": MODEL, "max_tokens": 1200, "system": system,
                      "messages": [{"role": "user", "content": user}]},
                timeout=60,
            )
            r.raise_for_status()
            text = "".join(b.get("text", "") for b in r.json()["content"])
        elif GEMINI_KEY:
            r = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
                headers={"x-goog-api-key": GEMINI_KEY, "content-type": "application/json"},
                json={"systemInstruction": {"parts": [{"text": system}]},
                      "contents": [{"parts": [{"text": user}]}],
                      "generationConfig": {"temperature": 0.2, "maxOutputTokens": 2048,
                                           "responseMimeType": "application/json",
                                           "thinkingConfig": {"thinkingBudget": 0}}},
                timeout=60,
            )
            r.raise_for_status()
            parts = r.json()["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts)
        else:
            print("[warn] no ANTHROPIC_API_KEY / GEMINI_API_KEY")
            return None
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
        return json.loads(text)
    except (requests.RequestException, KeyError, IndexError, ValueError) as ex:
        print(f"[warn] llm: {ex}")
        return None


def faithful(out, source):
    """ساختار درست + هیچ عددی که در منبع نبوده."""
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
    if not is_fa(text) or len(text) > 1500 or len(title) > 120:
        return False
    if not numbers(text) <= numbers(source):
        print("[reject] number not in source")
        return False
    return True


# ============================================================
# کتاب — Open Library (فقط عنوان/نویسنده/لینک تأییدشده)
# ============================================================
def find_book(subjects, log):
    used = {e.get("book") for e in log if e.get("book")}
    subs = list(subjects)
    random.shuffle(subs)
    for sub in subs:
        r = get("https://openlibrary.org/search.json",
                params={"q": f'subject:"{sub}" language:eng', "sort": "rating", "limit": 30,
                        "fields": "key,title,author_name,ratings_count"})
        if not r:
            continue
        try:
            docs = r.json().get("docs", [])
        except ValueError:
            continue
        docs = [d for d in docs
                if d.get("title") and d.get("author_name") and d.get("key")
                and (d.get("ratings_count") or 0) >= 30 and d["key"] not in used]
        if docs:
            d = random.choice(docs[:15])
            return {"key": d["key"], "title": d["title"], "author": d["author_name"][0],
                    "url": "https://openlibrary.org" + d["key"]}
    return None


def book_line(b):
    return f"📖 کتاب مرتبط: {link(b['url'], '«' + esc(b['title']) + '»')} — {esc(b['author'])}"


# ============================================================
# کارت تصویری (کرم / سرمه‌ای / طلایی)
# ============================================================
FONT_URL = "https://raw.githubusercontent.com/rastikerdar/vazirmatn/master/fonts/ttf/Vazirmatn-Regular.ttf"
FONT_PATH = "fonts/Vazirmatn-Regular.ttf"
CREAM, NAVY, GOLD, GRAY = "#F6EFE2", "#1F2A44", "#B8923A", "#6B6F7B"
CARD_W, CARD_H = 1080, 1350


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


def _text_tools(font_path):
    """
    ابزار رسم متن فارسی روی عکس.
    - اگر Pillow موتور raqm داشت: خودش حروف را می‌چسباند و راست‌به‌چپ می‌کند.
      در این حالت نباید متن از قبل reshape/bidi شود، وگرنه برعکس دیده می‌شود.
    - اگر نداشت: reshape + bidi و موتور BASIC.
    """
    from PIL import ImageFont, features
    if features.check("raqm"):
        def font(size):
            return ImageFont.truetype(font_path, size, layout_engine=ImageFont.Layout.RAQM)
        return font, (lambda t: t), {"direction": "rtl", "language": "fa"}
    import arabic_reshaper
    from bidi.algorithm import get_display

    def font(size):
        return ImageFont.truetype(font_path, size, layout_engine=ImageFont.Layout.BASIC)
    return font, (lambda t: get_display(arabic_reshaper.reshape(t))), {}


def _card_setup():
    if not CARDS_ENABLED:
        return None
    try:
        from PIL import Image, ImageDraw
        font_path = ensure_font()
        if not font_path:
            return None
        font, prep, kw = _text_tools(font_path)
        return Image, ImageDraw, font, prep, kw
    except Exception as ex:
        print(f"[warn] card setup: {ex}")
        return None


def render_card(groups, poet, work):
    """کارت شعر. groups = فهرست بیت‌ها (هر بیت: فهرست مصرع‌ها). اگر چیزی کم بود None."""
    tools = _card_setup()
    if not tools:
        return None
    Image, ImageDraw, font, prep, kw = tools
    try:
        W, H = CARD_W, CARD_H
        img = Image.new("RGB", (W, H), CREAM)
        d = ImageDraw.Draw(img)

        def tw(t, f):
            return d.textlength(prep(t), font=f, **kw)

        def put(y, t, f, fill):
            d.text((W / 2, y), prep(t), font=f, fill=fill, anchor="ma", **kw)

        lines = []
        for g in groups:
            lines.extend(g)
            lines.append(None)
        lines.pop()

        size = 62
        while True:
            f = font(size)
            lh, gap = int(size * 1.75), int(size * 0.7)
            total = sum(lh if l else gap for l in lines)
            widest = max(tw(l, f) for l in lines if l)
            if (total <= 760 and widest <= W - 180) or size <= 26:
                break
            size -= 2

        put(110, "لیبرو", font(54), GOLD)
        d.line([(440, 215), (640, 215)], fill=GOLD, width=3)
        y = 270 + max(0, (760 - total) // 2)
        for l in lines:
            if l:
                put(y, l, f, NAVY)
                y += lh
            else:
                y += gap
        d.line([(440, 1060), (640, 1060)], fill=GOLD, width=3)
        put(1090, poet, font(46), NAVY)
        if work:
            put(1155, work[:60], font(30), GRAY)
        d.text((W / 2, 1265), CHANNEL_HANDLE, font=font(36), fill=GOLD, anchor="ma")
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue()
    except Exception as ex:
        print(f"[warn] card: {ex}")
        return None


def render_quote_card(fa_text, author, book):
    """کارت جملهٔ کوتاه. اگر چیزی کم بود None."""
    tools = _card_setup()
    if not tools:
        return None
    Image, ImageDraw, font, prep, kw = tools
    try:
        W, H = CARD_W, CARD_H
        img = Image.new("RGB", (W, H), CREAM)
        d = ImageDraw.Draw(img)

        def tw(t, f):
            return d.textlength(prep(t), font=f, **kw)

        def put(y, t, f, fill):
            d.text((W / 2, y), prep(t), font=f, fill=fill, anchor="ma", **kw)

        text = f"«{fa_text}»"
        max_w = W - 220
        size = 62
        while True:
            f = font(size)
            lh = int(size * 1.75)
            lines, cur = [], ""
            for w in text.split():
                t = (cur + " " + w).strip()
                if tw(t, f) <= max_w:
                    cur = t
                else:
                    if cur:
                        lines.append(cur)
                    cur = w
            if cur:
                lines.append(cur)
            total = len(lines) * lh
            if total <= 640 or size <= 30:
                break
            size -= 2

        put(110, "لیبرو", font(54), GOLD)
        d.line([(440, 215), (640, 215)], fill=GOLD, width=3)
        y = 300 + max(0, (640 - total) // 2)
        for l in lines:
            put(y, l, f, NAVY)
            y += lh
        d.line([(440, 1040), (640, 1040)], fill=GOLD, width=3)
        put(1075, author, font(46), NAVY)
        if book:
            put(1145, "«" + book + "»", font(32), GRAY)
        d.text((W / 2, 1260), CHANNEL_HANDLE, font=font(36), fill=GOLD, anchor="ma")
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue()
    except Exception as ex:
        print(f"[warn] quote card: {ex}")
        return None


# ============================================================
# باکس ۱ — «لیبرو شعر» (گنجور) — حداقل ۴ بیت
# ============================================================
CLASSIC_POETS = ["فردوسی", "سعدی", "حافظ", "نظامی", "سنایی", "پروین", "مولوی", "عطار", "جامی",
                 "اوحدی", "ناصرخسرو", "وحشی", "صائب", "عراقی", "عینالقضات"]
MODERN_POETS = ["نیما", "سپهری", "فروغ", "شاملو"]
MODERN_SHARE = 0.10  # سهم شعر نو، کم


def nz(s):
    """حذف فاصله، نیم‌فاصله و اعراب برای مقایسهٔ نام‌ها."""
    return re.sub(r"[\u200c\s\u064b-\u065f]", "", s or "")


def poet_groups():
    r = get("https://api.ganjoor.net/api/ganjoor/poets")
    classic, modern = [], []
    if r:
        try:
            for p in r.json():
                name = (p.get("name") or "").strip()
                key = nz(name) + nz(p.get("nickname") or "")
                if not (p.get("id") and name):
                    continue
                if any(nz(n) in key for n in CLASSIC_POETS):
                    classic.append((p["id"], name))
                elif any(nz(n) in key for n in MODERN_POETS):
                    modern.append((p["id"], name))
        except (ValueError, AttributeError, TypeError):
            pass
    return classic, modern


def poet_tag(name):
    if "مولوی" in name or "مولانا" in name:
        return "مولانا"
    return re.sub(r"\s+", "_", name.strip())


def pick_window(beyts):
    """حداقل ۴ بیت، حداکثر ۶ بیت پشت‌سرهم. کمتر از ۴ بیت → None."""
    n = len(beyts)
    if n < 4:
        return None, None
    if n <= 6:
        return 0, beyts
    k = random.randint(4, 6)
    start = 0 if n <= 20 else random.randint(0, n - k)  # غزل از اول؛ منظومهٔ بلند از وسط
    return start, beyts[start:start + k]


def parse_classic(lines):
    """lines = [(pos, text)]. فقط شعر دو مصرعی (راست/چپ). خروجی: فهرست بیت‌ها یا None."""
    pos = [p for p, _ in lines]
    if any(p not in (0, 1, None) for p in pos):
        return None
    if len(lines) % 2:
        return None
    if all(p is not None for p in pos):
        if any(pos[i] != i % 2 for i in range(len(pos))):
            return None
    return [[lines[i][1], lines[i + 1][1]] for i in range(0, len(lines), 2)]


def poem_valid_meaning(m):
    if not isinstance(m, dict) or m.get("complete") is not True:
        return None
    meaning = m.get("meaning")
    if isinstance(meaning, str) and is_fa(meaning) and 15 <= len(meaning) <= 400:
        return meaning.strip()
    return None


def build_poem(log):
    classic, modern = poet_groups()
    if not classic and not modern:
        print("[warn] poet list unavailable")
        return None
    llm_calls = 0
    for _ in range(80):
        use_modern = bool(modern) and (random.random() < MODERN_SHARE or not classic)
        pid_poet, poet_name = random.choice(modern if use_modern else classic)
        time.sleep(0.2)
        r = get("https://api.ganjoor.net/api/ganjoor/poem/random", params={"poetId": pid_poet})
        if not r:
            continue
        try:
            p = r.json()
        except ValueError:
            continue
        lines = []
        for v in p.get("verses") or []:
            t = (v.get("text") or "").strip()
            if t and v.get("versePosition") != 4:  # 4 = توضیح، نه شعر
                lines.append((v.get("versePosition"), t))
        pid, full, url = p.get("id"), p.get("fullTitle", ""), p.get("fullUrl", "")
        if not (pid and full and url):
            continue

        if use_modern:
            if not (4 <= len(lines) <= 14):
                continue
            groups = [[t for _, t in lines]]
            start = 0
        else:
            beyts = parse_classic(lines)
            if not beyts:
                continue
            start, window = pick_window(beyts)
            if window is None:
                continue
            groups = window

        text = "\n".join(l for g in groups for l in g)
        item_id = f"poem:{pid}:{start}"
        if is_dup(log, item_id, text):
            continue
        if llm_calls >= MAX_TRIES:
            return None
        llm_calls += 1
        meaning = poem_valid_meaning(llm_json(SYSTEM_POEM, text))
        if not meaning:
            continue

        src = url if url.startswith("http") else "https://ganjoor.net" + url
        parts = [x.strip() for x in full.split("»")]
        poet, work = parts[0], " » ".join(parts[1:])
        body = "\n\n".join("\n".join(esc(l) for l in g) for g in groups) if not use_modern \
            else "\n".join(esc(l) for l in groups[0])
        who = f"— <b>{esc(poet)}</b>" + (f" | <i>{esc(work)}</i>" if work else "")
        head = "🎶 <b>لیبرو شعر</b>"
        tail = [who, f"🔎 <b>معنی کوتاه:</b> {esc(meaning)}", "🔗 " + link(src), FOOTER,
                f"#{poet_tag(poet or poet_name)} #لیبرو_شعر"]
        return {
            "id": item_id, "src_title": text,
            "message": blocks_join([head, f"<blockquote expandable>{body}</blockquote>"] + tail),
            "caption_short": blocks_join([head] + tail),
            "image": render_card(groups, poet, work), "book": None,
            "label": f"شعر — {poet}",
        }
    return None


# ============================================================
# باکس ۲ — «یک جمله، یک نفس» (جملهٔ کوتاه از کتاب‌ها + نسخهٔ صوتی تأییدشده)
# ============================================================
# work    = صفحهٔ خود کتاب در Wikiquote (جمله‌ها از متن همان کتاب‌اند)
# sourced = فقط بخش «Sourced» صفحهٔ نویسنده (نه Misattributed / Disputed)
# audio   = لینک‌هایی که خودم بررسی کردم وجود دارند؛ اگر نبود، هیچ سطری نمی‌آید.
QUOTE_SOURCES = [
    {"page": "The Alchemist (novel)", "mode": "work", "author_fa": "پائولو کوئلیو", "book_fa": "کیمیاگر",
     "audio": {"طاقچه": "https://taaghche.com/audiobook/252969/کیمیاگر",
               "فیدیبو": "https://fidibo.com/book/130899-کتاب-صوتی-کیمیاگر"}},
    {"page": "The Little Prince", "mode": "work", "author_fa": "آنتوان دو سنت‌اگزوپری", "book_fa": "شازده کوچولو",
     "audio": {"طاقچه": "https://taaghche.com/audiobook/241418/شازده-کوچولو",
               "فیدیبو": "https://fidibo.com/book/178614-شازده-کوچولو"}},
    {"page": "The Old Man and the Sea", "mode": "work", "author_fa": "ارنست همینگوی", "book_fa": "پیرمرد و دریا",
     "audio": {"طاقچه": "https://taaghche.com/audiobook/76002/پیرمرد-و-دریا",
               "فیدیبو": "https://fidibo.com/book/153895-کتاب-صوتی-پیرمرد-دریا"}},
    {"page": "Crime and Punishment", "mode": "work", "author_fa": "فئودور داستایفسکی", "book_fa": "جنایت و مکافات",
     "audio": {"طاقچه": "https://taaghche.com/audiobook/70036/جنایت-و-مکافات",
               "فیدیبو": "https://fidibo.com/book/116872-کتاب-صوتی-جنایت-مکافات"}},
    {"page": "Man's Search for Meaning", "mode": "work", "author_fa": "ویکتور فرانکل", "book_fa": "انسان در جست‌وجوی معنا",
     "audio": {"طاقچه": "https://taaghche.com/audiobook/105935/انسان-در-جستجوی-معنا",
               "فیدیبو": "https://fidibo.com/book/194028-انسان-در-جست-وجوی-معنا"}},
    {"page": "Walden", "mode": "work", "author_fa": "هنری دیوید تورو", "book_fa": "والدن",
     "audio": {"طاقچه": "https://taaghche.com/audiobook/229248/والدن",
               "فیدیبو": "https://fidibo.com/book/180036-والدن"}},
    {"page": "Meditations", "mode": "work", "author_fa": "مارکوس اورلیوس", "book_fa": "تأملات",
     "audio": {"طاقچه": "https://taaghche.com/audiobook/98921/تأملات",
               "فیدیبو": "https://fidibo.com/book/93652-کتاب-صوتی-تاملات"}},
    {"page": "Albert Einstein", "mode": "sourced", "author_fa": "آلبرت اینشتین", "book_fa": None, "audio": None},
]

BAD_SECTION = re.compile(r"about|misattributed|disputed|attributed|external|see also|references|notes", re.I)
# جمله‌های گفت‌وگو (گفت، پاسخ داد...) و جمله‌های دارای گیومه، جملهٔ مستقل نیستند
DIALOGUE = re.compile(r"\b(said|says|replied|answered|asked|told|whispered|cried|shouted|exclaimed|thought)\b", re.I)


def usable_quote(q):
    return not (re.search(r'["“”]', q) or DIALOGUE.search(q))


def clean_wikitext(s):
    s = re.sub(r"<ref[^>]*?/>|<ref.*?</ref>", "", s, flags=re.S)
    for _ in range(3):
        s = re.sub(r"\{\{[^{}]*\}\}", "", s)
    s = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", s)
    s = re.sub(r"'{2,}", "", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = s.replace("&nbsp;", " ")
    return re.sub(r"\s+", " ", s).strip()


def parse_wikiquote(wikitext, mode):
    quotes, section = [], ""
    for line in wikitext.splitlines():
        m = re.match(r"^(={2,6})\s*(.+?)\s*\1\s*$", line)
        if m:
            if len(m.group(1)) == 2:
                section = m.group(2).strip().lower()
            continue
        if not line.startswith("* "):  # فقط بولت سطح اول (سطح دوم = منبع/توضیح)
            continue
        if mode == "sourced" and section != "sourced":
            continue
        if BAD_SECTION.search(section):
            continue
        q = clean_wikitext(line[2:])
        if 40 <= len(q) <= 230 and not re.search(r"\[\[|\{\{|http|\|", q) and usable_quote(q):
            quotes.append(q)
    return quotes


def audio_line(audio):
    if not audio:
        return None
    links = " | ".join(link(fix_url(u), name) for name, u in audio.items())
    return f"🎧 نسخهٔ صوتی: {links}"


def build_quote(log):
    srcs = QUOTE_SOURCES[:]
    random.shuffle(srcs)
    llm_calls = 0
    for s in srcs:
        r = get("https://en.wikiquote.org/w/api.php",
                params={"action": "parse", "page": s["page"], "prop": "wikitext",
                        "format": "json", "formatversion": 2, "redirects": 1})
        if not r:
            continue
        try:
            wt = r.json()["parse"]["wikitext"]
        except (ValueError, KeyError):
            continue
        quotes = parse_wikiquote(wt, s["mode"])
        random.shuffle(quotes)
        for q in quotes[:12]:
            qid = "quote:" + hashlib.sha1(norm(q).encode()).hexdigest()[:16]
            if is_dup(log, qid, q):
                continue
            if llm_calls >= MAX_TRIES:
                return None
            llm_calls += 1
            tr = llm_json(SYSTEM_QUOTE, q)
            fa = tr.get("persian") if isinstance(tr, dict) else None
            if not isinstance(fa, str):
                continue
            fa = re.sub(r'[«»"“”]', "", fa).strip()  # گیومهٔ اضافی نمی‌خواهیم
            if not (is_fa(fa) and len(fa) <= 400 and numbers(fa) <= numbers(q)):
                continue
            src_url = "https://en.wikiquote.org/wiki/" + urllib.parse.quote(s["page"].replace(" ", "_"), safe="_(),'")
            head = "💬 <b>یک جمله، یک نفس</b>"
            tail = [f"— <b>{esc(s['author_fa'])}</b>"
                    + (f" | «{esc(s['book_fa'])}»" if s["book_fa"] else "")]
            extra = ["🔗 " + link(src_url)]
            al = audio_line(s.get("audio"))
            if al:
                extra.append(al)
            tail += ["\n".join(extra), FOOTER, "#یک_جمله_یک_نفس"]
            return {
                "id": qid, "src_title": q,
                "message": blocks_join([head, f"<blockquote expandable>«{esc(fa)}»</blockquote>"] + tail),
                "caption_short": blocks_join([head] + tail),
                "image": render_quote_card(fa, s["author_fa"], s["book_fa"]),
                "book": None, "label": f"جمله — {s['author_fa']}",
            }
    return None


# ============================================================
# باکس ۳ — «لیبرو امروز» (PubMed + Aeon/Psyche) — موضوع‌های مثبت و کتابی
# ============================================================
TOPICS = [
    {"tag": "ذهن_و_بدن", "pm": '(walking OR "physical activity" OR exercise) AND (cognition OR brain OR mood OR wellbeing)',
     "kw": [r"walk", r"exercise", r"physical activity", r"movement"], "books": ["exercise", "neuroscience"]},
    {"tag": "ذهن_آگاهی", "pm": '(mindfulness OR meditation) AND (attention OR wellbeing OR stress)',
     "kw": [r"mindful", r"meditat", r"attention"], "books": ["mindfulness", "meditation"]},
    {"tag": "کتاب_و_ذهن", "pm": '(reading OR "book club" OR "reading for pleasure" OR bibliotherapy) AND (wellbeing OR cognition OR empathy)',
     "kw": [r"\breading\b", r"\bbooks?\b", r"literature", r"novel", r"librar"], "books": ["reading", "books and reading"]},
    {"tag": "یادگیری", "pm": '("lifelong learning" OR "learning new skills" OR curiosity) AND (wellbeing OR cognition OR brain)',
     "kw": [r"learning", r"curios", r"education"], "books": ["learning", "creativity"]},
    {"tag": "شادی", "pm": '(happiness OR joy OR gratitude OR laughter OR kindness OR optimism) AND wellbeing',
     "kw": [r"happiness", r"\bjoy", r"gratitude", r"laugh", r"kindness", r"optimis"], "books": ["happiness", "positive psychology"]},
    {"tag": "هنر_و_ذهن", "pm": '(music OR painting OR dance OR singing OR "arts engagement") AND (wellbeing OR mood OR cognition)',
     "kw": [r"music", r"\bart\b", r"painting", r"dance", r"singing"], "books": ["music", "art"]},
    {"tag": "طبیعت", "pm": '("green space" OR "nature exposure" OR forest OR garden) AND (wellbeing OR mood)',
     "kw": [r"nature", r"forest", r"green space", r"garden"], "books": ["nature", "environmental science"]},
    {"tag": "دریا", "pm": '("blue space" OR ocean OR coastal OR "sea swimming") AND (wellbeing OR mood)',
     "kw": [r"ocean", r"\bsea\b", r"coast"], "books": ["ocean", "nature"]},
    {"tag": "نور_خورشید", "pm": '(sunlight OR daylight OR "light exposure") AND (mood OR sleep OR alertness OR wellbeing)',
     "kw": [r"sunlight", r"daylight"], "books": ["sleep", "psychology"]},
    {"tag": "سفر", "pm": '(travel OR tourism OR holiday) AND (wellbeing OR happiness OR creativity)',
     "kw": [r"travel", r"tourism", r"journey"], "books": ["travel", "adventure"]},
    {"tag": "هوش_مصنوعی", "pm": '("artificial intelligence" OR "large language model" OR chatbot) AND (creativity OR learning OR wellbeing OR reading)',
     "kw": [r"\bai\b", r"artificial intelligence", r"chatgpt", r"machine"], "books": ["artificial intelligence"]},
    {"tag": "فناوری_و_ذهن", "pm": '(technology OR app OR "digital tool" OR "virtual reality") AND (wellbeing OR learning OR mood)',
     "kw": [r"technology", r"digital", r"virtual reality", r"smartphone"], "books": ["technology", "psychology"]},
    {"tag": "دوستی", "pm": '("social connection" OR friendship OR "shared reading" OR community) AND wellbeing',
     "kw": [r"friend", r"social connection", r"community", r"belong"], "books": ["friendship", "psychology"]},
    {"tag": "خواب", "pm": 'sleep AND (mood OR memory OR creativity OR wellbeing)',
     "kw": [r"sleep"], "books": ["sleep"]},
]

# عنوان‌هایی که بوی پزشکی و بیماری می‌دهند، به کانال کتاب نمی‌خورند
MEDICAL = re.compile(
    r"\b(cancer|tumou?r|prostate|patients?|disease|disorders?|syndrome|surgery|surgical|therapy|therapeutic|"
    r"clinical|diagnos\w*|dementia|alzheimer\w*|diabetes|depress\w*|schizophreni\w*|psychosis|chronic|mortality|"
    r"obesity|hypertension|cardio\w*|stroke|infection|covid\w*|pandemic|trial protocol)\b", re.I)

PM_EXCLUDE = ("cancer[ti] OR tumor[ti] OR tumour[ti] OR prostate[ti] OR patients[ti] OR disease[ti] OR "
              "disorder[ti] OR syndrome[ti] OR surgery[ti] OR therapy[ti] OR clinical[ti] OR dementia[ti] OR "
              "diabetes[ti] OR depression[ti] OR schizophrenia[ti] OR covid[ti] OR mortality[ti] OR "
              "stroke[ti] OR cardiovascular[ti]")

NCBI = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"


def pubmed_search(topic, reldate):
    term = (f'(({topic["pm"]}) AND hasabstract AND english[lang] AND '
            '(Meta-Analysis[pt] OR "Randomized Controlled Trial"[pt] OR "Systematic Review"[pt] OR Review[pt]))'
            f' NOT ({PM_EXCLUDE})')
    params = {"db": "pubmed", "term": term, "retmode": "json", "retmax": 25,
              "datetype": "pdat", "reldate": reldate, "sort": "pub_date"}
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


def science_message(tr, tag, src_url, book):
    extra = []
    if book:
        extra.append(book_line(book))
    extra.append("🔗 " + link(src_url))
    return blocks_join([
        "🧠 <b>لیبرو امروز</b>",
        f"<b>{esc(tr['title'])}</b>",
        "\n\n".join(esc(p) for p in tr["paragraphs"]),
        f"💡 <b>سؤال:</b> {esc(tr['question'])}",
        "\n".join(extra),
        FOOTER,
        f"#لیبرو_امروز #{tag}",
    ])


def build_pubmed(log):
    topics = TOPICS[:]
    random.shuffle(topics)
    tried = 0
    for topic in topics[:5]:
        # اول تازه‌ترین‌ها (۴ ماه)، بعد یک سال، بعد سه سال
        for reldate in (120, 365, 1095):
            arts = pubmed_search(topic, reldate)
            random.shuffle(arts)
            for a in arts:
                if tried >= MAX_TRIES:
                    return None
                if not (a["doi"] and a["journal"] and a["title"] and 400 <= len(a["abstract"]) <= 3500):
                    continue
                if MEDICAL.search(a["title"]):
                    continue
                if is_dup(log, "doi:" + a["doi"].lower(), a["title"]):
                    continue
                tried += 1
                source = f"{a['title']}\n{a['journal']} {a['year']}\n{a['abstract']}"
                tr = llm_json(SYSTEM_TR, "Source text:\n" + source)
                if not faithful(tr, source):
                    continue
                book = find_book(topic["books"], log)
                return {"id": "doi:" + a["doi"].lower(), "src_title": a["title"],
                        "message": science_message(tr, topic["tag"], "https://doi.org/" + a["doi"], book),
                        "image": None, "book": book["key"] if book else None,
                        "label": f"مقاله — {a['title'][:50]}"}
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


def pick_topic(text):
    low = text.lower()
    for t in TOPICS:
        if any(re.search(k, low) for k in t["kw"]):
            return t["tag"], t["books"]
    return "جستار", None  # موضوع مشخص نبود: کتابی پیشنهاد نمی‌شود


def build_feed(log):
    items = []
    for name, url in ESSAY_FEEDS:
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
        if len(it["summary"]) < 250 or MEDICAL.search(it["title"]):
            continue
        if is_dup(log, "url:" + it["link"], it["title"]):
            continue
        tried += 1
        source = f"{it['title']}\n{it['site']}\n{it['summary']}"
        tr = llm_json(SYSTEM_TR, "Source text:\n" + source)
        if not faithful(tr, source):
            continue
        tag, subjects = pick_topic(source)
        book = find_book(subjects, log) if subjects else None
        return {"id": "url:" + it["link"], "src_title": it["title"],
                "message": science_message(tr, tag, it["link"], book),
                "image": None, "book": book["key"] if book else None,
                "label": f"{it['site']} — {it['title'][:50]}"}
    return None


def build_science(log):
    # ۶۰٪ مقالهٔ علمی PubMed، ۴۰٪ جستار؛ اگر یکی چیزی نداشت، دیگری
    order = [build_pubmed, build_feed] if random.random() < 0.6 else [build_feed, build_pubmed]
    for fn in order:
        post = fn(log)
        if post:
            return post
    return None


BUILDERS = {"poem": build_poem, "quote": build_quote, "science": build_science}


# ============================================================
# ارسال
# ============================================================
def send(post):
    api = f"https://api.telegram.org/bot{BOT_TOKEN}"
    msg = post["message"]
    caption = None
    if post.get("image"):
        for c in (msg, post.get("caption_short")):  # کپشن عکس حداکثر ۱۰۲۴ نویسه
            if c and len(c) <= 1024:
                caption = c
                break
    for attempt in range(3):
        try:
            if post.get("image") and caption:
                r = requests.post(
                    api + "/sendPhoto",
                    data={"chat_id": CHANNEL_ID, "caption": caption, "parse_mode": "HTML"},
                    files={"photo": ("card.png", post["image"], "image/png")}, timeout=40)
            else:
                r = requests.post(
                    api + "/sendMessage",
                    data={"chat_id": CHANNEL_ID, "text": msg, "parse_mode": "HTML",
                          "disable_web_page_preview": "true"}, timeout=20)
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
        log.append({"id": post["id"], "kind": kind, "src_title": post["src_title"],
                    "book": post.get("book"), "message_id": mid,
                    "date": datetime.now(timezone.utc).isoformat(timespec="minutes")})
        save_log(log)
        print(f"sent: {post['label']}")
        return
    print("no new verified content today; nothing sent")


if __name__ == "__main__":
    main()
