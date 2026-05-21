import os
import requests, pandas as pd, time

BOT_ID = "627837993971505"
TOKEN = os.getenv("WORKGPT_TOKEN", "")
if not TOKEN:
    raise RuntimeError("Missing WORKGPT_TOKEN environment variable")

HEADERS = {
    "Authorization": f"Bearer {TOKEN}",
    "Accept": "application/json",
}

# 1️⃣ Lấy danh sách user_id và messages
all_users = []
all_msgs = []
for page in range(1, 20):  # crawl 5 trang = 100 người
    url = f"https://api.workgpt.ai/ai/all/users?uids=[\"{BOT_ID}\"]&page={page}"
    try:
        r = requests.get(url, headers=HEADERS, timeout=30)
        r.raise_for_status()
        js = r.json()
        
        # Xử lý cấu trúc response từ API WorkGPT
        users = []
        page_messages = []
        
        if "data" in js:
            data = js["data"]
            # API trả về {"data": {"messages": [...]}} - lấy messages
            if isinstance(data, dict) and "messages" in data:
                messages = data["messages"]
                page_messages = messages  # Lưu messages của page này
                
                # Lấy unique user_ids từ messages
                user_ids = set()
                for msg in messages:
                    if "receiver_id" in msg and msg["receiver_id"] != BOT_ID:
                        user_ids.add(msg["receiver_id"])
                    if "sender_id" in msg and msg["sender_id"] != BOT_ID:
                        user_ids.add(msg["sender_id"])
                users = list(user_ids)
            # Hoặc data có thể là list trực tiếp
            elif isinstance(data, list):
                users = data
        
        # Lưu messages của page này vào all_msgs
        if page_messages:
            all_msgs.extend(page_messages)
        
        if not users:
            print(f"Page {page}: Không tìm thấy users trong response")
            break
        
        # Debug: In ra cấu trúc dữ liệu để kiểm tra
        print(f"Page {page} - Số users: {len(users)}")
        if users:
            print(f"Ví dụ user đầu tiên: {users[0]} (type: {type(users[0])})")
            
            # Kiểm tra tất cả items trong list
            types_count = {}
            for item in users:
                item_type = type(item).__name__
                types_count[item_type] = types_count.get(item_type, 0) + 1
            print(f"Types distribution: {types_count}")
        
        all_users += users
        time.sleep(0.5)
        
    except requests.exceptions.HTTPError as e:
        if e.response.status_code == 401:
            print("❌ Lỗi 401: Token không hợp lệ hoặc đã hết hạn")
            break
        else:
            print(f"❌ HTTP Error {e.response.status_code}: {e}")
            break
    except Exception as e:
        print(f"❌ Lỗi khi lấy page {page}: {e}")
        break

print(f"✅ Lấy {len(all_users)} người từ WorkGPT")

# 1.5️⃣ Lấy thông tin tags (optional)
print("\n🏷️ Lấy thông tin tags...")
try:
    tags_url = f"https://api.workgpt.ai/ai/users/tag/listtag?botId={BOT_ID}"
    r = requests.get(tags_url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    tags_data = r.json()
    
    if "data" in tags_data and isinstance(tags_data["data"], list):
        tags = tags_data["data"]
        print(f"✅ Lấy được {len(tags)} tags")
        for tag in tags:
            print(f"  - {tag.get('tag_name', 'N/A')} ({tag.get('color', 'N/A')})")
    else:
        print("ℹ️ Không có tags hoặc cấu trúc không đúng")
        
except Exception as e:
    print(f"⚠️ Lỗi lấy tags: {e}")

# 2️⃣ Xử lý messages đã lấy được từ API chính
print(f"🔄 Đã lấy được {len(all_msgs)} tin nhắn từ API chính")

# Thêm thông tin user_id vào mỗi message và phân biệt bot/người dùng
for msg in all_msgs:
    # Xác định user_id của cuộc hội thoại
    if "receiver_id" in msg and msg["receiver_id"] != BOT_ID:
        msg["chat_user_id"] = msg["receiver_id"]
    elif "sender_id" in msg and msg["sender_id"] != BOT_ID:
        msg["chat_user_id"] = msg["sender_id"]
    
    # Phân biệt rõ ràng bot và người dùng
    if msg["sender_id"] == BOT_ID:
        msg["sender_role"] = "BOT"
        msg["sender_name"] = "WorkGPT Bot"
    else:
        msg["sender_role"] = "CUSTOMER"
        msg["sender_name"] = "Khách hàng"
    
    if msg["receiver_id"] == BOT_ID:
        msg["receiver_role"] = "BOT"
        msg["receiver_name"] = "WorkGPT Bot"
    else:
        msg["receiver_role"] = "CUSTOMER"
        msg["receiver_name"] = "Khách hàng"

print(f"🔄 Đã xử lý {len(all_msgs)} tin nhắn với thông tin phân biệt bot/người dùng")

# 3️⃣ Xuất ra Excel
print(f"\n📊 Tổng kết:")
print(f"- Tổng số users đã crawl: {len(all_users)}")
print(f"- Tổng số tin nhắn: {len(all_msgs)}")

if not all_msgs:
    print("❌ Không có dữ liệu hội thoại nào!")
else:
    df = pd.DataFrame(all_msgs)
    
    # Xử lý thời gian
    if "time" in df.columns:
        df["time"] = pd.to_datetime(df["time"], errors="coerce", utc=True)
        df["time_vietnam"] = df["time"].dt.tz_convert("Asia/Ho_Chi_Minh").dt.tz_localize(None)
        # Đảm bảo timezone-naive cho Excel
        df["time"] = df["time"].dt.tz_localize(None)
    
    # Thông tin sender/receiver đã được xử lý ở trên
    
    # Thống kê
    if "sender_role" in df.columns:
        role_counts = df["sender_role"].value_counts()
        print(f"- Tin nhắn từ BOT: {role_counts.get('BOT', 0)}")
        print(f"- Tin nhắn từ CUSTOMER: {role_counts.get('CUSTOMER', 0)}")
        
        # Thống kê theo cuộc hội thoại
        if "chat_user_id" in df.columns:
            conversation_counts = df.groupby("chat_user_id").size()
            print(f"- Số cuộc hội thoại: {len(conversation_counts)}")
            print(f"- Tin nhắn trung bình/cuộc hội thoại: {conversation_counts.mean():.1f}")
            
            # Hiển thị ví dụ cuộc hội thoại
            if len(conversation_counts) > 0:
                # Lấy cuộc hội thoại có nhiều tin nhắn nhất
                most_active_user = conversation_counts.idxmax()
                example_conversation = df[df["chat_user_id"] == most_active_user].sort_values("time")
                print(f"\n💬 Ví dụ cuộc hội thoại với user {most_active_user} ({len(example_conversation)} tin nhắn):")
                for _, msg in example_conversation.head(5).iterrows():
                    sender = "🤖 BOT" if msg["sender_role"] == "BOT" else "👤 KHÁCH"
                    content = msg["content"][:50] + "..." if len(str(msg["content"])) > 50 else msg["content"]
                    print(f"  {sender}: {content}")
                if len(example_conversation) > 5:
                    print(f"  ... và {len(example_conversation) - 5} tin nhắn khác")
    
    # Lưu file
    import datetime
    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"workgpt_bulk_export_{timestamp}.xlsx"
    df.to_excel(filename, index=False)
    print(f"📦 Đã lưu file {filename}")
    print(f"📋 Số cột: {len(df.columns)}")
    print(f"📋 Các cột: {list(df.columns)}")
