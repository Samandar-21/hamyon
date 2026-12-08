import hashlib
import hmac
import json
import os
import sys
import tempfile
import time
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

import pytest

# Loyiha ildizini sys.path ga qo'shamiz
ROOT_DIR = str(Path(__file__).resolve().parent.parent)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

# Testlar uchun alohida vaqtinchalik SQLite bazasi (asosiy hamyon.db ga tegmaslik uchun)
_TEST_DB_DIR = tempfile.mkdtemp(prefix="hamyon_test_")
os.environ["SQLITE_DB_PATH"] = os.path.join(_TEST_DB_DIR, "test_hamyon.db")
os.environ["DATABASE_URL"] = ""
os.environ["ENVIRONMENT"] = "test"
os.environ["ALLOW_DEV_AUTH"] = "false"
os.environ["TELEGRAM_BOT_TOKEN"] = "123456:TEST_BOT_TOKEN_FOR_HMAC"
os.environ["TELEGRAM_WEBAPP_URL"] = "https://hamyon-tan.vercel.app"
os.environ["JWT_SECRET"] = "test_jwt_secret_key_2026"

from fastapi.testclient import TestClient  # noqa: E402

import auth  # noqa: E402
import db  # noqa: E402
import api  # noqa: E402
import bot  # noqa: E402
import notifications_service  # noqa: E402


def _build_signed_init_data(user_id: int, first_name: str, username: str, bot_token: str) -> str:
    user_json = json.dumps({"id": user_id, "first_name": first_name, "username": username}, separators=(",", ":"))
    params = {
        "auth_date": str(int(time.time())),
        "query_id": f"AAEAAAE_{user_id}",
        "user": user_json,
    }
    data_check_string = "\n".join(f"{k}={params[k]}" for k in sorted(params.keys()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    sig = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    params["hash"] = sig
    return urllib.parse.urlencode(params)


@pytest.fixture(autouse=True)
def clean_test_db():
    """Har bir testdan oldin toza vaqtinchalik bazani yaratadi."""
    if os.path.exists(db.SQLITE_DB_PATH):
        os.remove(db.SQLITE_DB_PATH)
    db.init_db()
    db.init_default_admin()
    yield


def test_auth_and_user_isolation():
    client = TestClient(api.app)

    # 1. Autentifikatsiyasiz so'rov 401 qaytarishi shart
    resp = client.get("/api/notifications/settings")
    assert resp.status_code == 401

    # 2. Soxtalashtirilgan initData 401 qaytarishi shart
    resp_bad = client.post("/api/auth/telegram-webapp", json={"init_data": "user=%7B%22id%22%3A999%7D&hash=deadbeef"})
    assert resp_bad.status_code == 401

    # 3. Ikki foydalanuvchi: User A va User B
    init_a = _build_signed_init_data(1001, "Ali", "ali_uz", os.environ["TELEGRAM_BOT_TOKEN"])
    init_b = _build_signed_init_data(1002, "Vali", "vali_uz", os.environ["TELEGRAM_BOT_TOKEN"])

    auth_a = client.post("/api/auth/telegram-webapp", json={"init_data": init_a})
    auth_b = client.post("/api/auth/telegram-webapp", json={"init_data": init_b})
    assert auth_a.status_code == 200
    assert auth_b.status_code == 200

    token_a = auth_a.json()["token"]
    token_b = auth_b.json()["token"]
    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}

    # User A sozlamalarni o'zgartiradi -> User B ga ta'sir qilmasligi kerak
    patch_a = client.patch("/api/notifications/settings", headers=headers_a, json={
        "daily_tip_enabled": False,
        "daily_tip_time": "10:15",
    })
    assert patch_a.status_code == 200
    assert patch_a.json()["settings"]["daily_tip_enabled"] is False
    assert patch_a.json()["settings"]["daily_tip_time"] == "10:15"

    get_b = client.get("/api/notifications/settings", headers=headers_b)
    assert get_b.status_code == 200
    assert get_b.json()["settings"]["daily_tip_enabled"] is True
    assert get_b.json()["settings"]["daily_tip_time"] == "09:00"

    # Noto'g'ri vaqt formati rad etilishi kerak
    bad_time = client.patch("/api/notifications/settings", headers=headers_a, json={"daily_tip_time": "25:99"})
    assert bad_time.status_code == 400

    # User A logi User B history sida ko'rinmasligi kerak
    notifications_service.dispatch_notification(
        user_id="1001",
        notification_type="test",
        title="Ali uchun",
        message="Maxfiy xabar",
        idempotency_key="iso_test_a_1",
        sender=lambda **kwargs: ("sent", ""),
    )
    hist_a = client.get("/api/notifications/history", headers=headers_a).json()["history"]
    hist_b = client.get("/api/notifications/history", headers=headers_b).json()["history"]
    assert len(hist_a) == 1
    assert hist_a[0]["title"] == "Ali uchun"
    assert len(hist_b) == 0


def test_bot_and_miniapp_sync():
    client = TestClient(api.app)
    db.register_or_update_user("2001", first_name="Sardor", username="sardor_dev")
    init_u = _build_signed_init_data(2001, "Sardor", "sardor_dev", os.environ["TELEGRAM_BOT_TOKEN"])
    token = client.post("/api/auth/telegram-webapp", json={"init_data": init_u}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Mini App orqali o'chiramiz
    r = client.patch("/api/notifications/settings", headers=headers, json={
        "daily_report_enabled": False,
        "daily_report_time": "22:00",
    })
    assert r.status_code == 200

    # Bot ko'rinishida darhol aks etishi kerak
    bot_text, _ = bot._format_notifications_view("2001", "Sardor")
    assert "22:00" in bot_text
    assert "O‘chirilgan" in bot_text

    # Endi DB/Bot orqali yoqib ko'ramiz -> Mini App GET da darhol ko'rinishi kerak
    db.update_notification_settings("2001", {"daily_report_enabled": True, "daily_report_time": "21:30"})
    res_get = client.get("/api/notifications/settings", headers=headers).json()["settings"]
    assert res_get["daily_report_enabled"] is True
    assert res_get["daily_report_time"] == "21:30"

    # Bot -> Backend HMAC sinxronizatsiya sarlavhalari bilan tranzaksiya yuborish
    sync_headers = auth.create_bot_sync_headers("2001")
    tx_resp = client.post(
        "/api/transactions",
        headers=sync_headers,
        json={"amount": 50000, "type": "expense", "category": "Oziq-ovqat", "description": "Tushlik"},
    )
    assert tx_resp.status_code == 200
    assert tx_resp.json()["success"] is True

    # Soxta Bot Sync imzosi rad etilishi shart
    bad_sync = dict(sync_headers)
    bad_sync["X-Bot-Sync-Sig"] = "0" * 64
    tx_bad = client.post(
        "/api/transactions",
        headers=bad_sync,
        json={"amount": 50000, "type": "expense", "category": "Oziq-ovqat"},
    )
    assert tx_bad.status_code == 401


def test_financial_report_real_calculations():
    db.register_or_update_user("3001", first_name="Dilnoza", username="dilnoza")
    today = notifications_service.now_tashkent().date()
    today_str = today.isoformat()
    yesterday_str = (today - timedelta(days=1)).isoformat()

    # Oldingi kun kirim (balansga kiradi, bugungi kunlik hisobotga kirmaydi)
    db.add_transaction("3001", yesterday_str, "Oylik", "Ish haqi", income=5000000, expense=0)
    # Bugungi kirim va chiqimlar
    db.add_transaction("3001", today_str, "Freelance", "Biznes", income=1000000, expense=0)
    db.add_transaction("3001", today_str, "Tushlik", "Oziq-ovqat", income=0, expense=150000)
    db.add_transaction("3001", today_str, "Taksi", "Transport", income=0, expense=50000)

    rep = notifications_service.build_financial_report("3001", period_type="daily", ref_date=today)
    assert rep["first_name"] == "Dilnoza"
    assert rep["total_income"] == 1000000.0
    assert rep["total_expense"] == 200000.0
    assert rep["net_result"] == 800000.0
    assert rep["current_balance"] == 5800000.0
    assert rep["top_category"] == "Oziq-ovqat"
    assert rep["top_category_amount"] == 150000.0
    assert "Dilnoza" in rep["text"]
    assert "Oziq-ovqat" in rep["text"]
    assert rep["reply_markup"] is not None
    assert rep["reply_markup"]["inline_keyboard"][0][0]["web_app"]["url"].startswith("https://")


def test_scheduled_notifications_and_idempotency():
    db.register_or_update_user("4001", first_name="Jasur", username="jasur")
    sent_messages = []

    def fake_sender(chat_id, text, reply_markup=None, parse_mode="HTML"):
        sent_messages.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})
        return "sent", ""

    tz = notifications_service.TASHKENT_TZ

    # 1. Yakshanba 09:00 (2026-12-06 yakshanba) -> kunlik maslahat yuboriladi
    sun_0900 = datetime(2026, 12, 6, 9, 5, tzinfo=tz)
    stats1 = notifications_service.run_scheduled_notifications_tick(now_dt=sun_0900, sender=fake_sender)
    assert stats1["sent"] == 1
    assert len(sent_messages) == 1
    assert "maslahat" in sent_messages[0]["text"].lower()

    # 2. Server restart / takroriy tick -> ikki marta yuborilmasligi shart!
    stats_dup = notifications_service.run_scheduled_notifications_tick(now_dt=sun_0900, sender=fake_sender)
    assert stats_dup["sent"] == 0
    assert len(sent_messages) == 1

    # 3. 19:00 -> foydalanuvchi bugun tranzaksiya kiritmagan -> eslatma yuboriladi
    sun_1900 = datetime(2026, 12, 6, 19, 1, tzinfo=tz)
    stats2 = notifications_service.run_scheduled_notifications_tick(now_dt=sun_1900, sender=fake_sender)
    assert stats2["sent"] == 1
    assert "birorta ham kirim yoki chiqim kiritmadingiz" in sent_messages[-1]["text"]

    # 4. Yakshanba 21:00 -> ham kunlik, ham haftalik hisobot yuboriladi
    sun_2100 = datetime(2026, 12, 6, 21, 0, tzinfo=tz)
    stats3 = notifications_service.run_scheduled_notifications_tick(now_dt=sun_2100, sender=fake_sender)
    assert stats3["sent"] == 2
    texts_21 = [m["text"] for m in sent_messages[-2:]]
    assert any("Kunlik hisobot" in t for t in texts_21)
    assert any("Haftalik hisobot" in t for t in texts_21)

    # 5. Ertasi kuni (2026-12-07 09:00) -> maslahat avvalgisidan boshqa bo'lishi shart!
    mon_0900 = datetime(2026, 12, 7, 9, 0, tzinfo=tz)
    notifications_service.run_scheduled_notifications_tick(now_dt=mon_0900, sender=fake_sender)
    assert sent_messages[-1]["text"] != sent_messages[0]["text"]

    # 6. Oyning 1-kuni 09:00 (2027-01-01) -> maslahat + oylik hisobot yuboriladi
    jan1_0900 = datetime(2027, 1, 1, 9, 0, tzinfo=tz)
    count_before = len(sent_messages)
    notifications_service.run_scheduled_notifications_tick(now_dt=jan1_0900, sender=fake_sender)
    new_texts = [m["text"] for m in sent_messages[count_before:]]
    assert any("Oylik hisobot" in t for t in new_texts)

    # 7. Foydalanuvchi vaqtini 10:30 ga o'zgartiradi -> 09:00 da chiqmaydi, 10:30 da chiqadi
    db.update_notification_settings("4001", {"daily_tip_time": "10:30"})
    tue_0900 = datetime(2027, 1, 2, 9, 0, tzinfo=tz)
    tue_1030 = datetime(2027, 1, 2, 10, 35, tzinfo=tz)
    before_tue = len(sent_messages)
    notifications_service.run_scheduled_notifications_tick(now_dt=tue_0900, sender=fake_sender)
    assert len(sent_messages) == before_tue
    notifications_service.run_scheduled_notifications_tick(now_dt=tue_1030, sender=fake_sender)
    assert len(sent_messages) == before_tue + 1


def test_budget_goal_and_payment_notifications():
    db.register_or_update_user("5001", first_name="Kamola", username="kamola")
    sent = []

    def fake_sender(chat_id, text, reply_markup=None, parse_mode="HTML"):
        sent.append(text)
        return "sent", ""

    # 1. Byudjet 80%, 90%, 100% va takrorlanmaslik
    db.save_budget("5001", "Oziq-ovqat", 1000000)
    db.add_transaction("5001", "2026-12-04", "Bozor", "Oziq-ovqat", 0, 800000)
    r80 = notifications_service.check_and_send_budget_alerts("5001", "Oziq-ovqat", "2026-12-04", sender=fake_sender)
    assert r80["sent"] is True
    assert "80%" in sent[-1]

    # Xuddi shu 80% oralig'ida qayta tekshirilsa dublikat ketmasligi kerak
    r80_dup = notifications_service.check_and_send_budget_alerts("5001", "Oziq-ovqat", "2026-12-04", sender=fake_sender)
    assert r80_dup["skipped"] is True

    # 90% ga oshganda
    db.add_transaction("5001", "2026-12-04", "Do'kon", "Oziq-ovqat", 0, 120000)
    r90 = notifications_service.check_and_send_budget_alerts("5001", "Oziq-ovqat", "2026-12-04", sender=fake_sender)
    assert r90["sent"] is True
    assert "90%" in sent[-1]

    # 100% ga yetganda
    db.add_transaction("5001", "2026-12-04", "Restoran", "Oziq-ovqat", 0, 100000)
    r100 = notifications_service.check_and_send_budget_alerts("5001", "Oziq-ovqat", "2026-12-04", sender=fake_sender)
    assert r100["sent"] is True
    assert "100%" in sent[-1]

    # 2. Moliyaviy maqsad 100% bajarilganda tabrik
    goal = db.add_savings_goal("5001", "Telefon", "Telefon", "📱", 2000000, 1500000, "2026-12-01", "2026-12-31")
    res_dep = db.transact_savings_goal("5001", goal["id"], 500000, "deposit")
    assert res_dep["is_completed"] is True
    r_goal = notifications_service.send_goal_completed_notification(
        "5001", goal["id"], "Telefon", 2000000, res_dep["new_amount"], sender=fake_sender
    )
    assert r_goal["sent"] is True
    assert "Tabriklaymiz" in sent[-1]

    # 3. Rejalashtirilgan to'lovdan 1 kun oldin eslatma
    db.add_scheduled_payment("5001", "Uy ijarasi", 3000000, "2026-12-10", "Ijara")
    dec9_0930 = datetime(2026, 12, 9, 9, 30, tzinfo=notifications_service.TASHKENT_TZ)
    count_before = len(sent)
    notifications_service.run_scheduled_notifications_tick(now_dt=dec9_0930, sender=fake_sender)
    assert any("Uy ijarasi" in m for m in sent[count_before:])


def test_blocked_bot_and_admin_test_endpoint(monkeypatch):
    client = TestClient(api.app)
    db.register_or_update_user("6001", first_name="Botir", username="botir")

    # Bloklangan bot holati (403) tizimni yiqitmasligi va logga 'blocked' yozishi kerak
    res_block = notifications_service.dispatch_notification(
        user_id="6001",
        notification_type="test",
        title="Block check",
        message="Hello",
        idempotency_key="block_test_6001",
        sender=lambda **kwargs: ("blocked", "403 Forbidden: bot was blocked by the user"),
    )
    assert res_block["sent"] is False
    assert res_block["status"] == "blocked"
    hist = db.get_notification_history("6001")
    assert hist[0]["status"] == "blocked"

    # Admin test notification endpointi
    monkeypatch.setattr(
        notifications_service,
        "_default_telegram_sender",
        lambda **kwargs: ("sent", ""),
    )

    # Oddiy user tokeni admin endpointiga kira olmasligi shart
    init_u = _build_signed_init_data(6001, "Botir", "botir", os.environ["TELEGRAM_BOT_TOKEN"])
    user_token = client.post("/api/auth/telegram-webapp", json={"init_data": init_u}).json()["token"]
    r_forbid = client.post(
        "/api/admin/notifications/test",
        headers={"Authorization": f"Bearer {user_token}"},
        json={"user_id": "6001", "notification_type": "daily_report"},
    )
    assert r_forbid.status_code == 401

    # Admin login
    login_r = client.post("/api/admin/login", json={"username": "admin", "password": "admin123"})
    assert login_r.status_code == 200
    admin_token = login_r.json()["token"]

    r_admin = client.post(
        "/api/admin/notifications/test",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"user_id": "6001", "notification_type": "daily_report"},
    )
    assert r_admin.status_code == 200
    assert r_admin.json()["success"] is True

    # Yangi admin overview & plans-stats & tips endpointlari
    r_plans = client.get("/api/admin/plans-stats", headers={"Authorization": f"Bearer {admin_token}"})
    assert r_plans.status_code == 200
    assert "summary" in r_plans.json()

    r_notif_ov = client.get("/api/admin/notifications/overview", headers={"Authorization": f"Bearer {admin_token}"})
    assert r_notif_ov.status_code == 200
    assert r_notif_ov.json()["stats"]["sent"] >= 1
    assert len(r_notif_ov.json()["tips"]) >= 10

    r_tip = client.post(
        "/api/admin/notifications/tips",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"category": "Jamg‘arma", "title": "Test maslahat", "content": "Har oy tejang."},
    )
    assert r_tip.status_code == 200
    assert r_tip.json()["tip"]["title"] == "Test maslahat"

    r_tx = client.get("/api/admin/transactions", headers={"Authorization": f"Bearer {admin_token}"})
    assert r_tx.status_code == 200


def test_quick_entry_plus_minus_and_undo_sync():
    from wallet_utils import parse_quick_entry

    # Summa + va - belgilari bilan (oldindan va keyindan)
    p1 = parse_quick_entry("50000+")
    assert p1["amount"] == 50000.0 and p1["type"] == "income"

    p2 = parse_quick_entry("50000-")
    assert p2["amount"] == 50000.0 and p2["type"] == "expense"

    p3 = parse_quick_entry("120 000 + oylik")
    assert p3["amount"] == 120000.0 and p3["type"] == "income" and p3["category"] == "Ish haqi"

    p4 = parse_quick_entry("35k- tushlik")
    assert p4["amount"] == 35000.0 and p4["type"] == "expense" and p4["category"] == "Oziq-ovqat"

    p5 = parse_quick_entry("-50000 oylik")
    assert p5["amount"] == 50000.0 and p5["type"] == "expense"

    p6 = parse_quick_entry("+2.5m")
    assert p6["amount"] == 2500000.0 and p6["type"] == "income"

    # Bot undo -> API delete-match va category-match sinxronizatsiyasi
    client = TestClient(api.app)
    db.register_or_update_user("7001", first_name="Otabek", username="otabek")
    sync_headers = auth.create_bot_sync_headers("7001")

    add_r = client.post(
        "/api/transactions",
        headers=sync_headers,
        json={
            "amount": 75000,
            "type": "expense",
            "category": "Oziq-ovqat",
            "description": "Kechki ovqat",
            "tx_date": "2026-12-08",
        },
    )
    assert add_r.status_code == 200
    assert len(db.load_data("7001")) == 1

    cat_r = client.patch(
        "/api/transactions/category-match",
        headers=sync_headers,
        json={
            "tx_date": "2026-12-08",
            "income": 0.0,
            "expense": 75000.0,
            "description": "Kechki ovqat",
            "category": "Xaridlar",
        },
    )
    assert cat_r.status_code == 200 and cat_r.json()["updated"] is True
    assert db.load_data("7001").iloc[0]["category"] == "Xaridlar"

    del_r = client.post(
        "/api/transactions/delete-match",
        headers=sync_headers,
        json={
            "tx_date": "2026-12-08",
            "income": 0.0,
            "expense": 75000.0,
            "category": "Xaridlar",
            "description": "Kechki ovqat",
        },
    )
    assert del_r.status_code == 200 and del_r.json()["deleted"] is True
    assert len(db.load_data("7001")) == 0
