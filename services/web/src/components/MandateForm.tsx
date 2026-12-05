import { useEffect, useRef, useState, type ReactNode } from "react";
import { CalendarBlank, CaretDown, Lock, MagicWand, MapPin, PauseCircle, ShieldCheck, Storefront, Tag, Wallet, WarningCircle } from "@phosphor-icons/react";
import { AddressPicker, toDelivery } from "./Address";
import { api, type Address, type Agent, type MandateView, type Suggestion } from "../lib/api";
import { nowSeconds, randomId } from "../lib/crypto";
import { loadLimits } from "../lib/demo";
import { USER_ID, type Signer } from "../lib/hooks";
import { CATEGORIES, CATEGORY_GROUPS, MERCHANTS, METHODS, SHOP_COUNTRY, TEST_SHOPS, amountInText, gel, toTetri } from "../lib/text";

function Chip({ on, label, onChange, quiet = false }: { on: boolean; label: string; onChange: (v: boolean) => void; quiet?: boolean }) {
  return (
    <button
      type="button"
      onClick={() => onChange(!on)}
      aria-pressed={on}
      className={`rounded-full px-3.5 py-1.5 text-[13px] font-medium transition-colors ${
        on ? "bg-ink text-white" : quiet ? "bg-paper text-muted hover:text-ink" : "bg-stone text-muted hover:bg-line"
      }`}
    >
      {label}
    </button>
  );
}

/** One question of the form: an icon, what it asks, and the controls. */
function Section({ icon, title, children }: { icon: ReactNode; title: string; children: ReactNode }) {
  return (
    <section className="rounded-2xl bg-paper p-4">
      <h2 className="mb-3 flex items-center gap-2.5 text-[15px] font-semibold">
        <span className="flex size-8 items-center justify-center rounded-lg bg-ink-tint text-ink" aria-hidden>{icon}</span>
        {title}
      </h2>
      {children}
    </section>
  );
}

function Money({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block rounded-xl bg-stone px-3 py-2.5">
      <span className="block text-xs text-muted">{label}</span>
      <span className="mt-0.5 flex items-baseline gap-1">
        {children}
        <span className="text-[16px] font-semibold text-muted">₾</span>
      </span>
    </label>
  );
}

function toggleIn(list: string[], v: string, on: boolean) {
  return on ? [...new Set([...list, v])] : list.filter((x) => x !== v);
}

/** What control found for the request, and what the form filled in from it. A proposal only. */
function SuggestionNote({ suggestion, busy, applied }: { suggestion: Suggestion | null; busy: boolean; applied: boolean }) {
  if (busy && !suggestion) {
    return <p className="px-1 text-[13px] text-muted">მაღაზიებში ვეძებ…</p>;
  }
  if (!suggestion) return null;
  const { products, found, categories } = suggestion;
  const shown = products.slice(0, 2).map((p) => p.title).join("; ");
  let text: string;
  if (found > 0) {
    text = `მაღაზიებში არის: ${shown}${found > 2 ? ` და კიდევ ${found - 2}` : ""}.`;
    if (applied) text += " კატეგორია და მაღაზია ამის მიხედვით შევავსე, შეცვლა შეგიძლია.";
  } else if (categories.length) {
    text = applied ? "კატეგორია მოთხოვნიდან შევავსე, შეცვლა შეგიძლია." : "";
  } else {
    text = "ამას მაღაზიებში ვერ ვპოულობ. კატეგორია და მაღაზია ხელით აირჩიე.";
  }
  if (!text) return null;
  return (
    <p role="status" className="flex gap-2 px-1 text-[13px] leading-snug text-muted">
      <MagicWand size={16} className="mt-0.5 shrink-0 text-ink" aria-hidden />
      <span>{text}</span>
    </p>
  );
}

const I = 18;
const DURATIONS: [number, string][] = [[24, "1 დღე"], [72, "3 დღე"], [168, "7 დღე"], [720, "30 დღე"]];
const MAX_HOURS = 720; // control refuses mandates longer than 30 days
const amount = "w-full min-w-0 bg-transparent text-[22px] font-bold num outline-none";

export type FormPreset = { budget?: number | null; auto_limit?: number | null; categories?: string[]; merchants?: string[]; days?: number };

export function MandateForm({ signer, onCreated, initialTask, agentKid, requestId, preset }: {
  signer: Signer; onCreated: (m: MandateView) => void; initialTask?: string;
  agentKid?: string; requestId?: string; preset?: FormPreset; // when answering an assistant's request
}) {
  const [task, setTask] = useState(initialTask ?? "მე-8 კლასისთვის ქართული ენის გრამატიკა და რვეულები");
  const limits = loadLimits(); // the buyer's standing limits for the assistant, set in the bank app
  const lari = (t: number | null | undefined, fallback: string) => (t != null ? String(t / 100) : fallback);
  const [budget, setBudget] = useState(lari(preset?.budget, "200"));
  const [limit, setLimit] = useState(lari(preset?.auto_limit, String(limits.autoLimit)));
  const [hours, setHours] = useState(String((preset?.days ?? limits.days) * 24));
  const [categories, setCategories] = useState<string[]>(preset?.categories ?? []);
  const [anyCategory, setAnyCategory] = useState(false);
  const [merchants, setMerchants] = useState<string[]>(preset?.merchants ?? []);
  const [methods, setMethods] = useState(["card", "credit"]);
  const [creditHuman, setCreditHuman] = useState(limits.creditHuman);
  const [address, setAddress] = useState<Address | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);
  // the proposal from control, and whether the user has taken the fields over by hand
  const [suggestion, setSuggestion] = useState<Suggestion | null>(null);
  const [suggesting, setSuggesting] = useState(false);
  // what the assistant proposed counts as filled in: the request's words do not override it
  const touched = useRef({ scope: !!preset?.categories?.length || !!preset?.merchants?.length, budget: preset?.budget != null });
  const latest = useRef(0);

  // Fill in categories, shops and budget from the request, until the user changes them by hand.
  useEffect(() => {
    const text = task.trim();
    const n = ++latest.current;
    if (!touched.current.budget) {
      const lari = amountInText(text);
      if (lari && lari > 0) {
        setBudget(String(lari));
        setLimit((l) => (Number(l) > lari ? String(lari) : l));
      }
    }
    if (!text) {
      setSuggestion(null);
      return;
    }
    setSuggesting(true);
    const t = setTimeout(async () => {
      try {
        const s = await api.post<Suggestion>("/mandates/suggest", { task: text });
        if (n !== latest.current) return;
        setSuggestion(s);
        if (!touched.current.scope) {
          setCategories(s.categories);
          setMerchants(s.merchants);
          setAnyCategory(false);
          setShowAll(s.categories.length === 0);
        }
      } catch {
        if (n === latest.current) setSuggestion(null);
      } finally {
        if (n === latest.current) setSuggesting(false);
      }
    }, 400);
    return () => clearTimeout(t);
  }, [task]);

  const byHand = <T,>(set: (v: T) => void) => (v: T) => {
    touched.current.scope = true;
    set(v);
  };

  const budgetT = toTetri(budget);
  const limitT = toTetri(limit);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    const hoursN = Number(hours.replace(",", "."));
    const problem =
      !task.trim() ? "დაწერე, რა უნდა იყიდოს აგენტმა."
      : !(budgetT > 0) ? "ბიუჯეტი ჩაწერე ლარებში, მაგალითად 200."
      : !(limitT >= 0) ? "ავტოლიმიტი ჩაწერე ლარებში, მაგალითად 50. 0 ნიშნავს: ყველაფერზე მკითხე."
      : limitT > budgetT ? "ავტოლიმიტი ბიუჯეტზე მეტი ვერ იქნება."
      : !(hoursN >= 1 && hoursN <= MAX_HOURS) ? `ვადა ჩაწერე საათებში, 1-დან ${MAX_HOURS}-მდე (30 დღე).`
      : !categories.length && !anyCategory ? "აირჩიე ერთი კატეგორია მაინც, ან მონიშნე „ნებისმიერი კატეგორია“."
      : !merchants.length ? "აირჩიე ერთი მაღაზია მაინც."
      : !methods.length ? "აირჩიე გადახდის ერთი მეთოდი მაინც."
      : !address ? "აირჩიე, სად მოგიტანონ."
      : null;
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    try {
      const agents = await api.get<Agent[]>("/agents");
      const agent = agentKid ? agents.find((a) => a.kid === agentKid) : agents.find((a) => a.name === "mandaturi-agent") ?? agents[0];
      if (!agent) throw new Error("აგენტი ჯერ არ ჩართულა. სცადე რამდენიმე წამში.");
      const now = nowSeconds();
      const claims = {
        mandate_id: randomId("m-"),
        user_id: USER_ID,
        cnf: { jwk: agent.jwk },
        task: task.trim(),
        currency: "GEL",
        budget_total: budgetT,
        auto_limit_per_purchase: limitT,
        allowed_categories: anyCategory ? [] : categories,
        ...(anyCategory ? { any_category: true } : {}),
        allowed_merchants: merchants,
        allowed_payment_methods: methods,
        credit_requires_human: creditHuman,
        // a copy of the address, signed: the bank gives it to the shop, and only it
        delivery: toDelivery(address!),
        // starts a few minutes back, so a slightly fast clock on this device does not matter
        nbf: now - 300,
        exp: now + Math.round(hoursN * 3600),
      };
      const token = await signer.sign(claims, "mandaturi-open+jwt");
      onCreated(await api.post<MandateView>("/mandates", requestId ? { token, request_id: requestId } : { token }));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  const hoursN = Number(hours.replace(",", "."));
  const shopNames = merchants.map((m) => MERCHANTS[m] ?? m).join(", ");
  const scopeText = anyCategory ? "ნებისმიერი რამ" : categories.map((k) => CATEGORIES[k] ?? k).join(", ");
  const ready = task.trim() && budgetT > 0 && limitT >= 0 && limitT <= budgetT && merchants.length > 0 && (anyCategory || categories.length > 0) && !!address;

  return (
    <form onSubmit={submit} className="space-y-4">
      <div>
        <p className="mb-1.5 px-1 text-xs font-semibold text-muted">ახალი მანდატი · აგენტი თავად ირჩევს, შენ ზღვრებს უდგენ</p>
        <label className="block rounded-2xl border-2 border-ink bg-paper px-4 py-3">
          <span className="block text-xs text-muted">დავალება აგენტს</span>
          <textarea
            value={task}
            onChange={(e) => setTask(e.target.value)}
            rows={2}
            maxLength={500}
            className="mt-0.5 w-full resize-none bg-transparent text-[17px] font-semibold leading-snug outline-none placeholder:font-normal placeholder:text-faint"
            placeholder="მაგ.: სასკოლო წიგნები, 100 ლარამდე"
          />
        </label>
        <div className="mt-2"><SuggestionNote suggestion={suggestion} busy={suggesting} applied={!touched.current.scope} /></div>
      </div>

      <Section icon={<Wallet size={I} />} title="რამდენის დახარჯვა შეუძლია">
        <div className="grid grid-cols-2 gap-3">
          <Money label="სულ, ბიუჯეტი">
            <input aria-label="ბიუჯეტი, ₾" inputMode="decimal" value={budget} onChange={(e) => { touched.current.budget = true; setBudget(e.target.value); }} className={amount} />
          </Money>
          <Money label="უკითხავად, ერთ შესყიდვაზე">
            <input aria-label="ავტოლიმიტი, ₾" inputMode="decimal" value={limit} onChange={(e) => { touched.current.budget = true; setLimit(e.target.value); }} className={amount} />
          </Money>
        </div>
        <p className="mt-3 flex items-start gap-2 rounded-xl bg-ask-tint px-3 py-2 text-[13px] text-ask-text">
          <PauseCircle size={18} className="mt-0.5 shrink-0" aria-hidden />
          <span>{limitT >= 0 ? gel(limitT) : "ლიმიტზე"}-ზე მეტ კალათას ჯერ შენ გაჩვენებ: <span className="font-semibold">მხოლოდ ჩემი დასტურით</span>.</span>
        </p>
      </Section>

      <Section icon={<Tag size={I} />} title="რისი ყიდვა შეუძლია">
        {anyCategory ? (
          <p className="rounded-xl bg-ask-tint px-3 py-2 text-[13px] font-semibold text-ask-text">
            ნებისმიერი კატეგორია. არჩეულ მაღაზიებში ყველაფრის ყიდვა შეუძლია, ზღვარს მხოლოდ ბიუჯეტი და ავტოლიმიტი სვამს.
          </p>
        ) : (
          <>
            <div className="flex flex-wrap gap-1.5">
              {categories.map((k) => (
                <Chip key={k} label={CATEGORIES[k] ?? k} on onChange={() => byHand(setCategories)(categories.filter((x) => x !== k))} />
              ))}
              {!categories.length && <p className="text-[13px] text-muted">კატეგორია ჯერ არ არის არჩეული.</p>}
            </div>
            <button
              type="button"
              onClick={() => setShowAll(!showAll)}
              aria-expanded={showAll}
              className="mt-2.5 flex items-center gap-1 text-[13px] font-semibold text-ink"
            >
              {showAll ? "დამალე სია" : "სხვა კატეგორია"}
              <CaretDown size={14} weight="bold" className={showAll ? "rotate-180" : ""} />
            </button>
            {showAll && (
              <div className="mt-2 space-y-3 rounded-xl bg-stone p-3">
                {CATEGORY_GROUPS.map((g) => (
                  <div key={g.name}>
                    <p className="mb-1 text-xs text-faint">{g.name}</p>
                    <div className="flex flex-wrap gap-1.5">
                      {g.ids.map((k) => (
                        <Chip key={k} label={CATEGORIES[k]} on={categories.includes(k)} quiet
                              onChange={(on) => byHand(setCategories)(toggleIn(categories, k, on))} />
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </>
        )}
        <label className="mt-3 flex items-center gap-2 text-[13px] text-muted">
          <input type="checkbox" checked={anyCategory} onChange={(e) => byHand(setAnyCategory)(e.target.checked)}
                 className="size-4 accent-[var(--color-ink)]" />
          ნებისმიერი კატეგორია
        </label>
      </Section>

      <Section icon={<Storefront size={I} />} title="რომელ მაღაზიებში">
        {([
          ["საქართველო", Object.keys(MERCHANTS).filter((k) => SHOP_COUNTRY[k] === "GE")],
          ["საზღვარგარეთ", Object.keys(MERCHANTS).filter((k) => SHOP_COUNTRY[k] && SHOP_COUNTRY[k] !== "GE")],
          ["სატესტო მაღაზიები", TEST_SHOPS],
        ] as [string, string[]][]).filter(([, ids]) => ids.length > 0).map(([group, ids]) => (
          <div key={group} className="mb-3 last:mb-0">
            <p className="mb-1 text-xs text-faint">{group}</p>
            <div className="flex flex-wrap gap-1.5">
              {ids.map((k) => (
                <Chip key={k} label={MERCHANTS[k] ?? k} on={merchants.includes(k)} onChange={(on) => byHand(setMerchants)(toggleIn(merchants, k, on))} />
              ))}
            </div>
          </div>
        ))}
      </Section>

      <Section icon={<Lock size={I} />} title="როგორ გადაიხადოს">
        <div className="flex flex-wrap items-center gap-1.5">
          {Object.entries(METHODS).map(([k, v]) => (
            <Chip key={k} label={v} on={methods.includes(k)} onChange={(on) => setMethods(toggleIn(methods, k, on))} />
          ))}
        </div>
        <label className="mt-3 flex items-center gap-2 text-[13px] font-semibold text-ask-text">
          <input type="checkbox" checked={creditHuman} onChange={(e) => setCreditHuman(e.target.checked)} className="size-4 accent-[var(--color-ink)]" />
          განვადება ყოველთვის ჩემი დასტურით
        </label>
      </Section>

      <Section icon={<MapPin size={I} />} title="სად მოგიტანონ">
        <AddressPicker value={address} onChange={setAddress} />
      </Section>

      <Section icon={<CalendarBlank size={I} />} title="რამდენ ხანს მოქმედებს">
        <div className="flex flex-wrap items-center gap-1.5">
          {DURATIONS.map(([h, label]) => (
            <Chip key={h} label={label} on={hoursN === h} onChange={() => setHours(String(h))} />
          ))}
          <label className="ml-1 flex items-center gap-1.5 text-[13px] text-muted">
            ან
            <input aria-label="ვადა, საათი" inputMode="numeric" value={hours} onChange={(e) => setHours(e.target.value)}
                   className="w-16 rounded-lg border border-line bg-paper px-2 py-1 text-[14px] font-semibold num focus:border-ink" />
            საათი
          </label>
        </div>
      </Section>

      {ready && (
        <div className="flex gap-2.5 rounded-2xl bg-allow-tint p-4 text-[13px] leading-relaxed text-allow-text">
          <ShieldCheck size={20} className="mt-0.5 shrink-0" aria-hidden />
          <p>
            <span className="font-semibold">რას აწერ ხელს. </span>
            აგენტი თავად აირჩევს და იყიდის: {scopeText} (მაღაზია: {shopNames}), სულ არაუმეტეს {gel(budgetT)}-ისა.
            {" "}{gel(limitT)}-ზე მეტ კალათაზე დაგეკითხება.{address ? ` მიწოდება: ${address.label}, ${address.city}.` : ""} ამის გარეთ ვერაფერს იყიდის.
          </p>
        </div>
      )}

      <div className="sticky bottom-[76px] z-[5] rounded-2xl bg-paper p-3 shadow-[0_-2px_16px_rgba(20,33,61,0.10)] lg:bottom-4">
        {error && (
          <p role="alert" className="mb-2 flex gap-2 rounded-xl bg-block-tint px-3 py-2 text-[13px] text-block-text">
            <WarningCircle size={18} weight="bold" className="mt-0.5 shrink-0" />
            {error}
          </p>
        )}
        <div className="flex items-center gap-3">
          <div className="min-w-0 flex-1">
            <p className="truncate text-xs text-muted">ბიუჯეტი · {gel(limitT >= 0 ? limitT : 0)}-მდე უკითხავად</p>
            <p className="text-[18px] leading-tight font-bold num">{budgetT > 0 ? gel(budgetT) : "—"}</p>
          </div>
          <button type="submit" disabled={busy}
                  className="shrink-0 rounded-xl bg-ink px-5 py-3 text-[15px] font-semibold text-white hover:bg-ink-2 disabled:opacity-60">
            {busy ? "ხელს ვაწერ…" : "ხელმოწერა და გააქტიურება"}
          </button>
        </div>
      </div>
    </form>
  );
}
