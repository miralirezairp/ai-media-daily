
import os
import re
import json
import time
import base64
import calendar
import html
import hashlib

from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import requests
import feedparser


# ================= CONFIG =================

GROQ_API_KEY = os.environ["GROQ_API_KEY"]
BOT_TOKEN = os.environ["BOT_TOKEN"]
CHANNEL_ID = os.environ["CHANNEL_ID"]

GROQ_MODEL = "openai/gpt-oss-120b"

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

TEHRAN = ZoneInfo("Asia/Tehran")

REPO = os.environ["GITHUB_REPOSITORY"]
GITHUB_TOKEN = os.environ["GITHUB_TOKEN"]
BRANCH = os.getenv("GITHUB_REF_NAME", "main")

STATE_URL = (
    f"https://api.github.com/repos/{REPO}/contents/state.json"
)


# ================= NEWS SOURCES =================

FEEDS = {
    "OpenAI": "https://openai.com/news/rss.xml",
    "Google DeepMind": "https://deepmind.google/blog/rss.xml",
    "Google AI": "https://blog.google/technology/ai/rss/",
    "The Verge": "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml",
    "TechCrunch": "https://techcrunch.com/category/artificial-intelligence/feed/",
    "Hugging Face": "https://huggingface.co/blog/feed.xml",
    "MIT Technology Review": "https://www.technologyreview.com/topic/artificial-intelligence/feed",
}


# چهار خبر، دو آموزش، یک پرامپت و یک تحلیل
CONTENT_SCHEDULE = [
    "news",
    "tip",
    "news",
    "tip",
    "prompt",
    "news",
    "insight",
    "news",
]


# ================= GITHUB STATE =================

def github_headers():
    return {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def load_state():

    response = requests.get(
        STATE_URL,
        headers=github_headers(),
        params={"ref": BRANCH},
        timeout=30
    )

    if response.status_code == 404:
        return {
            "seen_news": [],
            "last_run_key": ""
        }, None

    response.raise_for_status()

    data = response.json()

    raw = base64.b64decode(data["content"])

    state = json.loads(raw.decode("utf-8"))

    return state, data["sha"]


def save_state(state, sha=None):

    raw = json.dumps(
        state,
        ensure_ascii=False,
        indent=2
    ).encode("utf-8")

    payload = {
        "message": "Update AI Media Daily history",
        "content": base64.b64encode(raw).decode("utf-8"),
        "branch": BRANCH
    }

    if sha:
        payload["sha"] = sha

    response = requests.put(
        STATE_URL,
        headers=github_headers(),
        json=payload,
        timeout=30
    )

    response.raise_for_status()


# ================= TEXT CLEANING =================

def clean_text(value):

    value = html.unescape(value or "")

    value = re.sub(
        r"<[^>]+>",
        " ",
        value
    )

    value = re.sub(
        r"\s+",
        " ",
        value
    )

    return value.strip()


# ================= NEWS COLLECTION =================

def get_news():

    articles = []

    for source, feed_url in FEEDS.items():

        try:

            response = requests.get(
                feed_url,
                headers={
                    "User-Agent": "AIMediaDaily/1.0"
                },
                timeout=25
            )

            response.raise_for_status()

            feed = feedparser.parse(response.content)

            for entry in feed.entries[:15]:

                title = clean_text(
                    entry.get("title", "")
                )

                summary = clean_text(
                    entry.get("summary", "")
                )

                published = (
                    entry.get("published_parsed")
                    or entry.get("updated_parsed")
                )

                link = entry.get("link", "")

                if not title or not summary or not published:
                    continue

                if not link:
                    continue

                timestamp = calendar.timegm(published)

                published_date = datetime.fromtimestamp(
                    timestamp,
                    tz=timezone.utc
                )

                age = (
                    datetime.now(timezone.utc)
                    - published_date
                )

                if age < timedelta(0):
                    continue

                if age > timedelta(days=5):
                    continue

                if len(summary) < 60:
                    continue

                articles.append({
                    "id": link,
                    "title": title,
                    "summary": summary[:3500],
                    "source": source,
                    "date": published_date.astimezone(
                        TEHRAN
                    ).strftime("%Y/%m/%d")
                })

        except Exception as error:

            print(
                f"RSS error - {source}: {error}"
            )

    return articles


# ================= GROQ AI =================

SYSTEM_STYLE = """
تو سردبیر حرفه‌ای یک رسانه فارسی‌زبان درباره هوش مصنوعی
در صنعت رسانه و تولید محتوا هستی.

مخاطبان:
- تولیدکنندگان محتوا
- عکاسان
- فیلم‌سازان
- تدوینگران
- طراحان گرافیک
- فعالان تبلیغات
- مدیران کسب‌وکار

قواعد نگارش:

1. فارسی روان، دقیق و امروزی بنویس.
2. لحن حرفه‌ای و جذاب داشته باش.
3. از تیترهای کلیشه‌ای دوری کن.
4. آمار و اطلاعات جعلی تولید نکن.
5. لینک سایت‌ها را در متن منتشرشده قرار نده.
6. محتوا کوتاه و مناسب تلگرام باشد.
7. از تکرار عبارت‌ها و موضوعات قبلی پرهیز کن.
8. خروجی فقط متن نهایی پست باشد.
"""


def ask_ai(instructions, context):

    response = requests.post(
        GROQ_URL,
        headers={
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json"
        },
        json={
            "model": GROQ_MODEL,
            "messages": [
                {
                    "role": "system",
                    "content": instructions
                },
                {
                    "role": "user",
                    "content": context
                }
            ],
            "temperature": 0.4,
            "max_tokens": 900
        },
        timeout=90
    )

    if not response.ok:

        raise RuntimeError(
            f"Groq API error {response.status_code}: "
            f"{response.text[:1500]}"
        )

    result = response.json()

    content = result["choices"][0]["message"]["content"]

    if not content:
        raise RuntimeError("Groq returned empty content")

    return content.strip()


# ================= NEWS CONTENT =================

def generate_news(article):

    instructions = SYSTEM_STYLE + """

یک خبر واقعی را برای کانال تلگرام آماده کن.

فقط از اطلاعات موجود در عنوان و خلاصه استفاده کن.

اگر اطلاعات کافی نیست، جزئیات را حدس نزن.

ساختار:

📡 تیتر جذاب و دقیق

خلاصه خبر در چند جمله کوتاه.

🎯 اهمیت این اتفاق برای فعالان تولید محتوا و رسانه.

منبع: نام منبع
تاریخ انتشار: تاریخ ارائه‌شده

لینک خبر را ننویس.
"""

    context = json.dumps(
        article,
        ensure_ascii=False
    )

    return ask_ai(instructions, context)


# ================= EDUCATIONAL CONTENT =================

def generate_tip():

    topics = [
        "ساخت ویدیو با هوش مصنوعی",
        "نورپردازی مجازی و تغییر نور عکس",
        "تولید تصویر تبلیغاتی محصول",
        "تدوین ویدیو با ابزارهای هوشمند",
        "ساخت صدا و گویندگی مصنوعی",
        "طراحی هویت بصری با کمک AI",
        "ساخت ویدیو از تصویر ثابت",
        "بهبود کیفیت عکس و ویدیو",
        "نوشتن پرامپت حرفه‌ای",
        "تولید محتوای شبکه‌های اجتماعی",
        "ساخت تیزر تبلیغاتی با هوش مصنوعی",
        "حذف و جایگزینی پس‌زمینه ویدیو"
    ]

    index = int(time.time()) // 10800 % len(topics)

    topic = topics[index]

    instructions = SYSTEM_STYLE + """

یک آموزش کوتاه و واقعاً کاربردی درباره موضوع مشخص‌شده بنویس.

ساختار:

🎓 عنوان آموزشی

توضیح مختصر مسئله.

راهکار عملی در ۲ تا ۳ مرحله.

💡 یک نکته حرفه‌ای برای نتیجه بهتر.

از معرفی قابلیت‌های خیالی ابزارها خودداری کن.
"""

    return ask_ai(instructions, topic)


# ================= IMAGE PROMPT =================

def generate_prompt():

    instructions = """

تو متخصص طراحی پرامپت برای تولید تصویر تبلیغاتی هستی.

یک ایده خلاقانه و حرفه‌ای در حوزه:

- عکاسی تبلیغاتی
- تولید محتوا
- طراحی گرافیک
- فیلم‌سازی
- تبلیغات
- تکنولوژی و هوش مصنوعی

انتخاب کن.

خروجی شامل:

🎨 یک توضیح کوتاه فارسی درباره ایده

📝 یک پرامپت انگلیسی دقیق و آماده کپی

پرامپت باید درباره موارد زیر توضیح کافی داشته باشد:

- نورپردازی
- ترکیب‌بندی
- زاویه دوربین
- جنس متریال
- سبک بصری
- کیفیت و جزئیات

پرامپت باید خلاقانه و کاربردی باشد.

فقط متن نهایی را بنویس.
"""

    context = (
        "Create a fresh, original and commercially useful "
        "AI image generation prompt for media professionals."
    )

    return ask_ai(instructions, context)


# ================= ANALYSIS CONTENT =================

def generate_insight():

    instructions = SYSTEM_STYLE + """

یک تحلیل کوتاه و هوشمندانه درباره تأثیر هوش مصنوعی
بر آینده تولید محتوا، تبلیغات، عکاسی یا فیلم‌سازی بنویس.

ساختار:

یک مسئله واقعی مطرح کن.

از زاویه‌ای متفاوت به آن نگاه کن.

در پایان یک نتیجه عملی ارائه بده.

از پیش‌بینی قطعی و ادعاهای بدون پشتوانه خودداری کن.
"""

    context = (
        "یک تحلیل تازه و غیرتکراری برای فعالان "
        "رسانه و تولید محتوا بنویس."
    )

    return ask_ai(instructions, context)


# ================= TELEGRAM =================

def send_telegram(message):

    url = (
        f"https://api.telegram.org/bot"
        f"{BOT_TOKEN}/sendMessage"
    )

    response = requests.post(
        url,
        json={
            "chat_id": CHANNEL_ID,
            "text": message[:4000],
            "disable_web_page_preview": True
        },
        timeout=30
    )

    if not response.ok:

        raise RuntimeError(
            f"Telegram HTTP error: {response.text[:1000]}"
        )

    result = response.json()

    if not result.get("ok"):

        raise RuntimeError(
            f"Telegram error: {result}"
        )


# ================= MAIN =================

def main():

    now = datetime.now(TEHRAN)

    slot = now.hour // 3

    content_type = CONTENT_SCHEDULE[slot]

    run_key = (
        now.strftime("%Y-%m-%d")
        + "-"
        + str(slot)
    )

    print("Current Tehran time:", now.isoformat())

    print("Publishing slot:", slot)

    print("Content type:", content_type)

    state, sha = load_state()

    if state.get("last_run_key") == run_key:

        print("This slot has already been published.")

        return

    seen_news = set(
        state.get("seen_news", [])
    )

    selected_article = None

    if content_type == "news":

        articles = get_news()

        available = [
            article
            for article in articles
            if article["id"] not in seen_news
        ]

        if available:

            selected_article = available[0]

            message = generate_news(
                selected_article
            )

        else:

            print("No fresh news found.")

            message = generate_tip()

    elif content_type == "tip":

        message = generate_tip()

    elif content_type == "prompt":

        message = generate_prompt()

    else:

        message = generate_insight()

    if not message or len(message.strip()) < 50:

        raise RuntimeError(
            "Generated content is too short."
        )

    print("Generated content successfully.")

    send_telegram(message)

    print("Telegram publication successful.")

    if selected_article:

        seen_news.add(
            selected_article["id"]
        )

    state["seen_news"] = list(seen_news)[-300:]

    state["last_run_key"] = run_key

    save_state(state, sha)

    print("Publishing history saved.")

    print("AI Media Daily finished successfully.")


if __name__ == "__main__":

    main()
