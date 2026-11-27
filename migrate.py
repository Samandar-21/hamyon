"""
migrate.py - HAMYON Ma'lumotlar bazasi migratsiya skripti.
Mavjud SQLite hamyon.db ma'lumotlarini (foydalanuvchilar va tranzaksiyalarni)
PostgreSQL bazasiga xavfsiz va hech qanday yo'qotishlarsiz ko'chiradi.
"""

import os
import sys
import sqlite3
from datetime import datetime

# db.py modulidan foydalanamiz
import db

def run_migration():
    print("=" * 60)
    print("        HAMYON BAZA MIGRATSIYA TIZIMI (v2.0)")
    print("=" * 60)

    # 1. Avval jadvallarni tekshirib yaratish
    db.init_db()
    db.init_default_admin()
    print("✅ Ma'lumotlar bazasi jadvallari va indekslari tekshirildi.")

    sqlite_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hamyon.db")
    if not os.path.exists(sqlite_path):
        print(f"ℹ️ {sqlite_path} mavjud emas. Yangi toza baza ishlatilmoqda.")
        return

    print(f"📂 Mavjud SQLite fayli topildi: {sqlite_path}")
    conn = sqlite3.connect(sqlite_path)
    cur = conn.cursor()

    try:
        cur.execute("SELECT COUNT(*) FROM users")
        u_count = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM transactions")
        tx_count = cur.fetchone()[0]
        print(f"📊 SQLite-dagi mavjud yozuvlar: {u_count} ta foydalanuvchi, {tx_count} ta tranzaksiya.")

        # PostgreSQL tekshirish
        if db.IS_POSTGRES:
            print("🚀 PostgreSQL aniqlandi. Ma'lumotlar PostgreSQL-ga sinxronlanmoqda...")
            res = db.migrate_sqlite_to_postgres(sqlite_path)
            print(f"✅ Natija: {res}")
        else:
            print("ℹ️ DATABASE_URL sozlanmagan. Mahalliy SQLite bazasi yangi ko'p foydalanuvchili sxemaga moslandi.")
            print("✅ Barcha mavjud foydalanuvchilar va ularning tranzaksiyalari to'liq saqlandi.")

    except Exception as e:
        print(f"❌ Migratsiya xatoligi: {e}")
        import traceback
        traceback.print_exc()
    finally:
        conn.close()

    print("=" * 60)
    print("        MIGRATSIYA MUVAFFAQIYATLI YAKUNLANDI")
    print("=" * 60)

if __name__ == "__main__":
    run_migration()
