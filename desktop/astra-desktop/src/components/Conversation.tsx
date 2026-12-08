import { useEffect, useRef, useState } from "react";
import type { ChatMessage } from "../lib/types";
import { Icon, Spinner, StatusDot } from "./ui";

function timeLabel(at: number) {
  return new Date(at).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function MessageList({
  messages,
  empty,
  className = "",
}: {
  messages: ChatMessage[];
  empty?: React.ReactNode;
  className?: string;
}) {
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [messages.length, messages[messages.length - 1]?.text]);

  if (!messages.length) {
    return <div className={className}>{empty}</div>;
  }

  return (
    <div className={`space-y-3 ${className}`}>
      {messages.map((message) => {
        const isUser = message.role === "user";
        return (
          <div
            key={message.id}
            className={`flex gap-2 ${isUser ? "justify-end" : "justify-start"}`}
          >
            {!isUser && (
              <span className="mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-lg border border-astra-300/20 bg-astra-400/[0.08] text-astra-200">
                <Icon name="sparkle" size={13} />
              </span>
            )}
            <div
              className={`max-w-[86%] selectable rounded-2xl px-3 py-2 text-[12.5px] leading-relaxed ${
                isUser
                  ? "rounded-br-md border border-white/10 bg-white/[0.07] text-slate-100"
                  : message.failed
                    ? "rounded-bl-md border border-rose-400/25 bg-rose-500/[0.08] text-rose-100"
                    : "rounded-bl-md border border-astra-300/12 bg-astra-400/[0.055] text-slate-200"
              }`}
            >
              <p className="whitespace-pre-wrap">
                {message.text || (message.streaming ? "" : "…")}
                {message.streaming && (
                  <span className="ml-0.5 inline-block h-3 w-[2px] animate-pulse bg-astra-300 align-middle" />
                )}
              </p>
              {message.streaming && !message.text && (
                <span className="flex items-center gap-1.5 py-0.5 text-[11px] text-slate-400">
                  <Spinner size={11} /> Astra is thinking
                </span>
              )}
              <div className="mt-1 text-right font-mono text-[9.5px] text-slate-500">
                {timeLabel(message.at)}
              </div>
            </div>
          </div>
        );
      })}
      <div ref={bottomRef} />
    </div>
  );
}

export function AgentStatus({
  task,
  progress,
  onCancel,
  streaming,
}: {
  task: string | null;
  progress: number;
  onCancel: () => void;
  streaming: boolean;
}) {
  if (!task && !streaming) return null;
  return (
    <div className="animate-fade-up rounded-xl border border-astra-300/20 bg-astra-400/[0.06] px-3 py-2">
      <div className="flex items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2">
          <Spinner size={12} />
          <span className="truncate text-[11.5px] font-medium text-astra-100">
            {task ?? "Astra is responding"}
          </span>
        </div>
        <button
          type="button"
          onClick={onCancel}
          className="shrink-0 rounded-md border border-white/10 px-1.5 py-0.5 text-[10px] text-slate-300 transition hover:border-rose-400/30 hover:text-rose-200"
        >
          Cancel
        </button>
      </div>
      <div className="mt-2 h-0.5 overflow-hidden rounded-full bg-white/10">
        <div
          className="h-full rounded-full bg-gradient-to-r from-astra-400 to-nova transition-all duration-500"
          style={{ width: `${Math.max(8, Math.min(100, progress * 100))}%` }}
        />
      </div>
    </div>
  );
}

export function Composer({
  onSend,
  streaming,
  listening,
  micActive,
  onMic,
  handsFree,
  onToggleHandsFree,
  onCancel,
  compact = false,
  placeholder = "Ask Astra, or hold the mic…",
  autoFocus = false,
}: {
  onSend: (text: string) => void;
  streaming: boolean;
  listening: boolean;
  micActive: boolean;
  onMic: () => void;
  handsFree: boolean;
  onToggleHandsFree: () => void;
  onCancel: () => void;
  compact?: boolean;
  placeholder?: string;
  autoFocus?: boolean;
}) {
  const [text, setText] = useState("");
  const inputRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    if (autoFocus) inputRef.current?.focus();
  }, [autoFocus]);

  const submit = () => {
    const value = text.trim();
    if (!value || streaming) return;
    onSend(value);
    setText("");
    requestAnimationFrame(() => {
      if (inputRef.current) inputRef.current.style.height = "auto";
    });
  };

  return (
    <div className="border-t border-white/[0.06] px-3 pb-3 pt-2.5">
      <div
        className={`flex items-end gap-1.5 rounded-2xl border border-white/10 bg-black/35 px-2 py-1.5 transition focus-within:border-astra-300/40 focus-within:ring-2 focus-within:ring-astra-400/10 ${
          listening ? "border-astra-300/40" : ""
        }`}
      >
        <button
          type="button"
          onClick={onMic}
          title={listening ? "Stop listening" : "Push to talk"}
          aria-label={listening ? "Stop listening" : "Push to talk"}
          className={`relative grid h-8 w-8 shrink-0 place-items-center rounded-xl border transition ${
            listening
              ? "border-rose-400/40 bg-rose-500/15 text-rose-200"
              : "border-white/10 bg-white/[0.04] text-slate-300 hover:border-astra-300/40 hover:text-astra-200"
          }`}
        >
          {listening && (
            <span className="absolute inset-0 animate-ping rounded-xl border border-rose-400/30" />
          )}
          <Icon name={listening ? "wave" : "mic"} size={15} />
        </button>

        <textarea
          ref={inputRef}
          rows={1}
          value={text}
          onChange={(event) => {
            setText(event.target.value);
            const target = event.target;
            target.style.height = "auto";
            target.style.height = `${Math.min(compact ? 92 : 140, target.scrollHeight)}px`;
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              submit();
            }
            if (event.key === "Escape") {
              event.preventDefault();
              onCancel();
            }
          }}
          placeholder={placeholder}
          className="selectable max-h-[140px] min-h-[30px] flex-1 resize-none bg-transparent px-1 py-1.5 text-[12.5px] leading-relaxed text-slate-100 outline-none placeholder:text-slate-500"
        />

        {streaming ? (
          <button
            type="button"
            onClick={onCancel}
            title="Cancel"
            aria-label="Cancel response"
            className="grid h-8 w-8 shrink-0 place-items-center rounded-xl border border-rose-400/30 bg-rose-500/10 text-rose-200 transition hover:bg-rose-500/20"
          >
            <Icon name="close" size={14} />
          </button>
        ) : (
          <button
            type="button"
            onClick={submit}
            disabled={!text.trim()}
            title="Send"
            aria-label="Send message"
            className="grid h-8 w-8 shrink-0 place-items-center rounded-xl border border-astra-300/30 bg-astra-400/15 text-astra-100 transition hover:bg-astra-400/25 disabled:cursor-not-allowed disabled:opacity-40"
          >
            <Icon name="send" size={14} />
          </button>
        )}
      </div>

      <div className="mt-2 flex items-center justify-between px-0.5 text-[10px] text-slate-500">
        <button
          type="button"
          onClick={onToggleHandsFree}
          className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 transition ${
            handsFree
              ? "border-astra-300/35 bg-astra-400/10 text-astra-200"
              : "border-white/8 text-slate-400 hover:border-white/15 hover:text-slate-200"
          }`}
          title="Hands-free wake word listening"
        >
          <StatusDot tone={handsFree ? "busy" : "idle"} pulse={handsFree} />
          {handsFree ? "Hands-free on" : "Hands-free off"}
        </button>
        <span className="font-mono">
          {streaming ? "Esc cancels" : "Enter sends · Shift+Enter newline"}
        </span>
      </div>
    </div>
  );
}
