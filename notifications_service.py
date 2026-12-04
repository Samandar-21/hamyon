import html
import json
import logging
import os
import time
import urllib.parse
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx
import pandas as pd

import db
from wallet_analytics import category_expenses, get_dashboard_metrics

logger = logging.getLogger(__name__)

try:
    from zoneinfo import ZoneInfo
    TASHKENT_TZ = ZoneInfo("Asia/Tashkent")
except Exception:
    TASHKENT_TZ = timezone(timedelta(hours=5), name="Asia/Tashkent")


def now_tashkent() -> datetime:
    """Asia/Tashkent vaqt mintaqasidagi joriy vaqtni qaytaradi."""
    return datetime.now(TASHKENT_TZ)


def _fmt_uzs(amount: float) -> str:
    val = float(amount or 0)
    return f"{val:,.0f} so‘m".replace(",", " ")


def _get_webapp_url(user_id: Optional[str] = None, user_name: Optional[str] = None) -> Optional[str]:
    base = os.environ.get("TELEGRAM_WEBAPP_URL", "https://hamyon-acc2.onrender.com").strip()
    if not base.startswith("https://"):
        return None
    params = {}
    if user_id:
        params["uid"] = str(user_id)
    if user_name:
        params["name"] = str(user_name)
    if params:
        sep = "&" if "?" in base else "?"
        return f"{base}{sep}{urllib.parse.urlencode(params)}"
    return base


def _mini_app_markup(user_id: Optional[str] = None, user_name: Optional[str] = None) -> Optional[Dict[str, Any]]:
    url = _get_webapp_url(user_id=user_id, user_name=user_name)
    if not url:
        return None
    return {
        "inline_keyboard": [
            [{"text": "📱 Mini App'ni ochish", "web_app": {"url": url}}]
        ]
    }


def _default_telegram_sender(
    chat_id: str,
    text: str,
    reply_markup: Optional[Dict[str, Any]] = None,
    parse_mode: str = "HTML",
) -> Tuple[str, str]:
    """
    Telegram Bot API orqali xabar yuboradi.
    Qaytaradi: (status, error_message) -> status: 'sent' | 'blocked' | 'failed'
    """
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        return "failed", "TELEGRAM_BOT_TOKEN sozlanmagan"

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload: Dict[str, Any] = {
        "chat_id": str(chat_id),
        "text": text,
        "parse_mode": parse_mode,
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup

    max_attempts = 2
    for attempt in range(max_attempts):
        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.post(url, json=payload)

            if resp.status_code == 200:
                data = resp.json()
                if data.get("ok"):
                    return "sent", ""
                return "failed", data.get("description", "Telegram API ok=false")

            if resp.status_code == 403:
                return "blocked", "Foydalanuvchi botni bloklagan (403 Forbidden)"

            if resp.status_code == 429:
                retry_after = 1
                try:
                    retry_after = int(resp.json().get("parameters", {}).get("retry_after", 1))
                except Exception:
                    pass
                if attempt == 0:
                    time.sleep(min(max(retry_after, 1), 5))
                    continue
                return "failed", f"Rate limit (429), retry_after={retry_after}s"

            return "failed", f"HTTP {resp.status_code}: {resp.text[:250]}"
        except Exception as exc:
            if attempt == 0:
                time.sleep(0.5)
                continue
            return "failed", f"Tarmoq xatoligi: {exc}"

    return "failed", "Yuborishda noma'lum xatolik"


def dispatch_notification(
    user_id: str,
    notification_type: str,
    title: str,
    message: str,
    idempotency_key: str,
    reply_markup: Optional[Dict[str, Any]] = None,
    parse_mode: str = "HTML",
    sender: Optional[Callable[..., Tuple[str, str]]] = None,
) -> Dict[str, Any]:
    """
    Idempotency kaliti bilan xabarni faqat bir marta yuboradi va natijani notification_logs ga saqlaydi.
    """
    log_id = db.claim_notification_log(
        user_id=str(user_id),
        notification_type=notification_type,
        title=title,
        message=message,
        idempotency_key=idempotency_key,
    )
    if log_id is None:
        return {"sent": False, "skipped": True, "reason": "duplicate", "idempotency_key": idempotency_key}

    send_fn = sender or _default_telegram_sender
    status, error_msg = send_fn(
        chat_id=str(user_id),
        text=message,
        reply_markup=reply_markup,
        parse_mode=parse_mode,
    )
    sent_at = now_tashkent().isoformat() if status == "sent" else None
    db.finalize_notification_log(log_id=log_id, status=status, error_message=error_msg, sent_at=sent_at)

    if status == "blocked":
        logger.warning("Bot bloklangan: user_id=%s, type=%s", user_id, notification_type)
    elif status == "failed":
        logger.error("Bildirishnoma yuborilmadi: user_id=%s, type=%s, err=%s", user_id, notification_type, error_msg)

    return {
        "sent": status == "sent",
        "status": status,
        "error": error_msg,
        "log_id": log_id,
        "idempotency_key": idempotency_key,
    }


def _compute_period_bounds(period_type: str, ref_date: Optional[date] = None) -> Tuple[date, date, str]:
    ref = ref_date or now_tashkent().date()
    if period_type == "daily":
        return ref, ref, f"Kunlik hisobot ({ref.isoformat()})"
    if period_type == "weekly":
        start = ref - timedelta(days=6)
        return start, ref, f"Haftalik hisobot ({start.isoformat()} — {ref.isoformat()})"
    if period_type == "monthly":
        first_of_this_month = ref.replace(day=1)
        prev_end = first_of_this_month - timedelta(days=1)
        prev_start = prev_end.replace(day=1)
        month_names = {
            1: "Yanvar", 2: "Fevral", 3: "Mart", 4: "Aprel", 5: "May", 6: "Iyun",
            7: "Iyul", 8: "Avgust", 9: "Sentabr", 10: "Oktabr", 11: "Noyabr", 12: "Dekabr",
        }
        m_name = month_names.get(prev_start.month, str(prev_start.month))
        return prev_start, prev_end, f"Oylik hisobot ({m_name} {prev_start.year})"
    raise ValueError(f"Noto'g'ri hisobot davri: {period_type}")


def build_financial_report(
    user_id: str,
    period_type: str = "daily",
    ref_date: Optional[date] = None,
) -> Dict[str, Any]:
    """
    Haqiqiy ma'lumotlar bazasi asosida kunlik, haftalik yoki oylik hisobotni shakllantiradi.
    Soxta yoki hardcoded moliyaviy raqamlar ishlatilmaydi.
    """
    user = db.get_user(str(user_id)) or {}
    first_name = (user.get("first_name") or user.get("username") or "Foydalanuvchi").strip()

    start_d, end_d, period_label = _compute_period_bounds(period_type, ref_date=ref_date)
    raw_df = db.load_data(user_id=str(user_id))

    if raw_df.empty:
        total_income = 0.0
        total_expense = 0.0
        current_balance = 0.0
        top_cat = None
        top_cat_amount = 0.0
        tx_count = 0
    else:
        all_metrics = get_dashboard_metrics(raw_df)
        current_balance = float(all_metrics.get("balance", 0.0))

        tx_dates = raw_df["tx_date"].astype(str).str.slice(0, 10)
        period_df = raw_df[(tx_dates >= start_d.isoformat()) & (tx_dates <= end_d.isoformat())]
        tx_count = len(period_df)

        total_income = float(period_df["income"].fillna(0).sum()) if not period_df.empty else 0.0
        total_expense = float(period_df["expense"].fillna(0).sum()) if not period_df.empty else 0.0

        cat_df = category_expenses(period_df)
        if not cat_df.empty:
            top_cat = str(cat_df.iloc[0]["category"])
            top_cat_amount = float(cat_df.iloc[0]["expense"])
        else:
            top_cat = None
            top_cat_amount = 0.0

    net_result = total_income - total_expense

    # Dinamik moliyaviy tavsiya
    if tx_count == 0:
        advice = "Ushbu davrda operatsiyalar qayd etilmagan. Aniq tahlil uchun kirim va chiqimlarni kiritib boring."
    elif total_expense > total_income and total_income > 0:
        advice = (
            f"Chiqimlar kirimdan {_fmt_uzs(total_expense - total_income)} ga oshdi. "
            f"Eng katta xarajat ({top_cat or 'Boshqa'}) bo‘yicha limit qo‘yishni tavsiya qilamiz."
        )
    elif total_expense > 0 and total_income == 0:
        advice = (
            f"Davr davomida faqat xarajatlar ({_fmt_uzs(total_expense)}) kuzatildi. "
            f"Asosiy ulush «{top_cat or 'Boshqa'}» kategoriyasiga to‘g‘ri keldi."
        )
    elif net_result > 0:
        save_suggestion = round(net_result * 0.2)
        advice = (
            f"Ajoyib natija! Sof foydangiz {_fmt_uzs(net_result)}. "
            f"Shundan kamida {_fmt_uzs(save_suggestion)} qismini moliyaviy maqsadlaringizga ajratishingiz mumkin."
        )
    else:
        advice = "Kirim va chiqimlaringiz muvozanatda. Moliyaviy intizomni shu tarzda davom ettiring!"

    safe_name = html.escape(first_name)
    safe_period = html.escape(period_label)
    safe_top_cat = html.escape(top_cat) if top_cat else None
    safe_advice = html.escape(advice)

    net_prefix = "+" if net_result > 0 else ""
    top_cat_line = (
        f"🔥 <b>Eng ko‘p xarajat:</b> {safe_top_cat} ({_fmt_uzs(top_cat_amount)})"
        if safe_top_cat
        else "🔥 <b>Eng ko‘p xarajat:</b> Hozircha xarajatlar yo‘q"
    )

    text = (
        f"📊 <b>HAMYON — {safe_period}</b>\n\n"
        f"👤 <b>Foydalanuvchi:</b> {safe_name}\n"
        f"🗓 <b>Hisobot davri:</b> {safe_period}\n\n"
        f"📈 <b>Jami kirim:</b> +{_fmt_uzs(total_income)}\n"
        f"📉 <b>Jami chiqim:</b> -{_fmt_uzs(total_expense)}\n"
        f"⚖️ <b>Sof moliyaviy natija:</b> {net_prefix}{_fmt_uzs(net_result)}\n"
        f"💰 <b>Joriy balans:</b> {_fmt_uzs(current_balance)}\n"
        f"{top_cat_line}\n\n"
        f"💡 <b>Moliyaviy tavsiya:</b>\n{safe_advice}"
    )

    return {
        "user_id": str(user_id),
        "first_name": first_name,
        "period_type": period_type,
        "period_label": period_label,
        "start_date": start_d.isoformat(),
        "end_date": end_d.isoformat(),
        "total_income": total_income,
        "total_expense": total_expense,
        "net_result": net_result,
        "current_balance": current_balance,
        "top_category": top_cat,
        "top_category_amount": top_cat_amount,
        "advice": advice,
        "text": text,
        "reply_markup": _mini_app_markup(user_id=str(user_id), user_name=first_name),
    }


def check_and_send_budget_alerts(
    user_id: str,
    category: str,
    tx_date: Optional[str] = None,
    sender: Optional[Callable[..., Tuple[str, str]]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Xarajat kiritilganda foydalanuvchi byudjetining 80%, 90% va 100% chegaralarini tekshiradi
    va takroriy ogohlantirishsiz Telegram xabari yuboradi.
    """
    u_id = str(user_id).strip()
    settings = db.get_notification_settings(u_id)
    if not settings.get("budget_alerts_enabled", True):
        return None

    budgets_df = db.load_budgets(u_id)
    if budgets_df.empty:
        return None

    cat_rows = budgets_df[budgets_df["category"] == str(category)]
    if cat_rows.empty:
        return None

    limit_amount = float(cat_rows.iloc[0]["limit_amount"] or 0.0)
    if limit_amount <= 0:
        return None

    month_prefix = (tx_date or now_tashkent().date().isoformat())[:7]
    spent = db.get_user_category_month_expense(u_id, str(category), month_prefix)
    pct = (spent / limit_amount) * 100.0

    crossed = None
    for threshold in (100, 90, 80):
        if pct >= threshold:
            crossed = threshold
            break

    if crossed is None:
        return None

    user = db.get_user(u_id) or {}
    first_name = (user.get("first_name") or user.get("username") or "").strip()
    safe_cat = html.escape(str(category))

    if crossed == 100:
        emoji = "🚨"
        headline = f"«{safe_cat}» byudjet limiti 100% ga yetdi (yoki oshdi)!"
    elif crossed == 90:
        emoji = "🟠"
        headline = f"«{safe_cat}» byudjet limitining 90% qismi sarflandi!"
    else:
        emoji = "⚠️"
        headline = f"«{safe_cat}» byudjet limitining 80% qismi sarflandi!"

    remaining = max(0.0, limit_amount - spent)
    msg = (
        f"{emoji} <b>Byudjet ogohlantirishi</b>\n\n"
        f"{headline}\n\n"
        f"🏷 <b>Kategoriya:</b> {safe_cat}\n"
        f"📉 <b>Sarflangan:</b> {_fmt_uzs(spent)} ({pct:.1f}%)\n"
        f"🎯 <b>Oylik limit:</b> {_fmt_uzs(limit_amount)}\n"
        f"💵 <b>Qolgan limit:</b> {_fmt_uzs(remaining)}"
    )
    idem_key = f"budget_alert:{u_id}:{category}:{month_prefix}:{crossed}"
    return dispatch_notification(
        user_id=u_id,
        notification_type="budget_alert",
        title=f"Byudjet {crossed}% — {category}",
        message=msg,
        idempotency_key=idem_key,
        reply_markup=_mini_app_markup(user_id=u_id, user_name=first_name),
        sender=sender,
    )


def send_goal_completed_notification(
    user_id: str,
    goal_id: int,
    goal_name: str,
    target_amount: float,
    current_amount: float,
    sender: Optional[Callable[..., Tuple[str, str]]] = None,
) -> Optional[Dict[str, Any]]:
    u_id = str(user_id).strip()
    settings = db.get_notification_settings(u_id)
    if not settings.get("goal_alerts_enabled", True):
        return None

    user = db.get_user(u_id) or {}
    first_name = (user.get("first_name") or user.get("username") or "Do‘st").strip()
    safe_name = html.escape(first_name)
    safe_goal = html.escape(str(goal_name))

    msg = (
        f"🎉 <b>Tabriklaymiz, {safe_name}!</b>\n\n"
        f"Siz <b>«{safe_goal}»</b> moliyaviy maqsadingizni 100% ga bajardingiz!\n\n"
        f"🎯 <b>Maqsad summasi:</b> {_fmt_uzs(target_amount)}\n"
        f"💰 <b>Yig‘ilgan mablag‘:</b> {_fmt_uzs(current_amount)}\n\n"
        f"Moliyaviy intizomingiz uchun barakalla! Yangi maqsad belgilash uchun Mini App'ni oching."
    )
    idem_key = f"goal_completed:{u_id}:{goal_id}"
    return dispatch_notification(
        user_id=u_id,
        notification_type="goal_completed",
        title=f"Maqsad bajarildi: {goal_name}",
        message=msg,
        idempotency_key=idem_key,
        reply_markup=_mini_app_markup(user_id=u_id, user_name=first_name),
        sender=sender,
    )


def send_payment_reminder_notification(
    user_id: str,
    payment_id: int,
    name: str,
    amount: float,
    pay_date: str,
    category: str,
    sender: Optional[Callable[..., Tuple[str, str]]] = None,
) -> Optional[Dict[str, Any]]:
    u_id = str(user_id).strip()
    settings = db.get_notification_settings(u_id)
    if not settings.get("payment_reminders_enabled", True):
        return None

    user = db.get_user(u_id) or {}
    first_name = (user.get("first_name") or user.get("username") or "").strip()
    safe_pname = html.escape(str(name))
    safe_cat = html.escape(str(category or "To‘lov"))

    msg = (
        f"🗓 <b>To‘lov eslatmasi (Ertaga!)</b>\n\n"
        f"Ertaga rejalashtirilgan to‘lovingiz muddati keladi:\n\n"
        f"📌 <b>Nomi:</b> {safe_pname}\n"
        f"🏷 <b>Kategoriya:</b> {safe_cat}\n"
        f"💵 <b>Summa:</b> {_fmt_uzs(amount)}\n"
        f"📅 <b>To‘lov sanasi:</b> {html.escape(str(pay_date))}"
    )
    idem_key = f"payment_reminder:{u_id}:{payment_id}:{pay_date}"
    return dispatch_notification(
        user_id=u_id,
        notification_type="payment_reminder",
        title=f"To'lov eslatmasi: {name}",
        message=msg,
        idempotency_key=idem_key,
        reply_markup=_mini_app_markup(user_id=u_id, user_name=first_name),
        sender=sender,
    )


def _is_due_within_window(now_dt: datetime, hh_mm: str, window_minutes: int = 60) -> bool:
    try:
        hh, mm = map(int, str(hh_mm).strip().split(":"))
    except Exception:
        return False
    target_dt = now_dt.replace(hour=hh, minute=mm, second=0, microsecond=0)
    diff_sec = (now_dt - target_dt).total_seconds()
    return 0 <= diff_sec < (window_minutes * 60)


def run_scheduled_notifications_tick(
    now_dt: Optional[datetime] = None,
    sender: Optional[Callable[..., Tuple[str, str]]] = None,
) -> Dict[str, int]:
    """
    Asia/Tashkent vaqti bo'yicha barcha rejalashtirilgan avtomatik bildirishnomalarni tekshiradi va yuboradi.
    """
    now_uz = now_dt or now_tashkent()
    if now_uz.tzinfo is None:
        now_uz = now_uz.replace(tzinfo=TASHKENT_TZ)
    else:
        now_uz = now_uz.astimezone(TASHKENT_TZ)

    today = now_uz.date()
    today_str = today.isoformat()
    tomorrow_str = (today + timedelta(days=1)).isoformat()
    now_str = now_uz.strftime("%Y-%m-%d %H:%M")

    stats = {"processed": 0, "sent": 0, "skipped": 0, "failed": 0}

    def _record(res: Optional[Dict[str, Any]]):
        if not res:
            return
        stats["processed"] += 1
        if res.get("sent"):
            stats["sent"] += 1
        elif res.get("skipped"):
            stats["skipped"] += 1
        else:
            stats["failed"] += 1

    # 1. Persistent scheduled_notifications navbatini qayta ishlash
    due_rows = db.get_due_scheduled_notifications(now_str)
    for row in due_rows:
        u_id = str(row["user_id"])
        ntype = row["notification_type"]
        try:
            payload = json.loads(row.get("payload") or "{}")
        except Exception:
            payload = {}

        if ntype == "payment_reminder":
            res = send_payment_reminder_notification(
                user_id=u_id,
                payment_id=int(payload.get("payment_id", 0)),
                name=payload.get("name", "Rejalashtirilgan to‘lov"),
                amount=float(payload.get("amount", 0)),
                pay_date=payload.get("pay_date", tomorrow_str),
                category=payload.get("category", "To‘lov"),
                sender=sender,
            )
            _record(res)
            if res and res.get("sent"):
                db.mark_scheduled_notification(row["id"], "sent", sent_at=now_uz.isoformat())
            elif res and res.get("skipped"):
                db.mark_scheduled_notification(row["id"], "sent", sent_at=now_uz.isoformat())
            elif res is None:
                db.mark_scheduled_notification(row["id"], "cancelled")
        else:
            text = payload.get("message") or payload.get("text") or "Hamyon bildirishnomasi"
            title = payload.get("title") or ntype
            res = dispatch_notification(
                user_id=u_id,
                notification_type=ntype,
                title=title,
                message=text,
                idempotency_key=row["idempotency_key"],
                reply_markup=_mini_app_markup(user_id=u_id),
                sender=sender,
            )
            _record(res)
            db.mark_scheduled_notification(row["id"], "sent" if res.get("sent") else "failed", sent_at=now_uz.isoformat())

    # 2. Rejalashtirilgan to'lovlar uchun 1 kun oldingi eslatma (to'g'ridan-to'g'ri jadvaldan ham tekshirish)
    if now_uz.hour >= 9:
        due_payments = db.get_pending_payments_due_on(tomorrow_str)
        for p in due_payments:
            res = send_payment_reminder_notification(
                user_id=str(p["user_id"]),
                payment_id=int(p["id"]),
                name=p["name"],
                amount=float(p["amount"]),
                pay_date=p["pay_date"],
                category=p.get("category", "To‘lov"),
                sender=sender,
            )
            _record(res)

    # 3. Foydalanuvchi sozlamalari asosida kunlik/haftalik/oylik xabarlar
    active_users = db.get_all_active_users_with_settings()
    for u in active_users:
        u_id = u["telegram_id"]
        first_name = u["first_name"]
        s = u["settings"]

        # A) Har kuni 09:00 — Shaxsiy moliyaviy maslahat
        if s.get("daily_tip_enabled") and _is_due_within_window(now_uz, s.get("daily_tip_time", "09:00")):
            tip = db.get_next_financial_tip(u_id, s.get("last_tip_id"))
            if tip:
                msg = (
                    f"☀️ <b>Xayrli tong, {html.escape(first_name)}!</b>\n\n"
                    f"💡 <b>Bugungi moliyaviy maslahat ({html.escape(tip['category'])}):</b>\n"
                    f"<b>{html.escape(tip['title'])}</b>\n\n"
                    f"{html.escape(tip['content'])}"
                )
                res = dispatch_notification(
                    user_id=u_id,
                    notification_type="daily_tip",
                    title=tip["title"],
                    message=msg,
                    idempotency_key=f"daily_tip:{u_id}:{today_str}",
                    reply_markup=_mini_app_markup(user_id=u_id, user_name=first_name),
                    sender=sender,
                )
                _record(res)
                if res.get("sent"):
                    db.update_last_tip_id(u_id, tip["id"])

        # B) Har kuni 19:00 — Agar kun davomida tranzaksiya kiritilmagan bo'lsa eslatma
        if s.get("inactivity_reminder_enabled") and _is_due_within_window(now_uz, s.get("inactivity_reminder_time", "19:00")):
            tx_count = db.get_user_transactions_on_date(u_id, today_str)
            if tx_count == 0:
                msg = (
                    f"📝 <b>Salom, {html.escape(first_name)}!</b>\n\n"
                    f"Bugun hali birorta ham kirim yoki chiqim kiritmadingiz.\n\n"
                    f"Moliyaviy intizomni saqlash uchun bugungi xarajatlaringizni yozib qo‘ying "
                    f"(masalan: <code>35000 tushlik</code>) yoki Mini App'dan foydalaning."
                )
                res = dispatch_notification(
                    user_id=u_id,
                    notification_type="inactivity_reminder",
                    title="Kunlik tranzaksiya eslatmasi",
                    message=msg,
                    idempotency_key=f"inactivity:{u_id}:{today_str}",
                    reply_markup=_mini_app_markup(user_id=u_id, user_name=first_name),
                    sender=sender,
                )
                _record(res)

        # C) Har kuni 21:00 — Kunlik moliyaviy hisobot
        if s.get("daily_report_enabled") and _is_due_within_window(now_uz, s.get("daily_report_time", "21:00")):
            rep = build_financial_report(u_id, period_type="daily", ref_date=today)
            res = dispatch_notification(
                user_id=u_id,
                notification_type="daily_report",
                title=rep["period_label"],
                message=rep["text"],
                idempotency_key=f"daily_report:{u_id}:{today_str}",
                reply_markup=rep["reply_markup"],
                sender=sender,
            )
            _record(res)

        # D) Har yakshanba 21:00 — Haftalik moliyaviy hisobot
        if (
            s.get("weekly_report_enabled")
            and now_uz.weekday() == 6
            and _is_due_within_window(now_uz, s.get("weekly_report_time", "21:00"))
        ):
            rep = build_financial_report(u_id, period_type="weekly", ref_date=today)
            iso_week = now_uz.strftime("%G-W%V")
            res = dispatch_notification(
                user_id=u_id,
                notification_type="weekly_report",
                title=rep["period_label"],
                message=rep["text"],
                idempotency_key=f"weekly_report:{u_id}:{iso_week}",
                reply_markup=rep["reply_markup"],
                sender=sender,
            )
            _record(res)

        # E) Har oyning 1-kuni 09:00 — O'tgan oyning moliyaviy hisoboti
        if (
            s.get("monthly_report_enabled")
            and now_uz.day == 1
            and _is_due_within_window(now_uz, s.get("monthly_report_time", "09:00"))
        ):
            rep = build_financial_report(u_id, period_type="monthly", ref_date=today)
            prev_month_key = rep["start_date"][:7]
            res = dispatch_notification(
                user_id=u_id,
                notification_type="monthly_report",
                title=rep["period_label"],
                message=rep["text"],
                idempotency_key=f"monthly_report:{u_id}:{prev_month_key}",
                reply_markup=rep["reply_markup"],
                sender=sender,
            )
            _record(res)

    return stats


def send_admin_test_notification(
    user_id: str,
    notification_type: str = "test",
    custom_message: Optional[str] = None,
    sender: Optional[Callable[..., Tuple[str, str]]] = None,
) -> Dict[str, Any]:
    """Admin uchun xavfsiz test bildirishnomasi yuborish funksiyasi."""
    u_id = str(user_id).strip()
    user = db.get_user(u_id)
    if not user:
        return {"sent": False, "status": "failed", "error": "Foydalanuvchi topilmadi"}

    first_name = (user.get("first_name") or user.get("username") or "Foydalanuvchi").strip()
    markup = _mini_app_markup(user_id=u_id, user_name=first_name)

    if notification_type == "daily_report":
        rep = build_financial_report(u_id, period_type="daily")
        title = f"[TEST] {rep['period_label']}"
        message = rep["text"]
    elif notification_type == "weekly_report":
        rep = build_financial_report(u_id, period_type="weekly")
        title = f"[TEST] {rep['period_label']}"
        message = rep["text"]
    elif notification_type == "daily_tip":
        tip = db.get_next_financial_tip(u_id)
        title = f"[TEST] {tip['title']}" if tip else "[TEST] Maslahat"
        message = (
            f"💡 <b>Test moliyaviy maslahat:</b>\n"
            f"<b>{html.escape(tip['title'])}</b>\n\n{html.escape(tip['content'])}"
            if tip
            else "💡 Moliyaviy maslahat topilmadi."
        )
    else:
        title = "Admin test bildirishnomasi"
        body = html.escape(custom_message.strip()) if custom_message else "HAMYON Smart Notifications tizimi muvaffaqiyatli ishlamoqda!"
        message = f"🔔 <b>Test bildirishnoma</b>\n\nSalom, {html.escape(first_name)}!\n{body}"

    idem_key = f"admin_test:{u_id}:{uuid.uuid4().hex[:12]}"
    return dispatch_notification(
        user_id=u_id,
        notification_type=f"test_{notification_type}",
        title=title,
        message=message,
        idempotency_key=idem_key,
        reply_markup=markup,
        sender=sender,
    )
