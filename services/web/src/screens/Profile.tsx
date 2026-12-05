import { useState } from "react";
import { Check, CheckCircle, HourglassMedium, Key, Prohibit, WifiHigh, WifiSlash, XCircle } from "@phosphor-icons/react";
import { Card, Label, Screen, TopBar } from "../components/ui";
import { api } from "../lib/api";
import type { ControlState, Signer } from "../lib/hooks";
import { MERCHANTS } from "../lib/text";

/** Your key and the test environment, kept out of the main flow. */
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

        <div className="pt-3">
          <h2 className="text-[16px] font-semibold">სატესტო გარემო</h2>
          <p className="text-xs text-muted">აქედან ამოწმებ, როგორ იქცევა მანდატური, როცა რამე ისე არ მიდის.</p>
        </div>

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
                {Object.entries(MERCHANTS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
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
