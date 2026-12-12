import json
import os
from datetime import datetime
import pytz
import firebase_admin
from firebase_admin import credentials, firestore
from pywebpush import webpush, WebPushException

TZ = pytz.timezone("Asia/Taipei")
EVENTS_COL = os.getenv("EVENTS_COLLECTION", "calendar_memo_items")
SUBS_COL = os.getenv("SUBSCRIPTIONS_COLLECTION", "push_subscriptions")
VAPID_PRIVATE_KEY = os.getenv("VAPID_PRIVATE_KEY", "").strip()
VAPID_CLAIMS_SUB = os.getenv("VAPID_CLAIMS_SUB", "mailto:admin@example.com").strip()


def init_firestore():
    if not firebase_admin._apps:
        sa_json = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
        if not sa_json:
            raise RuntimeError("缺少 FIREBASE_SERVICE_ACCOUNT_JSON 環境變數")
        cred = credentials.Certificate(json.loads(sa_json))
        firebase_admin.initialize_app(cred)
    return firestore.client()


def parse_event_time(dt_str: str):
    if not dt_str:
        return None
    cleaned = str(dt_str).strip().replace("/", "-")
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            naive = datetime.strptime(cleaned, fmt)
            return TZ.localize(naive)
        except ValueError:
            continue
    return None


def get_subscriptions(db):
    subs = []
    for doc in db.collection(SUBS_COL).stream():
        data = doc.to_dict() or {}
        sub_info = data.get("subscription") or {
            "endpoint": data.get("endpoint"),
            "keys": data.get("keys"),
        }
        if sub_info and sub_info.get("endpoint") and sub_info.get("keys"):
            subs.append((doc.id, sub_info))
    return subs


def send_push_to_all(subs, payload_dict, db):
    if not VAPID_PRIVATE_KEY:
        print("[警告] 尚未設定 VAPID_PRIVATE_KEY，略過推播發送")
        return False

    payload_str = json.dumps(payload_dict, ensure_ascii=False)
    any_sent = False

    for doc_id, sub_info in subs:
        try:
            webpush(
                subscription_info=sub_info,
                data=payload_str,
                vapid_private_key=VAPID_PRIVATE_KEY,
                vapid_claims={"sub": VAPID_CLAIMS_SUB},
                ttl=3600,
            )
            any_sent = True
            print(f"[推播成功] 訂閱文件: {doc_id}")
        except WebPushException as ex:
            status = ex.response.status_code if ex.response is not None else None
            print(f"[推播失敗] 訂閱文件: {doc_id}, 狀態碼: {status}, 原因: {ex}")
            if status in (404, 410):
                db.collection(SUBS_COL).document(doc_id).delete()
                print(f"[已清理失效訂閱] {doc_id}")
        except Exception as ex:
            print(f"[推播例外] 訂閱文件: {doc_id}, 原因: {ex}")

    return any_sent


def check_and_notify():
    db = init_firestore()
    now_aware = datetime.now(TZ)
    subs = get_subscriptions(db)
    print(f"[檢查開始] {now_aware.strftime('%Y-%m-%d %H:%M:%S')} | 目前有效訂閱數: {len(subs)}")

    query = db.collection(EVENTS_COL).where("type", "==", "event")
    checked_count = 0

    for doc in query.stream():
        item = doc.to_dict() or {}
        if item.get("notified") is True:
            continue

        ev_time = parse_event_time(item.get("dateTime", ""))
        if not ev_time:
            continue

        checked_count += 1
        if now_aware >= ev_time:
            title = item.get("title") or "預約提醒"
            note = item.get("note") or ""
            time_label = ev_time.strftime("%Y/%m/%d %H:%M")
            body = f"{time_label}" + (f"｜{note}" if note else "")

            payload = {
                "title": f"⏰ {title}",
                "body": body,
                "url": "./",
            }

            if subs:
                send_push_to_all(subs, payload, db)
            else:
                print(f"[提醒到期但無訂閱] {title} ({time_label})")

            doc.reference.update({
                "notified": True,
                "notifiedAt": now_aware.isoformat(),
            })
            print(f"[已標記已通知] {doc.id} - {title}")

    print(f"[檢查完成] 待提醒預約檢查筆數: {checked_count}")


if __name__ == "__main__":
    check_and_notify()
