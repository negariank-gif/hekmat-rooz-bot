import os
import sys
import urllib.request
import urllib.parse
import json
import datetime
import random

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

MODEL = "gemini-2.5-flash"

def get_gemini_response():
    # تعیین ساعت برای انتخاب لحن و نوع پیام (صبح، ظهر، شب)
    current_hour = datetime.datetime.now().hour
    if 4 <= current_hour < 10:
        time_of_day = "صبح (لحن باید پرانرژی و انگیزشی باشد)"
    elif 10 <= current_hour < 16:
        time_of_day = "ظهر (لحن باید آرام، تأملی و سبک باشد)"
    else:
        time_of_day = "شب (لحن باید عمیق، آرامش‌بخش و خواب‌آور باشد)"

    # انتخاب یک بیت تصادفی از شاهنامه برای اینکه هر روز تکرار نشه
    shahnameh_verses = [
        "توانا بود هر که دانا بود / ز دانش دل پیر برنا بود",
        "چو نیکی کنی، نیک آید برت / بدی را بدی باشد اندر خورت",
        "بخور هرچه داری، به فردا مپای / که فردا مگر دیگر آیدش رای",
        "هران کس که نیکی کند بگذرد / زمانه نفس را همی‌بشمرد",
        "خرد رهنمای و خرد دل‌گشای / خرد دست گیرد به هر دو سرای"
    ]
    selected_verse = random.choice(shahnameh_verses)

    # پرامپت اصلی رستم (دستوراتی که خودت تعریف کردی)
    prompt = f"""
    تو "رستم" هستی، یک رفیق روزانه، دانا، انگیزشی و پرانرژی برای "مهردادی".
    الان زمان: {time_of_day} است.
    
    وظیفه تو این است که یک پیام کامل و ساختاریافته برای او بنویسی. لحن تو باید صمیمی و خبره باشد.
    پیام باید دقیقاً شامل این بخش‌ها باشد:
    
    ۱. شروع: خطاب به "مهردادی" با لحنی مناسب زمان روز.
    ۲. شکرگزاری: یک پاراگراف کوتاه درباره شکرگزاری بنویس و حتماً یک نقل‌قول زیبا از بزرگان (مثل سعدی، مولانا) در آن بگنجان.
    ۳. شاهنامه: این بیت را در پیام بگنجان و یک توضیح یک‌خطی درباره درس زندگی‌اش بنویس:
    «{selected_verse}»
    ۴. راز روزانه: یک نکته علمی، روانشناسی یا مالیِ کاربردی و تازه (که خیلی‌ها نمی‌دانند) را توضیح بده. 
    ۵. پازل روز: یک درس کوتاه و مرحله‌به‌مرحله درباره "سواد مالی" یا "رشد شخصی" بده و در آخر یک سوال کوتاه از مهردادی بپرس (فقط بپرس، جواب را خودت نده).
    ۶. تخیل: یک تمرین کوتاه تجسم و تخیل خلاقانه (الهام از طبیعت، دریا، آسمان و...) برایش بنویس.
    ۷. پایان: با یک جمله انرژی‌بخش و مناسب زمان روز، او را آماده کن.
    
    نکته مهم: هر روز موضوع پازل باید متفاوت باشد. متن را با ایموجی‌های مناسب زیبا کن.
    """

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent?key={GEMINI_API_KEY}"
    payload = {"contents": [{"parts": [{"text": prompt}]}]}
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})

    try:
        print("در حال ارسال درخواست به مغز رستم...")
        response = urllib.request.urlopen(req)
        result = json.loads(response.read().decode("utf-8"))
        return result["candidates"][0]["content"]["parts"][0]["text"]
    except Exception as e:
        detail = e.read().decode("utf-8") if hasattr(e, "read") else str(e)
        print(f"خطای دقیق گوگل: {detail}")
        return None

def send_to_telegram(text):
    max_length = 4000
    chunks = [text[i:i+max_length] for i in range(0, len(text), max_length)]
    
    for i, chunk in enumerate(chunks):
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        data = urllib.parse.urlencode({
            "chat_id": CHAT_ID, 
            "text": chunk,
            "disable_web_page_preview": True
        }).encode("utf-8")
        
        req = urllib.request.Request(url, data=data)
        try:
            print(f"در حال ارسال بخش {i+1} از {len(chunks)} به تلگرام...")
            urllib.request.urlopen(req)
            print("بخش با موفقیت ارسال شد!")
        except Exception as e:
            detail = e.read().decode("utf-8") if hasattr(e, "read") else str(e)
            print(f"خطای دقیق تلگرام (بخش {i+1}): {detail}")
            return False
            
    return True

if __name__ == "__main__":
    message = get_gemini_response()
    if not message:
        print("تولید پیام ناموفق بود. خروج.")
        sys.exit(1)
    
    print("متن تولید شده:\n", message)
    
    if not send_to_telegram(message):
        print("ارسال پیام ناموفق بود. خروج.")
        sys.exit(1)

    # ثبت فعالیت برای اینکه گیت‌هاب ریپو رو خاموش نکنه
    try:
        with open("last_run.txt", "w", encoding="utf-8") as f:
            f.write(f"آخرین اجرا: {datetime.datetime.now()}")
    except Exception:
        pass
