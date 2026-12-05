import { useState } from "react";
import { CheckCircle, Lock, PauseCircle, XCircle } from "@phosphor-icons/react";
import { Card, Checks, Label, Screen, Thumb, TopBar, btn } from "../components/ui";
import { DeliveryLine } from "../components/Address";
import { api, ApiError } from "../lib/api";
import { nowSeconds } from "../lib/crypto";
import { compareWithMandate, optionsText } from "../lib/derive";
import { go, useNow, type ControlState, type Signer } from "../lib/hooks";
import { APPROVAL_STATUS, MERCHANTS, gel, hm, why } from "../lib/text";

/** Brandbook page 5: why it stopped, the cart, the comparison with the mandate, two answers. */
export function Approval({ s, id, signer }: { s: ControlState; id?: string; signer: Signer | null }) {
  const now = useNow();
  const [busy, setBusy] = useState<"approve" | "deny" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const a = s.approvals.find((x) => x.approval_id === id);
  const m = a && s.mandates.find((x) => x.mandate_id === a.mandate_id);

  if (!a || !m) {
    return (
      <Screen>
        <TopBar title="დასტური" back={() => go("home")} />
        <Card className="text-[13px] text-muted">ეს მოთხოვნა ვერ მოიძებნა.</Card>
      </Screen>
    );
  }

  async function resolve(decision: "approve" | "deny") {
    if (!signer || !a) return;
    setBusy(decision);
    setError(null);
    try {
      // The answer is a statement signed by YOUR key, bound to this exact cart.
      const token = await signer.sign({ approval_id: a.approval_id, cart_hash: a.cart_hash, decision, iat: nowSeconds() }, "mandaturi-approval+jwt");
      await api.post(`/approvals/${a.approval_id}/resolve`, { token });
      await s.refresh();
    } catch (e) {
      setError(e instanceof ApiError ? why(e.code, e.message) : e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  }

  const left = Math.max(0, a.expires_at - now);
  const deadline = hm(a.expires_at);
  const categories = a.checkout.lines.map((l) => l.category);
  const rows = compareWithMandate(m.claims, m.spent, { total: a.total, merchant: a.merchant, method: a.payment_method, categories });

  // Already answered: show the outcome instead of the buttons.
  if (a.status !== "pending") {
    const ok = a.status === "approved";
    const revoked = a.failure_code === "mandate_revoked";
    return (
      <Screen>
        <TopBar
          title={ok ? "დაადასტურე" : revoked ? "მანდატთან ერთად გაუქმდა" : APPROVAL_STATUS[a.status]}
          back={() => go("agent", a.mandate_id)}
          icon={ok ? <CheckCircle size={36} className="text-allow" /> : <XCircle size={36} className="text-block" />}
        />
        <Card>
          <p className="text-[15px] font-semibold">{MERCHANTS[a.merchant] ?? a.merchant} · {gel(a.total)}</p>
          <ul className="mt-1 text-[13px] text-muted">
            {a.checkout.lines.map((l) => <li key={l.sku}>{l.title}{l.quantity > 1 ? `, ${l.quantity} ც.` : ""}</li>)}
          </ul>
          <p className="mt-2 text-[13px] text-body">
            {ok ? "მანდატურმა კალათა ხელახლა შეამოწმა და გადახდა გაგზავნა."
              : a.failure_code ? why(a.failure_code)
              : a.status === "expired" ? why("approval_expired")
              : a.status === "denied" ? "უარი თქვი. არაფერი გადახდილა."
              : "გადახდა არ შესრულდა."}
          </p>
        </Card>
        <button onClick={() => go("agent", a.mandate_id)} className={`${btn.primary} mt-4`}>აგენტთან დაბრუნება</button>
      </Screen>
    );
  }

  return (
    <Screen>
      <TopBar title="საჭიროა შენი დასტური" back={() => go("home")} icon={<PauseCircle size={36} className="text-ask" />} />
      <div className="space-y-3">
        <div className="rounded-2xl bg-ask-tint p-4">
          <p className="text-xs text-ask-text">რატომ შეჩერდა</p>
          <p className="mt-1 text-[17px] leading-snug font-semibold text-ask-text">{a.reason_text}</p>
        </div>

        <Card>
          <Label>კალათა · {MERCHANTS[a.merchant] ?? a.merchant}</Label>
          <ul className="mt-2 space-y-2 text-[14px]">
            {a.checkout.lines.map((l) => (
              <li key={l.sku} className="flex items-center justify-between gap-3">
                <Thumb category={l.category} size={36} />
                <span className="min-w-0 flex-1">{l.title}{optionsText(l.options)}{l.quantity > 1 ? `, ${l.quantity} ც.` : ""}</span>
                <span className="shrink-0 font-semibold num">{gel(l.unit_price * l.quantity)}</span>
              </li>
            ))}
          </ul>
          <div className="mt-3 flex items-baseline justify-between border-t border-line pt-3">
            <span className="text-[15px] font-semibold">სულ</span>
            <span className="text-[22px] font-bold num">{gel(a.total)}</span>
          </div>
          {m.claims.delivery && <div className="mt-3 border-t border-line pt-3"><DeliveryLine d={m.claims.delivery} /></div>}
        </Card>

        <Card>
          <Label>მანდატთან შედარება</Label>
          <div className="mt-2"><Checks rows={rows} /></div>
        </Card>

        {a.payment_method === "credit" && (
          <Card className="flex items-start gap-2 text-[13px] text-muted">
            <Lock size={18} className="mt-0.5 shrink-0 text-ask" />
            აგენტს განვადებით გადახდა უნდა. კრედიტს შენ გარეშე არასდროს აიღებს.
          </Card>
        )}

        <p className="pt-2 text-center text-xs text-faint">
          დასტურის ვადა: {deadline} <span className={`num ${left < 60 ? "text-block" : ""}`}>({Math.floor(left / 60)}:{String(left % 60).padStart(2, "0")})</span>, შემდეგ შეკვეთა გაუქმდება
        </p>
        <div className="grid grid-cols-2 gap-2">
          <button onClick={() => resolve("deny")} disabled={!!busy || !signer} className={btn.secondary}>
            {busy === "deny" ? "…" : "უარი"}
          </button>
          <button onClick={() => resolve("approve")} disabled={!!busy || !signer} className={btn.primary}>
            {busy === "approve" ? "…" : "ვადასტურებ"}
          </button>
        </div>
        {error && <p className="text-[13px] text-block-text">{error}</p>}
        <p className="text-center text-xs text-faint">პასუხს შენი გასაღებით აწერ ხელს. აგენტი მას ვერ გააყალბებს.</p>
      </div>
    </Screen>
  );
}
