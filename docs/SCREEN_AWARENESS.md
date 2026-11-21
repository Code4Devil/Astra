# Astra 2.0 — Screen Awareness & Vision Pipeline

## 1. Architectural Philosophy & Privacy Principles

Continuous desktop awareness is one of Astra's defining capabilities. However, unrestricted or uncurated screen streaming poses catastrophic privacy risks (e.g., exposing credentials, financial data, personal communications, or intellectual property).

Astra 2.0 enforces three non-negotiable principles for screen awareness:
1. **Change-Triggered, Not Constant-Recording:** Astra does not record continuous video. It samples the desktop only upon state transitions (active window change) or explicit user interaction (querying the assistant).
2. **Local-First Processing (On-Device OCR):** Text from active windows is extracted entirely on the local machine using an embedded OCR engine. No screen bitmaps are uploaded to cloud servers for routine text reading.
3. **Cloud Vision by Explicit Opt-In Only:** High-parameter cloud vision models (e.g., GPT-4o Vision) are invoked only when spatial layout, diagrams, visual design, or non-textual images require comprehension, and only after privacy checks.

---

## 2. Desktop State Tracking (Hyprland IPC)

Astra tracks desktop focus through Hyprland's native UNIX event socket (`/run/user/$UID/hypr/$HYPRLAND_INSTANCE_SIGNATURE/.socket2.sock`).

```
┌────────────────────────────────────────────────────────┐
│               Hyprland Event Socket 2                  │
└───────────────────────────┬────────────────────────────┘
                            │ Broadcasts: activewindowv2>>class,title
┌───────────────────────────▼────────────────────────────┐
│          Hyprland IPC Listener (Asyncio Task)          │
│ • Detects window focus changes                         │
│ • Checks class against Application Blacklist           │
│ • Emits internal event: WindowChanged                  │
└───────────────────────────┬────────────────────────────┘
                            │
              ┌─────────────┴─────────────┐
              ▼                           ▼
      [App is Blacklisted]      [App is Whitelisted]
      • Pause Screen Capture    • Trigger Capture Pipeline
      • Clear Working OCR       • Ingest Frame into Local OCR
      • Engage Privacy Shield   • Update ScreenContext
```

### 2.1 Monitored Hyprland Events
* `activewindowv2`: Emitted whenever focus changes to a new client window. Contains window class and title.
* `workspace`: Emitted when the user changes active virtual workspaces.
* `closewindow`: Clears ephemeral context when a tracked application closes.

---

## 3. Screen Capture Pipeline: XDG Desktop Portal & PipeWire

```
┌────────────────────────────────────────────────────────┐
│                 Wayland Compositor                     │
└───────────────────────────┬────────────────────────────┘
                            │ DMA-BUF / PipeWire Stream
┌───────────────────────────▼────────────────────────────┐
│      XDG Desktop Portal (org.freedesktop.portal)       │
│ • ScreenCast API session negotiation                   │
│ • Secure, non-root user token                          │
└───────────────────────────┬────────────────────────────┘
                            │ PipeWire Node Stream
┌───────────────────────────▼────────────────────────────┐
│               PipeWire Video Consumer                  │
│ • Consumes stream into in-memory RGB buffer (RAM only) │
│ • Crops to active window geometry                      │
└───────────────────────────┬────────────────────────────┘
                            │ Raw Bitmap (RAM)
┌───────────────────────────▼────────────────────────────┐
│             Local OCR Engine (RapidOCR / ONNX)         │
│ • Extracts text tokens and bounding boxes on CPU/iGPU  │
│ • Emits ScreenContextUpdated event                     │
│ • Immediately frees video frame buffer                 │
└────────────────────────────────────────────────────────┘
```

### 3.1 Primary Pipeline: Portal + PipeWire
* Uses `org.freedesktop.portal.ScreenCast` to acquire a PipeWire stream node.
* Standard Wayland security model: The compositor explicitly grants stream access without root privileges or insecure X11 screen scraping.
* Frames are received in memory as DMA-BUF or shared memory buffers.

### 3.2 Secondary Fallback: Wayland Native Capture (`grim`)
* In lightweight environments where portal streaming is unconfigured, Astra falls back to `grim`:
  `grim -g "$(hyprctl activewindow -j | jq -r '"\(.at[0]),\(.at[1]) \(.size[0])x\(.size[1])"')"`
* Captures only the pixel rectangle of the active window directly into an in-memory byte pipe (`stdout`). No image file is written to the physical filesystem.

---

## 4. Local OCR Processing Pipeline

* **Engine:** RapidOCR (lightweight ONNX-runtime model based on PaddleOCR) or Tesseract ONNX.
* **Execution:** Runs in a separate thread pool (`run_in_executor`) using optimized CPU SIMD instructions (AVX2) or Vulkan iGPU acceleration.
* **Latency:** A full $1920\times1080$ frame is processed in **under 350 ms**.
* **Output:** Structured text chunks with associated bounding boxes.
* **Storage:** Extracted text is written to Tier 2 (Working Memory) with a strict **10-minute Time-To-Live (TTL)**.

---

## 5. Cloud Vision Escalation Protocol

When the user issues a query that requires deep visual reasoning (e.g., *"Explain the flowchart in the active window"*, *"What color is the button?"*):

```
[User Query with Visual Intent]
             │
             ▼
[Security & Blacklist Check]
             │ (If passed)
             ▼
[Crop Active Window Bitmap from RAM]
             │
             ▼
[Downscale Frame: Max 1280px width, JPEG Quality 85%]
             │
             ▼
[Encode Base64 in RAM]
             │
             ▼
[Dispatch to Cloud Vision API (GPT-4o Vision)]
             │
             ▼
[Receive Spatial/Visual Analysis]
             │
             ▼
[Immediately Zero & Flush Base64 Buffer from RAM]
```

At no point is the image written to disk or preserved beyond the single conversational turn.

---

## 6. Privacy Guardrails & Blacklist Engine

### 6.1 Application Blacklist
The system maintains a configurable blacklist in `$XDG_CONFIG_HOME/astra/privacy.json`:
```json
{
  "blacklisted_classes": [
    "1password",
    "bitwarden",
    "keepassxc",
    "org.gnome.Seahorse",
    "org.keepassxc.KeePassXC"
  ],
  "blacklisted_title_patterns": [
    "Private Browsing",
    "Incognito",
    "Bitwarden",
    "Password Manager",
    "Authentication",
    "Sign In",
    "Vault"
  ]
}
```

### 6.2 Blacklist Enforcement
1. Whenever `WindowChanged` fires, the Hyprland listener tests `window_class` and `title` against the blacklist patterns.
2. If matched:
   * Screen capture and OCR are immediately halted.
   * Any working memory text associated with the window is wiped from RAM.
   * The floating companion overlay updates its visual state: the robot eyes shift to a purple shield icon to reassure the user that privacy protection is active.
