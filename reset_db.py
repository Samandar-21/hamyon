import os
import sqlite3
from db import init_db, init_default_admin, delete_all_users, SQLITE_DB_PATH, IS_POSTGRES, _pg_pool


def reset_sqlite():
    """Delete the local SQLite DB file (if it exists) and recreate empty tables."""
    if os.path.exists(SQLITE_DB_PATH):
        try:
            os.remove(SQLITE_DB_PATH)
            print(f"✅ SQLite DB '{SQLITE_DB_PATH}' o'chirildi.")
            init_db()
            init_default_admin()
            print("✅ Bo'sh ma'lumotlar bazasi yaratildi.")
            return
        except Exception as e:
            print(f"⚠️ Faylni o'chirib bo'lmadi ({e}), jadvallar ichidan tozalanmoqda...")
            delete_all_users()
            print("✅ Barcha foydalanuvchilar va ma'lumotlar jadvallardan tozalandi.")
            return
    init_db()
    init_default_admin()
    print("✅ Bo'sh ma'lumotlar bazasi yaratildi.")


def reset_postgres():
    """PostgreSQL bazasini tozalash – barcha foydalanuvchi va moliyaviy jadvallarni tozalaydi."""
    if not IS_POSTGRES:
        print("⚠️ PostgreSQL konfiguratsiyasi yo'q, bu funksiya ishlamadi.")
        return
    delete_all_users()
    print("✅ PostgreSQL dagi barcha foydalanuvchilar va ma'lumotlar tozalandi.")


if __name__ == "__main__":
    if IS_POSTGRES:
        reset_postgres()
    else:
        reset_sqlite()
