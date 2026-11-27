"""
wallet_db.py - Orqaga moslik (backward compatibility) shimi.
Barcha chaqiriqlarni yangi, xavfsiz va PostgreSQL-mos db.py moduliga yo'naltiradi.
"""

import db as new_db

# Asosiy funksiyalarni to'g'ridan-to'g'ri eksport qilamiz
get_user = new_db.get_user
user_exists = new_db.user_exists
get_all_users = new_db.get_all_users
update_user_activity = new_db.update_user_activity
update_user_status = new_db.update_user_status
hash_password = new_db.hash_password
verify_password = new_db.verify_password
init_default_admin = new_db.init_default_admin
get_admin_by_username = new_db.get_admin_by_username
add_audit_log = new_db.add_audit_log
get_audit_logs = new_db.get_audit_logs


def db():
    """Eski kodlar uchun moslik: conn.close() deb chaqirishsa xato bermaydi."""
    class ConnCompat:
        def close(self):
            pass
        def cursor(self):
            return self
        def execute(self, *args, **kwargs):
            return self
        def fetchall(self):
            return []
        def fetchone(self):
            return None
        def commit(self):
            pass
    return ConnCompat()


def register_or_update_user(conn_or_tg_id, telegram_id=None, phone_number="", first_name="", last_name="", username=""):
    # Agar birinchi argument conn bo'lsa (eski chaqiriq)
    if telegram_id is not None:
        tg_id = telegram_id
    else:
        tg_id = conn_or_tg_id
    return new_db.register_or_update_user(
        telegram_id=str(tg_id),
        phone_number=phone_number,
        first_name=first_name,
        last_name=last_name,
        username=username
    )


def add_transaction(conn_or_user_id, d, desc, category, income, expense, source="Manual", user_id=None):
    # Agar 8 ta argument kelsa yoki user_id alohida berilsa
    actual_user_id = user_id or "5377564628"
    if isinstance(conn_or_user_id, str) and not hasattr(conn_or_user_id, "cursor") and not conn_or_user_id.startswith("<"):
        # Birinchi argument user_id bo'lishi mumkin
        if user_id is None:
            actual_user_id = conn_or_user_id
    return new_db.add_transaction(
        user_id=actual_user_id,
        tx_date=d,
        description=desc,
        category=category,
        income=income,
        expense=expense,
        source=source
    )


def delete_transaction(conn_or_tx_id, tx_id=None, user_id="5377564628"):
    actual_tx_id = tx_id if tx_id is not None else conn_or_tx_id
    return new_db.delete_transaction(user_id=user_id, tx_id=int(actual_tx_id))


def update_transaction_category(conn_or_tx_id, tx_id_or_cat, category=None, user_id="5377564628"):
    if category is not None:
        actual_tx_id = tx_id_or_cat
        actual_cat = category
    else:
        actual_tx_id = conn_or_tx_id
        actual_cat = tx_id_or_cat
    return new_db.update_transaction_category(user_id=user_id, tx_id=int(actual_tx_id), category=str(actual_cat))


def load_data(conn=None, user_id=None):
    return new_db.load_data(user_id=user_id)


def delete_all_transactions(conn=None, user_id=None):
    return new_db.delete_all_transactions(user_id=user_id)


def save_budget(conn_or_cat, category_or_limit, limit_amount=None, user_id="5377564628"):
    if limit_amount is not None:
        cat = category_or_limit
        amt = limit_amount
    else:
        cat = conn_or_cat
        amt = category_or_limit
    return new_db.save_budget(user_id=user_id, category=cat, limit_amount=float(amt))


def load_budgets(conn=None, user_id="5377564628"):
    return new_db.load_budgets(user_id=user_id)
