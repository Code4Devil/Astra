import { useCallback, useEffect, useRef, useState } from "react";
import { AstraCharacter } from "../components/AstraCharacter";
import { AgentStatus, Composer, MessageList } from "../components/Conversation";
import {
  Chip,
  Icon,
  IconButton,
  StateChip,
  StatusDot,
} from "../components/ui";
import { announce } from "../lib/announce";
import {
  getBriefing,
  getChatHistory,
  getNotifications,
  getUnreadMail,
  setFullAstra,
  startFocusTimer,
} from "../lib/api";
import { call, onNative } from "../lib/bridge";
import { compactList } from "../lib/format";
import {
  addMessage,
  getState,
  setVoice,
  updateSettings,
  useAstra,
} from "../lib/store";
import { useAstraState } from "../lib/useAstraState";
import { useChat } from "../lib/useChat";

const SUGGESTIONS = [
  "Plan my day",
  "Summarise my unread email",
  "Start a 25 minute focus timer",
  "What did I work on today?",
];

export function PanelView() {
  const state = useAstraState();
  const messages = useAstra((snapshot) => snapshot.messages);
  const voice = useAstra((snapshot) => snapshot.voice);
  const daemon = useAstra((snapshot) => snapshot.daemon);
  const streaming = useAstra((snapshot) => snapshot.streaming);
  const activeTask = useAstra((snapshot) => snapshot.activeTask);
  const taskProgress = useAstra((snapshot) => snapshot.taskProgress);
  const contextApp = useAstra((snapshot) => snapshot.contextApp);
  const settings = useAstra((snapshot) => snapshot.settings);

  const { send, cancel, togglePushToTalk } = useChat();
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const busyRef = useRef(false);
  const openedAt = useRef(Date.now());

  const listening = voice.state === "LISTENING";
  const busy =
    streaming ||
    Boolean(activeTask) ||
    ["LISTENING", "THINKING", "TRANSCRIBING", "SPEAKING"].includes(voice.state);
  busyRef.current = busy;

  // Rehydrate the daemon conversation once, when the panel has no local history.
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      if (getState().messages.length > 0) return;
      const history = await getChatHistory();
      if (cancelled || !history?.history?.length) return;
      history.history.slice(-30).forEach((entry) => {
        if (entry.role === "user" || entry.role === "assistant") {
          addMessage(entry.role, entry.content);
        }
      });
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const offVoice = onNative("astra://voice", () => {
      void togglePushToTalk();
    });
    const offOpen = onNative("astra://panel-opened", () => {
      window.setTimeout(() => {
        document.querySelector<HTMLTextAreaElement>("textarea")?.focus();
      }, 80);
    });
    const offBlur = onNative("astra://panel-blur", () => {
      // Wayland may report a transient focus loss while the surface is still
      // being placed; never auto-close during that first moment.
      if (Date.now() - openedAt.current < 1600) return;
      window.setTimeout(() => {
        if (!busyRef.current) void call("close_panel");
      }, 180);
    });
    return () => {
      void offVoice.then((off) => off());
      void offOpen.then((off) => off());
      void offBlur.then((off) => off());
    };
  }, [togglePushToTalk]);

  const onEscape = useCallback(() => {
    if (streaming) {
      void cancel();
      return;
    }
    void call("close_panel");
  }, [streaming, cancel]);

  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape") onEscape();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [onEscape]);

  const toggleHandsFree = async () => {
    const next = !voice.fullAstra;
    const result = await setFullAstra(next, settings.wakeWord);
    if (result) {
      setVoice({ fullAstra: next });
      updateSettings({ fullAstra: next });
      await announce(
        next
          ? `Hands-free is on. Say “${settings.wakeWord}” to get my attention.`
          : "Hands-free listening is off.",
        "info",
        "Astra",
        4200,
      );
    } else {
      addMessage("system", "Astra could not change hands-free mode — is the daemon online?");
    }
  };

  const runQuickAction = async (key: string) => {
    if (busyAction) return;
    setBusyAction(key);
    try {
      if (key === "briefing") {
        addMessage("assistant", "Compiling your briefing…");
        const briefing = await getBriefing();
        if (briefing?.summary) {
          addMessage("assistant", briefing.summary);
          await announce("Your daily briefing is ready.", "success", "Briefing", 5000);
        } else {
          addMessage("system", "The briefing is unavailable — the daemon or Google integration is not connected.");
        }
      } else if (key === "inbox") {
        const mail = await getUnreadMail(5);
        const messages = Array.isArray(mail?.messages)
          ? (mail?.messages as Array<Record<string, unknown>>)
          : [];
        const lines = compactList(messages, ["subject", "snippet"]);
        addMessage(
          "assistant",
          lines.length
            ? `Unread mail:\n${lines.map((line) => `• ${line}`).join("\n")}`
            : "No unread mail, or Gmail is not connected yet.",
        );
      } else if (key === "focus") {
        const timer = await startFocusTimer(25, "Focus");
        if (timer) {
          addMessage("assistant", "Focus timer started for 25 minutes. I'll let you know when it's done.");
          await announce("Focus timer started — 25 minutes.", "working", "Focus", 4500);
        } else {
          addMessage("system", "Could not start the timer — the daemon is unreachable.");
        }
      } else if (key === "notifications") {
        const notifications = await getNotifications(5);
        const items = notifications?.notifications ?? [];
        const lines = compactList(items, ["title", "message", "body"]);
        addMessage(
          "assistant",
          lines.length
            ? `Recent notifications:\n${lines.map((line) => `• ${line}`).join("\n")}`
            : "Nothing new to report.",
        );
      }
    } finally {
      setBusyAction(null);
    }
  };

  const sendAndFocus = (text: string) => {
    void send(text);
  };

  return (
    <div className="h-screen w-screen p-1.5">
      <div className="flex h-full flex-col overflow-hidden rounded-[20px] border border-astra-300/15 bg-[#070d15]/95 shadow-glass backdrop-blur-2xl">
        <header
          data-tauri-drag-region
          className="flex items-center gap-2 border-b border-white/[0.06] px-2.5 py-2"
        >
          <div className="grid h-8 w-8 shrink-0 place-items-center rounded-xl border border-astra-300/15 bg-astra-400/[0.06]">
            <AstraCharacter state={state} className="h-7 w-7" />
          </div>
          <div className="min-w-0 flex-1" data-tauri-drag-region>
            <div className="flex items-center gap-1.5">
              <span className="text-[12.5px] font-semibold tracking-tight text-white">
                Astra
              </span>
              <StateChip state={state} />
            </div>
            <div className="mt-0.5 flex items-center gap-1.5 truncate text-[9.5px] text-slate-500">
              <StatusDot tone={daemon.online ? "online" : "offline"} />
              {daemon.online ? daemon.model : "daemon offline"}
              {contextApp && <span className="truncate opacity-70">· {contextApp}</span>}
            </div>
          </div>
          <IconButton
            icon="expand"
            label="Expand assistant"
            onClick={() => void call("open_expanded")}
          />
          <IconButton
            icon="sliders"
            label="Settings"
            onClick={() => void call("open_settings")}
          />
          <IconButton
            icon="close"
            label="Close panel"
            onClick={() => void call("close_panel")}
          />
        </header>

        <div className="flex items-center gap-1.5 overflow-x-auto border-b border-white/[0.05] px-2.5 py-1.5">
          <Chip
            icon="sparkle"
            onClick={() => void runQuickAction("briefing")}
            active={busyAction === "briefing"}
          >
            Briefing
          </Chip>
          <Chip
            icon="mail"
            onClick={() => void runQuickAction("inbox")}
            active={busyAction === "inbox"}
          >
            Inbox
          </Chip>
          <Chip
            icon="clock"
            onClick={() => void runQuickAction("focus")}
            active={busyAction === "focus"}
          >
            Focus 25
          </Chip>
          <Chip
            icon="activity"
            onClick={() => void runQuickAction("notifications")}
            active={busyAction === "notifications"}
          >
            Updates
          </Chip>
        </div>

        <main className="astra-scroll flex-1 overflow-y-auto px-3 py-3">
          <MessageList
            messages={messages}
            empty={
              <div className="flex flex-col items-center justify-center py-6 text-center">
                <div className="h-24 w-24">
                  <AstraCharacter state={state} reduceMotion={settings.reduceMotion} />
                </div>
                <p className="mt-1 text-[12px] text-slate-300">
                  I'm here. Speak, or type below.
                </p>
                <p className="mt-1 max-w-[260px] text-[10.5px] leading-relaxed text-slate-500">
                  {voice.fullAstra
                    ? `Hands-free is on — say “${voice.wakeWord}” and then your request.`
                    : "Use the mic for push-to-talk, or enable hands-free in Settings."}
                </p>
                <div className="mt-4 flex flex-wrap justify-center gap-1.5">
                  {SUGGESTIONS.map((suggestion) => (
                    <Chip key={suggestion} onClick={() => sendAndFocus(suggestion)}>
                      {suggestion}
                    </Chip>
                  ))}
                </div>
              </div>
            }
          />

          {(activeTask || streaming) && (
            <div className="mt-3">
              <AgentStatus
                task={activeTask}
                progress={taskProgress}
                streaming={streaming}
                onCancel={() => void cancel()}
              />
            </div>
          )}

          {listening && voice.transcript && (
            <div className="mt-3 flex items-start gap-2 rounded-xl border border-astra-300/20 bg-astra-400/[0.05] px-3 py-2">
              <Icon name="wave" size={13} className="mt-0.5 text-astra-300" />
              <p className="selectable text-[11.5px] leading-relaxed text-astra-100">
                {voice.transcript}
                <span className="ml-0.5 inline-block h-3 w-[2px] animate-pulse bg-astra-300 align-middle" />
              </p>
            </div>
          )}
        </main>

        <Composer
          onSend={sendAndFocus}
          streaming={streaming}
          listening={listening}
          micActive={listening}
          onMic={() => void togglePushToTalk()}
          handsFree={voice.fullAstra}
          onToggleHandsFree={() => void toggleHandsFree()}
          onCancel={() => void cancel()}
          compact
        />
      </div>
    </div>
  );
}
