import os
import re
import io
import time
import json
import zipfile
import base64
import requests
import datetime
import calendar

try:
    from PIL import Image
except ImportError:
    Image = None

from apify_client import ApifyClient

APIFY_TOKEN = os.getenv("APIFY_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
FB_PAGE_URL = os.getenv("FB_PAGE_URL")

# আপনার উল্লেখিত বর্তমানে কার্যকর লেটেস্ট মডেলসমূহ
CANDIDATE_MODELS = ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-flash-latest"]

TRACKER_FILE = "tracker.json"
ARCHIVE_DIR = "scraped_archives"
os.makedirs(ARCHIVE_DIR, exist_ok=True)

MONTH_NAMES = ["jan", "feb", "mar", "apr", "may", "jun", 
               "jul", "aug", "sep", "oct", "nov", "dec"]

MONTHS_MAP = {
    'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'may': 5, 'jun': 6,
    'jul': 7, 'aug': 8, 'sep': 9, 'oct': 10, 'nov': 11, 'dec': 12
}

PROMO_KEYWORDS = [
    "অর্ডার করুন", "বইটি অর্ডার", "অর্ডার করতে", "কুরিয়ার", "কুরিয়ার", 
    "ডেলিভারি চার্জ", "ক্যাশ অন ডেলিভারি", "বইটির মূল্য", "হোয়াটসঅ্যাপ", 
    "whatsapp", "বইটি সংগ্রহ করুন", "বইটি কিনতে", "ইনবক্সে মেসেজ দিন", "প্লিজ"
]

def load_tracker():
    if os.path.exists(TRACKER_FILE):
        try:
            with open(TRACKER_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_tracker(tracker):
    with open(TRACKER_FILE, "w", encoding="utf-8") as f:
        json.dump(tracker, f, indent=2)

def get_due_slots():
    today = datetime.date.today()
    year = today.year
    month = today.month
    month_name = MONTH_NAMES[month - 1]
    _, last_day = calendar.monthrange(year, month)
    
    slots = [
        {"id": f"{year}_{month_name}_slot1", "start": datetime.date(year, month, 1), "end": datetime.date(year, month, 7)},
        {"id": f"{year}_{month_name}_slot2", "start": datetime.date(year, month, 8), "end": datetime.date(year, month, 15)},
        {"id": f"{year}_{month_name}_slot3", "start": datetime.date(year, month, 16), "end": datetime.date(year, month, 21)},
        {"id": f"{year}_{month_name}_slot4", "start": datetime.date(year, month, 22), "end": datetime.date(year, month, last_day)},
    ]
    
    tracker = load_tracker()
    due = [s for s in slots if today > s["end"] and s["id"] not in tracker]
    return due, tracker, year, month_name

def extract_post_date(item, current_year):
    for key in ["time", "timeText", "date", "createdAt", "timestamp", "publishedAt"]:
        val = item.get(key)
        if not val:
            continue
        if isinstance(val, (int, float)):
            try:
                ts = val / 1000 if val > 1e11 else val
                return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).date()
            except Exception:
                pass

        val_str = str(val).strip()
        if val_str.isdigit():
            try:
                ts = float(val_str)
                ts = ts / 1000 if ts > 1e11 else ts
                return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).date()
            except Exception:
                pass

        m = re.search(r'(\d{4})[-/](\d{1,2})[-/](\d{1,2})', val_str)
        if m:
            try:
                return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except Exception:
                pass

        m_txt = re.search(r'([A-Za-z]+)\s+(\d{1,2})(?:[,\s]+(\d{4}))?', val_str)
        if m_txt:
            mon_str = m_txt.group(1)[:3].lower()
            if mon_str in MONTHS_MAP:
                mon = MONTHS_MAP[mon_str]
                day = int(m_txt.group(2))
                yr = int(m_txt.group(3)) if m_txt.group(3) else current_year
                try:
                    return datetime.date(yr, mon, day)
                except Exception:
                    pass
    return None

def download_and_prepare_image(url):
    try:
        resp = requests.get(url, timeout=10)
        if resp.status_code == 200:
            content = resp.content
            if len(content) < 1.5 * 1024 * 1024 or Image is None:
                return {
                    "inline_data": {
                        "mime_type": "image/jpeg",
                        "data": base64.b64encode(content).decode("utf-8")
                    }
                }
            
            img = Image.open(io.BytesIO(content))
            if img.mode != 'RGB':
                img = img.convert('RGB')
            if img.width > 1000:
                ratio = 1000.0 / img.width
                img = img.resize((1000, int(img.height * ratio)), Image.Resampling.LANCZOS)
            
            output = io.BytesIO()
            img.save(output, format='JPEG', quality=85)
            return {
                "inline_data": {
                    "mime_type": "image/jpeg",
                    "data": base64.b64encode(output.getvalue()).decode("utf-8")
                }
            }
    except Exception as e:
        print(f"    ⚠️ ছবি লোড সমস্যা: {e}")
    return None

def save_scraped_posts_to_zip(scraped_items, year, month_name):
    zip_path = os.path.join(ARCHIVE_DIR, f"scraped_posts_{year}_{month_name}.zip")
    json_filename = f"raw_posts_{year}_{month_name}.json"
    
    clean_data = []
    for item in scraped_items:
        clean_data.append({
            "text": item.get("text") or "",
            "date": str(item.get("date", "")),
            "images": item.get("images", [])
        })
        
    json_str = json.dumps(clean_data, ensure_ascii=False, indent=2)
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
        zipf.writestr(json_filename, json_str)
        
    print(f"📦 স্ক্র্যাপকৃত পোস্টের ZIP ফাইল প্রস্তুত: {zip_path}")

def fetch_all_recent_posts(earliest_date, year, month_name):
    print(f"\n🔍 পেজ স্ক্র্যাপ শুরু: {FB_PAGE_URL}")
    print(f"📅 ন্যূনতম তারিখ: {earliest_date}")
    
    client = ApifyClient(APIFY_TOKEN)
    run_input = {
        "startUrls": [{"url": FB_PAGE_URL}],
        "resultsLimit": 250, # বাড়িয়ে ২৫০ করা হয়েছে যাতে ৮ ডিসেম্বরে পৌঁছাতে পারে
        "onlyPostsNewerThan": str(earliest_date)
    }
    
    try:
        run = client.actor("apify/facebook-posts-scraper").call(run_input=run_input)
    except Exception as e:
        print(f"❌ Apify সমস্যা: {e}")
        return []

    posts_data = []
    scraped_items = list(client.dataset(run["defaultDatasetId"]).iterate_items())
    print(f"📊 মোট স্ক্র্যাপকৃত পোস্ট: {len(scraped_items)} টি")
    
    current_year = datetime.date.today().year

    for item in scraped_items:
        if item.get("video") or item.get("postType") == "video":
            continue
        media = item.get("media", [])
        if any(isinstance(m, dict) and m.get("type") == "video" for m in media):
            continue

        text = item.get("text") or item.get("postText") or item.get("caption") or ""
        
        is_promo = any(kw in text for kw in PROMO_KEYWORDS)
        if is_promo and len(text.strip()) < 100 and not item.get("images"):
            continue

        post_date = extract_post_date(item, current_year)
        
        images = []
        if isinstance(item.get("images"), list):
            images.extend([img if isinstance(img, str) else img.get("url", "") for img in item["images"]])
        if isinstance(media, list):
            images.extend([m.get("url", "") for m in media if isinstance(m, dict) and m.get("type") == "image"])
            
        valid_images = [u for u in images if u]

        if post_date and (text or valid_images):
            posts_data.append({"date": post_date, "text": text, "images": valid_images})

    if posts_data:
        save_scraped_posts_to_zip(posts_data, year, month_name)

    return posts_data

def call_gemini_smart(parts):
    for model_name in CANDIDATE_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={GEMINI_API_KEY}"
        
        for attempt in range(1, 4):
            try:
                response = requests.post(url, json={"contents": [{"parts": parts}]}, timeout=45)
                
                if response.status_code == 200:
                    res_data = response.json()
                    if "candidates" in res_data and res_data["candidates"]:
                        cand = res_data["candidates"][0]
                        if "content" in cand and "parts" in cand["content"]:
                            return cand["content"]["parts"][0].get("text", "")
                    return ""
                
                # 429 আসলে ২৫ সেকেন্ড বিরতি
                if response.status_code in [429, 503]:
                    print(f"    ⏳ রেট লিমিট বা ব্যস্ততা ({response.status_code})। ২৫ সেকেন্ড বিরতি দেওয়া হচ্ছে ({model_name})...")
                    time.sleep(25)
                    continue
                else:
                    break # অন্য কোনো এরর হলে পরের মডেলে যাবে
            except Exception as e:
                time.sleep(5)
                
    return ""

def process_single_batch(batch_posts, existing_questions):
    prompt_text = f"""
তুমি একজন সাধারণ জ্ঞান এবং পরীক্ষা বিশেষজ্ঞ। নিচে কিছু ফেসবুক পোস্টের ক্যাপশন এবং প্রয়োজনীয় ছবি দেওয়া হলো।

কঠোর ফিল্টারিং নির্দেশাবলী:
১. ছবির লেখা পড়া: যদি কোনো পোস্টে শুধু ছবি থাকে, তবে ছবির ভেতরের লেখা পড়ে তথ্যবহুল MCQ তৈরি করো।
২. বই বিক্রির বিজ্ঞাপন বর্জন: বইয়ের প্রচ্ছদ বা অর্ডার করার প্রচার সম্পূর্ণ বাদ (Skip) দেবে।
৩. খাঁটি সাধারণ জ্ঞান (GK): কেবল বাংলাদেশ ও আন্তর্জাতিক বিষয়াবলি, ইতিহাস, বিজ্ঞান, সাম্প্রতিক তথ্য থেকেই প্রশ্ন করবে।
৪. কোনো তথ্য ডুপ্লিকেট করবে না।

কঠোর ফরম্যাট:
**Question**
option1|option2|option3|option4|correctIndex|describe

নিয়মাবলী:
- 0 = ১ম অপশন, 1 = ২য় অপশন, 2 = ৩য় অপশন, 3 = ৪র্থ অপশন।
- সঠিক উত্তরের অবস্থান (0, 1, 2, 3) সম্পূর্ণ সুষম ও এলোমেলো (Randomly distributed) হতে হবে।
- এক প্রশ্নের পর অন্য প্রশ্ন শুরুর মাঝখানে কোন ব্ল্যাংকলাইন (Blank line) থাকবে না।
- ডাবল বা ডুপ্লিকেট প্রশ্ন বাদ দেবে।
- শুধুমাত্র কোড ব্লকের ভেতর উত্তর দাও।

পূর্বে উপস্থিত প্রশ্ন (এগুলো বাদ দেবে):
{', '.join(list(existing_questions)[-30:]) if existing_questions else 'কোনো পূর্ববর্তী প্রশ্ন নেই'}
"""
    parts = [{"text": prompt_text}]

    for idx, p in enumerate(batch_posts):
        text_content = p['text'].strip()
        parts.append({"text": f"\n\n--- [পোস্ট {idx+1}] ---\nক্যাপশন: {text_content}"})
        
        # স্মার্ট রুল: যদি টেক্সট ৫০ অক্ষরের কম থাকে এবং ছবি থাকে, কেবল তখনই ছবিটি পাঠানো হবে
        if len(text_content) < 50 and p["images"]:
            img_part = download_and_prepare_image(p["images"][0])
            if img_part:
                parts.append(img_part)

    return call_gemini_smart(parts)

def process_with_gemini(posts, existing_questions):
    batch_size = 7  # ৭টি করে পোস্ট যাওয়ায় মোট ব্যাচ হবে মাত্র ৭-৮টি!
    all_results = []
    total_posts = len(posts)
    total_batches = (total_posts + batch_size - 1) // batch_size
    
    print(f"📦 মোট {total_posts}টি পোস্ট {total_batches}টি দ্রুতগতির ব্যাচে পাঠানো হচ্ছে...")
    
    for i in range(0, total_posts, batch_size):
        batch = posts[i:i + batch_size]
        batch_num = (i // batch_size) + 1
        print(f"  ⚡ ব্যাচ {batch_num}/{total_batches} প্রসেস হচ্ছে ({len(batch)}টি পোস্ট)...")
        res = process_single_batch(batch, existing_questions)
        if res:
            all_results.append(res)
            
        # প্রতি ব্যাচের মাঝে ৫ সেকেন্ড বিরতি (15 RPM এর নিরাপদ সীমার মধ্যে)
        time.sleep(5)
            
    return "\n".join(all_results)

def append_mcqs_to_file(year, month_name, mcq_text):
    year_dir = str(year)
    os.makedirs(year_dir, exist_ok=True)
    file_path = os.path.join(year_dir, f"{month_name}.mcq")
    
    raw_lines = mcq_text.replace("```text", "").replace("```", "").split("\n")
    clean_lines = [line.strip() for line in raw_lines if line.strip()]
    
    if not clean_lines:
        return False
        
    existing_content = ""
    if os.path.exists(file_path):
        with open(file_path, "r", encoding="utf-8") as f:
            existing_content = f.read().strip()
            
    with open(file_path, "a", encoding="utf-8") as f:
        if existing_content:
            f.write("\n")
        f.write("\n".join(clean_lines) + "\n")
        
    total_q = len(clean_lines) // 2
    print(f"🎉 সফলভাবে ফাইলে {total_q} টি নতুন MCQ যুক্ত হয়েছে: {file_path}")
    return True

def get_existing_questions(year, month_name):
    file_path = os.path.join(str(year), f"{month_name}.mcq")
    questions = set()
    if os.path.exists(file_path):
        with open(file_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("**"):
                    questions.add(line.strip())
    return questions

if __name__ == "__main__":
    due_slots, tracker, year, month_name = get_due_slots()
    
    if not due_slots:
        print("ফেচ করার মতো কোনো পেন্ডিং স্লট নেই।")
        exit(0)
        
    earliest_date = min(s["start"] for s in due_slots)
    all_scraped_posts = fetch_all_recent_posts(earliest_date, year, month_name)
    
    for slot in due_slots:
        print(f"\n==========================================")
        print(f"প্রসেসিং শুরু: {slot['id']} ({slot['start']} থেকে {slot['end']})")
        print(f"==========================================")
        
        matching_posts = [p for p in all_scraped_posts if slot["start"] <= p["date"] <= slot["end"]]
        print(f"✅ এই স্লটের জন্য নির্বাচিত পোস্ট: {len(matching_posts)} টি")
        
        if matching_posts:
            existing_questions = get_existing_questions(year, month_name)
            mcq_content = process_with_gemini(matching_posts, existing_questions)
            success = append_mcqs_to_file(year, month_name, mcq_content)
            
            if success:
                tracker[slot["id"]] = datetime.datetime.now().isoformat()
                save_tracker(tracker)
                print(f"✅ {slot['id']} স্লট সফলভাবে সম্পন্ন ও সেভ হয়েছে!")
            else:
                print(f"⚠️ {slot['id']} এর MCQ তৈরি হয়নি বা কোনো জিকে পাওয়া যায়নি।")
        else:
            print(f"⚠️ {slot['id']} স্লটের জন্য পোস্ট পাওয়া যায়নি।")

    print("\nসব প্রসেস সম্পন্ন হয়েছে!")
