import { useEffect, useState } from "react";
import {
  Card,
  Icon,
  IconButton,
  SectionHeader,
  Slider,
  Spinner,
  StatusDot,
  TextField,
  Toggle,
  type IconName,
} from "../components/ui";
import {
  clearConversation,
  daemonBase,
  getBriefing,
  getHealth,
  getIntegrationStatus,
  getNotifications,
  getPhoneStatus,
  getStatus,
  getTimers,
  interruptSpeech,
  setBriefingSchedule,
  setDaemonBase,
  setFullAstra,
  setQuietHours,
  setVoiceMode,
  startFocusTimer,
  startIntegrationAuth,
  type HealthPayload,
  type StatusPayload,
} from "../lib/api";
import { call, emitNative } from "../lib/bridge";
import {
  clearMessages,
  getState,
  setReaction,
  updateSettings,
  useAstra,
} from "../lib/store";
import type { AstraState, HotkeyConfig, PlatformInfo } from "../lib/types";

type Section =
  | "character"
  | "animation"
  | "voice"
  | "wakeword"
  | "hotkeys"
  | "ai"
  | "memory"
  | "integrations"
  | "permissions"
  | "agent"
  | "automation"
  | "diagnostics";

const NAV: Array<{ id: Section; label: string; icon: IconName }> = [
  { id: "character", label: "Character", icon: "sparkle" },
  { id: "animation", label: "Animation", icon: "activity" },
  { id: "voice", label: "Voice", icon: "mic" },
  { id: "wakeword", label: "Wake word", icon: "wave" },
  { id: "hotkeys", label: "Hotkeys", icon: "cpu" },
  { id: "ai", label: "AI provider", icon: "sliders" },
  { id: "memory", label: "Memory", icon: "eye" },
  { id: "integrations", label: "Integrations", icon: "external" },
  { id: "permissions", label: "Permissions", icon: "shield" },
  { id: "agent", label: "Agent", icon: "cpu" },
  { id: "automation", label: "Automation", icon: "clock" },
  { id: "diagnostics", label: "Diagnostics", icon: "info" },
];

const PREVIEW_STATES: AstraState[] = [
  "IDLE",
  "LISTENING",
  "THINKING",
  "SPEAKING",
  "SUCCESS",
  "ERROR",
  "SLEEPING",
];

export function SettingsView() {
  const settings = useAstra((snapshot) => snapshot.settings);
  const daemon = useAstra((snapshot) => snapshot.daemon);
  const voice = useAstra((snapshot) => snapshot.voice);
  const messages = useAstra((snapshot) => snapshot.messages);

  const [section, setSection] = useState<Section>("character");
  const [platform, setPlatform] = useState<PlatformInfo | null>(null);
  const [status, setStatus] = useState<StatusPayload | null>(null);
  const [health, setHealth] = useState<HealthPayload | null>(null);
  const [autostart, setAutostart] = useState(settings.launchAtLogin);
  const [alwaysOnTop, setAlwaysOnTop] = useState(true);
  const [hotkeys, setHotkeys] = useState<HotkeyConfig>(settings.hotkeys);
  const [hotkeyErrors, setHotkeyErrors] = useState<string[]>([]);
  const [wakeWord, setWakeWord] = useState(settings.wakeWord);
  const [gmail, setGmail] = useState<Record<string, unknown> | null>(null);
  const [calendar, setCalendar] = useState<Record<string, unknown> | null>(null);
  const [phone, setPhone] = useState<Record<string, unknown> | null>(null);
  const [timers, setTimers] = useState<Array<Record<string, unknown>>>([]);
  const [briefingTime, setBriefingTime] = useState("08:00");
  const [briefingEnabled, setBriefingEnabled] = useState(true);
  const [briefingAnnounce, setBriefingAnnounce] = useState(true);
  const [quietEnabled, setQuietEnabled] = useState(false);
  const [quietStart, setQuietStart] = useState("22:00");
  const [quietEnd, setQuietEnd] = useState("07:30");
  const [baseUrl, setBaseUrl] = useState(daemonBase());
  const [configPath, setConfigPath] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const flash = (message: string) => {
    setNotice(message);
    window.setTimeout(() => setNotice(null), 3600);
  };

  useEffect(() => {
    void call<PlatformInfo>("get_platform_info").then((info) => {
      if (info) {
        setPlatform(info);
        setHotkeyErrors(info.hotkey_errors ?? []);
      }
    });
    void call<boolean>("get_autostart").then((value) => {
      if (typeof value === "boolean") setAutostart(value);
    });
    void call<HotkeyConfig>("get_hotkeys").then((value) => {
      if (value) setHotkeys(value);
    });
    void call<string>("open_data_path").then((path) => {
      if (path) setConfigPath(path);
    });
    void getStatus().then(setStatus);
    void getHealth().then(setHealth);
    void refreshIntegrations();
    void refreshTimers();
  }, []);

  const refreshIntegrations = async () => {
    const [g, c, p] = await Promise.all([
      getIntegrationStatus("gmail"),
      getIntegrationStatus("calendar"),
      getPhoneStatus(),
    ]);
    setGmail(g);
    setCalendar(c);
    setPhone(p);
  };

  const refreshTimers = async () => {
    const result = await getTimers();
    setTimers(result?.timers ?? []);
  };

  const changeSize = async (value: number) => {
    updateSettings({ characterSize: value });
    await call("set_companion_size", { size: value });
  };

  const applyHotkeys = async () => {
    const errors = await call<string[]>("set_hotkeys", { config: hotkeys });
    const list = errors ?? [];
    setHotkeyErrors(list);
    updateSettings({ hotkeys });
    flash(list.length ? "Some shortcuts could not be registered on this desktop." : "Shortcuts applied.");
  };

  const applyWakeWord = async () => {
    const result = await setFullAstra(voice.fullAstra, wakeWord.trim().toLowerCase());
    if (result) {
      updateSettings({ wakeWord: wakeWord.trim().toLowerCase() });
      flash("Wake word updated in the voice pipeline.");
    } else {
      flash("The daemon did not accept the wake word.");
    }
  };

  const toggleHandsFree = async (enabled: boolean) => {
    const result = await setFullAstra(enabled, wakeWord.trim().toLowerCase());
    if (result) {
      updateSettings({ fullAstra: enabled });
      flash(enabled ? "Hands-free listening enabled." : "Hands-free listening disabled.");
    } else {
      flash("Could not change hands-free mode.");
    }
  };

  const toggleAutostart = async (enabled: boolean) => {
    const next = await call<boolean>("set_autostart", { enabled });
    if (typeof next === "boolean") {
      setAutostart(next);
      updateSettings({ launchAtLogin: next });
      flash(next ? "Astra will start with your desktop." : "Autostart disabled.");
    } else {
      setAutostart(enabled);
      updateSettings({ launchAtLogin: enabled });
      flash("Autostart preference saved. The native autostart integration is unavailable in this run.");
    }
  };

  const preview = (state: AstraState) => {
    setReaction(state, 2800);
    void emitNative("astra://preview-state", state);
  };

  return (
    <div className="h-screen w-screen p-2">
      <div className="flex h-full overflow-hidden rounded-[22px] border border-astra-300/15 bg-[#060c14] shadow-glass">
        <aside className="flex w-[210px] shrink-0 flex-col border-r border-white/[0.06] bg-white/[0.015]">
          <div data-tauri-drag-region className="flex items-center gap-2.5 px-4 pb-3 pt-4">
            <div className="grid h-8 w-8 place-items-center rounded-xl border border-astra-300/20 bg-astra-400/[0.08] text-astra-200">
              <Icon name="sparkle" size={15} />
            </div>
            <div data-tauri-drag-region>
              <div className="text-[13px] font-semibold text-white">Settings</div>
              <div className="font-mono text-[9px] uppercase tracking-[0.18em] text-slate-500">
                Astra 3.0
              </div>
            </div>
          </div>

          <nav className="astra-scroll flex-1 space-y-0.5 overflow-y-auto px-2 pb-3">
            {NAV.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setSection(item.id)}
                className={`flex w-full items-center gap-2.5 rounded-lg px-2.5 py-[7px] text-left text-[11.5px] transition ${
                  section === item.id
                    ? "border border-astra-300/20 bg-astra-400/[0.08] text-astra-100"
                    : "border border-transparent text-slate-400 hover:bg-white/[0.04] hover:text-slate-200"
                }`}
              >
                <Icon name={item.icon} size={13} className="opacity-80" />
                {item.label}
              </button>
            ))}
          </nav>

          <div className="border-t border-white/[0.06] px-3 py-2.5 text-[9.5px] text-slate-500">
            <div className="flex items-center gap-1.5">
              <StatusDot tone={daemon.online ? "online" : "offline"} />
              {daemon.online ? "Daemon online" : "Daemon offline"}
            </div>
            <div className="mt-1 truncate font-mono text-[9px]">{daemon.model}</div>
          </div>
        </aside>

        <section className="flex min-w-0 flex-1 flex-col">
          <header
            data-tauri-drag-region
            className="flex items-center justify-between border-b border-white/[0.06] px-5 py-3"
          >
            <div data-tauri-drag-region>
              <h1 className="text-[13px] font-semibold text-white">
                {NAV.find((item) => item.id === section)?.label}
              </h1>
              <p className="text-[10px] text-slate-500">
                Appearance, behaviour and infrastructure for your desktop companion.
              </p>
            </div>
            <div className="flex items-center gap-1.5">
              {notice && (
                <span className="animate-fade-in rounded-full border border-astra-300/20 bg-astra-400/[0.08] px-2.5 py-1 text-[10px] text-astra-100">
                  {notice}
                </span>
              )}
              <IconButton
                icon="close"
                label="Close settings"
                onClick={() => void call("close_window", { label: "settings" })}
              />
            </div>
          </header>

          <div className="astra-scroll flex-1 overflow-y-auto px-5 py-4">
            {section === "character" && (
              <div className="max-w-[620px] space-y-3">
                <SectionHeader
                  title="Character appearance"
                  description="Astra is a single vector character rendered on one canvas. Size changes apply to the desktop window instantly and persist across launches."
                />
                <Slider
                  label="Character size"
                  value={settings.characterSize}
                  min={120}
                  max={280}
                  step={4}
                  suffix=" px"
                  onChange={(value) => void changeSize(value)}
                  hint="Astra stays draggable at every size; the compact panel follows the character."
                />
                <Toggle
                  label="Always on top"
                  description="Keep Astra floating above normal application windows."
                  checked={alwaysOnTop}
                  onChange={(value) => {
                    setAlwaysOnTop(value);
                    void call("set_always_on_top", { enabled: value });
                  }}
                />
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => void call("reset_position")}
                    className="rounded-lg border border-white/10 bg-white/[0.03] px-3 py-1.5 text-[11px] text-slate-200 transition hover:border-astra-300/30 hover:text-astra-100"
                  >
                    Reset to bottom-right
                  </button>
                  <button
                    type="button"
                    onClick={() => void call("hide_companion")}
                    className="rounded-lg border border-white/10 bg-white/[0.03] px-3 py-1.5 text-[11px] text-slate-200 transition hover:border-rose-400/30 hover:text-rose-200"
                  >
                    Hide character
                  </button>
                  <button
                    type="button"
                    onClick={() => void call("open_panel_command")}
                    className="rounded-lg border border-astra-300/25 bg-astra-400/10 px-3 py-1.5 text-[11px] text-astra-100 transition hover:bg-astra-400/20"
                  >
                    Show panel
                  </button>
                </div>
                <Card>
                  <p className="text-[11.5px] font-medium text-slate-200">Presence</p>
                  <p className="mt-1 text-[10.5px] leading-relaxed text-slate-400">
                    Astra is one persistent desktop character, not a window you open. Click it
                    for the compact panel, double-click to expand, right-click for the desktop
                    menu, and drag to move. Position and size are stored locally by the shell.
                  </p>
                </Card>
              </div>
            )}

            {section === "animation" && (
              <div className="max-w-[620px] space-y-3">
                <SectionHeader
                  title="Animation"
                  description="The character state machine is driven by the daemon's voice pipeline plus local agent activity: idle, listening, thinking, speaking, success, error and sleeping."
                />
                <Toggle
                  label="Reduce motion"
                  description="Keep the silhouette and expressions but remove floating, particles and fast movement."
                  checked={settings.reduceMotion}
                  onChange={(value) => updateSettings({ reduceMotion: value })}
                />
                <Slider
                  label="Rest after inactivity"
                  value={settings.autoSleepMinutes}
                  min={0}
                  max={30}
                  suffix=" min"
                  onChange={(value) => updateSettings({ autoSleepMinutes: value })}
                  hint="0 keeps Astra awake. Wake-word detection stays available while resting."
                />
                <Slider
                  label="Notification duration"
                  value={settings.bubbleSeconds}
                  min={3}
                  max={15}
                  suffix=" s"
                  onChange={(value) => updateSettings({ bubbleSeconds: value })}
                />
                <Card>
                  <p className="text-[11.5px] font-medium text-slate-200">Preview a state</p>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {PREVIEW_STATES.map((state) => (
                      <button
                        key={state}
                        type="button"
                        onClick={() => preview(state)}
                        className="rounded-full border border-white/10 bg-white/[0.03] px-2.5 py-1 font-mono text-[9.5px] uppercase tracking-wide text-slate-300 transition hover:border-astra-300/40 hover:text-astra-100"
                      >
                        {state}
                      </button>
                    ))}
                  </div>
                  <p className="mt-2 text-[10px] leading-relaxed text-slate-500">
                    Reactions are transient; Astra returns to its live daemon state afterwards.
                  </p>
                </Card>
                <button
                  type="button"
                  onClick={() =>
                    void call("show_bubble", {
                      text: "This is how a contextual update feels on your desktop.",
                      kind: "info",
                      title: "Astra",
                      durationMs: 6000,
                    })
                  }
                  className="rounded-lg border border-astra-300/25 bg-astra-400/10 px-3 py-1.5 text-[11px] text-astra-100 transition hover:bg-astra-400/20"
                >
                  Test a speech bubble
                </button>
              </div>
            )}

            {section === "voice" && (
              <div className="max-w-[620px] space-y-3">
                <SectionHeader
                  title="Voice"
                  description="Speech recognition and neural speech stay in the existing Python pipeline. Settings here control how the companion engages it."
                />
                <Toggle
                  label="Hands-free listening"
                  description="Continuously listen on the daemon and only act when the wake word is spoken."
                  checked={voice.fullAstra}
                  onChange={(value) => void toggleHandsFree(value)}
                />
                <div className="rounded-xl border border-white/[0.06] bg-white/[0.02] px-3.5 py-3">
                  <p className="text-[12.5px] font-medium text-slate-100">Interaction mode</p>
                  <p className="mt-0.5 text-[11px] text-slate-400">
                    Command acts on speech; dictate inserts text; read captures screen text.
                  </p>
                  <div className="mt-2 flex gap-1.5">
                    {["command", "dictate", "read"].map((mode) => (
                      <button
                        key={mode}
                        type="button"
                        onClick={async () => {
                          const result = await setVoiceMode(mode);
                          flash(result ? `Mode: ${mode}` : "Could not change mode.");
                        }}
                        className={`rounded-lg border px-2.5 py-1 text-[10.5px] capitalize transition ${
                          voice.mode === mode
                            ? "border-astra-300/30 bg-astra-400/10 text-astra-100"
                            : "border-white/10 text-slate-300 hover:border-white/20"
                        }`}
                      >
                        {mode}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="grid gap-2 sm:grid-cols-2">
                  <InfoRow label="Speech to text" value={health?.stt_engine ?? "faster-whisper"} />
                  <InfoRow label="Speech synthesis" value={health?.tts_engine ?? "Piper"} />
                  <InfoRow label="Push to talk" value={settings.hotkeys.voice} mono />
                  <InfoRow
                    label="Voice state"
                    value={voice.state}
                    mono
                  />
                </div>
                <button
                  type="button"
                  onClick={async () => {
                    await interruptSpeech();
                    flash("Speech interrupted.");
                  }}
                  className="rounded-lg border border-white/10 px-3 py-1.5 text-[11px] text-slate-200 transition hover:border-rose-400/30 hover:text-rose-200"
                >
                  Stop speaking now
                </button>
              </div>
            )}

            {section === "wakeword" && (
              <div className="max-w-[620px] space-y-3">
                <SectionHeader
                  title="Wake word"
                  description="Wake-word detection is performed by the daemon's Full Astra Mode. The companion only reflects and toggles it."
                />
                <TextField
                  label="Wake word"
                  value={wakeWord}
                  onChange={setWakeWord}
                  hint="Use a short, distinct word. Existing aliases in the daemon configuration are preserved."
                  onEnter={() => void applyWakeWord()}
                />
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => void applyWakeWord()}
                    className="rounded-lg border border-astra-300/25 bg-astra-400/10 px-3 py-1.5 text-[11px] text-astra-100 transition hover:bg-astra-400/20"
                  >
                    Apply wake word
                  </button>
                  <button
                    type="button"
                    onClick={() => void toggleHandsFree(!voice.fullAstra)}
                    className="rounded-lg border border-white/10 px-3 py-1.5 text-[11px] text-slate-200 transition hover:border-white/20"
                  >
                    {voice.fullAstra ? "Pause hands-free" : "Start hands-free"}
                  </button>
                </div>
                <InfoRow
                  label="Daemon reports"
                  value={`wake word “${voice.wakeWord}” · ${voice.fullAstra ? "listening" : "off"}`}
                />
                <p className="text-[10.5px] leading-relaxed text-slate-500">
                  While Astra rests, wake-word detection continues when hands-free is enabled.
                  Check the microphone permission of the daemon if no transcript appears.
                </p>
              </div>
            )}

            {section === "hotkeys" && (
              <div className="max-w-[620px] space-y-3">
                <SectionHeader
                  title="Global hotkeys"
                  description="Shortcuts are registered by the native shell so they work while other applications are focused."
                />
                {(["voice", "panel", "toggle"] as const).map((key) => (
                  <TextField
                    key={key}
                    label={
                      key === "voice"
                        ? "Activate voice"
                        : key === "panel"
                          ? "Show / hide panel"
                          : "Show / hide character"
                    }
                    value={hotkeys[key]}
                    mono
                    onChange={(value) =>
                      setHotkeys((current) => ({ ...current, [key]: value }))
                    }
                  />
                ))}
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() => void applyHotkeys()}
                    className="rounded-lg border border-astra-300/25 bg-astra-400/10 px-3 py-1.5 text-[11px] text-astra-100 transition hover:bg-astra-400/20"
                  >
                    Apply shortcuts
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      setHotkeys({
                        voice: "CTRL+ALT+SPACE",
                        panel: "CTRL+ALT+A",
                        toggle: "CTRL+ALT+H",
                      })
                    }
                    className="rounded-lg border border-white/10 px-3 py-1.5 text-[11px] text-slate-300 transition hover:border-white/20"
                  >
                    Reset defaults
                  </button>
                </div>
                <Card>
                  <div className="flex items-center gap-2 text-[11.5px] text-slate-200">
                    <StatusDot
                      tone={platform?.global_shortcuts ? "online" : "offline"}
                    />
                    {platform?.global_shortcuts
                      ? "Compositor-level shortcuts available"
                      : "Compositor does not expose global shortcuts to apps"}
                  </div>
                  {hotkeyErrors.length > 0 && (
                    <ul className="mt-2 space-y-1">
                      {hotkeyErrors.map((error) => (
                        <li key={error} className="font-mono text-[10px] text-rose-300">
                          {error}
                        </li>
                      ))}
                    </ul>
                  )}
                  <p className="mt-2 text-[10.5px] leading-relaxed text-slate-500">
                    On Wayland, use the tray or the panel's mic button. The shell also accepts
                    native global shortcuts on X11 and Windows.
                  </p>
                </Card>
              </div>
            )}

            {section === "ai" && (
              <div className="max-w-[620px] space-y-3">
                <SectionHeader
                  title="AI provider"
                  description="The daemon owns provider credentials. This window reads live status and never stores API keys."
                  action={
                    <button
                      type="button"
                      onClick={() => {
                        void getStatus().then(setStatus);
                        void getHealth().then(setHealth);
                        flash("Provider status refreshed.");
                      }}
                      className="rounded-lg border border-white/10 px-2.5 py-1 text-[10.5px] text-slate-300 transition hover:border-white/20"
                    >
                      Recheck
                    </button>
                  }
                />
                <div className="grid gap-2 sm:grid-cols-2">
                  <InfoRow label="Provider" value={status?.provider ?? daemon.provider} />
                  <InfoRow label="Model" value={status?.llm_model ?? daemon.model} mono />
                  <InfoRow
                    label="LLM"
                    value={status?.llm_online ? "online" : "offline"}
                    tone={status?.llm_online ? "ok" : "bad"}
                  />
                  <InfoRow
                    label="Local fallback"
                    value={health?.llm_provider ? `enabled (${health.llm_provider})` : "—"}
                  />
                </div>
                <Card>
                  <p className="text-[11.5px] font-medium text-slate-200">Where keys live</p>
                  <p className="mt-1 text-[10.5px] leading-relaxed text-slate-400">
                    Configure the provider in <span className="font-mono text-slate-300">~/.config/astra/config.yaml</span> or
                    through the daemon's environment file. The desktop app only calls the local
                    REST boundary and never reads or displays secrets.
                  </p>
                </Card>
              </div>
            )}

            {section === "memory" && (
              <div className="max-w-[620px] space-y-3">
                <SectionHeader
                  title="Memory"
                  description="Astra's profile, working, project, long-term and execution memory are managed by the daemon's SQLite memory service."
                />
                <div className="grid gap-2 sm:grid-cols-3">
                  <StatTile label="Turns in view" value={String(messages.length)} />
                  <StatTile
                    label="Activity records"
                    value={String(getState().activity.length)}
                  />
                  <StatTile label="Memory tiers" value="5" />
                </div>
                <Card>
                  <p className="text-[11.5px] font-medium text-slate-200">Conversation memory</p>
                  <p className="mt-1 text-[10.5px] leading-relaxed text-slate-400">
                    Clearing here resets the daemon's conversation history and this window's
                    transcript. Long-term profile and project memories remain untouched.
                  </p>
                  <button
                    type="button"
                    onClick={async () => {
                      const result = await clearConversation();
                      clearMessages();
                      flash(result ? "Conversation cleared." : "Daemon unreachable; local transcript cleared.");
                    }}
                    className="mt-2 rounded-lg border border-white/10 px-2.5 py-1 text-[10.5px] text-slate-200 transition hover:border-rose-400/30 hover:text-rose-200"
                  >
                    Clear conversation
                  </button>
                </Card>
                <div className="grid gap-2">
                  {[
                    ["Profile", "Stable preferences and identity facts."],
                    ["Working", "The current conversation and active task context."],
                    ["Project", "Codebases, goals and ongoing work."],
                    ["Long-term", "Durable knowledge retrieved by vector search."],
                    ["Execution", "Tool runs, tool results and audit traces."],
                  ].map(([tier, description]) => (
                    <InfoRow key={tier} label={tier} value={description} />
                  ))}
                </div>
              </div>
            )}

            {section === "integrations" && (
              <div className="max-w-[660px] space-y-3">
                <SectionHeader
                  title="Connected integrations"
                  description="Astra already owns Gmail, Google Calendar, phone and music integrations. This panel reads and connects them through the daemon."
                  action={
                    <button
                      type="button"
                      onClick={() => void refreshIntegrations()}
                      className="rounded-lg border border-white/10 px-2.5 py-1 text-[10.5px] text-slate-300 transition hover:border-white/20"
                    >
                      Refresh
                    </button>
                  }
                />
                <IntegrationCard
                  icon="mail"
                  name="Gmail"
                  data={gmail}
                  onConnect={async () => {
                    setBusy("gmail");
                    const result = await startIntegrationAuth("gmail");
                    setBusy(null);
                    flash(result ? "Gmail authorization started in your browser." : "Could not start Gmail authorization.");
                    void refreshIntegrations();
                  }}
                  busy={busy === "gmail"}
                />
                <IntegrationCard
                  icon="calendar"
                  name="Google Calendar"
                  data={calendar}
                  onConnect={async () => {
                    setBusy("calendar");
                    const result = await startIntegrationAuth("calendar");
                    setBusy(null);
                    flash(result ? "Calendar authorization started in your browser." : "Could not start Calendar authorization.");
                    void refreshIntegrations();
                  }}
                  busy={busy === "calendar"}
                />
                <IntegrationCard icon="cpu" name="Android phone" data={phone} />
                <Card>
                  <p className="text-[11.5px] font-medium text-slate-200">Music & desktop control</p>
                  <p className="mt-1 text-[10.5px] leading-relaxed text-slate-400">
                    Spotify and system media control are exposed to the agent as daemon actuators.
                    Link Spotify with <span className="font-mono text-slate-300">astra spotify login</span>.
                  </p>
                </Card>
              </div>
            )}

            {section === "permissions" && (
              <div className="max-w-[640px] space-y-3">
                <SectionHeader
                  title="Permissions"
                  description="The permission gateway and privacy guard run inside the daemon. Astra's UI cannot silently widen them."
                />
                <div className="grid gap-2 sm:grid-cols-2">
                  <InfoRow label="Screen privacy guard" value="active in daemon" tone="ok" />
                  <InfoRow label="Risk challenges" value="Level 2 actions require approval" />
                  <InfoRow label="Path policy" value="workspace + allowed directories" />
                  <InfoRow label="Emergency stop" value="available to the daemon" />
                </div>
                <Card>
                  <p className="text-[11.5px] font-medium text-slate-200">Full system access</p>
                  <p className="mt-1 text-[10.5px] leading-relaxed text-slate-400">
                    Granting full system access is a deliberate terminal action. Inspect or change
                    it from a terminal:
                  </p>
                  <pre className="selectable mt-2 overflow-x-auto rounded-lg border border-white/10 bg-black/40 p-2.5 font-mono text-[10px] text-astra-200">
                    astra access status{"\n"}astra access on{"\n"}astra access off
                  </pre>
                </Card>
                <Card>
                  <p className="text-[11.5px] font-medium text-slate-200">Sensitive surfaces</p>
                  <p className="mt-1 text-[10.5px] leading-relaxed text-slate-400">
                    Password managers, private browsing windows and files under denied system
                    paths are excluded from screen context. Manage the denylist in the daemon
                    configuration file.
                  </p>
                </Card>
              </div>
            )}

            {section === "agent" && (
              <div className="max-w-[640px] space-y-3">
                <SectionHeader
                  title="Agent"
                  description="Live runtime health for the reasoning engine, event bus and desktop perception."
                  action={
                    <button
                      type="button"
                      onClick={() => void getHealth().then(setHealth)}
                      className="rounded-lg border border-white/10 px-2.5 py-1 text-[10.5px] text-slate-300 transition hover:border-white/20"
                    >
                      Refresh
                    </button>
                  }
                />
                <div className="grid gap-2 sm:grid-cols-2">
                  <InfoRow
                    label="Daemon status"
                    value={health?.status ?? (daemon.online ? "online" : "offline")}
                    tone={daemon.online ? "ok" : "bad"}
                  />
                  <InfoRow
                    label="Event bus"
                    value={health?.event_bus_running ? "running" : "unknown"}
                    tone={health?.event_bus_running ? "ok" : undefined}
                  />
                  <InfoRow label="Pending events" value={String(health?.pending_events ?? 0)} mono />
                  <InfoRow
                    label="Uptime"
                    value={health ? formatUptime(health.uptime_seconds) : "—"}
                    mono
                  />
                  <InfoRow label="CPU" value={health ? `${health.cpu_percent.toFixed(1)}%` : "—"} mono />
                  <InfoRow
                    label="Resident memory"
                    value={health ? `${health.memory_rss_mb.toFixed(0)} MB` : "—"}
                    mono
                  />
                </div>
                <Toggle
                  label="Show live activity in the expanded view"
                  description="Keep a local feed of task, reminder and approval events."
                  checked={settings.showActivity}
                  onChange={(value) => updateSettings({ showActivity: value })}
                />
                <button
                  type="button"
                  onClick={() => void interruptSpeech()}
                  className="rounded-lg border border-white/10 px-3 py-1.5 text-[11px] text-slate-200 transition hover:border-rose-400/30 hover:text-rose-200"
                >
                  Interrupt current agent speech
                </button>
              </div>
            )}

            {section === "automation" && (
              <div className="max-w-[660px] space-y-3">
                <SectionHeader
                  title="Automation"
                  description="Schedules belong to the daemon so they keep running while the character is hidden."
                />
                <Card>
                  <p className="text-[11.5px] font-medium text-slate-200">Daily briefing</p>
                  <div className="mt-2 flex flex-wrap items-center gap-2">
                    <label className="flex items-center gap-2 text-[10.5px] text-slate-400">
                      Time
                      <input
                        type="time"
                        value={briefingTime}
                        onChange={(event) => setBriefingTime(event.target.value)}
                        className="rounded-lg border border-white/10 bg-black/30 px-2 py-1 font-mono text-[11px] text-slate-100 outline-none focus:border-astra-300/50"
                      />
                    </label>
                    <label className="flex items-center gap-1.5 text-[10.5px] text-slate-400">
                      <input
                        type="checkbox"
                        checked={briefingAnnounce}
                        onChange={(event) => setBriefingAnnounce(event.target.checked)}
                      />
                      announce aloud
                    </label>
                    <label className="flex items-center gap-1.5 text-[10.5px] text-slate-400">
                      <input
                        type="checkbox"
                        checked={briefingEnabled}
                        onChange={(event) => setBriefingEnabled(event.target.checked)}
                      />
                      enabled
                    </label>
                    <button
                      type="button"
                      onClick={async () => {
                        const result = await setBriefingSchedule({
                          enabled: briefingEnabled,
                          schedule_time: briefingTime,
                          auto_announce: briefingAnnounce,
                        });
                        flash(result ? "Briefing schedule saved." : "Could not save the briefing schedule.");
                      }}
                      className="rounded-lg border border-astra-300/25 bg-astra-400/10 px-2.5 py-1 text-[10.5px] text-astra-100 transition hover:bg-astra-400/20"
                    >
                      Save
                    </button>
                    <button
                      type="button"
                      onClick={async () => {
                        setBusy("briefing");
                        const result = await getBriefing();
                        setBusy(null);
                        flash(result ? "Briefing compiled — open the expanded view to read it." : "Briefing unavailable.");
                      }}
                      className="rounded-lg border border-white/10 px-2.5 py-1 text-[10.5px] text-slate-300 transition hover:border-white/20"
                    >
                      {busy === "briefing" ? "Compiling…" : "Preview now"}
                    </button>
                  </div>
                </Card>

                <Card>
                  <p className="text-[11.5px] font-medium text-slate-200">Quiet hours</p>
                  <div className="mt-2 flex flex-wrap items-center gap-2">
                    <label className="flex items-center gap-1.5 text-[10.5px] text-slate-400">
                      <input
                        type="checkbox"
                        checked={quietEnabled}
                        onChange={(event) => setQuietEnabled(event.target.checked)}
                      />
                      enabled
                    </label>
                    <input
                      type="time"
                      value={quietStart}
                      onChange={(event) => setQuietStart(event.target.value)}
                      className="rounded-lg border border-white/10 bg-black/30 px-2 py-1 font-mono text-[11px] text-slate-100 outline-none focus:border-astra-300/50"
                    />
                    <span className="text-[10px] text-slate-500">to</span>
                    <input
                      type="time"
                      value={quietEnd}
                      onChange={(event) => setQuietEnd(event.target.value)}
                      className="rounded-lg border border-white/10 bg-black/30 px-2 py-1 font-mono text-[11px] text-slate-100 outline-none focus:border-astra-300/50"
                    />
                    <button
                      type="button"
                      onClick={async () => {
                        const result = await setQuietHours({
                          enabled: quietEnabled,
                          start_time: quietStart,
                          end_time: quietEnd,
                        });
                        flash(result ? "Quiet hours saved." : "Could not save quiet hours.");
                      }}
                      className="rounded-lg border border-white/10 px-2.5 py-1 text-[10.5px] text-slate-300 transition hover:border-white/20"
                    >
                      Save
                    </button>
                  </div>
                </Card>

                <Card>
                  <div className="flex items-center justify-between">
                    <p className="text-[11.5px] font-medium text-slate-200">Timers</p>
                    <div className="flex gap-1.5">
                      <button
                        type="button"
                        onClick={async () => {
                          await startFocusTimer(25, "Focus");
                          void refreshTimers();
                          flash("25 minute focus timer started.");
                        }}
                        className="rounded-lg border border-astra-300/25 bg-astra-400/10 px-2 py-0.5 text-[10px] text-astra-100"
                      >
                        + 25 min focus
                      </button>
                      <button
                        type="button"
                        onClick={() => void refreshTimers()}
                        className="rounded-lg border border-white/10 px-2 py-0.5 text-[10px] text-slate-300"
                      >
                        Refresh
                      </button>
                    </div>
                  </div>
                  {timers.length === 0 ? (
                    <p className="mt-2 text-[10.5px] text-slate-500">No active timers.</p>
                  ) : (
                    <ul className="mt-2 space-y-1">
                      {timers.map((timer, index) => (
                        <li
                          key={String(timer.id ?? index)}
                          className="flex items-center justify-between rounded-lg border border-white/[0.05] bg-white/[0.02] px-2 py-1 text-[10.5px]"
                        >
                          <span className="truncate text-slate-300">
                            {String(timer.label ?? "Timer")}
                          </span>
                          <span className="font-mono text-astra-200">
                            {String(timer.remaining_human ?? timer.remaining ?? timer.seconds ?? "—")}
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </Card>
              </div>
            )}

            {section === "diagnostics" && (
              <div className="max-w-[680px] space-y-3">
                <SectionHeader
                  title="Platform diagnostics"
                  description="What this desktop actually allows. Astra degrades explicitly instead of pretending every compositor behaves the same."
                  action={
                    <button
                      type="button"
                      onClick={() => {
                        const snapshot = {
                          platform,
                          status,
                          health,
                          hotkeyErrors,
                          baseUrl,
                        };
                        void navigator.clipboard
                          ?.writeText(JSON.stringify(snapshot, null, 2))
                          .then(() => flash("Diagnostics copied to clipboard."))
                          .catch(() => flash("Clipboard unavailable."));
                      }}
                      className="rounded-lg border border-white/10 px-2.5 py-1 text-[10.5px] text-slate-300 transition hover:border-white/20"
                    >
                      Copy JSON
                    </button>
                  }
                />
                <div className="grid gap-2 sm:grid-cols-2">
                  <InfoRow label="Platform" value={platform?.os ?? "—"} />
                  <InfoRow label="Session" value={platform?.session_type ?? "—"} />
                  <InfoRow label="Desktop" value={platform?.desktop ?? "—"} />
                  <InfoRow label="Compositor" value={platform?.compositor ?? "—"} />
                  <InfoRow
                    label="Transparency"
                    value={platform?.transparent_windows ? "supported" : "limited"}
                    tone={platform?.transparent_windows ? "ok" : "bad"}
                  />
                  <InfoRow
                    label="Absolute placement"
                    value={platform?.absolute_positioning ? "supported" : "compositor-managed"}
                    tone={platform?.absolute_positioning ? "ok" : "bad"}
                  />
                  <InfoRow
                    label="Global shortcuts"
                    value={platform?.global_shortcuts ? "native" : "external / tray"}
                    tone={platform?.global_shortcuts ? "ok" : "bad"}
                  />
                  <InfoRow label="Multi-monitor" value={platform?.multi_monitor ? "supported" : "limited"} />
                </div>

                {platform?.notes?.length ? (
                  <Card>
                    <p className="text-[11.5px] font-medium text-slate-200">Platform notes</p>
                    <ul className="mt-1.5 space-y-1.5">
                      {platform.notes.map((note) => (
                        <li key={note} className="flex gap-2 text-[10.5px] leading-relaxed text-slate-400">
                          <span className="mt-[6px] h-1 w-1 shrink-0 rounded-full bg-astra-400" />
                          {note}
                        </li>
                      ))}
                    </ul>
                  </Card>
                ) : null}

                <Card>
                  <p className="text-[11.5px] font-medium text-slate-200">Daemon endpoint</p>
                  <div className="mt-2 flex flex-wrap gap-2">
                    <input
                      value={baseUrl}
                      onChange={(event) => setBaseUrl(event.target.value)}
                      className="min-w-[220px] flex-1 rounded-lg border border-white/10 bg-black/30 px-2 py-1 font-mono text-[11px] text-slate-100 outline-none focus:border-astra-300/50"
                    />
                    <button
                      type="button"
                      onClick={() => {
                        setDaemonBase(baseUrl);
                        flash("Daemon endpoint saved. Reload windows to apply.");
                      }}
                      className="rounded-lg border border-astra-300/25 bg-astra-400/10 px-2.5 py-1 text-[10.5px] text-astra-100"
                    >
                      Save
                    </button>
                  </div>
                  <p className="mt-1.5 font-mono text-[9.5px] text-slate-500">
                    {configPath || "native config directory"} · layout + shortcuts
                  </p>
                </Card>

                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => void refreshTimers()}
                    className="rounded-lg border border-white/10 px-3 py-1.5 text-[11px] text-slate-300 transition hover:border-white/20"
                  >
                    Ping timers API
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      const result = await getNotifications(1);
                      flash(result ? "Notifications API reachable." : "Notifications API unreachable.");
                    }}
                    className="rounded-lg border border-white/10 px-3 py-1.5 text-[11px] text-slate-300 transition hover:border-white/20"
                  >
                    Ping notification bus
                  </button>
                  <button
                    type="button"
                    onClick={() => void call("quit_app")}
                    className="rounded-lg border border-rose-400/25 bg-rose-500/10 px-3 py-1.5 text-[11px] text-rose-200 transition hover:bg-rose-500/20"
                  >
                    Quit Astra
                  </button>
                </div>
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}

function InfoRow({
  label,
  value,
  mono = false,
  tone,
}: {
  label: string;
  value: string;
  mono?: boolean;
  tone?: "ok" | "bad";
}) {
  return (
    <div className="rounded-xl border border-white/[0.06] bg-white/[0.02] px-3 py-2">
      <div className="text-[9.5px] uppercase tracking-[0.12em] text-slate-500">{label}</div>
      <div
        className={`mt-0.5 truncate text-[11.5px] ${
          tone === "ok"
            ? "text-emerald-300"
            : tone === "bad"
              ? "text-rose-300"
              : "text-slate-200"
        } ${mono ? "font-mono text-[10.5px]" : ""}`}
      >
        {value}
      </div>
    </div>
  );
}

function StatTile({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-white/[0.06] bg-white/[0.02] px-3 py-2.5">
      <div className="font-mono text-[18px] leading-none text-astra-100">{value}</div>
      <div className="mt-1 text-[9.5px] uppercase tracking-[0.12em] text-slate-500">{label}</div>
    </div>
  );
}

function IntegrationCard({
  icon,
  name,
  data,
  onConnect,
  busy = false,
}: {
  icon: IconName;
  name: string;
  data: Record<string, unknown> | null;
  onConnect?: () => void;
  busy?: boolean;
}) {
  const stateLabel = (() => {
    if (!data) return "unreachable";
    const status = String(data.status ?? "").toLowerCase();
    const connected = data.connected ?? data.authenticated ?? data.paired;
    if (connected === true || status === "success" || status === "connected") return "connected";
    if (data.authenticated === false) return "not connected";
    return status || "configured";
  })();
  const detail = String(
    data?.email ?? data?.device_name ?? data?.message ?? data?.detail ?? "Managed by the Astra daemon.",
  );
  const isConnected = stateLabel === "connected" || stateLabel === "paired" || stateLabel === "success";

  return (
    <div className="flex items-center gap-3 rounded-2xl border border-white/[0.07] bg-white/[0.025] px-3.5 py-3">
      <span className="grid h-8 w-8 shrink-0 place-items-center rounded-xl border border-astra-300/20 bg-astra-400/[0.07] text-astra-200">
        <Icon name={icon} size={15} />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <span className="text-[12px] font-medium text-slate-100">{name}</span>
          <span
            className={`inline-flex items-center gap-1 rounded-full border px-1.5 py-0.5 text-[9px] ${
              isConnected
                ? "border-emerald-400/25 bg-emerald-500/10 text-emerald-200"
                : "border-white/10 bg-white/[0.03] text-slate-400"
            }`}
          >
            <StatusDot tone={isConnected ? "online" : "idle"} />
            {stateLabel}
          </span>
        </div>
        <p className="mt-0.5 truncate text-[10px] text-slate-500">{detail}</p>
      </div>
      {onConnect && !isConnected && (
        <button
          type="button"
          onClick={onConnect}
          disabled={busy}
          className="shrink-0 rounded-lg border border-astra-300/25 bg-astra-400/10 px-2.5 py-1 text-[10px] text-astra-100 transition hover:bg-astra-400/20 disabled:opacity-50"
        >
          {busy ? <Spinner size={11} /> : "Connect"}
        </button>
      )}
    </div>
  );
}

function formatUptime(seconds: number): string {
  if (!seconds) return "—";
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  if (hours > 24) return `${Math.floor(hours / 24)}d ${hours % 24}h`;
  return hours ? `${hours}h ${minutes}m` : `${minutes}m`;
}
