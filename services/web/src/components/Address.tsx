import { useEffect, useState } from "react";
import { AirplaneTilt, Check, House, MapPin, PencilSimple, Plus, Trash, WarningCircle } from "@phosphor-icons/react";
import { api, ApiError, type Address, type Delivery } from "../lib/api";
import { COUNTRIES, GEORGIAN_CITIES, addressText, countryName } from "../lib/countries";
import { why } from "../lib/text";
import { btn } from "./ui";

// The buyer's delivery addresses. They live in the bank; a mandate carries a signed copy of the one
// picked for that purchase, and the assistant never sees the street, the name or the phone.

const PHONE = /^\+?[0-9][0-9 ()-]{5,24}$/;

/** What goes into a mandate: exactly the fields control's models.Delivery takes, trimmed. */
export function toDelivery(a: Address | Delivery): Delivery {
  const t = (s: string | undefined) => (s ?? "").trim();
  return {
    label: t(a.label), recipient: t(a.recipient), phone: t(a.phone), country: a.country,
    region: t(a.region), city: t(a.city), line1: t(a.line1), line2: t(a.line2),
    postal_code: t(a.postal_code), note: t(a.note),
  };
}

const EMPTY: Delivery = { label: "", recipient: "", phone: "+995 ", country: "GE", region: "", city: "თბილისი", line1: "", line2: "", postal_code: "", note: "" };

/** A small mark for where it goes: a house in Georgia, a plane abroad. */
function Where({ country }: { country: string }) {
  const abroad = country !== "GE";
  return (
    <span className={`flex size-9 shrink-0 items-center justify-center rounded-full ${abroad ? "bg-ask-tint text-ask" : "bg-ink-tint text-ink"}`} aria-hidden>
      {abroad ? <AirplaneTilt size={18} weight="duotone" /> : <House size={18} weight="duotone" />}
    </span>
  );
}

/** One address as a person reads it. */
export function DeliveryText({ d, quiet = false }: { d: Delivery; quiet?: boolean }) {
  return (
    <span className="min-w-0">
      <span className="block text-[14px] font-semibold">
        {d.label}
        {d.country !== "GE" && <span className="ml-1.5 rounded-full bg-ask-tint px-2 py-0.5 text-[11px] font-semibold text-ask-text">{countryName(d.country)}</span>}
      </span>
      <span className="block text-xs text-muted">{addressText(d)}</span>
      {!quiet && <span className="block text-xs text-faint">{d.recipient} · {d.phone}</span>}
    </span>
  );
}

/** "სად მიიტანონ": shown on an order and on a payment to approve. */
export function DeliveryLine({ d }: { d: Delivery }) {
  return (
    <div className="flex items-start gap-3">
      <Where country={d.country} />
      <div className="min-w-0">
        <p className="text-xs text-muted">მიწოდება</p>
        <DeliveryText d={d} />
        {d.note && <p className="mt-0.5 text-xs text-faint">კურიერს: {d.note}</p>}
      </div>
    </div>
  );
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="block text-xs font-semibold text-muted">{label}</span>
      <span className="mt-1 block">{children}</span>
      {hint && <span className="mt-1 block text-[11px] leading-snug text-faint">{hint}</span>}
    </label>
  );
}

const input = "w-full rounded-lg border border-line bg-paper px-3 py-2 text-[14px] outline-none focus:border-ink";

/** Add or change one address. Georgia and abroad ask for different things. */
export function AddressEditor({ initial, onSaved, onCancel, first = false }: {
  initial?: Address; onSaved: (a: Address) => void; onCancel?: () => void; first?: boolean;
}) {
  const [d, setD] = useState<Delivery>(initial ? toDelivery(initial) : EMPTY);
  const [isDefault, setDefault] = useState(initial?.default ?? first);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const abroad = d.country !== "GE";
  const set = (k: keyof Delivery) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
    setD({ ...d, [k]: e.target.value });

  function goAbroad(on: boolean) {
    if (on === abroad) return;
    setD(on ? { ...d, country: "US", city: "", region: "", postal_code: "", label: d.label || "აშშ საწყობი" }
            : { ...d, country: "GE", city: "თბილისი", region: "", postal_code: "", label: d.label.endsWith("საწყობი") ? "" : d.label });
  }

  async function save() {
    if (busy) return;
    const clean = toDelivery(d);
    const problem =
      !clean.label ? "დაარქვი სახელი, მაგ. „სახლი“."
      : !clean.recipient ? "ჩაწერე მიმღების სახელი და გვარი."
      : !PHONE.test(clean.phone) ? "ტელეფონი ციფრებით ჩაწერე, მაგ. +995 555 12 34 56."
      : !clean.city ? "ჩაწერე ქალაქი."
      : !clean.line1 ? "ჩაწერე ქუჩა და ნომერი."
      : abroad && !clean.postal_code ? "საზღვარგარეთ საფოსტო ინდექსი საჭიროა."
      : null;
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const body = { ...clean, default: isDefault };
      const saved = initial ? await api.put<Address>(`/addresses/${initial.address_id}`, body) : await api.post<Address>("/addresses", body);
      onSaved(saved);
    } catch (err) {
      setError(err instanceof ApiError ? why(err.code, err.message) : String(err));
    } finally {
      setBusy(false);
    }
  }

  const tab = (on: boolean, label: string, icon: React.ReactNode) => (
    <button type="button" onClick={() => goAbroad(on)} aria-pressed={abroad === on}
            className={`flex flex-1 items-center justify-center gap-1.5 rounded-lg px-3 py-2 text-[13px] font-semibold ${abroad === on ? "bg-paper text-ink shadow-sm" : "text-muted hover:text-ink"}`}>
      {icon}{label}
    </button>
  );

  // Not a <form>: the editor also sits inside the mandate form, and a form inside a form is invalid
  // HTML (saving reloaded the page). Enter in a field saves the address, not the outer form.
  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === "Enter" && e.target instanceof HTMLInputElement && e.target.type !== "checkbox") {
      e.preventDefault();
      void save();
    }
  }

  return (
    <div role="group" aria-label="მისამართი" onKeyDown={onKeyDown} className="space-y-3 rounded-2xl bg-paper p-4 ring-2 ring-ink">
      <div className="flex gap-1 rounded-xl bg-stone p-1" role="group" aria-label="სად">
        {tab(false, "საქართველოში", <House size={16} />)}
        {tab(true, "საზღვარგარეთ", <AirplaneTilt size={16} />)}
      </div>
      {abroad && (
        <p className="rounded-xl bg-ask-tint px-3 py-2 text-[12px] leading-snug text-ask-text">
          მაგალითად, ამანათების გადამზიდავი კომპანიის საწყობი აშშ-ში ან ჩინეთში. მისამართს და შენს კოდს (ოთახს, Suite-ს) კომპანია გაძლევს. ჩაწერე ლათინური ასოებით, ზუსტად ისე, როგორც იქ წერია.
        </p>
      )}

      <div className="grid grid-cols-2 gap-3">
        <Field label="სახელი">
          <input value={d.label} onChange={set("label")} maxLength={40} className={input} placeholder={abroad ? "აშშ საწყობი" : "სახლი"} />
        </Field>
        {abroad ? (
          <Field label="ქვეყანა">
            <select value={d.country} onChange={(e) => setD({ ...d, country: e.target.value, label: d.label.endsWith("საწყობი") || !d.label ? `${countryName(e.target.value)} საწყობი` : d.label })} className={input}>
              {COUNTRIES.filter(([c]) => c !== "GE").map(([c, n]) => <option key={c} value={c}>{n}</option>)}
            </select>
          </Field>
        ) : (
          <Field label="ქალაქი">
            <input value={d.city} onChange={set("city")} list="ge-cities" maxLength={60} className={input} />
            <datalist id="ge-cities">{GEORGIAN_CITIES.map((c) => <option key={c} value={c} />)}</datalist>
          </Field>
        )}
      </div>

      <div className="grid grid-cols-2 gap-3">
        <Field label="მიმღები">
          <input value={d.recipient} onChange={set("recipient")} maxLength={100} autoComplete="name" className={input} placeholder={abroad ? "Nino Beridze" : "ნინო ბერიძე"} />
        </Field>
        <Field label="ტელეფონი">
          <input value={d.phone} onChange={set("phone")} maxLength={30} inputMode="tel" autoComplete="tel" className={`${input} num`} />
        </Field>
      </div>

      <Field label={abroad ? "ქუჩა და ნომერი (Address line 1)" : "ქუჩა და ნომერი"}>
        <input value={d.line1} onChange={set("line1")} maxLength={120} className={input} placeholder={abroad ? "100 Carrier Way" : "ჭავჭავაძის გამზ. 12"} />
      </Field>
      <Field label={abroad ? "ოთახი, Suite ან შენი კოდი (Address line 2)" : "ბინა, სადარბაზო, სართული"}>
        <input value={d.line2} onChange={set("line2")} maxLength={120} className={input} placeholder={abroad ? "Suite GE-48213" : "ბ. 4, მე-2 სადარბაზო"} />
      </Field>

      {abroad && (
        <div className="grid grid-cols-3 gap-3">
          <Field label="ქალაქი"><input value={d.city} onChange={set("city")} maxLength={60} className={input} /></Field>
          <Field label="შტატი / რეგიონი"><input value={d.region} onChange={set("region")} maxLength={60} className={input} placeholder="DE" /></Field>
          <Field label="ინდექსი"><input value={d.postal_code} onChange={set("postal_code")} maxLength={20} className={`${input} num`} placeholder="19801" /></Field>
        </div>
      )}

      {!abroad && (
        <Field label="კურიერს (არასავალდებულო)">
          <input value={d.note} onChange={set("note")} maxLength={200} className={input} placeholder="მაგ. დარეკე, როცა მოხვალ" />
        </Field>
      )}

      <label className="flex items-center gap-2 text-[13px] text-muted">
        <input type="checkbox" checked={isDefault} onChange={(e) => setDefault(e.target.checked)} className="size-4 accent-[var(--color-ink)]" />
        ძირითადი მისამართი (ყიდვისას ის იქნება არჩეული)
      </label>

      {error && (
        <p role="alert" className="flex gap-2 rounded-xl bg-block-tint px-3 py-2 text-[13px] text-block-text">
          <WarningCircle size={18} weight="bold" className="mt-0.5 shrink-0" />{error}
        </p>
      )}
      <div className={`grid gap-2 ${onCancel ? "grid-cols-2" : ""}`}>
        {onCancel && <button type="button" onClick={onCancel} className={btn.secondary}>გაუქმება</button>}
        <button type="button" onClick={() => void save()} disabled={busy} className={btn.primary}>{busy ? "ვინახავ…" : "შენახვა"}</button>
      </div>
    </div>
  );
}

/** Load the address book; `reload` after a change. */
function useAddresses() {
  const [list, setList] = useState<Address[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = async () => {
    try {
      const got = await api.get<Address[]>("/addresses");
      setList(got);
      setError(null);
      return got;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return null;
    }
  };
  useEffect(() => { void reload(); }, []);
  return { list, error, reload };
}

/**
 * "სად მიიტანონ": the buyer picks one address before signing. The default is picked already; a new
 * address can be added right here. With no address yet, the form opens by itself.
 */
export function AddressPicker({ value, onChange }: { value: Address | null; onChange: (a: Address | null) => void }) {
  const { list, error, reload } = useAddresses();
  const [adding, setAdding] = useState(false);

  useEffect(() => {
    if (!list) return;
    if (value && list.some((a) => a.address_id === value.address_id)) return;
    onChange(list.find((a) => a.default) ?? list[0] ?? null);
  }, [list]); // eslint-disable-line react-hooks/exhaustive-deps

  if (error) return <p className="text-[13px] text-block-text">მისამართები ვერ ჩაიტვირთა: {error}</p>;
  if (!list) return <p className="text-[13px] text-muted">მისამართები იტვირთება…</p>;

  const empty = list.length === 0;
  return (
    <div className="space-y-2">
      {empty && !adding && (
        <p className="text-[13px] text-muted">მისამართი ჯერ არ გაქვს. დაამატე ერთი: ბანკი მას მხოლოდ ამ მაღაზიას გადასცემს.</p>
      )}
      <div role="radiogroup" aria-label="მიწოდების მისამართი" className="space-y-2">
        {list.map((a) => {
          const on = value?.address_id === a.address_id;
          return (
            <button key={a.address_id} type="button" role="radio" aria-checked={on} onClick={() => onChange(a)}
                    className={`flex w-full items-center gap-3 rounded-xl border-2 px-3 py-2.5 text-left ${on ? "border-ink bg-paper" : "border-transparent bg-stone hover:border-line"}`}>
              <Where country={a.country} />
              <DeliveryText d={a} quiet />
              <span className={`ml-auto flex size-5 shrink-0 items-center justify-center rounded-full border-2 ${on ? "border-ink bg-ink text-white" : "border-line"}`} aria-hidden>
                {on && <Check size={12} weight="bold" />}
              </span>
            </button>
          );
        })}
      </div>
      {adding || empty ? (
        <AddressEditor first={empty} onCancel={empty ? undefined : () => setAdding(false)}
                       onSaved={async (a) => { setAdding(false); await reload(); onChange(a); }} />
      ) : (
        <button type="button" onClick={() => setAdding(true)} className="flex items-center gap-1.5 px-1 text-[13px] font-semibold text-ink">
          <Plus size={14} weight="bold" />ახალი მისამართი
        </button>
      )}
    </div>
  );
}

/** The address book in the profile: see, change, remove, add. */
export function AddressBook() {
  const { list, error, reload } = useAddresses();
  const [editing, setEditing] = useState<string | "new" | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  async function remove(a: Address) {
    setProblem(null);
    try {
      await api.del(`/addresses/${a.address_id}`);
      await reload();
    } catch (e) {
      setProblem(e instanceof ApiError ? why(e.code, e.message) : String(e));
    }
  }
  const done = async () => { setEditing(null); await reload(); };

  return (
    <div className="rounded-2xl bg-paper p-4">
      <div className="flex items-center gap-3">
        <span className="flex size-10 shrink-0 items-center justify-center rounded-full bg-ink-tint text-ink" aria-hidden><MapPin size={20} weight="fill" /></span>
        <div className="min-w-0 flex-1">
          <p className="text-[15px] font-semibold">მიწოდების მისამართები</p>
          <p className="text-xs text-muted">ყიდვისას ერთს აირჩევ. ბანკი მას მხოლოდ იმ მაღაზიას აძლევს; ასისტენტი ქუჩას და ტელეფონს ვერ ხედავს.</p>
        </div>
      </div>
      {error && <p className="mt-3 text-[13px] text-block-text">{error}</p>}
      <ul className="mt-3 space-y-2">
        {list?.map((a) => editing === a.address_id ? (
          <li key={a.address_id}><AddressEditor initial={a} onSaved={done} onCancel={() => setEditing(null)} /></li>
        ) : (
          <li key={a.address_id} className="flex items-center gap-3 rounded-xl bg-stone px-3 py-2.5">
            <Where country={a.country} />
            <DeliveryText d={a} />
            <span className="ml-auto flex shrink-0 items-center gap-1">
              {a.default && <span className="rounded-full bg-ink px-2 py-0.5 text-[11px] font-semibold text-white">ძირითადი</span>}
              <button onClick={() => setEditing(a.address_id)} aria-label={`${a.label}: შეცვლა`} className="rounded-lg p-1.5 text-muted hover:bg-paper hover:text-ink"><PencilSimple size={16} /></button>
              <button onClick={() => remove(a)} aria-label={`${a.label}: წაშლა`} className="rounded-lg p-1.5 text-muted hover:bg-paper hover:text-block"><Trash size={16} /></button>
            </span>
          </li>
        ))}
      </ul>
      {list && list.length === 0 && editing !== "new" && <p className="mt-3 text-[13px] text-muted">ჯერ არცერთი მისამართი არ გაქვს.</p>}
      {problem && <p role="alert" className="mt-2 text-[13px] text-block-text">{problem}</p>}
      <div className="mt-3">
        {editing === "new" ? (
          <AddressEditor first={!list?.length} onSaved={done} onCancel={() => setEditing(null)} />
        ) : (
          <button onClick={() => setEditing("new")} className="flex items-center gap-1.5 text-[13px] font-semibold text-ink">
            <Plus size={14} weight="bold" />მისამართის დამატება
          </button>
        )}
      </div>
    </div>
  );
}
