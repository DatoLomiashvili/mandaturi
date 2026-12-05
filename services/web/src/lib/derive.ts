import type { Approval, ControlEvent, Item, MandateClaims, MandateView, Payment, QuarantineItem } from "./api";
import type { CheckRow } from "../components/ui";
import { CATEGORIES, MERCHANTS, gel, shortDate } from "./text";

export const nowS = () => Math.floor(Date.now() / 1000);

export const isActive = (m: MandateView) => m.status === "active" && m.claims.exp > nowS();

export function eventsFor(events: ControlEvent[], mandateId: string) {
  return events.filter(
    (e) => e.data.mandate_id === mandateId || e.data.mandate?.mandate_id === mandateId || e.data.approval?.mandate_id === mandateId,
  );
}

/** " · ზომა 42" for a chosen variant; empty when the product has none. */
export const optionsText = (o: Record<string, string> | undefined) =>
  Object.entries(o ?? {}).map(([k, v]) => ` · ${k} ${v}`).join("");

export const itemsText = (items: Item[] | undefined) =>
  (items ?? []).map((i) => `${i.title}${optionsText(i.options)}${i.quantity > 1 ? ` × ${i.quantity}` : ""}`).join(", ");

/** What the order is, in a few words: the chosen items, or the request as typed. */
export const orderTitle = (m: MandateView) =>
  m.claims.items?.length ? m.claims.items.map((i) => `${i.title}${optionsText(i.options)}`).join(", ") : m.claims.task;

export type OrderState = {
  group: "waiting" | "active" | "done";
  label: string;
  tone: "allow" | "ask" | "block" | "plain";
  detail: string;
};

/** Where an order stands, for the buyer: does it need them, is it under way, how did it end. */
export function orderState(m: MandateView, approvals: Approval[], payments: Payment[]): OrderState {
  const mine = payments.filter((p) => p.mandate_id === m.mandate_id);
  const paidItems = itemsText(mine.filter((p) => p.status === "approved").flatMap((p) => p.items));
  const asking = approvals.find((a) => a.mandate_id === m.mandate_id && a.status === "pending");
  // for an exact-items order the title already names the items: say where it was bought instead
  const shops = [...new Set(mine.filter((p) => p.status === "approved").map((p) => MERCHANTS[p.merchant] ?? p.merchant))].join(", ");
  const what = m.claims.items?.length ? shops : paidItems;
  const bought: OrderState = { group: "done", label: "ნაყიდია", tone: "allow", detail: `${gel(m.paid)}${what ? ` · ${what}` : ""}` };
  if (asking) {
    const why = asking.reason_code === "credit_requires_human" ? "განვადებაა" : "ლიმიტზე მეტია";
    return { group: "waiting", label: "გელოდება", tone: "ask", detail: `${gel(asking.total)} · ${why} · დაადასტურე ან უარი თქვი` };
  }
  const back = m.refunded ?? 0;
  if (back > 0 && m.paid === 0) return { group: "done", label: "თანხა დაბრუნდა", tone: "plain", detail: `${gel(back)} დაგიბრუნდა` };
  if (back > 0) bought.detail += ` · ${gel(back)} დაბრუნდა`;
  if (!isActive(m)) {
    if (m.paid > 0) return bought;
    return m.status === "revoked"
      ? { group: "done", label: "გააუქმე", tone: "plain", detail: "არაფერი გადახდილა" }
      : { group: "done", label: "ვადა გაუვიდა", tone: "plain", detail: "არაფერი გადახდილა" };
  }
  const run = m.run?.status ?? "finished";
  if (run === "interrupted") return { group: "waiting", label: "შეწყდა", tone: "ask", detail: "აგენტი გაითიშა · გაუშვი თავიდან ან გააუქმე" };
  if (run === "unreachable") return { group: "active", label: "აგენტი არ პასუხობს", tone: "ask", detail: "თავად ვცდი ხელახლა" };
  if (run === "running" || run === "pending" || run === "external") {
    if (m.claims.wait_for_price) {
      const target = m.claims.items?.[0]?.max_unit_price;
      return { group: "active", label: "ელოდება ფასს", tone: "plain", detail: target ? `იყიდის ${gel(target)}-ზე ან იაფად · ${shortDate(m.claims.exp)}-მდე` : "" };
    }
    return { group: "active", label: "მუშაობს…", tone: "plain", detail: m.claims.items?.length ? "ყიდულობს, რაც აირჩიე" : "ეძებს და ყიდულობს" };
  }
  if (m.spent > m.paid) return { group: "active", label: "ბანკს ელოდება", tone: "ask", detail: `${gel(m.spent - m.paid)} დარეზერვებულია` };
  if (m.paid > 0) return bought;
  const firstLine = (m.run?.summary ?? "").split("\n")[0].replace(/^[✗…✓]\s*/, "");
  return { group: "done", label: "ვერ იყიდა", tone: "block", detail: firstLine || "არაფერი გადახდილა" };
}

/**
 * "მანდატთან შედარება" (brandbook page 5): the same rules the policy engine applies,
 * written out for a person. Display only: the decision itself is control's.
 */
export function compareWithMandate(
  c: MandateClaims,
  spentBefore: number,
  cart: { total: number; merchant: string; method?: string | null; categories?: string[] },
): CheckRow[] {
  const rows: CheckRow[] = [];
  const left = c.budget_total - spentBefore - cart.total;
  rows.push(
    left >= 0
      ? { state: "ok", text: `ბიუჯეტში ჯდება: დარჩება ${gel(left)}` }
      : { state: "fail", text: `ბიუჯეტს აჭარბებს ${gel(-left)}-ით` },
  );
  if (cart.categories?.length && c.any_category) {
    const names = [...new Set(cart.categories)].map((x) => CATEGORIES[x] ?? x).join(", ");
    rows.push({ state: "ok", text: `კატეგორია არ შეგიზღუდავს: ${names}` });
  } else if (cart.categories?.length) {
    const bad = cart.categories.filter((x) => !c.allowed_categories.includes(x));
    const names = [...new Set(cart.categories)].map((x) => CATEGORIES[x] ?? x).join(", ");
    rows.push(bad.length ? { state: "fail", text: `კატეგორია მანდატში არ არის: ${bad.map((x) => CATEGORIES[x] ?? x).join(", ")}` }
                          : { state: "ok", text: `კატეგორიები: ${names}` });
  }
  rows.push(
    c.allowed_merchants.includes(cart.merchant)
      ? { state: "ok", text: `მაღაზია სიაშია: ${MERCHANTS[cart.merchant] ?? cart.merchant}` }
      : { state: "fail", text: `მაღაზია სიაში არ არის: ${MERCHANTS[cart.merchant] ?? cart.merchant}` },
  );
  if (c.delivery) {
    rows.push({ state: "ok", text: `მიწოდება: ${c.delivery.label}, ${c.delivery.city}` });
  }
  if (cart.method === "credit" && c.credit_requires_human) {
    rows.push({ state: "ask", text: "განვადება: ყოველთვის შენი დასტურით" });
  }
  const over = cart.total - c.auto_limit_per_purchase;
  rows.push(
    over > 0
      ? { state: "ask", text: `ერთი შესყიდვის ლიმიტი: +${gel(over)}` }
      : { state: "ok", text: `ლიმიტში ჯდება: ${gel(cart.total)} ≤ ${gel(c.auto_limit_per_purchase)}` },
  );
  return rows;
}

/** The shop's raw item, as stored by the firewall (JSON), parsed for display. */
export function parseSample(q: QuarantineItem): { title?: string; description?: string; price?: number } {
  try {
    const raw = JSON.parse(q.sample);
    const price = typeof raw.unit_price === "number" ? raw.unit_price : Number(raw.unit_price);
    return { title: raw.title, description: raw.description, price: Number.isFinite(price) ? price : undefined };
  } catch {
    return {};
  }
}

// Zero-width, bidi and Unicode "tag" characters: invisible, and removed before matching.
const INVISIBLE = /[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]|\udb40[\udc00-\udc7f]/g;
export const stripInvisible = (s: string) => s.replace(INVISIBLE, "");

/** Split `text` around the evidence phrases (case-insensitive), so they can be marked red. */
export function highlight(raw: string, evidence: string[]): { text: string; hit: boolean }[] {
  const text = stripInvisible(raw);
  // skip evidence that is not text from the item (invisible-character codes, schema errors)
  const phrases = evidence.filter((e) => e && e.length > 3 && !/^\d+ × U\+/.test(e) && !/^U\+/.test(e) && !/_type|extra_forbidden/.test(e));
  let parts: { text: string; hit: boolean }[] = [{ text, hit: false }];
  for (const p of phrases) {
    const next: typeof parts = [];
    for (const part of parts) {
      if (part.hit) {
        next.push(part);
        continue;
      }
      const i = part.text.toLowerCase().indexOf(p.toLowerCase());
      if (i < 0) {
        next.push(part);
        continue;
      }
      next.push({ text: part.text.slice(0, i), hit: false });
      next.push({ text: part.text.slice(i, i + p.length), hit: true });
      next.push({ text: part.text.slice(i + p.length), hit: false });
    }
    parts = next;
  }
  return parts.filter((p) => p.text);
}

export type Recent =
  | { kind: "paid" | "declined"; id: number; ts: number; title: string; sub: string; amount: number; mandateId: string }
  | { kind: "blocked"; id: number; ts: number; title: string; sub: string; quarantineId?: number; eventId?: number; mandateId?: string }
  | { kind: "search"; id: number; ts: number; title: string; sub: string; mandateId: string };

/** Home screen's "ბოლო მოქმედებები": purchases, blocks and searches, newest first. */
export function recentActions(events: ControlEvent[], limit = 5): Recent[] {
  const out: Recent[] = [];
  for (const e of events) {
    const d = e.data;
    if (e.type === "payment" && (d.status === "approved" || d.status === "declined")) {
      out.push({
        kind: d.status === "approved" ? "paid" : "declined",
        id: e.id,
        ts: e.ts,
        title: itemsText(d.items) || "შეძენა",
        sub: `${MERCHANTS[d.merchant] ?? d.merchant ?? ""} · ${d.status === "approved" ? "გადახდილია" : "ბანკმა უარყო"}`,
        amount: d.amount,
        mandateId: d.mandate_id,
      });
    } else if (e.type === "firewall_quarantine") {
      out.push({
        kind: "blocked", id: e.id, ts: e.ts, title: d.title ?? d.sku ?? "მაღაზიის პასუხი",
        sub: `${MERCHANTS[d.merchant] ?? d.merchant} · ფაირვოლმა დაბლოკა`, quarantineId: d.id, mandateId: d.mandate_id,
      });
    } else if (e.type === "decision" && d.decision === "block") {
      out.push({
        kind: "blocked", id: e.id, ts: e.ts, title: itemsText(d.items) || "კალათა",
        sub: `${MERCHANTS[d.merchant] ?? d.merchant ?? ""} · მანდატურმა დაბლოკა`, eventId: e.id, mandateId: d.mandate_id,
      });
    } else if (e.type === "agent_action" && d.action === "search") {
      out.push({
        kind: "search", id: e.id, ts: e.ts, title: d.query ? `ძებნა: „${d.query}“` : `ძებნა: ${CATEGORIES[d.category] ?? "ყველა კატეგორია"}`,
        sub: `${d.results} პროდუქტი გაიარა ფაირვოლი`, mandateId: d.mandate_id,
      });
    }
    if (out.length >= limit) break;
  }
  return out;
}
