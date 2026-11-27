import os
import sqlite3
from db import init_db, SQLITE_DB_PATH, IS_POSTGRES, _pg_pool


def reset_sqlite():
    """Delete the local SQLite DB file (if it exists) and recreate empty tables."""
    if os.path.exists(SQLITE_DB_PATH):
        try:
            os.remove(SQLITE_DB_PATH)
            print(f"✅ SQLite DB '{SQLITE_DB_PATH}' o'chirildi.")
        except Exception as e:
            print(f"❌ SQLite DB ni o'chirishda xato: {e}")
    else:
        print("✅ SQLite DB allaqachon mavjud emas.")
    # Yangi bo'sh DB yaratish (init_db ichida CREATE TABLE lar mavjud)
    init_db()
    print("✅ Bo'sh ma'lumotlar bazasi yaratildi.")


def reset_postgres():
    """PostgreSQL bazasini tozalash – barcha jadvallarni tozalaydi (DROP + CREATE)."""
    if not IS_POSTGRES:
        print("⚠️ PostgreSQL konfiguratsiyasi yo'q, bu funksiya ishlamagani.")
        return
    try:
        # Get a connection from the pool
        conn = _pg_pool.getconn()
        cur = conn.cursor()
        # O'chirish va qayta yaratish (faqat jadvallar)
        tables = ["audit_logs", "admin_users", "budgets", "transactions", "users"]
        for tbl in tables:
            cur.execute(f"DROP TABLE IF EXISTS {tbl} CASCADE;")
        conn.commit()
        print("✅ PostgreSQL jadvallari o'chirildi.")
    except Exception as e:
        print(f"❌ PostgreSQL ni tozalashda xato: {e}")
    finally:
        if conn:
            _pg_pool.putconn(conn)
    # Qayta yaratish
    init_db()
    print("✅ PostgreSQL bo'sh ma'lumotlar bazasi yaratildi.")

if __name__ == "__main__":
    if IS_POSTGRES:
        reset_postgres()
    else:
        reset_sqlite()
