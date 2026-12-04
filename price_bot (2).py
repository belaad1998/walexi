import os
import io
import sys
import json
import datetime
from zoneinfo import ZoneInfo

import requests
import jdatetime
from PIL import Image, ImageDraw, ImageFont, features

# اگر raqm روی سیستم باشد، خود Pillow راست‌به‌چپ و اتصال حروف را درست انجام می‌دهد.
# در غیر این صورت از arabic_reshaper و bidi استفاده می‌کنیم.
RAQM = features.check("raqm")
LAYOUT = ImageFont.Layout.RAQM if RAQM else ImageFont.Layout.BASIC
if not RAQM:
    import arabic_reshaper
    from bidi.algorithm import get_display

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]  # مثلا @Walexi
CHANNEL_TAG = os.environ.get("CHANNEL_TAG") or (CHAT_ID if CHAT_ID.startswith("@") else "")

UA = {"User-Agent": "Mozilla/5.0"}
FONT_BOLD_URL = "https://cdn.jsdelivr.net/gh/rastikerdar/vazirmatn/fonts/ttf/Vazirmatn-Bold.ttf"
FONT_REG_URL = "https://cdn.jsdelivr.net/gh/rastikerdar/vazirmatn/fonts/ttf/Vazirmatn-Regular.ttf"

STATE_FILE = "state.json"
THRESH = 0.05  # درصد تغییر؛ کمتر از این یعنی «ثابت» (سفید)

WHITE = (255, 255, 255)
UP = (74, 222, 128)     # سبز
DOWN = (255, 82, 82)    # قرمز

ICON = 66

FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def fmt(n, d=0):
    s = f"{n:,.{d}f}"
    s = s.replace(".", "٫")
    return s.translate(FA)


def rtl(s):
    return get_display(arabic_reshaper.reshape(s))


def put(d, xy, text, font, fill, anchor="la"):
    """نوشتن متن فارسی (درست و راست‌به‌چپ)"""
    if RAQM:
        d.text(xy, text, font=font, fill=fill, anchor=anchor, direction="rtl", language="fa")
    else:
        d.text(xy, rtl(text), font=font, fill=fill, anchor=anchor)


def twidth(d, text, font):
    if RAQM:
        return d.textlength(text, font=font, direction="rtl", language="fa")
    return d.textlength(rtl(text), font=font)


def fancy(s):
    """تبدیل حروف انگلیسی به فونت بولد (𝐖𝐚𝐥𝐞𝐱𝐢)"""
    out = []
    for ch in s:
        if "A" <= ch <= "Z":
            out.append(chr(0x1D400 + ord(ch) - 65))
        elif "a" <= ch <= "z":
            out.append(chr(0x1D41A + ord(ch) - 97))
        elif "0" <= ch <= "9":
            out.append(chr(0x1D7CE + ord(ch) - 48))
        else:
            out.append(ch)
    return "".join(out)


def u16(s):
    return len(s.encode("utf-16-le")) // 2


# ---------------------------------------------------------------- حافظه قیمت قبلی
def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(s):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(s, f)


def trend(key, val, prev):
    """1 = صعودی، -1 = نزولی، 0 = ثابت"""
    if val is None or not prev.get(key):
        return 0
    ch = (val - prev[key]) / prev[key] * 100
    if ch > THRESH:
        return 1
    if ch < -THRESH:
        return -1
    return 0


# ---------------------------------------------------------------- داده‌ها
CG_IDS = {
    "btc": "bitcoin",
    "eth": "ethereum",
    "trx": "tron",
    "ton": "the-open-network",
    "usdt": "tether",
}


def get_crypto():
    """قیمت دلاری + آدرس لوگوی ارزهای دیجیتال"""
    prices, logos = {}, {}
    try:
        r = requests.get(
            "https://api.coingecko.com/api/v3/coins/markets",
            params={"vs_currency": "usd", "ids": ",".join(CG_IDS.values())},
            headers=UA, timeout=25,
        )
        by_id = {c["id"]: c for c in r.json()}
        for k, cid in CG_IDS.items():
            if cid in by_id:
                prices[k] = by_id[cid]["current_price"]
                logos[k] = by_id[cid]["image"]
    except Exception as e:
        print("coingecko failed:", e)

    if not all(k in prices for k in ("btc", "eth", "trx", "ton")):
        try:
            r = requests.get(
                "https://min-api.cryptocompare.com/data/pricemulti",
                params={"fsyms": "BTC,ETH,TRX,TON", "tsyms": "USD"},
                headers=UA, timeout=25,
            )
            j = r.json()
            for k in ["btc", "eth", "trx", "ton"]:
                if k not in prices and k.upper() in j:
                    prices[k] = j[k.upper()]["USD"]
        except Exception as e:
            print("cryptocompare failed:", e)
    return prices, logos


def to_toman(p):
    return int(str(p).replace(",", "").split(".")[0]) / 10


def get_irr():
    """تتر، دلار، یورو، طلای ۱۸ عیار (تومان)"""
    out = {}

    try:
        r = requests.get(
            "https://api.nobitex.ir/market/stats",
            params={"srcCurrency": "usdt", "dstCurrency": "rls"},
            headers=UA, timeout=25,
        )
        out["usdt"] = to_toman(r.json()["stats"]["usdt-rls"]["latest"])
    except Exception as e:
        print("nobitex failed:", e)

    for host in ["call4", "call1", "call2", "call3", "call5"]:
        try:
            r = requests.get(f"https://{host}.tgju.org/ajax.json", headers=UA, timeout=25)
            cur = r.json()["current"]
            if "price_dollar_rl" in cur:
                out["usd"] = to_toman(cur["price_dollar_rl"]["p"])
            if "price_eur" in cur:
                out["eur"] = to_toman(cur["price_eur"]["p"])
            if "geram18" in cur:
                out["gold18"] = to_toman(cur["geram18"]["p"])
            if "usdt" not in out and "crypto-tether-irr" in cur:
                out["usdt"] = to_toman(cur["crypto-tether-irr"]["p"])
            if all(k in out for k in ("usd", "eur", "gold18")):
                break
        except Exception as e:
            print(f"tgju {host} failed:", e)
    return out


# ---------------------------------------------------------------- فونت‌ها
def get_font(url, name, size):
    path = f"/tmp/{name}"
    if not os.path.exists(path):
        r = requests.get(url, timeout=60)
        r.raise_for_status()
        with open(path, "wb") as f:
            f.write(r.content)
    return ImageFont.truetype(path, size, layout_engine=LAYOUT)


SYM_FONTS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]

TAG_FONTS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSerifBold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansMath-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]

# اگر هیچ‌کدام حروف خاص (𝐖𝐚𝐥𝐞𝐱𝐢) را نداشتند، همان حروف را با یک فونت بولد سریف می‌نویسیم
SERIF_BOLD_FONTS = [
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSerifBold.ttf",
]


def sym_font(size):
    for p in SYM_FONTS:
        if os.path.exists(p):
            return ImageFont.truetype(p, size, layout_engine=ImageFont.Layout.BASIC)
    return get_font(FONT_BOLD_URL, "bold.ttf", size)


def has_glyph(font, ch):
    def render(c):
        im = Image.new("L", (160, 160), 0)
        ImageDraw.Draw(im).text((10, 10), c, font=font, fill=255)
        return im.tobytes()
    try:
        return render(ch) != render("\U0010FFFF")
    except Exception:
        return False


def tag_for_image(size):
    """اگر فونت بولد خاص روی سیستم باشد از آن، وگرنه بولد معمولی"""
    plain = CHANNEL_TAG
    fan = fancy(plain)
    if len(fan) > 1:
        for p in TAG_FONTS:
            if os.path.exists(p):
                try:
                    f = ImageFont.truetype(p, size, layout_engine=ImageFont.Layout.BASIC)
                    if has_glyph(f, fan[1]):
                        return f, fan
                except Exception:
                    pass
    for p in SERIF_BOLD_FONTS:
        if os.path.exists(p):
            return ImageFont.truetype(p, size, layout_engine=ImageFont.Layout.BASIC), plain
    return get_font(FONT_BOLD_URL, "bold.ttf", size), plain


# ---------------------------------------------------------------- آیکون‌ها
def circle_icon(size, color, text, text_color=WHITE, tscale=0.58):
    S = size * 4
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse([0, 0, S - 1, S - 1], fill=color)
    light = tuple(min(255, c + 45) for c in color)
    d.ellipse([S * 0.07, S * 0.07, S * 0.93, S * 0.93], outline=light, width=int(S * 0.03))
    f = sym_font(int(S * tscale))
    d.text((S / 2, S / 2), text, font=f, fill=text_color, anchor="mm")
    return im.resize((size, size), Image.Resampling.LANCZOS)


def logo_badge(logo, size):
    S = size * 4
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse([0, 0, S - 1, S - 1], fill=(255, 255, 255, 255))
    inner = int(S * 0.78)
    lg = logo.resize((inner, inner), Image.Resampling.LANCZOS)
    im.paste(lg, ((S - inner) // 2, (S - inner) // 2), lg)
    return im.resize((size, size), Image.Resampling.LANCZOS)


BRAND = {
    "btc": ((247, 147, 26), "B"),
    "eth": ((98, 126, 234), "E"),
    "trx": ((235, 0, 41), "T"),
    "ton": ((0, 152, 234), "T"),
    "usdt": ((38, 161, 123), "T"),
}


def build_icon(key, logos):
    if key in logos:
        try:
            r = requests.get(logos[key], headers=UA, timeout=25)
            r.raise_for_status()
            logo = Image.open(io.BytesIO(r.content)).convert("RGBA")
            return logo_badge(logo, ICON)
        except Exception as e:
            print("logo failed", key, e)
    if key == "usd":
        return circle_icon(ICON, (34, 160, 98), "$")
    if key == "eur":
        return circle_icon(ICON, (46, 100, 230), "€")
    if key == "gold18":
        return circle_icon(ICON, (242, 190, 48), "Au", (110, 72, 0), 0.44)
    if key in BRAND:
        color, ch = BRAND[key]
        return circle_icon(ICON, color, ch)
    return None


# ---------------------------------------------------------------- تصویر
def make_image(rows, date_str, icons):
    W = H = 1080
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    top, bottom = (9, 16, 38), (22, 52, 104)
    for y in range(H):
        t = y / H
        c = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        d.line([(0, y), (W, y)], fill=c)

    f_title = get_font(FONT_BOLD_URL, "bold.ttf", 62)
    f_date = get_font(FONT_REG_URL, "reg.ttf", 32)
    f_label = get_font(FONT_BOLD_URL, "bold.ttf", 42)
    f_num = get_font(FONT_BOLD_URL, "bold.ttf", 44)
    f_unit = get_font(FONT_REG_URL, "reg.ttf", 28)

    def center(text, y, font, fill):
        w = twidth(d, text, font)
        put(d, ((W - w) / 2, y), text, font, fill)

    center("قیمت لحظه‌ای بازار", 22, f_title, WHITE)
    center(date_str, 106, f_date, (170, 200, 240))

    M, card_h, gap = 50, 90, 10
    y = 168
    for label, price, color, key in rows:
        d.rounded_rectangle([M, y, W - M, y + card_h], radius=24,
                            fill=(16, 34, 76), outline=(48, 84, 150), width=2)
        cy = y + card_h // 2

        ix = W - M - 20 - ICON
        ic = icons.get(key)
        if ic is not None:
            img.paste(ic, (ix, cy - ICON // 2), ic)
        put(d, (ix - 20, cy), label, f_label, WHITE, anchor="rm")

        if price is None:
            d.text((90, cy), "—", font=f_num, fill=(150, 165, 200), anchor="lm")
        else:
            uw = twidth(d, "تومان", f_unit)
            put(d, (88, cy + 4), "تومان", f_unit, (170, 190, 225), anchor="lm")
            put(d, (88 + uw + 14, cy), price, f_num, color, anchor="lm")
        y += card_h + gap

    if CHANNEL_TAG:
        f_tag, tag_text = tag_for_image(54)
        tw = d.textlength(tag_text, font=f_tag)
        cx, cy = W / 2, 1014
        d.rounded_rectangle([cx - tw / 2 - 40, cy - 38, cx + tw / 2 + 40, cy + 38],
                            radius=38, fill=(18, 42, 92), outline=(90, 150, 240), width=3)
        d.text((cx, cy), tag_text, font=f_tag, fill=(140, 195, 255), anchor="mm")

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------- اجرا
LABELS = [
    ("btc", "بیت‌کوین"),
    ("eth", "اتریوم"),
    ("trx", "ترون"),
    ("ton", "تون (گرم)"),
    ("usdt", "تتر"),
    ("usd", "دلار"),
    ("eur", "یورو"),
    ("gold18", "طلای ۱۸ عیار (گرم)"),
]


def main():
    crypto, logos = get_crypto()
    irr = get_irr()
    print("crypto:", crypto)
    print("irr:", irr)

    rate = irr.get("usdt") or irr.get("usd")
    vals = {}
    for k in ("btc", "eth", "trx", "ton"):
        vals[k] = crypto[k] * rate if (k in crypto and rate) else None
    for k in ("usdt", "usd", "eur", "gold18"):
        vals[k] = irr.get(k)

    if all(v is None for v in vals.values()):
        print("هیچ قیمتی دریافت نشد؛ پستی ارسال نمی‌شود.")
        sys.exit(1)

    prev = load_state()
    rows = []
    icons = {}
    for key, label in LABELS:
        v = vals[key]
        t = trend(key, v, prev)
        color = UP if t > 0 else DOWN if t < 0 else WHITE
        price = fmt(round(v)) if v is not None else None
        rows.append((label, price, color, key))
        icons[key] = build_icon(key, logos)

    now = datetime.datetime.now(ZoneInfo("Asia/Tehran"))
    j = jdatetime.datetime.fromgregorian(datetime=now)
    date_str = f"{j.strftime('%Y/%m/%d')}  -  ساعت {now.strftime('%H:%M')}".translate(FA)

    png = make_image(rows, date_str, icons)

    # ---- کپشن
    line1 = "💰 قیمت لحظه‌ای ارز، ارز دیجیتال و طلا"
    line2 = f"🕒 {date_str}"
    caption = f"{line1}\n{line2}"
    entities = [
        {"type": "custom_emoji", "offset": 0, "length": 2,
         "custom_emoji_id": "5843454661503226722"},
        {"type": "custom_emoji", "offset": u16(line1) + 1, "length": 2,
         "custom_emoji_id": "5123230779593196220"},
    ]
    if CHANNEL_TAG:
        caption += f"\n\n{CHANNEL_TAG}"

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
    r = requests.post(
        url,
        data={"chat_id": CHAT_ID, "caption": caption,
              "caption_entities": json.dumps(entities)},
        files={"photo": ("prices.png", png, "image/png")},
        timeout=90,
    )
    print(r.status_code, r.text[:300])

    if not r.ok:
        print("entities failed, sending plain caption")
        plain_caption = f"{line1}\n{line2}"
        if CHANNEL_TAG:
            plain_caption += f"\n\n{CHANNEL_TAG}"
        r = requests.post(
            url,
            data={"chat_id": CHAT_ID, "caption": plain_caption},
            files={"photo": ("prices.png", png, "image/png")},
            timeout=90,
        )
        print(r.status_code, r.text[:300])
        if not r.ok:
            sys.exit(1)

    # ---- ذخیره قیمت‌ها برای مقایسه دفعه بعد
    new_state = dict(prev)
    new_state.update({k: v for k, v in vals.items() if v is not None})
    save_state(new_state)


if __name__ == "__main__":
    main()
