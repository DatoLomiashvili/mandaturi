import type { ReactNode } from "react";
import {
  Armchair, Backpack, Basket, Bed, BookOpen, Broom, CaretLeft, Check, CookingPot, DeviceMobile, Drop, HandSoap,
  Headphones, House, Laptop, ListChecks, Package, Pause, PencilSimple, Plug, PuzzlePiece, ShoppingBag, Sneaker,
  Snowflake, SoccerBall, TShirt, User, Wrench, X, type Icon,
} from "@phosphor-icons/react";
import { go } from "../lib/hooks";
import { Logo, type Verdict } from "./Logo";

// ---------------------------------------------------------------- layout

/** One app screen: a phone-width column, as in the brandbook (390 px screens). */
export function Screen({ children, wide = false }: { children: ReactNode; wide?: boolean }) {
  return <div className={`mx-auto px-4 pt-5 pb-28 lg:pt-8 lg:pb-12 ${wide ? "max-w-[1040px]" : "max-w-[520px]"}`}>{children}</div>;
}

// ---------------------------------------------------------------- a product's picture

// The shops send no photos, so a product is drawn as its category: an icon on a soft tile.
// Three tints, by the kind of shop, so a list of mixed things does not look like one grey wall.
const KIND: Record<string, [Icon, string]> = {
  books: [BookOpen, "warm"], stationery: [PencilSimple, "warm"], bags: [Backpack, "warm"], toys: [PuzzlePiece, "warm"],
  electronics: [Headphones, "cool"], phones: [DeviceMobile, "cool"], computers: [Laptop, "cool"],
  accessories: [Plug, "cool"], appliances: [Snowflake, "cool"], tools: [Wrench, "cool"],
  kitchen: [CookingPot, "warm"], home: [Bed, "warm"], furniture: [Armchair, "warm"],
  groceries: [Basket, "fresh"], drinks: [Drop, "fresh"], hygiene: [HandSoap, "fresh"], cleaning: [Broom, "fresh"],
  sports: [SoccerBall, "fresh"], clothing: [TShirt, "cool"], shoes: [Sneaker, "cool"],
};
const TILE: Record<string, string> = {
  warm: "bg-ask-tint text-ask",
  cool: "bg-ink-tint text-ink",
  fresh: "bg-allow-tint text-allow",
};

export function Thumb({ category, size = 48, onTint = false }: { category?: string; size?: number; onTint?: boolean }) {
  const [Glyph, tone] = (category && KIND[category]) || [Package, "cool"];
  // on an already tinted row the tile is white, or it would vanish into the row
  return (
    <span className={`flex shrink-0 items-center justify-center rounded-xl ${onTint ? "bg-paper text-ask" : TILE[tone]}`} style={{ width: size, height: size }} aria-hidden>
      <Glyph size={Math.round(size * 0.5)} weight="duotone" />
    </span>
  );
}

/** Screen header: logo (or a status icon) and a title; a back arrow on sub-screens. */
export function TopBar({ title, back, icon, aside }: { title: string; back?: () => void; icon?: ReactNode; aside?: ReactNode }) {
  return (
    <header className="mb-5 flex items-center gap-3">
      {back && (
        <button onClick={back} aria-label="უკან" className="-ml-1 rounded-lg p-1 text-ink hover:bg-paper">
          <CaretLeft size={22} weight="bold" />
        </button>
      )}
      {icon ?? <Logo size={36} />}
      <h1 className="min-w-0 flex-1 text-[20px] leading-tight font-semibold">{title}</h1>
      {aside}
    </header>
  );
}

export function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <div className={`rounded-2xl bg-paper p-4 ${className}`}>{children}</div>;
}

export function Label({ children }: { children: ReactNode }) {
  return <p className="text-xs text-muted">{children}</p>;
}

export const btn = {
  primary: "w-full rounded-xl bg-ink px-4 py-3.5 text-[15px] font-semibold text-white hover:bg-ink-2 disabled:opacity-50",
  secondary: "w-full rounded-xl border-2 border-ink bg-paper px-4 py-3 text-[15px] font-semibold text-ink hover:bg-stone disabled:opacity-50",
  danger: "w-full rounded-xl border-2 border-block/30 bg-paper px-4 py-3 text-[15px] font-semibold text-block hover:bg-block-tint disabled:opacity-50",
};

// ---------------------------------------------------------------- verdict pieces

export const tint: Record<Verdict | "plain", string> = {
  allow: "bg-allow-tint text-allow",
  ask: "bg-ask-tint text-ask",
  block: "bg-block-tint text-block",
  plain: "bg-stone text-ink",
};

export function IconDot({ tone, children }: { tone: Verdict | "plain"; children: ReactNode }) {
  return <span className={`flex size-9 shrink-0 items-center justify-center rounded-full ${tint[tone]}`}>{children}</span>;
}

export type CheckRow = { state: "ok" | "ask" | "fail"; text: ReactNode };

/** "მანდატთან შედარება": one line per rule, with a mark in the verdict colour. */
export function Checks({ rows }: { rows: CheckRow[] }) {
  return (
    <ul className="space-y-2 text-[13px]">
      {rows.map((r, i) => (
        <li key={i} className="flex items-start gap-2">
          {r.state === "ok" && <Check size={16} weight="bold" className="mt-0.5 shrink-0 text-allow" />}
          {r.state === "ask" && <Pause size={16} weight="bold" className="mt-0.5 shrink-0 text-ask" />}
          {r.state === "fail" && <X size={16} weight="bold" className="mt-0.5 shrink-0 text-block" />}
          <span className={r.state === "ask" ? "font-semibold text-ask-text" : r.state === "fail" ? "font-semibold text-block-text" : "text-body"}>
            {r.text}
          </span>
        </li>
      ))}
    </ul>
  );
}

// ---------------------------------------------------------------- navigation

const TABS = [
  { name: "home", label: "მთავარი", icon: House },
  { name: "mandates", label: "შეკვეთები", icon: ShoppingBag },
  { name: "journal", label: "ჟურნალი", icon: ListChecks },
  { name: "profile", label: "პროფილი", icon: User },
] as const;

/** The bank app's places. A bar along the bottom on a phone; a bar across the top on a wide screen. */
export function BottomNav({ active, badge }: { active: string; badge: number }) {
  return (
    <nav className="fixed inset-x-0 bottom-0 z-10 border-t border-line bg-paper/95 backdrop-blur lg:sticky lg:top-0 lg:border-t-0 lg:border-b" aria-label="ბანკის მენიუ">
      <div className="mx-auto flex max-w-[520px] items-center lg:max-w-none lg:px-6">
        <button onClick={() => go("home")} className="mr-6 hidden items-center gap-2.5 py-2.5 text-left lg:flex">
          <Logo size={32} />
          <span>
            <span className="block text-[11px] leading-tight text-muted">შენი ბანკი</span>
            <span className="block text-[15px] leading-tight font-bold">მანდატური</span>
          </span>
        </button>
        <ul className="flex flex-1 justify-around px-2 pt-2 pb-3 lg:justify-start lg:gap-1 lg:p-0">
          {TABS.map(({ name, label, icon: Icon }) => {
            const on = active === name;
            return (
              <li key={name}>
                <button
                  onClick={() => go(name)}
                  aria-current={on ? "page" : undefined}
                  className={`relative flex flex-col items-center gap-0.5 px-3 text-[11px] lg:flex-row lg:gap-2 lg:rounded-xl lg:px-3 lg:py-2 lg:text-[14px] ${
                    on ? "font-semibold text-ink lg:bg-stone" : "text-faint hover:text-ink"
                  }`}
                >
                  <Icon size={22} weight={on ? "fill" : "regular"} />
                  {label}
                  {name === "home" && badge > 0 && (
                    <span className="absolute -top-1 right-1 rounded-full bg-ask px-1.5 text-[10px] font-semibold text-white num lg:static lg:px-2 lg:py-0.5 lg:text-[11px]">{badge}</span>
                  )}
                </button>
              </li>
            );
          })}
        </ul>
      </div>
    </nav>
  );
}
