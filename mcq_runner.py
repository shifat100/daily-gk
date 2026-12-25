import os
import json
import requests
import datetime
import calendar
from apify_client import ApifyClient

APIFY_TOKEN = os.getenv("APIFY_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
FB_PAGE_URL = os.getenv("FB_PAGE_URL")

TRACKER_FILE = "tracker.json"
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
    """যে স্লটগুলোর সময় পার হয়ে গেছে কিন্তু এখনো ফেচ হয়নি তা বের করে"""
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
    due = []
    for s in slots:
        if today > s["end"] and s["id"] not in tracker:
            due.append(s)
            
    return due, tracker, year, month_name

def fetch_facebook_posts(start_dt, end_dt):
    print(f"ফেসবুক থেকে পোস্ট আনা হচ্ছে: {start_dt} থেকে {end_dt}...")
    client = ApifyClient(APIFY_TOKEN)
    run_input = {
        "startUrls": [{"url": FB_PAGE_URL}],
        "resultsLimit": 40,
    }
    # Apify Posts Scraper
    run = client.actor("apify/facebook-posts-scraper").call(run_input=run_input)
    
    posts_data = []
    for item in client.dataset(run["defaultDatasetId"]).iterate_items():
        post_time_str = item.get("time")
        if post_time_str:
            try:
                post_date = datetime.datetime.fromisoformat(post_time_str.replace("Z", "+00:00")).date()
                if start_dt <= post_date <= end_dt:
                    text = item.get("text", "")
                    images = item.get("media", [])
                    image_urls = [m.get("url") for m in images if m.get("type") == "image"]
                    posts_data.append({"text": text, "images": image_urls})
            except Exception:
                continue
                
    return posts_data

def process_with_gemini(posts_data, existing_questions):
    prompt = f"""
তুমি একজন সাধারণ জ্ঞান এবং পরীক্ষা বিশেষজ্ঞ। নিচে কিছু ফেসবুক পোস্টের বিবরণ দেওয়া হলো।
এখান থেকে তথ্যবহুল সাধারণ জ্ঞান (GK) MCQ তৈরি করো। কোন প্রশ্ন বাদ দেবে না।

কঠোরভাবে নিচের ফরম্যাট অনুসরণ করো:
**Question**
option1|option2|option3|option4|correctIndex|describe

নিয়মাবলী:
- 0 = প্রথম অপশন, 1 = দ্বিতীয় অপশন, 2 = তৃতীয় অপশন, 3 = চতুর্থ অপশন।
- সঠিক উত্তরের অবস্থান (0, 1, 2, 3) সম্পূর্ণ সুষম ও এলোমেলো (randomly distributed) অবস্থানে বিন্যস্ত হতে হবে।
- এক প্রশ্নের পর অন্য প্রশ্ন শুরুর মাঝখানে কোন ব্ল্যাংকলাইন (Blank line) থাকবে না।
- ডাবল বা ডুপ্লিকেট প্রশ্ন বাদ দেবে।
- শুধুমাত্র কোড ব্লকের মধ্যে উত্তর দেবে।

পূর্ববর্তী কিছু প্রশ্ন (এগুলো বাদ দেবে):
{', '.join(list(existing_questions)[-25:]) if existing_questions else 'কোনো পূর্ববর্তী প্রশ্ন নেই'}

তথ্যসমূহ:
"""
    for idx, p in enumerate(posts_data):
        prompt += f"\nপোস্ট {idx+1}: {p['text']}\nছবি লিংক: {', '.join(p['images'])}\n"

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={GEMINI_API_KEY}"
    response = requests.post(url, json={"contents": [{"parts": [{"text": prompt}]}]})
    result = response.json()
    return result["candidates"][0]["content"]["parts"][0]["text"]

def append_mcqs_to_file(year, month_name, mcq_text):
    year_dir = str(year)
    os.makedirs(year_dir, exist_ok=True)
    file_path = os.path.join(year_dir, f"{month_name}.mcq")
    
    # কোড ব্লক মার্কডাউন দূর করা ও ফাঁকা লাইন ফিল্টার করা
    raw_lines = mcq_text.replace("```text", "").replace("```", "").split("\n")
    clean_lines = [line.strip() for line in raw_lines if line.strip()]
    
    if not clean_lines:
        return
        
    existing_content = ""
    if os.path.exists(file_path):
        with open(file_path, "r", encoding="utf-8") as f:
            existing_content = f.read().strip()
            
    with open(file_path, "a", encoding="utf-8") as f:
        # ফাইল আগে থেকেই থাকলে এবং শেষে নিউলাইন না থাকলে একটি নিউলাইন যোগ করা
        if existing_content:
            f.write("\n")
        f.write("\n".join(clean_lines) + "\n")
        
    print(f"সফলভাবে ফাইলে অ্যাপেন্ড করা হয়েছে: {file_path}")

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
        print(f"\n--- ফেচ করা হচ্ছে: {slot['id']} ({slot['start']} থেকে {slot['end']}) ---")
        existing_questions = get_existing_questions(year, month_name)
        posts = fetch_facebook_posts(slot["start"], slot["end"])
        
        if posts:
            mcq_content = process_with_gemini(posts, existing_questions)
            append_mcqs_to_file(year, month_name, mcq_content)
        else:
            print("কোনো নতুন পোস্ট পাওয়া যায়নি।")
            
        tracker[slot["id"]] = datetime.datetime.now().isoformat()
        save_tracker(tracker)
        
    print("\nপ্রসেস সফলভাবে সমাপ্ত হয়েছে!")
