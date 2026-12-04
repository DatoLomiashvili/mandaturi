import { useState } from "react";
import { Signature, WarningCircle } from "@phosphor-icons/react";
import { api, type Agent, type MandateView } from "../lib/api";
import { nowSeconds, randomId } from "../lib/crypto";
import { USER_ID, type Signer } from "../lib/hooks";
import { CATEGORIES, MERCHANTS, METHODS, toTetri } from "../lib/text";

function Toggle({ on, label, onChange }: { on: boolean; label: string; onChange: (v: boolean) => void }) {
  return (
    <button
      type="button"
      onClick={() => onChange(!on)}
      aria-pressed={on}
      className={`rounded-full border px-3 py-1 text-sm transition-colors ${
        on ? "border-seal bg-seal text-white" : "border-line bg-paper text-ink-soft hover:border-ink-faint"
      }`}
    >
      {label}
    </button>
  );
}

function toggleIn(list: string[], v: string, on: boolean) {
  return on ? [...new Set([...list, v])] : list.filter((x) => x !== v);
}

export function MandateForm({ signer, onCreated }: { signer: Signer; onCreated: (m: MandateView) => void }) {
  const [task, setTask] = useState("მე-8 კლასისთვის ქართული ენის გრამატიკა და რვეულები");
  const [budget, setBudget] = useState("200");
  const [limit, setLimit] = useState("50");
  const [hours, setHours] = useState("24");
  const [categories, setCategories] = useState(["books", "stationery"]);
  const [merchants, setMerchants] = useState(["tsignebi"]);
  const [methods, setMethods] = useState(["card", "credit"]);
  const [creditHuman, setCreditHuman] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    const budgetT = toTetri(budget);
    const limitT = toTetri(limit);
    if (!task.trim() || !(budgetT > 0) || !(limitT >= 0) || limitT > budgetT) {
      setError("შეამოწმეთ ველები: ავტომატური ლიმიტი ბიუჯეტს არ უნდა აღემატებოდეს.");
      return;
    }
    if (!categories.length || !merchants.length || !methods.length) {
      setError("აირჩიეთ ერთი კატეგორია, მაღაზია და გადახდის მეთოდი მაინც.");
      return;
    }
    setBusy(true);
    try {
      const agents = await api.get<Agent[]>("/agents");
      const agent = agents.find((a) => a.name === "mandaturi-agent") ?? agents[0];
      if (!agent) throw new Error("აგენტი ჯერ არ დარეგისტრირებულა. სცადეთ რამდენიმე წამში.");
      const now = nowSeconds();
      const claims = {
        mandate_id: randomId("m-"),
        user_id: USER_ID,
        cnf: { jwk: agent.jwk },
        task: task.trim(),
        currency: "GEL",
        budget_total: budgetT,
        auto_limit_per_purchase: limitT,
        allowed_categories: categories,
        allowed_merchants: merchants,
        allowed_payment_methods: methods,
        credit_requires_human: creditHuman,
        nbf: now - 30,
        exp: now + Math.max(1, Number(hours) || 24) * 3600,
      };
      const token = await signer.sign(claims, "mandaturi-open+jwt");
      onCreated(await api.post<MandateView>("/mandates", { token }));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  const field = "w-full rounded-md border border-line bg-paper px-3 py-2 num focus:border-seal";
  return (
    <form onSubmit={submit} className="space-y-5">
      <label className="block">
        <span className="mb-1 block text-sm text-ink-soft">რა უნდა იყიდოს აგენტმა</span>
        <textarea value={task} onChange={(e) => setTask(e.target.value)} rows={3} maxLength={500} className={field} />
      </label>

      <div className="grid grid-cols-3 items-end gap-3">
        <label className="block">
          <span className="mb-1 block text-sm text-ink-soft">ბიუჯეტი, ₾</span>
          <input inputMode="decimal" value={budget} onChange={(e) => setBudget(e.target.value)} className={field} />
        </label>
        <label className="block">
          <span className="mb-1 block text-sm text-ink-soft" title="ამ თანხამდე აგენტი თქვენი დასტურის გარეშე იხდის">ავტოლიმიტი, ₾</span>
          <input inputMode="decimal" value={limit} onChange={(e) => setLimit(e.target.value)} className={field} />
        </label>
        <label className="block">
          <span className="mb-1 block text-sm text-ink-soft">ვადა, საათი</span>
          <input inputMode="numeric" value={hours} onChange={(e) => setHours(e.target.value)} className={field} />
        </label>
      </div>

      <fieldset>
        <legend className="mb-2 text-sm text-ink-soft">კატეგორიები</legend>
        <div className="flex flex-wrap gap-2">
          {Object.entries(CATEGORIES).map(([k, v]) => (
            <Toggle key={k} label={v} on={categories.includes(k)} onChange={(on) => setCategories(toggleIn(categories, k, on))} />
          ))}
        </div>
      </fieldset>

      <fieldset>
        <legend className="mb-2 text-sm text-ink-soft">მაღაზიები</legend>
        <div className="flex flex-wrap gap-2">
          {Object.entries(MERCHANTS).map(([k, v]) => (
            <Toggle key={k} label={v} on={merchants.includes(k)} onChange={(on) => setMerchants(toggleIn(merchants, k, on))} />
          ))}
        </div>
      </fieldset>

      <fieldset>
        <legend className="mb-2 text-sm text-ink-soft">გადახდის მეთოდები</legend>
        <div className="flex flex-wrap items-center gap-2">
          {Object.entries(METHODS).map(([k, v]) => (
            <Toggle key={k} label={v} on={methods.includes(k)} onChange={(on) => setMethods(toggleIn(methods, k, on))} />
          ))}
        </div>
        <label className="mt-3 flex items-center gap-2 text-sm">
          <input type="checkbox" checked={creditHuman} onChange={(e) => setCreditHuman(e.target.checked)} className="size-4 accent-[var(--color-seal)]" />
          განვადებაზე ყოველთვის მკითხე
        </label>
      </fieldset>

      {error && (
        <p role="alert" className="flex gap-2 rounded-md bg-block-tint px-3 py-2 text-sm text-block">
          <WarningCircle size={18} weight="bold" className="mt-0.5 shrink-0" />
          {error}
        </p>
      )}

      <button
        type="submit"
        disabled={busy}
        className="flex w-full items-center justify-center gap-2 rounded-md bg-seal px-4 py-3 font-medium text-white hover:bg-[#2c3075] disabled:opacity-60"
      >
        <Signature size={20} weight="bold" />
        {busy ? "ხელს ვაწერ…" : "ხელმოწერა და გაშვება"}
      </button>
      <p className="text-xs text-ink-faint">
        ავტოლიმიტამდე აგენტი თავად იხდის, მეტზე თქვენ გკითხავთ. მანდატს ხელს აწერს თქვენი ბრაუზერის გასაღები, რომელიც ბრაუზერიდან არ გადის.
      </p>
    </form>
  );
}
