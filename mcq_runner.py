import os
import json
import requests
import datetime
import calendar
from apify_client import ApifyClient

# এনভায়রনমেন্ট ভ্যারিয়েবল থেকে Keys সংগ্রহ
APIFY_TOKEN = os.getenv("APIFY_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
FB_PAGE_URL = os.getenv("FB_PAGE_URL")

TRACKER_FILE = "tracker.json"
# ছোট হাতের অক্ষরের মাসের নাম (যেমন: dec.mcq, jan.mcq)
MONTH_NAMES = ["jan", "feb", "mar", "apr", "may", "jun", 
               "jul", "aug", "sep", "oct", "nov", "dec"]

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
    """যে স্লটগুলোর সময় পার হয়ে গেছে কিন্তু এখনো ফাইলে যুক্ত হয়নি তা বের করা"""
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

def extract_post_date(item):
    """Apify-এর বিভিন্ন টাইমস্ট্যাম্প ফরম্যাট থেকে সঠিক তারিখ পার্স করা"""
    for key in ["time", "date", "createdAt", "timestamp", "publishedAt"]:
        val = item.get(key)
        if not val:
            continue
        if isinstance(val, (int, float)):
            return datetime.datetime.fromtimestamp(val, tz=datetime.timezone.utc).date()
        if isinstance(val, str):
            try:
                return datetime.datetime.fromisoformat(val.replace("Z", "+00:00")).date()
            except Exception:
                pass
            for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
                try:
                    return datetime.datetime.strptime(val[:19], fmt).date()
                except Exception:
                    pass
    return None

def fetch_facebook_posts(start_dt, end_dt):
    print(f"\n🔍 পেজ স্ক্র্যাপ করা হচ্ছে: {FB_PAGE_URL}")
    print(f"📅 তারিখ ফিল্টার: {start_dt} থেকে {end_dt}")
    
    client = ApifyClient(APIFY_TOKEN)
    run_input = {
        "startUrls": [{"url": FB_PAGE_URL}],
        "resultsLimit": 50,
    }
    
    try:
        run = client.actor("apify/facebook-posts-scraper").call(run_input=run_input)
    except Exception as e:
        print(f"❌ Apify রান করতে সমস্যা হয়েছে: {e}")
        return []

    posts_data = []
    scraped_count = 0
    
    for item in client.dataset(run["defaultDatasetId"]).iterate_items():
        scraped_count += 1
        post_date = extract_post_date(item)
        
        # টেক্সট ফিল্ড যাচাই
        text = item.get("text") or item.get("postText") or item.get("caption") or ""
        
        # ছবির লিংক যাচাই
        images = []
        if isinstance(item.get("images"), list):
            images.extend([img if isinstance(img, str) else img.get("url", "") for img in item["images"]])
        if isinstance(item.get("media"), list):
            images.extend([m.get("url", "") for m in item["media"] if isinstance(m, dict) and m.get("type") == "image"])
            
        if post_date and (start_dt <= post_date <= end_dt):
            if text or images:
                posts_data.append({"text": text, "images": [url for url in images if url]})

    print(f"📊 মোট স্ক্র্যাপকৃত পোস্ট: {scraped_count} টি")
    print(f"✅ নির্বাচিত তারিখের পোস্ট পাওয়া গেছে: {len(posts_data)} টি")
    return posts_data

def process_with_gemini(posts_data, existing_questions):
    prompt = f"""
তুমি একজন সাধারণ জ্ঞান এবং পরীক্ষা বিশেষজ্ঞ। নিচে কিছু ফেসবুক পোস্ট ও ছবির বিবরণ দেওয়া হলো।
এখান থেকে তথ্যবহুল সাধারণ জ্ঞান (GK) MCQ তৈরি করো। কোন প্রশ্ন বাদ দেবে না।

কঠোরভাবে নিচের ফরম্যাট অনুসরণ করো:
**Question**
option1|option2|option3|option4|correctIndex|describe

নিয়মাবলী:
- 0 = প্রথম অপশন, 1 = দ্বিতীয় অপশন, 2 = তৃতীয় অপশন, 3 = চতুর্থ অপশন।
- সঠিক উত্তরের অবস্থান (0, 1, 2, 3) সম্পূর্ণ সুষম ও এলোমেলো (randomly distributed) অবস্থানে বিন্যস্ত হতে হবে।
- এক প্রশ্নের পর অন্য প্রশ্ন শুরুর মাঝখানে কোন ব্ল্যাংকলাইন (Blank line) থাকবে না।
- ডাবল বা ডুপ্লিকেট প্রশ্ন বাদ দেবে।
- শুধুমাত্র কোড ব্লকের মধ্যে টেক্সট আকারে আউটপুট দাও।

পূর্বে উপস্থিত কিছু প্রশ্ন (এগুলো বাদ দেবে):
{', '.join(list(existing_questions)[-30:]) if existing_questions else 'কোনো পূর্ববর্তী প্রশ্ন নেই'}

তথ্যসমূহ:
"""
    for idx, p in enumerate(posts_data):
        prompt += f"\nপোস্ট {idx+1}: {p['text']}\nছবি: {', '.join(p['images'])}\n"

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={GEMINI_API_KEY}"
    response = requests.post(url, json={"contents": [{"parts": [{"text": prompt}]}]})
    
    res_data = response.json()
    if "candidates" in res_data and res_data["candidates"]:
        return res_data["candidates"][0]["content"]["parts"][0]["text"]
    return ""

def append_mcqs_to_file(year, month_name, mcq_text):
    year_dir = str(year)
    os.makedirs(year_dir, exist_ok=True)
    file_path = os.path.join(year_dir, f"{month_name}.mcq")
    
    raw_lines = mcq_text.replace("```text", "").replace("```", "").split("\n")
    clean_lines = [line.strip() for line in raw_lines if line.strip()]
    
    if not clean_lines:
        print("⚠️ নতুন যোগ করার মতো কোনো MCQ পাওয়া যায়নি।")
        return False
        
    existing_content = ""
    if os.path.exists(file_path):
        with open(file_path, "r", encoding="utf-8") as f:
            existing_content = f.read().strip()
            
    with open(file_path, "a", encoding="utf-8") as f:
        # আগের কনটেন্ট থাকলে এবং শেষে নিউলাইন না থাকলে নতুন লাইন দেওয়া
        if existing_content:
            f.write("\n")
        f.write("\n".join(clean_lines) + "\n")
        
    print(f"🎉 সফলভাবে ফাইলে {len(clean_lines)//2} টি নতুন প্রশ্ন যুক্ত হয়েছে: {file_path}")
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
        
    for slot in due_slots:
        print(f"\n==========================================")
        print(f"প্রসেসিং শুরু: {slot['id']}")
        print(f"==========================================")
        
        existing_questions = get_existing_questions(year, month_name)
        posts = fetch_facebook_posts(slot["start"], slot["end"])
        
        if posts:
            print("Gemini দিয়ে MCQ তৈরি করা হচ্ছে...")
            mcq_content = process_with_gemini(posts, existing_questions)
            success = append_mcqs_to_file(year, month_name, mcq_content)
            
            # শুধুমাত্র ফাইলে সফলভাবে লেখা হলে ট্র্যাকার আপডেট হবে
            if success:
                tracker[slot["id"]] = datetime.datetime.now().isoformat()
                save_tracker(tracker)
                print(f"✅ {slot['id']} স্লটের ট্র্যাকার আপডেট সম্পন্ন!")
        else:
            print(f"⚠️ {slot['id']} এর জন্য কোনো পোস্ট পাওয়া যায়নি। ট্র্যাকার আপডেট করা হলো না যাতে পরের বার আবার চেষ্টা করতে পারে।")
            
    print("\nসব কাজ সফলভাবে শেষ হয়েছে!")
