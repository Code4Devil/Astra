import { useEffect } from "react";
import { currentView, isTauri } from "./lib/bridge";
import { startTelemetry } from "./lib/telemetry";
import { BubbleView } from "./views/BubbleView";
import { CompanionView } from "./views/CompanionView";
import { ExpandedView } from "./views/ExpandedView";
import { PanelView } from "./views/PanelView";
import { SettingsView } from "./views/SettingsView";

const VIEWS = ["companion", "panel", "expanded", "settings", "bubble"] as const;

export default function App() {
  const view = currentView();

  useEffect(() => {
    const stop = startTelemetry();
    return stop;
  }, []);

  useEffect(() => {
    document.documentElement.dataset.view = view;
  }, [view]);

  const surface = (() => {
    switch (view) {
      case "panel":
        return <PanelView />;
      case "expanded":
        return <ExpandedView />;
      case "settings":
        return <SettingsView />;
      case "bubble":
        return <BubbleView />;
      default:
        return <CompanionView />;
    }
  })();

  return (
    <>
      {surface}
      {!isTauri && (
        <div className="fixed bottom-1 left-1 z-50 flex gap-1 rounded-full border border-white/10 bg-black/70 px-2 py-1 text-[9px] text-slate-400 backdrop-blur">
          <span className="text-slate-500">Preview</span>
          {VIEWS.map((name) => (
            <a
              key={name}
              href={`?view=${name}`}
              className={`rounded-full px-1.5 py-0.5 capitalize ${
                view === name ? "bg-astra-400/20 text-astra-200" : "hover:text-slate-200"
              }`}
            >
              {name}
            </a>
          ))}
        </div>
      )}
    </>
  );
}
