// The shopping assistant (the buyer's own Claude over MCP) and the buyer's bank, where Mandaturi
// runs, talk through a permission request: the assistant asks, the bank shows it to the buyer,
// the buyer signs or refuses.

import type { ActivityEntry, ForeignPrice } from "./api";

export type RequestItem = {
  merchant: string;
  sku: string;
  title: string;
  category: string;
  unit_price: number;
  quantity: number;
  options: Record<string, string>;
  link?: string | null; // a real shop's product page
  foreign?: ForeignPrice | null; // a shop abroad: its own price and the official rate
};

/** An assistant's permission request, kept by control. Titles and prices were looked up by control. */
export type PermissionRequest = {
  request_id: string;
  agent_kid: string;
  agent_name: string | null;
  builtin: boolean; // the built-in scripted agent; otherwise e.g. the user's own Claude over MCP
  kind: "exact" | "broad"; // these items / choose within limits
  task: string;
  status: "pending" | "approved" | "denied";
  mandate_id: string | null;
  created_at: number;
  items: RequestItem[];
  total: number;
  watching: boolean;
  target: number;
  days: number;
  budget?: number | null;
  auto_limit?: number | null;
  categories?: string[];
  merchants?: string[];
  /** What the assistant looked at before it asked (the pages control read, its searches and notes). */
  trail?: ActivityEntry[];
};

export const assistantName = (r: Pick<PermissionRequest, "builtin" | "agent_name">) =>
  r.builtin ? "ჩაშენებული აგენტი" : r.agent_name === "claude-mcp" ? "შენი Claude" : r.agent_name ?? "ასისტენტი";

/**
 * Who wrote a task's text. An assistant's permission request carries the assistant's own summary,
 * not the buyer's words; a mandate the buyer opened by hand (no request) is the buyer's.
 */
export const taskBy = (r?: Pick<PermissionRequest, "builtin" | "agent_name"> | null) =>
  r && !r.builtin ? `${assistantName(r)} წერს` : "შენ დაწერე";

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
