// Telegram WebApp SDK bilan xavfsiz ishlash yordamchisi

declare global {
  interface Window {
    Telegram?: {
      WebApp: any;
    };
  }
}

export function isTelegramWebAppAvailable(): boolean {
  return typeof window !== "undefined" && !!window.Telegram?.WebApp;
}

export function getTelegramWebApp() {
  if (typeof window !== "undefined") {
    return window.Telegram?.WebApp;
  }
  return null;
}

export function getTelegramInitData(): string {
  const tg = getTelegramWebApp();
  return tg?.initData || "";
}

export function initTelegramApp() {
  const tg = getTelegramWebApp();
  if (tg) {
    tg.ready();
    tg.expand();
    if (tg.enableClosingConfirmation) {
      tg.enableClosingConfirmation();
    }
  }
}

export function hapticImpact(style: "light" | "medium" | "heavy" = "light") {
  const tg = getTelegramWebApp();
  if (tg?.HapticFeedback) {
    tg.HapticFeedback.impactOccurred(style);
  }
}
