import os
import sqlite3
import hashlib
import uuid
from datetime import date, datetime, timedelta
from typing import Optional, List, Dict, Any
import pandas as pd

# ---------------------------------------------------------------------------
# Konfiguratsiya va Ma'lumotlar Bazasi Ulanishi
# ---------------------------------------------------------------------------
APP_DIR = os.path.dirname(os.path.abspath(__file__))
SQLITE_DB_PATH = os.environ.get("SQLITE_DB_PATH", os.path.join(APP_DIR, "hamyon.db"))

RAW_DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()

# Render postgres:// ni postgresql:// ga normallashtirish
if RAW_DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = RAW_DATABASE_URL.replace("postgres://", "postgresql://", 1)
else:
    DATABASE_URL = RAW_DATABASE_URL

IS_POSTGRES = bool(DATABASE_URL and ("postgresql" in DATABASE_URL or "postgres" in DATABASE_URL))

# Agar psycopg2 yoki sqlalchemy o'rnatilgan bo'lsa ulaymiz
_pg_pool = None
if IS_POSTGRES:
    try:
        import psycopg2
        from psycopg2 import pool
        # Min 1, Max 10 ulanishli Connection Pool
        _pg_pool = psycopg2.pool.SimpleConnectionPool(1, 10, DATABASE_URL)
        print("✅ PostgreSQL bazasiga muvaffaqiyatli ulandi (Render / Remote PG).")
    except Exception as e:
        raise RuntimeError("PostgreSQL ulanishi muvaffaqiyatsiz. SQLite ga avtomatik o‘tish ma’lumotlarni ajratib qo‘yishi mumkin.") from e


class DBConnection:
    """PostgreSQL yoki SQLite uchun unifikatsiyalangan tranzaksion ulanish boshqaruvchisi."""
    def __init__(self):
        self.is_pg = IS_POSTGRES
        self.conn = None

    def __enter__(self):
        if self.is_pg and _pg_pool:
            self.conn = _pg_pool.getconn()
            self.conn.autocommit = False
            return self.conn
        else:
            self.conn = sqlite3.connect(SQLITE_DB_PATH, check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
            return self.conn

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.conn:
            try:
                if exc_type:
                    self.conn.rollback()
                else:
                    self.conn.commit()
            finally:
                if self.is_pg and _pg_pool:
                    _pg_pool.putconn(self.conn)
                else:
                    self.conn.close()


def get_db():
    return DBConnection()


# ---------------------------------------------------------------------------
# Fingerprint Yaratish (Foydalanuvchi ID si bilan unikal)
# ---------------------------------------------------------------------------
def user_fingerprint(user_id: str, d: str, desc: str, inc: float, exp: float) -> str:
    raw = f"{str(user_id).strip()}|{str(d)}|{str(desc).strip().lower()}|{round(float(inc), 2)}|{round(float(exp), 2)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Jadvallarni Yaratish va Migratsiya (Jadvallarni saqlagan holda)
# ---------------------------------------------------------------------------
def init_db():
    """Jadvallarni yaratadi va mavjud SQLite/PG jadvallarini yangi ustunlar bilan xavfsiz kengaytiradi."""
    with get_db() as conn:
        cur = conn.cursor()
        if IS_POSTGRES:
            # PostgreSQL sxemasi
            cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                telegram_id VARCHAR PRIMARY KEY,
                phone_number VARCHAR,
                first_name VARCHAR,
                last_name VARCHAR,
                username VARCHAR,
                status VARCHAR DEFAULT 'active',
                last_active TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS transactions (
                id SERIAL PRIMARY KEY,
                user_id VARCHAR NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
                tx_date DATE NOT NULL,
                description TEXT,
                category VARCHAR,
                income DOUBLE PRECISION DEFAULT 0.0,
                expense DOUBLE PRECISION DEFAULT 0.0,
                source VARCHAR DEFAULT 'Manual',
                fingerprint VARCHAR NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT uq_user_fingerprint UNIQUE (user_id, fingerprint)
            );
            CREATE INDEX IF NOT EXISTS idx_transactions_user_date ON transactions(user_id, tx_date DESC);
            """)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS budgets (
                id SERIAL PRIMARY KEY,
                user_id VARCHAR NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
                category VARCHAR NOT NULL,
                limit_amount DOUBLE PRECISION DEFAULT 0.0,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT uq_user_category UNIQUE (user_id, category)
            );
            """)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS admin_users (
                id SERIAL PRIMARY KEY,
                username VARCHAR UNIQUE NOT NULL,
                password_hash VARCHAR NOT NULL,
                full_name VARCHAR NOT NULL,
                role VARCHAR DEFAULT 'admin',
                is_active BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                last_login TIMESTAMP
            );
            """)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS audit_logs (
                id SERIAL PRIMARY KEY,
                admin_id INTEGER,
                admin_username VARCHAR,
                action VARCHAR NOT NULL,
                ip_address VARCHAR,
                details TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS savings_goals (
                id SERIAL PRIMARY KEY,
                user_id VARCHAR NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
                name VARCHAR NOT NULL,
                category VARCHAR NOT NULL,
                icon VARCHAR NOT NULL DEFAULT '🎯',
                target_amount DOUBLE PRECISION NOT NULL,
                initial_amount DOUBLE PRECISION NOT NULL DEFAULT 0,
                start_date VARCHAR NOT NULL,
                end_date VARCHAR NOT NULL,
                note TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS savings_transactions (
                id SERIAL PRIMARY KEY,
                goal_id INTEGER NOT NULL REFERENCES savings_goals(id) ON DELETE CASCADE,
                amount DOUBLE PRECISION NOT NULL,
                type VARCHAR NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS debts (
                id SERIAL PRIMARY KEY,
                user_id VARCHAR NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
                person_name VARCHAR NOT NULL,
                debt_type VARCHAR NOT NULL,
                amount DOUBLE PRECISION NOT NULL,
                taken_at VARCHAR NOT NULL,
                due_date VARCHAR NOT NULL,
                note TEXT,
                status VARCHAR DEFAULT 'active',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS debt_payments (
                id SERIAL PRIMARY KEY,
                debt_id INTEGER NOT NULL REFERENCES debts(id) ON DELETE CASCADE,
                amount DOUBLE PRECISION NOT NULL,
                paid_at VARCHAR NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS scheduled_payments (
                id SERIAL PRIMARY KEY,
                user_id VARCHAR NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
                name VARCHAR NOT NULL,
                amount DOUBLE PRECISION NOT NULL,
                pay_date VARCHAR NOT NULL,
                category VARCHAR NOT NULL,
                repeat_interval VARCHAR NOT NULL DEFAULT 'monthly',
                status VARCHAR DEFAULT 'pending',
                note TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS notifications (
                id SERIAL PRIMARY KEY,
                user_id VARCHAR NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
                type VARCHAR NOT NULL,
                payload TEXT NOT NULL,
                sent_at VARCHAR,
                status VARCHAR NOT NULL DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS notification_settings (
                user_id VARCHAR PRIMARY KEY REFERENCES users(telegram_id) ON DELETE CASCADE,
                daily_tip_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                daily_tip_time VARCHAR NOT NULL DEFAULT '09:00',
                inactivity_reminder_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                inactivity_reminder_time VARCHAR NOT NULL DEFAULT '19:00',
                daily_report_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                daily_report_time VARCHAR NOT NULL DEFAULT '21:00',
                weekly_report_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                weekly_report_time VARCHAR NOT NULL DEFAULT '21:00',
                monthly_report_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                monthly_report_time VARCHAR NOT NULL DEFAULT '09:00',
                budget_alerts_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                goal_alerts_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                payment_reminders_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                timezone VARCHAR NOT NULL DEFAULT 'Asia/Tashkent',
                last_tip_id INTEGER,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS notification_logs (
                id SERIAL PRIMARY KEY,
                user_id VARCHAR NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
                notification_type VARCHAR NOT NULL,
                title VARCHAR,
                message TEXT NOT NULL,
                idempotency_key VARCHAR NOT NULL UNIQUE,
                status VARCHAR NOT NULL DEFAULT 'pending',
                error_message TEXT,
                sent_at VARCHAR,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_notif_logs_user_created ON notification_logs(user_id, created_at DESC);
            CREATE TABLE IF NOT EXISTS scheduled_notifications (
                id SERIAL PRIMARY KEY,
                user_id VARCHAR NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
                notification_type VARCHAR NOT NULL,
                scheduled_for VARCHAR NOT NULL,
                payload TEXT NOT NULL DEFAULT '{}',
                status VARCHAR NOT NULL DEFAULT 'pending',
                idempotency_key VARCHAR NOT NULL UNIQUE,
                sent_at VARCHAR,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_sched_notif_status_time ON scheduled_notifications(status, scheduled_for);
            CREATE TABLE IF NOT EXISTS financial_tips (
                id SERIAL PRIMARY KEY,
                category VARCHAR NOT NULL,
                title VARCHAR NOT NULL,
                content TEXT NOT NULL,
                is_active BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """)
        else:
            # SQLite sxemasi
            cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                telegram_id TEXT PRIMARY KEY,
                phone_number TEXT,
                first_name TEXT,
                last_name TEXT,
                username TEXT,
                status TEXT DEFAULT 'active',
                last_active TEXT DEFAULT CURRENT_TIMESTAMP,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            """)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT DEFAULT '5377564628',
                tx_date TEXT NOT NULL,
                description TEXT,
                category TEXT,
                income REAL DEFAULT 0,
                expense REAL DEFAULT 0,
                source TEXT DEFAULT 'Manual',
                fingerprint TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            """)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS budgets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT DEFAULT '5377564628',
                category TEXT NOT NULL,
                limit_amount REAL DEFAULT 0,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            """)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS admin_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                full_name TEXT NOT NULL,
                role TEXT DEFAULT 'admin',
                is_active INTEGER DEFAULT 1,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                last_login TEXT
            );
            """)
            cur.executescript("""
            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_id INTEGER,
                admin_username TEXT,
                action TEXT NOT NULL,
                ip_address TEXT,
                details TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS savings_goals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                icon TEXT NOT NULL DEFAULT '🎯',
                target_amount REAL NOT NULL,
                initial_amount REAL NOT NULL DEFAULT 0,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                note TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS savings_transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                goal_id INTEGER NOT NULL REFERENCES savings_goals(id) ON DELETE CASCADE,
                amount REAL NOT NULL,
                type TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS debts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                person_name TEXT NOT NULL,
                debt_type TEXT NOT NULL,
                amount REAL NOT NULL,
                taken_at TEXT NOT NULL,
                due_date TEXT NOT NULL,
                note TEXT,
                status TEXT DEFAULT 'active',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS debt_payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                debt_id INTEGER NOT NULL REFERENCES debts(id) ON DELETE CASCADE,
                amount REAL NOT NULL,
                paid_at TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS scheduled_payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                amount REAL NOT NULL,
                pay_date TEXT NOT NULL,
                category TEXT NOT NULL,
                repeat_interval TEXT NOT NULL DEFAULT 'monthly',
                status TEXT DEFAULT 'pending',
                note TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                type TEXT NOT NULL,
                payload TEXT NOT NULL,
                sent_at TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS notification_settings (
                user_id TEXT PRIMARY KEY,
                daily_tip_enabled INTEGER NOT NULL DEFAULT 1,
                daily_tip_time TEXT NOT NULL DEFAULT '09:00',
                inactivity_reminder_enabled INTEGER NOT NULL DEFAULT 1,
                inactivity_reminder_time TEXT NOT NULL DEFAULT '19:00',
                daily_report_enabled INTEGER NOT NULL DEFAULT 1,
                daily_report_time TEXT NOT NULL DEFAULT '21:00',
                weekly_report_enabled INTEGER NOT NULL DEFAULT 1,
                weekly_report_time TEXT NOT NULL DEFAULT '21:00',
                monthly_report_enabled INTEGER NOT NULL DEFAULT 1,
                monthly_report_time TEXT NOT NULL DEFAULT '09:00',
                budget_alerts_enabled INTEGER NOT NULL DEFAULT 1,
                goal_alerts_enabled INTEGER NOT NULL DEFAULT 1,
                payment_reminders_enabled INTEGER NOT NULL DEFAULT 1,
                timezone TEXT NOT NULL DEFAULT 'Asia/Tashkent',
                last_tip_id INTEGER,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS notification_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                notification_type TEXT NOT NULL,
                title TEXT,
                message TEXT NOT NULL,
                idempotency_key TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL DEFAULT 'pending',
                error_message TEXT,
                sent_at TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_notif_logs_user_created ON notification_logs(user_id, created_at DESC);
            CREATE TABLE IF NOT EXISTS scheduled_notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                notification_type TEXT NOT NULL,
                scheduled_for TEXT NOT NULL,
                payload TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'pending',
                idempotency_key TEXT NOT NULL UNIQUE,
                sent_at TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_sched_notif_status_time ON scheduled_notifications(status, scheduled_for);
            CREATE TABLE IF NOT EXISTS financial_tips (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            """)

            # Mavjud SQLite jadvallariga user_id ustunini xavfsiz qo'shish (ma'lumotlarni saqlagan holda)
            try:
                cur.execute("PRAGMA table_info(transactions)")
                cols = [c[1] for c in cur.fetchall()]
                if "user_id" not in cols:
                    cur.execute("ALTER TABLE transactions ADD COLUMN user_id TEXT DEFAULT '5377564628'")
            except Exception:
                pass

            try:
                cur.execute("PRAGMA table_info(budgets)")
                cols = [c[1] for c in cur.fetchall()]
                if "user_id" not in cols:
                    cur.execute("ALTER TABLE budgets ADD COLUMN user_id TEXT DEFAULT '5377564628'")
            except Exception:
                pass

            # SQLite uchun unikal indeks
            try:
                cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_uq_user_fingerprint ON transactions(user_id, fingerprint)")
            except Exception:
                pass

        # Moliyaviy maslahatlar jadvalini boshlang'ich o'zbekcha maslahatlar bilan to'ldirish
        _seed_financial_tips_cursor(cur)


DEFAULT_FINANCIAL_TIPS = [
    (
        "Jamg‘arma",
        "50/30/20 qoidasi",
        "Har oylik daromadingizning 50% qismini zaruriy ehtiyojlarga, 30% qismini shaxsiy istaklarga va kamida 20% qismini jamg‘armaga ajrating.",
    ),
    (
        "Jamg‘arma",
        "Avval o‘zingizga to‘lang",
        "Daromad kelgan zahoti xarajat qilishdan oldin kamida 10% qismini alohida maqsad yoki favqulodda jamg‘armaga o‘tkazing.",
    ),
    (
        "Xarajatlarni boshqarish",
        "24 soatlik qoida",
        "Rejadan tashqari xarid qilishdan oldin 24 soat kuting. Ko‘pincha bir kundan keyin bu xarid unchalik zarur emasligi ma’lum bo‘ladi.",
    ),
    (
        "Byudjet",
        "Kategoriya limitlari",
        "Eng ko‘p pul ketadigan 3 ta kategoriya (masalan, oziq-ovqat, transport, kofe) uchun oylik limit belgilang — bu oy oxiridagi kutilmagan taqchillikning oldini oladi.",
    ),
    (
        "Moliyaviy intizom",
        "Har bir summani qayd eting",
        "Mayda kundalik xarajatlarni (taksi, ichimlik, shirinlik) ham darhol yozib boring. Oy oxirida aynan mayda xarajatlar byudjetning katta qismini egallashi mumkin.",
    ),
    (
        "Maqsadlar",
        "Katta maqsadni kichik qadamlarga bo‘ling",
        "Yillik katta moliyaviy maqsadingizni 12 oyga yoki haftalarga bo‘lib chiqing. Har oy aniq belgilangan summani ajratish natijaga tezroq olib keladi.",
    ),
    (
        "Jamg‘arma",
        "Favqulodda xavfsizlik yostig‘i",
        "Kutilmagan vaziyatlar uchun kamida 3–6 oylik asosiy xarajatlaringizga teng zaxira jamg‘arma yaratish moliyaviy xotirjamlik beradi.",
    ),
    (
        "Xarajatlarni boshqarish",
        "Obunalar auditi",
        "Har oy oxirida ishlatmayotgan pullik obunalar va xizmatlarni tekshirib, keraksizlarini bekor qiling — yil davomida katta mablag‘ tejaladi.",
    ),
    (
        "Moliyaviy intizom",
        "Qarzlarni nazoratda tuting",
        "Yangi qarz olishdan oldin joriy majburiyatlaringiz oy daromadingizning 30% idan oshmasligiga ishonch hosil qiling.",
    ),
    (
        "Byudjet",
        "Bozorlik ro‘yxati bilan xarid qiling",
        "Do‘konga borishdan oldin aniq ro‘yxat tuzib oling. Bu ortiqcha va impulsiv xarajatlarning 20–25% gacha qisqarishiga yordam beradi.",
    ),
]


def _seed_financial_tips_cursor(cur) -> None:
    try:
        cur.execute("SELECT COUNT(*) FROM financial_tips")
        count = cur.fetchone()[0]
        if count == 0:
            ph = "%s" if IS_POSTGRES else "?"
            for cat, title, content in DEFAULT_FINANCIAL_TIPS:
                cur.execute(
                    f"INSERT INTO financial_tips (category, title, content, is_active) VALUES ({ph}, {ph}, {ph}, {ph})",
                    (cat, title, content, True if IS_POSTGRES else 1),
                )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Foydalanuvchi CRUD Funksiyalari
# ---------------------------------------------------------------------------
def get_user(telegram_id: str) -> Optional[Dict[str, Any]]:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"""
            SELECT telegram_id, phone_number, first_name, last_name, username, status, last_active, created_at
            FROM users WHERE telegram_id = {ph}
        """, (str(telegram_id),))
        row = cur.fetchone()
        if not row:
            return None
        if hasattr(row, "keys"):
            return dict(row)
        return {
            "telegram_id": row[0],
            "phone_number": row[1] or "",
            "first_name": row[2] or "",
            "last_name": row[3] or "",
            "username": row[4] or "",
            "status": row[5] or "active",
            "last_active": str(row[6]),
            "created_at": str(row[7]),
        }


def user_exists(telegram_id: str) -> bool:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"SELECT 1 FROM users WHERE telegram_id = {ph}", (str(telegram_id),))
        return cur.fetchone() is not None


def register_or_update_user(
    telegram_id: str,
    phone_number: str = "",
    first_name: str = "",
    last_name: str = "",
    username: str = "",
) -> Dict[str, Any]:
    """
    Yangi foydalanuvchini ro'yxatdan o'tkazadi yoki mavjudini yangilaydi.
    Qayta /start bosilganda dublikat akkaunt ochilmaydi!
    """
    tg_id = str(telegram_id).strip()
    phone = str(phone_number or "").strip()
    f_name = str(first_name or "").strip()
    l_name = str(last_name or "").strip()
    u_name = str(username or "").strip()

    with get_db() as conn:
        cur = conn.cursor()
        if IS_POSTGRES:
            cur.execute("""
                INSERT INTO users (telegram_id, phone_number, first_name, last_name, username, status, last_active, created_at)
                VALUES (%s, %s, %s, %s, %s, 'active', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                ON CONFLICT (telegram_id) DO UPDATE SET
                    first_name = CASE WHEN EXCLUDED.first_name <> '' THEN EXCLUDED.first_name ELSE users.first_name END,
                    last_name = CASE WHEN EXCLUDED.last_name <> '' THEN EXCLUDED.last_name ELSE users.last_name END,
                    username = CASE WHEN EXCLUDED.username <> '' THEN EXCLUDED.username ELSE users.username END,
                    phone_number = CASE WHEN EXCLUDED.phone_number <> '' THEN EXCLUDED.phone_number ELSE users.phone_number END,
                    last_active = CURRENT_TIMESTAMP
            """, (tg_id, phone, f_name, l_name, u_name))
        else:
            cur.execute("""
                INSERT INTO users (telegram_id, phone_number, first_name, last_name, username, status, last_active, created_at)
                VALUES (?, ?, ?, ?, ?, 'active', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                ON CONFLICT (telegram_id) DO UPDATE SET
                    first_name = CASE WHEN excluded.first_name <> '' THEN excluded.first_name ELSE users.first_name END,
                    last_name = CASE WHEN excluded.last_name <> '' THEN excluded.last_name ELSE users.last_name END,
                    username = CASE WHEN excluded.username <> '' THEN excluded.username ELSE users.username END,
                    phone_number = CASE WHEN excluded.phone_number <> '' THEN excluded.phone_number ELSE users.phone_number END,
                    last_active = CURRENT_TIMESTAMP
            """, (tg_id, phone, f_name, l_name, u_name))

    return get_user(tg_id)


def update_user_activity(telegram_id: str):
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"UPDATE users SET last_active = CURRENT_TIMESTAMP WHERE telegram_id = {ph}", (str(telegram_id),))


def update_user_status(telegram_id: str, status: str):
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"UPDATE users SET status = {ph} WHERE telegram_id = {ph}", (status, str(telegram_id)))


def get_all_users() -> List[Dict[str, Any]]:
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT telegram_id, phone_number, first_name, last_name, username, status, last_active, created_at
            FROM users ORDER BY created_at DESC
        """)
        rows = cur.fetchall()
        result = []
        for r in rows:
            if hasattr(r, "keys"):
                result.append(dict(r))
            else:
                result.append({
                    "telegram_id": r[0],
                    "phone_number": r[1] or "",
                    "first_name": r[2] or "",
                    "last_name": r[3] or "",
                    "username": r[4] or "",
                    "status": r[5] or "active",
                    "last_active": str(r[6]),
                    "created_at": str(r[7]),
                })
        return result


def delete_all_users() -> None:
    """Barcha foydalanuvchilar va ularga tegishli barcha moliyaviy/bildirishnoma ma'lumotlarini tozalash."""
    user_tables = [
        "savings_transactions",
        "savings_goals",
        "debt_payments",
        "debts",
        "scheduled_payments",
        "notifications",
        "notification_logs",
        "scheduled_notifications",
        "notification_settings",
        "transactions",
        "budgets",
        "users",
    ]
    with get_db() as conn:
        cur = conn.cursor()
        for tbl in user_tables:
            try:
                cur.execute(f"DELETE FROM {tbl}")
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Tranzaksiyalar CRUD (Foydalanuvchi hisobiga bog'langan)
# ---------------------------------------------------------------------------
def add_transaction(
    user_id: str,
    tx_date: Any,
    description: str,
    category: str,
    income: float,
    expense: float,
    source: str = "Manual",
    allow_duplicate: bool = True,
) -> Optional[int]:
    """
    Foydalanuvchining shaxsiy akkauntiga tranzaksiya qo'shadi.
    allow_duplicate=False bo'lsa (masalan, Excel import), takroriy yozuvda None qaytaradi.
    """
    u_id = str(user_id).strip()
    # Foydalanuvchi mavjudligini ta'minlaymiz
    if not user_exists(u_id):
        register_or_update_user(u_id, first_name="Foydalanuvchi")

    d_str = str(tx_date)
    fp = user_fingerprint(u_id, d_str, description, income, expense)
    if allow_duplicate:
        fp = f"{fp}_{uuid.uuid4().hex[:12]}"

    with get_db() as conn:
        cur = conn.cursor()
        if IS_POSTGRES:
            try:
                cur.execute("""
                    INSERT INTO transactions
                    (user_id, tx_date, description, category, income, expense, source, fingerprint)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                """, (u_id, d_str, str(description or ""), str(category or "Boshqa"), float(income), float(expense), source, fp))
                row = cur.fetchone()
                return row[0] if row else None
            except psycopg2.errors.UniqueViolation:
                return None
        else:
            try:
                cur.execute("""
                    INSERT INTO transactions
                    (user_id, tx_date, description, category, income, expense, source, fingerprint)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (u_id, d_str, str(description or ""), str(category or "Boshqa"), float(income), float(expense), source, fp))
                return cur.lastrowid
            except sqlite3.IntegrityError as e:
                if "UNIQUE constraint failed" in str(e):
                    return None
                raise


def get_transaction(user_id: str, tx_id: int) -> Optional[Dict[str, Any]]:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(
            f"SELECT id, user_id, tx_date, description, category, income, expense, source FROM transactions WHERE id = {ph} AND user_id = {ph}",
            (int(tx_id), str(user_id)),
        )
        row = cur.fetchone()
        if not row:
            return None
        return {
            "id": row[0],
            "user_id": row[1],
            "tx_date": str(row[2]),
            "description": row[3] or "",
            "category": row[4] or "Boshqa",
            "income": float(row[5] or 0.0),
            "expense": float(row[6] or 0.0),
            "source": row[7] or "",
        }


def delete_transaction(user_id: str, tx_id: int) -> bool:
    """Foydalanuvchining faqat O'Z tranzaksiyasini o'chirishga ruxsat beradi."""
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"DELETE FROM transactions WHERE id = {ph} AND user_id = {ph}", (int(tx_id), str(user_id)))
        return cur.rowcount > 0


def delete_matching_transaction(
    user_id: str,
    tx_date: str,
    income: float,
    expense: float,
    category: str = "",
    description: str = "",
) -> bool:
    """Botda bekor qilingan tranzaksiyani Render/App bazasidan ham moslab o'chiradi."""
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(
            f"""
            SELECT id FROM transactions
            WHERE user_id = {ph}
              AND CAST(tx_date AS TEXT) = {ph}
              AND ABS(COALESCE(income, 0) - {ph}) < 0.01
              AND ABS(COALESCE(expense, 0) - {ph}) < 0.01
              AND COALESCE(description, '') = {ph}
            ORDER BY id DESC
            LIMIT 1
            """,
            (str(user_id), str(tx_date), float(income), float(expense), str(description or "")),
        )
        row = cur.fetchone()
        if not row:
            cur.execute(
                f"""
                SELECT id FROM transactions
                WHERE user_id = {ph}
                  AND CAST(tx_date AS TEXT) = {ph}
                  AND ABS(COALESCE(income, 0) - {ph}) < 0.01
                  AND ABS(COALESCE(expense, 0) - {ph}) < 0.01
                ORDER BY id DESC
                LIMIT 1
                """,
                (str(user_id), str(tx_date), float(income), float(expense)),
            )
            row = cur.fetchone()
        if not row:
            return False
        cur.execute(f"DELETE FROM transactions WHERE id = {ph} AND user_id = {ph}", (int(row[0]), str(user_id)))
        return cur.rowcount > 0


def update_matching_transaction_category(
    user_id: str,
    tx_date: str,
    income: float,
    expense: float,
    description: str,
    new_category: str,
) -> bool:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(
            f"""
            SELECT id FROM transactions
            WHERE user_id = {ph}
              AND CAST(tx_date AS TEXT) = {ph}
              AND ABS(COALESCE(income, 0) - {ph}) < 0.01
              AND ABS(COALESCE(expense, 0) - {ph}) < 0.01
              AND COALESCE(description, '') = {ph}
            ORDER BY id DESC
            LIMIT 1
            """,
            (str(user_id), str(tx_date), float(income), float(expense), str(description or "")),
        )
        row = cur.fetchone()
        if not row:
            return False
        cur.execute(
            f"UPDATE transactions SET category = {ph}, updated_at = CURRENT_TIMESTAMP WHERE id = {ph} AND user_id = {ph}",
            (str(new_category), int(row[0]), str(user_id)),
        )
        return cur.rowcount > 0


def update_transaction_category(user_id: str, tx_id: int, category: str) -> bool:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(
            f"UPDATE transactions SET category = {ph}, updated_at = CURRENT_TIMESTAMP WHERE id = {ph} AND user_id = {ph}",
            (str(category), int(tx_id), str(user_id))
        )
        return cur.rowcount > 0


def load_data(user_id: Optional[str] = None) -> pd.DataFrame:
    """
    Tranzaksiyalarni Pandas DataFrame ko'rinishida qaytaradi.
    user_id berilsa, FAQAT shu foydalanuvchining ma'lumotlari yuklanadi.
    """
    with get_db() as conn:
        if user_id is not None:
            query = "SELECT * FROM transactions WHERE user_id = %s ORDER BY tx_date DESC, id DESC" if IS_POSTGRES \
                    else "SELECT * FROM transactions WHERE user_id = ? ORDER BY tx_date DESC, id DESC"
            params = (str(user_id),)
        else:
            query = "SELECT * FROM transactions ORDER BY tx_date DESC, id DESC"
            params = ()

        if IS_POSTGRES:
            cur = conn.cursor()
            cur.execute(query, params)
            rows = cur.fetchall()
            col_names = [desc[0] for desc in cur.description] if cur.description else []
            return pd.DataFrame(rows, columns=col_names)
        else:
            return pd.read_sql_query(query, conn, params=params)


def delete_all_transactions(user_id: Optional[str] = None):
    with get_db() as conn:
        cur = conn.cursor()
        if user_id:
            ph = "%s" if IS_POSTGRES else "?"
            cur.execute(f"DELETE FROM transactions WHERE user_id = {ph}", (str(user_id),))
        else:
            cur.execute("DELETE FROM transactions")


def delete_transactions_by_period(user_id: str, period: str = "all") -> int:
    """Foydalanuvchining tanlangan davr bo'yicha tranzaksiyalarini o'chiradi (day, week, month, all)."""
    u_id = str(user_id).strip()
    today = date.today()
    start_date = None
    if period == "day":
        start_date = today.isoformat()
    elif period == "week":
        start_date = (today - timedelta(days=6)).isoformat()
    elif period == "month":
        start_date = (today - timedelta(days=29)).isoformat()

    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        if start_date:
            cur.execute(
                f"DELETE FROM transactions WHERE user_id = {ph} AND tx_date >= {ph}",
                (u_id, start_date),
            )
        else:
            cur.execute(f"DELETE FROM transactions WHERE user_id = {ph}", (u_id,))
        return cur.rowcount or 0


# ---------------------------------------------------------------------------
# Byudjetlar (Foydalanuvchi hisobiga bog'langan)
# ---------------------------------------------------------------------------
def save_budget(user_id: str, category: str, limit_amount: float):
    u_id = str(user_id).strip()
    with get_db() as conn:
        cur = conn.cursor()
        if IS_POSTGRES:
            cur.execute("""
                INSERT INTO budgets (user_id, category, limit_amount, updated_at)
                VALUES (%s, %s, %s, CURRENT_TIMESTAMP)
                ON CONFLICT (user_id, category)
                DO UPDATE SET limit_amount = EXCLUDED.limit_amount, updated_at = CURRENT_TIMESTAMP
            """, (u_id, category, float(limit_amount)))
        else:
            # SQLite da mavjudligini tekshirib yangilaymiz
            cur.execute("SELECT id FROM budgets WHERE user_id = ? AND category = ?", (u_id, category))
            row = cur.fetchone()
            if row:
                cur.execute("UPDATE budgets SET limit_amount = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (float(limit_amount), row[0]))
            else:
                cur.execute("INSERT INTO budgets (user_id, category, limit_amount) VALUES (?, ?, ?)", (u_id, category, float(limit_amount)))


def load_budgets(user_id: str) -> pd.DataFrame:
    with get_db() as conn:
        u_id = str(user_id).strip()
        if IS_POSTGRES:
            cur = conn.cursor()
            cur.execute("SELECT category, limit_amount FROM budgets WHERE user_id = %s ORDER BY category ASC", (u_id,))
            rows = cur.fetchall()
            col_names = [d[0] for d in cur.description] if cur.description else ["category", "limit_amount"]
            return pd.DataFrame(rows, columns=col_names)
        else:
            return pd.read_sql_query("SELECT category, limit_amount FROM budgets WHERE user_id = ? ORDER BY category ASC", conn, params=(u_id,))


# ---------------------------------------------------------------------------
# Admin & Audit Log Funksiyalari
# ---------------------------------------------------------------------------
def hash_password(password: str) -> str:
    salt = b"hamyon_admin_salt_sec_2026"
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100000)
    import binascii
    return binascii.hexlify(dk).decode("utf-8")


def verify_password(password: str, hashed: str) -> bool:
    return hash_password(password) == hashed


def init_default_admin():
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM admin_users")
        count = cur.fetchone()[0]
        if count == 0:
            pass_hash = hash_password("admin123")
            ph = "%s" if IS_POSTGRES else "?"
            cur.execute(f"""
                INSERT INTO admin_users (username, password_hash, full_name, role, is_active)
                VALUES ({ph}, {ph}, {ph}, {ph}, {ph})
            """, ("admin", pass_hash, "Bosh Administrator", "superadmin", 1 if not IS_POSTGRES else True))


def get_admin_by_username(username: str) -> Optional[Dict[str, Any]]:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"SELECT id, username, password_hash, full_name, role, is_active, last_login FROM admin_users WHERE username = {ph}", (username,))
        row = cur.fetchone()
        if not row:
            return None
        return {
            "id": row[0],
            "username": row[1],
            "password_hash": row[2],
            "full_name": row[3],
            "role": row[4],
            "is_active": bool(row[5]),
            "last_login": str(row[6]) if row[6] else None
        }


def add_audit_log(admin_id: Optional[int], admin_username: str, action: str, ip_address: str = "", details: str = ""):
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"""
            INSERT INTO audit_logs (admin_id, admin_username, action, ip_address, details)
            VALUES ({ph}, {ph}, {ph}, {ph}, {ph})
        """, (admin_id, admin_username, action, ip_address, details))


def get_audit_logs(limit: int = 100) -> List[Dict[str, Any]]:
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT id, admin_id, admin_username, action, ip_address, details, created_at FROM audit_logs ORDER BY id DESC LIMIT {int(limit)}")
        rows = cur.fetchall()
        logs = []
        for r in rows:
            logs.append({
                "id": r[0],
                "admin_id": r[1],
                "admin_username": r[2],
                "action": r[3],
                "ip_address": r[4],
                "details": r[5],
                "created_at": str(r[6])
            })
        return logs


# ---------------------------------------------------------------------------
# SQLite dan PostgreSQL ga Migratsiya Qilish Skripti
# ---------------------------------------------------------------------------
def migrate_sqlite_to_postgres(sqlite_path: str = SQLITE_DB_PATH, default_user_id: str = "5377564628"):
    """
    SQLite hamyon.db dagi foydalanuvchilar va tranzaksiyalarni
    hech qanday ma'lumotni yo'qotmasdan PostgreSQL ga xavfsiz ko'chiradi.
    """
    if not IS_POSTGRES:
        print("Migratsiya uchun PostgreSQL ulanishi faol emas (DATABASE_URL yo'q).")
        return {"status": "skipped", "message": "PostgreSQL faol emas"}

    if not os.path.exists(sqlite_path):
        return {"status": "error", "message": f"{sqlite_path} fayli topilmadi"}

    sqlite_conn = sqlite3.connect(sqlite_path)
    sqlite_cur = sqlite_conn.cursor()

    migrated_users = 0
    migrated_txs = 0

    try:
        # 1. Foydalanuvchilarni ko'chirish
        sqlite_cur.execute("SELECT telegram_id, phone_number, first_name, last_name, username, status, created_at FROM users")
        users = sqlite_cur.fetchall()
        for u in users:
            register_or_update_user(
                telegram_id=u[0],
                phone_number=u[1] or "",
                first_name=u[2] or "",
                last_name=u[3] or "",
                username=u[4] or "",
            )
            migrated_users += 1

        # 2. Tranzaksiyalarni ko'chirish
        sqlite_cur.execute("PRAGMA table_info(transactions)")
        cols = [c[1] for c in sqlite_cur.fetchall()]
        has_uid = "user_id" in cols

        if has_uid:
            sqlite_cur.execute("SELECT user_id, tx_date, description, category, income, expense, source FROM transactions")
        else:
            sqlite_cur.execute("SELECT tx_date, description, category, income, expense, source FROM transactions")

        rows = sqlite_cur.fetchall()
        for r in rows:
            if has_uid:
                u_id = r[0] or default_user_id
                tx_date, desc, cat, inc, exp, src = r[1], r[2], r[3], r[4], r[5], r[6]
            else:
                u_id = default_user_id
                tx_date, desc, cat, inc, exp, src = r[0], r[1], r[2], r[3], r[4], r[5]

            add_transaction(
                user_id=u_id,
                tx_date=tx_date,
                description=desc,
                category=cat,
                income=inc,
                expense=exp,
                source=src or "Migrated",
            )
            migrated_txs += 1

        return {
            "status": "success",
            "migrated_users": migrated_users,
            "migrated_transactions": migrated_txs
        }
    finally:
        sqlite_conn.close()



# ---------------------------------------------------------------------------
# REJALAR (PLANS) MODULLARI: MAQSADLAR, QARZLAR, REJALASHTIRILGAN TO'LOVLAR
# ---------------------------------------------------------------------------
def get_savings_goals(user_id: str) -> List[Dict[str, Any]]:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"""
            SELECT id, user_id, name, category, icon, target_amount, initial_amount, start_date, end_date, note, created_at, updated_at
            FROM savings_goals
            WHERE user_id = {ph}
            ORDER BY id DESC
        """, (str(user_id),))
        rows = cur.fetchall()
        cols = ["id", "user_id", "name", "category", "icon", "target_amount", "initial_amount", "start_date", "end_date", "note", "created_at", "updated_at"]
        return [dict(zip(cols, r)) for r in rows]

def add_savings_goal(user_id: str, name: str, category: str, icon: str, target_amount: float, initial_amount: float, start_date: str, end_date: str, note: str = "") -> Dict[str, Any]:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"""
            INSERT INTO savings_goals (user_id, name, category, icon, target_amount, initial_amount, start_date, end_date, note)
            VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph})
        """, (str(user_id), name, category, icon or "🎯", float(target_amount), float(initial_amount or 0), str(start_date), str(end_date), note or ""))
        goal_id = cur.lastrowid if not IS_POSTGRES else cur.execute("SELECT LASTVAL()").fetchone()[0]
        return {"id": goal_id, "name": name, "target_amount": target_amount, "initial_amount": initial_amount}

def update_savings_goal(user_id: str, goal_id: int, name: str, category: str, icon: str, target_amount: float, end_date: str, note: str = "") -> bool:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"""
            UPDATE savings_goals
            SET name = {ph}, category = {ph}, icon = {ph}, target_amount = {ph}, end_date = {ph}, note = {ph}, updated_at = CURRENT_TIMESTAMP
            WHERE id = {ph} AND user_id = {ph}
        """, (name, category, icon, float(target_amount), str(end_date), note, int(goal_id), str(user_id)))
        return cur.rowcount > 0

def delete_savings_goal(user_id: str, goal_id: int) -> bool:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"DELETE FROM savings_transactions WHERE goal_id = {ph}", (int(goal_id),))
        cur.execute(f"DELETE FROM savings_goals WHERE id = {ph} AND user_id = {ph}", (int(goal_id), str(user_id)))
        return cur.rowcount > 0

def transact_savings_goal(user_id: str, goal_id: int, amount: float, tx_type: str = "deposit") -> Dict[str, Any]:
    """Jamg'armaga pul qo'shish yoki yechish. Xarajatda dublyaj bo'lmasligi uchun ichki transfer sifatida yuritiladi."""
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"SELECT initial_amount, target_amount, name FROM savings_goals WHERE id = {ph} AND user_id = {ph}", (int(goal_id), str(user_id)))
        row = cur.fetchone()
        if not row:
            return {"success": False, "error": "Maqsad topilmadi"}
        current_amount, target, name = float(row[0]), float(row[1]), row[2]
        amt = float(amount)
        if tx_type == "withdraw" and amt > current_amount:
            return {"success": False, "error": "Mablag' yetarli emas"}
        new_amount = current_amount + amt if tx_type == "deposit" else current_amount - amt
        cur.execute(f"INSERT INTO savings_transactions (goal_id, amount, type) VALUES ({ph}, {ph}, {ph})", (int(goal_id), amt, tx_type))
        cur.execute(f"UPDATE savings_goals SET initial_amount = {ph}, updated_at = CURRENT_TIMESTAMP WHERE id = {ph}", (new_amount, int(goal_id)))
        is_completed = (new_amount >= target) and (tx_type == "deposit")
        return {"success": True, "new_amount": new_amount, "target_amount": target, "is_completed": is_completed, "name": name}

# Qarzlar
def get_debts(user_id: str) -> List[Dict[str, Any]]:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"""
            SELECT id, user_id, person_name, debt_type, amount, taken_at, due_date, note, status, created_at, updated_at
            FROM debts
            WHERE user_id = {ph}
            ORDER BY status ASC, due_date ASC
        """, (str(user_id),))
        rows = cur.fetchall()
        cols = ["id", "user_id", "person_name", "debt_type", "amount", "taken_at", "due_date", "note", "status", "created_at", "updated_at"]
        return [dict(zip(cols, r)) for r in rows]

def add_debt(user_id: str, person_name: str, debt_type: str, amount: float, taken_at: str, due_date: str, note: str = "") -> Dict[str, Any]:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"""
            INSERT INTO debts (user_id, person_name, debt_type, amount, taken_at, due_date, note, status)
            VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, 'active')
        """, (str(user_id), person_name, debt_type, float(amount), str(taken_at), str(due_date), note or ""))
        debt_id = cur.lastrowid if not IS_POSTGRES else cur.execute("SELECT LASTVAL()").fetchone()[0]
        return {"id": debt_id, "person_name": person_name, "amount": amount, "debt_type": debt_type}

def repay_debt(user_id: str, debt_id: int, amount: float) -> Dict[str, Any]:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"SELECT amount, person_name, debt_type FROM debts WHERE id = {ph} AND user_id = {ph}", (int(debt_id), str(user_id)))
        row = cur.fetchone()
        if not row:
            return {"success": False, "error": "Qarz topilmadi"}
        current_amount, person, dtype = float(row[0]), row[1], row[2]
        amt = float(amount)
        new_amount = max(0.0, current_amount - amt)
        new_status = "paid" if new_amount <= 0 else "active"
        cur.execute(f"INSERT INTO debt_payments (debt_id, amount, paid_at) VALUES ({ph}, {ph}, CURRENT_TIMESTAMP)", (int(debt_id), amt))
        cur.execute(f"UPDATE debts SET amount = {ph}, status = {ph}, updated_at = CURRENT_TIMESTAMP WHERE id = {ph}", (new_amount, new_status, int(debt_id)))
        return {"success": True, "remaining_amount": new_amount, "status": new_status, "person_name": person}

def delete_debt(user_id: str, debt_id: int) -> bool:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"DELETE FROM debt_payments WHERE debt_id = {ph}", (int(debt_id),))
        cur.execute(f"DELETE FROM debts WHERE id = {ph} AND user_id = {ph}", (int(debt_id), str(user_id)))
        return cur.rowcount > 0

# Rejalashtirilgan to'lovlar
def get_scheduled_payments(user_id: str) -> List[Dict[str, Any]]:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"""
            SELECT id, user_id, name, amount, pay_date, category, repeat_interval, status, note, created_at, updated_at
            FROM scheduled_payments
            WHERE user_id = {ph}
            ORDER BY status ASC, pay_date ASC
        """, (str(user_id),))
        rows = cur.fetchall()
        cols = ["id", "user_id", "name", "amount", "pay_date", "category", "repeat_interval", "status", "note", "created_at", "updated_at"]
        return [dict(zip(cols, r)) for r in rows]

def add_scheduled_payment(user_id: str, name: str, amount: float, pay_date: str, category: str, repeat_interval: str = "monthly", note: str = "") -> Dict[str, Any]:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"""
            INSERT INTO scheduled_payments (user_id, name, amount, pay_date, category, repeat_interval, status, note)
            VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, 'pending', {ph})
        """, (str(user_id), name, float(amount), str(pay_date), category, repeat_interval or "monthly", note or ""))
        p_id = cur.lastrowid if not IS_POSTGRES else cur.execute("SELECT LASTVAL()").fetchone()[0]

    # 1 kun oldingi bildirishnomani scheduled_notifications jadvaliga yozib qo'yamiz
    try:
        import json as _json
        pay_dt = datetime.strptime(str(pay_date), "%Y-%m-%d").date()
        remind_dt = pay_dt - timedelta(days=1)
        scheduled_for = f"{remind_dt.isoformat()} 09:00"
        idem_key = f"payment_reminder:{str(user_id)}:{p_id}:{pay_date}"
        payload_json = _json.dumps({
            "payment_id": p_id,
            "name": name,
            "amount": float(amount),
            "pay_date": str(pay_date),
            "category": category,
        }, ensure_ascii=False)
        upsert_scheduled_notification(
            user_id=str(user_id),
            notification_type="payment_reminder",
            scheduled_for=scheduled_for,
            payload_json=payload_json,
            idempotency_key=idem_key,
        )
    except Exception:
        pass

    return {"id": p_id, "name": name, "amount": amount, "pay_date": pay_date}

def complete_scheduled_payment(user_id: str, payment_id: int) -> Dict[str, Any]:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"SELECT name, amount, category, pay_date, status FROM scheduled_payments WHERE id = {ph} AND user_id = {ph}", (int(payment_id), str(user_id)))
        row = cur.fetchone()
        if not row:
            return {"success": False, "error": "To'lov topilmadi"}
        name, amount, category, pdate, status = row[0], float(row[1]), row[2], row[3], row[4]
        if status == "paid":
            return {"success": False, "error": "Ushbu to'lov allaqachon to'langan"}
        # Xarajat tranzaksiyasini avtomatik yaratish
        add_transaction(
            user_id=str(user_id),
            tx_date=str(date.today()),
            description=f"To'lov: {name}",
            category=category or "Kommunal",
            income=0.0,
            expense=amount,
            source="Rejalashtirilgan to'lov"
        )
        cur.execute(f"UPDATE scheduled_payments SET status = 'paid', updated_at = CURRENT_TIMESTAMP WHERE id = {ph}", (int(payment_id),))
        try:
            cur.execute(f"UPDATE scheduled_notifications SET status = 'cancelled' WHERE user_id = {ph} AND idempotency_key = {ph} AND status = 'pending'", (str(user_id), f"payment_reminder:{str(user_id)}:{payment_id}:{pdate}"))
        except Exception:
            pass
        return {"success": True, "name": name, "amount": amount, "category": category or "Kommunal"}

def delete_scheduled_payment(user_id: str, payment_id: int) -> bool:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"SELECT pay_date FROM scheduled_payments WHERE id = {ph} AND user_id = {ph}", (int(payment_id), str(user_id)))
        row = cur.fetchone()
        if row:
            pdate = row[0]
            try:
                cur.execute(
                    f"UPDATE scheduled_notifications SET status = 'cancelled' WHERE user_id = {ph} AND idempotency_key = {ph} AND status = 'pending'",
                    (str(user_id), f"payment_reminder:{str(user_id)}:{payment_id}:{pdate}"),
                )
            except Exception:
                pass
        cur.execute(f"DELETE FROM scheduled_payments WHERE id = {ph} AND user_id = {ph}", (int(payment_id), str(user_id)))
        return cur.rowcount > 0


# ---------------------------------------------------------------------------
# SMART BILDIRISHNOMALAR (NOTIFICATIONS) CRUD VA IDEMPOTENCY FUNKSIYALARI
# ---------------------------------------------------------------------------
DEFAULT_NOTIFICATION_SETTINGS = {
    "daily_tip_enabled": True,
    "daily_tip_time": "09:00",
    "inactivity_reminder_enabled": True,
    "inactivity_reminder_time": "19:00",
    "daily_report_enabled": True,
    "daily_report_time": "21:00",
    "weekly_report_enabled": True,
    "weekly_report_time": "21:00",
    "monthly_report_enabled": True,
    "monthly_report_time": "09:00",
    "budget_alerts_enabled": True,
    "goal_alerts_enabled": True,
    "payment_reminders_enabled": True,
    "timezone": "Asia/Tashkent",
    "last_tip_id": None,
}

_NOTIF_SETTING_COLS = [
    "user_id",
    "daily_tip_enabled",
    "daily_tip_time",
    "inactivity_reminder_enabled",
    "inactivity_reminder_time",
    "daily_report_enabled",
    "daily_report_time",
    "weekly_report_enabled",
    "weekly_report_time",
    "monthly_report_enabled",
    "monthly_report_time",
    "budget_alerts_enabled",
    "goal_alerts_enabled",
    "payment_reminders_enabled",
    "timezone",
    "last_tip_id",
    "updated_at",
]


def _row_to_notif_settings(row) -> Dict[str, Any]:
    d = dict(zip(_NOTIF_SETTING_COLS, row))
    for k in (
        "daily_tip_enabled",
        "inactivity_reminder_enabled",
        "daily_report_enabled",
        "weekly_report_enabled",
        "monthly_report_enabled",
        "budget_alerts_enabled",
        "goal_alerts_enabled",
        "payment_reminders_enabled",
    ):
        d[k] = bool(d[k])
    d["updated_at"] = str(d["updated_at"]) if d.get("updated_at") else None
    return d


def get_notification_settings(user_id: str) -> Dict[str, Any]:
    u_id = str(user_id).strip()
    if not user_exists(u_id):
        register_or_update_user(u_id, first_name="Foydalanuvchi")

    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cols_sql = ", ".join(_NOTIF_SETTING_COLS)
        cur.execute(f"SELECT {cols_sql} FROM notification_settings WHERE user_id = {ph}", (u_id,))
        row = cur.fetchone()
        if not row:
            if IS_POSTGRES:
                cur.execute(
                    "INSERT INTO notification_settings (user_id) VALUES (%s) ON CONFLICT (user_id) DO NOTHING",
                    (u_id,),
                )
            else:
                cur.execute(
                    "INSERT OR IGNORE INTO notification_settings (user_id) VALUES (?)",
                    (u_id,),
                )
            cur.execute(f"SELECT {cols_sql} FROM notification_settings WHERE user_id = {ph}", (u_id,))
            row = cur.fetchone()
        return _row_to_notif_settings(row)


def update_notification_settings(user_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
    u_id = str(user_id).strip()
    get_notification_settings(u_id)

    bool_fields = {
        "daily_tip_enabled",
        "inactivity_reminder_enabled",
        "daily_report_enabled",
        "weekly_report_enabled",
        "monthly_report_enabled",
        "budget_alerts_enabled",
        "goal_alerts_enabled",
        "payment_reminders_enabled",
    }
    time_fields = {
        "daily_tip_time",
        "inactivity_reminder_time",
        "daily_report_time",
        "weekly_report_time",
        "monthly_report_time",
    }

    set_clauses = []
    values = []
    for k, v in updates.items():
        if v is None:
            continue
        if k in bool_fields:
            set_clauses.append(f"{k} = {'%s' if IS_POSTGRES else '?'}")
            values.append(bool(v) if IS_POSTGRES else (1 if bool(v) else 0))
        elif k in time_fields:
            # HH:MM formatini tekshirish
            val_str = str(v).strip()
            try:
                parts = val_str.split(":")
                hh, mm = int(parts[0]), int(parts[1])
                if not (0 <= hh <= 23 and 0 <= mm <= 59):
                    raise ValueError("Vaqt oralig'i noto'g'ri")
                val_str = f"{hh:02d}:{mm:02d}"
            except Exception:
                raise ValueError(f"Noto'g'ri vaqt formati ({k}): {v}. HH:MM bo'lishi kerak.")
            set_clauses.append(f"{k} = {'%s' if IS_POSTGRES else '?'}")
            values.append(val_str)
        elif k == "timezone":
            set_clauses.append(f"timezone = {'%s' if IS_POSTGRES else '?'}")
            values.append(str(v).strip() or "Asia/Tashkent")

    if set_clauses:
        ph = "%s" if IS_POSTGRES else "?"
        values.append(u_id)
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                f"UPDATE notification_settings SET {', '.join(set_clauses)}, updated_at = CURRENT_TIMESTAMP WHERE user_id = {ph}",
                tuple(values),
            )

    return get_notification_settings(u_id)


def update_last_tip_id(user_id: str, tip_id: int) -> None:
    u_id = str(user_id).strip()
    get_notification_settings(u_id)
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(
            f"UPDATE notification_settings SET last_tip_id = {ph}, updated_at = CURRENT_TIMESTAMP WHERE user_id = {ph}",
            (int(tip_id), u_id),
        )


def get_next_financial_tip(user_id: str, last_tip_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Ketma-ket bir xil maslahat tushmasligini ta'minlab keyingi faol maslahatni tanlaydi."""
    if last_tip_id is None:
        settings = get_notification_settings(user_id)
        last_tip_id = settings.get("last_tip_id")

    with get_db() as conn:
        cur = conn.cursor()
        active_val = True if IS_POSTGRES else 1
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(
            f"SELECT id, category, title, content FROM financial_tips WHERE is_active = {ph} ORDER BY id ASC",
            (active_val,),
        )
        rows = cur.fetchall()
        if not rows:
            return None

        tips = [{"id": r[0], "category": r[1], "title": r[2], "content": r[3]} for r in rows]
        if len(tips) == 1:
            return tips[0]

        if last_tip_id is not None:
            for idx, t in enumerate(tips):
                if t["id"] == int(last_tip_id):
                    return tips[(idx + 1) % len(tips)]
        return tips[0]


def claim_notification_log(
    user_id: str,
    notification_type: str,
    title: str,
    message: str,
    idempotency_key: str,
) -> Optional[int]:
    """
    Idempotency kaliti yordamida xabarni yuborish huquqini atomar band qiladi.
    Agar shu idempotency_key allaqachon mavjud bo'lsa None qaytaradi (takroriy yuborilmaydi).
    """
    u_id = str(user_id).strip()
    with get_db() as conn:
        cur = conn.cursor()
        if IS_POSTGRES:
            cur.execute("""
                INSERT INTO notification_logs (user_id, notification_type, title, message, idempotency_key, status)
                VALUES (%s, %s, %s, %s, %s, 'pending')
                ON CONFLICT (idempotency_key) DO NOTHING
                RETURNING id
            """, (u_id, notification_type, title, message, idempotency_key))
            row = cur.fetchone()
            return row[0] if row else None
        else:
            cur.execute("""
                INSERT OR IGNORE INTO notification_logs (user_id, notification_type, title, message, idempotency_key, status)
                VALUES (?, ?, ?, ?, ?, 'pending')
            """, (u_id, notification_type, title, message, idempotency_key))
            if cur.rowcount == 0:
                return None
            return cur.lastrowid


def finalize_notification_log(
    log_id: int,
    status: str,
    error_message: str = "",
    sent_at: Optional[str] = None,
) -> None:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(
            f"UPDATE notification_logs SET status = {ph}, error_message = {ph}, sent_at = {ph} WHERE id = {ph}",
            (status, str(error_message or ""), sent_at, int(log_id)),
        )


def get_notification_history(user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
    u_id = str(user_id).strip()
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"""
            SELECT id, user_id, notification_type, title, message, idempotency_key, status, error_message, sent_at, created_at
            FROM notification_logs
            WHERE user_id = {ph}
            ORDER BY id DESC
            LIMIT {int(limit)}
        """, (u_id,))
        rows = cur.fetchall()
        cols = ["id", "user_id", "notification_type", "title", "message", "idempotency_key", "status", "error_message", "sent_at", "created_at"]
        res = []
        for r in rows:
            item = dict(zip(cols, r))
            item["sent_at"] = str(item["sent_at"]) if item.get("sent_at") else None
            item["created_at"] = str(item["created_at"]) if item.get("created_at") else None
            res.append(item)
        return res


def get_all_active_users_with_settings() -> List[Dict[str, Any]]:
    """Faol foydalanuvchilar va ularning bildirishnoma sozlamalarini qaytaradi."""
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT telegram_id, first_name, last_name, username, status, created_at
            FROM users
            WHERE status = 'active' OR status IS NULL
        """)
        users = cur.fetchall()

    result = []
    for u in users:
        tg_id = str(u[0])
        settings = get_notification_settings(tg_id)
        result.append({
            "telegram_id": tg_id,
            "first_name": u[1] or u[3] or "Do‘st",
            "last_name": u[2] or "",
            "username": u[3] or "",
            "created_at": str(u[5]) if u[5] else "",
            "settings": settings,
        })
    return result


def get_user_transactions_on_date(user_id: str, target_date_str: str) -> int:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(
            f"SELECT COUNT(*) FROM transactions WHERE user_id = {ph} AND CAST(tx_date AS TEXT) LIKE {ph}",
            (str(user_id), f"{target_date_str}%"),
        )
        return int(cur.fetchone()[0] or 0)


def get_user_category_month_expense(user_id: str, category: str, month_prefix: str) -> float:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(
            f"""
            SELECT COALESCE(SUM(expense), 0)
            FROM transactions
            WHERE user_id = {ph} AND category = {ph} AND CAST(tx_date AS TEXT) LIKE {ph}
            """,
            (str(user_id), str(category), f"{month_prefix}%"),
        )
        return float(cur.fetchone()[0] or 0.0)


def upsert_scheduled_notification(
    user_id: str,
    notification_type: str,
    scheduled_for: str,
    payload_json: str,
    idempotency_key: str,
) -> None:
    with get_db() as conn:
        cur = conn.cursor()
        if IS_POSTGRES:
            cur.execute("""
                INSERT INTO scheduled_notifications (user_id, notification_type, scheduled_for, payload, status, idempotency_key)
                VALUES (%s, %s, %s, %s, 'pending', %s)
                ON CONFLICT (idempotency_key) DO NOTHING
            """, (str(user_id), notification_type, scheduled_for, payload_json, idempotency_key))
        else:
            cur.execute("""
                INSERT OR IGNORE INTO scheduled_notifications (user_id, notification_type, scheduled_for, payload, status, idempotency_key)
                VALUES (?, ?, ?, ?, 'pending', ?)
            """, (str(user_id), notification_type, scheduled_for, payload_json, idempotency_key))


def get_due_scheduled_notifications(now_tashkent_str: str) -> List[Dict[str, Any]]:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"""
            SELECT id, user_id, notification_type, scheduled_for, payload, idempotency_key
            FROM scheduled_notifications
            WHERE status = 'pending' AND scheduled_for <= {ph}
            ORDER BY scheduled_for ASC
        """, (now_tashkent_str,))
        rows = cur.fetchall()
        cols = ["id", "user_id", "notification_type", "scheduled_for", "payload", "idempotency_key"]
        return [dict(zip(cols, r)) for r in rows]


def mark_scheduled_notification(sched_id: int, status: str, sent_at: Optional[str] = None) -> None:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(
            f"UPDATE scheduled_notifications SET status = {ph}, sent_at = {ph} WHERE id = {ph}",
            (status, sent_at, int(sched_id)),
        )


def get_pending_payments_due_on(target_date_str: str) -> List[Dict[str, Any]]:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"""
            SELECT id, user_id, name, amount, pay_date, category, repeat_interval, note
            FROM scheduled_payments
            WHERE status = 'pending' AND pay_date = {ph}
        """, (target_date_str,))
        rows = cur.fetchall()
        cols = ["id", "user_id", "name", "amount", "pay_date", "category", "repeat_interval", "note"]
        return [dict(zip(cols, r)) for r in rows]


def get_admin_plans_overview(limit: int = 50) -> Dict[str, Any]:
    """Admin panel uchun barcha foydalanuvchilarning Rejalar statistikasi."""
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT g.id, g.user_id, COALESCE(u.first_name, g.user_id), g.name, g.category,
                   g.target_amount, g.initial_amount, g.end_date
            FROM savings_goals g
            LEFT JOIN users u ON u.telegram_id = g.user_id
            ORDER BY g.id DESC LIMIT %s
        """ % (int(limit),))
        goals = [
            {
                "id": r[0], "user_id": r[1], "user_name": r[2], "name": r[3], "category": r[4],
                "target_amount": float(r[5] or 0), "initial_amount": float(r[6] or 0), "end_date": str(r[7] or ""),
            }
            for r in cur.fetchall()
        ]

        cur.execute("""
            SELECT d.id, d.user_id, COALESCE(u.first_name, d.user_id), d.person_name,
                   d.debt_type, d.amount, d.due_date, d.status
            FROM debts d
            LEFT JOIN users u ON u.telegram_id = d.user_id
            ORDER BY d.id DESC LIMIT %s
        """ % (int(limit),))
        debts = [
            {
                "id": r[0], "user_id": r[1], "user_name": r[2], "person_name": r[3],
                "debt_type": r[4], "amount": float(r[5] or 0), "due_date": str(r[6] or ""), "status": r[7],
            }
            for r in cur.fetchall()
        ]

        cur.execute("""
            SELECT p.id, p.user_id, COALESCE(u.first_name, p.user_id), p.name,
                   p.category, p.amount, p.pay_date, p.repeat_interval, p.status
            FROM scheduled_payments p
            LEFT JOIN users u ON u.telegram_id = p.user_id
            ORDER BY p.id DESC LIMIT %s
        """ % (int(limit),))
        payments = [
            {
                "id": r[0], "user_id": r[1], "user_name": r[2], "name": r[3],
                "category": r[4], "amount": float(r[5] or 0), "pay_date": str(r[6] or ""),
                "repeat_interval": r[7], "status": r[8],
            }
            for r in cur.fetchall()
        ]

        cur.execute("SELECT COUNT(*), COALESCE(SUM(target_amount), 0), COALESCE(SUM(initial_amount), 0) FROM savings_goals")
        g_cnt, g_target, g_saved = cur.fetchone()
        cur.execute("SELECT COUNT(*), COALESCE(SUM(amount), 0) FROM debts WHERE status = 'active'")
        d_cnt, d_total = cur.fetchone()
        cur.execute("SELECT COUNT(*), COALESCE(SUM(amount), 0) FROM scheduled_payments WHERE status = 'pending'")
        p_cnt, p_total = cur.fetchone()
        cur.execute("SELECT COUNT(*) FROM budgets")
        b_cnt = cur.fetchone()[0]

        return {
            "summary": {
                "goals_count": int(g_cnt or 0),
                "goals_target_total": float(g_target or 0),
                "goals_saved_total": float(g_saved or 0),
                "active_debts_count": int(d_cnt or 0),
                "active_debts_total": float(d_total or 0),
                "pending_payments_count": int(p_cnt or 0),
                "pending_payments_total": float(p_total or 0),
                "budgets_count": int(b_cnt or 0),
            },
            "goals": goals,
            "debts": debts,
            "payments": payments,
        }


def get_admin_notifications_overview(limit: int = 80) -> Dict[str, Any]:
    """Admin panel uchun bildirishnomalar loglari, statistikasi va moliyaviy maslahatlar."""
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("SELECT status, COUNT(*) FROM notification_logs GROUP BY status")
        status_counts = {str(r[0]): int(r[1]) for r in cur.fetchall()}

        cur.execute("SELECT COUNT(*) FROM scheduled_notifications WHERE status = 'pending'")
        pending_queue = int(cur.fetchone()[0] or 0)

        cur.execute(f"""
            SELECT l.id, l.user_id, COALESCE(u.first_name, l.user_id), l.notification_type,
                   l.title, l.status, l.error_message, l.sent_at, l.created_at
            FROM notification_logs l
            LEFT JOIN users u ON u.telegram_id = l.user_id
            ORDER BY l.id DESC
            LIMIT {int(limit)}
        """)
        logs = [
            {
                "id": r[0],
                "user_id": r[1],
                "user_name": r[2],
                "notification_type": r[3],
                "title": r[4],
                "status": r[5],
                "error_message": r[6] or "",
                "sent_at": str(r[7]) if r[7] else None,
                "created_at": str(r[8]) if r[8] else None,
            }
            for r in cur.fetchall()
        ]

        cur.execute("SELECT id, category, title, content, is_active, created_at FROM financial_tips ORDER BY id DESC")
        tips = [
            {
                "id": r[0],
                "category": r[1],
                "title": r[2],
                "content": r[3],
                "is_active": bool(r[4]),
                "created_at": str(r[5]) if r[5] else None,
            }
            for r in cur.fetchall()
        ]

        return {
            "stats": {
                "sent": status_counts.get("sent", 0),
                "blocked": status_counts.get("blocked", 0),
                "failed": status_counts.get("failed", 0),
                "pending": status_counts.get("pending", 0),
                "pending_queue": pending_queue,
                "active_tips": len([t for t in tips if t["is_active"]]),
            },
            "logs": logs,
            "tips": tips,
        }


def add_financial_tip(category: str, title: str, content: str) -> Dict[str, Any]:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        active_val = True if IS_POSTGRES else 1
        cur.execute(
            f"INSERT INTO financial_tips (category, title, content, is_active) VALUES ({ph}, {ph}, {ph}, {ph})",
            (category.strip(), title.strip(), content.strip(), active_val),
        )
        tip_id = cur.lastrowid if not IS_POSTGRES else cur.execute("SELECT LASTVAL()").fetchone()[0]
        return {"id": tip_id, "category": category, "title": title, "content": content, "is_active": True}


def toggle_financial_tip(tip_id: int, is_active: bool) -> bool:
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        val = bool(is_active) if IS_POSTGRES else (1 if is_active else 0)
        cur.execute(f"UPDATE financial_tips SET is_active = {ph} WHERE id = {ph}", (val, int(tip_id)))
        return cur.rowcount > 0


# Avtomatik ishga tushganda jadvallarni tekshirib tayyorlash
init_db()
init_default_admin()
