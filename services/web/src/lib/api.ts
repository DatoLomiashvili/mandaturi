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
  // a JSON body even when empty: control's CSRF guard wants every state change as JSON
  del: <T,>(path: string) => call<T>("DELETE", path, {}),
};

// ---- shapes returned by control

/**
 * One thing an assistant did while looking, kept by control. "lookup" and "lookup_failed" are pages
 * control read itself (checked); "web_search" and "note" are the assistant's own account (not checked).
 */
export type ActivityEntry = { id: number; agent_kid: string; at: number } & (
  | { kind: "lookup"; merchant: string; sku: string; title: string; category: string; unit_price: number; stock: number; link: string | null; foreign?: ForeignPrice | null }
  // a page Mandaturi could not read, or (with quarantine_id) a test-shop product the firewall kept from the assistant
  | { kind: "lookup_failed"; merchant: string | null; host: string; url: string; error: string; title?: string; quarantine_id?: number }
  | { kind: "web_search"; query: string; shops: string[]; note: string }
  | { kind: "note"; text: string }
);

/** A shop abroad: its own price, and the National Bank of Georgia's rate unit_price (lari) was converted at. */
export type ForeignPrice = { amount: string; currency: string; rate: string; date: string; source: "nbg" };

/** A real shop Mandaturi can read (services/realshops keeps the list). */
export type RealShop = { host: string; name: string; kind: string; country: string };

/** An assistant's open activity: what it has looked at since its last permission request. */
export type AgentTrail = { agent_kid: string; agent_name: string | null; entries: ActivityEntry[]; updated_at: number };

export type MandateClaims = {
  mandate_id: string;
  user_id: string;
  task: string;
  currency: string;
  budget_total: number;
  auto_limit_per_purchase: number;
  allowed_categories: string[];
  any_category?: boolean;
  allowed_merchants: string[];
  allowed_payment_methods: string[];
  credit_requires_human: boolean;
  /** The exact things the buyer chose from the shortlist; empty for a broad mandate. */
  items?: MandateItem[];
  wait_for_price?: boolean;
  /** Where the shop sends it: a signed copy of the address the buyer picked. */
  delivery?: Delivery | null;
  nbf: number;
  exp: number;
};

/** A delivery address, as signed into a mandate (control's models.Delivery). */
export type Delivery = {
  label: string;
  recipient: string;
  phone: string;
  /** ISO 3166-1 alpha-2, e.g. GE, US, CN */
  country: string;
  region: string;
  city: string;
  line1: string;
  line2: string;
  postal_code: string;
  note: string;
};

/** One address in the buyer's book, kept by the bank. */
export type Address = Delivery & { address_id: string; default: boolean };

export type MandateItem = { merchant: string; sku: string; title: string; options?: Record<string, string>; quantity?: number; max_unit_price: number };

export type MandateView = {
  mandate_id: string;
  user_id: string;
  status: "active" | "revoked";
  claims: MandateClaims;
  spent: number;
  paid: number;
  refunded?: number;
  created_at: number;
  revoked_at: number | null;
  /** The agent's work on this mandate, as control tracks it. */
  run?: { status: "pending" | "running" | "finished" | "unreachable" | "interrupted" | "external"; summary: string | null; updated_at: number | null };
};

/** The form's proposal from control: categories and shops for a request. Grants nothing. */
export type Suggestion = {
  categories: string[];
  merchants: string[];
  products: { title: string; merchant: string; category: string; unit_price: number }[];
  found: number;
};

export type CheckoutLine = { sku: string; title: string; category: string; quantity: number; unit_price: number; options?: Record<string, string> };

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

export type QuarantineItem = {
  id: number;
  merchant: string;
  sku: string | null;
  rules: string[];
  evidence: string[];
  sample: string;
  created_at: number;
  mandate_id: string | null;
};

export type Item = { title: string; quantity: number; unit_price: number; options?: Record<string, string> };

/** One product on the shortlist the buyer chooses from, before anything is signed. */
export type Candidate = {
  merchant: string; sku: string; title: string; description: string; category: string; unit_price: number;
  variants: { name: string; values: string[] }[]; fits: boolean; note: string;
};

/** control's answer to "what is there for this request?": shops checked, candidates, open questions. */
export type ShoppingOptions = {
  task: string;
  parts: { part: string; ambiguous: boolean; candidates: Candidate[]; recommended: { merchant: string; sku: string } | null }[];
  questions: { id: string; label: string; choices: string[] }[];
  price_choices: number[];
  shops: { merchant: string; seen: number; matched: number; ok: boolean }[];
  blocked: { merchant: string; sku: string | null; title: string | null; rules: string[] }[];
};

export type Payment = {
  order_id: string;
  cart_hash: string;
  mandate_id: string;
  merchant: string;
  amount: number;
  currency: string;
  payment_method: string;
  provider: string;
  status: "charging" | "approved" | "declined" | "unknown";
  /** tetri the bank confirmed it returned on this payment, and every refund asked for */
  refunded: number;
  refunds: { refund_id: string; amount: number; status: "requested" | "refunded" | "refused" | "unknown"; created_at: number }[];
  provider_ref: string | null;
  detail: string | null;
  created_at: number;
  updated_at: number;
  items: Item[];
};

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
