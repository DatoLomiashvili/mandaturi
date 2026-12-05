import { CaretRight, ShieldCheck, Sparkle, WifiSlash } from "@phosphor-icons/react";
import { Logo } from "../components/Logo";
import { LiveFeed, trailSummary } from "../components/Trail";
import { Screen } from "../components/ui";
import { assistantName } from "../lib/demo";
import { optionsText } from "../lib/derive";
import { go, useNow, type ControlState } from "../lib/hooks";
import { clock, gel } from "../lib/text";
import { OrderRow, groupOrders } from "./Mandates";

/** The bank app's home: what the assistant asks for, what needs you, what is under way. */
export function Home({ s }: { s: ControlState }) {
  const { waiting, active, done } = groupOrders(s);
  const asking = s.requests.filter((r) => r.status === "pending");
  const looking = s.activity;
  const now = useNow(5000);
  const nothing = asking.length === 0 && looking.length === 0 && waiting.length === 0 && active.length === 0 && done.length === 0;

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
            <span className="block text-[15px] font-semibold text-white">შენი Claude ყიდულობს, ბანკი აკონტროლებს.</span>
            აქ ჩანს, რის ნებართვას ითხოვს Claude, რას უშვებს მანდატური და რა დაბლოკა. ფულს შენი ნებართვის გარეშე ვერ ეხება.
          </p>
        </div>

        {looking.map((t) => {
          const who = assistantName({ builtin: false, agent_name: t.agent_name });
          const live = now - t.updated_at < 120;
          return (
            <section key={t.agent_kid} aria-live="polite" className="rounded-2xl bg-paper p-4 ring-1 ring-line">
              <div className="mb-3 flex items-center gap-2.5">
                <span className="relative flex size-2.5 shrink-0" aria-hidden>
                  {live && <span className="absolute inline-flex size-full animate-ping rounded-full bg-allow opacity-60" />}
                  <span className={`relative inline-flex size-2.5 rounded-full ${live ? "bg-allow" : "bg-faint"}`} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-[15px] font-semibold">{live ? `${who} ეძებს` : `${who} ეძებდა`}</span>
                  <span className="block text-xs text-muted">{trailSummary(t.entries)}{live ? "" : ` · ბოლოს ${clock(t.updated_at)}`}</span>
                </span>
              </div>
              <LiveFeed entries={t.entries} who={who} />
            </section>
          );
        })}

        {asking.length > 0 && (
          <section>
            <h2 className="mb-2 px-1 text-[13px] font-semibold text-muted">ნებართვას ითხოვს · {asking.length}</h2>
            <ul className="space-y-2">
              {asking.map((r) => (
                <li key={r.request_id}>
                  <button onClick={() => go("request", r.request_id)} className="flex w-full items-center gap-3 rounded-2xl bg-ask-tint p-3 text-left ring-1 ring-ask/20">
                    <span className="flex size-11 shrink-0 items-center justify-center rounded-xl bg-paper text-ink" aria-hidden><Sparkle size={22} weight="fill" /></span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[15px] font-semibold text-ask-text">
                        {r.kind === "exact" ? r.items.map((i) => `${i.title}${optionsText(i.options)}`).join(", ") : "თავად აირჩიოს"}
                      </span>
                      <span className="block truncate text-xs text-ask-text">
                        {assistantName(r)} · {r.kind === "exact" ? `${r.watching ? `${gel(r.target)}-ად ან იაფად` : gel(r.total)} · ` : ""}„{r.task}“
                      </span>
                    </span>
                    <span className="flex shrink-0 items-center gap-1 rounded-xl bg-ink px-3.5 py-2 text-[13px] font-semibold text-white">ნახვა <CaretRight size={14} /></span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}

        <Section title={`გელოდება · ${waiting.length}`} rows={waiting} />
        <Section title="მიმდინარე" rows={active} />
        <Section title="ბოლოს დასრულებული" rows={done.slice(0, 4)} />
        {done.length > 4 && (
          <button onClick={() => go("mandates")} className="mx-auto block text-[13px] font-semibold text-ink hover:underline">ყველა შეკვეთა</button>
        )}
        {nothing && (
          <div className="rounded-2xl bg-paper p-4 text-[13px] leading-relaxed text-muted">
            <p className="font-semibold text-ink">ჯერ არაფერია. სთხოვე შენს Claude-ს, რამე იყიდოს.</p>
            <p className="mt-1">Claude Code-ში ერთხელ დააკავშირე:</p>
            <code className="mt-1.5 block overflow-x-auto rounded-lg bg-stone px-2.5 py-2 text-[12px] text-ink">claude mcp add --transport http mandaturi http://localhost:47802/mcp</code>
            <p className="mt-1.5">მერე ახალ სესიაში დაწერე, მაგალითად: „მიყიდე კედები, 42 ზომა, 150 ლარამდე“.</p>
          </div>
        )}
      </div>
    </Screen>
  );
}
