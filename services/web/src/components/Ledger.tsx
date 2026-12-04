import type { ReactNode } from "react";
import {
  ArrowsClockwise,
  ChatCircleText,
  CheckCircle,
  CreditCard,
  Hourglass,
  Key,
  MagnifyingGlass,
  PaperPlaneTilt,
  Prohibit,
  Robot,
  ShieldWarning,
  ShoppingCart,
  Signature,
  Storefront,
  Wrench,
} from "@phosphor-icons/react";
import type { ControlEvent } from "../lib/api";
import { APPROVAL_STATUS, CATEGORIES, MERCHANTS, PAYMENT_STATUS, RULES, VERDICT, clock, gel } from "../lib/text";

type Tone = "allow" | "ask" | "block" | "seal" | "plain";
type Row = { icon: ReactNode; tone: Tone; title: ReactNode; detail?: ReactNode };

const toneClass: Record<Tone, string> = {
  allow: "text-allow bg-allow-tint",
  ask: "text-ask bg-ask-tint",
  block: "text-block bg-block-tint",
  seal: "text-seal bg-seal-tint",
  plain: "text-ink-soft bg-stone",
};

const I = 18;

function describe(e: ControlEvent): Row | null {
  const d = e.data;
  switch (e.type) {
    case "mandate_registered":
      return { icon: <Signature size={I} weight="bold" />, tone: "seal", title: "მანდატს ხელი მოეწერა", detail: d.mandate?.claims?.task };
    case "agent_dispatch":
      return d.ok
        ? { icon: <PaperPlaneTilt size={I} />, tone: "plain", title: "აგენტმა დავალება მიიღო" }
        : { icon: <Robot size={I} />, tone: "block", title: "აგენტთან კავშირი ვერ დამყარდა" };
    case "agent_action":
      if (d.action === "search") {
        const what = d.query ? `„${d.query}“` : CATEGORIES[d.category] ?? d.category ?? "ყველაფერი";
        return { icon: <MagnifyingGlass size={I} />, tone: "plain", title: `აგენტი ეძებს: ${what}`, detail: `${d.results} შედეგი ფაირვოლის შემდეგ` };
      }
      return {
        icon: <ShoppingCart size={I} />,
        tone: "plain",
        title: `კალათა მაღაზიაში ${MERCHANTS[d.merchant] ?? d.merchant}`,
        detail: <span className="num">{d.lines} პოზიცია, {gel(d.total)}</span>,
      };
    case "firewall_quarantine":
      return {
        icon: <ShieldWarning size={I} weight="bold" />,
        tone: "block",
        title: `ფაირვოლმა პროდუქტი კარანტინში მოათავსა`,
        detail: `${MERCHANTS[d.merchant] ?? d.merchant}, ${d.sku ?? "პასუხი"}: ${(d.rules as string[]).map((r) => RULES[r] ?? r).join(", ")}`,
      };
    case "decision": {
      const tone = d.decision as Tone;
      const icon = d.decision === "allow" ? <CheckCircle size={I} weight="bold" /> : d.decision === "ask" ? <Hourglass size={I} weight="bold" /> : <Prohibit size={I} weight="bold" />;
      return {
        icon,
        tone,
        title: (
          <span>
            {VERDICT[d.decision]}
            {d.total != null && <span className="num font-normal text-ink-soft">: {gel(d.total)}</span>}
          </span>
        ),
        detail: d.reason_text,
      };
    }
    case "decision_replayed":
      return { icon: <ArrowsClockwise size={I} />, tone: "plain", title: "იგივე კალათა ხელახლა მოვიდა", detail: "ახალი გადაწყვეტილება და მეორე გადახდა არ ხდება." };
    case "approval_requested":
      return null; // the "ask" decision row above already says this
    case "approval_resolved": {
      const s = d.approval?.status as string;
      const tone: Tone = s === "approved" ? "allow" : s === "pending" ? "ask" : "block";
      return { icon: <Hourglass size={I} />, tone, title: `დასტური: ${APPROVAL_STATUS[s] ?? s}`, detail: d.failure_text ?? undefined };
    }
    case "payment": {
      const tone: Tone = d.status === "approved" ? "allow" : d.status === "declined" ? "block" : "ask";
      return { icon: <CreditCard size={I} weight="bold" />, tone, title: <span>{PAYMENT_STATUS[d.status] ?? d.status} <span className="num font-normal">{gel(d.amount)}</span></span>, detail: d.text };
    }
    case "agent_message":
      return { icon: <ChatCircleText size={I} weight={d.final ? "fill" : "regular"} />, tone: d.final ? "seal" : "plain", title: d.final ? "აგენტის ანგარიში" : "აგენტი", detail: <span className="whitespace-pre-line">{d.text}</span> };
    case "mandate_revoked":
      return { icon: <Prohibit size={I} weight="bold" />, tone: "block", title: "მანდატი გაუქმდა", detail: "აგენტის ყველა შემდგომი გადახდა დაიბლოკება." };
    case "user_key_registered":
      return { icon: <Key size={I} />, tone: "seal", title: "თქვენი გასაღები დარეგისტრირდა" };
    case "agent_registered":
      return { icon: <Robot size={I} />, tone: "plain", title: `აგენტის გასაღები: ${d.name}` };
    case "shop_unavailable":
      return { icon: <Storefront size={I} />, tone: "block", title: `მაღაზია ${MERCHANTS[d.merchant] ?? d.merchant} არ პასუხობს` };
    case "wallet":
      return { icon: <CreditCard size={I} />, tone: "plain", title: "გადახდის მეთოდი შეიცვალა" };
    case "demo":
      return { icon: <Wrench size={I} />, tone: "plain", title: d.text };
    default:
      return null;
  }
}

export function Ledger({ events }: { events: ControlEvent[] }) {
  const rows = events.map((e) => ({ e, row: describe(e) })).filter((x) => x.row !== null);
  if (!rows.length) {
    return (
      <div className="rounded-lg border border-dashed border-line p-8 text-center text-ink-soft">
        აქ გამოჩნდება აგენტის ყოველი ნაბიჯი და კონტროლის ყოველი გადაწყვეტილება. დაიწყეთ მანდატის ხელმოწერით.
      </div>
    );
  }
  return (
    <ol className="divide-y divide-line rounded-lg border border-line bg-paper" aria-live="polite">
      {rows.map(({ e, row }) => (
        <li key={e.id} className="flex gap-3 px-4 py-3">
          <span className={`mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-full ${toneClass[row!.tone]}`}>{row!.icon}</span>
          <div className="min-w-0 flex-1">
            <div className="flex items-baseline justify-between gap-3">
              <p className="font-medium">{row!.title}</p>
              <time className="shrink-0 text-xs text-ink-faint num">{clock(e.ts)}</time>
            </div>
            {row!.detail && <div className="mt-0.5 text-sm text-ink-soft break-words">{row!.detail}</div>}
          </div>
        </li>
      ))}
    </ol>
  );
}
