import { useEffect, useRef, useState } from "react";
import { Icon, type IconName } from "../components/ui";
import { call, onNative } from "../lib/bridge";
import type { BubbleKind } from "../lib/types";

interface NativeBubble {
  text: string;
  kind: string;
  title?: string | null;
  duration_ms?: number;
  durationMs?: number;
}

const KIND: Record<
  BubbleKind,
  { icon: IconName; ring: string; glow: string; label: string }
> = {
  info: {
    icon: "info",
    ring: "border-astra-300/25",
    glow: "shadow-[0_18px_50px_-18px_rgba(34,211,238,0.55)]",
    label: "Astra",
  },
  message: {
    icon: "sparkle",
    ring: "border-astra-300/30",
    glow: "shadow-[0_18px_50px_-18px_rgba(34,211,238,0.6)]",
    label: "Astra",
  },
  success: {
    icon: "check",
    ring: "border-emerald-400/30",
    glow: "shadow-[0_18px_50px_-18px_rgba(16,185,129,0.55)]",
    label: "Done",
  },
  error: {
    icon: "alert",
    ring: "border-rose-400/30",
    glow: "shadow-[0_18px_50px_-18px_rgba(244,63,94,0.5)]",
    label: "Attention",
  },
  reminder: {
    icon: "calendar",
    ring: "border-amber-300/30",
    glow: "shadow-[0_18px_50px_-18px_rgba(251,191,36,0.45)]",
    label: "Reminder",
  },
  working: {
    icon: "activity",
    ring: "border-nova/30",
    glow: "shadow-[0_18px_50px_-18px_rgba(167,139,250,0.5)]",
    label: "Working",
  },
  research: {
    icon: "eye",
    ring: "border-astra-300/25",
    glow: "shadow-[0_18px_50px_-18px_rgba(34,211,238,0.45)]",
    label: "Research",
  },
};

export function BubbleView() {
  const [bubble, setBubble] = useState<NativeBubble | null>(null);
  const timer = useRef<number | null>(null);

  useEffect(() => {
    const show = (payload: NativeBubble | null) => {
      if (!payload || !payload.text) return;
      if (timer.current) window.clearTimeout(timer.current);
      setBubble(payload);
      const ms = payload.durationMs ?? payload.duration_ms ?? 6500;
      timer.current = window.setTimeout(() => {
        setBubble(null);
        void call("hide_bubble");
      }, Math.max(2000, ms));
    };

    void call<NativeBubble>("get_bubble").then((payload) => {
      if (payload) show(payload);
    });
    const off = onNative<NativeBubble>("astra://bubble", show);

    return () => {
      if (timer.current) window.clearTimeout(timer.current);
      void off.then((unlisten) => unlisten());
    };
  }, []);

  if (!bubble) return <div className="h-screen w-screen" />;

  const kind = (bubble.kind as BubbleKind) in KIND ? (bubble.kind as BubbleKind) : "info";
  const style = KIND[kind];

  return (
    <div className="flex h-screen w-screen items-end justify-center pb-2">
      <div
        className={`relative w-[340px] animate-fade-up rounded-2xl border bg-[#080f18]/95 px-3 py-2.5 backdrop-blur-xl ${style.ring} ${style.glow}`}
      >
        <div className="flex items-start gap-2.5">
          <span className="mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-lg border border-white/10 bg-white/[0.05] text-astra-200">
            <Icon name={style.icon} size={13} />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex items-baseline justify-between gap-2">
              <span className="truncate text-[11px] font-semibold text-slate-100">
                {bubble.title || style.label}
              </span>
              <span className="shrink-0 font-mono text-[8.5px] uppercase tracking-wider text-slate-500">
                {kind}
              </span>
            </div>
            <p className="mt-0.5 line-clamp-3 selectable text-[11.5px] leading-relaxed text-slate-300">
              {bubble.text}
            </p>
          </div>
        </div>
        <span className="absolute -bottom-[5px] left-1/2 h-2.5 w-2.5 -translate-x-1/2 rotate-45 border-b border-r border-white/10 bg-[#080f18]" />
      </div>
    </div>
  );
}
