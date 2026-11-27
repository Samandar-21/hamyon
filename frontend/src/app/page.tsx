"use client";

import { useEffect, useState } from "react";
import {
  initTelegramApp,
  hapticImpact,
} from "@/lib/telegram";
import {
  authenticateTelegramUser,
  getDashboardData,
  getTransactions,
  createTransaction,
  sendQuickEntry,
} from "@/lib/api";

const CATEGORIES_LIST = [
  "Oziq-ovqat", "Transport", "Uy", "Kommunal", "Xaridlar",
  "Sog‘liq", "Ta’lim", "Ko‘ngilochar", "Ish haqi", "Biznes", "Boshqa"
];

export default function MiniAppPage() {
  const [user, setUser] = useState<any>(() => {
    if (typeof window !== "undefined" && window.Telegram?.WebApp?.initDataUnsafe?.user) {
      return window.Telegram.WebApp.initDataUnsafe.user;
    }
    return null;
  });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [dashboard, setDashboard] = useState<any>(null);
  const [transactions, setTransactions] = useState<any[]>([]);

  // Modal states
  const [quickModalOpen, setQuickModalOpen] = useState(false);
  const [quickText, setQuickText] = useState("");

  const [addModalOpen, setAddModalOpen] = useState(false);
  const [addType, setAddType] = useState<"expense" | "income">("expense");
  const [addAmount, setAddAmount] = useState("");
  const [addCategory, setAddCategory] = useState("Oziq-ovqat");
  const [addDesc, setAddDesc] = useState("");

  useEffect(() => {
    initTelegramApp();

    async function initialize() {
      setLoading(true);
      const authRes = await authenticateTelegramUser();
      if (authRes.success && authRes.user) {
        setUser(authRes.user);
        await refreshData();
      } else {
        setError(authRes.error || "Autentifikatsiyadan o‘tib bo‘lmadi.");
      }
      setLoading(false);
    }

    initialize();
  }, []);

  async function refreshData() {
    try {
      const [dash, txs] = await Promise.all([
        getDashboardData("30 kun"),
        getTransactions(50),
      ]);
      setDashboard(dash);
      setTransactions(txs);
    } catch (err: any) {
      console.error("Ma'lumot yuklash xatosi:", err);
    }
  }

  const handleQuickSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!quickText.trim()) return;
    try {
      hapticImpact("medium");
      await sendQuickEntry(quickText.trim());
      setQuickText("");
      setQuickModalOpen(false);
      await refreshData();
    } catch (err: any) {
      alert(err.message || "Xatolik yuz berdi");
    }
  };

  const handleAddSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const amt = parseFloat(addAmount.replace(/\s+/g, ""));
    if (!amt || amt <= 0) return alert("Summani to'g'ri kiriting");

    try {
      hapticImpact("medium");
      await createTransaction({
        amount: amt,
        type: addType,
        category: addCategory,
        description: addDesc,
        tx_date: new Date().toISOString().split("T")[0],
      });
      setAddAmount("");
      setAddDesc("");
      setAddModalOpen(false);
      await refreshData();
    } catch (err: any) {
      alert(err.message || "Xatolik yuz berdi");
    }
  };

  const fmt = (num: number) => {
    return (num || 0).toLocaleString("uz-UZ") + " so‘m";
  };

  if (loading) {
    return (
      <div className="app-wrapper" style={{ justifyContent: "center", alignItems: "center" }}>
        <div style={{ textAlign: "center" }}>
          <div style={{ fontSize: "48px", marginBottom: "16px" }}>💼</div>
          <h2 style={{ fontSize: "20px", fontWeight: 700, color: "#064E3B" }}>HAMYON</h2>
          <p style={{ color: "#64748B", fontSize: "14px", marginTop: "6px" }}>Ma’lumotlar tekshirilmoqda...</p>
        </div>
      </div>
    );
  }

  if (error && !user) {
    return (
      <div className="app-wrapper" style={{ justifyContent: "center", alignItems: "center", textAlign: "center", padding: "24px" }}>
        <div style={{ fontSize: "52px", marginBottom: "16px" }}>🔒</div>
        <h2 style={{ fontSize: "20px", fontWeight: 800, marginBottom: "8px" }}>Telegram orqali kiring</h2>
        <p style={{ color: "#64748B", fontSize: "14px", marginBottom: "20px" }}>
          Ilovadan xavfsiz foydalanish uchun Telegram botimizdagi <b>«📱 HAMYON (Mini App)»</b> tugmasini bosing.
        </p>
        <a
          href="https://t.me/hamyon_hisobi_bot"
          style={{
            display: "inline-block",
            background: "#064E3B",
            color: "#FFF",
            padding: "14px 28px",
            borderRadius: "14px",
            textDecoration: "none",
            fontWeight: 700
          }}
        >
          Telegram Botni Ochish
        </a>
      </div>
    );
  }

  const balance = dashboard?.all_metrics?.balance || 0;
  const monthIncome = dashboard?.period_metrics?.total_income || 0;
  const monthExpense = dashboard?.period_metrics?.total_expense || 0;

  return (
    <div className="app-wrapper">
      {/* Top Header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "16px" }}>
        <div>
          <div style={{ fontSize: "13px", color: "var(--text-muted)", fontWeight: 500 }}>Assalomu alaykum</div>
          <div style={{ fontSize: "20px", fontWeight: 800, color: "var(--text-dark)" }}>
            {(user?.first_name || user?.username) ? `${user.first_name || user.username}! 👋` : "👋"}
          </div>
        </div>
        <div style={{ width: "40px", height: "40px", borderRadius: "50%", background: "#FFF", border: "1px solid var(--border)", display: "flex", alignItems: "center", justifyContent: "center", fontSize: "18px" }}>
          🔔
        </div>
      </div>

      {/* Main Balance Card */}
      <div className="balance-card">
        <div className="balance-title">Umumiy Sof Balans</div>
        <div className="balance-amount">{fmt(balance)}</div>
        <div className="stats-grid">
          <div className="stat-item">
            <span className="stat-label">📈 Oylik Kirim</span>
            <span className="stat-value income">+{fmt(monthIncome)}</span>
          </div>
          <div className="stat-item">
            <span className="stat-label">📉 Oylik Chiqim</span>
            <span className="stat-value expense">−{fmt(monthExpense)}</span>
          </div>
        </div>
      </div>

      {/* Quick Action Buttons */}
      <div className="action-grid">
        <button
          className="action-btn"
          onClick={() => {
            setAddType("expense");
            setAddModalOpen(true);
            hapticImpact("light");
          }}
        >
          <div className="action-icon expense">↘</div>
          <span>Chiqim</span>
        </button>
        <button
          className="action-btn"
          onClick={() => {
            setAddType("income");
            setAddModalOpen(true);
            hapticImpact("light");
          }}
        >
          <div className="action-icon income">↗</div>
          <span>Kirim</span>
        </button>
        <button
          className="action-btn"
          onClick={() => {
            setQuickModalOpen(true);
            hapticImpact("light");
          }}
        >
          <div className="action-icon quick">⚡</div>
          <span>Tezkor</span>
        </button>
      </div>

      {/* Transactions List */}
      <div className="section-header">
        <div className="section-title">Oxirgi amallar</div>
        <div style={{ fontSize: "13px", color: "var(--primary-light)", fontWeight: 700, cursor: "pointer" }} onClick={refreshData}>
          Yangilash 🔄
        </div>
      </div>

      {transactions.length === 0 ? (
        <div style={{ background: "#FFF", padding: "30px", borderRadius: "20px", textAlign: "center", color: "var(--text-muted)", border: "1px solid var(--border)" }}>
          <div style={{ fontSize: "36px", marginBottom: "8px" }}>🧾</div>
          Hozircha operatsiyalar mavjud emas. Yuqoridagi tugmalar orqali xarajat yoki kirim kiriting.
        </div>
      ) : (
        transactions.map((tx) => {
          const isIncome = (tx.income || 0) > 0;
          return (
            <div key={tx.id} className="tx-card">
              <div className="tx-left">
                <div className="tx-icon-wrap">{isIncome ? "💰" : "🛒"}</div>
                <div>
                  <div className="tx-desc">{tx.description || tx.category || "Operatsiya"}</div>
                  <div className="tx-sub">{tx.tx_date} · {tx.category}</div>
                </div>
              </div>
              <div className={`tx-amount ${isIncome ? "income" : "expense"}`}>
                {isIncome ? `+${fmt(tx.income)}` : `−${fmt(tx.expense)}`}
              </div>
            </div>
          );
        })
      )}

      {/* Quick Entry Modal */}
      {quickModalOpen && (
        <div className="modal-overlay" onClick={() => setQuickModalOpen(false)}>
          <div className="modal-content" onClick={(e) => e.stopPropagation()}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "16px" }}>
              <h3 style={{ fontSize: "18px", fontWeight: 800 }}>⚡ Tezkor kiritish</h3>
              <button onClick={() => setQuickModalOpen(false)} style={{ border: "none", background: "none", fontSize: "20px", cursor: "pointer" }}>✕</button>
            </div>
            <form onSubmit={handleQuickSubmit}>
              <p style={{ fontSize: "13px", color: "var(--text-muted)", marginBottom: "12px" }}>
                Matn yozing (masalan: <b>45000 tushlik</b>, <b>25k taksi</b> yoki <b>+3m oylik</b>):
              </p>
              <input
                type="text"
                className="input-field"
                placeholder="45000 tushlik..."
                value={quickText}
                onChange={(e) => setQuickText(e.target.value)}
                autoFocus
              />
              <button type="submit" className="btn-primary">Saqlash</button>
            </form>
          </div>
        </div>
      )}

      {/* Add Transaction Modal */}
      {addModalOpen && (
        <div className="modal-overlay" onClick={() => setAddModalOpen(false)}>
          <div className="modal-content" onClick={(e) => e.stopPropagation()}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "16px" }}>
              <h3 style={{ fontSize: "18px", fontWeight: 800 }}>
                {addType === "income" ? "↗ Yangi Kirim" : "↘ Yangi Chiqim"}
              </h3>
              <button onClick={() => setAddModalOpen(false)} style={{ border: "none", background: "none", fontSize: "20px", cursor: "pointer" }}>✕</button>
            </div>
            <form onSubmit={handleAddSubmit}>
              <label style={{ fontSize: "12px", fontWeight: 700, color: "var(--text-muted)", marginBottom: "4px", display: "block" }}>Summa (so‘m)</label>
              <input
                type="number"
                className="input-field"
                placeholder="Masalan: 50000"
                value={addAmount}
                onChange={(e) => setAddAmount(e.target.value)}
                autoFocus
              />

              <label style={{ fontSize: "12px", fontWeight: 700, color: "var(--text-muted)", marginBottom: "4px", display: "block" }}>Kategoriya</label>
              <select
                className="input-field"
                value={addCategory}
                onChange={(e) => setAddCategory(e.target.value)}
              >
                {CATEGORIES_LIST.map((c) => (
                  <option key={c} value={c}>{c}</option>
                ))}
              </select>

              <label style={{ fontSize: "12px", fontWeight: 700, color: "var(--text-muted)", marginBottom: "4px", display: "block" }}>Izoh (ixtiyoriy)</label>
              <input
                type="text"
                className="input-field"
                placeholder="Tushlik, xaridlar..."
                value={addDesc}
                onChange={(e) => setAddDesc(e.target.value)}
              />

              <button type="submit" className="btn-primary">Kiritish</button>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
