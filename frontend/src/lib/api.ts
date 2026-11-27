import { getTelegramInitData } from "./telegram";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL || "https://hamyon-acc2.onrender.com";

let cachedToken = "";

export function setAuthToken(token: string) {
  cachedToken = token;
  if (typeof window !== "undefined") {
    localStorage.setItem("hamyon_jwt_token", token);
  }
}

export function getAuthToken(): string {
  if (cachedToken) return cachedToken;
  if (typeof window !== "undefined") {
    cachedToken = localStorage.getItem("hamyon_jwt_token") || "";
  }
  return cachedToken;
}

/**
 * Telegram initData ni backendga yuborib, HMAC-SHA256 tekshiruvidan o'tkazish
 * va xavfsiz JWT sessiya tokenini olish.
 */
export async function authenticateTelegramUser(): Promise<{ success: boolean; user?: any; token?: string; error?: string }> {
  const initData = getTelegramInitData();

  if (!initData) {
    // Agar lokal test yoki brauzerda ochilgan bo'lsa
    const savedToken = getAuthToken();
    if (savedToken) {
      const meRes = await apiRequest("/api/auth/me");
      if (meRes.ok) {
        const data = await meRes.json();
        return { success: true, user: data.user, token: savedToken };
      }
    }
    return { success: false, error: "Telegram initData topilmadi" };
  }

  try {
    const res = await fetch(`${API_BASE_URL}/api/auth/telegram-webapp`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ init_data: initData }),
    });

    if (!res.ok) {
      const err = await res.json();
      return { success: false, error: err.detail || "Autentifikatsiya rad etildi" };
    }

    const data = await res.json();
    if (data.token) {
      setAuthToken(data.token);
    }
    return { success: true, user: data.user, token: data.token };
  } catch (e: any) {
    return { success: false, error: e.message || "Server bilan ulanishda xatolik" };
  }
}

/**
 * Avtomatik token va initData headerini biriktiruvchi fetch wrapperi
 */
export async function apiRequest(endpoint: string, options: RequestInit = {}): Promise<Response> {
  const token = getAuthToken();
  const initData = getTelegramInitData();

  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string>),
  };

  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  if (initData) {
    headers["X-Telegram-Init-Data"] = initData;
  }

  return fetch(`${API_BASE_URL}${endpoint}`, {
    ...options,
    headers,
  });
}

// Moliyaviy API chaqiriqlari
export async function getDashboardData(period: string = "30 kun") {
  const res = await apiRequest(`/api/dashboard?period=${encodeURIComponent(period)}`);
  if (!res.ok) throw new Error("Dashboard ma'lumotlarini yuklab bo'lmadi");
  return res.json();
}

export async function getTransactions(limit: number = 100) {
  const res = await apiRequest(`/api/transactions?limit=${limit}`);
  if (!res.ok) throw new Error("Tranzaksiyalarni yuklab bo'lmadi");
  return res.json();
}

export async function createTransaction(data: {
  amount: number;
  type: "income" | "expense";
  category: string;
  description?: string;
  tx_date?: string;
}) {
  const res = await apiRequest("/api/transactions", {
    method: "POST",
    body: JSON.stringify(data),
  });
  if (!res.ok) {
    const err = await res.json();
    throw new Error(err.detail || "Tranzaksiyani saqlab bo'lmadi");
  }
  return res.json();
}

export async function sendQuickEntry(text: string) {
  const res = await apiRequest("/api/quick-entry", {
    method: "POST",
    body: JSON.stringify({ text }),
  });
  if (!res.ok) {
    const err = await res.json();
    throw new Error(err.detail || "Kiritish formati tushunarsiz");
  }
  return res.json();
}

export async function deleteTransaction(txId: number) {
  const res = await apiRequest(`/api/transactions/${txId}`, {
    method: "DELETE",
  });
  if (!res.ok) throw new Error("O'chirishda xatolik");
  return res.json();
}
