import { useState } from "react";
import { MapPin, ShieldCheck, Sparkle, WarningCircle } from "@phosphor-icons/react";
import { AddressPicker, toDelivery } from "../components/Address";
import { MandateForm } from "../components/MandateForm";
import { Trail } from "../components/Trail";
import { Card, Screen, Thumb, TopBar, btn } from "../components/ui";
import { api, ApiError, type Address, type Agent, type MandateView } from "../lib/api";
import { countryName } from "../lib/countries";
import { nowSeconds, randomId } from "../lib/crypto";
import { assistantName, taskBy } from "../lib/demo";
import { optionsText } from "../lib/derive";
import { USER_ID, go, type ControlState, type Signer } from "../lib/hooks";
import { MERCHANTS, foreignAmount, foreignRate, gel, shortDate, why } from "../lib/text";

/**
 * The bank's side of a purchase: the assistant asks, the buyer sees exactly what for, and
 * signs the permission with their own key, or refuses. This is the mandate.
 */
export function Permission({ s, id, signer, onApproved, onDenied }: {
  s: ControlState;
  id?: string;
  signer: Signer | null;
  onApproved: (m: MandateView) => void;
  onDenied: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [address, setAddress] = useState<Address | null>(null);
  const request = id ? s.requests.find((x) => x.request_id === id) : s.requests.find((x) => x.status === "pending");

  if (!request || request.status !== "pending") {
    return (
      <Screen>
        <TopBar title="ნებართვის მოთხოვნა" back={() => go("home")} />
        <Card className="text-[13px] text-muted">
          {request?.status === "approved" ? "ამ მოთხოვნას უკვე დაეთანხმე." : request?.status === "denied" ? "ამ მოთხოვნაზე უარი თქვი." : "ასისტენტს ახლა არაფერი უთხოვია."}
        </Card>
      </Screen>
    );
  }
  const r = request;
  const shops = [...new Set(r.items.map((i) => MERCHANTS[i.merchant] ?? i.merchant))].join(", ");
  const until = nowSeconds() + (r.watching ? r.days * 86400 : 3600);

  async function approve() {
    if (!signer) return;
    if (!address) {
      setError("აირჩიე, სად მოგიტანონ.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const agents = await api.get<Agent[]>("/agents");
      const agent = agents.find((a) => a.kid === r.agent_kid);
      if (!agent) throw new Error("ეს ასისტენტი ბანკთან აღარ არის დაკავშირებული.");
      const items = r.items.map((i) => ({
        merchant: i.merchant, sku: i.sku, title: i.title, options: i.options, quantity: i.quantity,
        max_unit_price: r.watching ? r.target : i.unit_price,
      }));
      const budget = items.reduce((n, i) => n + i.max_unit_price * i.quantity, 0);
      const now = nowSeconds();
      const claims = {
        mandate_id: randomId("m-"),
        user_id: USER_ID,
        cnf: { jwk: agent.jwk },
        task: r.task,
        currency: "GEL",
        budget_total: budget,
        // the buyer sees these exact items at these prices now: nothing more to ask later
        auto_limit_per_purchase: budget,
        allowed_categories: [...new Set(r.items.map((i) => i.category))],
        allowed_merchants: [...new Set(r.items.map((i) => i.merchant))],
        allowed_payment_methods: ["card"],
        credit_requires_human: true,
        items,
        wait_for_price: r.watching,
        // a copy of the address, signed: the bank gives it to the shop, and only it
        delivery: toDelivery(address),
        nbf: now - 300,
        exp: now + (r.watching ? r.days * 86400 : 3600),
      };
      const token = await signer.sign(claims, "mandaturi-open+jwt");
      onApproved(await api.post<MandateView>("/mandates", { token, request_id: r.request_id }));
    } catch (e) {
      setError(e instanceof ApiError ? why(e.code, e.message) : e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function deny() {
    setBusy(true);
    try {
      await api.post(`/permission-requests/${r.request_id}/deny`);
      await s.refresh();
      onDenied();
    } catch (e) {
      setError(e instanceof ApiError ? why(e.code, e.message) : String(e));
    } finally {
      setBusy(false);
    }
  }
  const who = assistantName(r);

  return (
    <Screen>
      <TopBar title="ნებართვის მოთხოვნა" back={() => go("home")} />
      <div className="space-y-3">
        <div className="rounded-2xl bg-ink p-5 text-white">
          <div className="flex items-center gap-3.5">
            <span className="flex size-12 shrink-0 items-center justify-center rounded-full bg-ink-2" aria-hidden><Sparkle size={26} weight="fill" /></span>
            <div className="min-w-0">
              <p className="text-[18px] leading-tight font-bold">
                {r.kind === "exact" ? (r.watching ? `${who}: იყიდოს, როცა გაიაფდება` : `${who} ითხოვს ყიდვის ნებართვას`) : `${who} ითხოვს, თავად აირჩიოს`}
              </p>
              <p className="mt-0.5 text-[13px] text-ink-on">{taskBy(r)}: „{r.task}“</p>
            </div>
          </div>
        </div>

        {r.kind === "broad" ? (
          <>
            {r.trail && r.trail.length > 0 && <Trail entries={r.trail} who={who} />}
            <p className="px-1 text-[13px] leading-relaxed text-muted">
              ასისტენტი თავად აირჩევს, რა იყიდოს. ზღვრები შენი ლიმიტებიდან შევავსე: შეამოწმე და დაადასტურე. ამ ზღვრებს გარეთ მანდატური ვერაფერს გაატარებს.
            </p>
            {signer ? (
              <MandateForm signer={signer} initialTask={r.task} agentKid={r.agent_kid} requestId={r.request_id}
                           preset={r.budget || r.categories?.length ? { budget: r.budget, auto_limit: r.auto_limit, categories: r.categories, merchants: r.merchants, days: r.days } : undefined}
                           onCreated={onApproved} />
            ) : <Card className="text-[13px] text-muted">გასაღები მზადდება…</Card>}
            <button onClick={deny} disabled={busy} className={btn.secondary}>უარი</button>
          </>
        ) : (
          <>
            <Card>
              <p className="text-xs text-muted">რას იყიდის</p>
              <ul className="mt-2 space-y-2.5">
                {r.items.map((i) => (
                  <li key={`${i.merchant}/${i.sku}`} className="flex items-center gap-3">
                    <Thumb category={i.category} size={44} />
                    <span className="min-w-0 flex-1">
                      <span className="block text-[15px] font-semibold">{i.title}{optionsText(i.options)}{i.quantity > 1 ? ` × ${i.quantity}` : ""}</span>
                      <span className="block text-xs text-muted">
                        {MERCHANTS[i.merchant] ?? i.merchant}
                        {i.link ? <> · <a href={i.link} target="_blank" rel="noreferrer noopener" className="font-semibold text-ink underline">მაღაზიაში ნახვა ↗</a></>
                          : <> · სატესტო მაღაზია</>}
                      </span>
                    </span>
                    <span className="shrink-0 text-right">
                      <span className="block text-[15px] font-bold num">{gel(i.unit_price)}</span>
                      {i.foreign && <span className="block text-[11px] text-muted num">{foreignAmount(i.foreign)}</span>}
                    </span>
                  </li>
                ))}
              </ul>
              <div className="mt-3 flex items-baseline justify-between border-t border-line pt-3">
                <span className="text-[14px] font-semibold">{r.watching ? "იყიდის, თუ გახდება" : "სულ"}</span>
                <span className="text-[22px] font-bold num">{gel(r.total)}{r.watching && <span className="text-[13px] font-normal text-muted"> ან ნაკლები</span>}</span>
              </div>
            </Card>

            {r.items.some((i) => i.foreign) && (
              <p className="px-1 text-xs leading-snug text-muted">
                უცხოური მაღაზიის ფასი ლარში ეროვნული ბანკის დღევანდელი კურსითაა ({r.items.filter((i) => i.foreign).map((i) => foreignRate(i.foreign!)).join("; ")}). შენი ბარათის ბანკმა შეიძლება საკომისიო დაამატოს.
              </p>
            )}

            {r.trail && r.trail.length > 0 && (
              <Trail entries={r.trail} who={who} open chosen={new Set(r.items.map((i) => `${i.merchant}/${i.sku}`))} />
            )}

            <Card>
              <p className="mb-2.5 flex items-center gap-2 text-[15px] font-semibold">
                <span className="flex size-8 items-center justify-center rounded-lg bg-ink-tint text-ink" aria-hidden><MapPin size={18} /></span>
                სად მოგიტანონ
              </p>
              <AddressPicker value={address} onChange={setAddress} />
            </Card>

            <div className="flex gap-2.5 rounded-2xl bg-allow-tint p-4 text-[13px] leading-relaxed text-allow-text">
              <ShieldCheck size={20} className="mt-0.5 shrink-0" aria-hidden />
              <p>
                <span className="font-semibold">რას აწერ ხელს. </span>
                ასისტენტს შეუძლია იყიდოს მხოლოდ ეს (მაღაზია: {shops}), {r.watching ? <>{gel(r.target)} ან ნაკლებ ფასად</> : <>არაუმეტეს {gel(r.total)}-ად</>}, {shortDate(until)}-მდე
                {address ? <>, მიწოდებით: {address.label} ({address.city}{address.country !== "GE" ? `, ${countryName(address.country)}` : ""})</> : null}.
                {" "}სხვა ნივთს, სხვა ზომას, უფრო ძვირად ან სხვა მისამართზე მანდატური არ გაატარებს.
              </p>
            </div>

            {error && (
              <p role="alert" className="flex gap-2 rounded-xl bg-block-tint px-3 py-2 text-[13px] text-block-text">
                <WarningCircle size={18} weight="bold" className="mt-0.5 shrink-0" />{error}
              </p>
            )}
            <div className="grid grid-cols-2 gap-2">
              <button onClick={deny} disabled={busy} className={btn.secondary}>უარი</button>
              <button onClick={approve} disabled={busy || !signer || !address} className={btn.primary}>{busy ? "ხელს ვაწერ…" : "ნებართვა"}</button>
            </div>
            <p className="text-center text-xs text-faint">ნებართვას შენი გასაღებით აწერ ხელს. {who} მას ვერ შეცვლის.</p>
          </>
        )}
      </div>
    </Screen>
  );
}
