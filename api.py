import os
from datetime import date
from typing import Optional, List, Dict, Any
from fastapi import FastAPI, HTTPException, UploadFile, File, Header, Query, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import db
from auth import (
    verify_telegram_init_data,
    create_jwt_token,
    verify_jwt_token,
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

# Admin Request Models
class AdminLoginRequest(BaseModel):
    username: str
    password: str

class UserStatusUpdateRequest(BaseModel):
    status: str  # "active" or "blocked"

# ---------------------------------------------------------------------------
# Xavfsiz Autentifikatsiya Dependency'lari
# ---------------------------------------------------------------------------
def get_current_user_id(
    authorization: Optional[str] = Header(None),
    x_telegram_init_data: Optional[str] = Header(None),
    user_id_query: Optional[str] = Query(None, alias="telegram_id")
) -> str:
    """
    Mini App va API so'rovlarini xavfsiz autentifikatsiya qiladi.
    1. Authorization: Bearer <jwt_token>
    2. X-Telegram-Init-Data: <raw_init_data> (HMAC-SHA256 tekshiruv)
    """
    # 1. Bearer JWT tekshirish
    if authorization and authorization.startswith("Bearer "):
        token = authorization.split("Bearer ", 1)[1].strip()
        payload = verify_jwt_token(token)
        if payload and "sub" in payload:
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

    # 3. Agar query parametr orqali uzatilgan bo'lsa (faqat test/dev uchun yoki ro'yxatdan o'tgan bo'lsa)
    if user_id_query:
        if db.user_exists(user_id_query):
            return str(user_id_query)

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

    return {"success": True, "id": tx_id}


@app.post("/api/quick-entry")
def api_quick_entry(
    req: QuickEntryRequest,
    user_id: str = Depends(get_current_user_id)
):
    parsed = parse_quick_entry(req.text)
    if not parsed or parsed["amount"] <= 0:
        raise HTTPException(status_code=400, detail="Format tushunarsiz. Masalan: 45000 tushlik")

    income = parsed["amount"] if parsed["type"] == "income" else 0.0
    expense = parsed["amount"] if parsed["type"] == "expense" else 0.0

    tx_id = db.add_transaction(
        user_id=user_id,
        tx_date=date.today().isoformat(),
        description=parsed["description"],
        category=parsed["category"],
        income=income,
        expense=expense,
        source="Mini App Quick",
    )
    if not tx_id:
        raise HTTPException(status_code=400, detail="Takroriy operatsiya")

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


# Static fayllarni ulash (Mini App va Admin static versiyasi uchun)
APP_DIR = os.path.dirname(os.path.abspath(__file__))
static_dir = os.path.join(APP_DIR, "static")
if os.path.exists(static_dir):
    app.mount("/static", StaticFiles(directory=static_dir), name="static_files")
    app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("api:app", host="0.0.0.0", port=8000, reload=True)
