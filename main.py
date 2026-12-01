
import os
import re
import json
import html
import base64
import calendar
import hashlib

from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import requests
import feedparser


# ==================================================
# CONFIG
# ==================================================

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHANNEL_ID = os.environ["CHANNEL_ID"]
GROQ_API_KEY = os.environ["GROQ_API_KEY"]

GITHUB_TOKEN = os.environ["GITHUB_TOKEN"]
GITHUB_REPOSITORY = os.environ["GITHUB_REPOSITORY"]
GITHUB_BRANCH = os.getenv("GITHUB_REF_NAME", "main")

GROQ_MODEL = "openai/gpt-oss-120b"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

TEHRAN = ZoneInfo("Asia/Tehran")
CHANNEL_TAG = "@aimediadaily"

STATE_URL = (
    f"https://api.github.com/repos/"
    f"{GITHUB_REPOSITORY}/contents/state.json"
)

# چهار خبر، دو آموزش، یک پرامپت و یک تحلیل
CONTENT_SCHEDULE = [
    "news", "tip", "news", "tip",
    "prompt", "news", "insight", "news"
]

# حداقل امتیاز برای اینکه خبر، برنامه عادی را کنار بزند
BREAKING_THRESHOLD = 70

# حداکثر عمر خبرها
MAX_NEWS_AGE_HOURS = 120

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "AI-Media-Daily/2.0"
})


# ==================================================
# RSS SOURCES
# ==================================================

FEEDS = {
    "OpenAI": "https://openai.com/news/rss.xml",
    "Google DeepMind": "https://deepmind.google/blog/rss.xml",
    "Google AI": "https://blog.google/technology/ai/rss/",
    "The Verge": "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml",
    "TechCrunch": "https://techcrunch.com/category/artificial-intelligence/feed/",
    "Hugging Face": "https://huggingface.co/blog/feed.xml",
    "MIT Technology Review": "https://www.technologyreview.com/topic/artificial-intelligence/feed",
}


# ==================================================
# GITHUB STATE
# ==================================================

def github_headers():
    return {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28"
    }


def load_state():
    response = SESSION.get(
        STATE_URL,
        headers=github_headers(),
        params={"ref": GITHUB_BRANCH},
        timeout=30
    )

    if response.status_code == 404:
        return {
            "seen_news": [],
            "last_run_key": ""
        }, None

    response.raise_for_status()

    data = response.json()
    content = base64.b64decode(data["content"])

    return json.loads(content.decode("utf-8")), data["sha"]


def save_state(state, sha=None):
    content = json.dumps(
        state,
        ensure_ascii=False,
        indent=2
    ).encode("utf-8")

    payload = {
        "message": "Update AI Media Daily state",
        "content": base64.b64encode(content).decode("utf-8"),
        "branch": GITHUB_BRANCH
    }

    if sha:
        payload["sha"] = sha

    response = SESSION.put(
        STATE_URL,
        headers=github_headers(),
        json=payload,
        timeout=30
    )

    response.raise_for_status()


# ==================================================
# UTILITIES
# ==================================================

def clean_text(value):
    value = html.unescape(value or "")
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def make_id(value):
    return hashlib.sha256(
        value.encode("utf-8")
    ).hexdigest()[:20]


def ai_request(system_prompt, user_prompt, temperature=0.4):
    response = SESSION.post(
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
                    "content": system_prompt
                },
                {
                    "role": "user",
                    "content": user_prompt
                }
            ],
            "temperature": temperature,
            "max_tokens": 1800
        },
        timeout=100
    )

    if not response.ok:
        raise RuntimeError(
            f"Groq error {response.status_code}: "
            f"{response.text[:1500]}"
        )

    data = response.json()
    result = data["choices"][0]["message"]["content"]

    if not result:
        raise RuntimeError("AI returned empty response")

    return result.strip()


# ==================================================
# COLLECT RSS NEWS
# ==================================================

def collect_rss_news():
    articles = []

    for source, feed_url in FEEDS.items():
        try:
            response = SESSION.get(
                feed_url,
                timeout=25
            )
            response.raise_for_status()

            feed = feedparser.parse(response.content)

            for entry in feed.entries[:20]:
                title = clean_text(entry.get("title", ""))
                summary = clean_text(
                    entry.get("summary", "")
                    or entry.get("description", "")
                )

                link = entry.get("link", "")

                published = (
                    entry.get("published_parsed")
                    or entry.get("updated_parsed")
                )

                if not title or not link or not published:
                    continue

                timestamp = calendar.timegm(published)

                published_at = datetime.fromtimestamp(
                    timestamp,
                    timezone.utc
                )

                age = datetime.now(timezone.utc) - published_at

                if age < timedelta(0):
                    continue

                if age > timedelta(hours=MAX_NEWS_AGE_HOURS):
                    continue

                if len(summary) < 30:
                    summary = title

                articles.append({
                    "id": make_id(link),
                    "title": title,
                    "summary": summary[:2500],
                    "source": source,
                    "url": link,
                    "published": published_at.isoformat(),
                    "date": published_at.astimezone(
                        TEHRAN
                    ).strftime("%Y/%m/%d"),
                    "type": "rss",
                    "points": 0,
                    "comments": 0
                })

        except Exception as error:
            print(f"RSS failed: {source}: {error}")

    print(f"RSS articles collected: {len(articles)}")

    return articles


# ==================================================
# COLLECT HACKER NEWS
# ==================================================

HN_BASE = "https://hacker-news.firebaseio.com/v0"


def collect_hacker_news():
    articles = []

    try:
        ids = []

        for endpoint in ["topstories", "newstories"]:
            response = SESSION.get(
                f"{HN_BASE}/{endpoint}.json",
                timeout=20
            )
            response.raise_for_status()

            ids.extend(response.json()[:35])

        ids = list(dict.fromkeys(ids))

        for story_id in ids:
            try:
                response = SESSION.get(
                    f"{HN_BASE}/item/{story_id}.json",
                    timeout=15
                )
                response.raise_for_status()

                item = response.json()

                if not item or item.get("type") != "story":
                    continue

                if item.get("deleted") or item.get("dead"):
                    continue

                title = clean_text(item.get("title", ""))
                url = item.get("url", "")

                if not title or not url:
                    continue

                timestamp = item.get("time")

                if not timestamp:
                    continue

                published_at = datetime.fromtimestamp(
                    timestamp,
                    timezone.utc
                )

                age = datetime.now(timezone.utc) - published_at

                if age < timedelta(0):
                    continue

                if age > timedelta(hours=MAX_NEWS_AGE_HOURS):
                    continue

                points = int(item.get("score", 0))
                comments = int(item.get("descendants", 0))

                articles.append({
                    "id": make_id(url),
                    "title": title,
                    "summary": title,
                    "source": "Hacker News",
                    "url": url,
                    "published": published_at.isoformat(),
                    "date": published_at.astimezone(
                        TEHRAN
                    ).strftime("%Y/%m/%d"),
                    "type": "hackernews",
                    "points": points,
                    "comments": comments
                })

            except Exception as error:
                print(f"HN item error {story_id}: {error}")

    except Exception as error:
        print("Hacker News collection failed:", error)

    print(f"Hacker News articles collected: {len(articles)}")

    return articles


# ==================================================
# MERGE AND FILTER NEWS
# ==================================================

def collect_all_news(seen_news):
    rss = collect_rss_news()
    hacker = collect_hacker_news()

    combined = rss + hacker

    unique = {}
    for article in combined:
        if article["id"] not in seen_news:
            unique[article["id"]] = article

    result = list(unique.values())

    # اولویت اولیه: خبرهای جدیدتر و دارای تعامل بیشتر
    def initial_score(article):
        points = article["points"]
        comments = article["comments"]

        popularity = min(points / 10, 10)
        discussion = min(comments / 10, 10)

        published = datetime.fromisoformat(
            article["published"]
        )

        age_hours = (
            datetime.now(timezone.utc) - published
        ).total_seconds() / 3600

        freshness = max(0, 10 - age_hours / 12)

        return popularity + discussion + freshness

    result.sort(
        key=initial_score,
        reverse=True
    )

    # محدود کردن ورودی مدل
    return result[:35]


# ==================================================
# AI NEWS RANKING
# ==================================================

RANKING_PROMPT = """
تو سردبیر ارشد یک رسانه تخصصی هوش مصنوعی هستی.

وظیفه تو انتخاب خبرهایی است که واقعاً ارزش انتشار دارند.

به این موضوعات بالاترین اولویت را بده:

1. مدل هوش مصنوعی جدید با قابلیت تحول‌آفرین
2. دستاورد علمی یا فنی بزرگ
3. ابزار جدید با کاربرد واقعی و گسترده
4. تغییر مهم در آینده تولید محتوا، طراحی، فیلم و تبلیغات
5. خبرهایی که در مدت کوتاه توجه و تعامل زیادی گرفته‌اند
6. سرمایه‌گذاری، همکاری یا تصمیم استراتژیک مهم شرکت‌های AI

خبرهای معمولی، تبلیغاتی، تکراری و کم‌اهمیت باید امتیاز پایین بگیرند.

برای هر خبر این امتیازها را تعیین کن:

- impact: میزان تأثیر بر آینده، از 0 تا 100
- virality: میزان استقبال و محبوبیت قابل مشاهده، از 0 تا 100
- novelty: تازگی و غیرتکراری بودن، از 0 تا 100
- credibility: اعتبار منبع و شواهد، از 0 تا 100

امتیاز نهایی را با این فرمول محاسبه کن:

score =
impact * 0.35 +
virality * 0.25 +
novelty * 0.20 +
credibility * 0.20

نکات مهم:
- تعداد بازدید را حدس نزن.
- محبوبیت را فقط از شاخص‌های ارائه‌شده ارزیابی کن.
- اگر خبر از Hacker News آمده، امتیاز و تعداد نظرات را در نظر بگیر.
- اگر خبر از RSS آمده و شاخص تعامل ندارد، virality را با احتیاط امتیاز بده.
- خبرهای نامرتبط با هوش مصنوعی را رد کن.
- خبرهای فاقد اطلاعات کافی را امتیاز پایین بده.

فقط JSON معتبر برگردان.
هیچ توضیح اضافه‌ای ننویس.

ساختار خروجی:

{
  "ranked": [
    {
      "id": "شناسه خبر",
      "impact": 80,
      "virality": 70,
      "novelty": 90,
      "credibility": 95,
      "score": 83,
      "reason": "دلیل کوتاه انتخاب"
    }
  ]
}
"""


def rank_news(articles):
    if not articles:
        return []

    compact = []

    for article in articles:
        compact.append({
            "id": article["id"],
            "title": article["title"],
            "summary": article["summary"][:500],
            "source": article["source"],
            "date": article["date"],
            "points": article["points"],
            "comments": article["comments"]
        })

    raw = ai_request(
        RANKING_PROMPT,
        json.dumps(compact, ensure_ascii=False),
        temperature=0.2
    )

    # استخراج JSON حتی اگر مدل اطرافش متن اضافه گذاشت
    match = re.search(r"\{.*\}", raw, re.DOTALL)

    if not match:
        raise RuntimeError("AI ranking returned invalid JSON")

    data = json.loads(match.group(0))
    ranked = data.get("ranked", [])

    article_map = {
        article["id"]: article
        for article in articles
    }

    results = []

    for item in ranked:
        article_id = item.get("id")

        if article_id not in article_map:
            continue

        try:
            impact = max(0, min(100, float(item["impact"])))
            virality = max(0, min(100, float(item["virality"])))
            novelty = max(0, min(100, float(item["novelty"])))
            credibility = max(0, min(100, float(item["credibility"])))

            calculated_score = (
                impact * 0.35
                + virality * 0.25
                + novelty * 0.20
                + credibility * 0.20
            )

            article = article_map[article_id].copy()

            article["score"] = round(calculated_score)
            article["reason"] = clean_text(
                item.get("reason", "")
            )

            results.append(article)

        except (ValueError, TypeError, KeyError):
            continue

    results.sort(
        key=lambda item: item["score"],
        reverse=True
    )

    for article in results[:10]:
        print(
            "RANK:",
            article["score"],
            article["source"],
            article["title"]
        )

    return results


# ==================================================
# GENERATE NEWS POST
# ==================================================

EDITOR_PROMPT = """
تو سردبیر و نویسنده یک رسانه حرفه‌ای فارسی درباره هوش مصنوعی هستی.

مخاطب تو فعالان تولید محتوا، تبلیغات، طراحی، عکاسی،
فیلم‌سازی، تدوین و مدیران کسب‌وکار هستند.

قواعد:
- فارسی روان و دقیق بنویس.
- خبر را جذاب اما بدون اغراق روایت کن.
- از اطلاعاتی که در ورودی وجود ندارد چیزی نساز.
- اگر موضوع هنوز در حد آزمایش است، آن را قطعی معرفی نکن.
- از تیتر زرد و کلیشه‌ای دوری کن.
- متن مناسب تلگرام باشد.
- پاراگراف‌ها کوتاه باشند.
- لینک خام ننویس.
- فقط متن نهایی را تحویل بده.

ساختار خبر:

تیتر جذاب و دقیق

شرح اتفاق در چند جمله.

🔍 چه چیزی این خبر را مهم می‌کند؟

توضیح روشن درباره اهمیت فناوری یا اتفاق.

🎯 چه تأثیری بر آینده دارد؟

نتیجه عملی برای مخاطب.

از تکرار عنوان در متن خودداری کن.
"""


def generate_news(article):
    context = {
        "title": article["title"],
        "summary": article["summary"],
        "source": article["source"],
        "date": article["date"],
        "popularity_points": article["points"],
        "popularity_comments": article["comments"],
        "editor_score": article.get("score", 0),
        "editor_reason": article.get("reason", "")
    }

    return ai_request(
        EDITOR_PROMPT,
        json.dumps(context, ensure_ascii=False),
        temperature=0.45
    )


# ==================================================
# GENERATE EDUCATIONAL CONTENT
# ==================================================

def generate_tip():
    topics = [
        "تولید تصویر تبلیغاتی محصول با هوش مصنوعی",
        "ساخت ویدیو از تصویر ثابت",
        "نورپردازی مجازی در عکاسی",
        "تدوین هوشمند ویدیو",
        "طراحی هویت بصری با کمک AI",
        "ساخت صدای گوینده مصنوعی",
        "نوشتن پرامپت حرفه‌ای",
        "حذف و تغییر پس‌زمینه ویدیو",
        "ساخت تیزر تبلیغاتی با ابزارهای AI",
        "بهبود کیفیت عکس و ویدیو",
        "تولید محتوای شبکه‌های اجتماعی",
        "ساخت تصاویر سینمایی با هوش مصنوعی"
    ]

    index = datetime.now(TEHRAN).timetuple().tm_yday
    topic = topics[index % len(topics)]

    prompt = """
یک آموزش کوتاه، کاربردی و دقیق درباره موضوع داده‌شده بنویس.

ساختار:

🎓 عنوان آموزشی جذاب

توضیح کوتاه درباره کاربرد موضوع.

🛠 مراحل اجرا:

۱. مرحله اول
۲. مرحله دوم
۳. مرحله سوم

💡 نکته حرفه‌ای:
یک ترفند کاربردی و قابل اجرا.

از معرفی قابلیت خیالی یا ادعای نادرست خودداری کن.
متن را برای تلگرام آماده کن.
"""

    return ai_request(prompt, topic, temperature=0.6)


# ==================================================
# GENERATE IMAGE PROMPT
# ==================================================

def generate_prompt():
    prompt = """
تو متخصص طراحی پرامپت برای تولید تصویر تبلیغاتی هستی.

یک ایده خلاقانه و حرفه‌ای در حوزه تبلیغات، عکاسی،
طراحی گرافیک یا تولید محتوا انتخاب کن.

ساختار:

🎨 ایده امروز

توضیح کوتاه فارسی درباره ایده.

📝 پرامپت آماده کپی:

یک پرامپت انگلیسی دقیق و حرفه‌ای بنویس.
نورپردازی، ترکیب‌بندی، زاویه دوربین، متریال،
سبک بصری و جزئیات تصویر را مشخص کن.

پرامپت باید قابل استفاده در ابزارهای تولید تصویر باشد.
فقط متن نهایی را بنویس.
"""

    return ai_request(
        prompt,
        "Create a fresh, original commercial image prompt.",
        temperature=0.8
    )


# ==================================================
# GENERATE INSIGHT
# ==================================================

def generate_insight():
    prompt = """
یک تحلیل کوتاه و هوشمندانه درباره آینده هوش مصنوعی
در تولید محتوا، تبلیغات، عکاسی یا فیلم‌سازی بنویس.

ساختار:

🧠 یک عنوان فکری و جذاب

یک تغییر یا مسئله واقعی را مطرح کن.

🔎 توضیح بده چرا اهمیت دارد.

💡 در پایان یک نتیجه عملی برای فعالان این صنعت ارائه بده.

از پیش‌بینی قطعی و اطلاعات ساختگی پرهیز کن.
متن مناسب تلگرام باشد.
"""

    return ai_request(
        prompt,
        "یک تحلیل تازه و غیرتکراری درباره تغییرات صنعت رسانه با AI.",
        temperature=0.7
    )


# ==================================================
# POST FORMATTING
# ==================================================

def format_post(content, content_type, article=None):
    headers = {
        "news": "📡 <b>AI NEWS | اخبار مهم هوش مصنوعی</b>",
        "tip": "🎓 <b>AI ACADEMY | آموزش کاربردی</b>",
        "prompt": "🎨 <b>AI PROMPT | پرامپت روز</b>",
        "insight": "🧠 <b>AI INSIGHT | تحلیل و آینده‌نگری</b>"
    }

    content = content.strip()
    content = content.replace("```", "")

    title = ""
    body = content

    lines = content.splitlines()

    for line in lines:
        if line.strip():
            title = line.strip()
            break

    if title:
        position = content.find(title)
        body = content[position + len(title):].strip()

    title_html = html.escape(title)
    body_html = html.escape(body)

    if content_type == "prompt":
        marker = "پرامپت آماده کپی:"
        if marker in body:
            before, after = body.split(marker, 1)
            body_html = (
                html.escape(before)
                + "\n\n<b>"
                + marker
                + "</b>\n"
                + "<pre>"
                + html.escape(after.strip())
                + "</pre>"
            )

    footer = ""

    if article:
        footer = (
            "\n\n"
            + "📍 منبع: "
            + html.escape(article["source"])
            + "\n"
            + "📅 تاریخ: "
            + html.escape(article["date"])
            + "\n"
            + "⭐ امتیاز تحریریه: "
            + str(article.get("score", 0))
            + "/100"
        )

    post = (
        headers.get(content_type, "🤖 <b>AI MEDIA DAILY</b>")
        + "\n"
        + "━━━━━━━━━━━━━━━━━━"
        + "\n\n"
        + "<b>"
        + title_html
        + "</b>"
        + "\n\n"
        + body_html
        + footer
        + "\n\n"
        + "━━━━━━━━━━━━━━━━━━"
        + "\n"
        + "📌 <b>AI Media Daily</b>"
        + "\n"
        + "🔗 "
        + CHANNEL_TAG
    )

    return post[:3900]


# ==================================================
# TELEGRAM
# ==================================================

def send_telegram(message):
    url = (
        f"https://api.telegram.org/bot"
        f"{BOT_TOKEN}/sendMessage"
    )

    response = SESSION.post(
        url,
        json={
            "chat_id": CHANNEL_ID,
            "text": message,
            "parse_mode": "HTML",
            "disable_web_page_preview": True
        },
        timeout=30
    )

    if not response.ok:
        raise RuntimeError(
            f"Telegram error {response.status_code}: "
            f"{response.text[:1200]}"
        )

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram returned error: {result}"
        )

    return result


# ==================================================
# MAIN PUBLISHING LOGIC
# ==================================================

def main():
    now = datetime.now(TEHRAN)

    slot = now.hour // 3
    scheduled_type = CONTENT_SCHEDULE[slot]

    run_key = (
        now.strftime("%Y-%m-%d")
        + "-"
        + str(slot)
    )

    print("================================")
    print("AI MEDIA DAILY")
    print("Tehran time:", now.isoformat())
    print("Slot:", slot)
    print("Scheduled content:", scheduled_type)
    print("================================")

    state, sha = load_state()

    if state.get("last_run_key") == run_key:
        print("This 3-hour slot has already been published.")
        return

    seen_news = set(state.get("seen_news", []))

    # مرحله اول: جمع‌آوری خبرها
    articles = collect_all_news(seen_news)

    selected_article = None
    content_type = scheduled_type

    # مرحله دوم: رتبه‌بندی هوشمند
    ranked_news = []

    if articles:
        try:
            ranked_news = rank_news(articles)
        except Exception as error:
            print("Ranking failed:", error)

    # مرحله سوم: اولویت خبرهای مهم
    if ranked_news:
        best = ranked_news[0]

        if best["score"] >= BREAKING_THRESHOLD:
            selected_article = best
            content_type = "news"

            print(
                "BREAKING NEWS SELECTED:",
                best["score"],
                best["title"]
            )

    # مرحله چهارم: اگر خبر بمب نبود، برنامه عادی
    if selected_article:
        message = generate_news(selected_article)

    elif scheduled_type == "news":
        # در نوبت خبری، بهترین خبر موجود را انتخاب کن
        if ranked_news:
            selected_article = ranked_news[0]
            message = generate_news(selected_article)
        else:
            print("No suitable news. Publishing educational content.")
            content_type = "tip"
            message = generate_tip()

    elif scheduled_type == "tip":
        message = generate_tip()

    elif scheduled_type == "prompt":
        message = generate_prompt()

    else:
        message = generate_insight()

    if not message or len(message.strip()) < 50:
        raise RuntimeError("Generated content is too short.")

    # مرحله پنجم: قالب‌بندی
    formatted = format_post(
        message,
        content_type,
        selected_article
    )

    print("Final content type:", content_type)
    print("Sending post to Telegram...")

    # مرحله ششم: انتشار
    telegram_result = send_telegram(formatted)

    print(
        "Published Telegram message:",
        telegram_result["result"]["message_id"]
    )

    # مرحله هفتم: ذخیره سابقه
    if selected_article:
        seen_news.add(selected_article["id"])

    state["seen_news"] = list(seen_news)[-500:]
    state["last_run_key"] = run_key

    save_state(state, sha)

    print("State saved.")
    print("Publishing completed successfully.")


if __name__ == "__main__":
    main()
