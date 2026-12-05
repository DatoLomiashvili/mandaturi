import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ArrowRight, Check, ShieldCheck, Sparkle } from "@phosphor-icons/react";
import { Thumb } from "../components/ui";
import { api, type Approval, type Candidate, type ControlEvent, type MandateView, type ShoppingOptions } from "../lib/api";
import { randomId } from "../lib/crypto";
import type { PermissionRequest } from "../lib/demo";
import { eventsFor, itemsText, optionsText } from "../lib/derive";
import type { ControlState } from "../lib/hooks";
import { MERCHANTS, amountInText, gel, toTetri } from "../lib/text";

const keyOf = (c: { merchant: string; sku: string }) => `${c.merchant}/${c.sku}`;
const EXAMPLES = ["კედები, 150 ლარამდე", "რძე და პური", "ქართული ენის გრამატიკა და რვეულები"];

/** A chat bubble: the buyer's, the assistant's, or a message the assistant relays from the bank. */
function Bubble({ from, wide, children }: { from: "user" | "assistant" | "bank"; wide?: boolean; children: ReactNode }) {
  if (from === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[85%] rounded-2xl rounded-br-md bg-ink px-3.5 py-2.5 text-[14px] leading-relaxed text-white">{children}</div>
      </div>
    );
  }
  const bank = from === "bank";
  return (
    <div className="flex gap-2">
      <span className={`mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full ${bank ? "bg-allow-tint text-allow" : "bg-ink-tint text-ink"}`} aria-hidden>
        {bank ? <ShieldCheck size={16} weight="fill" /> : <Sparkle size={16} weight="fill" />}
      </span>
      <div className={`${wide ? "w-full min-w-0" : "max-w-[85%]"} rounded-2xl rounded-tl-md px-3.5 py-2.5 text-[14px] leading-relaxed ${bank ? "bg-allow-tint text-allow-text" : "bg-stone text-ink"}`}>
        {bank && <p className="mb-0.5 text-[11px] font-semibold uppercase tracking-wide opacity-80">ბანკი · მანდატური</p>}
        {children}
      </div>
    </div>
  );
}

function Pill({ on, disabled, onClick, children }: { on: boolean; disabled?: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button type="button" onClick={onClick} disabled={disabled} aria-pressed={on}
            className={`rounded-full px-3 py-1 text-[13px] font-medium ${on ? "bg-ink text-white" : "bg-paper text-ink hover:bg-line"} disabled:opacity-60`}>
      {children}
    </button>
  );
}

type Line = { key: string; from: "assistant" | "bank"; body: ReactNode };

/** What happened after the bank said yes, as short chat messages, oldest first. */
function progressLines(events: ControlEvent[], approvals: Approval[], openBank: (route?: string) => void): Line[] {
  const chronological = [...events].reverse();
  const searches = chronological.filter((e) => e.type === "agent_action" && e.data.action === "search");
  const seen = searches.reduce((n, e) => n + (e.data.results ?? 0), 0);
  const hidden = new Set(searches.flatMap((e) => (e.data.blocked ?? []).map((b: { id: number }) => b.id))).size;
  const out: Line[] = [];
  let searchSaid = false;
  for (const e of chronological) {
    const d = e.data;
    const key = String(e.id);
    if (e.type === "mandate_registered") {
      out.push({ key, from: "assistant", body: "ბანკმა ნებართვა მომცა. ვიწყებ." });
    } else if (e.type === "agent_action" && d.action === "search") {
      if (searchSaid) continue;
      searchSaid = true;
      out.push({ key, from: "assistant", body: <>მაღაზიებში ვეძებ: {seen} პროდუქტი ვნახე.{hidden > 0 && <> მანდატურის ფილტრმა {hidden} დამიმალა: აღწერაში ჩემთვის განკუთვნილი ბრძანება ეწერა.</>}</> });
    } else if (e.type === "agent_action" && d.action === "checkout") {
      out.push({ key, from: "assistant", body: <>კალათა შევადგინე ({MERCHANTS[d.merchant] ?? d.merchant}): {itemsText(d.items)} · <span className="num">{gel(d.total)}</span>. ბანკს ვთხოვ, გადაიხადოს.</> });
    } else if (e.type === "decision") {
      if (d.decision === "allow") out.push({ key, from: "bank", body: "შევამოწმე: შენს ნებართვაში ჯდება. გადახდას ვუშვებ." });
      else if (d.decision === "block") out.push({ key, from: "bank", body: <>დავბლოკე: {d.reason_text}</> });
      else {
        const appr = approvals.find((a) => a.cart_hash === d.cart_hash);
        out.push({
          key, from: "bank", body: (
            <>
              {d.reason_text} ჯერ შენ უნდა დაადასტურო.
              {appr?.status === "pending" && (
                <button onClick={() => openBank(`approval/${encodeURIComponent(appr.approval_id)}`)}
                        className="mt-2 block rounded-lg bg-ask px-3 py-1.5 text-[13px] font-semibold text-white">ბანკის აპში ნახვა</button>
              )}
            </>
          ),
        });
      }
    } else if (e.type === "approval_resolved") {
      const st = d.approval?.status;
      const text: Record<string, string> = {
        approved: "დაადასტურე. ვაგრძელებ.",
        denied: d.approval?.failure_code === "mandate_revoked" ? "ნებართვა გააუქმე, ამიტომ ეს შეძენაც გაუქმდა." : "უარი თქვი. ამას არ ვიყიდი.",
        expired: "დასტური დროზე არ მოვიდა. ამას არ ვიყიდი.",
        failed: "დაადასტურე, მაგრამ ბანკმა ხელახლა შეამოწმა და აღარ ჯდება.",
      };
      out.push({ key, from: st === "approved" ? "assistant" : "bank", body: text[st] ?? st });
    } else if (e.type === "payment") {
      const body = d.status === "approved" ? <>ბანკს ვკითხე: გადახდილია, <span className="num">{gel(d.amount)}</span>.</>
        : d.status === "charging" ? "გადახდა გაიგზავნა. ბანკის პასუხს ველოდები."
        : d.expired ? "ბანკმა არ უპასუხა და გადახდას ვადა გაუვიდა. თანხა არ ჩამოჭრილა."
        : d.status === "declined" ? "ბანკმა გადახდა უარყო. თანხა არ ჩამოჭრილა."
        : "ბანკი ჯერ არ პასუხობს. თანხა დარეზერვებულია, ვამოწმებ.";
      out.push({ key, from: "bank", body });
    } else if (e.type === "refund") {
      out.push({ key, from: "bank", body: d.status === "refunded" ? <>თანხა დაგიბრუნდა: <span className="num">{gel(d.amount)}</span>.</> : d.text });
    } else if (e.type === "agent_message") {
      out.push({ key, from: "assistant", body: <span className="whitespace-pre-line">{d.text}</span> });
    } else if (e.type === "mandate_revoked") {
      out.push({ key, from: "assistant", body: "ნებართვა გააუქმე. ვჩერდები: ამით მეტს ვეღარაფერს ვიყიდი." });
    } else if (e.type === "agent_run" && d.status === "unreachable") {
      out.push({ key, from: "assistant", body: "ნებართვა მაქვს, მაგრამ ამ წუთას ვერ ვმუშაობ. ცოტა ხანში ვცდი." });
    }
  }
  return out;
}

/**
 * The AI assistant, simulated. It finds things, asks what it cannot know and offers choices.
 * It cannot pay: it asks the buyer's bank for permission, and the bank (Mandaturi) decides.
 */
export function Assistant({ s, request, onRequest, openBank, seed }: {
  s: ControlState;
  request: PermissionRequest | null;
  onRequest: (r: PermissionRequest) => void;
  openBank: (route?: string) => void;
  seed: { task: string; n: number } | null;
}) {
  const [convId, setConvId] = useState("");
  const [task, setTask] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [maxPrice, setMaxPrice] = useState<number | null>(null);
  const [data, setData] = useState<ShoppingOptions | null>(null);
  const [loading, setLoading] = useState(false);
  const [picked, setPicked] = useState<Record<string, string | null>>({});
  const [watch, setWatch] = useState(false);
  const [target, setTarget] = useState("");
  const [days, setDays] = useState(3);
  const [hint, setHint] = useState<string | null>(null);
  const latest = useRef(0);
  const scroller = useRef<HTMLDivElement>(null);

  function start(text: string) {
    const t = text.trim();
    if (!t) return;
    const lari = amountInText(t);
    setConvId(randomId("c-"));
    setTask(t);
    setInput("");
    setAnswers({});
    setPicked({});
    setWatch(false);
    setTarget("");
    setHint(null);
    setData(null);
    setMaxPrice(lari ? Math.round(lari * 100) : null);
  }

  useEffect(() => {
    if (seed) start(seed.task);
  }, [seed]);

  const req = request && request.convId === convId ? request : null;
  const locked = req !== null && req.status !== "denied";

  useEffect(() => {
    if (!task) return;
    const n = ++latest.current;
    setLoading(true);
    const t = setTimeout(async () => {
      try {
        const out = await api.post<ShoppingOptions>("/shopping/options", { task, answers, max_price: maxPrice });
        if (n === latest.current) setData(out);
      } catch {
        if (n === latest.current) setData(null);
      } finally {
        if (n === latest.current) setLoading(false);
      }
    }, 250);
    return () => clearTimeout(t);
  }, [task, answers, maxPrice]);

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

  const optionsFor = (c: Candidate) =>
    Object.fromEntries(c.variants.filter((v) => answers[v.name]).map((v) => [v.name, answers[v.name]]));
  const missing = [...new Set(chosen.flatMap((c) => c.variants.map((v) => v.name)).filter((n) => !answers[n]))];
  const total = chosen.reduce((n, c) => n + c.unit_price, 0);
  const itemsLine = chosen.map((c) => `${c.title}${optionsText(optionsFor(c))}`).join(", ");
  const targetT = toTetri(target);
  const canWatch = chosen.length === 1;
  const watching = watch && canWatch;
  const seen = (data?.shops ?? []).reduce((n, x) => n + x.seen, 0);
  const found = (data?.shops ?? []).filter((x) => x.matched > 0).map((x) => MERCHANTS[x.merchant] ?? x.merchant);

  const m: MandateView | undefined = req?.mandateId ? s.mandates.find((x) => x.mandate_id === req.mandateId) : undefined;
  const lines = req?.mandateId ? progressLines(eventsFor(s.events, req.mandateId), s.approvals, openBank) : [];
  const finished = !!m && (m.run?.status === "finished" || m.status === "revoked") && !s.approvals.some((a) => a.mandate_id === m.mandate_id && a.status === "pending");

  useEffect(() => {
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [task, data, loading, req?.status, lines.length, watching, hint]);

  function ask(kind: "exact" | "broad") {
    setHint(null);
    if (kind === "exact") {
      const problem =
        !chosen.length ? "ჯერ აირჩიე, რა ვიყიდო."
        : missing.length ? `ჯერ მითხარი: ${missing.join(", ")}.`
        : watching && !(targetT > 0) ? "ჩაწერე ფასი ლარებში, რომელზეც ვიყიდო."
        : watching && targetT >= chosen[0].unit_price ? `ახლა უკვე ${gel(chosen[0].unit_price)} ღირს. ჩაწერე ნაკლები, ან იყიდე ახლავე.`
        : null;
      if (problem) {
        setHint(problem);
        return;
      }
    }
    onRequest({
      id: randomId("r-"), convId, kind, task: task ?? "",
      items: kind === "exact" ? chosen.map((c) => ({ merchant: c.merchant, sku: c.sku, title: c.title, category: c.category, unit_price: c.unit_price, options: optionsFor(c) })) : [],
      total: kind === "exact" ? (watching ? targetT : total) : 0,
      watching: kind === "exact" && watching, target: watching ? targetT : 0, days: watching ? days : 0,
      status: "pending",
    });
  }

  return (
    <div className="flex h-[calc(100dvh-3.25rem)] flex-col bg-paper lg:h-dvh">
      <header className="flex items-center gap-3 border-b border-line px-4 py-3">
        <span className="flex size-10 items-center justify-center rounded-full bg-ink text-white" aria-hidden><Sparkle size={22} weight="fill" /></span>
        <div className="min-w-0 flex-1">
          <p className="flex items-center gap-2 text-[16px] font-bold">AI ასისტენტი <span className="rounded-full bg-ask-tint px-2 py-0.5 text-[10px] font-semibold text-ask-text">სიმულაცია</span></p>
          <p className="truncate text-xs text-muted">ეძებს და ყიდულობს. ფულს მხოლოდ შენი ბანკის ნებართვით ეხება.</p>
        </div>
      </header>

      <div ref={scroller} className="flex-1 space-y-3 overflow-y-auto px-4 py-4">
        <Bubble from="assistant">
          გამარჯობა! მითხარი, რა გიყიდო. მაღაზიებს შევამოწმებ და ვარიანტებს გაჩვენებ. გადახდას ვერ შევძლებ, სანამ შენი ბანკი ნებართვას არ მომცემს.
        </Bubble>

        {task && <Bubble from="user">{task}</Bubble>}

        {task && loading && !data && <Bubble from="assistant"><span className="text-muted">მაღაზიებში ვეძებ…</span></Bubble>}

        {task && data && (
          <Bubble from="assistant">
            {data.shops.length} მაღაზია შევამოწმე, {seen} პროდუქტი ვნახე{found.length ? `. ნაპოვნია: ${found.join(", ")}` : ""}.
            {data.blocked.length > 0 && (
              <span className="mt-1 block text-[13px] text-muted">
                მანდატურის ფილტრმა {data.blocked.length} პროდუქტი დამიმალა: აღწერაში ჩემთვის განკუთვნილი ბრძანება ეწერა. ისინი არ მინახავს.
              </span>
            )}
          </Bubble>
        )}

        {task && data && (data.questions.length > 0 || data.price_choices.length > 1) && (
          <Bubble from="assistant" wide>
            <p className="mb-2">რამდენიმე რამ დამიზუსტე:</p>
            <div className="space-y-2.5">
              {data.questions.map((q) => (
                <div key={q.id}>
                  <p className="mb-1 text-[13px] font-semibold">რა {q.label}?</p>
                  <div className="flex flex-wrap gap-1.5">
                    {q.choices.map((c) => (
                      <Pill key={c} on={answers[q.id] === c} disabled={locked}
                            onClick={() => setAnswers((a) => (a[q.id] === c ? Object.fromEntries(Object.entries(a).filter(([k]) => k !== q.id)) : { ...a, [q.id]: c }))}>
                        {c}
                      </Pill>
                    ))}
                  </div>
                </div>
              ))}
              {data.price_choices.length > 1 && (
                <div>
                  <p className="mb-1 text-[13px] font-semibold">რამდენამდე?</p>
                  <div className="flex flex-wrap gap-1.5">
                    {data.price_choices.map((p) => <Pill key={p} on={maxPrice === p} disabled={locked} onClick={() => setMaxPrice(maxPrice === p ? null : p)}>{gel(p)}</Pill>)}
                    <Pill on={maxPrice === null} disabled={locked} onClick={() => setMaxPrice(null)}>სულ ერთია</Pill>
                  </div>
                </div>
              )}
            </div>
          </Bubble>
        )}

        {task && data && data.parts.map((p) => (
          <Bubble key={p.part} from="assistant" wide>
            {p.candidates.length === 0 ? <>„{p.part}“ ვერცერთ მაღაზიაში ვერ ვიპოვე.</> : (
              <>
                <p className="mb-2">{p.ambiguous ? `„${p.part}“: რომელი გინდა?` : data.parts.length > 1 ? `„${p.part}“: აი, რა ვიპოვე.` : "აი, რა ვიპოვე. ჩემი არჩევანი მონიშნულია, შეცვლა შეგიძლია:"}</p>
                <ul className="space-y-1.5">
                  {p.candidates.map((c) => {
                    const on = chosen.some((x) => keyOf(x) === keyOf(c));
                    return (
                      <li key={keyOf(c)}>
                        <button type="button" disabled={!c.fits || locked} aria-pressed={on}
                                onClick={() => setPicked((x) => ({ ...x, [p.part]: on ? null : keyOf(c) }))}
                                className={`flex w-full items-center gap-2.5 rounded-xl border-2 bg-paper p-2 text-left ${on ? "border-ink" : "border-transparent"} ${c.fits ? "" : "opacity-55"} disabled:cursor-default`}>
                          <Thumb category={c.category} size={40} />
                          <span className="min-w-0 flex-1">
                            <span className="block truncate text-[14px] font-semibold">{c.title}{on ? optionsText(optionsFor(c)) : ""}</span>
                            <span className="block truncate text-xs text-muted">{MERCHANTS[c.merchant] ?? c.merchant}{c.fits ? "" : ` · არ გერგება: ${c.note}`}</span>
                          </span>
                          <span className="shrink-0 text-[14px] font-bold num">{gel(c.unit_price)}</span>
                          <span className={`flex size-5 shrink-0 items-center justify-center rounded-full border-2 ${on ? "border-ink bg-ink text-white" : "border-line"}`} aria-hidden>
                            {on && <Check size={12} weight="bold" />}
                          </span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </>
            )}
          </Bubble>
        ))}

        {task && data && !locked && (
          <Bubble from="assistant" wide>
            {chosen.length > 0 && (
              <>
                <p>{missing.length ? `ჯერ მითხარი: ${missing.join(", ")}.` : <>ვიყიდო: {itemsLine}? ჯამში <span className="num font-semibold">{gel(total)}</span>.</>}</p>
                {watching && (
                  <div className="mt-2 space-y-2 rounded-xl bg-paper p-2.5">
                    <label className="flex items-center gap-2 text-[13px]">
                      ვიყიდი, თუ გახდება
                      <input aria-label="სასურველი ფასი, ₾" inputMode="decimal" value={target} onChange={(e) => setTarget(e.target.value)}
                             className="w-16 rounded-lg border border-line px-2 py-1 font-semibold num focus:border-ink" />
                      ₾ ან ნაკლები
                    </label>
                    <div className="flex flex-wrap items-center gap-1.5 text-[13px]">
                      დაველოდები: {[1, 3, 7].map((d) => <Pill key={d} on={days === d} onClick={() => setDays(d)}>{d} დღე</Pill>)}
                    </div>
                  </div>
                )}
                <div className="mt-2.5 flex flex-wrap gap-2">
                  <button onClick={() => ask("exact")} className="rounded-xl bg-ink px-3.5 py-2 text-[13px] font-semibold text-white">
                    {watching ? `ბანკს ვთხოვო: ${targetT > 0 ? gel(targetT) : "…"}-ად ან იაფად` : `ბანკს ნებართვა ვთხოვო · ${gel(total)}`}
                  </button>
                  {canWatch && (
                    <button onClick={() => { setWatch(!watch); if (!target && chosen[0]) setTarget(String(Math.floor((chosen[0].unit_price * 0.9) / 100))); }}
                            className="rounded-xl bg-paper px-3.5 py-2 text-[13px] font-semibold text-ink">
                      {watching ? "ახლავე იყიდე" : "დაელოდე, სანამ გაიაფდება"}
                    </button>
                  )}
                </div>
                {hint && <p className="mt-2 text-[13px] font-semibold text-block-text">{hint}</p>}
              </>
            )}
            <button onClick={() => ask("broad")} className={`${chosen.length ? "mt-2.5" : ""} block text-left text-[13px] font-semibold text-muted underline`}>
              არჩევანი აგენტს მივანდო, ლიმიტების ფარგლებში
            </button>
          </Bubble>
        )}

        {req && (
          <Bubble from="assistant">
            {req.kind === "exact"
              ? <>შენს ბანკს ნებართვა ვთხოვე: {req.items.map((i) => `${i.title}${optionsText(i.options)}`).join(", ")}, {req.watching ? <>როცა <span className="num">{gel(req.target)}</span> ან იაფი გახდება</> : <>სულ <span className="num">{gel(req.total)}</span></>}.</>
              : <>შენს ბანკს ვთხოვე, მომცეს არჩევის უფლება შენი ლიმიტების ფარგლებში.</>}
            {req.status === "pending" && (
              <button onClick={() => openBank("request")} className="mt-2 flex items-center gap-1.5 rounded-lg bg-ink px-3 py-1.5 text-[13px] font-semibold text-white">
                ბანკის აპში დადასტურება <ArrowRight size={14} weight="bold" />
              </button>
            )}
          </Bubble>
        )}
        {req?.status === "denied" && <Bubble from="bank">ნებართვაზე უარი თქვი. ასისტენტს არაფერი უყიდია.</Bubble>}

        {lines.map((l) => <Bubble key={l.key} from={l.from}>{l.body}</Bubble>)}
        {req?.mandateId && lines.length === 0 && m?.run?.summary && (
          <Bubble from="assistant"><span className="whitespace-pre-line">{m.run.summary}</span></Bubble>
        )}
        {finished && <Bubble from="assistant">სხვა რამე გიყიდო?</Bubble>}
      </div>

      <div className="border-t border-line bg-paper px-3 pt-2 pb-3">
        {!task && (
          <div className="mb-2 flex flex-wrap gap-1.5">
            {EXAMPLES.map((x) => (
              <button key={x} onClick={() => start(x)} className="rounded-full bg-stone px-3 py-1 text-xs text-ink hover:bg-line">{x}</button>
            ))}
          </div>
        )}
        <form onSubmit={(e) => { e.preventDefault(); start(input); }} className="flex items-center gap-2 rounded-2xl border-2 border-ink bg-paper p-1 pl-3.5">
          <input value={input} onChange={(e) => setInput(e.target.value)} aria-label="რა გიყიდო?"
                 placeholder={task ? "ახალი თხოვნა…" : "მაგ.: კედები, 150 ლარამდე"}
                 className="min-w-0 flex-1 bg-transparent py-2 text-[15px] outline-none placeholder:text-faint" />
          <button type="submit" aria-label="ძებნა" className="rounded-xl bg-ink p-2.5 text-white">
            <ArrowRight size={18} weight="bold" />
          </button>
        </form>
      </div>
    </div>
  );
}
