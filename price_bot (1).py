import os
import io
import sys
import datetime
from zoneinfo import ZoneInfo

import requests
import jdatetime
import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]  # مثلا @mychannel
CHANNEL_TAG = os.environ.get("CHANNEL_TAG") or (CHAT_ID if CHAT_ID.startswith("@") else "")

UA = {"User-Agent": "Mozilla/5.0"}
FONT_BOLD_URL = "https://cdn.jsdelivr.net/gh/rastikerdar/vazirmatn/fonts/ttf/Vazirmatn-Bold.ttf"
FONT_REG_URL = "https://cdn.jsdelivr.net/gh/rastikerdar/vazirmatn/fonts/ttf/Vazirmatn-Regular.ttf"

FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def fmt(n, d=0):
    s = f"{n:,.{d}f}"
    s = s.replace(",", "٬").replace(".", "٫")
    return s.translate(FA)


def rtl(s):
    return get_display(arabic_reshaper.reshape(s))


# ---------------------------------------------------------------- داده‌ها
def get_crypto():
    """قیمت دلاری بیت‌کوین، اتریوم، ترون، تون"""
    try:
        r = requests.get(
            "https://api.coingecko.com/api/v3/simple/price",
            params={"ids": "bitcoin,ethereum,tron,the-open-network", "vs_currencies": "usd"},
            headers=UA, timeout=25,
        )
        j = r.json()
        return {
            "btc": j["bitcoin"]["usd"],
            "eth": j["ethereum"]["usd"],
            "trx": j["tron"]["usd"],
            "ton": j["the-open-network"]["usd"],
        }
    except Exception as e:
        print("coingecko failed:", e)
    try:
        r = requests.get(
            "https://min-api.cryptocompare.com/data/pricemulti",
            params={"fsyms": "BTC,ETH,TRX,TON", "tsyms": "USD"},
            headers=UA, timeout=25,
        )
        j = r.json()
        return {k.lower(): j[k.upper()]["USD"] for k in ["btc", "eth", "trx", "ton"]}
    except Exception as e:
        print("cryptocompare failed:", e)
    return {}


def to_toman(p):
    return int(str(p).replace(",", "").split(".")[0]) / 10


def get_irr():
    """تتر، یورو، طلای ۱۸ عیار (تومان)"""
    out = {}

    # تتر از نوبیتکس
    try:
        r = requests.get(
            "https://api.nobitex.ir/market/stats",
            params={"srcCurrency": "usdt", "dstCurrency": "rls"},
            headers=UA, timeout=25,
        )
        out["usdt"] = to_toman(r.json()["stats"]["usdt-rls"]["latest"])
    except Exception as e:
        print("nobitex failed:", e)

    # یورو و طلا از tgju
    for host in ["call4", "call1", "call2", "call3", "call5"]:
        try:
            r = requests.get(f"https://{host}.tgju.org/ajax.json", headers=UA, timeout=25)
            cur = r.json()["current"]
            if "price_eur" in cur:
                out["eur"] = to_toman(cur["price_eur"]["p"])
            if "geram18" in cur:
                out["gold18"] = to_toman(cur["geram18"]["p"])
            if "usdt" not in out:
                for k in ("crypto-tether-irr", "price_dollar_rl"):
                    if k in cur:
                        out["usdt"] = to_toman(cur[k]["p"])
                        break
            if "eur" in out and "gold18" in out:
                break
        except Exception as e:
            print(f"tgju {host} failed:", e)
    return out


# ---------------------------------------------------------------- تصویر
def get_font(url, name, size):
    path = f"/tmp/{name}"
    if not os.path.exists(path):
        r = requests.get(url, timeout=60)
        r.raise_for_status()
        with open(path, "wb") as f:
            f.write(r.content)
    return ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.BASIC)


def make_image(rows, date_str):
    W = H = 1080
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    top, bottom = (9, 16, 38), (22, 52, 104)
    for y in range(H):
        t = y / H
        c = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        d.line([(0, y), (W, y)], fill=c)

    f_title = get_font(FONT_BOLD_URL, "bold.ttf", 66)
    f_date = get_font(FONT_REG_URL, "reg.ttf", 34)
    f_label = get_font(FONT_BOLD_URL, "bold.ttf", 40)
    f_price = get_font(FONT_BOLD_URL, "bold.ttf", 42)
    f_tag = get_font(FONT_BOLD_URL, "bold.ttf", 34)

    def center(text, y, font, fill):
        t = rtl(text)
        w = d.textbbox((0, 0), t, font=font)[2]
        d.text(((W - w) / 2, y), t, font=font, fill=fill)

    center("قیمت لحظه‌ای بازار", 38, f_title, (255, 255, 255))
    center(date_str, 138, f_date, (160, 190, 235))

    y = 215
    card_h, gap = 100, 12
    for label, price, color in rows:
        d.rounded_rectangle([50, y, W - 50, y + card_h], radius=26,
                            fill=(26, 50, 98), outline=(52, 86, 150), width=2)
        lt = rtl(label)
        lb = d.textbbox((0, 0), lt, font=f_label)
        d.text((W - 90 - lb[2], y + (card_h - lb[3]) / 2 - 6), lt, font=f_label, fill=(255, 255, 255))
        pt = rtl(price)
        pb = d.textbbox((0, 0), pt, font=f_price)
        d.text((90, y + (card_h - pb[3]) / 2 - 6), pt, font=f_price, fill=color)
        y += card_h + gap

    if CHANNEL_TAG:
        t = CHANNEL_TAG
        w = d.textbbox((0, 0), t, font=f_tag)[2]
        d.text(((W - w) / 2, 1012), t, font=f_tag, fill=(120, 170, 255))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


# ---------------------------------------------------------------- اجرا
def main():
    crypto = get_crypto()
    irr = get_irr()
    print("crypto:", crypto)
    print("irr:", irr)

    if not crypto and not irr:
        print("هیچ قیمتی دریافت نشد؛ پستی ارسال نمی‌شود.")
        sys.exit(1)

    GOLD = (255, 205, 80)
    WHITE = (255, 255, 255)
    GREEN = (110, 230, 160)
    dash = "—"

    def ctmn(key):
        # قیمت دلاری × قیمت تتر = قیمت تومانی
        if key in crypto and "usdt" in irr:
            return f"{fmt(crypto[key] * irr['usdt'])} تومان"
        return dash

    def tmn(key):
        return f"{fmt(irr[key])} تومان" if key in irr else dash

    rows = [
        ("بیت‌کوین  BTC", ctmn("btc"), WHITE),
        ("اتریوم  ETH", ctmn("eth"), WHITE),
        ("ترون  TRX", ctmn("trx"), WHITE),
        ("تون (گرم)  TON", ctmn("ton"), WHITE),
        ("تتر  USDT", tmn("usdt"), GREEN),
        ("یورو", tmn("eur"), GREEN),
        ("طلای ۱۸ عیار (گرم)", tmn("gold18"), GOLD),
    ]

    now = datetime.datetime.now(ZoneInfo("Asia/Tehran"))
    j = jdatetime.datetime.fromgregorian(datetime=now)
    date_str = f"{j.strftime('%Y/%m/%d')}  -  ساعت {now.strftime('%H:%M')}".translate(FA)

    img = make_image(rows, date_str)

    line1 = "💰 قیمت لحظه‌ای ارز، ارز دیجیتال و طلا"
    line2 = f"🕒 {date_str}"
    caption = f"{line1}\n{line2}"
    if CHANNEL_TAG:
        caption += f"\n\n{CHANNEL_TAG}"

    def u16(s):
        return len(s.encode("utf-16-le")) // 2

    # ایموجی‌های پریمیوم (جای 💰 و 🕒)
    entities = [
        {"type": "custom_emoji", "offset": 0, "length": 2,
         "custom_emoji_id": "5843454661503226722"},
        {"type": "custom_emoji", "offset": u16(line1) + 1, "length": 2,
         "custom_emoji_id": "5123230779593196220"},
    ]

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
    img_bytes = img.getvalue()

    import json
    r = requests.post(
        url,
        data={"chat_id": CHAT_ID, "caption": caption,
              "caption_entities": json.dumps(entities)},
        files={"photo": ("prices.png", img_bytes, "image/png")},
        timeout=90,
    )
    print(r.status_code, r.text[:300])

    if not r.ok:
        # اگر ایموجی پریمیوم قبول نشد، با ایموجی معمولی ارسال کن
        print("premium emoji failed, sending with normal emoji")
        r = requests.post(
            url,
            data={"chat_id": CHAT_ID, "caption": caption},
            files={"photo": ("prices.png", img_bytes, "image/png")},
            timeout=90,
        )
        print(r.status_code, r.text[:300])
        if not r.ok:
            sys.exit(1)


if __name__ == "__main__":
    main()
