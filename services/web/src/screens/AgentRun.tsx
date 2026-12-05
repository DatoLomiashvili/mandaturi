import { useState, type ReactNode } from "react";
import {
  ArrowUUpLeft,
  ChatCircleText,
  CheckCircle,
  CreditCard,
  MagnifyingGlass,
  PauseCircle,
  Prohibit,
  ShieldWarning,
  ShoppingCart,
  Signature,
} from "@phosphor-icons/react";
import { Checks, Card, IconDot, Screen, Thumb, TopBar, btn } from "../components/ui";
import { Trail } from "../components/Trail";
import { DeliveryLine } from "../components/Address";
import { assistantName, taskBy } from "../lib/demo";
import type { ControlEvent, Item, MandateView } from "../lib/api";
import { nowSeconds } from "../lib/crypto";
import { compareWithMandate, eventsFor, isActive, optionsText, orderState } from "../lib/derive";
import { go, type ControlState, type Signer } from "../lib/hooks";
import { CATEGORIES, MERCHANTS, RULES, clock, gel, shortDate, why } from "../lib/text";
import { api, ApiError } from "../lib/api";
import type { Verdict } from "../components/Logo";

type Step = { key: string; tone: Verdict | "plain"; icon: ReactNode; title: ReactNode; ts: number; body?: ReactNode };

function ItemsTable({ items }: { items?: Item[] }) {
  if (!items?.length) return null;
  return (
    <ul className="mt-2 space-y-1 rounded-xl bg-stone p-3 text-[13px]">
      {items.map((i, n) => (
        <li key={n} className="flex justify-between gap-3">
          <span className="min-w-0">{i.title}{optionsText(i.options)}{i.quantity > 1 ? ` × ${i.quantity}` : ""}</span>
          <span className="shrink-0 font-semibold num">{gel(i.unit_price * i.quantity)}</span>
        </li>
      ))}
    </ul>
  );
}

/** Turn this mandate's events into the brandbook's timeline (page 10), oldest first. */
function buildSteps(events: ControlEvent[], m: MandateView, approvals: ControlState["approvals"]): Step[] {
  const steps: Step[] = [];
  const chronological = [...events].reverse();
  let spentSoFar = 0;
  for (let i = 0; i < chronological.length; i++) {
    const e = chronological[i];
    const d = e.data;
    if (e.type === "mandate_registered") {
      steps.push({ key: `${e.id}`, tone: "plain", icon: <Signature size={20} />, title: "შეუკვეთე და ხელი მოაწერე", ts: e.ts });
    } else if (e.type === "agent_action" && d.action === "search") {
      // merge consecutive searches into one step, with the products the firewall stopped in them
      const searches = [e];
      for (let j = i + 1; j < chronological.length; j++) {
        const nx = chronological[j];
        if (nx.type === "firewall_quarantine" && nx.data.context === "search") continue;
        if (nx.type === "agent_action" && nx.data.action === "search") {
          searches.push(nx);
          i = j;
          continue;
        }
        break;
      }
      // the same hostile product turns up in several searches; show it once
      const allBlocked: { id: number; sku: string | null; title?: string | null }[] = searches.flatMap((x) => x.data.blocked ?? []);
      const blocked = allBlocked.filter((b, n) => allBlocked.findIndex((x) => x.id === b.id) === n);
      const found = searches.reduce((n, s) => n + (s.data.results ?? 0), 0);
      const what = searches.map((s) => (s.data.query ? `„${s.data.query}“` : CATEGORIES[s.data.category] ?? "ყველა")).join(", ");
      steps.push({
        key: `${e.id}`, tone: "plain", icon: <MagnifyingGlass size={20} />, title: "მოვძებნე", ts: e.ts,
        body: (
          <>
            <p>{what}: {found + blocked.length} პროდუქტი ვნახე.</p>
            {blocked.length > 0 && (
              <p className="mt-1">
                <span className="font-semibold text-block">{blocked.length} დაიბლოკა</span>, აგენტს არ უნახავს:{" "}
                {blocked.map((b, n) => (
                  <span key={b.id}>
                    <button onClick={() => go("blocked", `q-${b.id}`)} className="font-semibold text-ink underline">{b.title ?? b.sku ?? "პასუხი"}</button>
                    {n < blocked.length - 1 ? ", " : ""}
                  </span>
                ))}
              </p>
            )}
          </>
        ),
      });
    } else if (e.type === "firewall_quarantine" && d.context === "search") {
      continue; // shown inside its search step
    } else if (e.type === "firewall_quarantine") {
      steps.push({
        key: `${e.id}`, tone: "block", icon: <ShieldWarning size={20} />, title: `${d.title ?? d.sku ?? "პროდუქტი"} დაიბლოკა`, ts: e.ts,
        body: (
          <button onClick={() => go("blocked", `q-${d.id}`)} className="text-left">
            {(d.rules as string[]).map((r) => RULES[r] ?? r).join(", ")} · <span className="font-semibold text-ink underline">ნახვა</span>
          </button>
        ),
      });
    } else if (e.type === "agent_action" && d.action === "checkout") {
      steps.push({
        key: `${e.id}`, tone: "plain", icon: <ShoppingCart size={20} />, title: `კალათა შევადგინე: ${MERCHANTS[d.merchant] ?? d.merchant}`, ts: e.ts,
        body: <ItemsTable items={d.items} />,
      });
    } else if (e.type === "decision") {
      const tone = d.decision as Verdict;
      const title = { allow: "მანდატურმა დაუშვა", ask: "მანდატურმა შეაჩერა", block: "მანდატურმა დაბლოკა" }[d.decision as Verdict];
      const icon = tone === "allow" ? <CheckCircle size={20} /> : tone === "ask" ? <PauseCircle size={20} /> : <Prohibit size={20} />;
      const appr = approvals.find((a) => a.cart_hash === d.cart_hash);
      steps.push({
        key: `${e.id}`, tone, icon, ts: e.ts,
        title: <>{title}{d.total != null && <span className="num">: {gel(d.total)}</span>}</>,
        body: (
          <>
            <p className={tone === "ask" ? "font-semibold text-ask-text" : tone === "block" ? "font-semibold text-block-text" : ""}>{d.reason_text}</p>
            {tone === "allow" && d.total != null && (
              <div className="mt-2">
                <Checks rows={compareWithMandate(m.claims, spentSoFar, { total: d.total, merchant: d.merchant, method: d.payment_method })} />
              </div>
            )}
            {tone === "ask" && appr?.status === "pending" && (
              <button onClick={() => go("approval", appr.approval_id)} className="mt-2 rounded-xl bg-ink px-4 py-2 text-[13px] font-semibold text-white">
                ნახვა და დასტური
              </button>
            )}
            {tone === "block" && (
              <button onClick={() => go("blocked", `e-${e.id}`)} className="mt-1 font-semibold text-ink underline">რატომ?</button>
            )}
          </>
        ),
      });
    } else if (e.type === "approval_resolved") {
      const st = d.approval?.status;
      const map: Record<string, [Verdict, string]> = {
        approved: ["allow", "შეძენა დაადასტურე"],
        denied: ["block", "შეძენა უარყავი"],
        expired: ["block", "დასტურის ვადა ამოიწურა"],
        failed: ["block", "დასტური ვერ შესრულდა"],
      };
      const [tone, title] = d.approval?.failure_code === "mandate_revoked" ? ["block", "შეძენა მანდატთან ერთად გაუქმდა"] as [Verdict, string] : map[st] ?? ["plain", st];
      const icon = st === "approved" ? <CheckCircle size={20} /> : <Prohibit size={20} />;
      steps.push({ key: `${e.id}`, tone, icon, title, ts: e.ts, body: d.failure_text });
    } else if (e.type === "payment") {
      const ok = d.status === "approved";
      if (ok) spentSoFar += d.amount;
      steps.push({
        key: `${e.id}`, tone: ok ? "allow" : d.status === "declined" ? "block" : "ask", icon: <CreditCard size={20} />, ts: e.ts,
        title: <>{ok ? "გადავიხადე" : d.expired ? "გადახდას ვადა გაუვიდა" : d.status === "declined" ? "ბანკმა უარყო" : d.status === "charging" ? "ბანკს გავუგზავნე" : "ბანკი არ პასუხობს"} <span className="num">{gel(d.amount)}</span></>,
        body: ok ? "ბანკს ვკითხე და დაადასტურა: გადახდილია." : d.status === "declined" ? d.text
          : d.status === "charging" ? "ბანკმა გადახდა მიიღო. მის შეტყობინებას ველოდები და შემდეგ თავად გადავამოწმებ."
          : "თანხა დარეზერვებულია, სანამ ბანკი არ იტყვის, გავიდა თუ არა გადახდა. ვამოწმებ.",
      });
    } else if (e.type === "refund") {
      const back = d.status === "refunded";
      steps.push({
        key: `${e.id}`, tone: back ? "allow" : d.status === "refused" ? "block" : "ask", icon: <ArrowUUpLeft size={20} />, ts: e.ts,
        title: <>{back ? "თანხა დაგიბრუნდა" : d.status === "refused" ? "ბანკმა დაბრუნებაზე უარი თქვა" : "დაბრუნება მოწმდება"} <span className="num">{gel(d.amount)}</span></>,
        body: d.text,
      });
    } else if (e.type === "agent_message" && !d.final) {
      steps.push({ key: `${e.id}`, tone: "plain", icon: <ChatCircleText size={20} />, title: "აგენტი", ts: e.ts, body: d.text });
    } else if (e.type === "agent_run" && d.status === "unreachable") {
      steps.push({ key: `${e.id}`, tone: "ask", icon: <PauseCircle size={20} />, title: "აგენტი არ პასუხობს", ts: e.ts, body: "მანდატი ძალაშია. რამდენიმე წამში ერთხელ ვცდი ხელახლა." });
    } else if (e.type === "agent_run" && d.status === "interrupted") {
      steps.push({ key: `${e.id}`, tone: "ask", icon: <PauseCircle size={20} />, title: "აგენტი გაითიშა", ts: e.ts, body: "მუშაობა შუაში შეწყდა. რაც უკვე გადახდილია, ძალაშია." });
    } else if (e.type === "mandate_revoked") {
      steps.push({ key: `${e.id}`, tone: "block", icon: <Prohibit size={20} />, title: "მანდატი გააუქმე", ts: e.ts, body: "აგენტის ყველა შემდგომი გადახდა დაიბლოკება." });
    }
  }
  return steps;
}

const HEAD: Record<string, string> = {
  allow: "bg-allow text-white",
  ask: "bg-ask text-white",
  block: "bg-block text-white",
  plain: "bg-ink-2 text-white",
};

export function AgentRun({ s, id, signer }: { s: ControlState; id?: string; signer: Signer | null }) {
  const [busy, setBusy] = useState<"revoke" | "run" | "refund" | null>(null);
  const [refunding, setRefunding] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const m = id ? s.mandates.find((x) => x.mandate_id === id) : s.mandates.filter(isActive)[0];
  if (!m) {
    return (
      <Screen>
        <TopBar title="აგენტი" back={() => go("mandates")} />
        <Card className="text-[13px] text-muted">ეს მანდატი ვერ მოიძებნა.</Card>
      </Screen>
    );
  }
  const events = eventsFor(s.events, m.mandate_id);
  const steps = buildSteps(events, m, s.approvals);
  const finalEvent = events.find((e) => e.type === "agent_message" && e.data.final);
  const summary: string | null = finalEvent?.data.text ?? m.run?.summary ?? null;
  const active = isActive(m);
  const waiting = s.approvals.some((a) => a.mandate_id === m.mandate_id && a.status === "pending");
  // control tracks the run; older servers did not, so fall back to "is there a final message"
  const run = m.run?.status ?? (finalEvent ? "finished" : "running");
  const stuck = run === "unreachable" || run === "interrupted";
  const working = active && (run === "running" || run === "pending" || run === "external");
  const request = s.requests.find((r) => r.mandate_id === m.mandate_id);
  const payments = s.payments.filter((p) => p.mandate_id === m.mandate_id);
  // Starting again makes sense when the agent stopped or never started, or finished without buying.
  const canRunAgain = active && !waiting && (stuck || (run === "finished" && m.spent === 0 && !(m.refunded ?? 0)));
  const state = orderState(m, s.approvals, s.payments);
  const exact = (m.claims.items?.length ?? 0) > 0;
  // nothing left that the agent could still buy: revoking would change nothing
  const spentOut = exact && run === "finished" && m.spent >= m.claims.budget_total;

  async function refund(orderId: string) {
    if (!signer) return;
    setBusy("refund");
    setError(null);
    try {
      // like every decision of yours, the request is a statement signed by your key
      const token = await signer.sign({ order_id: orderId, iat: nowSeconds() }, "mandaturi-refund+jwt");
      const out = await api.post<{ status: string }>(`/payments/${orderId}/refund`, { token });
      if (out.status === "refused") setError("ბანკმა თანხის დაბრუნებაზე უარი თქვა.");
      await s.refresh();
    } catch (e) {
      setError(e instanceof ApiError ? why(e.code, e.message) : e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
      setRefunding(null);
    }
  }

  async function act(kind: "revoke" | "run") {
    if (!m || (kind === "revoke" && !signer)) return;
    setBusy(kind);
    setError(null);
    try {
      if (kind === "revoke") {
        const token = await signer!.sign({ mandate_id: m.mandate_id, iat: nowSeconds() }, "mandaturi-revoke+jwt");
        await api.post(`/mandates/${m.mandate_id}/revoke`, { token });
      } else {
        await api.post(`/mandates/${m.mandate_id}/run`);
      }
      await s.refresh();
    } catch (e) {
      setError(e instanceof ApiError ? why(e.code, e.message) : e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
      setConfirming(false);
    }
  }

  return (
    <Screen>
      <TopBar
        title="შეკვეთა"
        back={() => go("mandates")}
      />
      <div className="rounded-2xl bg-ink p-5 text-white">
        <div className="flex items-center gap-3.5">
          <span className={`flex size-12 shrink-0 items-center justify-center rounded-full ${HEAD[state.tone]}`} aria-hidden>
            {state.tone === "allow" ? <CheckCircle size={28} weight="fill" /> : state.tone === "ask" ? <PauseCircle size={28} weight="fill" />
              : state.tone === "block" ? <Prohibit size={28} weight="bold" /> : (m.refunded ?? 0) > 0 ? <ArrowUUpLeft size={26} weight="bold" />
              : <MagnifyingGlass size={26} weight="bold" />}
          </span>
          <div className="min-w-0">
            <p className="text-[22px] leading-tight font-bold">{state.label}</p>
            <p className="mt-0.5 text-[13px] leading-snug text-ink-on">{state.detail}</p>
          </div>
        </div>
        <p className="mt-3 border-t border-ink-2 pt-3 text-[13px] leading-snug text-ink-on">{taskBy(request)}: „{m.claims.task}“</p>
        {!exact && (
          <div className="mt-3 flex flex-wrap gap-2 text-xs">
            <span className="rounded-lg bg-ink-2 px-2.5 py-1.5 num">ბიუჯეტი {gel(m.claims.budget_total)} · დახარჯულია {gel(m.paid)}</span>
            <span className="rounded-lg bg-ink-2 px-2.5 py-1.5 num">{gel(m.claims.auto_limit_per_purchase)}-მდე უკითხავად</span>
            <span className="rounded-lg bg-ink-2 px-2.5 py-1.5">{shortDate(m.claims.exp)}-მდე</span>
          </div>
        )}
      </div>

      {m.claims.items && m.claims.items.length > 0 && (
        <Card className="mt-4">
          <p className="text-xs text-muted">{m.claims.wait_for_price ? "შენ აირჩიე · ვიყიდი, როცა ამ ფასად იქნება" : "შენ აირჩიე · მხოლოდ ამას ვიყიდი"}</p>
          <ul className="mt-2 space-y-2">
            {m.claims.items.map((i) => (
              <li key={`${i.merchant}/${i.sku}`} className="flex items-center gap-3">
                <Thumb category={m.claims.allowed_categories[0]} size={44} />
                <span className="min-w-0 flex-1">
                  <span className="block text-[15px] font-semibold">{i.title}{optionsText(i.options)}</span>
                  <span className="block text-xs text-muted">{MERCHANTS[i.merchant] ?? i.merchant}</span>
                </span>
                <span className="shrink-0 text-[15px] font-bold num">{gel(i.max_unit_price)}{state.label !== "ნაყიდია" && <span className="text-xs font-normal text-muted">-მდე</span>}</span>
              </li>
            ))}
          </ul>
        </Card>
      )}

      {m.claims.delivery && (
        <Card className="mt-4"><DeliveryLine d={m.claims.delivery} /></Card>
      )}

      {request?.trail && request.trail.length > 0 && (
        <div className="mt-4">
          <Trail entries={request.trail} who={assistantName(request)}
                 chosen={new Set((m.claims.items ?? []).map((i) => `${i.merchant}/${i.sku}`))} />
        </div>
      )}

      {active && stuck && (
        <div role="status" className="mt-4 rounded-2xl bg-ask-tint p-4 text-[13px] leading-relaxed text-ask-text">
          <p className="font-semibold">{run === "unreachable" ? "აგენტი ახლა არ პასუხობს." : "აგენტი მუშაობისას გაითიშა."}</p>
          <p>{run === "unreachable" ? "მანდატი ძალაშია და არაფერი გადახდილა. რამდენიმე წამში ერთხელ თავად ვცდი ხელახლა." : "რაც უკვე გადახდილია, ძალაშია. შეგიძლია თავიდან გაუშვა."}</p>
        </div>
      )}

      {summary && state.label !== "ნაყიდია" && !(m.refunded ?? 0) && (
        <Card className="mt-4 border-l-4 border-ink">
          <p className="text-xs text-muted">აგენტის ანგარიში</p>
          <p className="mt-1 whitespace-pre-line text-[14px] leading-relaxed">{summary}</p>
        </Card>
      )}

      {payments.some((p) => p.status === "approved") && (
        <Card className="mt-4">
          <p className="text-xs text-muted">გადახდები</p>
          <ul className="mt-2 space-y-3">
            {payments.filter((p) => p.status === "approved").map((p) => {
              const left = p.amount - p.refunded;
              const pending = p.refunds.some((r) => r.status === "requested" || r.status === "unknown");
              return (
                <li key={p.order_id}>
                  <div className="flex items-baseline justify-between gap-3">
                    <span className="min-w-0 text-[14px]">{p.items.map((i) => `${i.title}${optionsText(i.options)}`).join(", ")}</span>
                    <span className="shrink-0 text-[15px] font-bold num">{gel(p.amount)}</span>
                  </div>
                  {p.refunded > 0 && <p className="text-xs font-semibold text-allow-text num">დაბრუნდა {gel(p.refunded)}</p>}
                  {pending && <p className="text-xs font-semibold text-ask-text">დაბრუნება მოწმდება…</p>}
                  {left > 0 && !pending && (refunding === p.order_id ? (
                    <div className="mt-2 rounded-xl bg-stone p-3">
                      <p className="text-[13px]">დავაბრუნო {gel(left)}? ბანკს ვთხოვ, თანხა ბარათზე დაგიბრუნოს.</p>
                      <div className="mt-2 grid grid-cols-2 gap-2">
                        <button onClick={() => setRefunding(null)} disabled={!!busy} className="rounded-lg bg-paper px-3 py-2 text-[13px] font-semibold">არა</button>
                        <button onClick={() => refund(p.order_id)} disabled={!!busy || !signer} className="rounded-lg bg-ink px-3 py-2 text-[13px] font-semibold text-white disabled:opacity-50">
                          {busy === "refund" ? "ვაბრუნებ…" : "დიახ, დააბრუნე"}
                        </button>
                      </div>
                    </div>
                  ) : (
                    <button onClick={() => setRefunding(p.order_id)} disabled={!signer} className="mt-1 text-[13px] font-semibold text-ink underline disabled:opacity-50">
                      თანხის დაბრუნება
                    </button>
                  ))}
                </li>
              );
            })}
          </ul>
        </Card>
      )}

      <details className="group mt-4 rounded-2xl bg-paper p-4" open={working || waiting || stuck || state.tone === "block"}>
        <summary className="flex cursor-pointer list-none items-center justify-between font-semibold">
          რა გააკეთა აგენტმა, ნაბიჯ-ნაბიჯ
          <span className="text-xs font-normal text-faint group-open:hidden">ნახვა · {steps.length}</span>
        </summary>
        <div className="mt-3">
        {steps.length === 0 && (
          working ? <p className="text-[13px] text-muted">აგენტი ახლა იწყებს…</p> : (
            <>
              <p className="text-[13px] text-muted">ამ მანდატის ნაბიჯ-ნაბიჯ ისტორია აღარ ინახება. გადახდები ჟურნალშია.</p>
              {payments.length > 0 && (
                <ul className="mt-2 space-y-1 rounded-xl bg-stone p-3 text-[13px]">
                  {payments.map((p) => (
                    <li key={p.order_id} className="flex justify-between gap-3">
                      <span className="min-w-0">{p.items.map((i) => i.title).join(", ")}</span>
                      <span className="shrink-0 font-semibold num">{p.status === "approved" ? gel(p.amount) : p.status === "declined" ? "უარყოფილია" : "მოწმდება"}</span>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )
        )}
        <ol className="relative">
          {steps.map((st, n) => (
            <li key={st.key} className="relative flex gap-3 pb-4">
              {n < steps.length - 1 && <span className="absolute top-10 bottom-0 left-[17px] w-px bg-line" aria-hidden />}
              <IconDot tone={st.tone}>{st.icon}</IconDot>
              <div className="min-w-0 flex-1 pt-1.5">
                <div className="flex items-baseline justify-between gap-2">
                  <p className={`font-semibold ${st.tone === "ask" ? "text-ask-text" : st.tone === "block" ? "text-block-text" : ""}`}>{st.title}</p>
                  <time className="shrink-0 text-xs text-faint num">{clock(st.ts)}</time>
                </div>
                {st.body && <div className="mt-0.5 text-[13px] leading-relaxed text-muted">{st.body}</div>}
              </div>
            </li>
          ))}
        </ol>
        </div>
      </details>

      {error && <p role="alert" className="mt-3 rounded-xl bg-block-tint px-3 py-2 text-[13px] text-block-text">{error}</p>}

      {canRunAgain && (
        <button onClick={() => act("run")} disabled={!!busy} className={`${btn.primary} mt-4`}>
          {busy === "run" ? "ვუშვებ…" : "აგენტის ხელახლა გაშვება"}
        </button>
      )}

      {active && !confirming && !spentOut && (
        <button onClick={() => setConfirming(true)} disabled={!!busy || !signer} className={`${btn.danger} mt-3`}>
          შეკვეთის გაუქმება
        </button>
      )}
      {active && confirming && (
        <div className="mt-3 rounded-2xl bg-block-tint p-4">
          <p className="text-[14px] font-semibold text-block-text">გავაუქმო შეკვეთა?</p>
          <p className="mt-1 text-[13px] text-block-text">
            აგენტი ამ შეკვეთით ვეღარაფერს იყიდის{waiting ? ", დასტურის მომლოდინე შეძენაც გაუქმდება" : ""}. უკან დაბრუნება არ შეიძლება; რაც გადახდილია, გადახდილი რჩება.
          </p>
          <div className="mt-3 grid grid-cols-2 gap-2">
            <button onClick={() => setConfirming(false)} disabled={!!busy} className={btn.secondary}>არა, დარჩეს</button>
            <button onClick={() => act("revoke")} disabled={!!busy} className="w-full rounded-xl bg-block px-4 py-3 text-[15px] font-semibold text-white disabled:opacity-50">
              {busy === "revoke" ? "ვაუქმებ…" : "დიახ, გააუქმე"}
            </button>
          </div>
        </div>
      )}
      <p className="mt-2 text-center text-xs text-faint">მანდატი {m.mandate_id}</p>
    </Screen>
  );
}
