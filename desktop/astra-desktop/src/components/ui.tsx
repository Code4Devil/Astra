import type { ReactNode } from "react";

export type IconName =
  | "mic"
  | "send"
  | "close"
  | "sliders"
  | "expand"
  | "check"
  | "alert"
  | "sparkle"
  | "activity"
  | "message"
  | "file"
  | "info"
  | "clock"
  | "mail"
  | "calendar"
  | "shield"
  | "cpu"
  | "power"
  | "chevron"
  | "external"
  | "wave"
  | "eye"
  | "plus";

const PATHS: Record<IconName, ReactNode> = {
  mic: (
    <>
      <rect x="9" y="2" width="6" height="12" rx="3" />
      <path d="M5 11a7 7 0 0 0 14 0M12 18v4M8 22h8" />
    </>
  ),
  send: <path d="M22 2 11 13M22 2l-7 20-4-9-9-4 20-7Z" />,
  close: <path d="M18 6 6 18M6 6l12 12" />,
  sliders: (
    <>
      <path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3" />
      <path d="M1 14h6M9 8h6M17 16h6" />
    </>
  ),
  expand: <path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7" />,
  check: <path d="M20 6 9 17l-5-5" />,
  alert: (
    <>
      <path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z" />
      <path d="M12 9v4M12 17h.01" />
    </>
  ),
  sparkle: <path d="m12 3 1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3Z" />,
  activity: <path d="M22 12h-4l-3 9L9 3l-3 9H2" />,
  message: <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2Z" />,
  file: (
    <>
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z" />
      <path d="M14 2v6h6" />
    </>
  ),
  info: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 16v-4M12 8h.01" />
    </>
  ),
  clock: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5l3 2" />
    </>
  ),
  mail: (
    <>
      <rect x="2" y="4" width="20" height="16" rx="2" />
      <path d="m22 7-10 6L2 7" />
    </>
  ),
  calendar: (
    <>
      <rect x="3" y="4" width="18" height="18" rx="2" />
      <path d="M16 2v4M8 2v4M3 10h18" />
    </>
  ),
  shield: <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z" />,
  cpu: (
    <>
      <rect x="5" y="5" width="14" height="14" rx="2" />
      <path d="M9 9h6v6H9zM9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3" />
    </>
  ),
  power: <path d="M18.4 6.6a9 9 0 1 1-12.7 0M12 2v9" />,
  chevron: <path d="m9 18 6-6-6-6" />,
  external: <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6M15 3h6v6M10 14 21 3" />,
  wave: <path d="M2 12h2l2-6 3 12 3-9 2 5 2-3h4" />,
  eye: (
    <>
      <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z" />
      <circle cx="12" cy="12" r="3" />
    </>
  ),
  plus: <path d="M12 5v14M5 12h14" />,
};

export function Icon({
  name,
  size = 16,
  className = "",
}: {
  name: IconName;
  size?: number;
  className?: string;
}) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      {PATHS[name]}
    </svg>
  );
}

export function StatusDot({
  tone = "idle",
  pulse = false,
}: {
  tone?: "online" | "offline" | "busy" | "idle";
  pulse?: boolean;
}) {
  const color =
    tone === "online"
      ? "bg-emerald-400"
      : tone === "busy"
        ? "bg-astra-300"
        : tone === "offline"
          ? "bg-rose-400"
          : "bg-slate-500";
  return (
    <span className="relative flex h-1.5 w-1.5">
      {pulse && (
        <span
          className={`absolute inline-flex h-full w-full animate-ping rounded-full opacity-60 ${color}`}
        />
      )}
      <span className={`relative inline-flex h-1.5 w-1.5 rounded-full ${color}`} />
    </span>
  );
}

export function IconButton({
  icon,
  label,
  onClick,
  active = false,
  danger = false,
  size = 15,
  className = "",
}: {
  icon: IconName;
  label: string;
  onClick?: () => void;
  active?: boolean;
  danger?: boolean;
  size?: number;
  className?: string;
}) {
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      onClick={onClick}
      className={`grid h-7 w-7 place-items-center rounded-lg border border-transparent text-slate-400 transition hover:border-white/10 hover:bg-white/5 hover:text-astra-100 ${
        active ? "border-astra-300/30 bg-astra-400/10 text-astra-200" : ""
      } ${danger ? "hover:border-rose-400/20 hover:bg-rose-500/10 hover:text-rose-200" : ""} ${className}`}
    >
      <Icon name={icon} size={size} />
    </button>
  );
}

export function Chip({
  children,
  icon,
  onClick,
  active = false,
  tone = "default",
}: {
  children: ReactNode;
  icon?: IconName;
  onClick?: () => void;
  active?: boolean;
  tone?: "default" | "accent";
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium transition ${
        active
          ? "border-astra-300/40 bg-astra-400/15 text-astra-100"
          : tone === "accent"
            ? "border-astra-300/25 bg-astra-400/10 text-astra-200 hover:bg-astra-400/20"
            : "border-white/8 bg-white/[0.03] text-slate-300 hover:border-white/15 hover:bg-white/[0.07] hover:text-white"
      }`}
    >
      {icon && <Icon name={icon} size={12} />}
      {children}
    </button>
  );
}

export function Toggle({
  checked,
  onChange,
  label,
  description,
  disabled,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
  description?: string;
  disabled?: boolean;
}) {
  return (
    <label
      className={`flex items-start justify-between gap-4 rounded-xl border border-white/[0.06] bg-white/[0.02] px-3.5 py-3 ${
        disabled ? "opacity-50" : "cursor-pointer hover:border-white/10"
      }`}
    >
      <span className="min-w-0">
        <span className="block text-[12.5px] font-medium text-slate-100">{label}</span>
        {description && (
          <span className="mt-0.5 block text-[11px] leading-snug text-slate-400">
            {description}
          </span>
        )}
      </span>
      <span
        className={`relative mt-0.5 inline-flex h-[22px] w-[38px] shrink-0 items-center rounded-full transition ${
          checked ? "bg-astra-400/80" : "bg-slate-700"
        }`}
      >
        <input
          type="checkbox"
          className="sr-only"
          checked={checked}
          disabled={disabled}
          onChange={(event) => onChange(event.target.checked)}
        />
        <span
          className={`inline-block h-[16px] w-[16px] transform rounded-full bg-white shadow transition ${
            checked ? "translate-x-[19px]" : "translate-x-[3px]"
          }`}
        />
      </span>
    </label>
  );
}

export function Slider({
  label,
  value,
  min,
  max,
  step = 1,
  onChange,
  suffix = "",
  hint,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  onChange: (value: number) => void;
  suffix?: string;
  hint?: string;
}) {
  return (
    <div className="rounded-xl border border-white/[0.06] bg-white/[0.02] px-3.5 py-3">
      <div className="flex items-baseline justify-between">
        <span className="text-[12.5px] font-medium text-slate-100">{label}</span>
        <span className="font-mono text-[11px] text-astra-200">
          {value}
          {suffix}
        </span>
      </div>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(event) => onChange(Number(event.target.value))}
        className="astra-range mt-2.5 w-full"
      />
      {hint && <p className="mt-1 text-[10.5px] leading-snug text-slate-500">{hint}</p>}
    </div>
  );
}

export function TextField({
  label,
  value,
  onChange,
  placeholder,
  hint,
  mono = false,
  onEnter,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  hint?: string;
  mono?: boolean;
  onEnter?: () => void;
}) {
  return (
    <label className="block rounded-xl border border-white/[0.06] bg-white/[0.02] px-3.5 py-3">
      <span className="block text-[12.5px] font-medium text-slate-100">{label}</span>
      {hint && <span className="mt-0.5 block text-[11px] text-slate-400">{hint}</span>}
      <input
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter") onEnter?.();
        }}
        className={`mt-2 w-full rounded-lg border border-white/10 bg-black/30 px-2.5 py-1.5 text-[12px] text-slate-100 outline-none transition placeholder:text-slate-600 focus:border-astra-300/50 focus:ring-2 focus:ring-astra-400/10 ${
          mono ? "font-mono" : ""
        }`}
      />
    </label>
  );
}

export function Card({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <div
      className={`rounded-2xl border border-white/[0.07] bg-white/[0.025] p-3.5 ${className}`}
    >
      {children}
    </div>
  );
}

export function SectionHeader({
  title,
  description,
  action,
}: {
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="mb-4 flex items-start justify-between gap-4">
      <div>
        <h2 className="text-[15px] font-semibold tracking-tight text-white">{title}</h2>
        {description && (
          <p className="mt-1 max-w-[520px] text-[11.5px] leading-relaxed text-slate-400">
            {description}
          </p>
        )}
      </div>
      {action}
    </div>
  );
}

export function Spinner({ size = 14 }: { size?: number }) {
  return (
    <span
      className="inline-block animate-spin rounded-full border-[1.5px] border-astra-300/25 border-t-astra-200"
      style={{ width: size, height: size }}
    />
  );
}

const STATE_LABEL: Record<string, string> = {
  IDLE: "Here",
  LISTENING: "Listening",
  THINKING: "Thinking",
  SPEAKING: "Speaking",
  SUCCESS: "Done",
  ERROR: "Needs attention",
  SLEEPING: "Resting",
};

export function StateChip({ state }: { state: string }) {
  const tone =
    state === "LISTENING" || state === "SPEAKING"
      ? "border-astra-300/35 bg-astra-400/10 text-astra-200"
      : state === "THINKING"
        ? "border-nova/30 bg-nova/10 text-violet-200"
        : state === "ERROR"
          ? "border-rose-400/30 bg-rose-500/10 text-rose-200"
          : state === "SUCCESS"
            ? "border-emerald-400/30 bg-emerald-500/10 text-emerald-200"
            : "border-white/10 bg-white/[0.04] text-slate-300";
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[10.5px] font-medium ${tone}`}
    >
      <StatusDot
        tone={
          state === "ERROR"
            ? "offline"
            : state === "IDLE" || state === "SLEEPING"
              ? "idle"
              : "busy"
        }
        pulse={state === "LISTENING" || state === "THINKING" || state === "SPEAKING"}
      />
      {STATE_LABEL[state] ?? state}
    </span>
  );
}

export function MarkdownLite({ text }: { text: string }) {
  const lines = text.split("\n");
  return (
    <div className="space-y-1.5 text-[12px] leading-relaxed text-slate-300 selectable">
      {lines.map((line, index) => {
        const trimmed = line.trim();
        if (!trimmed) return <div key={index} className="h-1" />;
        if (/^#{1,6}\s/.test(trimmed)) {
          return (
            <h3 key={index} className="pt-2 text-[12.5px] font-semibold text-astra-100">
              {trimmed.replace(/^#{1,6}\s*/, "")}
            </h3>
          );
        }
        if (/^[-*]\s/.test(trimmed)) {
          return (
            <div key={index} className="flex gap-2">
              <span className="mt-[7px] h-1 w-1 shrink-0 rounded-full bg-astra-400" />
              <span>{formatInline(trimmed.slice(2))}</span>
            </div>
          );
        }
        return <p key={index}>{formatInline(trimmed)}</p>;
      })}
    </div>
  );
}

function formatInline(value: string): ReactNode {
  const parts = value.split(/(\*\*[^*]+\*\*)/g);
  return parts.map((part, index) =>
    part.startsWith("**") && part.endsWith("**") ? (
      <strong key={index} className="font-semibold text-slate-100">
        {part.slice(2, -2)}
      </strong>
    ) : (
      <span key={index}>{part.replace(/^[*_`]+|[*_`]+$/g, "")}</span>
    ),
  );
}
