import os
import sys
import time
import json
import urllib.parse
import hmac
import hashlib
import unittest
import tempfile
from datetime import date

# Loyiha ildizini qo'shamiz
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import db
from auth import (
    verify_telegram_init_data,
    create_jwt_token,
    verify_jwt_token,
)
from wallet_analytics import get_dashboard_metrics

TEST_BOT_TOKEN = "TEST_ONLY_TOKEN_NOT_REAL"


def _generate_test_init_data(user_dict: dict, bot_token: str = TEST_BOT_TOKEN, auth_date: int = None) -> str:
    """Telegram rasmiy HMAC algoritmi bo'yicha test initData yasaydi."""
    if auth_date is None:
        auth_date = int(time.time())

    user_str = json.dumps(user_dict, separators=(",", ":"))
    params = {
        "auth_date": str(auth_date),
        "query_id": "AAHdF60qAAAAAN0XrSq987bN",
        "user": user_str
    }

    check_pairs = [f"{k}={params[k]}" for k in sorted(params.keys())]
    data_check_string = "\n".join(check_pairs)

    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    calc_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

    qs = f"auth_date={params['auth_date']}&query_id={params['query_id']}&user={urllib.parse.quote(user_str)}&hash={calc_hash}"
    return qs


class TestHamyonSystem(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.original_db_path = db.SQLITE_DB_PATH
        db.SQLITE_DB_PATH = os.path.join(cls.temp_dir.name, "test_hamyon.db")
        db.init_db()
        db.register_or_update_user("5377564628", first_name="Test Admin")

    @classmethod
    def tearDownClass(cls):
        db.SQLITE_DB_PATH = cls.original_db_path
        cls.temp_dir.cleanup()


    def test_01_valid_telegram_init_data(self):
        """1. Telegram HMAC-SHA256 to'g'ri imzo tekshiruvi"""
        user_payload = {"id": 11223344, "first_name": "Aziz", "username": "aziz_uz"}
        init_data = _generate_test_init_data(user_payload, TEST_BOT_TOKEN)

        is_valid, msg, u = verify_telegram_init_data(init_data, bot_token=TEST_BOT_TOKEN)
        self.assertTrue(is_valid)
        self.assertIsNotNone(u)
        self.assertEqual(u["id"], 11223344)
        self.assertEqual(u["first_name"], "Aziz")

    def test_02_tampered_init_data_rejected(self):
        """2. Soxtalashtirilgan initData rad etilishi kerak"""
        user_payload = {"id": 11223344, "first_name": "Aziz", "username": "aziz_uz"}
        init_data = _generate_test_init_data(user_payload, TEST_BOT_TOKEN)

        # Foydalanuvchi ID sini o'zgartiramiz
        tampered = init_data.replace("11223344", "99999999")
        is_valid, msg, u = verify_telegram_init_data(tampered, bot_token=TEST_BOT_TOKEN)

        self.assertFalse(is_valid)
        self.assertIsNone(u)

    def test_03_wrong_bot_token_rejected(self):
        """3. Boshqa bot tokeni bilan yaratilgan initData rad etiladi"""
        user_payload = {"id": 11223344, "first_name": "Aziz"}
        init_data = _generate_test_init_data(user_payload, bot_token="wrong_token_12345")

        is_valid, msg, u = verify_telegram_init_data(init_data, bot_token=TEST_BOT_TOKEN)
        self.assertFalse(is_valid)

    def test_04_jwt_token_flow(self):
        """4. JWT token yaratish va uni tekshirish"""
        token = create_jwt_token({"sub": "778899", "name": "Sardor", "role": "user"})
        payload = verify_jwt_token(token)

        self.assertIsNotNone(payload)
        self.assertEqual(payload["sub"], "778899")
        self.assertEqual(payload["name"], "Sardor")
        self.assertEqual(payload["role"], "user")

    def test_05_user_registration_no_duplicates(self):
        """5. Qayta /start bosilganda dublikat akkaunt ochilmasligi"""
        test_id = "test_user_unique_999"

        # 1. Birinchi ro'yxatdan o'tish
        u1 = db.register_or_update_user(
            telegram_id=test_id,
            first_name="Testbek",
            phone_number="+998901234567",
            username="testbek"
        )
        self.assertIsNotNone(u1)
        self.assertEqual(u1["telegram_id"], test_id)

        all_users_before = len(db.get_all_users())

        # 2. Qayta /start yoki ro'yxatdan o'tish chaqirilganda
        u2 = db.register_or_update_user(
            telegram_id=test_id,
            first_name="Testbek Yangilangan",
            phone_number="+998901234567",
            username="testbek"
        )
        all_users_after = len(db.get_all_users())

        # Dublikat qo'shilmaganini tekshiramiz
        self.assertEqual(all_users_before, all_users_after)
        self.assertEqual(u2["first_name"], "Testbek Yangilangan")

    def test_06_user_data_isolation(self):
        """6. Foydalanuvchilar ma'lumotlari (tranzaksiyalari) alohida izolyatsiyada bo'lishi"""
        user_a = "user_alpha_1"
        user_b = "user_beta_2"

        db.register_or_update_user(telegram_id=user_a, first_name="Alpha")
        db.register_or_update_user(telegram_id=user_b, first_name="Beta")

        # User A xarajat kiritadi: 100,000 so'm
        tx_a = db.add_transaction(
            user_id=user_a,
            tx_date=date.today().isoformat(),
            description="Alpha tushlik",
            category="Oziq-ovqat",
            income=0,
            expense=100000,
            source="Bot"
        )
        self.assertIsNotNone(tx_a)

        # User B kirim kiritadi: 500,000 so'm
        tx_b = db.add_transaction(
            user_id=user_b,
            tx_date=date.today().isoformat(),
            description="Beta maosh",
            category="Ish haqi",
            income=500000,
            expense=0,
            source="Mini App"
        )
        self.assertIsNotNone(tx_b)

        # User A hisobi faqat o'ziga tegishli
        df_a = db.load_data(user_id=user_a)
        metrics_a = get_dashboard_metrics(df_a)
        self.assertEqual(metrics_a["total_expense"], 100000)
        self.assertEqual(metrics_a["total_income"], 0)
        self.assertEqual(metrics_a["balance"], -100000)

        # User B hisobi faqat o'ziga tegishli
        df_b = db.load_data(user_id=user_b)
        metrics_b = get_dashboard_metrics(df_b)
        self.assertEqual(metrics_b["total_income"], 500000)
        self.assertEqual(metrics_b["total_expense"], 0)
        self.assertEqual(metrics_b["balance"], 500000)

        # User A User B ning tranzaksiyasini o'chira olmasligi kerak
        cant_delete = db.delete_transaction(user_id=user_a, tx_id=tx_b)
        self.assertFalse(cant_delete)

    def test_07_bot_and_miniapp_sync(self):
        """7. Botda kiritilgan tranzaksiya Mini App'da, Mini App'da kiritilgani botda ko'rinishi"""
        user_id = "user_sync_test"
        db.register_or_update_user(telegram_id=user_id, first_name="SyncUser")

        # 1. Botda kiritildi
        tx_id_bot = db.add_transaction(
            user_id=user_id,
            tx_date=date.today().isoformat(),
            description="Bot taksi",
            category="Transport",
            income=0,
            expense=30000,
            source="Telegram Bot"
        )

        # 2. Mini App so'raganda chiqishi kerak
        txs_in_app = db.load_data(user_id=user_id)
        bot_tx_found = any(row["id"] == tx_id_bot for _, row in txs_in_app.iterrows())
        self.assertTrue(bot_tx_found)

        # 3. Mini App-da kiritildi
        tx_id_app = db.add_transaction(
            user_id=user_id,
            tx_date=date.today().isoformat(),
            description="Mini App kofe",
            category="Oziq-ovqat",
            income=0,
            expense=15000,
            source="Mini App"
        )

        # 4. Bot /balance chaqirganda ikkalasi ham ko'rinadi
        df_total = db.load_data(user_id=user_id)
        metrics = get_dashboard_metrics(df_total)
        self.assertEqual(metrics["total_expense"], 45000)

    def test_08_existing_users_preserved(self):
        """8. Mavjud foydalanuvchilar va ma'lumotlar saqlanganligi"""
        default_admin_id = "5377564628"
        user = db.get_user(default_admin_id)
        self.assertIsNotNone(user)
        self.assertEqual(user["telegram_id"], default_admin_id)


if __name__ == "__main__":
    unittest.main()
