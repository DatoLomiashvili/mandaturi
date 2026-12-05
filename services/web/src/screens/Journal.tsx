import { useEffect, useState } from "react";
import { ArrowClockwise, LinkBreak, ShieldCheck } from "@phosphor-icons/react";
import { Card, Screen, TopBar } from "../components/ui";
import { api, type AuditCheck, type AuditEntry } from "../lib/api";
import { type ControlState } from "../lib/hooks";
import { AUDIT_ACTIONS, RULES, VERDICT_WORD, actorLabel, clockIso, gel, verdictOf } from "../lib/text";

const CHIP: Record<string, string> = { allow: "bg-allow-tint text-allow-text", ask: "bg-ask-tint text-ask-text", block: "bg-block-tint text-block-text" };

/** What happened, in words, for one audit row. */
function describe(e: AuditEntry): string {
  if (e.action === "firewall_quarantine") {
    const sku = e.reason_text?.split(": ")[1] ?? "";
    const rules = (e.reason_code ?? "").split(",").map((r) => RULES[r] ?? r).join(", ");
    return `${sku}: ${rules}`;
  }
  if (e.action === "policy_decision" || e.action === "approval_failed") return e.reason_text ?? AUDIT_ACTIONS[e.action];
  if (e.action === "refund_requested" || e.action === "refund_status") {
    const amount = e.ref?.match(/amount:(\d+)/)?.[1];
    return `${e.action === "refund_status" ? e.reason_text ?? AUDIT_ACTIONS[e.action] : AUDIT_ACTIONS[e.action]}${amount ? ` ${gel(Number(amount))}` : ""}`;
  }
  if (e.action === "payment_status") {
    const amount = e.ref?.match(/amount:(\d+)/)?.[1];
    return `${e.reason_text ?? ""}${amount ? ` ${gel(Number(amount))}` : ""}`;
  }
  if (e.action === "mandate_registered") return `მანდატი ხელმოწერილია: ${e.reason_text ?? ""}`;
  if (e.action === "demo_price_changed") {
    const m = e.ref?.match(/^(.+)=(\d+)$/);
    return m ? `დემო: ფასი შეიცვალა — ${m[1]} ახლა ${gel(Number(m[2]))}` : AUDIT_ACTIONS[e.action];
  }
  return AUDIT_ACTIONS[e.action] ?? e.action;
}

/** External anchor (DECISIONS D32): this browser remembers the newest (seq, hash) it verified. */
async function anchorStillValid(check: AuditCheck): Promise<boolean> {
  let saved: { seq: number; hash: string } | null = null;
  try {
    saved = JSON.parse(localStorage.getItem("mandaturi-audit-anchor") ?? "null");
  } catch {
    saved = null;
  }
  if (saved) {
    const now = await api.get<{ hash: string }>(`/audit/entry/${saved.seq}`).catch(() => null);
    if (!now || now.hash !== saved.hash) return false;
  }
  if (check.ok && check.entries_checked > 0) {
    try {
      localStorage.setItem("mandaturi-audit-anchor", JSON.stringify({ seq: check.entries_checked, hash: check.head }));
    } catch {
      /* best effort */
    }
  }
  return true;
}

type Filter = "all" | "decisions" | "payments" | "firewall" | "you";
const FILTERS: [Filter, string][] = [["all", "ყველა"], ["decisions", "გადაწყვეტილებები"], ["payments", "გადახდები"], ["firewall", "ფაირვოლი"], ["you", "შენი მოქმედებები"]];

function kindOf(e: AuditEntry): Filter {
  if (e.actor?.startsWith("shop:")) return "firewall";
  if (e.action.startsWith("payment") || e.action.startsWith("refund")) return "payments";
  if (e.action.startsWith("policy") || e.action.startsWith("approval")) return "decisions";
  return e.actor === "user" ? "you" : "all";
}

const DOT: Record<string, string> = { allow: "bg-allow", ask: "bg-ask", block: "bg-block" };
const MONTHS_KA = ["იანვარი", "თებერვალი", "მარტი", "აპრილი", "მაისი", "ივნისი", "ივლისი", "აგვისტო", "სექტემბერი", "ოქტომბერი", "ნოემბერი", "დეკემბერი"];
const dayOf = (iso: string) => {
  const d = new Date(iso);
  const today = new Date();
  return d.toDateString() === today.toDateString() ? "დღეს" : `${d.getDate()} ${MONTHS_KA[d.getMonth()]}`;
};

/** The record of everything that happened: who, what, the verdict. Append-only, hash-chained. */
export function Journal({ s }: { s: ControlState }) {
  const [entries, setEntries] = useState<AuditEntry[]>([]);
  const [anchorOk, setAnchorOk] = useState(true);
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState<Filter>("all");
  const head = s.audit?.head;

  useEffect(() => {
    api.get<AuditEntry[]>("/audit?limit=200").then((x) => setEntries([...x].reverse())).catch(() => undefined);
  }, [head]);

  async function verify() {
    setBusy(true);
    try {
      const check = await api.get<AuditCheck>("/audit/verify");
      s.setAudit(check);
      setAnchorOk(await anchorStillValid(check));
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    void verify();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const broken = s.audit?.ok === false || !anchorOk;
  const shown = entries.filter((e) => filter === "all" || kindOf(e) === filter);
  const count = (v: "allow" | "ask" | "block") => entries.filter((e) => e.action === "policy_decision" && verdictOf(e.decision) === v).length;
  const paid = s.payments.filter((p) => p.status === "approved").reduce((n, p) => n + p.amount, 0);
  const days: { day: string; rows: AuditEntry[] }[] = [];
  for (const e of shown) {
    const day = dayOf(e.ts);
    if (days[days.length - 1]?.day === day) days[days.length - 1].rows.push(e);
    else days.push({ day, rows: [e] });
  }

  return (
    <Screen wide>
      <TopBar title="ჟურნალი" />
      <div className="grid gap-4 lg:grid-cols-[1fr_320px]">
        <div className="order-2 min-w-0 lg:order-1">
          <div className="mb-3 flex flex-wrap gap-1.5">
            {FILTERS.map(([f, label]) => (
              <button key={f} onClick={() => setFilter(f)} aria-pressed={filter === f}
                      className={`rounded-full px-3.5 py-1.5 text-[13px] font-medium ${filter === f ? "bg-ink text-white" : "bg-paper text-muted hover:text-ink"}`}>
                {label}
              </button>
            ))}
          </div>
          {days.length === 0 && <Card className="text-[13px] text-muted">აქ ჯერ ჩანაწერი არ არის.</Card>}
          {days.map(({ day, rows }) => (
            <section key={day} className="mb-4">
              <p className="mb-1.5 px-1 text-xs font-semibold text-muted">{day}</p>
              <ol className="divide-y divide-line rounded-2xl bg-paper">
                {rows.map((e) => {
                  const v = verdictOf(e.decision);
                  return (
                    <li key={e.seq} className="flex items-start gap-3 px-4 py-3">
                      <span className={`mt-1.5 size-2.5 shrink-0 rounded-full ${v ? DOT[v] : "bg-line"}`} aria-hidden />
                      <div className="min-w-0 flex-1">
                        <p className="text-[14px] leading-snug text-ink">{describe(e)}</p>
                        <p className="mt-0.5 text-xs text-faint num">
                          {clockIso(e.ts)} · {e.action === "payment_status" ? "გადახდა" : actorLabel(e.actor)} · #{e.seq}
                        </p>
                      </div>
                      {e.decision && (
                        <span className={`shrink-0 rounded-full px-2.5 py-0.5 text-xs font-semibold ${v ? CHIP[v] : "bg-stone text-muted"}`}>
                          {VERDICT_WORD[e.decision] ?? e.decision}
                        </span>
                      )}
                    </li>
                  );
                })}
              </ol>
            </section>
          ))}
        </div>

        <aside className="order-1 space-y-3 lg:order-2">
          <div className={`rounded-2xl p-4 ${broken ? "bg-block-tint" : "bg-ink text-white"}`}>
            <div className="flex items-center gap-3">
              <span className={`flex size-11 shrink-0 items-center justify-center rounded-full ${broken ? "bg-block text-white" : "bg-allow text-white"}`} aria-hidden>
                {broken ? <LinkBreak size={24} /> : <ShieldCheck size={24} weight="fill" />}
              </span>
              <div className="min-w-0 flex-1">
                <p className={`text-[16px] leading-tight font-bold ${broken ? "text-block-text" : ""}`}>
                  {s.audit == null ? "მოწმდება…" : !anchorOk ? "ჟურნალი გადაწერილია" : s.audit.ok ? `ჯაჭვი მთელია: ${s.audit.entries_checked} ჩანაწერი` : `ჯაჭვი გაწყვეტილია #${s.audit.first_bad_seq}-ზე`}
                </p>
                <p className={`text-xs ${broken ? "text-block-text" : "text-ink-on"}`}>ჩანაწერს ვერავინ შეცვლის ან წაშლის შეუმჩნევლად</p>
              </div>
              <button onClick={verify} disabled={busy} aria-label="ხელახლა შემოწმება" className={`rounded-lg p-1.5 ${broken ? "hover:bg-paper" : "hover:bg-ink-2"}`}>
                <ArrowClockwise size={18} className={busy ? "animate-spin" : ""} />
              </button>
            </div>
            {head && <p className={`mt-3 truncate border-t pt-2 text-xs num ${broken ? "border-block/20 text-block-text" : "border-ink-2 text-ink-on"}`} title={head}>ბოლო ჰეში {head.slice(0, 24)}…</p>}
          </div>

          <Card>
            <p className="text-xs text-muted">მანდატურის გადაწყვეტილებები</p>
            <div className="mt-2 grid grid-cols-3 gap-2 text-center">
              {([["allow", "დაუშვა"], ["ask", "გკითხა"], ["block", "დაბლოკა"]] as const).map(([v, label]) => (
                <div key={v} className={`rounded-xl px-1 py-2.5 ${CHIP[v]}`}>
                  <p className="text-[20px] leading-none font-bold num">{count(v)}</p>
                  <p className="mt-1 text-[11px] font-semibold">{label}</p>
                </div>
              ))}
            </div>
            <p className="mt-3 flex items-baseline justify-between border-t border-line pt-3 text-[13px] text-muted">
              სულ გადახდილია <span className="text-[16px] font-bold text-ink num">{gel(paid)}</span>
            </p>
          </Card>

          <Card className="text-[13px] leading-relaxed text-muted">
            <p><span className="font-semibold text-ink">ნამდვილია:</span> აგენტი, ფაირვოლი, წესები, ხელმოწერები, ეს ჟურნალი.</p>
            <p className="mt-1"><span className="font-semibold text-ink">სატესტოა:</span> მაღაზიები და ბანკი. ნამდვილი ფული არ იხარჯება.</p>
          </Card>
        </aside>
      </div>
    </Screen>
  );
}
