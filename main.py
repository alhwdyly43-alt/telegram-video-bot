import os
import re
import uuid
import shutil
import tempfile
import threading

import telebot
from telebot import types
from flask import Flask, request
import yt_dlp


# ==========================================
# إعدادات البوت
# ==========================================

TOKEN = os.environ.get("BOT_TOKEN")

if not TOKEN:
    raise RuntimeError(
        "BOT_TOKEN غير موجود. أضفه في Replit Secrets."
    )

bot = telebot.TeleBot(
    TOKEN,
    threaded=False
)

app = Flask(__name__)


# ==========================================
# تخزين الطلبات مؤقتًا
# ==========================================

requests_data = {}

download_lock = threading.Lock()


# ==========================================
# المواقع المدعومة
# ==========================================

SUPPORTED_SITES = [
    "youtube.com",
    "youtu.be",
    "x.com",
    "twitter.com",
    "instagram.com",
    "tiktok.com",
    "facebook.com",
    "reddit.com",
]


def is_supported_url(url):
    url = url.lower().strip()

    if not (
        url.startswith("http://")
        or url.startswith("https://")
    ):
        return False

    return any(
        site in url
        for site in SUPPORTED_SITES
    )


# ==========================================
# تنظيف الرابط
# ==========================================

def clean_url(url):
    url = url.strip()
    url = re.sub(r"\s+", "", url)
    return url


# ==========================================
# استخراج معلومات الفيديو
# ==========================================

def extract_video_info(url):

    options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "socket_timeout": 30,
        "retries": 3,
    }

    with yt_dlp.YoutubeDL(options) as ydl:
        return ydl.extract_info(
            url,
            download=False
        )


# ==========================================
# استخراج الجودات المتاحة
# ==========================================

def get_available_formats(info):

    formats = info.get(
        "formats",
        []
    )

    available = []

    for fmt in formats:

        height = fmt.get("height")
        format_id = fmt.get("format_id")

        vcodec = fmt.get("vcodec")
        acodec = fmt.get("acodec")

        filesize = (
            fmt.get("filesize")
            or fmt.get("filesize_approx")
            or 0
        )

        if not height:
            continue

        if not format_id:
            continue

        if vcodec == "none":
            continue

        # نختار الصيغ التي تحتوي فيديو وصوت
        if acodec == "none":
            continue

        available.append({
            "id": format_id,
            "height": height,
            "filesize": filesize
        })

    # إزالة التكرار
    unique = {}

    for fmt in available:

        height = fmt["height"]

        if height not in unique:
            unique[height] = fmt

        elif fmt["filesize"] > unique[height]["filesize"]:
            unique[height] = fmt

    available = list(
        unique.values()
    )

    available.sort(
        key=lambda x: x["height"],
        reverse=True
    )

    # عرض أعلى 6 جودات
    return available[:6]


# ==========================================
# تحميل الفيديو
# ==========================================

def download_video(
    url,
    format_id
):

    temp_dir = tempfile.mkdtemp(
        prefix="telegram_video_"
    )

    output_template = os.path.join(
        temp_dir,
        "video.%(ext)s"
    )

    options = {

        "format": format_id,

        "outtmpl": output_template,

        "quiet": True,

        "no_warnings": True,

        "noplaylist": True,

        "retries": 5,

        "fragment_retries": 5,

        "socket_timeout": 60,

        "merge_output_format": "mp4",
    }

    try:

        with yt_dlp.YoutubeDL(
            options
        ) as ydl:

            ydl.download([
                url
            ])

        files = os.listdir(
            temp_dir
        )

        video_files = []

        for file in files:

            path = os.path.join(
                temp_dir,
                file
            )

            if os.path.isfile(path):
                video_files.append(path)

        if not video_files:

            raise Exception(
                "لم يتم إنشاء ملف الفيديو."
            )

        # اختيار أكبر ملف
        video_file = max(
            video_files,
            key=os.path.getsize
        )

        return (
            video_file,
            temp_dir
        )

    except Exception:

        shutil.rmtree(
            temp_dir,
            ignore_errors=True
        )

        raise


# ==========================================
# أمر /start
# ==========================================

@bot.message_handler(
    commands=["start"]
)
def start(message):

    text = (
        "👋 أهلاً بك في بوت تحميل الفيديوهات!\n\n"

        "🎬 أرسل رابط فيديو من المواقع المدعومة:\n\n"

        "• YouTube\n"
        "• X / Twitter\n"
        "• Instagram\n"
        "• TikTok\n"
        "• Facebook\n"
        "• Reddit\n\n"

        "📥 سأعرض لك الجودات المتاحة."
    )

    bot.send_message(
        message.chat.id,
        text
    )


# ==========================================
# استقبال الروابط
# ==========================================

@bot.message_handler(
    func=lambda message: True
)
def handle_url(message):

    if not message.text:
        return

    url = clean_url(
        message.text
    )

    if not is_supported_url(url):

        bot.reply_to(
            message,
            "❌ الرابط غير مدعوم.\n\n"
            "أرسل رابطًا من المواقع المدعومة."
        )

        return

    processing = bot.reply_to(
        message,
        "⏳ جاري تحليل الرابط..."
    )

    try:

        # استخراج معلومات الفيديو
        info = extract_video_info(
            url
        )

        title = info.get(
            "title",
            "فيديو"
        )

        formats = get_available_formats(
            info
        )

        if not formats:

            bot.edit_message_text(
                "❌ لم أجد جودة فيديو مناسبة لهذا الرابط.",
                message.chat.id,
                processing.message_id
            )

            return

        # إنشاء معرف للطلب
        request_id = uuid.uuid4().hex[:10]

        # تخزين بيانات الطلب
        requests_data[
            request_id
        ] = {
            "url": url,
            "user_id": message.from_user.id,
            "title": title,
        }

        keyboard = types.InlineKeyboardMarkup()

        for fmt in formats:

            quality = fmt["height"]

            callback_data = (
                f"dl:{request_id}:{fmt['id']}"
            )

            button = types.InlineKeyboardButton(
                f"🎬 {quality}p",
                callback_data=callback_data
            )

            keyboard.add(button)

        # زر الإلغاء
        cancel_button = (
            types.InlineKeyboardButton(
                "❌ إلغاء",
                callback_data=f"cancel:{request_id}"
            )
        )

        keyboard.add(
            cancel_button
        )

        safe_title = title[:80]

        text = (
            f"🎬 {safe_title}\n\n"
            "✅ اختر الجودة:"
        )

        bot.edit_message_text(
            text,
            message.chat.id,
            processing.message_id,
            reply_markup=keyboard
        )

    except Exception as e:

        print(
            "INFO ERROR:",
            repr(e)
        )

        bot.edit_message_text(
            "❌ حدث خطأ أثناء تحليل الرابط.\n\n"
            "قد يكون الفيديو غير متاح أو خاصًا "
            "أو يحتاج إلى تسجيل الدخول.",
            message.chat.id,
            processing.message_id
        )


# ==========================================
# التعامل مع أزرار الجودة والإلغاء
# ==========================================

@bot.callback_query_handler(
    func=lambda call: True
)
def handle_callback(call):

    data = call.data

    # ======================================
    # إلغاء
    # ======================================

    if data.startswith(
        "cancel:"
    ):

        request_id = data.split(
            ":",
            1
        )[1]

        requests_data.pop(
            request_id,
            None
        )

        bot.answer_callback_query(
            call.id,
            "تم الإلغاء"
        )

        bot.edit_message_text(
            "❌ تم إلغاء العملية.",
            call.message.chat.id,
            call.message.message_id
        )

        return

    # ======================================
    # تحميل
    # ======================================

    if not data.startswith(
        "dl:"
    ):
        return

    parts = data.split(
        ":",
        2
    )

    if len(parts) != 3:
        return

    request_id = parts[1]
    format_id = parts[2]

    request_info = requests_data.get(
        request_id
    )

    if not request_info:

        bot.answer_callback_query(
            call.id,
            "❌ انتهت صلاحية الطلب."
        )

        return

    # التأكد أن المستخدم هو صاحب الطلب
    if (
        call.from_user.id
        != request_info["user_id"]
    ):

        bot.answer_callback_query(
            call.id,
            "❌ هذا الطلب ليس لك."
        )

        return

    bot.answer_callback_query(
        call.id,
        "⏳ بدأ التحميل..."
    )

    bot.edit_message_text(
        "⏳ جاري تحميل الفيديو...\n\n"
        "📥 انتظر قليلًا...",
        call.message.chat.id,
        call.message.message_id
    )

    # تشغيل التحميل في Thread
    thread = threading.Thread(
        target=process_download,
        args=(
            call,
            request_id,
            format_id
        ),
        daemon=True
    )

    thread.start()


# ==========================================
# تنفيذ التحميل والإرسال
# ==========================================

def process_download(
    call,
    request_id,
    format_id
):

    request_info = requests_data.get(
        request_id
    )

    if not request_info:
        return

    url = request_info["url"]

    temp_dir = None

    # منع تشغيل تحميلات متعددة في نفس الوقت
    with download_lock:

        try:

            # تحميل الفيديو
            video_file, temp_dir = (
                download_video(
                    url,
                    format_id
                )
            )

            file_size = os.path.getsize(
                video_file
            )

            print(
                f"Downloaded: {file_size} bytes"
            )

            # إرسال الفيديو
            with open(
                video_file,
                "rb"
            ) as video:

                bot.send_video(
                    call.message.chat.id,
                    video,
                    caption=(
                        f"🎬 "
                        f"{request_info['title'][:100]}"
                    ),
                    supports_streaming=True,
                    timeout=300
                )

            bot.edit_message_text(
                "✅ تم إرسال الفيديو بنجاح.",
                call.message.chat.id,
                call.message.message_id
            )

        except Exception as e:

            print(
                "DOWNLOAD ERROR:",
                repr(e)
            )

            bot.edit_message_text(
                "❌ فشل تحميل أو إرسال الفيديو.\n\n"
                "قد يكون الفيديو كبيرًا جدًا "
                "أو أن الموقع يمنع الوصول إليه.",
                call.message.chat.id,
                call.message.message_id
            )

        finally:

            # حذف الملفات المؤقتة
            if temp_dir:

                shutil.rmtree(
                    temp_dir,
                    ignore_errors=True
                )

            # حذف الطلب
            requests_data.pop(
                request_id,
                None
            )


# ==========================================
# Telegram Webhook
# ==========================================

@app.route(
    "/webhook",
    methods=["POST"]
)
def webhook():

    try:

        json_string = (
            request.get_data()
            .decode("utf-8")
        )

        update = (
            telebot.types.Update
            .de_json(json_string)
        )

        bot.process_new_updates(
            [update]
        )

        return "OK", 200

    except Exception as e:

        print(
            "WEBHOOK ERROR:",
            repr(e)
        )

        return "ERROR", 500


# ==========================================
# الصفحة الرئيسية
# ==========================================

@app.route("/")
def home():

    return (
        "🤖 Telegram Video Bot is running!"
    )


# ==========================================
# تشغيل التطبيق على Replit
# ==========================================

if __name__ == "__main__":

    port = int(
        os.environ.get(
            "PORT",
            8080
        )
    )

    app.run(
        host="0.0.0.0",
        port=port
    )
