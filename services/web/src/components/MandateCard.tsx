import { useState } from "react";
import { CreditCard, Prohibit, Storefront, Tag } from "@phosphor-icons/react";
import { api, type MandateView } from "../lib/api";
import { nowSeconds } from "../lib/crypto";
import type { Signer } from "../lib/hooks";
import { CATEGORIES, MERCHANTS, METHODS, gel } from "../lib/text";
import { Seal } from "./Seal";

function Meter({ paid, spent, budget }: { paid: number; spent: number; budget: number }) {
  const pct = (v: number) => `${Math.min(100, (v / budget) * 100)}%`;
  const inFlight = Math.max(0, spent - paid);
  return (
    <div>
      <div className="flex h-2.5 overflow-hidden rounded-full bg-stone" aria-hidden>
        <div className="bg-allow" style={{ width: pct(paid) }} />
        <div className="bg-ask" style={{ width: pct(inFlight) }} />
      </div>
      <dl className="mt-2 grid grid-cols-3 gap-2 text-sm num">
        <div>
          <dt className="text-ink-faint">გადახდილი</dt>
          <dd className="font-medium text-allow">{gel(paid)}</dd>
        </div>
        <div>
          <dt className="text-ink-faint">მოწმდება</dt>
          <dd className="font-medium text-ask">{gel(inFlight)}</dd>
        </div>
        <div>
          <dt className="text-ink-faint">დარჩა</dt>
          <dd className="font-medium">{gel(Math.max(0, budget - spent))}</dd>
        </div>
      </dl>
    </div>
  );
}

export function MandateCard({ m, signer, fresh, kid }: { m: MandateView; signer: Signer | null; fresh: boolean; kid: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const c = m.claims;
  const revoked = m.status === "revoked";
  const expired = nowSeconds() >= c.exp;

  async function revoke() {
    if (!signer) return;
    setBusy(true);
    setError(null);
    try {
      const token = await signer.sign({ mandate_id: m.mandate_id, iat: nowSeconds() }, "mandaturi-revoke+jwt");
      await api.post(`/mandates/${m.mandate_id}/revoke`, { token });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <article className={`rounded-lg border bg-paper p-5 ${revoked ? "border-block/40" : "border-line"}`}>
      <div className="flex items-start gap-4">
        <div className="min-w-0 flex-1">
          <h3 className="font-serif text-lg leading-snug font-medium">{c.task}</h3>
          <p className="mt-1 text-sm text-ink-soft num">
            ბიუჯეტი {gel(c.budget_total)}, დასტურის გარეშე {gel(c.auto_limit_per_purchase)}-მდე
          </p>
        </div>
        <Seal kid={kid} size={104} revoked={revoked} animate={fresh} />
      </div>

      <div className="mt-4">
        <Meter paid={m.paid} spent={m.spent} budget={c.budget_total} />
      </div>

      <ul className="mt-4 flex flex-wrap gap-1.5 text-xs" aria-label="მანდატის საზღვრები">
        {c.allowed_merchants.map((x) => (
          <li key={x} className="flex items-center gap-1 rounded bg-seal-tint px-2 py-0.5 text-seal">
            <Storefront size={13} weight="bold" aria-hidden /> {MERCHANTS[x] ?? x}
          </li>
        ))}
        {c.allowed_categories.map((x) => (
          <li key={x} className="flex items-center gap-1 rounded bg-stone px-2 py-0.5 text-ink-soft">
            <Tag size={13} aria-hidden /> {CATEGORIES[x] ?? x}
          </li>
        ))}
        {c.allowed_payment_methods.map((x) => (
          <li key={x} className="flex items-center gap-1 rounded bg-stone px-2 py-0.5 text-ink-soft">
            <CreditCard size={13} aria-hidden /> {METHODS[x] ?? x}
            {x === "credit" && c.credit_requires_human ? ", დასტურით" : ""}
          </li>
        ))}
      </ul>

      <div className="mt-4 flex items-center justify-between text-sm">
        <span className={revoked ? "text-block" : expired ? "text-ink-faint" : "text-allow"}>
          {revoked ? "გაუქმებულია" : expired ? "ვადა გასულია" : `მოქმედებს ${new Date(c.exp * 1000).toLocaleString("ka-GE", { dateStyle: "short", timeStyle: "short" })}-მდე`}
        </span>
        {!revoked && !expired && (
          <button
            onClick={revoke}
            disabled={busy || !signer}
            className="flex items-center gap-1.5 rounded-md border border-block/40 px-3 py-1.5 text-block hover:bg-block-tint disabled:opacity-50"
          >
            <Prohibit size={16} weight="bold" />
            {busy ? "ვაუქმებ…" : "გაუქმება"}
          </button>
        )}
      </div>
      {error && <p className="mt-2 text-sm text-block">{error}</p>}
    </article>
  );
}
