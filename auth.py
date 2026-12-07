import os
import json
import base64
import hmac
import hashlib
import time
from urllib.parse import parse_qsl, unquote
from typing import Optional, Tuple, Dict, Any

JWT_SECRET = os.environ.get("JWT_SECRET", "hamyon_jwt_secret_2026_x9k2")
DEFAULT_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "9158980244:AAEs0W8gufdMh-IDECykMHShv9p2e-3PGIo")


# ---------------------------------------------------------------------------
# Telegram WebApp initData HMAC-SHA256 Tekshiruvi (Rasmiy Telegram standarti)
# ---------------------------------------------------------------------------
def verify_telegram_init_data(
    init_data: str,
    bot_token: Optional[str] = None,
    max_age_seconds: int = 86400 * 3  # 3 kunlik ruxsat etilgan oraliq (replay attack himoyasi)
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """
    Telegram Mini App'dan kelgan `initData` qatorining haqiqiyligini tekshiradi.
    
    Telegram initData formati:
    query_id=...&user={"id":123,...}&auth_date=1620000000&hash=...
    
    Qaytadi:
        (is_valid: bool, message: str, user_data: dict | None)
    """
    if not init_data or not isinstance(init_data, str):
        return False, "initData bo‘sh yoki noto‘g‘ri formatda", None

    token = bot_token or os.environ.get("TELEGRAM_BOT_TOKEN", DEFAULT_BOT_TOKEN)
    if not token:
        return False, "TELEGRAM_BOT_TOKEN sozlanmagan", None

    try:
        # URL-encoded qatorni ajratib olamiz
        parsed_items = dict(parse_qsl(init_data, keep_blank_values=True))
    except Exception as e:
        return False, f"initData tahlilida xatolik: {e}", None

    received_hash = parsed_items.pop("hash", None)
    if not received_hash:
        return False, "initData tarkibida 'hash' mavjud emas", None

    # Telegram tekshiruv qoidasi:
    # 1. 'hash' o'chiriladi
    # 2. Qolgan barcha parametrlar alfavit bo'yicha saralanadi (key=value)
    # 3. "\n" bilan birlashtiriladi
    data_check_list = []
    for k in sorted(parsed_items.keys()):
        data_check_list.append(f"{k}={parsed_items[k]}")
    data_check_string = "\n".join(data_check_list)

    # 4. Secret key = HMAC_SHA256(b"WebAppData", bot_token)
    secret_key = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()

    # 5. Calculated hash = HMAC_SHA256(secret_key, data_check_string)
    calculated_hash = hmac.new(
        secret_key,
        data_check_string.encode("utf-8"),
        hashlib.sha256
    ).hexdigest()

    # 6. Konstant vaqtli solishtirish (timing attack himoyasi)
    if not hmac.compare_digest(calculated_hash, received_hash):
        return False, "HMAC-SHA256 imzosi mos kelmadi (ma'lumot soxtalashtirilgan)", None

    # 7. auth_date eskirganligini tekshirish
    auth_date_str = parsed_items.get("auth_date")
    if auth_date_str and auth_date_str.isdigit():
        auth_date = int(auth_date_str)
        current_time = int(time.time())
        if max_age_seconds > 0 and (current_time - auth_date) > max_age_seconds:
            return False, "initData muddati o‘tgan (eskirgan sessiya)", None

    # 8. User ma'lumotlarini ajratib olish
    user_str = parsed_items.get("user")
    user_obj = None
    if user_str:
        try:
            user_obj = json.loads(user_str)
        except Exception:
            return False, "user parametri JSON formatida emas", None

    return True, "Muvaffaqiyatli tekshirildi", user_obj


# ---------------------------------------------------------------------------
# Xavfsiz JWT Sessiya Tokenlari (HMAC-SHA256)
# ---------------------------------------------------------------------------
def create_jwt_token(payload_data: dict, expires_in: int = 86400 * 30) -> str:
    """
    Foydalanuvchi yoki Admin uchun xavfsiz HS256 JWT token yaratadi.
    Standart 30 kunlik sessiya.
    """
    secret = os.environ.get("JWT_SECRET", JWT_SECRET)
    header = {"alg": "HS256", "typ": "JWT"}
    
    data = dict(payload_data)
    data["exp"] = int(time.time()) + expires_in
    data["iat"] = int(time.time())

    h_b64 = base64.urlsafe_b64encode(json.dumps(header).encode("utf-8")).decode("utf-8").rstrip("=")
    p_b64 = base64.urlsafe_b64encode(json.dumps(data).encode("utf-8")).decode("utf-8").rstrip("=")
    signing_input = f"{h_b64}.{p_b64}"
    
    sig = hmac.new(secret.encode("utf-8"), signing_input.encode("utf-8"), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).decode("utf-8").rstrip("=")
    
    return f"{h_b64}.{p_b64}.{sig_b64}"


def verify_jwt_token(token: str) -> Optional[dict]:
    """
    JWT tokenni tekshiradi va payloadni qaytaradi. Noto'g'ri yoki eskirgan bo'lsa None qaytadi.
    """
    if not token or not isinstance(token, str):
        return None
        
    secret = os.environ.get("JWT_SECRET", JWT_SECRET)
    parts = token.strip().split(".")
    if len(parts) != 3:
        return None
        
    h_b64, p_b64, sig_b64 = parts
    signing_input = f"{h_b64}.{p_b64}"
    
    expected_sig = hmac.new(secret.encode("utf-8"), signing_input.encode("utf-8"), hashlib.sha256).digest()
    expected_sig_b64 = base64.urlsafe_b64encode(expected_sig).decode("utf-8").rstrip("=")
    
    if not hmac.compare_digest(sig_b64, expected_sig_b64):
        return None
        
    try:
        # Base64 padding tiklash
        padding = "=" * (4 - len(p_b64) % 4)
        payload_bytes = base64.urlsafe_b64decode(p_b64 + padding)
        payload = json.loads(payload_bytes.decode("utf-8"))
        
        # Muddati o'tganligini tekshirish
        if "exp" in payload and payload["exp"] < time.time():
            return None
            
        return payload
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Bot -> Backend Sinxronizatsiyasi uchun HMAC-SHA256 Imzo
# ---------------------------------------------------------------------------
def create_bot_sync_headers(user_id: str, bot_token: Optional[str] = None) -> Dict[str, str]:
    """Lokal botdan Render backendiga xavfsiz tranzaksiya yuborish uchun HMAC imzo yaratadi."""
    token = bot_token or os.environ.get("TELEGRAM_BOT_TOKEN", DEFAULT_BOT_TOKEN)
    if not token:
        return {}
    ts = str(int(time.time()))
    uid = str(user_id).strip()
    key = hashlib.sha256(f"hamyon_bot_sync:{token}".encode("utf-8")).digest()
    sig = hmac.new(key, f"{uid}:{ts}".encode("utf-8"), hashlib.sha256).hexdigest()
    return {
        "X-Bot-Sync-Uid": uid,
        "X-Bot-Sync-Ts": ts,
        "X-Bot-Sync-Sig": sig,
    }


def verify_bot_sync_headers(
    uid: Optional[str],
    ts: Optional[str],
    sig: Optional[str],
    bot_token: Optional[str] = None,
    max_age_seconds: int = 300,
) -> bool:
    if not uid or not ts or not sig:
        return False
    token = bot_token or os.environ.get("TELEGRAM_BOT_TOKEN", DEFAULT_BOT_TOKEN)
    if not token:
        return False
    try:
        ts_int = int(ts)
    except ValueError:
        return False
    if abs(int(time.time()) - ts_int) > max_age_seconds:
        return False

    key = hashlib.sha256(f"hamyon_bot_sync:{token}".encode("utf-8")).digest()
    expected = hmac.new(key, f"{str(uid).strip()}:{ts}".encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig.strip())
