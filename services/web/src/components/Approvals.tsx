import { useState } from "react";
import { Check, X } from "@phosphor-icons/react";
import { api, type Approval } from "../lib/api";
import { nowSeconds } from "../lib/crypto";
import { useNow, type Signer } from "../lib/hooks";
import { MERCHANTS, METHODS, gel } from "../lib/text";

function Countdown({ until }: { until: number }) {
  const now = useNow();
  const left = Math.max(0, until - now);
  const mm = String(Math.floor(left / 60)).padStart(2, "0");
  const ss = String(left % 60).padStart(2, "0");
  return <span className={`num ${left < 60 ? "text-block" : "text-ink-soft"}`}>{mm}:{ss}</span>;
}

function ApprovalCard({ a, signer }: { a: Approval; signer: Signer | null }) {
  const [busy, setBusy] = useState<"approve" | "deny" | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function resolve(decision: "approve" | "deny") {
    if (!signer) return;
    setBusy(decision);
    setError(null);
    try {
      // The approval is a statement signed by YOUR key, bound to this exact cart.
      const token = await signer.sign(
        { approval_id: a.approval_id, cart_hash: a.cart_hash, decision, iat: nowSeconds() },
        "mandaturi-approval+jwt",
      );
      await api.post(`/approvals/${a.approval_id}/resolve`, { token });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  }

  return (
    <article className="rounded-lg border-2 border-ask bg-paper p-4">
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="font-serif text-base font-medium">{MERCHANTS[a.merchant] ?? a.merchant}</h3>
        <Countdown until={a.expires_at} />
      </div>
      <ul className="mt-2 space-y-1 text-sm">
        {a.checkout.lines.map((l) => (
          <li key={l.sku} className="flex justify-between gap-3">
            <span className="min-w-0 truncate">{l.title}{l.quantity > 1 ? `, ${l.quantity} ც.` : ""}</span>
            <span className="num text-ink-soft">{gel(l.unit_price * l.quantity)}</span>
          </li>
        ))}
      </ul>
      <p className="mt-2 flex items-baseline justify-between border-t border-line pt-2">
        <span className="text-sm text-ink-soft">{METHODS[a.payment_method] ?? a.payment_method}</span>
        <span className="font-serif text-xl font-bold num">{gel(a.total)}</span>
      </p>
      <p className="mt-2 rounded bg-ask-tint px-2 py-1.5 text-sm text-ink">{a.reason_text}</p>
      <div className="mt-3 grid grid-cols-2 gap-2">
        <button
          onClick={() => resolve("approve")}
          disabled={!!busy || !signer}
          className="flex items-center justify-center gap-1.5 rounded-md bg-allow px-3 py-2 font-medium text-white hover:bg-[#256540] disabled:opacity-50"
        >
          <Check size={18} weight="bold" />
          {busy === "approve" ? "ვადასტურებ…" : "დადასტურება"}
        </button>
        <button
          onClick={() => resolve("deny")}
          disabled={!!busy || !signer}
          className="flex items-center justify-center gap-1.5 rounded-md border border-line px-3 py-2 hover:bg-stone disabled:opacity-50"
        >
          <X size={18} weight="bold" />
          {busy === "deny" ? "ვუარყოფ…" : "უარყოფა"}
        </button>
      </div>
      {error && <p className="mt-2 text-sm text-block">{error}</p>}
    </article>
  );
}

export function Approvals({ approvals, signer }: { approvals: Approval[]; signer: Signer | null }) {
  const pending = approvals.filter((a) => a.status === "pending");
  if (!pending.length) {
    return <p className="text-sm text-ink-soft">დასტურის მოლოდინში არაფერია. ლიმიტზე მეტ ან განვადებით შეძენას აქ ნახავთ.</p>;
  }
  return (
    <div className="space-y-3">
      {pending.map((a) => (
        <ApprovalCard key={a.approval_id} a={a} signer={signer} />
      ))}
    </div>
  );
}
