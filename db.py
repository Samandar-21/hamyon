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
            cur.execute("""
            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_id INTEGER,
                admin_username TEXT,
                action TEXT NOT NULL,
                ip_address TEXT,
                details TEXT,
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
    """Barcha foydalanuvchilar, tranzaksiyalar va byudjetlarni tozalash (to'liq reset)."""
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM transactions")
        cur.execute("DELETE FROM budgets")
        cur.execute("DELETE FROM users")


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


def delete_transaction(user_id: str, tx_id: int) -> bool:
    """Foydalanuvchining faqat O'Z tranzaksiyasini o'chirishga ruxsat beradi."""
    with get_db() as conn:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        cur.execute(f"DELETE FROM transactions WHERE id = {ph} AND user_id = {ph}", (int(tx_id), str(user_id)))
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


# Avtomatik ishga tushganda jadvallarni tekshirib tayyorlash
init_db()
init_default_admin()
