import { BottomNav } from "./components/ui";
import type { MandateView } from "./lib/api";
import { go, useControlState, useRoute, useUserKey } from "./lib/hooks";
import { AgentRun } from "./screens/AgentRun";
import { Approval } from "./screens/Approval";
import { Blocked } from "./screens/Blocked";
import { Home } from "./screens/Home";
import { Journal } from "./screens/Journal";
import { Mandates, groupOrders } from "./screens/Mandates";
import { NewMandate } from "./screens/NewMandate";
import { Permission } from "./screens/Permission";
import { Profile } from "./screens/Profile";

/**
 * The buyer's bank app, where Mandaturi runs. The shopping assistant is the buyer's own Claude,
 * connected over MCP (services/agent/app/mcp_server.py); it asks for permissions, and they are
 * approved, refused and followed here.
 *
 * Bank routes:
 *   #/home            what needs you, what is under way
 *   #/request/<id>    an assistant asks for a permission (the mandate): the simulated one on the
 *                     left, or the user's own Claude connected over MCP (services/agent/app/mcp_server.py)
 *   #/agent/<id>      one order: what was allowed, what happened
 *   #/approval/<id>   a payment over the limit waits for you
 *   #/blocked/<id>    what the firewall kept away
 *   #/mandates, #/journal, #/profile
 *   #/new/<task>      a broad permission by hand
 */
export default function App() {
  const route = useRoute();
  const { key, resetForDemo } = useUserKey();
  const s = useControlState();
  const signer = key.state === "ready" ? key.signer : null;
  const asking = s.requests.filter((r) => r.status === "pending").length;
  const pending = groupOrders(s).waiting.length + asking;

  function onApproved(m: MandateView) {
    void s.refresh();
    go("agent", m.mandate_id);
  }
  function onDenied() {
    go("home");
  }

  let screen;
  switch (route.name) {
    case "request":
      screen = <Permission s={s} id={route.id} signer={signer} onApproved={onApproved} onDenied={onDenied} />;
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
      screen = <Mandates s={s} />;
      break;
    case "profile":
      screen = <Profile s={s} signer={signer} keyState={key.state} resetKeys={resetForDemo} />;
      break;
    default:
      screen = <Home s={s} />;
  }

  const tab = ["home", "mandates", "journal", "profile"].includes(route.name) ? route.name
    : ["agent", "approval", "blocked"].includes(route.name) ? "mandates" : "home";

  return (
    <>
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
    </>
  );
}
