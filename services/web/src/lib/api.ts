export const CONTROL: string = import.meta.env.VITE_CONTROL_URL ?? "http://localhost:47800";

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message);
  }
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${CONTROL}${path}`, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const code = typeof data?.error === "string" ? data.error : `http_${res.status}`;
    const message = typeof data?.message === "string" ? data.message : code;
    throw new ApiError(res.status, code, message);
  }
  return data as T;
}

export const api = {
  get: <T,>(path: string) => call<T>("GET", path),
  post: <T,>(path: string, body: unknown = {}) => call<T>("POST", path, body),
  put: <T,>(path: string, body: unknown) => call<T>("PUT", path, body),
};

// ---- shapes returned by control

export type MandateClaims = {
  mandate_id: string;
  user_id: string;
  task: string;
  currency: string;
  budget_total: number;
  auto_limit_per_purchase: number;
  allowed_categories: string[];
  allowed_merchants: string[];
  allowed_payment_methods: string[];
  credit_requires_human: boolean;
  nbf: number;
  exp: number;
};

export type MandateView = {
  mandate_id: string;
  user_id: string;
  status: "active" | "revoked";
  claims: MandateClaims;
  spent: number;
  paid: number;
  created_at: number;
  revoked_at: number | null;
};

export type CheckoutLine = { sku: string; title: string; category: string; quantity: number; unit_price: number };

export type Approval = {
  approval_id: string;
  cart_hash: string;
  mandate_id: string;
  status: "pending" | "approved" | "denied" | "expired" | "failed";
  created_at: number;
  expires_at: number;
  merchant: string;
  total: number;
  payment_method: string;
  reason_code: string;
  reason_text: string;
  failure_code: string | null;
  checkout: { lines: CheckoutLine[]; total: number; checkout_id: string };
};

export type QuarantineItem = { id: number; merchant: string; sku: string | null; rules: string[]; sample: string; created_at: number };

export type AuditEntry = {
  seq: number;
  ts: string;
  actor: string;
  action: string;
  decision: string | null;
  reason_code: string | null;
  reason_text: string | null;
  mandate_id: string | null;
  ref: string | null;
  hash: string;
};

export type AuditCheck = { ok: boolean; entries_checked: number; first_bad_seq: number | null; problem: string | null; head: string };

export type Wallet = { provider: "mock" | "flitt"; mock_token: string; flitt_enabled: boolean; flitt_card: string | null; flitt_ready: boolean };

export type Agent = { kid: string; name: string; jwk: { kty: "EC"; crv: "P-256"; x: string; y: string } };

export type ControlEvent = { id: number; type: string; ts: number; data: Record<string, any> };
