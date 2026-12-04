import { useState, type ReactNode } from "react";
import { Key, Plus, WifiHigh, WifiSlash } from "@phosphor-icons/react";
import { Approvals } from "./components/Approvals";
import { Ledger } from "./components/Ledger";
import { MandateCard } from "./components/MandateCard";
import { MandateForm } from "./components/MandateForm";
import { AuditPanel, DemoPanel, Quarantine } from "./components/Side";
import { Seal } from "./components/Seal";
import { useControlState, useUserKey } from "./lib/hooks";
import { gel } from "./lib/text";

function Panel({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="space-y-3">
      <div className="flex items-baseline justify-between gap-2">
        <h2 className="font-serif text-lg font-medium">{title}</h2>
        {aside}
      </div>
      {children}
    </section>
  );
}

export default function App() {
  const { key, resetForDemo } = useUserKey();
  const s = useControlState();
  const [composing, setComposing] = useState(false);
  const [freshId, setFreshId] = useState<string | null>(null);
  const signer = key.state === "ready" ? key.signer : null;
  const pendingCount = s.approvals.filter((a) => a.status === "pending").length;
  const now = Math.floor(Date.now() / 1000);
  const active = s.mandates.filter((m) => m.status === "active" && m.claims.exp > now);
  const past = s.mandates.filter((m) => !active.includes(m));
  const [showAllActive, setShowAllActive] = useState(false);
  const visibleActive = showAllActive ? active : active.slice(0, 3);
  const showForm = composing || active.length === 0;

  return (
    <div className="mx-auto max-w-[1440px] px-4 pb-16 sm:px-6">
      <header className="flex flex-wrap items-center gap-x-6 gap-y-2 py-5">
        <div className="flex items-center gap-3">
          {signer ? <Seal kid={signer.kid} size={40} /> : <span className="size-10 rounded-full border-2 border-dashed border-line" />}
          <div>
            <h1 className="font-serif text-2xl font-bold leading-none">მანდატური</h1>
            <p className="text-sm text-ink-soft">აგენტი ყიდულობს, თქვენ წყვეტთ საზღვრებს</p>
          </div>
        </div>
        <div className="ml-auto flex items-center gap-4 text-sm">
          <span className={`flex items-center gap-1.5 ${s.connected ? "text-allow" : "text-block"}`}>
            {s.connected ? <WifiHigh size={18} /> : <WifiSlash size={18} />}
            {s.connected ? "პირდაპირი კავშირი" : "კავშირი წყდება"}
          </span>
          <span className="flex items-center gap-1.5 text-ink-soft">
            <Key size={18} />
            {key.state === "ready" ? "გასაღები ამ ბრაუზერშია" : key.state === "loading" ? "გასაღები მზადდება…" : "გასაღები ვერ დარეგისტრირდა"}
          </span>
        </div>
      </header>

      {key.state === "conflict" && (
        <div role="alert" className="mb-5 flex flex-wrap items-center gap-3 rounded-lg bg-ask-tint p-4 text-sm">
          <span className="flex-1">{key.message} ახალი გასაღების დასამატებლად ძველი გასაღების ხელმოწერაა საჭირო. დემოში შეგიძლიათ გასაღებები გაასუფთაოთ.</span>
          <button onClick={resetForDemo} className="rounded-md border border-ink px-3 py-1.5 hover:bg-ink hover:text-white">
            გასაღებების გასუფთავება (დემო)
          </button>
        </div>
      )}
      {key.state === "error" && <div role="alert" className="mb-5 rounded-lg bg-block-tint p-4 text-sm text-block">კონტროლის სერვისთან კავშირი ვერ დამყარდა: {key.message}</div>}

      <main className="grid gap-8 lg:grid-cols-[minmax(320px,380px)_1fr] xl:grid-cols-[minmax(320px,380px)_1fr_minmax(300px,360px)]">
        <div className="space-y-8">
          <Panel
            title={showForm ? "ახალი მანდატი" : "მანდატები"}
            aside={
              !showForm && (
                <button onClick={() => setComposing(true)} className="flex items-center gap-1 text-sm text-seal hover:underline">
                  <Plus size={16} weight="bold" /> ახალი მანდატი
                </button>
              )
            }
          >
            {showForm && signer && (
              <div className="rounded-lg border border-line bg-paper p-5">
                <MandateForm
                  signer={signer}
                  onCreated={(m) => {
                    setFreshId(m.mandate_id);
                    setComposing(false);
                    void s.refresh();
                  }}
                />
                {composing && s.mandates.length > 0 && (
                  <button onClick={() => setComposing(false)} className="mt-3 w-full text-sm text-ink-soft hover:underline">
                    გაუქმება
                  </button>
                )}
              </div>
            )}
            {!showForm &&
              visibleActive.map((m) => (
                <MandateCard key={m.mandate_id} m={m} signer={signer} fresh={m.mandate_id === freshId} kid={signer?.kid ?? m.mandate_id + "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"} />
              ))}
            {!showForm && active.length > visibleActive.length && (
              <button onClick={() => setShowAllActive(true)} className="w-full rounded-lg border border-line bg-paper py-2 text-sm text-ink-soft hover:bg-stone">
                კიდევ {active.length - visibleActive.length} მოქმედი მანდატი
              </button>
            )}
            {!showForm && !active.length && <p className="text-sm text-ink-soft">მოქმედი მანდატი არ გაქვთ.</p>}
            {past.length > 0 && (
              <details className="rounded-lg border border-line bg-paper">
                <summary className="cursor-pointer px-4 py-3 text-sm text-ink-soft">დასრულებული მანდატები ({past.length})</summary>
                <ul className="max-h-72 divide-y divide-line overflow-auto border-t border-line text-sm">
                  {past.map((m) => (
                    <li key={m.mandate_id} className="flex items-baseline justify-between gap-3 px-4 py-2">
                      <span className="min-w-0 truncate">{m.claims.task}</span>
                      <span className={`shrink-0 num ${m.status === "revoked" ? "text-block" : "text-ink-faint"}`}>
                        {gel(m.paid)}{m.status === "revoked" ? ", გაუქმდა" : ""}
                      </span>
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </Panel>

          <div className="xl:hidden">
            <Panel title="თქვენი დასტური" aside={pendingCount > 0 && <span className="rounded-full bg-ask px-2 text-sm text-white num">{pendingCount}</span>}>
              <Approvals approvals={s.approvals} signer={signer} />
            </Panel>
          </div>
        </div>

        <Panel title="რა ხდება ახლა">
          <div className="lg:sticky lg:top-4 lg:max-h-[calc(100vh-6rem)] lg:overflow-auto lg:rounded-lg">
            <Ledger events={s.events} />
          </div>
        </Panel>

        <div className="space-y-8 lg:col-span-2 xl:col-span-1">
          <div className="hidden xl:block">
            <Panel title="თქვენი დასტური" aside={pendingCount > 0 && <span className="rounded-full bg-ask px-2 text-sm text-white num">{pendingCount}</span>}>
              <Approvals approvals={s.approvals} signer={signer} />
            </Panel>
          </div>
          <div className="grid gap-8 lg:grid-cols-2 xl:grid-cols-1">
            <Panel title="ფაირვოლის კარანტინი">
              <Quarantine items={s.quarantine} />
            </Panel>
            <Panel title="აუდიტის ჟურნალი">
              <AuditPanel audit={s.audit} onVerify={s.setAudit} />
            </Panel>
          </div>
          <Panel title="სატესტო გარემო">
            <DemoPanel wallet={s.wallet} />
          </Panel>
        </div>
      </main>
    </div>
  );
}
