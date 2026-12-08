import { useCallback, useEffect, useState } from "react";
import { AstraCharacter } from "../components/AstraCharacter";
import { AgentStatus, Composer, MessageList } from "../components/Conversation";
import {
  Card,
  Icon,
  IconButton,
  MarkdownLite,
  Spinner,
  StateChip,
  StatusDot,
  type IconName,
} from "../components/ui";
import { getBriefing, getShelf, setFullAstra } from "../lib/api";
import { call } from "../lib/bridge";
import { relativeTime } from "../lib/format";
import { setVoice, updateSettings, useAstra } from "../lib/store";
import { useAstraState } from "../lib/useAstraState";
import { useChat } from "../lib/useChat";

type Tab = "conversation" | "activity" | "briefing" | "files";

const TABS: Array<{ id: Tab; label: string; icon: IconName }> = [
  { id: "conversation", label: "Conversation", icon: "message" },
  { id: "activity", label: "Activity", icon: "activity" },
  { id: "briefing", label: "Briefing", icon: "calendar" },
  { id: "files", label: "Files", icon: "file" },
];

export function ExpandedView() {
  const state = useAstraState();
  const messages = useAstra((snapshot) => snapshot.messages);
  const activity = useAstra((snapshot) => snapshot.activity);
  const voice = useAstra((snapshot) => snapshot.voice);
  const daemon = useAstra((snapshot) => snapshot.daemon);
  const streaming = useAstra((snapshot) => snapshot.streaming);
  const activeTask = useAstra((snapshot) => snapshot.activeTask);
  const taskProgress = useAstra((snapshot) => snapshot.taskProgress);
  const { send, cancel, togglePushToTalk } = useChat();
  const [tab, setTab] = useState<Tab>("conversation");
  const [briefing, setBriefing] = useState<string>("");
  const [briefingLoading, setBriefingLoading] = useState(false);
  const [files, setFiles] = useState<Array<Record<string, unknown>>>([]);

  const onEscape = useCallback(() => {
    void call("close_window", { label: "expanded" });
  }, []);

  const toggleHandsFree = async () => {
    const next = !voice.fullAstra;
    const result = await setFullAstra(next, voice.wakeWord);
    if (result) {
      setVoice({ fullAstra: next });
      updateSettings({ fullAstra: next });
    }
  };

  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape") onEscape();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [onEscape]);

  useEffect(() => {
    if (tab !== "briefing" || briefing || briefingLoading) return;
    setBriefingLoading(true);
    void getBriefing()
      .then((result) => setBriefing(result?.summary ?? "Briefing unavailable."))
      .finally(() => setBriefingLoading(false));
  }, [tab, briefing, briefingLoading]);

  useEffect(() => {
    if (tab !== "files") return;
    void getShelf().then((result) => setFiles(result?.files ?? []));
  }, [tab]);

  return (
    <div className="h-screen w-screen p-2">
      <div className="flex h-full overflow-hidden rounded-[22px] border border-astra-300/15 bg-[#060c14]/96 shadow-glass backdrop-blur-2xl">
        <aside className="flex w-[172px] shrink-0 flex-col border-r border-white/[0.06] bg-white/[0.015]">
          <div
            data-tauri-drag-region
            className="flex items-center gap-2 px-3 py-3.5"
          >
            <div className="grid h-9 w-9 place-items-center rounded-xl border border-astra-300/15 bg-astra-400/[0.06]">
              <AstraCharacter state={state} className="h-8 w-8" />
            </div>
            <div data-tauri-drag-region>
              <div className="text-[12.5px] font-semibold text-white">Astra</div>
              <div className="text-[9px] uppercase tracking-[0.18em] text-slate-500">
                Companion
              </div>
            </div>
          </div>

          <nav className="mt-1 space-y-0.5 px-2">
            {TABS.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setTab(item.id)}
                className={`flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-[11.5px] transition ${
                  tab === item.id
                    ? "border border-astra-300/20 bg-astra-400/[0.09] text-astra-100"
                    : "border border-transparent text-slate-400 hover:bg-white/[0.04] hover:text-slate-200"
                }`}
              >
                <Icon name={item.icon} size={13} />
                {item.label}
              </button>
            ))}
          </nav>

          <div className="mt-auto px-3 pb-3">
            <div className="rounded-xl border border-white/[0.06] bg-white/[0.02] px-2.5 py-2">
              <div className="flex items-center gap-1.5 text-[10px] text-slate-300">
                <StatusDot tone={daemon.online ? "online" : "offline"} />
                {daemon.online ? "Daemon online" : "Daemon offline"}
              </div>
              <div className="mt-1 truncate font-mono text-[9px] text-slate-500">
                {daemon.provider} · {daemon.model}
              </div>
              <div className="mt-0.5 font-mono text-[9px] text-slate-600">
                v{daemon.version}
              </div>
            </div>
          </div>
        </aside>

        <section className="flex min-w-0 flex-1 flex-col">
          <header
            data-tauri-drag-region
            className="flex items-center justify-between border-b border-white/[0.06] px-4 py-2.5"
          >
            <div className="flex items-center gap-2" data-tauri-drag-region>
              <h1 className="text-[13px] font-semibold text-white">
                {TABS.find((item) => item.id === tab)?.label}
              </h1>
              <StateChip state={state} />
            </div>
            <div className="flex items-center gap-1">
              <IconButton
                icon="sliders"
                label="Settings"
                onClick={() => void call("open_settings")}
              />
              <IconButton
                icon="close"
                label="Close expanded view"
                onClick={onEscape}
              />
            </div>
          </header>

          {tab === "conversation" && (
            <>
              <main className="astra-scroll flex-1 overflow-y-auto px-4 py-3">
                <MessageList
                  messages={messages}
                  empty={
                    <div className="mx-auto max-w-[420px] py-10 text-center">
                      <div className="mx-auto h-28 w-28">
                        <AstraCharacter state={state} />
                      </div>
                      <p className="mt-2 text-[13px] text-slate-300">
                        A quiet line between you and Astra.
                      </p>
                      <p className="mt-1 text-[11px] leading-relaxed text-slate-500">
                        Conversations, tool runs and spoken turns all land here. The compact
                        panel stays available on the desktop.
                      </p>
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
              </main>
              <Composer
                onSend={(text) => void send(text)}
                streaming={streaming}
                listening={voice.state === "LISTENING"}
                micActive={voice.state === "LISTENING"}
                onMic={() => void togglePushToTalk()}
                handsFree={voice.fullAstra}
                onToggleHandsFree={() => void toggleHandsFree()}
                onCancel={() => void cancel()}
                placeholder="Ask Astra anything…"
              />
            </>
          )}

          {tab === "activity" && (
            <main className="astra-scroll flex-1 overflow-y-auto px-4 py-3">
              {activity.length === 0 ? (
                <EmptyPanel
                  icon="activity"
                  title="No activity yet"
                  body="Task runs, reminders, approvals and voice turns appear here as Astra works."
                />
              ) : (
                <div className="space-y-1.5">
                  {activity.map((item) => (
                    <div
                      key={item.id}
                      className="flex items-start gap-2.5 rounded-xl border border-white/[0.05] bg-white/[0.02] px-3 py-2"
                    >
                      <span
                        className={`mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-lg border ${
                          item.kind === "error"
                            ? "border-rose-400/25 bg-rose-500/10 text-rose-200"
                            : item.kind === "security"
                              ? "border-amber-300/25 bg-amber-400/10 text-amber-200"
                              : item.kind === "task"
                                ? "border-emerald-400/20 bg-emerald-500/10 text-emerald-200"
                                : "border-astra-300/20 bg-astra-400/10 text-astra-200"
                        }`}
                      >
                        <Icon
                          name={
                            item.kind === "error"
                              ? "alert"
                              : item.kind === "security"
                                ? "shield"
                                : item.kind === "reminder"
                                  ? "clock"
                                  : item.kind === "task"
                                    ? "check"
                                    : "info"
                          }
                          size={12}
                        />
                      </span>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-baseline justify-between gap-3">
                          <span className="truncate text-[12px] text-slate-200">
                            {item.title}
                          </span>
                          <span className="shrink-0 font-mono text-[9px] text-slate-500">
                            {relativeTime(item.at)}
                          </span>
                        </div>
                        {item.detail && (
                          <p className="selectable mt-0.5 line-clamp-3 text-[10.5px] leading-relaxed text-slate-400">
                            {item.detail}
                          </p>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </main>
          )}

          {tab === "briefing" && (
            <main className="astra-scroll flex-1 overflow-y-auto px-4 py-3">
              {briefingLoading ? (
                <div className="flex items-center gap-2 py-10 text-[11px] text-slate-400">
                  <Spinner /> Compiling your briefing…
                </div>
              ) : briefing ? (
                <Card>
                  <MarkdownLite text={briefing} />
                </Card>
              ) : (
                <EmptyPanel
                  icon="calendar"
                  title="Briefing unavailable"
                  body="Connect Google Calendar and Gmail in Settings, then refresh."
                />
              )}
              <button
                type="button"
                onClick={() => {
                  setBriefing("");
                  setBriefingLoading(false);
                }}
                className="mt-3 rounded-lg border border-white/10 px-2.5 py-1 text-[10.5px] text-slate-300 transition hover:border-astra-300/30 hover:text-astra-100"
              >
                Refresh briefing
              </button>
            </main>
          )}

          {tab === "files" && (
            <main className="astra-scroll flex-1 overflow-y-auto px-4 py-3">
              {files.length === 0 ? (
                <EmptyPanel
                  icon="file"
                  title="Nothing on the shelf"
                  body="Files that Astra saves to its shelf will appear here."
                />
              ) : (
                <div className="space-y-1.5">
                  {files.map((file, index) => {
                    const name = String(file.name ?? file.path ?? `File ${index + 1}`);
                    const path = String(file.path ?? "");
                    return (
                      <div
                        key={`${name}-${index}`}
                        className="flex items-center gap-2.5 rounded-xl border border-white/[0.05] bg-white/[0.02] px-3 py-2"
                      >
                        <Icon name="file" size={14} className="shrink-0 text-astra-300" />
                        <div className="min-w-0 flex-1">
                          <div className="truncate text-[12px] text-slate-200">{name}</div>
                          {path && (
                            <div className="selectable truncate font-mono text-[9px] text-slate-500">
                              {path}
                            </div>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </main>
          )}
        </section>
      </div>
    </div>
  );
}

function EmptyPanel({
  icon,
  title,
  body,
}: {
  icon: IconName;
  title: string;
  body: string;
}) {
  return (
    <div className="flex flex-col items-center justify-center px-6 py-14 text-center">
      <div className="grid h-11 w-11 place-items-center rounded-2xl border border-astra-300/20 bg-astra-400/[0.06] text-astra-200">
        <Icon name={icon} size={19} />
      </div>
      <p className="mt-3 text-[13px] font-medium text-slate-200">{title}</p>
      <p className="mt-1 max-w-[360px] text-[11px] leading-relaxed text-slate-500">{body}</p>
    </div>
  );
}
