import os
import re
import sys
import json
import time
import html
import hashlib
import calendar
import datetime

import requests
import feedparser

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]
CHANNEL_TAG = os.environ.get("CHANNEL_TAG") or (CHAT_ID if CHAT_ID.startswith("@") else "")

UA = {"User-Agent": "Mozilla/5.0 (compatible; NewsBot/1.0)"}

SOURCES_FILE = "news_sources.txt"
KEYWORDS_FILE = "news_keywords.txt"
STATE_FILE = "news_state.json"

MAX_AGE_HOURS = 3      # فقط خبرهای تازه‌تر از این (داغ داغ)
MAX_POSTS = 5          # حداکثر تعداد پست در هر اجرا
FIRST_RUN_POSTS = 2    # در اولین اجرا فقط برای تست چند خبر می‌فرستد
BODY_MAX = 700         # حداکثر طول متن خبر
SEEN_MAX = 3000


# ---------------------------------------------------------------- متن
def norm(s):
    s = s.lower()
    s = s.replace("ي", "ی").replace("ك", "ک").replace("ۀ", "ه").replace("ة", "ه")
    return re.sub(r"[\u200c\u200d\u064b-\u065f\u0640\s]+", "", s)


def esc(s):
    return html.escape(s, quote=False)


BOILER_LINES = ("appeared first on", "اولین بار در", "ادامه مطلب", "read more", "بیشتر بخوانید",
                "please open telegram", "view in telegram")
# جمله‌هایی که تبلیغ یا دعوت به کلیک/عضویت هستند حذف می‌شوند
PROMO_CUES = ("جزئیات بیشتر", "برای مطالعه", "کلیک کنید", "عضو شوید", "عضو کانال", "دنبال کنید",
              "کانال ما", "کانال تلگرام", "پیج اینستاگرام", "مشترک شوید", "لینک خبر", "ادامه خبر",
              "ما را در", "join us", "follow us")
SOURCE_PATTERNS = [
    r"به\s+گزارش\s+[^،,:\n]{1,40}[،,:]\s*",
    r"به\s+نقل\s+از\s+[^،,:\n]{1,40}[،,:]\s*",
]


def clean_text(s, remove_list):
    s = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", s or "")
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"https?://\S+|www\.\S+|\b(?:t\.me|telegram\.me|instagram\.com|twitter\.com|x\.com)/\S+", "", s)
    s = re.sub(r"@\w+", "", s)  # آیدی‌ها و منشن‌ها
    lines = []
    for ln in s.split("\n"):
        low = ln.lower()
        if any(b in low for b in BOILER_LINES):
            continue
        sents = re.split(r"(?<=[.!؟?])\s+", ln)
        sents = [x for x in sents if not any(c in x.lower() for c in PROMO_CUES)]
        lines.append(" ".join(sents))
    s = "\n".join(lines)
    for p in SOURCE_PATTERNS:
        s = re.sub(p, "", s)
    for phrase in remove_list:
        s = s.replace(phrase, "")
    s = re.sub(r"[ \t\u00a0]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n\n", s)
    return s.strip()


def trim(s, limit=BODY_MAX):
    s = s.strip()
    if len(s) <= limit:
        return s
    cut = s[:limit]
    m = max(cut.rfind(". "), cut.rfind("؟"), cut.rfind("!"), cut.rfind(".\n"))
    if m > limit * 0.5:
        return cut[: m + 1].strip()
    sp = cut.rfind(" ")
    if sp > 0:
        cut = cut[:sp]
    return cut.rstrip(" ،,") + "…"


def split_title_body(title, body):
    title = " ".join(title.split())
    body = body.strip()
    if body and norm(body).startswith(norm(title)):
        body = body[len(title):].strip() if body.startswith(title) else body
    if norm(body) == norm(title):
        body = ""
    if not body and len(title) > 150:
        m = re.search(r"[.!؟?]\s", title[40:200])
        if m:
            cut = 40 + m.end()
            title, body = title[:cut].strip(), title[cut:].strip()
    return title, body


# ---------------------------------------------------------------- تنظیمات
def load_sources():
    """هر خط:  دسته | آدرس     یا     دسته | free | آدرس   (free = بدون فیلتر کلمه)"""
    out = []
    if not os.path.exists(SOURCES_FILE):
        return out
    with open(SOURCES_FILE, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "|" not in line:
                continue
            parts = [x.strip() for x in line.split("|")]
            cat, url, free = parts[0].lower(), parts[-1], False
            if len(parts) == 3 and parts[1].lower() == "free":
                free = True
            if url.startswith("http"):
                out.append((cat, url, free))
    return out


def load_keywords():
    kw = {"crypto": [], "oil": [], "remove": [], "skip": []}
    cur = None
    if not os.path.exists(KEYWORDS_FILE):
        return kw
    with open(KEYWORDS_FILE, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            m = re.match(r"^\[(\w+)\]$", line)
            if m:
                cur = m.group(1).lower()
                kw.setdefault(cur, [])
                continue
            if cur:
                kw[cur].append(line)
    return kw


def matches(cat, text, kw):
    tn = norm(text)
    for k in kw.get("skip", []):
        kn = norm(k)
        if kn and kn in tn:
            return False
    cats = ["crypto", "oil"] if cat == "all" else [cat]
    for c in cats:
        for k in kw.get(c, []):
            kn = norm(k)
            if kn and kn in tn:
                return True
    return False


# ---------------------------------------------------------------- حافظه
def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_state(seen):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump({"seen": seen[-SEEN_MAX:]}, f)


def md5(s):
    return hashlib.md5(s.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------- فید
def entry_ts(e):
    t = e.get("published_parsed") or e.get("updated_parsed")
    if t:
        try:
            return calendar.timegm(t)
        except Exception:
            pass
    return None


def entry_text(e):
    s = e.get("summary") or e.get("description") or ""
    if not s and e.get("content"):
        try:
            s = e["content"][0].get("value", "")
        except Exception:
            s = ""
    return s


def fetch_telegram(url):
    """خواندن پست‌های اخیر یک کانال عمومی تلگرام از صفحه t.me/s/..."""
    m = re.search(r"t\.me/(?:s/)?([A-Za-z0-9_]+)", url)
    if not m:
        raise ValueError("bad telegram url")
    name = m.group(1)
    r = requests.get(f"https://t.me/s/{name}", headers=UA, timeout=30)
    r.raise_for_status()
    out = []
    for part in r.text.split('data-post="')[1:]:
        post = part.split('"', 1)[0]
        mt = re.search(r'class="tgme_widget_message_text js-message_text"[^>]*>(.*?)</div>', part, re.S)
        if not mt:
            continue
        ts = None
        tm = re.search(r'<time[^>]*datetime="([^"]+)"', part)
        if tm:
            try:
                ts = datetime.datetime.fromisoformat(tm.group(1)).timestamp()
            except Exception:
                ts = None
        out.append({"link": f"https://t.me/{post}", "text": mt.group(1), "ts": ts})
    return out


def send(text):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    data = {"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML",
            "disable_web_page_preview": "true"}
    for _ in range(2):
        r = requests.post(url, data=data, timeout=60)
        if r.status_code == 429:
            try:
                wait = r.json().get("parameters", {}).get("retry_after", 5)
            except Exception:
                wait = 5
            time.sleep(min(int(wait) + 1, 30))
            continue
        print("send:", r.status_code, r.text[:150])
        return r.ok
    return False


def build_message(title, body):
    msg = f"<b>{esc(title)}</b>"
    if body:
        msg += f"\n\n{esc(body)}"
    if CHANNEL_TAG:
        msg += f"\n\n{CHANNEL_TAG}"
    return msg


def main():
    sources = load_sources()
    kw = load_keywords()
    if not sources:
        print("هیچ منبعی در news_sources.txt نیست.")
        sys.exit(1)

    state = load_state()
    first_run = state is None
    seen = list(state.get("seen", [])) if state else []
    seen_set = set(seen)

    now = time.time()
    fresh = []
    ok_feeds = 0
    titles_run = set()

    for cat, url, free in sources:
        items = []  # (raw_title, raw_body, link, ts)
        try:
            if "t.me/" in url:
                posts = fetch_telegram(url)
                for p in posts:
                    cleaned = clean_text(p["text"], kw["remove"])
                    lines = [x.strip() for x in cleaned.split("\n") if x.strip()]
                    if not lines:
                        continue
                    items.append((lines[0], "\n".join(lines[1:]), p["link"], p["ts"]))
            else:
                r = requests.get(url, headers=UA, timeout=30)
                r.raise_for_status()
                feed = feedparser.parse(r.content)
                for e in list(feed.entries)[:40]:
                    raw_title = e.get("title", "") or ""
                    link = e.get("link") or e.get("id") or raw_title
                    items.append((raw_title, entry_text(e), link, entry_ts(e)))
        except Exception as e:
            print(f"FAIL {url}: {e}")
            continue
        print(f"OK   {url}: {len(items)} items")
        if items:
            ok_feeds += 1

        for raw_title, raw_body, link, ts in items:
            title = clean_text(raw_title, kw["remove"]).replace("\n", " ").strip()
            body = clean_text(raw_body, kw["remove"])
            if not title:
                continue
            if not free and not matches(cat, f"{title} {body}", kw):
                continue

            if ts is not None and (now - ts > MAX_AGE_HOURS * 3600 or ts - now > 900):
                continue
            if ts is None and first_run:
                continue

            k1, k2 = md5(link), md5(norm(title))
            if k1 in seen_set or k2 in seen_set or k2 in titles_run:
                continue
            titles_run.add(k2)

            title, body = split_title_body(title, body)
            fresh.append((ts or now, title, trim(body), k1, k2))

    if ok_feeds == 0:
        print("هیچ‌کدام از منبع‌ها باز نشد.")
        sys.exit(1)

    fresh.sort(key=lambda x: x[0], reverse=True)
    print(f"fresh matched items: {len(fresh)}")

    if first_run:
        to_post = fresh[:FIRST_RUN_POSTS]
        for it in fresh:
            seen.append(it[3]); seen.append(it[4])
    else:
        to_post = fresh[:MAX_POSTS]

    for ts, title, body, k1, k2 in sorted(to_post, key=lambda x: x[0]):
        if send(build_message(title, body)):
            if k1 not in seen:
                seen.append(k1)
            if k2 not in seen:
                seen.append(k2)
        time.sleep(3)

    save_state(seen)


if __name__ == "__main__":
    main()
