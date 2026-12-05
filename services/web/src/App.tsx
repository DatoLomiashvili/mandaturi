import { BottomNav } from "./components/ui";
import { go, useControlState, useRoute, useUserKey } from "./lib/hooks";
import { AgentRun } from "./screens/AgentRun";
import { Approval } from "./screens/Approval";
import { Ask } from "./screens/Ask";
import { Blocked } from "./screens/Blocked";
import { Home } from "./screens/Home";
import { Journal } from "./screens/Journal";
import { Mandates, groupOrders } from "./screens/Mandates";
import { NewMandate } from "./screens/NewMandate";
import { Profile } from "./screens/Profile";

/**
 * The app follows the brandbook's screens: one thing at a time.
 *   #/home            მთავარი (page 8)
 *   #/ask/<task>      რა გიყიდო: questions, shortlist, sign for exact items
 *   #/new/<task>      a broad mandate, by hand (page 3)
 *   #/agent/<id>      what the agent did (pages 9–10)
 *   #/approval/<id>   საჭიროა შენი დასტური (page 5)
 *   #/blocked/<id>    მანიპულაცია დაიბლოკა (page 6)
 *   #/journal         კონტროლის პანელი (page 7)
 *   #/mandates, #/profile
 */
export default function App() {
  const route = useRoute();
  const { key, resetForDemo } = useUserKey();
  const s = useControlState();
  const signer = key.state === "ready" ? key.signer : null;
  const pending = groupOrders(s).waiting.length;

  let screen;
  switch (route.name) {
    case "ask":
      screen = <Ask signer={signer} task={route.id} onCreated={(m) => { void s.refresh(); go("agent", m.mandate_id); }} />;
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

  const tab = ["home", "mandates", "journal", "profile"].includes(route.name) ? route.name : ["agent", "approval", "blocked"].includes(route.name) ? "mandates" : "home";
  return (
    <>
      <div className="lg:pl-60">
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
      </div>
      <BottomNav active={tab} badge={pending} />
    </>
  );
}
