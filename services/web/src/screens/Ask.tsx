import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Check, MagnifyingGlass, ShieldCheck, ShieldWarning, Storefront, WarningCircle } from "@phosphor-icons/react";
import { Card, Screen, Thumb, TopBar } from "../components/ui";
import { api, ApiError, type Agent, type Candidate, type MandateView, type ShoppingOptions } from "../lib/api";
import { nowSeconds, randomId } from "../lib/crypto";
import { optionsText } from "../lib/derive";
import { USER_ID, go, type Signer } from "../lib/hooks";
import { MERCHANTS, RULES, amountInText, gel, toTetri, why } from "../lib/text";

const keyOf = (c: { merchant: string; sku: string }) => `${c.merchant}/${c.sku}`;

function Pill({ on, children, onClick }: { on: boolean; children: ReactNode; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={on}
      className={`rounded-full px-3.5 py-1.5 text-[14px] font-medium transition-colors ${on ? "bg-ink text-white" : "bg-stone text-ink hover:bg-line"}`}
    >
      {children}
    </button>
  );
}

function Question({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <p className="mb-1.5 text-[14px] font-semibold">{label}</p>
      <div className="flex flex-wrap gap-1.5">{children}</div>
    </div>
  );
}

/**
 * The buyer's first screen after typing a request. The agent asks only what it cannot know
 * (a size, a price ceiling), shows which shops it checked and what it found, and the buyer picks.
 * What they sign is the permission for exactly those items, written out in one sentence.
 */
export function Ask({ signer, task: initial, onCreated }: { signer: Signer | null; task?: string; onCreated: (m: MandateView) => void }) {
  const [task, setTask] = useState(initial ?? "");
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [maxPrice, setMaxPrice] = useState<number | null>(() => {
    const lari = amountInText(initial ?? "");
    return lari ? Math.round(lari * 100) : null;
  });
  const [data, setData] = useState<ShoppingOptions | null>(null);
  const [loading, setLoading] = useState(false);
  const [picked, setPicked] = useState<Record<string, string | null>>({}); // part -> candidate key, by the buyer's hand
  const [mode, setMode] = useState<"now" | "watch">("now");
  const [target, setTarget] = useState("");
  const [days, setDays] = useState(3);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const latest = useRef(0);

  useEffect(() => {
    const text = task.trim();
    const n = ++latest.current;
    if (!text) {
      setData(null);
      return;
    }
    setLoading(true);
    const t = setTimeout(async () => {
      try {
        const out = await api.post<ShoppingOptions>("/shopping/options", { task: text, answers, max_price: maxPrice });
        if (n === latest.current) setData(out);
      } catch {
        if (n === latest.current) setData(null);
      } finally {
        if (n === latest.current) setLoading(false);
      }
    }, 300);
    return () => clearTimeout(t);
  }, [task, answers, maxPrice]);

  // what is chosen for each part: the buyer's pick if it still fits, else control's recommendation
  const chosen = useMemo(() => {
    const out: Candidate[] = [];
    for (const p of data?.parts ?? []) {
      const byHand = picked[p.part];
      const c =
        p.candidates.find((x) => keyOf(x) === byHand && x.fits) ??
        (byHand === undefined && p.recommended ? p.candidates.find((x) => keyOf(x) === keyOf(p.recommended!)) : undefined);
      if (c) out.push(c);
    }
    return out;
  }, [data, picked]);

  const missing = [...new Set(chosen.flatMap((c) => c.variants.map((v) => v.name)).filter((name) => !answers[name]))];
  const total = chosen.reduce((n, c) => n + c.unit_price, 0);
  const targetT = toTetri(target);
  const canWatch = chosen.length === 1;
  const watching = mode === "watch" && canWatch;
  const seen = (data?.shops ?? []).reduce((n, s) => n + s.seen, 0);
  const fitting = new Set((data?.parts ?? []).flatMap((p) => p.candidates.filter((c) => c.fits).map(keyOf))).size;
  const shopNames = [...new Set(chosen.map((c) => MERCHANTS[c.merchant] ?? c.merchant))].join(", ");
  const itemsLine = chosen.map((c) => `${c.title}${optionsText(optionsFor(c))}`).join(", ");

  function optionsFor(c: Candidate): Record<string, string> {
    return Object.fromEntries(c.variants.filter((v) => answers[v.name]).map((v) => [v.name, answers[v.name]]));
  }

  function startWatch() {
    setMode("watch");
    if (!target && chosen[0]) setTarget(String(Math.floor((chosen[0].unit_price * 0.9) / 100)));
  }

  async function sign() {
    if (!signer) return;
    setError(null);
    const problem =
      !chosen.length ? "ჯერ აირჩიე, რა ვიყიდო."
      : missing.length ? `აირჩიე: ${missing.join(", ")}.`
      : watching && !(targetT > 0) ? "ჩაწერე ფასი ლარებში, რომელზეც ვიყიდო."
      : watching && targetT >= chosen[0].unit_price ? `ახლა უკვე ${gel(chosen[0].unit_price)} ღირს. ჩაწერე ნაკლები, ან იყიდე ახლავე.`
      : null;
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    try {
      const agents = await api.get<Agent[]>("/agents");
      const agent = agents.find((a) => a.name === "mandaturi-agent") ?? agents[0];
      if (!agent) throw new Error("აგენტი ჯერ არ ჩართულა. სცადე რამდენიმე წამში.");
      const items = chosen.map((c) => ({
        merchant: c.merchant, sku: c.sku, title: c.title, options: optionsFor(c), quantity: 1,
        max_unit_price: watching ? targetT : c.unit_price,
      }));
      const budget = items.reduce((n, i) => n + i.max_unit_price, 0);
      const now = nowSeconds();
      const claims = {
        mandate_id: randomId("m-"),
        user_id: USER_ID,
        cnf: { jwk: agent.jwk },
        task: task.trim(),
        currency: "GEL",
        budget_total: budget,
        // the buyer has just seen and chosen these items at these prices: nothing more to ask
        auto_limit_per_purchase: budget,
        allowed_categories: [...new Set(chosen.map((c) => c.category))],
        allowed_merchants: [...new Set(chosen.map((c) => c.merchant))],
        allowed_payment_methods: ["card"],
        credit_requires_human: true,
        items,
        wait_for_price: watching,
        nbf: now - 300,
        exp: now + (watching ? days * 86400 : 3600),
      };
      const token = await signer.sign(claims, "mandaturi-open+jwt");
      onCreated(await api.post<MandateView>("/mandates", { token }));
    } catch (e) {
      setError(e instanceof ApiError ? why(e.code, e.message) : e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const step = !data || data.parts.length === 0 ? 0 : missing.length > 0 || chosen.length === 0 ? 1 : 2;
  const recommendedKeys = new Set((data?.parts ?? []).map((p) => (p.recommended ? keyOf(p.recommended) : "")));

  return (
    <Screen>
      <TopBar title="რა გიყიდო?" back={() => go("home")} />
      <div className="space-y-4">
        <label className="flex items-center gap-3 rounded-2xl border-2 border-ink bg-paper px-4 py-3">
          <MagnifyingGlass size={20} className="shrink-0 text-ink" aria-hidden />
          <input
            value={task}
            onChange={(e) => { setTask(e.target.value); setPicked({}); }}
            maxLength={500}
            aria-label="შენი თხოვნა"
            placeholder="მაგ.: კედები, 150 ლარამდე"
            className="min-w-0 flex-1 bg-transparent text-[17px] font-semibold outline-none placeholder:font-normal placeholder:text-faint"
          />
          {loading && <span className="size-4 shrink-0 animate-spin rounded-full border-2 border-line border-t-ink" aria-label="ვეძებ" />}
        </label>

        <ol className="flex items-center gap-2 px-1 text-xs font-semibold" aria-label="ნაბიჯები">
          {["დააზუსტე", "აირჩიე", "ხელი მოაწერე"].map((name, n) => (
            <li key={name} className={`flex items-center gap-2 ${n <= step ? "text-ink" : "text-faint"}`}>
              <span className={`flex size-5 items-center justify-center rounded-full text-[11px] ${n < step ? "bg-allow text-white" : n === step ? "bg-ink text-white" : "bg-line text-faint"}`}>
                {n < step ? <Check size={12} weight="bold" /> : n + 1}
              </span>
              {name}
              {n < 2 && <span className="h-px w-5 bg-line" aria-hidden />}
            </li>
          ))}
        </ol>

        {data && (data.questions.length > 0 || data.price_choices.length > 1) && (
          <Card className="space-y-4">
            {data.questions.map((q) => (
              <Question key={q.id} label={`რა ${q.label}?`}>
                {q.choices.map((c) => (
                  <Pill key={c} on={answers[q.id] === c} onClick={() => setAnswers((a) => (a[q.id] === c ? Object.fromEntries(Object.entries(a).filter(([k]) => k !== q.id)) : { ...a, [q.id]: c }))}>
                    {c}
                  </Pill>
                ))}
              </Question>
            ))}
            {data.price_choices.length > 1 && (
              <Question label="რამდენამდე?">
                {data.price_choices.map((p) => (
                  <Pill key={p} on={maxPrice === p} onClick={() => setMaxPrice(maxPrice === p ? null : p)}>{gel(p)}</Pill>
                ))}
                <Pill on={maxPrice === null} onClick={() => setMaxPrice(null)}>სულ ერთია</Pill>
              </Question>
            )}
          </Card>
        )}

        {data && data.parts.length > 0 && (
          <section className="space-y-3">
            <div>
              <p className="mb-1.5 px-1 text-xs font-semibold text-muted">
                {data.shops.length} მაღაზია შევამოწმე · {seen} პროდუქტი ვნახე · {fitting} გერგება
              </p>
              <ul className="flex flex-wrap gap-1.5">
                {data.shops.map((s) => (
                  <li key={s.merchant}
                      className={`flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs ${s.matched > 0 ? "bg-paper font-semibold text-ink" : "text-faint"}`}>
                    <Storefront size={14} aria-hidden />
                    {MERCHANTS[s.merchant] ?? s.merchant}
                    <span className={`num ${s.matched > 0 ? "rounded-full bg-allow-tint px-1.5 text-allow-text" : ""}`}>{s.ok ? s.matched : "ვერ გავხსენი"}</span>
                  </li>
                ))}
              </ul>
            </div>

            {data.parts.map((p) => (
              <div key={p.part}>
                {data.parts.length > 1 && <h2 className="mb-1.5 px-1 text-[15px] font-semibold">{p.part}</h2>}
                {p.candidates.length === 0 && (
                  <p className="rounded-2xl bg-paper px-4 py-3 text-[13px] text-muted">„{p.part}“ ვერცერთ მაღაზიაში ვერ ვიპოვე.</p>
                )}
                {p.ambiguous && p.candidates.length > 0 && (
                  <p className="mb-1.5 px-1 text-[13px] font-semibold text-ask-text">რომელი? აირჩიე ერთი, ან დაწერე უფრო ზუსტად.</p>
                )}
                <ul className="space-y-2">
                  {p.candidates.map((c) => {
                    const on = chosen.some((x) => keyOf(x) === keyOf(c));
                    return (
                      <li key={keyOf(c)}>
                        <button
                          type="button"
                          disabled={!c.fits}
                          aria-pressed={on}
                          onClick={() => setPicked((x) => ({ ...x, [p.part]: on ? null : keyOf(c) }))}
                          className={`flex w-full items-center gap-3 rounded-2xl border-2 bg-paper p-3 text-left transition-colors ${on ? "border-ink" : "border-transparent"} ${c.fits ? "hover:border-line" : "opacity-55"}`}
                        >
                          <Thumb category={c.category} size={56} />
                          <span className="min-w-0 flex-1">
                            <span className="flex flex-wrap items-center gap-x-2">
                              <span className="text-[15px] font-semibold">{c.title}{on ? optionsText(optionsFor(c)) : ""}</span>
                              {c.fits && recommendedKeys.has(keyOf(c)) && (
                                <span className="rounded-full bg-allow-tint px-2 py-0.5 text-[11px] font-semibold text-allow-text">გირჩევ</span>
                              )}
                            </span>
                            <span className="block truncate text-xs text-muted">{MERCHANTS[c.merchant] ?? c.merchant}{c.description ? ` · ${c.description}` : ""}</span>
                            {!c.fits && <span className="block text-xs font-semibold text-block-text">არ გერგება: {c.note}</span>}
                          </span>
                          <span className="shrink-0 text-right">
                            <span className="block text-[16px] font-bold num">{gel(c.unit_price)}</span>
                            <span className={`ml-auto mt-1 flex size-5 items-center justify-center rounded-full border-2 ${on ? "border-ink bg-ink text-white" : "border-line"}`} aria-hidden>
                              {on && <Check size={12} weight="bold" />}
                            </span>
                          </span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </div>
            ))}

            {data.blocked.length > 0 && (
              <details className="rounded-2xl bg-paper px-4 py-3 text-[13px] text-muted">
                <summary className="flex cursor-pointer list-none items-center gap-2 font-semibold text-ink">
                  <ShieldWarning size={18} className="shrink-0 text-block" aria-hidden />
                  {data.blocked.length} პროდუქტი არ გაჩვენე
                  <span className="ml-auto text-xs font-normal text-faint">რატომ?</span>
                </summary>
                <p className="mt-2 leading-relaxed">აღწერაში აგენტისთვის ჩამალული ბრძანება ან საეჭვო ტექსტი იყო:</p>
                <ul className="mt-1 list-disc space-y-0.5 pl-5">
                  {data.blocked.map((b) => (
                    <li key={`${b.merchant}/${b.sku}`}>{b.title ?? b.sku ?? "პროდუქტი"} · {b.rules.map((r) => RULES[r] ?? r).join(", ")}</li>
                  ))}
                </ul>
              </details>
            )}
          </section>
        )}

        {chosen.length > 0 && (
          <Card className="space-y-3">
            <div className="grid grid-cols-2 gap-1.5 rounded-xl bg-stone p-1">
              <button type="button" onClick={() => setMode("now")} aria-pressed={!watching}
                      className={`rounded-lg px-2 py-2 text-[13px] font-semibold ${!watching ? "bg-paper text-ink" : "text-muted"}`}>
                ახლავე იყიდე
              </button>
              <button type="button" onClick={startWatch} disabled={!canWatch} aria-pressed={watching}
                      className={`rounded-lg px-2 py-2 text-[13px] font-semibold disabled:opacity-40 ${watching ? "bg-paper text-ink" : "text-muted"}`}>
                იყიდე, როცა გაიაფდება
              </button>
            </div>
            {!canWatch && <p className="text-xs text-faint">ფასს ერთ ნივთზე დაველოდები. ორი ნივთისთვის შეუკვეთე ცალ-ცალკე.</p>}
            {watching && (
              <div className="space-y-3">
                <label className="flex items-center gap-2 text-[14px]">
                  <span>იყიდე, თუ გახდება</span>
                  <input aria-label="სასურველი ფასი, ₾" inputMode="decimal" value={target} onChange={(e) => setTarget(e.target.value)}
                         className="w-20 rounded-lg border border-line bg-paper px-2 py-1 text-base font-semibold num focus:border-ink" />
                  <span>₾ ან ნაკლები</span>
                </label>
                <Question label="რამდენ ხანს დაველოდო?">
                  {[1, 3, 7].map((d) => <Pill key={d} on={days === d} onClick={() => setDays(d)}>{d} დღე</Pill>)}
                </Question>
              </div>
            )}
            <div className="flex gap-2.5 rounded-xl bg-allow-tint p-3 text-[13px] leading-relaxed text-allow-text">
              <ShieldCheck size={20} className="mt-0.5 shrink-0" aria-hidden />
              <p>
                <span className="font-semibold">რას აწერ ხელს. </span>
                აგენტს შეუძლია იყიდოს მხოლოდ: {itemsLine} (მაღაზია: {shopNames}),{" "}
                {watching ? <>თუ ფასი {targetT > 0 ? gel(targetT) : "…"} ან ნაკლები გახდება, {days} დღის განმავლობაში.</> : <>არაუმეტეს {gel(total)}-ად, ერთი საათის განმავლობაში.</>}{" "}
                სხვა ნივთს, სხვა ზომას ან უფრო ძვირად ვერ იყიდის.
              </p>
            </div>
          </Card>
        )}

        {data && data.parts.length > 0 && (
          <button type="button" onClick={() => go("new", task.trim() || undefined)} className="mx-auto block text-[13px] font-semibold text-muted underline">
            არჩევანი აგენტს მივანდო, ბიუჯეტისა და კატეგორიის ფარგლებში
          </button>
        )}
      </div>

      {data && data.parts.length > 0 && (
        <div className="sticky bottom-[76px] z-[5] mt-4 rounded-2xl bg-paper p-3 shadow-[0_-2px_16px_rgba(20,33,61,0.10)] lg:bottom-4">
          {error && (
            <p role="alert" className="mb-2 flex gap-2 rounded-xl bg-block-tint px-3 py-2 text-[13px] text-block-text">
              <WarningCircle size={18} weight="bold" className="mt-0.5 shrink-0" />
              {error}
            </p>
          )}
          <div className="flex items-center gap-3">
            <div className="min-w-0 flex-1">
              <p className="truncate text-xs text-muted">
                {chosen.length === 0 ? "ჯერ არაფერია არჩეული" : missing.length ? `აირჩიე ${missing.join(", ")}` : itemsLine}
              </p>
              <p className="text-[18px] leading-tight font-bold num">{chosen.length ? gel(watching && targetT > 0 ? targetT : total) : "—"}</p>
            </div>
            <button onClick={sign} disabled={busy || !signer || chosen.length === 0}
                    className="shrink-0 rounded-xl bg-ink px-5 py-3 text-[15px] font-semibold text-white hover:bg-ink-2 disabled:opacity-40">
              {busy ? "ხელს ვაწერ…" : watching ? "ხელი მოაწერე და დაელოდე" : "ხელი მოაწერე და იყიდე"}
            </button>
          </div>
        </div>
      )}
    </Screen>
  );
}
