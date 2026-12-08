import { useCallback, useEffect, useRef, useState } from "react";
import { AstraOrb } from "../components/AstraOrb";
import { Icon } from "../components/ui";
import { call, startDrag, isTauri } from "../lib/bridge";
import { useAstra } from "../lib/store";
import { useAstraState } from "../lib/useAstraState";

const CAPTIONS: Record<string, string> = {
  LISTENING: "Listening",
  THINKING: "Thinking",
  SPEAKING: "Speaking",
  ERROR: "Needs attention",
  SLEEPING: "Resting",
};

export function CompanionView() {
  const state = useAstraState();
  const [menuOpen, setMenuOpen] = useState(false);

  const clickTimer = useRef<number | null>(null);
  const drag = useRef({ down: false, moved: false, x: 0, y: 0 });

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMenuOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const openPanel = useCallback(() => {
    void call("open_panel_command");
  }, []);

  const openExpanded = useCallback(() => {
    void call("open_expanded");
  }, []);

  const onPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    drag.current = {
      down: true,
      moved: false,
      x: event.clientX,
      y: event.clientY,
    };
    event.currentTarget.setPointerCapture(event.pointerId);
  };

  const onPointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    const current = drag.current;
    if (!current.down || current.moved) return;
    if (Math.hypot(event.clientX - current.x, event.clientY - current.y) > 7) {
      current.moved = true;
      void startDrag();
    }
  };

  const onPointerUp = (event: React.PointerEvent<HTMLDivElement>) => {
    const current = drag.current;
    drag.current.down = false;
    if ((event.target as HTMLElement).closest("[data-astra-menu]")) return;
    if (current.moved) return;

    if (clickTimer.current) {
      window.clearTimeout(clickTimer.current);
      clickTimer.current = null;
      openExpanded();
      return;
    }
    clickTimer.current = window.setTimeout(() => {
      clickTimer.current = null;
      openPanel();
    }, 235);
  };

  const caption = CAPTIONS[state];

  return (
    <div
      className="relative h-screen w-screen overflow-hidden"
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onContextMenu={(event) => {
        event.preventDefault();
        setMenuOpen((open) => !open);
      }}
    >
      <div className="pointer-events-none absolute inset-0 flex items-center justify-center p-2">
        <AstraOrb state={state} />
      </div>

      {caption && !menuOpen && (
        <div className="pointer-events-none absolute inset-x-0 bottom-0 flex justify-center">
          <span
            className={`animate-fade-in rounded-full border px-2 py-0.5 text-[9.5px] font-medium tracking-wide backdrop-blur-md ${
              state === "ERROR"
                ? "border-rose-400/30 bg-rose-950/70 text-rose-200"
                : state === "LISTENING"
                  ? "border-astra-300/35 bg-slate-950/70 text-astra-200"
                  : "border-white/10 bg-slate-950/70 text-slate-300"
            }`}
          >
            {state === "LISTENING" && (
              <span className="mr-1 inline-block h-1 w-1 animate-pulse rounded-full bg-astra-300" />
            )}
            {caption}
          </span>
        </div>
      )}

      {menuOpen && (
        <>
          <button
            type="button"
            aria-label="Close menu"
            className="absolute inset-0 z-10 cursor-default"
            onClick={() => setMenuOpen(false)}
          />
          <div
            data-astra-menu
            className="absolute inset-x-1 top-1 z-20 animate-fade-up overflow-hidden rounded-xl border border-astra-300/20 bg-[#080f18]/95 p-1 shadow-glass backdrop-blur-xl"
          >
            <MenuItem
              icon="message"
              label="Open panel"
              onClick={() => {
                setMenuOpen(false);
                openPanel();
              }}
            />
            <MenuItem
              icon="expand"
              label="Expand Astra"
              onClick={() => {
                setMenuOpen(false);
                openExpanded();
              }}
            />
            <MenuItem
              icon="sliders"
              label="Settings"
              onClick={() => {
                setMenuOpen(false);
                void call("open_settings");
              }}
            />
            <div className="my-1 h-px bg-white/[0.07]" />
            <MenuItem
              icon="eye"
              label="Hide Astra"
              onClick={() => {
                setMenuOpen(false);
                void call("hide_companion");
              }}
            />
            <MenuItem
              icon="power"
              label="Quit"
              danger
              onClick={() => {
                setMenuOpen(false);
                void call("quit_app");
              }}
            />
            {!isTauri && (
              <p className="px-2 py-1 text-[9px] text-slate-500">
                Desktop actions need the Tauri shell.
              </p>
            )}
          </div>
        </>
      )}
    </div>
  );
}

function MenuItem({
  icon,
  label,
  onClick,
  danger = false,
}: {
  icon: "message" | "expand" | "sliders" | "eye" | "power";
  label: string;
  onClick: () => void;
  danger?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[11px] transition ${
        danger
          ? "text-rose-300 hover:bg-rose-500/10"
          : "text-slate-200 hover:bg-white/[0.06]"
      }`}
    >
      <Icon name={icon} size={12} className="opacity-70" />
      {label}
    </button>
  );
}
