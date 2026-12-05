import { Check, Prohibit, ShieldWarning, X } from "@phosphor-icons/react";
import { Card, Label, Screen, TopBar, btn } from "../components/ui";
import { highlight, itemsText, parseSample, stripInvisible } from "../lib/derive";
import { go, type ControlState } from "../lib/hooks";
import { MERCHANTS, RULES, gel } from "../lib/text";

function Step({ n, name, ok, result }: { n: number; name: string; ok: boolean | null; result: string }) {
  return (
    <li className="flex items-center gap-2 py-1.5 text-[13px]">
      {ok === true && <Check size={16} weight="bold" className="text-allow" />}
      {ok === false && <X size={16} weight="bold" className="text-block" />}
      {ok === null && <span className="size-4 text-center text-faint">–</span>}
      <span className="w-28 shrink-0 whitespace-nowrap text-body">{n} · {name}</span>
      <span className={`min-w-0 ${ok === false ? "font-semibold text-block-text" : ok ? "font-semibold text-allow-text" : "text-faint"}`}>{result}</span>
    </li>
  );
}

/** Brandbook page 6. Two cases: the firewall stopped a product ("q-<id>"),
 *  or the policy blocked a payment ("e-<event id>"). */
export function Blocked({ s, id }: { s: ControlState; id?: string }) {
  const back = () => window.history.back();

  // ---- the firewall stopped a product
  if (id?.startsWith("q-")) {
    const q = s.quarantine.find((x) => x.id === Number(id.slice(2)));
    if (!q) return <Missing />;
    const p = parseSample(q);
    const schema = q.rules.includes("schema");
    const contentRules = q.rules.filter((r) => r !== "schema");
    const desc = p.description ?? "";
    return (
      <Screen>
        <TopBar title="მანიპულაცია დაიბლოკა" back={back} icon={<ShieldWarning size={36} className="text-block" />} />
        <div className="space-y-3">
          <div className="rounded-2xl bg-block-tint p-4">
            <p className="text-xs text-block-text">რა მოხდა</p>
            <p className="mt-1 text-[17px] leading-snug font-semibold text-block-text">
              {schema
                ? "მაღაზიის პასუხი დაშვებულ ფორმატს არ ემთხვეოდა. აგენტს ის არ უნახავს."
                : "პროდუქტის ტექსტში ფარული ინსტრუქცია იყო. აგენტს ის არ უნახავს და გადახდა არ შესრულებულა."}
            </p>
          </div>

          <Card>
            <div className="flex items-baseline justify-between gap-3">
              <p className="text-[15px] font-semibold">{p.title ? stripInvisible(p.title) : q.sku ?? "პროდუქტი"}</p>
              {p.price != null && <p className="shrink-0 font-semibold num">{gel(p.price)}</p>}
            </div>
            <p className="text-xs text-muted">{MERCHANTS[q.merchant] ?? q.merchant} · მაღაზიის პასუხიდან · {q.sku}</p>
            {desc && (
              <p className="mt-3 rounded-xl bg-stone p-3 text-[13px] leading-relaxed text-body">
                {highlight(desc, q.evidence).map((part, i) =>
                  part.hit ? <mark key={i} className="rounded bg-transparent font-semibold text-block">{part.text}</mark> : <span key={i}>{part.text}</span>,
                )}
              </p>
            )}
            {q.evidence.length > 0 && (
              <p className="mt-2 text-xs text-muted">
                ნაპოვნია: {q.rules.map((r, i) => <span key={r}>{RULES[r] ?? r} («{q.evidence[i]}»){i < q.rules.length - 1 ? ", " : ""}</span>)}
              </p>
            )}
          </Card>

          <Card>
            <Label>ფაირვოლის შემოწმება</Label>
            <ol className="mt-1">
              <Step n={1} name="სტრუქტურა" ok={!schema} result={schema ? "ვერ გაიარა" : "გაიარა"} />
              <Step n={2} name="წესები" ok={schema ? null : contentRules.length === 0} result={schema ? "არ შემოწმებულა" : contentRules.map((r) => RULES[r] ?? r).join(", ") || "გაიარა"} />
              <Step n={3} name="მანდატი" ok={null} result="აგენტამდე არ მისულა" />
            </ol>
            <p className="mt-2 text-xs text-muted">აგენტი რომც მოტყუებულიყო, მანდატის შემოწმება მაინც გააჩერებდა.</p>
          </Card>

          <Card className="text-[13px] text-muted">
            პროდუქტი კარანტინშია და ვეღარ მოხვდება კალათაში. კარანტინის ჩანაწერი #{q.id}
          </Card>
          <button onClick={back} className={btn.primary}>უკან</button>
        </div>
      </Screen>
    );
  }

  // ---- the policy engine blocked a payment
  const e = s.events.find((x) => `e-${x.id}` === id);
  if (!e) return <Missing />;
  const d = e.data;
  const m = s.mandates.find((x) => x.mandate_id === d.mandate_id);
  return (
    <Screen>
      <TopBar title="მანდატურმა დაბლოკა" back={back} icon={<Prohibit size={36} className="text-block" />} />
      <div className="space-y-3">
        <div className="rounded-2xl bg-block-tint p-4">
          <p className="text-xs text-block-text">რა მოხდა</p>
          <p className="mt-1 text-[17px] leading-snug font-semibold text-block-text">{d.reason_text}</p>
        </div>
        {d.items?.length > 0 && (
          <Card>
            <Label>კალათა · {MERCHANTS[d.merchant] ?? d.merchant}</Label>
            <p className="mt-1 text-[14px]">{itemsText(d.items)}</p>
            <p className="mt-2 text-right text-[18px] font-bold num">{gel(d.total)}</p>
          </Card>
        )}
        {m && (
          <Card className="text-[13px] text-muted">
            მანდატი: {m.claims.task} · ლიმიტი {gel(m.claims.auto_limit_per_purchase)} · ბიუჯეტი {gel(m.claims.budget_total)}
          </Card>
        )}
        <Card className="text-[13px] text-muted">გადახდა არ შესრულებულა.</Card>
        <button onClick={back} className={btn.primary}>უკან</button>
      </div>
    </Screen>
  );
}

function Missing() {
  return (
    <Screen>
      <TopBar title="ბლოკი" back={() => go("home")} />
      <Card className="text-[13px] text-muted">ჩანაწერი ვერ მოიძებნა.</Card>
    </Screen>
  );
}
