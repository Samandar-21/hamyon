import os
from datetime import date
from typing import Optional, List, Dict, Any
from fastapi import FastAPI, HTTPException, UploadFile, File, Header, Query, Depends, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import db
import notifications_service
from auth import (
    verify_telegram_init_data,
    create_jwt_token,
    verify_jwt_token,
    verify_bot_sync_headers,
    DEFAULT_BOT_TOKEN,
)
from wallet_analytics import (
    budget_status,
    build_daily_digest,
    category_expenses,
    get_dashboard_metrics,
    monthly_summary,
    period_data,
)
from wallet_import import import_dataframe, read_uploaded_file
from wallet_utils import CATEGORIES, categorize_description, parse_quick_entry

app = FastAPI(title="HAMYON Smart Wallet API", version="2.0.0")


@app.on_event("startup")
def on_startup():
    db.init_db()
    db.init_default_admin()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# Pydantic Modellari
# ---------------------------------------------------------------------------
class TelegramAuthRequest(BaseModel):
    init_data: str

class UserAuthRequest(BaseModel):
    telegram_id: str
    phone_number: Optional[str] = ""
    first_name: Optional[str] = ""
    last_name: Optional[str] = ""
    username: Optional[str] = ""
class TransactionCreate(BaseModel):
    amount: float
    type: str  # "income" or "expense"
    category: Optional[str] = "Boshqa"
    description: Optional[str] = ""
    tx_date: Optional[str] = None
    source: Optional[str] = "Mobile App"

class QuickEntryRequest(BaseModel):
    text: str

class BudgetSet(BaseModel):
    category: str
    limit_amount: float

class CategoryUpdate(BaseModel):
    category: str

# Plans Models
class GoalCreateRequest(BaseModel):
    name: str
    category: str
    icon: Optional[str] = "🎯"
    target_amount: float
    initial_amount: Optional[float] = 0.0
    start_date: Optional[str] = None
    end_date: str
    note: Optional[str] = ""

class GoalUpdateRequest(BaseModel):
    name: str
    category: str
    icon: Optional[str] = "🎯"
    target_amount: float
    end_date: str
    note: Optional[str] = ""

class GoalTransactRequest(BaseModel):
    amount: float
    type: Optional[str] = "deposit"

class DebtCreateRequest(BaseModel):
    person_name: str
    debt_type: str  # "given" or "taken"
    amount: float
    taken_at: Optional[str] = None
    due_date: str
    note: Optional[str] = ""

class DebtRepayRequest(BaseModel):
    amount: float

class ScheduledPaymentCreateRequest(BaseModel):
    name: str
    amount: float
    pay_date: str
    category: str
    repeat_interval: Optional[str] = "monthly"
    note: Optional[str] = ""

# Admin Request Models
class AdminLoginRequest(BaseModel):
    username: str
    password: str

class UserStatusUpdateRequest(BaseModel):
    status: str  # "active" or "blocked"

class NotificationSettingsUpdateRequest(BaseModel):
    daily_tip_enabled: Optional[bool] = None
    daily_tip_time: Optional[str] = None
    inactivity_reminder_enabled: Optional[bool] = None
    inactivity_reminder_time: Optional[str] = None
    daily_report_enabled: Optional[bool] = None
    daily_report_time: Optional[str] = None
    weekly_report_enabled: Optional[bool] = None
    weekly_report_time: Optional[str] = None
    monthly_report_enabled: Optional[bool] = None
    monthly_report_time: Optional[str] = None
    budget_alerts_enabled: Optional[bool] = None
    goal_alerts_enabled: Optional[bool] = None
    payment_reminders_enabled: Optional[bool] = None
    timezone: Optional[str] = None

class AdminTestNotificationRequest(BaseModel):
    user_id: str
    notification_type: Optional[str] = "test"
    custom_message: Optional[str] = None

class FinancialTipCreateRequest(BaseModel):
    category: str
    title: str
    content: str

class FinancialTipToggleRequest(BaseModel):
    is_active: bool

class TransactionMatchDeleteRequest(BaseModel):
    tx_date: str
    income: float = 0.0
    expense: float = 0.0
    category: Optional[str] = ""
    description: Optional[str] = ""

class TransactionMatchCategoryRequest(BaseModel):
    tx_date: str
    income: float = 0.0
    expense: float = 0.0
    description: Optional[str] = ""
    category: str

# ---------------------------------------------------------------------------
# Xavfsiz Autentifikatsiya Dependency'lari
# ---------------------------------------------------------------------------
def get_current_user_id(
    authorization: Optional[str] = Header(None),
    x_telegram_init_data: Optional[str] = Header(None),
    x_bot_sync_uid: Optional[str] = Header(None),
    x_bot_sync_ts: Optional[str] = Header(None),
    x_bot_sync_sig: Optional[str] = Header(None),
    user_id_query: Optional[str] = Query(None, alias="telegram_id")
) -> str:
    """
    Mini App va API so'rovlarini xavfsiz autentifikatsiya qiladi.
    1. Authorization: Bearer <jwt_token>
    2. X-Telegram-Init-Data: <raw_init_data> (HMAC-SHA256 tekshiruv)
    3. X-Bot-Sync-* sarlavhalari (Bot -> Render backend sinxronizatsiyasi)
    """
    # 1. Bearer JWT tekshirish
    if authorization and authorization.startswith("Bearer "):
        token = authorization.split("Bearer ", 1)[1].strip()
        payload = verify_jwt_token(token)
        if payload and "sub" in payload and payload.get("role", "user") == "user":
            uid = str(payload["sub"])
            db.update_user_activity(uid)
            return uid

    # 2. X-Telegram-Init-Data sarlavhasi
    if x_telegram_init_data:
        valid, msg, u = verify_telegram_init_data(x_telegram_init_data)
        if valid and u and "id" in u:
            uid = str(u["id"])
            db.register_or_update_user(
                telegram_id=uid,
                first_name=u.get("first_name", ""),
                last_name=u.get("last_name", ""),
                username=u.get("username", "")
            )
            return uid
        raise HTTPException(status_code=401, detail=f"Telegram initData xato: {msg}")

    # 3. Lokal bot sinxronizatsiyasi (HMAC-SHA256 bilan tasdiqlangan)
    if x_bot_sync_sig and verify_bot_sync_headers(x_bot_sync_uid, x_bot_sync_ts, x_bot_sync_sig):
        uid = str(x_bot_sync_uid).strip()
        if not db.user_exists(uid):
            db.register_or_update_user(telegram_id=uid, first_name="Foydalanuvchi")
        db.update_user_activity(uid)
        return uid

    # 3. Faqat rivojlantirish muhitida (ALLOW_DEV_AUTH=true) va production bo'lmaganda ruxsat etiladi
    is_prod = os.environ.get("ENVIRONMENT", "").lower() == "production"
    allow_dev = os.environ.get("ALLOW_DEV_AUTH", "").lower() == "true"
    if allow_dev and not is_prod:
        if user_id_query and db.user_exists(user_id_query):
            return str(user_id_query)
        users = db.get_all_users()
        if users:
            return str(users[0]["telegram_id"])
        default_uid = "5377564628"
        db.register_or_update_user(telegram_id=default_uid, first_name="Foydalanuvchi", username="hamyon_user")
        return default_uid

    raise HTTPException(
        status_code=401,
        detail="Avtorizatsiyadan o‘tilmagan! Iltimos, Telegram Mini App orqali kiring."
    )


def get_current_admin(authorization: Optional[str] = Header(None)) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Admin tokeni talab qilinadi")
    token = authorization.split("Bearer ", 1)[1].strip()
    payload = verify_jwt_token(token)
    if not payload or payload.get("role") not in ["admin", "superadmin"]:
        raise HTTPException(status_code=401, detail="Admin sessiyasi haqiqiy emas yoki eskirgan")
    return payload


# ---------------------------------------------------------------------------
# TELEGRAM MINI APP AVTENTIFIKATSIYA ENDPOINTLARI
# ---------------------------------------------------------------------------
@app.post("/api/auth/telegram-webapp")
def api_auth_telegram_webapp(req: TelegramAuthRequest):
    """
    Telegram Web App ochilganda initData ma'lumotini backendda
    HMAC-SHA256 yordamida tekshiradi.
    initDataUnsafe ma'lumotiga ASLO ishonilmaydi!
    """
    is_valid, message, tg_user = verify_telegram_init_data(req.init_data)
    if not is_valid or not tg_user:
        raise HTTPException(status_code=401, detail=f"Telegram autentifikatsiya rad etildi: {message}")

    telegram_id = str(tg_user["id"])
    existing = db.get_user(telegram_id)
    first_name = (existing.get("first_name") if existing else "") or tg_user.get("first_name") or tg_user.get("username") or ""
    last_name = tg_user.get("last_name", "")
    username = tg_user.get("username", "")

    # Bazadan tekshirish yoki yaratish/yangilash
    user = db.register_or_update_user(
        telegram_id=telegram_id,
        first_name=first_name,
        last_name=last_name,
        username=username
    )

    if user.get("status") == "blocked":
        raise HTTPException(status_code=403, detail="Sizning hisobingiz bloklangan!")

    # Xavfsiz JWT sessiya tokeni yaratish (30 kunlik)
    token = create_jwt_token({
        "sub": telegram_id,
        "name": first_name,
        "username": username,
        "role": "user"
    })

    return {
        "success": True,
        "token": token,
        "user": user
    }


@app.get("/api/auth/me")
def api_get_my_profile(user_id: str = Depends(get_current_user_id)):
    user = db.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi")
    return {"success": True, "user": user}


# ---------------------------------------------------------------------------
# FOYDALANUVCHI BOG'LANGAN MOLIZVIY ENDPOINTLAR
# ---------------------------------------------------------------------------
@app.get("/api/dashboard")
def api_dashboard(
    period: Optional[str] = "30 kun",
    user_id: str = Depends(get_current_user_id)
):
    """
    Faqat joriy foydalanuvchining shaxsiy balansi va xarajatlarini ko'rsatadi.
    """
    raw_df = db.load_data(user_id=user_id)
    filtered_df = period_data(raw_df, period)
    all_metrics = get_dashboard_metrics(raw_df)
    period_metrics = get_dashboard_metrics(filtered_df)
    cat_expenses = category_expenses(filtered_df).to_dict(orient="records")
    monthly = monthly_summary(filtered_df).to_dict(orient="records")
    recent_txs = raw_df.head(20).to_dict(orient="records")

    return {
        "all_metrics": all_metrics,
        "period_metrics": period_metrics,
        "category_expenses": cat_expenses,
        "monthly_summary": monthly,
        "recent_transactions": recent_txs,
        "categories": CATEGORIES,
    }


@app.get("/api/transactions")
def api_transactions(
    limit: int = 100,
    user_id: str = Depends(get_current_user_id)
):
    df = db.load_data(user_id=user_id).head(limit)
    return df.to_dict(orient="records")


@app.post("/api/transactions")
def api_add_transaction(
    tx: TransactionCreate,
    background_tasks: BackgroundTasks,
    user_id: str = Depends(get_current_user_id)
):
    tx_date = tx.tx_date or date.today().isoformat()
    income = tx.amount if tx.type == "income" else 0.0
    expense = tx.amount if tx.type == "expense" else 0.0

    tx_id = db.add_transaction(
        user_id=user_id,
        tx_date=tx_date,
        description=tx.description or "",
        category=tx.category or "Boshqa",
        income=income,
        expense=expense,
        source=tx.source or "Mini App",
    )
    if not tx_id:
        raise HTTPException(status_code=400, detail="Takroriy operatsiya (avval kiritilgan)")

    if expense > 0:
        background_tasks.add_task(
            notifications_service.check_and_send_budget_alerts,
            user_id,
            tx.category or "Boshqa",
            tx_date,
        )

    return {"success": True, "id": tx_id}


@app.post("/api/quick-entry")
def api_quick_entry(
    req: QuickEntryRequest,
    background_tasks: BackgroundTasks,
    user_id: str = Depends(get_current_user_id)
):
    parsed = parse_quick_entry(req.text)
    if not parsed or parsed["amount"] <= 0:
        raise HTTPException(status_code=400, detail="Format tushunarsiz. Masalan: 45000 tushlik")

    income = parsed["amount"] if parsed["type"] == "income" else 0.0
    expense = parsed["amount"] if parsed["type"] == "expense" else 0.0
    tx_date = date.today().isoformat()

    tx_id = db.add_transaction(
        user_id=user_id,
        tx_date=tx_date,
        description=parsed["description"],
        category=parsed["category"],
        income=income,
        expense=expense,
        source="Mini App Quick",
    )
    if not tx_id:
        raise HTTPException(status_code=400, detail="Takroriy operatsiya")

    if expense > 0:
        background_tasks.add_task(
            notifications_service.check_and_send_budget_alerts,
            user_id,
            parsed["category"],
            tx_date,
        )

    return {"success": True, "id": tx_id, "parsed": parsed}


@app.delete("/api/transactions")
def api_delete_transactions_by_period(
    period: str = Query("all"),
    user_id: str = Depends(get_current_user_id)
):
    if period not in ("day", "week", "month", "all"):
        raise HTTPException(status_code=400, detail="Noto‘g‘ri davr tanlandi (day, week, month, all)")
    deleted_count = db.delete_transactions_by_period(user_id=user_id, period=period)
    return {"success": True, "deleted_count": deleted_count, "period": period}


@app.post("/api/transactions/delete-match")
def api_delete_matching_transaction(
    req: TransactionMatchDeleteRequest,
    user_id: str = Depends(get_current_user_id),
):
    deleted = db.delete_matching_transaction(
        user_id=user_id,
        tx_date=req.tx_date,
        income=req.income,
        expense=req.expense,
        category=req.category or "",
        description=req.description or "",
    )
    return {"success": True, "deleted": deleted}


@app.patch("/api/transactions/category-match")
def api_update_matching_category(
    req: TransactionMatchCategoryRequest,
    user_id: str = Depends(get_current_user_id),
):
    updated = db.update_matching_transaction_category(
        user_id=user_id,
        tx_date=req.tx_date,
        income=req.income,
        expense=req.expense,
        description=req.description or "",
        new_category=req.category,
    )
    return {"success": True, "updated": updated}


@app.delete("/api/transactions/{tx_id}")
def api_delete_transaction(
    tx_id: int,
    user_id: str = Depends(get_current_user_id)
):
    success = db.delete_transaction(user_id=user_id, tx_id=tx_id)
    if not success:
        raise HTTPException(status_code=404, detail="Tranzaksiya topilmadi yoki o‘chirish huquqi yo‘q")
    return {"success": True}


@app.patch("/api/transactions/{tx_id}/category")
def api_update_category(
    tx_id: int,
    req: CategoryUpdate,
    user_id: str = Depends(get_current_user_id)
):
    success = db.update_transaction_category(user_id=user_id, tx_id=tx_id, category=req.category)
    if not success:
        raise HTTPException(status_code=404, detail="Tranzaksiya topilmadi")
    return {"success": True}


@app.get("/api/budgets")
def api_get_budgets(user_id: str = Depends(get_current_user_id)):
    df = db.load_data(user_id=user_id)
    budgets_df = db.load_budgets(user_id=user_id)
    status = budget_status(df, budgets_df).to_dict(orient="records")
    return {"budgets": status}


@app.post("/api/budgets")
def api_save_budget(
    req: BudgetSet,
    user_id: str = Depends(get_current_user_id)
):
    db.save_budget(user_id=user_id, category=req.category, limit_amount=req.limit_amount)
    return {"success": True}


# ---------------------------------------------------------------------------
# REJALAR (PLANS) VA MAQSADLAR ENDPOINTLARI
# ---------------------------------------------------------------------------
@app.get("/api/plans/overview")
def api_plans_overview(user_id: str = Depends(get_current_user_id)):
    """Rejalar bo'limining umumiy ko'rsatkichlari, modullar xulosasi va aqlli moliyaviy tavsiyalar."""
    from datetime import datetime, date, timedelta
    import calendar

    df = db.load_data(user_id=user_id)
    budgets_df = db.load_budgets(user_id=user_id)
    raw_status = budget_status(df, budgets_df).to_dict(orient="records")
    b_status = []
    for b in raw_status:
        lim = float(b.get("limit") or b.get("Limit") or 0)
        spt = float(b.get("spent") or b.get("Xarajat") or 0)
        cat = b.get("category") or b.get("Kategoriya") or ""
        pct = round((spt / lim * 100), 1) if lim > 0 else 0.0
        b_status.append({
            "Kategoriya": cat,
            "Limit": lim,
            "Xarajat": spt,
            "Foiz": pct,
            "category": cat,
            "limit": lim,
            "spent": spt,
        })

    total_budget = sum([b["Limit"] for b in b_status])
    total_spent = sum([b["Xarajat"] for b in b_status])
    remaining_budget = max(0.0, total_budget - total_spent)
    progress = round((total_spent / total_budget * 100), 1) if total_budget > 0 else 0.0

    today = date.today()
    _, days_in_month = calendar.monthrange(today.year, today.month)
    days_left = max(1, days_in_month - today.day + 1)
    daily_recommended = round(remaining_budget / days_left) if remaining_budget > 0 else 0

    goals = db.get_savings_goals(user_id)
    debts = db.get_debts(user_id)
    sched = db.get_scheduled_payments(user_id)

    # Aqlli dinamik tavsiyalar
    insights = []
    if total_budget > 0 and progress >= 80:
        insights.append(f"Oylik budjetingizning {int(progress)} foizini sarfladingiz.")
    elif daily_recommended > 0:
        insights.append(f"Bugungi tavsiya etilgan xarajat limitingiz: {daily_recommended:,.0f} so‘m.".replace(",", " "))

    for b in b_status:
        if float(b.get("Foiz", 0)) >= 100:
            insights.append(f"Ushbu oy {b.get('Kategoriya')} xarajatlaringiz belgilangan limitdan oshdi.")
            break

    # Yaqinlashayotgan to'lov eslatmasi
    for p in sched:
        if p.get("status") == "pending":
            try:
                p_date = datetime.strptime(p.get("pay_date"), "%Y-%m-%d").date()
                diff = (p_date - today).days
                if 0 <= diff <= 3:
                    if diff == 0:
                        insights.append(f"Bugun «{p.get('name')}» to‘lovingiz bor ({p.get('amount'):,.0f} so‘m).".replace(",", " "))
                    else:
                        insights.append(f"{diff} kundan keyin «{p.get('name')}» to‘lovingiz bor.".replace(",", " "))
                    break
            except Exception:
                pass

    # Faol maqsadlar tavsiyasi
    for g in goals:
        if float(g.get("initial_amount", 0)) < float(g.get("target_amount", 0)):
            try:
                e_date = datetime.strptime(g.get("end_date"), "%Y-%m-%d").date()
                m_diff = max(1, (e_date.year - today.year) * 12 + (e_date.month - today.month))
                needed_monthly = (float(g.get("target_amount")) - float(g.get("initial_amount"))) / m_diff
                insights.append(f"«{g.get('name')}» maqsadiga erishish uchun har oy taxminan {needed_monthly:,.0f} so‘m ajratishingiz kerak.".replace(",", " "))
                break
            except Exception:
                pass

    if not insights:
        insights.append("Barcha moliyaviy rejalaringiz me'yorda ketmoqda. Yangi maqsad qo‘shing!")

    debts_given = sum([float(d["amount"]) for d in debts if d["debt_type"] == "given" and d["status"] == "active"])
    debts_taken = sum([float(d["amount"]) for d in debts if d["debt_type"] == "taken" and d["status"] == "active"])

    return {
        "monthly_budget": total_budget,
        "spent": total_spent,
        "remaining": remaining_budget,
        "progress": progress,
        "daily_recommended": daily_recommended,
        "days_left": days_left,
        "budgets_list": b_status,
        "insights": insights,
        "summary": {
            "goals_count": len(goals),
            "debts_given_total": debts_given,
            "debts_taken_total": debts_taken,
            "scheduled_count": len([p for p in sched if p["status"] == "pending"])
        }
    }


# Moliyaviy maqsadlar (Savings Goals)
@app.get("/api/goals")
def api_get_goals(user_id: str = Depends(get_current_user_id)):
    return db.get_savings_goals(user_id)

@app.post("/api/goals")
def api_create_goal(req: GoalCreateRequest, user_id: str = Depends(get_current_user_id)):
    from datetime import date
    start_d = req.start_date or str(date.today())
    return db.add_savings_goal(
        user_id=user_id,
        name=req.name,
        category=req.category,
        icon=req.icon or "🎯",
        target_amount=req.target_amount,
        initial_amount=req.initial_amount or 0.0,
        start_date=start_d,
        end_date=req.end_date,
        note=req.note or ""
    )

@app.patch("/api/goals/{goal_id}")
def api_update_goal(goal_id: int, req: GoalUpdateRequest, user_id: str = Depends(get_current_user_id)):
    ok = db.update_savings_goal(
        user_id=user_id,
        goal_id=goal_id,
        name=req.name,
        category=req.category,
        icon=req.icon or "🎯",
        target_amount=req.target_amount,
        end_date=req.end_date,
        note=req.note or ""
    )
    if not ok:
        raise HTTPException(status_code=404, detail="Maqsad topilmadi")
    return {"success": True}

@app.delete("/api/goals/{goal_id}")
def api_delete_goal(goal_id: int, user_id: str = Depends(get_current_user_id)):
    ok = db.delete_savings_goal(user_id=user_id, goal_id=goal_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Maqsad topilmadi")
    return {"success": True}

@app.post("/api/goals/{goal_id}/deposit")
def api_deposit_goal(
    goal_id: int,
    req: GoalTransactRequest,
    background_tasks: BackgroundTasks,
    user_id: str = Depends(get_current_user_id),
):
    res = db.transact_savings_goal(user_id=user_id, goal_id=goal_id, amount=req.amount, tx_type="deposit")
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error"))
    if res.get("is_completed"):
        background_tasks.add_task(
            notifications_service.send_goal_completed_notification,
            user_id,
            goal_id,
            res.get("name", "Maqsad"),
            float(res.get("target_amount", 0)),
            float(res.get("new_amount", 0)),
        )
    return res

@app.post("/api/goals/{goal_id}/withdraw")
def api_withdraw_goal(goal_id: int, req: GoalTransactRequest, user_id: str = Depends(get_current_user_id)):
    res = db.transact_savings_goal(user_id=user_id, goal_id=goal_id, amount=req.amount, tx_type="withdraw")
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error"))
    return res


# Qarzlar nazorati (Debts)
@app.get("/api/debts")
def api_get_debts(user_id: str = Depends(get_current_user_id)):
    return db.get_debts(user_id)

@app.post("/api/debts")
def api_create_debt(req: DebtCreateRequest, user_id: str = Depends(get_current_user_id)):
    from datetime import date
    taken_at = req.taken_at or str(date.today())
    return db.add_debt(
        user_id=user_id,
        person_name=req.person_name,
        debt_type=req.debt_type,
        amount=req.amount,
        taken_at=taken_at,
        due_date=req.due_date,
        note=req.note or ""
    )

@app.post("/api/debts/{debt_id}/repay")
def api_repay_debt(debt_id: int, req: DebtRepayRequest, user_id: str = Depends(get_current_user_id)):
    res = db.repay_debt(user_id=user_id, debt_id=debt_id, amount=req.amount)
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error"))
    return res

@app.delete("/api/debts/{debt_id}")
def api_delete_debt(debt_id: int, user_id: str = Depends(get_current_user_id)):
    ok = db.delete_debt(user_id=user_id, debt_id=debt_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Qarz topilmadi")
    return {"success": True}


# Rejalashtirilgan to'lovlar (Scheduled payments)
@app.get("/api/scheduled-payments")
def api_get_scheduled_payments(user_id: str = Depends(get_current_user_id)):
    return db.get_scheduled_payments(user_id)

@app.post("/api/scheduled-payments")
def api_create_scheduled_payment(req: ScheduledPaymentCreateRequest, user_id: str = Depends(get_current_user_id)):
    return db.add_scheduled_payment(
        user_id=user_id,
        name=req.name,
        amount=req.amount,
        pay_date=req.pay_date,
        category=req.category,
        repeat_interval=req.repeat_interval or "monthly",
        note=req.note or ""
    )

@app.post("/api/scheduled-payments/{payment_id}/complete")
def api_complete_scheduled_payment(
    payment_id: int,
    background_tasks: BackgroundTasks,
    user_id: str = Depends(get_current_user_id),
):
    res = db.complete_scheduled_payment(user_id=user_id, payment_id=payment_id)
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error"))
    background_tasks.add_task(
        notifications_service.check_and_send_budget_alerts,
        user_id,
        res.get("category", "Kommunal"),
        date.today().isoformat(),
    )
    return res

@app.delete("/api/scheduled-payments/{payment_id}")
def api_delete_scheduled_payment(payment_id: int, user_id: str = Depends(get_current_user_id)):
    ok = db.delete_scheduled_payment(user_id=user_id, payment_id=payment_id)
    if not ok:
        raise HTTPException(status_code=404, detail="To'lov topilmadi")
    return {"success": True}


# ---------------------------------------------------------------------------
# SMART BILDIRISHNOMALAR (NOTIFICATIONS) API ENDPOINTLARI
# ---------------------------------------------------------------------------
@app.get("/api/notifications/settings")
def api_get_notification_settings(user_id: str = Depends(get_current_user_id)):
    settings = db.get_notification_settings(user_id)
    return {"success": True, "settings": settings}


@app.patch("/api/notifications/settings")
def api_update_notification_settings(
    req: NotificationSettingsUpdateRequest,
    user_id: str = Depends(get_current_user_id),
):
    updates = req.model_dump(exclude_unset=True) if hasattr(req, "model_dump") else req.dict(exclude_unset=True)
    try:
        settings = db.update_notification_settings(user_id, updates)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"success": True, "settings": settings}


@app.get("/api/notifications/history")
def api_get_notification_history(
    limit: int = Query(50, ge=1, le=200),
    user_id: str = Depends(get_current_user_id),
):
    history = db.get_notification_history(user_id, limit=limit)
    return {"success": True, "history": history}


@app.post("/api/admin/notifications/test")
def api_admin_send_test_notification(
    req: AdminTestNotificationRequest,
    authorization: Optional[str] = Header(None),
):
    admin = get_current_admin(authorization)
    res = notifications_service.send_admin_test_notification(
        user_id=req.user_id,
        notification_type=req.notification_type or "test",
        custom_message=req.custom_message,
    )
    db.add_audit_log(
        admin["id"],
        admin["sub"],
        "ADMIN_TEST_NOTIFICATION",
        details=f"Target user {req.user_id}, type={req.notification_type}, status={res.get('status')}",
    )
    if not res.get("sent"):
        raise HTTPException(status_code=400, detail=res.get("error") or "Test bildirishnoma yuborilmadi")
    return {"success": True, "result": res}



@app.post("/api/import-excel")
async def api_import_excel(
    file: UploadFile = File(...),
    user_id: str = Depends(get_current_user_id)
):
    try:
        raw = read_uploaded_file(file.file, filename=file.filename or "")
        if raw.empty:
            raise HTTPException(status_code=400, detail="Fayl bo‘sh yoki o‘qib bo‘lmadi")
        
        # import_dataframe user_id bilan chaqiriladi
        from wallet_db import db as legacy_db
        result = import_dataframe(legacy_db(), raw, file.filename, user_id=user_id)
        return {"success": True, "result": result}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/reports/daily-digest")
def api_daily_digest(
    target_date: Optional[str] = None,
    user_id: str = Depends(get_current_user_id)
):
    df = db.load_data(user_id=user_id)
    digest = build_daily_digest(df, target_date)
    return {"success": True, "digest": digest}


# ---------------------------------------------------------------------------
# ESKI VA BOT BILAN MOSLIK ENDPOINTLARI
# ---------------------------------------------------------------------------
@app.get("/api/users/{telegram_id}")
def api_get_user(telegram_id: str):
    user = db.get_user(telegram_id)
    if not user:
        raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi")
    return {"success": True, "user": user}


@app.post("/api/users/register")
def api_register_user(req: UserAuthRequest):
    user = db.register_or_update_user(
        telegram_id=req.telegram_id,
        phone_number=req.phone_number or "",
        first_name=req.first_name or "",
        last_name=req.last_name or "",
        username=req.username or "",
    )
    return {"success": True, "user": user}


# ---------------------------------------------------------------------------
# ADMIN PANEL ENDPOINTLARI
# ---------------------------------------------------------------------------
@app.post("/api/admin/login")
def api_admin_login(req: AdminLoginRequest):
    admin = db.get_admin_by_username(req.username)
    if not admin or not db.verify_password(req.password, admin["password_hash"]):
        raise HTTPException(status_code=401, detail="Login yoki parol noto‘g‘ri!")
    if not admin["is_active"]:
        raise HTTPException(status_code=403, detail="Ushbu admin hisobi bloklangan!")

    token = create_jwt_token({
        "sub": admin["username"],
        "id": admin["id"],
        "role": admin["role"],
        "name": admin["full_name"],
    })
    db.add_audit_log(admin["id"], admin["username"], "LOGIN", details="Admin tizimga kirdi")
    return {
        "success": True,
        "token": token,
        "admin": {
            "id": admin["id"],
            "username": admin["username"],
            "name": admin["full_name"],
            "role": admin["role"]
        }
    }

@app.get("/api/admin/me")
def api_admin_me(authorization: Optional[str] = Header(None)):
    admin_payload = get_current_admin(authorization)
    return {"success": True, "admin": admin_payload}

@app.get("/api/admin/dashboard-stats")
def api_admin_dashboard_stats(authorization: Optional[str] = Header(None)):
    admin = get_current_admin(authorization)
    users = db.get_all_users()
    tx_df = db.load_data(user_id=None)  # Barcha tranzaksiyalar
    today_str = date.today().isoformat()

    total_users = len(users)
    active_today_users = len([u for u in users if (u.get("last_active") or "").startswith(today_str)])
    new_today_users = len([u for u in users if (u.get("created_at") or "").startswith(today_str)])

    total_txs = len(tx_df)
    today_txs_df = tx_df[tx_df["tx_date"].astype(str).str.startswith(today_str)] if not tx_df.empty else tx_df
    today_txs_count = len(today_txs_df)

    total_income = float(tx_df["income"].sum()) if "income" in tx_df.columns else 0.0
    total_expense = float(tx_df["expense"].sum()) if "expense" in tx_df.columns else 0.0

    sources_count = tx_df["source"].value_counts().to_dict() if not tx_df.empty and "source" in tx_df.columns else {}
    cat_exp = category_expenses(tx_df).to_dict(orient="records") if not tx_df.empty else []
    monthly = monthly_summary(tx_df).to_dict(orient="records") if not tx_df.empty else []
    plans_data = db.get_admin_plans_overview(limit=10)
    notif_data = db.get_admin_notifications_overview(limit=10)

    return {
        "stats": {
            "total_users": total_users,
            "active_today_users": max(active_today_users, 1 if total_users > 0 else 0),
            "new_today_users": new_today_users,
            "total_txs": total_txs,
            "today_txs": today_txs_count,
            "total_income": total_income,
            "total_expense": total_expense,
            "bot_status": "Online (Faol)",
            "miniapp_status": "Online (Vercel)"
        },
        "plans_summary": plans_data["summary"],
        "notifications_summary": notif_data["stats"],
        "sources": sources_count,
        "category_expenses": cat_exp,
        "monthly_summary": monthly,
        "recent_transactions": tx_df.head(10).to_dict(orient="records") if not tx_df.empty else []
    }

@app.get("/api/admin/users")
def api_admin_get_users(
    authorization: Optional[str] = Header(None),
    search: Optional[str] = None,
    status: Optional[str] = None,
    page: int = 1,
    limit: int = 20
):
    admin = get_current_admin(authorization)
    users = db.get_all_users()
    user_list = [dict(u) for u in users]

    if search:
        s = search.lower()
        user_list = [
            u for u in user_list
            if s in str(u.get("telegram_id", "")).lower()
            or s in str(u.get("first_name", "")).lower()
            or s in str(u.get("username", "")).lower()
            or s in str(u.get("phone_number", "")).lower()
        ]

    if status and status != "all":
        user_list = [u for u in user_list if u.get("status") == status]

    total_count = len(user_list)
    start_idx = (page - 1) * limit
    paginated = user_list[start_idx : start_idx + limit]

    return {
        "total": total_count,
        "page": page,
        "limit": limit,
        "users": paginated
    }

@app.patch("/api/admin/users/{telegram_id}/status")
def api_admin_change_user_status(
    telegram_id: str,
    req: UserStatusUpdateRequest,
    authorization: Optional[str] = Header(None)
):
    admin = get_current_admin(authorization)
    if admin.get("role") != "superadmin":
        raise HTTPException(status_code=403, detail="Faqat Superadmin ruxsati bor!")

    db.update_user_status(telegram_id, req.status)
    db.add_audit_log(
        admin["id"],
        admin["sub"],
        f"USER_STATUS_{req.status.upper()}",
        details=f"Telegram ID {telegram_id} holati {req.status} ga o‘zgartirildi"
    )
    return {"success": True, "status": req.status}

@app.get("/api/admin/audit-logs")
def api_admin_logs(authorization: Optional[str] = Header(None), limit: int = 50):
    admin = get_current_admin(authorization)
    logs = db.get_audit_logs(limit)
    return {"logs": logs}

@app.get("/api/admin/bot-health")
def api_admin_bot_health(authorization: Optional[str] = Header(None)):
    admin = get_current_admin(authorization)
    tx_count = len(db.load_data(user_id=None))
    user_count = len(db.get_all_users())
    return {
        "status": "healthy",
        "bot_username": "@hamyon_hisobi_bot",
        "database_connected": True,
        "database_type": "PostgreSQL" if db.IS_POSTGRES else "SQLite",
        "total_transactions": tx_count,
        "total_registered_users": user_count,
        "webhook": "Long Polling (Barqaror)",
        "api_server": "FastAPI uvicorn v0.54.0",
        "mini_app_url": os.environ.get("TELEGRAM_WEBAPP_URL", "https://hamyon-acc2.onrender.com")
    }


@app.get("/api/reports")
def api_reports(period: str = "Oy", user_id: str = Depends(get_current_user_id)):
    raw_df = db.load_data(user_id=user_id)
    p_map = {"Oy": "30 kun", "Chorak": "Barchasi", "Yil": "Barchasi"}
    filtered = period_data(raw_df, p_map.get(period, "30 kun"))

    metrics = get_dashboard_metrics(filtered)
    cat_exp = category_expenses(filtered).to_dict(orient="records")
    monthly = monthly_summary(raw_df).to_dict(orient="records")

    return {
        "metrics": metrics,
        "category_expenses": cat_exp,
        "monthly_summary": monthly,
    }


@app.post("/api/admin/reset-database")
def api_reset_database(authorization: Optional[str] = Header(None)):
    admin = get_current_admin(authorization)
    if admin.get("role") != "superadmin":
        raise HTTPException(status_code=403, detail="Faqat Superadmin tozalashi mumkin!")
    db.delete_all_users()
    db.add_audit_log(admin["id"], admin["sub"], "RESET_DATABASE", details="Barcha foydalanuvchilar va tranzaksiyalar tozalandi")
    return {"success": True, "message": "Barcha foydalanuvchilar va ma'lumotlar tozalandi"}


@app.get("/api/admin/transactions")
def api_admin_transactions(
    authorization: Optional[str] = Header(None),
    limit: int = Query(200, ge=1, le=1000),
):
    get_current_admin(authorization)
    df = db.load_data(user_id=None).head(limit)
    return df.to_dict(orient="records")


@app.get("/api/admin/plans-stats")
def api_admin_plans_stats(
    authorization: Optional[str] = Header(None),
    limit: int = Query(50, ge=1, le=200),
):
    get_current_admin(authorization)
    return {"success": True, **db.get_admin_plans_overview(limit=limit)}


@app.get("/api/admin/notifications/overview")
def api_admin_notifications_overview(
    authorization: Optional[str] = Header(None),
    limit: int = Query(80, ge=1, le=300),
):
    get_current_admin(authorization)
    return {"success": True, **db.get_admin_notifications_overview(limit=limit)}


@app.post("/api/admin/notifications/tips")
def api_admin_add_financial_tip(
    req: FinancialTipCreateRequest,
    authorization: Optional[str] = Header(None),
):
    admin = get_current_admin(authorization)
    if not req.category.strip() or not req.title.strip() or not req.content.strip():
        raise HTTPException(status_code=400, detail="Kategoriya, sarlavha va matn to‘ldirilishi shart")
    tip = db.add_financial_tip(req.category, req.title, req.content)
    db.add_audit_log(admin["id"], admin["sub"], "ADD_FINANCIAL_TIP", details=f"Tip #{tip['id']}: {req.title}")
    return {"success": True, "tip": tip}


@app.patch("/api/admin/notifications/tips/{tip_id}")
def api_admin_toggle_financial_tip(
    tip_id: int,
    req: FinancialTipToggleRequest,
    authorization: Optional[str] = Header(None),
):
    admin = get_current_admin(authorization)
    ok = db.toggle_financial_tip(tip_id, req.is_active)
    if not ok:
        raise HTTPException(status_code=404, detail="Maslahat topilmadi")
    db.add_audit_log(admin["id"], admin["sub"], "TOGGLE_FINANCIAL_TIP", details=f"Tip #{tip_id} active={req.is_active}")
    return {"success": True}


@app.post("/api/admin/notifications/run-tick")
def api_admin_run_notifications_tick(authorization: Optional[str] = Header(None)):
    admin = get_current_admin(authorization)
    stats = notifications_service.run_scheduled_notifications_tick()
    db.add_audit_log(admin["id"], admin["sub"], "RUN_NOTIFICATIONS_TICK", details=str(stats))
    return {"success": True, "stats": stats}


# Static fayllarni ulash (Mini App va Admin static versiyasi uchun)
APP_DIR = os.path.dirname(os.path.abspath(__file__))
static_dir = os.path.join(APP_DIR, "static")
admin_index_path = os.path.join(static_dir, "admin", "index.html")


@app.get("/admin")
def serve_admin_panel():
    if os.path.exists(admin_index_path):
        return FileResponse(admin_index_path)
    raise HTTPException(status_code=404, detail="Admin panel topilmadi")


if os.path.exists(static_dir):
    app.mount("/static", StaticFiles(directory=static_dir), name="static_files")
    app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("api:app", host="0.0.0.0", port=8000, reload=True)
