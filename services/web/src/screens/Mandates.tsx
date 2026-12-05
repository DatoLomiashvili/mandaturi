import { CaretRight, Plus } from "@phosphor-icons/react";
import { Card, Screen, Thumb, TopBar, btn } from "../components/ui";
import type { MandateView } from "../lib/api";
import { orderState, orderTitle, type OrderState } from "../lib/derive";
import { go, type ControlState } from "../lib/hooks";

const CHIP: Record<OrderState["tone"], string> = {
  allow: "bg-allow-tint text-allow-text",
  ask: "bg-ask-tint text-ask-text",
  block: "bg-block-tint text-block-text",
  plain: "bg-stone text-muted",
};

/** One order in a list: what it is, where it stands, and (if it waits for the buyer) what to do. */
export function OrderRow({ m, state, s }: { m: MandateView; state: OrderState; s: ControlState }) {
  const asking = s.approvals.find((a) => a.mandate_id === m.mandate_id && a.status === "pending");
  const open = () => (asking ? go("approval", asking.approval_id) : go("agent", m.mandate_id));
  const waiting = state.group === "waiting";
  return (
    <li>
      <button
        onClick={open}
        className={`flex w-full items-center gap-3 rounded-2xl p-3 text-left ${waiting ? "bg-ask-tint ring-1 ring-ask/20" : "bg-paper hover:ring-1 hover:ring-line"}`}
      >
        <Thumb category={m.claims.allowed_categories[0]} size={44} onTint={waiting} />
        <span className="min-w-0 flex-1">
          <span className={`block truncate text-[15px] font-semibold ${waiting ? "text-ask-text" : ""}`}>{orderTitle(m)}</span>
          <span className={`block truncate text-xs ${waiting ? "text-ask-text" : "text-muted"}`}>{state.detail}</span>
        </span>
        {waiting ? (
          <span className="shrink-0 rounded-xl bg-ink px-3.5 py-2 text-[13px] font-semibold text-white">{asking ? "ნახვა" : "გახსნა"}</span>
        ) : (
          <>
            <span className={`shrink-0 rounded-full px-2.5 py-1 text-xs font-semibold ${CHIP[state.tone]}`}>{state.label}</span>
            <CaretRight size={16} className="shrink-0 text-faint" aria-hidden />
          </>
        )}
      </button>
    </li>
  );
}

export function groupOrders(s: ControlState) {
  const rows = s.mandates.map((m) => ({ m, state: orderState(m, s.approvals, s.payments) }));
  return {
    waiting: rows.filter((r) => r.state.group === "waiting"),
    active: rows.filter((r) => r.state.group === "active"),
    done: rows.filter((r) => r.state.group === "done"),
  };
}

/** Everything the buyer asked for: what needs them first, then what is under way, then the rest. */
export function Mandates({ s, onNew }: { s: ControlState; onNew: () => void }) {
  const { waiting, active, done } = groupOrders(s);
  const Section = ({ title, rows }: { title: string; rows: typeof waiting }) =>
    rows.length === 0 ? null : (
      <section>
        <h2 className="mb-2 px-1 text-[13px] font-semibold text-muted">{title} · {rows.length}</h2>
        <ul className="space-y-2">{rows.map((r) => <OrderRow key={r.m.mandate_id} m={r.m} state={r.state} s={s} />)}</ul>
      </section>
    );
  return (
    <Screen>
      <TopBar title="შეკვეთები" />
      <div className="space-y-5">
        <button onClick={onNew} className={`${btn.primary} flex items-center justify-center gap-2 lg:hidden`}>
          <Plus size={18} weight="bold" /> ახალი შეკვეთა ასისტენტთან
        </button>
        <Section title="გელოდება" rows={waiting} />
        <Section title="მიმდინარე" rows={active} />
        <Section title="დასრულებული" rows={done} />
        {s.mandates.length === 0 && <Card className="text-[13px] text-muted">ჯერ არაფერი შეგიკვეთავს. ასისტენტს უთხარი, რა გინდა.</Card>}
      </div>
    </Screen>
  );
}
