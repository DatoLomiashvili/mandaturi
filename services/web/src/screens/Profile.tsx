import { useEffect, useState } from "react";
import { Check, CheckCircle, HourglassMedium, Key, Prohibit, Sparkle, WifiHigh, WifiSlash, XCircle } from "@phosphor-icons/react";
import { loadLimits, saveLimits, type Limits } from "../lib/demo";
import { AddressBook } from "../components/Address";
import { Card, Label, Screen, TopBar } from "../components/ui";
import { api } from "../lib/api";
import type { ControlState, Signer } from "../lib/hooks";
import { MERCHANTS, TEST_SHOPS } from "../lib/text";

/** What the assistant may do without asking you each time. Set once, here in the bank app. */
function AssistantLimits() {
  const [l, setL] = useState<Limits>(loadLimits);
  const [saved, setSaved] = useState(false);
  const update = (next: Limits) => {
    setL(next);
    saveLimits(next);
    setSaved(true);
  };
  return (
    <Card>
      <div className="flex items-center gap-3">
        <span className="flex size-10 shrink-0 items-center justify-center rounded-full bg-ink-tint text-ink" aria-hidden><Sparkle size={20} weight="fill" /></span>
        <div className="min-w-0 flex-1">
          <p className="text-[15px] font-semibold">შენი Claude · MCP</p>
          <p className="text-xs text-muted">ეძებს და ყიდულობს. ფულს მხოლოდ შენი ნებართვით ეხება.</p>
        </div>
      </div>
      <p className="mt-3 text-xs font-semibold text-muted">ლიმიტები, როცა არჩევანს ხელით ანდობ</p>
      <div className="mt-2 space-y-3">
        <label className="flex items-center justify-between gap-3 text-[14px]">
          ერთ შესყიდვაზე, უკითხავად
          <span className="flex items-center gap-1">
            <input aria-label="ასისტენტის ავტოლიმიტი, ₾" inputMode="decimal" value={l.autoLimit}
                   onChange={(e) => update({ ...l, autoLimit: Math.max(0, Number(e.target.value.replace(",", ".")) || 0) })}
                   className="w-20 rounded-lg border border-line px-2 py-1 text-right font-semibold num focus:border-ink" />
            ₾
          </span>
        </label>
        <div className="flex items-center justify-between gap-3 text-[14px]">
          ნებართვა მოქმედებს
          <span className="flex gap-1">
            {[1, 3, 7].map((d) => (
              <button key={d} onClick={() => update({ ...l, days: d })} aria-pressed={l.days === d}
                      className={`rounded-full px-3 py-1 text-[13px] font-medium ${l.days === d ? "bg-ink text-white" : "bg-stone text-muted"}`}>{d} დღე</button>
            ))}
          </span>
        </div>
        <label className="flex items-center gap-2 text-[14px]">
          <input type="checkbox" checked={l.creditHuman} onChange={(e) => update({ ...l, creditHuman: e.target.checked })} className="size-4 accent-[var(--color-ink)]" />
          განვადება ყოველთვის ჩემი დასტურით
        </label>
      </div>
      <p className="mt-3 text-xs text-faint">{saved ? "შენახულია. " : ""}ამით ივსება ნებართვის მოთხოვნა, როცა ასისტენტს არჩევანს ანდობ; ყოველ მოთხოვნაზე შეცვლა შეგიძლია.</p>
    </Card>
  );
}

/** Which shops the assistant can find: real ones only, or real ones plus our test shops. */
function TestCatalogs() {
  const [on, setOn] = useState<boolean | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.get<{ test_catalogs: boolean }>("/config").then((c) => setOn(c.test_catalogs)).catch(() => setOn(null));
  }, []);
  async function set(next: boolean) {
    setError(null);
    try {
      setOn((await api.put<{ test_catalogs: boolean }>("/demo/test-catalogs", { on: next })).test_catalogs);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }
  const option = (value: boolean, title: string, hint: string) => (
    <button onClick={() => set(value)} aria-pressed={on === value}
            className={`flex w-full items-start gap-3 rounded-xl border-2 px-3 py-2.5 text-left ${on === value ? "border-ink bg-paper" : "border-transparent bg-stone hover:border-line"}`}>
      <span className={`mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full border-2 ${on === value ? "border-ink bg-ink text-white" : "border-line"}`} aria-hidden>
        {on === value && <Check size={12} weight="bold" />}
      </span>
      <span className="min-w-0">
        <span className="block text-[14px] font-semibold">{title}</span>
        <span className="block text-xs text-muted">{hint}</span>
      </span>
    </button>
  );
  return (
    <Card>
      <Label>მაღაზიები, სადაც ასისტენტი ეძებს</Label>
      <div className="mt-2 space-y-1.5">
        {option(false, "მხოლოდ ნამდვილი მაღაზიები", "საქართველოში და საზღვარგარეთ: ზუმერი, ალტა, ბიბლუსი, IKEA და სხვა. ყიდვა სიმულირებულია.")}
        {option(true, "ნამდვილი + სატესტო მაღაზიები", "ემატება ჩვენი 5 მაღაზია, სადაც ზოგ პროდუქტში AI-სთვის ბრძანებაა ჩამალული: ნახე, როგორ იჭერს ფაირვოლი.")}
      </div>
      {error && <p className="mt-2 text-xs text-block-text">{error}</p>}
    </Card>
  );
}

/** Your key, the assistant's limits and the test environment. */
export function Profile({ s, signer, keyState, resetKeys }: {
  s: ControlState; signer: Signer | null; keyState: string; resetKeys: () => Promise<void>;
}) {
  const [merchant, setMerchant] = useState("tsignebi");
  const [sku, setSku] = useState("bk-104");
  const [price, setPrice] = useState("25");
  const [msg, setMsg] = useState<string | null>(null);
  const w = s.wallet;

  async function changePrice(e: React.FormEvent) {
    e.preventDefault();
    try {
      await api.post("/demo/price", { merchant, sku, unit_price: Math.round(Number(price.replace(",", ".")) * 100) });
      setMsg("ფასი შეიცვალა.");
    } catch (err) {
      setMsg(err instanceof Error ? err.message : String(err));
    }
  }

  const field = "w-full rounded-xl border border-line bg-paper px-3 py-2.5 text-[14px] focus:border-ink";
  const tokens: [string, string, string, typeof CheckCircle][] = [
    ["tok_ok", "ბანკი იხდის", "გადახდა მაშინვე გადის", CheckCircle],
    ["tok_declined", "ბანკი უარყოფს", "ბარათზე თანხა არ არის", XCircle],
    ["tok_timeout", "ბანკი იგვიანებს", "ფული გადის, მაგრამ პასუხი და შეტყობინება არ მოდის; თავად ვეკითხები", HourglassMedium],
    ["tok_expired", "ბანკი დუმს", "არც პასუხი, არც ფული: გადახდას ვადა გასდის და თანხა თავისუფლდება", Prohibit],
  ];

  return (
    <Screen>
      <TopBar title="პროფილი" />
      <div className="space-y-3">
        <div className="rounded-2xl bg-ink p-5 text-white">
          <div className="flex items-center gap-3.5">
            <span className={`flex size-12 shrink-0 items-center justify-center rounded-full ${signer ? "bg-allow" : "bg-ask"}`} aria-hidden>
              <Key size={26} weight="fill" />
            </span>
            <div className="min-w-0 flex-1">
              <p className="text-[18px] leading-tight font-bold">{signer ? "შენი გასაღები ამ ბრაუზერშია" : keyState === "conflict" ? "გასაღები სხვა ბრაუზერშია" : "გასაღები მზადდება…"}</p>
              <p className="mt-0.5 truncate text-xs text-ink-on num">{signer ? `ID ${signer.kid.slice(0, 16)}…` : "შეკვეთებს და დასტურს ამ გასაღებით აწერ ხელს"}</p>
            </div>
          </div>
          <p className="mt-3 border-t border-ink-2 pt-3 text-[13px] leading-relaxed text-ink-on">
            გასაღები ბრაუზერში იქმნება და იქიდან არ გადის. შეკვეთას, დასტურს და გაუქმებას მხოლოდ ის აწერს ხელს, ამიტომ აგენტი შენს მაგივრად ვერაფერს დაადასტურებს.
          </p>
          {keyState === "conflict" && (
            <button onClick={resetKeys} className="mt-3 w-full rounded-xl bg-paper px-4 py-2.5 text-[14px] font-semibold text-ink">გასაღებების გასუფთავება (დემო)</button>
          )}
        </div>

        <Card className="flex items-center gap-3">
          <span className={`flex size-9 shrink-0 items-center justify-center rounded-full ${s.connected ? "bg-allow-tint text-allow" : "bg-block-tint text-block"}`} aria-hidden>
            {s.connected ? <WifiHigh size={20} /> : <WifiSlash size={20} />}
          </span>
          <div>
            <p className="text-[14px] font-semibold">{s.connected ? "კავშირი არის" : "კავშირი არ არის"}</p>
            <p className="text-xs text-muted">{s.connected ? "ცვლილებებს მაშინვე ხედავ" : "სერვისები გაშვებულია? (docker compose ps)"}</p>
          </div>
        </Card>

        <AddressBook />

        <AssistantLimits />

        <div className="pt-3">
          <h2 className="text-[16px] font-semibold">სატესტო გარემო</h2>
          <p className="text-xs text-muted">აქედან ამოწმებ, როგორ იქცევა მანდატური, როცა რამე ისე არ მიდის.</p>
        </div>

        <TestCatalogs />

        <Card>
          <Label>სატესტო ბარათი: რას უპასუხებს ბანკი</Label>
          <div className="mt-2 space-y-1.5">
            {tokens.map(([t, label, hint, Glyph]) => {
              const on = w?.provider === "mock" && w.mock_token === t;
              return (
                <button key={t} onClick={() => api.put("/wallet", { provider: "mock", mock_token: t })} aria-pressed={on}
                        className={`flex w-full items-center gap-3 rounded-xl border-2 px-3 py-2.5 text-left ${on ? "border-ink bg-paper" : "border-transparent bg-stone hover:border-line"}`}>
                  <Glyph size={22} className={t === "tok_ok" ? "text-allow" : t === "tok_declined" ? "text-block" : t === "tok_expired" ? "text-faint" : "text-ask"} aria-hidden />
                  <span className="min-w-0 flex-1">
                    <span className="block text-[14px] font-semibold">{label}</span>
                    <span className="block text-xs text-muted">{hint}</span>
                  </span>
                  <span className={`flex size-5 items-center justify-center rounded-full border-2 ${on ? "border-ink bg-ink text-white" : "border-line"}`} aria-hidden>
                    {on && <Check size={12} weight="bold" />}
                  </span>
                </button>
              );
            })}
            {w?.flitt_enabled && (
              <button
                onClick={async () => {
                  if (w.flitt_ready) await api.put("/wallet", { provider: "flitt" });
                  else window.location.href = (await api.post<{ checkout_url: string }>("/wallet/flitt/enrol")).checkout_url;
                }}
                aria-pressed={w.provider === "flitt"}
                className={`w-full rounded-xl border-2 px-3 py-2.5 text-left text-[14px] font-semibold ${w.provider === "flitt" ? "border-ink bg-paper" : "border-transparent bg-stone"}`}
              >
                {w.flitt_ready ? `Flitt (${w.flitt_card})` : "Flitt-ის სატესტო ბარათის მიბმა"}
              </button>
            )}
          </div>
        </Card>

        <Card>
          <Label>მაღაზიაში ფასის შეცვლა</Label>
          <p className="mt-0.5 text-xs text-muted">გააძვირე, სანამ აგენტი იხდის, და კალათა დაიბლოკება. გააიაფე, და „იყიდე, როცა გაიაფდება“ შესრულდება.</p>
          <form onSubmit={changePrice} className="mt-3 grid grid-cols-2 gap-2">
            <label className="col-span-2 text-xs text-muted">მაღაზია
              <select value={merchant} onChange={(e) => setMerchant(e.target.value)} className={`${field} mt-1`}>
                {TEST_SHOPS.map((k) => <option key={k} value={k}>{MERCHANTS[k]}</option>)}
              </select>
            </label>
            <label className="text-xs text-muted">პროდუქტის კოდი
              <input value={sku} onChange={(e) => setSku(e.target.value)} className={`${field} mt-1`} aria-label="SKU" placeholder="sh-822" />
            </label>
            <label className="text-xs text-muted">ახალი ფასი, ₾
              <input value={price} onChange={(e) => setPrice(e.target.value)} className={`${field} mt-1 num`} aria-label="ახალი ფასი, ₾" inputMode="decimal" />
            </label>
            <button className="col-span-2 rounded-xl bg-ink px-3 py-2.5 text-[14px] font-semibold text-white hover:bg-ink-2">ფასის შეცვლა</button>
          </form>
          <p className="mt-2 text-xs text-faint">კოდები: კედები sh-822 (სპორტის მაღაზია), გრამატიკა bk-104 (წიგნის მაღაზია), რძე gr-702 (სუპერმარკეტი).</p>
          {msg && <p role="status" className="mt-2 rounded-xl bg-allow-tint px-3 py-2 text-xs text-allow-text">{msg}</p>}
        </Card>
      </div>
    </Screen>
  );
}
