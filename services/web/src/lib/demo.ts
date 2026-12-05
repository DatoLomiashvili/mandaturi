// The demo has two parties on one page: the AI assistant (simulated) and the buyer's bank,
// where Mandaturi runs. They talk through a permission request: the assistant asks, the bank
// shows it to the buyer, the buyer signs or refuses.

export type RequestItem = {
  merchant: string;
  sku: string;
  title: string;
  category: string;
  unit_price: number;
  options: Record<string, string>;
};

export type PermissionRequest = {
  id: string;
  convId: string; // which chat conversation asked
  kind: "exact" | "broad"; // these items / let the assistant choose within limits
  task: string;
  items: RequestItem[];
  total: number;
  watching: boolean; // buy only when the price drops to `target`
  target: number;
  days: number;
  status: "pending" | "approved" | "denied";
  mandateId?: string;
};

// ---- the buyer's standing limits for the assistant, set on the bank side

export type Limits = { autoLimit: number; days: number; creditHuman: boolean }; // autoLimit in lari

const KEY = "mandaturi-limits";
export const DEFAULT_LIMITS: Limits = { autoLimit: 50, days: 1, creditHuman: true };

export function loadLimits(): Limits {
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) ?? "null");
    if (raw && typeof raw === "object") return { ...DEFAULT_LIMITS, ...raw };
  } catch {
    /* fall back to defaults */
  }
  return DEFAULT_LIMITS;
}

export function saveLimits(l: Limits) {
  try {
    localStorage.setItem(KEY, JSON.stringify(l));
  } catch {
    /* best effort */
  }
}
