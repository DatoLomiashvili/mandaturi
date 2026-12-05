import { useState } from "react";
import { ChatCircleText, CheckCircle, Globe, MagnifyingGlass, ShieldCheck, WarningCircle } from "@phosphor-icons/react";
import type { ActivityEntry } from "../lib/api";
import { MERCHANTS, clock, foreignAmount, foreignRate, gel } from "../lib/text";
import { Thumb } from "./ui";

// What an assistant looked at before it asked. Two kinds of lines, kept visibly apart:
// pages Mandaturi read itself (checked: price and stock are the shop's own), and the
// assistant's own words about its web searches and choices (the bank cannot check those).

type Lookup = Extract<ActivityEntry, { kind: "lookup" }>;
type Failed = Extract<ActivityEntry, { kind: "lookup_failed" }>;

const shopName = (merchant: string | null, host?: string) => (merchant && MERCHANTS[merchant]) || host || merchant || "მაღაზია";

const FAILED: Record<string, string> = {
  product_unreadable: "გვერდი ვერ წავიკითხე",
  shop_not_supported: "ამ მაღაზიას მანდატური ჯერ ვერ კითხულობს",
  product_quarantined: "ფაირვოლმა დაბლოკა: გვერდზე AI-სთვის განკუთვნილი ტექსტი იყო",
};

/** Products looked up, one line each (the latest reading of a page wins), the chosen ones first. */
export function compared(entries: ActivityEntry[], chosen: Set<string> = new Set()) {
  const byPage = new Map<string, Lookup>();
  for (const e of entries) if (e.kind === "lookup") byPage.set(e.link ?? `${e.merchant}/${e.sku}`, e);
  const rank = (e: Lookup) => (chosen.has(`${e.merchant}/${e.sku}`) ? 0 : e.stock > 0 ? 1 : 2);
  const products = [...byPage.values()].sort((a, b) => rank(a) - rank(b) || a.unit_price - b.unit_price);
  const failed = entries.filter((e): e is Failed => e.kind === "lookup_failed");
  const shops = new Set([...products.map((p) => p.merchant), ...failed.map((f) => f.merchant ?? f.host)]);
  const searches = entries.filter((e) => e.kind === "web_search").length;
  return { products, failed, shops, searches };
}

export function trailSummary(entries: ActivityEntry[]) {
  const { products, shops, searches } = compared(entries);
  const parts = [];
  if (products.length) parts.push(`${products.length} პროდუქტი ${shops.size} მაღაზიაში`);
  if (searches) parts.push(`${searches} ძებნა ინტერნეტში`);
  return parts.join(" · ") || "ჯერ არაფერი";
}

function ProductRow({ p, chosen }: { p: Lookup; chosen: boolean }) {
  const inStock = p.stock > 0;
  return (
    <li className={`flex items-center gap-3 rounded-xl p-2 ${chosen ? "bg-allow-tint ring-1 ring-allow/30" : ""}`}>
      <Thumb category={p.category} size={36} onTint={chosen} />
      <span className="min-w-0 flex-1">
        <span className={`block text-[14px] leading-snug ${chosen ? "font-semibold" : ""}`}>{p.title}</span>
        <span className="block text-xs text-muted">
          {shopName(p.merchant)}
          {p.link && <> · <a href={p.link} target="_blank" rel="noreferrer noopener" className="underline">გვერდი ↗</a></>}
        </span>
      </span>
      <span className="shrink-0 text-right">
        <span className={`block text-[14px] num ${inStock ? "font-bold" : "text-muted line-through decoration-1"}`}>{gel(p.unit_price)}</span>
        {p.foreign && <span className="block text-[11px] text-muted num" title={foreignRate(p.foreign)}>{foreignAmount(p.foreign)}</span>}
        {chosen ? (
          <span className="flex items-center justify-end gap-0.5 text-[11px] font-semibold text-allow-text"><CheckCircle size={12} weight="fill" />აირჩია</span>
        ) : (
          <span className={`block text-[11px] ${inStock ? "text-allow-text" : "text-block-text"}`}>{inStock ? "მარაგშია" : "მარაგში არ არის"}</span>
        )}
      </span>
    </li>
  );
}

function WordsRow({ e }: { e: ActivityEntry }) {
  if (e.kind === "web_search") {
    return (
      <li className="flex gap-2.5">
        <MagnifyingGlass size={16} className="mt-0.5 shrink-0 text-muted" aria-hidden />
        <span className="min-w-0 text-[13px] leading-snug">
          <span className="font-semibold">„{e.query}“</span>
          {e.shops.length > 0 && <span className="text-muted"> · {e.shops.join(", ")}</span>}
          {e.note && <span className="block text-muted">{e.note}</span>}
        </span>
        <time className="ml-auto shrink-0 text-[11px] text-faint num">{clock(e.at)}</time>
      </li>
    );
  }
  if (e.kind === "note") {
    return (
      <li className="flex gap-2.5">
        <ChatCircleText size={16} className="mt-0.5 shrink-0 text-muted" aria-hidden />
        <span className="min-w-0 text-[13px] leading-snug whitespace-pre-line">{e.text}</span>
        <time className="ml-auto shrink-0 text-[11px] text-faint num">{clock(e.at)}</time>
      </li>
    );
  }
  return null;
}

function FailedRow({ f }: { f: Failed }) {
  return (
    <li className="flex gap-2.5 text-[13px] leading-snug text-muted">
      <WarningCircle size={16} className="mt-0.5 shrink-0" aria-hidden />
      <span className="min-w-0">
        {shopName(f.merchant, f.host)}: {FAILED[f.error] ?? "ვერ შევამოწმე"}
      </span>
    </li>
  );
}

/**
 * The whole trail, grouped: what was compared (checked by Mandaturi), pages it could not read,
 * and what the assistant said about its own searches. `chosen` marks the items it asks for.
 */
export function Trail({ entries, chosen, who, open = false }: { entries: ActivityEntry[]; chosen?: Set<string>; who: string; open?: boolean }) {
  const [all, setAll] = useState(false);
  const { products, failed } = compared(entries, chosen);
  const words = entries.filter((e) => e.kind === "web_search" || e.kind === "note");
  const shown = all ? products : products.slice(0, 6);

  if (entries.length === 0) return null;
  return (
    <details className="group rounded-2xl bg-paper p-4" open={open}>
      <summary className="flex cursor-pointer list-none items-start justify-between gap-3">
        <span>
          <span className="block font-semibold">რა შეადარა</span>
          <span className="block text-xs text-muted">{trailSummary(entries)}</span>
        </span>
        <span className="shrink-0 pt-0.5 text-xs text-faint group-open:hidden">ნახვა</span>
      </summary>

      {products.length > 0 && (
        <div className="mt-3">
          <p className="flex items-center gap-1.5 text-xs font-semibold text-allow-text">
            <ShieldCheck size={14} weight="fill" aria-hidden /> ფასი და მარაგი მანდატურმა მაღაზიის გვერდიდან თავად წაიკითხა
          </p>
          <ul className="mt-2 space-y-1">
            {shown.map((p) => <ProductRow key={p.id} p={p} chosen={!!chosen?.has(`${p.merchant}/${p.sku}`)} />)}
          </ul>
          {products.length > shown.length && (
            <button onClick={() => setAll(true)} className="mt-1 px-2 text-[13px] font-semibold text-ink underline">
              კიდევ {products.length - shown.length}
            </button>
          )}
        </div>
      )}

      {failed.length > 0 && <ul className="mt-3 space-y-1.5">{failed.map((f) => <FailedRow key={f.id} f={f} />)}</ul>}

      {words.length > 0 && (
        <div className="mt-4 border-t border-line pt-3">
          <p className="flex items-center gap-1.5 text-xs font-semibold text-muted">
            <Globe size={14} aria-hidden /> {who}-ის სიტყვებით: ბანკი ამას ვერ ამოწმებს
          </p>
          <ul className="mt-2 space-y-2">{words.map((e) => <WordsRow key={e.id} e={e} />)}</ul>
        </div>
      )}
    </details>
  );
}

/** The live feed while the assistant is still looking: newest first, both kinds of lines. */
export function LiveFeed({ entries, who, limit = 6 }: { entries: ActivityEntry[]; who: string; limit?: number }) {
  const [all, setAll] = useState(false);
  const newest = [...entries].reverse();
  const shown = all ? newest : newest.slice(0, limit);
  return (
    <>
      <ul className="space-y-2">
        {shown.map((e) => {
          if (e.kind === "lookup") {
            return (
              <li key={e.id} className="flex items-center gap-2.5">
                <ShieldCheck size={16} weight="fill" className="shrink-0 text-allow" aria-label="მანდატურმა შეამოწმა" />
                <span className="min-w-0 flex-1 text-[13px] leading-snug">
                  <span className="block truncate">{e.title}</span>
                  <span className="block text-xs text-muted">{shopName(e.merchant)} · {e.stock > 0 ? "მარაგშია" : "მარაგში არ არის"}</span>
                </span>
                <span className="shrink-0 text-right">
                  <span className={`block text-[13px] num ${e.stock > 0 ? "font-bold" : "text-muted line-through"}`}>{gel(e.unit_price)}</span>
                  {e.foreign && <span className="block text-[11px] text-muted num" title={foreignRate(e.foreign)}>{foreignAmount(e.foreign)}</span>}
                </span>
              </li>
            );
          }
          if (e.kind === "lookup_failed") return <FailedRow key={e.id} f={e} />;
          return <WordsRow key={e.id} e={e} />;
        })}
      </ul>
      {newest.length > shown.length && (
        <button onClick={() => setAll(true)} className="mt-2 text-[13px] font-semibold text-ink underline">ყველა · {newest.length}</button>
      )}
      <p className="mt-3 text-[11px] leading-relaxed text-faint">
        <ShieldCheck size={11} weight="fill" className="inline text-allow" aria-hidden /> მანდატურმა თავად შეამოწმა. დანარჩენი {who}-ის სიტყვებია.
      </p>
    </>
  );
}
