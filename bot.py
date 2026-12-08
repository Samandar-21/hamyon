import asyncio
import os
import sys
import logging
import urllib.parse
from datetime import date
from urllib.parse import urlparse

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    MenuButtonWebApp,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    Update,
    WebAppInfo,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

import db
import notifications_service
from auth import create_bot_sync_headers
from wallet_analytics import build_daily_digest, get_dashboard_metrics
from wallet_utils import parse_amount, parse_quick_entry

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

# Suhbat holatlari (Conversation states)
REG_NAME, REG_PHONE = range(10, 12)
SELECT_TYPE, ENTER_AMOUNT, SELECT_CATEGORY, ENTER_NOTE = range(4)

EXPENSE_CATEGORIES = [
    "Oziq-ovqat", "Transport", "Uy", "Kommunal", "Xaridlar",
    "Sog‘liq", "Ta’lim", "Ko‘ngilochar", "Boshqa",
]
INCOME_CATEGORIES = ["Ish haqi", "Biznes", "Sovg‘a", "Qo‘shimcha daromad", "Boshqa"]

DEFAULT_BOT_TOKEN = ""
DEFAULT_WEBAPP_URL = "https://hamyon-acc2.onrender.com"


def _sync_to_render(tg_id: str, name: str, phone: str = "", username: str = "") -> None:
    """Render API bazasiga ham foydalanuvchini yuboradi (Mini App va onlayn server ko'rishi uchun)."""
    try:
        import urllib.request
        import json
        api_url = os.environ.get("RENDER_API_URL", "https://hamyon-acc2.onrender.com").rstrip("/")
        req_data = json.dumps({
            "telegram_id": str(tg_id),
            "phone_number": str(phone or ""),
            "first_name": str(name or ""),
            "username": str(username or "")
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{api_url}/api/users/register",
            data=req_data,
            headers={"Content-Type": "application/json", "User-Agent": "HAMYON_Bot"},
            method="POST"
        )
        urllib.request.urlopen(req, timeout=5)
    except Exception as e:
        logger.debug(f"Render user sync warning: {e}")


_REMOTE_TX_MAP: dict[tuple[str, int], int] = {}
_SYNC_EVENTS: dict[tuple[str, int], "threading.Event"] = {}


def _is_external_sync_disabled() -> bool:
    return bool(
        os.environ.get("RENDER")
        or os.environ.get("ENVIRONMENT", "").lower() == "production"
        or os.environ.get("DISABLE_RENDER_SYNC", "").lower() == "true"
    )


def _sync_tx_to_render(
    tg_id: str,
    amount: float,
    tx_type: str,
    category: str,
    description: str,
    tx_date: str,
    source: str,
    user_name: str = "",
    username: str = "",
    local_tx_id: int | None = None,
) -> None:
    """Lokal botda kiritilgan tranzaksiyani Render API bazasiga ham sinxronlaydi."""
    if _is_external_sync_disabled():
        return

    import threading
    ev = threading.Event()
    if local_tx_id is not None:
        _SYNC_EVENTS[(str(tg_id), int(local_tx_id))] = ev

    def _worker():
        try:
            import urllib.request
            import urllib.error
            import json

            api_url = os.environ.get("RENDER_API_URL", "https://hamyon-acc2.onrender.com").rstrip("/")
            payload = json.dumps({
                "amount": float(amount),
                "type": tx_type,
                "category": category,
                "description": description,
                "tx_date": tx_date,
                "source": source,
            }).encode("utf-8")
            url = f"{api_url}/api/transactions"
            headers = {
                "Content-Type": "application/json",
                "User-Agent": "HAMYON_Bot",
                **create_bot_sync_headers(str(tg_id)),
            }
            req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
            resp_data = None
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    resp_data = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as he:
                if he.code in (401, 404):
                    _sync_to_render(tg_id, user_name, username=username)
                    headers2 = {
                        "Content-Type": "application/json",
                        "User-Agent": "HAMYON_Bot",
                        **create_bot_sync_headers(str(tg_id)),
                    }
                    req2 = urllib.request.Request(url, data=payload, headers=headers2, method="POST")
                    with urllib.request.urlopen(req2, timeout=20) as resp2:
                        resp_data = json.loads(resp2.read().decode("utf-8"))

            if local_tx_id is not None and isinstance(resp_data, dict) and resp_data.get("id"):
                _REMOTE_TX_MAP[(str(tg_id), int(local_tx_id))] = int(resp_data["id"])
        except Exception as e:
            logger.warning(f"Render tx sync warning: {e}")
        finally:
            ev.set()

    threading.Thread(target=_worker, daemon=True).start()


def _sync_delete_to_render(tg_id: str, local_tx_id: int, tx_row: dict | None) -> None:
    """Botda bekor qilingan operatsiyani Render API bazasidan ham o'chiradi."""
    if _is_external_sync_disabled():
        return

    try:
        import urllib.request
        import urllib.error
        import json

        key = (str(tg_id), int(local_tx_id))
        ev = _SYNC_EVENTS.pop(key, None)
        if ev is not None:
            ev.wait(timeout=5.0)

        api_url = os.environ.get("RENDER_API_URL", "https://hamyon-acc2.onrender.com").rstrip("/")
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "HAMYON_Bot",
            **create_bot_sync_headers(str(tg_id)),
        }

        remote_id = _REMOTE_TX_MAP.pop(key, None)
        if remote_id:
            try:
                req = urllib.request.Request(
                    f"{api_url}/api/transactions/{remote_id}",
                    headers=headers,
                    method="DELETE",
                )
                urllib.request.urlopen(req, timeout=15)
                return
            except urllib.error.HTTPError as he:
                if he.code != 404:
                    raise

        if tx_row:
            payload = json.dumps({
                "tx_date": str(tx_row.get("tx_date", "")),
                "income": float(tx_row.get("income", 0.0)),
                "expense": float(tx_row.get("expense", 0.0)),
                "category": str(tx_row.get("category", "")),
                "description": str(tx_row.get("description", "")),
            }).encode("utf-8")
            req_match = urllib.request.Request(
                f"{api_url}/api/transactions/delete-match",
                data=payload,
                headers=headers,
                method="POST",
            )
            urllib.request.urlopen(req_match, timeout=15)
    except Exception as e:
        logger.warning(f"Render tx delete sync warning: {e}")


def _sync_category_to_render(tg_id: str, local_tx_id: int, tx_row: dict | None, new_category: str) -> None:
    """Botda o'zgartirilgan kategoriyani Render API bazasida ham yangilaydi."""
    if _is_external_sync_disabled():
        return

    try:
        import urllib.request
        import json

        key = (str(tg_id), int(local_tx_id))
        ev = _SYNC_EVENTS.get(key)
        if ev is not None:
            ev.wait(timeout=5.0)

        api_url = os.environ.get("RENDER_API_URL", "https://hamyon-acc2.onrender.com").rstrip("/")
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "HAMYON_Bot",
            **create_bot_sync_headers(str(tg_id)),
        }
        remote_id = _REMOTE_TX_MAP.get(key)
        if remote_id:
            req = urllib.request.Request(
                f"{api_url}/api/transactions/{remote_id}/category",
                data=json.dumps({"category": new_category}).encode("utf-8"),
                headers=headers,
                method="PATCH",
            )
            urllib.request.urlopen(req, timeout=15)
            return

        if tx_row:
            payload = json.dumps({
                "tx_date": str(tx_row.get("tx_date", "")),
                "income": float(tx_row.get("income", 0.0)),
                "expense": float(tx_row.get("expense", 0.0)),
                "description": str(tx_row.get("description", "")),
                "category": new_category,
            }).encode("utf-8")
            req_match = urllib.request.Request(
                f"{api_url}/api/transactions/category-match",
                data=payload,
                headers=headers,
                method="PATCH",
            )
            urllib.request.urlopen(req_match, timeout=15)
    except Exception as e:
        logger.warning(f"Render category sync warning: {e}")


def _webapp_url(user_id: str | None = None, user_name: str | None = None) -> str:
    url = os.environ.get("TELEGRAM_WEBAPP_URL", "").strip() or DEFAULT_WEBAPP_URL
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        url = DEFAULT_WEBAPP_URL

    params = []
    if user_id:
        params.append(f"uid={urllib.parse.quote(str(user_id))}")
    if user_name:
        params.append(f"name={urllib.parse.quote(str(user_name))}")

    if params:
        sep = "&" if "?" in url else "?"
        return f"{url}{sep}{'&'.join(params)}"
    return url


def _main_reply_keyboard(user_name: str | None = None, user_id: str | None = None):
    return ReplyKeyboardMarkup(
        [
            [KeyboardButton("💰 Balans"), KeyboardButton("🧾 Oxirgi amallar")],
            [KeyboardButton("➕ Yangi operatsiya"), KeyboardButton("🎯 Rejalar")],
            [KeyboardButton("🌙 Kunlik hisobot"), KeyboardButton("🔔 Bildirishnomalar")],
        ],
        resize_keyboard=True,
    )


def _start_inline_keyboard(user_name: str | None = None, user_id: str | None = None):
    url = _webapp_url(user_id=user_id, user_name=user_name)
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🚀 HAMYON Mini App-ni ochish", web_app=WebAppInfo(url=url))],
        [
            InlineKeyboardButton("💰 Balans", callback_data="btn:balance"),
            InlineKeyboardButton("🧾 Oxirgi amallar", callback_data="btn:recent"),
        ],
    ])


_scheduler_instance = None
_fallback_scheduler_task = None


async def _run_scheduler_tick_async() -> None:
    try:
        stats = await asyncio.to_thread(notifications_service.run_scheduled_notifications_tick)
        if stats.get("sent", 0) > 0 or stats.get("failed", 0) > 0:
            logger.info("Smart Notifications tick: %s", stats)
    except Exception as exc:
        logger.error("Smart Notifications scheduler xatosi: %s", exc)


async def _fallback_scheduler_loop() -> None:
    while True:
        await _run_scheduler_tick_async()
        await asyncio.sleep(60)


async def setup_webapp_menu(app: Application) -> None:
    global _scheduler_instance, _fallback_scheduler_task
    try:
        url = _webapp_url()
        if url:
            await app.bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="HAMYON",
                    web_app=WebAppInfo(url=url),
                )
            )
    except Exception as e:
        logger.warning(f"Menu tugmasini o'rnatishda ogohlantirish: {e}")

    # Faqat bitta faol worker scheduler ishga tushadi
    if os.environ.get("ENABLE_SCHEDULER", "true").lower() == "false":
        logger.info("Scheduler ENABLE_SCHEDULER=false sabab o'chirildi.")
        return

    if _scheduler_instance is not None or _fallback_scheduler_task is not None:
        return

    try:
        from apscheduler.schedulers.asyncio import AsyncIOScheduler
        from apscheduler.triggers.interval import IntervalTrigger

        scheduler = AsyncIOScheduler(timezone=notifications_service.TASHKENT_TZ)
        scheduler.add_job(
            _run_scheduler_tick_async,
            trigger=IntervalTrigger(seconds=60),
            id="hamyon_smart_notifications_tick",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.start()
        _scheduler_instance = scheduler
        logger.info("APScheduler (Asia/Tashkent) muvaffaqiyatli ishga tushdi.")
    except ImportError:
        _fallback_scheduler_task = asyncio.create_task(_fallback_scheduler_loop())
        logger.info("APScheduler topilmadi, asyncio fallback scheduler ishga tushdi.")
    except Exception as exc:
        logger.error("Schedulerni ishga tushirishda xatolik: %s", exc)


async def shutdown_scheduler(app: Application) -> None:
    global _scheduler_instance, _fallback_scheduler_task
    if _scheduler_instance is not None:
        try:
            _scheduler_instance.shutdown(wait=False)
        except Exception:
            pass
        _scheduler_instance = None
    if _fallback_scheduler_task is not None:
        _fallback_scheduler_task.cancel()
        _fallback_scheduler_task = None


# ---------------------------------------------------------------------------
# 1. RO'YXATDAN O'TISH TIZIMI (REGISTRATION SYSTEM)
# ---------------------------------------------------------------------------
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """
    /start bosilganda:
    1. Foydalanuvchining ro'yxatdan o'tganligini bazadan tekshiradi.
    2. Agar ro'yxatdan o'tgan bo'lsa -> Dublikat ochmasdan asosiy menyu va Web App tugmasini chiqaradi.
    3. Yangi bo'lsa -> Ism va ixtiyoriy telefon raqam so'rab ro'yxatga oladi.
    """
    user = update.effective_user
    if not user:
        return ConversationHandler.END

    tg_id = str(user.id)
    existing_user = db.get_user(tg_id)

    # 1. MAVJUD FOYDALANUVCHI
    if existing_user:
        if existing_user.get("status") == "blocked":
            await update.effective_message.reply_text("🔒 Sizning hisobingiz bloklangan. Iltimos, administratorga murojaat qiling.")
            return ConversationHandler.END

        name = (existing_user.get("first_name") or user.first_name or user.username or "").strip()
        db.register_or_update_user(
            telegram_id=tg_id,
            first_name=name,
            last_name=user.last_name or "",
            username=user.username or "",
        )
        _sync_to_render(tg_id, name, username=user.username or "")
        await update.effective_message.reply_text(
            f"👋 *Qaytganingiz bilan, {name}!*\n\n"
            f"HAMYON hisobingiz faol holatda. Sizning barcha ma'lumotlaringiz xavfsiz saqlanmoqda.\n\n"
            f"⚡ *Tezkor kiritish:* Shunchaki xabar yuboring:\n"
            f"• `50000+` yoki `+50000` (kirim)\n"
            f"• `50000-` yoki `45000 tushlik` (chiqim)\n"
            f"• `25k taksi` (chiqim)\n"
            f"• `+3.5m oylik` (kirim)\n"
            f"• Click/Payme SMS xabarlari\n\n"
            f"👇 *Quyidagi tugmalar orqali boshqaring:*",
            reply_markup=_main_reply_keyboard(name, user_id=tg_id),
            parse_mode="Markdown",
        )
        return ConversationHandler.END

    # 2. YANGI FOYDALANUVCHI - ISMNI SO'RASH
    context.user_data.clear()
    default_name = (user.first_name or "").strip()
    first_name = default_name or (user.username or "do‘stim").strip()
    keyboard = []
    if default_name:
        keyboard.append([InlineKeyboardButton(f"👤 «{default_name}» ismidan foydalanish", callback_data="use_tg_name")])

    await update.effective_message.reply_text(
        f"👋 Assalomu alaykum, {first_name}!\n\n"
        "Hamyon oilasiga xush kelibsiz! 💚\n\n"
        "Endi shaxsiy moliyangizni boshqarish yanada oson.\n\n"
        "Hamyon sizga xarajatlaringizni nazorat qilish, daromadlaringizni hisoblash va moliyaviy maqsadlaringizga erishishda yordam beradi.\n\n"
        "✨ Moliyaviy kelajagingiz bugungi qarorlaringizdan boshlanadi.\n\n"
        "Boshlash uchun ro‘yxatdan o‘ting!\n\n"
        "✍️ Iltimos, ismingizni yozib yuboring:",
        reply_markup=InlineKeyboardMarkup(keyboard) if keyboard else None,
    )
    return REG_NAME


async def reg_name_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Telegram ismidan foydalanish tugmasi bosilganda."""
    query = update.callback_query
    await query.answer()
    user = update.effective_user
    name = (user.first_name or user.username or "").strip()
    context.user_data["reg_name"] = name
    await query.edit_message_text(f"✅ Ism qabul qilindi: *{name}*", parse_mode="Markdown")
    return await _ask_phone_step(query.message, context, name)


async def reg_name_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Ism matn ko'rinishida yozilganda."""
    text = update.effective_message.text.strip()
    if len(text) < 2:
        await update.effective_message.reply_text("Iltimos, ismingizni to‘liqroq yozing:")
        return REG_NAME

    name = text[:50]
    context.user_data["reg_name"] = name
    return await _ask_phone_step(update.effective_message, context, name)


async def _ask_phone_step(target_msg, context: ContextTypes.DEFAULT_TYPE, name: str) -> int:
    """Telefon raqamni so'rash bosqichi (Ulashish ixtiyoriy)."""
    phone_keyboard = ReplyKeyboardMarkup(
        [
            [KeyboardButton("📞 Telefon raqamni ulashish", request_contact=True)],
            [KeyboardButton("➡️ O‘tkazib yuborish")],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )

    await target_msg.reply_text(
        f"Ajoyib, *{name}*! Endi telefon raqamingizni ulashing.\n\n"
        f"💡 _Telefon raqamni ulashish **ixtiyoriy** bo‘lib, hisobingiz xavfsizligi va parolsiz tiklash uchun kerak._\n\n"
        f"Pastdagi tugmalardan birini tanlang:",
        reply_markup=phone_keyboard,
        parse_mode="Markdown",
    )
    return REG_PHONE


async def reg_phone_step(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Telefon raqam ulashilganda yoki o'tkazib yuborilganda akkauntni yaratish."""
    msg = update.effective_message
    user = update.effective_user
    name = context.user_data.get("reg_name") or user.first_name or user.username or ""

    phone = ""
    if msg.contact and msg.contact.phone_number:
        phone = msg.contact.phone_number
        if not phone.startswith("+"):
            phone = "+" + phone
    elif msg.text:
        text = msg.text.strip()
        if text not in ["➡️ O‘tkazib yuborish", "skip", "/skip", "o'tkazish", "otkazish"]:
            cleaned = text.replace(" ", "").replace("-", "")
            if (cleaned.startswith("+998") or cleaned.startswith("998") or cleaned.startswith("8")) and len(cleaned) >= 9:
                phone = cleaned if cleaned.startswith("+") else "+" + cleaned

    # BAZADA YAGONA FOYDALANUVCHI AKKAUNTINI YARATISH (Dublikatsiz)
    db.register_or_update_user(
        telegram_id=str(user.id),
        phone_number=phone,
        first_name=name,
        last_name=user.last_name or "",
        username=user.username or "",
    )

    context.user_data.clear()
    _sync_to_render(str(user.id), name, phone=phone, username=user.username or "")

    # Muvaffaqiyatli ro'yxatdan o'tish xabari va Telegram Web App tugmasi
    phone_display = phone if phone else "Ko‘rsatilmadi (ixtiyoriy)"
    await msg.reply_text(
        f"🎉 *Tabriklaymiz, {name}!*\n\n"
        f"Siz HAMYON tizimida muvaffaqiyatli ro‘yxatdan o‘tdingiz.\n"
        f"📱 Telefon: `{phone_display}`\n"
        f"🆔 Telegram ID: `{user.id}`\n\n"
        f"Endi botda kiritgan xarajatlaringiz **Mini App**da, "
        f"Mini App'da kiritganingiz esa botda bir zumda aks etadi! 🚀",
        reply_markup=_main_reply_keyboard(name, user_id=str(user.id)),
        parse_mode="Markdown",
    )

    # Shuningdek Inline Web App tugmasi
    await msg.reply_text(
        "👇 Pastdagi tugma orqali shaxsiy moliyaviy panelingizni oching:",
        reply_markup=_start_inline_keyboard(name, user_id=str(user.id)),
    )

    return ConversationHandler.END


# ---------------------------------------------------------------------------
# 2. MOLIYAVIY OPERATSIYALAR VA TRANZAKSIYALAR
# ---------------------------------------------------------------------------
async def balance_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user:
        return

    tg_id = str(user.id)
    if not db.user_exists(tg_id):
        await update.effective_message.reply_text("Iltimos, avval /start buyrug‘i orqali ro‘yxatdan o‘ting.")
        return

    name = user.first_name or user.username or ""
    df = db.load_data(user_id=tg_id)
    metrics = get_dashboard_metrics(df)

    await update.effective_message.reply_text(
        "💰 *Sizning umumiy balansingiz:*\n\n"
        f"💵 *Sof balans:* {metrics['balance']:,.0f} so‘m\n"
        f"📈 *Jami kirim:* {metrics['total_income']:,.0f} so‘m\n"
        f"📉 *Jami chiqim:* {metrics['total_expense']:,.0f} so‘m\n\n"
        f"📅 *Joriy oy bo‘yicha:*\n"
        f"• Kirim: {metrics['month_income']:,.0f} so‘m\n"
        f"• Chiqim: {metrics['month_expense']:,.0f} so‘m",
        reply_markup=_start_inline_keyboard(name, user_id=tg_id),
        parse_mode="Markdown",
    )


async def recent_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user:
        return

    tg_id = str(user.id)
    if not db.user_exists(tg_id):
        await update.effective_message.reply_text("Iltimos, avval /start buyrug‘i orqali ro‘yxatdan o‘ting.")
        return

    df = db.load_data(user_id=tg_id).head(5)
    if df.empty:
        await update.effective_message.reply_text("Hozircha sizda operatsiyalar mavjud emas. Masalan: `35000 tushlik` deb yuboring.")
        return

    lines = ["🧾 *Oxirgi operatsiyalaringiz:*\n"]
    for _, row in df.iterrows():
        sign = f"+{row['income']:,.0f}" if row['income'] > 0 else f"−{row['expense']:,.0f}"
        cat = row.get("category") or "Boshqa"
        desc = row.get("description") or cat
        lines.append(f"• `{row['tx_date']}` | {cat} ({desc}) | *{sign} so‘m*")

    await update.effective_message.reply_text(
        "\n".join(lines),
        reply_markup=_start_inline_keyboard(user.first_name, user_id=tg_id),
        parse_mode="Markdown",
    )


async def plans_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Rejalar, maqsadlar, qarzlar va to'lovlar holatini ko'rsatadi."""
    user = update.effective_user
    if not user:
        return
    tg_id = str(user.id)
    user_name = user.first_name or ""

    goals = db.get_savings_goals(tg_id)
    debts = db.get_debts(tg_id)
    sched = db.get_scheduled_payments(tg_id)

    df = db.load_data(user_id=tg_id)
    budgets_df = db.load_budgets(user_id=tg_id)
    from wallet_analytics import budget_status
    b_status = budget_status(df, budgets_df).to_dict(orient="records")

    total_budget = sum([float(b.get("Limit", 0)) for b in b_status])
    total_spent = sum([float(b.get("Xarajat", 0)) for b in b_status])
    progress = round((total_spent / total_budget * 100), 1) if total_budget > 0 else 0.0

    lines = ["🎯 *HAMYON — Rejalar bo‘limi*\n"]
    if total_budget > 0:
        lines.append(f"📊 *Oylik budjet:* {total_budget:,.0f} so‘m")
        lines.append(f"📉 *Sarflandi:* {total_spent:,.0f} so‘m ({progress}%)")
        lines.append(f"💵 *Qoldi:* {max(0, total_budget - total_spent):,.0f} so‘m\n")

    lines.append(f"🎯 *Moliyaviy maqsadlar:* {len(goals)} ta")
    if goals:
        for g in goals[:3]:
            cur = float(g.get('initial_amount', 0))
            tgt = float(g.get('target_amount', 1))
            pct = min(100, round(cur / tgt * 100)) if tgt > 0 else 0
            lines.append(f" • {g.get('icon', '🎯')} *{g['name']}:* {cur:,.0f} / {tgt:,.0f} ({pct}%)")
    else:
        lines.append(" • _Hozircha maqsadlar yo‘q_")

    active_debts = [d for d in debts if d.get('status') == 'active']
    lines.append(f"\n🤝 *Faol qarzlar:* {len(active_debts)} ta")
    if active_debts:
        for d in active_debts[:3]:
            dtype = "Men olgan" if d.get('debt_type') == 'taken' else "Men bergan"
            lines.append(f" • {dtype}: {d['person_name']} — {float(d['amount']):,.0f} so‘m")
    else:
        lines.append(" • _Qarz majburiyatlari yo‘q_")

    pending_sched = [s for s in sched if s.get('status') == 'pending']
    lines.append(f"\n🗓️ *Kutilayotgan to‘lovlar:* {len(pending_sched)} ta")
    if pending_sched:
        for s in pending_sched[:3]:
            lines.append(f" • {s['name']}: {float(s['amount']):,.0f} so‘m ({s['pay_date']})")
    else:
        lines.append(" • _Kutilayotgan to‘lovlar yo‘q_")

    url = _webapp_url(user_id=tg_id, user_name=user_name)
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🚀 Mini App'da Rejalarni ochish", web_app=WebAppInfo(url=url))],
        [InlineKeyboardButton("💰 Balans", callback_data="btn:balance"), InlineKeyboardButton("🌙 Xulosa", callback_data="btn:digest")]
    ])

    await update.effective_message.reply_text(
        "\n".join(lines).replace(",", " "),
        reply_markup=kb,
        parse_mode="Markdown"
    )


def _format_notifications_view(tg_id: str, user_name: str = ""):
    s = db.get_notification_settings(tg_id)

    def _badge(val: bool) -> str:
        return "✅ Yoqilgan" if val else "🔕 O‘chirilgan"

    text = (
        "🔔 *Aqlli bildirishnomalar sozlamalari*\n"
        "_(Vaqt mintaqasi: Asia/Tashkent)_\n\n"
        f"💡 *Kunlik maslahat ({s['daily_tip_time']}):* {_badge(s['daily_tip_enabled'])}\n"
        f"📝 *Kiritish eslatmasi ({s['inactivity_reminder_time']}):* {_badge(s['inactivity_reminder_enabled'])}\n"
        f"🌙 *Kunlik hisobot ({s['daily_report_time']}):* {_badge(s['daily_report_enabled'])}\n"
        f"📅 *Haftalik hisobot (Yakshanba {s['weekly_report_time']}):* {_badge(s['weekly_report_enabled'])}\n"
        f"📆 *Oylik hisobot (1-kun {s['monthly_report_time']}):* {_badge(s['monthly_report_enabled'])}\n"
        f"⚠️ *Byudjet ogohlantirishi (80/90/100%):* {_badge(s['budget_alerts_enabled'])}\n"
        f"🎉 *Maqsad tabrigi (100%):* {_badge(s['goal_alerts_enabled'])}\n"
        f"🗓 *To‘lov eslatmasi (1 kun oldin):* {_badge(s['payment_reminders_enabled'])}\n\n"
        "_Sozlamalar Mini App bilan real vaqtda sinxronlashadi._"
    )
    url = _webapp_url(user_id=tg_id, user_name=user_name)
    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"{'✅' if s['daily_tip_enabled'] else '❌'} Maslahat", callback_data="notif:toggle:daily_tip_enabled"),
            InlineKeyboardButton(f"{'✅' if s['inactivity_reminder_enabled'] else '❌'} Eslatma", callback_data="notif:toggle:inactivity_reminder_enabled"),
        ],
        [
            InlineKeyboardButton(f"{'✅' if s['daily_report_enabled'] else '❌'} Kunlik hisobot", callback_data="notif:toggle:daily_report_enabled"),
            InlineKeyboardButton(f"{'✅' if s['weekly_report_enabled'] else '❌'} Haftalik", callback_data="notif:toggle:weekly_report_enabled"),
        ],
        [
            InlineKeyboardButton(f"{'✅' if s['monthly_report_enabled'] else '❌'} Oylik hisobot", callback_data="notif:toggle:monthly_report_enabled"),
            InlineKeyboardButton(f"{'✅' if s['budget_alerts_enabled'] else '❌'} Byudjet limiti", callback_data="notif:toggle:budget_alerts_enabled"),
        ],
        [
            InlineKeyboardButton(f"{'✅' if s['goal_alerts_enabled'] else '❌'} Maqsadlar", callback_data="notif:toggle:goal_alerts_enabled"),
            InlineKeyboardButton(f"{'✅' if s['payment_reminders_enabled'] else '❌'} To‘lovlar", callback_data="notif:toggle:payment_reminders_enabled"),
        ],
        [
            InlineKeyboardButton("⏰ Vaqtlarni o‘zgartirish", callback_data="notif:times"),
            InlineKeyboardButton("📱 Mini App sozlamalari", web_app=WebAppInfo(url=url)),
        ],
    ])
    return text, kb


async def notifications_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user:
        return
    tg_id = str(user.id)
    if not db.user_exists(tg_id):
        await update.effective_message.reply_text("Iltimos, avval /start buyrug‘i orqali ro‘yxatdan o‘ting.")
        return

    text, kb = _format_notifications_view(tg_id, user.first_name or "")
    await update.effective_message.reply_text(text, reply_markup=kb, parse_mode="Markdown")


async def notifications_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user = update.effective_user
    if not user or not query:
        return

    tg_id = str(user.id)
    data = query.data or ""
    await query.answer()

    if data.startswith("notif:toggle:"):
        field = data.split(":", 2)[2]
        current = db.get_notification_settings(tg_id)
        if field in current:
            db.update_notification_settings(tg_id, {field: not bool(current[field])})
        text, kb = _format_notifications_view(tg_id, user.first_name or "")
        await query.edit_message_text(text, reply_markup=kb, parse_mode="Markdown")
        return

    if data == "notif:times":
        s = db.get_notification_settings(tg_id)
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("Maslahat 08:00", callback_data="notif:settime:daily_tip_time:08:00"),
                InlineKeyboardButton("09:00", callback_data="notif:settime:daily_tip_time:09:00"),
                InlineKeyboardButton("10:00", callback_data="notif:settime:daily_tip_time:10:00"),
            ],
            [
                InlineKeyboardButton("Eslatma 18:00", callback_data="notif:settime:inactivity_reminder_time:18:00"),
                InlineKeyboardButton("19:00", callback_data="notif:settime:inactivity_reminder_time:19:00"),
                InlineKeyboardButton("20:00", callback_data="notif:settime:inactivity_reminder_time:20:00"),
            ],
            [
                InlineKeyboardButton("Hisobot 20:00", callback_data="notif:settime:daily_report_time:20:00"),
                InlineKeyboardButton("21:00", callback_data="notif:settime:daily_report_time:21:00"),
                InlineKeyboardButton("22:00", callback_data="notif:settime:daily_report_time:22:00"),
            ],
            [InlineKeyboardButton("⬅️ Orqaga", callback_data="notif:back")],
        ])
        await query.edit_message_text(
            "⏰ *Bildirishnoma vaqtlarini tanlang (Asia/Tashkent):*\n\n"
            f"• Kunlik maslahat: `{s['daily_tip_time']}`\n"
            f"• Kiritish eslatmasi: `{s['inactivity_reminder_time']}`\n"
            f"• Kunlik hisobot: `{s['daily_report_time']}`\n\n"
            "_Istalgan aniq daqiqani Mini App'dagi Profil → Bildirishnomalar bo‘limidan ham belgilashingiz mumkin._",
            reply_markup=kb,
            parse_mode="Markdown",
        )
        return

    if data.startswith("notif:settime:"):
        parts = data.split(":", 3)
        if len(parts) == 4:
            _, _, field, hhmm = parts
            try:
                db.update_notification_settings(tg_id, {field: hhmm})
            except ValueError:
                pass
        text, kb = _format_notifications_view(tg_id, user.first_name or "")
        await query.edit_message_text(text, reply_markup=kb, parse_mode="Markdown")
        return

    if data == "notif:back":
        text, kb = _format_notifications_view(tg_id, user.first_name or "")
        await query.edit_message_text(text, reply_markup=kb, parse_mode="Markdown")


async def quick_entry_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Matnli tezkor operatsiyalarni (Click/Payme SMS, 45000 tushlik) foydalanuvchiga bog'lab saqlash."""
    user = update.effective_user
    if not user:
        return

    tg_id = str(user.id)
    text = update.effective_message.text.strip() if update.effective_message and update.effective_message.text else ""

    if not db.user_exists(tg_id):
        await update.effective_message.reply_text("Iltimos, avval /start buyrug‘i orqali ro‘yxatdan o‘ting.")
        return

    parsed = parse_quick_entry(text)
    if not parsed or parsed["amount"] <= 0:
        await update.effective_message.reply_text(
            "Kiritish formatini tushunmadim 🤔\n\n"
            "Misollar:\n"
            "• `50000+` yoki `+50000` (kirim)\n"
            "• `50000-` yoki `45000 tushlik` (chiqim)\n"
            "• `25k taksi` (chiqim)\n"
            "• `+3.5m oylik` (kirim)\n"
            "• Yoki Click/Payme SMS xabarlarini to‘g‘ridan-to‘g‘ri yuboring.",
            parse_mode="Markdown",
        )
        return

    tx_type = parsed["type"]
    amount = parsed["amount"]
    category = parsed["category"]
    description = parsed["description"]

    income = amount if tx_type == "income" else 0.0
    expense = amount if tx_type == "expense" else 0.0
    source = "Telegram SMS" if parsed.get("is_sms") else "Telegram Quick"

    # Tranzaksiyani bevosita bitta umumiy PostgreSQL/SQLite bazasiga foydalanuvchi ID si bilan saqlash
    tx_id = db.add_transaction(
        user_id=tg_id,
        tx_date=date.today().isoformat(),
        description=description,
        category=category,
        income=income,
        expense=expense,
        source=source,
    )

    if not tx_id:
        await update.effective_message.reply_text("⚠️ Ushbu operatsiya avval kiritilgan (takroriy).")
        return

    _sync_tx_to_render(
        tg_id=tg_id,
        amount=amount,
        tx_type=tx_type,
        category=category,
        description=description,
        tx_date=date.today().isoformat(),
        source=source,
        user_name=user.first_name or "",
        username=user.username or "",
        local_tx_id=tx_id,
    )

    sign = "↗ Kirim" if tx_type == "income" else "↘ Chiqim"
    keyboard = [
        [
            InlineKeyboardButton("✏️ Kategoriya", callback_data=f"editcat:{tx_id}:{tx_type}"),
            InlineKeyboardButton("❌ Bekor qilish", callback_data=f"undo:{tx_id}"),
        ],
        [
            InlineKeyboardButton("📱 Mini App-da ko‘rish", web_app=WebAppInfo(url=_webapp_url(user_id=tg_id, user_name=user.first_name))),
        ]
    ]

    await update.effective_message.reply_text(
        f"✅ *Operatsiya saqlandi!*\n\n"
        f"🔹 *Turi:* {sign}\n"
        f"💰 *Summa:* {amount:,.0f} so‘m\n"
        f"🏷 *Kategoriya:* {category}\n"
        f"📝 *Izoh:* {description or '-'}\n\n"
        f"_Bu ma'lumot Mini App'ingizda ham bir zumda aks etdi._",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="Markdown",
    )

    if expense > 0:
        asyncio.create_task(
            asyncio.to_thread(
                notifications_service.check_and_send_budget_alerts,
                tg_id,
                category,
                date.today().isoformat(),
            )
        )


async def undo_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user = update.effective_user
    if not user:
        return

    await query.answer()
    tx_id = int(query.data.split(":", 1)[1])
    tg_id = str(user.id)
    tx_row = db.get_transaction(user_id=tg_id, tx_id=tx_id)
    success = db.delete_transaction(user_id=tg_id, tx_id=tx_id)

    if success:
        await asyncio.to_thread(_sync_delete_to_render, tg_id, tx_id, tx_row)
        await query.edit_message_text("❌ Operatsiya bekor qilindi va ham botdan, ham ilovadan o‘chirildi.")
    else:
        await query.edit_message_text("⚠️ Operatsiya topilmadi yoki avval o‘chirilgan.")


async def edit_category_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    parts = query.data.split(":")
    tx_id = int(parts[1])
    tx_type = parts[2] if len(parts) > 2 else "expense"

    categories = EXPENSE_CATEGORIES if tx_type == "expense" else INCOME_CATEGORIES
    keyboard = [
        [InlineKeyboardButton(c, callback_data=f"setcat:{tx_id}:{c}")]
        for c in categories
    ]

    await query.edit_message_text(
        "Kategoriyani tanlang:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def set_category_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user = update.effective_user
    if not user:
        return

    await query.answer()
    parts = query.data.split(":")
    tx_id = int(parts[1])
    new_cat = parts[2]
    tg_id = str(user.id)
    tx_row = db.get_transaction(user_id=tg_id, tx_id=tx_id)

    db.update_transaction_category(user_id=tg_id, tx_id=tx_id, category=new_cat)
    await asyncio.to_thread(_sync_category_to_render, tg_id, tx_id, tx_row, new_cat)
    await query.edit_message_text(f"✅ Kategoriya *{new_cat}* ga o‘zgartirildi.", parse_mode="Markdown")


async def daily_digest_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user:
        return

    tg_id = str(user.id)
    df = db.load_data(user_id=tg_id)
    digest_text = build_daily_digest(df)

    await update.effective_message.reply_text(
        digest_text,
        reply_markup=_start_inline_keyboard(user.first_name, user_id=tg_id),
        parse_mode="Markdown",
    )


# ---------------------------------------------------------------------------
# 3. BOSQICHMA-BOSQICH TRANZAKSIYA QO'SHISH (/add)
# ---------------------------------------------------------------------------
async def begin_add(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user = update.effective_user
    if not user or not db.user_exists(str(user.id)):
        await update.effective_message.reply_text("Iltimos, avval /start orqali ro‘yxatdan o‘ting.")
        return ConversationHandler.END

    keyboard = [[
        InlineKeyboardButton("↘ Chiqim", callback_data="type:expense"),
        InlineKeyboardButton("↗ Kirim", callback_data="type:income"),
    ]]
    await update.effective_message.reply_text(
        "Qaysi turdagi operatsiyani kiritamiz?",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )
    return SELECT_TYPE


async def choose_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["type"] = query.data.split(":", 1)[1]
    label = "chiqim" if context.user_data["type"] == "expense" else "kirim"
    await query.edit_message_text(f"{label.capitalize()} summasini so‘mda yuboring:")
    return ENTER_AMOUNT


async def enter_amount(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    amount = parse_amount(update.effective_message.text)
    if amount <= 0 or amount > 9_000_000_000_000_000:
        await update.effective_message.reply_text("Summani noldan katta qilib kiriting. Masalan: 125000")
        return ENTER_AMOUNT

    context.user_data["amount"] = amount
    categories = EXPENSE_CATEGORIES if context.user_data["type"] == "expense" else INCOME_CATEGORIES
    context.user_data["categories"] = categories

    keyboard = [
        [InlineKeyboardButton(category, callback_data=f"catidx:{idx}")]
        for idx, category in enumerate(categories)
    ]
    await update.effective_message.reply_text(
        "Kategoriyani tanlang:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )
    return SELECT_CATEGORY


async def choose_category(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    idx = int(query.data.split(":", 1)[1])
    context.user_data["category"] = context.user_data["categories"][idx]

    await query.edit_message_text(
        f"Kategoriya: *{context.user_data['category']}*\n"
        "Izoh yuboring yoki izohsiz saqlash uchun pastdagi tugmani bosing:",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("Izohsiz saqlash", callback_data="note:skip")
        ]]),
        parse_mode="Markdown",
    )
    return ENTER_NOTE


async def enter_note(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    desc = update.effective_message.text.strip()[:100]
    return await _finalize_transaction(update, context, desc)


async def skip_note(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    await query.edit_message_reply_markup(reply_markup=None)
    return await _finalize_transaction(update, context, "")


async def _finalize_transaction(update: Update, context: ContextTypes.DEFAULT_TYPE, desc: str) -> int:
    user = update.effective_user
    tx_type = context.user_data["type"]
    amount = context.user_data["amount"]
    category = context.user_data["category"]

    income = amount if tx_type == "income" else 0.0
    expense = amount if tx_type == "expense" else 0.0

    tx_id = db.add_transaction(
        user_id=str(user.id),
        tx_date=date.today().isoformat(),
        description=desc,
        category=category,
        income=income,
        expense=expense,
        source="Telegram",
    )

    if tx_id:
        _sync_tx_to_render(
            tg_id=str(user.id),
            amount=amount,
            tx_type=tx_type,
            category=category,
            description=desc,
            tx_date=date.today().isoformat(),
            source="Telegram",
            user_name=user.first_name or "",
            username=user.username or "",
            local_tx_id=tx_id,
        )
        await update.effective_message.reply_text(
            f"✅ Operatsiya saqlandi!\n{category} · {amount:,.0f} so‘m",
            reply_markup=_main_reply_keyboard(user.first_name, user_id=str(user.id)),
        )
        if expense > 0:
            asyncio.create_task(
                asyncio.to_thread(
                    notifications_service.check_and_send_budget_alerts,
                    str(user.id),
                    category,
                    date.today().isoformat(),
                )
            )
    else:
        await update.effective_message.reply_text("⚠️ Bu operatsiya avval kiritilgan bo‘lishi mumkin.")

    context.user_data.clear()
    return ConversationHandler.END


async def cancel_flow(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    user = update.effective_user
    await update.effective_message.reply_text(
        "Operatsiya bekor qilindi.",
        reply_markup=_main_reply_keyboard(
            user.first_name if user else None,
            user_id=str(user.id) if user else None,
        ),
    )
    return ConversationHandler.END


def _load_env_file() -> None:
    env_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bot_config.env")
    if os.path.exists(env_file):
        with open(env_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    k, v = k.strip(), v.strip()
                    if k and v and k not in os.environ:
                        os.environ[k] = v


# ---------------------------------------------------------------------------
# BOT APPLICATION ISHGA TUSHIRISH
# ---------------------------------------------------------------------------
def main():
    _load_env_file()
    db.init_db()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", DEFAULT_BOT_TOKEN)
    if not token:
        logger.error("TELEGRAM_BOT_TOKEN topilmadi!")
        return

    app = (
        Application.builder()
        .token(token)
        .post_init(setup_webapp_menu)
        .post_shutdown(shutdown_scheduler)
        .build()
    )

    # 1. Ro'yxatdan o'tish ConversationHandler
    reg_handler = ConversationHandler(
        entry_points=[CommandHandler("start", start_command)],
        states={
            REG_NAME: [
                CallbackQueryHandler(reg_name_callback, pattern="^use_tg_name$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, reg_name_text),
            ],
            REG_PHONE: [
                MessageHandler(filters.CONTACT, reg_phone_step),
                MessageHandler(filters.TEXT & ~filters.COMMAND, reg_phone_step),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel_flow)],
        allow_reentry=True,
    )
    app.add_handler(reg_handler)

    # 2. Bosqichma-bosqich qo'shish ConversationHandler (/add)
    add_handler = ConversationHandler(
        entry_points=[
            CommandHandler("add", begin_add),
            MessageHandler(filters.Regex("^➕ Yangi operatsiya$"), begin_add),
        ],
        states={
            SELECT_TYPE: [CallbackQueryHandler(choose_type, pattern="^type:")],
            ENTER_AMOUNT: [MessageHandler(filters.TEXT & ~filters.COMMAND, enter_amount)],
            SELECT_CATEGORY: [CallbackQueryHandler(choose_category, pattern="^catidx:")],
            ENTER_NOTE: [
                CallbackQueryHandler(skip_note, pattern="^note:skip$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, enter_note),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel_flow)],
        allow_reentry=True,
    )
    app.add_handler(add_handler)

    # 3. Buyruqlar va xabarlar
    app.add_handler(CommandHandler("balance", balance_command))
    app.add_handler(MessageHandler(filters.Regex("^💰 Balans$"), balance_command))
    app.add_handler(CallbackQueryHandler(balance_command, pattern="^btn:balance$"))

    app.add_handler(CommandHandler("recent", recent_command))
    app.add_handler(MessageHandler(filters.Regex("^🧾 Oxirgi amallar$"), recent_command))
    app.add_handler(CallbackQueryHandler(recent_command, pattern="^btn:recent$"))

    app.add_handler(CommandHandler("digest", daily_digest_command))
    app.add_handler(MessageHandler(filters.Regex("^🌙 Kunlik hisobot$"), daily_digest_command))

    app.add_handler(CommandHandler("plans", plans_command))
    app.add_handler(MessageHandler(filters.Regex("^🎯 Rejalar$"), plans_command))
    app.add_handler(CallbackQueryHandler(plans_command, pattern="^btn:plans$"))

    app.add_handler(CommandHandler("notifications", notifications_command))
    app.add_handler(MessageHandler(filters.Regex("^🔔 Bildirishnomalar$"), notifications_command))
    app.add_handler(CallbackQueryHandler(notifications_callback, pattern="^notif:"))

    app.add_handler(CallbackQueryHandler(undo_callback, pattern="^undo:"))
    app.add_handler(CallbackQueryHandler(edit_category_callback, pattern="^editcat:"))
    app.add_handler(CallbackQueryHandler(set_category_callback, pattern="^setcat:"))

    # Tezkor matnli xabarlar (45000 tushlik, SMS va h.k.)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, quick_entry_handler))

    logger.info("HAMYON Telegram Boti ishga tushdi...")
    app.run_polling()


if __name__ == "__main__":
    main()
