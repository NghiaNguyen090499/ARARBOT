import os
import requests, pandas as pd, time
from datetime import datetime

# ==== CONFIG ====
BOT_ID   = "627837993971505"                 # page_id/bot_id
TOKEN    = os.getenv("WORKGPT_TOKEN", "")    # Bearer token hợp lệ (JWT)
if not TOKEN:
    raise RuntimeError("Missing WORKGPT_TOKEN environment variable")
USER_PAGES = 20                                # crawl 5 trang user (mỗi trang ~20 user) => ~100 user
SLEEP    = 0.4                                # nghỉ giữa các request
MSG_LIMIT = 100                               # lấy 100 tin / user (nếu API hỗ trợ ?limit=)

HEADERS = {
    "Authorization": f"Bearer {TOKEN}",
    "Accept": "application/json",
}

def fetch_users(bot_id: str, pages: int):
    """Trả về list user_id (chuẩn hoá về chuỗi)."""
    user_ids = []
    for page in range(1, pages + 1):
        url = f'https://api.workgpt.ai/ai/all/users?uids=["{bot_id}"]&page={page}'
        
        r = requests.get(url, headers=HEADERS, timeout=30)
        r.raise_for_status()
        js = r.json()

        # Lấy users từ data.users
        users_data = js.get("data", {}).get("users", {})
        if not users_data:
            break

        # Lấy uid từ mỗi user object
        for user_id, user_info in users_data.items():
            if isinstance(user_info, dict) and "uid" in user_info:
                user_ids.append(str(user_info["uid"]))
        
        time.sleep(SLEEP)
    return list(dict.fromkeys(user_ids))  # bỏ trùng, giữ thứ tự

def fetch_messages(bot_id: str, user_id: str, limit: int = None):
    """
    Lấy chi tiết hội thoại 1 user.
    Sử dụng API endpoint /ai/chat với pagination.
    """
    base_url = "https://api.workgpt.ai/ai/chat"
    params = f"sender_id={bot_id}&receiver_id={user_id}&page=0"
    url = f"{base_url}?{params}"

    try:
        r = requests.get(url, headers=HEADERS, timeout=60)
        r.raise_for_status()
        js = r.json()
        
        # Parse response theo cấu trúc mới
        if js.get("code") == 200:
            rows = js.get("data", [])
        else:
            print(f"⚠️ API trả về lỗi cho {user_id}: {js.get('message', 'Unknown error')}")
            return []
            
    except requests.exceptions.RequestException as e:
        print(f"⚠️ Lỗi request cho {user_id}: {e}")
        return []
    except Exception as e:
        print(f"⚠️ Lỗi xử lý response cho {user_id}: {e}")
        return []

    # Áp dụng limit nếu cần
    if limit and isinstance(rows, list) and len(rows) > limit:
        rows = rows[:limit]

    # Gắn user_id để truy vết và chuẩn hóa dữ liệu
    for m in rows or []:
        if isinstance(m, dict):
            m["chat_user_id"] = user_id
            # Chuẩn hóa tên field để phù hợp với Excel export
            if "type" in m:
                m["sender_role"] = "PAGE" if m["type"] == "USER" else "CUSTOMER"
    
    return rows or []

def main():
    users = fetch_users(BOT_ID, USER_PAGES)
    print(f"✅ Lấy được {len(users)} user")

    all_msgs = []
    for i, uid in enumerate(users, 1):
        try:
            msgs = fetch_messages(BOT_ID, uid, limit=MSG_LIMIT)
            all_msgs.extend(msgs)
            print(f"  • [{i}/{len(users)}] {uid}: {len(msgs)} tin")
        except requests.HTTPError as e:
            print(f"⚠️ {uid}: HTTP {e}")
        except Exception as e:
            print(f"⚠️ {uid}: lỗi khác {e}")
        time.sleep(SLEEP)

    if not all_msgs:
        print("⛔ Không có dữ liệu tin nhắn.")
        return

    df = pd.DataFrame(all_msgs)

    # Chuẩn hoá thời gian cho Excel
    if "time" in df.columns:
        df["time_utc"] = pd.to_datetime(df["time"], errors="coerce", utc=True)
        df["time_vietnam"] = df["time_utc"].dt.tz_convert("Asia/Ho_Chi_Minh").dt.tz_localize(None)
        df["time_utc"] = df["time_utc"].dt.tz_localize(None)

    # Phân vai PAGE vs CUSTOMER (đã được xử lý trong fetch_messages)
    if "sender_role" not in df.columns and "sender_id" in df.columns:
        df["sender_role"] = df["sender_id"].astype(str).eq(BOT_ID).map({True: "PAGE", False: "CUSTOMER"})

    cols_pref = [
        "chat_user_id", "sender_role", "sender_id", "receiver_id",
        "content", "image", "channel_type", "msg_type", "message_id",
        "time_utc", "time_vietnam"
    ]
    cols = [c for c in cols_pref if c in df.columns] + [c for c in df.columns if c not in cols_pref]
    df = df[cols].sort_values(by=[c for c in ["chat_user_id", "time_utc"] if c in df.columns])

    out = f"workgpt_bulk_export_{BOT_ID}.xlsx"
    df.to_excel(out, index=False)
    print(f"📦 Saved: {out} (rows={len(df)})")

if __name__ == "__main__":
    main()
