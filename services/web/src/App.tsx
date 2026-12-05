import { useCallback, useEffect, useState } from "react";
import { Bank, Sparkle } from "@phosphor-icons/react";
import { BottomNav } from "./components/ui";
import type { MandateView } from "./lib/api";
import type { PermissionRequest } from "./lib/demo";
import { go, useControlState, useRoute, useUserKey } from "./lib/hooks";
import { AgentRun } from "./screens/AgentRun";
import { Approval } from "./screens/Approval";
import { Assistant } from "./screens/Assistant";
import { Blocked } from "./screens/Blocked";
import { Home } from "./screens/Home";
import { Journal } from "./screens/Journal";
import { Mandates, groupOrders } from "./screens/Mandates";
import { NewMandate } from "./screens/NewMandate";
import { Permission } from "./screens/Permission";
import { Profile } from "./screens/Profile";

/**
 * Two parties on one page, so the jury can see who does what:
 *   left   the AI assistant (simulated): finds, asks, offers; it cannot pay
 *   right  the buyer's bank, where Mandaturi runs: permissions, approvals, orders, refunds
 * On a phone, a switch at the top shows one at a time.
 *
 * Bank routes:
 *   #/home            what needs you, what is under way
 *   #/request         the assistant asks for a permission (the mandate)
 *   #/agent/<id>      one order: what was allowed, what happened
 *   #/approval/<id>   a payment over the limit waits for you
 *   #/blocked/<id>    what the firewall kept away
 *   #/mandates, #/journal, #/profile
 *   #/ask/<task>      opens the assistant with a request (links, tests)
 *   #/new/<task>      a broad permission by hand
 */
export default function App() {
  const route = useRoute();
  const { key, resetForDemo } = useUserKey();
  const s = useControlState();
  const signer = key.state === "ready" ? key.signer : null;
  const [pane, setPane] = useState<"assistant" | "bank">("assistant");
  const [request, setRequest] = useState<PermissionRequest | null>(null);
  const [seed, setSeed] = useState<{ task: string; n: number } | null>(null);
  const asking = request?.status === "pending" ? 1 : 0;
  const pending = groupOrders(s).waiting.length + asking;

  const openBank = useCallback((to?: string) => {
    setPane("bank");
    if (to) window.location.hash = `/${to}`;
  }, []);

  useEffect(() => {
    if (route.name !== "ask") return;
    setPane("assistant");
    if (route.id) setSeed({ task: route.id, n: Date.now() });
    go("home");
  }, [route.name, route.id]);

  function onRequest(r: PermissionRequest) {
    setRequest(r);
    openBank("request"); // like a push notification: the bank app opens on the request
  }
  function onApproved(m: MandateView) {
    setRequest((r) => (r ? { ...r, status: "approved", mandateId: m.mandate_id } : r));
    void s.refresh();
    go("agent", m.mandate_id);
    setPane("assistant"); // on a phone, back to the chat to watch it work
  }
  function onDenied() {
    setRequest((r) => (r ? { ...r, status: "denied" } : r));
    go("home");
    setPane("assistant");
  }

  let screen;
  switch (route.name) {
    case "request":
      screen = <Permission request={request} signer={signer} onApproved={onApproved} onDenied={onDenied} />;
      break;
    case "new":
      screen = <NewMandate signer={signer} task={route.id} onCreated={() => void s.refresh()} />;
      break;
    case "agent":
      screen = <AgentRun s={s} id={route.id} signer={signer} />;
      break;
    case "approval":
      screen = <Approval s={s} id={route.id} signer={signer} />;
      break;
    case "blocked":
      screen = <Blocked s={s} id={route.id} />;
      break;
    case "journal":
      screen = <Journal s={s} />;
      break;
    case "mandates":
      screen = <Mandates s={s} onNew={() => setPane("assistant")} />;
      break;
    case "profile":
      screen = <Profile s={s} signer={signer} keyState={key.state} resetKeys={resetForDemo} />;
      break;
    default:
      screen = <Home s={s} request={request} />;
  }

  const tab = ["home", "mandates", "journal", "profile"].includes(route.name) ? route.name
    : ["agent", "approval", "blocked"].includes(route.name) ? "mandates" : "home";

  return (
    <>
      <div className="sticky top-0 z-20 grid h-[3.25rem] grid-cols-2 gap-1 border-b border-line bg-paper p-1.5 lg:hidden" role="tablist">
        <button role="tab" aria-selected={pane === "assistant"} onClick={() => setPane("assistant")}
                className={`flex items-center justify-center gap-1.5 rounded-xl text-[13px] font-semibold ${pane === "assistant" ? "bg-ink text-white" : "text-muted"}`}>
          <Sparkle size={16} weight="fill" /> ასისტენტი
        </button>
        <button role="tab" aria-selected={pane === "bank"} onClick={() => setPane("bank")}
                className={`relative flex items-center justify-center gap-1.5 rounded-xl text-[13px] font-semibold ${pane === "bank" ? "bg-ink text-white" : "text-muted"}`}>
          <Bank size={16} weight="fill" /> ბანკი · მანდატური
          {pending > 0 && <span className="rounded-full bg-ask px-1.5 text-[10px] text-white num">{pending}</span>}
        </button>
      </div>

      <aside className={`${pane === "assistant" ? "" : "hidden"} lg:fixed lg:inset-y-0 lg:left-0 lg:z-10 lg:block lg:w-[420px] lg:border-r lg:border-line`}>
        <Assistant s={s} request={request} onRequest={onRequest} openBank={openBank} seed={seed} />
      </aside>

      <main className={`${pane === "bank" ? "" : "hidden"} lg:block lg:pl-[420px]`}>
        <BottomNav active={tab} badge={pending} />
        {key.state === "error" && (
          <div role="alert" className="mx-auto mt-4 max-w-[520px] rounded-2xl bg-block-tint p-4 text-[13px] text-block-text">
            კონტროლის სერვისთან კავშირი ვერ დამყარდა. შეამოწმე, რომ სერვისები გაშვებულია (docker compose ps).
          </div>
        )}
        {key.state === "conflict" && route.name !== "profile" && (
          <div role="alert" className="mx-auto mt-4 max-w-[520px] rounded-2xl bg-ask-tint p-4 text-[13px] text-ask-text">
            ამ მომხმარებელს სხვა ბრაუზერის გასაღები აქვს. <button onClick={resetForDemo} className="font-semibold underline">გასუფთავება (დემო)</button>
          </div>
        )}
        {screen}
      </main>
    </>
  );
}
