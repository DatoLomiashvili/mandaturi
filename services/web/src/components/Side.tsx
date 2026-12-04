import { useEffect, useState } from "react";
import { ArrowClockwise, CheckCircle, LinkBreak, ShieldCheck } from "@phosphor-icons/react";
import { api, type AuditCheck, type AuditEntry, type QuarantineItem, type Wallet } from "../lib/api";
import { AUDIT_ACTIONS, MERCHANTS, RULES } from "../lib/text";

export function Quarantine({ items }: { items: QuarantineItem[] }) {
  const unique = new Map<string, QuarantineItem>();
  for (const q of items) unique.set(`${q.merchant}/${q.sku}`, q);
  const list = [...unique.values()];
  if (!list.length) return <p className="text-sm text-ink-soft">ჯერ არცერთი პროდუქტი არ დაბლოკილა.</p>;
  return (
    <ul className="space-y-2">
      {list.map((q) => (
        <li key={q.id} className="rounded-md border border-line bg-paper p-3 text-sm">
          <div className="flex items-baseline justify-between gap-2">
            <span className="font-medium">{q.sku ?? "პასუხი"}</span>
            <span className="text-xs text-ink-faint">{MERCHANTS[q.merchant] ?? q.merchant}</span>
          </div>
          <div className="mt-1 flex flex-wrap gap-1">
            {q.rules.map((r) => (
              <span key={r} className="rounded bg-block-tint px-1.5 py-0.5 text-xs text-block">{RULES[r] ?? r}</span>
            ))}
          </div>
          <details className="mt-1.5">
            <summary className="cursor-pointer text-xs text-ink-faint">რა გამოგზავნა მაღაზიამ</summary>
            {/* rendered as plain text: React escapes it, nothing in it can run */}
            <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-all rounded bg-stone p-2 text-xs">{q.sample}</pre>
          </details>
        </li>
      ))}
    </ul>
  );
}

export function AuditPanel({ audit, onVerify }: { audit: AuditCheck | null; onVerify: (a: AuditCheck) => void }) {
  const [entries, setEntries] = useState<AuditEntry[]>([]);
  const [busy, setBusy] = useState(false);
  const head = audit?.head;

  useEffect(() => {
    api.get<AuditEntry[]>("/audit?limit=30").then(setEntries).catch(() => undefined);
  }, [head]);

  // External anchor: this browser remembers the newest (seq, hash) it has seen. If the
  // server's chain is later rewritten or cut short, that entry will no longer match,
  // which verify_chain() alone cannot detect (DECISIONS D14).
  const [anchorBroken, setAnchorBroken] = useState(false);
  async function checkAnchor(check: AuditCheck) {
    let saved: { seq: number; hash: string } | null = null;
    try {
      saved = JSON.parse(localStorage.getItem("mandaturi-audit-anchor") ?? "null");
    } catch {
      saved = null;
    }
    if (saved) {
      const now = await api.get<{ hash: string }>(`/audit/entry/${saved.seq}`).catch(() => null);
      if (!now || now.hash !== saved.hash) {
        setAnchorBroken(true);
        return;
      }
    }
    setAnchorBroken(false);
    if (check.ok && check.entries_checked > 0) {
      try {
        localStorage.setItem("mandaturi-audit-anchor", JSON.stringify({ seq: check.entries_checked, hash: check.head }));
      } catch {
        /* storage unavailable: anchor is best effort */
      }
    }
  }

  async function verify() {
    setBusy(true);
    try {
      const check = await api.get<AuditCheck>("/audit/verify");
      onVerify(check);
      await checkAnchor(check);
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    void verify();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div>
      <div className={`flex items-start gap-3 rounded-md p-3 ${audit?.ok === false ? "bg-block-tint text-block" : "bg-allow-tint text-allow"}`}>
        {audit?.ok === false ? <LinkBreak size={22} weight="bold" /> : <ShieldCheck size={22} weight="bold" />}
        <div className="min-w-0 flex-1 text-sm">
          <p className="font-medium">
            {audit == null ? "მოწმდება…" : audit.ok ? `ჯაჭვი მთელია: ${audit.entries_checked} ჩანაწერი` : `ჯაჭვი გაწყვეტილია ჩანაწერზე #${audit.first_bad_seq}`}
          </p>
          {head && <p className="truncate text-xs opacity-80 num" title={head}>ბოლო ჰეში {head.slice(0, 16)}…</p>}
        </div>
        <button onClick={verify} disabled={busy} className="rounded p-1 hover:bg-white/60" aria-label="ჯაჭვის ხელახლა შემოწმება">
          <ArrowClockwise size={18} className={busy ? "animate-spin" : ""} />
        </button>
      </div>
      {anchorBroken && (
        <p role="alert" className="mt-2 rounded-md bg-block-tint p-2 text-sm text-block">
          ჟურნალი შეიცვალა: ჩანაწერი, რომელიც ამ ბრაუზერმა ადრე ნახა, სერვერზე აღარ ემთხვევა.
        </p>
      )}
      <ol className="mt-3 max-h-80 space-y-1 overflow-auto text-xs">
        {[...entries].reverse().map((e) => (
          <li key={e.seq} className="flex gap-2">
            <span className="w-8 shrink-0 text-right text-ink-faint num">{e.seq}</span>
            <span
              className={`mt-1 size-2 shrink-0 rounded-full ${
                e.decision === "allow" || e.decision === "approved" ? "bg-allow" : e.decision === "ask" || e.decision === "unknown" ? "bg-ask" : e.decision ? "bg-block" : "bg-line"
              }`}
            />
            <span className="min-w-0">
              {AUDIT_ACTIONS[e.action] ?? e.action}
              {e.reason_code && <span className="text-ink-faint"> ({e.reason_code})</span>}
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}

export function DemoPanel({ wallet }: { wallet: Wallet | null }) {
  const [merchant, setMerchant] = useState("tsignebi");
  const [sku, setSku] = useState("bk-104");
  const [price, setPrice] = useState("25");
  const [msg, setMsg] = useState<string | null>(null);

  async function setToken(mock_token: string) {
    await api.put("/wallet", { provider: "mock", mock_token });
  }
  async function useFlitt() {
    await api.put("/wallet", { provider: "flitt" });
  }
  async function enrolFlitt() {
    const r = await api.post<{ checkout_url: string }>("/wallet/flitt/enrol");
    window.location.href = r.checkout_url;
  }
  async function changePrice(e: React.FormEvent) {
    e.preventDefault();
    try {
      await api.post("/demo/price", { merchant, sku, unit_price: Math.round(Number(price.replace(",", ".")) * 100) });
      setMsg("ფასი შეიცვალა. ხელმოწერილი კალათა ახლა აღარ დაემთხვევა მაღაზიისას.");
    } catch (err) {
      setMsg(err instanceof Error ? err.message : String(err));
    }
  }

  const tokens: [string, string][] = [
    ["tok_ok", "ბარათი მუშაობს"],
    ["tok_declined", "ბანკი უარყოფს"],
    ["tok_timeout", "ბანკი იგვიანებს"],
  ];
  const field = "rounded-md border border-line bg-paper px-2 py-1.5 text-sm";
  return (
    <div className="space-y-4 text-sm">
      <fieldset>
        <legend className="mb-1.5 text-ink-soft">სატესტო ბარათი</legend>
        <div className="flex flex-wrap gap-1.5">
          {tokens.map(([t, label]) => (
            <button
              key={t}
              onClick={() => setToken(t)}
              aria-pressed={wallet?.provider === "mock" && wallet.mock_token === t}
              className={`rounded-full border px-3 py-1 ${wallet?.provider === "mock" && wallet.mock_token === t ? "border-ink bg-ink text-white" : "border-line bg-paper"}`}
            >
              {label}
            </button>
          ))}
          {wallet?.flitt_enabled && (
            <button
              onClick={wallet.flitt_ready ? useFlitt : enrolFlitt}
              aria-pressed={wallet.provider === "flitt"}
              className={`rounded-full border px-3 py-1 ${wallet.provider === "flitt" ? "border-ink bg-ink text-white" : "border-line bg-paper"}`}
            >
              {wallet.flitt_ready ? `Flitt (${wallet.flitt_card})` : "Flitt-ის სატესტო ბარათის მიბმა"}
            </button>
          )}
        </div>
      </fieldset>
      <form onSubmit={changePrice} className="space-y-1.5">
        <p className="text-ink-soft">მაღაზიაში ფასის შეცვლა (კალათის გაყალბების ცდა)</p>
        <div className="flex flex-wrap gap-1.5">
          <select value={merchant} onChange={(e) => setMerchant(e.target.value)} className={field}>
            {Object.entries(MERCHANTS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <input value={sku} onChange={(e) => setSku(e.target.value)} className={`${field} w-24`} aria-label="SKU" />
          <input value={price} onChange={(e) => setPrice(e.target.value)} className={`${field} w-20 num`} aria-label="ახალი ფასი, ₾" />
          <button className="rounded-md border border-ink px-3 py-1.5 hover:bg-ink hover:text-white">შეცვლა</button>
        </div>
        {msg && <p className="flex gap-1.5 text-xs text-ink-soft"><CheckCircle size={14} className="mt-0.5 shrink-0" />{msg}</p>}
      </form>
    </div>
  );
}
