-- Migration: Add Smart Notifications System tables
-- Run after taking a DB backup (e.g. pg_dump or sqlite3 .backup).
-- Note: db.init_db() also creates these tables idempotently for both SQLite and PostgreSQL.

-- 1. User notification preferences (synced between Telegram Bot and Mini App)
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

-- 2. Persistent notification logs with idempotency_key to prevent duplicates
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

-- 3. Persistent scheduled notifications queue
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

-- 4. Financial tips in Uzbek
CREATE TABLE IF NOT EXISTS financial_tips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
