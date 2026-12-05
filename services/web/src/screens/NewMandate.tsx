import { MandateForm } from "../components/MandateForm";
import { Card, Screen, TopBar } from "../components/ui";
import { go, type Signer } from "../lib/hooks";

export function NewMandate({ signer, task, onCreated }: { signer: Signer | null; task?: string; onCreated: () => void }) {
  return (
    <Screen>
      <TopBar title="არჩევანი აგენტს მივანდო" back={() => window.history.length > 1 ? window.history.back() : go("home")} />
      {signer ? (
        <MandateForm
          signer={signer}
          initialTask={task}
          onCreated={(m) => {
            onCreated();
            go("agent", m.mandate_id);
          }}
        />
      ) : (
        <Card className="text-[13px] text-muted">გასაღები მზადდება… მანდატის ხელმოწერა მის შემდეგ შეგეძლება.</Card>
      )}
    </Screen>
  );
}
