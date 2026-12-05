import { useState } from "react";
import { ArrowRight, CalendarBlank, CheckCircle, WifiSlash } from "@phosphor-icons/react";
import { Logo } from "../components/Logo";
import { Screen } from "../components/ui";
import type { MandateView } from "../lib/api";
import { isActive, orderTitle } from "../lib/derive";
import { go, type ControlState } from "../lib/hooks";
import { gel, shortDate } from "../lib/text";
import { OrderRow, groupOrders } from "./Mandates";

/** The active mandate as the brandbook's dark card: what is left, of how much, until when. */
export function MandateHero({ m, onClick }: { m: MandateView; onClick?: () => void }) {
  const c = m.claims;
  const left = Math.max(0, c.budget_total - m.spent);
  const pct = (v: number) => `${Math.min(100, (v / c.budget_total) * 100)}%`;
  const inFlight = Math.max(0, m.spent - m.paid);
  const status = m.status === "revoked" ? "გაუქმებული" : isActive(m) ? "აქტიური" : "ვადაგასული";
  const Wrapper = onClick ? "button" : "div";
  return (
    <Wrapper onClick={onClick} className="block w-full rounded-2xl bg-ink p-5 text-left text-white">
      <div className="flex items-start justify-between gap-3">
        <p className="min-w-0 text-[13px] leading-snug text-ink-on">{orderTitle(m)}</p>
        <span className={`shrink-0 rounded-full px-2.5 py-0.5 text-xs font-semibold ${status === "აქტიური" ? "bg-allow" : status === "გაუქმებული" ? "bg-block" : "bg-ink-2 text-ink-on"}`}>
          {status}
        </span>
      </div>
      <p className="mt-3 text-[40px] leading-none font-bold num">{gel(left)}</p>
      <p className="mt-1 text-[13px] text-ink-on num">{status === "აქტიური" ? "დარჩა" : "დაუხარჯავი დარჩა"} {gel(c.budget_total)}-დან</p>
      <div className="mt-3 flex h-2 overflow-hidden rounded-full bg-ink-2" aria-hidden>
        <div className="bg-allow" style={{ width: pct(m.paid) }} />
        <div className="bg-ask" style={{ width: pct(inFlight) }} />
      </div>
      <div className="mt-4 flex flex-wrap gap-2 text-xs">
        <span className="flex items-center gap-1.5 rounded-lg bg-ink-2 px-2.5 py-1.5"><CalendarBlank size={14} /> {shortDate(c.exp)}-მდე</span>
        <span className="flex items-center gap-1.5 rounded-lg bg-ink-2 px-2.5 py-1.5"><CheckCircle size={14} /> {gel(c.auto_limit_per_purchase)}-მდე თავად</span>
      </div>
    </Wrapper>
  );
}

const EXAMPLES = ["კედები, 150 ლარამდე", "რძე და პური", "ქართული ენის გრამატიკა და რვეულები"];

/** Home: say what you want; below it, what needs you and what is under way. */
export function Home({ s }: { s: ControlState }) {
  const [ask, setAsk] = useState("");
  const { waiting, active, done } = groupOrders(s);

  const start = (e: React.FormEvent) => {
    e.preventDefault();
    if (ask.trim()) go("ask", ask.trim());
  };
  const Section = ({ title, rows }: { title: string; rows: typeof waiting }) =>
    rows.length === 0 ? null : (
      <section>
        <h2 className="mb-2 px-1 text-[13px] font-semibold text-muted">{title}</h2>
        <ul className="space-y-2">{rows.map((r) => <OrderRow key={r.m.mandate_id} m={r.m} state={r.state} s={s} />)}</ul>
      </section>
    );

  return (
    <Screen>
      <header className="mb-5 flex items-center gap-3">
        <Logo size={40} />
        <div className="min-w-0 flex-1">
          <p className="text-xs text-muted">გამარჯობა</p>
          <h1 className="text-[20px] leading-tight font-bold">მანდატური</h1>
        </div>
        {!s.connected && (
          <span className="flex items-center gap-1 rounded-full bg-block-tint px-2.5 py-1 text-xs font-semibold text-block-text">
            <WifiSlash size={14} /> კავშირი არ არის
          </span>
        )}
      </header>

      <div className="space-y-5">
        <div className="rounded-2xl bg-ink p-5 text-white">
          <p className="text-[20px] leading-snug font-bold">რა გიყიდო?</p>
          <p className="mt-1 text-[13px] leading-relaxed text-ink-on">
            დაწერე, რა გინდა. მაღაზიებს შევამოწმებ, გაჩვენებ რა ვიპოვე, და ვიყიდი მხოლოდ იმას, რასაც აირჩევ.
          </p>
          <form onSubmit={start} className="mt-3 flex items-center gap-2 rounded-xl bg-paper p-1.5 pl-3.5">
            <input
              value={ask}
              onChange={(e) => setAsk(e.target.value)}
              placeholder="მაგ.: კედები, 150 ლარამდე"
              aria-label="რა გიყიდო?"
              className="min-w-0 flex-1 bg-transparent py-2 text-[15px] text-ink outline-none placeholder:text-faint"
            />
            <button type="submit" aria-label="ძებნა" className="rounded-lg bg-ink p-2.5 text-white">
              <ArrowRight size={20} weight="bold" />
            </button>
          </form>
          <div className="mt-3 flex flex-wrap gap-1.5">
            {EXAMPLES.map((x) => (
              <button key={x} onClick={() => go("ask", x)} className="rounded-full bg-ink-2 px-3 py-1 text-xs text-ink-on hover:text-white">
                {x}
              </button>
            ))}
          </div>
        </div>

        <Section title={`გელოდება · ${waiting.length}`} rows={waiting} />
        <Section title="მიმდინარე" rows={active} />
        <Section title="ბოლოს დასრულებული" rows={done.slice(0, 3)} />
        {done.length > 3 && (
          <button onClick={() => go("mandates")} className="mx-auto block text-[13px] font-semibold text-ink hover:underline">
            ყველა შეკვეთა
          </button>
        )}
      </div>
    </Screen>
  );
}
