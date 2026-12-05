import { CaretRight, ShieldCheck, Sparkle, WifiSlash } from "@phosphor-icons/react";
import { Logo } from "../components/Logo";
import { Screen } from "../components/ui";
import type { PermissionRequest } from "../lib/demo";
import { optionsText } from "../lib/derive";
import { go, type ControlState } from "../lib/hooks";
import { gel } from "../lib/text";
import { OrderRow, groupOrders } from "./Mandates";

/** The bank app's home: what the assistant asks for, what needs you, what is under way. */
export function Home({ s, request }: { s: ControlState; request: PermissionRequest | null }) {
  const { waiting, active, done } = groupOrders(s);
  const asking = request?.status === "pending" ? request : null;
  const nothing = !asking && waiting.length === 0 && active.length === 0 && done.length === 0;

  const Section = ({ title, rows }: { title: string; rows: typeof waiting }) =>
    rows.length === 0 ? null : (
      <section>
        <h2 className="mb-2 px-1 text-[13px] font-semibold text-muted">{title}</h2>
        <ul className="space-y-2">{rows.map((r) => <OrderRow key={r.m.mandate_id} m={r.m} state={r.state} s={s} />)}</ul>
      </section>
    );

  return (
    <Screen>
      <header className="mb-5 flex items-center gap-3 lg:hidden">
        <Logo size={40} />
        <div className="min-w-0 flex-1">
          <p className="text-xs text-muted">შენი ბანკი</p>
          <h1 className="text-[20px] leading-tight font-bold">მანდატური</h1>
        </div>
        {!s.connected && (
          <span className="flex items-center gap-1 rounded-full bg-block-tint px-2.5 py-1 text-xs font-semibold text-block-text">
            <WifiSlash size={14} /> კავშირი არ არის
          </span>
        )}
      </header>

      <div className="space-y-5">
        <div className="flex gap-3 rounded-2xl bg-ink p-4 text-white">
          <ShieldCheck size={26} weight="fill" className="mt-0.5 shrink-0 text-allow-tint" aria-hidden />
          <p className="text-[13px] leading-relaxed text-ink-on">
            <span className="block text-[15px] font-semibold text-white">შენი AI ასისტენტი ყიდულობს, ბანკი აკონტროლებს.</span>
            აქ ჩანს, რის ნებართვას ითხოვს ასისტენტი, რას უშვებს მანდატური და რა დაბლოკა. ასისტენტი ფულს შენი ნებართვის გარეშე ვერ ეხება.
          </p>
        </div>

        {asking && (
          <section>
            <h2 className="mb-2 px-1 text-[13px] font-semibold text-muted">ნებართვას ითხოვს</h2>
            <button onClick={() => go("request")} className="flex w-full items-center gap-3 rounded-2xl bg-ask-tint p-3 text-left ring-1 ring-ask/20">
              <span className="flex size-11 shrink-0 items-center justify-center rounded-xl bg-paper text-ink" aria-hidden><Sparkle size={22} weight="fill" /></span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[15px] font-semibold text-ask-text">
                  {asking.kind === "exact" ? asking.items.map((i) => `${i.title}${optionsText(i.options)}`).join(", ") : "თავად აირჩიოს"}
                </span>
                <span className="block truncate text-xs text-ask-text">
                  {asking.kind === "exact" ? `${asking.watching ? `${gel(asking.target)}-ად ან იაფად` : gel(asking.total)} · ` : ""}„{asking.task}“
                </span>
              </span>
              <span className="flex shrink-0 items-center gap-1 rounded-xl bg-ink px-3.5 py-2 text-[13px] font-semibold text-white">ნახვა <CaretRight size={14} /></span>
            </button>
          </section>
        )}

        <Section title={`გელოდება · ${waiting.length}`} rows={waiting} />
        <Section title="მიმდინარე" rows={active} />
        <Section title="ბოლოს დასრულებული" rows={done.slice(0, 4)} />
        {done.length > 4 && (
          <button onClick={() => go("mandates")} className="mx-auto block text-[13px] font-semibold text-ink hover:underline">ყველა შეკვეთა</button>
        )}
        {nothing && <p className="px-1 text-[13px] text-muted">ჯერ არაფერია. ასისტენტს უთხარი, რა გინდა.</p>}
      </div>
    </Screen>
  );
}
