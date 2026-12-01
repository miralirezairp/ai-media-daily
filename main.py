
import os
import re
import json
import time
import base64
import calendar
import html
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from urllib.parse import urlparse

import requests
import feedparser


# ---------------- CONFIG ----------------

GROQ_API_KEY = os.environ["GROQ_API_KEY"]
BOT_TOKEN = os.environ["BOT_TOKEN"]
CHANNEL_ID = os.environ["CHANNEL_ID"]

GROQ_MODEL = os.getenv(
    "GROQ_MODEL",
    "llama-3.3-70b-versatile"
)

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

TEHRAN = ZoneInfo("Asia/Tehran")

FEEDS = {
    "OpenAI": "https://openai.com/news/rss.xml",
    "Google DeepMind": "https://deepmind.google/blog/rss.xml",
    "Google AI": "https://blog.google/technology/ai/rss/",
    "The Verge": "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml",
    "TechCrunch": "https://techcrunch.com/category/artificial-intelligence/feed/",
    "Hugging Face": "https://huggingface.co/blog/feed.xml",
    "MIT Technology Review": "https://www.technologyreview.com/topic/artificial-intelligence/feed",
}

# چهار خبر، دو آموزش، یک پرامپت، یک تحلیل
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


# ---------------- STATE ----------------

REPO = os.getenv("GITHUB_REPOSITORY", "")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
BRANCH = os.getenv("GITHUB_REF_NAME", "main")

STATE_URL = (
    f"https://api.github.com/repos/{REPO}/contents/state.json"
)

def github_headers():
    return {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def load_state():
    if not REPO or not GITHUB_TOKEN:
        raise RuntimeError("GitHub repository token is missing")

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

    return json.loads(raw.decode("utf-8")), data["sha"]


def save_state(state, sha=None):
    raw = json.dumps(
        state,
        ensure_ascii=False,
        indent=2
    ).encode("utf-8")

    payload = {
        "message": "Update AI Media Daily publishing history",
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


# ---------------- RSS NEWS ----------------

def clean_text(value):
    value = html.unescape(value or "")
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def get_news():
    articles = []

    for source, feed_url in FEEDS.items():
        try:
            response = requests.get(
                feed_url,
                headers={
                    "User-Agent": "AIMediaDailyBot/1.0"
                },
                timeout=25
            )
            response.raise_for_status()

            feed = feedparser.parse(response.content)

            for entry in feed.entries[:15]:
                title = clean_text(entry.get("title", ""))
                summary = clean_text(
                    entry.get("summary", "")
                )

                published = (
                    entry.get("published_parsed")
                    or entry.get("updated_parsed")
                )

                if not title or not published:
                    continue

                timestamp = calendar.timegm(published)
                published_date = datetime.fromtimestamp(
                    timestamp,
                    tz=timezone.utc
                )

                age = datetime.now(timezone.utc) - published_date

                # فقط خبرهای پنج روز اخیر
                if age < timedelta(0) or age > timedelta(days=5):
                    continue

                # خلاصه باید اطلاعات کافی داشته باشد
                if len(summary) < 60:
                    continue

                link = entry.get("link", "")
                if not link:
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
            print(f"RSS error ({source}): {error}")

    return articles


# ---------------- GROQ AI ----------------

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
            "max_tokens": 750
        },
        timeout=90
    )

    response.raise_for_status()

    result = response.json()
    return result["choices"][0]["message"]["content"].strip()


# ---------------- CONTENT GENERATION ----------------

SYSTEM_STYLE = """
تو سردبیر حرفه‌ای یک رسانه فارسی‌زبان درباره هوش مصنوعی
در صنعت رسانه، تولید محتوا، عکاسی، فیلم‌سازی و تبلیغات هستی.

مخاطب تو تولیدکنندگان محتوا، فیلم‌سازان، عکاسان،
طراحان گرافیک و فعالان تبلیغات هستند.

قواعد:
- فارسی روان، دقیق و امروزی بنویس.
- لحن حرفه‌ای، جذاب و قابل فهم باشد.
- از تیترهای کلیشه‌ای و اغراق‌آمیز دوری کن.
- اطلاعات و آمار جعلی تولید نکن.
- لینک سایت‌ها را در متن نیاور.
- متن را کوتاه، کاربردی و قابل انتشار در تلگرام بنویس.
- از تکرار جمله‌ها و عبارت‌های کلیشه‌ای خودداری کن.
- خروجی فقط متن نهایی پست باشد.
"""


def generate_news(article):
    instructions = SYSTEM_STYLE + """
یک خبر واقعی را برای کانال تلگرام آماده کن.

فقط از اطلاعات موجود در عنوان و خلاصه ارائه‌شده استفاده کن.
اگر جزئیاتی در منبع وجود ندارد، آن را حدس نزن.
اگر اطلاعات کافی نیست، خبر را بزرگ‌نمایی نکن.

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
    ]

    topic = topics[
        int(time.time()) // 10800 % len(topics)
    ]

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


def generate_prompt():
    instructions = """
تو متخصص طراحی پرامپت برای تولید تصویر تبلیغاتی هستی.

یک ایده خلاقانه و حرفه‌ای در حوزه عکاسی تبلیغاتی،
تولید محتوا، طراحی گرافیک یا فیلم‌سازی انتخاب کن.

خروجی باید شامل:
- یک توضیح کوتاه فارسی درباره ایده
- یک پرامپت انگلیسی دقیق و آماده کپی

پرامپت باید درباره نور، ترکیب‌بندی، زاویه دوربین،
جنس متریال و سبک بصری توضیح کافی داشته باشد.

فقط متن نهایی را بنویس.
"""

    return ask_ai(
        instructions,
        "Create a fresh, original and commercially useful AI image prompt."
    )


def generate_insight():
    instructions = SYSTEM_STYLE + """
یک تحلیل کوتاه و هوشمندانه درباره تأثیر هوش مصنوعی
بر آینده تولید محتوا، تبلیغات، عکاسی یا فیلم‌سازی بنویس.

یک مسئله واقعی را مطرح کن.
بعد از زاویه‌ای متفاوت به آن نگاه کن.
در پایان یک نتیجه عملی ارائه بده.

از پیش‌بینی قطعی و ادعاهای بدون پشتوانه خودداری کن.
"""

    return ask_ai(
        instructions,
        "یک تحلیل تازه و غیرتکراری برای فعالان رسانه و تولید محتوا."
    )


# ---------------- TELEGRAM ----------------

def send_telegram(text):
    url = (
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    )

    response = requests.post(
        url,
        json={
            "chat_id": CHANNEL_ID,
            "text": text[:4000],
            "disable_web_page_preview": True
        },
        timeout=30
    )

    response.raise_for_status()

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram error: {result}"
        )


# ---------------- MAIN ----------------

def main():
    now = datetime.now(TEHRAN)

    slot = now.hour // 3
    kind = CONTENT_SCHEDULE[slot]

    run_key = (
        now.strftime("%Y-%m-%d")
        + "-"
        + str(slot)
    )

    state, sha = load_state()

    if state.get("last_run_key") == run_key:
        print("This publishing slot has already been processed.")
        return

    seen = set(state.get("seen_news", []))
    selected_article = None

    if kind == "news":
        articles = get_news()

        available = [
            article for article in articles
            if article["id"] not in seen
        ]

        if available:
            selected_article = available[0]
            message = generate_news(selected_article)
        else:
            print("No fresh unseen news. Switching to educational content.")
            message = generate_tip()

    elif kind == "tip":
        message = generate_tip()

    elif kind == "prompt":
        message = generate_prompt()

    else:
        message = generate_insight()

    if not message or len(message.strip()) < 50:
        raise RuntimeError("Generated content is too short.")

    send_telegram(message)

    if selected_article:
        seen.add(selected_article["id"])

    state["seen_news"] = list(seen)[-300:]
    state["last_run_key"] = run_key

    save_state(state, sha)

    print(
        f"Published successfully. "
        f"Date: {now.strftime('%Y-%m-%d %H:%M')} "
        f"Type: {kind}"
    )


if __name__ == "__main__":
    main()
